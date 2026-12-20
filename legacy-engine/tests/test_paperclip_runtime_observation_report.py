from __future__ import annotations

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.paperclip_runtime_observation_report import (
    build_runtime_observation_report,
    RuntimeObservationReport,
)
from app.paperclip_runtime_observation import (
    RuntimeObservationDecision,
    RuntimeObservationInput,
    ObservationMode,
)


class TestReportBuilder:
    def test_report_with_empty_events(self) -> None:
        dec = RuntimeObservationDecision(
            observation_id="OBS-1",
            mode="SHADOW_OBSERVE",
            enabled=True,
            status="OBSERVED",
        )
        report = build_runtime_observation_report(dec)
        assert report.observation_decision is dec
        assert report.evaluation_events == []
        assert report.governance_decision is not None
        assert report.generated_at

    def test_report_with_events(self) -> None:
        from app.paperclip_shadow_evaluation import normalize_shadow_event

        dec = RuntimeObservationDecision(
            observation_id="OBS-1",
            mode="SHADOW_OBSERVE",
            enabled=True,
            status="OBSERVED",
            candidate_id="C1",
        )
        event = normalize_shadow_event({
            "event_id": "E1", "candidate_id": "C1", "fact_hash": "FH1",
            "final30_lock_id": "L1", "symbol": "TCS", "fact_id": "F1",
        })
        report = build_runtime_observation_report(dec, [event])
        assert report.evaluation_events == [event]
        assert report.evaluation_metrics is not None
        assert report.governance_decision is not None

    def test_report_to_dict(self) -> None:
        dec = RuntimeObservationDecision(
            observation_id="OBS-1",
            mode="SHADOW_OBSERVE",
            enabled=True,
            status="OBSERVED",
        )
        report = build_runtime_observation_report(dec)
        data = report.to_dict()
        assert data["evaluation_event_count"] == 0
        assert "observation_decision" in data
        assert "governance_decision" in data
        assert "generated_at" in data

    def test_report_to_dict_with_events(self) -> None:
        from app.paperclip_shadow_evaluation import normalize_shadow_event

        dec = RuntimeObservationDecision(
            observation_id="OBS-1",
            mode="SHADOW_OBSERVE",
            enabled=True,
            status="OBSERVED",
            candidate_id="C1",
            symbol="TCS",
        )
        event = normalize_shadow_event({
            "event_id": "E1", "candidate_id": "C1", "fact_hash": "FH1",
            "final30_lock_id": "L1", "symbol": "TCS", "fact_id": "F1",
        })
        report = build_runtime_observation_report(dec, [event])
        data = report.to_dict()
        assert data["evaluation_event_count"] == 1
        assert data["evaluation_metrics"]["total_events"] == 1
        assert data["evaluation_metrics"]["valid_events"] == 1
        assert data["observation_decision"]["candidate_id"] == "C1"
        assert data["observation_decision"]["runtime_authority_enabled"] is False

    def test_report_with_decision_dict(self) -> None:
        dec_dict = {
            "observation_id": "OBS-1",
            "mode": "SHADOW_OBSERVE",
            "enabled": True,
            "status": "OBSERVED",
            "candidate_id": "C1",
        }
        report = build_runtime_observation_report(dec_dict)
        data = report.to_dict()
        assert data["observation_decision"]["observation_id"] == "OBS-1"


class TestRuntimeObservationReport:
    def test_defaults(self) -> None:
        report = RuntimeObservationReport()
        assert report.observation_decision is None
        assert report.evaluation_events == []
        assert report.evaluation_metrics is None
        assert report.governance_decision is None
        assert report.generated_at == ""

    def test_to_dict_empty(self) -> None:
        report = RuntimeObservationReport()
        data = report.to_dict()
        assert "observation_decision" in data
        assert "evaluation_event_count" in data
        assert "governance_decision" in data
