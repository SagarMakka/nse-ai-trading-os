#!/usr/bin/env python3
"""CP9: Paper Execution Lifecycle Graph — read-only CLI.

Reads local cache only.
Never calls Dhan live API.
Never writes files.
Never prints secrets.
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.paper_execution_lifecycle import (
    LIFECYCLE_NO_POSITION,
    LIFECYCLE_POSITION_OPEN_MONITORED,
    LIFECYCLE_MONITOR_STALE,
    LIFECYCLE_EXIT_REQUIRED,
    LIFECYCLE_EXITED_CLEAN,
    LIFECYCLE_BLOCKED,
    build_paper_execution_lifecycle_report,
    lifecycle_report_to_dict,
)
from app.paper_execution_integration import paper_execution_lifecycle_summary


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


def _load_ltp_cache() -> dict[str, float]:
    raw = _read_json("dhan_ltp_cache.json", {}) or {}
    if not isinstance(raw, dict):
        return {}
    prices = raw.get("prices") if isinstance(raw.get("prices"), dict) else {}
    return {str(k).upper(): float(v) for k, v in prices.items() if isinstance(v, (int, float))}


def _load_monitor_status() -> dict[str, Any] | str:
    heartbeat = _read_json("position_monitor_heartbeat.json", {}) or {}
    if not isinstance(heartbeat, dict) or not heartbeat:
        return "NO_MONITOR_HEARTBEAT"
    return heartbeat


def main() -> None:
    flags = set(sys.argv[1:])
    use_json = "--json" in flags
    use_human = "--human" in flags or not use_json
    dry_run = "--dry-run" in flags

    now = datetime.now(timezone.utc)

    orders = _load_orders()
    positions = _load_positions()
    ltp_map = _load_ltp_cache()
    monitor_status = _load_monitor_status()

    if dry_run:
        orders = orders[:1]
        positions = positions[:1]

    report = build_paper_execution_lifecycle_report(
        orders=orders,
        positions=positions,
        monitor_status=monitor_status,
        now=now,
        ltp_map=ltp_map,
    )

    if use_json:
        output = {
            "cp9_version": "cp9-v1",
            "source": "paper_execution_lifecycle_check",
            "timestamp": now.isoformat(),
            "dry_run": dry_run,
            "report": lifecycle_report_to_dict(report),
        }
        print(json.dumps(output, indent=2, default=str))
        return

    def _lifecycle_icon(status: str) -> str:
        icons = {
            LIFECYCLE_NO_POSITION: "OK",
            LIFECYCLE_POSITION_OPEN_MONITORED: "MONITORED",
            LIFECYCLE_MONITOR_STALE: "STALE",
            LIFECYCLE_EXIT_REQUIRED: "EXIT",
            LIFECYCLE_EXITED_CLEAN: "EXITED",
            LIFECYCLE_BLOCKED: "BLOCKED",
        }
        return icons.get(status, status)

    summary = paper_execution_lifecycle_summary(report)
    print(f"CP9 Paper Execution Lifecycle")
    print(f"  PAPER_EXECUTION_LIFECYCLE: {summary['lifecycle_status']}")
    print(f"  OPEN_POSITIONS:  {summary['open_positions_count']}")
    print(f"  FAST_MONITOR:    {summary['fast_monitor_status']}")
    print(f"  EXIT_ATTENTION_REQUIRED: {str(summary['paper_exit_attention_required']).lower()}")
    print(f"  NEXT_SAFE_ACTION: {summary['next_safe_action']}")
    print(f"  Status:           {_lifecycle_icon(report.lifecycle_status)}  {report.lifecycle_status}")
    print(f"  Open positions:   {report.open_positions_count}")
    print(f"  Active symbols:   {', '.join(report.active_symbols) or '-'}")
    print(f"  Paper entry:      {'ALLOWED' if report.paper_entry_allowed else 'BLOCKED'}")
    print(f"  Paper exit:       {'ALLOWED' if report.paper_exit_allowed else 'BLOCKED'}")
    if report.primary_blocker:
        print(f"  Primary blocker:  {report.primary_blocker}")
    if report.blockers:
        print(f"  Blockers:         {'; '.join(report.blockers)}")
    if report.warnings:
        print(f"  Warnings:         {'; '.join(report.warnings)}")
    print(f"  Next action:      {report.next_safe_action}")
    hb_age = (
        f"{report.monitor_lifecycle.heartbeat_age_seconds}s"
        if report.monitor_lifecycle.heartbeat_age_seconds is not None
        else "-"
    )
    print(f"  Monitor:          {report.monitor_lifecycle.monitor_status}  hb_age={hb_age}")
    positions_flat = "  Positions:"
    for pl in report.position_lifecycles:
        sl_str = f"sl={pl.stop_loss}" if pl.stop_loss else "no_sl"
        tp_str = f"tp={pl.target}" if pl.target else "no_tp"
        print(f"    {pl.symbol:<12s} {pl.position_status:<10s} qty={pl.quantity} "
              f"entry={pl.entry_price} {sl_str} {tp_str}")
    for el in report.exit_lifecycles:
        if el.can_execute_paper_exit or el.already_executed:
            print(f"    Exit: {el.symbol} {el.exit_status} key={el.idempotency_key[:12]}...")
    print(f"  Evidence:         {report.evidence_summary}")
    print(f"  Dry-run:          {dry_run}")


if __name__ == "__main__":
    main()
