from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from app import storage
from app.canonical_market_data_plane import (
    CANDLE_BUILDING,
    CANDLE_COMPLETE,
    CanonicalMarketDataStore,
)
from app.candle_evidence import current_session_completed_candles
from app.market_data_router import CacheMarketDataProvider
from app.strategy_candle_data import (
    canonical_candle_read_diagnostics,
    load_strategy_candle_cache,
)
from app.trade_data_readiness import required_candle_count

IST = ZoneInfo("Asia/Kolkata")
NOW = datetime(2026, 9, 25, 9, 45, tzinfo=IST).astimezone(timezone.utc)


def _bar(symbol: str, local_start: datetime, *, state: str = CANDLE_COMPLETE, interval: str = "5minute") -> dict:
    start = local_start.astimezone(timezone.utc).isoformat()
    return {
        "symbol": symbol,
        "bucket_start": start,
        "timestamp": start,
        "interval": interval,
        "open": 100.0,
        "high": 102.0,
        "low": 99.0,
        "close": 101.0,
        "volume": 10,
        "tick_count": 3,
        "provider_provenance": ["DHAN"],
        "completion_state": state,
        "data_quality_state": state,
    }


def _five_bars(day: datetime, symbol: str = "INFY") -> list[dict]:
    return [_bar(symbol, day.replace(hour=9, minute=15 + offset)) for offset in (0, 5, 10, 15, 20)]


@pytest.fixture
def candle_store(tmp_path: Path):
    state_root = tmp_path / "isolated-state"
    with storage.state_root_context(state_root, purpose="strategy candle lineage test"):
        store = CanonicalMarketDataStore()
        store.initialize()
        yield store


def _insert(store: CanonicalMarketDataStore, bars: list[dict]) -> None:
    for bar in bars:
        store.upsert_candle("candles_5m", bar)


def _cache(bars: list[dict], *, symbol: str = "INFY", interval: str = "5minute") -> dict:
    return {symbol: {"symbol": symbol, "interval": interval, "source": "REST_CACHE", "candles": bars}}


def test_canonical_current_session_candles_reach_existing_cache_provider(candle_store, monkeypatch):
    import app.strategy_candle_data as lineage

    class FixedDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW.astimezone(tz) if tz is not None else NOW.replace(tzinfo=None)

    monkeypatch.setattr(lineage, "datetime", FixedDateTime)
    _insert(candle_store, _five_bars(datetime(2026, 9, 25, tzinfo=IST)))
    result = CacheMarketDataProvider().get_candles(["INFY-EQ"], interval="5minute")
    evidence = current_session_completed_candles(result["INFY"], now=NOW)
    assert evidence["count"] == 5
    assert result["INFY"]["source"] == "CANONICAL_MARKET_DATA_PLANE"


def test_five_current_session_bars_meet_but_four_do_not_change_minimum(candle_store):
    bars = _five_bars(datetime(2026, 9, 25, tzinfo=IST))
    _insert(candle_store, bars[:4])
    four = load_strategy_candle_cache(["INFY"], now=NOW, fallback_cache={})["INFY"]
    assert current_session_completed_candles(four, now=NOW)["count"] == 4
    _insert(candle_store, bars[4:])
    five = load_strategy_candle_cache(["INFY"], now=NOW, fallback_cache={})["INFY"]
    assert current_session_completed_candles(five, now=NOW)["count"] == 5
    assert required_candle_count(None) == 5


def test_strategy_and_final30_selection_contracts_remain_unchanged():
    from app import strategy_intelligence, universe_discovery

    assert strategy_intelligence.SCORE_THRESHOLD == 45.0
    assert strategy_intelligence._MIN_VOLATILITY_HISTORY == 5
    assert universe_discovery.FINAL_COUNT == 30
    assert required_candle_count(None) == 5


def test_yesterday_only_and_late_previous_session_never_count(candle_store):
    yesterday = _five_bars(datetime(2026, 9, 24, tzinfo=IST))
    _insert(candle_store, yesterday)
    assert load_strategy_candle_cache(["INFY"], now=NOW, fallback_cache={}) == {}
    late_yesterday = _bar("INFY", datetime(2026, 9, 24, 15, 25, tzinfo=IST))
    assert load_strategy_candle_cache(["INFY"], now=NOW, fallback_cache=_cache([late_yesterday])) == {}


def test_mixed_dates_count_only_current_session(candle_store):
    bars = _five_bars(datetime(2026, 9, 25, tzinfo=IST))
    _insert(candle_store, _five_bars(datetime(2026, 9, 24, tzinfo=IST)) + bars[:2])
    result = load_strategy_candle_cache(["INFY"], now=NOW, fallback_cache={})["INFY"]
    assert current_session_completed_candles(result, now=NOW)["count"] == 2


def test_partial_future_and_noncomplete_bars_cannot_count(candle_store):
    today = datetime(2026, 9, 25, tzinfo=IST)
    _insert(candle_store, [_bar("INFY", today.replace(hour=9, minute=40), state=CANDLE_BUILDING)])
    cache_bars = [
        _bar("INFY", today.replace(hour=9, minute=45)),
        {**_bar("INFY", today.replace(hour=9, minute=40)), "completion_state": CANDLE_BUILDING},
        {**_bar("INFY", today.replace(hour=9, minute=35)), "completion_state": CANDLE_BUILDING},
    ]
    result = load_strategy_candle_cache(["INFY"], now=NOW, fallback_cache=_cache(cache_bars))
    assert result == {}


def test_canonical_wins_per_symbol_and_is_not_mixed_with_cache(candle_store):
    canonical = _five_bars(datetime(2026, 9, 25, tzinfo=IST))[:4]
    current_cache = _five_bars(datetime(2026, 9, 25, tzinfo=IST))
    _insert(candle_store, canonical)
    result = load_strategy_candle_cache(["INFY"], now=NOW, fallback_cache=_cache(current_cache))
    assert current_session_completed_candles(result["INFY"], now=NOW)["count"] == 4
    assert result["INFY"]["source"] == "CANONICAL_MARKET_DATA_PLANE"


def test_one_canonical_bar_is_not_supplemented_by_five_cache_bars(candle_store):
    canonical = _five_bars(datetime(2026, 9, 25, tzinfo=IST))[:1]
    _insert(candle_store, canonical)
    result = load_strategy_candle_cache(
        ["INFY"],
        now=NOW,
        fallback_cache=_cache(_five_bars(datetime(2026, 9, 25, tzinfo=IST))),
    )
    assert result["INFY"]["source"] == "CANONICAL_MARKET_DATA_PLANE"
    assert current_session_completed_candles(result["INFY"], now=NOW)["count"] == 1


def test_cache_fallback_is_used_only_when_canonical_data_is_absent(candle_store):
    bars = _five_bars(datetime(2026, 9, 25, tzinfo=IST))
    result = load_strategy_candle_cache(["INFY-EQ"], now=NOW, fallback_cache=_cache(bars))
    assert current_session_completed_candles(result["INFY"], now=NOW)["count"] == 5
    assert result["INFY"]["source"] == "REST_CACHE"


def test_cache_fallback_is_allowed_when_canonical_database_does_not_exist(tmp_path):
    root = tmp_path / "no-canonical-db"
    with storage.state_root_context(root, purpose="missing canonical DB fallback test"):
        result = load_strategy_candle_cache(
            ["INFY"],
            now=NOW,
            fallback_cache=_cache(_five_bars(datetime(2026, 9, 25, tzinfo=IST))),
        )
        assert result["INFY"]["source"] == "REST_CACHE"
        assert not (root / "canonical_market_data.sqlite").exists()


def test_duplicate_cache_candles_do_not_inflate_count_and_order_is_stable():
    bars = _five_bars(datetime(2026, 9, 25, tzinfo=IST))
    shuffled = [bars[3], bars[0], bars[2], bars[1], bars[4], bars[0]]
    result = load_strategy_candle_cache(
        ["INFY"], now=NOW, fallback_cache=_cache(shuffled)
    )["INFY"]
    times = [row["event_time"] for row in result["candles"]]
    assert times == sorted(set(times))
    assert len(times) == 5


def test_wrong_interval_is_not_used_as_fallback():
    one_minute = [_bar("INFY", datetime(2026, 9, 25, 9, 39, tzinfo=IST), interval="1minute")]
    result = load_strategy_candle_cache(
        ["INFY"], interval="5minute", now=NOW, fallback_cache=_cache(one_minute, interval="1minute")
    )
    assert result == {}


def test_present_but_unreadable_canonical_store_fails_closed(monkeypatch, candle_store):
    import app.strategy_candle_data as lineage

    bars = _five_bars(datetime(2026, 9, 25, tzinfo=IST))
    monkeypatch.setattr(lineage.sqlite3, "connect", lambda *args, **kwargs: (_ for _ in ()).throw(lineage.sqlite3.OperationalError("busy")))
    assert load_strategy_candle_cache(["INFY"], now=NOW, fallback_cache=_cache(bars)) == {}


def test_existing_canonical_database_without_schema_fails_closed(tmp_path):
    root = tmp_path / "missing-schema"
    with storage.state_root_context(root, purpose="missing canonical schema test"):
        store = CanonicalMarketDataStore()
        store.path.parent.mkdir(parents=True, exist_ok=True)
        import sqlite3

        sqlite3.connect(store.path).close()
        result = load_strategy_candle_cache(
            ["INFY"],
            now=NOW,
            fallback_cache=_cache(_five_bars(datetime(2026, 9, 25, tzinfo=IST))),
        )
    assert result == {}


def test_corrupt_canonical_database_fails_closed_without_cache_fallback(tmp_path):
    root = tmp_path / "corrupt-canonical"
    with storage.state_root_context(root, purpose="corrupt canonical database test"):
        store = CanonicalMarketDataStore()
        store.path.parent.mkdir(parents=True, exist_ok=True)
        store.path.write_bytes(b"not a sqlite database")
        result = load_strategy_candle_cache(
            ["INFY"],
            now=NOW,
            fallback_cache=_cache(_five_bars(datetime(2026, 9, 25, tzinfo=IST))),
        )
    assert result == {}


def test_exclusive_sqlite_lock_is_bounded_and_fails_closed(tmp_path):
    import sqlite3

    root = tmp_path / "locked-canonical"
    with storage.state_root_context(root, purpose="locked canonical database test"):
        store = CanonicalMarketDataStore()
        store.path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(store.path, timeout=0.1)
        connection.execute(
            "CREATE TABLE candles_5m (symbol TEXT, bucket_start TEXT, open REAL, high REAL, "
            "low REAL, close REAL, volume INTEGER, tick_count INTEGER, provider_provenance TEXT, "
            "completion_state TEXT, data_quality_state TEXT)"
        )
        connection.commit()
        connection.execute("BEGIN EXCLUSIVE")
        try:
            result = load_strategy_candle_cache(
                ["INFY"],
                now=NOW,
                fallback_cache=_cache(_five_bars(datetime(2026, 9, 25, tzinfo=IST))),
            )
        finally:
            connection.rollback()
            connection.close()
    assert result == {}


def test_query_is_session_and_symbol_bounded_with_candidate_timing(candle_store):
    _insert(candle_store, _five_bars(datetime(2026, 9, 25, tzinfo=IST)))
    _insert(candle_store, _five_bars(datetime(2026, 9, 24, tzinfo=IST), symbol="TCS"))
    with storage.state_root_context(candle_store.path.parent, purpose="strategy candle diagnostics test"):
        diagnostics = canonical_candle_read_diagnostics(["INFY", "TCS"], now=NOW)
    assert diagnostics["status"] == "CANONICAL"
    assert diagnostics["rows_read"] == 5
    assert diagnostics["query_latency_ms"] >= 0


def test_canonical_pre_open_candles_do_not_satisfy_five_candle_contract(candle_store):
    pre_open = [
        _bar("INFY", datetime(2026, 9, 25, 8, 50, tzinfo=IST) + timedelta(minutes=offset))
        for offset in (0, 5, 10, 15, 20)
    ]
    _insert(candle_store, pre_open)

    result = load_strategy_candle_cache(["INFY"], now=NOW, fallback_cache={})
    assert result == {}


def test_cache_pre_open_candles_do_not_satisfy_five_candle_contract():
    pre_open = [
        _bar("INFY", datetime(2026, 9, 25, 8, 50, tzinfo=IST) + timedelta(minutes=offset))
        for offset in (0, 5, 10, 15, 20)
    ]
    result = load_strategy_candle_cache(
        ["INFY"], now=NOW, fallback_cache=_cache(pre_open)
    )
    assert result == {}


@pytest.mark.parametrize("canonical", [True, False], ids=["canonical", "cache"])
def test_exact_regular_session_open_bar_is_accepted(candle_store, canonical):
    first_bar = _bar("INFY", datetime(2026, 9, 25, 9, 15, tzinfo=IST))
    if canonical:
        _insert(candle_store, [first_bar])
        result = load_strategy_candle_cache(["INFY"], now=NOW, fallback_cache={})
    else:
        result = load_strategy_candle_cache(
            ["INFY"], now=NOW, fallback_cache=_cache([first_bar])
        )
    assert result["INFY"]["candles"][0]["event_time"] == first_bar["timestamp"]


@pytest.mark.parametrize("canonical", [True, False], ids=["canonical", "cache"])
def test_pre_open_plus_valid_bars_only_exposes_valid_session_bars(candle_store, canonical):
    pre_open = _bar("INFY", datetime(2026, 9, 25, 9, 10, tzinfo=IST))
    valid = _five_bars(datetime(2026, 9, 25, tzinfo=IST))[:4]
    bars = [pre_open, *valid]
    if canonical:
        _insert(candle_store, bars)
        result = load_strategy_candle_cache(["INFY"], now=NOW, fallback_cache={})
    else:
        result = load_strategy_candle_cache(
            ["INFY"], now=NOW, fallback_cache=_cache(bars)
        )
    assert current_session_completed_candles(result["INFY"], now=NOW)["count"] == 4


def test_pre_open_boundary_is_timezone_safe_for_naive_cache_timestamps():
    naive = _bar("INFY", datetime(2026, 9, 25, 9, 15))
    naive["timestamp"] = "2026-09-25T09:15:00"
    naive["event_time"] = "2026-09-25T09:15:00"
    result = load_strategy_candle_cache(
        ["INFY"], now=NOW, fallback_cache=_cache([naive])
    )
    assert result["INFY"]["candles"][0]["event_time"].endswith("+00:00")


@pytest.mark.parametrize("canonical", [True, False], ids=["canonical", "cache"])
def test_regular_session_close_boundary_accepts_last_full_bar_not_post_close(candle_store, canonical):
    close_now = datetime(2026, 9, 25, 16, 0, tzinfo=IST)
    last_regular = _bar("INFY", datetime(2026, 9, 25, 15, 25, tzinfo=IST))
    post_close = _bar("INFY", datetime(2026, 9, 25, 15, 30, tzinfo=IST))
    if canonical:
        _insert(candle_store, [last_regular, post_close])
        result = load_strategy_candle_cache(["INFY"], now=close_now, fallback_cache={})
    else:
        result = load_strategy_candle_cache(
            ["INFY"], now=close_now, fallback_cache=_cache([last_regular, post_close])
        )
    assert len(result["INFY"]["candles"]) == 1
    assert result["INFY"]["candles"][0]["event_time"] == last_regular["timestamp"]
