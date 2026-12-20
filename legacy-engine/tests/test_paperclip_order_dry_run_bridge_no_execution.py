from __future__ import annotations

from app.paperclip_order_dry_run_bridge_policy import (
    PaperclipOrderDryRunBridgePolicy,
    DANGEROUS_FLAGS,
)
from app.paperclip_order_dry_run_bridge_context import (
    PaperclipOrderDryRunBridgeContext,
    build_bridge_context,
)
from app.paperclip_order_dry_run_bridge_audit import (
    PaperclipOrderDryRunBridgeAudit,
    run_bridge_hook,
    sanitize_bridge_artifact,
    FORCED_FALSE_FLAGS,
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


class TestNoExecutionGuarantee:
    def test_attached_context_does_not_enable_execution(self):
        p = PaperclipOrderDryRunBridgePolicy(enabled=True, mode="AUDIT_ONLY")
        ctx = build_bridge_context(p, envelope=_ready_envelope())
        assert ctx.can_create_order is False
        assert ctx.can_submit_order is False
        assert ctx.can_call_paper_broker is False
        assert ctx.can_call_broker is False
        assert ctx.can_influence_order_decision is False

    def test_attached_context_does_not_build_broker_payload(self):
        p = PaperclipOrderDryRunBridgePolicy(enabled=True, mode="AUDIT_ONLY")
        ctx = build_bridge_context(p, envelope=_ready_envelope())
        assert ctx.broker_payload_created is False
        assert ctx.broker_payload_submittable is False

    def test_attached_context_does_not_create_order_ticket(self):
        p = PaperclipOrderDryRunBridgePolicy(enabled=True, mode="AUDIT_ONLY")
        ctx = build_bridge_context(p, envelope=_ready_envelope())
        assert ctx.order_ticket_created is False
        assert ctx.order_ticket_submittable is False

    def test_attached_context_does_not_call_paper_broker(self):
        p = PaperclipOrderDryRunBridgePolicy(enabled=True, mode="AUDIT_ONLY")
        ctx = build_bridge_context(p, envelope=_ready_envelope())
        assert ctx.paper_broker_called is False

    def test_attached_context_does_not_call_dhan(self):
        p = PaperclipOrderDryRunBridgePolicy(enabled=True, mode="AUDIT_ONLY")
        ctx = build_bridge_context(p, envelope=_ready_envelope())
        assert ctx.dhan_called is False
        assert ctx.broker_called is False
        assert ctx.provider_called is False

    def test_attached_context_does_not_mutate_runtime(self):
        p = PaperclipOrderDryRunBridgePolicy(enabled=True, mode="AUDIT_ONLY")
        ctx = build_bridge_context(p, envelope=_ready_envelope())
        assert ctx.runtime_config_mutated is False
        assert ctx.session_loop_wired is False

    def test_attached_context_does_not_change_default_bridge_behavior(self):
        p = PaperclipOrderDryRunBridgePolicy(enabled=True, mode="AUDIT_ONLY")
        ctx = build_bridge_context(p, envelope=_ready_envelope())
        assert ctx.agent_bridge_default_behavior_changed is False

    def test_attached_context_cannot_influence_order_decision(self):
        p = PaperclipOrderDryRunBridgePolicy(enabled=True, mode="AUDIT_ONLY")
        ctx = build_bridge_context(p, envelope=_ready_envelope())
        assert ctx.can_influence_order_decision is False

    def test_all_dangerous_flags_are_false_in_context(self):
        p = PaperclipOrderDryRunBridgePolicy(enabled=True, mode="AUDIT_ONLY")
        ctx = build_bridge_context(p, envelope=_ready_envelope())
        for flag in DANGEROUS_FLAGS:
            assert getattr(ctx, flag, False) is False, f"{flag} should be False"

    def test_all_dangerous_flags_in_to_dict(self):
        p = PaperclipOrderDryRunBridgePolicy(enabled=True, mode="AUDIT_ONLY")
        ctx = build_bridge_context(p, envelope=_ready_envelope())
        d = ctx.to_dict()
        for flag in DANGEROUS_FLAGS:
            assert d.get(flag, False) is False, f"{flag} should be False in to_dict"

    def test_all_dangerous_flags_in_result(self):
        p = PaperclipOrderDryRunBridgePolicy(enabled=True, mode="AUDIT_ONLY")
        result = run_bridge_hook(policy=p, envelope=_ready_envelope())
        for section in ("policy", "context", "audit"):
            for flag in DANGEROUS_FLAGS:
                assert result[section].get(flag, False) is False, f"{flag} in {section} should be False"

    def test_audit_always_safe(self):
        audit = PaperclipOrderDryRunBridgeAudit()
        assert audit.no_execution is True
        assert audit.no_broker_payload is True
        assert audit.no_order_ticket is True
        assert audit.no_paper_broker_call is True
        assert audit.no_runtime_mutation is True
        assert audit.no_session_wiring is True

    def test_policy_always_safe(self):
        p = PaperclipOrderDryRunBridgePolicy()
        assert p.runtime_authority_enabled is False
        assert p.broker_payload_created is False
        assert p.order_ticket_created is False
        assert p.paper_broker_called is False
        assert p.dhan_called is False

    def test_sanitizer_forces_all_false(self):
        data = {flag: True for flag in FORCED_FALSE_FLAGS}
        sanitized = sanitize_bridge_artifact(data)
        for flag in FORCED_FALSE_FLAGS:
            assert sanitized[flag] is False, f"{flag} should be False after sanitize"

    def test_agent_bridge_default_behavior_unchanged_in_audit(self):
        audit = PaperclipOrderDryRunBridgeAudit()
        assert audit.agent_bridge_default_behavior_changed is False

    def test_agent_bridge_default_behavior_unchanged_in_result(self):
        p = PaperclipOrderDryRunBridgePolicy(enabled=True, mode="AUDIT_ONLY")
        result = run_bridge_hook(policy=p, envelope=_ready_envelope())
        assert result["audit"]["agent_bridge_default_behavior_changed"] is False
