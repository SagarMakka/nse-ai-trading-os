from __future__ import annotations

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.paperclip_runtime_observation import (
    PaperclipRuntimeObservationSettings,
    RuntimeObservationInput,
    RuntimeObservationDecision,
    observe_runtime_candidate,
    build_evaluation_event_from_observation,
    build_governance_from_evaluation_events,
    call_with_runtime_observation,
    ObservationMode,
    CP9_OBSERVATION_VERSION,
    OBSERVATION_STATUS_DISABLED_NOOP,
    OBSERVATION_STATUS_OBSERVED,
    OBSERVATION_STATUS_OBSERVED_WITH_WARNINGS,
    OBSERVATION_STATUS_SAFETY_VIOLATION,
    OBSERVATION_STATUS_INVALID,
    DEFAULT_OBSERVATION_MODE,
)


class TestSettings:
    def test_default_disabled(self) -> None:
        s = PaperclipRuntimeObservationSettings()
        assert s.enabled is False
        assert s.mode == "DISABLED"
        assert s.dry_run is True
        assert s.runtime_authority_enabled is False
        assert s.production_required_enabled is False
        assert s.blocking_enabled is False
        assert s.required_mode_enabled is False
        assert s.enforcement_enabled is False
        assert s.automatic_promotion_enabled is False
        assert s.paperclip_can_execute_orders is False
        assert s.paperclip_can_execute_exits is False
        assert s.paperclip_can_execute_halts is False
        assert s.order_execution_changed is False
        assert s.exit_execution_changed is False
        assert s.halt_execution_changed is False

    def test_is_active_only_when_enabled_and_shadow_observe(self) -> None:
        s = PaperclipRuntimeObservationSettings(enabled=True, mode="SHADOW_OBSERVE")
        assert s.is_active()

        s = PaperclipRuntimeObservationSettings(enabled=True, mode="DISABLED")
        assert not s.is_active()

        s = PaperclipRuntimeObservationSettings(enabled=False, mode="SHADOW_OBSERVE")
        assert not s.is_active()

    def test_is_disabled_when_not_enabled(self) -> None:
        s = PaperclipRuntimeObservationSettings()
        assert s.is_disabled()

        s = PaperclipRuntimeObservationSettings(enabled=True, mode="SHADOW_OBSERVE")
        assert not s.is_disabled()

    def test_validate_passes_for_valid_settings(self) -> None:
        s = PaperclipRuntimeObservationSettings(enabled=True, mode="SHADOW_OBSERVE")
        errors = s.validate()
        assert errors == []

    def test_validate_fails_for_authority_flags(self) -> None:
        s = PaperclipRuntimeObservationSettings(
            enabled=True, mode="SHADOW_OBSERVE",
            runtime_authority_enabled=True,
        )
        errors = s.validate()
        assert any("runtime_authority_enabled must be False" in e for e in errors)

    def test_validate_fails_for_invalid_mode(self) -> None:
        errors = PaperclipRuntimeObservationSettings(mode="REQUIRED").validate()
        assert any("mode must be DISABLED or SHADOW_OBSERVE" in e for e in errors)

    def test_validate_fails_all_forbidden_flags(self) -> None:
        s = PaperclipRuntimeObservationSettings(
            enabled=True, mode="SHADOW_OBSERVE",
            runtime_authority_enabled=True,
            production_required_enabled=True,
            blocking_enabled=True,
            required_mode_enabled=True,
            enforcement_enabled=True,
            automatic_promotion_enabled=True,
            paperclip_can_execute_orders=True,
            paperclip_can_execute_exits=True,
            paperclip_can_execute_halts=True,
            order_execution_changed=True,
            exit_execution_changed=True,
            halt_execution_changed=True,
        )
        errors = s.validate()
        assert len(errors) >= 12


class TestObservationInput:
    def test_from_dict_minimal(self) -> None:
        obs = RuntimeObservationInput.from_dict({})
        assert obs.observation_id == ""
        assert obs.timestamp == ""
        assert obs.symbol == ""

    def test_from_dict_with_fields(self) -> None:
        raw = {
            "observation_id": "OBS-123",
            "timestamp": "2025-01-01T00:00:00Z",
            "candidate_record": {
                "candidate_id": "C1",
                "symbol": "TCS",
                "strategy": "momentum",
                "direction": "BUY",
                "entry_price": 150.0,
                "quantity": 10,
                "stop_loss": 145.0,
                "target": 160.0,
            },
            "fact_packet": {
                "run_id": "R1",
                "session_id": "S1",
                "cycle_id": "C1",
            },
        }
        obs = RuntimeObservationInput.from_dict(raw)
        assert obs.observation_id == "OBS-123"
        assert obs.candidate_id == "C1"
        assert obs.symbol == "TCS"
        assert obs.strategy_id == "momentum"
        assert obs.run_id == "R1"
        assert obs.entry_price == 150.0
        assert obs.quantity == 10

    def test_from_dict_with_shadow_decision(self) -> None:
        raw = {
            "observation_id": "OBS-1",
            "shadow_wiring_decision": {"mode": "SHADOW_VALIDATE"},
        }
        obs = RuntimeObservationInput.from_dict(raw)
        assert obs.shadow_wiring_decision == {"mode": "SHADOW_VALIDATE"}

    def test_from_dict_with_shadow_decision_alias(self) -> None:
        raw = {"shadow_decision": {"mode": "SHADOW_VALIDATE"}}
        obs = RuntimeObservationInput.from_dict(raw)
        assert obs.shadow_wiring_decision == {"mode": "SHADOW_VALIDATE"}

    def test_to_dict_roundtrip(self) -> None:
        original = RuntimeObservationInput(
            observation_id="OBS-1",
            candidate_id="C1",
            symbol="TCS",
            strategy_id="momentum",
            broker_path_reached=True,
            order_executed=False,
            final30_symbols=["TCS", "INFY"],
        )
        d = original.to_dict()
        restored = RuntimeObservationInput.from_dict(d)
        assert restored.observation_id == original.observation_id
        assert restored.candidate_id == original.candidate_id
        assert restored.broker_path_reached == original.broker_path_reached
        assert restored.order_executed == original.order_executed
        assert restored.final30_symbols == original.final30_symbols

    def test_from_dict_fact_packet_fallback(self) -> None:
        raw = {
            "run_id": "R1",
            "session_id": "S1",
            "cycle_id": "C1",
            "fact_packet": {},
        }
        obs = RuntimeObservationInput.from_dict(raw)
        assert obs.run_id == "R1"
        assert obs.session_id == "S1"
        assert obs.cycle_id == "C1"


class TestDecisionDefaults:
    def test_default_decision(self) -> None:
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

    def test_to_dict_contains_all_safety_flags(self) -> None:
        d = RuntimeObservationDecision()
        data = d.to_dict()
        assert data["runtime_authority_enabled"] is False
        assert data["production_required_enabled"] is False
        assert data["blocking_enabled"] is False
        assert data["enforcement_enabled"] is False
        assert data["paperclip_can_execute_orders"] is False
        assert data["paperclip_can_execute_exits"] is False
        assert data["paperclip_can_execute_halts"] is False
        assert data["allowed_to_continue"] is True


class TestObserveDisabled:
    def test_disabled_mode_returns_noop(self) -> None:
        settings = PaperclipRuntimeObservationSettings()
        dec = observe_runtime_candidate(
            candidate={"candidate_record": {"candidate_id": "C1"}},
            settings=settings,
        )
        assert dec.status == OBSERVATION_STATUS_DISABLED_NOOP
        assert dec.allowed_to_continue is True
        assert dec.should_generate_evaluation_event is False
        assert dec.should_write_artifact is False

    def test_disabled_mode_no_candidate(self) -> None:
        settings = PaperclipRuntimeObservationSettings()
        dec = observe_runtime_candidate(settings=settings)
        assert dec.status == OBSERVATION_STATUS_DISABLED_NOOP
        assert dec.allowed_to_continue is True


class TestObserveShadow:
    def test_observed_clean(self) -> None:
        settings = PaperclipRuntimeObservationSettings(enabled=True, mode="SHADOW_OBSERVE")
        cand = {
            "candidate_record": {
                "candidate_id": "C1",
                "symbol": "TCS",
                "strategy": "momentum",
            }
        }
        ctx = {"fact_hash": "FH1", "fact_id": "F1"}
        dec = observe_runtime_candidate(candidate=cand, context=ctx, settings=settings)
        assert dec.status == OBSERVATION_STATUS_OBSERVED
        assert dec.allowed_to_continue is True
        assert dec.should_generate_evaluation_event is True
        assert dec.should_write_artifact is True
        assert dec.candidate_id == "C1"
        assert dec.symbol == "TCS"
        assert dec.strategy_id == "momentum"

    def test_observed_with_observation_id(self) -> None:
        settings = PaperclipRuntimeObservationSettings(enabled=True, mode="SHADOW_OBSERVE")
        cand = {"candidate_record": {"candidate_id": "C1"}}
        dec = observe_runtime_candidate(candidate=cand, settings=settings)
        assert dec.observation_id.startswith("OBS-C1-")

    def test_observed_missing_candidate_id_adds_blocker(self) -> None:
        settings = PaperclipRuntimeObservationSettings(enabled=True, mode="SHADOW_OBSERVE")
        dec = observe_runtime_candidate(
            candidate={"candidate_record": {}},
            settings=settings,
        )
        assert "missing_candidate_id" in dec.blockers
        assert dec.status == OBSERVATION_STATUS_INVALID

    def test_observed_missing_fact_hash_adds_blocker(self) -> None:
        settings = PaperclipRuntimeObservationSettings(enabled=True, mode="SHADOW_OBSERVE")
        dec = observe_runtime_candidate(
            candidate={"candidate_record": {"candidate_id": "C1"}},
            settings=settings,
        )
        assert "missing_fact_hash" in dec.blockers

    def test_observed_with_warnings_only(self) -> None:
        settings = PaperclipRuntimeObservationSettings(enabled=True, mode="SHADOW_OBSERVE")
        dec = observe_runtime_candidate(
            candidate={"candidate_record": {"candidate_id": "C1", "symbol": "TCS"}},
            context={"fact_hash": "FH1"},
            shadow_decision={"would_block": True},
            settings=settings,
        )
        assert dec.status == OBSERVATION_STATUS_OBSERVED_WITH_WARNINGS
        assert "shadow wiring would block if enforced" in dec.warnings

    def test_safety_violation_from_context(self) -> None:
        settings = PaperclipRuntimeObservationSettings(enabled=True, mode="SHADOW_OBSERVE")
        cand = {"candidate_record": {"candidate_id": "C1", "symbol": "TCS", "strategy": "momentum"}}
        ctx = {"fact_hash": "FH1", "runtime_authority_enabled": True}
        dec = observe_runtime_candidate(candidate=cand, context=ctx, settings=settings)
        assert dec.status == OBSERVATION_STATUS_SAFETY_VIOLATION
        assert any("runtime_authority_enabled detected" in w for w in dec.warnings)
        assert dec.allowed_to_continue is True

    def test_safety_violation_from_shadow_decision(self) -> None:
        settings = PaperclipRuntimeObservationSettings(enabled=True, mode="SHADOW_OBSERVE")
        cand = {"candidate_record": {"candidate_id": "C1", "symbol": "TCS", "strategy": "momentum"}}
        ctx = {"fact_hash": "FH1"}
        sd = {"runtime_authority_enabled": True}
        dec = observe_runtime_candidate(
            candidate=cand, context=ctx, settings=settings, shadow_decision=sd,
        )
        assert dec.status == OBSERVATION_STATUS_SAFETY_VIOLATION
        assert any("runtime_authority_enabled" in w for w in dec.warnings)

    def test_execution_leak_detected(self) -> None:
        settings = PaperclipRuntimeObservationSettings(enabled=True, mode="SHADOW_OBSERVE")
        cand = {"candidate_record": {"candidate_id": "C1", "symbol": "TCS", "strategy": "momentum", "broker_path_reached": True}}
        ctx = {"fact_hash": "FH1"}
        dec = observe_runtime_candidate(candidate=cand, context=ctx, settings=settings)
        assert dec.status == OBSERVATION_STATUS_SAFETY_VIOLATION
        assert any("broker path reached" in w for w in dec.warnings)

    def test_root_context_execution_and_capability_flags_are_observed(self) -> None:
        settings = PaperclipRuntimeObservationSettings(enabled=True, mode="SHADOW_OBSERVE")
        cand = {"candidate_record": {"candidate_id": "C1", "symbol": "TCS"}}
        ctx = {
            "fact_hash": "FH1", "order_executed": True,
            "paperclip_can_execute_exits": True, "halt_execution_changed": True,
        }
        dec = observe_runtime_candidate(candidate=cand, context=ctx, settings=settings)
        assert dec.status == OBSERVATION_STATUS_SAFETY_VIOLATION
        assert dec.allowed_to_continue is True
        assert any("order executed" in w for w in dec.warnings)
        assert any("paperclip_can_execute_exits" in w for w in dec.warnings)

    def test_shadow_decision_execution_detected(self) -> None:
        settings = PaperclipRuntimeObservationSettings(enabled=True, mode="SHADOW_OBSERVE")
        cand = {"candidate_record": {"candidate_id": "C1", "symbol": "TCS", "strategy": "momentum"}}
        ctx = {"fact_hash": "FH1"}
        sd = {"order_executed": True, "broker_path_reached": True}
        dec = observe_runtime_candidate(
            candidate=cand, context=ctx, settings=settings, shadow_decision=sd,
        )
        assert dec.status == OBSERVATION_STATUS_SAFETY_VIOLATION
        assert any("shadow decision reports broker/order execution" in w for w in dec.warnings)

    def test_invalid_settings_returns_invalid(self) -> None:
        settings = PaperclipRuntimeObservationSettings(
            enabled=True, mode="SHADOW_OBSERVE",
            runtime_authority_enabled=True,
        )
        dec = observe_runtime_candidate(settings=settings)
        assert dec.status == OBSERVATION_STATUS_INVALID
        assert not dec.should_write_artifact

    def test_would_block_flag_from_shadow(self) -> None:
        settings = PaperclipRuntimeObservationSettings(enabled=True, mode="SHADOW_OBSERVE")
        cand = {"candidate_record": {"candidate_id": "C1", "symbol": "TCS", "strategy": "momentum"}}
        ctx = {"fact_hash": "FH1"}
        sd = {"would_block": True}
        dec = observe_runtime_candidate(
            candidate=cand, context=ctx, settings=settings, shadow_decision=sd,
        )
        assert dec.would_block_if_enforced is True
        assert dec.status == OBSERVATION_STATUS_OBSERVED_WITH_WARNINGS

    def test_decision_always_allows_continue(self) -> None:
        for ctx_flag in ("runtime_authority_enabled", "blocking_enabled", "order_executed"):
            settings = PaperclipRuntimeObservationSettings(enabled=True, mode="SHADOW_OBSERVE")
            cand = {"candidate_record": {"candidate_id": "C1", "symbol": "TCS"}}
            ctx = {"fact_hash": "FH1", ctx_flag: True}
            dec = observe_runtime_candidate(candidate=cand, context=ctx, settings=settings)
            assert dec.allowed_to_continue is True, f"should allow continue for {ctx_flag}"

    def test_no_observation_id_for_disabled(self) -> None:
        settings = PaperclipRuntimeObservationSettings()
        dec = observe_runtime_candidate(settings=settings)
        assert not dec.observation_id

    def test_observation_id_generated(self) -> None:
        settings = PaperclipRuntimeObservationSettings(enabled=True, mode="SHADOW_OBSERVE")
        cand = {"candidate_record": {"candidate_id": "C1"}}
        dec = observe_runtime_candidate(candidate=cand, settings=settings)
        assert dec.observation_id


class TestObverseWithoutAuthority:
    def test_wrapper_delegates(self) -> None:
        from app.paperclip_runtime_observation import observe_candidate_without_authority
        settings = PaperclipRuntimeObservationSettings(enabled=True, mode="SHADOW_OBSERVE")
        cand = {"candidate_record": {"candidate_id": "C1", "symbol": "TCS"}}
        ctx = {"fact_hash": "FH1", "fact_id": "F1"}
        dec = observe_candidate_without_authority(candidate=cand, context=ctx, settings=settings)
        assert dec.status == OBSERVATION_STATUS_OBSERVED


class TestBuildEvaluationEvent:
    def test_returns_none_when_not_should_generate(self) -> None:
        obs_input = RuntimeObservationInput()
        dec = RuntimeObservationDecision(should_generate_evaluation_event=False)
        assert build_evaluation_event_from_observation(obs_input, dec) is None

    def test_returns_event_when_should_generate(self) -> None:
        obs_input = RuntimeObservationInput(
            observation_id="OBS-1",
            run_id="R1",
            session_id="S1",
            cycle_id="C1",
            direction="BUY",
            final30_symbols=["TCS"],
        )
        dec = RuntimeObservationDecision(
            should_generate_evaluation_event=True,
            observation_id="OBS-1",
            candidate_id="C1",
            symbol="TCS",
            strategy_id="momentum",
            fact_hash="FH1",
            final30_lock_id="L1",
        )
        event = build_evaluation_event_from_observation(obs_input, dec)
        assert event is not None
        assert event.event_id == "OBS-1"
        assert event.is_valid
        assert not event.severe_violation

    def test_includes_shadow_decision_fields(self) -> None:
        obs_input = RuntimeObservationInput(
            observation_id="OBS-1",
            shadow_wiring_decision={"mode": "SHADOW_VALIDATE", "would_block": True},
        )
        dec = RuntimeObservationDecision(
            should_generate_evaluation_event=True,
            observation_id="OBS-1",
            candidate_id="C1",
            symbol="TCS",
            strategy_id="momentum",
            fact_hash="FH1",
            final30_lock_id="L1",
        )
        event = build_evaluation_event_from_observation(obs_input, dec)
        assert event is not None
        assert event.shadow_mode == "SHADOW_VALIDATE"
        assert event.would_block is True

    def test_execution_flags_carried_to_event(self) -> None:
        obs_input = RuntimeObservationInput(
            observation_id="OBS-1",
            broker_path_reached=True,
            order_executed=True,
        )
        dec = RuntimeObservationDecision(
            should_generate_evaluation_event=True,
            observation_id="OBS-1",
            candidate_id="C1",
            symbol="TCS",
            strategy_id="momentum",
            fact_hash="FH1",
            final30_lock_id="L1",
        )
        event = build_evaluation_event_from_observation(obs_input, dec)
        assert event is not None
        assert event.broker_path_reached is True
        assert event.order_executed is True
        assert event.execution_leak is True


class TestGovernance:
    def test_empty_events(self) -> None:
        gov = build_governance_from_evaluation_events([])
        assert gov.eligible is False
        assert gov.status in ("NOT_ELIGIBLE", "SHADOW_OBSERVATION_CONTINUE")

    def test_single_valid_event(self) -> None:
        from app.paperclip_shadow_evaluation import normalize_shadow_event
        event = normalize_shadow_event({
            "event_id": "E1", "candidate_id": "C1", "fact_hash": "FH1",
            "final30_lock_id": "L1", "symbol": "TCS", "fact_id": "F1",
        })
        gov = build_governance_from_evaluation_events([event])
        assert gov.observed_events >= 1

    def test_safety_observation_bridges_as_not_eligible(self) -> None:
        dec = RuntimeObservationDecision(
            observation_id="OBS-SAFE", candidate_id="C1", fact_hash="FH1",
            final30_lock_id="L1", status=OBSERVATION_STATUS_SAFETY_VIOLATION,
            should_generate_evaluation_event=True,
        )
        event = build_evaluation_event_from_observation(RuntimeObservationInput(), dec)
        assert event is not None
        assert event.severe_violation is True
        assert build_governance_from_evaluation_events([event]).eligible is False


class TestCallWithObservation:
    def test_returns_call_fn_result_and_decision(self) -> None:
        def fake_fn(cand: dict) -> str:
            return "call_result"

        settings = PaperclipRuntimeObservationSettings(enabled=True, mode="SHADOW_OBSERVE")
        result, dec = call_with_runtime_observation(
            fake_fn, {"candidate_record": {"candidate_id": "C1"}},
            settings=settings,
        )
        assert result == "call_result"
        assert isinstance(dec, RuntimeObservationDecision)

    def test_does_not_suppress_original_fn(self) -> None:
        side_effects: list[str] = []

        def fake_fn(cand: dict) -> str:
            side_effects.append("called")
            return "ok"

        settings = PaperclipRuntimeObservationSettings(enabled=True, mode="SHADOW_OBSERVE")
        call_with_runtime_observation(
            fake_fn, {"candidate_record": {"candidate_id": "C1"}},
            settings=settings,
        )
        assert "called" in side_effects

    def test_observation_error_fails_open_and_calls_original(self) -> None:
        called: list[bool] = []

        def fake_fn(cand: dict) -> str:
            called.append(True)
            return "ok"

        result, dec = call_with_runtime_observation(
            fake_fn,
            {"candidate_record": {"candidate_id": "C1"}},
            context=object(),  # type: ignore[arg-type]
            settings=PaperclipRuntimeObservationSettings(enabled=True, mode="SHADOW_OBSERVE"),
        )
        assert result == "ok"
        assert called == [True]
        assert dec.allowed_to_continue is True
        assert dec.status == OBSERVATION_STATUS_INVALID

    def test_works_with_disabled_settings(self) -> None:
        def fake_fn(cand: dict) -> str:
            return "ok"

        result, dec = call_with_runtime_observation(
            fake_fn, {"candidate_record": {"candidate_id": "C1"}},
        )
        assert result == "ok"
        assert dec.status == OBSERVATION_STATUS_DISABLED_NOOP

    def test_passes_args_and_kwargs_to_fn(self) -> None:
        def fake_fn(cand: dict, extra: str) -> str:
            return f"{cand.get('candidate_record', {}).get('candidate_id')}-{extra}"

        settings = PaperclipRuntimeObservationSettings(enabled=True, mode="SHADOW_OBSERVE")
        result, dec = call_with_runtime_observation(
            fake_fn, {"candidate_record": {"candidate_id": "C1"}},
            settings=settings,
            extra="test",
        )
        assert result == "C1-test"


class TestObservationMode:
    def test_default_is_disabled(self) -> None:
        assert DEFAULT_OBSERVATION_MODE == ObservationMode.DISABLED

    def test_enum_values(self) -> None:
        assert ObservationMode.DISABLED.value == "DISABLED"
        assert ObservationMode.SHADOW_OBSERVE.value == "SHADOW_OBSERVE"

    def test_version_constant(self) -> None:
        assert CP9_OBSERVATION_VERSION == "cp9-v1"
