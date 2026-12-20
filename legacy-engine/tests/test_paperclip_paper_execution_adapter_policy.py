from __future__ import annotations

from app.paperclip_paper_execution_adapter_policy import (
    PaperclipPaperExecutionAdapterPolicy,
    PaperExecutionAdapterMode,
    DANGEROUS_FLAGS,
    ALLOWED_CAPABILITY_FLAG,
    CP16_PAPER_EXECUTION_ADAPTER_VERSION,
)


class TestAdapterPolicyDefaults:
    def test_default_disabled(self):
        p = PaperclipPaperExecutionAdapterPolicy()
        assert p.enabled is False
        assert p.mode == PaperExecutionAdapterMode.DISABLED.value
        assert p.paper_execution_null_adapter_design_enabled is False
        assert p.can_submit_to_broker is False
        assert p.can_execute_order is False

    def test_default_disabled_from_class(self):
        p = PaperclipPaperExecutionAdapterPolicy.default_disabled()
        assert p.enabled is False
        assert p.mode == PaperExecutionAdapterMode.DISABLED.value
        assert p.paper_execution_null_adapter_design_enabled is False

    def test_null_adapter_test_only_enables_design_flag(self):
        p = PaperclipPaperExecutionAdapterPolicy(
            enabled=True, mode="NULL_ADAPTER_TEST_ONLY"
        )
        assert p.enabled is True
        assert p.dry_run is True
        assert p.paper_execution_null_adapter_design_enabled is True
        assert p.null_adapter_only is True
        assert p.fixture_only is True
        assert p.can_submit_to_broker is False
        assert p.can_execute_order is False

    def test_null_adapter_test_only_forces_dry_run_true(self):
        p = PaperclipPaperExecutionAdapterPolicy(
            enabled=True, mode="NULL_ADAPTER_TEST_ONLY", dry_run=False
        )
        assert p.dry_run is True
        assert p.is_null_adapter_test_only() is True

    def test_invalid_mode_falls_back_to_disabled(self):
        p = PaperclipPaperExecutionAdapterPolicy(enabled=True, mode="REQUIRED")
        assert p.enabled is False
        assert p.mode == PaperExecutionAdapterMode.DISABLED.value
        assert p.paper_execution_null_adapter_design_enabled is False

    def test_disabled_returns_disabled(self):
        p = PaperclipPaperExecutionAdapterPolicy()
        assert p.is_disabled() is True

    def test_null_adapter_test_only_not_disabled(self):
        p = PaperclipPaperExecutionAdapterPolicy(
            enabled=True, mode="NULL_ADAPTER_TEST_ONLY"
        )
        assert p.is_disabled() is False
        assert p.is_null_adapter_test_only() is True

    def test_all_dangerous_flags_default_false(self):
        p = PaperclipPaperExecutionAdapterPolicy()
        for flag in DANGEROUS_FLAGS:
            val = getattr(p, flag, None)
            if val is not None:
                assert val is False, f"{flag} is not False"

    def test_allowed_capability_flag(self):
        assert ALLOWED_CAPABILITY_FLAG == "paper_execution_null_adapter_design_enabled"

    def test_version_constant(self):
        assert CP16_PAPER_EXECUTION_ADAPTER_VERSION == "cp16-v1"


class TestAdapterPolicyValidate:
    def test_validate_clean(self):
        p = PaperclipPaperExecutionAdapterPolicy(
            enabled=True, mode="NULL_ADAPTER_TEST_ONLY"
        )
        blockers = p.validate()
        assert blockers == []

    def test_validate_disabled_noop(self):
        p = PaperclipPaperExecutionAdapterPolicy()
        blockers = p.validate()
        assert blockers == []

    def test_validate_invalid_mode_falls_back_disabled(self):
        p = PaperclipPaperExecutionAdapterPolicy(enabled=True, mode="INVALID")
        blockers = p.validate()
        assert blockers == []
        assert p.is_disabled() is True

    def test_validate_dangerous_flag(self):
        p = PaperclipPaperExecutionAdapterPolicy(
            enabled=True, mode="NULL_ADAPTER_TEST_ONLY",
            runtime_authority_enabled=True,
        )
        blockers = p.validate()
        assert any("unsafe_flag:runtime_authority_enabled" in b for b in blockers)

    def test_validate_mutated_dry_run_false_blocks(self):
        p = PaperclipPaperExecutionAdapterPolicy(
            enabled=True, mode="NULL_ADAPTER_TEST_ONLY"
        )
        p.dry_run = False
        blockers = p.validate()
        assert "dry_run_must_be_true" in blockers


class TestAdapterPolicyToDict:
    def test_to_dict_all_false_for_disabled(self):
        p = PaperclipPaperExecutionAdapterPolicy()
        d = p.to_dict()
        assert d["enabled"] is False
        assert d["mode"] == "DISABLED"
        assert d["paper_execution_null_adapter_design_enabled"] is False
        assert d["fixture_only"] is True
        assert d["null_adapter_only"] is True
        assert d["can_submit_to_broker"] is False
        assert d["can_execute_order"] is False
        for flag in DANGEROUS_FLAGS:
            assert d[flag] is False, f"{flag} in to_dict is not False"

    def test_to_dict_design_flag_enabled_in_test_mode(self):
        p = PaperclipPaperExecutionAdapterPolicy(
            enabled=True, mode="NULL_ADAPTER_TEST_ONLY"
        )
        d = p.to_dict()
        assert d["dry_run"] is True
        assert d["paper_execution_null_adapter_design_enabled"] is True
