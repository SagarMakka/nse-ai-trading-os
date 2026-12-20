from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone, timedelta
from enum import Enum
from typing import Any

from app.paperclip_agent_os import cp2_canonical_agent_ids, CP2_COUNCIL_SIZE
from app.paperclip_signature import (
    PaperclipSignatureVerifier,
    FixtureHmacVerifier,
    compute_signing_hash,
)
from app.paperclip_nonce_ledger import NonceLedger, hash_nonce
from app.paperclip_verdict_protocol import PROTOCOL_SCHEMA_VERSION
from app.paperclip_fact_packet import compute_fact_hash
from app.paperclip_verdict_validator import (
    _parse_ist,
    ALLOWED_MANIFEST_VERSIONS,
    ALLOWED_COUNCIL_VERSIONS,
)

IST = timezone(timedelta(hours=5, minutes=30))

CP4_GATE_PROTOCOL_VERSION = "cp4-v1"
ENTRY_GATE_SCOPE = ["PAPER_ENTRY_GATE"]
ENTRY_GATE_ACTION_EFFECTS = frozenset({"ALLOW_PAPER_ENTRY", "BLOCK_PAPER_ENTRY", "NONE"})


class GateMode(Enum):
    DISABLED = "DISABLED"
    SHADOW_VALIDATE = "SHADOW_VALIDATE"
    REQUIRED = "REQUIRED"


DEFAULT_GATE_MODE = GateMode.DISABLED

STATUS_DISABLED_ALLOWED = "DISABLED_ALLOWED"
STATUS_SHADOW_WOULD_ALLOW = "SHADOW_WOULD_ALLOW"
STATUS_SHADOW_WOULD_BLOCK = "SHADOW_WOULD_BLOCK"
STATUS_REQUIRED_ALLOWED = "REQUIRED_ALLOWED"
STATUS_REQUIRED_BLOCKED = "REQUIRED_BLOCKED"


class GateDecision:
    def __init__(self) -> None:
        self.allowed: bool = False
        self.mode: str = "DISABLED"
        self.status: str = ""
        self.reason_codes: list[str] = []
        self.warnings: list[str] = []
        self.blockers: list[str] = []
        self.verdict_id: str = ""
        self.fact_id: str = ""
        self.fact_hash: str = ""
        self.candidate_id: str = ""
        self.symbol: str = ""
        self.nonce_hash: str = ""
        self.consumed_nonce: bool = False
        self.legacy_agents_seen: bool = False
        self.action_effect: str = ""
        self.runtime_authority_enabled: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "allowed": self.allowed,
            "mode": self.mode,
            "status": self.status,
            "reason_codes": self.reason_codes,
            "warnings": self.warnings,
            "blockers": self.blockers,
            "verdict_id": self.verdict_id,
            "fact_id": self.fact_id,
            "fact_hash": self.fact_hash,
            "candidate_id": self.candidate_id,
            "symbol": self.symbol,
            "nonce_hash": self.nonce_hash,
            "consumed_nonce": self.consumed_nonce,
            "legacy_agents_seen": self.legacy_agents_seen,
            "action_effect": self.action_effect,
            "runtime_authority_enabled": self.runtime_authority_enabled,
        }


def _validate_nonce_integrity(
    envelope: dict[str, Any],
    ledger: NonceLedger,
    expected_action_scope: list[str],
) -> tuple[bool, list[str]]:
    reasons: list[str] = []
    raw_nonce = envelope.get("capability_nonce")
    declared_hash = envelope.get("nonce_hash")
    if not isinstance(raw_nonce, str) or not raw_nonce:
        reasons.append("capability_nonce must be a non-empty string")
        return False, reasons
    if not isinstance(declared_hash, str) or hash_nonce(raw_nonce) != declared_hash:
        reasons.append("capability_nonce does not match nonce_hash")
        return False, reasons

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
        expected_action_scope=expected_action_scope,
    )
    if not valid_nonce:
        reasons.extend(nonce_reasons)
        return False, reasons
    return True, reasons


def _check_legacy_agents(envelope: dict[str, Any]) -> list[str]:
    warnings: list[str] = []
    canonical = cp2_canonical_agent_ids()
    agent_votes = envelope.get("agent_votes", [])
    if not isinstance(agent_votes, list):
        return warnings
    vote_ids = [v.get("agent_id") for v in agent_votes]
    legacy_ids = [aid for aid in vote_ids if aid not in canonical]
    if legacy_ids:
        warnings.append(f"legacy agents found in votes: {legacy_ids}")
    return warnings


def _check_agent_quorum(envelope: dict[str, Any]) -> list[str]:
    blockers: list[str] = []
    canonical = cp2_canonical_agent_ids()
    agent_votes = envelope.get("agent_votes", [])
    if not isinstance(agent_votes, list):
        return blockers
    vote_ids = [v.get("agent_id") for v in agent_votes]
    legacy_ids = [aid for aid in vote_ids if aid not in canonical]
    if legacy_ids:
        blockers.append("legacy agents must not appear in agent_votes")
    if len(vote_ids) != len(set(vote_ids)):
        blockers.append("duplicate canonical agents must not appear in agent_votes")
    if set(vote_ids) != canonical or len(vote_ids) != CP2_COUNCIL_SIZE:
        blockers.append("agent_votes must contain exactly the canonical 14-agent council")
    return blockers


def _candidate_binding_errors(
    envelope: dict[str, Any],
    candidate: dict[str, Any],
) -> list[str]:
    errors: list[str] = []
    for field in (
        "candidate_id", "symbol", "strategy_id", "direction",
        "entry_price_reference", "target", "fact_id", "fact_hash",
        "run_id", "session_id", "cycle_id", "final30_lock_id",
    ):
        if envelope.get(field) != candidate.get(field):
            errors.append(f"{field} mismatch")

    try:
        approved_quantity = float(envelope.get("quantity"))
        requested_quantity = float(candidate.get("quantity"))
    except (TypeError, ValueError):
        errors.append("quantity must be numeric")
    else:
        if isinstance(envelope.get("quantity"), bool) or isinstance(candidate.get("quantity"), bool):
            errors.append("quantity must be numeric")
        elif requested_quantity <= 0 or approved_quantity <= 0:
            errors.append("quantity must be positive")
        elif requested_quantity > approved_quantity:
            errors.append("candidate quantity exceeds signed verdict")

    try:
        approved_stop = float(envelope.get("stop_loss"))
        requested_stop = float(candidate.get("stop_loss"))
    except (TypeError, ValueError):
        errors.append("stop_loss must be numeric")
    else:
        direction = candidate.get("direction")
        if direction == "BUY" and requested_stop < approved_stop:
            errors.append("candidate stop_loss widens beyond signed verdict")
        elif direction == "SELL" and requested_stop > approved_stop:
            errors.append("candidate stop_loss widens beyond signed verdict")
        elif direction not in {"BUY", "SELL"}:
            errors.append("direction must be BUY or SELL")
    return errors


def _paper_safety_errors(candidate: dict[str, Any]) -> list[str]:
    required = {
        "trading_mode": "PAPER",
        "LIVE_NOT_ALLOWED": True,
        "live_order_enabled": False,
        "allow_live_trading": False,
        "real_broker_order_path_called": False,
        "credentials_printed": False,
    }
    errors: list[str] = []
    for field, expected in required.items():
        actual = candidate.get(field)
        valid = actual is expected if isinstance(expected, bool) else actual == expected
        if not valid:
            errors.append(f"unsafe or missing safety flag: {field}")
    return errors


def check_entry_gate(
    envelope: dict[str, Any],
    fact_packet: dict[str, Any] | None = None,
    candidate: dict[str, Any] | None = None,
    final30_symbols: list[str] | None = None,
    mode: GateMode = DEFAULT_GATE_MODE,
    verifier: PaperclipSignatureVerifier | None = None,
    ledger: NonceLedger | None = None,
) -> GateDecision:
    decision = GateDecision()
    decision.mode = mode.value

    if mode == GateMode.DISABLED:
        decision.allowed = True
        decision.status = STATUS_DISABLED_ALLOWED
        decision.consumed_nonce = False
        decision.runtime_authority_enabled = False
        return decision

    if verifier is None:
        verifier = FixtureHmacVerifier()
    if ledger is None:
        ledger = NonceLedger()

    if not isinstance(envelope, dict):
        decision.reason_codes.append("envelope is not a dict")
        decision.blockers.append("invalid_envelope_type")
        decision.status = STATUS_REQUIRED_BLOCKED if mode == GateMode.REQUIRED else STATUS_SHADOW_WOULD_BLOCK
        return decision
    if not isinstance(fact_packet, dict) or not isinstance(candidate, dict) or not isinstance(final30_symbols, list):
        decision.reason_codes.append("fact_packet, candidate, and final30_symbols are required")
        decision.blockers.append("missing_gate_context")
        decision.status = STATUS_REQUIRED_BLOCKED if mode == GateMode.REQUIRED else STATUS_SHADOW_WOULD_BLOCK
        return decision

    decision.verdict_id = str(envelope.get("verdict_id", ""))
    decision.fact_id = str(envelope.get("fact_id", ""))
    decision.fact_hash = str(envelope.get("fact_hash", ""))
    decision.candidate_id = str(envelope.get("candidate_id", ""))
    decision.symbol = str(envelope.get("symbol", ""))
    decision.nonce_hash = str(envelope.get("nonce_hash", ""))
    decision.action_effect = str(envelope.get("action_effect", ""))
    decision.runtime_authority_enabled = False

    # 1. Required fields present
    required = [
        "protocol_schema_version", "protocol_version",
        "signature_algorithm", "signature_key_id", "signature", "signer_id",
        "action", "action_scope", "action_effect", "shadow_only",
        "capability_nonce", "nonce_hash",
        "verdict_id", "fact_id", "fact_hash",
        "final30_lock_id", "run_id", "session_id", "cycle_id",
        "candidate_id", "symbol", "strategy_id", "direction",
        "entry_price_reference", "quantity", "stop_loss", "target",
        "manifest_version", "council_version",
        "signed_payload_hash", "agent_vote_hashes", "agent_votes",
        "verdict_issued_at_ist", "verdict_expires_at_ist",
        "nonce_issued_at_ist", "nonce_expires_at_ist",
    ]
    missing = [f for f in required if f not in envelope]
    if missing:
        decision.reason_codes.append(f"missing required fields: {missing}")
        decision.blockers.append("missing_required_fields")
        decision.allowed = False
        decision.status = STATUS_REQUIRED_BLOCKED if mode == GateMode.REQUIRED else STATUS_SHADOW_WOULD_BLOCK
        return decision

    # 3. action_scope must be ["PAPER_ENTRY_GATE"]
    raw_action_scope = envelope.get("action_scope")
    if not isinstance(raw_action_scope, list):
        decision.reason_codes.append("action_scope must be a list")
        decision.blockers.append("invalid_action_scope_type")
        decision.allowed = False
        decision.status = STATUS_REQUIRED_BLOCKED if mode == GateMode.REQUIRED else STATUS_SHADOW_WOULD_BLOCK
        return decision
    if raw_action_scope != ENTRY_GATE_SCOPE:
        decision.reason_codes.append(f"action_scope is {raw_action_scope}, expected {ENTRY_GATE_SCOPE}")
        decision.blockers.append("wrong_action_scope")
        decision.allowed = False
        decision.status = STATUS_REQUIRED_BLOCKED if mode == GateMode.REQUIRED else STATUS_SHADOW_WOULD_BLOCK
        return decision

    if envelope.get("protocol_version") != CP4_GATE_PROTOCOL_VERSION:
        decision.reason_codes.append("entry gate requires cp4-v1 protocol")
        decision.blockers.append("wrong_gate_protocol")
        decision.status = STATUS_REQUIRED_BLOCKED if mode == GateMode.REQUIRED else STATUS_SHADOW_WOULD_BLOCK
        return decision
    if envelope.get("action") != "ENTER_SHADOW" or envelope.get("shadow_only") is not True:
        decision.reason_codes.append("entry gate requires strict ENTER_SHADOW intent")
        decision.blockers.append("invalid_entry_intent")
        decision.status = STATUS_REQUIRED_BLOCKED if mode == GateMode.REQUIRED else STATUS_SHADOW_WOULD_BLOCK
        return decision

    # 4. action_effect must be ALLOW_PAPER_ENTRY, BLOCK_PAPER_ENTRY, or NONE
    action_effect = envelope.get("action_effect")
    if action_effect not in ENTRY_GATE_ACTION_EFFECTS:
        decision.reason_codes.append(f"action_effect {action_effect!r} not in allowed entry gate effects")
        decision.blockers.append("invalid_action_effect")
        decision.allowed = False
        decision.status = STATUS_REQUIRED_BLOCKED if mode == GateMode.REQUIRED else STATUS_SHADOW_WOULD_BLOCK
        return decision
    if action_effect == "BLOCK_PAPER_ENTRY":
        decision.reason_codes.append("action_effect is BLOCK_PAPER_ENTRY")
        decision.blockers.append("blocked_by_entry_verdict")
        decision.allowed = False
        decision.status = STATUS_REQUIRED_BLOCKED if mode == GateMode.REQUIRED else STATUS_SHADOW_WOULD_BLOCK
        return decision
    if action_effect == "NONE":
        decision.reason_codes.append("action_effect is NONE (no entry action)")
        decision.blockers.append("no_entry_action_effect")
        decision.allowed = False
        decision.status = STATUS_REQUIRED_BLOCKED if mode == GateMode.REQUIRED else STATUS_SHADOW_WOULD_BLOCK
        return decision

    # 5. Protocol, signature metadata, and manifest/council versions allowed
    if envelope.get("protocol_schema_version") != PROTOCOL_SCHEMA_VERSION:
        decision.reason_codes.append("protocol_schema_version not allowed")
        decision.blockers.append("unsupported_schema_version")
        decision.allowed = False
        decision.status = STATUS_REQUIRED_BLOCKED if mode == GateMode.REQUIRED else STATUS_SHADOW_WOULD_BLOCK
        return decision
    if envelope.get("protocol_version") != CP4_GATE_PROTOCOL_VERSION:
        decision.reason_codes.append("protocol_version not allowed")
        decision.blockers.append("unsupported_protocol_version")
        decision.allowed = False
        decision.status = STATUS_REQUIRED_BLOCKED if mode == GateMode.REQUIRED else STATUS_SHADOW_WOULD_BLOCK
        return decision
    if envelope.get("signature_algorithm") != verifier.algorithm():
        decision.reason_codes.append("signature_algorithm does not match verifier")
        decision.blockers.append("signature_algorithm_mismatch")
        decision.allowed = False
        decision.status = STATUS_REQUIRED_BLOCKED if mode == GateMode.REQUIRED else STATUS_SHADOW_WOULD_BLOCK
        return decision
    if envelope.get("signature_key_id") != verifier.key_id():
        decision.reason_codes.append("signature_key_id does not match verifier")
        decision.blockers.append("signature_key_id_mismatch")
        decision.allowed = False
        decision.status = STATUS_REQUIRED_BLOCKED if mode == GateMode.REQUIRED else STATUS_SHADOW_WOULD_BLOCK
        return decision

    mv = str(envelope.get("manifest_version", ""))
    cv = str(envelope.get("council_version", ""))
    if mv not in ALLOWED_MANIFEST_VERSIONS:
        decision.reason_codes.append(f"manifest_version {mv!r} not allowed")
        decision.blockers.append("unsupported_manifest_version")
        decision.allowed = False
        decision.status = STATUS_REQUIRED_BLOCKED if mode == GateMode.REQUIRED else STATUS_SHADOW_WOULD_BLOCK
        return decision
    if cv not in ALLOWED_COUNCIL_VERSIONS:
        decision.reason_codes.append(f"council_version {cv!r} not allowed")
        decision.blockers.append("unsupported_council_version")
        decision.allowed = False
        decision.status = STATUS_REQUIRED_BLOCKED if mode == GateMode.REQUIRED else STATUS_SHADOW_WOULD_BLOCK
        return decision

    # 6. fact_id/fact_hash match expected fact_packet if provided
    if fact_packet.get("fact_hash") != compute_fact_hash(fact_packet):
        decision.reason_codes.append("fact_packet hash is invalid")
        decision.blockers.append("invalid_fact_packet_hash")
        decision.status = STATUS_REQUIRED_BLOCKED if mode == GateMode.REQUIRED else STATUS_SHADOW_WOULD_BLOCK
        return decision
    if fact_packet is not None:
        expected_fact_id = str(fact_packet.get("fact_id", ""))
        expected_fact_hash = str(fact_packet.get("fact_hash", ""))
        if envelope.get("fact_id") != expected_fact_id:
            decision.reason_codes.append(f"fact_id mismatch: expected {expected_fact_id}, got {envelope.get('fact_id')}")
            decision.blockers.append("fact_id_mismatch")
            decision.allowed = False
            decision.status = STATUS_REQUIRED_BLOCKED if mode == GateMode.REQUIRED else STATUS_SHADOW_WOULD_BLOCK
            return decision
        if envelope.get("fact_hash") != expected_fact_hash:
            decision.reason_codes.append("fact_hash mismatch")
            decision.blockers.append("fact_hash_mismatch")
            decision.allowed = False
            decision.status = STATUS_REQUIRED_BLOCKED if mode == GateMode.REQUIRED else STATUS_SHADOW_WOULD_BLOCK
            return decision
        for scope_field in ("run_id", "session_id", "cycle_id"):
            if envelope.get(scope_field) != fact_packet.get(scope_field):
                decision.reason_codes.append(f"{scope_field} mismatch")
                decision.blockers.append(f"{scope_field}_mismatch")
                decision.allowed = False
                decision.status = STATUS_REQUIRED_BLOCKED if mode == GateMode.REQUIRED else STATUS_SHADOW_WOULD_BLOCK
                return decision

        if envelope.get("final30_lock_id") != fact_packet.get("final30_lock_id"):
            decision.reason_codes.append("final30_lock_id mismatch")
            decision.blockers.append("final30_lock_id_mismatch")
            decision.status = STATUS_REQUIRED_BLOCKED if mode == GateMode.REQUIRED else STATUS_SHADOW_WOULD_BLOCK
            return decision

    # 7. candidate_id and symbol match if candidate provided
    if candidate is not None:
        expected_candidate_id = str(candidate.get("candidate_id", ""))
        expected_symbol = str(candidate.get("symbol", ""))
        if envelope.get("candidate_id") != expected_candidate_id:
            decision.reason_codes.append(f"candidate_id mismatch: expected {expected_candidate_id}, got {envelope.get('candidate_id')}")
            decision.blockers.append("candidate_id_mismatch")
            decision.allowed = False
            decision.status = STATUS_REQUIRED_BLOCKED if mode == GateMode.REQUIRED else STATUS_SHADOW_WOULD_BLOCK
            return decision

        binding_errors = _candidate_binding_errors(envelope, candidate)
        if binding_errors:
            decision.reason_codes.extend(binding_errors)
            decision.blockers.append("candidate_terms_mismatch")
            decision.status = STATUS_REQUIRED_BLOCKED if mode == GateMode.REQUIRED else STATUS_SHADOW_WOULD_BLOCK
            return decision
        safety_errors = _paper_safety_errors(candidate)
        if safety_errors:
            decision.reason_codes.extend(safety_errors)
            decision.blockers.append("unsafe_paper_flags")
            decision.status = STATUS_REQUIRED_BLOCKED if mode == GateMode.REQUIRED else STATUS_SHADOW_WOULD_BLOCK
            return decision
        if envelope.get("symbol") != expected_symbol:
            decision.reason_codes.append(f"symbol mismatch: expected {expected_symbol}, got {envelope.get('symbol')}")
            decision.blockers.append("symbol_mismatch")
            decision.allowed = False
            decision.status = STATUS_REQUIRED_BLOCKED if mode == GateMode.REQUIRED else STATUS_SHADOW_WOULD_BLOCK
            return decision

    # 8. Symbol must be in Final30
    packet_final30 = fact_packet.get("final30_symbols")
    if not isinstance(packet_final30, list) or final30_symbols != packet_final30:
        decision.reason_codes.append("Final30 context does not match signed fact packet")
        decision.blockers.append("final30_context_mismatch")
        decision.status = STATUS_REQUIRED_BLOCKED if mode == GateMode.REQUIRED else STATUS_SHADOW_WOULD_BLOCK
        return decision
    if envelope.get("symbol") and final30_symbols is not None:
        symbol = str(envelope.get("symbol", ""))
        if symbol not in final30_symbols:
            decision.reason_codes.append(f"symbol {symbol} is not in Final30: {final30_symbols}")
            decision.blockers.append("symbol_not_in_final30")
            decision.allowed = False
            decision.status = STATUS_REQUIRED_BLOCKED if mode == GateMode.REQUIRED else STATUS_SHADOW_WOULD_BLOCK
            return decision

    # 9. issued_at/expires_at valid
    now = datetime.now(IST)
    issued = _parse_ist(str(envelope.get("verdict_issued_at_ist", "")))
    expires = _parse_ist(str(envelope.get("verdict_expires_at_ist", "")))
    if issued is None:
        decision.reason_codes.append("invalid verdict_issued_at_ist")
        decision.blockers.append("invalid_issued_at")
        decision.allowed = False
        decision.status = STATUS_REQUIRED_BLOCKED if mode == GateMode.REQUIRED else STATUS_SHADOW_WOULD_BLOCK
        return decision
    if expires is None:
        decision.reason_codes.append("invalid verdict_expires_at_ist")
        decision.blockers.append("invalid_expires_at")
        decision.allowed = False
        decision.status = STATUS_REQUIRED_BLOCKED if mode == GateMode.REQUIRED else STATUS_SHADOW_WOULD_BLOCK
        return decision
    if expires <= issued:
        decision.reason_codes.append("verdict expiry must be after issuance")
        decision.blockers.append("expiry_before_issuance")
        decision.allowed = False
        decision.status = STATUS_REQUIRED_BLOCKED if mode == GateMode.REQUIRED else STATUS_SHADOW_WOULD_BLOCK
        return decision
    if now < issued:
        decision.reason_codes.append("verdict not yet valid (issued_at in future)")
        decision.blockers.append("not_yet_valid")
        decision.allowed = False
        decision.status = STATUS_REQUIRED_BLOCKED if mode == GateMode.REQUIRED else STATUS_SHADOW_WOULD_BLOCK
        return decision
    if now > expires:
        decision.reason_codes.append("verdict expired")
        decision.blockers.append("verdict_expired")
        decision.allowed = False
        decision.status = STATUS_REQUIRED_BLOCKED if mode == GateMode.REQUIRED else STATUS_SHADOW_WOULD_BLOCK
        return decision

    # 10. Nonce integrity check
    nonce_valid, nonce_reasons = _validate_nonce_integrity(envelope, ledger, ENTRY_GATE_SCOPE)
    if not nonce_valid:
        decision.reason_codes.extend(nonce_reasons)
        decision.blockers.append("nonce_invalid")
        decision.allowed = False
        decision.status = STATUS_REQUIRED_BLOCKED if mode == GateMode.REQUIRED else STATUS_SHADOW_WOULD_BLOCK
        return decision

    # 11. Signed payload hash matches canonical payload
    expected_signed_hash = compute_signing_hash(envelope)
    declared_hash = str(envelope.get("signed_payload_hash", ""))
    if declared_hash != expected_signed_hash:
        decision.reason_codes.append(f"signed_payload_hash mismatch: declared {declared_hash}, computed {expected_signed_hash}")
        decision.blockers.append("signed_payload_hash_mismatch")
        decision.allowed = False
        decision.status = STATUS_REQUIRED_BLOCKED if mode == GateMode.REQUIRED else STATUS_SHADOW_WOULD_BLOCK
        return decision

    # 12. Signature verification
    sig = str(envelope.get("signature", ""))
    if not sig:
        decision.reason_codes.append("missing signature")
        decision.blockers.append("missing_signature")
        decision.allowed = False
        decision.status = STATUS_REQUIRED_BLOCKED if mode == GateMode.REQUIRED else STATUS_SHADOW_WOULD_BLOCK
        return decision
    if not verifier.verify(envelope, sig):
        decision.reason_codes.append("signature verification failed")
        decision.blockers.append("signature_verification_failed")
        decision.allowed = False
        decision.status = STATUS_REQUIRED_BLOCKED if mode == GateMode.REQUIRED else STATUS_SHADOW_WOULD_BLOCK
        return decision

    # 13. Vote hashes match
    agent_votes = envelope.get("agent_votes")
    declared_vote_hashes = envelope.get("agent_vote_hashes")
    if not isinstance(agent_votes, list) or not isinstance(declared_vote_hashes, list):
        decision.reason_codes.append("agent_votes and agent_vote_hashes must be lists")
        decision.blockers.append("invalid_vote_format")
        decision.allowed = False
        decision.status = STATUS_REQUIRED_BLOCKED if mode == GateMode.REQUIRED else STATUS_SHADOW_WOULD_BLOCK
        return decision
    if agent_votes or declared_vote_hashes:
        computed_hashes: list[str] = []
        for v in agent_votes:
            if not isinstance(v, dict):
                decision.reason_codes.append("agent vote must be an object")
                decision.blockers.append("invalid_vote_object")
                decision.allowed = False
                decision.status = STATUS_REQUIRED_BLOCKED if mode == GateMode.REQUIRED else STATUS_SHADOW_WOULD_BLOCK
                return decision
            core = {k: v[k] for k in ("agent_id", "vote", "confidence") if k in v}
            canonical = json.dumps(core, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)
            computed_hashes.append(hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16])
        if computed_hashes != declared_vote_hashes:
            decision.reason_codes.append("agent vote hashes mismatch")
            decision.blockers.append("vote_hashes_mismatch")
            decision.allowed = False
            decision.status = STATUS_REQUIRED_BLOCKED if mode == GateMode.REQUIRED else STATUS_SHADOW_WOULD_BLOCK
            return decision

    # 14. Legacy agents check
    legacy_warnings = _check_legacy_agents(envelope)
    if legacy_warnings:
        decision.warnings.extend(legacy_warnings)
        decision.legacy_agents_seen = True

    # 15. Agent quorum check
    quorum_blockers = _check_agent_quorum(envelope)
    if quorum_blockers:
        decision.reason_codes.extend(quorum_blockers)
        decision.blockers.extend(quorum_blockers)
        decision.allowed = False
        decision.status = STATUS_REQUIRED_BLOCKED if mode == GateMode.REQUIRED else STATUS_SHADOW_WOULD_BLOCK
        return decision

    canonical = cp2_canonical_agent_ids()
    for vote in agent_votes:
        if vote.get("shadow_only") is not True or vote.get("action_effect") != "NONE":
            decision.reason_codes.append("every agent vote must be strict shadow-only with no action effect")
            decision.blockers.append("unsafe_agent_vote")
            decision.status = STATUS_REQUIRED_BLOCKED if mode == GateMode.REQUIRED else STATUS_SHADOW_WOULD_BLOCK
            return decision
    for field in ("blocking_agents", "veto_agents"):
        members = envelope.get(field, [])
        if not isinstance(members, list) or any(member not in canonical for member in members):
            decision.reason_codes.append(f"{field} contains a non-canonical agent")
            decision.blockers.append("noncanonical_quorum")
            decision.status = STATUS_REQUIRED_BLOCKED if mode == GateMode.REQUIRED else STATUS_SHADOW_WOULD_BLOCK
            return decision

    # 16. Consume nonce only in REQUIRED mode after all checks pass
    if mode == GateMode.REQUIRED:
        consumed = ledger.consume_nonce(decision.nonce_hash)
        if not consumed:
            decision.reason_codes.append("nonce already consumed (double-consume attempt)")
            decision.blockers.append("nonce_already_consumed")
            decision.allowed = False
            decision.status = STATUS_REQUIRED_BLOCKED
            return decision
        decision.consumed_nonce = True
        decision.allowed = True
        decision.status = STATUS_REQUIRED_ALLOWED
    else:
        decision.consumed_nonce = False
        decision.allowed = True
        decision.status = STATUS_SHADOW_WOULD_ALLOW

    return decision
