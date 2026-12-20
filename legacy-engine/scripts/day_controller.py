#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.day_controller import run_once, status as controller_status


def _fmt(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, list):
        return ", ".join(str(v) for v in value) or "-"
    return "-" if value is None else str(value)


def format_status(report: dict[str, Any]) -> str:
    return "\n".join(
        [
            "DAY CONTROLLER",
            f"controller_status: {_fmt(report.get('controller_status') or report.get('auto_healer_status'))}",
            f"health_classification: {_fmt(report.get('health_classification'))}",
            f"day_state: {_fmt(report.get('day_state'))}",
            f"market_open: {_fmt(report.get('market_open'))}",
            f"provider_readiness_state: {_fmt(report.get('provider_readiness_state'))}",
            f"final_30_lock_status: {_fmt(report.get('final_30_lock_status'))}",
            f"final_30_count: {_fmt(report.get('final_30_count'))}",
            f"paper_session_active: {_fmt(report.get('paper_session_active'))}",
            f"legacy_sessions_detected: {_fmt(report.get('legacy_sessions_detected'))}",
            f"duplicate_sessions_detected: {_fmt(report.get('duplicate_sessions_detected'))}",
            f"runtime_consistency: {_fmt(report.get('runtime_consistency'))}",
            f"runtime_contradictions: {_fmt(report.get('runtime_contradictions'))}",
            f"fast_monitor_status: {_fmt(report.get('fast_monitor_status'))}",
            f"current_blockers: {_fmt(report.get('current_blockers'))}",
            f"next_safe_command: {_fmt(report.get('next_safe_command'))}",
            f"live_order_enabled: {_fmt(report.get('live_order_enabled'))}",
            f"allow_live_trading: {_fmt(report.get('allow_live_trading'))}",
            f"real_broker_order_path_called: {_fmt(report.get('real_broker_order_path_called'))}",
            f"credentials_printed: {_fmt(report.get('credentials_printed'))}",
        ]
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="PAPER-only deterministic day controller.")
    parser.add_argument("--status", action="store_true")
    parser.add_argument("--no-heal", action="store_true")
    parser.add_argument("--simulate-market-open", action="store_true")
    parser.add_argument(
        "--state-root",
        help="Required non-production state root for --simulate-market-open.",
    )
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    if args.state_root and not args.simulate_market_open:
        parser.error("--state-root requires --simulate-market-open")
    report = (
        controller_status(
            simulate_market_open=args.simulate_market_open,
            state_root=args.state_root,
        )
        if args.status
        else run_once(
            no_heal=args.no_heal,
            simulate_market_open=args.simulate_market_open,
            state_root=args.state_root,
        )
    )
    if args.json:
        print(json.dumps(report, indent=2, default=str))
    else:
        print(format_status(report))
    return 0 if report.get("health_classification") in {"GREEN_READY", "YELLOW_SELF_HEALING", "ORANGE_WAIT_RETRY"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
