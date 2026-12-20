from __future__ import annotations

from pathlib import Path
from typing import Any

import scripts.live_console as lc
from app.paper_auto_approval_state import AUTO_APPROVAL_WITHOUT_SESSION_BLOCKER
from app.paper_runtime_lifecycle import NO_SESSION, SESSION_RUNNING
from app.startup_coordinator import StartupEvidence, decide_startup_state


def _symbols(n: int = 30) -> list[str]:
    return [f"SYM{i:02d}" for i in range(1, n + 1)]


def _evidence(**overrides: Any) -> StartupEvidence:
    data: dict[str, Any] = {
        "trading_date": "2026-07-10",
        "market_phase": "MARKET_OPEN",
        "market_open": True,
        "trading_mode": "PAPER",
        "live_not_allowed": True,
        "live_order_enabled": False,
        "allow_live_trading": False,
        "real_broker_order_path_called": False,
        "credentials_printed": False,
        "provider_status": "OK",
        "provider_readiness_state": "CORE_DATA_READY",
        "fresh_ltp_count": 30,
        "missing_ltp_count": 0,
        "stale_ltp_count": 0,
        "fresh_candle_count": 30,
        "missing_candle_count": 0,
        "stale_candle_count": 0,
        "market_data_router": {
            "data_router_status": "ROUTER_READY",
            "ready_for_entry_count": 30,
            "next_action": "NONE",
        },
        "final30_lock_status": "LOCKED",
        "final30_source_mode": "CURRENT_SNAPSHOT",
        "final30_freshness_class": "CURRENT",
        "final30_current_vs_historical": "CURRENT_TRADING_DAY_TRUTH",
        "final30_can_greenlight_today": True,
        "final30_count": 30,
        "final30_symbols": _symbols(),
        "verified_snapshot_status": "FINAL30_TRADE_DATA_READY",
        "trade_data_ready_count": 22,
        "threshold": 20,
        "trade_data_status": "FINAL30_TRADE_DATA_READY",
        "paper_session_state": "STOPPED",
        "paper_session_source_mode": "CURRENT_SNAPSHOT",
        "paper_session_freshness_class": "CURRENT",
        "paper_session_current_vs_historical": "CURRENT_TRADING_DAY_TRUTH",
        "paper_session_process_active_now": False,
        "paper_auto_approval_state": "STOPPED",
        "paper_lifecycle_status": NO_SESSION,
        "paper_lifecycle_blockers": [],
        "paper_lifecycle_next_safe_action": "START_PAPER_SESSION",
        "monitor_state": "NO_OPEN_POSITIONS",
        "monitor_blocking_new_entries": False,
        "open_positions": 0,
    }
    data.update(overrides)
    return StartupEvidence(**data)


def _console(
    evidence: StartupEvidence,
    *,
    options: lc.LiveConsoleOptions | None = None,
    validation_result: dict[str, Any] | None = None,
) -> tuple[lc.LiveConsole, list[tuple[str, Any, bool]]]:
    calls: list[tuple[str, Any, bool]] = []

    def repair(action, ev, dry_run):
        calls.append(("repair", action, dry_run))
        return {"action": action.value, "status": "OK", "dry_run": dry_run}

    def validate(ev, decision, dry_run):
        calls.append(("validate", "MARKET_OPEN_VALIDATION", dry_run))
        return validation_result or {
            "action": "MARKET_OPEN_VALIDATION",
            "status": "PASS",
            "validation_status": "PASS",
            "dry_run": dry_run,
        }

    def start_session(ev, dry_run):
        calls.append(("start_session", "START_PAPER_SESSION", dry_run))
        return {"status": "PAPER_SESSION_START_REQUESTED", "canonical_session_restarted": not dry_run}

    def neutralize(ev, dry_run):
        calls.append(("neutralize", "AUTO_APPROVAL_WITHOUT_SESSION", dry_run))
        return {"status": "NEUTRALIZED", "STALE_AUTO_APPROVAL_NEUTRALIZED": True, "dry_run": dry_run}

    def activate_auto(ev, dry_run):
        calls.append(("activate_auto", "PAPER_AUTO_APPROVAL", dry_run))
        return {"activated": not dry_run, "reason": "STARTUP_GATE_APPROVAL_ACTIVATED"}

    actions = lc.LiveConsoleActions(
        collect_evidence=lambda: evidence,
        decide=decide_startup_state,
        repair=repair,
        validate_startup=validate,
        start_session=start_session,
        neutralize_auto_approval=neutralize,
        activate_auto_approval=activate_auto,
        sleep=lambda _seconds: None,
        monotonic=lambda: 0.0,
    )
    return lc.LiveConsole(options or lc.LiveConsoleOptions(), actions), calls


def test_live_console_waits_premarket() -> None:
    console, calls = _console(
        _evidence(
            market_open=False,
            market_phase="PRE_MARKET",
            final30_lock_status="MISSING",
            final30_count=0,
            final30_can_greenlight_today=False,
            trade_data_ready_count=0,
        )
    )

    cycle = console.step()

    assert cycle.snapshot.state == lc.LiveConsoleState.WAIT_FOR_MARKET_OPEN
    assert cycle.snapshot.next_action == "WAIT_FOR_MARKET_OPEN"
    assert cycle.terminal is False
    assert calls == []


def test_live_console_runs_provider_warmup() -> None:
    console, calls = _console(
        _evidence(
            provider_status="NO_DATA",
            provider_readiness_state="PROVIDER_NOT_READY",
            final30_lock_status="MISSING",
            final30_count=0,
            final30_can_greenlight_today=False,
            trade_data_ready_count=0,
            verified_snapshot_status="UNKNOWN",
        )
    )

    cycle = console.step()

    assert cycle.snapshot.state == lc.LiveConsoleState.PROVIDER_WARMUP
    assert calls == [("repair", lc.RepairAction.RUN_PROVIDER_WARMUP, False)]


def test_final30_market_candle_warmup_triggers_hydration_retry_not_terminal() -> None:
    console, calls = _console(
        _evidence(
            final30_can_greenlight_today=False,
            trade_data_ready_count=0,
            trade_data_status="FINAL30_NOT_TRADE_READY",
            verified_snapshot_status="FINAL30_NOT_TRADE_READY",
            verified_snapshot_blocker="MARKET_CANDLE_WARMUP",
            trade_data_blocker="MARKET_CANDLE_WARMUP",
            fresh_ltp_count=30,
            fresh_candle_count=0,
            missing_candle_count=30,
            market_data_router={
                "data_router_status": "ROUTER_PARTIAL",
                "ready_for_entry_count": 0,
                "next_action": "RUN_FINAL30_CANDLE_HYDRATION",
            },
        )
    )

    cycle = console.step()

    assert cycle.snapshot.state == lc.LiveConsoleState.MARKET_CANDLE_WARMUP
    assert cycle.snapshot.next_action == "RUN_FINAL30_CANDLE_HYDRATION"
    assert cycle.terminal is False
    assert calls == [("repair", lc.RepairAction.RUN_FINAL30_CANDLE_HYDRATION, False)]


def test_final30_trade_ready_starts_paper_session() -> None:
    console, calls = _console(_evidence())

    cycle = console.step()

    assert cycle.snapshot.state == lc.LiveConsoleState.PAPER_SESSION_STARTING
    assert calls == [
        ("validate", "MARKET_OPEN_VALIDATION", False),
        ("start_session", "START_PAPER_SESSION", False),
    ]


def test_validation_failure_blocks_paper_session_start() -> None:
    console, calls = _console(
        _evidence(),
        validation_result={
            "action": "MARKET_OPEN_VALIDATION",
            "status": "FAIL",
            "validation_status": "FAIL",
            "reason": "RUNTIME_CONTRADICTIONS_PRESENT",
            "next_safe_command": "nse-market-open-validation --paper --hydrate-and-validate",
        },
    )

    cycle = console.step()

    assert cycle.snapshot.state == lc.LiveConsoleState.VALIDATION
    assert cycle.snapshot.active_blocker == "RUNTIME_CONTRADICTIONS_PRESENT"
    assert cycle.snapshot.next_action == "nse-market-open-validation --paper --hydrate-and-validate"
    assert calls == [("validate", "MARKET_OPEN_VALIDATION", False)]


def test_start_request_is_not_duplicated_before_runtime_revalidation() -> None:
    console, calls = _console(_evidence())

    first = console.step()
    second = console.step()

    assert first.snapshot.state == lc.LiveConsoleState.PAPER_SESSION_STARTING
    assert second.snapshot.state == lc.LiveConsoleState.PAPER_SESSION_STARTING
    assert second.snapshot.next_action == "REVALIDATE_PAPER_SESSION"
    assert calls == [
        ("validate", "MARKET_OPEN_VALIDATION", False),
        ("start_session", "START_PAPER_SESSION", False),
    ]


def test_session_not_running_with_gates_not_ready_does_not_start_session() -> None:
    console, calls = _console(
        _evidence(
            market_data_router={
                "data_router_status": "ROUTER_PARTIAL",
                "ready_for_entry_count": 0,
                "next_action": "RUN_FINAL30_CANDLE_HYDRATION",
            }
        )
    )

    cycle = console.step()

    assert cycle.snapshot.state == lc.LiveConsoleState.FINAL30_TRADE_READY
    assert cycle.snapshot.active_blocker == "ROUTER_READY_FOR_ENTRY_BELOW_THRESHOLD"
    assert calls == []


def test_auto_approval_without_session_triggers_neutralizer() -> None:
    console, calls = _console(
        _evidence(
            paper_auto_approval_state=AUTO_APPROVAL_WITHOUT_SESSION_BLOCKER,
            paper_lifecycle_blockers=["AUTO_APPROVAL_WITHOUT_SESSION"],
        )
    )

    cycle = console.step()

    assert cycle.snapshot.state == lc.LiveConsoleState.PRECHECK
    assert cycle.snapshot.next_action == lc.STALE_AUTO_APPROVAL_NEUTRALIZER_COMMAND
    assert calls == [("neutralize", "AUTO_APPROVAL_WITHOUT_SESSION", False)]


def test_open_position_prevents_new_session() -> None:
    console, calls = _console(_evidence(open_positions=1))

    cycle = console.step()

    assert cycle.snapshot.state == lc.LiveConsoleState.MONITORING
    assert cycle.snapshot.next_action == "MONITOR_OPEN_POSITION"
    assert calls == []


def test_duplicate_active_session_is_not_started() -> None:
    console, calls = _console(
        _evidence(
            paper_session_state="PAPER_SESSION_RUNNING",
            paper_session_process_active_now=True,
            paper_lifecycle_status=SESSION_RUNNING,
        ),
        options=lc.LiveConsoleOptions(no_auto_approval=True),
    )

    cycle = console.step()

    assert cycle.snapshot.state == lc.LiveConsoleState.MONITORING
    assert ("start_session", "START_PAPER_SESSION", False) not in calls


def test_true_provider_auth_blocker_stops_with_exact_reason() -> None:
    console, calls = _console(
        _evidence(
            provider_status="PROVIDER_AUTH_FAILED",
            provider_readiness_state="PROVIDER_AUTH_FAILED",
            provider_error_summary="AUTH_FAILED_OR_IP_BLOCKED",
            final30_lock_status="MISSING",
            final30_count=0,
            final30_can_greenlight_today=False,
            trade_data_ready_count=0,
            verified_snapshot_status="UNKNOWN",
        )
    )

    cycle = console.step()

    assert cycle.snapshot.state == lc.LiveConsoleState.TRUE_EXTERNAL_PROVIDER_BLOCKER
    assert cycle.snapshot.active_blocker == "TRUE_EXTERNAL_DHAN_AUTH_BLOCKER"
    assert cycle.terminal is True
    assert cycle.exit_code == 3
    assert calls == []


def test_live_console_source_has_no_live_order_path() -> None:
    source = Path("scripts/live_console.py").read_text()

    forbidden = ["dhan_broker", "broker_router", "place_order", "submit_order", "/orders"]
    assert not any(token in source for token in forbidden)


def test_live_console_wrapper_does_not_source_env_or_stage_data() -> None:
    source = Path("scripts/live_console.py").read_text() + Path("scripts/nse_live_console.sh").read_text()

    assert ".env" not in source
    assert "git add data" not in source
    assert "data/**" not in source


def test_status_output_is_bounded() -> None:
    console, _calls = _console(
        _evidence(
            market_open=False,
            market_phase="PRE_MARKET",
            final30_lock_status="MISSING",
            final30_count=0,
            final30_can_greenlight_today=False,
            trade_data_ready_count=0,
        )
    )

    text = lc.render_dashboard(console.step().snapshot)

    assert len(text) < 1800
    assert len(text.splitlines()) <= 12
