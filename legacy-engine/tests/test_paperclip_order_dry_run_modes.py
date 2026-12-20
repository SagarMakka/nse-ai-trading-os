from __future__ import annotations

from app.paperclip_order_dry_run_envelope import (
    PaperclipOrderDryRunSettings,
    PaperclipOrderDryRunEvidence,
    OrderDryRunMode,
    OrderDryRunStatus,
    run_dry_run_envelope,
)


class TestDryRunModeDisabled:
    def test_disabled_returns_noop(self):
        ev = PaperclipOrderDryRunEvidence.from_fixture()
        s = PaperclipOrderDryRunSettings()
        envelope = run_dry_run_envelope(ev, settings=s)
        assert envelope.status == OrderDryRunStatus.DISABLED_NOOP.value

    def test_disabled_even_with_clean_evidence(self):
        ev = PaperclipOrderDryRunEvidence.from_fixture()
        s = PaperclipOrderDryRunSettings(enabled=False, mode="DRY_RUN_ENVELOPE_ONLY")
        envelope = run_dry_run_envelope(ev, settings=s)
        assert envelope.status == OrderDryRunStatus.DISABLED_NOOP.value

    def test_default_settings_is_disabled(self):
        s = PaperclipOrderDryRunSettings()
        assert s.is_disabled() is True

    def test_explicit_disabled(self):
        s = PaperclipOrderDryRunSettings(enabled=False, mode="DISABLED")
        assert s.is_disabled() is True

    def test_disabled_noop_keep_observing(self):
        ev = PaperclipOrderDryRunEvidence.from_fixture()
        s = PaperclipOrderDryRunSettings()
        envelope = run_dry_run_envelope(ev, settings=s)
        from app.paperclip_order_dry_run_envelope import DryRunNextStep
        assert envelope.recommended_next_step == DryRunNextStep.KEEP_OBSERVING.value


class TestDryRunModeEnabled:
    def test_dry_run_enabled(self):
        ev = PaperclipOrderDryRunEvidence.from_fixture()
        s = PaperclipOrderDryRunSettings(enabled=True, mode="DRY_RUN_ENVELOPE_ONLY")
        envelope = run_dry_run_envelope(ev, settings=s)
        assert envelope.status == OrderDryRunStatus.DRY_RUN_ENVELOPE_READY_FOR_CP15_DESIGN_ONLY.value

    def test_dry_run_is_not_disabled(self):
        s = PaperclipOrderDryRunSettings(enabled=True, mode="DRY_RUN_ENVELOPE_ONLY")
        assert s.is_disabled() is False

    def test_dry_run_is_dry_run_envelope_only(self):
        s = PaperclipOrderDryRunSettings(enabled=True, mode="DRY_RUN_ENVELOPE_ONLY")
        assert s.is_dry_run_envelope_only() is True

    def test_dry_run_disabled_is_not_envelope_only(self):
        s = PaperclipOrderDryRunSettings()
        assert s.is_dry_run_envelope_only() is False

    def test_dry_run_returns_cp15_design_step(self):
        ev = PaperclipOrderDryRunEvidence.from_fixture()
        s = PaperclipOrderDryRunSettings(enabled=True, mode="DRY_RUN_ENVELOPE_ONLY")
        envelope = run_dry_run_envelope(ev, settings=s)
        from app.paperclip_order_dry_run_envelope import DryRunNextStep
        assert envelope.recommended_next_step == DryRunNextStep.REQUEST_CP15_DEFAULT_DISABLED_BRIDGE_DESIGN.value


class TestDryRunModeValidation:
    def test_invalid_mode_string(self):
        s = PaperclipOrderDryRunSettings(enabled=True, mode="INVALID")
        assert s.mode == OrderDryRunMode.DISABLED.value
        assert s.enabled is False

    def test_empty_mode_string(self):
        s = PaperclipOrderDryRunSettings(enabled=True, mode="")
        assert s.mode == OrderDryRunMode.DISABLED.value
        assert s.enabled is False

    def test_unknown_mode_validation(self):
        s = PaperclipOrderDryRunSettings(enabled=True, mode="UNKNOWN")
        blockers = s.validate()
        # invalid mode falls back to disabled, no error from validate
        assert blockers == []

    def test_enabled_requires_dry_run_envelope_only(self):
        s = PaperclipOrderDryRunSettings(enabled=True, mode="DISABLED")
        blockers = s.validate()
        assert blockers == []  # disabled mode in enabled field still fine, falls back

    def test_mode_in_to_dict(self):
        s = PaperclipOrderDryRunSettings(enabled=True, mode="DRY_RUN_ENVELOPE_ONLY")
        d = s.to_dict()
        assert d["mode"] == "DRY_RUN_ENVELOPE_ONLY"

    def test_dry_run_envelope_sets_expected_fields(self):
        ev = PaperclipOrderDryRunEvidence.from_fixture()
        s = PaperclipOrderDryRunSettings(enabled=True, mode="DRY_RUN_ENVELOPE_ONLY")
        envelope = run_dry_run_envelope(ev, settings=s)
        assert envelope.dry_run_envelope_only is True
        assert envelope.non_executing is True
        assert envelope.non_submittable is True
        assert envelope.broker_payload_forbidden is True
        assert envelope.order_ticket_forbidden is True
        assert envelope.accepted_for_cp15_design_only is True
