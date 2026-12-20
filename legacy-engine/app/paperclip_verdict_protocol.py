from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone, timedelta
from typing import Any

from app.paperclip_signature import (
    PaperclipSignatureProvider,
    FixtureHmacSigner,
    build_canonical_signing_payload,
    compute_signing_hash,
)
from app.paperclip_nonce_ledger import NonceLedger
from app.paperclip_agent_os import CP2_COUNCIL_SIZE

IST = timezone(timedelta(hours=5, minutes=30))
PROTOCOL_SCHEMA_VERSION = "1.0.0"
PROTOCOL_VERSION = "cp3-v1"
CP4_GATE_PROTOCOL_VERSION = "cp4-v1"
ENTRY_GATE_SCOPE = ["PAPER_ENTRY_GATE"]


def _ist_now() -> str:
    return datetime.now(IST).isoformat(timespec="seconds")


def _ist_future(minutes: int = 30) -> str:
    return (datetime.now(IST) + timedelta(minutes=minutes)).isoformat(timespec="seconds")


def _agent_vote_hashes(votes: list[dict[str, Any]]) -> list[str]:
    hashes: list[str] = []
    for v in votes:
        core = {k: v[k] for k in ("agent_id", "vote", "confidence") if k in v}
        canonical = json.dumps(core, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)
        hashes.append(hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16])
    return hashes


def _monotonic_sequence() -> int:
    return int(datetime.now(IST).timestamp() * 1000)


def build_signed_verdict(
    verdict: dict[str, Any],
    fact_packet: dict[str, Any],
    signer: PaperclipSignatureProvider | None = None,
    ledger: NonceLedger | None = None,
) -> dict[str, Any]:
    if signer is None:
        signer = FixtureHmacSigner()
    if ledger is None:
        ledger = NonceLedger()

    action_scope = list(fact_packet.get("allowed_action_scope", ["SHADOW_ONLY"]))
    protocol_version = (
        CP4_GATE_PROTOCOL_VERSION
        if action_scope == ENTRY_GATE_SCOPE
        else PROTOCOL_VERSION
    )

    nonce = ledger.issue_nonce(
        run_id=fact_packet.get("run_id", ""),
        session_id=fact_packet.get("session_id", ""),
        cycle_id=fact_packet.get("cycle_id", ""),
        fact_hash=fact_packet.get("fact_hash", ""),
        action_scope=action_scope,
    )

    agent_vote_hashes = _agent_vote_hashes(verdict.get("agent_votes", []))

    envelope: dict[str, Any] = {
        "protocol_schema_version": PROTOCOL_SCHEMA_VERSION,
        "protocol_version": protocol_version,
        "verdict_id": verdict.get("verdict_id", ""),
        "verdict_hash": verdict.get("verdict_hash", ""),
        "signed_payload_hash": "",
        "signature_algorithm": signer.algorithm(),
        "signature_key_id": signer.key_id(),
        "signature": "",
        "signer_id": signer.signer_id(),
        "manifest_version": verdict.get("manifest_version", "26"),
        "council_version": verdict.get("council_version", str(CP2_COUNCIL_SIZE)),
        "fact_id": verdict.get("fact_id", ""),
        "fact_hash": verdict.get("fact_hash", ""),
        "final30_lock_id": fact_packet.get("final30_lock_id", ""),
        "run_id": verdict.get("run_id", ""),
        "session_id": verdict.get("session_id", ""),
        "cycle_id": verdict.get("cycle_id", ""),
        "candidate_id": verdict.get("candidate_id", ""),
        "symbol": verdict.get("symbol", ""),
        "strategy_id": verdict.get("strategy_id", ""),
        "direction": verdict.get("direction", ""),
        "entry_price_reference": verdict.get("entry_price_reference", 0.0),
        "quantity": verdict.get("quantity", 0),
        "stop_loss": verdict.get("stop_loss", 0.0),
        "target": verdict.get("target", 0.0),
        "action": verdict.get("action", "REPORT_ONLY"),
        "action_scope": action_scope,
        "action_effect": verdict.get("action_effect", "NONE"),
        "shadow_only": verdict.get("shadow_only", True),
        "capability_nonce": nonce["raw_nonce"],
        "nonce_hash": nonce["nonce_hash"],
        "nonce_issued_at_ist": nonce["issued_at_ist"],
        "nonce_expires_at_ist": nonce["expires_at_ist"],
        "verdict_issued_at_ist": verdict.get("issued_at_ist", _ist_now()),
        "verdict_expires_at_ist": verdict.get("expires_at_ist", _ist_future(30)),
        "monotonic_sequence": _monotonic_sequence(),
        "agent_vote_hashes": agent_vote_hashes,
        "quorum_result": verdict.get("quorum_result", {}),
        "blocking_agents": verdict.get("blocking_agents", []),
        "veto_agents": verdict.get("veto_agents", []),
        "warnings": verdict.get("warnings", []),
        "blockers": verdict.get("blockers", []),
        "agent_votes": verdict.get("agent_votes", []),
    }

    envelope["signed_payload_hash"] = compute_signing_hash(envelope)
    envelope["signature"] = signer.sign(envelope)
    return envelope


def extract_signing_payload(envelope: dict[str, Any]) -> dict[str, Any]:
    return {
        k: v
        for k, v in envelope.items()
        if k not in ("signature", "signed_payload_hash")
    }
