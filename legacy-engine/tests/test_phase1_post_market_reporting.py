from __future__ import annotations

from types import SimpleNamespace

from app import storage
from app.paper_risk_summary import classify_stop_loss_breach
from app.risk_engine import paper_stop_loss_breach
import scripts.eod_paper_reconcile as eod
import scripts.paper_operator as operator
import scripts.paper_watch as watch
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
        "max_daily_loss": 5000,
        "eod_force_close_paper_positions": True,
        "nse_no_new_entries_after_ist": "15:10",
        "nse_force_exit_after_ist": "15:20",
    }
    base.update(overrides)
    return SimpleNamespace(**base)


def _setup_storage(monkeypatch, tmp_path):
    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()


def test_buy_stop_loss_false_positive_imfa_case():
    out = classify_stop_loss_breach(
        {
            "symbol": "IMFA",
            "direction": "BUY",
            "entry_price": 1405.0,
            "stop_loss": 1397.97,
            "exit_price": 1401.1,
            "max_expected_loss": 499.13,
            "actual_loss": 276.9,
        }
    )

    assert out["confirmed_breach"] is False
    assert out["blocked_new_entries_due_to_sl_breach"] is False
    assert out["severity"] != "CRITICAL"
    assert out["breach_amount"] == 0.0
    assert out["slippage_breach"] is False


def test_sell_stop_loss_false_positive_within_planned_risk():
    out = classify_stop_loss_breach(
        {
            "direction": "SELL",
            "entry_price": 100.0,
            "stop_loss": 101.0,
            "exit_price": 100.8,
            "max_expected_loss": 500.0,
            "actual_loss": 250.0,
        }
    )

    assert out["confirmed_breach"] is False
    assert out["blocked_new_entries_due_to_sl_breach"] is False


def test_buy_stop_loss_real_breach_is_critical():
    out = classify_stop_loss_breach(
        {
            "direction": "BUY",
            "entry_price": 100.0,
            "stop_loss": 99.0,
            "exit_price": 98.5,
            "max_expected_loss": 500.0,
            "actual_loss": 620.0,
        }
    )

    assert out["confirmed_breach"] is True
    assert out["severity"] == "CRITICAL"
    assert out["blocked_new_entries_due_to_sl_breach"] is True


def test_stale_sl_check_reports_unconfirmed_without_independent_breach():
    out = classify_stop_loss_breach(
        {
            "direction": "BUY",
            "entry_price": 100.0,
            "stop_loss": 99.0,
            "exit_price": 99.5,
            "max_expected_loss": 500.0,
            "actual_loss": 200.0,
            "last_sl_check_source": "STALE_OR_MISSING_PRICE_SOURCE",
        }
    )

    assert out["status"] == "SL_STATUS_UNCONFIRMED_DATA_STALE"
    assert out["confirmed_breach"] is False


def test_clean_eod_ignores_stale_false_sl_projection_block(monkeypatch, tmp_path):
    _setup_storage(monkeypatch, tmp_path)
    today = eod.datetime.now(eod.IST).date().isoformat()
    monkeypatch.setattr(eod, "load_config", lambda: _cfg())
    storage.write_json("orders.json", [])
    storage.write_json(
        "positions.json",
        [
            {
                "mode": "PAPER",
                "status": "CLOSED",
                "symbol": "IMFA",
                "direction": "BUY",
                "entry_price": 1405.0,
                "stop_loss": 1397.97,
                "exit_price": 1401.1,
                "max_expected_loss": 499.13,
                "actual_loss": 276.9,
                "closed_at": f"{today}T15:20:00+05:30",
            }
        ],
    )
    storage.write_json(
        "daily_state.json",
        {
            "date": today,
            "trades": 1,
            "paper_stop_loss_breach_block": True,
            "paper_stop_loss_breach_symbol": "IMFA",
            "paper_stop_loss_breach_actual_loss": 276.9,
            "paper_stop_loss_breach_expected_loss": 499.13,
        },
    )

    out = eod.reconcile()
    breach = paper_stop_loss_breach(storage.read_json("daily_state.json", {}))

    assert out["final_verdict"] == "EOD_RECONCILED_OK"
    assert breach["blocked"] is False
    assert storage.read_json("daily_state.json", {}).get("paper_stop_loss_breach_block") is True


def test_tomorrow_readiness_distinguishes_previous_seed_from_target_lock(monkeypatch, tmp_path):
    _setup_storage(monkeypatch, tmp_path)
    monkeypatch.setattr(ready, "load_config", lambda: _cfg())
    monkeypatch.setattr(ready, "_tmux_active", lambda: False)
    monkeypatch.setattr(ready, "_next_session_date", lambda _segment: "2026-06-11")
    monkeypatch.setattr(ready, "calendar_status", lambda _segment="NSE_EQ", now=None: {"market_open": False, "session": "CLOSED"})
    monkeypatch.setattr(
        ready,
        "auto_healer_section",
        lambda: {"auto_healer_status": "ACTIVE", "health_classification": "ORANGE_WAIT_RETRY", "current_blockers": ["PROVIDER_WARMING_UP"], "day_state": "SESSION_CLOSED_CLEAN"},
    )
    storage.write_json(
        "final_30_candidates.json",
        {
            "date": "2026-06-10",
            "status": "LOCKED",
            "final_30_lock_status": "LOCKED",
            "final_30_source": "FULL_UNIVERSE_DISCOVERY",
            "final_30_count": 30,
            "final_30_symbols": [f"SYM{i}" for i in range(30)],
            "symbols": [f"SYM{i}" for i in range(30)],
        },
    )

    report = ready.build_report()

    assert report["final_30"]["previous_final30_seed_available"] is True
    assert report["final_30"]["previous_final30_seed_date"] == "2026-06-10"
    assert report["final_30"]["target_final30_locked"] is False
    assert report["morning_current_day_validation_required"] is True
    assert report["auto_healer"]["auto_healer_status"] == "PASS"
    assert "PROVIDER_WARMING_UP" not in report["auto_healer"]["current_blockers"]


def test_provider_ok_not_reported_with_provider_warming_blocker(monkeypatch, tmp_path):
    _setup_storage(monkeypatch, tmp_path)
    monkeypatch.setattr(ready, "load_config", lambda: _cfg())
    monkeypatch.setattr(ready, "_tmux_active", lambda: False)
    monkeypatch.setattr(ready, "_next_session_date", lambda _segment: "2026-06-11")
    monkeypatch.setattr(ready, "calendar_status", lambda _segment="NSE_EQ", now=None: {"market_open": False, "session": "CLOSED"})
    monkeypatch.setattr(
        ready,
        "auto_healer_section",
        lambda: {"auto_healer_status": "ACTIVE", "health_classification": "ORANGE_WAIT_RETRY", "current_blockers": ["PROVIDER_WARMING_UP"], "day_state": "SESSION_CLOSED_CLEAN"},
    )
    storage.write_json("final_30_candidates.json", {"provider_status": "OK", "final_30_count": 0, "symbols": []})

    report = ready.build_report()

    assert report["final_30"]["provider_status"] == "NOT_REQUIRED_UNTIL_MARKET_OPEN"
    assert report["final_30"]["provider_blocking_readiness"] is False
    assert not (report["verdict"] == "READY_FOR_MARKET_OPEN" and report["auto_healer"]["health_classification"] == "ORANGE_WAIT_RETRY")


def test_scanner_reporting_uses_clear_freshness_names(monkeypatch, tmp_path):
    _setup_storage(monkeypatch, tmp_path)
    monkeypatch.setattr(operator, "load_config", lambda: _cfg())
    monkeypatch.setattr(operator, "_tmux_active", lambda: False)
    monkeypatch.setattr(operator, "_legacy_tmux_sessions", lambda: [])
    monkeypatch.setattr(operator, "market_open_supervisor_active", lambda: False)
    monkeypatch.setattr(operator, "market_open_supervisor_state", lambda: {})
    monkeypatch.setattr(operator, "fast_monitor_health", lambda: {})
    monkeypatch.setattr(operator, "position_state_machine_health", lambda: {})
    monkeypatch.setattr(operator, "latest_scan", lambda: {"universe_count": 80, "fresh_ltp_count": 0, "missing_ltp_count": 6})
    monkeypatch.setattr(operator, "scan_universe", lambda cfg, cache_only=True: {"universe_count": 80, "fresh_ltp_count": 0, "missing_ltp_count": 6})
    monkeypatch.setattr(operator, "adaptive_status", lambda cfg=None: {"active_universe_count": 80, "validated_symbol_count": 0})
    monkeypatch.setattr(operator, "auto_healer_section", lambda: {})
    monkeypatch.setattr(
        operator,
        "final_30_lock_status",
        lambda: {"date": operator.datetime.now(operator.IST).date().isoformat(), "final_30_lock_status": "LOCKED", "final_30_count": 30, "final_30_symbols": [f"SYM{i}" for i in range(30)], "runtime_scan_symbols_count": 30},
    )
    monkeypatch.setattr(
        operator,
        "final_30_payload",
        lambda: {"final_30_count": 30, "symbols": [f"SYM{i}" for i in range(30)]},
    )

    out = operator.check()

    assert out["scanner"]["current_live_fresh_ltp_count"] == 0
    assert out["scanner"]["locked_final30_symbol_count"] == 30
    assert out["scanner"]["current_day_validated_symbol_count"] == 0
    assert "active_universe_fresh_count" not in out["scanner"]


def test_eod_counter_clarity(monkeypatch, tmp_path):
    _setup_storage(monkeypatch, tmp_path)
    today = eod.datetime.now(eod.IST).date().isoformat()
    monkeypatch.setattr(eod, "load_config", lambda: _cfg())
    storage.write_json(
        "orders.json",
        [
            {"mode": "PAPER", "side": "BUY", "created_at": f"{today}T10:00:00+05:30"},
            {"mode": "PAPER", "side": "SELL", "created_at": f"{today}T15:20:00+05:30"},
        ],
    )
    storage.write_json("positions.json", [{"mode": "PAPER", "status": "CLOSED", "closed_at": f"{today}T15:20:00+05:30", "pnl": 10}])
    storage.write_json("daily_state.json", {"date": today, "trades": 1, "eod_force_closed_positions_count": 1})

    out = eod.reconcile()

    assert out["orders_today"] == 2
    assert out["entry_orders_today"] == 1
    assert out["exit_orders_today"] == 1
    assert out["trade_pairs_closed_today"] == 1
    assert out["positions_force_closed_eod"] == 1


def test_paper_watch_false_sl_block_does_not_print_critical(monkeypatch, tmp_path):
    _setup_storage(monkeypatch, tmp_path)
    monkeypatch.setattr(watch, "CYCLES_FILE", tmp_path / "paper_session_cycles.jsonl")
    monkeypatch.setattr(watch, "LOG_FILE", tmp_path / "logs" / "paper_session.log")
    monkeypatch.setattr(watch, "load_config", lambda: _cfg())
    monkeypatch.setattr(watch, "_tmux_active", lambda: False)
    today = watch.datetime.now(watch.IST).date().isoformat()
    storage.write_json("daily_state.json", {"date": today, "paper_stop_loss_breach_block": True, "paper_stop_loss_breach_symbol": "IMFA"})
    storage.write_json(
        "positions.json",
        [
            {
                "mode": "PAPER",
                "status": "CLOSED",
                "symbol": "IMFA",
                "direction": "BUY",
                "entry_price": 1405.0,
                "stop_loss": 1397.97,
                "exit_price": 1401.1,
                "max_expected_loss": 499.13,
                "actual_loss": 276.9,
                "closed_at": f"{today}T15:20:00+05:30",
            }
        ],
    )

    snap = watch.build_snapshot()
    text = watch.format_dashboard(snap)

    assert snap["trades"]["blocked_new_entries_due_to_sl_breach"] is False
    assert "CRITICAL: STOP LOSS BREACH DETECTED" not in text
