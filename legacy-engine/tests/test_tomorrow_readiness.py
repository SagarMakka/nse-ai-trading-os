from __future__ import annotations

from datetime import datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from app import storage
from app.universe_discovery import FULL_SOURCE, INSUFFICIENT_SOURCE
import scripts.tomorrow_readiness as ready


def _cfg(**overrides):
    base = {
        "trading_mode": "PAPER",
        "allow_live_trading": False,
        "dhan_live_order_enabled": False,
        "dhan_exchange_segment": "NSE_EQ",
        "paper_max_open_positions": 10,
        "paper_max_trades_per_day": 10,
        "max_open_positions": 1,
        "max_trades_per_day": 3,
    }
    base.update(overrides)
    return SimpleNamespace(**base)


def _setup(monkeypatch, tmp_path, *, market_open=False):
    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()
    monkeypatch.setattr(ready, "load_config", lambda: _cfg())
    monkeypatch.setattr(ready, "_tmux_active", lambda: False)
    monkeypatch.setattr(ready, "calendar_status", lambda _segment="NSE_EQ", now=None: {"market_open": market_open, "session": "OPEN" if market_open else "CLOSED"})
    storage.write_json("war_room_paper_auto_approval.json", {"enabled": False, "status": "STOPPED"})


def _symbols():
    return [f"SYM{i:02d}" for i in range(30)]


def test_tomorrow_readiness_ready_with_valid_lock(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path, market_open=True)
    symbols = _symbols()
    storage.write_json(
        "final_30_today.json",
        {
            "date": ready.final_30_lock_status()["date"],
            "status": "LOCKED",
            "final_30_source": FULL_SOURCE,
            "source": FULL_SOURCE,
            "discovery_complete": True,
            "total_universe_count": 3595,
            "symbols_scanned": 3595,
            "final_30_count": 30,
            "final_30_symbols": symbols,
            "symbols": symbols,
            "candidates": [{"symbol": s} for s in symbols],
            "final_30_health": "HEALTHY",
        },
    )

    report = ready.build_report()
    text = ready.format_report(report)

    assert report["verdict"] == "READY_FOR_MARKET_OPEN"
    assert report["final_30"]["runtime_scan_symbols_count"] == 30
    assert "VERDICT: READY_FOR_MARKET_OPEN" in text
    assert "runtime_scan_symbols_count: 30" in text
    assert "live_order_enabled: false" in text


def test_tomorrow_readiness_blocks_missing_final30_when_market_open(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path, market_open=True)
    storage.write_json(
        "final_30_candidates.json",
        {"final_30_source": INSUFFICIENT_SOURCE, "final_30_count": 0, "symbols": [], "final_30_health": "BLOCK_NEW_ORDERS"},
    )

    report = ready.build_report()

    assert report["verdict"] == "BLOCKED_FINAL30_MISSING"
    assert report["final_30"]["final_30_lock_status"] == "MISSING"
    assert report["final_30"]["runtime_scan_symbols_count"] == 0
    assert report["safety"]["real_broker_order_path_called"] is False


def test_tomorrow_readiness_waits_for_discovery_cooldown(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path, market_open=True)
    storage.write_json(
        "market_open_discovery_progress.json",
        {
            "total_universe_count": 3595,
            "scanned_symbols_count": 1300,
            "partial_candidate_count": 27,
            "discovery_complete": False,
            "next_allowed_request_time": "2026-06-05T04:00:00+00:00",
            "last_provider_status": "MIN_REFRESH_INTERVAL_ACTIVE",
        },
    )

    report = ready.build_report()

    assert report["verdict"] == "WAIT_FOR_DISCOVERY"
    assert report["final_30"]["symbols_scanned"] == 1300
    assert "nse-market-open-validation --paper --hydrate-and-validate" in report["next_operator_action"]


def test_tomorrow_readiness_target_date_sl_breach_overrides_ready(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path, market_open=True)
    today = datetime.now(ZoneInfo("Asia/Kolkata")).date().isoformat()
    monkeypatch.setattr(ready, "_next_session_date", lambda _segment: today)
    storage.write_json(
        "positions.json",
        [
            {
                "order_id": "CONFIPET-BAD",
                "mode": "PAPER",
                "symbol": "CONFIPET",
                "status": "CLOSED",
                "direction": "SELL",
                "entry_price": 75.57,
                "stop_loss": 75.95,
                "quantity": 1315,
                "exit_price": 78.3,
                "pnl": -3589.95,
                "closed_at": f"{today}T10:00:00+05:30",
            }
        ],
    )

    report = ready.build_report()

    assert report["verdict"] == "BLOCKED_STOP_LOSS_BREACH"
    assert report["stop_loss_protection"]["blocked_new_entries_due_to_sl_breach"] is True
    assert report["stop_loss_protection"]["symbol"] == "CONFIPET"


def test_tomorrow_readiness_reports_today_breach_as_previous_session_risk(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path, market_open=True)
    today = datetime.now(ZoneInfo("Asia/Kolkata")).date().isoformat()
    tomorrow = "2999-01-02"
    monkeypatch.setattr(ready, "_next_session_date", lambda _segment: tomorrow)
    storage.write_json(
        "positions.json",
        [
            {
                "order_id": "CONFIPET-OLD",
                "mode": "PAPER",
                "symbol": "CONFIPET",
                "status": "CLOSED",
                "direction": "SELL",
                "entry_price": 75.57,
                "stop_loss": 75.95,
                "quantity": 1315,
                "exit_price": 78.3,
                "pnl": -3589.95,
                "closed_at": f"{today}T10:00:00+05:30",
            }
        ],
    )

    report = ready.build_report()

    assert report["verdict"] == "BLOCKED_FINAL30_MISSING"
    assert report["stop_loss_protection"]["blocked_new_entries_due_to_sl_breach"] is False
    assert report["previous_session_risk"]["present"] is True
    assert report["previous_session_risk"]["symbol"] == "CONFIPET"


def test_tomorrow_readiness_market_closed_safe(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path, market_open=False)

    report = ready.build_report()

    assert report["verdict"] == "READY_FOR_NEXT_SESSION_PENDING_ADAPTIVE_VALIDATION"
    assert report["morning_full_universe_discovery_required"] is False
    assert report["morning_adaptive_validation_required"] is True
    assert report["final_30_required_before_entries"] is True
    assert report["runtime_entries_blocked_until_final30_locked"] is True
    assert "nse-start -> adaptive base" in report["expected_start_flow"]


def test_tomorrow_readiness_reports_stale_open_intraday_positions(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path, market_open=False)
    monkeypatch.setattr(ready, "_next_session_date", lambda _segment: "2026-06-05")
    storage.write_json(
        "positions.json",
        [
            {
                "order_id": "STALE-INFY",
                "mode": "PAPER",
                "symbol": "INFY",
                "status": "OPEN",
                "direction": "SELL",
                "opened_at": "2026-06-04T10:00:00+05:30",
                "strategy": "INTRADAY_MOMENTUM_CONTINUATION",
            }
        ],
    )

    report = ready.build_report()
    text = ready.format_report(report)

    assert report["stale_open_positions"]["present"] is True
    assert report["stale_open_positions"]["count"] == 1
    assert report["stale_open_positions"]["positions"][0]["symbol"] == "INFY"
    assert "STALE OPEN POSITIONS" in text
    assert "count: 1" in text
