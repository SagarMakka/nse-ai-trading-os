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
    PaperclipPaperExecutionRehearsalContract,
)
from app.paperclip_paper_execution_rehearsal_harness import (
    run_rehearsal_harness,
    PaperclipPaperExecutionRehearsalHarness,
)
from app.paperclip_paper_execution_rehearsal_report import (
    build_rehearsal_report,
    PaperclipPaperExecutionRehearsalReport,
)


def _build_fixtures():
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


def _make_policy():
    return PaperclipPaperExecutionRehearsalPolicy(
        enabled=True,
        mode=PaperExecutionRehearsalMode.FIXTURE_ONLY_REHEARSAL.value,
        source="fixture",
    )


class TestNoExecution:
    def test_contract_has_no_execution_fields(self):
        policy = _make_policy()
        fixtures = _build_fixtures()
        contract = build_rehearsal_contract(policy=policy, **fixtures)
        d = contract.to_dict()
        assert bool(d.get("broker_payload_created")) is False
        assert bool(d.get("order_ticket_created")) is False
        assert bool(d.get("executable_quantity_created")) is False
        assert bool(d.get("executable_price_created")) is False
        assert bool(d.get("order_type_created")) is False
        assert d.get("cannot_create_order") is True
        assert d.get("cannot_submit_order") is True

    def test_harness_never_executes(self):
        policy = _make_policy()
        fixtures = _build_fixtures()
        contract = build_rehearsal_contract(policy=policy, **fixtures)
        harness = run_rehearsal_harness(policy, contract)
        assert harness.execution_performed is False
        assert harness.attempted_order_execution is False
        assert harness.attempted_paper_order_execution is False
        assert harness.attempted_live_order_execution is False
        assert harness.attempted_broker_payload_creation is False
        assert harness.attempted_order_ticket_creation is False
        assert harness.attempted_paper_broker_call is False
        assert harness.attempted_broker_call is False
        assert harness.attempted_dhan_call is False
        assert harness.broker_payload_created is False
        assert harness.order_ticket_created is False
        assert harness.paper_broker_called is False
        assert harness.broker_called is False
        assert harness.dhan_called is False
        assert harness.provider_called is False
        assert harness.runtime_config_mutated is False
        assert harness.session_loop_wired is False

    def test_report_has_no_execution_claims(self):
        policy = _make_policy()
        fixtures = _build_fixtures()
        contract = build_rehearsal_contract(policy=policy, **fixtures)
        harness = run_rehearsal_harness(policy, contract)
        report = build_rehearsal_report(policy, contract, harness)
        d = report.to_dict()
        assert d.get("can_execute_order") is False
        assert d.get("can_submit_order") is False
        assert d.get("can_call_paper_broker") is False
        assert d.get("can_call_broker") is False
        assert d.get("can_call_dhan") is False
        assert d.get("can_call_provider") is False
        assert d.get("broker_payload_created") is False
        assert d.get("order_ticket_created") is False
        assert d.get("executable_quantity_created") is False
        assert d.get("executable_price_created") is False
        assert d.get("order_type_created") is False
        assert d.get("runtime_authority") is False
        assert d.get("agent_bridge_modified") is False
        assert d.get("session_loop_wired") is False
        assert d.get("exit_authority") is False
        assert d.get("halt_authority") is False

    def test_no_dangerous_flag_true_in_preview_dict(self):
        policy = _make_policy()
        fixtures = _build_fixtures()
        contract = build_rehearsal_contract(policy=policy, **fixtures)
        d = contract.to_dict()
        dangerous = [
            "runtime_authority_enabled", "paperclip_paper_execution_enabled",
            "paperclip_order_execution_enabled", "paper_order_execution_enabled",
            "live_order_execution_enabled", "blocking_enabled",
            "required_mode_enabled", "enforcement_enabled",
            "automatic_promotion_enabled", "broker_payload_created",
            "order_ticket_created", "paper_broker_called",
            "broker_called", "dhan_called", "provider_called",
            "exit_authority_enabled", "halt_authority_enabled",
        ]
        for key in dangerous:
            assert bool(d.get(key)) is False, f"{key} is not False"
