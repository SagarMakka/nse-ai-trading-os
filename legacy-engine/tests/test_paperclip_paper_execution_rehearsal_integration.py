from __future__ import annotations

import json
import sys
import tempfile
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
    build_rehearsal_report,
)
from app.paperclip_paper_execution_rehearsal_store import (
    write_rehearsal_policy,
    write_rehearsal_contract,
    write_rehearsal_harness,
    write_rehearsal_report,
    write_rehearsal_package,
    read_latest_rehearsal_contract,
    read_latest_rehearsal_harness,
    read_latest_rehearsal_report,
    read_latest_rehearsal_package,
)


def _make_fixtures() -> dict:
    cp13_veto = {
        "veto_id": "vet1",
        "status": "ACCEPTED_FOR_CP14_DRY_RUN_ENVELOPE_ONLY",
        "mode": "DISABLED",
        "accept_means_cp14_dry_run_envelope_only": True,
        "can_execute_order": False,
        "can_submit_to_broker": False,
    }
    cp12_recommendation = {
        "recommendation_id": "rec1",
        "status": "NO_REPORT",
        "mode": "DISABLED",
        "order_execution": "DISABLED",
        "can_execute_order": False,
        "can_submit_to_broker": False,
    }
    veto_hash = hash_dict(cp13_veto)
    rec_hash = hash_dict(cp12_recommendation)
    fixtures = {
        "cp16_preview": {
            "preview_id": "p1",
            "status": "PREVIEW_READY_FOR_CP17_FIXTURE_REHEARSAL_ONLY",
            "mode": "NULL_ADAPTER_TEST_ONLY",
            "contract_id": "c1",
            "symbol": "RELIANCE",
            "side": "BUY",
            "market": "NSE_EQUITY",
            "timeframe": "5m",
            "product_scope": "INTRADAY_PAPER_ONLY",
            "advisory_only": True,
            "not_broker_usable": True,
            "non_executing": True,
            "non_submittable": True,
            "can_execute_order": False,
            "can_submit_to_broker": False,
            "broker_payload_created": False,
            "order_ticket_created": False,
        },
        "cp16_contract": {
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
        },
        "cp15_context": {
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
            "cp13_veto_hash": veto_hash,
            "cp12_recommendation_id": "rec1",
            "cp12_recommendation_hash": rec_hash,
        },
        "cp15_audit": {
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
        },
        "cp14_envelope": {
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
            "cp13_veto_hash": veto_hash,
            "cp12_recommendation_id": "rec1",
            "cp12_recommendation_hash": rec_hash,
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
        },
        "cp13_veto": cp13_veto,
        "cp12_recommendation": cp12_recommendation,
    }
    fixtures["cp15_package"] = {
        "version": "cp15-v1",
        "context": fixtures["cp15_context"],
        "audit": fixtures["cp15_audit"],
    }
    return fixtures


class TestIntegration:
    def test_full_end_to_end_valid(self, tmp_path):
        fixtures = _make_fixtures()
        policy = PaperclipPaperExecutionRehearsalPolicy(
            enabled=True,
            mode=PaperExecutionRehearsalMode.FIXTURE_ONLY_REHEARSAL.value,
            source="fixture",
        )
        contract = build_rehearsal_contract(
            policy=policy,
            **fixtures,
        )
        assert contract.status == "REHEARSAL_READY_FOR_CP18_DISABLED_DESIGN_ONLY"

        harness = run_rehearsal_harness(policy, contract)
        assert harness.result == "REHEARSAL_COMPLETE_WITHOUT_EXECUTION"

        report = build_rehearsal_report(policy, contract, harness)
        assert report.status == "REPORT_READY_FOR_CP18_DISABLED_DESIGN_ONLY"

    def test_write_all_artifacts_atomically(self, tmp_path):
        fixtures = _make_fixtures()
        policy = PaperclipPaperExecutionRehearsalPolicy(
            enabled=True,
            mode=PaperExecutionRehearsalMode.FIXTURE_ONLY_REHEARSAL.value,
            source="fixture",
        )
        contract = build_rehearsal_contract(policy=policy, **fixtures)
        harness = run_rehearsal_harness(policy, contract)
        report = build_rehearsal_report(policy, contract, harness)

        write_rehearsal_policy(policy.to_dict(), project_root=tmp_path)
        write_rehearsal_contract(contract.to_dict(), project_root=tmp_path)
        write_rehearsal_harness(harness.to_dict(), project_root=tmp_path)
        write_rehearsal_report(report.to_dict(), project_root=tmp_path)
        write_rehearsal_package(
            policy.to_dict(),
            contract.to_dict(),
            harness.to_dict(),
            report.to_dict(),
            project_root=tmp_path,
        )

        assert read_latest_rehearsal_contract(project_root=tmp_path) is not None
        assert read_latest_rehearsal_harness(project_root=tmp_path) is not None
        assert read_latest_rehearsal_report(project_root=tmp_path) is not None
        assert read_latest_rehearsal_package(project_root=tmp_path) is not None

    def test_policy_flows_through_all_layers(self, tmp_path):
        fixtures = _make_fixtures()
        policy = PaperclipPaperExecutionRehearsalPolicy(
            enabled=True,
            mode=PaperExecutionRehearsalMode.FIXTURE_ONLY_REHEARSAL.value,
            source="fixture",
        )
        contract = build_rehearsal_contract(policy=policy, **fixtures)
        assert contract.cp16_preview_id == "p1"
        assert contract.cp14_envelope_id == "env1"
        assert contract.symbol == "RELIANCE"

    def test_contract_carries_cp16_evidence(self, tmp_path):
        fixtures = _make_fixtures()
        policy = PaperclipPaperExecutionRehearsalPolicy(
            enabled=True,
            mode=PaperExecutionRehearsalMode.FIXTURE_ONLY_REHEARSAL.value,
            source="fixture",
        )
        contract = build_rehearsal_contract(policy=policy, **fixtures)
        d = contract.to_dict()
        assert d.get("cp16_preview_id") == "p1"
        assert d.get("cp16_contract_id") == "c1"
        assert d.get("cp15_bridge_context_id") == "ctx1"

    def test_report_carries_contract_and_harness_ref(self, tmp_path):
        fixtures = _make_fixtures()
        policy = PaperclipPaperExecutionRehearsalPolicy(
            enabled=True,
            mode=PaperExecutionRehearsalMode.FIXTURE_ONLY_REHEARSAL.value,
            source="fixture",
        )
        contract = build_rehearsal_contract(policy=policy, **fixtures)
        harness = run_rehearsal_harness(policy, contract)
        report = build_rehearsal_report(policy, contract, harness)
        d = report.to_dict()
        assert d.get("contract_id") == contract.contract_id
        assert d.get("harness_id") == harness.harness_id

    def test_swing_product_scope_valid(self, tmp_path):
        fixtures = _make_fixtures()
        fixtures["cp14_envelope"]["product_scope"] = "SWING_PAPER_ONLY"
        policy = PaperclipPaperExecutionRehearsalPolicy(
            enabled=True,
            mode=PaperExecutionRehearsalMode.FIXTURE_ONLY_REHEARSAL.value,
            source="fixture",
        )
        contract = build_rehearsal_contract(policy=policy, **fixtures)
        assert contract.status == "REHEARSAL_READY_FOR_CP18_DISABLED_DESIGN_ONLY"
