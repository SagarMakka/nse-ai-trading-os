from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
import re
from types import SimpleNamespace

import pytest

from app import storage


def _cfg(**overrides):
    base = {
        "trading_mode": "PAPER",
        "allow_live_trading": False,
        "dhan_live_order_enabled": False,
        "paper_max_open_positions": 10,
        "paper_max_trades_per_day": 10,
        "max_open_positions": 1,
        "max_trades_per_day": 3,
        "eod_force_close_paper_positions": True,
        "symbols": ["RELIANCE", "INFY"],
    }
    base.update(overrides)
    return SimpleNamespace(**base)


def _setup(monkeypatch, tmp_path):
    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()
    import scripts.market_open_validation as val
    import app.auto_healer as auto_healer
    import app.recovery_playbooks as recovery_playbooks

    # Market-validation unit fixtures must never inherit host process/tmux
    # state through the auto-healer.  Exercise the healer decision contract
    # against deterministic safety facts while subprocess containment remains
    # fully enabled.
    monkeypatch.setattr(auto_healer, "safety_blockers", lambda: [])
    monkeypatch.setattr(recovery_playbooks, "safety_blockers", lambda: [])
    monkeypatch.setattr(
        val,
        "load_config",
        lambda *args, **kwargs: _cfg(symbols=[f"SIM{i}" for i in range(30)]),
    )
    monkeypatch.setattr(val, "data_status", lambda _cfg, **_kwargs: {"provider_status": "OK", "ltp_count": 30, "cache_age_seconds": 1})
    monkeypatch.setattr(
        val,
        "provider_readiness_state",
        lambda _cfg, **_kwargs: {
            "provider_readiness_state": "PROVIDER_FRESH_ENOUGH",
            "provider_status": "OK",
            "fresh_ltp_count": 30,
            "missing_ltp_count": 0,
            "stale_ltp_count": 0,
            "fresh_candle_count": 30,
            "candle_missing_count": 0,
            "stale_candle_count": 0,
            "cache_age_seconds": 1,
            "cooldown_active": False,
            "next_retry_time": None,
            "last_live_success_at": "2026-06-05T03:45:00+00:00",
            "provider_error_summary": None,
        },
    )
    monkeypatch.setattr(val, "final_30_lock_status", lambda: {"date": datetime.now(val.IST).date().isoformat(), "final_30_lock_status": "LOCKED", "final_30_count": 30, "final_30_health": "OK", "runtime_scan_symbols_count": 30})
    monkeypatch.setattr(
        val,
        "final30_trade_data_preflight",
        lambda symbols, cfg: {
            "final30_trade_data_status": "FINAL30_TRADE_DATA_READY",
            "trade_data_ready_count": 30,
            "min_trade_ready_final30": 20,
            "missing_candle_count": 0,
            "stale_candle_count": 0,
            "exact_blocker": None,
            "next_data_action": "EVALUATE_DATA_READY_SYMBOLS",
            "bad_symbols": [],
        },
    )
    monkeypatch.setattr(
        val,
        "fast_monitor_health",
        lambda market_open=True: {
            "fast_monitor_status": "OK",
            "fast_monitor_heartbeat_age_seconds": 1,
            "fast_monitor_loop_interval_seconds": 2,
            "fast_monitor_last_check_at": "2026-06-05T03:45:00+00:00",
            "monitor_blocking_new_entries": False,
            "monitor_block_reason": None,
        },
    )
    monkeypatch.setattr(
        val,
        "preflight_matrix",
        lambda include_live=False: {
            "calendar_status": "MARKET_OPEN",
            "final_preflight_status": "PAPER_PREFLIGHT_READY",
            "trading_blockers": [],
            "agent_health_summary": {"status": "READY", "ready_count": 8, "blocked_count": 0},
        },
    )
    monkeypatch.setattr(val, "paper_stop_loss_breach", lambda target_date=None: {"blocked": False})
    monkeypatch.setattr(val, "stale_open_intraday_positions", lambda target_date: {"present": False, "count": 0, "positions": []})
    monkeypatch.setattr(val, "adaptive_status", lambda _cfg: {
        "universe_mode": "ADAPTIVE_DEFAULT",
        "progressive_lock_status": "FINAL30_LOCKED",
        "validated_symbol_count": 30,
        "final30_status": "FINAL30_LOCKED",
        "exact_blocker": None,
        "base_universe_status": "READY",
        "active_universe_count": 30,
        "full_scan_used": False,
        "full_scan_allowed": False,
    })
    monkeypatch.setattr(val, "legacy_tmux_session_names", lambda: [])
    monkeypatch.setattr(val, "runtime_contradictions", lambda _data: [])
    monkeypatch.setattr(val, "runtime_conflicts", lambda: {"ownership_model": None, "legacy_processes_found": False})
    monkeypatch.setattr(val, "canonical_paper_session_active", lambda: True)
    monkeypatch.setattr(val, "duplicate_session_blocker", lambda: {"duplicate_session_blocked": False})
    monkeypatch.setattr(val, "canonical_paper_auto_approval", lambda _cfg=None, **kwargs: {"paper_auto_approval": "STOPPED", "paper_auto_approval_policy": "STOPPED", "paper_auto_approval_blocker": None, "can_place_paper_order": False, "configured": True, "enabled": False})
    monkeypatch.setattr(val, "paper_entry_allowed", lambda *a, **kw: {"safe": True, "paper_entry_allowed": True, "blockers": [], "safety_flags_safe": True, "safety_blockers": [], "paper_transaction_blocker": None, "runtime_schema_blockers": [], "runtime_contradictions": []})
    storage.write_json("war_room_paper_auto_approval.json", {"enabled": False, "status": "STOPPED"})
    storage.write_json("war_room_session.json", {"active": True, "phase": "MARKET_OPEN"})
    storage.write_json("war_room_supervisor.json", {"status": "OK"})
    return val


def _final30_hashes(root: Path) -> dict[str, str]:
    paths = [root / "final30_truth_today.json", root / "final_30_today.json"]
    if root.exists():
        paths.extend(sorted(root.glob("final_30_locked_*.json")))
    return {
        path.name: hashlib.sha256(path.read_bytes()).hexdigest()
        for path in paths
        if path.is_file()
    }


def test_market_open_validation_pass_report(monkeypatch, tmp_path):
    val = _setup(monkeypatch, tmp_path)

    out = val.build_report()
    text = val.format_report(out)

    assert out["validation_status"] == "PASS"
    assert out["new_entries_blocked"] is False
    assert out["provider_fresh_ltp_count"] == 30
    assert out["final30"]["final_30_lock_status"] == "LOCKED"
    assert out["final30"]["runtime_scan_symbols_count"] == 30
    assert out["fast_monitor"]["fast_monitor_alive"] is True
    assert out["eod_squareoff_enabled"] is True
    assert out["live_flags"]["LIVE_NOT_ALLOWED"] is True
    assert out["live_flags"]["live_order_enabled"] is False
    assert out["live_flags"]["allow_live_trading"] is False
    assert out["live_flags"]["paper_auto_approval"] == "STOPPED"
    assert "VALIDATION: PASS" in text
    assert "secret" not in text.lower()


def test_market_open_validation_uses_canonical_locked_29_ready(monkeypatch, tmp_path):
    val = _setup(monkeypatch, tmp_path)
    symbols = [f"SYM{i}" for i in range(30)]
    truth = {
        "trading_date": datetime.now(val.IST).date().isoformat(),
        "lock_status": "LOCKED",
        "trade_readiness_status": "FINAL30_TRADE_READY",
        "symbols": symbols,
        "count": 30,
        "source": "ADAPTIVE_UNIVERSE",
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "source_mode": "CURRENT_SNAPSHOT",
        "freshness_class": "CURRENT",
        "current_vs_historical": "CURRENT_TRADING_DAY_TRUTH",
        "router_ready_for_entry_count": 29,
        "router_ready_for_exit_monitor_count": 30,
        "trade_data_ready_count": 29,
        "min_trade_ready_final30": 20,
        "missing_candle_count": 1,
        "stale_candle_count": 0,
        "missing_ltp_count": 0,
        "stale_ltp_count": 0,
        "symbols_needing_hydration": [symbols[-1]],
        "symbols_needing_replacement": [],
        "bad_symbols": [{"symbol": symbols[-1], "reason": "CANDLES_MISSING", "candle_source": "NONE"}],
        "can_block_entries": False,
        "can_greenlight_entries": True,
        "next_data_action": "RUN_FINAL30_CANDLE_HYDRATION",
        "exact_blocker": None,
        "final30_trade_data_status": "FINAL30_TRADE_DATA_READY",
        "router_status": "ROUTER_PARTIAL",
        "router_next_action": "RUN_FINAL30_CANDLE_HYDRATION",
        "final_30_health": "OK",
        "runtime_scan_symbols_count": 30,
        "invariant_warnings": [],
    }
    monkeypatch.setattr(val, "reconcile_final30_truth", lambda **kwargs: truth)
    monkeypatch.setattr(val, "_hydrate_final30_provider_if_needed", lambda *args, **kwargs: None)

    out = val.build_report()
    text = val.format_report(out)

    assert out["final30"]["final_30_lock_status"] == "LOCKED"
    assert out["final30"]["trade_data_ready_count"] == 29
    assert out["final30"]["trade_readiness_status"] == "FINAL30_TRADE_READY"
    assert out["market_data_router"]["ready_for_entry_count"] == 29
    assert out["final30"]["next_data_action"] == "RUN_FINAL30_CANDLE_HYDRATION"
    assert "FINAL30_NOT_LOCKED" not in out["new_entries_block_reasons"]
    assert "FINAL30_NOT_LOCKED" not in text


def test_market_open_validation_simulate_market_open_is_safe(monkeypatch, tmp_path):
    val = _setup(monkeypatch, tmp_path)

    out = val.build_report(
        simulate_market_open=True,
        state_root=str(tmp_path / "simulation-state"),
    )
    text = val.format_report(out)

    assert out["validation_status"] == "PASS"
    assert out["simulation"] is True
    assert out["market_open"] is True
    assert out["provider_readiness_state"] == "PROVIDER_FRESH_ENOUGH"
    assert out["final30"]["final_30_lock_status"] == "LOCKED"
    assert out["live_flags"]["live_order_enabled"] is False
    assert out["live_flags"]["allow_live_trading"] is False
    assert out["real_broker_order_path_called"] is False
    assert out["credentials_printed"] is False
    assert "SIMULATED_MARKET_OPEN" in text


def test_market_open_validation_accepts_no_auto_approval_flag(monkeypatch, tmp_path, capsys):
    val = _setup(monkeypatch, tmp_path)
    monkeypatch.setattr(
        "app.paper_session_control.start_tmux_session",
        lambda *a, **kw: (_ for _ in ()).throw(AssertionError("validation must not start session")),
    )
    monkeypatch.setattr(
        "app.paper_auto_approval_state.ensure_current_day_paper_auto_approval",
        lambda *a, **kw: (_ for _ in ()).throw(AssertionError("validation must not activate approval")),
    )

    rc = val.main([
        "--paper",
        "--simulate-market-open",
        "--state-root",
        str(tmp_path / "simulation-state"),
        "--no-auto-approval",
    ])
    text = capsys.readouterr().out

    assert rc == 0
    assert "VALIDATION: PASS" in text
    assert text.count("NEXT_ACTION:") == 1
    assert "nse-start\n" not in text


def test_morning_candle_warmup_retries_are_bounded_and_do_not_consume_permit(monkeypatch, tmp_path):
    val = _setup(monkeypatch, tmp_path)
    symbols = [f"SYM{i}" for i in range(30)]
    attempts = []

    monkeypatch.setattr(val, "_morning_candle_warmup_active", lambda now=None: True)
    monkeypatch.setattr(val.time, "sleep", lambda _seconds: None)

    def fake_warmup(*_args, **_kwargs):
        attempts.append(1)
        return {
            "status": "CORE_LTP_ONLY",
            "reason": "CORE_LTP_ONLY",
            "provider_block_reason": "DHAN_CANDLE_PROVIDER_ERROR",
            "candle_count": 0,
            "required_candle_count": 3,
            "usable_for_strategy": False,
        }

    monkeypatch.setattr(val, "warmup_market_data", fake_warmup)
    cfg = _cfg(morning_candle_warmup_attempts=3, morning_candle_warmup_backoff_seconds=1)

    out = val._hydrate_final30_provider_if_needed(
        cfg,
        {"provider_readiness_state": "PROVIDER_PARTIAL_READY", "fresh_ltp_count": 30, "fresh_candle_count": 0, "candle_missing_count": 30},
        {"ltp_count": 30, "candle_count": 0, "missing_candle_count": 30},
        {"final_30_symbols": symbols, "final_30_lock_status": "LOCKED"},
        True,
    )

    assert len(attempts) == 3
    assert out["morning_candle_warmup"]["bounded"] is True
    assert out["morning_candle_warmup"]["permit_consumed"] is False
    assert out["status"] == "CORE_LTP_ONLY"


def test_final30_locked_stale_ltp_triggers_targeted_ltp_refresh(monkeypatch, tmp_path):
    val = _setup(monkeypatch, tmp_path)
    symbols = [f"SYM{i}" for i in range(30)]
    monkeypatch.setattr(
        val,
        "final_30_lock_status",
        lambda: {
            "date": datetime.now(val.IST).date().isoformat(),
            "final_30_lock_status": "LOCKED",
            "final_30_count": 30,
            "final_30_health": "OK",
            "runtime_scan_symbols_count": 30,
            "final_30_symbols": symbols,
        },
    )
    monkeypatch.setattr(
        val,
        "final30_trade_data_preflight",
        lambda _symbols, _cfg: {
            "final30_trade_data_status": "FINAL30_LOCKED_TRADE_DATA_PARTIAL",
            "final30_count": 30,
            "trade_data_ready_count": 3,
            "min_trade_ready_final30": 20,
            "missing_candle_count": 0,
            "stale_candle_count": 0,
            "stale_ltp_count": 27,
            "failure_summary": {"STALE_LTP": 27},
            "next_data_action": "RUN_FINAL30_LTP_REFRESH",
            "market_data_router": {"fresh_candle_count": 30, "stale_ltp_count": 27, "missing_candle_count": 0, "stale_candle_count": 0},
        },
    )
    calls = []

    def fake_refresh(cfg, **kwargs):
        calls.append(kwargs)
        return {
            "status": "FINAL30_LTP_REFRESH_READY",
            "final30_ltp_refresh_attempted": True,
            "requested_symbol_count": 30,
            "mapped_security_id_count": 30,
            "refreshed_ltp_count": 30,
            "stale_ltp_count_after": 0,
            "trade_ready_count_after": 30,
            "minimum_trade_ready": 20,
            "failed_symbols_sample": [],
            "next_safe_action": "EVALUATE_DATA_READY_SYMBOLS",
            "permit_consumed": False,
            "runtime_started": False,
            "after": {
                "final30_trade_data_status": "FINAL30_TRADE_DATA_READY",
                "trade_data_ready_count": 30,
                "min_trade_ready_final30": 20,
                "missing_candle_count": 0,
                "stale_candle_count": 0,
                "stale_ltp_count": 0,
                "exact_blocker": None,
                "next_data_action": "EVALUATE_DATA_READY_SYMBOLS",
                "market_data_router": {"fresh_candle_count": 30, "fresh_ltp_count": 30, "stale_ltp_count": 0},
            },
        }

    monkeypatch.setattr(val, "targeted_final30_ltp_refresh", fake_refresh)

    out = val.build_report()

    assert calls
    assert out["final30_ltp_refresh_attempted"] is True
    assert out["final30_ltp_requested_symbol_count"] == 30
    assert out["final30_ltp_refreshed_ltp_count"] == 30
    assert out["final30"]["trade_data_ready_count"] == 30
    assert out["final30_ltp_refresh"]["permit_consumed"] is False
    assert out["final30_ltp_refresh"]["runtime_started"] is False
    assert out["live_flags"]["LIVE_NOT_ALLOWED"] is True
    assert out["live_flags"]["live_order_enabled"] is False
    assert out["live_flags"]["allow_live_trading"] is False


def test_final30_targeted_ltp_refresh_insufficient_remains_blocked(monkeypatch, tmp_path):
    val = _setup(monkeypatch, tmp_path)
    symbols = [f"SYM{i}" for i in range(30)]
    monkeypatch.setattr(
        val,
        "final_30_lock_status",
        lambda: {
            "date": datetime.now(val.IST).date().isoformat(),
            "final_30_lock_status": "LOCKED",
            "final_30_count": 30,
            "final_30_health": "OK",
            "runtime_scan_symbols_count": 30,
            "final_30_symbols": symbols,
        },
    )
    monkeypatch.setattr(
        val,
        "final30_trade_data_preflight",
        lambda _symbols, _cfg: {
            "final30_trade_data_status": "FINAL30_LOCKED_TRADE_DATA_PARTIAL",
            "trade_data_ready_count": 3,
            "min_trade_ready_final30": 20,
            "missing_candle_count": 0,
            "stale_candle_count": 0,
            "stale_ltp_count": 27,
            "failure_summary": {"STALE_LTP": 27},
            "next_data_action": "RUN_FINAL30_LTP_REFRESH",
            "market_data_router": {"fresh_candle_count": 30, "stale_ltp_count": 27},
        },
    )
    monkeypatch.setattr(
        val,
        "targeted_final30_ltp_refresh",
        lambda cfg, **kwargs: {
            "status": "BLOCKED",
            "final30_ltp_refresh_attempted": True,
            "requested_symbol_count": 30,
            "mapped_security_id_count": 30,
            "refreshed_ltp_count": 3,
            "stale_ltp_count_after": 27,
            "trade_ready_count_after": 3,
            "minimum_trade_ready": 20,
            "failed_symbols_sample": symbols[:10],
            "exact_blocker": "FINAL30_LTP_REFRESH_INSUFFICIENT",
            "next_safe_action": "RUN_FINAL30_LTP_REFRESH",
            "permit_consumed": False,
            "runtime_started": False,
            "after": {
                "final30_trade_data_status": "FINAL30_LOCKED_TRADE_DATA_PARTIAL",
                "trade_data_ready_count": 3,
                "min_trade_ready_final30": 20,
                "missing_candle_count": 0,
                "stale_candle_count": 0,
                "stale_ltp_count": 27,
                "exact_blocker": "FINAL30_LTP_REFRESH_INSUFFICIENT",
                "next_data_action": "RUN_FINAL30_LTP_REFRESH",
            },
        },
    )

    out = val.build_report()

    assert out["validation_status"] == "FAIL"
    assert out["final30_ltp_refresh_attempted"] is True
    assert out["final30"]["exact_blocker"] == "FINAL30_LTP_REFRESH_INSUFFICIENT"
    assert "FINAL30_LTP_REFRESH_INSUFFICIENT" in out["new_entries_block_reasons"]
    assert out["final30_ltp_refresh"]["permit_consumed"] is False


def test_targeted_final30_ltp_refresh_reports_missing_security_ids(monkeypatch, tmp_path):
    from app import final30_hydration as hyd

    monkeypatch.setattr(storage, "DATA", tmp_path)
    symbols = [f"SYM{i}" for i in range(30)]
    monkeypatch.setattr(
        hyd,
        "final_30_lock_status",
        lambda: {"final_30_lock_status": "LOCKED", "final_30_symbols": symbols, "final_30_count": 30},
    )
    monkeypatch.setattr("app.instruments.find_security_ids", lambda _symbols: {"mapping": {symbol: str(idx) for idx, symbol in enumerate(symbols[:29])}, "missing": [symbols[-1]]})
    monkeypatch.setattr(
        hyd,
        "final30_trade_data_status",
        lambda final_symbols, cfg=None, **kwargs: {
            "final30_trade_data_status": "FINAL30_LOCKED_TRADE_DATA_PARTIAL",
            "trade_data_ready_count": 0,
            "min_trade_ready_final30": 20,
            "stale_ltp_count": 30,
        },
    )

    out = hyd.targeted_final30_ltp_refresh(_cfg())

    assert out["status"] == "BLOCKED"
    assert out["exact_blocker"] == "SECURITY_ID_MAPPING_MISSING_FINAL30"
    assert out["mapped_security_id_count"] == 29
    assert out["failed_symbols_sample"] == [symbols[-1]]
    assert out["next_safe_action"] == "HYDRATE_OR_REPLACE_SYMBOL"
    assert out["permit_consumed"] is False


def test_market_open_simulation_requires_state_root_before_config_or_state_read(monkeypatch):
    import scripts.market_open_validation as val

    monkeypatch.setattr(
        val,
        "_load_config_latest",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("config must not load")),
    )
    monkeypatch.setattr(
        val.storage,
        "read_json",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("state must not be read")),
    )

    with pytest.raises(val.storage.StateRootSafetyError, match="state root|STATE_ROOT|state_root"):
        val.build_report(simulate_market_open=True)


def test_market_open_validation_rejects_state_root_without_simulation(monkeypatch, tmp_path):
    import scripts.market_open_validation as val

    monkeypatch.setattr(
        val,
        "_load_config_latest",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("config must not load")),
    )

    with pytest.raises(val.storage.StateRootSafetyError, match="only with"):
        val.build_report(state_root=str(tmp_path / "unused-root"))
    with pytest.raises(SystemExit) as exc:
        val.main(["--state-root", str(tmp_path / "unused-root")])
    assert exc.value.code == 2


def test_market_open_simulation_rejects_auth_debug_before_diagnostic(monkeypatch, tmp_path):
    import scripts.market_open_validation as val

    monkeypatch.setattr(
        val,
        "dhan_auth_diagnostic",
        lambda **kwargs: (_ for _ in ()).throw(AssertionError("auth diagnostic must not run")),
    )

    with pytest.raises(SystemExit) as exc:
        val.main([
            "--simulate-market-open",
            "--state-root",
            str(tmp_path / "simulation"),
            "--auth-debug",
        ])

    assert exc.value.code == 2


def test_market_open_simulation_rejects_production_state_root_before_config(monkeypatch):
    import scripts.market_open_validation as val

    monkeypatch.setattr(
        val,
        "_load_config_latest",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("config must not load")),
    )

    with pytest.raises(val.storage.StateRootSafetyError, match="production|PRODUCTION|repository"):
        val.build_report(
            simulate_market_open=True,
            state_root=str(val.storage.ROOT / "data"),
        )


def test_market_open_simulation_cannot_write_production_final30_or_debit_budget(monkeypatch, tmp_path):
    from app import adaptive_universe as au
    from app import storage

    val = _setup(monkeypatch, tmp_path / "fixture-state")
    monkeypatch.setattr(au, "_master_liquid_symbols", lambda cfg=None, limit=650: [f"SIM{i}" for i in range(30)])
    monkeypatch.setattr(val, "auto_healer_section", lambda **kwargs: {"health_classification": "GREEN_READY"})
    production_data = storage.ROOT / "data"
    before = _final30_hashes(production_data)
    simulation_root = tmp_path / "explicit-simulation-state"

    out = val.build_report(
        simulate_market_open=True,
        state_root=str(simulation_root),
    )

    assert out["simulation"] is True
    assert out["live_symbols_checked_count"] == 0
    assert out["simulated_symbols_checked_count"] == 30
    assert _final30_hashes(production_data) == before
    assert (simulation_root / "active_universe_today.json").is_file()
    assert not (simulation_root / "final30_truth_today.json").exists()
    assert not (simulation_root / "final_30_today.json").exists()
    assert not list(simulation_root.glob("final_30_locked_*.json"))
    budget = json.loads((simulation_root / "api_budget_governor.json").read_text())
    assert budget["live_symbols_checked"] == 0
    assert budget["morning_live_symbols_checked"] == 0
    assert budget["dhan_calls"] == []


def test_market_open_simulation_does_not_hardcode_false_final30_readiness(monkeypatch, tmp_path):
    val = _setup(monkeypatch, tmp_path / "fixture-state")
    rows = [
        {
            "symbol": f"SIM{i}",
            "fresh_ltp": True,
            "fresh_candle": True,
            "current_day_validated": True,
        }
        for i in range(5)
    ]
    active = {
        "status": "ACTIVE_UNIVERSE_BUILT",
        "validated_symbols": rows,
        "validated_symbol_count": len(rows),
        "live_symbols_checked_count": 0,
        "simulated_symbols_checked_count": len(rows),
    }
    monkeypatch.setattr(val, "build_active_universe", lambda *args, **kwargs: active)
    monkeypatch.setattr(val, "adaptive_status", lambda cfg: active)
    monkeypatch.setattr(val, "auto_healer_section", lambda **kwargs: {})

    out = val.build_report(
        simulate_market_open=True,
        state_root=str(tmp_path / "simulation-state"),
    )

    assert out["validation_status"] == "BLOCKED"
    assert out["final30"]["final_30_lock_status"] == "BLOCK_NEW_ORDERS"
    assert out["final30"]["final_30_count"] == 5
    assert out["final30"]["runtime_scan_symbols_count"] == 0


def test_no_auto_approval_validation_skips_all_repair_paths(monkeypatch, tmp_path):
    val = _setup(monkeypatch, tmp_path)
    reconcile_calls = []
    monkeypatch.setattr(
        val,
        "reconcile_final30_truth",
        lambda **kwargs: reconcile_calls.append(kwargs) or {},
    )
    monkeypatch.setattr(
        val, "_hydrate_final30_provider_if_needed",
        lambda *a, **kw: (_ for _ in ()).throw(AssertionError("audit must not hydrate")),
    )
    monkeypatch.setattr(
        val, "build_active_universe",
        lambda *a, **kw: (_ for _ in ()).throw(AssertionError("audit must not repair universe")),
    )
    monkeypatch.setattr(
        val, "get_dhan_ltp_snapshot",
        lambda *a, **kw: (_ for _ in ()).throw(AssertionError("audit must not probe provider")),
    )

    out = val.build_report(audit_only=True)

    assert out["validation_status"] == "PASS"
    assert reconcile_calls
    assert all(call["repair"] is False for call in reconcile_calls)


def test_market_open_validation_cli_defaults_to_read_only_audit(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    import scripts.market_open_validation as val

    calls = []
    monkeypatch.setattr(
        val,
        "build_report",
        lambda **kwargs: calls.append(kwargs) or {"validation_status": "PASS"},
    )

    assert val.main(["--paper", "--json"]) == 0
    assert calls == [
        {
            "simulate_market_open": False,
            "reload_env": True,
            "audit_only": True,
            "state_root": None,
        }
    ]
    assert '"validation_status": "PASS"' in capsys.readouterr().out


def test_market_open_validation_cli_requires_explicit_hydration_mode_for_mutation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import scripts.market_open_validation as val

    calls = []
    monkeypatch.setattr(
        val,
        "build_report",
        lambda **kwargs: calls.append(kwargs) or {"validation_status": "PASS"},
    )

    assert val.main(["--paper", "--hydrate-and-validate", "--json"]) == 0
    assert calls[0]["audit_only"] is False


def test_runtime_recommendations_name_an_explicit_validation_mode() -> None:
    bare_command = re.compile(
        r"nse-market-open-validation --paper"
        r"(?! --(?:audit-only|hydrate-and-validate|no-auto-approval))"
    )
    stale = []
    for root in (Path("app"), Path("scripts")):
        for path in sorted(root.rglob("*.py")):
            if bare_command.search(path.read_text(encoding="utf-8")):
                stale.append(path.as_posix())

    assert stale == [], f"validation commands missing explicit mode: {stale}"


def test_market_open_validation_audit_passes_nonmutating_provider_status_flags(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    val = _setup(monkeypatch, tmp_path)
    status_calls = []
    readiness_calls = []

    def fake_status(_cfg, *, persist_snapshot=True, mutate_provider_state=True):
        status_calls.append((persist_snapshot, mutate_provider_state))
        return {"provider_status": "OK", "ltp_count": 30, "cache_age_seconds": 1}

    def fake_readiness(_cfg, *, mutate_provider_state=True, **_kwargs):
        readiness_calls.append(mutate_provider_state)
        return {
            "provider_readiness_state": "PROVIDER_FRESH_ENOUGH",
            "provider_status": "OK",
            "fresh_ltp_count": 30,
            "missing_ltp_count": 0,
            "stale_ltp_count": 0,
            "fresh_candle_count": 30,
            "candle_missing_count": 0,
            "stale_candle_count": 0,
            "cache_age_seconds": 1,
            "cooldown_active": False,
        }

    monkeypatch.setattr(val, "data_status", fake_status)
    monkeypatch.setattr(val, "provider_readiness_state", fake_readiness)

    out = val.build_report(audit_only=True)

    assert out["validation_status"] == "PASS"
    assert status_calls == [(False, False)]
    assert readiness_calls == [False]


def test_market_open_validation_reports_exact_final30_blocker(monkeypatch, tmp_path):
    val = _setup(monkeypatch, tmp_path)
    monkeypatch.setattr(val, "final_30_lock_status", lambda: {"final_30_lock_status": "MISSING", "final_30_count": 0, "final_30_health": "BLOCK_NEW_ORDERS", "runtime_scan_symbols_count": 0})

    out = val.build_report()

    assert out["validation_status"] == "FAIL"
    assert out["new_entries_blocked"] is True
    assert out["new_entries_block_reason"] == "FINAL30_NOT_LOCKED_BLOCK_NEW_ENTRIES"


def test_market_open_validation_attempts_reduced_recovery_when_provider_not_ready(monkeypatch, tmp_path):
    val = _setup(monkeypatch, tmp_path)
    monkeypatch.setattr(val, "auto_healer_section", lambda **_kwargs: {})
    provider_states = iter([
        {"provider_readiness_state": "PROVIDER_NOT_READY", "provider_status": "NO_DATA", "fresh_ltp_count": 0},
        {"provider_readiness_state": "PROVIDER_FRESH_ENOUGH", "provider_status": "OK", "fresh_ltp_count": 30, "fresh_candle_count": 30},
    ])
    monkeypatch.setattr(val, "provider_readiness_state", lambda _cfg, **_kwargs: next(provider_states))
    final_states = iter([
        {"final_30_lock_status": "MISSING", "final_30_count": 0, "runtime_scan_symbols_count": 0},
        {"final_30_lock_status": "LOCKED", "final_30_count": 30, "runtime_scan_symbols_count": 30},
    ])
    monkeypatch.setattr(val, "final_30_lock_status", lambda: next(final_states))
    monkeypatch.setattr(val, "calendar_status", lambda _segment: {"market_open": True, "calendar_status": "MARKET_OPEN"})
    calls = {"active": 0}
    monkeypatch.setattr(val, "build_active_universe", lambda _cfg: calls.__setitem__("active", calls["active"] + 1) or {"active_universe_warmup": {"status": "CORE_DATA_READY"}})

    out = val.build_report()

    assert calls["active"] == 1
    assert out["provider_readiness_state"] == "PROVIDER_FRESH_ENOUGH"
    assert out["final30"]["final_30_lock_status"] == "LOCKED"


def test_market_open_validation_blocks_cache_fallback(monkeypatch, tmp_path):
    val = _setup(monkeypatch, tmp_path)
    monkeypatch.setattr(val, "data_status", lambda _cfg, **_kwargs: {"provider_status": "CACHE_FALLBACK", "ltp_count": 30, "cache_age_seconds": 20})
    monkeypatch.setattr(
        val,
        "provider_readiness_state",
        lambda _cfg, **_kwargs: {
            "provider_readiness_state": "PROVIDER_STALE_CACHE_ONLY",
            "provider_status": "CACHE_FALLBACK",
            "fresh_ltp_count": 30,
            "missing_ltp_count": 0,
            "stale_ltp_count": 0,
            "fresh_candle_count": 30,
            "candle_missing_count": 0,
            "stale_candle_count": 0,
            "cooldown_active": False,
            "next_retry_time": None,
        },
    )

    out = val.build_report()
    text = val.format_report(out)

    assert out["validation_status"] == "FAIL"
    assert out["provider_readiness_state"] == "PROVIDER_STALE_CACHE_ONLY"
    assert "PROVIDER_STALE_CACHE_ONLY" in out["new_entries_block_reasons"]
    assert "provider_readiness_state: PROVIDER_STALE_CACHE_ONLY" in text


def test_market_open_validation_reports_fast_monitor_blocker(monkeypatch, tmp_path):
    val = _setup(monkeypatch, tmp_path)
    monkeypatch.setattr(
        val,
        "fast_monitor_health",
        lambda market_open=True: {
            "fast_monitor_status": "STALE",
            "fast_monitor_heartbeat_age_seconds": 12,
            "fast_monitor_loop_interval_seconds": 2,
            "fast_monitor_last_check_at": "2026-06-05T03:45:00+00:00",
            "monitor_blocking_new_entries": True,
            "monitor_block_reason": "FAST_MONITOR_STALE_BLOCK_NEW_ENTRIES",
        },
    )

    out = val.build_report()

    assert out["validation_status"] == "FAIL"
    assert "FAST_MONITOR_STALE_BLOCK_NEW_ENTRIES" in out["new_entries_block_reasons"]
    assert out["fast_monitor"]["fast_monitor_alive"] is False


def test_market_open_validation_monitor_down_with_open_position_still_blocks(monkeypatch, tmp_path):
    val = _setup(monkeypatch, tmp_path)
    storage.write_json("positions.json", [{"mode": "PAPER", "status": "OPEN", "symbol": "INFY"}])
    monkeypatch.setattr(val, "_open_positions_count", lambda: 1)
    monkeypatch.setattr(
        val,
        "fast_monitor_health",
        lambda market_open=True: {
            "fast_monitor_status": "STALE",
            "fast_monitor_heartbeat_age_seconds": 12,
            "fast_monitor_loop_interval_seconds": 2,
            "fast_monitor_last_check_at": "2026-06-05T03:45:00+00:00",
            "monitor_blocking_new_entries": True,
            "monitor_block_reason": "FAST_MONITOR_STALE_BLOCK_NEW_ENTRIES",
        },
    )

    out = val.build_report()

    assert out["validation_status"] == "FAIL"
    assert "FAST_MONITOR_STALE_BLOCK_NEW_ENTRIES" in out["new_entries_block_reasons"]
    assert out["open_positions_count"] == 1


def test_market_open_validation_keeps_live_flags_blocked(monkeypatch, tmp_path):
    val = _setup(monkeypatch, tmp_path)
    monkeypatch.setattr(val, "load_config", lambda *args, **kwargs: _cfg(allow_live_trading=True))

    out = val.build_report()

    assert out["validation_status"] == "FAIL"
    assert out["new_entries_block_reason"] == "PAPER_SAFETY_FLAGS_UNSAFE"
    assert out["live_flags"]["allow_live_trading"] is True
    assert out["live_flags"]["real_broker_order_path_called"] is False
    assert out["live_flags"]["credentials_printed"] is False



def test_market_open_validation_blocks_partial_ready_for_new_entries(monkeypatch, tmp_path):
    val = _setup(monkeypatch, tmp_path)
    monkeypatch.setattr(
        val,
        "provider_readiness_state",
        lambda _cfg, **_kwargs: {
            "provider_readiness_state": "PROVIDER_PARTIAL_READY",
            "provider_status": "OK",
            "fresh_ltp_count": 30,
            "missing_ltp_count": 0,
            "stale_ltp_count": 0,
            "fresh_candle_count": 10,
            "candle_missing_count": 20,
            "stale_candle_count": 0,
            "cache_age_seconds": 1,
            "cooldown_active": False,
            "next_retry_time": None,
            "provider_error_summary": "PARTIAL_DATA_VALIDATION_ONLY",
        },
    )

    out = val.build_report()

    assert out["provider_validation_usable"] is True
    assert out["provider_trading_ready"] is False
    assert out["validation_status"] == "FAIL"
    assert out["new_entries_blocked"] is True
    assert "PROVIDER_PARTIAL_READY" in out["new_entries_block_reasons"]


def test_market_open_validation_does_not_run_final30_recovery_on_auth_failed(monkeypatch, tmp_path):
    val = _setup(monkeypatch, tmp_path)
    monkeypatch.setattr(
        val,
        "provider_readiness_state",
        lambda _cfg, **_kwargs: {
            "provider_readiness_state": "PROVIDER_AUTH_FAILED",
            "provider_status": "DHAN_TOKEN_UNAUTHORIZED",
            "fresh_ltp_count": 0,
            "fresh_candle_count": 0,
            "cooldown_active": True,
            "provider_error_summary": "AUTH_FAILED",
        },
    )
    monkeypatch.setattr(val, "final_30_lock_status", lambda: {"final_30_lock_status": "MISSING", "final_30_count": 0, "runtime_scan_symbols_count": 0})
    monkeypatch.setattr(val, "calendar_status", lambda _segment: {"market_open": True, "calendar_status": "MARKET_OPEN"})
    calls = {"active": 0}
    monkeypatch.setattr(val, "build_active_universe", lambda _cfg: calls.__setitem__("active", calls["active"] + 1) or {})

    out = val.build_report()

    assert calls["active"] == 0
    assert out["provider_readiness_state"] == "PROVIDER_AUTH_FAILED"
    assert out["final30"]["final_30_lock_status"] == "MISSING"


def test_market_open_validation_fresh_ltp_auth_success_does_not_block_as_auth_failed(monkeypatch, tmp_path):
    val = _setup(monkeypatch, tmp_path)
    monkeypatch.setattr(
        val,
        "provider_readiness_state",
        lambda _cfg, **_kwargs: {
            "provider_readiness_state": "PROVIDER_PARTIAL_READY",
            "provider_status": "OK",
            "fresh_ltp_count": 1,
            "missing_ltp_count": 1,
            "stale_ltp_count": 0,
            "fresh_candle_count": 0,
            "candle_missing_count": 2,
            "stale_candle_count": 0,
            "cache_age_seconds": 1,
            "cooldown_active": False,
            "next_retry_time": None,
            "last_live_success_at": "2026-06-18T03:45:00+00:00",
            "provider_error_summary": "DHAN_CANDLE_PROVIDER_ERROR",
        },
    )

    out = val.build_report()

    assert out["provider_status"] == "OK"
    assert out["provider_readiness_state"] == "PROVIDER_PARTIAL_READY"
    assert out["provider_validation_usable"] is True
    assert out["new_entries_block_reason"] != "PROVIDER_AUTH_FAILED"
    assert "PROVIDER_AUTH_FAILED" not in out["new_entries_block_reasons"]


def test_market_open_validation_rechecks_auth_failure_before_final30(monkeypatch, tmp_path):
    val = _setup(monkeypatch, tmp_path)
    provider_states = iter([
        {
            "provider_readiness_state": "PROVIDER_AUTH_FAILED",
            "provider_status": "DHAN_TOKEN_UNAUTHORIZED",
            "fresh_ltp_count": 0,
            "fresh_candle_count": 0,
            "cooldown_active": False,
            "provider_error_summary": "AUTH_FAILED",
        },
        {
            "provider_readiness_state": "PROVIDER_AUTH_FAILED",
            "provider_status": "DHAN_TOKEN_UNAUTHORIZED",
            "fresh_ltp_count": 0,
            "fresh_candle_count": 0,
            "cooldown_active": True,
            "provider_error_summary": "AUTH_FAILED",
        },
    ])
    monkeypatch.setattr(val, "provider_readiness_state", lambda _cfg, **_kwargs: next(provider_states))
    monkeypatch.setattr(val, "final_30_lock_status", lambda: {"final_30_lock_status": "MISSING", "final_30_count": 0, "runtime_scan_symbols_count": 0})
    monkeypatch.setattr(val, "calendar_status", lambda _segment: {"market_open": True, "calendar_status": "MARKET_OPEN"})
    calls = {"auth_probe": 0, "active": 0}
    monkeypatch.setattr(val, "get_dhan_ltp_snapshot", lambda symbols, cfg, force_refresh=False: calls.__setitem__("auth_probe", calls["auth_probe"] + 1) or {})
    monkeypatch.setattr(val, "build_active_universe", lambda _cfg: calls.__setitem__("active", calls["active"] + 1) or {})

    out = val.build_report()

    assert calls["auth_probe"] == 1
    assert calls["active"] == 0
    assert out["provider_readiness_state"] == "PROVIDER_AUTH_FAILED"


def test_paper_auto_approval_stopped_reason_not_final30_when_lock_is_ready(monkeypatch, tmp_path):
    from app.paper_auto_approval_state import canonical_paper_auto_approval

    val = _setup(monkeypatch, tmp_path)
    today = val.datetime.now(val.IST).date().isoformat()

    out = canonical_paper_auto_approval(
        _cfg(),
        state={"enabled": False, "status": "STOPPED", "date": today, "reason": "FINAL30_NOT_LOCKED"},
        today=today,
    )

    assert out["paper_auto_approval"] == "STOPPED"
    assert out["paper_auto_approval_blocker"] is None
    assert out["paper_auto_approval_reason"] == "PAPER_AUTO_APPROVAL_STOPPED"


def test_market_open_validation_hydrates_locked_final30_when_provider_cache_missing(monkeypatch, tmp_path):
    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()
    import app.dhan_market_data as dhan
    import app.instruments as instruments
    import app.universe as universe
    import scripts.market_open_validation as val

    symbols = [f"F30SYM{i:02d}" for i in range(30)]
    ids = {symbol: str(20000 + i) for i, symbol in enumerate(symbols)}
    master = tmp_path / "dhan_api_scrip_master.csv"
    master.write_text(
        "SEM_EXM_EXCH_ID,SEM_SEGMENT,SEM_SMST_SECURITY_ID,SEM_TRADING_SYMBOL,SEM_INSTRUMENT_NAME,SEM_TOT_TRADED_QTY\n"
        + "\n".join(f"NSE,E,{sec},{symbol}-EQ,EQUITY,100000" for symbol, sec in ids.items())
        + "\n"
    )
    monkeypatch.setattr(instruments, "MASTER_PATH", master)
    monkeypatch.setattr(universe, "MASTER_PATH", master)
    dhan.reset_dhan_ltp_runtime_state()
    cfg = _cfg(
        dhan_client_id="client",
        dhan_access_token="header.payload.signature",
        dhan_exchange_segment="NSE_EQ",
        symbols=symbols[:3],
        min_core_candle_ready_symbols=3,
        min_core_eligible_symbols=3,
    )
    now = datetime(2026, 8, 6, 5, 0, tzinfo=timezone.utc)  # R20_FIXED_MARKET_TIME
    monkeypatch.setattr(dhan, "_now", lambda: now)
    storage.write_json(
        "dhan_candle_cache.json",
        {
            symbol: {
                "fetched_at": now.isoformat(),
                "interval": "5minute",
                "candles": [
                    {
                        "timestamp": (now - timedelta(minutes=6 + (offset * 5))).isoformat(),
                        "interval": "5minute",
                        "open": 1,
                        "high": 2,
                        "low": 1,
                        "close": 1,
                        "volume": 1000,
                    }
                    for offset in range(5)
                ],
            }
            for symbol in symbols
        },
    )
    monkeypatch.setattr(val, "load_config", lambda *args, **kwargs: cfg)
    monkeypatch.setattr(val, "calendar_status", lambda _segment="NSE_EQ": {"market_open": True, "market_session_status": "MARKET_OPEN", "calendar_status": "MARKET_OPEN"})
    monkeypatch.setattr(dhan, "calendar_status", lambda _segment="NSE_EQ": {"market_open": True, "market_session_status": "MARKET_OPEN", "calendar_status": "MARKET_OPEN"})
    monkeypatch.setattr(val, "preflight_matrix", lambda include_live=False: {"calendar_status": "MARKET_OPEN", "final_preflight_status": "PAPER_PREFLIGHT_READY", "trading_blockers": [], "agent_health_summary": {"status": "READY"}})
    monkeypatch.setattr(val, "final_30_lock_status", lambda: {"final_30_lock_status": "LOCKED", "final_30_count": 30, "final_30_health": "HEALTHY", "runtime_scan_symbols_count": 30, "final_30_symbols": symbols})
    monkeypatch.setattr(val, "fast_monitor_health", lambda market_open=True: {"fast_monitor_status": "OK", "monitor_blocking_new_entries": False})
    monkeypatch.setattr(val, "stale_open_intraday_positions", lambda target_date: {"present": False, "count": 0, "positions": []})
    monkeypatch.setattr(val, "paper_stop_loss_breach", lambda target_date=None: {"blocked": False})
    monkeypatch.setattr(val, "adaptive_status", lambda _cfg: {"progressive_lock_status": "FINAL30_LOCKED", "validated_symbol_count": 30})
    monkeypatch.setattr(val, "legacy_tmux_session_names", lambda: [])
    monkeypatch.setattr(val, "canonical_paper_session_active", lambda: True)
    monkeypatch.setattr(val, "duplicate_session_blocker", lambda: {"duplicate_session_blocked": False})
    monkeypatch.setattr(val, "runtime_conflicts", lambda: {"ownership_model": None, "legacy_processes_found": []})
    monkeypatch.setattr(val, "paper_entry_allowed", lambda *a, **kw: {"safe": True, "blockers": [], "runtime_contradictions": []})
    monkeypatch.setattr(val, "canonical_paper_auto_approval", lambda _cfg=None, **kwargs: {"paper_auto_approval_policy": "STOPPED", "paper_auto_approval_blocker": None, "can_place_paper_order": False})
    monkeypatch.setattr(val, "auto_healer_section", lambda telemetry=None, **kwargs: {"current_blockers": []})
    monkeypatch.setattr(dhan, "get_dhan_intraday_candles", lambda requested, cfg, **kwargs: {"provider_status": "USING_FRESH_CACHE", "symbols_returned": list(requested), "candles": {s: [{"close": 1, "volume": 1000}] * 5 for s in requested}, "candle_count": len(requested), "missing_symbols": []})
    monkeypatch.setattr(
        dhan.requests,
        "post",
        lambda *a, **k: type(
            "Resp",
            (),
            {
                "status_code": 200,
                "json": lambda self: {
                    "status": "success",
                    "data": {
                        "NSE_EQ": {
                            sec: {
                                "last_price": 100 + i,
                                "last_trade_time": (now - timedelta(seconds=1)).isoformat(),
                            }
                            for i, sec in enumerate(ids.values())
                        }
                    },
                },
                "raise_for_status": lambda self: None,
            },
        )(),
    )

    out = val.build_report()
    cache = storage.read_json("dhan_ltp_cache.json", {})
    snapshot = storage.read_json("dhan_market_snapshot.json", {})

    assert out["provider_status"] == "OK"
    assert out["provider_readiness_state"] == "CORE_DATA_READY"
    assert out["provider_fresh_ltp_count"] == 30
    assert out["provider_missing_ltp_count"] == 0
    assert out["provider_error_summary"] not in {"NO_USABLE_DATA", "CACHE_FALLBACK"}
    assert "CONTRADICTION_FINAL30_LOCKED_WITHOUT_PROVIDER" not in out["paper_entry_allowed"]["runtime_contradictions"]
    assert len(cache.get("prices") or {}) == 30
    assert snapshot["ltp_count"] == 30
    assert snapshot["missing_ltp"] == []
    assert out["real_broker_order_path_called"] is False
    assert out["credentials_printed"] is False


def test_market_open_validation_true_duplicate_session_blocks(monkeypatch, tmp_path):
    val = _setup(monkeypatch, tmp_path)
    monkeypatch.setattr(val, "duplicate_session_blocker", lambda: {"duplicate_session_blocked": True, "reason": "DUPLICATE_PAPER_SESSION_LOOP_PROCESSES"})

    out = val.build_report()

    assert out["validation_status"] == "FAIL"
    assert out["new_entries_blocked"] is True
    assert "DUPLICATE_PAPER_SESSION_BLOCKED" in out["new_entries_block_reasons"]


def test_market_open_validation_true_sl_breach_still_blocks(monkeypatch, tmp_path):
    val = _setup(monkeypatch, tmp_path)
    monkeypatch.setattr(val, "paper_stop_loss_breach", lambda target_date=None: {"blocked": True, "reason": "PAPER_STOP_LOSS_LOSS_EXCEEDED_PLANNED_RISK"})

    out = val.build_report()

    assert out["validation_status"] == "FAIL"
    assert out["sl_breach_active"] is True
    assert "PAPER_STOP_LOSS_LOSS_EXCEEDED_PLANNED_RISK" in out["new_entries_block_reasons"]


def test_market_open_validation_recomputes_provider_blockers_after_final30_hydration(monkeypatch, tmp_path):
    val = _setup(monkeypatch, tmp_path)
    symbols = [f"F30SYM{i:02d}" for i in range(30)]
    states = iter([
        {"provider_readiness_state": "PROVIDER_NOT_READY", "provider_status": "NO_DATA", "fresh_ltp_count": 0, "fresh_candle_count": 0},
        {
            "provider_readiness_state": "CORE_DATA_READY",
            "provider_status": "OK",
            "fresh_ltp_count": 30,
            "missing_ltp_count": 0,
            "stale_ltp_count": 0,
            "fresh_candle_count": 30,
            "candle_missing_count": 0,
            "stale_candle_count": 0,
            "provider_error_summary": None,
        },
    ])
    monkeypatch.setattr(val, "provider_readiness_state", lambda _cfg, symbols=None, **_kwargs: next(states))
    monkeypatch.setattr(val, "data_status", lambda _cfg, **_kwargs: {"provider_status": "CACHE_FALLBACK", "ltp_count": 0, "cache_age_seconds": 999})
    monkeypatch.setattr(val, "final_30_lock_status", lambda: {"final_30_lock_status": "LOCKED", "final_30_count": 30, "final_30_health": "HEALTHY", "runtime_scan_symbols_count": 30, "final_30_symbols": symbols})
    monkeypatch.setattr(val, "warmup_market_data", lambda requested, cfg, **kwargs: {"status": "CORE_DATA_READY", "ltp_count": len(requested)})
    monkeypatch.setattr(val, "preflight_matrix", lambda include_live=False: {
        "calendar_status": "MARKET_OPEN",
        "final_preflight_status": "PAPER_PREFLIGHT_BLOCKED",
        "trading_blockers": ["PROVIDER_NOT_READY", "CACHE_FALLBACK"],
        "agent_health_summary": {"status": "READY", "ready_count": 8, "blocked_count": 0},
    })

    out = val.build_report()

    assert out["provider_readiness_state"] == "CORE_DATA_READY"
    assert out["validation_status"] == "PASS"
    assert out["final30"]["final_30_symbols"] == symbols
    assert "PROVIDER_NOT_READY" not in out["new_entries_block_reasons"]
    assert "CACHE_FALLBACK" not in out["new_entries_block_reasons"]


def test_market_open_validation_api_tmux_runtime_not_legacy_blocker(monkeypatch, tmp_path):
    val = _setup(monkeypatch, tmp_path)
    monkeypatch.setattr(val, "legacy_tmux_session_names", lambda: [])
    monkeypatch.setattr(val, "runtime_conflicts", lambda: {
        "ownership_model": None,
        "api_runtime_sessions": ["tradingengine"],
        "legacy_processes_found": [],
        "conflict_detected": False,
    })

    out = val.build_report()

    assert out["validation_status"] == "PASS"
    assert "LEGACY_RUNTIME_CONFLICT_DETECTED" not in out["new_entries_block_reasons"]
    assert "DUPLICATE_PAPER_SESSION_BLOCKED" not in out["new_entries_block_reasons"]


def test_market_open_validation_stopped_session_zero_positions_is_next_action_not_blocker(monkeypatch, tmp_path):
    val = _setup(monkeypatch, tmp_path)
    monkeypatch.setattr(val, "canonical_paper_session_active", lambda: False)
    monkeypatch.setattr(val, "paper_entry_allowed", lambda *a, **kw: {
        "safe": True,
        "paper_entry_allowed": True,
        "blockers": ["CANONICAL_PAPER_SESSION_INACTIVE"],
        "runtime_contradictions": [],
    })

    out = val.build_report()

    assert out["open_positions_count"] == 0
    assert "CANONICAL_PAPER_SESSION_INACTIVE" not in out["new_entries_block_reasons"]
    assert out["validation_status"] == "FAIL"
    assert "SESSION_NOT_RUNNING" in out["new_entries_block_reasons"]
    assert out["next_safe_command"] == "nse-market-open-validation --paper --hydrate-and-validate"


def test_outside_session_stopped_state_closes_for_lifecycle_not_black_halt(monkeypatch, tmp_path):
    val = _setup(monkeypatch, tmp_path)
    monkeypatch.setattr(val, "calendar_status", lambda _segment: {
        "market_open": False,
        "calendar_status": "OUTSIDE_SESSION",
        "market_session_status": "OUTSIDE_SESSION",
    })
    monkeypatch.setattr(val, "preflight_matrix", lambda include_live=False: {
        "calendar_status": "OUTSIDE_SESSION",
        "final_preflight_status": "PAPER_PREFLIGHT_BLOCKED",
        "trading_blockers": [],
        "agent_health_summary": {"status": "READY", "ready_count": 8, "blocked_count": 0},
    })
    monkeypatch.setattr(val, "canonical_paper_session_active", lambda: False)
    monkeypatch.setattr(val, "canonical_paper_auto_approval", lambda _cfg=None, **kwargs: {
        "paper_auto_approval": "SUSPENDED_CLOSED_SESSION",
        "paper_auto_approval_policy": "SUSPENDED_CLOSED_SESSION",
        "paper_auto_approval_blocker": None,
        "paper_auto_approval_lifecycle_inactive": True,
        "can_place_paper_order": False,
    })
    monkeypatch.setattr(val, "paper_entry_allowed", lambda *a, **kw: {
        "safe": False,
        "paper_entry_allowed": False,
        "blockers": ["OUTSIDE_SESSION"],
        "runtime_contradictions": [],
    })
    storage.write_json("paper_session_state.json", {
        "status": "PAPER_SESSION_STOPPED_OPERATOR",
    })

    out = val.build_report()

    assert out["validation_status"] == "FAIL"
    assert out["new_entries_block_reasons"][0] == "SESSION_CLOSED"
    assert out["new_entries_block_reasons"] == ["SESSION_CLOSED"]
    assert "CONTRADICTION_AUTO_APPROVAL_RUNNING_WITHOUT_SESSION" not in out["new_entries_block_reasons"]
    assert out["live_flags"]["paper_auto_approval"] == "SUSPENDED_CLOSED_SESSION"
    assert out["auto_healer"]["health_classification"] != "BLACK_HALT"
    assert out["auto_healer"]["resolution_class"] == "SESSION_CLOSED"


def test_market_open_validation_running_session_next_action_is_watch(monkeypatch, tmp_path):
    val = _setup(monkeypatch, tmp_path)

    out = val.build_report()

    assert out["validation_status"] == "PASS"
    assert out["next_safe_command"] == "nse-paper-watch --once"
    assert out["paper_auto_approval_next_safe_command"] is None


def test_market_open_validation_no_eligible_symbols_is_system_ready_no_setup(monkeypatch, tmp_path):
    val = _setup(monkeypatch, tmp_path)
    monkeypatch.setattr(val, "preflight_matrix", lambda include_live=False: {
        "calendar_status": "MARKET_OPEN",
        "final_preflight_status": "PAPER_PREFLIGHT_BLOCKED",
        "trading_blockers": ["NO_ELIGIBLE_SYMBOLS"],
        "agent_health_summary": {"status": "READY", "ready_count": 8, "blocked_count": 0},
    })

    out = val.build_report()

    assert out["validation_status"] == "NO_VALID_SETUP_BUT_SYSTEM_READY"
    assert out["new_entries_blocked"] is False
    assert "NO_ELIGIBLE_SYMBOLS" not in out["new_entries_block_reasons"]


def test_market_open_validation_final30_partial_does_not_recommend_start_now(monkeypatch, tmp_path):
    val = _setup(monkeypatch, tmp_path)
    monkeypatch.setattr(
        val,
        "provider_readiness_state",
        lambda _cfg, **_kwargs: {
            "provider_readiness_state": "PROVIDER_WARMING_UP",
            "provider_status": "STALE_CACHE",
            "fresh_ltp_count": 30,
            "missing_ltp_count": 0,
            "stale_ltp_count": 0,
            "fresh_candle_count": 0,
            "candle_missing_count": 30,
            "stale_candle_count": 0,
            "cache_age_seconds": 60,
            "cooldown_active": False,
            "next_retry_time": None,
            "provider_error_summary": "CORE_LTP_ONLY",
        },
    )
    monkeypatch.setattr(
        val,
        "final30_trade_data_preflight",
        lambda symbols, cfg: {
            "final30_trade_data_status": "FINAL30_NOT_TRADE_READY",
            "trade_data_ready_count": 0,
            "min_trade_ready_final30": 20,
            "missing_candle_count": 30,
            "stale_candle_count": 0,
            "exact_blocker": "NO_DATA_READY_CANDIDATES",
            "next_data_action": "RUN_FINAL30_HYDRATION_OR_REPLACEMENT",
            "bad_symbols": [{"symbol": "INFY", "reason": "SYMBOL_ILLIQUID_NO_CANDLES"}],
        },
    )
    monkeypatch.setattr(
        val,
        "paper_entry_allowed",
        lambda cfg: {"safe": False, "paper_entry_allowed": False, "blockers": ["NO_DATA_READY_CANDIDATES"]},
    )

    out = val.build_report()
    text = val.format_report(out)

    assert out["validation_status"] == "FAIL"
    assert out["auto_healer"]["health_classification"] != "BLACK_HALT"
    assert out["auto_healer"]["last_heal_action"] == "HEAL_FINAL30_TRADE_DATA_PARTIAL"
    assert out["auto_healer"]["next_safe_command"] == "nse-market-open-validation --paper --hydrate-and-validate"
    assert "NEXT_ACTION: nse-market-open-validation --paper --hydrate-and-validate" in text
    assert "Run nse-start-now" not in text


def test_market_open_validation_strategy_no_trade_reasons_are_not_startup_blockers(monkeypatch, tmp_path):
    val = _setup(monkeypatch, tmp_path)
    monkeypatch.setattr(val, "preflight_matrix", lambda include_live=False: {
        "calendar_status": "MARKET_OPEN",
        "final_preflight_status": "PAPER_PREFLIGHT_BLOCKED",
        "trading_blockers": [
            "CHANGE_PCT_BELOW_THRESHOLD: best=RELIANCE score=28.1 threshold=45.0",
            "LOW_CANDLE_VOLUME",
            "STALE_SIGNAL_TIMESTAMP",
        ],
        "agent_health_summary": {"status": "READY", "ready_count": 8, "blocked_count": 0},
    })

    out = val.build_report()

    assert out["validation_status"] == "NO_VALID_SETUP_BUT_SYSTEM_READY"
    assert out["new_entries_blocked"] is False
    assert out["new_entries_block_reasons"] == []


def test_market_open_validation_stale_premarket_agent_state_clears_when_provider_ready(monkeypatch, tmp_path):
    val = _setup(monkeypatch, tmp_path)
    monkeypatch.setattr(val, "preflight_matrix", lambda include_live=False: {
        "calendar_status": "MARKET_OPEN",
        "final_preflight_status": "PAPER_PREFLIGHT_BLOCKED",
        "trading_blockers": [],
        "agent_health_summary": {"status": "BLOCKED", "ready_count": 8, "blocked_count": 0},
    })
    storage.write_json("war_room_session.json", {"active": True, "phase": "PREOPEN_WAIT"})

    out = val.build_report()

    assert out["war_room_health"]["status"] == "FAIL"
    assert val._current_day_validated_readiness(out), val._current_day_readiness_blockers(out)
    assert "AGENT_HEALTH_BLOCKED" not in out["new_entries_block_reasons"]
    assert out["validation_status"] == "PASS"
    assert out["war_room_health"]["display_status"] == "HISTORICAL_NON_BLOCKING"
    assert out["war_room_health"]["agent_status"] == "GREEN_READY_GATE_OVERRIDES_STALE_PREMARKET"
    text = val.format_report(out)
    assert "agent_status: BLOCKED" not in text
    assert "war_room_phase: PREOPEN_WAIT" not in text
    assert "non_blocking_warning: STALE_WAR_ROOM_PREMARKET_STATE_IGNORED_AFTER_GREEN_GATE" in text


def test_canonical_ready_facts_override_stale_agent_cache_blockers_but_keep_warning(monkeypatch, tmp_path):
    val = _setup(monkeypatch, tmp_path)
    warning = "CONTRADICTION_FINAL30_LOCKED_WITHOUT_PROVIDER:WARNING:historical provider state"
    monkeypatch.setattr(val, "data_status", lambda _cfg, **_kwargs: {"provider_status": "CACHE_FALLBACK", "ltp_count": 30, "cache_age_seconds": 20})
    monkeypatch.setattr(val, "provider_readiness_state", lambda _cfg, **_kwargs: {
        "provider_readiness_state": "CORE_DATA_READY", "provider_status": "OK",
        "fresh_ltp_count": 30, "missing_ltp_count": 0, "stale_ltp_count": 0,
        "fresh_candle_count": 30, "candle_missing_count": 0, "stale_candle_count": 0,
    })
    monkeypatch.setattr(val, "runtime_contradictions", lambda _data: [warning])
    monkeypatch.setattr(val, "paper_entry_allowed", lambda *a, **kw: {
        "safe": True, "paper_entry_allowed": True, "blockers": [],
        "safety_flags_safe": True, "safety_blockers": [],
        "paper_transaction_blocker": None, "runtime_schema_blockers": [],
        "runtime_contradictions": [warning],
    })
    monkeypatch.setattr(val, "canonical_paper_auto_approval", lambda _cfg=None, **kwargs: {
        "paper_auto_approval": "RUNNING_DATE_SCOPED",
        "paper_auto_approval_policy": "RUNNING_DATE_SCOPED",
        "paper_auto_approval_blocker": None,
        "can_place_paper_order": True,
        "configured": True,
        "enabled": True,
    })
    monkeypatch.setattr(val, "preflight_matrix", lambda include_live=False: {
        "calendar_status": "MARKET_OPEN",
        "final_preflight_status": "PAPER_PREFLIGHT_BLOCKED",
        "trading_blockers": ["AGENT_HEALTH_BLOCKED", "CACHE_FALLBACK"],
        "agent_health_summary": {"status": "BLOCKED", "ready_count": 0, "blocked_count": 8},
    })

    out = val.build_report()

    assert out["validation_status"] == "PASS"
    assert out["new_entries_blocked"] is False
    assert out["new_entries_block_reasons"] == []
    assert out["paper_entry_allowed"]["safe"] is True
    assert out["paper_entry_allowed"]["runtime_contradictions"] == [warning]
    assert out["auto_healer"]["health_classification"] == "GREEN_READY"
    assert out["auto_healer"]["current_blockers"] == []
    assert out["next_safe_command"] == "nse-paper-watch --once"


def test_market_open_validation_current_false_fail_state_is_sanitized(monkeypatch, tmp_path):
    val = _setup(monkeypatch, tmp_path)
    monkeypatch.setattr(
        val,
        "provider_readiness_state",
        lambda _cfg, **_kwargs: {
            "provider_readiness_state": "CORE_DATA_READY",
            "provider_status": "OK",
            "fresh_ltp_count": 30,
            "missing_ltp_count": 0,
            "stale_ltp_count": 0,
            "fresh_candle_count": 30,
            "candle_missing_count": 0,
            "stale_candle_count": 0,
            "provider_error_summary": None,
        },
    )
    monkeypatch.setattr(val, "legacy_tmux_session_names", lambda: ["tradingengine"])
    monkeypatch.setattr(val, "runtime_conflicts", lambda: {
        "ownership_model": None,
        "api_runtime_sessions": ["tradingengine"],
        "legacy_processes_found": [],
        "conflict_detected": False,
    })
    monkeypatch.setattr(val, "canonical_paper_session_active", lambda: False)
    monkeypatch.setattr(val, "preflight_matrix", lambda include_live=False: {
        "calendar_status": "MARKET_OPEN",
        "final_preflight_status": "PAPER_PREFLIGHT_BLOCKED",
        "trading_blockers": ["AGENT_HEALTH_BLOCKED", "LEGACY_RUNTIME_CONFLICT_DETECTED", "NO_ELIGIBLE_SYMBOLS"],
        "agent_health_summary": {"status": "BLOCKED", "ready_count": 0, "blocked_count": 13},
        "agent_health": {
            "status": "BLOCKED",
            "agents": [{"agent_name": f"Agent {i}", "status": "BLOCKED", "current_blocker": "PROVIDER_NOT_READY"} for i in range(13)],
        },
    })
    storage.write_json("war_room_session.json", {"active": True, "phase": "PRE_MARKET_CHECK"})
    storage.write_json("war_room_supervisor.json", {"status": "PREOPEN_WAIT"})
    monkeypatch.setattr(val, "auto_healer_section", lambda telemetry=None, **kwargs: {
        "auto_healer_status": "ACTIVE",
        "health_classification": "ORANGE_WAIT_RETRY",
        "current_blockers": ["CANONICAL_PAPER_SESSION_INACTIVE", "LEGACY_RUNTIME_CONFLICT_DETECTED"],
    })

    out = val.build_report()

    assert out["validation_status"] == "FAIL"
    assert out["new_entries_blocked"] is True
    assert out["tmux"]["legacy_tmux_sessions"] == []
    assert out["tmux"]["api_runtime_sessions"] == ["tradingengine"]
    assert "SESSION_NOT_RUNNING" in out["auto_healer"]["current_blockers"]
    assert out["auto_healer"]["auto_healer_status"] != "PASS"
    assert "AGENT_HEALTH_BLOCKED" not in out["new_entries_block_reasons"]
    assert "LEGACY_RUNTIME_CONFLICT_DETECTED" not in out["new_entries_block_reasons"]
    assert "NO_ELIGIBLE_SYMBOLS" not in out["new_entries_block_reasons"]
    assert "SESSION_NOT_RUNNING" in out["new_entries_block_reasons"]


def test_market_open_validation_true_agent_error_still_blocks(monkeypatch, tmp_path):
    val = _setup(monkeypatch, tmp_path)
    monkeypatch.setattr(val, "preflight_matrix", lambda include_live=False: {
        "calendar_status": "MARKET_OPEN",
        "final_preflight_status": "PAPER_PREFLIGHT_BLOCKED",
        "trading_blockers": ["AGENT_HEALTH_BLOCKED"],
        "agent_health_summary": {"status": "BLOCKED", "ready_count": 7, "blocked_count": 1},
        "agent_health": {
            "status": "BLOCKED",
            "agents": [
                {"agent_name": "Risk Sovereign Agent", "status": "ERROR", "last_error_type": "RISK_MODEL_EXCEPTION"},
            ],
        },
    })
    storage.write_json("war_room_session.json", {"active": True, "phase": "PREOPEN_WAIT"})
    storage.write_json("war_room_supervisor.json", {"status": "PREOPEN_WAIT"})

    out = val.build_report()

    assert out["validation_status"] == "FAIL"
    assert out["new_entries_blocked"] is True
    assert "AGENT_HEALTH_BLOCKED:Risk Sovereign Agent" in out["new_entries_block_reasons"]
    assert out["war_room_health"]["agent_error_details"][0]["reason"] == "RISK_MODEL_EXCEPTION"
    assert out["paper_entry_allowed"]["safe"] is False
    assert out["paper_entry_allowed"]["paper_entry_allowed"] is False
    assert out["auto_healer"]["health_classification"] != "GREEN_READY"
    assert "AGENT_HEALTH_BLOCKED:Risk Sovereign Agent" in out["auto_healer"]["current_blockers"]


def test_ready_validation_downgrades_previous_day_eod_stale_session(monkeypatch, tmp_path):
    val = _setup(monkeypatch, tmp_path)
    storage.write_json("paper_session_state.json", {"status": "PAPER_SESSION_EOD_RECONCILED", "date": "2026-06-18"})
    monkeypatch.setattr(val, "canonical_paper_session_active", lambda: False)
    monkeypatch.setattr(val, "preflight_matrix", lambda include_live=False: {
        "calendar_status": "MARKET_OPEN",
        "final_preflight_status": "PAPER_PREFLIGHT_BLOCKED",
        "trading_blockers": ["STALE_SESSION_DETECTED"],
        "agent_health_summary": {"status": "READY", "ready_count": 8, "blocked_count": 0},
    })

    out = val.build_report()

    assert out["paper_session_state"] == "PAPER_SESSION_EOD_RECONCILED"
    assert out["open_positions_count"] == 0
    assert "STALE_SESSION_DETECTED" not in out["new_entries_block_reasons"]
    assert out["validation_status"] == "PASS"


def test_ready_validation_reconciles_stale_provider_contradiction_before_historical_gate(monkeypatch, tmp_path):
    val = _setup(monkeypatch, tmp_path)
    monkeypatch.setattr(val, "canonical_paper_session_active", lambda: False)
    monkeypatch.setattr(val, "paper_entry_allowed", lambda *a, **kw: {
        "safe": True,
        "paper_entry_allowed": True,
        "blockers": [],
        "runtime_contradictions": [
            "CONTRADICTION_FINAL30_LOCKED_WITHOUT_PROVIDER:WARNING:historical provider state"
        ],
    })
    monkeypatch.setattr(val, "preflight_matrix", lambda include_live=False: {
        "calendar_status": "MARKET_OPEN",
        "final_preflight_status": "PAPER_PREFLIGHT_BLOCKED",
        "trading_blockers": ["AGENT_HEALTH_BLOCKED", "STALE_SESSION_DETECTED"],
        "agent_health_summary": {"status": "BLOCKED", "ready_count": 0, "blocked_count": 8},
    })
    storage.write_json("war_room_session.json", {"active": False, "phase": "SESSION_CLOSED"})
    storage.write_json("war_room_supervisor.json", {"status": "PREOPEN_WAIT"})

    out = val.build_report()

    assert out["validation_status"] == "FAIL"
    assert out["new_entries_blocked"] is True
    assert out["paper_entry_allowed"]["runtime_contradictions"] == [
        "CONTRADICTION_FINAL30_LOCKED_WITHOUT_PROVIDER:WARNING:historical provider state"
    ]
    assert "AGENT_HEALTH_BLOCKED" not in out["new_entries_block_reasons"]
    assert "STALE_SESSION_DETECTED" not in out["new_entries_block_reasons"]
    assert "SESSION_NOT_RUNNING" in out["new_entries_block_reasons"]


def test_ready_validation_downgrades_previous_day_closed_agents(monkeypatch, tmp_path):
    val = _setup(monkeypatch, tmp_path)
    monkeypatch.setattr(val, "preflight_matrix", lambda include_live=False: {
        "calendar_status": "MARKET_OPEN",
        "final_preflight_status": "PAPER_PREFLIGHT_BLOCKED",
        "trading_blockers": ["AGENT_HEALTH_BLOCKED"],
        "agent_health_summary": {"status": "BLOCKED", "ready_count": 0, "blocked_count": 8},
        "agent_health": {"agents": [{"agent_name": "Historical", "status": "BLOCKED"}]},
    })
    storage.write_json("war_room_session.json", {"active": False, "phase": "SESSION_CLOSED", "date": "2026-06-18"})
    storage.write_json("war_room_supervisor.json", {"status": "PREOPEN_WAIT"})

    out = val.build_report()

    assert "AGENT_HEALTH_BLOCKED" not in out["new_entries_block_reasons"]
    assert out["validation_status"] == "PASS"
    assert out["war_room_health"]["display_status"] == "HISTORICAL_NON_BLOCKING"


def test_ready_facts_do_not_override_current_runtime_contradiction(monkeypatch, tmp_path):
    val = _setup(monkeypatch, tmp_path)
    monkeypatch.setattr(val, "runtime_contradictions", lambda _data: ["CURRENT_RUNTIME_CONTRADICTION"])

    out = val.build_report()

    assert out["validation_status"] == "FAIL"
    assert "CURRENT_RUNTIME_CONTRADICTION" in out["new_entries_block_reasons"]


def test_ready_facts_with_open_position_block_new_session(monkeypatch, tmp_path):
    val = _setup(monkeypatch, tmp_path)
    monkeypatch.setattr(val, "_open_positions_count", lambda: 1)

    out = val.build_report()

    assert out["validation_status"] == "FAIL"
    assert "OPEN_POSITIONS_PRESENT_BLOCK_NEW_SESSION" in out["new_entries_block_reasons"]


def test_ltp_only_blocks_new_entries_with_core_ltp_only_reason(monkeypatch, tmp_path):
    val = _setup(monkeypatch, tmp_path)
    monkeypatch.setattr(
        val,
        "provider_readiness_state",
        lambda _cfg, **_kwargs: {
            "provider_readiness_state": "PROVIDER_PARTIAL_READY",
            "provider_status": "OK",
            "fresh_ltp_count": 3,
            "missing_ltp_count": 0,
            "stale_ltp_count": 0,
            "fresh_candle_count": 0,
            "candle_missing_count": 3,
            "stale_candle_count": 0,
            "cache_age_seconds": 1,
            "cooldown_active": False,
            "next_retry_time": None,
            "provider_error_summary": "CORE_LTP_ONLY",
        },
    )

    out = val.build_report()

    assert out["validation_status"] == "FAIL"
    assert out["provider_readiness_state"] == "PROVIDER_PARTIAL_READY"
    assert out["provider_fresh_candle_count"] == 0
    assert out["provider_candle_missing_count"] == 3
    assert out["provider_error_summary"] == "CORE_LTP_ONLY"
    assert out["provider_validation_usable"] is True
    assert out["provider_trading_ready"] is False
    assert out["new_entries_blocked"] is True
    assert "PROVIDER_PARTIAL_READY" in out["new_entries_block_reasons"]
    assert "CORE_LTP_ONLY" not in " ".join(out["new_entries_block_reasons"])


def test_final30_refresh_detects_missing_candles_and_triggers_warmup(monkeypatch, tmp_path):
    val = _setup(monkeypatch, tmp_path)
    monkeypatch.setattr(
        val,
        "provider_readiness_state",
        lambda _cfg, **kw: {
            "provider_readiness_state": "PROVIDER_PARTIAL_READY",
            "provider_status": "OK",
            "fresh_ltp_count": 30,
            "missing_ltp_count": 0,
            "stale_ltp_count": 0,
            "fresh_candle_count": 0,
            "candle_missing_count": 30,
            "stale_candle_count": 0,
            "cache_age_seconds": 1,
            "cooldown_active": False,
            "next_retry_time": None,
            "provider_error_summary": "CORE_LTP_ONLY",
        },
    )
    monkeypatch.setattr(val, "calendar_status", lambda _segment: {"market_open": True, "calendar_status": "MARKET_OPEN"})
    monkeypatch.setattr(val, "final_30_lock_status", lambda: {"date": datetime.now(val.IST).date().isoformat(), "final_30_lock_status": "LOCKED", "final_30_count": 30, "final_30_health": "OK", "runtime_scan_symbols_count": 30, "final_30_symbols": ["RELIANCE", "INFY", "HDFCBANK", "ICICIBANK", "SBIN", "TCS"]})
    warmup_calls = {"count": 0, "symbols": []}
    def tracking_warmup(symbols, cfg, max_symbols=None, dry_run=False, force=False, mode="core_only"):
        warmup_calls["count"] += 1
        warmup_calls["symbols"] = list(symbols)
        return {"status": "CORE_DATA_READY", "usable_for_strategy": True, "symbols_requested": symbols, "symbols_returned": symbols}
    monkeypatch.setattr(val, "warmup_market_data", tracking_warmup)

    out = val.build_report()

    assert warmup_calls["count"] >= 1
    assert out["provider_validation_usable"] is True
    assert out["new_entries_blocked"] is True


def test_ltp_only_does_not_place_orders_when_approval_on(monkeypatch, tmp_path):
    from app.provider_readiness import provider_entry_block_reasons
    from scripts.paper_session_loop import _provider_hard_block

    report = {
        "provider_readiness_state": "PROVIDER_PARTIAL_READY",
        "provider_status": "OK",
        "provider_trading_ready": False,
        "data_ready_for_paper_cycle": False,
        "usable_for_strategy": False,
        "fresh_ltp_count": 3,
        "fresh_candle_count": 0,
        "candle_missing_count": 3,
        "reason": "CORE_LTP_ONLY",
        "paper_auto_approval": "RUNNING_DATE_SCOPED",
        "paper_auto_approval_enabled": True,
        "paper_auto_approval_date": "2026-06-19",
        "can_place_paper_order": True,
        "cooldown_active": False,
    }
    reasons = provider_entry_block_reasons(report)
    assert _provider_hard_block(report) is True
    assert "PROVIDER_PARTIAL_READY" in reasons or "CORE_LTP_ONLY" in " ".join(reasons)
    assert "PROVIDER_TRADING_READY_FALSE" in reasons
    assert "DATA_NOT_READY_FOR_PAPER_CYCLE" in reasons


def test_blocked_reasons_include_session_not_running_lifecycle() -> None:
    import scripts.market_open_validation as val

    report = {
        "market_open": True,
        "live_flags": {
            "LIVE_NOT_ALLOWED": True,
            "live_order_enabled": False,
            "allow_live_trading": False,
        },
        "provider_readiness_state": "CORE_DATA_READY",
        "final30": {
            "final_30_lock_status": "LOCKED",
            "final_30_count": 30,
            "exact_blocker": None,
        },
        "fast_monitor": {"monitor_blocking_new_entries": False},
        "eod_squareoff_enabled": True,
        "stale_open_positions_count": 0,
        "open_positions_count": 0,
        "sl_breach_active": False,
        "war_room_health": {"status": "PASS"},
        "tmux": {"duplicate_session_blocked": False, "legacy_tmux_sessions": [], "runtime_contradictions": []},
        "paper_runtime_lifecycle": {"blockers": ["SESSION_NOT_RUNNING"]},
        "preflight_trading_blockers": [],
    }

    reasons = val._blocked_reasons(report)

    assert "SESSION_NOT_RUNNING" in reasons
    assert "READINESS_NOT_PROVEN" not in reasons
