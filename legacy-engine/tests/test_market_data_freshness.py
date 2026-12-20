from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from app import storage
from app.market_context import market_context
from app.strategy_intelligence import evaluate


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
        data_provider="DEMO",
        symbols=["RELIANCE", "INFY", "TCS"],
    )
    base.update(overrides)
    return SimpleNamespace(**base)


def _master(tmp_path):
    master = tmp_path / "api-scrip-master.csv"
    master.write_text(
        "SEM_EXM_EXCH_ID,SEM_SEGMENT,SEM_SMST_SECURITY_ID,SEM_TRADING_SYMBOL,SEM_INSTRUMENT_NAME,SEM_TOT_TRADED_QTY\n"
        "NSE,E,1001,RELIANCE-EQ,EQUITY,5000000\n"
        "NSE,E,1002,INFY-EQ,EQUITY,4000000\n"
        "NSE,E,1003,TCS-EQ,EQUITY,3000000\n"
    )
    return master


def _snapshot(prices, *, event_time=None):
    received = datetime.now(timezone.utc)
    event = event_time or (received - timedelta(seconds=1))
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


def test_fresh_ltp_makes_symbols_eligible(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.universe as universe_mod
    monkeypatch.setattr(universe_mod, "MASTER_PATH", _master(tmp_path))
    storage.write_json("market_snapshots.json", [_snapshot({"RELIANCE": 100.0, "INFY": 200.0})])
    out = market_context(_cfg())
    assert out["freshness"]["fresh_symbols_count"] == 2
    assert out["freshness"]["eligible_symbols_count"] == 2
    assert out["freshness"]["missing_ltp_count"] == 1


def test_stale_ltp_is_rejected_as_stale(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.universe as universe_mod
    monkeypatch.setattr(universe_mod, "MASTER_PATH", _master(tmp_path))
    old = datetime.now(timezone.utc) - timedelta(minutes=10)
    storage.write_json("market_snapshots.json", [_snapshot({"RELIANCE": 100.0}, event_time=old)])
    out = market_context(_cfg())
    assert out["freshness"]["fresh_symbols_count"] == 0
    assert out["freshness"]["stale_symbols_count"] == 1
    assert out["freshness"]["rejection_reasons"]["stale_ltp"] == 1


def test_missing_ltp_count_is_exact(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.universe as universe_mod
    monkeypatch.setattr(universe_mod, "MASTER_PATH", _master(tmp_path))
    storage.write_json("market_snapshots.json", [_snapshot({"TCS": 300.0})])
    out = market_context(_cfg())
    assert out["freshness"]["fresh_symbols_count"] == 1
    assert out["freshness"]["missing_ltp_count"] == 2


def test_ltp_only_strategy_not_blocked_by_missing_candles(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.strategy_intelligence as si
    import app.universe as universe_mod
    monkeypatch.setattr(universe_mod, "MASTER_PATH", _master(tmp_path))
    monkeypatch.setattr(si, "load_config", lambda: _cfg())
    monkeypatch.setattr(si, "market_status", lambda: {"market_open": True, "session": "OPEN"})
    monkeypatch.setattr(si, "risk_report", lambda: {"status": "PASS"})
    storage.write_json("market_snapshots.json", [_snapshot({"RELIANCE": 100.0})])
    out = evaluate({"refresh_market_data": False})
    ltp_only_rejections = [r for r in out["selection_report"]["strategies_rejected"] if r.get("strategy_id") == "INTRADAY_MOMENTUM_CONTINUATION" and r.get("symbol") == "RELIANCE"]
    assert all(r.get("reason") != "missing_candle" for r in ltp_only_rejections)


def test_candle_required_strategy_rejects_missing_candles(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.strategy_intelligence as si
    import app.universe as universe_mod
    monkeypatch.setattr(universe_mod, "MASTER_PATH", _master(tmp_path))
    monkeypatch.setattr(si, "load_config", lambda: _cfg())
    monkeypatch.setattr(si, "market_status", lambda: {"market_open": True, "session": "OPEN"})
    monkeypatch.setattr(si, "risk_report", lambda: {"status": "PASS"})
    storage.write_json("market_snapshots.json", [_snapshot({"RELIANCE": 100.0})])
    out = evaluate({"refresh_market_data": False})
    reasons = [r.get("reason") for r in out["selection_report"]["strategies_rejected"] if r.get("strategy_id") == "RANGE_BREAKOUT" and r.get("symbol") == "RELIANCE"]
    assert "NO_CANDLES" in reasons


def test_paper_safety_flags_remain_enforced(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.strategy_intelligence as si
    monkeypatch.setattr(si, "load_config", lambda: _cfg(allow_live_trading=True))
    out = evaluate({"refresh_market_data": False})
    assert out["final_strategy_decision"] == "NO_TRADE"
    assert out["no_trade_reason"] == "NO_TRADE"
