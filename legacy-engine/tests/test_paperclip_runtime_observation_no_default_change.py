from __future__ import annotations

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.paperclip_runtime_observation import (
    PaperclipRuntimeObservationSettings,
    RuntimeObservationDecision,
    ObservationMode,
    DEFAULT_OBSERVATION_MODE,
)


class TestDefaultInvariants:
    def test_default_mode_is_disabled(self) -> None:
        assert DEFAULT_OBSERVATION_MODE == ObservationMode.DISABLED

    def test_default_settings_all_safe(self) -> None:
        s = PaperclipRuntimeObservationSettings()
        assert s.enabled is False
        assert s.mode == "DISABLED"
        assert s.runtime_authority_enabled is False
        assert s.production_required_enabled is False
        assert s.blocking_enabled is False
        assert s.required_mode_enabled is False
        assert s.enforcement_enabled is False
        assert s.automatic_promotion_enabled is False

    def test_default_decision_all_safe(self) -> None:
        d = RuntimeObservationDecision()
        assert d.allowed_to_continue is True
        assert d.runtime_authority_enabled is False
        assert d.production_required_enabled is False
        assert d.blocking_enabled is False
        assert d.required_mode_enabled is False
        assert d.enforcement_enabled is False
        assert d.automatic_promotion_enabled is False
        assert d.paperclip_can_execute_orders is False
        assert d.paperclip_can_execute_exits is False
        assert d.paperclip_can_execute_halts is False

    def test_decision_to_dict_has_false_flags(self) -> None:
        d = RuntimeObservationDecision()
        data = d.to_dict()
        for flag in (
            "runtime_authority_enabled", "production_required_enabled",
            "blocking_enabled", "required_mode_enabled", "enforcement_enabled",
            "automatic_promotion_enabled",
            "paperclip_can_execute_orders", "paperclip_can_execute_exits",
            "paperclip_can_execute_halts",
        ):
            assert data[flag] is False, f"{flag} should be False in default decision"

    def test_no_required_mode_in_enum(self) -> None:
        values = [m.value for m in ObservationMode]
        assert "DISABLED" in values
        assert "SHADOW_OBSERVE" in values
        assert "REQUIRED" not in values

    def test_settings_validate_rejects_required_mode(self) -> None:
        s = PaperclipRuntimeObservationSettings(mode="REQUIRED")
        errors = s.validate()
        assert any("mode must be DISABLED or SHADOW_OBSERVE" in e for e in errors)

    def test_settings_validate_rejects_authority(self) -> None:
        s = PaperclipRuntimeObservationSettings(
            enabled=True,
            mode="SHADOW_OBSERVE",
            runtime_authority_enabled=True,
        )
        errors = s.validate()
        assert any("runtime_authority_enabled must be False" in e for e in errors)

    def test_settings_validate_rejects_production_required(self) -> None:
        s = PaperclipRuntimeObservationSettings(
            enabled=True,
            mode="SHADOW_OBSERVE",
            production_required_enabled=True,
        )
        errors = s.validate()
        assert any("production_required_enabled must be False" in e for e in errors)

    def test_settings_validate_rejects_blocking(self) -> None:
        s = PaperclipRuntimeObservationSettings(
            enabled=True,
            mode="SHADOW_OBSERVE",
            blocking_enabled=True,
        )
        errors = s.validate()
        assert any("blocking_enabled must be False" in e for e in errors)

    def test_settings_validate_rejects_required_mode_flag(self) -> None:
        s = PaperclipRuntimeObservationSettings(
            enabled=True,
            mode="SHADOW_OBSERVE",
            required_mode_enabled=True,
        )
        errors = s.validate()
        assert any("required_mode_enabled must be False" in e for e in errors)

    def test_settings_validate_rejects_enforcement(self) -> None:
        s = PaperclipRuntimeObservationSettings(
            enabled=True,
            mode="SHADOW_OBSERVE",
            enforcement_enabled=True,
        )
        errors = s.validate()
        assert any("enforcement_enabled must be False" in e for e in errors)

    def test_settings_validate_rejects_auto_promotion(self) -> None:
        s = PaperclipRuntimeObservationSettings(
            enabled=True,
            mode="SHADOW_OBSERVE",
            automatic_promotion_enabled=True,
        )
        errors = s.validate()
        assert any("automatic_promotion_enabled must be False" in e for e in errors)

    def test_is_active_requires_enabled_and_shadow_observe(self) -> None:
        s_disabled = PaperclipRuntimeObservationSettings()
        assert not s_disabled.is_active()

        s_enabled_disabled_mode = PaperclipRuntimeObservationSettings(
            enabled=True, mode="DISABLED",
        )
        assert not s_enabled_disabled_mode.is_active()

        s_active = PaperclipRuntimeObservationSettings(
            enabled=True, mode="SHADOW_OBSERVE",
        )
        assert s_active.is_active()

    def test_disabled_is_disabled(self) -> None:
        s = PaperclipRuntimeObservationSettings()
        assert s.is_disabled()
        s2 = PaperclipRuntimeObservationSettings(enabled=True, mode="SHADOW_OBSERVE")
        assert not s2.is_disabled()

    def test_observe_runtime_candidate_noop_when_disabled(self) -> None:
        from app.paperclip_runtime_observation import (
            observe_runtime_candidate,
            OBSERVATION_STATUS_DISABLED_NOOP,
        )
        dec = observe_runtime_candidate()
        assert dec.status == OBSERVATION_STATUS_DISABLED_NOOP
        assert dec.allowed_to_continue is True
        assert dec.runtime_authority_enabled is False
