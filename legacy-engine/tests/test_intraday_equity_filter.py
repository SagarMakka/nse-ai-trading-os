from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from app import storage
from app.universe_buckets import intraday_equity_rejection_reasons, is_valid_intraday_equity_symbol, valid_nse_eq_symbol


def test_intraday_filter_excludes_known_non_stock_instruments():
    invalid = ["SGBJAN29IX", "SENSEXETF", "MONIFTY500", "LIQUIDETF", "MOM50", "NIFTYBEES", "BANKBEES"]
    for symbol in invalid:
        assert not valid_nse_eq_symbol(symbol), symbol
        assert intraday_equity_rejection_reasons(symbol), symbol


def test_intraday_filter_allows_clean_large_cap_symbols():
    for symbol in ["RELIANCE", "TCS", "HDFCBANK", "ICICIBANK", "SBIN", "LT"]:
        assert is_valid_intraday_equity_symbol(symbol), symbol


def test_intraday_filter_rejects_low_price_penny_candidate():
    assert intraday_equity_rejection_reasons("SPCENET", ltp=3.60, min_price=20.0) == ["PRICE_OUT_OF_RANGE"]


def test_intraday_filter_rejects_non_equity_master_rows():
    row = {
        "SEM_EXM_EXCH_ID": "NSE",
        "SEM_SEGMENT": "D",
        "SEM_INSTRUMENT_NAME": "FUTIDX",
        "SEM_SMST_SECURITY_ID": "123",
    }
    assert "NON_EQUITY_SEGMENT" in intraday_equity_rejection_reasons("NIFTY26JUNFUT", row, require_security_id=True)


def test_create_progressive_lock_filters_invalid_and_low_price_symbols(monkeypatch, tmp_path):
    import app.adaptive_universe as au

    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()

    rows = [
        {"symbol": "RELIANCE", "fresh_ltp": True, "fresh_candle": True, "current_day_validated": True, "ltp": 1430.0},
        {"symbol": "SGBJAN29IX", "fresh_ltp": True, "fresh_candle": True, "current_day_validated": True, "ltp": 6200.0},
        {"symbol": "LIQUIDETF", "fresh_ltp": True, "fresh_candle": True, "current_day_validated": True, "ltp": 1000.0},
        {"symbol": "SPCENET", "fresh_ltp": True, "fresh_candle": True, "current_day_validated": True, "ltp": 3.6},
    ]

    lock = au.create_progressive_lock(rows, paper=True)

    assert lock["symbols"] == ["RELIANCE"]
    assert lock["final_30_lock_status"] == "BLOCK_NEW_ORDERS"


def test_scanner_rejects_missing_turnover_instead_of_scoring_as_min(monkeypatch, tmp_path):
    import app.universe as universe
    import app.universe_scanner as scanner

    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()

    master = tmp_path / "dhan_api_scrip_master.csv"
    master.write_text(
        "SEM_EXM_EXCH_ID,SEM_SEGMENT,SEM_SMST_SECURITY_ID,SEM_TRADING_SYMBOL,SEM_INSTRUMENT_NAME,SEM_TOT_TRADED_QTY\n"
        "NSE,E,1001,RELIANCE-EQ,EQUITY,5000000\n"
        "NSE,E,1002,TCS-EQ,EQUITY,\n"
    )

    monkeypatch.setattr(universe, "MASTER_PATH", master)
    monkeypatch.setattr(scanner, "data_status", lambda _cfg: {"provider_status": "CACHE_FALLBACK", "provider_failure_reason": None})

    now_dt = datetime.now(timezone.utc)
    now = now_dt.isoformat()
    event_time = (now_dt - timedelta(seconds=1)).isoformat()
    symbols = ("RELIANCE", "TCS")

    storage.write_json(
        "dhan_ltp_cache.json",
        {
            "timestamp": now,
            "prices": {"RELIANCE": 1430.0, "TCS": 3900.0},
            "price_timestamps": {symbol: event_time for symbol in symbols},
            "price_received_timestamps": {symbol: now for symbol in symbols},
            "price_timestamp_sources": {symbol: "OFFLINE_FIXTURE_EVENT_TIME" for symbol in symbols},
            "price_timestamp_ambiguous": {symbol: False for symbol in symbols},
            "quotes": {
                "RELIANCE": {"turnover": 2000000, "spread_pct": 0.1},
                "TCS": {"turnover": None, "spread_pct": 0.1},
            },
        },
    )

    storage.write_json(
        "dhan_candle_cache.json",
        {
            "RELIANCE": {
                "fetched_at": now,
                "candles": [
                    {
                        "timestamp": (now_dt - timedelta(minutes=5 * (5 - index))).isoformat(),
                        "interval": "5minute",
                        "open": 100,
                        "high": 104,
                        "low": 99,
                        "close": 102,
                        "volume": 100000,
                    }
                    for index in range(5)
                ],
            },
            "TCS": {
                "fetched_at": now,
                "candles": [
                    {
                        "timestamp": (now_dt - timedelta(minutes=5 * (5 - index))).isoformat(),
                        "interval": "5minute",
                        "open": 100,
                        "high": 104,
                        "low": 99,
                        "close": 102,
                        "volume": 100000,
                    }
                    for index in range(5)
                ],
            },
        },
    )

    cfg = SimpleNamespace(
        trading_mode="PAPER",
        allow_live_trading=False,
        dhan_live_order_enabled=False,
        nse_scanner_enabled=True,
        nse_scanner_final_count=2,
        nse_scanner_stage1_max_symbols=10,
        nse_scanner_stage2_max_symbols=10,
        nse_scanner_min_price=20,
        nse_scanner_max_price=5000,
        nse_scanner_min_turnover=1000000,
        nse_scanner_max_spread_bps=40,
        nse_scanner_min_candle_count=3,
        nse_scanner_min_atr_pct=0.01,
        nse_scanner_active_windows="",
        nse_scanner_slow_window="",
        nse_scanner_no_new_entry_after="",
    )

    out = scanner.scan_universe(cfg)

    assert "RELIANCE" in out["selected_candidates"]
    assert "TCS" not in out["selected_candidates"]
    assert out["rejection_summary"].get("TURNOVER_UNAVAILABLE") == 1
