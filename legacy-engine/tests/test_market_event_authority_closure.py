from __future__ import annotations

import json
import struct
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from app import storage
from app.dhan_live_tick_adapter import DhanLiveTickAdapter
from app.ltp_derived_candles import ltp_samples_from_cache_snapshot
from app.market_data_router import (
    PRIMARY,
    MarketDataProvider,
    MarketDataRouter,
    MarketDataSource,
)
from app.open_position_fresh_data import ActivePositionRestFallbackCache
from app.position_manager import force_close_open_paper_positions, update_positions
from app.symbol_ltp_freshness import evaluate_symbol_ltp_freshness


def _isolated_state(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()


def _paper_position(now: datetime) -> dict:
    return {
        "mode": "PAPER",
        "source": "PAPER",
        "status": "OPEN",
        "symbol": "INFY",
        "order_id": "ORD-INFY",
        "position_id": "POS-INFY",
        "direction": "BUY",
        "entry_price": 100.0,
        "stop_loss": 99.0,
        "target": 103.0,
        "quantity": 1,
        "opened_at": now.isoformat(),
        "real_broker_order_path_called": False,
        "credentials_printed": False,
    }


def _paper_order() -> dict:
    return {
        "mode": "PAPER",
        "status": "FILLED",
        "symbol": "INFY",
        "order_id": "ORD-INFY",
        "real_broker_order_path_called": False,
        "credentials_printed": False,
    }


def test_fetch_only_cache_timestamp_is_not_symbol_event_evidence() -> None:
    now = datetime.now(timezone.utc)
    cache = {
        "timestamp": now.isoformat(),
        "source": "DHAN_LTP",
        "prices": {"INFY": 100.0},
        "price_timestamps": {"INFY": now.isoformat()},
    }

    result = evaluate_symbol_ltp_freshness("INFY", cache, now=now)

    assert result["fresh"] is False
    assert result["event_timestamp_ambiguous"] is True
    assert result["reason"] == "SYMBOL_LTP_EVENT_TIMESTAMP_AMBIGUOUS"


def test_quote_event_timestamp_without_explicit_source_is_not_inferred() -> None:
    now = datetime.now(timezone.utc)
    cache = {
        "prices": {
            "INFY": {
                "ltp": 100.0,
                "event_timestamp": (now - timedelta(seconds=1)).isoformat(),
                "received_timestamp": now.isoformat(),
            }
        }
    }

    result = evaluate_symbol_ltp_freshness("INFY", cache, now=now)

    assert result["fresh"] is False
    assert result["event_timestamp_source"] == "MISSING_EVENT_TIME_SOURCE"
    assert result["event_timestamp_ambiguous"] is True


def test_dhan_quote_cache_keeps_exchange_event_and_receive_times_separate(monkeypatch, tmp_path) -> None:
    _isolated_state(monkeypatch, tmp_path)
    import app.dhan_market_data as dhan

    received = datetime(2026, 7, 21, 6, 31, tzinfo=timezone.utc)
    body = {
        "status": "success",
        "data": {
            "NSE_EQ": {
                "1002": {
                    "securityId": "1002",
                    "last_price": 1500.0,
                    "last_trade_time": "21/07/2026 12:00:00",
                }
            }
        },
    }
    prices, quotes = dhan.normalize_dhan_ltp_response(body, "NSE_EQ", {"INFY": "1002"})

    dhan._save_cache(
        {
            "timestamp": received.isoformat(),
            "source": "DHAN_QUOTE",
            "prices": prices,
            "quotes": quotes,
            "last_provider_success_at": received.isoformat(),
        }
    )
    cache = storage.read_json("dhan_ltp_cache.json", {})

    assert getattr(dhan, "QUOTE_URL", "").endswith("/v2/marketfeed/quote")
    assert cache["price_timestamps"]["INFY"] == "2026-07-21T06:30:00+00:00"
    assert cache["price_received_timestamps"]["INFY"] == received.isoformat()
    assert cache["price_timestamp_sources"]["INFY"] == "DHAN_LAST_TRADE_TIME"
    assert cache["price_timestamp_ambiguous"]["INFY"] is False


class _EventWithoutReceiveProvider(MarketDataProvider):
    def __init__(self, now: datetime) -> None:
        self.now = now
        self.source = MarketDataSource(
            name="event_without_receive",
            kind=PRIMARY,
            priority=1,
            supports_ltp=True,
            supports_candles=False,
            health_status="OK",
        )

    def get_ltp(self, symbols: list[str]) -> dict:
        return {
            symbol: {
                "symbol": symbol,
                "ltp": 100.0,
                "event_timestamp": (self.now - timedelta(seconds=1)).isoformat(),
                "event_timestamp_source": "PROVIDER_EVENT_TIME",
            }
            for symbol in symbols
        }

    def get_candles(self, symbols: list[str], interval=None, lookback=None) -> dict:
        return {}


def test_router_never_synthesizes_receive_time_from_event_time() -> None:
    now = datetime.now(timezone.utc)
    report = MarketDataRouter(
        [_EventWithoutReceiveProvider(now)],
        now_fn=lambda: now,
        exit_ltp_ttl_seconds=15,
    ).build_report(["INFY"], include_candles=False)
    quote = report.symbols[0].exit_quote

    assert quote is not None
    assert quote.received_timestamp is None
    assert quote.use_allowed_for_normal_exit is False
    assert quote.rejection_reason == "LTP_RECEIVED_TIMESTAMP_MISSING"
    assert report.symbols[0].quote is not None
    assert report.symbols[0].quote.usable_for_entry is False


def test_receive_time_in_future_or_before_event_is_not_fresh() -> None:
    now = datetime.now(timezone.utc)
    base = {
        "source": "DHAN_QUOTE",
        "prices": {"INFY": 1500.0},
        "price_timestamps": {"INFY": (now - timedelta(seconds=1)).isoformat()},
        "price_timestamp_sources": {"INFY": "DHAN_LAST_TRADE_TIME"},
        "price_timestamp_ambiguous": {"INFY": False},
    }
    future_receive = {
        **base,
        "price_received_timestamps": {"INFY": (now + timedelta(minutes=1)).isoformat()},
    }
    before_event = {
        **base,
        "price_received_timestamps": {"INFY": (now - timedelta(minutes=1)).isoformat()},
    }

    future = evaluate_symbol_ltp_freshness("INFY", future_receive, now=now)
    before = evaluate_symbol_ltp_freshness("INFY", before_event, now=now)

    assert future["fresh"] is False
    assert future["reason"] == "SYMBOL_LTP_RECEIVED_TIMESTAMP_IN_FUTURE"
    assert before["fresh"] is False
    assert before["reason"] == "SYMBOL_LTP_RECEIVED_BEFORE_EVENT"


def test_dhan_ticker_packet_preserves_exchange_ltt() -> None:
    event_epoch = int(datetime(2026, 7, 21, 6, 30, tzinfo=timezone.utc).timestamp())
    packet = (
        struct.pack("<B H B I", 2, 16, 2, 1002)
        + struct.pack("<f", 1500.0)
        + struct.pack("<i", event_epoch)
    )
    adapter = DhanLiveTickAdapter(enabled=True)
    adapter.security_id_to_symbol = {"1002": "INFY"}

    tick = adapter.parse_packet(packet)
    payload = tick.as_foundation_tick() if tick is not None else {}

    assert tick is not None
    assert tick.ltt == event_epoch
    assert payload["event_timestamp"] == "2026-07-21T06:30:00+00:00"
    assert payload["received_at"]
    assert payload["event_timestamp_source"] == "DHAN_LIVE_LTT"


def test_rest_fetch_time_alone_is_never_fresh_event_evidence(monkeypatch, tmp_path) -> None:
    _isolated_state(monkeypatch, tmp_path)
    now = datetime.now(timezone.utc)
    cache = ActivePositionRestFallbackCache()
    cache.write_price("INFY", 100.0, fetched_at=now.isoformat())

    context = cache.context("INFY", now=now)

    assert context["fresh"] is False
    assert context["event_timestamp_ambiguous"] is True
    assert context["source"] == "ACTIVE_REST_FALLBACK_EVENT_TIME_MISSING"


def test_irreversible_position_update_requires_typed_exit_quote(monkeypatch, tmp_path) -> None:
    _isolated_state(monkeypatch, tmp_path)
    now = datetime.now(timezone.utc)
    storage.write_json("positions.json", [_paper_position(now - timedelta(minutes=5))])
    storage.write_json("orders.json", [_paper_order()])
    storage.write_json(
        "dhan_ltp_cache.json",
        {
            "timestamp": now.isoformat(),
            "source": "DHAN_LTP",
            "prices": {"INFY": 98.0},
            "price_timestamps": {"INFY": now.isoformat()},
        },
    )

    result = update_positions({"INFY": 98.0})

    assert result["closed_positions"] == []
    assert result["open_positions"][0]["status"] == "OPEN"
    assert result["open_positions"][0]["last_sl_check_status"] == "TYPED_EXIT_QUOTE_REQUIRED"


def test_eod_force_close_rejects_raw_price_without_typed_quote(monkeypatch, tmp_path) -> None:
    _isolated_state(monkeypatch, tmp_path)
    now = datetime(2026, 7, 21, 6, 30, tzinfo=timezone.utc)
    target_date = now.astimezone(ZoneInfo("Asia/Kolkata")).date().isoformat()
    storage.write_json("positions.json", [_paper_position(now - timedelta(minutes=5))])
    storage.write_json("orders.json", [_paper_order()])

    result = force_close_open_paper_positions(
        target_date=target_date,
        prices={"INFY": 100.0},
    )

    assert result["ok"] is False
    assert result["status"] == "REQUIRES_REVIEW"
    assert result["reason"] == "TYPED_EOD_EXIT_QUOTE_REQUIRED"
    assert result["closed_positions_count"] == 0


def test_direct_candle_readiness_rejects_duplicate_incomplete_rows(monkeypatch) -> None:
    import app.runtime_truth_graph as truth
    import app.trade_data_readiness as readiness

    now = datetime.now(timezone.utc)
    candle = {
        "timestamp": now.isoformat(),
        "interval": "5minute",
        "open": 100.0,
        "high": 101.0,
        "low": 99.0,
        "close": 100.0,
    }
    row = {"interval": "5minute", "fetched_at": now.isoformat(), "candles": [dict(candle) for _ in range(5)]}
    monkeypatch.setattr(readiness, "_now_utc", lambda: now)
    monkeypatch.setattr(truth, "_now_utc", lambda: now)

    readiness_count, _latest, _error = readiness._valid_current_day_candles(row)
    truth_count, _truth_latest = truth._current_day_candle_count(row)

    assert readiness_count == 0
    assert truth_count == 0


def test_ltp_derived_candles_never_default_missing_event_time_to_now() -> None:
    samples = ltp_samples_from_cache_snapshot(
        {"prices": {"INFY": 100.0}},
        ["INFY"],
        now=datetime.now(timezone.utc),
    )

    assert samples == {}


def _zerodha_cfg(**overrides) -> SimpleNamespace:
    values = {
        "zerodha_market_data_enabled": True,
        "zerodha_api_key": "fixture-api-key",
        "zerodha_access_token": "fixture-access-token",
        "zerodha_use_websocket": False,
        "zerodha_use_rest_backup": True,
        "zerodha_ltp_stale_seconds": 5,
        "zerodha_candle_request_budget": 25,
        "zerodha_ltp_min_interval_seconds": 1,
        "zerodha_request_budget_per_minute": 30,
        "zerodha_provider_cooldown_seconds": 60,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def test_zerodha_ltp_budget_is_shared_across_provider_instances(monkeypatch, tmp_path) -> None:
    _isolated_state(monkeypatch, tmp_path)
    import app.zerodha_market_data as zerodha

    now = datetime.now(timezone.utc)
    calls: list[str] = []

    def get_json(path, **_kwargs):
        calls.append(path)
        return {
            "data": {
                "NSE:INFY": {
                    "last_price": 1500.0,
                    "last_trade_time": (now - timedelta(seconds=1)).isoformat(),
                }
            }
        }

    first = zerodha.ZerodhaMarketDataProvider(_zerodha_cfg(), http_get_json=get_json, now_fn=lambda: now)
    second = zerodha.ZerodhaMarketDataProvider(_zerodha_cfg(), http_get_json=get_json, now_fn=lambda: now)

    assert first.get_ltp(["INFY"])
    assert second.get_ltp(["INFY"]) == {}
    assert calls == ["/quote/ltp"]
    assert second.health().status == zerodha.ZERODHA_RATE_LIMITED

    budget_path = tmp_path / "zerodha_provider_budget.json"
    budget_text = budget_path.read_text(encoding="utf-8")
    budget = json.loads(budget_text)
    assert budget["provider"] == "ZERODHA"
    assert "fixture-api-key" not in budget_text
    assert "fixture-access-token" not in budget_text


def test_corrupt_zerodha_shared_budget_fails_closed_before_http(monkeypatch, tmp_path) -> None:
    _isolated_state(monkeypatch, tmp_path)
    import app.zerodha_market_data as zerodha

    budget_path = tmp_path / "zerodha_provider_budget.json"
    budget_path.write_text("{corrupt", encoding="utf-8")
    calls: list[str] = []
    provider = zerodha.ZerodhaMarketDataProvider(
        _zerodha_cfg(zerodha_ltp_min_interval_seconds=0),
        http_get_json=lambda path, **_kwargs: calls.append(path) or {},
    )

    assert provider.get_ltp(["INFY"]) == {}
    assert calls == []
    assert provider.health().status == zerodha.ZERODHA_RATE_LIMITED
    assert budget_path.read_text(encoding="utf-8") == "{corrupt"


def test_symlinked_zerodha_shared_budget_fails_closed_before_http(monkeypatch, tmp_path) -> None:
    _isolated_state(monkeypatch, tmp_path)
    import app.zerodha_market_data as zerodha

    target = tmp_path / "outside-budget.json"
    target.write_text("{}", encoding="utf-8")
    (tmp_path / "zerodha_provider_budget.json").symlink_to(target)
    calls: list[str] = []
    provider = zerodha.ZerodhaMarketDataProvider(
        _zerodha_cfg(zerodha_ltp_min_interval_seconds=0),
        http_get_json=lambda path, **_kwargs: calls.append(path) or {},
    )

    assert provider.get_ltp(["INFY"]) == {}
    assert calls == []
    assert provider.health().status == zerodha.ZERODHA_RATE_LIMITED
    assert target.read_text(encoding="utf-8") == "{}"


def test_zerodha_provider_wide_failure_stops_symbol_fanout(monkeypatch, tmp_path) -> None:
    _isolated_state(monkeypatch, tmp_path)
    import app.zerodha_market_data as zerodha

    calls = 0

    def get_json(_path, **_kwargs):
        nonlocal calls
        calls += 1
        raise RuntimeError("429 provider rate limit")

    monkeypatch.setattr(zerodha, "lookup_zerodha_instrument_token", lambda _symbol: 1002)
    provider = zerodha.ZerodhaMarketDataProvider(
        _zerodha_cfg(zerodha_ltp_min_interval_seconds=0),
        http_get_json=get_json,
    )

    assert provider.get_candles(["INFY", "TCS", "RELIANCE"]) == {}
    assert calls == 1
    assert provider.health().status == zerodha.ZERODHA_RATE_LIMITED


def test_adaptive_universe_rejects_envelope_receive_time_as_symbol_event(monkeypatch, tmp_path) -> None:
    _isolated_state(monkeypatch, tmp_path)
    import app.adaptive_universe as adaptive

    now = datetime.now(timezone.utc)
    storage.write_json(
        "dhan_ltp_cache.json",
        {
            "timestamp": now.isoformat(),
            "source": "DHAN_QUOTE",
            "prices": {"INFY": 1500.0},
        },
    )
    storage.write_json(
        "dhan_candle_cache.json",
        {
            "INFY": {
                "interval": "5minute",
                "fetched_at": now.isoformat(),
                "candles": [
                    {
                        "timestamp": (now - timedelta(minutes=10)).isoformat(),
                        "interval": "5minute",
                        "open": 1499.0,
                        "high": 1501.0,
                        "low": 1498.0,
                        "close": 1500.0,
                    }
                ],
            }
        },
    )

    rows, breakdown = adaptive._current_day_validated_symbols(["INFY"])

    assert rows == []
    assert breakdown["stale_ltp"] == 1


def test_zerodha_websocket_preserves_explicit_exchange_event_time(monkeypatch, tmp_path) -> None:
    _isolated_state(monkeypatch, tmp_path)
    from app.zerodha_ws_ltp import ingest_zerodha_ltp_ticks, latest_zerodha_ws_ltp

    received = datetime(2026, 7, 21, 6, 30, 2, tzinfo=timezone.utc)
    event = received - timedelta(seconds=2)
    ingest_zerodha_ltp_ticks(
        [
            {
                "instrument_token": 408065,
                "last_price": 1500.5,
                "exchange_timestamp": event,
            }
        ],
        {408065: "INFY"},
        now=received,
    )

    quote = latest_zerodha_ws_ltp(["INFY"], now=received + timedelta(seconds=1))["INFY"]

    assert quote["event_timestamp"] == event.isoformat()
    assert quote["received_timestamp"] == received.isoformat()
    assert quote["event_timestamp_source"] == "ZERODHA_WEBSOCKET_EVENT_TIME"
    assert quote["event_timestamp_ambiguous"] is False


def test_receive_only_websocket_tick_does_not_suppress_valid_rest_fallback(monkeypatch, tmp_path) -> None:
    _isolated_state(monkeypatch, tmp_path)
    import app.zerodha_market_data as zerodha
    from app.zerodha_ws_ltp import ingest_zerodha_ltp_ticks

    now = datetime(2026, 7, 21, 6, 30, tzinfo=timezone.utc)
    event = now - timedelta(seconds=1)
    ingest_zerodha_ltp_ticks(
        [{"instrument_token": 408065, "last_price": 1499.0}],
        {408065: "INFY"},
        now=now,
    )
    calls: list[str] = []

    def get_json(path, **_kwargs):
        calls.append(path)
        return {
            "data": {
                "NSE:INFY": {
                    "last_price": 1500.0,
                    "last_trade_time": event.isoformat(),
                    "instrument_token": 408065,
                }
            }
        }

    provider = zerodha.ZerodhaMarketDataProvider(
        _zerodha_cfg(
            zerodha_use_websocket=True,
            zerodha_use_rest_backup=True,
            zerodha_ltp_min_interval_seconds=0,
        ),
        now_fn=lambda: now,
        http_get_json=get_json,
    )

    quote = provider.get_ltp(["INFY"])["INFY"]

    assert calls == ["/quote/ltp"]
    assert quote["ltp"] == 1500.0
    assert quote["event_timestamp"] == event.isoformat()
    assert quote["event_timestamp_ambiguous"] is False


def test_websocket_row_without_explicit_event_source_does_not_suppress_rest(
    monkeypatch,
    tmp_path,
) -> None:
    _isolated_state(monkeypatch, tmp_path)
    import app.zerodha_market_data as zerodha

    now = datetime(2026, 7, 21, 6, 30, tzinfo=timezone.utc)
    event = now - timedelta(seconds=1)
    storage.write_json(
        "zerodha_ltp_cache.json",
        {
            "updated_at": now.isoformat(),
            "prices": {"INFY": 1499.0},
            "price_timestamps": {"INFY": event.isoformat()},
            "price_received_timestamps": {"INFY": now.isoformat()},
            "price_timestamp_ambiguous": {"INFY": False},
            "instrument_tokens": {"INFY": 408065},
        },
    )
    calls: list[str] = []

    def get_json(path, **_kwargs):
        calls.append(path)
        return {
            "data": {
                "NSE:INFY": {
                    "last_price": 1500.0,
                    "last_trade_time": event.isoformat(),
                    "instrument_token": 408065,
                }
            }
        }

    provider = zerodha.ZerodhaMarketDataProvider(
        _zerodha_cfg(
            zerodha_use_websocket=True,
            zerodha_use_rest_backup=True,
            zerodha_ltp_min_interval_seconds=0,
        ),
        now_fn=lambda: now,
        http_get_json=get_json,
    )

    quote = provider.get_ltp(["INFY"])["INFY"]

    assert calls == ["/quote/ltp"]
    assert quote["ltp"] == 1500.0
    assert quote["event_timestamp_source"] == "PROVIDER_EVENT_TIME"


def test_native_candle_summary_cannot_claim_exchange_event_evidence() -> None:
    from app.provider_fallback_integration import _classify_native

    now = datetime(2026, 7, 21, 6, 30, tzinfo=timezone.utc)
    result = _classify_native(
        {
            "count": 5,
            "candle_count": 5,
            "timestamp": (now - timedelta(seconds=30)).isoformat(),
        },
        now=now,
    )

    assert result == (False, 0, False, None)


def test_duplicate_native_candles_cannot_beat_good_derived_evidence() -> None:
    from app.ltp_derived_candles import (
        LtpDerivedCandle,
        QUALITY_GOOD,
        SOURCE_LTP_DERIVED,
        merge_native_and_ltp_candles,
    )

    now = datetime(2026, 7, 21, 6, 30, tzinfo=timezone.utc)
    candle = {
        "timestamp": (now - timedelta(minutes=10)).isoformat(),
        "interval": "5minute",
        "close": 1500.0,
    }
    merged = merge_native_and_ltp_candles(
        {
            "INFY": {
                "interval": "5minute",
                "source": "DHAN_NATIVE",
                "candles": [dict(candle) for _ in range(5)],
            }
        },
        {
            "INFY": LtpDerivedCandle(
                symbol="INFY",
                quality_status=QUALITY_GOOD,
                sample_count=4,
                can_use_for_paper_strategy=True,
            )
        },
        now=now,
    )

    assert merged["INFY"].source == SOURCE_LTP_DERIVED


def test_current_day_pulse_does_not_score_receive_only_ltp_or_timeless_candles() -> None:
    from app.phase4.current_day_pulse import generate_pulse_candidates

    now = datetime.now(timezone.utc)
    rows = generate_pulse_candidates(
        symbols=["INFY"],
        ltp_cache={
            "timestamp": now.isoformat(),
            "prices": {"INFY": 1500.0},
        },
        candle_cache={
            "INFY": {
                "fetched_at": now.isoformat(),
                "candles": [
                    {"close": 1490.0, "high": 1495.0, "low": 1485.0, "volume": 1000},
                    {"close": 1500.0, "high": 1505.0, "low": 1495.0, "volume": 2000},
                ],
            }
        },
    )

    assert rows[0]["price_move_pct"] is None
    assert "PRICE_MOVE_MISSING" in rows[0]["warnings"]


def test_zerodha_rest_fetch_time_is_not_written_as_event_time(monkeypatch, tmp_path) -> None:
    _isolated_state(monkeypatch, tmp_path)
    import app.zerodha_market_data as zerodha

    now = datetime(2026, 7, 21, 6, 30, tzinfo=timezone.utc)
    provider = zerodha.ZerodhaMarketDataProvider(
        _zerodha_cfg(zerodha_ltp_min_interval_seconds=0),
        now_fn=lambda: now,
        http_get_json=lambda *_args, **_kwargs: {
            "data": {"NSE:INFY": {"last_price": 1500.0, "instrument_token": 408065}}
        },
    )

    quote = provider.get_ltp(["INFY"])["INFY"]

    assert quote["event_timestamp"] is None
    assert quote["received_timestamp"] == now.isoformat()
    assert quote["event_timestamp_source"] == "MISSING_EVENT_TIME_SOURCE"
    assert quote["event_timestamp_ambiguous"] is True


def test_startup_cache_counts_reject_receive_only_ltp_and_duplicate_candles() -> None:
    from scripts.morning_start_now import _strict_cache_candle_count, _strict_cache_ltp_count

    now = datetime.now(timezone.utc)
    assert _strict_cache_ltp_count(
        ["INFY"],
        {"timestamp": now.isoformat(), "prices": {"INFY": 1500.0}},
        now=now,
    ) == 0
    duplicate = {
        "timestamp": (now - timedelta(minutes=10)).isoformat(),
        "interval": "5minute",
        "close": 1500.0,
    }
    assert _strict_cache_candle_count(
        ["INFY"],
        {"INFY": {"interval": "5minute", "candles": [dict(duplicate) for _ in range(5)]}},
        now=now,
    ) == 0
