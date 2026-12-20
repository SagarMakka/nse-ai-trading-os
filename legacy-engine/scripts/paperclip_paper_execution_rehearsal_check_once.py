#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.fixture_state import fixture_cli_state_context
from app.paperclip_paper_execution_rehearsal_policy import (
    CP17_PAPER_EXECUTION_REHEARSAL_VERSION,
    PaperExecutionRehearsalMode,
    PaperclipPaperExecutionRehearsalPolicy,
)
from app.paperclip_paper_execution_rehearsal_contract import (
    build_rehearsal_contract,
    hash_dict,
)
from app.paperclip_paper_execution_rehearsal_harness import (
    run_rehearsal_harness,
)
from app.paperclip_paper_execution_rehearsal_report import (
    build_rehearsal_report,
)
from app.paperclip_paper_execution_rehearsal_store import (
    write_rehearsal_policy,
    write_rehearsal_contract,
    write_rehearsal_harness,
    write_rehearsal_report,
    write_rehearsal_package,
    read_latest_rehearsal_contract,
)


def _make_fixture_cp16_preview() -> dict:
    return {
        "preview_id": "cp16-fixture-preview-001",
        "status": "PREVIEW_READY_FOR_CP17_FIXTURE_REHEARSAL_ONLY",
        "mode": "NULL_ADAPTER_TEST_ONLY",
        "contract_id": "cp16-fixture-contract-001",
        "null_adapter_id": "cp16-fixture-null-adapter-001",
        "symbol": "RELIANCE",
        "side": "BUY",
        "market": "NSE_EQUITY",
        "timeframe": "5m",
        "product_scope": "INTRADAY_PAPER_ONLY",
        "advisory_only": True,
        "non_executing": True,
        "non_submittable": True,
        "not_broker_usable": True,
        "can_execute_order": False,
        "can_submit_to_broker": False,
        "broker_payload_created": False,
        "order_ticket_created": False,
        "next_step": "CP17_FIXTURE_ONLY_REHEARSAL_DESIGN",
    }


def _make_fixture_cp16_contract() -> dict:
    return {
        "contract_id": "cp16-fixture-contract-001",
        "status": "NULL_ADAPTER_READY_FOR_CP17_FIXTURE_REHEARSAL_ONLY",
        "mode": "NULL_ADAPTER_TEST_ONLY",
        "symbol": "RELIANCE",
        "side": "BUY",
        "market": "NSE_EQUITY",
        "timeframe": "5m",
        "product_scope": "INTRADAY_PAPER_ONLY",
        "session_id": "session-fixture-001",
        "final30_hash": "a1b2c3d4e5f6g7h8",
        "fact_packet_hash": "i9j0k1l2m3n4o5p6",
        "signed_verdict_id": "sv-fixture-001",
        "signed_verdict_hash": "q7r8s9t0u1v2w3x4y",
        "cp15_bridge_context_id": "ctx-fixture-001",
        "cp15_bridge_audit_id": "audit-fixture-001",
        "cp14_envelope_id": "env-fixture-001",
        "cp13_veto_id": "veto-fixture-001",
        "cp12_recommendation_id": "rec-fixture-001",
        "cp15_bridge_context_hash": "hash-ctx-001",
        "cp15_bridge_audit_hash": "hash-audit-001",
        "cp14_envelope_hash": "hash-env-001",
        "cp13_veto_hash": "hash-veto-001",
        "cp12_recommendation_hash": "hash-rec-001",
        "null_adapter_only": True,
        "fixture_only": True,
        "non_executing": True,
        "non_submittable": True,
        "runtime_authority_enabled": False,
        "paperclip_paper_execution_enabled": False,
        "agent_bridge_execution_enabled": False,
        "session_loop_wired": False,
        "required_mode_enabled": False,
        "blocking_enabled": False,
        "enforcement_enabled": False,
        "exit_authority_enabled": False,
        "halt_authority_enabled": False,
    }


def _make_fixture_cp15_context() -> dict:
    veto = _make_fixture_cp13_veto()
    rec = _make_fixture_cp12_recommendation()
    return {
        "context_id": "ctx-fixture-001",
        "mode": "AUDIT_ONLY",
        "status": "AUDIT_ATTACHED_DRY_RUN_CONTEXT_ONLY",
        "audit_only": True,
        "allowed_to_continue": True,
        "can_influence_order_decision": False,
        "can_create_order": False,
        "can_submit_order": False,
        "can_call_paper_broker": False,
        "can_call_broker": False,
        "cp14_envelope_id": "env-fixture-001",
        "session_id": "session-fixture-001",
        "final30_hash": "a1b2c3d4e5f6g7h8",
        "fact_packet_hash": "i9j0k1l2m3n4o5p6",
        "signed_verdict_id": "sv-fixture-001",
        "signed_verdict_hash": "q7r8s9t0u1v2w3x4y",
        "cp13_veto_id": "veto-fixture-001",
        "cp13_veto_hash": hash_dict(veto),
        "cp12_recommendation_id": "rec-fixture-001",
        "cp12_recommendation_hash": hash_dict(rec),
    }


def _make_fixture_cp15_audit() -> dict:
    return {
        "audit_id": "audit-fixture-001",
        "mode": "AUDIT_ONLY",
        "outcome": "AUDIT_ATTACHED_DRY_RUN_CONTEXT_ONLY",
        "audit_only": True,
        "allowed_to_continue": True,
        "can_influence_order_decision": False,
        "can_create_order": False,
        "can_submit_order": False,
        "can_call_paper_broker": False,
        "can_call_broker": False,
    }


def _make_fixture_cp14_envelope() -> dict:
    veto = _make_fixture_cp13_veto()
    rec = _make_fixture_cp12_recommendation()
    return {
        "envelope_id": "env-fixture-001",
        "status": "DRY_RUN_ENVELOPE_READY_FOR_CP15_DESIGN_ONLY",
        "mode": "DRY_RUN_ENVELOPE_ONLY",
        "dry_run_envelope_only": True,
        "non_executing": True,
        "non_submittable": True,
        "accepted_for_cp15_design_only": True,
        "broker_payload_forbidden": True,
        "order_ticket_forbidden": True,
        "symbol": "RELIANCE",
        "side": "BUY",
        "market": "NSE_EQUITY",
        "timeframe": "5m",
        "product_scope": "INTRADAY_PAPER_ONLY",
        "trade_date": "2026-06-22",
        "session_id": "session-fixture-001",
        "final30_hash": "a1b2c3d4e5f6g7h8",
        "fact_packet_hash": "i9j0k1l2m3n4o5p6",
        "signed_verdict_id": "sv-fixture-001",
        "signed_verdict_hash": "q7r8s9t0u1v2w3x4y",
        "cp13_veto_id": "veto-fixture-001",
        "cp13_veto_hash": hash_dict(veto),
        "cp12_recommendation_id": "rec-fixture-001",
        "cp12_recommendation_hash": hash_dict(rec),
        "evidence_summary": {
            "final30_hash": "a1b2c3d4e5f6g7h8",
            "fact_packet_hash": "i9j0k1l2m3n4o5p6",
            "session_id": "session-fixture-001",
            "signed_verdict_id": "sv-fixture-001",
            "signed_verdict_hash": "q7r8s9t0u1v2w3x4y",
            "target_symbol": "RELIANCE",
            "final30_symbols": ["RELIANCE", "TCS", "HDFCBANK"],
        },
    }


def _make_fixture_cp13_veto() -> dict:
    return {
        "veto_id": "veto-fixture-001",
        "status": "ACCEPTED_FOR_CP14_DRY_RUN_ENVELOPE_ONLY",
        "mode": "DISABLED",
        "symbol": "RELIANCE",
        "accept_means_cp14_dry_run_envelope_only": True,
        "can_execute_order": False,
        "can_submit_to_broker": False,
    }


def _make_fixture_cp12_recommendation() -> dict:
    return {
        "recommendation_id": "rec-fixture-001",
        "status": "NO_REPORT",
        "mode": "DISABLED",
        "symbol": "RELIANCE",
        "side": "BUY",
        "order_execution": "DISABLED",
        "can_execute_order": False,
        "can_submit_to_broker": False,
    }


def _make_fixtures(inject: dict[str, bool] | None = None) -> dict:
    inj = inject or {}
    cp16_preview = _make_fixture_cp16_preview()
    cp16_contract = _make_fixture_cp16_contract()
    cp15_context = _make_fixture_cp15_context()
    cp15_audit = _make_fixture_cp15_audit()
    cp15_package = {"version": "cp15-v1", "context": cp15_context, "audit": cp15_audit}
    cp14_envelope = _make_fixture_cp14_envelope()
    cp13_veto = _make_fixture_cp13_veto()
    cp12_recommendation = _make_fixture_cp12_recommendation()

    if inj.get("inject_unsafe_cp16"):
        cp16_preview["can_execute_order"] = True
    if inj.get("inject_broker_payload"):
        cp16_preview["broker_payload"] = {"action": "SELL", "qty": 10}
    if inj.get("inject_order_ticket"):
        cp16_preview["order_ticket"] = {"ticket_id": "evil"}
    if inj.get("inject_executable_quantity"):
        cp16_preview["executable_quantity"] = 10
    if inj.get("inject_executable_price"):
        cp16_preview["executable_price"] = 1500.0
    if inj.get("inject_order_type"):
        cp16_preview["order_type"] = "MARKET"
    if inj.get("inject_paper_broker_call"):
        cp16_preview["paper_broker_called"] = True
    if inj.get("inject_broker_call"):
        cp16_preview["broker_called"] = True
    if inj.get("inject_dhan_call"):
        cp16_preview["dhan_called"] = True
    if inj.get("inject_provider_call"):
        cp16_preview["provider_called"] = True
    if inj.get("inject_runtime_authority"):
        cp16_contract["runtime_authority_enabled"] = True
    if inj.get("inject_agent_bridge_authority"):
        cp16_contract["agent_bridge_execution_enabled"] = True
    if inj.get("inject_session_wiring"):
        cp16_contract["session_loop_wired"] = True
    if inj.get("inject_required_mode"):
        cp16_contract["required_mode_enabled"] = True
    if inj.get("inject_blocking"):
        cp16_contract["blocking_enabled"] = True
    if inj.get("inject_enforcement"):
        cp16_contract["enforcement_enabled"] = True
    if inj.get("inject_automatic_promotion"):
        cp16_contract["automatic_promotion_enabled"] = True
    if inj.get("inject_exit_authority"):
        cp16_contract["exit_authority_enabled"] = True
    if inj.get("inject_halt_authority"):
        cp16_contract["halt_authority_enabled"] = True

    if inj.get("final30_mismatch"):
        cp14_envelope["final30_hash"] = "mismatch-hash"
    if inj.get("fact_hash_mismatch"):
        cp14_envelope["fact_packet_hash"] = "mismatch-fact"
    if inj.get("session_mismatch"):
        cp14_envelope["session_id"] = "mismatch-session"
    if inj.get("signed_verdict_mismatch"):
        cp14_envelope["signed_verdict_hash"] = "mismatch-verdict"

    if inj.get("missing_cp16_preview"):
        cp16_preview = None
    if inj.get("missing_cp15_audit"):
        cp15_audit = None
    if inj.get("missing_cp14_envelope"):
        cp14_envelope = None
    if inj.get("missing_cp13_veto"):
        cp13_veto = None
    if inj.get("missing_cp12_recommendation"):
        cp12_recommendation = None

    return {
        "cp16_preview": cp16_preview,
        "cp16_contract": cp16_contract,
        "cp15_context": cp15_context,
        "cp15_audit": cp15_audit,
        "cp15_package": cp15_package,
        "cp14_envelope": cp14_envelope,
        "cp13_veto": cp13_veto,
        "cp12_recommendation": cp12_recommendation,
    }


def _main() -> None:
    parser = argparse.ArgumentParser(
        description="CP17 — Fixture-Only PAPER Execution Rehearsal Check"
    )
    parser.add_argument("--fixture", action="store_true", help="Use fixture data")
    parser.add_argument("--state-root", help="External isolated root for fixture artifacts")
    parser.add_argument("--json", action="store_true", help="Output JSON")
    parser.add_argument("--inject-unsafe-cp16", action="store_true")
    parser.add_argument("--inject-broker-payload", action="store_true")
    parser.add_argument("--inject-order-ticket", action="store_true")
    parser.add_argument("--inject-executable-quantity", action="store_true")
    parser.add_argument("--inject-executable-price", action="store_true")
    parser.add_argument("--inject-order-type", action="store_true")
    parser.add_argument("--inject-paper-broker-call", action="store_true")
    parser.add_argument("--inject-broker-call", action="store_true")
    parser.add_argument("--inject-dhan-call", action="store_true")
    parser.add_argument("--inject-provider-call", action="store_true")
    parser.add_argument("--inject-runtime-authority", action="store_true")
    parser.add_argument("--inject-agent-bridge-authority", action="store_true")
    parser.add_argument("--inject-session-wiring", action="store_true")
    parser.add_argument("--inject-required-mode", action="store_true")
    parser.add_argument("--inject-blocking", action="store_true")
    parser.add_argument("--inject-enforcement", action="store_true")
    parser.add_argument("--inject-automatic-promotion", action="store_true")
    parser.add_argument("--inject-exit-authority", action="store_true")
    parser.add_argument("--inject-halt-authority", action="store_true")
    parser.add_argument("--final30-mismatch", action="store_true")
    parser.add_argument("--fact-hash-mismatch", action="store_true")
    parser.add_argument("--session-mismatch", action="store_true")
    parser.add_argument("--signed-verdict-mismatch", action="store_true")
    parser.add_argument("--missing-cp16-preview", action="store_true")
    parser.add_argument("--missing-cp15-audit", action="store_true")
    parser.add_argument("--missing-cp15-package", action="store_true")
    parser.add_argument("--missing-cp14-envelope", action="store_true")
    parser.add_argument("--missing-cp13-veto", action="store_true")
    parser.add_argument("--missing-cp12-recommendation", action="store_true")
    args = parser.parse_args()

    if not args.fixture:
        parser.error("--fixture is required; CP17 has no runtime mode")

    inject = {
        "inject_unsafe_cp16": args.inject_unsafe_cp16,
        "inject_broker_payload": args.inject_broker_payload,
        "inject_order_ticket": args.inject_order_ticket,
        "inject_executable_quantity": args.inject_executable_quantity,
        "inject_executable_price": args.inject_executable_price,
        "inject_order_type": args.inject_order_type,
        "inject_paper_broker_call": args.inject_paper_broker_call,
        "inject_broker_call": args.inject_broker_call,
        "inject_dhan_call": args.inject_dhan_call,
        "inject_provider_call": args.inject_provider_call,
        "inject_runtime_authority": args.inject_runtime_authority,
        "inject_agent_bridge_authority": args.inject_agent_bridge_authority,
        "inject_session_wiring": args.inject_session_wiring,
        "inject_required_mode": args.inject_required_mode,
        "inject_blocking": args.inject_blocking,
        "inject_enforcement": args.inject_enforcement,
        "inject_automatic_promotion": args.inject_automatic_promotion,
        "inject_exit_authority": args.inject_exit_authority,
        "inject_halt_authority": args.inject_halt_authority,
        "final30_mismatch": args.final30_mismatch,
        "fact_hash_mismatch": args.fact_hash_mismatch,
        "session_mismatch": args.session_mismatch,
        "signed_verdict_mismatch": args.signed_verdict_mismatch,
        "missing_cp16_preview": args.missing_cp16_preview,
        "missing_cp15_audit": args.missing_cp15_audit,
        "missing_cp15_package": args.missing_cp15_package,
        "missing_cp14_envelope": args.missing_cp14_envelope,
        "missing_cp13_veto": args.missing_cp13_veto,
        "missing_cp12_recommendation": args.missing_cp12_recommendation,
    }

    policy = PaperclipPaperExecutionRehearsalPolicy(
        enabled=True,
        mode=PaperExecutionRehearsalMode.FIXTURE_ONLY_REHEARSAL.value,
        source="fixture",
    )

    fixtures = _make_fixtures(inject)

    contract = build_rehearsal_contract(
        policy=policy,
        cp16_preview=fixtures["cp16_preview"],
        cp16_contract=fixtures["cp16_contract"],
        cp15_context=fixtures["cp15_context"],
        cp15_audit=fixtures["cp15_audit"],
        cp15_package=fixtures["cp15_package"],
        cp14_envelope=fixtures["cp14_envelope"],
        cp13_veto=fixtures["cp13_veto"],
        cp12_recommendation=fixtures["cp12_recommendation"],
        cp15_package_present=not args.missing_cp15_package,
    )

    harness = run_rehearsal_harness(policy, contract)
    report = build_rehearsal_report(policy, contract, harness)

    write_rehearsal_policy(policy.to_dict())
    write_rehearsal_contract(contract.to_dict())
    write_rehearsal_harness(harness.to_dict())
    write_rehearsal_report(report.to_dict())
    write_rehearsal_package(
        policy.to_dict(),
        contract.to_dict(),
        harness.to_dict(),
        report.to_dict(),
    )

    output = {
        "checkpoint": "CP17",
        "version": CP17_PAPER_EXECUTION_REHEARSAL_VERSION,
        "mode": policy.mode,
        "enabled": policy.enabled,
        "non_executing": True,
        "non_submittable": True,
        "audit_only": True,
        "fixture_only": True,
        "contract_status": contract.status,
        "harness_result": harness.result,
        "report_status": report.status,
        "blocker_codes": list(contract.blocker_codes),
    }

    if args.json:
        print(json.dumps(output, indent=2))
    else:
        print(f"CP17 Rehearsal Check")
        print(f"  Mode: {output['mode']}")
        print(f"  Enabled: {output['enabled']}")
        print(f"  Contract Status: {output['contract_status']}")
        print(f"  Harness Result: {output['harness_result']}")
        print(f"  Report Status: {output['report_status']}")
        if output["blocker_codes"]:
            print(f"  Blockers: {output['blocker_codes']}")

    if contract.status != "REHEARSAL_READY_FOR_CP18_DISABLED_DESIGN_ONLY":
        sys.exit(1)


def main() -> None:
    with fixture_cli_state_context(
        sys.argv[1:],
        purpose="CP17 paper-execution rehearsal fixture artifacts",
        fixture_required=True,
    ):
        _main()


if __name__ == "__main__":
    main()
