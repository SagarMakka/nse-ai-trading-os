#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.decision_journal import (
    CP10_VERSION,
    LEARNING_HIGH_SIGNAL,
    LEARNING_LOW_SIGNAL,
    LEARNING_NOISY,
    LEARNING_DUPLICATE,
    LEARNING_STALE,
    LEARNING_INVALID,
    LEARNING_NOT_ELIGIBLE,
    inspect_learning_files,
    build_decision_journal_report,
    journal_report_to_dict,
    cleanup_report_to_dict,
)

IST = ZoneInfo("Asia/Kolkata")
DATA = ROOT / "data"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _read_json(name: str) -> Any:
    try:
        path = DATA / name
        if not path.exists():
            return None
        raw = path.read_text()
        if not raw.strip():
            return None
        return json.loads(raw)
    except Exception:
        return None


def _build_events_from_state() -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []

    order_raw = _read_json("orders.json")
    if isinstance(order_raw, list):
        for item in order_raw:
            if isinstance(item, dict):
                ev = _order_to_event(item)
                if ev:
                    events.append(ev)

    pos_raw = _read_json("positions.json")
    if isinstance(pos_raw, list):
        for item in pos_raw:
            if isinstance(item, dict):
                ev = _position_to_event(item)
                if ev:
                    events.append(ev)

    state = _read_json("paper_session_state.json")
    if isinstance(state, dict):
        ev = _state_to_event(state)
        if ev:
            events.append(ev)

    return events


def _order_to_event(item: dict[str, Any]) -> dict[str, Any] | None:
    symbol = str(item.get("symbol") or item.get("trading_symbol") or "").upper()
    side = str(item.get("side") or item.get("direction") or "").upper()
    status = str(item.get("status") or "").upper()
    blocked = bool(item.get("blocked"))
    live_path = bool(item.get("real_broker_order_path_called"))
    qty = int(item.get("quantity") or item.get("qty") or 0)

    if not symbol:
        return None

    event_type = "UNKNOWN"
    blocker_code = "ORDER_STATUS_UNKNOWN"
    reason = "ORDER_STATUS_UNKNOWN"
    allowed = False

    if live_path:
        event_type = "PAPER_ORDER_BLOCKED"
        blocker_code = "REAL_BROKER_ORDER_PATH_CALLED"
        reason = "REAL_BROKER_ORDER_PATH_CALLED"
        allowed = False
    elif blocked or status in ("REJECTED", "BLOCKED"):
        event_type = "PAPER_ORDER_BLOCKED"
        blocker_code = str(item.get("entry_rejected_reason") or status)
        reason = str(item.get("entry_rejected_reason") or status)
        allowed = False
    elif status in ("ORDER_PLACED", "PLACED", "FILLED", "EXECUTED", "COMPLETE", "COMPLETED"):
        event_type = "PAPER_ORDER_PLACED"
        blocker_code = "ALLOWED"
        reason = "ORDER_PLACED"
        allowed = True

    return {
        "schema_version": CP10_VERSION,
        "event_id": f"cli|{symbol}|{_now_iso()[:19]}",
        "generated_at": _now_iso(),
        "trading_date": datetime.now(IST).date().isoformat(),
        "symbol": symbol,
        "event_type": event_type,
        "allowed": allowed,
        "blocker_code": blocker_code,
        "reason_code": reason,
        "human_message": f"{event_type} for {symbol} ({side}) qty={qty}",
        "source_component": "cli.state_reader",
        "source_schema": "scripts.decision_journal_check",
        "learning_eligible": not live_path,
        "learning_quality": "NOT_ELIGIBLE" if live_path else "LOW_SIGNAL",
    }


def _position_to_event(item: dict[str, Any]) -> dict[str, Any] | None:
    symbol = str(item.get("symbol") or item.get("trading_symbol") or "").upper()
    status = str(item.get("status") or "").upper()
    side = str(item.get("side") or item.get("direction") or "").upper()

    if not symbol or status not in ("OPEN", "EXITED", "CLOSED", "SQUARED_OFF"):
        return None

    event_type = "POSITION_OPENED" if status == "OPEN" else "EXITED"
    return {
        "schema_version": CP10_VERSION,
        "event_id": f"cli|{symbol}|{_now_iso()[:19]}",
        "generated_at": _now_iso(),
        "trading_date": datetime.now(IST).date().isoformat(),
        "symbol": symbol,
        "event_type": event_type,
        "allowed": True,
        "blocker_code": "ALLOWED",
        "reason_code": f"POSITION_{status}",
        "human_message": f"Position {symbol} {side} {status}",
        "source_component": "cli.state_reader",
        "source_schema": "scripts.decision_journal_check",
        "learning_eligible": True,
        "learning_quality": "HIGH_SIGNAL",
    }


def _state_to_event(state: dict[str, Any]) -> dict[str, Any] | None:
    status = str(state.get("status") or "").upper()
    if "EOD" in status or "CLOSED" in status or "STOPPED" in status:
        return {
            "schema_version": CP10_VERSION,
            "event_id": f"cli|session|{_now_iso()[:19]}",
            "generated_at": _now_iso(),
            "trading_date": datetime.now(IST).date().isoformat(),
            "symbol": "",
            "event_type": "SESSION_CLOSED",
            "allowed": False,
            "blocker_code": "SESSION_CLOSED_CLEAN",
            "reason_code": status,
            "human_message": f"Session closed ({status})",
            "source_component": "cli.state_reader",
            "source_schema": "scripts.decision_journal_check",
            "learning_eligible": True,
            "learning_quality": "HIGH_SIGNAL",
        }
    return None


def _build_journal_report() -> dict[str, Any]:
    raw_events = _build_events_from_state()
    event_objs = []
    for e in raw_events:
        from app.decision_journal import DecisionEvent
        obj = DecisionEvent(**{k: v for k, v in e.items() if k in DecisionEvent.__dataclass_fields__})
        event_objs.append(obj)

    report = build_decision_journal_report(event_objs, dry_run=True)
    return journal_report_to_dict(report)


def _build_cleanup_report() -> dict[str, Any]:
    report = inspect_learning_files(dry_run=True)
    return cleanup_report_to_dict(report)


def _print_human(report: dict[str, Any], label: str) -> None:
    print(f"\n=== CP10 {label} ===")
    print(f"  Timestamp:      {report.get('generated_at', '?')[:19]}")
    print(f"  Dry-run:        {report.get('dry_run', True)}")
    print(f"  Version:        {report.get('schema_version', '?')}")

    if "total_events" in report:
        j = report
        print(f"\n  --- Journal Report ---")
        print(f"  Total events:             {j.get('total_events', 0)}")
        print(f"  Learning eligible:        {j.get('learning_eligible_count', 0)}")
        print(f"  High signal:              {j.get('high_signal_count', 0)}")
        print(f"  Noisy:                    {j.get('noisy_count', 0)}")
        print(f"  Duplicate:                {j.get('duplicate_count', 0)}")
        print(f"  Stale:                    {j.get('stale_count', 0)}")
        print(f"  Invalid:                  {j.get('invalid_count', 0)}")
        print(f"  Symbols:                  {j.get('symbols_seen', [])}")
        print(f"  Event types:              {json.dumps(j.get('event_type_counts', {}))}")
        print(f"  Blockers:                 {json.dumps(j.get('blocker_code_counts', {}))}")
        print(f"  Warnings:                 {j.get('warnings', [])}")
        print(f"  Next action:              {j.get('next_safe_action', '?')}")

    if "files_inspected" in report:
        c = report
        print(f"\n  --- Learning Cleanup Report ---")
        print(f"  Files inspected:          {len(c.get('files_inspected', []))}")
        print(f"  Total records seen:       {c.get('total_records_seen', 0)}")
        print(f"  Valid records:            {c.get('valid_records', 0)}")
        print(f"  Duplicate records:        {c.get('duplicate_records', 0)}")
        print(f"  Stale records:            {c.get('stale_records', 0)}")
        print(f"  Noisy records:            {c.get('noisy_records', 0)}")
        print(f"  Invalid records:          {c.get('invalid_records', 0)}")
        print(f"  Oversized files:          {c.get('oversized_files', [])}")
        print(f"  Safe to apply:            {c.get('safe_to_apply', False)}")
        print(f"  No data deleted:          {c.get('no_data_deleted', True)}")
        print(f"  Proposed actions:         {c.get('proposed_actions', [])}")
        print(f"  Blockers:                 {c.get('blockers', [])}")
        print(f"  Warnings:                 {c.get('warnings', [])}")

        for fi in c.get("files_inspected", []):
            fn = fi.get("file_name", "?")
            sz = fi.get("size_bytes", 0)
            rc = fi.get("records_count", 0)
            vr = fi.get("valid_records", 0)
            dr = fi.get("duplicate_records", 0)
            sr = fi.get("stale_records", 0)
            nr = fi.get("noisy_records", 0)
            ir = fi.get("invalid_records", 0)
            ov = " OVERSIZED" if fi.get("oversized") else ""
            w = ",".join(fi.get("warnings", []))
            extra = f" WARN:{w}" if w else ""
            print(f"    {fn:40s} {sz:>8,d}B  rec={rc} valid={vr} dup={dr} stale={sr} noisy={nr} invalid={ir}{ov}{extra}")


def main() -> int:
    parser = argparse.ArgumentParser(description="CP10 Decision Journal Check")
    parser.add_argument("--json", action="store_true", help="Output JSON report")
    parser.add_argument("--human", action="store_true", help="Output human-readable report")
    parser.add_argument("--dry-run-cleanup", action="store_true", help="Dry-run learning file inspection")
    args = parser.parse_args()

    if args.dry_run_cleanup or not (args.json or args.human):
        args.human = True

    journal_report = _build_journal_report()
    cleanup_report = _build_cleanup_report()

    if args.json:
        output = {
            "cp10_version": CP10_VERSION,
            "source": "decision_journal_check",
            "timestamp": _now_iso(),
            "journal_report": journal_report,
            "cleanup_report": cleanup_report,
        }
        print(json.dumps(output, indent=2, default=str))
    else:
        _print_human(journal_report, "Decision Journal + Learning Cleanup Report")
        _print_human(cleanup_report, "Learning Cleanup Report")

    return 0


if __name__ == "__main__":
    sys.exit(main())
