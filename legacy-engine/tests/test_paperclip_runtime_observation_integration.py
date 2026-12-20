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
    OBSERVATION_STATUS_OBSERVED,
    OBSERVATION_STATUS_SAFETY_VIOLATION,
)
from app.paperclip_runtime_observation_store import (
    write_runtime_observation,
    read_latest_runtime_observation,
    read_latest_runtime_observation_report,
)
from app.paperclip_runtime_observation_report import (
    build_runtime_observation_report,
)


class TestEndToEnd:
    def test_observe_store_read_full_cycle(self, tmp_path: Path) -> None:
        settings = PaperclipRuntimeObservationSettings(
            enabled=True,
            mode="SHADOW_OBSERVE",
            write_artifacts=True,
        )
        cand = {
            "candidate_record": {
                "candidate_id": "INT-C1",
                "symbol": "TCS",
                "strategy": "momentum",
            }
        }
        ctx = {
            "fact_hash": "FH-INT",
            "fact_id": "F-INT",
            "run_id": "R-INT",
            "session_id": "S-INT",
            "cycle_id": "C-INT",
            "final30_lock_id": "L-INT",
            "final30_symbols": ["TCS"],
        }

        dec = observe_runtime_candidate(candidate=cand, context=ctx, settings=settings)
        assert dec.status == OBSERVATION_STATUS_OBSERVED
        assert dec.allowed_to_continue is True

        obs_input = RuntimeObservationInput.from_dict({
            "candidate_record": cand["candidate_record"],
            "run_id": "R-INT",
            "session_id": "S-INT",
            "cycle_id": "C-INT",
            "final30_lock_id": "L-INT",
            "final30_symbols": ["TCS"],
            "fact_packet": ctx,
        })

        event = build_evaluation_event_from_observation(obs_input, dec)
        assert event is not None
        assert event.event_id == dec.observation_id
        assert event.is_valid

        governance = build_governance_from_evaluation_events([event])
        assert governance.observed_events >= 1

        paths = write_runtime_observation(dec, obs_input, [event], governance, project_root=tmp_path)
        assert paths["decision"].exists()
        assert paths["report"].exists()
        assert paths["events"].exists()

        read_dec = read_latest_runtime_observation(project_root=tmp_path)
        assert read_dec["observation_id"] == dec.observation_id
        assert read_dec["runtime_authority_enabled"] is False

        read_report = read_latest_runtime_observation_report(project_root=tmp_path)
        assert read_report["evaluation_event_count"] == 1
        assert read_report["governance_status"] is not None
        assert read_report["runtime_authority_enabled"] is False
        assert read_report["blocking_enabled"] is False

        report = build_runtime_observation_report(dec, [event])
        data = report.to_dict()
        assert data["evaluation_event_count"] == 1
        assert data["observation_decision"]["status"] == OBSERVATION_STATUS_OBSERVED

    def test_safety_violation_full_cycle(self, tmp_path: Path) -> None:
        settings = PaperclipRuntimeObservationSettings(
            enabled=True,
            mode="SHADOW_OBSERVE",
        )
        cand = {
            "candidate_record": {
                "candidate_id": "INT-C2",
                "symbol": "INFY",
                "strategy": "momentum",
            }
        }
        ctx = {
            "fact_hash": "FH-INT-2",
            "fact_id": "F-INT-2",
            "runtime_authority_enabled": True,
            "order_executed": True,
        }

        dec = observe_runtime_candidate(candidate=cand, context=ctx, settings=settings)
        assert dec.status == OBSERVATION_STATUS_SAFETY_VIOLATION
        assert dec.allowed_to_continue is True
        assert any("runtime_authority_enabled detected" in w for w in dec.warnings)

    def test_shadow_decision_integration(self, tmp_path: Path) -> None:
        settings = PaperclipRuntimeObservationSettings(
            enabled=True,
            mode="SHADOW_OBSERVE",
        )
        cand = {
            "candidate_record": {
                "candidate_id": "INT-C3",
                "symbol": "RELIANCE",
                "strategy": "momentum",
            }
        }
        ctx = {
            "fact_hash": "FH-INT-3",
            "fact_id": "F-INT-3",
        }
        sd = {
            "mode": "SHADOW_VALIDATE",
            "would_block": True,
            "runtime_authority_enabled": False,
        }

        dec = observe_runtime_candidate(
            candidate=cand, context=ctx, settings=settings, shadow_decision=sd,
        )
        assert dec.would_block_if_enforced is True

        obs_input = RuntimeObservationInput.from_dict({
            "candidate_record": cand["candidate_record"],
            "shadow_wiring_decision": sd,
            "fact_packet": ctx,
        })
        event = build_evaluation_event_from_observation(obs_input, dec)
        assert event is not None
        assert event.shadow_mode == "SHADOW_VALIDATE"
        assert event.would_block is True
        assert event.runtime_authority_enabled is False

    def test_disabled_mode_no_artifacts(self, tmp_path: Path) -> None:
        settings = PaperclipRuntimeObservationSettings()
        cand = {"candidate_record": {"candidate_id": "INT-C4"}}

        dec = observe_runtime_candidate(candidate=cand, settings=settings)
        assert not dec.should_write_artifact
        assert not dec.should_generate_evaluation_event
