from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from app import storage
from app.healer_history import action_escalated, record_attempt


def test_history_persists_threshold_and_concurrent_appends(monkeypatch, tmp_path):
    monkeypatch.setattr(storage, "DATA", tmp_path)
    now = datetime(2026, 6, 18, tzinfo=timezone.utc)
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(lambda _: record_attempt("PROBE", "FAILED", False, "rate", now=now), range(8)))
    assert len(storage.read_json("auto_healer_attempt_history.json", [])) == 8
    assert action_escalated("PROBE", 3, on_date=now.date())["escalated"]
    assert not action_escalated("PROBE", 3, on_date=datetime(2026, 6, 19, tzinfo=timezone.utc).date())["escalated"]
