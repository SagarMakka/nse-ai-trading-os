from __future__ import annotations

from datetime import datetime

import pytest

from app import storage


def test_risk_daily_state_rollover_is_pure_read(monkeypatch):
    import app.risk_engine as risk

    previous = {
        "date": "2026-07-13",
        "trades": 4,
        "closed_today": 4,
        "realized_pnl": 125.0,
        "gross_realized_pnl": 140.0,
        "net_realized_pnl": 125.0,
        "paper_charges_total": 15.0,
        "halted": True,
    }
    writes: list[tuple[str, dict]] = []

    monkeypatch.setattr(risk, "_today_ist", lambda: "2026-07-14")
    monkeypatch.setattr(risk, "read_json", lambda name, default=None: dict(previous))

    def fail_write(name, payload):
        writes.append((name, payload))
        raise AssertionError("daily_state() must not mutate rollover state on read")

    monkeypatch.setattr(risk, "write_json", fail_write)

    state = risk.daily_state()

    assert writes == []
    assert state["date"] == "2026-07-14"
    assert state["trades"] == 0
    assert state["closed_today"] == 0
    assert state["gross_realized_pnl"] == 0.0
    assert state["net_realized_pnl"] == 0.0
    assert state["paper_charges_total"] == 0.0
    assert state["realized_pnl"] == 0.0
    assert state["rollover_from_date"] == "2026-07-13"
    assert state["rollover_reason"] == "TRADING_DAY_RESET_READ_PROJECTION"
    assert previous["net_realized_pnl"] == 125.0


def test_daily_start_stale_reset_is_non_economic_terminal_state(monkeypatch, tmp_path):
    monkeypatch.setattr(storage, "DATA", tmp_path)
    tmp_path.mkdir(parents=True, exist_ok=True)

    import scripts.daily_start as daily

    storage.write_json(
        "positions.json",
        [
            {
                "mode": "PAPER",
                "status": "OPEN",
                "symbol": "SBIN",
                "order_id": "paper-1",
                "opened_at": "2026-07-13T10:00:00+05:30",
            }
        ],
    )

    out = daily.reset_stale_paper_positions()
    positions = storage.read_json("positions.json", [])

    assert out["closed_stale_paper_positions"] == [
        {"symbol": "SBIN", "order_id": "paper-1"}
    ]
    assert positions[0]["status"] == "STALE_CLEARED"
    assert positions[0]["exit_reason"] == "STALE_CLEARED"
    assert positions[0]["stale_clear_accounting"] == "NON_ECONOMIC_NO_FILL_NO_PNL"
    for key in ("pnl", "gross_pnl", "net_pnl", "paper_charges", "exit_price", "exit_fill_price"):
        assert key not in positions[0]


def test_eod_reconcile_uses_current_accounting_date_and_explicit_gross_net(monkeypatch, tmp_path):
    monkeypatch.setattr(storage, "DATA", tmp_path)
    tmp_path.mkdir(parents=True, exist_ok=True)

    import scripts.eod_paper_reconcile as eod

    today = datetime.now(eod.IST).date().isoformat()
    storage.write_json(
        "orders.json",
        [
            {"mode": "PAPER", "side": "BUY", "created_at": f"{today}T09:30:00+05:30"},
            {"mode": "PAPER", "side": "SELL", "created_at": f"{today}T10:30:00+05:30"},
        ],
    )
    storage.write_json(
        "positions.json",
        [
            {
                "mode": "PAPER",
                "status": "CLOSED",
                "symbol": "OLD",
                "closed_at": "2026-07-13T15:00:00+05:30",
                "gross_pnl": 100.0,
                "net_pnl": 90.0,
                "paper_charges": 10.0,
            },
            {
                "mode": "PAPER",
                "status": "CLOSED",
                "symbol": "TODAY",
                "closed_at": f"{today}T15:00:00+05:30",
                "gross_pnl": 12.0,
                "net_pnl": 10.0,
                "paper_charges": 2.0,
            },
            {
                "mode": "PAPER",
                "status": "STALE_CLEARED",
                "symbol": "STALE",
                "closed_at": f"{today}T09:00:00+05:30",
                "exit_reason": "STALE_CLEARED",
            },
        ],
    )
    storage.write_json("daily_state.json", {"date": today, "trades": 99})

    out = eod.reconcile()

    assert out["accounting_date"] == today
    assert out["trade_pairs_closed_today"] == 1
    assert out["positions_closed_total_today"] == 1
    assert out["closed_positions_count"] == 2
    assert out["closed_positions_count_scope"] == "economic_paper_positions_all_time"
    assert out["stale_cleared_positions_today"] == 1
    assert out["gross_realized_pnl"] == 12.0
    assert out["paper_charges_total"] == 2.0
    assert out["net_realized_pnl"] == 10.0
    assert out["realized_pnl"] == 10.0
    assert out["daily_trade_count"] == 99


def test_risk_trade_count_counts_entries_not_exit_orders(monkeypatch):
    import app.risk_engine as risk

    monkeypatch.setattr(risk, "_today_ist", lambda: "2026-07-14")
    orders = [
        {"mode": "PAPER", "side": "BUY", "created_at": "2026-07-14T09:30:00+05:30"},
        {"mode": "PAPER", "side": "SELL", "created_at": "2026-07-14T10:30:00+05:30"},
        {"mode": "PAPER", "transaction_type": "EXIT", "created_at": "2026-07-14T11:30:00+05:30"},
    ]

    def fake_read_json(name, default=None):
        if name == "orders.json":
            return list(orders)
        if name == "daily_state.json":
            return {"date": "2026-07-14", "trades": 0, "paper_trades": 0}
        return default

    monkeypatch.setattr(risk, "read_json", fake_read_json)

    assert risk.paper_trades_today() == 1
