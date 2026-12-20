from __future__ import annotations

import json
import sys
from argparse import ArgumentParser, Namespace
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.fixture_state import fixture_cli_state_context
from app.paperclip_shadow_runtime_wiring import (
    PaperclipShadowRuntimeSettings,
    ShadowRuntimeWiringDecision,
    ShadowRuntimeMode,
    resolve_shadow_runtime_gate_config,
    build_shadow_runtime_context,
    CP7_STATUS_DEFAULT_DISABLED,
    CP7_STATUS_RESOLVED_SHADOW,
    CP7_STATUS_WOULD_BLOCK,
    CP7_STATUS_EXCEPTION,
    CP7_POLICY_VERSION,
)
from app.paperclip_shadow_runtime_audit import (
    write_shadow_runtime_wiring_decision,
    write_shadow_runtime_gate_check,
)
from app.paperclip_fact_packet import build_fixture_fact_packet, compute_fact_hash
from app.paperclip_shadow_council import create_shadow_votes
from app.paperclip_shadow_verdict import aggregate_verdict
from app.paperclip_signature import FixtureHmacSigner
from app.paperclip_nonce_ledger import NonceLedger
from app.paperclip_verdict_protocol import build_signed_verdict
from app.paperclip_entry_verdict import build_entry_verdict_from_shadow, build_fixture_candidate, ENTRY_ACTION_SCOPE


def _build_fixture_context(mode: str, *, tamper_candidate: bool = False, unsafe_flags: bool = False) -> dict:
    seed = f"cp7-cli-fixture-{mode.lower()}"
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

    if tamper_candidate:
        signed["candidate_id"] = "TAMPERED-CANDIDATE-ID"
        signed["symbol"] = "TAMPERED-SYMBOL"

    ctx = {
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

    if unsafe_flags:
        ctx["live_order_enabled"] = True
        ctx["allow_live_trading"] = True
        ctx["credentials_printed"] = True

    return ctx


def _status_line(text: str) -> None:
    print(text)


def _run(args: Namespace) -> int:
    mode_str = str(args.mode).upper()
    if mode_str not in ("DISABLED", "SHADOW_VALIDATE"):
        print(f"ERROR: unknown mode {mode_str!r}", file=sys.stderr)
        return 1

    settings = PaperclipShadowRuntimeSettings(
        enabled=(mode_str == "SHADOW_VALIDATE"),
        mode=mode_str,
        source=("fixture" if args.fixture else "dry_run"),
        dry_run=True,
        runtime_authority_enabled=False,
        production_required_enabled=False,
        allow_required=False,
        allow_blocking=False,
    )

    context = None
    if args.fixture:
        context = _build_fixture_context(mode_str, tamper_candidate=args.tamper_candidate, unsafe_flags=args.unsafe_flags)

    decision = resolve_shadow_runtime_gate_config(settings, context=context)

    if args.fixture:
        try:
            write_shadow_runtime_wiring_decision(decision)
            write_shadow_runtime_gate_check(decision)
            decision.audit_written = True
        except Exception as exc:
            _status_line(f"WARNING: audit write failed: {exc}")

    if args.json:
        print(json.dumps(decision.to_dict(), indent=2, ensure_ascii=False, default=str))
        return 0

    _status_line(f"Paperclip SHADOW Runtime Wiring — CP7")
    _status_line(f"Policy version: {CP7_POLICY_VERSION}")
    _status_line(f"Settings enabled: {settings.enabled}")
    _status_line(f"Requested mode: {mode_str}")
    _status_line(f"Status: {decision.status}")
    _status_line(f"Should pass gate_config: {decision.should_pass_gate_config}")
    _status_line(f"Allowed to continue: {decision.allowed_to_continue}")
    _status_line(f"Would block: {decision.would_block}")
    _status_line(f"Runtime authority enabled: {decision.runtime_authority_enabled}")
    _status_line(f"Production REQUIRED enabled: {decision.production_required_enabled}")
    _status_line(f"Blocking enabled: {decision.blocking_enabled}")
    _status_line(f"Required mode enabled: {decision.required_mode_enabled}")
    _status_line(f"Candidate ID: {decision.candidate_id}")
    _status_line(f"Symbol: {decision.symbol}")
    _status_line(f"Fact ID: {decision.fact_id}")
    _status_line(f"Fact hash: {decision.fact_hash}")
    _status_line(f"Final30 lock ID: {decision.final30_lock_id}")
    _status_line(f"CP6 policy version: {decision.cp6_policy_version}")
    _status_line(f"CP6 gate validation status: {decision.cp6_gate_validation_status}")
    _status_line(f"Blockers: {decision.blockers}")
    _status_line(f"Reason codes: {decision.reason_codes}")
    _status_line(f"Warnings: {decision.warnings}")
    _status_line("")
    _status_line("--- Safety summary ---")
    _status_line("CP7_SHADOW_RUNTIME_WIRING")
    _status_line("DEFAULT_DISABLED")
    _status_line("SHADOW_ONLY_NO_BLOCKING")
    _status_line("NO_ORDER_EXECUTION")
    _status_line("NO_EXIT_EXECUTION")
    _status_line("NO_HALT_EXECUTION")
    _status_line("NO_DHAN_CALLS")
    _status_line("NO_PAPERCLIP_DB_MUTATION")
    _status_line("LEGACY_41_IGNORED_FOR_AUTHORITY")
    return 0


def _main() -> int:
    parser = ArgumentParser(description="Paperclip SHADOW Runtime Wiring Check (CP7, dry-run only)")
    parser.add_argument("--fixture", action="store_true", help="Use fixture context")
    parser.add_argument("--state-root", help="External isolated root for fixture artifacts")
    parser.add_argument("--json", action="store_true", help="Output JSON")
    parser.add_argument("--mode", default="SHADOW_VALIDATE", help="Policy mode: DISABLED, SHADOW_VALIDATE")
    parser.add_argument("--tamper-candidate", action="store_true", help="Tamper candidate ID/symbol in fixture")
    parser.add_argument("--unsafe-flags", action="store_true", help="Set unsafe live flags in fixture")
    args = parser.parse_args()
    try:
        return _run(args)
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


def main() -> int:
    with fixture_cli_state_context(
        sys.argv[1:],
        purpose="CP7 shadow-runtime fixture artifacts",
    ):
        return _main()


if __name__ == "__main__":
    sys.exit(main())
