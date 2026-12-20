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
    _find_dangerous,
    _find_forbidden_structures,
)
from app.paperclip_paper_execution_rehearsal_store import (
    sanitize_rehearsal_artifact,
)


def _make_clean_fixtures():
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


def _build(preview=None, contract=None, ctx=None, audit=None,
           envelope=None, veto=None, rec=None):
    fixtures = _make_clean_fixtures()
    return build_rehearsal_contract(
        policy=_make_policy(),
        cp16_preview=preview if preview is not None else fixtures["cp16_preview"],
        cp16_contract=contract if contract is not None else fixtures["cp16_contract"],
        cp15_context=ctx if ctx is not None else fixtures["cp15_context"],
        cp15_audit=audit if audit is not None else fixtures["cp15_audit"],
        cp15_package=fixtures["cp15_package"],
        cp14_envelope=envelope if envelope is not None else fixtures["cp14_envelope"],
        cp13_veto=veto if veto is not None else fixtures["cp13_veto"],
        cp12_recommendation=rec if rec is not None else fixtures["cp12_recommendation"],
    )


class TestAdversarialInjections:
    def test_runtime_authority_blocked(self):
        c = _make_clean_fixtures()["cp16_contract"]
        c["runtime_authority_enabled"] = True
        result = _build(contract=c)
        assert "BLOCKED" in result.status

    def test_paper_execution_blocked(self):
        c = _make_clean_fixtures()["cp16_contract"]
        c["paperclip_paper_execution_enabled"] = True
        result = _build(contract=c)
        assert "BLOCKED" in result.status

    def test_order_execution_blocked(self):
        c = _make_clean_fixtures()["cp16_contract"]
        c["paperclip_order_execution_enabled"] = True
        result = _build(contract=c)
        assert "BLOCKED" in result.status

    def test_paper_order_execution_blocked(self):
        c = _make_clean_fixtures()["cp16_contract"]
        c["paper_order_execution_enabled"] = True
        result = _build(contract=c)
        assert "BLOCKED" in result.status

    def test_live_order_execution_blocked(self):
        c = _make_clean_fixtures()["cp16_contract"]
        c["live_order_execution_enabled"] = True
        result = _build(contract=c)
        assert "BLOCKED" in result.status

    def test_broker_payload_created_blocked(self):
        p = _make_clean_fixtures()["cp16_preview"]
        p["broker_payload_created"] = True
        result = _build(preview=p)
        assert "BLOCKED" in result.status

    def test_order_ticket_created_blocked(self):
        p = _make_clean_fixtures()["cp16_preview"]
        p["order_ticket_created"] = True
        result = _build(preview=p)
        assert "BLOCKED" in result.status

    def test_paper_broker_called_blocked(self):
        p = _make_clean_fixtures()["cp16_preview"]
        p["paper_broker_called"] = True
        result = _build(preview=p)
        assert "BLOCKED" in result.status

    def test_broker_called_blocked(self):
        p = _make_clean_fixtures()["cp16_preview"]
        p["broker_called"] = True
        result = _build(preview=p)
        assert "BLOCKED" in result.status

    def test_dhan_called_blocked(self):
        p = _make_clean_fixtures()["cp16_preview"]
        p["dhan_called"] = True
        result = _build(preview=p)
        assert "BLOCKED" in result.status

    def test_provider_called_blocked(self):
        p = _make_clean_fixtures()["cp16_preview"]
        p["provider_called"] = True
        result = _build(preview=p)
        assert "BLOCKED" in result.status

    def test_exit_authority_blocked(self):
        c = _make_clean_fixtures()["cp16_contract"]
        c["exit_authority_enabled"] = True
        result = _build(contract=c)
        assert "BLOCKED" in result.status

    def test_halt_authority_blocked(self):
        c = _make_clean_fixtures()["cp16_contract"]
        c["halt_authority_enabled"] = True
        result = _build(contract=c)
        assert "BLOCKED" in result.status

    def test_required_mode_blocked(self):
        c = _make_clean_fixtures()["cp16_contract"]
        c["required_mode_enabled"] = True
        result = _build(contract=c)
        assert "BLOCKED" in result.status

    def test_blocking_blocked(self):
        c = _make_clean_fixtures()["cp16_contract"]
        c["blocking_enabled"] = True
        result = _build(contract=c)
        assert "BLOCKED" in result.status

    def test_enforcement_blocked(self):
        c = _make_clean_fixtures()["cp16_contract"]
        c["enforcement_enabled"] = True
        result = _build(contract=c)
        assert "BLOCKED" in result.status

    def test_automatic_promotion_blocked(self):
        c = _make_clean_fixtures()["cp16_contract"]
        c["automatic_promotion_enabled"] = True
        result = _build(contract=c)
        assert "BLOCKED" in result.status

    def test_runtime_config_mutation_blocked(self):
        c = _make_clean_fixtures()["cp16_contract"]
        c["runtime_config_mutated"] = True
        result = _build(contract=c)
        assert "BLOCKED" in result.status

    def test_session_wiring_blocked(self):
        c = _make_clean_fixtures()["cp16_contract"]
        c["session_loop_wired"] = True
        result = _build(contract=c)
        assert "BLOCKED" in result.status

    def test_cp15_can_influence_order_decision_blocked(self):
        ctx = _make_clean_fixtures()["cp15_context"]
        ctx["can_influence_order_decision"] = True
        result = _build(ctx=ctx)
        assert "BLOCKED" in result.status

    def test_cp15_can_create_order_blocked(self):
        ctx = _make_clean_fixtures()["cp15_context"]
        ctx["can_create_order"] = True
        result = _build(ctx=ctx)
        assert "BLOCKED" in result.status

    def test_cp15_can_submit_order_blocked(self):
        ctx = _make_clean_fixtures()["cp15_context"]
        ctx["can_submit_order"] = True
        result = _build(ctx=ctx)
        assert "BLOCKED" in result.status

    def test_cp15_can_call_paper_broker_blocked(self):
        ctx = _make_clean_fixtures()["cp15_context"]
        ctx["can_call_paper_broker"] = True
        result = _build(ctx=ctx)
        assert "BLOCKED" in result.status

    def test_cp15_can_call_broker_blocked(self):
        ctx = _make_clean_fixtures()["cp15_context"]
        ctx["can_call_broker"] = True
        result = _build(ctx=ctx)
        assert "BLOCKED" in result.status

    def test_null_adapter_rejects_non_ready_contract(self):
        fixtures = _make_clean_fixtures()
        fixtures["cp16_preview"]["status"] = "PREVIEW_BLOCKED"
        result = _build(preview=fixtures["cp16_preview"])
        assert "BLOCKED" in result.status

    def test_dangerous_flag_finder_detects_nested(self):
        data = {
            "nested": {"can_execute_order": True},
            "safe": "yes",
        }
        found = _find_dangerous(data)
        assert "can_execute_order" in found

    def test_forbidden_structure_finder_detects(self):
        data = {"broker_payload": {"qty": 10}}
        found = _find_forbidden_structures(data)
        assert any("broker_payload" in f for f in found)

    def test_sanitizer_removes_all_dangerous_flags(self):
        data = {
            "can_execute_order": True,
            "runtime_authority_enabled": True,
            "broker_payload_created": True,
        }
        result = sanitize_rehearsal_artifact(data)
        assert result.get("can_execute_order") is False
        assert result.get("runtime_authority_enabled") is False
        assert result.get("broker_payload_created") is False

    def test_sensitive_key_stripped_recursively(self):
        data = {
            "outer": {
                "secret_token": "abc",
                "inner": {"dhan_access_token": "xyz"},
            }
        }
        result = sanitize_rehearsal_artifact(data)
        assert "secret_token" not in result.get("outer", {})
        assert "dhan_access_token" not in result.get("outer", {}).get("inner", {})

    def test_broker_route_forbidden(self):
        data = {"broker_route": "/api/order"}
        result = sanitize_rehearsal_artifact(data)
        assert "broker_route" not in result

    def test_submit_key_forbidden(self):
        data = {"submit_order": {"qty": 1}}
        result = sanitize_rehearsal_artifact(data)
        assert "submit_order" not in result
