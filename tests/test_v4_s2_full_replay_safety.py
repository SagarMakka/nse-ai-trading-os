from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from nse_v2.v4_s2_shadow import Bar, S2ShadowRuntime

IST = ZoneInfo("Asia/Kolkata")


def _bar(day: date, minute: int, price: float, *, high: float | None = None, low: float | None = None) -> Bar:
    ts = datetime(day.year, day.month, day.day, 9, 15, tzinfo=IST) + timedelta(minutes=minute)
    return Bar("RELIANCE", day, ts, price, high if high is not None else price, low if low is not None else price, price, 100.0, ts + timedelta(seconds=10), ts + timedelta(seconds=20))


def _bars() -> tuple[date, list[Bar]]:
    day = date(2026, 10, 14)
    rows = []
    for minute in range(47):
        price = 100.0 if minute < 35 else 98.5 if minute < 40 else 99.0
        rows.append(_bar(day, minute, price))
    rows[46] = _bar(day, 46, 99.0, high=100.0)
    return day, rows


def _runtime(tmp_path):
    return S2ShadowRuntime(tmp_path, ["RELIANCE"], {"RELIANCE": {"10:00": [0.0] * 20}}, {"09:30": 100.0, "10:00": 100.0})


def test_snapshot_restart_preserves_full_trade_ledger(tmp_path):
    day, rows = _bars()
    clean = _runtime(tmp_path / "clean")
    clean.start_session(day, economic_signal_eligible=True)
    for row in rows:
        clean.ingest(row)
    clean_summary = clean.finalize()

    interrupted = _runtime(tmp_path / "interrupted")
    interrupted.start_session(day, economic_signal_eligible=True)
    for row in rows[:45]:
        interrupted.ingest(row)
    restored = _runtime(tmp_path / "restored")
    restored.restore(interrupted.snapshot())
    for row in rows[45:]:
        restored.ingest(row)
    restored_summary = restored.finalize()

    assert restored_summary["end_nav"] == clean_summary["end_nav"]
    assert restored_summary["shadow_trades"] == clean_summary["shadow_trades"]
    assert [x.__dict__ for x in restored.fills] == [x.__dict__ for x in clean.fills]


def test_duplicate_and_late_events_fail_closed_without_duplicate_fill(tmp_path):
    day, rows = _bars()
    runtime = _runtime(tmp_path)
    runtime.start_session(day, economic_signal_eligible=True)
    for index, row in enumerate(rows):
        runtime.ingest(row)
        if index == 20:
            runtime.ingest(row)
            runtime.ingest(_bar(day, -1, 99.1))
    summary = runtime.finalize()
    types = {item["type"] for item in summary["execution_incidents"]}
    assert "DUPLICATE_BAR" in types
    assert "OUT_OF_ORDER_BAR" in types
    assert len(runtime.fills) <= 1
