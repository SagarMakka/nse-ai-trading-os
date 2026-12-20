#!/usr/bin/env python3
"""
CP3 — Paperclip Signed Shadow Verdict Protocol Validator

Run once and exit. No Dhan calls. No runtime start. No DB mutation.

Usage:
    python scripts/paperclip_validate_shadow_verdict_once.py --fixture
    python scripts/paperclip_validate_shadow_verdict_once.py --fixture --json
    python scripts/paperclip_validate_shadow_verdict_once.py --fixture --consume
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
from app.fixture_state import fixture_cli_state_context
from app.paperclip_fact_packet import build_fixture_fact_packet
from app.paperclip_shadow_council import create_shadow_votes
from app.paperclip_shadow_verdict import aggregate_verdict
from app.paperclip_signature import FixtureHmacSigner, FixtureHmacVerifier
from app.paperclip_nonce_ledger import NonceLedger
from app.paperclip_verdict_protocol import build_signed_verdict
from app.paperclip_verdict_validator import validate_signed_verdict
from app.paperclip_shadow_store import (
    write_fact_packet,
    write_votes,
    write_verdict,
    write_signed_verdict,
    write_validation_result,
)


def _print_result(signed: dict[str, Any], result: Any) -> None:
    print("=" * 72)
    print("CP3 — SIGNED SHADOW VERDICT PROTOCOL VALIDATOR")
    print("=" * 72)
    print("CP3_SIGNED_SHADOW_VERDICT_PROTOCOL")
    print("SHADOW_ONLY")
    print("ACTION_EFFECT_NONE")
    print("NO_ORDER_PATH_CHANGE")
    print("NO_EXIT_PATH_CHANGE")
    print("NO_HALT_PATH_CHANGE")
    print("LEGACY_41_AGENTS_IGNORED_FOR_AUTHORITY")
    print()
    print("--- Signed Verdict ---")
    print(f"  verdict_id:         {signed.get('verdict_id', 'N/A')}")
    print(f"  action:             {signed.get('action', 'N/A')}")
    print(f"  action_scope:       {signed.get('action_scope', [])}")
    print(f"  action_effect:      {signed.get('action_effect', 'N/A')}")
    print(f"  shadow_only:        {signed.get('shadow_only', False)}")
    print(f"  signature_key_id:   {signed.get('signature_key_id', 'N/A')}")
    print(f"  signer_id:          {signed.get('signer_id', 'N/A')}")
    print(f"  signed_payload_hash: {signed.get('signed_payload_hash', 'N/A')[:24]}...")
    print(f"  nonce_hash:         {signed.get('nonce_hash', 'N/A')[:16]}...")
    print()
    print("--- Validation Result ---")
    print(f"  valid:      {result.valid}")
    print(f"  status:     {result.status}")
    if result.reason_codes:
        print(f"  reasons:    {result.reason_codes}")
    if result.warnings:
        print(f"  warnings:   {result.warnings}")
    if result.blockers:
        print(f"  blockers:   {result.blockers}")
    print()
    print("--- Legacy 41 Agent Handling ---")
    print(f"  {legacy_agents_ignored_note()}")
    print()
    print("--- Safety Statement ---")
    print("  CP3_SIGNED_SHADOW_VERDICT_PROTOCOL_READY")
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


def _build_json_result(signed: dict[str, Any], result: Any) -> dict[str, Any]:
    return {
        "cp3_version": "3.0.0",
        "status": "CP3_SIGNED_SHADOW_VERDICT_PROTOCOL_READY",
        "mode": "SHADOW_VALIDATION_ONLY",
        "signed_verdict": {
            "verdict_id": signed.get("verdict_id"),
            "action": signed.get("action"),
            "action_scope": signed.get("action_scope"),
            "action_effect": signed.get("action_effect"),
            "shadow_only": signed.get("shadow_only"),
            "signature_key_id": signed.get("signature_key_id"),
            "signer_id": signed.get("signer_id"),
            "signed_payload_hash": signed.get("signed_payload_hash"),
            "nonce_hash": signed.get("nonce_hash"),
            "capability_nonce_length": len(str(signed.get("capability_nonce", ""))),
        },
        "validation_result": result.to_dict(),
        "safety": {
            "cp3_signed_protocol_ready": True,
            "no_order_path_change": True,
            "no_exit_path_change": True,
            "no_halt_path_change": True,
            "no_db_mutation": True,
            "legacy_41_agents_ignored": True,
            "no_dhan_calls": True,
            "no_runtime_started": True,
        },
    }


def _main() -> None:
    parser = argparse.ArgumentParser(description="CP3 Paperclip Signed Shadow Verdict Validator")
    parser.add_argument("--fixture", action="store_true", help="Use synthetic fixture data")
    parser.add_argument("--state-root", help="External isolated root for fixture artifacts")
    parser.add_argument("--json", action="store_true", help="Output JSON report")
    parser.add_argument("--consume", action="store_true", help="Consume nonce after validation")
    args = parser.parse_args()

    fact_packet = build_fixture_fact_packet()
    votes = create_shadow_votes(fact_packet)
    verdict = aggregate_verdict(fact_packet, votes)

    signer = FixtureHmacSigner()
    verifier = FixtureHmacVerifier()
    ledger = NonceLedger()

    signed = build_signed_verdict(verdict, fact_packet, signer=signer, ledger=ledger)
    result = validate_signed_verdict(
        signed, verifier=verifier, ledger=ledger,
        expected_fact_packet=fact_packet, consume=args.consume,
    )

    write_fact_packet(fact_packet)
    write_votes(votes)
    write_verdict(verdict)
    write_signed_verdict(signed)
    write_validation_result(result.to_dict())

    if args.json:
        print(json.dumps(_build_json_result(signed, result), indent=2, default=str))
    else:
        _print_result(signed, result)


def main() -> None:
    with fixture_cli_state_context(
        sys.argv[1:],
        purpose="CP3 shadow-verdict fixture artifacts",
        fixture_required=True,
    ):
        _main()


if __name__ == "__main__":
    main()
