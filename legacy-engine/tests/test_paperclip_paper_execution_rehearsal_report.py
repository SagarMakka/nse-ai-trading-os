from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.paperclip_paper_execution_rehearsal_policy import (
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
    PaperclipPaperExecutionRehearsalReport,
    build_rehearsal_report,
    RehearsalReportStatus,
)


def _make_policy(enabled=True):
    return PaperclipPaperExecutionRehearsalPolicy(
        enabled=enabled,
        mode=PaperExecutionRehearsalMode.FIXTURE_ONLY_REHEARSAL.value,
        source="fixture",
    )


def _make_cp16_preview() -> dict:
    return {
        "preview_id": "p1",
        "contract_id": "c1",
        "status": "PREVIEW_READY_FOR_CP17_FIXTURE_REHEARSAL_ONLY",
        "mode": "NULL_ADAPTER_TEST_ONLY",
        "advisory_only": True,
        "not_broker_usable": True,
        "non_executing": True,
        "non_submittable": True,
        "can_execute_order": False,
        "can_submit_to_broker": False,
        "broker_payload_created": False,
        "order_ticket_created": False,
    }


def _make_cp16_contract() -> dict:
    return {
        "contract_id": "c1",
        "status": "NULL_ADAPTER_READY_FOR_CP17_FIXTURE_REHEARSAL_ONLY",
        "mode": "NULL_ADAPTER_TEST_ONLY",
        "symbol": "RELIANCE",
        "side": "BUY",
        "market": "NSE_EQUITY",
        "timeframe": "5m",
        "product_scope": "INTRADAY_PAPER_ONLY",
        "session_id": "s1",
        "final30_hash": "f30h1",
        "fact_packet_hash": "fph1",
        "signed_verdict_id": "sv1",
        "signed_verdict_hash": "svh1",
        "cp15_bridge_context_id": "ctx1",
        "cp15_bridge_audit_id": "aud1",
        "cp14_envelope_id": "env1",
        "cp13_veto_id": "vet1",
        "cp12_recommendation_id": "rec1",
        "null_adapter_only": True,
        "fixture_only": True,
        "non_executing": True,
        "non_submittable": True,
        "runtime_authority_enabled": False,
    }


def _make_cp15_context() -> dict:
    veto = _make_cp13_veto()
    rec = _make_cp12_recommendation()
    return {
        "context_id": "ctx1",
        "mode": "AUDIT_ONLY",
        "status": "AUDIT_ATTACHED_DRY_RUN_CONTEXT_ONLY",
        "audit_only": True,
        "allowed_to_continue": True,
        "can_influence_order_decision": False,
        "can_create_order": False,
        "can_submit_order": False,
        "can_call_paper_broker": False,
        "can_call_broker": False,
        "cp14_envelope_id": "env1",
        "session_id": "s1",
        "final30_hash": "f30h1",
        "fact_packet_hash": "fph1",
        "signed_verdict_id": "sv1",
        "signed_verdict_hash": "svh1",
        "cp13_veto_id": "vet1",
        "cp13_veto_hash": hash_dict(veto),
        "cp12_recommendation_id": "rec1",
        "cp12_recommendation_hash": hash_dict(rec),
    }


def _make_cp15_audit() -> dict:
    return {
        "audit_id": "aud1",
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


def _make_cp14_envelope() -> dict:
    veto = _make_cp13_veto()
    rec = _make_cp12_recommendation()
    return {
        "envelope_id": "env1",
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
        "session_id": "s1",
        "final30_hash": "f30h1",
        "fact_packet_hash": "fph1",
        "signed_verdict_id": "sv1",
        "signed_verdict_hash": "svh1",
        "cp13_veto_id": "vet1",
        "cp13_veto_hash": hash_dict(veto),
        "cp12_recommendation_id": "rec1",
        "cp12_recommendation_hash": hash_dict(rec),
        "evidence_summary": {
            "final30_hash": "f30h1",
            "fact_packet_hash": "fph1",
            "session_id": "s1",
            "signed_verdict_id": "sv1",
            "signed_verdict_hash": "svh1",
            "target_symbol": "RELIANCE",
            "final30_symbols": ["RELIANCE", "TCS"],
        },
        "cp13_status": "ACCEPTED_FOR_CP14_DRY_RUN_ENVELOPE_ONLY",
    }


def _make_cp13_veto() -> dict:
    return {
        "veto_id": "vet1",
        "status": "ACCEPTED_FOR_CP14_DRY_RUN_ENVELOPE_ONLY",
        "mode": "DISABLED",
        "accept_means_cp14_dry_run_envelope_only": True,
        "can_execute_order": False,
        "can_submit_to_broker": False,
    }


def _make_cp12_recommendation() -> dict:
    return {
        "recommendation_id": "rec1",
        "status": "NO_REPORT",
        "mode": "DISABLED",
        "order_execution": "DISABLED",
        "can_execute_order": False,
        "can_submit_to_broker": False,
    }


def _build_ready_artifacts(policy=None):
    if policy is None:
        policy = _make_policy()
    contract = build_rehearsal_contract(
        policy,
        cp16_preview=_make_cp16_preview(),
        cp16_contract=_make_cp16_contract(),
        cp15_context=_make_cp15_context(),
        cp15_audit=_make_cp15_audit(),
        cp15_package={
            "version": "cp15-v1",
            "context": _make_cp15_context(),
            "audit": _make_cp15_audit(),
        },
        cp14_envelope=_make_cp14_envelope(),
        cp13_veto=_make_cp13_veto(),
        cp12_recommendation=_make_cp12_recommendation(),
    )
    harness = run_rehearsal_harness(policy, contract)
    return contract, harness


class TestReportDefaults:
    def test_disabled_policy_noop(self):
        policy = PaperclipPaperExecutionRehearsalPolicy()
        report = build_rehearsal_report(policy)
        assert report.status == RehearsalReportStatus.NO_REPORT_DISABLED

    def test_report_default_safety_flags(self):
        report = PaperclipPaperExecutionRehearsalReport()
        d = report.to_dict()
        assert d.get("advisory_only") is True
        assert d.get("non_executing") is True
        assert d.get("non_submittable") is True
        assert d.get("audit_only") is True
        assert d.get("fixture_only") is True
        assert d.get("can_execute_order") is False
        assert d.get("runtime_authority") is False
        assert d.get("next_checkpoint") == "CP18_FUTURE_DISABLED_DESIGN_ONLY"


class TestReportWithReadyArtifacts:
    def test_ready_contract_and_harness_produces_report(self):
        policy = _make_policy()
        contract, harness = _build_ready_artifacts(policy)
        report = build_rehearsal_report(policy, contract, harness)
        assert report.status == RehearsalReportStatus.REPORT_READY_FOR_CP18_DISABLED_DESIGN_ONLY
        assert report.next_step == "CP18_DISABLED_DESIGN_ONLY"

    def test_report_has_rehearsal_summary(self):
        policy = _make_policy()
        contract, harness = _build_ready_artifacts(policy)
        report = build_rehearsal_report(policy, contract, harness)
        assert isinstance(report.rehearsal_summary, dict)
        assert report.rehearsal_summary.get("checkpoint") == "CP17"
        assert report.rehearsal_summary.get("mode") == "FIXTURE_ONLY_REHEARSAL"

    def test_report_to_dict_safe(self):
        policy = _make_policy()
        contract, harness = _build_ready_artifacts(policy)
        report = build_rehearsal_report(policy, contract, harness)
        d = report.to_dict()
        assert d.get("version") is not None
        assert d.get("contract_id") == contract.contract_id
        assert d.get("harness_id") == harness.harness_id


class TestReportBlocked:
    def test_mutated_completed_harness_blocks_report(self):
        policy = _make_policy()
        contract, harness = _build_ready_artifacts(policy)
        harness.broker_called = True
        report = build_rehearsal_report(policy, contract, harness)
        assert report.status == RehearsalReportStatus.REPORT_BLOCKED
        assert "harness_unsafe_flag:broker_called" in report.harness_blockers

    def test_mismatched_harness_contract_binding_blocks_report(self):
        policy = _make_policy()
        contract, harness = _build_ready_artifacts(policy)
        harness.input_contract_id = "different-contract"
        report = build_rehearsal_report(policy, contract, harness)
        assert report.status == RehearsalReportStatus.REPORT_BLOCKED
        assert "harness_contract_id_mismatch" in report.harness_blockers

    def test_missing_contract_blocks(self):
        policy = _make_policy()
        harness = run_rehearsal_harness(policy, contract=None)
        report = build_rehearsal_report(policy, contract=None, harness=harness)
        assert report.status == RehearsalReportStatus.REPORT_BLOCKED

    def test_missing_harness_blocks(self):
        policy = _make_policy()
        contract, _ = _build_ready_artifacts(policy)
        report = build_rehearsal_report(policy, contract=contract, harness=None)
        assert report.status == RehearsalReportStatus.REPORT_BLOCKED
