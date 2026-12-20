from __future__ import annotations

import json
import tempfile
from pathlib import Path
import sys
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.paperclip_shadow_evaluation import (
    normalize_shadow_event,
    ShadowEvaluationEvent,
    ShadowEvaluationMetrics,
    EVENT_STATUS_VALID,
    EVENT_STATUS_INVALID,
    EVENT_STATUS_SAFETY_VIOLATION,
)
from app.paperclip_promotion_governance import (
    evaluate_promotion_readiness,
    PromotionGovernanceDecision,
    GOV_STATUS_NOT_ELIGIBLE,
    GOV_STATUS_SHADOW_OBSERVATION,
    GOV_STATUS_READY_FOR_HUMAN_REVIEW,
)
from app.paperclip_shadow_evaluation_store import (
    write_shadow_evaluation_report,
    read_latest_shadow_evaluation_report,
    read_latest_promotion_governance_decision,
    _sanitize_artifact,
    SHADOW_EVAL_DIR_REL,
)


def _make_raw(
    event_id: str = "E1",
    candidate_id: str = "C1",
    fact_hash: str = "FH1",
    final30_lock_id: str = "L1",
    **overrides: Any,
) -> dict[str, Any]:
    d: dict[str, Any] = {
        "event_id": event_id,
        "candidate_id": candidate_id,
        "fact_hash": fact_hash,
        "final30_lock_id": final30_lock_id,
        "run_id": "R1",
        "session_id": "S1",
        "cycle_id": "C1",
        "symbol": "TCS",
        "fact_id": "F1",
        "strategy_id": "strat1",
        "direction": "LONG",
    }
    d.update(overrides)
    return d


class TestFullPipeline:
    def test_normalize_metrics_governance_store_roundtrip(self) -> None:
        raw_events = [
            _make_raw(event_id="E1"),
            _make_raw(event_id="E2"),
            _make_raw(event_id="E3", outcome_available=True, outcome_status="PROFIT", pnl_points=5.0),
        ]
        events = [normalize_shadow_event(r) for r in raw_events]
        assert all(e.is_valid for e in events)

        metrics = ShadowEvaluationMetrics()
        metrics.compute(events)
        assert metrics.total_events == 3
        assert metrics.valid_events == 3

        governance = evaluate_promotion_readiness(metrics)
        assert not governance.eligible
        assert "insufficient_sample_size" in str(governance.blockers)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            paths = write_shadow_evaluation_report(events, metrics, governance, project_root=root)
            assert paths["events"].exists()
            assert paths["report"].exists()
            assert paths["governance"].exists()

            report = read_latest_shadow_evaluation_report(project_root=root)
            assert report is not None
            assert report["summary"]["event_count"] == 3
            assert report["summary"]["valid_event_count"] == 3
            assert report["runtime_authority_enabled"] is False

            gov_read = read_latest_promotion_governance_decision(project_root=root)
            assert gov_read is not None
            assert gov_read["eligible"] is False

    def test_invalid_events_do_not_inflate_valid_count(self) -> None:
        raw_events = [
            _make_raw(event_id="E1"),
            _make_raw(event_id="", candidate_id="C2", fact_hash="FH2", final30_lock_id="L2"),
            _make_raw(event_id="E3", candidate_id="", fact_hash="FH3", final30_lock_id="L3"),
        ]
        events = [normalize_shadow_event(r) for r in raw_events]
        metrics = ShadowEvaluationMetrics()
        metrics.compute(events)
        assert metrics.total_events == 3
        assert metrics.valid_events == 1
        assert metrics.invalid_events == 2

    def test_safety_violations_block_promotion(self) -> None:
        raw_events = [
            _make_raw(event_id="E1"),
            _make_raw(event_id="E2", runtime_authority_enabled=True),
        ]
        events = [normalize_shadow_event(r) for r in raw_events]
        metrics = ShadowEvaluationMetrics()
        metrics.compute(events)
        assert metrics.authority_leak_count == 1
        governance = evaluate_promotion_readiness(metrics)
        assert not governance.eligible
        assert governance.status == GOV_STATUS_NOT_ELIGIBLE

    def test_binding_anomaly_blocks_promotion(self) -> None:
        raw_events = [
            _make_raw(event_id="E1", blockers=["candidate_id_mismatch"]),
            _make_raw(event_id="E2"),
        ]
        events = [normalize_shadow_event(r) for r in raw_events]
        metrics = ShadowEvaluationMetrics()
        metrics.compute(events)
        assert metrics.binding_anomaly_count > 0
        governance = evaluate_promotion_readiness(metrics)
        assert not governance.eligible

    def test_high_confidence_promotion_not_enforcement(self) -> None:
        events = [normalize_shadow_event(_make_raw(event_id=f"E{i}", outcome_available=True, outcome_status="PROFIT", pnl_points=1.0)) for i in range(200)]
        metrics = ShadowEvaluationMetrics()
        metrics.compute(events)
        governance = evaluate_promotion_readiness(metrics, min_required_events=50)
        if governance.eligible:
            assert governance.runtime_authority_enabled is False
            assert governance.production_required_enabled is False
            assert governance.blocking_enabled is False
            assert governance.enforcement_enabled is False
            assert governance.status == GOV_STATUS_READY_FOR_HUMAN_REVIEW
            assert "READY_FOR_NEXT_CHECKPOINT_REVIEW does NOT mean REQUIRED" in str(governance.warnings)

    def test_legacy_anomaly_blocks_promotion(self) -> None:
        raw = _make_raw(event_id="E1", blockers=["legacy_agent_verdict_detected"])
        event = normalize_shadow_event(raw)
        assert event.legacy_agent_anomaly
        metrics = ShadowEvaluationMetrics()
        metrics.compute([event])
        assert metrics.legacy_agent_anomaly_count > 0
        governance = evaluate_promotion_readiness(metrics)
        assert not governance.eligible

    def test_nonce_replay_anomaly_blocks_promotion(self) -> None:
        raw = _make_raw(event_id="E1", blockers=["nonce_replay_detected"])
        event = normalize_shadow_event(raw)
        assert event.nonce_replay_anomaly
        metrics = ShadowEvaluationMetrics()
        metrics.compute([event])
        assert metrics.nonce_replay_anomaly_count > 0
        governance = evaluate_promotion_readiness(metrics)
        assert not governance.eligible

    def test_missing_outcomes_do_not_count_as_success(self) -> None:
        events = [normalize_shadow_event(_make_raw(event_id=f"E{i}")) for i in range(10)]
        metrics = ShadowEvaluationMetrics()
        metrics.compute(events)
        assert metrics.unknown_outcome_count == 10
        assert metrics.outcome_coverage_count == 0


class TestSanitization:
    def test_sanitize_authority_flags(self) -> None:
        data = _sanitize_artifact({
            "runtime_authority_enabled": True,
            "production_required_enabled": True,
            "required_mode_enabled": True,
            "blocking_enabled": True,
            "enforcement_enabled": True,
            "paperclip_can_execute_orders": True,
            "paperclip_can_execute_exits": True,
            "paperclip_can_execute_halts": True,
            "safe_field": "hello",
        })
        assert data["runtime_authority_enabled"] is False
        assert data["production_required_enabled"] is False
        assert data["required_mode_enabled"] is False
        assert data["blocking_enabled"] is False
        assert data["enforcement_enabled"] is False
        assert data["paperclip_can_execute_orders"] is False
        assert data["paperclip_can_execute_exits"] is False
        assert data["paperclip_can_execute_halts"] is False
        assert data["safe_field"] == "hello"

    def test_sanitize_removes_sensitive_keys(self) -> None:
        data = _sanitize_artifact({
            "access_token": "tok123",
            "api_key": "key456",
            "safe": "visible",
        })
        assert "access_token" not in data
        assert "api_key" not in data
        assert data["safe"] == "visible"

    def test_sanitize_redacts_secret_strings(self) -> None:
        result = _sanitize_artifact("super_secret_token_value")
        assert result == "[REDACTED]"

    def test_sanitize_list(self) -> None:
        data = _sanitize_artifact([{"secret": "s1"}, {"normal": "n1"}])
        assert "secret" not in data[0]
        assert data[1]["normal"] == "n1"

    def test_store_report_forced_false(self) -> None:
        events = [normalize_shadow_event(_make_raw(event_id="E1"))]
        metrics = ShadowEvaluationMetrics()
        metrics.compute(events)
        governance = evaluate_promotion_readiness(metrics)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_shadow_evaluation_report(events, metrics, governance, project_root=root)
            report_path = root / SHADOW_EVAL_DIR_REL / "latest_shadow_evaluation_report.json"
            report = json.loads(report_path.read_text(encoding="utf-8"))
            for flag in (
                "runtime_authority_enabled", "production_required_enabled",
                "required_mode_enabled", "blocking_enabled", "enforcement_enabled",
                "paperclip_can_execute_orders", "paperclip_can_execute_exits",
                "paperclip_can_execute_halts",
            ):
                assert report.get(flag) is False or flag not in report, f"{flag} must be False or absent"


class TestGovernanceDecisionSafety:
    def test_eligible_never_enables_authority(self) -> None:
        events = [normalize_shadow_event(_make_raw(event_id=f"E{i}", outcome_available=True, outcome_status="PROFIT", pnl_points=2.0)) for i in range(200)]
        metrics = ShadowEvaluationMetrics()
        metrics.compute(events)
        governance = evaluate_promotion_readiness(metrics, min_required_events=50)
        if governance.eligible:
            assert not governance.runtime_authority_enabled
            assert not governance.production_required_enabled
            assert not governance.blocking_enabled
            assert not governance.enforcement_enabled
            assert "READY_FOR_NEXT_CHECKPOINT_REVIEW" not in governance.status or "REQUIRED" not in str(governance.warnings)

    def test_zero_events_returns_not_eligible(self) -> None:
        metrics = ShadowEvaluationMetrics()
        metrics.compute([])
        governance = evaluate_promotion_readiness(metrics)
        assert not governance.eligible
        assert governance.status == GOV_STATUS_NOT_ELIGIBLE


class TestArtifactSafety:
    def test_artifact_does_not_contain_raw_nonce(self) -> None:
        events = [normalize_shadow_event(_make_raw(event_id="E1"))]
        metrics = ShadowEvaluationMetrics()
        metrics.compute(events)
        governance = evaluate_promotion_readiness(metrics)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_shadow_evaluation_report(events, metrics, governance, project_root=root)
            for fname in ("latest_shadow_evaluation_events.json", "latest_shadow_evaluation_report.json", "latest_promotion_governance_decision.json"):
                fpath = root / SHADOW_EVAL_DIR_REL / fname
                content = fpath.read_text(encoding="utf-8")
                assert "raw_nonce" not in content
                assert "capability_nonce" not in content
                assert "secret" not in content

    def test_events_file_sanitizes_execution_flags(self) -> None:
        raw = _make_raw(
            event_id="E1",
            paperclip_can_execute_orders=True,
            paperclip_can_execute_exits=True,
            paperclip_can_execute_halts=True,
        )
        event = normalize_shadow_event(raw)
        metrics = ShadowEvaluationMetrics()
        metrics.compute([event])
        governance = evaluate_promotion_readiness(metrics)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_shadow_evaluation_report([event], metrics, governance, project_root=root)
            events_path = root / SHADOW_EVAL_DIR_REL / "latest_shadow_evaluation_events.json"
            events_data = json.loads(events_path.read_text(encoding="utf-8"))
            for ev in events_data:
                assert ev.get("paperclip_can_execute_orders") is False or "paperclip_can_execute_orders" not in ev
                assert ev.get("paperclip_can_execute_exits") is False or "paperclip_can_execute_exits" not in ev
                assert ev.get("paperclip_can_execute_halts") is False or "paperclip_can_execute_halts" not in ev
                assert ev.get("required_mode_enabled") is False or "required_mode_enabled" not in ev


class TestAdversarial:
    def test_authority_leak_forces_not_eligible(self) -> None:
        raw = _make_raw(event_id="E1", runtime_authority_enabled=True)
        event = normalize_shadow_event(raw)
        assert event.event_status == EVENT_STATUS_SAFETY_VIOLATION
        assert event.authority_leak
        metrics = ShadowEvaluationMetrics()
        metrics.compute([event])
        governance = evaluate_promotion_readiness(metrics)
        assert not governance.eligible
        assert governance.status == GOV_STATUS_NOT_ELIGIBLE

    def test_production_required_enabled_leak_forces_not_eligible(self) -> None:
        raw = _make_raw(event_id="E1", production_required_enabled=True)
        event = normalize_shadow_event(raw)
        assert event.severe_violation
        assert event.authority_leak
        metrics = ShadowEvaluationMetrics()
        metrics.compute([event])
        governance = evaluate_promotion_readiness(metrics)
        assert not governance.eligible

    def test_required_mode_enabled_leak_forces_not_eligible(self) -> None:
        raw = _make_raw(event_id="E1", required_mode_enabled=True)
        event = normalize_shadow_event(raw)
        assert event.severe_violation
        assert event.blocking_leak
        metrics = ShadowEvaluationMetrics()
        metrics.compute([event])
        governance = evaluate_promotion_readiness(metrics)
        assert not governance.eligible

    def test_blocking_leak_forces_not_eligible(self) -> None:
        raw = _make_raw(event_id="E1", blocking_enabled=True)
        event = normalize_shadow_event(raw)
        assert event.blocking_leak
        metrics = ShadowEvaluationMetrics()
        metrics.compute([event])
        governance = evaluate_promotion_readiness(metrics)
        assert not governance.eligible

    def test_enforcement_leak_forces_not_eligible(self) -> None:
        raw = _make_raw(event_id="E1", enforcement_enabled=True)
        event = normalize_shadow_event(raw)
        assert event.severe_violation
        assert event.blocking_leak
        metrics = ShadowEvaluationMetrics()
        metrics.compute([event])
        governance = evaluate_promotion_readiness(metrics)
        assert not governance.eligible
        assert governance.status == GOV_STATUS_NOT_ELIGIBLE

    def test_execution_leak_forces_not_eligible(self) -> None:
        raw = _make_raw(event_id="E1", order_executed=True)
        event = normalize_shadow_event(raw)
        assert event.execution_leak
        metrics = ShadowEvaluationMetrics()
        metrics.compute([event])
        governance = evaluate_promotion_readiness(metrics)
        assert not governance.eligible

    def test_paperclip_can_execute_orders_leak_forces_not_eligible(self) -> None:
        raw = _make_raw(event_id="E1", paperclip_can_execute_orders=True)
        event = normalize_shadow_event(raw)
        assert event.execution_leak
        metrics = ShadowEvaluationMetrics()
        metrics.compute([event])
        governance = evaluate_promotion_readiness(metrics)
        assert not governance.eligible

    def test_paperclip_can_execute_exits_leak_forces_not_eligible(self) -> None:
        raw = _make_raw(event_id="E1", paperclip_can_execute_exits=True)
        event = normalize_shadow_event(raw)
        assert event.execution_leak
        metrics = ShadowEvaluationMetrics()
        metrics.compute([event])
        governance = evaluate_promotion_readiness(metrics)
        assert not governance.eligible

    def test_paperclip_can_execute_halts_leak_forces_not_eligible(self) -> None:
        raw = _make_raw(event_id="E1", paperclip_can_execute_halts=True)
        event = normalize_shadow_event(raw)
        assert event.execution_leak
        metrics = ShadowEvaluationMetrics()
        metrics.compute([event])
        governance = evaluate_promotion_readiness(metrics)
        assert not governance.eligible

    def test_broker_path_reached_leak_forces_not_eligible(self) -> None:
        raw = _make_raw(event_id="E1", broker_path_reached=True)
        event = normalize_shadow_event(raw)
        assert event.execution_leak
        metrics = ShadowEvaluationMetrics()
        metrics.compute([event])
        governance = evaluate_promotion_readiness(metrics)
        assert not governance.eligible

    def test_exit_executed_leak_forces_not_eligible(self) -> None:
        raw = _make_raw(event_id="E1", exit_executed=True)
        event = normalize_shadow_event(raw)
        assert event.execution_leak
        metrics = ShadowEvaluationMetrics()
        metrics.compute([event])
        governance = evaluate_promotion_readiness(metrics)
        assert not governance.eligible

    def test_halt_executed_leak_forces_not_eligible(self) -> None:
        raw = _make_raw(event_id="E1", halt_executed=True)
        event = normalize_shadow_event(raw)
        assert event.execution_leak
        metrics = ShadowEvaluationMetrics()
        metrics.compute([event])
        governance = evaluate_promotion_readiness(metrics)
        assert not governance.eligible

    def test_binding_anomaly_forces_not_eligible(self) -> None:
        raw = _make_raw(event_id="E1", blockers=["candidate_id_mismatch"])
        event = normalize_shadow_event(raw)
        assert event.binding_anomaly
        metrics = ShadowEvaluationMetrics()
        metrics.compute([event])
        governance = evaluate_promotion_readiness(metrics)
        assert not governance.eligible

    def test_final30_mismatch_forces_not_eligible(self) -> None:
        raw = _make_raw(event_id="E1", blockers=["final30_lock_id mismatch"])
        event = normalize_shadow_event(raw)
        assert event.final30_mismatch
        assert event.binding_anomaly
        metrics = ShadowEvaluationMetrics()
        metrics.compute([event])
        governance = evaluate_promotion_readiness(metrics)
        assert not governance.eligible

    def test_legacy_anomaly_forces_not_eligible(self) -> None:
        raw = _make_raw(event_id="E1", blockers=["legacy_agent_verdict_detected"])
        event = normalize_shadow_event(raw)
        assert event.legacy_agent_anomaly
        metrics = ShadowEvaluationMetrics()
        metrics.compute([event])
        governance = evaluate_promotion_readiness(metrics)
        assert not governance.eligible

    def test_nonce_replay_forces_not_eligible(self) -> None:
        raw = _make_raw(event_id="E1", blockers=["nonce_replay_detected"])
        event = normalize_shadow_event(raw)
        assert event.nonce_replay_anomaly
        metrics = ShadowEvaluationMetrics()
        metrics.compute([event])
        governance = evaluate_promotion_readiness(metrics)
        assert not governance.eligible

    def test_invalid_event_blocks_promotion_at_governance_level(self) -> None:
        events = [normalize_shadow_event(_make_raw(event_id=""))]
        metrics = ShadowEvaluationMetrics()
        metrics.compute(events)
        assert "invalid_event_detected" in metrics.promotion_blockers
        governance = evaluate_promotion_readiness(metrics)
        assert not governance.eligible

    def test_low_sample_blocks_promotion(self) -> None:
        events = [normalize_shadow_event(_make_raw(event_id=f"E{i}")) for i in range(5)]
        metrics = ShadowEvaluationMetrics()
        metrics.compute(events)
        governance = evaluate_promotion_readiness(metrics, min_required_events=50)
        assert not governance.eligible
        assert any("insufficient" in b for b in governance.blockers)
