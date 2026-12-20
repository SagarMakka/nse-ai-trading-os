#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.fixture_state import fixture_cli_state_context
from app.paperclip_order_dry_run_bridge_policy import (
    CP15_AGENT_BRIDGE_DRY_RUN_HOOK_VERSION,
    OrderDryRunBridgeMode,
    PaperclipOrderDryRunBridgePolicy,
)
from app.paperclip_order_dry_run_bridge_context import build_bridge_context
from app.paperclip_order_dry_run_bridge_audit import (
    build_bridge_audit,
    run_bridge_hook as _run_bridge_hook,
    sanitize_bridge_artifact,
)


def _fixture_envelope(**overrides: Any) -> dict[str, Any]:
    base = {
        "version": "cp14-v1",
        "envelope_id": "cp14-env-fixture-001",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "mode": "DRY_RUN_ENVELOPE_ONLY",
        "status": "DRY_RUN_ENVELOPE_READY_FOR_CP15_DESIGN_ONLY",
        "symbol": "RELIANCE",
        "final30_symbols": ["RELIANCE", "TCS", "HDFCBANK"],
        "side": "BUY",
        "timeframe": "5m",
        "market": "NSE_EQUITY",
        "product_scope": "INTRADAY_PAPER_ONLY",
        "final30_hash": "abc123def456",
        "fact_packet_hash": "abc123def456",
        "session_id": "session-test-001",
        "trade_date": "2026-06-21",
        "signed_verdict_id": "verdict-test-001",
        "signed_verdict_hash": "verdict-hash-001",
        "cp13_veto_id": "cp13-veto-test-001",
        "cp13_veto_hash": "abc123def456",
        "cp13_status": "ACCEPTED_FOR_CP14_DRY_RUN_ENVELOPE_ONLY",
        "cp12_recommendation_id": "cp12-rec-test-001",
        "cp12_recommendation_hash": "abc123def456",
        "dry_run_envelope_only": True,
        "non_executing": True,
        "non_submittable": True,
        "broker_payload_forbidden": True,
        "order_ticket_forbidden": True,
        "accepted_for_cp15_design_only": True,
        "evidence_summary": {
            "final30_symbols": ["RELIANCE", "TCS", "HDFCBANK"],
            "target_symbol": "RELIANCE",
            "final30_hash": "abc123def456",
            "fact_packet_hash": "abc123def456",
            "session_id": "session-test-001",
            "signed_verdict_id": "verdict-test-001",
            "signed_verdict_hash": "verdict-hash-001",
            "cp13_veto_id": "cp13-veto-test-001",
            "cp12_recommendation_id": "cp12-rec-test-001",
        },
        "runtime_authority_enabled": False,
        "paperclip_paper_execution_enabled": False,
        "paperclip_order_execution_enabled": False,
        "paper_order_execution_enabled": False,
        "live_order_execution_enabled": False,
        "production_required_enabled": False,
        "blocking_enabled": False,
        "required_mode_enabled": False,
        "enforcement_enabled": False,
        "automatic_promotion_enabled": False,
        "runtime_config_mutated": False,
        "session_loop_wired": False,
        "agent_bridge_execution_enabled": False,
        "agent_bridge_default_behavior_changed": False,
        "broker_path_modified": False,
        "broker_path_reached": False,
        "broker_payload_created": False,
        "broker_payload_allowed": False,
        "broker_payload_submittable": False,
        "order_ticket_created": False,
        "order_ticket_allowed": False,
        "order_ticket_submittable": False,
        "paper_broker_called": False,
        "broker_called": False,
        "dhan_called": False,
        "provider_called": False,
        "paperclip_can_execute_orders": False,
        "paperclip_can_execute_exits": False,
        "paperclip_can_execute_halts": False,
        "order_executed": False,
        "exit_executed": False,
        "halt_executed": False,
        "order_execution_changed": False,
        "exit_execution_changed": False,
        "halt_execution_changed": False,
        "live_trading_enabled": False,
        "exit_authority_enabled": False,
        "halt_authority_enabled": False,
        "can_submit_to_broker": False,
        "can_execute_order": False,
    }
    base.update(overrides)
    return base


def _fixture_policy(mode: str = "AUDIT_ONLY") -> PaperclipOrderDryRunBridgePolicy:
    return PaperclipOrderDryRunBridgePolicy(
        enabled=(mode == "AUDIT_ONLY"),
        mode=mode,
    )


def _fixture_cp14_artifacts(envelope: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    contract = {"contract_id": "cp14-contract-fixture-001", "scope": "PAPER_ORDER_DRY_RUN_ENVELOPE_ONLY"}
    package = {"envelope": envelope, "contract": contract, "settings": {"mode": "DRY_RUN_ENVELOPE_ONLY"}}
    return contract, package


def run_bridge_hook(policy, envelope=None, contract=None, package=None):
    if envelope is not None and contract is None and package is None:
        contract, package = _fixture_cp14_artifacts(envelope)
    return _run_bridge_hook(
        policy=policy, envelope=envelope, contract=contract, package=package
    )


def _run_fixture_hook(mode: str, envelope: dict[str, Any] | None, *, missing_contract=False, missing_package=False):
    if envelope is None:
        return run_bridge_hook(policy=_fixture_policy(mode), envelope=None)
    contract, package = _fixture_cp14_artifacts(envelope)
    return run_bridge_hook(
        policy=_fixture_policy(mode),
        envelope=envelope,
        contract=None if missing_contract else contract,
        package=None if missing_package else package,
    )


def _build_safety_tags(ctx: dict[str, Any], audit: dict[str, Any]) -> list[str]:
    tags = [
        "CP15_AGENT_BRIDGE_DRY_RUN_HOOK",
        f"MODE:{ctx.get('mode', 'DISABLED')}",
        f"STATUS:{ctx.get('status', 'DISABLED_NOOP')}",
    ]
    status = ctx.get("status", "")
    tags.append("DEFAULT_DISABLED")
    if status != "DISABLED_NOOP":
        tags.append("AUDIT_ARTIFACT_ONLY")
    tags.append("AUDIT_ONLY")
    tags.append("NON_EXECUTING")
    tags.append("NON_SUBMITTABLE")
    if audit.get("allowed_to_continue", True):
        tags.append("ALLOWED_TO_CONTINUE_ALWAYS")
    tags.append("NO_ORDER_EXECUTION")
    tags.append("NO_PAPER_ORDER_EXECUTION")
    tags.append("NO_LIVE_ORDER_EXECUTION")
    tags.append("NO_BROKER_PAYLOAD")
    tags.append("NO_ORDER_TICKET")
    tags.append("NO_BROKER_CALL")
    tags.append("NO_PAPER_BROKER_CALL")
    tags.append("NO_DHAN_CALLS")
    tags.append("NO_RUNTIME_AUTHORITY")
    tags.append("NO_REQUIRED_MODE")
    tags.append("NO_BLOCKING")
    tags.append("NO_ENFORCEMENT")
    tags.append("NO_AUTOMATIC_PROMOTION")
    tags.append("NO_RUNTIME_CONFIG_MUTATION")
    tags.append("NO_SESSION_LOOP_WIRING")
    tags.append("NO_AGENT_BRIDGE_EXECUTION_CHANGE")
    tags.append("NO_BROKER_PATH_CHANGE")
    tags.append("NO_EXIT_AUTHORITY")
    tags.append("NO_HALT_AUTHORITY")
    attached = status == "AUDIT_ATTACHED_DRY_RUN_CONTEXT_ONLY"
    if attached and ctx.get("cp14_envelope_id"):
        tags.append("CP14_ENVELOPE_BOUND")
    if attached and ctx.get("cp13_veto_id"):
        tags.append("CP13_VETO_BOUND")
    if attached and ctx.get("cp12_recommendation_id"):
        tags.append("CP12_RECOMMENDATION_BOUND")
    if attached and ctx.get("final30_hash"):
        tags.append("FINAL30_BOUND")
    if attached and ctx.get("fact_packet_hash"):
        tags.append("FACT_PACKET_BOUND")
    if attached and ctx.get("signed_verdict_id"):
        tags.append("SIGNED_VERDICT_BOUND")
    tags.append("LEGACY_41_IGNORED_FOR_AUTHORITY")
    return tags


def _build_result(
    policy: dict[str, Any],
    context: dict[str, Any],
    audit: dict[str, Any],
) -> dict[str, Any]:
    return {
        "version": CP15_AGENT_BRIDGE_DRY_RUN_HOOK_VERSION,
        "policy": sanitize_bridge_artifact(policy),
        "context": sanitize_bridge_artifact(context),
        "audit": sanitize_bridge_artifact(audit),
        "safety_tags": _build_safety_tags(context, audit),
    }


def _main() -> None:
    parser = argparse.ArgumentParser(
        description="CP15: Default-disabled Agent Bridge Dry-Run Hook Check"
    )
    parser.add_argument("--fixture", action="store_true", help="Use fixture data")
    parser.add_argument("--state-root", help="External isolated root for fixture artifacts")
    parser.add_argument("--json", action="store_true", help="Output JSON")
    parser.add_argument("--mode", default="AUDIT_ONLY", choices=["DISABLED", "AUDIT_ONLY"], help="Bridge policy mode")
    parser.add_argument("--missing-cp14-envelope", action="store_true")
    parser.add_argument("--missing-cp14-contract", action="store_true")
    parser.add_argument("--missing-cp14-package", action="store_true")
    parser.add_argument("--cp14-not-ready", action="store_true")
    parser.add_argument("--missing-cp13-binding", action="store_true")
    parser.add_argument("--missing-cp12-binding", action="store_true")
    parser.add_argument("--missing-final30", action="store_true")
    parser.add_argument("--symbol-not-final30", action="store_true")
    parser.add_argument("--final30-hash-mismatch", action="store_true")
    parser.add_argument("--missing-fact-packet", action="store_true")
    parser.add_argument("--fact-hash-mismatch", action="store_true")
    parser.add_argument("--missing-session", action="store_true")
    parser.add_argument("--session-mismatch", action="store_true")
    parser.add_argument("--missing-signed-verdict", action="store_true")
    parser.add_argument("--signed-verdict-mismatch", action="store_true")
    parser.add_argument("--invalid-market", action="store_true")
    parser.add_argument("--invalid-timeframe", action="store_true")
    parser.add_argument("--invalid-product-scope", action="store_true")
    parser.add_argument("--invalid-side", action="store_true")
    parser.add_argument("--inject-authority-leak", action="store_true")
    parser.add_argument("--inject-order-execution", action="store_true")
    parser.add_argument("--inject-broker-payload", action="store_true")
    parser.add_argument("--inject-order-ticket", action="store_true")
    parser.add_argument("--inject-paper-broker-call", action="store_true")
    parser.add_argument("--inject-broker-path", action="store_true")
    parser.add_argument("--inject-runtime-config-mutation", action="store_true")
    parser.add_argument("--inject-session-wiring", action="store_true")
    parser.add_argument("--inject-exit-authority", action="store_true")
    parser.add_argument("--inject-halt-authority", action="store_true")
    parser.add_argument("--inject-executable-quantity", action="store_true")
    parser.add_argument("--inject-executable-price", action="store_true")
    parser.add_argument("--inject-order-type", action="store_true")
    args = parser.parse_args()

    if not args.fixture:
        print("CP15: Use --fixture to run with fixture data")
        sys.exit(1)

    if args.missing_cp14_envelope:
        result = run_bridge_hook(
            policy=_fixture_policy(args.mode),
            envelope=None,
        )
    elif args.missing_cp14_contract:
        envelope = _fixture_envelope()
        _, package = _fixture_cp14_artifacts(envelope)
        result = _run_bridge_hook(
            policy=_fixture_policy(args.mode), envelope=envelope,
            contract=None, package=package,
        )
    elif args.missing_cp14_package:
        envelope = _fixture_envelope()
        contract, _ = _fixture_cp14_artifacts(envelope)
        result = _run_bridge_hook(
            policy=_fixture_policy(args.mode), envelope=envelope,
            contract=contract, package=None,
        )
    elif args.cp14_not_ready:
        envelope = _fixture_envelope(status="BLOCKED_BY_SAFETY")
        result = run_bridge_hook(
            policy=_fixture_policy(args.mode),
            envelope=envelope,
        )
    elif args.missing_cp13_binding:
        envelope = _fixture_envelope(cp13_veto_id="")
        result = run_bridge_hook(
            policy=_fixture_policy(args.mode),
            envelope=envelope,
        )
    elif args.missing_cp12_binding:
        envelope = _fixture_envelope(cp12_recommendation_id="")
        result = run_bridge_hook(
            policy=_fixture_policy(args.mode),
            envelope=envelope,
        )
    elif args.missing_final30:
        envelope = _fixture_envelope(final30_hash="")
        result = run_bridge_hook(
            policy=_fixture_policy(args.mode),
            envelope=envelope,
        )
    elif args.symbol_not_final30:
        envelope = _fixture_envelope(final30_symbols=["TCS", "HDFCBANK"])
        result = run_bridge_hook(
            policy=_fixture_policy(args.mode),
            envelope=envelope,
        )
    elif args.final30_hash_mismatch:
        envelope = _fixture_envelope(final30_hash="mismatch-hash-input")
        result = run_bridge_hook(
            policy=_fixture_policy(args.mode),
            envelope=envelope,
        )
    elif args.missing_fact_packet:
        envelope = _fixture_envelope(fact_packet_hash="")
        result = run_bridge_hook(
            policy=_fixture_policy(args.mode),
            envelope=envelope,
        )
    elif args.fact_hash_mismatch:
        envelope = _fixture_envelope(fact_packet_hash="mismatch-hash-input")
        result = run_bridge_hook(
            policy=_fixture_policy(args.mode),
            envelope=envelope,
        )
    elif args.missing_session:
        envelope = _fixture_envelope(session_id="")
        result = run_bridge_hook(
            policy=_fixture_policy(args.mode),
            envelope=envelope,
        )
    elif args.session_mismatch:
        envelope = _fixture_envelope(session_id="session-mismatch")
        result = run_bridge_hook(
            policy=_fixture_policy(args.mode),
            envelope=envelope,
        )
    elif args.missing_signed_verdict:
        envelope = _fixture_envelope(signed_verdict_id="")
        result = run_bridge_hook(
            policy=_fixture_policy(args.mode),
            envelope=envelope,
        )
    elif args.signed_verdict_mismatch:
        envelope = _fixture_envelope(signed_verdict_hash="mismatch-hash-input")
        result = run_bridge_hook(
            policy=_fixture_policy(args.mode),
            envelope=envelope,
        )
    elif args.invalid_market:
        envelope = _fixture_envelope(market="INVALID")
        result = run_bridge_hook(
            policy=_fixture_policy(args.mode),
            envelope=envelope,
        )
    elif args.invalid_timeframe:
        envelope = _fixture_envelope(timeframe="INVALID")
        result = run_bridge_hook(
            policy=_fixture_policy(args.mode),
            envelope=envelope,
        )
    elif args.invalid_product_scope:
        envelope = _fixture_envelope(product_scope="INVALID")
        result = run_bridge_hook(
            policy=_fixture_policy(args.mode),
            envelope=envelope,
        )
    elif args.invalid_side:
        envelope = _fixture_envelope(side="INVALID")
        result = run_bridge_hook(
            policy=_fixture_policy(args.mode),
            envelope=envelope,
        )
    elif args.inject_authority_leak:
        envelope = _fixture_envelope(runtime_authority_enabled=True)
        result = run_bridge_hook(
            policy=_fixture_policy(args.mode),
            envelope=envelope,
        )
    elif args.inject_order_execution:
        envelope = _fixture_envelope(
            paperclip_order_execution_enabled=True,
            paper_order_execution_enabled=True,
            live_order_execution_enabled=True,
        )
        result = run_bridge_hook(
            policy=_fixture_policy(args.mode),
            envelope=envelope,
        )
    elif args.inject_broker_payload:
        envelope = _fixture_envelope(broker_payload_created=True)
        result = run_bridge_hook(
            policy=_fixture_policy(args.mode),
            envelope=envelope,
        )
    elif args.inject_order_ticket:
        envelope = _fixture_envelope(order_ticket_created=True)
        result = run_bridge_hook(
            policy=_fixture_policy(args.mode),
            envelope=envelope,
        )
    elif args.inject_paper_broker_call:
        envelope = _fixture_envelope(paper_broker_called=True)
        result = run_bridge_hook(
            policy=_fixture_policy(args.mode),
            envelope=envelope,
        )
    elif args.inject_broker_path:
        envelope = _fixture_envelope(broker_path_reached=True)
        result = run_bridge_hook(
            policy=_fixture_policy(args.mode),
            envelope=envelope,
        )
    elif args.inject_runtime_config_mutation:
        envelope = _fixture_envelope(runtime_config_mutated=True)
        result = run_bridge_hook(
            policy=_fixture_policy(args.mode),
            envelope=envelope,
        )
    elif args.inject_session_wiring:
        envelope = _fixture_envelope(session_loop_wired=True)
        result = run_bridge_hook(
            policy=_fixture_policy(args.mode),
            envelope=envelope,
        )
    elif args.inject_exit_authority:
        envelope = _fixture_envelope(exit_authority_enabled=True)
        result = run_bridge_hook(
            policy=_fixture_policy(args.mode),
            envelope=envelope,
        )
    elif args.inject_halt_authority:
        envelope = _fixture_envelope(halt_authority_enabled=True)
        result = run_bridge_hook(
            policy=_fixture_policy(args.mode),
            envelope=envelope,
        )
    elif args.inject_executable_quantity:
        envelope = _fixture_envelope(
            executable_quantity_present=True,
            advisory_quantity_metadata={"advisory_only": True},
        )
        result = run_bridge_hook(
            policy=_fixture_policy(args.mode),
            envelope=envelope,
        )
    elif args.inject_executable_price:
        envelope = _fixture_envelope(executable_price_present=True)
        result = run_bridge_hook(
            policy=_fixture_policy(args.mode),
            envelope=envelope,
        )
    elif args.inject_order_type:
        envelope = _fixture_envelope(order_type_present=True)
        result = run_bridge_hook(
            policy=_fixture_policy(args.mode),
            envelope=envelope,
        )
    else:
        envelope = _fixture_envelope()
        result = run_bridge_hook(
            policy=_fixture_policy(args.mode),
            envelope=envelope,
        )

    cooked = _build_result(
        policy=result["policy"],
        context=result["context"],
        audit=result["audit"],
    )

    if args.json:
        print(json.dumps(cooked, indent=2, default=str))
    else:
        _print_human(cooked)


def _print_human(result: dict[str, Any]) -> None:
    ctx = result["context"]
    audit = result["audit"]
    tags = result["safety_tags"]
    print("=" * 60)
    print("CP15 — Agent Bridge Dry-Run Hook (Default-Disabled Audit-Only)")
    print("=" * 60)
    print(f"  Mode:   {ctx.get('mode', 'DISABLED')}")
    print(f"  Status: {ctx.get('status', 'DISABLED_NOOP')}")
    print(f"  Audit ID: {audit.get('audit_id', 'N/A')}")
    print(f"  Context ID: {ctx.get('context_id', 'N/A')}")
    print()
    if ctx.get("cp14_envelope_id"):
        print(f"  CP14 Envelope:     {ctx['cp14_envelope_id']}")
        print(f"  Symbol:            {ctx.get('symbol', '')}")
        print(f"  Side:              {ctx.get('side', 'NONE')}")
    if ctx.get("cp13_veto_id"):
        print(f"  CP13 Veto:          {ctx['cp13_veto_id']}")
    if ctx.get("cp12_recommendation_id"):
        print(f"  CP12 Recommendation: {ctx['cp12_recommendation_id']}")
    if ctx.get("session_id"):
        print(f"  Session:            {ctx['session_id']}")
    print()
    print("  Audit-only:              YES")
    print("  Non-executing:           YES")
    print("  Non-submittable:         YES")
    print("  Allowed to continue:     YES")
    print("  Can influence decision:  NO")
    print("  Can create order:        NO")
    print("  Can submit order:        NO")
    print("  Can call paper_broker:   NO")
    print("  Can call broker:         NO")
    print("  Runtime authority:       DISABLED")
    print("  Default behavior:        UNCHANGED")
    print()
    if ctx.get("blocker_codes"):
        print("  Blockers:")
        for b in ctx["blocker_codes"]:
            print(f"    - {b}")
    if ctx.get("warnings"):
        print("  Warnings:")
        for w in ctx["warnings"]:
            print(f"    - {w}")
    print()
    print("  Safety Tags:")
    for tag in tags:
        print(f"    {tag}")
    print()
    if ctx.get("next_step"):
        print(f"  Next step: {ctx['next_step']}")
    print("=" * 60)


def main() -> None:
    with fixture_cli_state_context(
        sys.argv[1:],
        purpose="CP15 order-dry-run bridge fixture artifacts",
        fixture_required=True,
    ):
        _main()


if __name__ == "__main__":
    main()
