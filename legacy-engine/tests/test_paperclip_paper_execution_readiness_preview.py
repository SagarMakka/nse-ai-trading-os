from __future__ import annotations

from app.paperclip_paper_execution_adapter_policy import (
    PaperclipPaperExecutionAdapterPolicy,
    DANGEROUS_FLAGS,
)
from app.paperclip_paper_execution_adapter_contract import (
    PaperclipPaperExecutionAdapterContract,
    build_adapter_contract,
)
from app.paperclip_paper_execution_null_adapter import (
    PaperclipPaperExecutionNullAdapter,
    run_null_adapter,
    NullAdapterResult,
)
from app.paperclip_paper_execution_readiness_preview import (
    PaperclipPaperExecutionReadinessPreview,
    build_readiness_preview,
    ReadinessPreviewStatus,
    ReadinessPreviewNextStep,
)


def _ready_policy():
    return PaperclipPaperExecutionAdapterPolicy(
        enabled=True, mode="NULL_ADAPTER_TEST_ONLY"
    )


def _ready_contract_and_adapter():
    policy = _ready_policy()
    ctx = {
        "context_id": "cp15-ctx-test-001",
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
        "audit_id": "cp15-audit-test-001",
        "outcome": "AUDIT_ATTACHED_DRY_RUN_CONTEXT_ONLY",
        "audit_only": True,
        "allowed_to_continue": True,
    }
    env = {
        "envelope_id": "cp14-env-test-001",
        "status": "DRY_RUN_ENVELOPE_READY_FOR_CP15_DESIGN_ONLY",
        "mode": "DRY_RUN_ENVELOPE_ONLY",
        "symbol": "RELIANCE",
        "side": "BUY",
        "timeframe": "5m",
        "market": "NSE_EQUITY",
        "product_scope": "INTRADAY_PAPER_ONLY",
        "session_id": "session-test-001",
        "final30_hash": "abc123",
        "fact_packet_hash": "abc123",
        "signed_verdict_id": "sv-test-001",
        "signed_verdict_hash": "sv-hash-001",
        "cp13_veto_id": "cp13-veto-test-001",
        "cp13_veto_hash": "abc123",
        "cp13_status": "ACCEPTED_FOR_CP14_DRY_RUN_ENVELOPE_ONLY",
        "cp12_recommendation_id": "cp12-rec-test-001",
        "cp12_recommendation_hash": "abc123",
        "dry_run_envelope_only": True,
        "non_executing": True,
        "non_submittable": True,
        "accepted_for_cp15_design_only": True,
        "broker_payload_forbidden": True,
        "order_ticket_forbidden": True,
        "trade_date": "2026-06-22",
        "evidence_summary": {
            "final30_symbols": ["RELIANCE", "TCS", "HDFCBANK"],
            "target_symbol": "RELIANCE",
            "final30_hash": "abc123",
            "fact_packet_hash": "abc123",
            "session_id": "session-test-001",
            "signed_verdict_id": "sv-test-001",
            "signed_verdict_hash": "sv-hash-001",
        },
    }
    ctx.update(env)
    ctx["cp14_envelope_id"] = env["envelope_id"]
    ctx["mode"] = "AUDIT_ONLY"
    ctx["status"] = "AUDIT_ATTACHED_DRY_RUN_CONTEXT_ONLY"
    contract = build_adapter_contract(policy, ctx, audit, env)
    adapter = run_null_adapter(policy, contract)
    return contract, adapter


class TestReadinessPreviewDefaults:
    def test_default_disabled(self):
        p = PaperclipPaperExecutionReadinessPreview()
        assert p.status == "NO_PREVIEW_DISABLED"
        assert p.broker_payload is None
        assert p.order_ticket is None
        assert p.executable_quantity is None
        assert p.executable_price is None
        assert p.order_type is None
        assert p.advisory_only is True
        assert p.not_broker_usable is True
        assert p.non_executing is True

    def test_force_safety_flags(self):
        p = PaperclipPaperExecutionReadinessPreview(
            broker_payload={}, order_ticket={},
            executable_quantity=100, executable_price=500.0,
            order_type="MARKET", advisory_only=False,
        )
        assert p.broker_payload is None
        assert p.order_ticket is None
        assert p.executable_quantity is None
        assert p.executable_price is None
        assert p.order_type is None
        assert p.advisory_only is True
        assert p.non_executing is True
        for flag in DANGEROUS_FLAGS:
            val = getattr(p, flag, None)
            if val is not None:
                assert val is False

    def test_to_dict_all_null(self):
        p = PaperclipPaperExecutionReadinessPreview()
        d = p.to_dict()
        assert d["broker_payload"] is None
        assert d["order_ticket"] is None
        assert d["executable_quantity"] is None
        assert d["executable_price"] is None
        assert d["order_type"] is None
        assert d["advisory_only"] is True
        assert d["not_broker_usable"] is True


class TestBuildReadinessPreview:
    def test_disabled_policy_no_preview(self):
        policy = PaperclipPaperExecutionAdapterPolicy()
        preview = build_readiness_preview(policy)
        assert preview.status == "NO_PREVIEW_DISABLED"

    def test_missing_contract_blocked(self):
        policy = _ready_policy()
        preview = build_readiness_preview(policy, None, None)
        assert preview.status == "PREVIEW_BLOCKED"

    def test_contract_not_ready_blocked(self):
        policy = _ready_policy()
        contract = PaperclipPaperExecutionAdapterContract()
        adapter = PaperclipPaperExecutionNullAdapter()
        preview = build_readiness_preview(policy, contract, adapter)
        assert preview.status == "PREVIEW_BLOCKED"

    def test_adapter_not_refused_blocked(self):
        policy = _ready_policy()
        contract = PaperclipPaperExecutionAdapterContract(
            status="NULL_ADAPTER_READY_FOR_CP17_FIXTURE_REHEARSAL_ONLY"
        )
        adapter = PaperclipPaperExecutionNullAdapter()
        preview = build_readiness_preview(policy, contract, adapter)
        assert preview.status == "PREVIEW_BLOCKED"
        assert any("null_adapter_not_refused" in str(f) for f in preview.dangerous_flags)

    def test_valid_produces_preview(self):
        policy = _ready_policy()
        contract, adapter = _ready_contract_and_adapter()
        preview = build_readiness_preview(policy, contract, adapter)
        assert preview.status == "PREVIEW_READY_FOR_CP17_FIXTURE_REHEARSAL_ONLY"
        assert preview.next_step == "CP17_FIXTURE_ONLY_REHEARSAL_DESIGN"
        assert preview.contract_id == contract.contract_id
        assert preview.null_adapter_id == adapter.adapter_id
        assert preview.symbol == "RELIANCE"
        assert preview.side == "BUY"

    def test_preview_has_advisory_metadata_only(self):
        policy = _ready_policy()
        contract, adapter = _ready_contract_and_adapter()
        preview = build_readiness_preview(policy, contract, adapter)
        assert preview.advisory_quantity_metadata.get("advisory_only") is True
        assert preview.advisory_risk_metadata.get("advisory_only") is True
        assert preview.broker_payload is None
        assert preview.order_ticket is None
        assert preview.executable_quantity is None
        assert preview.executable_price is None
        assert preview.order_type is None
        assert preview.not_broker_usable is True
        assert preview.non_executing is True
        assert preview.non_submittable is True
