from __future__ import annotations

from types import SimpleNamespace

from app import storage


def test_live_safety_flags_remain_paper_only():
    from app.state_guard import live_safety_flags

    out = live_safety_flags(SimpleNamespace(trading_mode="PAPER", allow_live_trading=False, dhan_live_order_enabled=False))

    assert out["LIVE_NOT_ALLOWED"] is True
    assert out["live_order_enabled"] is False
    assert out["allow_live_trading"] is False
    assert out["real_broker_order_path_called"] is False
    assert out["credentials_printed"] is False
    assert out["safe"] is True


def test_live_safety_flags_unsafe_config():
    from app.state_guard import live_safety_flags

    out = live_safety_flags(SimpleNamespace(trading_mode="LIVE", allow_live_trading=True, dhan_live_order_enabled=True))

    assert out["LIVE_NOT_ALLOWED"] is False
    assert out["live_order_enabled"] is True
    assert out["allow_live_trading"] is True
    assert out["safe"] is False


def test_validate_safety_flags_safe_paper(monkeypatch, tmp_path):
    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()
    storage.write_json("positions.json", [])
    storage.write_json("orders.json", [])

    from app.state_guard import validate_safety_flags

    out = validate_safety_flags(SimpleNamespace(trading_mode="PAPER", allow_live_trading=False, dhan_live_order_enabled=False))

    assert out["safe"] is True
    assert out["blockers"] == []


def test_validate_safety_flags_unsafe_config():
    from app.state_guard import validate_safety_flags

    out = validate_safety_flags(SimpleNamespace(trading_mode="LIVE", allow_live_trading=True, dhan_live_order_enabled=True))

    assert out["safe"] is False
    assert "LIVE_NOT_ALLOWED_FALSE" in out["blockers"]
    assert "LIVE_ORDER_ENABLED_TRUE" in out["blockers"]
    assert "ALLOW_LIVE_TRADING_TRUE" in out["blockers"]


def test_validate_safety_flags_blocks_real_broker_order_path_called(monkeypatch, tmp_path):
    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()
    storage.write_json("positions.json", [{"symbol": "RELIANCE", "status": "OPEN", "real_broker_order_path_called": True}])
    storage.write_json("orders.json", [])

    from app.state_guard import validate_safety_flags

    out = validate_safety_flags(SimpleNamespace(trading_mode="PAPER", allow_live_trading=False, dhan_live_order_enabled=False))

    assert out["safe"] is False
    assert "REAL_BROKER_ORDER_PATH_CALLED_TRUE" in out["blockers"]


def test_validate_safety_flags_blocks_credentials_printed(monkeypatch, tmp_path):
    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()
    storage.write_json("positions.json", [{"symbol": "INFY", "status": "OPEN", "credentials_printed": True}])
    storage.write_json("orders.json", [])

    from app.state_guard import validate_safety_flags

    out = validate_safety_flags(SimpleNamespace(trading_mode="PAPER", allow_live_trading=False, dhan_live_order_enabled=False))

    assert out["safe"] is False
    assert "CREDENTIALS_PRINTED_TRUE" in out["blockers"]


def test_validate_safety_flags_detects_unsafe_in_orders(monkeypatch, tmp_path):
    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()
    storage.write_json("positions.json", [])
    storage.write_json("orders.json", [{"order_id": "O1", "status": "FILLED", "real_broker_order_path_called": True, "credentials_printed": True}])

    from app.state_guard import validate_safety_flags

    out = validate_safety_flags(SimpleNamespace(trading_mode="PAPER", allow_live_trading=False, dhan_live_order_enabled=False))

    assert out["safe"] is False
    assert "REAL_BROKER_ORDER_PATH_CALLED_TRUE" in out["blockers"]
    assert "CREDENTIALS_PRINTED_TRUE" in out["blockers"]


def test_safety_blockers_with_unsafe_runtime_flags(monkeypatch, tmp_path):
    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()
    storage.write_json("positions.json", [{"symbol": "TCS", "status": "OPEN", "real_broker_order_path_called": True}])
    storage.write_json("orders.json", [])

    from app.state_guard import safety_blockers

    blockers = safety_blockers(SimpleNamespace(trading_mode="PAPER", allow_live_trading=False, dhan_live_order_enabled=False))

    assert "REAL_BROKER_ORDER_PATH_CALLED_TRUE" in blockers


def test_state_guard_detects_stale_previous_day_state(monkeypatch, tmp_path):
    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()
    storage.write_json("final_30_today.json", {"date": "2026-06-04", "status": "LOCKED"})

    from app.state_guard import runtime_state_snapshot

    out = runtime_state_snapshot()

    assert "final_30_today.json" in out["stale_previous_day_state_files"]
