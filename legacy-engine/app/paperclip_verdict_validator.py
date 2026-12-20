from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone, timedelta
from typing import Any

from app.paperclip_agent_os import CP2_COUNCIL_SIZE, cp2_canonical_agent_ids
from app.paperclip_signature import (
    PaperclipSignatureVerifier,
    FixtureHmacVerifier,
    compute_signing_hash,
)
from app.paperclip_nonce_ledger import NonceLedger, hash_nonce
from app.paperclip_verdict_protocol import PROTOCOL_SCHEMA_VERSION, PROTOCOL_VERSION
from app.paperclip_fact_packet import compute_fact_hash

IST = timezone(timedelta(hours=5, minutes=30))

SHADOW_ACTIONS = frozenset({
    "ENTER_SHADOW",
    "NO_TRADE_SHADOW",
    "EXIT_SHADOW",
    "HOLD_SHADOW",
    "HALT_SHADOW",
    "REPORT_ONLY",
})

ALLOWED_MANIFEST_VERSIONS = frozenset({"26"})
ALLOWED_COUNCIL_VERSIONS = frozenset({"14", "14.0"})
REQUIRED_SCOPE = ["SHADOW_ONLY"]
REQUIRED_ACTION_EFFECT = "NONE"

ENTRY_GATE_SCOPE = ["PAPER_ENTRY_GATE"]
ENTRY_GATE_ACTION_EFFECTS = frozenset({"ALLOW_PAPER_ENTRY", "BLOCK_PAPER_ENTRY", "NONE"})

ValidationMode = str
VALIDATION_MODE_SHADOW_ONLY = "SHADOW_ONLY"
VALIDATION_MODE_PAPER_ENTRY_GATE = "PAPER_ENTRY_GATE"


class ValidationResult:
    def __init__(self) -> None:
        self.valid: bool = True
        self.status: str = "ACCEPTED_SHADOW"
        self.reason_codes: list[str] = []
        self.warnings: list[str] = []
        self.blockers: list[str] = []
        self.normalized_action: str = ""
        self.shadow_only: bool = False
        self.action_effect: str = ""
        self.fact_hash: str = ""
        self.verdict_id: str = ""
        self.nonce_hash: str = ""
        self.signature_key_id: str = ""

    def reject(self, reason: str) -> None:
        self.valid = False
        self.status = "REJECTED"
        self.reason_codes.append(reason)

    def add_warning(self, warning: str) -> None:
        self.warnings.append(warning)

    def add_blocker(self, blocker: str) -> None:
        self.blockers.append(blocker)

    def to_dict(self) -> dict[str, Any]:
        return {
            "valid": self.valid,
            "status": self.status,
            "reason_codes": self.reason_codes,
            "warnings": self.warnings,
            "blockers": self.blockers,
            "normalized_action": self.normalized_action,
            "shadow_only": self.shadow_only,
            "action_effect": self.action_effect,
            "fact_hash": self.fact_hash,
            "verdict_id": self.verdict_id,
            "nonce_hash": self.nonce_hash,
            "signature_key_id": self.signature_key_id,
        }


def _parse_ist(s: str) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(s)
    except (ValueError, TypeError):
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    return parsed


def validate_signed_verdict(
    envelope: dict[str, Any],
    verifier: PaperclipSignatureVerifier | None = None,
    ledger: NonceLedger | None = None,
    expected_fact_packet: dict[str, Any] | None = None,
    *,
    consume: bool = False,
) -> ValidationResult:
    result = ValidationResult()
    if verifier is None:
        verifier = FixtureHmacVerifier()
    if ledger is None:
        ledger = NonceLedger()

    result.signature_key_id = verifier.key_id()

    # 1. Strict schema check - envelope must be a dict
    if not isinstance(envelope, dict):
        result.reject("envelope is not a dict")
        return result

    # 2. Required fields present
    required = [
        "protocol_schema_version", "protocol_version",
        "signature_algorithm", "signature_key_id", "signature", "signer_id",
        "action", "action_scope", "action_effect", "shadow_only",
        "capability_nonce", "nonce_hash",
        "verdict_id", "fact_id", "fact_hash",
        "final30_lock_id", "run_id", "session_id", "cycle_id",
        "manifest_version", "council_version",
        "signed_payload_hash", "agent_vote_hashes", "agent_votes",
        "verdict_issued_at_ist", "verdict_expires_at_ist",
        "nonce_issued_at_ist", "nonce_expires_at_ist",
    ]
    missing = [f for f in required if f not in envelope]
    if missing:
        result.reject(f"missing required fields: {missing}")
        return result

    # 3. action_scope == ["SHADOW_ONLY"]
    raw_action_scope = envelope.get("action_scope")
    if not isinstance(raw_action_scope, list):
        result.reject("action_scope must be a list")
        return result
    action_scope = raw_action_scope
    if action_scope != REQUIRED_SCOPE:
        result.reject(f"action_scope is {action_scope}, expected {REQUIRED_SCOPE}")
        return result

    # 4. shadow_only is true
    if envelope.get("shadow_only") is not True:
        result.reject("shadow_only must be true")
        return result
    result.shadow_only = True

    # 5. action_effect == "NONE"
    action_effect = envelope.get("action_effect")
    if action_effect != REQUIRED_ACTION_EFFECT:
        result.reject(f"action_effect is {action_effect!r}, expected {REQUIRED_ACTION_EFFECT!r}")
        return result
    result.action_effect = action_effect

    # 6. action is shadow/report-only
    action = envelope.get("action")
    if action not in SHADOW_ACTIONS:
        result.reject(f"action {action!r} is not a valid shadow action")
        return result
    result.normalized_action = action

    # 7. Protocol, signature metadata, and manifest/council versions allowed
    if envelope.get("protocol_schema_version") != PROTOCOL_SCHEMA_VERSION:
        result.reject("protocol_schema_version not allowed")
        return result
    if envelope.get("protocol_version") != PROTOCOL_VERSION:
        result.reject("protocol_version not allowed")
        return result
    if envelope.get("signature_algorithm") != verifier.algorithm():
        result.reject("signature_algorithm does not match verifier")
        return result
    if envelope.get("signature_key_id") != verifier.key_id():
        result.reject("signature_key_id does not match verifier")
        return result

    mv = str(envelope.get("manifest_version", ""))
    cv = str(envelope.get("council_version", ""))
    if mv not in ALLOWED_MANIFEST_VERSIONS:
        result.reject(f"manifest_version {mv!r} not allowed")
        return result
    if cv not in ALLOWED_COUNCIL_VERSIONS:
        result.reject(f"council_version {cv!r} not allowed")
        return result

    # 8. fact_id/fact_hash match expected if provided
    result.fact_hash = str(envelope.get("fact_hash", ""))
    result.verdict_id = str(envelope.get("verdict_id", ""))
    if expected_fact_packet is not None:
        expected_fact_id = str(expected_fact_packet.get("fact_id", ""))
        expected_fact_hash = str(expected_fact_packet.get("fact_hash", ""))
        if envelope.get("fact_id") != expected_fact_id:
            result.reject(f"fact_id mismatch: expected {expected_fact_id}, got {envelope.get('fact_id')}")
            return result
        if envelope.get("fact_hash") != expected_fact_hash:
            result.reject("fact_hash mismatch")
            return result
        for scope_field in ("run_id", "session_id", "cycle_id"):
            if envelope.get(scope_field) != expected_fact_packet.get(scope_field):
                result.reject(f"{scope_field} mismatch")
                return result

    # 9. final30_lock_id matches expected if provided
    if expected_fact_packet is not None:
        expected_lock = str(expected_fact_packet.get("final30_lock_id", ""))
        if envelope.get("final30_lock_id") != expected_lock:
            result.reject(f"final30_lock_id mismatch: expected {expected_lock}, got {envelope.get('final30_lock_id')}")
            return result

    # 10. issued_at/expires_at valid
    now = datetime.now(IST)
    issued = _parse_ist(str(envelope.get("verdict_issued_at_ist", "")))
    expires = _parse_ist(str(envelope.get("verdict_expires_at_ist", "")))
    if issued is None:
        result.reject("invalid verdict_issued_at_ist")
        return result
    if expires is None:
        result.reject("invalid verdict_expires_at_ist")
        return result
    if expires <= issued:
        result.reject("verdict expiry must be after issuance")
        return result
    if now < issued:
        result.reject("verdict not yet valid (issued_at in future)")
        return result
    if now > expires:
        result.reject("verdict expired")
        return result

    # 11. nonce exists, not expired, not consumed, correct scope
    raw_nonce = envelope.get("capability_nonce")
    nonce_hash = envelope.get("nonce_hash")
    if not isinstance(raw_nonce, str) or not raw_nonce:
        result.reject("capability_nonce must be a non-empty string")
        return result
    if not isinstance(nonce_hash, str) or hash_nonce(raw_nonce) != nonce_hash:
        result.reject("capability_nonce does not match nonce_hash")
        return result

    nonce_entry = {
        "nonce_hash": envelope.get("nonce_hash", ""),
        "issued_at_ist": envelope.get("nonce_issued_at_ist", ""),
        "expires_at_ist": envelope.get("nonce_expires_at_ist", ""),
        "run_id": envelope.get("run_id", ""),
        "session_id": envelope.get("session_id", ""),
        "cycle_id": envelope.get("cycle_id", ""),
        "fact_hash": envelope.get("fact_hash", ""),
        "action_scope": action_scope,
    }
    valid_nonce, nonce_reasons = ledger.validate_nonce(
        nonce_entry,
        run_id=envelope.get("run_id"),
        session_id=envelope.get("session_id"),
        cycle_id=envelope.get("cycle_id"),
        fact_hash=envelope.get("fact_hash"),
        expected_action_scope=REQUIRED_SCOPE,
    )
    if not valid_nonce:
        result.reject(f"nonce invalid: {'; '.join(nonce_reasons)}")
        return result
    result.nonce_hash = str(envelope.get("nonce_hash", ""))

    # 12. signed payload hash matches canonical payload
    expected_signed_hash = compute_signing_hash(envelope)
    declared_hash = str(envelope.get("signed_payload_hash", ""))
    if declared_hash != expected_signed_hash:
        result.reject(f"signed_payload_hash mismatch: declared {declared_hash}, computed {expected_signed_hash}")
        return result

    # 13. signature verifies under fixture verifier
    sig = str(envelope.get("signature", ""))
    if not sig:
        result.reject("missing signature")
        return result
    if not verifier.verify(envelope, sig):
        result.reject("signature verification failed")
        return result

    # 14. vote hashes match included agent votes if available
    agent_votes = envelope.get("agent_votes")
    declared_vote_hashes = envelope.get("agent_vote_hashes")
    if not isinstance(agent_votes, list) or not isinstance(declared_vote_hashes, list):
        result.reject("agent_votes and agent_vote_hashes must be lists")
        return result
    if agent_votes or declared_vote_hashes:
        computed_hashes: list[str] = []
        for v in agent_votes:
            if not isinstance(v, dict):
                result.reject("agent vote must be an object")
                return result
            core = {k: v[k] for k in ("agent_id", "vote", "confidence") if k in v}
            canonical = json.dumps(core, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)
            computed_hashes.append(hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16])
        if computed_hashes != declared_vote_hashes:
            result.reject("agent vote hashes mismatch")
            return result

    # 15. legacy/unknown agents absent from quorum
    if agent_votes:
        canonical = cp2_canonical_agent_ids()
        vote_ids = [v.get("agent_id") for v in agent_votes]
        legacy_in_votes = [agent_id for agent_id in vote_ids if agent_id not in canonical]
        if legacy_in_votes:
            result.add_warning(f"legacy agents found in votes: {legacy_in_votes}")
            result.reject("legacy agents must not appear in agent_votes")
            return result
        if len(vote_ids) != len(set(vote_ids)):
            result.reject("duplicate canonical agents must not appear in agent_votes")
            return result
        if set(vote_ids) != canonical or len(vote_ids) != CP2_COUNCIL_SIZE:
            result.reject("agent_votes must contain exactly the canonical 14-agent council")
            return result
        for vote in agent_votes:
            if vote.get("shadow_only") is not True or vote.get("action_effect") != "NONE":
                result.reject("every agent vote must be strict shadow-only with no action effect")
                return result

    canonical = cp2_canonical_agent_ids()
    for field in ("blocking_agents", "veto_agents"):
        members = envelope.get(field, [])
        if not isinstance(members, list) or any(member not in canonical for member in members):
            result.reject(f"{field} contains a legacy or malformed agent")
            return result

    # Consume nonce if requested
    if consume:
        consumed = ledger.consume_nonce(result.nonce_hash)
        if not consumed:
            result.reject("nonce already consumed (double-consume attempt)")
            return result

    result.valid = True
    result.status = "ACCEPTED_SHADOW"
    return result


def validate_entry_gate_verdict(
    envelope: dict[str, Any],
    verifier: PaperclipSignatureVerifier | None = None,
    ledger: NonceLedger | None = None,
    expected_fact_packet: dict[str, Any] | None = None,
    expected_candidate: dict[str, Any] | None = None,
    final30_symbols: list[str] | None = None,
    *,
    consume: bool = False,
) -> ValidationResult:
    result = ValidationResult()
    if verifier is None:
        verifier = FixtureHmacVerifier()
    if ledger is None:
        ledger = NonceLedger()

    result.signature_key_id = verifier.key_id()

    # 1. Envelope must be a dict
    if not isinstance(envelope, dict):
        result.reject("envelope is not a dict")
        return result
    if not isinstance(expected_fact_packet, dict) or not isinstance(expected_candidate, dict):
        result.reject("expected_fact_packet and expected_candidate are required")
        return result

    # 2. Required fields present
    required = [
        "protocol_schema_version", "protocol_version",
        "signature_algorithm", "signature_key_id", "signature", "signer_id",
        "action", "action_scope", "action_effect", "shadow_only",
        "capability_nonce", "nonce_hash",
        "verdict_id", "fact_id", "fact_hash",
        "final30_lock_id", "run_id", "session_id", "cycle_id",
        "candidate_id", "symbol",
        "strategy_id", "direction", "entry_price_reference",
        "quantity", "stop_loss", "target",
        "manifest_version", "council_version",
        "signed_payload_hash", "agent_vote_hashes", "agent_votes",
        "verdict_issued_at_ist", "verdict_expires_at_ist",
        "nonce_issued_at_ist", "nonce_expires_at_ist",
    ]
    missing = [f for f in required if f not in envelope]
    if missing:
        result.reject(f"missing required fields: {missing}")
        return result

    # 3. action_scope must be ["PAPER_ENTRY_GATE"]
    raw_action_scope = envelope.get("action_scope")
    if not isinstance(raw_action_scope, list):
        result.reject("action_scope must be a list")
        return result
    if raw_action_scope != ENTRY_GATE_SCOPE:
        result.reject(f"action_scope is {raw_action_scope}, expected {ENTRY_GATE_SCOPE}")
        return result
    if envelope.get("protocol_version") != "cp4-v1":
        result.reject("entry gate requires cp4-v1 protocol")
        return result
    if envelope.get("action") != "ENTER_SHADOW" or envelope.get("shadow_only") is not True:
        result.reject("entry gate requires strict ENTER_SHADOW intent")
        return result

    # 4. action_effect must be a valid entry gate effect
    action_effect = envelope.get("action_effect", "")
    if action_effect not in ENTRY_GATE_ACTION_EFFECTS:
        result.reject(f"action_effect {action_effect!r} not in allowed entry gate effects: {ENTRY_GATE_ACTION_EFFECTS}")
        return result
    result.action_effect = action_effect

    # 5. Protocol, signature metadata, manifest/council versions allowed
    if envelope.get("protocol_schema_version") != PROTOCOL_SCHEMA_VERSION:
        result.reject("protocol_schema_version not allowed")
        return result
    if envelope.get("protocol_version") != "cp4-v1":
        result.reject("protocol_version not allowed")
        return result
    if envelope.get("signature_algorithm") != verifier.algorithm():
        result.reject("signature_algorithm does not match verifier")
        return result
    if envelope.get("signature_key_id") != verifier.key_id():
        result.reject("signature_key_id does not match verifier")
        return result

    mv = str(envelope.get("manifest_version", ""))
    cv = str(envelope.get("council_version", ""))
    if mv not in ALLOWED_MANIFEST_VERSIONS:
        result.reject(f"manifest_version {mv!r} not allowed")
        return result
    if cv not in ALLOWED_COUNCIL_VERSIONS:
        result.reject(f"council_version {cv!r} not allowed")
        return result

    # 6. fact_id/fact_hash match expected if provided
    result.fact_hash = str(envelope.get("fact_hash", ""))
    result.verdict_id = str(envelope.get("verdict_id", ""))
    if expected_fact_packet.get("fact_hash") != compute_fact_hash(expected_fact_packet):
        result.reject("fact_packet hash is invalid")
        return result
    if expected_fact_packet is not None:
        expected_fact_id = str(expected_fact_packet.get("fact_id", ""))
        expected_fact_hash = str(expected_fact_packet.get("fact_hash", ""))
        if envelope.get("fact_id") != expected_fact_id:
            result.reject(f"fact_id mismatch: expected {expected_fact_id}, got {envelope.get('fact_id')}")
            return result
        if envelope.get("fact_hash") != expected_fact_hash:
            result.reject("fact_hash mismatch")
            return result
        for scope_field in ("run_id", "session_id", "cycle_id"):
            if envelope.get(scope_field) != expected_fact_packet.get(scope_field):
                result.reject(f"{scope_field} mismatch")
                return result

    # 7. candidate_id/symbol match candidate if provided
    if expected_candidate is not None:
        expected_candidate_id = str(expected_candidate.get("candidate_id", ""))
        expected_symbol = str(expected_candidate.get("symbol", ""))
        if envelope.get("candidate_id") != expected_candidate_id:
            result.reject(f"candidate_id mismatch: expected {expected_candidate_id}, got {envelope.get('candidate_id')}")
            return result
        if envelope.get("symbol") != expected_symbol:
            result.reject(f"symbol mismatch: expected {expected_symbol}, got {envelope.get('symbol')}")
            return result
        for field in (
            "strategy_id", "direction", "entry_price_reference", "target",
            "fact_id", "fact_hash", "run_id", "session_id", "cycle_id",
            "final30_lock_id",
        ):
            if envelope.get(field) != expected_candidate.get(field):
                result.reject(f"{field} mismatch")
                return result
        try:
            approved_quantity = float(envelope.get("quantity"))
            requested_quantity = float(expected_candidate.get("quantity"))
            approved_stop = float(envelope.get("stop_loss"))
            requested_stop = float(expected_candidate.get("stop_loss"))
        except (TypeError, ValueError):
            result.reject("quantity and stop_loss must be numeric")
            return result
        if requested_quantity <= 0 or requested_quantity > approved_quantity:
            result.reject("candidate quantity exceeds signed verdict or is invalid")
            return result
        direction = expected_candidate.get("direction")
        if (
            direction == "BUY" and requested_stop < approved_stop
        ) or (
            direction == "SELL" and requested_stop > approved_stop
        ) or direction not in {"BUY", "SELL"}:
            result.reject("candidate stop_loss widens beyond signed verdict or direction is invalid")
            return result
        required_safety = {
            "trading_mode": "PAPER",
            "LIVE_NOT_ALLOWED": True,
            "live_order_enabled": False,
            "allow_live_trading": False,
            "real_broker_order_path_called": False,
            "credentials_printed": False,
        }
        for field, expected in required_safety.items():
            actual = expected_candidate.get(field)
            valid = actual is expected if isinstance(expected, bool) else actual == expected
            if not valid:
                result.reject(f"unsafe or missing safety flag: {field}")
                return result

    # 8. Symbol must be in Final30
    packet_final30 = expected_fact_packet.get("final30_symbols")
    if not isinstance(packet_final30, list):
        result.reject("fact packet Final30 scope is invalid")
        return result
    if final30_symbols is not None and final30_symbols != packet_final30:
        result.reject("Final30 context does not match signed fact packet")
        return result
    symbol = str(envelope.get("symbol", ""))
    if symbol not in packet_final30:
        result.reject(f"symbol {symbol} is not in Final30: {packet_final30}")
        return result

    # 9. final30_lock_id matches expected if provided
    if expected_fact_packet is not None:
        expected_lock = str(expected_fact_packet.get("final30_lock_id", ""))
        if envelope.get("final30_lock_id") != expected_lock:
            result.reject(f"final30_lock_id mismatch: expected {expected_lock}, got {envelope.get('final30_lock_id')}")
            return result

    # 10. issued_at/expires_at valid
    now = datetime.now(IST)
    issued = _parse_ist(str(envelope.get("verdict_issued_at_ist", "")))
    expires = _parse_ist(str(envelope.get("verdict_expires_at_ist", "")))
    if issued is None:
        result.reject("invalid verdict_issued_at_ist")
        return result
    if expires is None:
        result.reject("invalid verdict_expires_at_ist")
        return result
    if expires <= issued:
        result.reject("verdict expiry must be after issuance")
        return result
    if now < issued:
        result.reject("verdict not yet valid (issued_at in future)")
        return result
    if now > expires:
        result.reject("verdict expired")
        return result

    # 11. Nonce integrity check
    raw_nonce = envelope.get("capability_nonce")
    nonce_hash = envelope.get("nonce_hash")
    if not isinstance(raw_nonce, str) or not raw_nonce:
        result.reject("capability_nonce must be a non-empty string")
        return result
    if not isinstance(nonce_hash, str) or hash_nonce(raw_nonce) != nonce_hash:
        result.reject("capability_nonce does not match nonce_hash")
        return result

    nonce_entry = {
        "nonce_hash": envelope.get("nonce_hash", ""),
        "issued_at_ist": envelope.get("nonce_issued_at_ist", ""),
        "expires_at_ist": envelope.get("nonce_expires_at_ist", ""),
        "run_id": envelope.get("run_id", ""),
        "session_id": envelope.get("session_id", ""),
        "cycle_id": envelope.get("cycle_id", ""),
        "fact_hash": envelope.get("fact_hash", ""),
        "action_scope": list(envelope.get("action_scope", [])),
    }
    valid_nonce, nonce_reasons = ledger.validate_nonce(
        nonce_entry,
        run_id=envelope.get("run_id"),
        session_id=envelope.get("session_id"),
        cycle_id=envelope.get("cycle_id"),
        fact_hash=envelope.get("fact_hash"),
        expected_action_scope=ENTRY_GATE_SCOPE,
    )
    if not valid_nonce:
        result.reject(f"nonce invalid: {'; '.join(nonce_reasons)}")
        return result
    result.nonce_hash = str(envelope.get("nonce_hash", ""))

    # 12. Signed payload hash matches canonical payload
    expected_signed_hash = compute_signing_hash(envelope)
    declared_hash = str(envelope.get("signed_payload_hash", ""))
    if declared_hash != expected_signed_hash:
        result.reject(f"signed_payload_hash mismatch: declared {declared_hash}, computed {expected_signed_hash}")
        return result

    # 13. Signature verification
    sig = str(envelope.get("signature", ""))
    if not sig:
        result.reject("missing signature")
        return result
    if not verifier.verify(envelope, sig):
        result.reject("signature verification failed")
        return result

    # 14. Vote hashes match
    agent_votes = envelope.get("agent_votes")
    declared_vote_hashes = envelope.get("agent_vote_hashes")
    if not isinstance(agent_votes, list) or not isinstance(declared_vote_hashes, list):
        result.reject("agent_votes and agent_vote_hashes must be lists")
        return result
    if agent_votes or declared_vote_hashes:
        computed_hashes: list[str] = []
        for v in agent_votes:
            if not isinstance(v, dict):
                result.reject("agent vote must be an object")
                return result
            core = {k: v[k] for k in ("agent_id", "vote", "confidence") if k in v}
            canonical = json.dumps(core, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)
            computed_hashes.append(hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16])
        if computed_hashes != declared_vote_hashes:
            result.reject("agent vote hashes mismatch")
            return result

    # 15. Legacy/unknown agents check
    canonical = cp2_canonical_agent_ids()
    vote_ids = [v.get("agent_id") for v in agent_votes]
    legacy_in_votes = [agent_id for agent_id in vote_ids if agent_id not in canonical]
    if legacy_in_votes:
        result.add_warning(f"legacy agents found in votes: {legacy_in_votes}")
        result.reject("legacy agents must not appear in agent_votes")
        return result
    if len(vote_ids) != len(set(vote_ids)):
        result.reject("duplicate canonical agents must not appear in agent_votes")
        return result
    if set(vote_ids) != canonical or len(vote_ids) != CP2_COUNCIL_SIZE:
        result.reject("agent_votes must contain exactly the canonical 14-agent council")
        return result
    for vote in agent_votes:
        if vote.get("shadow_only") is not True or vote.get("action_effect") != "NONE":
            result.reject("every agent vote must be strict shadow-only with no action effect")
            return result
    for field in ("blocking_agents", "veto_agents"):
        members = envelope.get(field, [])
        if not isinstance(members, list) or any(member not in canonical for member in members):
            result.reject(f"{field} contains a non-canonical agent")
            return result

    # 16. Consume nonce if requested
    if consume:
        consumed = ledger.consume_nonce(result.nonce_hash)
        if not consumed:
            result.reject("nonce already consumed (double-consume attempt)")
            return result

    result.valid = True
    result.status = "ACCEPTED_ENTRY_GATE"
    return result
