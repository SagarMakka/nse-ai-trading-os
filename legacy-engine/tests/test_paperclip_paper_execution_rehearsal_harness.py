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
    PaperclipPaperExecutionRehearsalContract,
    build_rehearsal_contract,
    hash_dict,
)
from app.paperclip_paper_execution_rehearsal_harness import (
    PaperclipPaperExecutionRehearsalHarness,
    run_rehearsal_harness,
    HarnessResult,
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


def _build_ready_contract(policy=None):
    if policy is None:
        policy = _make_policy()
    return build_rehearsal_contract(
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


class TestHarnessDefaults:
    def test_disabled_policy_noop(self):
        policy = PaperclipPaperExecutionRehearsalPolicy()
        harness = run_rehearsal_harness(policy)
        assert harness.result == HarnessResult.DISABLED_NOOP

    def test_disabled_no_contract_needed(self):
        harness = run_rehearsal_harness(
            PaperclipPaperExecutionRehearsalPolicy(),
            contract=None,
        )
        assert harness.result == HarnessResult.DISABLED_NOOP


class TestHarnessWithReadyContract:
    def test_ready_contract_completes(self):
        policy = _make_policy()
        contract = _build_ready_contract(policy)
        harness = run_rehearsal_harness(policy, contract)
        assert harness.result == HarnessResult.REHEARSAL_COMPLETE_WITHOUT_EXECUTION
        assert harness.harness_type == "FIXTURE_ONLY_REHEARSAL"
        assert harness.input_contract_id == contract.contract_id

    def test_harness_safety_flags_all_false(self):
        policy = _make_policy()
        contract = _build_ready_contract(policy)
        harness = run_rehearsal_harness(policy, contract)
        d = harness.to_dict()
        for key in (
            "execution_performed", "broker_payload_created", "order_ticket_created",
            "paper_broker_called", "broker_called", "dhan_called", "provider_called",
            "runtime_config_mutated", "session_loop_wired",
            "runtime_authority_enabled", "live_order_execution_enabled",
        ):
            assert bool(d.get(key)) is False, f"{key} is not False"

    def test_harness_validation_details_present(self):
        policy = _make_policy()
        contract = _build_ready_contract(policy)
        harness = run_rehearsal_harness(policy, contract)
        assert isinstance(harness.validation_details, dict)
        assert len(harness.validation_details) > 0

    def test_harness_to_dict_version(self):
        policy = _make_policy()
        contract = _build_ready_contract(policy)
        harness = run_rehearsal_harness(policy, contract)
        d = harness.to_dict()
        assert d.get("version") is not None
        assert d.get("harness_type") == "FIXTURE_ONLY_REHEARSAL"


class TestHarnessBlocked:
    def test_non_fixture_policy_source_blocks(self):
        policy = _make_policy()
        policy.source = "runtime"
        harness = run_rehearsal_harness(policy, _build_ready_contract(_make_policy()))
        assert harness.result == HarnessResult.REHEARSAL_BLOCKED

    def test_mutated_ready_contract_blocks_before_rehearsal(self):
        policy = _make_policy()
        contract = _build_ready_contract(policy)
        contract.broker_called = True
        harness = run_rehearsal_harness(policy, contract)
        assert harness.result == HarnessResult.REHEARSAL_BLOCKED
        assert "contract_unsafe_flag:broker_called" in harness.dangerous_flags

    def test_forged_ready_contract_without_bindings_blocks(self):
        policy = _make_policy()
        contract = PaperclipPaperExecutionRehearsalContract(
            mode="FIXTURE_ONLY_REHEARSAL",
            status="REHEARSAL_READY_FOR_CP18_DISABLED_DESIGN_ONLY",
        )
        assert run_rehearsal_harness(policy, contract).result == HarnessResult.REHEARSAL_BLOCKED

    def test_no_contract_blocks(self):
        policy = _make_policy()
        harness = run_rehearsal_harness(policy, contract=None)
        assert harness.result == HarnessResult.REHEARSAL_BLOCKED

    def test_blocked_contract_blocks(self):
        policy = _make_policy()
        contract = build_rehearsal_contract(
            policy,
            cp16_preview=None,
            cp16_contract=None,
            cp15_context=None,
            cp15_audit=None,
            cp14_envelope=None,
            cp13_veto=None,
            cp12_recommendation=None,
        )
        harness = run_rehearsal_harness(policy, contract)
        assert harness.result == HarnessResult.REHEARSAL_BLOCKED

    def test_harness_does_not_execute(self):
        policy = _make_policy()
        contract = _build_ready_contract(policy)
        harness = run_rehearsal_harness(policy, contract)
        assert harness.execution_performed is False
        assert harness.attempted_order_execution is False
        assert harness.attempted_broker_payload_creation is False
        assert harness.attempted_paper_broker_call is False
