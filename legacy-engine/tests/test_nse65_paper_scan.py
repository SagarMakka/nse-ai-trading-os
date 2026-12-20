from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from app import storage


def _tmp_data(monkeypatch, tmp_path):
    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()


def _cfg(**overrides):
    base = dict(
        trading_mode="PAPER",
        allow_live_trading=False,
        dhan_live_order_enabled=False,
        dhan_exchange_segment="NSE_EQ",
        dhan_product_type="INTRADAY",
        data_provider="DHAN",
        symbols=["RELIANCE", "INFY"],
        data_warmup_core_symbols=["RELIANCE", "INFY", "HDFCBANK", "ICICIBANK", "SBIN", "TCS"],
        data_warmup_mode="CORE_FIRST",
        data_warmup_full_universe_enabled=False,
        data_warmup_max_symbols_startup=6,
        paper_scan_mode="DYNAMIC_LIQUIDITY_RANKED",
        paper_scan_use_core_only=False,
        paper_scan_min_symbols=15,
        paper_scan_max_symbols=50,
        paper_scan_full_universe_enabled=False,
        paper_scan_rate_safe=True,
        paper_scan_core_symbols=["RELIANCE", "INFY", "HDFCBANK", "ICICIBANK", "SBIN", "TCS"],
        max_trades_per_day=3,
        max_open_positions=1,
        max_daily_loss=1500.0,
        min_confidence=70,
        min_rr=1.2,
        paper_auto_approval_max_trades_per_day=3,
        paper_auto_approval_max_open_positions=1,
        paper_auto_approval_min_confidence=70,
        paper_auto_approval_min_rr=1.2,
        paper_auto_approval_allowed_strategies=[],
        paper_auto_approval_allowed_symbols=[],
        paper_auto_approval_block_if_decision_board_stale=True,
        paper_auto_approval_block_if_position_monitor_not_ready=True,
    )
    base.update(overrides)
    return SimpleNamespace(**base)


def _completed_candles(*, volume: int) -> list[dict]:
    now = datetime.now(timezone.utc)
    return [
        {
            "timestamp": (now - timedelta(minutes=5 * (5 - index))).isoformat(),
            "interval": "5minute",
            "close": 100 + index,
            "volume": volume,
        }
        for index in range(5)
    ]


def test_dynamic_paper_scan_uses_more_than_core_six(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.universe as universe

    master = tmp_path / "dhan_api_scrip_master.csv"
    rows = ["SEM_EXM_EXCH_ID,SEM_SEGMENT,SEM_SMST_SECURITY_ID,SEM_TRADING_SYMBOL,SEM_INSTRUMENT_NAME,SEM_TOT_TRADED_QTY"]
    prices = {}
    for idx in range(20):
        sym = f"STOCK{idx}"
        rows.append(f"NSE,E,{1000 + idx},{sym}-EQ,EQUITY,{5000000 - idx}")
        prices[sym] = 100.0 + idx
    master.write_text("\n".join(rows) + "\n")
    monkeypatch.setattr(universe, "MASTER_PATH", master)
    now = datetime.now(timezone.utc)
    received_at = now.isoformat()
    event_at = (now - timedelta(seconds=1)).isoformat()
    storage.write_json(
        "market_snapshots.json",
        [
            {
                "timestamp": received_at,
                "prices": prices,
                "price_timestamps": {symbol: event_at for symbol in prices},
                "price_received_timestamps": {symbol: received_at for symbol in prices},
                "price_timestamp_sources": {symbol: "OFFLINE_FIXTURE_EVENT_TIME" for symbol in prices},
                "price_timestamp_ambiguous": {symbol: False for symbol in prices},
            }
        ],
    )

    out = universe.resolve_dynamic_universe(_cfg(), min_symbols=15, max_symbols=50)
    assert out["source"] == "NSE_EQ_DYNAMIC"
    assert out["data_mode"] == "DYNAMIC_LIQUIDITY_RANKED"
    assert out["scan_status"] == "RATE_SAFE_PARTIAL_SCAN"
    assert len(out["symbols"]) >= 15
    assert len(set(out["symbols"]) - set(_cfg().paper_scan_core_symbols)) > 6


def test_quote_depth_missing_with_valid_candles_is_partial_ok(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.strategy_intelligence as si

    candles = _completed_candles(volume=10000)
    storage.write_json("dhan_candle_cache.json", {"RELIANCE": {"fetched_at": datetime.now(timezone.utc).isoformat(), "candles": candles}})
    storage.write_json("dhan_ltp_cache.json", {"quotes": {}})
    scores = si._symbol_scores(
        _cfg(),
        ["RELIANCE"],
        {"meta": [{"symbol": "RELIANCE", "ltp": 105.0, "ltp_available": True, "data_freshness_status": "FRESH", "liquidity_score": 0}]},
    )
    assert scores[0]["liquidity_status"] == "LIQUIDITY_PARTIAL_OK"
    assert scores[0]["hard_reject"] is False


def test_low_candle_volume_rejects_low_candle_volume(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.strategy_intelligence as si

    candles = _completed_candles(volume=1)
    storage.write_json("dhan_candle_cache.json", {"RELIANCE": {"fetched_at": datetime.now(timezone.utc).isoformat(), "candles": candles}})
    scores = si._symbol_scores(
        _cfg(),
        ["RELIANCE"],
        {"meta": [{"symbol": "RELIANCE", "ltp": 105.0, "ltp_available": True, "data_freshness_status": "FRESH", "liquidity_score": 5000000}]},
    )
    assert scores[0]["liquidity_status"] == "LOW_CANDLE_VOLUME"
    assert scores[0]["hard_reject"] is True


def test_dhan_quote_parser_extracts_volume_depth_and_spread():
    from app.dhan_market_data import parse_dhan_quotes

    body = {
        "data": {
            "NSE_EQ": {
                "1001": {
                    "last_price": 100.0,
                    "tradedQuantity": 12345,
                    "turnover": 1234500,
                    "depth": {"buy": [{"price": 99.95, "quantity": 500}], "sell": [{"price": 100.05, "quantity": 600}]},
                }
            }
        }
    }
    quotes = parse_dhan_quotes(body, "NSE_EQ", {"1001": "RELIANCE"})
    assert quotes["RELIANCE"]["volume"] == 12345
    assert quotes["RELIANCE"]["bid"] == 99.95
    assert quotes["RELIANCE"]["ask"] == 100.05
    assert quotes["RELIANCE"]["spread_pct"] == 0.1


def test_nse65_diagnostics_routes_and_auto_approval_dry_run(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.api_server as api
    import app.war_room_os as wr

    monkeypatch.setattr(wr, "load_config", lambda: _cfg())
    monkeypatch.setattr(api, "load_config", lambda: _cfg())
    monkeypatch.setattr(wr, "market_status", lambda: {"market_open": True, "session": "OPEN"})

    assert api.paperclip_trade_blockers().body
    assert api.paperclip_paper_readiness().body
    assert api.paperclip_strategy_diagnostics().body
    assert api.paperclip_liquidity_diagnostics().body
    assert api.paperclip_agents_pipeline_diagnostics().body
    out = wr.paper_auto_approval_start(dry_run=True)
    assert out["blocked"] is True
    assert out["reason"] in {"WAITING_FOR_CANDIDATE", "NO_TRADE: paper auto approval safety gates failed"}
