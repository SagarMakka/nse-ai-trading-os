from __future__ import annotations

from app.paperclip_paper_execution_adapter_policy import (
    PaperclipPaperExecutionAdapterPolicy,
    PaperExecutionAdapterMode,
    PaperExecutionAdapterStatus,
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


def _ready_policy():
    return PaperclipPaperExecutionAdapterPolicy(
        enabled=True, mode="NULL_ADAPTER_TEST_ONLY"
    )


def _ready_contract():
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
    return build_adapter_contract(policy, ctx, audit, env)


class TestNullAdapterDefaults:
    def test_default_disabled(self):
        a = PaperclipPaperExecutionNullAdapter()
        assert a.result == "DISABLED_NOOP"
        assert a.adapter_type == "NULL_ADAPTER"
        assert a.attempted_order_execution is False
        assert a.attempted_paper_broker_call is False
        assert a.attempted_broker_call is False
        assert a.attempted_dhan_call is False
        assert a.execution_performed is False
        assert a.broker_payload_created is False
        assert a.order_ticket_created is False
        assert a.runtime_config_mutated is False
        assert a.session_loop_wired is False

    def test_force_safety_flags(self):
        a = PaperclipPaperExecutionNullAdapter(
            attempted_order_execution=True,
            broker_payload_created=True,
            runtime_config_mutated=True,
        )
        assert a.attempted_order_execution is False
        assert a.broker_payload_created is False
        assert a.runtime_config_mutated is False
        for flag in DANGEROUS_FLAGS:
            val = getattr(a, flag, None)
            if val is not None:
                assert val is False

    def test_to_dict_all_false(self):
        a = PaperclipPaperExecutionNullAdapter()
        d = a.to_dict()
        assert d["adapter_type"] == "NULL_ADAPTER"
        assert d["result"] == "DISABLED_NOOP"
        assert d["attempted_order_execution"] is False
        assert d["attempted_paper_broker_call"] is False
        assert d["attempted_broker_call"] is False
        assert d["execution_performed"] is False
        assert d["runtime_config_mutated"] is False
        assert d["session_loop_wired"] is False
        for flag in DANGEROUS_FLAGS:
            key = flag.replace("_local", "")
            if key in d:
                assert d[key] is False, f"{key} in to_dict is not False"


class TestRunNullAdapter:
    def test_disabled_policy_noop(self):
        policy = PaperclipPaperExecutionAdapterPolicy()
        adapter = run_null_adapter(policy, None)
        assert adapter.result == "DISABLED_NOOP"

    def test_missing_contract_blocked(self):
        policy = _ready_policy()
        adapter = run_null_adapter(policy, None)
        assert adapter.result == "BLOCKED_UNSAFE_INPUT"
        assert "missing_contract" in adapter.dangerous_flags

    def test_contract_not_ready_blocked(self):
        policy = _ready_policy()
        contract = PaperclipPaperExecutionAdapterContract()
        adapter = run_null_adapter(policy, contract)
        assert adapter.result == "BLOCKED_UNSAFE_INPUT"

    def test_refuses_execution_by_design(self):
        policy = _ready_policy()
        contract = _ready_contract()
        adapter = run_null_adapter(policy, contract)
        assert adapter.result == "REFUSED_EXECUTION_BY_DESIGN"
        assert adapter.input_contract_id == contract.contract_id
        assert adapter.input_contract_hash != ""

    def test_all_attempted_flags_false(self):
        policy = _ready_policy()
        contract = _ready_contract()
        adapter = run_null_adapter(policy, contract)
        assert adapter.attempted_order_execution is False
        assert adapter.attempted_paper_order_execution is False
        assert adapter.attempted_live_order_execution is False
        assert adapter.attempted_broker_payload_creation is False
        assert adapter.attempted_order_ticket_creation is False
        assert adapter.attempted_paper_broker_call is False
        assert adapter.attempted_broker_call is False
        assert adapter.attempted_dhan_call is False
        assert adapter.execution_performed is False
        assert adapter.broker_payload_created is False
        assert adapter.order_ticket_created is False
        assert adapter.paper_broker_called is False
        assert adapter.broker_called is False
        assert adapter.dhan_called is False
        assert adapter.runtime_config_mutated is False
        assert adapter.session_loop_wired is False

    def test_adapter_type_is_null(self):
        policy = _ready_policy()
        adapter = run_null_adapter(policy, _ready_contract())
        assert adapter.adapter_type == "NULL_ADAPTER"
        assert adapter.adapter_id.startswith("cp16-null-adapter-")
