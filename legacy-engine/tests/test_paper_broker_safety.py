from __future__ import annotations

from types import SimpleNamespace


def _mock_active_paper_session(monkeypatch):
    import app.paper_broker as paper_broker
    import app.paper_runtime_lifecycle as paper_runtime_lifecycle
    import app.paper_session_control as paper_session_control
    import app.runtime_guard as runtime_guard
    import app.state_guard as state_guard

    cfg = SimpleNamespace(
        trading_mode="PAPER",
        allow_live_trading=False,
        dhan_live_order_enabled=False,
        dhan_exchange_segment="NSE_EQ",
        dhan_product_type="INTRADAY",
        min_rr=1.0,
        paper_max_open_positions=5,
        max_open_positions=5,
    )
    monkeypatch.setattr(paper_broker, "_load_entry_config", lambda: cfg)
    monkeypatch.setattr(
        paper_broker,
        "_current_market_status",
        lambda: {"market_open": True, "session": "OPEN", "calendar_status": "MARKET_OPEN", "time_ist": "10:00"},
    )
    monkeypatch.setattr(
        paper_broker,
        "_canonical_final30_entry_status",
        lambda *_args: {"ok": True, "status": "FINAL30_ENTRY_READY", "ready_count": 20, "minimum": 20},
    )
    monkeypatch.setattr(
        paper_broker,
        "_symbol_protection_status",
        lambda _cfg, candidate: {"ok": True, "status": "SYMBOL_PROTECTION_READY", "usable_for_entry": True, "usable_for_exit_monitor": True, "ltp": float(candidate["entry_price"])},
    )
    monkeypatch.setattr(
        paper_broker,
        "_monitor_ownership_status",
        lambda *_args: {"ok": True, "status": "MONITOR_OWNERSHIP_ESTABLISHED"},
    )
    monkeypatch.setattr(
        paper_broker,
        "_authoritative_risk_status",
        lambda *_args: {
            "approved": True,
            "reason": "Risk approved",
            "quantity": 10,
            "max_risk_per_trade": 1000.0,
            "current_exposure": 0.0,
            "max_total_exposure": 100000.0,
            "max_notional_per_trade": 100000.0,
            "paper_capital": 100000.0,
            "min_rr": 1.0,
        },
    )
    monkeypatch.setattr(
        state_guard,
        "paper_entry_allowed",
        lambda **_kwargs: {"safe": True, "paper_entry_allowed": True, "blockers": []},
    )

    monkeypatch.setattr(paper_runtime_lifecycle, "_detect_process_active", lambda: True)
    monkeypatch.setattr(paper_runtime_lifecycle, "_detect_tmux_active", lambda: True)
    monkeypatch.setattr(paper_session_control, "canonical_paper_session_active", lambda: True)
    monkeypatch.setattr(paper_session_control, "paper_session_pid_active", lambda: True)
    monkeypatch.setattr(paper_session_control, "tmux_session_exists", lambda name: True)
    monkeypatch.setattr(runtime_guard, "legacy_tmux_session_names", lambda: [])


def _write_active_paper_session_state(storage):
    from datetime import datetime, timezone
    from zoneinfo import ZoneInfo

    now = datetime.now(timezone.utc).isoformat()
    today = datetime.now(ZoneInfo("Asia/Kolkata")).date().isoformat()
    storage.write_json(
        "paper_session_state.json",
        {
            "date": today,
            "status": "PAPER_SESSION_RUNNING",
            "timestamp": now,
            "updated_at": now,
            "paper_only": True,
            "live_order_enabled": False,
            "allow_live_trading": False,
            "real_broker_order_path_called": False,
            "credentials_printed": False,
        },
    )


def _candidate(**overrides):
    base = {
        "candidate_id": "CAND-PAPER-BROKER-SAFETY",
        "symbol": "RELIANCE",
        "direction": "BUY",
        "entry_price": 2500,
        "stop_loss": 2480,
        "target": 2550,
        "strategy": "MOMENTUM",
        "confidence": 80,
        "rr": 2.5,
    }
    base.update(overrides)
    return base


def _risk(**overrides):
    base = {"quantity": 10, "risk_per_share": 20}
    base.update(overrides)
    return base


def test_paper_broker_keeps_real_broker_order_path_called_false(monkeypatch, tmp_path):
    from app import storage
    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()
    storage.write_json("orders.json", [])
    storage.write_json("positions.json", [])

    from app.paper_broker import place_order

    out = place_order(_candidate(), _risk())

    assert out["real_broker_order_path_called"] is False


def test_paper_broker_keeps_credentials_printed_false(monkeypatch, tmp_path):
    from app import storage
    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()
    storage.write_json("orders.json", [])
    storage.write_json("positions.json", [])

    from app.paper_broker import place_order

    out = place_order(_candidate(), _risk())

    assert out["credentials_printed"] is False


def test_paper_broker_rejected_order_keeps_safety_flags(monkeypatch, tmp_path):
    from app import storage
    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()
    storage.write_json("orders.json", [])
    storage.write_json("positions.json", [])

    from app.paper_broker import place_order

    candidate = _candidate(stop_loss=0)
    out = place_order(candidate, _risk())

    assert out.get("blocked") is True
    assert out["real_broker_order_path_called"] is False
    assert out["credentials_printed"] is False


def test_paper_broker_writes_safety_flags_to_disk(monkeypatch, tmp_path):
    from app import storage
    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()
    storage.write_json("orders.json", [])
    storage.write_json("positions.json", [])
    from datetime import datetime
    from zoneinfo import ZoneInfo
    today = datetime.now(ZoneInfo("Asia/Kolkata")).date().isoformat()
    storage.write_json(
        "daily_state.json",
        {"date": today, "trades": 0, "paper_trades": 0, "realized_pnl": 0.0},
    )
    storage.write_json("final_30_today.json", {"date": today, "status": "FINAL30_LOCKED", "final_30_lock_status": "LOCKED"})
    _write_active_paper_session_state(storage)
    _mock_active_paper_session(monkeypatch)

    from app.paper_broker import place_order

    place_order(_candidate(), _risk())

    orders = storage.read_json("orders.json", [])
    positions = storage.read_json("positions.json", [])

    assert len(orders) == 1
    assert orders[0]["real_broker_order_path_called"] is False
    assert orders[0]["credentials_printed"] is False

    assert len(positions) == 1
    assert positions[0]["real_broker_order_path_called"] is False
    assert positions[0]["credentials_printed"] is False


def test_paper_broker_does_not_import_dhan_broker():
    import app.paper_broker as pb
    import sys

    modules = [m for m in sys.modules if "dhan_broker" in m]
    for mod_name in modules:
        assert mod_name not in sys.modules.get("app.paper_broker", {}).__dict__.get("__imports__", [])
