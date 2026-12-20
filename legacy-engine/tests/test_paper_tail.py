from __future__ import annotations

from datetime import datetime, timedelta, timezone

import scripts.paper_tail as tail
from scripts.paper_watch import format_live_monitor


def _snapshot():
    return {
        "current": {"timestamp": "2026-06-19T07:10:15+00:00", "latest_cycle": 42, "final_decision": "NO_TRADE", "reason": "STALE_SIGNAL_TIMESTAMP"},
        "positions": {"open_positions_count": 0, "max_open_positions": 10, "items": [], "monitor_blocking_new_entries": False},
        "trades": {"paper_trades_today": 0, "paper_max_trades_per_day": 10, "blocked_new_entries_due_to_sl_breach": False},
        "candidate": {"symbol": "TI", "entry_price": 444.5, "confidence_score": None, "required_confidence_threshold": 70},
        "scanner": {
            "provider_readiness_state": "CORE_DATA_READY", "provider_blocking_readiness": False,
            "fresh_ltp_count": 30, "fresh_candle_count": 30, "final_30_lock_status": "LOCKED",
            "final_30_count": 30, "runtime_scan_symbols_count": 30,
            "final_30_symbols": [f"SYM{i}" for i in range(30)],
            "non_blocking_warnings": ["Broad universe stale LTP: non-blocking"],
        },
        "safety": {
            "trading_mode": "PAPER", "live_not_allowed": True, "live_order_enabled": False,
            "allow_live_trading": False, "paper_auto_approval": "ACTIVE",
            "real_broker_order_path_called": False, "credentials_printed": False,
        },
        "runtime": {
            "tmux_session": "active", "duplicate_session_blocked": False,
            "runtime_contradictions": [], "warnings": [], "eod_squareoff_enabled": True,
            "next_safe_command": "nse-paper-watch --once",
        },
        "paper_entry_allowed_safe": True,
        "paper_entry_allowed_blockers": [],
        "paper_entry_gate_report": {"blockers": [], "runtime_contradictions": []},
    }


def test_human_monitor_formats_healthy_running_paper_state():
    text = format_live_monitor(_snapshot())
    assert "NSE PAPER LIVE MONITOR" in text
    assert "Time: 12:40:15 IST | Cycle: 42 | Mode: PAPER" in text
    assert "Session: RUNNING | Approval: ON | Entry Gate: OPEN" in text
    assert "Provider: CORE_DATA_READY" in text
    assert "Final30: LOCKED" in text
    assert "Decision: NO_TRADE" in text
    assert "Open: 0 / 10 | Trades today: 0 / 10" in text


def test_human_monitor_puts_entry_blocker_at_top():
    snapshot = _snapshot()
    snapshot["paper_entry_allowed_safe"] = False
    snapshot["paper_entry_allowed_blockers"] = ["STALE_PROVIDER_DATA"]
    text = format_live_monitor(snapshot)
    assert text.index("ENTRY BLOCKED") < text.index("Time:")
    assert "STALE_PROVIDER_DATA" in text
    assert "Entry Gate: BLOCKED" in text


def test_human_monitor_shows_clean_closed_session_with_suspended_approval():
    snapshot = _snapshot()
    warning = "CONTRADICTION_FINAL30_LOCKED_WITHOUT_PROVIDER:WARNING:Final30 is locked but provider is not usable"
    snapshot["runtime"].update({
        "tmux_session": "stopped",
        "session_closed_clean": True,
        "next_safe_command": "nse-start",
        "runtime_contradictions": [warning],
    })
    snapshot["safety"]["paper_auto_approval"] = "SUSPENDED_CLOSED_SESSION"
    snapshot["scanner"].update({
        "provider_readiness_state": "SESSION_CLOSED_DATA_SNAPSHOT",
        "provider_blocking_readiness": False,
        "non_blocking_warnings": ["PROVIDER_WARMING_UP_AFTER_SESSION_CLOSED"],
    })
    snapshot["paper_entry_allowed_safe"] = False
    snapshot["paper_entry_allowed_blockers"] = ["OUTSIDE_SESSION"]

    text = format_live_monitor(snapshot)

    assert "Session: STOPPED | Approval: SUSPENDED | Entry Gate: CLOSED" in text
    assert "Reason: SESSION_CLOSED" in text
    assert "ENTRY BLOCKED" not in text
    assert "- ❌ SESSION_CLOSED" not in text
    assert "Provider: SESSION_CLOSED_DATA_SNAPSHOT ⚪" in text
    assert f"- ⚠️ {warning}" not in text
    assert "- ⚠️ PROVIDER_WARMING_UP_AFTER_SESSION_CLOSED" not in text
    assert "INFO\n- Final30 remains locked; live provider data is not required because session is closed." in text
    assert "Runtime contradictions: 0" in text
    assert "NEXT_ACTION: Wait for next market session, then run nse-start-now" in text
    assert text.count("NEXT_ACTION:") == 1


def test_market_open_provider_blocker_remains_red():
    snapshot = _snapshot()
    snapshot["scanner"].update({
        "provider_readiness_state": "PROVIDER_NOT_READY",
        "provider_blocking_readiness": True,
    })

    text = format_live_monitor(snapshot)

    assert "Provider: PROVIDER_NOT_READY ❌" in text
    assert "ENTRY BLOCKED ❌: PROVIDER_NOT_READY" in text


def test_human_monitor_maps_legacy_start_command_to_start_now():
    snapshot = _snapshot()
    snapshot["runtime"]["next_safe_command"] = "nse-start"

    text = format_live_monitor(snapshot)

    assert "NEXT_ACTION: nse-start-now" in text
    assert "NEXT_ACTION: nse-start\n" not in text
    assert text.count("NEXT_ACTION:") == 1


def test_human_mode_is_default_and_does_not_output_json(monkeypatch, capsys):
    monkeypatch.setattr(tail, "build_snapshot", lambda interval_seconds=30: _snapshot())
    assert tail.main(["--once"]) == 0
    text = capsys.readouterr().out
    assert "NSE PAPER LIVE MONITOR" in text
    assert not text.lstrip().startswith("{")
    assert '"current"' not in text


def test_raw_mode_preserves_log_line(monkeypatch, tmp_path, capsys):
    log = tmp_path / "paper_session.log"
    log.write_text('{"cycle": 41}\n\n{"cycle": 42, "decision": "NO_TRADE"}\n')
    monkeypatch.setattr(tail, "LOG_FILE", log)
    assert tail.main(["--raw", "--once"]) == 0
    assert capsys.readouterr().out.strip() == '{"cycle": 42, "decision": "NO_TRADE"}'


def test_open_position_rendering_is_readable():
    snapshot = _snapshot()
    snapshot["positions"].update({"open_positions_count": 1, "items": [{
        "symbol": "INFY", "quantity": 5, "entry_price": 1500.0, "ltp": 1512.5,
        "pnl": 62.5, "stop_loss": 1480.0, "target": 1540.0,
        "opened_at": (datetime.now(timezone.utc) - timedelta(minutes=8)).isoformat(),
    }]})
    text = format_live_monitor(snapshot)
    assert "Open: 1 / 10" in text
    assert "INFY: Qty 5 | Entry 1500.0 | LTP 1512.5 | P/L 62.5" in text
    assert "SL 1480.0 | Target 1540.0 | Age 8m" in text


def test_safety_flags_are_always_displayed():
    snapshot = _snapshot()
    snapshot["safety"].update({"live_not_allowed": False, "live_order_enabled": True, "real_broker_order_path_called": True, "credentials_printed": True})
    text = format_live_monitor(snapshot)
    assert "SAFETY" in text
    assert "Live: UNSAFE" in text
    assert "Real broker: CALLED" in text
    assert "Secrets: EXPOSED" in text


def test_human_monitor_redacts_secret_shaped_warning_text():
    snapshot = _snapshot()
    snapshot["runtime"]["warnings"] = ["authorization=private-value", "Bearer another-private-value"]
    text = format_live_monitor(snapshot)
    assert "private-value" not in text
    assert "another-private-value" not in text
    assert "authorization=[REDACTED]" in text
    assert "Bearer [REDACTED]" in text


def test_human_monitor_limits_warnings_and_symbols():
    snapshot = _snapshot()
    snapshot["runtime"]["warnings"] = ["warning one", "warning two", "warning three", "warning four"]
    text = format_live_monitor(snapshot)
    assert "warning one" in text and "warning two" in text and "warning three" in text
    assert "warning four" not in text
    assert "more (use --verbose)" in text
    assert "SYM0, SYM1, SYM2, SYM3, SYM4" in text
    assert "SYM5" not in text


def test_warning_only_contradiction_does_not_close_entry_gate():
    snapshot = _snapshot()
    warning = "CONTRADICTION_FINAL30_LOCKED_WITHOUT_PROVIDER:WARNING:historical provider state"
    snapshot["runtime"]["runtime_contradictions"] = [warning]

    text = format_live_monitor(snapshot)

    assert "Entry Gate: OPEN" in text
    assert "ENTRY BLOCKED" not in text
    assert warning in text


def test_entry_blocking_contradiction_closes_entry_gate():
    snapshot = _snapshot()
    blocker = "CONTRADICTION_PROVIDER_READY_WITHOUT_FINAL30_LOCK:ENTRY_BLOCKING:current mismatch"
    snapshot["runtime"]["runtime_contradictions"] = [blocker]

    text = format_live_monitor(snapshot)

    assert "Entry Gate: BLOCKED" in text
    assert f"ENTRY BLOCKED ❌: {blocker}" in text


def test_gate_blocker_is_not_masked_by_runtime_warning():
    snapshot = _snapshot()
    warning = "CONTRADICTION_FINAL30_LOCKED_WITHOUT_PROVIDER:WARNING:historical provider state"
    blocker = "CONTRADICTION_PROVIDER_READY_WITHOUT_FINAL30_LOCK:ENTRY_BLOCKING:current mismatch"
    snapshot["runtime"]["runtime_contradictions"] = [warning]
    snapshot["paper_entry_gate_report"]["runtime_contradictions"] = [blocker]

    text = format_live_monitor(snapshot)

    assert "Entry Gate: BLOCKED" in text
    assert blocker in text
    assert warning in text
