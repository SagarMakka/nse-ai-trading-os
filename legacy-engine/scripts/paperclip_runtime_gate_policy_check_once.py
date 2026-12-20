from __future__ import annotations

import json
import sys
from argparse import ArgumentParser, Namespace
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.fixture_state import fixture_cli_state_context
from app.paperclip_runtime_gate_policy import (
    RuntimeGatePolicyMode,
    resolve_runtime_gate_policy,
    RuntimeGatePolicyDecision,
    CP6_STATUS_DEFAULT_DISABLED,
    CP6_STATUS_RESOLVED_SHADOW,
    CP6_STATUS_RESOLVED_TEST_REQUIRED,
    CP6_STATUS_BLOCKED,
    CP6_POLICY_VERSION,
)
from app.paperclip_runtime_gate_audit import (
    write_runtime_gate_policy_decision,
    write_runtime_gate_policy_check,
)
from app.paperclip_fact_packet import build_fixture_fact_packet, compute_fact_hash
from app.paperclip_shadow_council import create_shadow_votes
from app.paperclip_shadow_verdict import aggregate_verdict
from app.paperclip_signature import FixtureHmacSigner
from app.paperclip_nonce_ledger import NonceLedger
from app.paperclip_verdict_protocol import build_signed_verdict
from app.paperclip_entry_verdict import build_entry_verdict_from_shadow, build_fixture_candidate, ENTRY_ACTION_SCOPE


def _build_fixture_context(mode: str, test_auth: bool = False) -> dict:
    seed = f"cp6-cli-fixture-{mode.lower()}"
    fact_packet = build_fixture_fact_packet(seed)
    fact_packet["allowed_action_scope"] = list(ENTRY_ACTION_SCOPE)
    fact_packet["fact_hash"] = compute_fact_hash(fact_packet)
    votes = create_shadow_votes(fact_packet)
    verdict = aggregate_verdict(fact_packet, votes)
    verdict["action"] = "ENTER_SHADOW"
    verdict["action_effect"] = "NONE"
    candidate = build_fixture_candidate()
    candidate["fact_id"] = fact_packet["fact_id"]
    candidate["fact_hash"] = fact_packet["fact_hash"]
    candidate["run_id"] = fact_packet["run_id"]
    candidate["session_id"] = fact_packet["session_id"]
    candidate["cycle_id"] = fact_packet["cycle_id"]
    candidate["final30_lock_id"] = fact_packet["final30_lock_id"]
    entry = build_entry_verdict_from_shadow(verdict, candidate)
    for field in ("candidate_id", "symbol", "strategy_id", "direction", "entry_price_reference", "quantity", "stop_loss", "target"):
        verdict[field] = entry.get(field)
    verdict["action_effect"] = "ALLOW_PAPER_ENTRY"
    verdict["action_scope"] = list(ENTRY_ACTION_SCOPE)
    signer = FixtureHmacSigner()
    ledger = NonceLedger()
    signed = build_signed_verdict(verdict, fact_packet, signer=signer, ledger=ledger)
    return {
        "candidate_record": {
            "candidate_id": candidate.get("candidate_id"),
            "symbol": candidate.get("symbol"),
            "strategy": candidate.get("strategy_id"),
            "direction": candidate.get("direction"),
            "entry_price": candidate.get("entry_price_reference"),
            "quantity": candidate.get("quantity"),
            "stop_loss": candidate.get("stop_loss"),
            "target": candidate.get("target"),
        },
        "run_id": fact_packet.get("run_id"),
        "session_id": fact_packet.get("session_id"),
        "cycle_id": fact_packet.get("cycle_id"),
        "fact_id": fact_packet.get("fact_id"),
        "fact_hash": fact_packet.get("fact_hash"),
        "final30_lock_id": fact_packet.get("final30_lock_id"),
        "final30_symbols": fact_packet.get("final30_symbols"),
        "verdict_envelope": signed,
        "fact_packet": fact_packet,
        "nonce_ledger_path": str(ledger._ledger_path),
        "trading_mode": "PAPER",
        "LIVE_NOT_ALLOWED": True,
        "live_order_enabled": False,
        "allow_live_trading": False,
        "real_broker_order_path_called": False,
        "credentials_printed": False,
    }


def _status_line(text: str) -> None:
    print(text)


def _run(args: Namespace) -> int:
    mode_str = str(args.mode).upper()
    try:
        policy_mode = RuntimeGatePolicyMode(mode_str)
    except ValueError:
        print(f"ERROR: unknown mode {mode_str!r}", file=sys.stderr)
        return 1

    context = _build_fixture_context(mode_str, args.test_authorized_required) if args.fixture else None

    decision = resolve_runtime_gate_policy(
        policy_mode,
        context=context,
        fixture_mode=args.fixture,
        test_authorized_required=args.test_authorized_required,
        dry_run=True,
    )

    if args.fixture:
        write_runtime_gate_policy_decision(decision)
        write_runtime_gate_policy_check(decision)
        decision.audit_written = True

    if args.json:
        print(json.dumps(decision.to_dict(), indent=2, ensure_ascii=False, default=str))
        return 0

    _status_line(f"Paperclip Runtime Gate Wiring Policy — CP6")
    _status_line(f"Policy version: {CP6_POLICY_VERSION}")
    _status_line(f"Requested mode: {mode_str}")
    _status_line(f"Effective bridge gate mode: {decision.effective_bridge_gate_mode}")
    _status_line(f"Status: {decision.status}")
    _status_line(f"Should supply gate_config: {decision.should_supply_gate_config}")
    _status_line(f"Allowed to wire: {decision.allowed_to_wire}")
    _status_line(f"Runtime authority enabled: {decision.runtime_authority_enabled}")
    _status_line(f"Production REQUIRED enabled: {decision.production_required_enabled}")
    _status_line(f"Candidate ID: {decision.candidate_id}")
    _status_line(f"Symbol: {decision.symbol}")
    _status_line(f"Fact ID: {decision.fact_id}")
    _status_line(f"Fact hash: {decision.fact_hash}")
    _status_line(f"Final30 lock ID: {decision.final30_lock_id}")
    _status_line(f"Dry-run: {decision.dry_run}")
    _status_line(f"Fixture mode: {decision.fixture_mode}")
    _status_line(f"Test authorized required: {decision.test_authorized_required}")
    _status_line(f"Blockers: {decision.blockers}")
    _status_line(f"Reason codes: {decision.reason_codes}")
    _status_line(f"Warnings: {decision.warnings}")
    _status_line("")
    _status_line("--- Safety summary ---")
    _status_line("CP6_RUNTIME_GATE_WIRING_POLICY")
    _status_line("DEFAULT_RUNTIME_AUTHORITY_DISABLED")
    _status_line("NO_ORDER_EXECUTION")
    _status_line("NO_EXIT_EXECUTION")
    _status_line("NO_HALT_EXECUTION")
    _status_line("NO_DHAN_CALLS")
    _status_line("NO_PAPERCLIP_DB_MUTATION")
    _status_line("LEGACY_41_IGNORED_FOR_AUTHORITY")
    return 0


def _main() -> int:
    parser = ArgumentParser(description="Paperclip Runtime Gate Wiring Policy Check (CP6, dry-run only)")
    parser.add_argument("--fixture", action="store_true", help="Use fixture context")
    parser.add_argument("--state-root", help="External isolated root for fixture artifacts")
    parser.add_argument("--json", action="store_true", help="Output JSON")
    parser.add_argument("--mode", default="DISABLED", help="Policy mode: DISABLED, SHADOW_VALIDATE, REQUIRED_TEST_ONLY")
    parser.add_argument("--test-authorized-required", action="store_true", help="Explicitly authorize REQUIRED_TEST_ONLY mode")
    args = parser.parse_args()
    try:
        return _run(args)
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


def main() -> int:
    with fixture_cli_state_context(
        sys.argv[1:],
        purpose="CP6 runtime-gate fixture artifacts",
    ):
        return _main()


if __name__ == "__main__":
    sys.exit(main())
