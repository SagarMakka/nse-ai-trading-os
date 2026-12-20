from __future__ import annotations

from datetime import datetime, time, timedelta, timezone
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from app import storage

IST = ZoneInfo("Asia/Kolkata")


def _tmp_data(monkeypatch, tmp_path):
    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()
    import app.instruments as instruments
    import app.universe as universe

    master = tmp_path / "dhan_api_scrip_master.csv"
    master.write_text(
        "SEM_EXM_EXCH_ID,SEM_SEGMENT,SEM_SMST_SECURITY_ID,SEM_TRADING_SYMBOL,SEM_INSTRUMENT_NAME,SEM_TOT_TRADED_QTY\n"
        "NSE,E,1001,RELIANCE-EQ,EQUITY,5000000\n"
        "NSE,E,1002,INFY-EQ,EQUITY,4000000\n"
    )
    monkeypatch.setattr(instruments, "MASTER_PATH", master)
    monkeypatch.setattr(universe, "MASTER_PATH", master)


def _tmp_master(monkeypatch, tmp_path, rows):
    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()
    import app.instruments as instruments
    import app.universe as universe

    master = tmp_path / "dhan_api_scrip_master.csv"
    master.write_text(
        "SEM_EXM_EXCH_ID,SEM_SEGMENT,SEM_SMST_SECURITY_ID,SEM_TRADING_SYMBOL,SEM_INSTRUMENT_NAME,SEM_TOT_TRADED_QTY\n"
        + "\n".join(f"NSE,E,{sec},{symbol}-EQ,EQUITY,100000" for symbol, sec in rows.items())
        + "\n"
    )
    monkeypatch.setattr(instruments, "MASTER_PATH", master)
    monkeypatch.setattr(universe, "MASTER_PATH", master)


def _cfg(**overrides):
    base = {
        "trading_mode": "PAPER",
        "allow_live_trading": False,
        "dhan_live_order_enabled": False,
        "dhan_client_id": "client",
        "dhan_access_token": "header.payload.signature",
        "dhan_exchange_segment": "NSE_EQ",
        "symbols": ["RELIANCE", "INFY"],
        "min_core_candle_ready_symbols": 2,
        "min_core_eligible_symbols": 2,
    }
    base.update(overrides)
    return SimpleNamespace(**base)


def _open_market(monkeypatch):
    import app.dhan_market_data as dhan

    monkeypatch.setattr(
        dhan,
        "calendar_status",
        lambda _segment="NSE_EQ": {
            "calendar_status": "MARKET_OPEN",
            "market_session_status": "MARKET_OPEN",
            "market_open": True,
        },
    )


class _Response:
    def __init__(self, status_code, body=None):
        self.status_code = status_code
        self._body = body or {}

    def raise_for_status(self):
        if self.status_code >= 400:
            import requests

            raise requests.HTTPError(f"{self.status_code} error")

    def json(self):
        return self._body


def _ltp_body(**prices):
    ids = {"RELIANCE": "1001", "INFY": "1002"}
    return {
        "status": "success",
        "data": {
            "NSE_EQ": {
                ids[symbol]: {
                    "securityId": ids[symbol],
                    **_quote(price),
                }
                for symbol, price in prices.items()
            }
        },
    }


def _quote(price, *, event_time=None):
    event = event_time or (datetime.now(timezone.utc) - timedelta(seconds=1))
    return {"last_price": price, "last_trade_time": event.isoformat()}


def _ltp_cache(prices, *, event_time=None, received_time=None):
    event = event_time or (datetime.now(timezone.utc) - timedelta(seconds=1))
    received = received_time or datetime.now(timezone.utc)
    symbols = list(prices)
    return {
        "timestamp": received.isoformat(),
        "source": "DHAN_QUOTE",
        "prices": prices,
        "price_timestamps": {symbol: event.isoformat() for symbol in symbols},
        "price_received_timestamps": {symbol: received.isoformat() for symbol in symbols},
        "price_timestamp_sources": {symbol: "DHAN_LAST_TRADE_TIME" for symbol in symbols},
        "price_timestamp_ambiguous": {symbol: False for symbol in symbols},
    }


def _completed_candles(now, *, count=5, interval_minutes=5, latest_age_minutes=6):
    latest = now - timedelta(minutes=latest_age_minutes)
    return [
        {
            "timestamp": (latest - timedelta(minutes=interval_minutes * offset)).isoformat(),
            "interval": f"{interval_minutes}minute",
            "open": 1,
            "high": 2,
            "low": 1,
            "close": 2,
            "volume": 100,
        }
        for offset in range(count)
    ]


def _ist_datetime(hour, minute, *, day=5):
    return datetime(2026, 8, day, hour, minute, tzinfo=IST)


def _intraday_body(labels, *, price=100.0):
    count = len(labels)
    return {
        "status": "success",
        "data": {
            "timestamp": [int(label.astimezone(timezone.utc).timestamp()) for label in labels],
            "open": [price] * count,
            "high": [price + 1.0] * count,
            "low": [price - 1.0] * count,
            "close": [price + 0.5] * count,
            "volume": [1000.0] * count,
        },
    }


def test_successful_ltp_after_previous_401_clears_auth_failure_classification(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.dhan_market_data as dhan

    dhan.reset_dhan_ltp_runtime_state()
    _open_market(monkeypatch)
    last_401 = datetime.now(timezone.utc) - timedelta(minutes=5)
    storage.write_json(
        "dhan_provider_state.json",
        {
            "last_401_at": last_401.isoformat(),
            "provider_status": "DHAN_TOKEN_UNAUTHORIZED",
            "provider_block_reason": "DHAN_TOKEN_UNAUTHORIZED",
            "provider_error_summary": "AUTH_FAILED_OR_IP_BLOCKED",
        },
    )
    monkeypatch.setattr(dhan.requests, "post", lambda *a, **k: _Response(200, _ltp_body(RELIANCE=1200.0, INFY=1500.0)))

    snap = dhan.get_dhan_ltp_snapshot(["RELIANCE", "INFY"], _cfg(), force_refresh=True)
    ready = dhan.provider_readiness_state(_cfg())

    assert snap["provider_status"] == "OK"
    assert ready["provider_readiness_state"] != "PROVIDER_AUTH_FAILED"
    assert ready["provider_status"] != "DHAN_TOKEN_UNAUTHORIZED"
    assert ready["provider_error_summary"] != "AUTH_FAILED_OR_IP_BLOCKED"


def test_partial_ltp_success_is_not_token_unauthorized(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.dhan_market_data as dhan

    dhan.reset_dhan_ltp_runtime_state()
    _open_market(monkeypatch)
    monkeypatch.setattr(dhan.requests, "post", lambda *a, **k: _Response(200, _ltp_body(RELIANCE=1200.0)))

    snap = dhan.get_dhan_ltp_snapshot(["RELIANCE", "INFY"], _cfg(), force_refresh=True)
    ready = dhan.provider_readiness_state(_cfg())

    assert snap["provider_status"] == "OK"
    assert snap["provider_failure_reason"].startswith("DHAN_QUOTE_PARTIAL")
    assert ready["provider_status"] == "OK"
    assert ready["provider_readiness_state"] != "PROVIDER_AUTH_FAILED"


def test_candle_failure_with_successful_ltp_is_not_provider_auth_failed(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.dhan_market_data as dhan

    dhan.reset_dhan_ltp_runtime_state()
    now = datetime.now(timezone.utc)
    storage.write_json(
        "dhan_ltp_cache.json",
        {
            "timestamp": now.isoformat(),
            "prices": {"RELIANCE": 1200.0, "INFY": 1500.0},
            "last_provider_success_at": now.isoformat(),
        },
    )
    storage.write_json(
        "dhan_provider_state.json",
        {
            "last_successful_ltp_at": now.isoformat(),
            "auth_failure_cleared_reason": "AUTH_SUCCESS",
            "provider_error_summary": "DHAN_CANDLE_PROVIDER_ERROR",
        },
    )
    storage.write_json(
        "dhan_market_snapshot.json",
        {
            "symbols_requested": ["RELIANCE", "INFY"],
            "provider_status": "OK",
            "provider_block_reason": "DHAN_CANDLE_PROVIDER_ERROR",
            "reason": "CANDLES_MISSING",
        },
    )

    ready = dhan.provider_readiness_state(_cfg())

    assert ready["provider_readiness_state"] != "PROVIDER_AUTH_FAILED"
    assert ready["provider_status"] == "OK"
    assert ready["provider_error_summary"] == "DHAN_CANDLE_PROVIDER_ERROR"


def test_dhan_intraday_candle_zero_result_exposes_request_diagnostics(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.dhan_market_data as dhan

    _open_market(monkeypatch)
    seen_payloads = []

    def fake_post(_url, _cfg, payload, _settings):
        seen_payloads.append(payload)
        return _Response(200, {"status": "success", "open": [], "high": [], "low": [], "close": [], "volume": [], "timestamp": []}), {
            "status": "success",
            "open": [],
            "high": [],
            "low": [],
            "close": [],
            "volume": [],
            "timestamp": [],
        }

    monkeypatch.setattr(dhan, "_guarded_dhan_post", fake_post)

    out = dhan.get_dhan_intraday_candles(["RELIANCE", "INFY"], _cfg(), interval="5minute", force_refresh=True)

    assert out["provider_status"] == "NO_DATA"
    assert out["provider_failure_reason"] == "DHAN_CANDLES_MISSING"
    assert out["provider_error_summary"] != "DHAN_CANDLE_PROVIDER_ERROR"
    assert out["candle_request_summary"]["endpoint_path"] == "/v2/charts/intraday"
    assert out["candle_request_summary"]["interval"] == "5"
    assert " " in out["candle_request_summary"]["fromDate"]
    assert " " in out["candle_request_summary"]["toDate"]
    assert seen_payloads[0]["oi"] is False
    diag = out["candle_diagnostics"]["RELIANCE"]
    assert diag["http_status"] == 200
    assert "timestamp" in diag["response_keys"]
    assert diag["parsed_candle_count"] == 0
    assert diag["first_candle_timestamp"] is None
    assert diag["last_candle_timestamp"] is None


def test_dhan_ltp_once_core_probe_label_is_not_final30_ready():
    from scripts import dhan_ltp_once

    out = {
        "token_present": True,
        "client_id_present": True,
        "http_status_code": 200,
        "parser_result_count": 6,
        "returned_symbol_security_count": 6,
        "event_ready_symbol_count": 6,
        "event_evidence_status": "DHAN_EVENT_TIME_READY",
        "provider_error_message": None,
    }

    assert dhan_ltp_once._diagnostic_status(out, dry_run=False) == "CORE_LTP_READY"


def test_current_401_still_returns_provider_auth_failed(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.dhan_market_data as dhan

    dhan.reset_dhan_ltp_runtime_state()
    _open_market(monkeypatch)
    previous_success = datetime.now(timezone.utc) - timedelta(minutes=10)
    storage.write_json(
        "dhan_provider_state.json",
        {
            "last_successful_ltp_at": previous_success.isoformat(),
            "auth_failure_cleared_at": previous_success.isoformat(),
            "auth_failure_cleared_reason": "AUTH_SUCCESS",
        },
    )
    monkeypatch.setattr(dhan.requests, "post", lambda *a, **k: _Response(401, {"message": "unauthorized"}))

    snap = dhan.get_dhan_ltp_snapshot(["RELIANCE"], _cfg(), force_refresh=True)
    ready = dhan.provider_readiness_state(_cfg(symbols=["RELIANCE"]))

    assert snap["provider_status"] == "DHAN_TOKEN_UNAUTHORIZED"
    assert ready["provider_readiness_state"] == "PROVIDER_AUTH_FAILED"
    assert ready["provider_error_summary"] == "AUTH_FAILED"


def test_final30_non_core_ltp_security_ids_normalize_to_symbol_cache(monkeypatch, tmp_path):
    _tmp_master(monkeypatch, tmp_path, {"EMKAYTOOLS": "10253", "VISHNUINFR": "19300", "AARON": "1030"})
    import app.dhan_market_data as dhan

    dhan.reset_dhan_ltp_runtime_state()
    _open_market(monkeypatch)
    monkeypatch.setattr(
        dhan.requests,
        "post",
        lambda *a, **k: _Response(
            200,
            {
                "status": "success",
                "data": {"NSE_EQ": {"10253": _quote(95), "19300": _quote(160.05), "1030": _quote(124.26)}},
            },
        ),
    )

    snap = dhan.get_dhan_ltp_snapshot(["EMKAYTOOLS", "VISHNUINFR", "AARON"], _cfg(symbols=["EMKAYTOOLS", "VISHNUINFR", "AARON"]), force_refresh=True)
    cache = storage.read_json("dhan_ltp_cache.json", {})

    assert snap["prices"] == {"EMKAYTOOLS": 95.0, "VISHNUINFR": 160.05, "AARON": 124.26}
    assert cache["prices"] == snap["prices"]
    assert set(cache["quotes"]) == {"EMKAYTOOLS", "VISHNUINFR", "AARON"}
    assert cache["quotes"]["EMKAYTOOLS"]["last_price"] == 95
    assert snap["missing_symbols"] == []
    assert snap["returned_symbols_count"] == 3


def test_final30_ltp_missing_only_symbol_whose_security_id_is_absent(monkeypatch, tmp_path):
    _tmp_master(monkeypatch, tmp_path, {"EMKAYTOOLS": "10253", "VISHNUINFR": "19300", "AARON": "1030"})
    import app.dhan_market_data as dhan

    dhan.reset_dhan_ltp_runtime_state()
    _open_market(monkeypatch)
    monkeypatch.setattr(dhan.requests, "post", lambda *a, **k: _Response(200, {"status": "success", "data": {"NSE_EQ": {"10253": _quote(95), "1030": _quote(124.26)}}}))

    snap = dhan.get_dhan_ltp_snapshot(["EMKAYTOOLS", "VISHNUINFR", "AARON"], _cfg(symbols=["EMKAYTOOLS", "VISHNUINFR", "AARON"]), force_refresh=True)

    assert snap["returned_symbols_count"] == 2
    assert snap["missing_symbols"] == ["VISHNUINFR"]


def test_ltp_subset_refresh_preserves_fresh_cached_final30_symbols(monkeypatch, tmp_path):
    _tmp_master(monkeypatch, tmp_path, {"RELIANCE": "1001", "INFY": "1002", "EMKAYTOOLS": "10253"})
    import app.dhan_market_data as dhan

    dhan.reset_dhan_ltp_runtime_state()
    _open_market(monkeypatch)
    now = datetime.now(timezone.utc)
    existing_ts = now - timedelta(seconds=20)
    storage.write_json(
        "dhan_ltp_cache.json",
        _ltp_cache(
            {"RELIANCE": 1200.0, "INFY": 1500.0},
            event_time=existing_ts,
            received_time=now,
        ),
    )
    monkeypatch.setattr(
        dhan.requests,
        "post",
        lambda *a, **k: _Response(
            200,
            {"status": "success", "data": {"NSE_EQ": {"10253": _quote(95.0)}}},
        ),
    )

    snap = dhan.get_dhan_ltp_snapshot(["EMKAYTOOLS"], _cfg(symbols=["EMKAYTOOLS"]), force_refresh=True)
    cache = storage.read_json("dhan_ltp_cache.json", {})

    assert snap["prices"] == {"EMKAYTOOLS": 95.0}
    assert cache["prices"] == {"RELIANCE": 1200.0, "INFY": 1500.0, "EMKAYTOOLS": 95.0}
    assert set(cache["price_timestamps"]) == {"RELIANCE", "INFY", "EMKAYTOOLS"}


def test_ltp_subset_refresh_drops_stale_cached_symbols(monkeypatch, tmp_path):
    _tmp_master(monkeypatch, tmp_path, {"RELIANCE": "1001", "INFY": "1002", "EMKAYTOOLS": "10253"})
    import app.dhan_market_data as dhan

    dhan.reset_dhan_ltp_runtime_state()
    _open_market(monkeypatch)
    monkeypatch.setenv("DHAN_LTP_CACHE_TTL_SECONDS", "60")
    stale_ts = datetime.now(timezone.utc) - timedelta(minutes=10)
    storage.write_json(
        "dhan_ltp_cache.json",
        _ltp_cache(
            {"RELIANCE": 1200.0, "INFY": 1500.0},
            event_time=stale_ts,
            received_time=stale_ts,
        ),
    )
    monkeypatch.setattr(
        dhan.requests,
        "post",
        lambda *a, **k: _Response(
            200,
            {"status": "success", "data": {"NSE_EQ": {"10253": _quote(95.0)}}},
        ),
    )

    dhan.get_dhan_ltp_snapshot(["EMKAYTOOLS"], _cfg(symbols=["EMKAYTOOLS"]), force_refresh=True)
    cache = storage.read_json("dhan_ltp_cache.json", {})

    assert cache["prices"] == {"EMKAYTOOLS": 95.0}


def test_core_and_final30_symbols_both_normalize_from_security_ids(monkeypatch, tmp_path):
    _tmp_master(monkeypatch, tmp_path, {"RELIANCE": "1001", "INFY": "1002", "EMKAYTOOLS": "10253"})
    import app.dhan_market_data as dhan

    dhan.reset_dhan_ltp_runtime_state()
    _open_market(monkeypatch)
    monkeypatch.setattr(dhan.requests, "post", lambda *a, **k: _Response(200, {"status": "success", "data": {"NSE_EQ": {"1001": _quote(1200), "1002": _quote(1500), "10253": _quote(95)}}}))

    snap = dhan.get_dhan_ltp_snapshot(["RELIANCE", "INFY", "EMKAYTOOLS"], _cfg(symbols=["RELIANCE", "INFY", "EMKAYTOOLS"]), force_refresh=True)

    assert snap["prices"] == {"RELIANCE": 1200.0, "INFY": 1500.0, "EMKAYTOOLS": 95.0}
    assert snap["missing_symbols"] == []


def test_numeric_and_string_security_ids_normalize(monkeypatch, tmp_path):
    import app.dhan_market_data as dhan

    mapping = {"EMKAYTOOLS": "10253", "AARON": "1030"}
    prices, quotes = dhan.normalize_dhan_ltp_response(
        {"data": [{"securityId": 10253, "last_price": 95}, {"security_id": "1030", "last_price": "124.26"}]},
        "NSE_EQ",
        mapping,
    )

    assert prices == {"EMKAYTOOLS": 95.0, "AARON": 124.26}
    assert set(quotes) == {"EMKAYTOOLS", "AARON"}


def test_invalid_last_price_null_and_zero_are_missing(monkeypatch, tmp_path):
    _tmp_master(monkeypatch, tmp_path, {"EMKAYTOOLS": "10253", "VISHNUINFR": "19300", "AARON": "1030"})
    import app.dhan_market_data as dhan

    dhan.reset_dhan_ltp_runtime_state()
    _open_market(monkeypatch)
    monkeypatch.setattr(dhan.requests, "post", lambda *a, **k: _Response(200, {"status": "success", "data": {"NSE_EQ": {"10253": _quote(None), "19300": _quote(0), "1030": _quote(124.26)}}}))

    snap = dhan.get_dhan_ltp_snapshot(["EMKAYTOOLS", "VISHNUINFR", "AARON"], _cfg(symbols=["EMKAYTOOLS", "VISHNUINFR", "AARON"]), force_refresh=True)

    assert snap["prices"] == {"AARON": 124.26}
    assert snap["missing_symbols"] == ["EMKAYTOOLS", "VISHNUINFR"]


def test_provider_readiness_rejects_stale_final30_candles(monkeypatch, tmp_path):
    _tmp_master(monkeypatch, tmp_path, {"EMKAYTOOLS": "10253", "VISHNUINFR": "19300", "AARON": "1030"})
    import app.dhan_market_data as dhan

    dhan.reset_dhan_ltp_runtime_state()
    now = _ist_datetime(11, 30).astimezone(timezone.utc)
    old = now - timedelta(hours=2)
    monkeypatch.setattr(dhan, "_now", lambda: now)
    symbols = ["EMKAYTOOLS", "VISHNUINFR", "AARON"]
    storage.write_json(
        "dhan_ltp_cache.json",
        _ltp_cache({s: 100 + i for i, s in enumerate(symbols)}, event_time=now - timedelta(seconds=1), received_time=now),
    )
    storage.write_json(
        "dhan_candle_cache.json",
        {
            s: {
                "fetched_at": old.isoformat(),
                "interval": "5minute",
                "candles": _completed_candles(_ist_datetime(9, 41).astimezone(timezone.utc)),
            }
            for s in symbols
        },
    )
    storage.write_json("dhan_market_snapshot.json", {"symbols_requested": symbols, "provider_status": "OK", "reason": "CORE_DATA_READY"})
    monkeypatch.setattr("app.universe_discovery.final_30_lock_status", lambda: {"final_30_lock_status": "LOCKED", "final_30_health": "HEALTHY", "final_30_symbols": symbols})

    ready = dhan.provider_readiness_state(_cfg(symbols=symbols, min_core_candle_ready_symbols=3), symbols=symbols)

    assert ready["provider_readiness_state"] == "PROVIDER_CANDLES_STALE"
    assert ready["trading_ready"] is False
    assert ready["fresh_candle_count"] == 0
    assert ready["stale_candle_count"] == 3
    assert ready["provider_stale_reason"] == "PROVIDER_CANDLES_STALE"


def test_provider_readiness_uses_numeric_current_candle_timestamp(monkeypatch, tmp_path):
    _tmp_master(monkeypatch, tmp_path, {"EMKAYTOOLS": "10253", "VISHNUINFR": "19300", "AARON": "1030"})
    import app.dhan_market_data as dhan

    dhan.reset_dhan_ltp_runtime_state()
    now = datetime(2026, 8, 6, 5, 0, tzinfo=timezone.utc)  # R20_FIXED_MARKET_TIME
    monkeypatch.setattr(dhan, "_now", lambda: now)
    old = now - timedelta(hours=2)
    symbols = ["EMKAYTOOLS", "VISHNUINFR", "AARON"]
    storage.write_json(
        "dhan_ltp_cache.json",
        _ltp_cache(
            {symbol: 100 + idx for idx, symbol in enumerate(symbols)},
            event_time=now - timedelta(seconds=1),
            received_time=now,
        ),
    )
    storage.write_json(
        "dhan_candle_cache.json",
        {
                symbol: {
                    "fetched_at": old.isoformat(),
                    "interval": "5minute",
                    "candles": [
                        {
                            **row,
                            "timestamp": datetime.fromisoformat(row["timestamp"]).timestamp(),
                        }
                        for row in _completed_candles(now)
                    ],
            }
            for symbol in symbols
        },
    )
    storage.write_json("dhan_market_snapshot.json", {"symbols_requested": symbols, "provider_status": "OK"})
    monkeypatch.setattr(
        "app.universe_discovery.final_30_lock_status",
        lambda: {
            "final_30_lock_status": "LOCKED",
            "final_30_health": "HEALTHY",
            "final_30_symbols": symbols,
        },
    )

    ready = dhan.provider_readiness_state(
        _cfg(symbols=symbols, min_core_candle_ready_symbols=3, min_core_eligible_symbols=3),
        symbols=symbols,
    )

    assert ready["fresh_candle_count"] == 3
    assert ready["stale_candle_count"] == 0
    assert ready["provider_readiness_state"] == "CORE_DATA_READY"


def test_provider_readiness_uses_trade_ready_candle_ttl(monkeypatch, tmp_path):
    _tmp_master(monkeypatch, tmp_path, {"EMKAYTOOLS": "10253", "VISHNUINFR": "19300", "AARON": "1030"})
    import app.dhan_market_data as dhan

    dhan.reset_dhan_ltp_runtime_state()
    monkeypatch.setenv("DHAN_CANDLE_CACHE_TTL_SECONDS", "900")
    now = datetime.combine(datetime.now(IST).date(), time(10, 20), tzinfo=IST).astimezone(timezone.utc)
    monkeypatch.setattr(dhan, "_now", lambda: now)
    symbols = ["EMKAYTOOLS", "VISHNUINFR", "AARON"]
    storage.write_json(
        "dhan_ltp_cache.json",
        _ltp_cache(
            {symbol: 100 + idx for idx, symbol in enumerate(symbols)},
            event_time=now - timedelta(seconds=1),
            received_time=now,
        ),
    )
    storage.write_json(
        "dhan_candle_cache.json",
        {
                symbol: {
                    "fetched_at": (now - timedelta(hours=2)).isoformat(),
                    "interval": "5minute",
                    "candles": _completed_candles(now, latest_age_minutes=20),
            }
            for symbol in symbols
        },
    )
    storage.write_json("dhan_market_snapshot.json", {"symbols_requested": symbols, "provider_status": "OK"})
    monkeypatch.setattr(
        "app.universe_discovery.final_30_lock_status",
        lambda: {
            "final_30_lock_status": "LOCKED",
            "final_30_health": "HEALTHY",
            "final_30_symbols": symbols,
        },
    )

    ready = dhan.provider_readiness_state(
        _cfg(
            symbols=symbols,
            min_core_candle_ready_symbols=3,
            min_core_eligible_symbols=3,
            trade_ready_candle_ttl_seconds=1800,
        ),
        symbols=symbols,
    )

    assert ready["fresh_candle_count"] == 3
    assert ready["stale_candle_count"] == 0
    assert ready["provider_readiness_state"] == "CORE_DATA_READY"


def test_provider_readiness_clears_stale_overlay_when_current_final30_cache_is_ready(monkeypatch, tmp_path):
    symbols = ["EMKAYTOOLS", "VISHNUINFR", "AARON"]
    _tmp_master(monkeypatch, tmp_path, {"EMKAYTOOLS": "10253", "VISHNUINFR": "19300", "AARON": "1030"})
    import app.dhan_market_data as dhan

    dhan.reset_dhan_ltp_runtime_state()
    now = datetime(2026, 8, 6, 5, 0, tzinfo=timezone.utc)  # R20_FIXED_MARKET_TIME
    monkeypatch.setattr(dhan, "_now", lambda: now)
    candles = _completed_candles(now)
    storage.write_json(
        "dhan_ltp_cache.json",
        {
            **_ltp_cache(
                {symbol: 100.0 + idx for idx, symbol in enumerate(symbols)},
                event_time=now - timedelta(seconds=1),
                received_time=now,
            ),
            "last_provider_success_at": now.isoformat(),
        },
    )
    storage.write_json(
        "dhan_candle_cache.json",
        {symbol: {"fetched_at": now.isoformat(), "interval": "5minute", "candles": candles} for symbol in symbols},
    )
    storage.write_json(
        "dhan_market_snapshot.json",
        {
            "symbols_requested": symbols,
            "provider_status": "STALE_CACHE",
            "reason": "CORE_DATA_READY",
            "provider_block_reason": "CORE_DATA_READY",
            "cache_age_seconds": 15,
        },
    )
    monkeypatch.setattr(
        "app.universe_discovery.final_30_lock_status",
        lambda: {
            "final_30_lock_status": "LOCKED",
            "final_30_health": "HEALTHY",
            "final_30_symbols": symbols,
        },
    )

    ready = dhan.provider_readiness_state(
        _cfg(symbols=symbols, min_core_candle_ready_symbols=3, min_core_eligible_symbols=3),
        symbols=symbols,
    )

    assert ready["provider_readiness_state"] == "CORE_DATA_READY"
    assert ready["provider_status"] == "OK"
    assert ready["trading_ready"] is True


def test_provider_diagnose_default_is_no_cache_write(monkeypatch, tmp_path, capsys):
    rows = {f"F30SYM{i:02d}": str(21000 + i) for i in range(30)}
    _tmp_master(monkeypatch, tmp_path, rows)
    import app.dhan_market_data as dhan
    import scripts.provider_diagnose as diag

    dhan.reset_dhan_ltp_runtime_state()
    _open_market(monkeypatch)
    symbols = list(rows)
    cfg = _cfg(symbols=symbols, min_core_candle_ready_symbols=3, min_core_eligible_symbols=3)
    monkeypatch.setattr(diag, "load_config", lambda *args, **kwargs: cfg)
    monkeypatch.setattr(diag, "final_30_lock_status", lambda: {"final_30_lock_status": "LOCKED", "final_30_health": "HEALTHY", "final_30_count": 30, "final_30_symbols": symbols})
    monkeypatch.setattr(
        dhan.requests,
        "post",
        lambda *a, **k: _Response(200, {"status": "success", "data": {"NSE_EQ": {sec: _quote(100 + i) for i, sec in enumerate(rows.values())}}}),
    )

    rc = diag.main(["--final30", "--no-secrets"])
    text = capsys.readouterr().out

    assert rc == 0
    assert "normalized_symbol_price_count: 30" in text
    assert "direct_probe_readiness_state: CORE_DATA_READY" in text
    assert "provider_readiness_state: CORE_DATA_READY" in text
    assert "header.payload.signature" not in text
    assert "client" not in text
    assert storage.read_json("dhan_ltp_cache.json", {}) == {}


def test_provider_diagnose_write_cache_hydrates_ltp_cache(monkeypatch, tmp_path):
    rows = {f"F30SYM{i:02d}": str(22000 + i) for i in range(30)}
    _tmp_master(monkeypatch, tmp_path, rows)
    import app.dhan_market_data as dhan
    import scripts.provider_diagnose as diag

    dhan.reset_dhan_ltp_runtime_state()
    _open_market(monkeypatch)
    symbols = list(rows)
    cfg = _cfg(symbols=symbols, min_core_candle_ready_symbols=3, min_core_eligible_symbols=3)
    monkeypatch.setattr(diag, "load_config", lambda *args, **kwargs: cfg)
    monkeypatch.setattr(diag, "final_30_lock_status", lambda: {"final_30_lock_status": "LOCKED", "final_30_health": "HEALTHY", "final_30_count": 30, "final_30_symbols": symbols})
    monkeypatch.setattr(dhan, "get_dhan_intraday_candles", lambda requested, cfg, **kwargs: {"provider_status": "USING_FRESH_CACHE", "symbols_returned": list(requested), "candles": {s: [{"close": 1, "volume": 1000}] * 5 for s in requested}, "candle_count": len(requested), "missing_symbols": []})
    monkeypatch.setattr(
        dhan.requests,
        "post",
        lambda *a, **k: _Response(200, {"status": "success", "data": {"NSE_EQ": {sec: _quote(100 + i) for i, sec in enumerate(rows.values())}}}),
    )

    report = diag.build_report(final30=True, no_secrets=True, write_cache=True)
    cache = storage.read_json("dhan_ltp_cache.json", {})

    assert report["cache_write"] is True
    assert report["normalized_symbol_price_count"] == 30
    assert len(cache.get("prices") or {}) == 30
    assert set(cache.get("prices") or {}) == set(symbols)


def test_provider_diagnose_auth_failure_is_not_hidden(monkeypatch, tmp_path):
    rows = {f"F30SYM{i:02d}": str(23000 + i) for i in range(30)}
    _tmp_master(monkeypatch, tmp_path, rows)
    import app.dhan_market_data as dhan
    import scripts.provider_diagnose as diag

    dhan.reset_dhan_ltp_runtime_state()
    _open_market(monkeypatch)
    symbols = list(rows)
    cfg = _cfg(symbols=symbols, min_core_candle_ready_symbols=3, min_core_eligible_symbols=3)
    monkeypatch.setattr(diag, "load_config", lambda *args, **kwargs: cfg)
    monkeypatch.setattr(diag, "final_30_lock_status", lambda: {"final_30_lock_status": "LOCKED", "final_30_health": "HEALTHY", "final_30_count": 30, "final_30_symbols": symbols})
    monkeypatch.setattr(
        dhan.requests,
        "post",
        lambda *a, **k: _Response(401, {"status": "failure", "remarks": "Unauthorized"}),
    )

    report = diag.build_report(final30=True, no_secrets=True)

    assert report["direct_probe_readiness_state"] == "PROVIDER_AUTH_FAILED"
    assert report["provider_readiness_state"] == "PROVIDER_AUTH_FAILED"
    assert report["normalized_symbol_price_count"] == 0
    assert report["order_calls"] == 0


def test_data_status_does_not_preserve_stale_no_data_when_candles_recover(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.dhan_market_data as dhan

    dhan.reset_dhan_ltp_runtime_state()
    _open_market(monkeypatch)
    now = datetime(2026, 8, 6, 5, 0, tzinfo=timezone.utc)  # R20_FIXED_MARKET_TIME
    monkeypatch.setattr(dhan, "_now", lambda: now)
    symbols = ["RELIANCE", "INFY"]
    storage.write_json(
        "dhan_ltp_cache.json",
        _ltp_cache({"RELIANCE": 1200.0, "INFY": 1500.0}, event_time=now - timedelta(seconds=1), received_time=now),
    )
    storage.write_json(
        "dhan_candle_cache.json",
        {
            symbol: {
                "fetched_at": now.isoformat(),
                "interval": "5minute",
                "candles": _completed_candles(now),
            }
            for symbol in symbols
        },
    )
    storage.write_json(
        "dhan_market_snapshot.json",
        {"symbols_requested": symbols, "provider_status": "NO_DATA", "reason": "CORE_LTP_ONLY"},
    )

    out = dhan.data_status(_cfg(symbols=symbols))

    assert out["provider_status"] == "OK"
    assert out["reason"] == "CORE_DATA_READY"
    assert out["candle_count"] == 2
    assert out["data_ready_for_paper_cycle"] is True


def test_data_status_ltp_only_stays_not_ready_after_provider_status_normalization(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.dhan_market_data as dhan

    dhan.reset_dhan_ltp_runtime_state()
    _open_market(monkeypatch)
    now = datetime.now(timezone.utc)
    symbols = ["RELIANCE", "INFY"]
    storage.write_json(
        "dhan_ltp_cache.json",
        _ltp_cache({"RELIANCE": 1200.0, "INFY": 1500.0}, event_time=now - timedelta(seconds=1), received_time=now),
    )
    storage.write_json("dhan_candle_cache.json", {})
    storage.write_json(
        "dhan_market_snapshot.json",
        {"symbols_requested": symbols, "provider_status": "NO_DATA", "reason": "CORE_LTP_ONLY"},
    )

    out = dhan.data_status(_cfg(symbols=symbols))

    assert out["provider_status"] == "OK"
    assert out["reason"] == "CORE_LTP_ONLY"
    assert out["candle_count"] == 0
    assert out["data_ready_for_paper_cycle"] is False


def test_dhan_epoch_normalizes_to_aware_utc_and_correct_ist_trading_date():
    import app.dhan_market_data as dhan

    label_ist = _ist_datetime(9, 15)
    normalized = dhan._normalize_dhan_intraday_timestamp(int(label_ist.timestamp()))

    assert normalized == datetime(2026, 8, 5, 3, 45, tzinfo=timezone.utc)
    assert normalized.tzinfo is timezone.utc
    assert normalized.astimezone(IST).date().isoformat() == "2026-08-05"


def test_start_labelled_0915_candle_is_accepted_only_after_interval_completion():
    import app.dhan_market_data as dhan

    label = _ist_datetime(9, 15)
    body = _intraday_body([label])
    before, before_diag = dhan._parse_dhan_candles_with_diagnostics(
        body,
        interval="5minute",
        received_at=_ist_datetime(9, 19).astimezone(timezone.utc),
        now=_ist_datetime(9, 19).astimezone(timezone.utc),
        requested_trading_date="2026-08-05",
    )
    after, after_diag = dhan._parse_dhan_candles_with_diagnostics(
        body,
        interval="5minute",
        received_at=_ist_datetime(9, 20).astimezone(timezone.utc),
        now=_ist_datetime(9, 20).astimezone(timezone.utc),
        requested_trading_date="2026-08-05",
    )

    assert before == []
    assert before_diag["rejection_reasons"] == ["INCOMPLETE_BAR"]
    assert len(after) == 1
    assert after_diag["candle_label_semantics"] == "INTERVAL_START"
    assert after[0]["event_time"] == "2026-08-05T03:45:00+00:00"
    assert after[0]["bar_end_time"] == "2026-08-05T03:50:00+00:00"
    assert after[0]["completed_bar"] is True


def test_completed_0930_candle_is_current_day_and_fresh(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.dhan_market_data as dhan

    now = _ist_datetime(9, 36).astimezone(timezone.utc)
    monkeypatch.setattr(dhan, "_now", lambda: now)
    candles, diagnostics = dhan._parse_dhan_candles_with_diagnostics(
        _intraday_body([_ist_datetime(9, 30)]),
        interval="5minute",
        received_at=now,
        now=now,
        requested_trading_date="2026-08-05",
    )
    storage.write_json(
        "dhan_candle_cache.json",
        {"RELIANCE": {"interval": "5minute", "fetched_at": now.isoformat(), "candles": candles}},
    )

    fresh = dhan._fresh_cached_candles(["RELIANCE"], {"candle_ttl_seconds": 900})

    assert diagnostics["rejection_reasons"] == []
    assert candles[0]["trading_date"] == "2026-08-05"
    assert candles[0]["freshness_reason"] == "COMPLETED_BAR"
    assert fresh["RELIANCE"]["fresh_completed_candle"] is True


def test_http_200_accepted_candles_reach_aggregate_without_lowering_bar_gate(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.dhan_market_data as dhan

    _open_market(monkeypatch)
    now = _ist_datetime(9, 36).astimezone(timezone.utc)
    monkeypatch.setattr(dhan, "_now", lambda: now)
    body = _intraday_body([_ist_datetime(9, minute) for minute in (15, 20, 25, 30, 35)])
    monkeypatch.setattr(dhan, "_guarded_dhan_post", lambda *_args, **_kwargs: (_Response(200, body), body))

    candles = dhan.get_dhan_intraday_candles(
        ["RELIANCE", "INFY"],
        _cfg(),
        interval="5minute",
        force_refresh=True,
    )
    aggregate = dhan._market_snapshot_payload(
        ["RELIANCE", "INFY"],
        {"provider_status": "OK", "prices": {"RELIANCE": 100.0, "INFY": 101.0}},
        candles,
        _cfg(),
        persist_snapshot=False,
    )

    assert candles["candle_count"] == 2
    assert all(diag["accepted_candle_count"] == 4 for diag in candles["candle_diagnostics"].values())
    assert candles["diagnostic_accepted_symbol_count"] == candles["candle_count"]
    assert aggregate["candle_count"] == 2
    assert aggregate["accepted_candle_symbol_count"] == 2
    assert aggregate["available_candle_count"] == 0
    assert aggregate["candle_ready_count"] == 0
    assert aggregate["core_candle_ready_count"] == 0
    assert aggregate["usable_for_strategy"] is False
    assert aggregate["reason"] == "CORE_LTP_ONLY"


def test_core_symbols_with_five_completed_candles_become_ready(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.dhan_market_data as dhan

    _open_market(monkeypatch)
    now = _ist_datetime(9, 41).astimezone(timezone.utc)
    monkeypatch.setattr(dhan, "_now", lambda: now)
    body = _intraday_body([_ist_datetime(9, minute) for minute in (15, 20, 25, 30, 35, 40)])
    monkeypatch.setattr(dhan, "_guarded_dhan_post", lambda *_args, **_kwargs: (_Response(200, body), body))

    candles = dhan.get_dhan_intraday_candles(["RELIANCE", "INFY"], _cfg(), force_refresh=True)
    aggregate = dhan._market_snapshot_payload(
        ["RELIANCE", "INFY"],
        {"provider_status": "OK", "prices": {"RELIANCE": 100.0, "INFY": 101.0}},
        candles,
        _cfg(),
        persist_snapshot=False,
    )

    assert candles["candle_ready_count"] == 2
    assert aggregate["candle_ready_count"] == 2
    assert aggregate["core_candle_ready_count"] == 2
    assert aggregate["eligible_symbols_count"] == 2
    assert aggregate["reason"] == "CORE_DATA_READY"
    assert aggregate["usable_for_strategy"] is True


def test_partial_illiquid_zero_candles_are_degraded_not_global_provider_error(monkeypatch, tmp_path):
    _tmp_master(monkeypatch, tmp_path, {"RELIANCE": "1001", "INFY": "1002", "ILLIQUID": "1003"})
    import app.dhan_market_data as dhan

    _open_market(monkeypatch)
    now = _ist_datetime(9, 41).astimezone(timezone.utc)
    monkeypatch.setattr(dhan, "_now", lambda: now)
    liquid_body = _intraday_body([_ist_datetime(9, minute) for minute in (15, 20, 25, 30, 35)])
    empty_body = _intraday_body([])
    previous_candles, _diagnostics = dhan._parse_dhan_candles_with_diagnostics(
        liquid_body,
        interval="5minute",
        received_at=now,
        now=now,
        requested_trading_date="2026-08-05",
    )
    storage.write_json(
        "dhan_candle_cache.json",
        {
            "ILLIQUID": {
                "symbol": "ILLIQUID",
                "source": "DHAN_INTRADAY",
                "interval": "5minute",
                "fetched_at": now.isoformat(),
                "candles": previous_candles,
            }
        },
    )

    def fake_post(_url, _cfg_value, payload, _settings_value):
        body = empty_body if payload["securityId"] == "1003" else liquid_body
        return _Response(200, body), body

    monkeypatch.setattr(dhan, "_guarded_dhan_post", fake_post)
    cfg = _cfg(
        symbols=["RELIANCE", "INFY", "ILLIQUID"],
        min_core_candle_ready_symbols=2,
        min_core_eligible_symbols=2,
    )

    candles = dhan.get_dhan_intraday_candles(cfg.symbols, cfg, force_refresh=True)
    aggregate = dhan._market_snapshot_payload(
        cfg.symbols,
        {"provider_status": "OK", "prices": {symbol: 100.0 for symbol in cfg.symbols}},
        candles,
        cfg,
        persist_snapshot=False,
    )

    assert candles["provider_status"] == "PARTIAL"
    assert candles["provider_error_summary"] == "DHAN_CANDLES_PARTIAL"
    assert candles["provider_error_summary"] != "DHAN_CANDLE_PROVIDER_ERROR"
    assert candles["missing_symbols"] == ["ILLIQUID"]
    assert candles["candle_diagnostics"]["ILLIQUID"]["accepted_candle_count"] == 0
    assert storage.read_json("dhan_candle_cache.json", {})["ILLIQUID"]["candles"] == []
    assert aggregate["candle_ready_count"] == 2
    assert aggregate["usable_for_strategy"] is True
    assert aggregate["reason"] == "FULL_UNIVERSE_PARTIAL"


def test_previous_day_future_and_out_of_session_candles_are_rejected():
    import app.dhan_market_data as dhan

    now = _ist_datetime(9, 42).astimezone(timezone.utc)
    labels = [
        _ist_datetime(9, 30, day=4),
        _ist_datetime(9, 40),
        _ist_datetime(8, 55),
    ]
    candles, diagnostics = dhan._parse_dhan_candles_with_diagnostics(
        _intraday_body(labels),
        interval="5minute",
        received_at=now,
        now=now,
        requested_trading_date="2026-08-05",
    )

    assert candles == []
    assert set(diagnostics["rejection_reasons"]) == {
        "INCOMPLETE_BAR",
        "OUTSIDE_NSE_SESSION",
        "PREVIOUS_TRADING_DATE",
    }


def test_dhan_naive_timestamp_policy_rejects_ambiguous_wall_time():
    import app.dhan_market_data as dhan

    assert dhan.DHAN_INTRADAY_TIMESTAMP_POLICY == "EPOCH_OR_AWARE_DATETIME_AS_UTC;NAIVE_REJECTED"
    assert dhan._normalize_dhan_intraday_timestamp("2026-08-05T09:15:00") is None
    assert dhan._normalize_dhan_intraday_timestamp("2026-08-05T09:15:00+05:30") == datetime(
        2026, 8, 5, 3, 45, tzinfo=timezone.utc
    )


def test_malformed_unequal_ohlcv_arrays_and_invalid_prices_are_rejected():
    import app.dhan_market_data as dhan

    now = _ist_datetime(9, 30).astimezone(timezone.utc)
    unequal = _intraday_body([_ist_datetime(9, 15)])
    unequal["data"]["volume"] = []
    unequal_rows, unequal_diag = dhan._parse_dhan_candles_with_diagnostics(
        unequal,
        interval="5minute",
        received_at=now,
        now=now,
        requested_trading_date="2026-08-05",
    )
    invalid = _intraday_body([_ist_datetime(9, 15)])
    invalid["data"]["close"] = [float("nan")]
    invalid_rows, invalid_diag = dhan._parse_dhan_candles_with_diagnostics(
        invalid,
        interval="5minute",
        received_at=now,
        now=now,
        requested_trading_date="2026-08-05",
    )

    assert unequal_rows == []
    assert unequal_diag["arrays_aligned"] is False
    assert unequal_diag["rejection_reasons"] == ["OHLCV_ARRAY_LENGTH_MISMATCH"]
    assert invalid_rows == []
    assert invalid_diag["rejection_reasons"] == ["INVALID_OHLC"]


def test_r19_keeps_candle_and_final30_threshold_floors(monkeypatch):
    import app.dhan_market_data as dhan
    from app.trade_data_readiness import min_trade_ready_final30, required_candle_count

    monkeypatch.delenv("DHAN_CANDLE_MIN_BARS", raising=False)
    monkeypatch.delenv("MIN_TRADE_READY_CANDLE_COUNT", raising=False)
    monkeypatch.delenv("MIN_TRADE_READY_FINAL30", raising=False)

    assert dhan._settings()["candle_min_bars"] == 5
    assert required_candle_count(_cfg()) == 5
    assert min_trade_ready_final30(_cfg()) == 20
