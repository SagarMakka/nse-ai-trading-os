#!/usr/bin/env python3
"""
CP4 — Paperclip Entry Gate Enforcement Foundation

Run once and exit. No Dhan calls. No runtime start. No DB mutation.

Usage:
    python scripts/paperclip_entry_gate_check_once.py --fixture
    python scripts/paperclip_entry_gate_check_once.py --fixture --json
    python scripts/paperclip_entry_gate_check_once.py --fixture --mode SHADOW_VALIDATE
    python scripts/paperclip_entry_gate_check_once.py --fixture --mode REQUIRED
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.paperclip_agent_os import CP2_COUNCIL_SIZE, legacy_agents_ignored_note
from app.paperclip_entry_verdict import (
    build_fixture_candidate,
    build_entry_verdict_from_shadow,
    ENTRY_ACTION_SCOPE,
    ENTRY_ACTION_EFFECT_ALLOW,
)
from app.paperclip_entry_gate import (
    GateMode,
    DEFAULT_GATE_MODE,
    check_entry_gate,
    GateDecision,
)
from app.paperclip_entry_gate_store import (
    write_gate_check,
    write_gate_decision,
)
from app.fixture_state import fixture_cli_state_context
from app.paperclip_fact_packet import build_fixture_fact_packet, compute_fact_hash
from app.paperclip_shadow_council import create_shadow_votes
from app.paperclip_shadow_verdict import aggregate_verdict
from app.paperclip_signature import FixtureHmacSigner, FixtureHmacVerifier
from app.paperclip_nonce_ledger import NonceLedger
from app.paperclip_verdict_protocol import build_signed_verdict


def _build_fixture_signed_entry_verdict(
    seed: str = "cp4-fixture-001",
    candidate: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], NonceLedger]:
    fact_packet = build_fixture_fact_packet(seed)
    fact_packet["allowed_action_scope"] = list(ENTRY_ACTION_SCOPE)
    fact_packet["fact_hash"] = compute_fact_hash(fact_packet)
    votes = create_shadow_votes(fact_packet)
    verdict = aggregate_verdict(fact_packet, votes)
    verdict["action"] = "ENTER_SHADOW"
    verdict["action_effect"] = "NONE"

    if candidate is None:
        candidate = build_fixture_candidate()

    candidate["fact_id"] = fact_packet["fact_id"]
    candidate["fact_hash"] = fact_packet["fact_hash"]
    candidate["run_id"] = fact_packet["run_id"]
    candidate["session_id"] = fact_packet["session_id"]
    candidate["cycle_id"] = fact_packet["cycle_id"]
    candidate["final30_lock_id"] = fact_packet["final30_lock_id"]

    entry_verdict = build_entry_verdict_from_shadow(verdict, candidate)
    for field in (
        "candidate_id", "symbol", "strategy_id", "direction",
        "entry_price_reference", "quantity", "stop_loss", "target",
    ):
        verdict[field] = entry_verdict.get(field)
    verdict["action_effect"] = entry_verdict.get("action_effect", ENTRY_ACTION_EFFECT_ALLOW)
    verdict["action_scope"] = list(ENTRY_ACTION_SCOPE)

    signer = FixtureHmacSigner()
    ledger = NonceLedger()
    signed = build_signed_verdict(verdict, fact_packet, signer=signer, ledger=ledger)
    return signed, fact_packet, candidate, ledger


def _validate_fixture(
    mode: GateMode,
    candidate: dict[str, Any] | None = None,
) -> tuple[GateDecision, dict[str, Any], dict[str, Any], dict[str, Any]]:
    signed, fact_packet, cand, ledger = _build_fixture_signed_entry_verdict(candidate=candidate)
    if mode == GateMode.DISABLED:
        nonce_hash_before = str(signed.get("nonce_hash", ""))
        decision = check_entry_gate(
            signed, fact_packet=fact_packet, candidate=cand,
            final30_symbols=fact_packet.get("final30_symbols", []),
            mode=mode,
        )
        decision.consumed_nonce = ledger.is_consumed(nonce_hash_before)
    else:
        verifier = FixtureHmacVerifier()
        decision = check_entry_gate(
            signed, fact_packet=fact_packet, candidate=cand,
            final30_symbols=fact_packet.get("final30_symbols", []),
            mode=mode, verifier=verifier, ledger=ledger,
        )
    return decision, signed, fact_packet, cand


def _print_result(
    decision: GateDecision,
    signed: dict[str, Any],
    fact_packet: dict[str, Any],
    candidate: dict[str, Any],
) -> None:
    print("=" * 72)
    print("CP4 — PAPERCLIP ENTRY GATE FOUNDATION")
    print("=" * 72)
    print("CP4_ENTRY_GATE_FOUNDATION")
    print("NO_ORDER_EXECUTION")
    print("NO_EXIT_EXECUTION")
    print("NO_HALT_EXECUTION")
    print("PAPER_ONLY")
    print("LEGACY_41_IGNORED_FOR_AUTHORITY")
    print()
    print("--- Entry Gate Decision ---")
    print(f"  allowed:            {decision.allowed}")
    print(f"  mode:               {decision.mode}")
    print(f"  status:             {decision.status}")
    if decision.reason_codes:
        print(f"  reason_codes:       {decision.reason_codes}")
    if decision.warnings:
        print(f"  warnings:           {decision.warnings}")
    if decision.blockers:
        print(f"  blockers:           {decision.blockers}")
    print(f"  verdict_id:         {decision.verdict_id}")
    print(f"  fact_id:            {decision.fact_id}")
    print(f"  fact_hash:          {decision.fact_hash}")
    print(f"  candidate_id:       {decision.candidate_id}")
    print(f"  symbol:             {decision.symbol}")
    print(f"  nonce_hash:         {decision.nonce_hash[:16] if decision.nonce_hash else 'N/A'}...")
    print(f"  consumed_nonce:     {decision.consumed_nonce}")
    print(f"  legacy_agents_seen: {decision.legacy_agents_seen}")
    print(f"  action_effect:      {decision.action_effect}")
    print(f"  runtime_authority:  {decision.runtime_authority_enabled}")
    print()
    print("--- Signed Verdict ---")
    print(f"  verdict_id:         {signed.get('verdict_id', 'N/A')}")
    print(f"  action:             {signed.get('action', 'N/A')}")
    print(f"  action_scope:       {signed.get('action_scope', [])}")
    print(f"  action_effect:      {signed.get('action_effect', 'N/A')}")
    print(f"  shadow_only:        {signed.get('shadow_only', False)}")
    print(f"  candidate_id:       {signed.get('candidate_id', 'N/A')}")
    print(f"  symbol:             {signed.get('symbol', 'N/A')}")
    print(f"  nonce_hash:         {signed.get('nonce_hash', 'N/A')[:16] if signed.get('nonce_hash') else 'N/A'}...")
    print()
    print("--- Candidate ---")
    print(f"  candidate_id:       {candidate.get('candidate_id', 'N/A')}")
    print(f"  symbol:             {candidate.get('symbol', 'N/A')}")
    print(f"  strategy_id:        {candidate.get('strategy_id', 'N/A')}")
    print(f"  direction:          {candidate.get('direction', 'N/A')}")
    print(f"  entry_price:        {candidate.get('entry_price_reference', 'N/A')}")
    print(f"  quantity:           {candidate.get('quantity', 'N/A')}")
    print()
    print("--- Legacy 41 Agent Handling ---")
    print(f"  {legacy_agents_ignored_note()}")
    print()
    print("--- Safety Statement ---")
    print("  CP4_ENTRY_GATE_FOUNDATION_READY")
    print("  No .env was read")
    print("  No credentials were printed")
    print("  No Paperclip DB was mutated")
    print("  No Paperclip service was started or stopped")
    print("  No runtime session was started or stopped")
    print("  No Dhan calls were made")
    print("  No trading logic was changed")
    print("  No paper_broker/risk_engine/agent_bridge was changed")
    print("  No live trading path was changed")
    print("  No order was placed")
    print("  No exit was executed")
    print("  No halt was set")
    print()


def _build_json_result(
    decision: GateDecision,
    signed: dict[str, Any],
    candidate: dict[str, Any],
) -> dict[str, Any]:
    return {
        "cp4_version": "4.0.0",
        "status": "CP4_ENTRY_GATE_FOUNDATION_READY",
        "entry_gate_decision": decision.to_dict(),
        "signed_verdict": {
            "verdict_id": signed.get("verdict_id"),
            "action": signed.get("action"),
            "action_scope": signed.get("action_scope"),
            "action_effect": signed.get("action_effect"),
            "candidate_id": signed.get("candidate_id"),
            "symbol": signed.get("symbol"),
            "nonce_hash_len": len(str(signed.get("nonce_hash", ""))),
        },
        "candidate": {
            "candidate_id": candidate.get("candidate_id"),
            "symbol": candidate.get("symbol"),
            "strategy_id": candidate.get("strategy_id"),
            "direction": candidate.get("direction"),
            "entry_price_reference": candidate.get("entry_price_reference"),
            "quantity": candidate.get("quantity"),
        },
        "safety": {
            "cp4_entry_gate_foundation_ready": True,
            "no_order_execution": True,
            "no_exit_execution": True,
            "no_halt_execution": True,
            "paper_only": True,
            "legacy_41_ignored_for_authority": True,
            "no_dhan_calls": True,
            "no_runtime_started": True,
            "no_env_read": True,
            "no_db_mutation": True,
        },
    }


def _main() -> None:
    parser = argparse.ArgumentParser(description="CP4 Paperclip Entry Gate Foundation Check")
    parser.add_argument("--fixture", action="store_true", help="Use synthetic fixture data")
    parser.add_argument("--state-root", help="External isolated root for fixture artifacts")
    parser.add_argument("--json", action="store_true", help="Output JSON report")
    parser.add_argument(
        "--mode", type=str, default="DISABLED",
        choices=["DISABLED", "SHADOW_VALIDATE", "REQUIRED"],
        help="Entry gate mode (default: DISABLED)",
    )
    args = parser.parse_args()

    mode_str = args.mode.upper()
    if mode_str == "DISABLED":
        mode = GateMode.DISABLED
    elif mode_str == "SHADOW_VALIDATE":
        mode = GateMode.SHADOW_VALIDATE
    elif mode_str == "REQUIRED":
        mode = GateMode.REQUIRED
    else:
        mode = DEFAULT_GATE_MODE

    decision, signed, fact_packet, candidate = _validate_fixture(mode)

    write_gate_check({
        "gate_check_ts_ist": fact_packet.get("issued_at_ist", ""),
        "fact_id": fact_packet.get("fact_id", ""),
        "fact_hash": fact_packet.get("fact_hash", ""),
        "final30_symbols": fact_packet.get("final30_symbols", []),
    })
    write_gate_decision(decision.to_dict())

    if args.json:
        report = _build_json_result(decision, signed, candidate)
        print(json.dumps(report, indent=2, default=str))
    else:
        _print_result(decision, signed, fact_packet, candidate)


def main() -> None:
    with fixture_cli_state_context(
        sys.argv[1:],
        purpose="CP4 entry-gate fixture artifacts",
        fixture_required=True,
    ):
        _main()


if __name__ == "__main__":
    main()
