from __future__ import annotations

from types import SimpleNamespace

from app import storage
from app.paper_risk_summary import stale_open_intraday_positions
import scripts.paper_clear_stale as clear


def _setup(monkeypatch, tmp_path, **cfg_overrides):
    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()
    cfg = {
        "trading_mode": "PAPER",
        "dhan_live_order_enabled": False,
        "allow_live_trading": False,
    }
    cfg.update(cfg_overrides)
    monkeypatch.setattr(clear, "load_config", lambda: SimpleNamespace(**cfg))


def _seed():
    storage.write_json(
        "positions.json",
        [
            {
                "order_id": "STALE-INFY",
                "mode": "PAPER",
                "symbol": "INFY",
                "status": "OPEN",
                "direction": "SELL",
                "entry_price": 1208.7,
                "stop_loss": 1214.74,
                "target": 1196.61,
                "quantity": 82,
                "pnl": 295.2,
                "opened_at": "2026-06-04T10:00:00+05:30",
            },
            {
                "order_id": "TODAY-INFY",
                "mode": "PAPER",
                "symbol": "INFY",
                "status": "OPEN",
                "direction": "BUY",
                "opened_at": "2026-06-05T10:00:00+05:30",
            },
            {
                "order_id": "CLOSED-CONFIPET",
                "mode": "PAPER",
                "symbol": "CONFIPET",
                "status": "CLOSED",
                "direction": "SELL",
                "pnl": -3589.95,
                "closed_at": "2026-06-04T10:00:00+05:30",
            },
        ],
    )
    storage.write_json(
        "orders.json",
        [
            {"order_id": "STALE-INFY", "mode": "PAPER", "symbol": "INFY", "status": "FILLED"},
            {"order_id": "TODAY-INFY", "mode": "PAPER", "symbol": "INFY", "status": "FILLED"},
            {"order_id": "CLOSED-CONFIPET", "mode": "PAPER", "symbol": "CONFIPET", "status": "CLOSED"},
        ],
    )


def test_clear_stale_position_only_closes_matching_prior_day_paper(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    _seed()
    assert stale_open_intraday_positions("2026-06-05")["count"] == 1

    out = clear.clear_stale_paper_position(symbol="INFY", reason="PRE_MARKET_STALE_POSITION_CLEANUP", target_date="2026-06-05")

    assert out["status"] == "STALE_POSITION_CLEARED"
    assert out["stale_open_positions"]["count"] == 0
    positions = {p["order_id"]: p for p in storage.read_json("positions.json", [])}
    assert positions["STALE-INFY"]["status"] == "STALE_CLEARED"
    assert positions["STALE-INFY"]["exit_reason"] == "STALE_CLEARED"
    assert positions["STALE-INFY"]["stale_clear_accounting"] == "NON_ECONOMIC_NO_FILL_NO_PNL"
    for key in ("pnl", "gross_pnl", "net_pnl", "paper_charges", "exit_price", "exit_fill_price"):
        assert key not in positions["STALE-INFY"]
    assert positions["STALE-INFY"]["stale_clear_reason"] == "PRE_MARKET_STALE_POSITION_CLEANUP"
    assert positions["STALE-INFY"]["cleared_by"] == "operator_codex"
    assert positions["TODAY-INFY"]["status"] == "OPEN"
    assert positions["CLOSED-CONFIPET"]["status"] == "CLOSED"
    orders = {o["order_id"]: o for o in storage.read_json("orders.json", [])}
    assert orders["STALE-INFY"]["status"] == "STALE_CLEARED"
    assert orders["TODAY-INFY"]["status"] == "FILLED"
    audit = storage.read_json("audit_log.json", [])
    assert audit[-1]["event"] == "PAPER_STALE_POSITION_CLEARED"
    assert audit[-1]["real_broker_order_path_called"] is False


def test_clear_stale_refuses_unsafe_live_flags(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path, allow_live_trading=True)
    _seed()

    out = clear.clear_stale_paper_position(symbol="INFY", reason="PRE_MARKET_STALE_POSITION_CLEANUP", target_date="2026-06-05")

    assert out["status"] == "SAFETY_BLOCKER_LIVE_FLAGS"
    positions = {p["order_id"]: p for p in storage.read_json("positions.json", [])}
    assert positions["STALE-INFY"]["status"] == "OPEN"
