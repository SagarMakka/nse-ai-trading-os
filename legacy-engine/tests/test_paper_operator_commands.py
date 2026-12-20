from __future__ import annotations

from types import SimpleNamespace

from app import storage
import scripts.paper_operator as op


class Proc(SimpleNamespace):
    returncode: int
    stdout: str
    stderr: str


def _cfg(**overrides):
    base = {
        "trading_mode": "PAPER",
        "allow_live_trading": False,
        "dhan_live_order_enabled": False,
        "paper_max_open_positions": 10,
        "paper_max_trades_per_day": 10,
    }
    base.update(overrides)
    return SimpleNamespace(**base)


def _setup(monkeypatch, tmp_path):
    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()
    monkeypatch.setattr(op, "LOG_FILE", tmp_path / "logs" / "paper_session.log")
    monkeypatch.setattr(op, "load_config", lambda: _cfg())
    monkeypatch.setattr(op, "calendar_status", lambda _segment="NSE_EQ": {"market_open": False})
    monkeypatch.setattr(op, "cleanup_legacy_runtime", lambda: {"cleanup_result": "NO_LEGACY_RUNTIME_FOUND"})
    monkeypatch.setattr(op, "legacy_tmux_session_names", lambda: [])
    monkeypatch.setattr(op, "runtime_conflicts", lambda: {"ownership_model": {}, "legacy_processes_found": []})
    monkeypatch.setattr(op, "integration_summary_dict", lambda: {
        "final_status": "READY_FOR_PAPER_RUNTIME",
        "paper_entry_allowed": True,
        "paper_runtime_allowed": True,
        "paper_exit_attention_required": False,
        "can_start_new_session": True,
        "can_resume_existing_session": False,
        "primary_blocker": None,
        "blockers": [],
        "warnings": [],
        "next_safe_action": "nse-paper-check",
        "paper_execution_lifecycle": {"lifecycle_status": "NO_POSITION", "open_positions_count": 0},
        "critical_components": {},
    })


def test_start_uses_exact_tmux_command_and_paper_safety(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    calls = []
    delegated = []

    def _run(cmd, timeout=10):
        calls.append(cmd)
        if cmd[:3] == ["tmux", "has-session", "-t"]:
            return Proc(returncode=1, stdout="", stderr="")
        return Proc(returncode=0, stdout="", stderr="")

    def fake_start(**kwargs):
        delegated.append(kwargs)
        return {"status": "PAPER_SESSION_START_REQUESTED", "launched": True, "returncode": 0}

    monkeypatch.setattr(op, "_run", _run)
    monkeypatch.setattr("app.runtime_lifecycle_coordinator.start_paper_session", fake_start)
    out = op.start()

    assert out["status"] == "PAPER_SESSION_START_REQUESTED"
    assert delegated == [{
        "reason": "PAPER_OPERATOR_START",
        "command": op.START_COMMAND,
        "session_name": "nse-paper-session",
        "activate_approval": True,
        "explicit_start": True,
        "requested_by": "paper_operator",
    }]
    assert out["command"] == "cd /root/nse-trading-engine && nse-paper-session --interval-seconds 60 >> logs/paper_session.log 2>&1"
    assert out["live_flags"]["trading_mode"] == "PAPER"
    assert out["live_flags"]["live_order_enabled"] is False
    assert out["live_flags"]["allow_live_trading"] is False
    assert out["legacy_wrapper_delegated"] is True


def test_start_does_not_duplicate_existing_tmux_session(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    storage.write_json("paper_session_state.json", {"pid": 123})
    calls = []
    delegated = []

    def _run(cmd, timeout=10):
        calls.append(cmd)
        return Proc(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(op, "_run", _run)
    monkeypatch.setattr(
        "app.runtime_lifecycle_coordinator.start_paper_session",
        lambda **kwargs: delegated.append(kwargs) or {"status": "PAPER_SESSION_ALREADY_RUNNING", "launched": False},
    )
    out = op.start()

    assert out["status"] == "PAPER_SESSION_ALREADY_RUNNING"
    assert delegated
    assert not any(call[:3] == ["tmux", "new-session", "-d"] for call in calls)


def test_start_blocks_unsafe_live_flags(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    monkeypatch.setattr(op, "load_config", lambda: _cfg(allow_live_trading=True))
    monkeypatch.setattr(op, "_run", lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("tmux must not be called when unsafe")))

    out = op.start()

    assert out["status"] == "PAPER_SESSION_NOT_STARTED_SAFETY_BLOCKER"
    assert out["live_flags"]["allow_live_trading"] is True


def test_stop_delegates_graceful_stop_to_runtime_coordinator(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    delegated = []

    def fake_stop(**kwargs):
        delegated.append(kwargs)
        return {
            "status": "PAPER_SESSION_STOP_REQUESTED",
            "tmux_kill_after_stop_request": True,
        }

    monkeypatch.setattr("app.runtime_lifecycle_coordinator.stop_paper_session", fake_stop)
    out = op.stop(wait_seconds=0)

    assert delegated == [{"reason": "paper_operator_stop", "wait_seconds": 0, "kill_tmux": True}]
    assert out["tmux_kill_after_stop_request"] is True
    assert out["logs_preserved"].endswith("paper_session.log")
    assert out["legacy_wrapper_delegated"] is True


def test_check_prints_compact_operator_fields(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    storage.write_json(
        "paper_session_state.json",
        {
            "status": "PAPER_SESSION_NO_VALID_SETUP",
            "pid": 456,
            "cycle": 7,
            "paper_auto_approval": "STOPPED",
            "live_flags": {
                "trading_mode": "PAPER",
                "live_not_allowed": True,
                "live_order_enabled": False,
                "allow_live_trading": False,
            },
            "last_cycle": {
                "strategy_status": "NO_TRADE",
                "agent_status": "NO_TRADE",
                "final_decision": "NO_TRADE",
                "no_trade_reason": "NO_SETUP",
                "best_rejected_candidate_symbol": "RELIANCE",
                "confidence_score": 61,
                "required_confidence_threshold": 70,
                "score_components": {"symbol": "RELIANCE", "confidence": 61},
                "rejection_summary": {"WEAK_SCORE": 1},
                "risk_gate_reason": None,
                "candidate_reached_proceed_stage": False,
                "candidate_id": None,
                "paper_order_id": None,
                "current_session_orders_placed": 0,
                "open_positions_count": 0,
                "max_open_positions": 10,
                "remaining_position_slots": 10,
                "paper_trades_today": 0,
                "paper_max_trades_per_day": 10,
            },
        },
    )
    storage.write_json(
        "universe_scan_snapshot.json",
        {
            "scanner_enabled": True,
            "universe_count": 50,
            "scanned_count": 30,
            "eligible_count": 12,
            "selected_candidates_count": 5,
            "selected_candidates": ["RELIANCE", "INFY", "SBIN", "TCS", "HDFCBANK"],
            "rejection_summary": {"LOW_TURNOVER": 8},
        },
    )
    monkeypatch.setattr(op, "_tmux_active", lambda: True)
    monkeypatch.setattr(op, "market_open_supervisor_active", lambda: False)
    monkeypatch.setattr(op, "market_open_supervisor_state", lambda: {})

    out = op.check()
    auto_healer = out.pop("auto_healer")
    runtime_ownership = out.pop("runtime_ownership")
    legacy_processes = out.pop("legacy_processes")
    runtime_contradictions = out.pop("runtime_contradictions")
    runtime_consistency = out.pop("runtime_consistency")
    lifecycle_diagnostics = out.pop("lifecycle_diagnostics")
    runtime_integration = out.pop("runtime_integration")
    canonical = {
        key: out.pop(key)
        for key in list(out)
        if key.startswith("canonical_") or key == "RUNTIME_TRUTH_SOURCE"
    }
    assert canonical["RUNTIME_TRUTH_SOURCE"] == "RuntimeTruthGraph"
    assert runtime_integration["final_status"] == "READY_FOR_PAPER_RUNTIME"
    lifecycle_scalars = {
        key: out.pop(key)
        for key in list(out)
        if key in {
            "fast_monitor_alive",
            "latest_sl_check_at",
            "latest_sl_check_status",
            "latest_sl_check_source",
            "latest_target_check_at",
            "latest_target_check_status",
            "latest_target_check_source",
            "paper_exit_attention_required",
            "ltp_fresh",
            "open_position_symbols_monitored",
            "position_price_checks",
            "suppressed_missing_data_symbol",
        }
    }
    assert lifecycle_scalars["fast_monitor_alive"] is False

    assert out == {
        "tmux_session": "active",
        "tmux_session_name": "nse-paper-session",
        "legacy_tmux_sessions": [],
        "duplicate_session_blocked": False,
        "market_open_supervisor_active": False,
        "market_open_supervisor_phase": None,
        "market_open_supervisor_status": None,
        "pid": 456,
        "latest_cycle": 7,
        "current_status": "PAPER_SESSION_NO_VALID_SETUP",
        "strategy_status": "NO_TRADE",
        "agent_status": "NO_TRADE",
        "final_decision": "NO_TRADE",
        "no_trade_reason": "NO_SETUP",
        "best_rejected_candidate_symbol": "RELIANCE",
        "confidence_score": 61,
        "required_confidence_threshold": 70,
        "score_components": {"symbol": "RELIANCE", "confidence": 61},
        "rejection_summary": {"WEAK_SCORE": 1},
        "risk_gate_reason": None,
        "candidate_reached_proceed_stage": False,
        "candidate_id": None,
        "paper_order_id": None,
        "current_session_orders_placed": 0,
        "open_positions_count": 0,
        "fast_monitor_status": "NO_OPEN_POSITIONS",
        "fast_monitor_heartbeat_age_seconds": None,
        "fast_monitor_loop_interval_seconds": 2,
        "fast_monitor_last_check_at": None,
        "monitor_blocking_new_entries": False,
        "monitor_block_reason": None,
        "max_open_positions": 10,
        "remaining_position_slots": 10,
        "paper_trades_today": 0,
        "paper_max_trades_per_day": 10,
        "paper_auto_approval": "STOPPED",
        "eod_squareoff_enabled": True,
        "no_new_entries_after": "15:10",
        "force_exit_after": "15:20",
        "eod_force_close_status": None,
        "eod_closed_positions_count": 0,
        "state_file_health": "OK",
        "state_file_blockers": [],
        "scanner": {
            "scanner_enabled": True,
            "universe_count": 50,
            "scanned_count": 30,
            "eligible_count": 12,
            "selected_candidates_count": 5,
            "selected_candidates": ["RELIANCE", "INFY", "SBIN", "TCS", "HDFCBANK"],
            "top_rejection_reasons": {"LOW_TURNOVER": 8},
            "latest_no_trade_reason": "NO_SETUP",
            "final_30_lock_status": "MISSING",
            "final_30_lock_date": __import__("datetime").datetime.now(__import__("zoneinfo").ZoneInfo("Asia/Kolkata")).date().isoformat(),
            "full_universe_discovery_ran_this_cycle": False,
            "runtime_scan_symbols_count": 0,
            "current_live_fresh_ltp_count": 0,
            "locked_final30_symbol_count": 0,
            "current_day_validated_symbol_count": 0,
            "previous_day_seed_available": False,
            "provider_status_context": "PAPER_CHECK_CONTEXT",
            "provider_blocking_readiness": False,
        },
        "live_flags": {
            "trading_mode": "PAPER",
            "LIVE_NOT_ALLOWED": True,
            "live_not_allowed": True,
            "live_order_enabled": False,
            "allow_live_trading": False,
            "real_broker_order_path_called": False,
            "credentials_printed": False,
            "state_file_health": "OK",
        },
        "previous_session_risk": {"present": False},
        "stale_open_positions": {"present": False, "count": 0, "positions": []},
        "stale_open_positions_count": 0,
        "position_state_machine_health": "OK",
        "duplicate_open_positions_detected": False,
        "duplicate_open_position_symbols": [],
        "duplicate_exit_attempts_blocked": 0,
        "invalid_position_states": [],
        "stale_cleared_positions_count": 0,
        "eod_force_closed_positions_count": 0,
    }
    assert auto_healer["health_classification"] in {"ORANGE_WAIT_RETRY", "YELLOW_SELF_HEALING", "GREEN_READY", "RED_ESCALATE", "BLACK_HALT"}
    assert auto_healer["day_state"]
    assert runtime_ownership == {}
    assert legacy_processes == []
    assert runtime_contradictions == []
    assert runtime_consistency == "OK"
    assert isinstance(lifecycle_diagnostics, dict)


def test_check_blocked_integration_controls_operator_next_action(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    monkeypatch.setattr(op, "_tmux_active", lambda: False)
    monkeypatch.setattr(op, "integration_summary_dict", lambda: {
        "final_status": "BLOCKED_NEEDS_ACTION",
        "paper_entry_allowed": False,
        "paper_runtime_allowed": False,
        "paper_exit_attention_required": False,
        "can_start_new_session": False,
        "can_resume_existing_session": False,
        "primary_blocker": "PROVIDER_NOT_READY",
        "blockers": ["PROVIDER_NOT_READY"],
        "warnings": [],
        "next_safe_action": "RUN_PROVIDER_HYDRATION",
        "paper_execution_lifecycle": {"lifecycle_status": "NO_POSITION", "open_positions_count": 0},
        "critical_components": {},
    })

    out = op.check()

    assert out["next_safe_command"] == "RUN_PROVIDER_HYDRATION"
    assert out["canonical_next_safe_action"] == "RUN_PROVIDER_HYDRATION"
    assert out["paper_entry_allowed"] is False
    assert out["runtime_integration"]["primary_blocker"] == "PROVIDER_NOT_READY"


def test_check_reports_scanner_enabled_before_first_snapshot(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    storage.write_json("paper_session_state.json", {"status": "PAPER_SESSION_READY", "paper_auto_approval": "STOPPED", "last_cycle": {}})
    monkeypatch.setattr(op, "_tmux_active", lambda: False)

    out = op.check()

    assert out["scanner"]["scanner_enabled"] is True
    assert out["scanner"]["selected_candidates_count"] is None
