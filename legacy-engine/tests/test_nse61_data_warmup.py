from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from app import storage


def _tmp_data(monkeypatch, tmp_path):
    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()
    import app.universe as universe
    import app.instruments as instruments

    master = tmp_path / "dhan_api_scrip_master.csv"
    rows = [
        "SEM_EXM_EXCH_ID,SEM_SEGMENT,SEM_SMST_SECURITY_ID,SEM_TRADING_SYMBOL,SEM_INSTRUMENT_NAME,SEM_TOT_TRADED_QTY",
        "NSE,E,1001,RELIANCE-EQ,EQUITY,5000000",
        "NSE,E,1002,INFY-EQ,EQUITY,4000000",
        "NSE,E,1003,HDFCBANK-EQ,EQUITY,4000000",
        "NSE,E,1004,ICICIBANK-EQ,EQUITY,4000000",
        "NSE,E,1005,SBIN-EQ,EQUITY,4000000",
        "NSE,E,1006,TCS-EQ,EQUITY,4000000",
        "NSE,E,1007,NONCORE-EQ,EQUITY,4000000",
    ]
    master.write_text("\n".join(rows))
    monkeypatch.setattr(universe, "MASTER_PATH", master)
    monkeypatch.setattr(instruments, "MASTER_PATH", master)


def _cfg(**overrides):
    base = dict(
        trading_mode="PAPER",
        allow_live_trading=False,
        dhan_live_order_enabled=False,
        dhan_client_id="client",
        dhan_access_token="header.payload.signature",
        dhan_exchange_segment="NSE_EQ",
        dhan_product_type="INTRADAY",
        data_provider="DHAN",
        symbols=["RELIANCE", "INFY", "HDFCBANK", "ICICIBANK", "SBIN", "TCS"],
        data_warmup_mode="CORE_FIRST",
        data_warmup_core_symbols=["RELIANCE", "INFY", "HDFCBANK", "ICICIBANK", "SBIN", "TCS"],
        data_warmup_max_symbols_startup=6,
        data_warmup_full_universe_enabled=False,
        min_core_eligible_symbols=3,
        min_core_candle_ready_symbols=3,
        candle_interval="5minute",
    )
    base.update(overrides)
    return SimpleNamespace(**base)


def _candles():
    now = datetime.now(timezone.utc)
    return [
        {
            "timestamp": (now - timedelta(minutes=5 * (5 - index))).isoformat(),
            "interval": "5minute",
            "open": 100 + index,
            "high": 101 + index,
            "low": 99 + index,
            "close": 100 + index,
            "volume": 1000,
        }
        for index in range(5)
    ]


def _market_snapshot(symbols):
    now = datetime.now(timezone.utc)
    received_at = now.isoformat()
    event_at = (now - timedelta(seconds=1)).isoformat()
    return {
        "timestamp": received_at,
        "price_timestamp": event_at,
        "source": "DHAN_LTP",
        "prices": {symbol: 100.0 for symbol in symbols},
        "price_timestamps": {symbol: event_at for symbol in symbols},
        "price_received_timestamps": {symbol: received_at for symbol in symbols},
        "price_timestamp_sources": {symbol: "OFFLINE_FIXTURE_EVENT_TIME" for symbol in symbols},
        "price_timestamp_ambiguous": {symbol: False for symbol in symbols},
    }


def test_core_ltp_without_candles_blocks_strategy(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.market_context as mc

    cfg = _cfg()
    storage.write_json("market_snapshots.json", [_market_snapshot(cfg.symbols)])
    out = mc.market_context(cfg)
    assert out["freshness"]["core_ltp_ready_count"] == 6
    assert out["freshness"]["core_candle_ready_count"] == 0
    assert out["freshness"]["data_ready_for_strategy"] is False
    assert out["freshness"]["data_freshness_reason"] == "CORE_LTP_ONLY"


def test_core_candles_ready_allows_core_mode_with_partial_full_universe(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.market_context as mc

    cfg = _cfg(symbols=["RELIANCE", "INFY", "HDFCBANK", "ICICIBANK", "SBIN", "TCS", "NONCORE"])
    now = datetime.now(timezone.utc).isoformat()
    storage.write_json("market_snapshots.json", [_market_snapshot(cfg.symbols)])
    storage.write_json("dhan_candle_cache.json", {s: {"fetched_at": now, "candles": _candles()} for s in cfg.data_warmup_core_symbols})
    out = mc.market_context(cfg)
    assert out["freshness"]["core_candle_ready_count"] == 6
    assert out["freshness"]["data_ready_for_strategy"] is True
    assert out["freshness"]["data_freshness_reason"] in {"CORE_DATA_READY", "FULL_UNIVERSE_PARTIAL"}


def test_full_mode_missing_candles_blocks(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.market_context as mc

    cfg = _cfg(data_warmup_full_universe_enabled=True)
    now = datetime.now(timezone.utc).isoformat()
    storage.write_json("market_snapshots.json", [_market_snapshot(cfg.symbols)])
    storage.write_json("dhan_candle_cache.json", {cfg.symbols[0]: {"fetched_at": now, "candles": _candles()}})
    out = mc.market_context(cfg)
    assert out["freshness"]["data_ready_for_strategy"] is False
    assert out["freshness"]["missing_candle_count"] >= 1


def test_empty_warmup_body_uses_safe_defaults(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.api_server as api
    import app.data_provider as dp

    monkeypatch.setattr(api, "load_config", lambda: _cfg())
    monkeypatch.setattr(
        dp.DataProvider,
        "warmup_market_data",
        lambda self, symbols, max_symbols=None, dry_run=False, force=False, mode="core_only": {
            "status": "DRY_RUN" if dry_run else "CORE_DATA_READY",
            "mode": mode,
            "symbols_requested": symbols[:max_symbols],
            "force": force,
        },
    )
    out = api.paperclip_data_warmup().body.decode()
    assert "CORE_DATA_READY" in out
    assert "RELIANCE" in out


def test_agent_health_reads_inputs_without_dhan_call():
    from app.preflight import agent_health_matrix

    health = agent_health_matrix(
        {
            "blockers": [],
            "paperclip_runtime_status": "RUNTIME_OK",
            "provider_status": "PARTIAL",
            "calendar_status": "MARKET_OPEN",
            "risk_status": "PASS",
            "data_ready_for_strategy": True,
            "data_freshness_reason": "FULL_UNIVERSE_PARTIAL",
        }
    )
    assert health["status"] == "READY"
    assert any(row["status"] == "READY_FOR_CORE_SCAN" for row in health["agents"])
