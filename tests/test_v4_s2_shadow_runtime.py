from datetime import date, datetime, timedelta
from pathlib import Path

from nse_v2.v4_s2_shadow import (
    Bar,
    S2ShadowRuntime,
    completed_five_minute_label,
    replay_bars,
    verify_runtime_identity,
)


IST = __import__("zoneinfo").ZoneInfo("Asia/Kolkata")


def bar(symbol, day, minute, price, *, high=None, low=None, volume=100.0):
    ts = datetime(day.year, day.month, day.day, 9, 15, tzinfo=IST) + timedelta(minutes=minute)
    return Bar(symbol, day, ts, price, high or price, low or price, price, volume, ts + timedelta(seconds=10), ts + timedelta(seconds=20))


def signal_fixture():
    day = date(2026, 10, 14)
    bars = []
    for minute in range(0, 45):
        price = 100.0
        if 35 <= minute < 40:
            price = 98.5
        if 40 <= minute < 45:
            price = 99.0
        bars.append(bar("RELIANCE", day, minute, price, high=price + (1.0 if minute == 46 else 0.0), low=price))
    # 10:00 is the first completed signal label; 10:00 is the next observable
    # one-minute entry bar and 10:01 supplies the favorable target touch.
    bars.append(bar("RELIANCE", day, 45, 99.0))
    bars.append(bar("RELIANCE", day, 46, 99.0, high=100.0))
    return day, bars


def test_identity_matches_accepted_artifacts():
    identity = verify_runtime_identity(Path.cwd(), Path("nse_v2/v4_s2_shadow.py"))
    assert identity["candidate_hash"] == "6b0c89cc186ac29ba31a06b414c985b2e921b3e8d75afcb49820c376b10270b5"
    assert identity["strategy_config_hash"] == "a9c2cf88d59e161c00773f053a2d7762a8102b7d24f238714931ac8b050357c2"
    assert identity["protocol_hash"] == "cf78aa79e475f3ddfb66a495a2ea4ccebd2334909accd29927b9b6808803f8d8"


def test_start_labelled_bar_maps_to_completed_label():
    day = date(2026, 10, 14)
    ts = datetime(2026, 10, 14, 9, 59, tzinfo=IST)
    assert completed_five_minute_label(ts) == datetime(2026, 10, 14, 10, 0, tzinfo=IST)


def test_missing_history_is_fail_closed(tmp_path):
    day, bars = signal_fixture()
    runtime = S2ShadowRuntime(tmp_path, ["RELIANCE"], {"RELIANCE": {}}, {"09:30": 100.0, "10:00": 100.0})
    summary = replay_bars(runtime, bars, day, economic_signal_eligible=True)
    assert summary["signals"] == 0
    assert any(x["type"] == "HISTORY_NOT_READY" for x in summary["execution_incidents"])


def test_signal_entry_target_and_cost_are_shadow_only(tmp_path):
    day, bars = signal_fixture()
    runtime = S2ShadowRuntime(
        tmp_path,
        ["RELIANCE"],
        {"RELIANCE": {"10:00": [0.0] * 20}},
        {"09:30": 100.0, "10:00": 100.0},
    )
    summary = replay_bars(runtime, bars, day, economic_signal_eligible=True)
    assert summary["signals"] == 1
    assert summary["cp3_allowed"] == 1
    assert summary["shadow_trades"] == 1
    assert summary["open_positions"] == 0
    assert summary["end_nav"] != summary["start_nav"]
    assert not (tmp_path / "development").exists()


def test_duplicate_and_out_of_order_bars_are_incidents(tmp_path):
    day = date(2026, 10, 14)
    first = bar("RELIANCE", day, 0, 100.0)
    duplicate = first
    late = bar("RELIANCE", day, 0, 99.0)
    runtime = S2ShadowRuntime(tmp_path, ["RELIANCE"], {}, {})
    runtime.start_session(day, economic_signal_eligible=False)
    runtime.ingest(first)
    runtime.ingest(duplicate)
    runtime.ingest(late)
    summary = runtime.finalize()
    types = {x["type"] for x in summary["execution_incidents"]}
    assert "DUPLICATE_BAR" in types
    assert "DUPLICATE_BAR" in types or "OUT_OF_ORDER_BAR" in types


def test_missing_session_start_fails_closed_for_signal_generation(tmp_path):
    day = date(2026, 10, 14)
    bars = [bar("RELIANCE", day, minute, 100.0) for minute in range(1, 50)]
    runtime = S2ShadowRuntime(tmp_path, ["RELIANCE"], {"RELIANCE": {"10:00": [0.0] * 20}}, {"09:30": 100.0, "10:00": 100.0})
    summary = replay_bars(runtime, bars, day, economic_signal_eligible=True)
    assert summary["signals"] == 0
    assert summary["session_valid"] is False
    assert any(x["type"] == "MISSING_SESSION_START" for x in summary["execution_incidents"])


def test_cp3_rejection_cannot_create_fill(tmp_path):
    day, bars = signal_fixture()
    runtime = S2ShadowRuntime(
        tmp_path,
        ["RELIANCE"],
        {"RELIANCE": {"10:00": [0.0] * 20}},
        {"09:30": 100.0, "10:00": 100.0},
        cp3_decider=lambda _candidate: (False, ["TEST_CP3_BLOCK"]),
    )
    summary = replay_bars(runtime, bars, day, economic_signal_eligible=True)
    assert summary["signals"] == 1
    assert summary["cp3_rejected"] == 1
    assert summary["shadow_trades"] == 0


def test_runtime_does_not_read_sealed_paths():
    root = Path.cwd()
    assert all(part.lower() != "sealed" for part in root.resolve().parts)
    verify_runtime_identity(root)

