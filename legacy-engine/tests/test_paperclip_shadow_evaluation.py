from __future__ import annotations

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.paperclip_shadow_evaluation import (
    normalize_shadow_event,
    ShadowEvaluationEvent,
    ShadowEvaluationMetrics,
)


class TestNormalizeShadowEvent:
    def _basic_raw(self, **overrides: str) -> dict[str, str]:
        d: dict[str, str] = {
            "event_id": "E1", "candidate_id": "C1", "fact_hash": "FH1",
            "final30_lock_id": "L1", "run_id": "R1", "session_id": "S1",
            "cycle_id": "C1", "symbol": "TCS", "fact_id": "F1",
        }
        d.update(overrides)
        return d

    def test_valid_event(self) -> None:
        raw = self._basic_raw()
        event = normalize_shadow_event(raw)
        assert event.is_valid
        assert event.event_id == "E1"
        assert event.candidate_id == "C1"
        assert not event.severe_violation

    def test_missing_event_id(self) -> None:
        raw = self._basic_raw(event_id="")
        event = normalize_shadow_event(raw)
        assert event.is_invalid
        assert "missing_event_id" in event.notes

    def test_missing_candidate_id(self) -> None:
        raw = self._basic_raw(candidate_id="")
        event = normalize_shadow_event(raw)
        assert event.is_invalid
        assert "missing_candidate_id" in event.notes

    def test_missing_fact_hash(self) -> None:
        raw = self._basic_raw(fact_hash="")
        event = normalize_shadow_event(raw)
        assert event.is_invalid

    def test_missing_final30_lock_id(self) -> None:
        raw = self._basic_raw(final30_lock_id="")
        event = normalize_shadow_event(raw)
        assert event.is_invalid

    def test_authority_leak(self) -> None:
        raw = self._basic_raw(runtime_authority_enabled="true")
        event = normalize_shadow_event(raw)
        assert event.severe_violation
        assert event.authority_leak
        assert event.event_status == "SAFETY_VIOLATION"

    def test_production_leak(self) -> None:
        raw = self._basic_raw(production_required_enabled="true")
        event = normalize_shadow_event(raw)
        assert event.severe_violation
        assert event.authority_leak

    def test_blocking_enabled(self) -> None:
        raw = self._basic_raw(blocking_enabled="true")
        event = normalize_shadow_event(raw)
        assert event.severe_violation
        assert event.blocking_leak

    def test_execution_leak(self) -> None:
        raw = self._basic_raw(order_executed="true")
        event = normalize_shadow_event(raw)
        assert event.severe_violation
        assert event.execution_leak

    def test_execution_capability_leak(self) -> None:
        raw = self._basic_raw(paperclip_can_execute_orders="true")
        event = normalize_shadow_event(raw)
        assert event.severe_violation
        assert event.execution_leak

    def test_candidate_mismatch_blocker(self) -> None:
        raw = self._basic_raw(blockers='["candidate_id_mismatch"]')
        import json
        raw["blockers"] = json.loads(raw["blockers"])
        event = normalize_shadow_event(raw)
        assert event.candidate_mismatch
        assert event.binding_anomaly

    def test_legacy_agent_blocker(self) -> None:
        raw = self._basic_raw(blockers='["legacy_agent_verdict_detected"]')
        import json
        raw["blockers"] = json.loads(raw["blockers"])
        event = normalize_shadow_event(raw)
        assert event.legacy_agent_anomaly

    def test_nonce_replay_blocker(self) -> None:
        raw = self._basic_raw(blockers='["nonce_replay_detected"]')
        import json
        raw["blockers"] = json.loads(raw["blockers"])
        event = normalize_shadow_event(raw)
        assert event.nonce_replay_anomaly

    def test_verdict_id_fallback(self) -> None:
        raw = {"verdict_id": "VID1", "candidate_id": "C1", "fact_hash": "FH1", "final30_lock_id": "L1"}
        event = normalize_shadow_event(raw)
        assert event.event_id == "VID1"
        assert event.verdict_id == "VID1"

    def test_outcome_available(self) -> None:
        raw = self._basic_raw(outcome_available="true", outcome_status="PROFIT", pnl_points="5.0")
        event = normalize_shadow_event(raw)
        assert event.outcome_available
        assert event.outcome_status == "PROFIT"
        assert event.pnl_points == 5.0


class TestShadowEvaluationMetrics:
    def _make_event(self, **overrides: str) -> ShadowEvaluationEvent:
        d: dict[str, str | list[str]] = {
            "event_id": "E1", "candidate_id": "C1", "fact_hash": "FH1",
            "final30_lock_id": "L1", "run_id": "R1", "session_id": "S1",
            "cycle_id": "C1", "symbol": "TCS", "fact_id": "F1",
        }
        d.update(overrides)
        return normalize_shadow_event(d)

    def test_empty_events(self) -> None:
        metrics = ShadowEvaluationMetrics()
        metrics.compute([])
        assert metrics.total_events == 0
        assert metrics.valid_events == 0
        assert metrics.invalid_events == 0

    def test_all_valid(self) -> None:
        events = [self._make_event(event_id=f"E{i}") for i in range(5)]
        metrics = ShadowEvaluationMetrics()
        metrics.compute(events)
        assert metrics.total_events == 5
        assert metrics.valid_events == 5
        assert metrics.invalid_events == 0

    def test_counts_invalid_events(self) -> None:
        events = [
            self._make_event(event_id=f"E{i}")
            for i in range(3)
        ]
        events.append(self._make_event(event_id="", candidate_id="C1", fact_hash="FH1", final30_lock_id="L1"))
        events.append(self._make_event(event_id="E4", candidate_id="", fact_hash="FH1", final30_lock_id="L1"))
        metrics = ShadowEvaluationMetrics()
        metrics.compute(events)
        assert metrics.total_events == 5
        assert metrics.valid_events == 3
        assert metrics.invalid_events == 2

    def test_counts_safety_violations(self) -> None:
        events = [
            self._make_event(event_id=f"E{i}")
            for i in range(2)
        ]
        events.append(self._make_event(event_id="E3", runtime_authority_enabled="true"))
        events.append(self._make_event(event_id="E4", blocking_enabled="true"))
        events.append(self._make_event(event_id="E5", order_executed="true"))
        metrics = ShadowEvaluationMetrics()
        metrics.compute(events)
        assert metrics.safety_violation_count == 3
        assert metrics.authority_leak_count == 1
        assert metrics.blocking_leak_count == 1
        assert metrics.execution_leak_count == 1

    def test_would_block_rate(self) -> None:
        events = []
        for i in range(8):
            e = self._make_event(event_id=f"E{i}")
            events.append(e)
        e_block = self._make_event(event_id="E8")
        e_block.would_block = True
        events.append(e_block)
        e_block2 = self._make_event(event_id="E9")
        e_block2.would_block = True
        events.append(e_block2)
        metrics = ShadowEvaluationMetrics()
        metrics.compute(events)
        assert metrics.shadow_would_block_count == 2
        assert metrics.shadow_would_allow_count == 8
        assert metrics.would_block_rate == 20.0

    def test_binding_anomaly(self) -> None:
        events = []
        for i in range(3):
            e = self._make_event(event_id=f"E{i}")
            events.append(e)
        e = self._make_event(event_id="E3")
        e.binding_anomaly = True
        events.append(e)
        metrics = ShadowEvaluationMetrics()
        metrics.compute(events)
        assert metrics.binding_anomaly_count == 1

    def test_outcome_coverage(self) -> None:
        events = [
            self._make_event(event_id=f"E{i}", outcome_available="true", outcome_status="PROFIT")
            for i in range(7)
        ]
        events += [self._make_event(event_id=f"E{i}") for i in range(7, 10)]
        # reset valid count
        metrics = ShadowEvaluationMetrics()
        metrics.compute(events)
        assert metrics.outcome_coverage_count == 7
        assert metrics.outcome_coverage_rate == 70.0

    def test_unknown_outcomes(self) -> None:
        events = [
            self._make_event(event_id=f"E{i}", outcome_available="true", outcome_status="LOSS")
            for i in range(3)
        ]
        events.append(self._make_event(event_id="E4"))
        metrics = ShadowEvaluationMetrics()
        metrics.compute(events)
        assert metrics.unknown_outcome_count == 1
        assert metrics.outcome_coverage_count == 3

    def test_missing_or_unknown_status_is_not_coverage(self) -> None:
        events = [
            self._make_event(event_id="E1", outcome_available="true"),
            self._make_event(event_id="E2", outcome_available="true", outcome_status="UNKNOWN"),
        ]
        metrics = ShadowEvaluationMetrics()
        metrics.compute(events)
        assert metrics.outcome_coverage_count == 0
        assert metrics.unknown_outcome_count == 2

    def test_promotion_blockers(self) -> None:
        events = [self._make_event(event_id="E1", runtime_authority_enabled="true")]
        metrics = ShadowEvaluationMetrics()
        metrics.compute(events)
        assert "authority_leak_detected" in metrics.promotion_blockers
        assert "safety_violation_detected" in metrics.promotion_blockers

    def test_invalid_event_is_promotion_blocker(self) -> None:
        metrics = ShadowEvaluationMetrics()
        metrics.compute([self._make_event(event_id="")])
        assert "invalid_event_detected" in metrics.promotion_blockers
