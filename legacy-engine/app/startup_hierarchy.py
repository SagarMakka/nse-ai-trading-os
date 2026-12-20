from __future__ import annotations

from typing import Any

from app.provider_readiness import provider_trading_ready
from app.runtime_contradictions import partition_runtime_contradictions
from app.startup_control_plane import canonical_next_action


LEVEL_NAMES = (
    "PAPER_SAFETY",
    "ENVIRONMENT_CREDENTIALS",
    "PREVIOUS_DAY_STATE",
    "PROVIDER_SESSION",
    "ADAPTIVE_UNIVERSE",
    "FINAL30",
    "MARKET_SESSION",
    "PAPER_BROKER_POSITIONS",
    "RUNTIME_CONTRADICTIONS",
    "AUTO_HEALER",
    "FINAL_DECISION",
)


def evaluate_startup_hierarchy(
    telemetry: dict[str, Any],
    *,
    hard_safety_blockers: list[str] | None = None,
    paper_entry_gate: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Return a read-only, ordered explanation of startup readiness."""
    provider = telemetry.get("provider") if isinstance(telemetry.get("provider"), dict) else {}
    final30 = telemetry.get("final30") if isinstance(telemetry.get("final30"), dict) else {}
    adaptive = telemetry.get("adaptive_universe") if isinstance(telemetry.get("adaptive_universe"), dict) else {}
    session = telemetry.get("session") if isinstance(telemetry.get("session"), dict) else {}
    state = telemetry.get("state") if isinstance(telemetry.get("state"), dict) else {}
    monitor = telemetry.get("fast_monitor") if isinstance(telemetry.get("fast_monitor"), dict) else {}
    gate = paper_entry_gate if isinstance(paper_entry_gate, dict) else {}

    levels: list[dict[str, Any]] = []

    def add(level: int, blockers: list[str] | None = None, warnings: list[str] | None = None, *, waiting: bool = False) -> None:
        blockers = list(dict.fromkeys(str(item) for item in (blockers or []) if item))
        warnings = list(dict.fromkeys(str(item) for item in (warnings or []) if item))
        status = "BLOCKED" if blockers else "WAITING" if waiting else "PASS"
        levels.append({"level": level, "name": LEVEL_NAMES[level], "status": status, "blockers": blockers, "warnings": warnings})

    add(0, hard_safety_blockers)

    provider_state = str(provider.get("provider_readiness_state") or "PROVIDER_NOT_READY").upper()
    credential_blockers = [provider_state] if provider_state == "PROVIDER_AUTH_FAILED" else []
    add(1, credential_blockers)

    state_blockers = [str(state.get("critical_state_reason") or "CRITICAL_RUNTIME_STATE_BLOCKED")] if state.get("critical_state_blocked") else []
    stale_files = state.get("stale_previous_day_state_files") or []
    add(2, state_blockers, [f"STALE_PREVIOUS_DAY_STATE:{name}" for name in stale_files])

    final30_trade_data_partial = bool(final30.get("exact_blocker")) and str(provider.get("provider_status") or "").upper() == "OK"
    provider_blockers = [] if provider_trading_ready(provider_state) or final30_trade_data_partial else [provider_state]
    add(3, provider_blockers, waiting=provider_state in {"PROVIDER_WARMING_UP", "PROVIDER_RATE_LIMITED"})

    adaptive_warnings: list[str] = []
    if adaptive.get("base_universe_status") in {"WEAK", "SAFE_FALLBACK", "FALLBACK_LIQUID"}:
        adaptive_warnings.append(f"BASE_UNIVERSE_{adaptive.get('base_universe_status')}")
    adaptive_blockers = []
    if telemetry.get("market_open") and final30.get("final_30_lock_status") != "LOCKED" and int(adaptive.get("active_universe_count") or 0) <= 0:
        adaptive_blockers.append(str(adaptive.get("exact_blocker") or "ADAPTIVE_ACTIVE_UNIVERSE_MISSING"))
    add(4, adaptive_blockers, adaptive_warnings)

    final30_blockers = []
    if final30.get("final_30_lock_status") != "LOCKED":
        final30_blockers.extend(final30.get("blockers") or ["FINAL30_NOT_LOCKED"])
    elif int(final30.get("final_30_count") or 0) != 30:
        final30_blockers.append("FINAL30_COUNT_NOT_30")
    elif int(final30.get("runtime_scan_symbols_count") or 0) != 30:
        final30_blockers.append("FINAL30_RUNTIME_SYMBOL_COUNT_NOT_30")
    elif final30.get("exact_blocker"):
        final30_blockers.append(str(final30.get("exact_blocker")))
    add(5, final30_blockers)

    add(6, waiting=not bool(telemetry.get("market_open")))

    position_blockers: list[str] = []
    if int(telemetry.get("open_positions_count") or 0) > 0 and monitor.get("monitor_blocking_new_entries"):
        position_blockers.append(str(monitor.get("monitor_block_reason") or "OPEN_POSITION_MONITOR_UNHEALTHY"))
    add(7, position_blockers)

    contradiction_blockers, contradiction_warnings = partition_runtime_contradictions(
        session.get("runtime_contradictions") or []
    )
    if session.get("duplicate_sessions_detected"):
        contradiction_blockers.append("DUPLICATE_PAPER_SESSION_BLOCKED")
    if session.get("legacy_sessions_detected"):
        contradiction_blockers.append("LEGACY_RUNTIME_CONFLICT_DETECTED")
    contradiction_blockers.extend(str(item) for item in gate.get("blockers") or [])
    add(8, contradiction_blockers, contradiction_warnings)

    add(9)
    blockers = [item for level in levels for item in level["blockers"]]
    ready = not blockers and bool(telemetry.get("market_open"))
    add(10, [] if ready else ["STARTUP_PREREQUISITES_INCOMPLETE"], waiting=not bool(telemetry.get("market_open")))
    first = next((level for level in levels if level["status"] != "PASS"), levels[-1])
    next_commands = {
        0: "nse-start-now",
        1: "nse-start-now",
        2: "env PYTHONPATH=. venv/bin/python scripts/operator_doctor.py --paper",
        3: "nse-market-open-validation --paper --no-auto-approval",
        4: "nse-market-open-validation --paper --no-auto-approval",
        5: "nse-market-open-validation --paper --no-auto-approval",
        6: "nse-start-now",
        7: "nse-paper-watch --once",
        8: "env PYTHONPATH=. venv/bin/python scripts/operator_doctor.py --paper",
        9: "nse-start-now",
        10: "nse-paper-tail --human" if session.get("canonical_paper_session_active") else "nse-start-now",
    }
    return {
        "levels": levels,
        "first_incomplete_level": first["level"],
        "first_incomplete_name": first["name"],
        "ready_for_paper_session": ready,
        "paper_session_running": bool(session.get("canonical_paper_session_active")),
        "blocking_reasons": list(dict.fromkeys(blockers)),
        "warning_reasons": list(dict.fromkeys(item for level in levels for item in level["warnings"])),
        "next_safe_command": canonical_next_action(next_commands[first["level"]]),
    }
