#!/usr/bin/env python3
"""
CP2 — Paperclip Agent OS Shadow Mode (CP3-compatible)

Run once and exit. No Dhan calls. No runtime start. No DB mutation.

Usage:
    python scripts/paperclip_shadow_once.py --fixture
    python scripts/paperclip_shadow_once.py --fixture --json
    python scripts/paperclip_shadow_once.py --fixture --sign-fixture
    python scripts/paperclip_shadow_once.py --fixture --sign-fixture --protocol-json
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

from app.paperclip_agent_os import (
    CP2_CANONICAL_AGENTS,
    CP2_COUNCIL_SIZE,
    legacy_agents_ignored_note,
)
from app.fixture_state import fixture_cli_state_context
from app.paperclip_fact_packet import build_fixture_fact_packet
from app.paperclip_shadow_council import create_shadow_votes, compute_votes_hash
from app.paperclip_shadow_verdict import aggregate_verdict
from app.paperclip_shadow_store import (
    write_fact_packet,
    write_votes,
    write_verdict,
    write_report,
    write_signed_verdict,
    write_validation_result,
)
from app.paperclip_signature import FixtureHmacSigner, FixtureHmacVerifier
from app.paperclip_nonce_ledger import NonceLedger
from app.paperclip_verdict_protocol import build_signed_verdict
from app.paperclip_verdict_validator import validate_signed_verdict


def _print_report(
    fact_packet: dict[str, Any],
    votes: list[dict[str, Any]],
    verdict: dict[str, Any],
) -> None:
    print("=" * 72)
    print("CP2 — PAPERCLIP AGENT OS SHADOW MODE")
    print("=" * 72)
    print("Status: SHADOW_ONLY | NO_ORDER_PATH_CHANGE | NO_DB_MUTATION")
    print(f"Council: {CP2_COUNCIL_SIZE} canonical agents")
    print(f"Legacy Paperclip DB agents: IGNORED_FOR_RUNTIME_AUTHORITY")
    print()
    print("--- Fact Packet ---")
    print(f"  fact_id:   {fact_packet.get('fact_id', 'N/A')}")
    print(f"  fact_hash: {fact_packet.get('fact_hash', 'N/A')}")
    print(f"  source:    {fact_packet.get('source', 'N/A')}")
    print(f"  phase:     {fact_packet.get('market_phase', 'N/A')}")
    print(f"  symbols:   {len(fact_packet.get('final30_symbols', []))}")
    print(f"  scope:     {fact_packet.get('allowed_action_scope', [])}")
    print()
    print("--- Shadow Council Votes ---")
    print(f"  Total votes: {len(votes)}")
    print(f"  Votes hash:  {compute_votes_hash(votes)}")
    print()
    from app.paperclip_shadow_council import VOTE_APPROVE, VOTE_REJECT, VOTE_VETO, VOTE_ABSTAIN, VOTE_REPORT
    counts = {VOTE_APPROVE: 0, VOTE_REJECT: 0, VOTE_VETO: 0, VOTE_ABSTAIN: 0, VOTE_REPORT: 0}
    for v in votes:
        vt = v.get("vote", VOTE_ABSTAIN)
        if vt in counts:
            counts[vt] += 1
    print(f"  APPROVE: {counts[VOTE_APPROVE]}  REJECT: {counts[VOTE_REJECT]}  VETO: {counts[VOTE_VETO]}  ABSTAIN: {counts[VOTE_ABSTAIN]}  REPORT: {counts[VOTE_REPORT]}")
    print()
    for v in votes:
        blockers = v.get("blockers", [])
        warnings = v.get("warnings", [])
        marker = ""
        if v["vote"] == VOTE_VETO:
            marker = " !!! VETO"
        elif v["vote"] == VOTE_REJECT:
            marker = " ! REJECT"
        elif v["vote"] == VOTE_APPROVE:
            marker = " APPROVE"
        elif v["vote"] == VOTE_REPORT:
            marker = " REPORT"
        else:
            marker = f" {v['vote']}"
        print(f"  [{v['agent_id']}]{marker}  confidence={v.get('confidence', 0):.2f}")
        if warnings:
            print(f"       warnings: {warnings}")
        if blockers:
            print(f"       blockers: {blockers}")
    print()
    print("--- Shadow Verdict ---")
    print(f"  action:        {verdict.get('action', 'UNKNOWN')}")
    print(f"  verdict_id:    {verdict.get('verdict_id', 'N/A')}")
    print(f"  veto_agents:   {verdict.get('veto_agents', [])}")
    print(f"  blocking:      {verdict.get('blocking_agents', [])}")
    print(f"  quorum met:    {verdict.get('quorum_result', {}).get('quorum_met', False)}")
    print(f"  action_effect: {verdict.get('action_effect', 'N/A')}")
    print(f"  shadow_only:   {verdict.get('shadow_only', False)}")
    print()
    print("--- Legacy 41 Agent Handling ---")
    print(f"  {legacy_agents_ignored_note()}")
    print()
    print("--- Safety Statement ---")
    print("  CP2_SHADOW_ONLY")
    print("  NO_ORDER_PATH_CHANGE")
    print("  NO_DB_MUTATION")
    print("  LEGACY_41_AGENTS_IGNORED_FOR_AUTHORITY")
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


def _build_json_report(
    fact_packet: dict[str, Any],
    votes: list[dict[str, Any]],
    verdict: dict[str, Any],
) -> dict[str, Any]:
    return {
        "cp2_version": "2.0.0",
        "status": "CP2_SHADOW_ONLY_READY",
        "mode": "SHADOW_ONLY",
        "fact_packet": {
            "fact_id": fact_packet.get("fact_id"),
            "fact_hash": fact_packet.get("fact_hash"),
            "source": fact_packet.get("source"),
            "market_phase": fact_packet.get("market_phase"),
            "symbols_count": len(fact_packet.get("final30_symbols", [])),
        },
        "shadow_council": {
            "total_agents": CP2_COUNCIL_SIZE,
            "votes_count": len(votes),
            "votes_hash": compute_votes_hash(votes),
            "agent_names": [a["agent_name"] for a in CP2_CANONICAL_AGENTS],
        },
        "shadow_verdict": {
            "action": verdict.get("action"),
            "verdict_id": verdict.get("verdict_id"),
            "veto_agents": verdict.get("veto_agents", []),
            "blocking_agents": verdict.get("blocking_agents", []),
            "quorum_met": verdict.get("quorum_result", {}).get("quorum_met"),
            "action_effect": verdict.get("action_effect"),
            "shadow_only": verdict.get("shadow_only"),
        },
        "legacy_41_handling": {
            "status": "IGNORED_FOR_RUNTIME_AUTHORITY",
            "note": legacy_agents_ignored_note(),
        },
        "safety": {
            "cp2_shadow_only": True,
            "no_order_path_change": True,
            "no_db_mutation": True,
            "legacy_41_agents_ignored": True,
            "no_env_read": True,
            "no_credentials_printed": True,
            "no_dhan_calls": True,
            "no_runtime_started": True,
            "no_trading_logic_changed": True,
        },
    }


def _main() -> None:
    parser = argparse.ArgumentParser(description="CP2 Paperclip Agent OS Shadow Once (CP3-compatible)")
    parser.add_argument("--fixture", action="store_true", help="Use synthetic fixture data")
    parser.add_argument("--state-root", help="External isolated root for fixture artifacts")
    parser.add_argument("--json", action="store_true", help="Output JSON report")
    parser.add_argument("--sign-fixture", action="store_true", help="Sign verdict with CP3 fixture protocol")
    parser.add_argument("--protocol-json", action="store_true", help="Output CP3 protocol JSON")
    args = parser.parse_args()

    fact_packet = build_fixture_fact_packet()
    votes = create_shadow_votes(fact_packet)
    verdict = aggregate_verdict(fact_packet, votes)

    write_fact_packet(fact_packet)
    write_votes(votes)
    write_verdict(verdict)

    signed = None
    validation = None

    if args.sign_fixture:
        signer = FixtureHmacSigner()
        verifier = FixtureHmacVerifier()
        ledger = NonceLedger()
        signed = build_signed_verdict(verdict, fact_packet, signer=signer, ledger=ledger)
        validation = validate_signed_verdict(
            signed, verifier=verifier, ledger=ledger,
            expected_fact_packet=fact_packet,
        )
        write_signed_verdict(signed)
        write_validation_result(validation.to_dict())

    report = _build_json_report(fact_packet, votes, verdict)
    write_report(report)

    if args.protocol_json and signed is not None:
        proto_report = {
            "cp2_status": "CP2_SHADOW_ONLY_READY",
            "cp3_protocol": {
                "signed_verdict": signed,
                "validation_result": validation.to_dict() if validation else None,
            },
        }
        print(json.dumps(proto_report, indent=2, default=str))
    elif args.json:
        print(json.dumps(report, indent=2, default=str))
    else:
        if args.sign_fixture and signed is not None and validation is not None:
            print("--- CP3 Fixture Signature ---")
            print(f"  Signed:        {signed.get('signed_payload_hash', 'N/A')[:24]}...")
            print(f"  Signature:     {signed.get('signature', 'N/A')[:24]}...")
            print(f"  Nonce hash:    {signed.get('nonce_hash', 'N/A')[:16]}...")
            print(f"  Validated:     {validation.valid}")
            print(f"  Status:        {validation.status}")
            print()
        _print_report(fact_packet, votes, verdict)


def main() -> None:
    with fixture_cli_state_context(
        sys.argv[1:],
        purpose="CP2 shadow fixture artifacts",
        fixture_required=True,
    ):
        _main()


if __name__ == "__main__":
    main()
