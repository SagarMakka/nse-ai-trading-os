from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from app import storage
from app.universe import resolve_dynamic_universe


def _cfg(**overrides):
    base = dict(symbols=["RELIANCE", "INFY"])
    base.update(overrides)
    return SimpleNamespace(**base)


def _snapshot(prices, *, received_at, event_at):
    symbols = tuple(prices)
    return {
        "timestamp": received_at.isoformat(),
        "prices": prices,
        "price_timestamps": {symbol: event_at.isoformat() for symbol in symbols},
        "price_received_timestamps": {symbol: received_at.isoformat() for symbol in symbols},
        "price_timestamp_sources": {symbol: "OFFLINE_FIXTURE_EVENT_TIME" for symbol in symbols},
        "price_timestamp_ambiguous": {symbol: False for symbol in symbols},
    }


def test_resolve_dynamic_universe_filters_non_equity_and_loads_nse_eq(monkeypatch, tmp_path):
    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()

    import app.universe as universe_mod

    master = tmp_path / "api-scrip-master.csv"
    master.write_text(
        "SEM_EXM_EXCH_ID,SEM_SEGMENT,SEM_SMST_SECURITY_ID,SEM_TRADING_SYMBOL,SEM_INSTRUMENT_NAME,SEM_TOT_TRADED_QTY\n"
        "NSE,E,1001,RELIANCE-EQ,EQUITY,5000000\n"
        "NSE,E,1002,INFY-EQ,EQUITY,4000000\n"
        "NSE,D,2001,NIFTY26JUNFUT,FUTIDX,9000000\n"
        "BSE,E,3001,SBIN-EQ,EQUITY,8000000\n"
    )
    monkeypatch.setattr(universe_mod, "MASTER_PATH", master)

    now = datetime.now(timezone.utc)
    storage.write_json(
        "market_snapshots.json",
        [_snapshot({"RELIANCE": 1450.0, "INFY": 1520.0}, received_at=now, event_at=now - timedelta(seconds=1))],
    )

    out = resolve_dynamic_universe(_cfg(), min_symbols=1, max_symbols=10)
    assert out["source"] == "NSE_EQ_DYNAMIC"
    assert "RELIANCE" in out["symbols"]
    assert "INFY" in out["symbols"]
    assert all("FUT" not in s for s in out["symbols"])


def test_resolve_dynamic_universe_uses_recent_price_if_latest_snapshot_partial(monkeypatch, tmp_path):
    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()

    import app.universe as universe_mod

    master = tmp_path / "api-scrip-master.csv"
    master.write_text(
        "SEM_EXM_EXCH_ID,SEM_SEGMENT,SEM_SMST_SECURITY_ID,SEM_TRADING_SYMBOL,SEM_INSTRUMENT_NAME,SEM_TOT_TRADED_QTY\n"
        "NSE,E,1001,RELIANCE-EQ,EQUITY,5000000\n"
        "NSE,E,1002,INFY-EQ,EQUITY,4000000\n"
    )
    monkeypatch.setattr(universe_mod, "MASTER_PATH", master)

    now = datetime.now(timezone.utc)
    storage.write_json(
        "market_snapshots.json",
        [
            _snapshot(
                {"RELIANCE": 1450.0, "INFY": 1520.0},
                received_at=now - timedelta(seconds=1),
                event_at=now - timedelta(seconds=2),
            ),
            _snapshot({"RELIANCE": 1451.0}, received_at=now, event_at=now - timedelta(seconds=1)),
        ],
    )

    out = resolve_dynamic_universe(_cfg(), min_symbols=1, max_symbols=10)
    meta = {row["symbol"]: row for row in out["meta"]}
    assert meta["INFY"]["ltp_available"] is True
    assert meta["INFY"]["ltp"] == 1520.0


def test_resolve_dynamic_universe_filters_garbage_symbols(monkeypatch, tmp_path):
    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()

    import app.universe as universe_mod

    master = tmp_path / "api-scrip-master.csv"
    master.write_text(
        "SEM_EXM_EXCH_ID,SEM_SEGMENT,SEM_SMST_SECURITY_ID,SEM_TRADING_SYMBOL,SEM_INSTRUMENT_NAME,SEM_TOT_TRADED_QTY\n"
        "NSE,E,1001,RELIANCE-EQ,EQUITY,5000000\n"
        "NSE,E,1002,123BAD-EQ,EQUITY,9000000\n"
        "NSE,E,1003,A&B-EQ,EQUITY,8000000\n"
    )
    monkeypatch.setattr(universe_mod, "MASTER_PATH", master)
    now = datetime.now(timezone.utc)
    storage.write_json(
        "market_snapshots.json",
        [_snapshot({"RELIANCE": 1450.0}, received_at=now, event_at=now - timedelta(seconds=1))],
    )
    out = resolve_dynamic_universe(_cfg(), min_symbols=1, max_symbols=10)
    assert "RELIANCE" in out["symbols"]
    assert "123BAD" not in out["symbols"]
    assert "A&B" not in out["symbols"]
