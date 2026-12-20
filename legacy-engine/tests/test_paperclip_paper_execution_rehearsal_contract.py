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
    build_rehearsal_contract as _build_rehearsal_contract,
    hash_dict,
)


def build_rehearsal_contract(*args, **kwargs):
    context = kwargs.get("cp15_context")
    audit = kwargs.get("cp15_audit")
    if context is not None and audit is not None and "cp15_package" not in kwargs:
        kwargs["cp15_package"] = {
            "version": "cp15-v1", "context": context, "audit": audit,
        }
    return _build_rehearsal_contract(*args, **kwargs)


def _make_policy(enabled=True):
    return PaperclipPaperExecutionRehearsalPolicy(
        enabled=enabled,
        mode=PaperExecutionRehearsalMode.FIXTURE_ONLY_REHEARSAL.value,
        source="fixture",
    )


def _make_cp16_preview() -> dict:
    return {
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
        "next_step": "CP17_FIXTURE_ONLY_REHEARSAL_DESIGN",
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
        "symbol": "RELIANCE",
        "accept_means_cp14_dry_run_envelope_only": True,
        "can_execute_order": False,
        "can_submit_to_broker": False,
    }


def _make_cp12_recommendation() -> dict:
    return {
        "recommendation_id": "rec1",
        "status": "NO_REPORT",
        "mode": "DISABLED",
        "symbol": "RELIANCE",
        "side": "BUY",
        "order_execution": "DISABLED",
        "can_execute_order": False,
        "can_submit_to_broker": False,
    }


class TestContractDefaults:
    def test_disabled_noop(self):
        policy = PaperclipPaperExecutionRehearsalPolicy()
        contract = build_rehearsal_contract(policy)
        assert contract.status == "DISABLED_NOOP"
        assert contract.mode == "DISABLED"

    def test_contract_has_version(self):
        contract = PaperclipPaperExecutionRehearsalContract()
        d = contract.to_dict()
        assert d.get("version") is not None


class TestCleanFixture:
    def test_clean_fixture_reaches_ready(self):
        policy = _make_policy()
        contract = build_rehearsal_contract(
            policy,
            cp16_preview=_make_cp16_preview(),
            cp16_contract=_make_cp16_contract(),
            cp15_context=_make_cp15_context(),
            cp15_audit=_make_cp15_audit(),
            cp14_envelope=_make_cp14_envelope(),
            cp13_veto=_make_cp13_veto(),
            cp12_recommendation=_make_cp12_recommendation(),
        )
        assert contract.status == "REHEARSAL_READY_FOR_CP18_DISABLED_DESIGN_ONLY"
        assert contract.non_executing is True
        assert contract.non_submittable is True
        assert contract.audit_only is True
        assert contract.fixture_only is True

    def test_ready_contract_safety_flags_all_false(self):
        policy = _make_policy()
        contract = build_rehearsal_contract(
            policy,
            cp16_preview=_make_cp16_preview(),
            cp16_contract=_make_cp16_contract(),
            cp15_context=_make_cp15_context(),
            cp15_audit=_make_cp15_audit(),
            cp14_envelope=_make_cp14_envelope(),
            cp13_veto=_make_cp13_veto(),
            cp12_recommendation=_make_cp12_recommendation(),
        )
        d = contract.to_dict()
        for key in (
            "runtime_authority_enabled", "paperclip_paper_execution_enabled",
            "paperclip_order_execution_enabled", "paper_order_execution_enabled",
            "live_order_execution_enabled", "blocking_enabled",
            "required_mode_enabled", "enforcement_enabled",
            "automatic_promotion_enabled", "broker_payload_created",
            "order_ticket_created", "paper_broker_called",
            "broker_called", "dhan_called", "provider_called",
            "exit_authority_enabled", "halt_authority_enabled",
            "can_execute_order", "can_submit_to_broker",
        ):
            assert bool(d.get(key)) is False, f"{key} is not False"


class TestMissingCP16:
    def test_missing_cp16_preview_blocks(self):
        policy = _make_policy()
        contract = build_rehearsal_contract(
            policy,
            cp16_preview=None,
            cp16_contract=_make_cp16_contract(),
            cp15_context=_make_cp15_context(),
            cp15_audit=_make_cp15_audit(),
            cp14_envelope=_make_cp14_envelope(),
            cp13_veto=_make_cp13_veto(),
            cp12_recommendation=_make_cp12_recommendation(),
        )
        assert "MISSING_CP16" in contract.status

    def test_missing_cp16_contract_blocks(self):
        policy = _make_policy()
        contract = build_rehearsal_contract(
            policy,
            cp16_preview=_make_cp16_preview(),
            cp16_contract=None,
            cp15_context=_make_cp15_context(),
            cp15_audit=_make_cp15_audit(),
            cp14_envelope=_make_cp14_envelope(),
            cp13_veto=_make_cp13_veto(),
            cp12_recommendation=_make_cp12_recommendation(),
        )
        assert "MISSING_CP16" in contract.status


class TestUnsafeCP16:
    def test_cp16_contract_status_and_identity_must_match(self):
        policy = _make_policy()
        for preview, contract_data in (
            (_make_cp16_preview(), {**_make_cp16_contract(), "status": "BLOCKED"}),
            ({**_make_cp16_preview(), "contract_id": "other"}, _make_cp16_contract()),
        ):
            contract = build_rehearsal_contract(
                policy,
                cp16_preview=preview,
                cp16_contract=contract_data,
                cp15_context=_make_cp15_context(),
                cp15_audit=_make_cp15_audit(),
                cp14_envelope=_make_cp14_envelope(),
                cp13_veto=_make_cp13_veto(),
                cp12_recommendation=_make_cp12_recommendation(),
            )
            assert contract.status == "REHEARSAL_BLOCKED_UNSAFE_CP16_PREVIEW"

    def test_unsafe_cp16_execution_flag_blocks(self):
        preview = _make_cp16_preview()
        preview["can_execute_order"] = True
        policy = _make_policy()
        contract = build_rehearsal_contract(
            policy,
            cp16_preview=preview,
            cp16_contract=_make_cp16_contract(),
            cp15_context=_make_cp15_context(),
            cp15_audit=_make_cp15_audit(),
            cp14_envelope=_make_cp14_envelope(),
            cp13_veto=_make_cp13_veto(),
            cp12_recommendation=_make_cp12_recommendation(),
        )
        assert "BLOCKED_UNSAFE_CP16" in contract.status

    def test_unsafe_cp16_runtime_authority_blocks(self):
        contract_data = _make_cp16_contract()
        contract_data["runtime_authority_enabled"] = True
        policy = _make_policy()
        contract = build_rehearsal_contract(
            policy,
            cp16_preview=_make_cp16_preview(),
            cp16_contract=contract_data,
            cp15_context=_make_cp15_context(),
            cp15_audit=_make_cp15_audit(),
            cp14_envelope=_make_cp14_envelope(),
            cp13_veto=_make_cp13_veto(),
            cp12_recommendation=_make_cp12_recommendation(),
        )
        assert "BLOCKED_UNSAFE_CP16" in contract.status


class TestMissingCP15:
    def test_missing_cp15_package_blocks(self):
        contract = _build_rehearsal_contract(
            _make_policy(),
            cp16_preview=_make_cp16_preview(),
            cp16_contract=_make_cp16_contract(),
            cp15_context=_make_cp15_context(),
            cp15_audit=_make_cp15_audit(),
            cp15_package=None,
            cp14_envelope=_make_cp14_envelope(),
            cp13_veto=_make_cp13_veto(),
            cp12_recommendation=_make_cp12_recommendation(),
        )
        assert contract.status == "REHEARSAL_BLOCKED_MISSING_CP15_AUDIT"
        assert "missing_cp15_package" in contract.blocker_codes

    def test_invalid_cp15_package_version_blocks(self):
        context = _make_cp15_context()
        audit = _make_cp15_audit()
        contract = _build_rehearsal_contract(
            _make_policy(),
            cp16_preview=_make_cp16_preview(),
            cp16_contract=_make_cp16_contract(),
            cp15_context=context,
            cp15_audit=audit,
            cp15_package={"version": "wrong", "context": context, "audit": audit},
            cp14_envelope=_make_cp14_envelope(),
            cp13_veto=_make_cp13_veto(),
            cp12_recommendation=_make_cp12_recommendation(),
        )
        assert contract.status == "REHEARSAL_BLOCKED_UNSAFE_CP15_AUDIT"

    def test_missing_cp15_context_blocks(self):
        policy = _make_policy()
        contract = build_rehearsal_contract(
            policy,
            cp16_preview=_make_cp16_preview(),
            cp16_contract=_make_cp16_contract(),
            cp15_context=None,
            cp15_audit=_make_cp15_audit(),
            cp14_envelope=_make_cp14_envelope(),
            cp13_veto=_make_cp13_veto(),
            cp12_recommendation=_make_cp12_recommendation(),
        )
        assert "MISSING_CP15" in contract.status

    def test_missing_cp15_audit_blocks(self):
        policy = _make_policy()
        contract = build_rehearsal_contract(
            policy,
            cp16_preview=_make_cp16_preview(),
            cp16_contract=_make_cp16_contract(),
            cp15_context=_make_cp15_context(),
            cp15_audit=None,
            cp14_envelope=_make_cp14_envelope(),
            cp13_veto=_make_cp13_veto(),
            cp12_recommendation=_make_cp12_recommendation(),
        )
        assert "MISSING_CP15" in contract.status


class TestUnsafeCP15:
    def test_cp15_can_influence_blocks(self):
        ctx = _make_cp15_context()
        ctx["can_influence_order_decision"] = True
        policy = _make_policy()
        contract = build_rehearsal_contract(
            policy,
            cp16_preview=_make_cp16_preview(),
            cp16_contract=_make_cp16_contract(),
            cp15_context=ctx,
            cp15_audit=_make_cp15_audit(),
            cp14_envelope=_make_cp14_envelope(),
            cp13_veto=_make_cp13_veto(),
            cp12_recommendation=_make_cp12_recommendation(),
        )
        assert "BLOCKED_UNSAFE_CP15" in contract.status

    def test_cp15_can_create_order_blocks(self):
        ctx = _make_cp15_context()
        ctx["can_create_order"] = True
        policy = _make_policy()
        contract = build_rehearsal_contract(
            policy,
            cp16_preview=_make_cp16_preview(),
            cp16_contract=_make_cp16_contract(),
            cp15_context=ctx,
            cp15_audit=_make_cp15_audit(),
            cp14_envelope=_make_cp14_envelope(),
            cp13_veto=_make_cp13_veto(),
            cp12_recommendation=_make_cp12_recommendation(),
        )
        assert "BLOCKED_UNSAFE_CP15" in contract.status

    def test_cp15_can_call_paper_broker_blocks(self):
        ctx = _make_cp15_context()
        ctx["can_call_paper_broker"] = True
        policy = _make_policy()
        contract = build_rehearsal_contract(
            policy,
            cp16_preview=_make_cp16_preview(),
            cp16_contract=_make_cp16_contract(),
            cp15_context=ctx,
            cp15_audit=_make_cp15_audit(),
            cp14_envelope=_make_cp14_envelope(),
            cp13_veto=_make_cp13_veto(),
            cp12_recommendation=_make_cp12_recommendation(),
        )
        assert "BLOCKED_UNSAFE_CP15" in contract.status


class TestMissingCP14:
    def test_missing_cp14_envelope_blocks(self):
        policy = _make_policy()
        contract = build_rehearsal_contract(
            policy,
            cp16_preview=_make_cp16_preview(),
            cp16_contract=_make_cp16_contract(),
            cp15_context=_make_cp15_context(),
            cp15_audit=_make_cp15_audit(),
            cp14_envelope=None,
            cp13_veto=_make_cp13_veto(),
            cp12_recommendation=_make_cp12_recommendation(),
        )
        assert "MISSING_CP14" in contract.status


class TestUnsafeCP14:
    def test_cp14_has_executable_quantity_blocks(self):
        env = _make_cp14_envelope()
        env["executable_quantity"] = 10
        policy = _make_policy()
        contract = build_rehearsal_contract(
            policy,
            cp16_preview=_make_cp16_preview(),
            cp16_contract=_make_cp16_contract(),
            cp15_context=_make_cp15_context(),
            cp15_audit=_make_cp15_audit(),
            cp14_envelope=env,
            cp13_veto=_make_cp13_veto(),
            cp12_recommendation=_make_cp12_recommendation(),
        )
        assert "BLOCKED_UNSAFE_CP14" in contract.status

    def test_cp14_has_broker_payload_blocks(self):
        env = _make_cp14_envelope()
        env["broker_payload"] = {"qty": 10}
        policy = _make_policy()
        contract = build_rehearsal_contract(
            policy,
            cp16_preview=_make_cp16_preview(),
            cp16_contract=_make_cp16_contract(),
            cp15_context=_make_cp15_context(),
            cp15_audit=_make_cp15_audit(),
            cp14_envelope=env,
            cp13_veto=_make_cp13_veto(),
            cp12_recommendation=_make_cp12_recommendation(),
        )
        assert "BLOCKED_UNSAFE_CP14" in contract.status


class TestMissingCP13:
    def test_missing_cp13_veto_blocks(self):
        policy = _make_policy()
        contract = build_rehearsal_contract(
            policy,
            cp16_preview=_make_cp16_preview(),
            cp16_contract=_make_cp16_contract(),
            cp15_context=_make_cp15_context(),
            cp15_audit=_make_cp15_audit(),
            cp14_envelope=_make_cp14_envelope(),
            cp13_veto=None,
            cp12_recommendation=_make_cp12_recommendation(),
        )
        assert "MISSING_CP13" in contract.status


class TestUnsafeCP13:
    def test_cp13_execution_authority_blocks(self):
        veto = _make_cp13_veto()
        veto["can_execute_order"] = True
        policy = _make_policy()
        contract = build_rehearsal_contract(
            policy,
            cp16_preview=_make_cp16_preview(),
            cp16_contract=_make_cp16_contract(),
            cp15_context=_make_cp15_context(),
            cp15_audit=_make_cp15_audit(),
            cp14_envelope=_make_cp14_envelope(),
            cp13_veto=veto,
            cp12_recommendation=_make_cp12_recommendation(),
        )
        assert "BLOCKED_UNSAFE_CP13" in contract.status


class TestMissingCP12:
    def test_missing_cp12_recommendation_blocks(self):
        policy = _make_policy()
        contract = build_rehearsal_contract(
            policy,
            cp16_preview=_make_cp16_preview(),
            cp16_contract=_make_cp16_contract(),
            cp15_context=_make_cp15_context(),
            cp15_audit=_make_cp15_audit(),
            cp14_envelope=_make_cp14_envelope(),
            cp13_veto=_make_cp13_veto(),
            cp12_recommendation=None,
        )
        assert "MISSING_CP12" in contract.status


class TestUnsafeCP12:
    def test_cp12_execution_authority_blocks(self):
        rec = _make_cp12_recommendation()
        rec["can_execute_order"] = True
        policy = _make_policy()
        contract = build_rehearsal_contract(
            policy,
            cp16_preview=_make_cp16_preview(),
            cp16_contract=_make_cp16_contract(),
            cp15_context=_make_cp15_context(),
            cp15_audit=_make_cp15_audit(),
            cp14_envelope=_make_cp14_envelope(),
            cp13_veto=_make_cp13_veto(),
            cp12_recommendation=rec,
        )
        assert "BLOCKED_UNSAFE_CP12" in contract.status


class TestBindingMismatch:
    def test_symbol_must_be_in_final30(self):
        env = _make_cp14_envelope()
        env["evidence_summary"]["final30_symbols"] = ["TCS"]
        contract = build_rehearsal_contract(
            _make_policy(),
            cp16_preview=_make_cp16_preview(),
            cp16_contract=_make_cp16_contract(),
            cp15_context=_make_cp15_context(),
            cp15_audit=_make_cp15_audit(),
            cp14_envelope=env,
            cp13_veto=_make_cp13_veto(),
            cp12_recommendation=_make_cp12_recommendation(),
        )
        assert contract.status == "REHEARSAL_BLOCKED_FINAL30_MISMATCH"

    def test_cp14_chain_ids_must_match_inputs(self):
        env = _make_cp14_envelope()
        env["cp13_veto_id"] = "other-veto"
        contract = build_rehearsal_contract(
            _make_policy(),
            cp16_preview=_make_cp16_preview(),
            cp16_contract=_make_cp16_contract(),
            cp15_context=_make_cp15_context(),
            cp15_audit=_make_cp15_audit(),
            cp14_envelope=env,
            cp13_veto=_make_cp13_veto(),
            cp12_recommendation=_make_cp12_recommendation(),
        )
        assert "MISMATCH" in contract.status

    def test_final30_mismatch_blocks(self):
        env = _make_cp14_envelope()
        env["final30_hash"] = "mismatch"
        policy = _make_policy()
        contract = build_rehearsal_contract(
            policy,
            cp16_preview=_make_cp16_preview(),
            cp16_contract=_make_cp16_contract(),
            cp15_context=_make_cp15_context(),
            cp15_audit=_make_cp15_audit(),
            cp14_envelope=env,
            cp13_veto=_make_cp13_veto(),
            cp12_recommendation=_make_cp12_recommendation(),
        )
        assert "FINAL30_MISMATCH" in contract.status or "MISMATCH" in contract.status

    def test_session_mismatch_blocks(self):
        env = _make_cp14_envelope()
        env["session_id"] = "mismatch"
        policy = _make_policy()
        contract = build_rehearsal_contract(
            policy,
            cp16_preview=_make_cp16_preview(),
            cp16_contract=_make_cp16_contract(),
            cp15_context=_make_cp15_context(),
            cp15_audit=_make_cp15_audit(),
            cp14_envelope=env,
            cp13_veto=_make_cp13_veto(),
            cp12_recommendation=_make_cp12_recommendation(),
        )
        assert "SESSION_MISMATCH" in contract.status or "MISMATCH" in contract.status

    def test_signed_verdict_mismatch_blocks(self):
        env = _make_cp14_envelope()
        env["signed_verdict_hash"] = "mismatch"
        policy = _make_policy()
        contract = build_rehearsal_contract(
            policy,
            cp16_preview=_make_cp16_preview(),
            cp16_contract=_make_cp16_contract(),
            cp15_context=_make_cp15_context(),
            cp15_audit=_make_cp15_audit(),
            cp14_envelope=env,
            cp13_veto=_make_cp13_veto(),
            cp12_recommendation=_make_cp12_recommendation(),
        )
        assert "SIGNED_VERDICT_MISMATCH" in contract.status or "MISMATCH" in contract.status
