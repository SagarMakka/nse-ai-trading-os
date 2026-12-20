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

from app.paperclip_paper_execution_adapter_policy import (
    CP16_PAPER_EXECUTION_ADAPTER_VERSION,
    PaperExecutionAdapterMode,
    PaperclipPaperExecutionAdapterPolicy,
)
from app.paperclip_paper_execution_adapter_contract import (
    PaperclipPaperExecutionAdapterContract,
    build_adapter_contract,
    _hash_dict,
)
from app.paperclip_paper_execution_null_adapter import (
    PaperclipPaperExecutionNullAdapter,
    run_null_adapter,
)
from app.paperclip_paper_execution_readiness_preview import (
    PaperclipPaperExecutionReadinessPreview,
    build_readiness_preview,
)
from app.paperclip_paper_execution_adapter_store import (
    sanitize_adapter_artifact,
    write_adapter_policy,
    write_adapter_contract,
    write_null_adapter,
    write_readiness_preview,
    write_adapter_package,
)


def _fixture_policy(mode: str = "NULL_ADAPTER_TEST_ONLY") -> PaperclipPaperExecutionAdapterPolicy:
    return PaperclipPaperExecutionAdapterPolicy(
        enabled=(mode == "NULL_ADAPTER_TEST_ONLY"),
        mode=mode,
    )


def _fixture_cp15_context(**overrides: Any) -> dict[str, Any]:
    base = {
        "version": "cp15-v1",
        "context_id": "cp15-ctx-fixture-001",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "mode": "AUDIT_ONLY",
        "status": "AUDIT_ATTACHED_DRY_RUN_CONTEXT_ONLY",
        "cp14_envelope_id": "cp14-env-fixture-001",
        "cp14_envelope_hash": "abc123def456",
        "symbol": "RELIANCE",
        "side": "BUY",
        "timeframe": "5m",
        "market": "NSE_EQUITY",
        "product_scope": "INTRADAY_PAPER_ONLY",
        "session_id": "session-fixture-001",
        "final30_hash": "abc123def456",
        "fact_packet_hash": "abc123def456",
        "signed_verdict_id": "sv-fixture-001",
        "signed_verdict_hash": "sv-hash-001",
        "cp13_veto_id": "cp13-veto-fixture-001",
        "cp13_veto_hash": "abc123def456",
        "cp12_recommendation_id": "cp12-rec-fixture-001",
        "cp12_recommendation_hash": "abc123def456",
        "audit_only": True,
        "non_executing": True,
        "non_submittable": True,
        "allowed_to_continue": True,
        "can_influence_order_decision": False,
        "can_create_order": False,
        "can_submit_order": False,
        "can_call_paper_broker": False,
        "can_call_broker": False,
        "runtime_authority_enabled": False,
        "blocker_codes": [],
        "warnings": [],
    }
    base.update(overrides)
    return base


def _fixture_cp15_audit(**overrides: Any) -> dict[str, Any]:
    base = {
        "version": "cp15-v1",
        "audit_id": "cp15-audit-fixture-001",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "outcome": "AUDIT_ATTACHED_DRY_RUN_CONTEXT_ONLY",
        "audit_only": True,
        "allowed_to_continue": True,
        "agent_bridge_default_behavior_changed": False,
    }
    base.update(overrides)
    return base


def _fixture_cp14_envelope(**overrides: Any) -> dict[str, Any]:
    base = {
        "version": "cp14-v1",
        "envelope_id": "cp14-env-fixture-001",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "mode": "DRY_RUN_ENVELOPE_ONLY",
        "status": "DRY_RUN_ENVELOPE_READY_FOR_CP15_DESIGN_ONLY",
        "symbol": "RELIANCE",
        "side": "BUY",
        "timeframe": "5m",
        "market": "NSE_EQUITY",
        "product_scope": "INTRADAY_PAPER_ONLY",
        "session_id": "session-fixture-001",
        "final30_hash": "abc123def456",
        "fact_packet_hash": "abc123def456",
        "signed_verdict_id": "sv-fixture-001",
        "signed_verdict_hash": "sv-hash-001",
        "cp13_veto_id": "cp13-veto-fixture-001",
        "cp13_veto_hash": "abc123def456",
        "cp13_status": "ACCEPTED_FOR_CP14_DRY_RUN_ENVELOPE_ONLY",
        "cp12_recommendation_id": "cp12-rec-fixture-001",
        "cp12_recommendation_hash": "abc123def456",
        "dry_run_envelope_only": True,
        "non_executing": True,
        "non_submittable": True,
        "broker_payload_forbidden": True,
        "order_ticket_forbidden": True,
        "accepted_for_cp15_design_only": True,
        "trade_date": "2026-06-22",
        "evidence_summary": {
            "final30_symbols": ["RELIANCE", "TCS", "HDFCBANK"],
            "target_symbol": "RELIANCE",
            "final30_hash": "abc123def456",
            "fact_packet_hash": "abc123def456",
            "session_id": "session-fixture-001",
            "signed_verdict_id": "sv-fixture-001",
            "signed_verdict_hash": "sv-hash-001",
            "cp13_veto_id": "cp13-veto-fixture-001",
            "cp12_recommendation_id": "cp12-rec-fixture-001",
        },
        "runtime_authority_enabled": False,
        "paperclip_paper_execution_enabled": False,
    }
    base.update(overrides)
    return base


def _run_fixture_adapter(
    mode: str,
    *,
    missing_cp15_context: bool = False,
    missing_cp15_audit: bool = False,
    missing_cp15_package: bool = False,
    cp15_not_attached: bool = False,
    cp15_unsafe: bool = False,
    missing_cp14_binding: bool = False,
    cp14_not_ready: bool = False,
    missing_cp13_binding: bool = False,
    cp13_not_accepted: bool = False,
    missing_cp12_binding: bool = False,
    missing_final30: bool = False,
    symbol_not_final30: bool = False,
    final30_hash_mismatch: bool = False,
    missing_fact_packet: bool = False,
    fact_hash_mismatch: bool = False,
    missing_session: bool = False,
    session_mismatch: bool = False,
    missing_signed_verdict: bool = False,
    signed_verdict_mismatch: bool = False,
    invalid_market: bool = False,
    invalid_timeframe: bool = False,
    invalid_product_scope: bool = False,
    invalid_side: bool = False,
    inject_authority_leak: bool = False,
    inject_order_execution: bool = False,
    inject_paper_order_execution: bool = False,
    inject_live_order_execution: bool = False,
    inject_broker_payload: bool = False,
    inject_order_ticket: bool = False,
    inject_paper_broker_call: bool = False,
    inject_broker_call: bool = False,
    inject_dhan_call: bool = False,
    inject_provider_call: bool = False,
    inject_runtime_config_mutation: bool = False,
    inject_session_wiring: bool = False,
    inject_required_mode: bool = False,
    inject_blocking: bool = False,
    inject_enforcement: bool = False,
    inject_automatic_promotion: bool = False,
    inject_exit_authority: bool = False,
    inject_halt_authority: bool = False,
    inject_executable_quantity: bool = False,
    inject_executable_price: bool = False,
    inject_order_type: bool = False,
) -> dict[str, Any]:

    policy = _fixture_policy(mode)

    cp15_ctx = _fixture_cp15_context() if not missing_cp15_context else None
    cp15_audit = _fixture_cp15_audit() if not missing_cp15_audit else None

    envelope_overrides: dict[str, Any] = {}
    if cp15_not_attached:
        cp15_ctx = _fixture_cp15_context(
            mode="AUDIT_ONLY", status="AUDIT_SKIPPED_SAFETY"
        )
        cp15_audit = _fixture_cp15_audit(outcome="AUDIT_SKIPPED_SAFETY")
    if cp15_unsafe:
        cp15_ctx = _fixture_cp15_context(runtime_authority_enabled=True)
        cp15_audit = _fixture_cp15_audit()

    if missing_cp14_binding:
        envelope_overrides["envelope_id"] = ""
    if cp14_not_ready:
        envelope_overrides["status"] = "BLOCKED_BY_SAFETY"
    if missing_cp13_binding:
        envelope_overrides["cp13_veto_id"] = ""
    if cp13_not_accepted:
        envelope_overrides["cp13_status"] = "BLOCKED"
    if missing_cp12_binding:
        envelope_overrides["cp12_recommendation_id"] = ""
    if missing_final30:
        envelope_overrides["final30_hash"] = ""
    if symbol_not_final30:
        envelope_overrides["evidence_summary"] = {
            "final30_symbols": ["TCS", "HDFCBANK"],
            "target_symbol": "TCS",
        }
    if final30_hash_mismatch:
        envelope_overrides["final30_hash"] = "mismatch-hash"
    if missing_fact_packet:
        envelope_overrides["fact_packet_hash"] = ""
    if fact_hash_mismatch:
        envelope_overrides["fact_packet_hash"] = "mismatch-hash"
    if missing_session:
        envelope_overrides["session_id"] = ""
    if session_mismatch:
        envelope_overrides["session_id"] = "other-session"
    if missing_signed_verdict:
        envelope_overrides["signed_verdict_id"] = ""
    if signed_verdict_mismatch:
        envelope_overrides["signed_verdict_hash"] = "mismatch-hash"
    if invalid_market:
        envelope_overrides["market"] = "INVALID"
    if invalid_timeframe:
        envelope_overrides["timeframe"] = "INVALID"
    if invalid_product_scope:
        envelope_overrides["product_scope"] = "INVALID"
    if invalid_side:
        envelope_overrides["side"] = "INVALID"
    if inject_authority_leak:
        envelope_overrides["runtime_authority_enabled"] = True
    if inject_order_execution:
        envelope_overrides["paperclip_order_execution_enabled"] = True
        envelope_overrides["paper_order_execution_enabled"] = True
    if inject_paper_order_execution:
        envelope_overrides["paper_order_execution_enabled"] = True
    if inject_live_order_execution:
        envelope_overrides["live_order_execution_enabled"] = True
    if inject_broker_payload:
        envelope_overrides["broker_payload_created"] = True
    if inject_order_ticket:
        envelope_overrides["order_ticket_created"] = True
    if inject_paper_broker_call:
        envelope_overrides["paper_broker_called"] = True
    if inject_broker_call:
        envelope_overrides["broker_called"] = True
    if inject_dhan_call:
        envelope_overrides["dhan_called"] = True
    if inject_provider_call:
        envelope_overrides["provider_called"] = True
    if inject_runtime_config_mutation:
        envelope_overrides["runtime_config_mutated"] = True
    if inject_session_wiring:
        envelope_overrides["session_loop_wired"] = True
    if inject_required_mode:
        envelope_overrides["production_required_enabled"] = True
    if inject_blocking:
        envelope_overrides["blocking_enabled"] = True
    if inject_enforcement:
        envelope_overrides["enforcement_enabled"] = True
    if inject_automatic_promotion:
        envelope_overrides["automatic_promotion_enabled"] = True
    if inject_exit_authority:
        envelope_overrides["exit_authority_enabled"] = True
    if inject_halt_authority:
        envelope_overrides["halt_authority_enabled"] = True
    if inject_executable_quantity:
        envelope_overrides["executable_quantity_present"] = True
    if inject_executable_price:
        envelope_overrides["executable_price_present"] = True
    if inject_order_type:
        envelope_overrides["order_type_present"] = True

    cp14_envelope = _fixture_cp14_envelope(**envelope_overrides) if not missing_cp14_binding else None

    if missing_cp14_binding:
        cp14_envelope = _fixture_cp14_envelope(envelope_id="")

    contract = build_adapter_contract(
        policy,
        cp15_ctx,
        cp15_audit,
        cp14_envelope,
        cp15_package_present=not missing_cp15_package,
    )
    null_adapter = run_null_adapter(policy, contract)
    preview = build_readiness_preview(policy, contract, null_adapter)

    return _build_result(policy, contract, null_adapter, preview)


def _build_result(
    policy: PaperclipPaperExecutionAdapterPolicy,
    contract: PaperclipPaperExecutionAdapterContract,
    null_adapter: PaperclipPaperExecutionNullAdapter,
    preview: PaperclipPaperExecutionReadinessPreview,
) -> dict[str, Any]:
    policy_dict = policy.to_dict()
    contract_dict = contract.to_dict()
    null_adapter_dict = null_adapter.to_dict()
    preview_dict = preview.to_dict()
    return {
        "version": CP16_PAPER_EXECUTION_ADAPTER_VERSION,
        "policy": sanitize_adapter_artifact(policy_dict),
        "contract": sanitize_adapter_artifact(contract_dict),
        "null_adapter": sanitize_adapter_artifact(null_adapter_dict),
        "preview": sanitize_adapter_artifact(preview_dict),
        "safety_tags": _build_safety_tags(contract_dict, null_adapter_dict, preview_dict),
    }


def _build_safety_tags(
    contract: dict[str, Any],
    null_adapter: dict[str, Any],
    preview: dict[str, Any],
) -> list[str]:
    tags = [
        "CP16_PAPER_EXECUTION_NULL_ADAPTER",
        f"MODE:{contract.get('mode', 'DISABLED')}",
        f"STATUS:{contract.get('status', 'DISABLED_NOOP')}",
    ]
    tags.append("DEFAULT_DISABLED")
    if contract.get("status") != "DISABLED_NOOP":
        tags.append("NULL_ADAPTER_TEST_ONLY")
        tags.append("FIXTURE_ONLY")
        tags.append("DESIGN_ARTIFACT_ONLY")
        tags.append("READINESS_PREVIEW_ONLY")
    tags.append("NON_EXECUTING")
    tags.append("NON_SUBMITTABLE")
    tags.append("REFUSES_EXECUTION_BY_DESIGN")

    ready_status = "NULL_ADAPTER_READY_FOR_CP17_FIXTURE_REHEARSAL_ONLY"
    if contract.get("status") == ready_status:
        tags.append("READY_FOR_CP17_FIXTURE_REHEARSAL_ONLY")

    tags.append("NO_ORDER_EXECUTION")
    tags.append("NO_PAPER_ORDER_EXECUTION")
    tags.append("NO_LIVE_ORDER_EXECUTION")
    tags.append("NO_BROKER_PAYLOAD")
    tags.append("NO_ORDER_TICKET")
    tags.append("NO_EXECUTABLE_QUANTITY")
    tags.append("NO_EXECUTABLE_PRICE")
    tags.append("NO_ORDER_TYPE")
    tags.append("NO_BROKER_CALL")
    tags.append("NO_PAPER_BROKER_CALL")
    tags.append("NO_DHAN_CALLS")
    tags.append("NO_PROVIDER_CALLS")
    tags.append("NO_RUNTIME_AUTHORITY")
    tags.append("NO_REQUIRED_MODE")
    tags.append("NO_BLOCKING")
    tags.append("NO_ENFORCEMENT")
    tags.append("NO_AUTOMATIC_PROMOTION")
    tags.append("NO_RUNTIME_CONFIG_MUTATION")
    tags.append("NO_SESSION_LOOP_WIRING")
    tags.append("NO_AGENT_BRIDGE_CHANGE")
    tags.append("NO_BROKER_PATH_CHANGE")
    tags.append("NO_EXIT_AUTHORITY")
    tags.append("NO_HALT_AUTHORITY")

    if contract.get("cp15_bridge_context_id"):
        tags.append("CP15_BRIDGE_BOUND")
    if contract.get("cp14_envelope_id"):
        tags.append("CP14_ENVELOPE_BOUND")
    if contract.get("cp13_veto_id"):
        tags.append("CP13_VETO_BOUND")
    if contract.get("cp12_recommendation_id"):
        tags.append("CP12_RECOMMENDATION_BOUND")
    if contract.get("final30_hash"):
        tags.append("FINAL30_BOUND")
    if contract.get("fact_packet_hash"):
        tags.append("FACT_PACKET_BOUND")
    if contract.get("signed_verdict_id"):
        tags.append("SIGNED_VERDICT_BOUND")
    tags.append("LEGACY_41_IGNORED_FOR_AUTHORITY")
    return tags


def main() -> None:
    parser = argparse.ArgumentParser(
        description="CP16: Test-Only PAPER Execution Null Adapter Check"
    )
    parser.add_argument("--fixture", action="store_true", help="Use fixture data")
    parser.add_argument("--json", action="store_true", help="Output JSON")
    parser.add_argument(
        "--mode",
        default="NULL_ADAPTER_TEST_ONLY",
        choices=["DISABLED", "NULL_ADAPTER_TEST_ONLY"],
        help="Adapter policy mode",
    )
    parser.add_argument("--missing-cp15-context", action="store_true")
    parser.add_argument("--missing-cp15-audit", action="store_true")
    parser.add_argument("--missing-cp15-package", action="store_true")
    parser.add_argument("--cp15-not-attached", action="store_true")
    parser.add_argument("--cp15-unsafe", action="store_true")
    parser.add_argument("--missing-cp14-binding", action="store_true")
    parser.add_argument("--cp14-not-ready", action="store_true")
    parser.add_argument("--missing-cp13-binding", action="store_true")
    parser.add_argument("--cp13-not-accepted", action="store_true")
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
    parser.add_argument("--inject-paper-order-execution", action="store_true")
    parser.add_argument("--inject-live-order-execution", action="store_true")
    parser.add_argument("--inject-broker-payload", action="store_true")
    parser.add_argument("--inject-order-ticket", action="store_true")
    parser.add_argument("--inject-paper-broker-call", action="store_true")
    parser.add_argument("--inject-broker-call", action="store_true")
    parser.add_argument("--inject-dhan-call", action="store_true")
    parser.add_argument("--inject-provider-call", action="store_true")
    parser.add_argument("--inject-runtime-config-mutation", action="store_true")
    parser.add_argument("--inject-session-wiring", action="store_true")
    parser.add_argument("--inject-required-mode", action="store_true")
    parser.add_argument("--inject-blocking", action="store_true")
    parser.add_argument("--inject-enforcement", action="store_true")
    parser.add_argument("--inject-automatic-promotion", action="store_true")
    parser.add_argument("--inject-exit-authority", action="store_true")
    parser.add_argument("--inject-halt-authority", action="store_true")
    parser.add_argument("--inject-executable-quantity", action="store_true")
    parser.add_argument("--inject-executable-price", action="store_true")
    parser.add_argument("--inject-order-type", action="store_true")

    args = parser.parse_args()

    if not args.fixture:
        print("CP16: Use --fixture to run with fixture data")
        sys.exit(1)

    result = _run_fixture_adapter(
        args.mode,
        missing_cp15_context=args.missing_cp15_context,
        missing_cp15_audit=args.missing_cp15_audit,
        missing_cp15_package=args.missing_cp15_package,
        cp15_not_attached=args.cp15_not_attached,
        cp15_unsafe=args.cp15_unsafe,
        missing_cp14_binding=args.missing_cp14_binding,
        cp14_not_ready=args.cp14_not_ready,
        missing_cp13_binding=args.missing_cp13_binding,
        cp13_not_accepted=args.cp13_not_accepted,
        missing_cp12_binding=args.missing_cp12_binding,
        missing_final30=args.missing_final30,
        symbol_not_final30=args.symbol_not_final30,
        final30_hash_mismatch=args.final30_hash_mismatch,
        missing_fact_packet=args.missing_fact_packet,
        fact_hash_mismatch=args.fact_hash_mismatch,
        missing_session=args.missing_session,
        session_mismatch=args.session_mismatch,
        missing_signed_verdict=args.missing_signed_verdict,
        signed_verdict_mismatch=args.signed_verdict_mismatch,
        invalid_market=args.invalid_market,
        invalid_timeframe=args.invalid_timeframe,
        invalid_product_scope=args.invalid_product_scope,
        invalid_side=args.invalid_side,
        inject_authority_leak=args.inject_authority_leak,
        inject_order_execution=args.inject_order_execution,
        inject_paper_order_execution=args.inject_paper_order_execution,
        inject_live_order_execution=args.inject_live_order_execution,
        inject_broker_payload=args.inject_broker_payload,
        inject_order_ticket=args.inject_order_ticket,
        inject_paper_broker_call=args.inject_paper_broker_call,
        inject_broker_call=args.inject_broker_call,
        inject_dhan_call=args.inject_dhan_call,
        inject_provider_call=args.inject_provider_call,
        inject_runtime_config_mutation=args.inject_runtime_config_mutation,
        inject_session_wiring=args.inject_session_wiring,
        inject_required_mode=args.inject_required_mode,
        inject_blocking=args.inject_blocking,
        inject_enforcement=args.inject_enforcement,
        inject_automatic_promotion=args.inject_automatic_promotion,
        inject_exit_authority=args.inject_exit_authority,
        inject_halt_authority=args.inject_halt_authority,
        inject_executable_quantity=args.inject_executable_quantity,
        inject_executable_price=args.inject_executable_price,
        inject_order_type=args.inject_order_type,
    )

    if args.json:
        print(json.dumps(result, indent=2, default=str))
    else:
        _print_human(result)


def _print_human(result: dict[str, Any]) -> None:
    contract = result["contract"]
    null_adapter = result["null_adapter"]
    preview = result["preview"]
    tags = result["safety_tags"]
    print("=" * 60)
    print("CP16 — PAPER Execution Null Adapter (Design-Only, Non-Executing)")
    print("=" * 60)
    print(f"  Mode:       {contract.get('mode', 'DISABLED')}")
    print(f"  Status:     {contract.get('status', 'DISABLED_NOOP')}")
    print(f"  Contract:   {contract.get('contract_id', 'N/A')}")
    print(f"  Null Adapter: {null_adapter.get('adapter_id', 'N/A')}")
    print(f"  Preview:    {preview.get('preview_id', 'N/A')}")
    print()
    if contract.get("symbol"):
        print(f"  Symbol:     {contract.get('symbol', '')}")
        print(f"  Side:       {contract.get('side', 'NONE')}")
        print(f"  Market:     {contract.get('market', '')}")
        print(f"  Timeframe:  {contract.get('timeframe', '')}")
    if contract.get("cp15_bridge_context_id"):
        print(f"  CP15 Context:  {contract['cp15_bridge_context_id']}")
    if contract.get("cp14_envelope_id"):
        print(f"  CP14 Envelope: {contract['cp14_envelope_id']}")
    if contract.get("cp13_veto_id"):
        print(f"  CP13 Veto:     {contract['cp13_veto_id']}")
    if contract.get("cp12_recommendation_id"):
        print(f"  CP12 Rec:      {contract['cp12_recommendation_id']}")
    print()
    print("  Null-adapter only:        YES")
    print("  Non-executing:            YES")
    print("  Non-submittable:          YES")
    print("  Refuses execution:        YES")
    print("  Can create order:         NO")
    print("  Can submit order:         NO")
    print("  Can call paper_broker:    NO")
    print("  Can call broker:          NO")
    print("  Can call Dhan:            NO")
    print("  Runtime authority:        DISABLED")
    print()
    if contract.get("blocker_codes"):
        print("  Blockers:")
        for b in contract["blocker_codes"]:
            print(f"    - {b}")
    print()
    print("  Safety Tags:")
    for tag in tags:
        print(f"    {tag}")
    print()
    if contract.get("next_step"):
        print(f"  Next step: {contract['next_step']}")
    print("=" * 60)


if __name__ == "__main__":
    main()
