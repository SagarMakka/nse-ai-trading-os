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

from app.auto_healer import build_status
from app.startup_control_plane import canonical_next_action


def _fmt(value: Any) -> str:
    if value is None:
        return "-"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, list):
        return ", ".join(str(v) for v in value) or "-"
    return str(value)


def format_status(status: dict[str, Any]) -> str:
    telemetry = status.get("telemetry") if isinstance(status.get("telemetry"), dict) else {}
    provider = telemetry.get("provider") if isinstance(telemetry.get("provider"), dict) else {}
    final30 = telemetry.get("final30") if isinstance(telemetry.get("final30"), dict) else {}
    session = telemetry.get("session") if isinstance(telemetry.get("session"), dict) else {}
    monitor = telemetry.get("fast_monitor") if isinstance(telemetry.get("fast_monitor"), dict) else {}
    safety = telemetry.get("safety") if isinstance(telemetry.get("safety"), dict) else {}
    adaptive = telemetry.get("adaptive_universe") if isinstance(telemetry.get("adaptive_universe"), dict) else {}
    return "\n".join(
        [
            "AUTO-HEALER",
            f"auto_healer_status: {_fmt(status.get('auto_healer_status'))}",
            f"health_classification: {_fmt(status.get('health_classification'))}",
            f"resolution_class: {_fmt(status.get('resolution_class'))}",
            f"startup_level: {_fmt((status.get('startup_hierarchy') or {}).get('first_incomplete_name'))}",
            f"day_state: {_fmt(status.get('day_state'))}",
            f"last_heal_action: {_fmt(status.get('last_heal_action'))}",
            f"last_heal_result: {_fmt(status.get('last_heal_result'))}",
            f"last_heal_reason: {_fmt((status.get('playbook_result') or {}).get('reason') if isinstance(status.get('playbook_result'), dict) else None)}",
            f"current_blockers: {_fmt(status.get('current_blockers'))}",
            f"next_retry_time: {_fmt(status.get('next_retry_time'))}",
            f"escalation_required: {_fmt(status.get('escalation_required'))}",
            f"last_report_path: {_fmt(status.get('last_report_path'))}",
            f"supervisor_active: {_fmt(status.get('supervisor_active'))}",
            f"market_open_supervisor_active: {_fmt(status.get('market_open_supervisor_active'))}",
            f"self_healing_playbooks_available: {_fmt(status.get('self_healing_playbooks_available'))}",
            f"playbooks_attempted_today: {_fmt(status.get('playbooks_attempted_today'))}",
            f"playbooks_success_count: {_fmt(status.get('playbooks_success_count'))}",
            f"playbooks_failure_count: {_fmt(status.get('playbooks_failure_count'))}",
            f"NEXT_ACTION: {_fmt(canonical_next_action(status.get('next_safe_command')))}",
            "",
            "CORE TELEMETRY",
            f"market_open: {_fmt(telemetry.get('market_open'))}",
            f"provider_readiness_state: {_fmt(provider.get('provider_readiness_state'))}",
            f"fresh_ltp_count: {_fmt(provider.get('fresh_ltp_count'))}",
            f"missing_ltp_count: {_fmt(provider.get('missing_ltp_count'))}",
            f"stale_ltp_count: {_fmt(provider.get('stale_ltp_count'))}",
            f"fresh_candle_count: {_fmt(provider.get('fresh_candle_count'))}",
            f"missing_candle_count: {_fmt(provider.get('missing_candle_count'))}",
            f"stale_candle_count: {_fmt(provider.get('stale_candle_count'))}",
            f"final_30_lock_status: {_fmt(final30.get('final_30_lock_status'))}",
            f"final_30_count: {_fmt(final30.get('final_30_count'))}",
            f"runtime_scan_symbols_count: {_fmt(final30.get('runtime_scan_symbols_count'))}",
            f"universe_mode: {_fmt(adaptive.get('universe_mode'))}",
            f"base_universe_status: {_fmt(adaptive.get('base_universe_status'))}",
            f"active_universe_count: {_fmt(adaptive.get('active_universe_count'))}",
            f"live_symbols_checked_count: {_fmt(adaptive.get('live_symbols_checked_count'))}",
            f"avoided_full_scan_count: {_fmt(adaptive.get('avoided_full_scan_count'))}",
            f"api_budget_status: {_fmt(adaptive.get('api_budget_status'))}",
            f"progressive_lock_status: {_fmt(adaptive.get('progressive_lock_status'))}",
            f"partial_symbol_count: {_fmt(adaptive.get('partial_symbol_count'))}",
            f"target_final_count: {_fmt(adaptive.get('target_final_count'))}",
            f"can_trade_partial_universe: {_fmt(adaptive.get('can_trade_partial_universe'))}",
            f"exact_blocker: {_fmt(adaptive.get('exact_blocker'))}",
            f"canonical_paper_session_active: {_fmt(session.get('canonical_paper_session_active'))}",
            f"legacy_sessions_detected: {_fmt(session.get('legacy_sessions_detected'))}",
            f"duplicate_sessions_detected: {_fmt(session.get('duplicate_sessions_detected'))}",
            f"runtime_consistency: {_fmt(session.get('runtime_consistency'))}",
            f"runtime_contradictions: {_fmt(session.get('runtime_contradictions'))}",
            f"fast_monitor_status: {_fmt(monitor.get('fast_monitor_status'))}",
            f"fast_monitor_loop_interval_seconds: {_fmt(monitor.get('fast_monitor_loop_interval_seconds'))}",
            "",
            "SAFETY",
            f"LIVE_NOT_ALLOWED: {_fmt(safety.get('LIVE_NOT_ALLOWED'))}",
            f"live_order_enabled: {_fmt(safety.get('live_order_enabled'))}",
            f"allow_live_trading: {_fmt(safety.get('allow_live_trading'))}",
            f"real_broker_order_path_called: {_fmt(status.get('real_broker_order_path_called'))}",
            f"credentials_printed: {_fmt(status.get('credentials_printed'))}",
        ]
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="PAPER-only auto-healer status and one-shot recovery.")
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--status", action="store_true")
    parser.add_argument("--no-heal", action="store_true")
    parser.add_argument("--report-only", action="store_true")
    parser.add_argument("--simulate-market-open", action="store_true")
    parser.add_argument(
        "--state-root",
        help="Required non-production state root for --simulate-market-open.",
    )
    parser.add_argument("--json", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    simulation_requested = bool(
        argv and any(arg in argv for arg in ("--simulate-market-open", "--state-root"))
    )
    if not simulation_requested and argv and any(arg in argv for arg in ("--plan", "--dry-run", "--status", "--last-report", "--mode", "--explain", "--replay-last-incident", "--approve-action")):
        from app.auto_healer_v2.cli import main as v2_main

        return v2_main(argv)
    if not simulation_requested and argv and "--once" in argv:
        from app.auto_healer_v2.cli import main as v2_main

        return v2_main(argv)
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.state_root and not args.simulate_market_open:
        parser.error("--state-root requires --simulate-market-open")
    if args.report_only and args.simulate_market_open:
        parser.error("--report-only cannot be combined with --simulate-market-open")
    no_heal = args.no_heal or args.status
    status = build_status(
        simulate_market_open=args.simulate_market_open,
        no_heal=no_heal,
        report_only=args.report_only,
        state_root=args.state_root,
    )
    if args.json:
        print(json.dumps(status, indent=2, default=str))
    else:
        print(format_status(status))
    return 0 if status.get("health_classification") in {"GREEN_READY", "YELLOW_SELF_HEALING", "ORANGE_WAIT_RETRY"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
