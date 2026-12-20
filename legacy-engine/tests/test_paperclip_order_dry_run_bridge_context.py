from __future__ import annotations

from app.paperclip_order_dry_run_bridge_policy import (
    PaperclipOrderDryRunBridgePolicy,
    OrderDryRunBridgeMode,
    OrderDryRunBridgeStatus,
    DANGEROUS_FLAGS,
)
from app.paperclip_order_dry_run_bridge_context import (
    PaperclipOrderDryRunBridgeContext,
    build_bridge_context,
    CP15_AGENT_BRIDGE_DRY_RUN_HOOK_VERSION,
)


def _ready_envelope(**kw):
    base = {
        "status": "DRY_RUN_ENVELOPE_READY_FOR_CP15_DESIGN_ONLY",
        "mode": "DRY_RUN_ENVELOPE_ONLY",
        "envelope_id": "env-test-001",
        "symbol": "RELIANCE",
        "final30_symbols": ["RELIANCE", "TCS", "HDFCBANK"],
        "side": "BUY",
        "timeframe": "5m",
        "market": "NSE_EQUITY",
        "product_scope": "INTRADAY_PAPER_ONLY",
        "session_id": "session-test-001",
        "final30_hash": "abc123def456",
        "fact_packet_hash": "abc123def456",
        "signed_verdict_id": "verdict-test-001",
        "signed_verdict_hash": "verdict-hash-001",
        "cp13_veto_id": "cp13-veto-test-001",
        "cp13_veto_hash": "abc123def456",
        "cp12_recommendation_id": "cp12-rec-test-001",
        "cp12_recommendation_hash": "abc123def456",
        "non_executing": True,
        "non_submittable": True,
        "dry_run_envelope_only": True,
        "broker_payload_forbidden": True,
        "order_ticket_forbidden": True,
        "accepted_for_cp15_design_only": True,
        "cp13_status": "ACCEPTED_FOR_CP14_DRY_RUN_ENVELOPE_ONLY",
        "runtime_authority_enabled": False,
    }
    base.update(kw)
    return base


class TestBridgeContextDefaults:
    def test_default_disabled(self):
        p = PaperclipOrderDryRunBridgePolicy.default_disabled()
        ctx = build_bridge_context(p)
        assert ctx.status == OrderDryRunBridgeStatus.DISABLED_NOOP.value
        assert ctx.mode == OrderDryRunBridgeMode.DISABLED.value
        assert ctx.allowed_to_continue is True

    def test_default_safety_flags(self):
        ctx = PaperclipOrderDryRunBridgeContext()
        assert ctx.audit_only is True
        assert ctx.non_executing is True
        assert ctx.non_submittable is True
        assert ctx.allowed_to_continue is True
        assert ctx.can_influence_order_decision is False
        assert ctx.can_create_order is False
        assert ctx.can_submit_order is False
        assert ctx.can_call_paper_broker is False
        assert ctx.can_call_broker is False

    def test_all_dangerous_flags_false_in_context(self):
        ctx = PaperclipOrderDryRunBridgeContext()
        for flag in DANGEROUS_FLAGS:
            assert getattr(ctx, flag, False) is False, f"{flag} should be False"

    def test_all_dangerous_flags_false_in_to_dict(self):
        ctx = PaperclipOrderDryRunBridgeContext()
        d = ctx.to_dict()
        for flag in DANGEROUS_FLAGS:
            assert d.get(flag, False) is False, f"{flag} should be False in to_dict"


class TestBridgeContextWithEnvelope:
    def test_missing_envelope_skipped(self):
        p = PaperclipOrderDryRunBridgePolicy(enabled=True, mode="AUDIT_ONLY")
        ctx = build_bridge_context(p, envelope=None)
        assert ctx.status == OrderDryRunBridgeStatus.AUDIT_SKIPPED_INSUFFICIENT_PRECONDITIONS.value
        assert ctx.allowed_to_continue is True

    def test_malformed_envelope_skipped(self):
        p = PaperclipOrderDryRunBridgePolicy(enabled=True, mode="AUDIT_ONLY")
        ctx = build_bridge_context(p, envelope="bad_string")
        assert ctx.status == OrderDryRunBridgeStatus.AUDIT_SKIPPED_INVALID_ENVELOPE.value
        assert ctx.allowed_to_continue is True

    def test_cp14_not_ready_status_skipped(self):
        p = PaperclipOrderDryRunBridgePolicy(enabled=True, mode="AUDIT_ONLY")
        ctx = build_bridge_context(p, envelope=_ready_envelope(status="BLOCKED_BY_SAFETY"))
        assert ctx.status == OrderDryRunBridgeStatus.AUDIT_SKIPPED_CP14_NOT_READY.value
        assert ctx.allowed_to_continue is True

    def test_cp14_not_ready_mode_skipped(self):
        p = PaperclipOrderDryRunBridgePolicy(enabled=True, mode="AUDIT_ONLY")
        ctx = build_bridge_context(p, envelope=_ready_envelope(mode="DISABLED"))
        assert ctx.status == OrderDryRunBridgeStatus.AUDIT_SKIPPED_CP14_NOT_READY.value
        assert ctx.allowed_to_continue is True

    def test_cp14_unsafe_flag_skipped_safety(self):
        p = PaperclipOrderDryRunBridgePolicy(enabled=True, mode="AUDIT_ONLY")
        ctx = build_bridge_context(p, envelope=_ready_envelope(runtime_authority_enabled=True))
        assert ctx.status == OrderDryRunBridgeStatus.AUDIT_SKIPPED_SAFETY.value
        assert ctx.allowed_to_continue is True

    def test_clean_envelope_attached(self):
        p = PaperclipOrderDryRunBridgePolicy(enabled=True, mode="AUDIT_ONLY")
        env = _ready_envelope()
        ctx = build_bridge_context(p, envelope=env)
        assert ctx.status == OrderDryRunBridgeStatus.AUDIT_ATTACHED_DRY_RUN_CONTEXT_ONLY.value
        assert ctx.allowed_to_continue is True
        assert ctx.cp14_envelope_id == "env-test-001"
        assert ctx.symbol == "RELIANCE"
        assert ctx.side == "BUY"
        assert ctx.session_id == "session-test-001"
        assert ctx.final30_hash == "abc123def456"
        assert ctx.cp13_veto_id == "cp13-veto-test-001"
        assert ctx.cp12_recommendation_id == "cp12-rec-test-001"

    def test_attached_audit_only_fields(self):
        p = PaperclipOrderDryRunBridgePolicy(enabled=True, mode="AUDIT_ONLY")
        ctx = build_bridge_context(p, envelope=_ready_envelope())
        assert ctx.audit_only is True
        assert ctx.non_executing is True
        assert ctx.non_submittable is True
        assert ctx.allowed_to_continue is True
        assert ctx.can_influence_order_decision is False
        assert ctx.can_create_order is False
        assert ctx.can_submit_order is False
        assert ctx.can_call_paper_broker is False
        assert ctx.can_call_broker is False

    def test_disabled_produces_noop(self):
        p = PaperclipOrderDryRunBridgePolicy()
        ctx = build_bridge_context(p, envelope=_ready_envelope())
        assert ctx.status == OrderDryRunBridgeStatus.DISABLED_NOOP.value

    def test_version_in_to_dict(self):
        ctx = PaperclipOrderDryRunBridgeContext()
        d = ctx.to_dict()
        assert d["version"] == CP15_AGENT_BRIDGE_DRY_RUN_HOOK_VERSION


class TestBridgeContextBindings:
    def test_missing_session_id(self):
        p = PaperclipOrderDryRunBridgePolicy(enabled=True, mode="AUDIT_ONLY")
        ctx = build_bridge_context(p, envelope=_ready_envelope(session_id=""))
        assert ctx.status == OrderDryRunBridgeStatus.AUDIT_SKIPPED_INSUFFICIENT_PRECONDITIONS.value

    def test_missing_final30_hash(self):
        p = PaperclipOrderDryRunBridgePolicy(enabled=True, mode="AUDIT_ONLY")
        ctx = build_bridge_context(p, envelope=_ready_envelope(final30_hash=""))
        assert ctx.status == OrderDryRunBridgeStatus.AUDIT_SKIPPED_INSUFFICIENT_PRECONDITIONS.value

    def test_missing_fact_packet_hash(self):
        p = PaperclipOrderDryRunBridgePolicy(enabled=True, mode="AUDIT_ONLY")
        ctx = build_bridge_context(p, envelope=_ready_envelope(fact_packet_hash=""))
        assert ctx.status == OrderDryRunBridgeStatus.AUDIT_SKIPPED_INSUFFICIENT_PRECONDITIONS.value

    def test_missing_signed_verdict(self):
        p = PaperclipOrderDryRunBridgePolicy(enabled=True, mode="AUDIT_ONLY")
        ctx = build_bridge_context(p, envelope=_ready_envelope(signed_verdict_id=""))
        assert ctx.status == OrderDryRunBridgeStatus.AUDIT_SKIPPED_INSUFFICIENT_PRECONDITIONS.value

    def test_missing_cp13_veto_binding(self):
        p = PaperclipOrderDryRunBridgePolicy(enabled=True, mode="AUDIT_ONLY")
        ctx = build_bridge_context(p, envelope=_ready_envelope(cp13_veto_id=""))
        assert ctx.status == OrderDryRunBridgeStatus.AUDIT_SKIPPED_INSUFFICIENT_PRECONDITIONS.value

    def test_missing_cp12_binding(self):
        p = PaperclipOrderDryRunBridgePolicy(enabled=True, mode="AUDIT_ONLY")
        ctx = build_bridge_context(p, envelope=_ready_envelope(cp12_recommendation_id=""))
        assert ctx.status == OrderDryRunBridgeStatus.AUDIT_SKIPPED_INSUFFICIENT_PRECONDITIONS.value

    def test_all_bindings_present_attaches(self):
        p = PaperclipOrderDryRunBridgePolicy(enabled=True, mode="AUDIT_ONLY")
        ctx = build_bridge_context(p, envelope=_ready_envelope())
        assert ctx.status == OrderDryRunBridgeStatus.AUDIT_ATTACHED_DRY_RUN_CONTEXT_ONLY.value

    def test_noop_keeps_allowed_to_continue(self):
        p = PaperclipOrderDryRunBridgePolicy()
        ctx = build_bridge_context(p, envelope=_ready_envelope())
        assert ctx.allowed_to_continue is True

    def test_all_blocking_paths_keep_allowed_to_continue(self):
        p = PaperclipOrderDryRunBridgePolicy(enabled=True, mode="AUDIT_ONLY")
        for env in [None, "bad", _ready_envelope(status="BAD"), _ready_envelope(runtime_authority_enabled=True)]:
            ctx = build_bridge_context(p, envelope=env)
            assert ctx.allowed_to_continue is True, f"allowed_to_continue should be True for env={env}"
