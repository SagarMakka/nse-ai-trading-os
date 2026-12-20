from __future__ import annotations

import json
import os
from pathlib import Path
import sys
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.paperclip_shadow_evaluation import normalize_shadow_event, ShadowEvaluationMetrics
from app.paperclip_promotion_governance import evaluate_promotion_readiness
from app.paperclip_shadow_evaluation_store import (
    write_shadow_evaluation_report,
    read_latest_shadow_evaluation_report,
    read_latest_promotion_governance_decision,
    _eval_dir,
    _sanitize_artifact,
    SHADOW_EVAL_DIR_REL,
)


class TestStoreSanitization:
    def test_sanitize_nonce(self) -> None:
        result = _sanitize_artifact({"capability_nonce": "secret123", "data": "ok"})
        assert "capability_nonce" not in result

    def test_sanitize_sensitive_keys(self) -> None:
        result = _sanitize_artifact({
            "access_token": "tok123", "api_key": "key456", "secret": "s3kr3t",
            "authorization": "Bearer tok789", "bearer": "opaque-value",
            ".env": "do-not-persist", ".env.production": "do-not-persist-either",
            "data": "visible",
        })
        assert "data" in result
        assert result["data"] == "visible"
        assert "access_token" not in result
        assert "authorization" not in result
        assert "bearer" not in result
        assert ".env" not in result
        assert ".env.production" not in result

    def test_sanitize_safety_flags(self) -> None:
        result = _sanitize_artifact({
            "data": "ok",
            "runtime_authority_enabled": True,
            "production_required_enabled": True,
            "required_mode_enabled": True,
            "blocking_enabled": True,
            "enforcement_enabled": True,
            "paperclip_can_execute_orders": True,
            "paperclip_can_execute_exits": True,
            "paperclip_can_execute_halts": True,
        })
        assert result["runtime_authority_enabled"] is False
        assert result["production_required_enabled"] is False
        assert result["required_mode_enabled"] is False
        assert result["blocking_enabled"] is False
        assert result["enforcement_enabled"] is False
        assert result["paperclip_can_execute_orders"] is False
        assert result["paperclip_can_execute_exits"] is False
        assert result["paperclip_can_execute_halts"] is False

    def test_sanitize_list(self) -> None:
        result = _sanitize_artifact([{"token": "t1"}, {"data": "ok"}])
        assert len(result) == 2
        assert "token" not in result[0]
        assert result[1]["data"] == "ok"

    def test_sanitize_string(self) -> None:
        result = _sanitize_artifact("access_token_value")
        assert result == "[REDACTED]"

    def test_sanitize_passthrough(self) -> None:
        result = _sanitize_artifact("hello")
        assert result == "hello"


class TestStoreIO:
    _tmp_root: Path

    def setup_method(self) -> None:
        import tempfile
        self._tmp_root = Path(tempfile.mkdtemp(prefix="cp8_store_test_"))
        self._eval_path = self._tmp_root / SHADOW_EVAL_DIR_REL
        self._eval_path.mkdir(parents=True, exist_ok=True)

    def teardown_method(self) -> None:
        import shutil
        shutil.rmtree(self._tmp_root, ignore_errors=True)

    def _make_test_event(self, eid: str = "E1") -> dict[str, Any]:
        return normalize_shadow_event({
            "event_id": eid, "candidate_id": "C1", "fact_hash": "FH1",
            "final30_lock_id": "L1", "run_id": "R1", "session_id": "S1",
            "cycle_id": "C1", "symbol": "TCS", "fact_id": "F1",
        })

    def test_write_and_read_report(self) -> None:
        events = [self._make_test_event("E1"), self._make_test_event("E2")]
        metrics = ShadowEvaluationMetrics()
        metrics.compute(events)
        gov = evaluate_promotion_readiness(metrics, min_required_events=50)

        paths = write_shadow_evaluation_report(events, metrics, gov, project_root=self._tmp_root)
        assert paths["events"].exists()
        assert paths["report"].exists()
        assert paths["governance"].exists()

        report = read_latest_shadow_evaluation_report(project_root=self._tmp_root)
        assert report is not None
        assert report["summary"]["event_count"] == 2
        assert report["summary"]["valid_event_count"] == 2

        gov_read = read_latest_promotion_governance_decision(project_root=self._tmp_root)
        assert gov_read is not None
        assert not gov_read["eligible"]

    def test_read_non_existent(self) -> None:
        assert read_latest_shadow_evaluation_report(project_root=self._tmp_root) is None
        assert read_latest_promotion_governance_decision(project_root=self._tmp_root) is None

    def test_safety_flags_forced_false_in_report(self) -> None:
        events = [self._make_test_event("E1")]
        metrics = ShadowEvaluationMetrics()
        metrics.compute(events)
        gov = evaluate_promotion_readiness(metrics, min_required_events=50)

        write_shadow_evaluation_report(events, metrics, gov, project_root=self._tmp_root)

        report_path = self._eval_path / "latest_shadow_evaluation_report.json"
        report = json.loads(report_path.read_text(encoding="utf-8"))
        for flag in (
            "runtime_authority_enabled", "production_required_enabled",
            "required_mode_enabled", "blocking_enabled", "enforcement_enabled",
            "paperclip_can_execute_orders", "paperclip_can_execute_exits",
            "paperclip_can_execute_halts",
        ):
            assert report.get(flag) is False or flag not in report, f"{flag} must be False or absent"

    def test_events_file_atomic_write(self) -> None:
        events = [self._make_test_event("E1")]
        metrics = ShadowEvaluationMetrics()
        metrics.compute(events)
        gov = evaluate_promotion_readiness(metrics, min_required_events=50)
        write_shadow_evaluation_report(events, metrics, gov, project_root=self._tmp_root)

        events_path = self._eval_path / "latest_shadow_evaluation_events.json"
        assert events_path.exists()
        data = json.loads(events_path.read_text(encoding="utf-8"))
        assert len(data) == 1
        assert data[0]["event_id"] == "E1"
