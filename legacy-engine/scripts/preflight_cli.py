#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import load_config
from app.preflight import preflight_matrix
from app.storage import critical_state_blocker, state_file_health
from app.auto_healer import auto_healer_section


def _fmt(value: Any) -> str:
    if value is None:
        return "-"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, list):
        return ", ".join(str(v) for v in value)
    return str(value)


def build_report() -> dict[str, Any]:
    cfg = load_config()
    pre = preflight_matrix(include_live=False)
    health = state_file_health()
    state_block = critical_state_blocker()
    env_path = ROOT / ".env"
    blockers = list(pre.get("blockers") or [])
    if ROOT != Path("/root/nse-trading-engine"):
        blockers.append("WRONG_PROJECT_ROOT")
    if not env_path.exists():
        blockers.append("ENV_FILE_MISSING")
    if not shutil.which("tmux"):
        blockers.append("TMUX_NOT_AVAILABLE")
    if state_block.get("blocked"):
        blockers.append("STATE_FILE_CORRUPT_BLOCK_TRADING")
    live_safe = (
        str(getattr(cfg, "trading_mode", "")).upper() == "PAPER"
        and not bool(getattr(cfg, "allow_live_trading", False))
        and not bool(getattr(cfg, "dhan_live_order_enabled", False))
    )
    if not live_safe:
        blockers.append("PAPER_SAFETY_FLAGS_UNSAFE")
    status = "PREFLIGHT_READY" if not set(blockers) - {"OUTSIDE_SESSION", "POST_MARKET", "PRE_MARKET", "WEEKEND_CLOSED", "EXCHANGE_HOLIDAY"} else "PREFLIGHT_BLOCKED"
    return {
        "preflight_status": status,
        "project_root": str(ROOT),
        "venv_python": str(ROOT / "venv" / "bin" / "python"),
        "env_file_present": env_path.exists(),
        "tmux_available": bool(shutil.which("tmux")),
        "state_file_health": health.get("state_file_health"),
        "state_file_blockers": state_block.get("files", []),
        "calendar_status": pre.get("calendar_status"),
        "provider_status": pre.get("provider_status"),
        "provider_readiness_state": pre.get("provider_readiness_state"),
        "data_freshness_status": pre.get("data_freshness_status"),
        "position_monitor_ready": pre.get("position_monitor_ready"),
        "fast_monitor_status": pre.get("fast_monitor_status"),
        "fast_monitor_heartbeat_age_seconds": pre.get("fast_monitor_heartbeat_age_seconds"),
        "fast_monitor_loop_interval_seconds": pre.get("fast_monitor_loop_interval_seconds"),
        "fast_monitor_last_check_at": pre.get("fast_monitor_last_check_at"),
        "open_positions_count": pre.get("open_positions_count"),
        "monitor_blocking_new_entries": pre.get("monitor_blocking_new_entries"),
        "trading_mode": str(getattr(cfg, "trading_mode", "")).upper(),
        "LIVE_NOT_ALLOWED": live_safe,
        "live_order_enabled": bool(getattr(cfg, "dhan_live_order_enabled", False)),
        "allow_live_trading": bool(getattr(cfg, "allow_live_trading", False)),
        "real_broker_order_path_called": False,
        "credentials_printed": False,
        "auto_healer": auto_healer_section(),
        "blockers": sorted(set(blockers)),
        "next_action": "RUN_NSE_START_AFTER_MARKET_OPEN" if status == "PREFLIGHT_READY" else "REVIEW_BLOCKERS",
    }


def format_report(report: dict[str, Any]) -> str:
    lines = [
        f"VERDICT: {report.get('preflight_status')}",
        f"project_root: {_fmt(report.get('project_root'))}",
        f"env_file_present: {_fmt(report.get('env_file_present'))}",
        f"tmux_available: {_fmt(report.get('tmux_available'))}",
        f"state_file_health: {_fmt(report.get('state_file_health'))}",
        f"state_file_blockers: {_fmt(report.get('state_file_blockers'))}",
        f"calendar_status: {_fmt(report.get('calendar_status'))}",
        f"provider_status: {_fmt(report.get('provider_status'))}",
        f"provider_readiness_state: {_fmt(report.get('provider_readiness_state'))}",
        f"data_freshness_status: {_fmt(report.get('data_freshness_status'))}",
        f"position_monitor_ready: {_fmt(report.get('position_monitor_ready'))}",
        f"fast_monitor_status: {_fmt(report.get('fast_monitor_status'))}",
        f"fast_monitor_heartbeat_age_seconds: {_fmt(report.get('fast_monitor_heartbeat_age_seconds'))}",
        f"fast_monitor_loop_interval_seconds: {_fmt(report.get('fast_monitor_loop_interval_seconds'))}",
        f"fast_monitor_last_check_at: {_fmt(report.get('fast_monitor_last_check_at'))}",
        f"open_positions_count: {_fmt(report.get('open_positions_count'))}",
        f"monitor_blocking_new_entries: {_fmt(report.get('monitor_blocking_new_entries'))}",
        f"trading_mode: {_fmt(report.get('trading_mode'))}",
        f"LIVE_NOT_ALLOWED: {_fmt(report.get('LIVE_NOT_ALLOWED'))}",
        f"live_order_enabled: {_fmt(report.get('live_order_enabled'))}",
        f"allow_live_trading: {_fmt(report.get('allow_live_trading'))}",
        f"real_broker_order_path_called: {_fmt(report.get('real_broker_order_path_called'))}",
        f"credentials_printed: {_fmt(report.get('credentials_printed'))}",
        "",
        "AUTO-HEALER",
        f"auto_healer_status: {_fmt((report.get('auto_healer') or {}).get('auto_healer_status'))}",
        f"health_classification: {_fmt((report.get('auto_healer') or {}).get('health_classification'))}",
        f"day_state: {_fmt((report.get('auto_healer') or {}).get('day_state'))}",
        f"last_heal_action: {_fmt((report.get('auto_healer') or {}).get('last_heal_action'))}",
        f"last_heal_result: {_fmt((report.get('auto_healer') or {}).get('last_heal_result'))}",
        f"current_blockers: {_fmt((report.get('auto_healer') or {}).get('current_blockers'))}",
        f"next_retry_time: {_fmt((report.get('auto_healer') or {}).get('next_retry_time'))}",
        f"escalation_required: {_fmt((report.get('auto_healer') or {}).get('escalation_required'))}",
        f"last_report_path: {_fmt((report.get('auto_healer') or {}).get('last_report_path'))}",
        f"supervisor_active: {_fmt((report.get('auto_healer') or {}).get('supervisor_active'))}",
        f"market_open_supervisor_active: {_fmt((report.get('auto_healer') or {}).get('market_open_supervisor_active'))}",
        f"self_healing_playbooks_available: {_fmt((report.get('auto_healer') or {}).get('self_healing_playbooks_available'))}",
        f"playbooks_attempted_today: {_fmt((report.get('auto_healer') or {}).get('playbooks_attempted_today'))}",
        f"playbooks_success_count: {_fmt((report.get('auto_healer') or {}).get('playbooks_success_count'))}",
        f"playbooks_failure_count: {_fmt((report.get('auto_healer') or {}).get('playbooks_failure_count'))}",
        f"blockers: {_fmt(report.get('blockers'))}",
        f"next_action: {_fmt(report.get('next_action'))}",
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="PAPER-only pre-market safety preflight.")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    report = build_report()
    if args.json:
        print(json.dumps(report, indent=2, default=str))
    else:
        print(format_report(report))
    return 0 if report.get("preflight_status") == "PREFLIGHT_READY" else 1


if __name__ == "__main__":
    raise SystemExit(main())
