from __future__ import annotations

from app.paperclip_paper_execution_adapter_policy import (
    PaperclipPaperExecutionAdapterPolicy,
    PaperExecutionAdapterMode,
    DANGEROUS_FLAGS,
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
    sanitize_adapter_artifact,
)


def _ready_policy():
    return PaperclipPaperExecutionAdapterPolicy(
        enabled=True, mode="NULL_ADAPTER_TEST_ONLY"
    )


def _valid_fixture():
    policy = _ready_policy()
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
        "symbol": "RELIANCE", "side": "BUY",
        "timeframe": "5m", "market": "NSE_EQUITY",
        "product_scope": "INTRADAY_PAPER_ONLY",
        "session_id": "s1", "final30_hash": "h1",
        "fact_packet_hash": "h1",
        "signed_verdict_id": "sv1", "signed_verdict_hash": "sh1",
        "cp13_veto_id": "cv1", "cp13_veto_hash": "h1",
        "cp13_status": "ACCEPTED_FOR_CP14_DRY_RUN_ENVELOPE_ONLY",
        "cp12_recommendation_id": "cr1", "cp12_recommendation_hash": "h1",
        "dry_run_envelope_only": True, "non_executing": True,
        "non_submittable": True, "accepted_for_cp15_design_only": True,
        "broker_payload_forbidden": True, "order_ticket_forbidden": True,
        "trade_date": "2026-06-22",
        "evidence_summary": {
            "final30_symbols": ["RELIANCE", "TCS", "HDFCBANK"],
            "target_symbol": "RELIANCE",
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
    return policy, ctx, audit, env


class TestNoExecution:
    def test_policy_cannot_execute(self):
        p = PaperclipPaperExecutionAdapterPolicy()
        assert p.can_execute_order is False
        assert p.can_submit_to_broker is False

    def test_policy_force_false_execution_flags(self):
        p = PaperclipPaperExecutionAdapterPolicy(
            enabled=True, mode="NULL_ADAPTER_TEST_ONLY",
            can_execute_order=True, can_submit_to_broker=True,
        )
        assert p.can_execute_order is False
        assert p.can_submit_to_broker is False

    def test_policy_to_dict_execution_flags_false(self):
        p = PaperclipPaperExecutionAdapterPolicy(
            enabled=True, mode="NULL_ADAPTER_TEST_ONLY"
        )
        d = p.to_dict()
        assert d["can_execute_order"] is False
        assert d["can_submit_to_broker"] is False

    def test_contract_cannot_execute(self):
        c = PaperclipPaperExecutionAdapterContract()
        assert c.non_executing is True
        assert c.non_submittable is True
        assert c.cannot_create_order is True
        assert c.cannot_submit_order is True

    def test_contract_to_dict_no_execution(self):
        c = PaperclipPaperExecutionAdapterContract()
        d = c.to_dict()
        assert d["non_executing"] is True
        assert d["non_submittable"] is True
        assert d["cannot_create_order"] is True
        assert d["cannot_submit_order"] is True

    def test_contract_ready_only_for_cp17_rehearsal(self):
        policy, ctx, audit, env = _valid_fixture()
        contract = build_adapter_contract(policy, ctx, audit, env)
        assert "FIXTURE_REHEARSAL_ONLY" in contract.status
        assert "FIXTURE" in contract.next_step

    def test_null_adapter_refuses_by_design(self):
        policy, ctx, audit, env = _valid_fixture()
        contract = build_adapter_contract(policy, ctx, audit, env)
        adapter = run_null_adapter(policy, contract)
        assert adapter.result == "REFUSED_EXECUTION_BY_DESIGN"
        assert adapter.execution_performed is False
        assert adapter.attempted_order_execution is False

    def test_null_adapter_no_broker_attempts(self):
        policy, ctx, audit, env = _valid_fixture()
        contract = build_adapter_contract(policy, ctx, audit, env)
        adapter = run_null_adapter(policy, contract)
        assert adapter.attempted_broker_payload_creation is False
        assert adapter.attempted_order_ticket_creation is False
        assert adapter.attempted_paper_broker_call is False
        assert adapter.attempted_broker_call is False
        assert adapter.attempted_dhan_call is False

    def test_preview_has_no_executable_fields(self):
        policy, ctx, audit, env = _valid_fixture()
        contract = build_adapter_contract(policy, ctx, audit, env)
        adapter = run_null_adapter(policy, contract)
        preview = build_readiness_preview(policy, contract, adapter)
        assert preview.broker_payload is None
        assert preview.order_ticket is None
        assert preview.executable_quantity is None
        assert preview.executable_price is None
        assert preview.order_type is None
        assert preview.non_executing is True
        assert preview.non_submittable is True
        assert preview.not_broker_usable is True

    def test_sanitizer_strips_executable_fields(self):
        data = {
            "broker_payload": {"symbol": "RELIANCE"},
            "order_ticket": {"id": 1},
            "executable_quantity": 100,
            "executable_price": 2500.50,
            "order_type": "MARKET",
            "safe_key": "keep",
        }
        sanitized = sanitize_adapter_artifact(data)
        assert "broker_payload" not in sanitized
        assert "order_ticket" not in sanitized
        assert "executable_quantity" not in sanitized
        assert "executable_price" not in sanitized
        assert "order_type" not in sanitized
        assert sanitized["safe_key"] == "keep"

    def test_no_dangerous_flag_true_in_policy_dict(self):
        p = PaperclipPaperExecutionAdapterPolicy()
        d = p.to_dict()
        for flag in DANGEROUS_FLAGS:
            if flag in d:
                assert d[flag] is False, f"{flag} is not False"

    def test_no_dangerous_flag_true_in_contract_dict(self):
        c = PaperclipPaperExecutionAdapterContract()
        d = c.to_dict()
        for flag in DANGEROUS_FLAGS:
            assert d.get(flag, False) is False, f"{flag} is not False"

    def test_no_dangerous_flag_true_in_null_adapter_dict(self):
        a = PaperclipPaperExecutionNullAdapter()
        d = a.to_dict()
        for flag in DANGEROUS_FLAGS:
            key = flag
            if key in d:
                assert d[key] is False, f"{flag} is not False"

    def test_no_dangerous_flag_true_in_preview_dict(self):
        p = PaperclipPaperExecutionReadinessPreview()
        d = p.to_dict()
        for flag in DANGEROUS_FLAGS:
            if flag in d:
                assert d[flag] is False, f"{flag} is not False"
