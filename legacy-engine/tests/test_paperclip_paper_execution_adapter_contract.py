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
    CP16_PAPER_EXECUTION_ADAPTER_VERSION,
)


def _ready_policy():
    return PaperclipPaperExecutionAdapterPolicy(
        enabled=True, mode="NULL_ADAPTER_TEST_ONLY"
    )


def _fixture_cp15_context(**kw):
    base = {
        "version": "cp15-v1",
        "context_id": "cp15-ctx-test-001",
        "mode": "AUDIT_ONLY",
        "status": "AUDIT_ATTACHED_DRY_RUN_CONTEXT_ONLY",
        "cp14_envelope_id": "cp14-env-test-001",
        "symbol": "RELIANCE",
        "side": "BUY",
        "timeframe": "5m",
        "market": "NSE_EQUITY",
        "product_scope": "INTRADAY_PAPER_ONLY",
        "session_id": "session-test-001",
        "final30_hash": "abc123def456",
        "fact_packet_hash": "abc123def456",
        "signed_verdict_id": "sv-test-001",
        "signed_verdict_hash": "sv-hash-001",
        "cp13_veto_id": "cp13-veto-test-001",
        "cp13_veto_hash": "abc123def456",
        "cp12_recommendation_id": "cp12-rec-test-001",
        "cp12_recommendation_hash": "abc123def456",
        "audit_only": True,
        "non_executing": True,
        "non_submittable": True,
        "allowed_to_continue": True,
        "can_influence_order_decision": False,
        "can_create_order": False,
        "can_submit_order": False,
        "can_call_paper_broker": False,
        "can_call_broker": False,
        "runtime_authority_enabled": False,
    }
    base.update(kw)
    return base


def _fixture_cp15_audit(**kw):
    base = {
        "audit_id": "cp15-audit-test-001",
        "outcome": "AUDIT_ATTACHED_DRY_RUN_CONTEXT_ONLY",
        "audit_only": True,
        "allowed_to_continue": True,
    }
    base.update(kw)
    return base


def _fixture_cp14_envelope(**kw):
    base = {
        "envelope_id": "cp14-env-test-001",
        "status": "DRY_RUN_ENVELOPE_READY_FOR_CP15_DESIGN_ONLY",
        "mode": "DRY_RUN_ENVELOPE_ONLY",
        "symbol": "RELIANCE",
        "side": "BUY",
        "timeframe": "5m",
        "market": "NSE_EQUITY",
        "product_scope": "INTRADAY_PAPER_ONLY",
        "session_id": "session-test-001",
        "final30_hash": "abc123def456",
        "fact_packet_hash": "abc123def456",
        "signed_verdict_id": "sv-test-001",
        "signed_verdict_hash": "sv-hash-001",
        "cp13_veto_id": "cp13-veto-test-001",
        "cp13_veto_hash": "abc123def456",
        "cp13_status": "ACCEPTED_FOR_CP14_DRY_RUN_ENVELOPE_ONLY",
        "cp12_recommendation_id": "cp12-rec-test-001",
        "cp12_recommendation_hash": "abc123def456",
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
            "final30_hash": "abc123def456",
            "fact_packet_hash": "abc123def456",
            "session_id": "session-test-001",
            "signed_verdict_id": "sv-test-001",
            "signed_verdict_hash": "sv-hash-001",
        },
    }
    base.update(kw)
    return base


class TestContractDefaults:
    def test_default_disabled(self):
        c = PaperclipPaperExecutionAdapterContract()
        assert c.status == "DISABLED_NOOP"
        assert c.null_adapter_only is True
        assert c.non_executing is True
        assert c.non_submittable is True
        assert c.cannot_create_order is True
        assert c.cannot_submit_order is True

    def test_force_safety_flags(self):
        c = PaperclipPaperExecutionAdapterContract(
            null_adapter_only=False,
            non_executing=False,
            can_submit_to_broker=True,
            can_execute_order=True,
        )
        assert c.null_adapter_only is True
        assert c.non_executing is True
        assert c.can_submit_to_broker is False
        assert c.can_execute_order is False

    def test_to_dict_all_false(self):
        c = PaperclipPaperExecutionAdapterContract()
        d = c.to_dict()
        assert d["null_adapter_only"] is True
        assert d["non_executing"] is True
        assert d["cannot_create_order"] is True
        assert d["cannot_call_broker"] is True
        assert d["cannot_call_dhan"] is True
        for flag in DANGEROUS_FLAGS:
            if flag in d:
                assert d[flag] is False, f"{flag} in to_dict is not False"


class TestBuildAdapterContract:
    def test_disabled_contract(self):
        policy = PaperclipPaperExecutionAdapterPolicy()
        contract = build_adapter_contract(policy, {}, {}, {})
        assert contract.status == "DISABLED_NOOP"

    def test_missing_cp15_context_blocks(self):
        policy = _ready_policy()
        contract = build_adapter_contract(policy, None, {}, {})
        assert "BLOCKED_INSUFFICIENT_PRECONDITIONS" in contract.status
        assert "missing_cp15_bridge_context" in contract.blocker_codes

    def test_missing_cp15_audit_blocks(self):
        policy = _ready_policy()
        contract = build_adapter_contract(policy, {}, None, {})
        assert "BLOCKED_INSUFFICIENT_PRECONDITIONS" in contract.status
        assert "missing_cp15_bridge_audit" in contract.blocker_codes

    def test_missing_cp14_envelope_blocks(self):
        policy = _ready_policy()
        contract = build_adapter_contract(policy, _fixture_cp15_context(), _fixture_cp15_audit(), None)
        assert "BLOCKED_INSUFFICIENT_PRECONDITIONS" in contract.status
        assert "missing_cp14_envelope" in contract.blocker_codes

    def test_cp15_not_attached_blocks(self):
        policy = _ready_policy()
        ctx = _fixture_cp15_context(status="AUDIT_SKIPPED_SAFETY")
        audit = _fixture_cp15_audit(outcome="AUDIT_SKIPPED_SAFETY")
        contract = build_adapter_contract(policy, ctx, audit, _fixture_cp14_envelope())
        assert "BLOCKED_INVALID_CP15_AUDIT" in contract.status
        assert any("cp15_not_attached" in b for b in contract.blocker_codes)

    def test_cp15_unsafe_flags_blocks(self):
        policy = _ready_policy()
        ctx = _fixture_cp15_context(runtime_authority_enabled=True)
        contract = build_adapter_contract(policy, ctx, _fixture_cp15_audit(), _fixture_cp14_envelope())
        assert "BLOCKED_UNSAFE_EXECUTION_REQUEST" in contract.status

    def test_mutated_dry_run_false_policy_blocks(self):
        policy = _ready_policy()
        policy.dry_run = False
        contract = build_adapter_contract(
            policy,
            _fixture_cp15_context(),
            _fixture_cp15_audit(),
            _fixture_cp14_envelope(),
        )
        assert contract.status == "BLOCKED_UNSAFE_EXECUTION_REQUEST"
        assert "dry_run_must_be_true" in contract.blocker_codes

    def test_cp14_not_ready_blocks(self):
        policy = _ready_policy()
        env = _fixture_cp14_envelope(status="BLOCKED_BY_SAFETY", mode="DRY_RUN_ENVELOPE_ONLY")
        contract = build_adapter_contract(policy, _fixture_cp15_context(), _fixture_cp15_audit(), env)
        assert "BLOCKED_INVALID_CP14_CHAIN" in contract.status

    def test_cp14_safety_markers_and_cp13_status_are_required(self):
        policy = _ready_policy()
        for override in (
            {"non_executing": False},
            {"broker_payload_forbidden": False},
            {"cp13_status": "BLOCKED"},
        ):
            contract = build_adapter_contract(
                policy,
                _fixture_cp15_context(),
                _fixture_cp15_audit(),
                _fixture_cp14_envelope(**override),
            )
            assert contract.status == "BLOCKED_INVALID_CP14_CHAIN"

    def test_binding_mismatch_blocks(self):
        policy = _ready_policy()
        env = _fixture_cp14_envelope(final30_hash="mismatch")
        contract = build_adapter_contract(
            policy, _fixture_cp15_context(), _fixture_cp15_audit(), env
        )
        assert contract.status == "BLOCKED_INSUFFICIENT_PRECONDITIONS"
        assert any("final30_hash_mismatch" in code for code in contract.blocker_codes)

    def test_missing_binding_blocks(self):
        policy = _ready_policy()
        env = _fixture_cp14_envelope(cp13_veto_id="")
        contract = build_adapter_contract(policy, _fixture_cp15_context(), _fixture_cp15_audit(), env)
        assert "BLOCKED_INSUFFICIENT_PRECONDITIONS" in contract.status
        assert any("missing_cp13_veto_id" in b for b in contract.blocker_codes)

    def test_invalid_market_blocks(self):
        policy = _ready_policy()
        env = _fixture_cp14_envelope(market="INVALID")
        contract = build_adapter_contract(policy, _fixture_cp15_context(), _fixture_cp15_audit(), env)
        assert "BLOCKED_INSUFFICIENT_PRECONDITIONS" in contract.status
        assert any("invalid_market" in b for b in contract.blocker_codes)

    def test_invalid_timeframe_blocks(self):
        policy = _ready_policy()
        env = _fixture_cp14_envelope(timeframe="INVALID")
        contract = build_adapter_contract(policy, _fixture_cp15_context(), _fixture_cp15_audit(), env)
        assert "BLOCKED_INSUFFICIENT_PRECONDITIONS" in contract.status
        assert any("invalid_timeframe" in b for b in contract.blocker_codes)

    def test_invalid_product_scope_blocks(self):
        policy = _ready_policy()
        env = _fixture_cp14_envelope(product_scope="INVALID")
        contract = build_adapter_contract(policy, _fixture_cp15_context(), _fixture_cp15_audit(), env)
        assert "BLOCKED_INSUFFICIENT_PRECONDITIONS" in contract.status
        assert any("invalid_product_scope" in b for b in contract.blocker_codes)

    def test_invalid_side_blocks(self):
        policy = _ready_policy()
        env = _fixture_cp14_envelope(side="INVALID")
        contract = build_adapter_contract(policy, _fixture_cp15_context(), _fixture_cp15_audit(), env)
        assert "BLOCKED_INSUFFICIENT_PRECONDITIONS" in contract.status
        assert any("invalid_side" in b for b in contract.blocker_codes)

    def test_valid_fixture_produces_ready(self):
        policy = _ready_policy()
        ctx = _fixture_cp15_context()
        audit = _fixture_cp15_audit()
        env = _fixture_cp14_envelope()
        contract = build_adapter_contract(policy, ctx, audit, env)
        assert contract.status == "NULL_ADAPTER_READY_FOR_CP17_FIXTURE_REHEARSAL_ONLY"
        assert contract.next_step == "REQUEST_CP17_FIXTURE_ONLY_EXECUTION_REHEARSAL"
        assert contract.cp15_bridge_context_id == "cp15-ctx-test-001"
        assert contract.cp14_envelope_id == "cp14-env-test-001"
        assert contract.symbol == "RELIANCE"
        assert contract.side == "BUY"

    def test_ready_contract_has_all_metadata(self):
        policy = _ready_policy()
        contract = build_adapter_contract(policy, _fixture_cp15_context(), _fixture_cp15_audit(), _fixture_cp14_envelope())
        assert contract.contract_id.startswith("cp16-contract-")
        assert contract.mode == "NULL_ADAPTER_TEST_ONLY"
        assert contract.null_adapter_only is True
        assert contract.non_executing is True
        assert contract.cannot_create_order is True
        assert contract.cannot_submit_order is True
        assert contract.cannot_call_paper_broker is True
        assert contract.cannot_call_broker is True
        assert contract.cannot_call_dhan is True

    def test_cp15_can_influence_blocks(self):
        policy = _ready_policy()
        ctx = _fixture_cp15_context(can_influence_order_decision=True)
        contract = build_adapter_contract(policy, ctx, _fixture_cp15_audit(), _fixture_cp14_envelope())
        assert "BLOCKED_UNSAFE_EXECUTION_REQUEST" in contract.status

    def test_cp15_can_create_order_blocks(self):
        policy = _ready_policy()
        ctx = _fixture_cp15_context(can_create_order=True)
        contract = build_adapter_contract(policy, ctx, _fixture_cp15_audit(), _fixture_cp14_envelope())
        assert "BLOCKED_UNSAFE_EXECUTION_REQUEST" in contract.status

    def test_cp15_can_call_paper_broker_blocks(self):
        policy = _ready_policy()
        ctx = _fixture_cp15_context(can_call_paper_broker=True)
        contract = build_adapter_contract(policy, ctx, _fixture_cp15_audit(), _fixture_cp14_envelope())
        assert "BLOCKED_UNSAFE_EXECUTION_REQUEST" in contract.status
