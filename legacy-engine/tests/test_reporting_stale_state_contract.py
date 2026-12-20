from __future__ import annotations

import json
from datetime import datetime, timezone

import pytest


def test_status_summary_runtime_section_labels_stale_snapshot(monkeypatch, tmp_path) -> None:
    import scripts.status_summary as status_summary

    monkeypatch.setattr(status_summary, "DATA", tmp_path)
    (tmp_path / "paper_session_state.json").write_text(json.dumps({
        "date": "2026-07-08",
        "status": "PAPER_SESSION_STOPPED_OPERATOR",
        "updated_at": "2026-07-08T10:00:00+00:00",
    }))

    section = status_summary._collect_runtime_snapshot()

    assert section["source_mode"] == "SNAPSHOT_ONLY"
    assert section["freshness_class"] == "PREVIOUS_SESSION"
    assert section["can_greenlight_today"] is False
    assert section["stale_state_policy"] == "SNAPSHOT_ONLY_REPORTING_NO_LIVE_READINESS"


@pytest.mark.allow_subprocess("multiprocessing")
def test_status_summary_snapshot_only_report_cannot_mark_live_ready(monkeypatch, tmp_path) -> None:
    import scripts.status_summary as status_summary

    monkeypatch.setattr(status_summary, "DATA", tmp_path)
    now = datetime.now(timezone.utc).isoformat()
    (tmp_path / "paper_session_state.json").write_text(json.dumps({"date": "2026-07-09", "updated_at": now}))
    (tmp_path / "dhan_market_snapshot.json").write_text(json.dumps({"date": "2026-07-09", "provider_status": "OK", "updated_at": now}))
    (tmp_path / "final_30_today.json").write_text(json.dumps({"date": "2026-07-09", "final_30_lock_status": "LOCKED", "updated_at": now}))
    (tmp_path / "orders.json").write_text("[]")
    (tmp_path / "positions.json").write_text("[]")

    summary = status_summary.build_summary()

    assert summary["status_summary_bounded"] is True
    assert summary["status_summary_collection_mode"] == "BOUNDED_LOCAL_SNAPSHOT_NO_API_NO_PROVIDER_CALLS"
    assert summary["can_greenlight_today"] is False
    assert summary["live_broker_calls_performed"] is False
    assert summary["broker_order_paths_called"] is False
