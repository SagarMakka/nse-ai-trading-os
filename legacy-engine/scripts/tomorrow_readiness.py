#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timedelta, time
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import load_config
from app.exchange_calendar import calendar_status
from app.paper_session_control import CANONICAL_PAPER_SESSION, canonical_paper_session_active, duplicate_session_blocker, legacy_paper_sessions
from app.paper_risk_summary import previous_session_risk, stale_open_intraday_positions
from app.risk_engine import max_open_positions_for_mode, max_trades_per_day_for_mode, paper_stop_loss_breach, paper_trades_today
from app.storage import critical_state_blocker, read_json, read_only_state_context, state_file_health
from app.universe_discovery import discovery_progress, final_30_lock_status, final_30_payload
from app.auto_healer import auto_healer_section
from app.adaptive_universe import adaptive_status

SESSION_NAME = CANONICAL_PAPER_SESSION
IST = ZoneInfo("Asia/Kolkata")


def _tmux_active() -> bool:
    return canonical_paper_session_active()


def _open_positions() -> list[dict[str, Any]]:
    positions = read_json("positions.json", []) or []
    return [p for p in positions if isinstance(p, dict) and str(p.get("status", "")).upper() == "OPEN"]


def _next_session_date(segment: str) -> str:
    current = datetime.now(IST).date() + timedelta(days=1)
    for _ in range(10):
        probe = datetime.combine(current, time(10, 0), tzinfo=IST)
        status = calendar_status(segment, now=probe)
        if status.get("calendar_status") not in {"EXCHANGE_HOLIDAY", "WEEKEND_CLOSED", "UNKNOWN_CALENDAR"}:
            return current.isoformat()
        current += timedelta(days=1)
    return current.isoformat()


def _live_safety(cfg: Any) -> dict[str, Any]:
    live_not_allowed = str(getattr(cfg, "trading_mode", "")).upper() == "PAPER" and not bool(getattr(cfg, "allow_live_trading", False)) and not bool(getattr(cfg, "dhan_live_order_enabled", False))
    return {
        "trading_mode": str(getattr(cfg, "trading_mode", "")).upper(),
        "LIVE_NOT_ALLOWED": live_not_allowed,
        "live_order_enabled": bool(getattr(cfg, "dhan_live_order_enabled", False)),
        "allow_live_trading": bool(getattr(cfg, "allow_live_trading", False)),
        "paper_auto_approval": (read_json("war_room_paper_auto_approval.json", {}) or {}).get("status") or "STOPPED",
        "real_broker_order_path_called": False,
        "credentials_printed": False,
        "safe": live_not_allowed and not bool(getattr(cfg, "dhan_live_order_enabled", False)) and not bool(getattr(cfg, "allow_live_trading", False)),
    }


def _discovery_status(lock: dict[str, Any], final30: dict[str, Any], progress: dict[str, Any]) -> dict[str, Any]:
    lock_date = lock.get("date")
    seed_date = final30.get("date") or lock_date
    target_date = progress.get("target_readiness_date")
    previous_seed = bool(seed_date and target_date and seed_date != target_date and (lock.get("final_30_count") or final30.get("final_30_count")))
    target_locked = bool(lock.get("final_30_lock_status") == "LOCKED" and (not target_date or lock_date == target_date))
    return {
        "previous_final30_seed_available": previous_seed,
        "previous_final30_seed_date": seed_date if previous_seed else None,
        "previous_final30_seed_status": "LOCKED" if previous_seed else None,
        "target_final30_locked": target_locked,
        "final_30_lock_status": lock.get("final_30_lock_status"),
        "final_30_lock_date": lock_date,
        "final_30_count": lock.get("final_30_count") if lock.get("final_30_lock_status") == "LOCKED" else final30.get("final_30_count", lock.get("final_30_count")),
        "final_30_source": lock.get("final_30_source") or final30.get("final_30_source") or lock.get("source"),
        "final_30_health": lock.get("final_30_health") or final30.get("final_30_health") or lock.get("health"),
        "final_30_symbols": lock.get("final_30_symbols") if lock.get("final_30_lock_status") == "LOCKED" else final30.get("symbols", []),
        "runtime_scan_symbols_count": lock.get("runtime_scan_symbols_count", 0),
        "full_universe_discovery_ran_this_cycle": False,
        "total_universe_count": progress.get("total_universe_count") or final30.get("total_universe_count") or lock.get("total_universe_count"),
        "symbols_scanned": progress.get("scanned_symbols_count") or final30.get("symbols_scanned") or lock.get("symbols_scanned"),
        "discovery_progress_percent": progress.get("discovery_progress_percent") or final30.get("discovery_progress_percent") or lock.get("discovery_progress_percent"),
        "discovery_complete": progress.get("discovery_complete") if progress.get("discovery_complete") is not None else final30.get("discovery_complete"),
        "candidate_pool_count": progress.get("partial_candidate_count") or final30.get("candidate_pool_count"),
        "current_live_fresh_ltp_count": progress.get("fresh_ltp_count") or final30.get("fresh_ltp_count") or 0,
        "locked_final30_symbol_count": lock.get("final_30_count") if lock.get("final_30_lock_status") == "LOCKED" else 0,
        "current_day_validated_symbol_count": progress.get("fresh_ltp_count") or 0,
        "missing_ltp_count": progress.get("missing_ltp_count") or final30.get("missing_ltp_count"),
        "provider_status": progress.get("last_provider_status") or final30.get("provider_status") or lock.get("provider_status"),
        "provider_status_context": "TOMORROW_READINESS",
        "provider_blocking_readiness": False,
        "dhan_budget_status": final30.get("dhan_budget_status") or lock.get("dhan_budget_status"),
        "next_allowed_request_time": progress.get("next_allowed_request_time") or final30.get("next_allowed_request_time"),
    }


def build_report() -> dict[str, Any]:
    cfg = load_config()
    segment = getattr(cfg, "dhan_exchange_segment", "NSE_EQ")
    target_date = _next_session_date(segment)
    lock = final_30_lock_status()
    final30 = final_30_payload(ignore_lock=True) or {}
    progress = discovery_progress() or {}
    safety = _live_safety(cfg)
    state_health = state_file_health()
    state_block = critical_state_blocker()
    open_positions = _open_positions()
    sl_breach = paper_stop_loss_breach(target_date=target_date)
    historical_risk = previous_session_risk(target_date)
    stale_open = stale_open_intraday_positions(target_date)
    cal = calendar_status(segment)
    progress = {**progress, "target_readiness_date": target_date}
    discovery = _discovery_status(lock, final30, progress)
    if cal.get("market_open") and lock.get("final_30_lock_status") == "LOCKED":
        discovery["target_final30_locked"] = True
        discovery["previous_final30_seed_available"] = False
        discovery["previous_final30_seed_date"] = None
        discovery["previous_final30_seed_status"] = None
    adaptive = adaptive_status(cfg)
    tmux_active = _tmux_active()

    target_final30_locked = bool(discovery.get("target_final30_locked"))
    previous_seed_available = bool(discovery.get("previous_final30_seed_available"))
    if not cal.get("market_open") and discovery.get("provider_status") in {"OK", None, "PROVIDER_WARMING_UP"}:
        discovery["provider_status"] = "NOT_REQUIRED_UNTIL_MARKET_OPEN"
        discovery["provider_status_context"] = "TOMORROW_READINESS"
        discovery["provider_blocking_readiness"] = False
    elif discovery.get("provider_status") == "OK":
        discovery["provider_blocking_readiness"] = False

    healer = auto_healer_section()
    blockers = healer.get("current_blockers") if isinstance(healer.get("current_blockers"), list) else []
    if not cal.get("market_open") and "PROVIDER_WARMING_UP" in blockers:
        healer["auto_healer_status"] = "PASS"
        healer["health_classification"] = "GREEN_SESSION_CLOSED"
        healer["day_state"] = "SESSION_CLOSED_CLEAN"
        healer["current_blockers"] = []
        healer["non_blocking_warnings"] = ["PROVIDER_WARMING_UP_AFTER_SESSION_CLOSED"]
    elif "PROVIDER_WARMING_UP" in blockers and discovery.get("provider_status") == "OK":
        discovery["provider_status"] = "PROVIDER_WARMING_UP"
        discovery["provider_blocking_readiness"] = True

    if state_block.get("blocked"):
        verdict = "PAPER_SAFE_BUT_NOT_READY"
        next_action = f"State file corrupt: {', '.join(state_block.get('files') or [])}. Review backups under data/backups before nse-start."
    elif sl_breach.get("blocked"):
        verdict = "BLOCKED_STOP_LOSS_BREACH"
        next_action = "Review EXIT PROTECTION in nse-paper-watch; new entries remain blocked while existing positions are monitored."
    elif not safety["safe"]:
        verdict = "PAPER_SAFE_BUT_NOT_READY"
        next_action = "Fix PAPER safety flags before running nse-start."
    elif target_final30_locked and lock.get("final_30_count") == 30:
        verdict = "READY_FOR_MARKET_OPEN"
        next_action = "Run nse-start after market opens; runtime will use the current validated lock and adaptive universe flow."
    elif not cal.get("market_open"):
        verdict = "READY_FOR_NEXT_SESSION_PENDING_ADAPTIVE_VALIDATION"
        next_action = "Tomorrow run nse-start. Flow: adaptive base -> active universe -> current-day validation -> partial/final lock -> paper session."
    elif progress.get("next_allowed_request_time"):
        verdict = "WAIT_FOR_DISCOVERY"
        next_action = "Resume adaptive validation after provider cooldown: nse-market-open-validation --paper --hydrate-and-validate"
    else:
        verdict = "BLOCKED_FINAL30_MISSING"
        next_action = "Run nse-start after market opens or manually validate with nse-market-open-validation --paper --hydrate-and-validate."

    return {
        "verdict": verdict,
        "target_readiness_date": target_date,
        "calendar_status": cal.get("session"),
        "market_open": bool(cal.get("market_open")),
        "morning_full_universe_discovery_required": False,
        "morning_discovery_required": lock.get("final_30_lock_status") != "LOCKED",
        "morning_adaptive_validation_required": not target_final30_locked,
        "morning_current_day_validation_required": not target_final30_locked,
        "current_day_validation_required_before_entries": not target_final30_locked,
        "morning_validation_reason": "previous Final30 is seed only; target-date lock requires current-day validation" if previous_seed_available and not target_final30_locked else None,
        "final_30_required_before_entries": True,
        "runtime_entries_blocked_until_final30_locked": True,
        "expected_start_flow": "nse-start -> adaptive base -> active universe -> current-day validation -> partial/final lock -> paper session",
        "adaptive_universe": adaptive,
        **adaptive,
        "final_30": discovery,
        "tmux": {
            "session": SESSION_NAME,
            "active": tmux_active,
            "legacy_sessions": legacy_paper_sessions(),
            "duplicate_session_blocked": duplicate_session_blocker().get("duplicate_session_blocked"),
        },
        "positions": {
            "open_positions_count": len(open_positions),
            "max_open_positions": max_open_positions_for_mode(cfg),
        },
        "trades": {
            "paper_trades_today": paper_trades_today(),
            "paper_max_trades_per_day": max_trades_per_day_for_mode(cfg),
        },
        "stop_loss_protection": {
            "active": True,
            "blocked_new_entries_due_to_sl_breach": bool(sl_breach.get("blocked")),
            "target_date": target_date,
            "reason": sl_breach.get("reason"),
            "symbol": sl_breach.get("symbol"),
            "expected_loss": sl_breach.get("expected_loss"),
            "actual_loss": sl_breach.get("actual_loss"),
        },
        "state_files": {
            "state_file_health": state_health.get("state_file_health"),
            "state_file_blockers": state_block.get("files", []),
        },
        "previous_session_risk": historical_risk,
        "stale_open_positions": stale_open,
        "safety": safety,
        "auto_healer": healer,
        "next_operator_action": next_action,
    }


def _fmt(value: Any) -> str:
    if value is None:
        return "-"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, list):
        return ", ".join(str(v) for v in value[:30])
    return str(value)


def format_report(report: dict[str, Any]) -> str:
    final30 = report["final_30"]
    safety = report["safety"]
    sl = report["stop_loss_protection"]
    previous = report.get("previous_session_risk") if isinstance(report.get("previous_session_risk"), dict) else {}
    stale_open = report.get("stale_open_positions") if isinstance(report.get("stale_open_positions"), dict) else {}
    state_files = report.get("state_files") if isinstance(report.get("state_files"), dict) else {}
    healer = report.get("auto_healer") if isinstance(report.get("auto_healer"), dict) else {}
    lines = [
        f"VERDICT: {report.get('verdict')}",
        f"target_readiness_date: {_fmt(report.get('target_readiness_date'))}",
        f"morning_full_universe_discovery_required: {_fmt(report.get('morning_full_universe_discovery_required'))}",
        f"morning_adaptive_validation_required: {_fmt(report.get('morning_adaptive_validation_required'))}",
        f"morning_current_day_validation_required: {_fmt(report.get('morning_current_day_validation_required'))}",
        f"current_day_validation_required_before_entries: {_fmt(report.get('current_day_validation_required_before_entries'))}",
        f"morning_validation_reason: {_fmt(report.get('morning_validation_reason'))}",
        f"universe_mode: {_fmt(report.get('universe_mode'))}",
        f"base_universe_status: {_fmt(report.get('base_universe_status'))}",
        f"active_universe_count: {_fmt(report.get('active_universe_count'))}",
        f"partial_symbol_count: {_fmt(report.get('partial_symbol_count'))}",
        f"final30_count: {_fmt(report.get('final30_count'))}",
        f"full_scan_used: {_fmt(report.get('full_scan_used'))}",
        f"avoided_full_scan_count: {_fmt(report.get('avoided_full_scan_count'))}",
        f"api_budget_status: {_fmt(report.get('api_budget_status'))}",
        f"can_trade_partial_universe: {_fmt(report.get('can_trade_partial_universe'))}",
        f"final_30_required_before_entries: {_fmt(report.get('final_30_required_before_entries'))}",
        f"runtime_entries_blocked_until_final30_locked: {_fmt(report.get('runtime_entries_blocked_until_final30_locked'))}",
        f"expected_start_flow: {_fmt(report.get('expected_start_flow'))}",
        "",
        "FINAL 30",
        f"previous_final30_seed_available: {_fmt(final30.get('previous_final30_seed_available'))}",
        f"previous_final30_seed_date: {_fmt(final30.get('previous_final30_seed_date'))}",
        f"previous_final30_seed_status: {_fmt(final30.get('previous_final30_seed_status'))}",
        f"target_readiness_date: {_fmt(report.get('target_readiness_date'))}",
        f"target_final30_locked: {_fmt(final30.get('target_final30_locked'))}",
        f"status: {_fmt(final30.get('final_30_lock_status'))}",
        f"date: {_fmt(final30.get('final_30_lock_date'))}",
        f"count: {_fmt(final30.get('final_30_count'))}",
        f"source: {_fmt(final30.get('final_30_source'))}",
        f"health: {_fmt(final30.get('final_30_health'))}",
        f"symbols: {_fmt(final30.get('final_30_symbols'))}",
        f"runtime_scan_symbols_count: {_fmt(final30.get('runtime_scan_symbols_count'))}",
        f"full_universe_discovery_ran_this_cycle: {_fmt(final30.get('full_universe_discovery_ran_this_cycle'))}",
        "",
        "DISCOVERY",
        f"universe_count: {_fmt(final30.get('total_universe_count'))}",
        f"symbols_scanned: {_fmt(final30.get('symbols_scanned'))}",
        f"progress: {_fmt(final30.get('discovery_progress_percent'))}",
        f"discovery_complete: {_fmt(final30.get('discovery_complete'))}",
        f"candidate_pool_count: {_fmt(final30.get('candidate_pool_count'))}",
        f"active_universe_count: {_fmt(report.get('active_universe_count'))}",
        f"locked_final30_symbol_count: {_fmt(final30.get('locked_final30_symbol_count'))}",
        f"current_live_fresh_ltp_count: {_fmt(final30.get('current_live_fresh_ltp_count'))}",
        f"current_day_validated_symbol_count: {_fmt(final30.get('current_day_validated_symbol_count'))}",
        f"missing_ltp_count: {_fmt(final30.get('missing_ltp_count'))}",
        f"provider_status: {_fmt(final30.get('provider_status'))}",
        f"provider_status_context: {_fmt(final30.get('provider_status_context'))}",
        f"provider_blocking_readiness: {_fmt(final30.get('provider_blocking_readiness'))}",
        f"dhan_budget_status: {_fmt(final30.get('dhan_budget_status'))}",
        f"next_allowed_request_time: {_fmt(final30.get('next_allowed_request_time'))}",
        "",
        "PAPER SESSION",
        f"tmux_active: {_fmt(report['tmux'].get('active'))}",
        f"open_positions_count: {_fmt(report['positions'].get('open_positions_count'))}",
        f"paper_trades_today: {_fmt(report['trades'].get('paper_trades_today'))} / {_fmt(report['trades'].get('paper_max_trades_per_day'))}",
        "",
        "STOP LOSS PROTECTION",
        f"active: {_fmt(sl.get('active'))}",
        f"blocked_new_entries_due_to_sl_breach: {_fmt(sl.get('blocked_new_entries_due_to_sl_breach'))}",
        f"breach_symbol: {_fmt(sl.get('symbol'))}",
        f"expected_loss: {_fmt(sl.get('expected_loss'))}",
        f"actual_loss: {_fmt(sl.get('actual_loss'))}",
        f"target_date: {_fmt(sl.get('target_date'))}",
        "",
        "PREVIOUS SESSION RISK",
        f"present: {_fmt(previous.get('present'))}",
        f"date: {_fmt(previous.get('date'))}",
        f"symbol: {_fmt(previous.get('symbol'))}",
        f"expected_loss: {_fmt(previous.get('expected_loss'))}",
        f"actual_loss: {_fmt(previous.get('actual_loss'))}",
        f"excess_loss: {_fmt(previous.get('excess_loss'))}",
        "",
        "STALE OPEN POSITIONS",
        f"present: {_fmt(stale_open.get('present'))}",
        f"count: {_fmt(stale_open.get('count'))}",
        f"positions: {_fmt([p.get('symbol') for p in stale_open.get('positions', [])] if isinstance(stale_open.get('positions'), list) else [])}",
        "",
        "STATE FILE HEALTH",
        f"state_file_health: {_fmt(state_files.get('state_file_health'))}",
        f"state_file_blockers: {_fmt(state_files.get('state_file_blockers'))}",
        "",
        "AUTO-HEALER",
        f"auto_healer_status: {_fmt(healer.get('auto_healer_status'))}",
        f"health_classification: {_fmt(healer.get('health_classification'))}",
        f"day_state: {_fmt(healer.get('day_state'))}",
        f"last_heal_action: {_fmt(healer.get('last_heal_action'))}",
        f"last_heal_result: {_fmt(healer.get('last_heal_result'))}",
        f"current_blockers: {_fmt(healer.get('current_blockers'))}",
        f"non_blocking_warnings: {_fmt(healer.get('non_blocking_warnings'))}",
        f"next_retry_time: {_fmt(healer.get('next_retry_time'))}",
        f"escalation_required: {_fmt(healer.get('escalation_required'))}",
        f"last_report_path: {_fmt(healer.get('last_report_path'))}",
        f"supervisor_active: {_fmt(healer.get('supervisor_active'))}",
        f"market_open_supervisor_active: {_fmt(healer.get('market_open_supervisor_active'))}",
        f"self_healing_playbooks_available: {_fmt(healer.get('self_healing_playbooks_available'))}",
        f"playbooks_attempted_today: {_fmt(healer.get('playbooks_attempted_today'))}",
        f"playbooks_success_count: {_fmt(healer.get('playbooks_success_count'))}",
        f"playbooks_failure_count: {_fmt(healer.get('playbooks_failure_count'))}",
        "",
        "SAFETY",
        f"trading_mode: {_fmt(safety.get('trading_mode'))}",
        f"LIVE_NOT_ALLOWED: {_fmt(safety.get('LIVE_NOT_ALLOWED'))}",
        f"live_order_enabled: {_fmt(safety.get('live_order_enabled'))}",
        f"allow_live_trading: {_fmt(safety.get('allow_live_trading'))}",
        f"paper_auto_approval: {_fmt(safety.get('paper_auto_approval'))}",
        f"real_broker_order_path_called: {_fmt(safety.get('real_broker_order_path_called'))}",
        f"credentials_printed: {_fmt(safety.get('credentials_printed'))}",
        "",
        "NEXT ACTION",
        _fmt(report.get("next_operator_action")),
    ]
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="PAPER-only readiness verdict for tomorrow morning.")
    parser.add_argument("--json", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    with read_only_state_context():
        report = build_report()
    if args.json:
        print(json.dumps(report, indent=2, default=str))
    else:
        print(format_report(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
