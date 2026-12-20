from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace

from app import storage
from app.zerodha_instruments import save_zerodha_instruments_cache
from app.zerodha_market_data import (
    ZERODHA_AUTH_REQUIRED,
    ZERODHA_CANDLE_EMPTY,
    ZERODHA_CANDLES_READY,
    ZERODHA_DISABLED,
    ZERODHA_INSTRUMENT_TOKEN_MISSING,
    ZERODHA_LTP_MISSING,
    ZERODHA_PROVIDER_ERROR,
    ZERODHA_RATE_LIMITED,
    ZerodhaMarketDataProvider,
)


def _cfg(**overrides):
    base = {
        "zerodha_market_data_enabled": True,
        "zerodha_api_key": "kite-key",
        "zerodha_access_token": "kite-token",
        "zerodha_use_websocket": False,
        "zerodha_use_rest_backup": True,
        "zerodha_ltp_stale_seconds": 5,
        "zerodha_candle_stale_seconds": 1800,
    }
    base.update(overrides)
    return SimpleNamespace(**base)


def test_zerodha_disabled_backup_warning_only_no_crash() -> None:
    provider = ZerodhaMarketDataProvider(_cfg(zerodha_market_data_enabled=False))

    assert provider.get_ltp(["INFY"]) == {}
    assert provider.health().status == ZERODHA_DISABLED
    assert provider.source.enabled is False


def test_zerodha_enabled_missing_token_reports_auth_required() -> None:
    provider = ZerodhaMarketDataProvider(_cfg(zerodha_access_token=""))

    assert provider.get_ltp(["INFY"]) == {}
    assert provider.health().status == ZERODHA_AUTH_REQUIRED


def test_rest_ltp_response_converts_to_router_quote_shape() -> None:
    def fake_get(path, params=None, api_key=None, access_token=None, timeout=10):
        assert path == "/quote/ltp"
        assert ("i", "NSE:INFY") in params
        return {"status": "success", "data": {"NSE:INFY": {"instrument_token": 408065, "last_price": 1500.5}}}

    provider = ZerodhaMarketDataProvider(_cfg(), http_get_json=fake_get)
    rows = provider.get_ltp(["INFY"])

    assert rows["INFY"]["ltp"] == 1500.5
    assert rows["INFY"]["source"] == "zerodha"
    assert rows["INFY"]["security_id"] == "408065"


def test_rest_ltp_missing_key_returns_missing_ltp_blocker() -> None:
    provider = ZerodhaMarketDataProvider(_cfg(), http_get_json=lambda *args, **kwargs: {"status": "success", "data": {}})

    assert provider.get_ltp(["INFY"]) == {}
    assert provider.health().status == ZERODHA_LTP_MISSING


def test_historical_candle_response_converts_to_router_candle_shape(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()
    now = datetime(2026, 7, 6, 4, 0, tzinfo=timezone.utc)
    save_zerodha_instruments_cache(
        {"NSE:INFY": {"exchange": "NSE", "tradingsymbol": "INFY", "instrument_token": 408065}},
        now=now,
    )

    def fake_get(path, params=None, api_key=None, access_token=None, timeout=10):
        assert path == "/instruments/historical/408065/5minute"
        assert ("from", "2026-07-06 09:15:00") in params
        assert ("to", "2026-07-06 09:30:00") in params
        return {
            "status": "success",
            "data": {
                "candles": [
                    ["2026-07-06T09:15:00+05:30", 100, 101, 99, 100.5, 1000],
                    ["2026-07-06T09:20:00+05:30", 101, 102, 100, 101.5, 1200],
                    ["2026-07-06T09:25:00+05:30", 102, 103, 101, 102.5, 1300],
                    ["2026-07-06T09:30:00+05:30", 103, 104, 102, 103.5, 1400],
                    ["2026-07-06T09:35:00+05:30", 104, 105, 103, 104.5, 1500],
                ]
            },
        }

    provider = ZerodhaMarketDataProvider(_cfg(), http_get_json=fake_get, now_fn=lambda: now)
    rows = provider.get_candles(["INFY"], interval="5minute", lookback=5)

    assert rows["INFY"]["source"] == "zerodha"
    assert len(rows["INFY"]["candles"]) == 5
    assert rows["INFY"]["candles"][0]["close"] == 100.5
    assert provider.health().status == ZERODHA_CANDLES_READY


def test_empty_historical_candle_response_reports_precise_empty_status(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()
    now = datetime(2026, 7, 6, 16, 0, tzinfo=timezone.utc)
    save_zerodha_instruments_cache(
        {"NSE:INFY": {"exchange": "NSE", "tradingsymbol": "INFY", "instrument_token": 408065}},
        now=now,
    )

    provider = ZerodhaMarketDataProvider(
        _cfg(),
        http_get_json=lambda *args, **kwargs: {"status": "success", "data": {"candles": []}},
        now_fn=lambda: now,
    )

    assert provider.get_candles(["INFY"], interval="5minute", lookback=5) == {}
    assert provider.health().status == ZERODHA_CANDLE_EMPTY


def test_preflight_candle_probe_falls_back_to_previous_completed_session(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()
    now = datetime(2026, 7, 6, 16, 0, tzinfo=timezone.utc)
    save_zerodha_instruments_cache(
        {"NSE:INFY": {"exchange": "NSE", "tradingsymbol": "INFY", "instrument_token": 408065}},
        now=now,
    )
    calls: list[list[tuple[str, str]]] = []

    def fake_get(path, params=None, api_key=None, access_token=None, timeout=10):
        calls.append(list(params or []))
        if ("from", "2026-07-03 14:50:00") in (params or []):
            return {
                "status": "success",
                "data": {
                    "candles": [
                        ["2026-07-03T15:10:00+05:30", 100, 101, 99, 100.5, 1000],
                        ["2026-07-03T15:15:00+05:30", 101, 102, 100, 101.5, 1200],
                        ["2026-07-03T15:20:00+05:30", 102, 103, 101, 102.5, 1300],
                        ["2026-07-03T15:25:00+05:30", 103, 104, 102, 103.5, 1400],
                        ["2026-07-03T15:30:00+05:30", 104, 105, 103, 104.5, 1500],
                    ]
                },
            }
        return {"status": "success", "data": {"candles": []}}

    provider = ZerodhaMarketDataProvider(_cfg(), http_get_json=fake_get, now_fn=lambda: now)
    rows = provider.get_preflight_candles(["INFY"], interval="5minute", lookback=5)

    assert rows["INFY"]["preflight_fallback_used"] is True
    assert len(rows["INFY"]["candles"]) == 5
    assert calls[0] == [("from", "2026-07-06 14:50:00"), ("to", "2026-07-06 15:30:00")]
    assert calls[1] == [("from", "2026-07-03 14:50:00"), ("to", "2026-07-03 15:30:00")]
    assert provider.health().status == ZERODHA_CANDLES_READY


def test_invalid_instrument_token_reports_precise_status(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()
    provider = ZerodhaMarketDataProvider(_cfg(), http_get_json=lambda *args, **kwargs: {"status": "success"})

    assert provider.get_candles(["INFY"], interval="5minute", lookback=5) == {}
    assert provider.health().status == ZERODHA_INSTRUMENT_TOKEN_MISSING


def test_historical_candle_auth_rate_and_provider_errors_remain_precise(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()
    now = datetime(2026, 7, 6, 4, 0, tzinfo=timezone.utc)
    save_zerodha_instruments_cache(
        {"NSE:INFY": {"exchange": "NSE", "tradingsymbol": "INFY", "instrument_token": 408065}},
        now=now,
    )

    for message, expected in [
        ("401 token expired", ZERODHA_AUTH_REQUIRED),
        ("429 rate limit", ZERODHA_RATE_LIMITED),
        ("connection reset", ZERODHA_PROVIDER_ERROR),
    ]:
        # Each row models an independent provider incident. The production
        # budget intentionally persists cooldown across provider instances.
        (tmp_path / "zerodha_provider_budget.json").unlink(missing_ok=True)

        def fake_get(*args, **kwargs):
            raise RuntimeError(message)

        provider = ZerodhaMarketDataProvider(_cfg(), http_get_json=fake_get, now_fn=lambda: now)
        assert provider.get_candles(["INFY"], interval="5minute", lookback=5) == {}
        assert provider.health().status == expected


def test_provider_wide_candle_failure_stops_symbol_fanout(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()
    now = datetime(2026, 7, 6, 4, 0, tzinfo=timezone.utc)
    save_zerodha_instruments_cache(
        {
            f"NSE:SYM{i}": {"exchange": "NSE", "tradingsymbol": f"SYM{i}", "instrument_token": 1000 + i}
            for i in range(5)
        },
        now=now,
    )
    calls: list[str] = []

    def fake_get(path, params=None, api_key=None, access_token=None, timeout=10):
        calls.append(path)
        raise RuntimeError("429 rate limit")

    provider = ZerodhaMarketDataProvider(
        _cfg(zerodha_candle_request_budget=2),
        http_get_json=fake_get,
        now_fn=lambda: now,
    )

    assert provider.get_candles([f"SYM{i}" for i in range(5)], interval="5minute", lookback=5) == {}
    assert len(calls) == 1
    assert provider.health().status == ZERODHA_RATE_LIMITED
