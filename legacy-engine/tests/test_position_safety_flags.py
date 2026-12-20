from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")


def _setup(monkeypatch, tmp_path):
    from app import storage
    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()
    storage.write_json("positions.json", [])
    storage.write_json("orders.json", [])
    storage.write_json("daily_state.json", {"date": datetime.now(IST).date().isoformat(), "trades": 0, "realized_pnl": 0})
    return storage


def test_update_positions_preserves_real_broker_order_path_called_false(monkeypatch, tmp_path):
    storage = _setup(monkeypatch, tmp_path)
    symbol = "RELIANCE"

    storage.write_json("positions.json", [
        {
            "position_id": "P1", "symbol": symbol, "status": "OPEN", "direction": "BUY",
            "entry_price": 2500, "stop_loss": 2480, "target": 2550, "quantity": 10,
            "real_broker_order_path_called": False, "credentials_printed": False,
            "opened_at": datetime.now(timezone.utc).isoformat(),
        }
    ])
    storage.write_json("orders.json", [])
    storage.write_json("dhan_ltp_cache.json", {"timestamp": datetime.now(timezone.utc).isoformat(), "prices": {symbol: 2490}})

    from app.position_manager import update_positions

    update_positions({symbol: 2490})

    positions = storage.read_json("positions.json", [])
    for p in positions:
        assert p.get("real_broker_order_path_called") is False, f"Position {p.get('position_id')} has unsafe flag"


def test_update_positions_preserves_credentials_printed_false(monkeypatch, tmp_path):
    storage = _setup(monkeypatch, tmp_path)
    symbol = "INFY"

    storage.write_json("positions.json", [
        {
            "position_id": "P2", "symbol": symbol, "status": "OPEN", "direction": "SELL",
            "entry_price": 1500, "stop_loss": 1520, "target": 1480, "quantity": 10,
            "real_broker_order_path_called": False, "credentials_printed": False,
            "opened_at": datetime.now(timezone.utc).isoformat(),
        }
    ])
    storage.write_json("orders.json", [])
    storage.write_json("dhan_ltp_cache.json", {"timestamp": datetime.now(timezone.utc).isoformat(), "prices": {symbol: 1510}})

    from app.position_manager import update_positions

    update_positions({symbol: 1510})

    positions = storage.read_json("positions.json", [])
    for p in positions:
        assert p.get("credentials_printed") is False, f"Position {p.get('position_id')} has unsafe flag"


def test_update_positions_blocks_and_preserves_existing_unsafe_true_flags(monkeypatch, tmp_path):
    storage = _setup(monkeypatch, tmp_path)
    symbol = "TCS"

    storage.write_json("positions.json", [
        {
            "position_id": "P-UNSAFE", "symbol": symbol, "status": "OPEN", "direction": "BUY",
            "entry_price": 3500, "stop_loss": 3480, "target": 3550, "quantity": 10,
            "real_broker_order_path_called": True, "credentials_printed": False,
            "opened_at": datetime.now(timezone.utc).isoformat(),
        }
    ])
    storage.write_json("orders.json", [
        {
            "order_id": "O-UNSAFE", "symbol": symbol, "status": "OPEN",
            "real_broker_order_path_called": False, "credentials_printed": True,
        }
    ])
    storage.write_json("dhan_ltp_cache.json", {"timestamp": datetime.now(timezone.utc).isoformat(), "prices": {symbol: 3490}})

    from app.position_manager import update_positions

    out = update_positions({symbol: 3490})

    assert out["blocked"] is True
    assert out["status"] == "PAPER_SAFETY_FLAGS_UNSAFE"
    assert "positions[0].REAL_BROKER_ORDER_PATH_CALLED_TRUE" in out["blockers"]
    assert "orders[0].CREDENTIALS_PRINTED_TRUE" in out["blockers"]

    positions = storage.read_json("positions.json", [])
    orders = storage.read_json("orders.json", [])
    assert positions[0]["real_broker_order_path_called"] is True
    assert orders[0]["credentials_printed"] is True


def test_force_close_preserves_safety_flags(monkeypatch, tmp_path):
    storage = _setup(monkeypatch, tmp_path)
    symbol = "HDFCBANK"

    storage.write_json("positions.json", [
        {
            "position_id": "P3", "symbol": symbol, "status": "OPEN", "direction": "BUY",
            "entry_price": 1600, "stop_loss": 1580, "target": 1650, "quantity": 10,
            "mode": "PAPER", "real_broker_order_path_called": False, "credentials_printed": False,
            "opened_at": datetime.now(IST).date().isoformat() + "T09:30:00+05:30",
        }
    ])
    storage.write_json("orders.json", [])

    from app.position_manager import force_close_open_paper_positions

    result = force_close_open_paper_positions(reason="TEST_FORCE_CLOSE")

    assert result["real_broker_order_path_called"] is False
    assert result["credentials_printed"] is False

    positions = storage.read_json("positions.json", [])
    for p in positions:
        assert p.get("real_broker_order_path_called") is False
        assert p.get("credentials_printed") is False
