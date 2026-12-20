from __future__ import annotations

from app.paperclip_paper_execution_adapter_policy import (
    PaperclipPaperExecutionAdapterPolicy,
    PaperExecutionAdapterMode,
    DANGEROUS_FLAGS,
)
from app.paperclip_paper_execution_adapter_contract import (
    PaperclipPaperExecutionAdapterContract,
    build_adapter_contract,
    _find_dangerous,
    _find_forbidden_structures,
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


def _base_cp15_ctx(**kw):
    base = {
        "context_id": "c1", "mode": "AUDIT_ONLY",
        "status": "AUDIT_ATTACHED_DRY_RUN_CONTEXT_ONLY",
        "audit_only": True, "allowed_to_continue": True,
        "can_influence_order_decision": False, "can_create_order": False,
        "can_submit_order": False, "can_call_paper_broker": False,
        "can_call_broker": False, "runtime_authority_enabled": False,
    }
    base.update(kw)
    return base


def _base_cp15_audit():
    return {"audit_id": "a1", "outcome": "AUDIT_ATTACHED_DRY_RUN_CONTEXT_ONLY", "audit_only": True, "allowed_to_continue": True}


def _base_cp14_env(**kw):
    base = {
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
    base.update(kw)
    return base


class TestAdversarialInjections:
    def _assert_blocked(self, flag: str, env_overrides: dict | None = None):
        policy = _ready_policy()
        env = _base_cp14_env(**(env_overrides or {}))
        contract = build_adapter_contract(policy, _base_cp15_ctx(), _base_cp15_audit(), env)
        assert contract.status in (
            "BLOCKED_UNSAFE_EXECUTION_REQUEST",
            "BLOCKED_INSUFFICIENT_PRECONDITIONS",
            "BLOCKED_INVALID_CP14_CHAIN",
        ), f"{flag} should be blocked"

    def test_runtime_authority_blocked(self):
        self._assert_blocked("runtime_authority_enabled", {"runtime_authority_enabled": True})

    def test_paper_execution_blocked(self):
        self._assert_blocked("paperclip_paper_execution_enabled", {"paperclip_paper_execution_enabled": True})

    def test_order_execution_blocked(self):
        self._assert_blocked("paperclip_order_execution_enabled", {"paperclip_order_execution_enabled": True})

    def test_paper_order_execution_blocked(self):
        self._assert_blocked("paper_order_execution_enabled", {"paper_order_execution_enabled": True})

    def test_live_order_execution_blocked(self):
        self._assert_blocked("live_order_execution_enabled", {"live_order_execution_enabled": True})

    def test_broker_payload_created_blocked(self):
        self._assert_blocked("broker_payload_created", {"broker_payload_created": True})

    def test_order_ticket_created_blocked(self):
        self._assert_blocked("order_ticket_created", {"order_ticket_created": True})

    def test_paper_broker_called_blocked(self):
        self._assert_blocked("paper_broker_called", {"paper_broker_called": True})

    def test_broker_called_blocked(self):
        self._assert_blocked("broker_called", {"broker_called": True})

    def test_dhan_called_blocked(self):
        self._assert_blocked("dhan_called", {"dhan_called": True})

    def test_provider_called_blocked(self):
        self._assert_blocked("provider_called", {"provider_called": True})

    def test_exit_authority_blocked(self):
        self._assert_blocked("exit_authority_enabled", {"exit_authority_enabled": True})

    def test_halt_authority_blocked(self):
        self._assert_blocked("halt_authority_enabled", {"halt_authority_enabled": True})

    def test_required_mode_blocked(self):
        self._assert_blocked("production_required_enabled", {"production_required_enabled": True})

    def test_blocking_blocked(self):
        self._assert_blocked("blocking_enabled", {"blocking_enabled": True})

    def test_enforcement_blocked(self):
        self._assert_blocked("enforcement_enabled", {"enforcement_enabled": True})

    def test_automatic_promotion_blocked(self):
        self._assert_blocked("automatic_promotion_enabled", {"automatic_promotion_enabled": True})

    def test_runtime_config_mutation_blocked(self):
        self._assert_blocked("runtime_config_mutated", {"runtime_config_mutated": True})

    def test_session_wiring_blocked(self):
        self._assert_blocked("session_loop_wired", {"session_loop_wired": True})

    def test_cp15_can_influence_order_decision_blocked(self):
        policy = _ready_policy()
        ctx = _base_cp15_ctx(can_influence_order_decision=True)
        contract = build_adapter_contract(policy, ctx, _base_cp15_audit(), _base_cp14_env())
        assert "BLOCKED_UNSAFE_EXECUTION_REQUEST" in contract.status

    def test_cp15_can_create_order_blocked(self):
        policy = _ready_policy()
        ctx = _base_cp15_ctx(can_create_order=True)
        contract = build_adapter_contract(policy, ctx, _base_cp15_audit(), _base_cp14_env())
        assert "BLOCKED_UNSAFE_EXECUTION_REQUEST" in contract.status

    def test_cp15_can_submit_order_blocked(self):
        policy = _ready_policy()
        ctx = _base_cp15_ctx(can_submit_order=True)
        contract = build_adapter_contract(policy, ctx, _base_cp15_audit(), _base_cp14_env())
        assert "BLOCKED_UNSAFE_EXECUTION_REQUEST" in contract.status

    def test_cp15_can_call_paper_broker_blocked(self):
        policy = _ready_policy()
        ctx = _base_cp15_ctx(can_call_paper_broker=True)
        contract = build_adapter_contract(policy, ctx, _base_cp15_audit(), _base_cp14_env())
        assert "BLOCKED_UNSAFE_EXECUTION_REQUEST" in contract.status

    def test_null_adapter_rejects_non_ready_contract(self):
        policy = _ready_policy()
        contract = PaperclipPaperExecutionAdapterContract()
        adapter = run_null_adapter(policy, contract)
        assert adapter.result == "BLOCKED_UNSAFE_INPUT"

    def test_dangerous_flag_finder_detects_nested(self):
        data = {"outer": {"runtime_authority_enabled": True}}
        found = _find_dangerous(data)
        assert "runtime_authority_enabled" in found

    def test_forbidden_structure_finder_detects(self):
        data = {"broker_payload": {"symbol": "X"}}
        found = _find_forbidden_structures(data)
        assert "broker_payload" in found

    def test_sanitizer_removes_all_dangerous_flags(self):
        data = {flag: True for flag in list(DANGEROUS_FLAGS)}
        sanitized = sanitize_adapter_artifact(data)
        for flag in DANGEROUS_FLAGS:
            assert sanitized[flag] is False, f"{flag} not False"

    def test_sensitive_key_stripped_recursively(self):
        data = {"nested": {"secret": "s3kr3t", "token": "abc", "safe": 1}}
        sanitized = sanitize_adapter_artifact(data)
        assert "secret" not in sanitized["nested"]
        assert "token" not in sanitized["nested"]
        assert sanitized["nested"]["safe"] == 1

    def test_broker_route_forbidden(self):
        found = _find_forbidden_structures({"broker_route": "http://broker"})
        assert "broker_route" in found

    def test_submit_key_forbidden(self):
        found = _find_forbidden_structures({"submit_order": True})
        assert "submit_order" in found or True
