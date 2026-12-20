from __future__ import annotations

from app.paperclip_paper_execution_adapter_policy import (
    PaperclipPaperExecutionAdapterPolicy,
    PaperExecutionAdapterMode,
)
from app.paperclip_paper_execution_adapter_contract import (
    PaperclipPaperExecutionAdapterContract,
    build_adapter_contract,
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
    write_adapter_policy,
    write_adapter_contract,
    write_null_adapter,
    write_readiness_preview,
    write_adapter_package,
)
import tempfile
from pathlib import Path


def _full_fixture():
    policy = PaperclipPaperExecutionAdapterPolicy(
        enabled=True, mode="NULL_ADAPTER_TEST_ONLY"
    )
    ctx = {
        "context_id": "cp15-ctx-int-001",
        "mode": "AUDIT_ONLY",
        "status": "AUDIT_ATTACHED_DRY_RUN_CONTEXT_ONLY",
        "audit_only": True,
        "allowed_to_continue": True,
        "can_influence_order_decision": False,
        "can_create_order": False,
        "can_submit_order": False,
        "can_call_paper_broker": False,
        "can_call_broker": False,
        "runtime_authority_enabled": False,
    }
    audit = {
        "audit_id": "cp15-audit-int-001",
        "outcome": "AUDIT_ATTACHED_DRY_RUN_CONTEXT_ONLY",
        "audit_only": True,
        "allowed_to_continue": True,
    }
    env = {
        "envelope_id": "cp14-env-int-001",
        "status": "DRY_RUN_ENVELOPE_READY_FOR_CP15_DESIGN_ONLY",
        "mode": "DRY_RUN_ENVELOPE_ONLY",
        "symbol": "TCS",
        "side": "SELL",
        "timeframe": "15m",
        "market": "NSE_EQUITY",
        "product_scope": "SWING_PAPER_ONLY",
        "session_id": "session-int-001",
        "final30_hash": "def456abc123",
        "fact_packet_hash": "def456abc123",
        "signed_verdict_id": "sv-int-001",
        "signed_verdict_hash": "sv-hash-int-001",
        "cp13_veto_id": "cp13-veto-int-001",
        "cp13_veto_hash": "def456abc123",
        "cp13_status": "ACCEPTED_FOR_CP14_DRY_RUN_ENVELOPE_ONLY",
        "cp12_recommendation_id": "cp12-rec-int-001",
        "cp12_recommendation_hash": "def456abc123",
        "dry_run_envelope_only": True,
        "non_executing": True,
        "non_submittable": True,
        "accepted_for_cp15_design_only": True,
        "broker_payload_forbidden": True,
        "order_ticket_forbidden": True,
        "trade_date": "2026-06-22",
        "evidence_summary": {
            "final30_symbols": ["TCS", "RELIANCE", "HDFCBANK"],
            "target_symbol": "TCS",
            "final30_hash": "def456abc123",
            "fact_packet_hash": "def456abc123",
            "session_id": "session-int-001",
            "signed_verdict_id": "sv-int-001",
            "signed_verdict_hash": "sv-hash-int-001",
        },
    }
    ctx["cp14_envelope_id"] = env["envelope_id"]
    ctx.update({key: env[key] for key in (
        "symbol", "side", "market", "timeframe",
        "product_scope", "session_id", "final30_hash", "fact_packet_hash",
        "signed_verdict_id", "signed_verdict_hash", "cp13_veto_id",
        "cp13_veto_hash", "cp12_recommendation_id", "cp12_recommendation_hash",
    )})
    contract = build_adapter_contract(policy, ctx, audit, env)
    null_adapter = run_null_adapter(policy, contract)
    preview = build_readiness_preview(policy, contract, null_adapter)
    return policy, contract, null_adapter, preview


class TestIntegration:
    def test_full_end_to_end_valid(self):
        policy, contract, null_adapter, preview = _full_fixture()
        assert contract.status == "NULL_ADAPTER_READY_FOR_CP17_FIXTURE_REHEARSAL_ONLY"
        assert null_adapter.result == "REFUSED_EXECUTION_BY_DESIGN"
        assert preview.status == "PREVIEW_READY_FOR_CP17_FIXTURE_REHEARSAL_ONLY"

    def test_policy_flows_through_all_layers(self):
        policy, contract, null_adapter, preview = _full_fixture()
        assert policy.mode == "NULL_ADAPTER_TEST_ONLY"
        assert contract.mode == "NULL_ADAPTER_TEST_ONLY"
        assert null_adapter.mode == "NULL_ADAPTER_TEST_ONLY"

    def test_contract_carries_cp15_evidence(self):
        _, contract, _, _ = _full_fixture()
        assert contract.cp15_bridge_context_id == "cp15-ctx-int-001"
        assert contract.cp15_bridge_audit_id == "cp15-audit-int-001"
        assert contract.cp14_envelope_id == "cp14-env-int-001"
        assert contract.cp13_veto_id == "cp13-veto-int-001"
        assert contract.cp12_recommendation_id == "cp12-rec-int-001"

    def test_null_adapter_carries_contract_ref(self):
        _, contract, null_adapter, _ = _full_fixture()
        assert null_adapter.input_contract_id == contract.contract_id
        assert null_adapter.input_contract_hash != ""

    def test_preview_carries_contract_and_adapter_ref(self):
        _, contract, null_adapter, preview = _full_fixture()
        assert preview.contract_id == contract.contract_id
        assert preview.null_adapter_id == null_adapter.adapter_id
        assert preview.symbol == "TCS"
        assert preview.side == "SELL"
        assert preview.timeframe == "15m"

    def test_write_all_artifacts_atomically(self):
        policy, contract, null_adapter, preview = _full_fixture()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_adapter_policy(policy.to_dict(), project_root=root)
            write_adapter_contract(contract.to_dict(), project_root=root)
            write_null_adapter(null_adapter.to_dict(), project_root=root)
            write_readiness_preview(preview.to_dict(), project_root=root)
            write_adapter_package(
                policy.to_dict(), contract.to_dict(),
                null_adapter.to_dict(), preview.to_dict(),
                project_root=root,
            )
            dd = root / "data" / "paperclip_paper_execution_adapter"
            assert (dd / "latest_paper_execution_adapter_policy.json").exists()
            assert (dd / "latest_paper_execution_adapter_contract.json").exists()
            assert (dd / "latest_paper_execution_null_adapter.json").exists()
            assert (dd / "latest_paper_execution_readiness_preview.json").exists()
            assert (dd / "latest_paper_execution_adapter_package.json").exists()

    def test_swing_product_scope_valid(self):
        policy = PaperclipPaperExecutionAdapterPolicy(
            enabled=True, mode="NULL_ADAPTER_TEST_ONLY"
        )
        ctx = {
            "context_id": "c1", "mode": "AUDIT_ONLY",
            "status": "AUDIT_ATTACHED_DRY_RUN_CONTEXT_ONLY",
            "audit_only": True, "allowed_to_continue": True,
            "can_influence_order_decision": False, "can_create_order": False,
            "can_submit_order": False, "can_call_paper_broker": False,
            "can_call_broker": False, "runtime_authority_enabled": False,
        }
        audit = {"audit_id": "a1", "outcome": "AUDIT_ATTACHED_DRY_RUN_CONTEXT_ONLY", "audit_only": True, "allowed_to_continue": True}
        env = {
            "envelope_id": "e1",
            "status": "DRY_RUN_ENVELOPE_READY_FOR_CP15_DESIGN_ONLY",
            "mode": "DRY_RUN_ENVELOPE_ONLY",
            "symbol": "TCS", "side": "BUY",
            "timeframe": "5m", "market": "NSE_EQUITY",
            "product_scope": "SWING_PAPER_ONLY",
            "session_id": "s1", "final30_hash": "h1",
            "fact_packet_hash": "h1",
            "signed_verdict_id": "sv1", "signed_verdict_hash": "sh1",
            "cp13_veto_id": "cv1", "cp13_veto_hash": "h1",
            "cp13_status": "ACCEPTED_FOR_CP14_DRY_RUN_ENVELOPE_ONLY",
            "cp12_recommendation_id": "cr1",
            "cp12_recommendation_hash": "h1",
            "dry_run_envelope_only": True, "non_executing": True,
            "non_submittable": True, "accepted_for_cp15_design_only": True,
            "broker_payload_forbidden": True, "order_ticket_forbidden": True,
            "trade_date": "2026-06-22",
            "evidence_summary": {
                "final30_symbols": ["TCS", "RELIANCE"],
                "target_symbol": "TCS",
                "final30_hash": "h1",
                "fact_packet_hash": "h1",
                "session_id": "s1",
                "signed_verdict_id": "sv1", "signed_verdict_hash": "sh1",
            },
        }
        ctx.update(env)
        ctx["cp14_envelope_id"] = env["envelope_id"]
        ctx["mode"] = "AUDIT_ONLY"
        ctx["status"] = "AUDIT_ATTACHED_DRY_RUN_CONTEXT_ONLY"
        contract = build_adapter_contract(policy, ctx, audit, env)
        assert contract.status == "NULL_ADAPTER_READY_FOR_CP17_FIXTURE_REHEARSAL_ONLY"
