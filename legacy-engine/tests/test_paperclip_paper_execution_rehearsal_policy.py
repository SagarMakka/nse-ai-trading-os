from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.paperclip_paper_execution_rehearsal_policy import (
    CP17_PAPER_EXECUTION_REHEARSAL_VERSION,
    DANGEROUS_FLAGS,
    PaperExecutionRehearsalMode,
    PaperExecutionRehearsalStatus,
    PaperclipPaperExecutionRehearsalPolicy,
)


class TestPolicyDefaults:
    def test_default_enabled_false(self):
        p = PaperclipPaperExecutionRehearsalPolicy()
        assert p.enabled is False

    def test_default_mode_disabled(self):
        p = PaperclipPaperExecutionRehearsalPolicy()
        assert p.mode == PaperExecutionRehearsalMode.DISABLED.value

    def test_default_fixture_only(self):
        p = PaperclipPaperExecutionRehearsalPolicy()
        assert p.fixture_only is True

    def test_default_non_executing(self):
        p = PaperclipPaperExecutionRehearsalPolicy()
        assert p.non_executing is True

    def test_default_non_submittable(self):
        p = PaperclipPaperExecutionRehearsalPolicy()
        assert p.non_submittable is True

    def test_default_audit_only(self):
        p = PaperclipPaperExecutionRehearsalPolicy()
        assert p.audit_only is True

    def test_default_can_execute_order_false(self):
        p = PaperclipPaperExecutionRehearsalPolicy()
        assert p.can_execute_order is False

    def test_default_can_call_paper_broker_false(self):
        p = PaperclipPaperExecutionRehearsalPolicy()
        assert p.can_call_paper_broker is False

    def test_default_runtime_authority_false(self):
        p = PaperclipPaperExecutionRehearsalPolicy()
        assert p.runtime_authority is False

    def test_default_agent_bridge_modified_false(self):
        p = PaperclipPaperExecutionRehearsalPolicy()
        assert p.agent_bridge_modified is False

    def test_default_session_loop_wired_false(self):
        p = PaperclipPaperExecutionRehearsalPolicy()
        assert p.session_loop_wired is False

    def test_default_exit_halt_authority_false(self):
        p = PaperclipPaperExecutionRehearsalPolicy()
        assert p.exit_authority is False
        assert p.halt_authority is False

    def test_default_next_checkpoint(self):
        p = PaperclipPaperExecutionRehearsalPolicy()
        assert p.to_dict().get("next_checkpoint") == "CP18_FUTURE_DISABLED_DESIGN_ONLY"

    def test_default_disabled_method(self):
        p = PaperclipPaperExecutionRehearsalPolicy()
        assert p.is_disabled() is True


class TestInvalidMode:
    def test_invalid_mode_fails_disabled(self):
        p = PaperclipPaperExecutionRehearsalPolicy(
            enabled=True,
            mode="INVALID_MODE",
        )
        assert p.is_disabled() is True
        assert p.mode == PaperExecutionRehearsalMode.DISABLED.value

    def test_invalid_mode_validate_returns_blocker(self):
        p = PaperclipPaperExecutionRehearsalPolicy(
            enabled=True,
            mode="BOGUS_MODE",
        )
        blockers = p.validate()
        assert any("invalid_mode" in b for b in blockers)


class TestFixtureRehearsalMode:
    def test_fixture_rehearsal_enabled(self):
        p = PaperclipPaperExecutionRehearsalPolicy(
            enabled=True,
            mode=PaperExecutionRehearsalMode.FIXTURE_ONLY_REHEARSAL.value,
        )
        assert p.is_fixture_rehearsal() is True
        assert p.is_disabled() is False

    def test_fixture_rehearsal_forces_safety_flags(self):
        p = PaperclipPaperExecutionRehearsalPolicy(
            enabled=True,
            mode=PaperExecutionRehearsalMode.FIXTURE_ONLY_REHEARSAL.value,
        )
        assert p.non_executing is True
        assert p.non_submittable is True
        assert p.audit_only is True
        assert p.can_execute_order is False
        assert p.can_submit_order is False
        assert p.can_call_paper_broker is False
        assert p.can_call_broker is False
        assert p.can_call_dhan is False
        assert p.can_call_provider is False
        assert p.runtime_authority is False
        assert p.exit_authority is False
        assert p.halt_authority is False
        assert p.agent_bridge_modified is False
        assert p.session_loop_wired is False

    def test_fixture_rehearsal_to_dict_safe(self):
        p = PaperclipPaperExecutionRehearsalPolicy(
            enabled=True,
            mode=PaperExecutionRehearsalMode.FIXTURE_ONLY_REHEARSAL.value,
        )
        d = p.to_dict()
        assert d.get("fixture_only") is True
        assert d.get("non_executing") is True
        assert d.get("non_submittable") is True
        assert d.get("audit_only") is True
        assert d.get("can_execute_order") is False

    def test_fixture_rehearsal_validate_clean(self):
        p = PaperclipPaperExecutionRehearsalPolicy(
            enabled=True,
            mode=PaperExecutionRehearsalMode.FIXTURE_ONLY_REHEARSAL.value,
        )
        blockers = p.validate()
        assert blockers == []


class TestVersion:
    def test_version_present(self):
        assert CP17_PAPER_EXECUTION_REHEARSAL_VERSION == "cp17-v1"

    def test_version_in_dict(self):
        p = PaperclipPaperExecutionRehearsalPolicy()
        assert p.to_dict().get("version") == "cp17-v1"


class TestDangerousFlags:
    def test_no_dangerous_flag_true_in_default(self):
        p = PaperclipPaperExecutionRehearsalPolicy()
        for flag in DANGEROUS_FLAGS:
            assert getattr(p, flag, False) is False, f"{flag} is not False"

    def test_no_dangerous_flag_true_in_fixture_rehearsal(self):
        p = PaperclipPaperExecutionRehearsalPolicy(
            enabled=True,
            mode=PaperExecutionRehearsalMode.FIXTURE_ONLY_REHEARSAL.value,
        )
        for flag in DANGEROUS_FLAGS:
            assert getattr(p, flag, False) is False, f"{flag} is not False"


class TestDefaultDisabledClassMethod:
    def test_default_disabled_returns_disabled(self):
        p = PaperclipPaperExecutionRehearsalPolicy.default_disabled()
        assert p.enabled is False
        assert p.mode == PaperExecutionRehearsalMode.DISABLED.value
