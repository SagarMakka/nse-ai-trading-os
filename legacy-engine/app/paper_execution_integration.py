from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from app.paper_execution_lifecycle import (
    LIFECYCLE_BLOCKED,
    LIFECYCLE_EXIT_REQUIRED,
    LIFECYCLE_EXITED_CLEAN,
    LIFECYCLE_INVALID,
    LIFECYCLE_MONITOR_STALE,
    LIFECYCLE_NO_POSITION,
    LIFECYCLE_POSITION_OPEN_MONITORED,
    MONITOR_FAST_MONITOR_READY,
    MONITOR_FAST_MONITOR_STALE,
    MONITOR_HEARTBEAT_MISSING,
    MONITOR_INVALID,
    MONITOR_NO_OPEN_POSITIONS,
    MONITOR_PROVIDER_FAILED,
    PaperExecutionLifecycleReport,
    build_paper_execution_lifecycle_report,
)

NEXT_CHECK_PAPER_EXIT_LIFECYCLE = "CHECK_PAPER_EXIT_LIFECYCLE"
NEXT_CHECK_FAST_MONITOR = "CHECK_FAST_MONITOR"
NEXT_CHECK_POSITION_PROTECTION = "CHECK_POSITION_PROTECTION"

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"


def _read_json(name: str, default: Any = None) -> Any:
    try:
        path = DATA / name
        if not path.exists():
            return default
        return json.loads(path.read_text())
    except Exception:
        return default


def _load_orders() -> list[dict[str, Any]]:
    raw = _read_json("orders.json", []) or []
    return raw if isinstance(raw, list) else []


def _load_positions() -> list[dict[str, Any]]:
    raw = _read_json("positions.json", []) or []
    return raw if isinstance(raw, list) else []


def _load_ltp_map() -> dict[str, float]:
    raw = _read_json("dhan_ltp_cache.json", {}) or {}
    if not isinstance(raw, dict):
        return {}
    prices = raw.get("prices") if isinstance(raw.get("prices"), dict) else {}
    out: dict[str, float] = {}
    for symbol, price in prices.items():
        try:
            if isinstance(price, (int, float)):
                out[str(symbol).upper()] = float(price)
        except Exception:
            continue
    return out


def _load_monitor_status() -> dict[str, Any] | str:
    heartbeat = _read_json("position_monitor_heartbeat.json", {}) or {}
    if isinstance(heartbeat, dict) and heartbeat:
        return heartbeat
    return ""


def build_read_only_paper_execution_lifecycle_report() -> PaperExecutionLifecycleReport:
    return build_paper_execution_lifecycle_report(
        orders=_load_orders(),
        positions=_load_positions(),
        monitor_status=_load_monitor_status(),
        ltp_map=_load_ltp_map(),
    )


def paper_execution_lifecycle_summary(
    report: PaperExecutionLifecycleReport | None = None,
) -> dict[str, Any]:
    report = report or PaperExecutionLifecycleReport()
    monitor = report.monitor_lifecycle
    exit_required = report.lifecycle_status == LIFECYCLE_EXIT_REQUIRED
    monitor_blocking = bool(
        report.open_positions_count > 0
        and monitor.monitor_status in {
            MONITOR_FAST_MONITOR_STALE,
            MONITOR_HEARTBEAT_MISSING,
            MONITOR_PROVIDER_FAILED,
            MONITOR_INVALID,
        }
    )
    missing_stop = any("MISSING_STOP_LOSS" in (p.blockers or []) for p in report.position_lifecycles)
    missing_target = any("MISSING_TARGET" in (p.blockers or []) for p in report.position_lifecycles)
    live_path_touched = any(o.live_path_touched for o in report.order_lifecycles)
    invalid_state = bool(report.lifecycle_status in {LIFECYCLE_INVALID, LIFECYCLE_BLOCKED})

    should_block = bool(
        monitor_blocking
        or missing_stop
        or missing_target
        or exit_required
        or live_path_touched
        or invalid_state
    )
    exit_attention = bool(exit_required)

    next_action = report.next_safe_action or "CHECK_PAPER_SESSION"
    if exit_attention:
        next_action = NEXT_CHECK_PAPER_EXIT_LIFECYCLE
    elif monitor_blocking:
        next_action = NEXT_CHECK_FAST_MONITOR
    elif missing_stop or missing_target:
        next_action = NEXT_CHECK_POSITION_PROTECTION

    return {
        "lifecycle_status": report.lifecycle_status,
        "open_positions_count": report.open_positions_count,
        "active_symbols": list(report.active_symbols),
        "fast_monitor_status": monitor.monitor_status,
        "fast_monitor_heartbeat_age_seconds": monitor.heartbeat_age_seconds,
        "open_position_protection_status": monitor.protection_status,
        "stale_monitor_fail_safe_action": monitor.stale_monitor_fail_safe_action,
        "stale_monitor_squareoff_selected": monitor.stale_monitor_squareoff_selected,
        "monitor_blocking_new_entries": monitor_blocking,
        "paper_exit_attention_required": exit_attention,
        "should_block_due_to_execution_lifecycle": should_block,
        "paper_entry_allowed": False if should_block else bool(report.paper_entry_allowed),
        "paper_exit_allowed": bool(report.paper_exit_allowed),
        "missing_stop_loss": missing_stop,
        "missing_target": missing_target,
        "live_path_touched": live_path_touched,
        "can_execute_live_exit": False,
        "exit_required_count": sum(1 for e in report.exit_lifecycles if e.can_execute_paper_exit),
        "already_executed_exit_count": sum(1 for e in report.exit_lifecycles if e.already_executed),
        "primary_blocker": report.primary_blocker,
        "blockers": list(report.blockers),
        "warnings": list(report.warnings),
        "next_safe_action": next_action,
        "evidence_summary": report.evidence_summary,
    }


def lifecycle_status_line(summary: dict[str, Any] | None = None) -> str:
    summary = summary or paper_execution_lifecycle_summary()
    return (
        f"PAPER_EXECUTION_LIFECYCLE: {summary.get('lifecycle_status') or LIFECYCLE_NO_POSITION} "
        f"OPEN_POSITIONS: {summary.get('open_positions_count', 0)} "
        f"FAST_MONITOR: {summary.get('fast_monitor_status') or MONITOR_NO_OPEN_POSITIONS} "
        f"EXIT_ATTENTION_REQUIRED: {str(bool(summary.get('paper_exit_attention_required'))).lower()} "
        f"NEXT_SAFE_ACTION: {summary.get('next_safe_action') or 'CHECK_PAPER_SESSION'}"
    )


__all__ = [
    "NEXT_CHECK_FAST_MONITOR",
    "NEXT_CHECK_PAPER_EXIT_LIFECYCLE",
    "NEXT_CHECK_POSITION_PROTECTION",
    "build_read_only_paper_execution_lifecycle_report",
    "paper_execution_lifecycle_summary",
    "lifecycle_status_line",
]
