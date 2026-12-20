from __future__ import annotations

from app.paperclip_order_dry_run_bridge_policy import (
    PaperclipOrderDryRunBridgePolicy,
    OrderDryRunBridgeMode,
    DANGEROUS_FLAGS,
    ALLOWED_CAPABILITY_FLAG,
    CP15_AGENT_BRIDGE_DRY_RUN_HOOK_VERSION,
)


class TestBridgePolicyDefaults:
    def test_default_disabled(self):
        p = PaperclipOrderDryRunBridgePolicy()
        assert p.enabled is False
        assert p.mode == OrderDryRunBridgeMode.DISABLED.value
        assert p.agent_bridge_dry_run_hook_enabled is False

    def test_default_disabled_from_class(self):
        p = PaperclipOrderDryRunBridgePolicy.default_disabled()
        assert p.enabled is False
        assert p.mode == OrderDryRunBridgeMode.DISABLED.value
        assert p.agent_bridge_dry_run_hook_enabled is False

    def test_audit_only_mode_enables_hook_flag(self):
        p = PaperclipOrderDryRunBridgePolicy(enabled=True, mode="AUDIT_ONLY")
        assert p.enabled is True
        assert p.agent_bridge_dry_run_hook_enabled is True
        assert p.audit_only is True
        assert p.allowed_to_continue_always is True

    def test_invalid_mode_falls_back_to_disabled(self):
        p = PaperclipOrderDryRunBridgePolicy(enabled=True, mode="REQUIRED")
        assert p.enabled is False
        assert p.mode == OrderDryRunBridgeMode.DISABLED.value
        assert p.agent_bridge_dry_run_hook_enabled is False

    def test_disabled_returns_disabled(self):
        p = PaperclipOrderDryRunBridgePolicy()
        assert p.is_disabled() is True

    def test_audit_only_not_disabled(self):
        p = PaperclipOrderDryRunBridgePolicy(enabled=True, mode="AUDIT_ONLY")
        assert p.is_disabled() is False
        assert p.is_audit_only() is True


class TestBridgePolicyValidate:
    def test_validate_clean(self):
        p = PaperclipOrderDryRunBridgePolicy(enabled=True, mode="AUDIT_ONLY")
        assert p.validate() == []

    def test_validate_unsafe_flag(self):
        p = PaperclipOrderDryRunBridgePolicy(
            enabled=True, mode="AUDIT_ONLY",
            runtime_authority_enabled=True,
        )
        blockers = p.validate()
        assert "unsafe_flag:runtime_authority_enabled" in blockers

    def test_validate_all_dangerous_flags(self):
        for flag in DANGEROUS_FLAGS:
            kwargs = {flag: True, "enabled": True, "mode": "AUDIT_ONLY"}
            p = PaperclipOrderDryRunBridgePolicy(**kwargs)
            blockers = p.validate()
            assert f"unsafe_flag:{flag}" in blockers

    def test_validate_disabled_noop(self):
        p = PaperclipOrderDryRunBridgePolicy()
        blockers = p.validate()
        assert blockers == []


class TestBridgePolicyToDict:
    def test_to_dict_all_false_disabled(self):
        p = PaperclipOrderDryRunBridgePolicy()
        d = p.to_dict()
        assert d["enabled"] is False
        assert d["mode"] == "DISABLED"
        assert d["agent_bridge_dry_run_hook_enabled"] is False
        for flag in DANGEROUS_FLAGS:
            assert d[flag] is False, f"{flag} should be False"

    def test_to_dict_audit_only_sets_safety(self):
        p = PaperclipOrderDryRunBridgePolicy(enabled=True, mode="AUDIT_ONLY")
        d = p.to_dict()
        assert d["audit_only"] is True
        assert d["allowed_to_continue_always"] is True
        assert d["agent_bridge_dry_run_hook_enabled"] is True
        for flag in DANGEROUS_FLAGS:
            assert d[flag] is False, f"{flag} should be False"

    def test_to_dict_version(self):
        p = PaperclipOrderDryRunBridgePolicy()
        d = p.to_dict()
        assert d["version"] == CP15_AGENT_BRIDGE_DRY_RUN_HOOK_VERSION


class TestBridgePolicySafety:
    def test_no_runtime_authority(self):
        p = PaperclipOrderDryRunBridgePolicy()
        assert p.runtime_authority_enabled is False

    def test_no_order_execution(self):
        p = PaperclipOrderDryRunBridgePolicy()
        assert p.paperclip_order_execution_enabled is False
        assert p.paper_order_execution_enabled is False
        assert p.live_order_execution_enabled is False

    def test_no_broker_payload(self):
        p = PaperclipOrderDryRunBridgePolicy()
        assert p.broker_payload_created is False
        assert p.broker_payload_allowed is False
        assert p.broker_payload_submittable is False

    def test_no_order_ticket(self):
        p = PaperclipOrderDryRunBridgePolicy()
        assert p.order_ticket_created is False
        assert p.order_ticket_allowed is False
        assert p.order_ticket_submittable is False

    def test_no_broker_call(self):
        p = PaperclipOrderDryRunBridgePolicy()
        assert p.broker_called is False
        assert p.paper_broker_called is False
        assert p.dhan_called is False
        assert p.provider_called is False

    def test_no_runtime_mutation(self):
        p = PaperclipOrderDryRunBridgePolicy()
        assert p.runtime_config_mutated is False
        assert p.session_loop_wired is False

    def test_no_agent_bridge_change(self):
        p = PaperclipOrderDryRunBridgePolicy()
        assert p.agent_bridge_execution_enabled is False
        assert p.agent_bridge_default_behavior_changed is False

    def test_no_exit_halt_authority(self):
        p = PaperclipOrderDryRunBridgePolicy()
        assert p.exit_authority_enabled is False
        assert p.halt_authority_enabled is False

    def test_no_enforcement(self):
        p = PaperclipOrderDryRunBridgePolicy()
        assert p.blocking_enabled is False
        assert p.enforcement_enabled is False
        assert p.automatic_promotion_enabled is False
        assert p.production_required_enabled is False
        assert p.required_mode_enabled is False

    def test_allowed_capability_flag_is_correct(self):
        assert ALLOWED_CAPABILITY_FLAG == "agent_bridge_dry_run_hook_enabled"

    def test_agent_bridge_dry_run_hook_enabled_consistent(self):
        p_disabled = PaperclipOrderDryRunBridgePolicy()
        assert p_disabled.agent_bridge_dry_run_hook_enabled is False
        p_audit = PaperclipOrderDryRunBridgePolicy(enabled=True, mode="AUDIT_ONLY")
        assert p_audit.agent_bridge_dry_run_hook_enabled is True
