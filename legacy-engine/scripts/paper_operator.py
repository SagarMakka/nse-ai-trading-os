#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import load_config
from app.exchange_calendar import calendar_status
from app.paper_risk_summary import classify_stop_loss_breach, previous_session_risk, stale_open_intraday_positions
from app.position_monitor import fast_monitor_health
from app.position_manager import position_state_machine_health
from app.paper_session_control import (
    CANONICAL_PAPER_SESSION,
    LEGACY_PAPER_SESSIONS,
    PAPER_SESSION_COMMAND,
    market_open_supervisor_active,
    market_open_supervisor_state,
)
from app.runtime_guard import cleanup_legacy_runtime, legacy_tmux_session_names, runtime_contradictions, runtime_conflicts
from app.risk_engine import max_open_positions_for_mode, max_trades_per_day_for_mode, paper_stop_loss_breach, paper_trades_today
from app.storage import read_json, state_file_health
from app.universe_discovery import final_30_lock_status, final_30_payload
from app.adaptive_universe import adaptive_status, build_active_universe
from app.auto_healer import auto_healer_section
from app.universe_scanner import latest_scan, scan_universe
from app.runtime_truth_command_unification import inject_canonical_truth
from app.runtime_integration_render import integration_summary_dict, fallback_integration_summary

SESSION_NAME = CANONICAL_PAPER_SESSION
LOG_FILE = ROOT / "logs" / "paper_session.log"
START_COMMAND = PAPER_SESSION_COMMAND
IST = ZoneInfo("Asia/Kolkata")


def _run(cmd: list[str], timeout: int = 10) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, cwd=ROOT, text=True, capture_output=True, timeout=timeout)


def _tmux_active() -> bool:
    proc = _run(["tmux", "has-session", "-t", SESSION_NAME], timeout=5)
    if proc.returncode == 0:
        return True
    fallback = _run(["tmux", "ls"], timeout=5)
    if fallback.returncode == 0 and any(line.startswith(f"{SESSION_NAME}:") for line in fallback.stdout.splitlines()):
        return True
    state = read_json("paper_session_state.json", {}) or {}
    try:
        pid = int(state.get("pid") or 0)
        if pid > 0:
            os.kill(pid, 0)
            return True
    except Exception:
        return False
    return False


def _legacy_tmux_sessions() -> list[str]:
    return legacy_tmux_session_names()


def _duplicate_session_blocker() -> dict[str, Any]:
    legacy = _legacy_tmux_sessions()
    canonical = _tmux_active()
    blocked = bool(legacy and canonical)
    return {
        "canonical_session": SESSION_NAME,
        "canonical_active": canonical,
        "legacy_sessions": legacy,
        "duplicate_session_blocked": blocked,
        "reason": "DUPLICATE_PAPER_SESSION_CANONICAL_AND_LEGACY" if blocked else None,
        "next_safe_command": "nse-paper-stop" if blocked else None,
    }


def _live_flags() -> dict[str, Any]:
    cfg = load_config()
    safe = str(cfg.trading_mode).upper() == "PAPER" and not bool(cfg.allow_live_trading) and not bool(cfg.dhan_live_order_enabled)
    return {
        "trading_mode": str(cfg.trading_mode).upper(),
        "live_not_allowed": safe,
        "live_order_enabled": bool(cfg.dhan_live_order_enabled),
        "allow_live_trading": bool(cfg.allow_live_trading),
        "safe": safe,
    }


def _float_or_none(value: Any) -> float | None:
    try:
        if value in {None, ""}:
            return None
        return float(value)
    except Exception:
        return None


def _exit_protection(position: dict[str, Any]) -> dict[str, Any]:
    entry = _float_or_none(position.get("entry_price"))
    stop = _float_or_none(position.get("stop_loss"))
    qty = int(_float_or_none(position.get("quantity")) or 1)
    exit_fill = _float_or_none(position.get("exit_fill_price") or position.get("exit_price"))
    pnl = _float_or_none(position.get("pnl"))
    max_expected_loss = _float_or_none(position.get("max_expected_loss"))
    actual_loss = _float_or_none(position.get("actual_loss"))
    if max_expected_loss is None and entry is not None and stop is not None:
        max_expected_loss = round(abs(entry - stop) * max(1, qty), 2)
    if actual_loss is None and pnl is not None:
        actual_loss = round(abs(min(0.0, pnl)), 2)
    classification = classify_stop_loss_breach(position)
    slippage = classification["breach_amount"]
    enforced = position.get("stop_loss_enforced")
    if enforced is None and actual_loss is not None and max_expected_loss is not None:
        enforced = not classification["confirmed_breach"]
    return {
        "stop_loss_enforced": enforced,
        "latest_sl_check_at": position.get("last_sl_check_at"),
        "latest_sl_check_source": position.get("last_sl_check_source"),
        "latest_sl_check_status": position.get("last_sl_check_status"),
        "price_source_fresh": position.get("price_source_fresh"),
        "ltp_fresh": position.get("ltp_fresh"),
        "ltp_timestamp": position.get("ltp_timestamp"),
        "expected_stop": position.get("stop_loss"),
        "expected_target": position.get("target"),
        "actual_exit": exit_fill,
        "exit_trigger_price": position.get("exit_trigger_price") or exit_fill,
        "exit_fill_price": exit_fill,
        "slippage_from_stop": slippage,
        "max_expected_loss": classification["max_expected_loss"],
        "actual_loss": classification["actual_loss"],
        "slippage_breach": classification["slippage_breach"],
        "confirmed_breach": classification["confirmed_breach"],
        "severity": classification["severity"],
        "sl_status": classification["status"],
        "emergency_exit_triggered": position.get("emergency_exit_triggered"),
    }


def _breach_closed_position(positions: list[Any], sl_breach: dict[str, Any]) -> dict[str, Any]:
    if not sl_breach.get("blocked"):
        return {}
    symbol = str(sl_breach.get("symbol") or "").upper()
    matches: list[dict[str, Any]] = []
    for pos in positions:
        if not isinstance(pos, dict) or str(pos.get("status", "")).upper() != "CLOSED":
            continue
        if str(pos.get("mode", "PAPER")).upper() != "PAPER":
            continue
        if symbol and str(pos.get("symbol") or "").upper() != symbol:
            continue
        if classify_stop_loss_breach(pos)["confirmed_breach"]:
            matches.append(pos)
    return sorted(matches, key=lambda p: str(p.get("closed_at") or p.get("created_at") or ""))[-1] if matches else {}


def _attach_integration_operator_truth(payload: dict[str, Any]) -> None:
    try:
        summary = integration_summary_dict()
    except Exception:
        summary = fallback_integration_summary()
    payload["runtime_integration"] = summary
    primary_blocker = summary.get("primary_blocker")
    final_status = str(summary.get("final_status") or "")
    next_action = summary.get("next_safe_action")
    if next_action and (primary_blocker or final_status != "READY_FOR_PAPER_RUNTIME"):
        payload["next_safe_command"] = next_action
        payload["canonical_next_safe_action"] = next_action
        payload["paper_entry_allowed"] = bool(summary.get("paper_entry_allowed"))


def start() -> dict[str, Any]:
    flags = _live_flags()
    if not flags["safe"]:
        return {"status": "PAPER_SESSION_NOT_STARTED_SAFETY_BLOCKER", "tmux_session": SESSION_NAME, "live_flags": flags}
    cleanup = cleanup_legacy_runtime()
    if cleanup.get("cleanup_result") in {"RED_ESCALATE", "BLACK_HALT"}:
        return {
            "status": "PAPER_SESSION_NOT_STARTED_LEGACY_RUNTIME_UNSAFE",
            "tmux_session": SESSION_NAME,
            "legacy_runtime_cleanup": cleanup,
            "new_entries_allowed": False,
            "next_safe_command": cleanup.get("next_operator_command") or "nse-auto-healer --status",
            "live_flags": flags,
        }
    duplicate = _duplicate_session_blocker()
    if duplicate.get("duplicate_session_blocked"):
        return {"status": "PAPER_SESSION_NOT_STARTED_DUPLICATE_SESSION", "tmux_session": SESSION_NAME, "live_flags": flags, **duplicate}
    legacy = _legacy_tmux_sessions()
    if legacy:
        return {
            "status": "PAPER_SESSION_NOT_STARTED_LEGACY_SESSION_PRESENT",
            "tmux_session": SESSION_NAME,
            "legacy_sessions": legacy,
            "legacy_session_policy": "stop legacy session safely before starting canonical paper session",
            "next_safe_command": "nse-auto-healer --once",
            "live_flags": flags,
            "legacy_runtime_cleanup": cleanup,
        }
    cfg = load_config()
    lock_result = final_30_lock_status()
    try:
        cal = calendar_status(getattr(cfg, "dhan_exchange_segment", "NSE_EQ"))
    except Exception:
        cal = {}
    if lock_result.get("final_30_lock_status") != "LOCKED" and bool(cal.get("market_open")):
        build_active_universe(cfg)
        lock_result = final_30_lock_status()
    resolved_lock = (lock_result.get("lock") or lock_result) if isinstance(lock_result, dict) else {}
    if resolved_lock.get("final_30_lock_status") != "LOCKED" and bool(cal.get("market_open")):
        return {
            "status": "PAPER_SESSION_NOT_STARTED_FINAL30_BLOCKER",
            "tmux_session": SESSION_NAME,
            "live_flags": flags,
            "final_30_lock": lock_result,
            "new_entries_allowed": False,
            "block_reason": "NO_CURRENT_DAY_VALIDATED_ADAPTIVE_LOCK",
            "adaptive_universe": adaptive_status(cfg),
        }
    from app.runtime_lifecycle_coordinator import start_paper_session

    out = start_paper_session(
        reason="PAPER_OPERATOR_START",
        command=START_COMMAND,
        session_name=SESSION_NAME,
        activate_approval=True,
        explicit_start=True,
        requested_by="paper_operator",
    )
    return {
        **out,
        "tmux_session": SESSION_NAME,
        "command": START_COMMAND,
        "log_file": str(LOG_FILE),
        "live_flags": flags,
        "final_30_lock": lock_result,
        "adaptive_universe": adaptive_status(cfg),
        "legacy_wrapper_delegated": True,
    }


def stop(wait_seconds: int = 75) -> dict[str, Any]:
    from app.runtime_lifecycle_coordinator import stop_paper_session

    out = stop_paper_session(reason="paper_operator_stop", wait_seconds=wait_seconds, kill_tmux=True)
    return {
        **out,
        "tmux_session": SESSION_NAME,
        "logs_preserved": str(LOG_FILE),
        "state_file": str(ROOT / "data" / "paper_session_state.json"),
        "legacy_wrapper_delegated": True,
    }


def check() -> dict[str, Any]:
    active = _tmux_active()
    state = read_json("paper_session_state.json", {}) or {}
    cycle = state.get("last_cycle") if isinstance(state.get("last_cycle"), dict) else {}
    cfg = load_config()
    state_health = state_file_health()
    position_health = position_state_machine_health()
    fast_monitor = fast_monitor_health()
    positions = read_json("positions.json", []) or []
    open_positions = [p for p in positions if isinstance(p, dict) and str(p.get("status", "")).upper() == "OPEN"]
    closed_positions = [p for p in positions if isinstance(p, dict) and str(p.get("status", "")).upper() == "CLOSED"]
    latest_closed = sorted(closed_positions, key=lambda p: str(p.get("closed_at") or p.get("created_at") or ""))[-1] if closed_positions else {}
    max_open_positions = max_open_positions_for_mode(cfg)
    scan = latest_scan()
    try:
        current_scan = scan_universe(cfg, cache_only=True)
        if current_scan.get("universe_count") or not scan:
            scan = current_scan if current_scan.get("universe_count") else {}
    except Exception:
        scan = latest_scan()
    flags = state.get("live_flags") if isinstance(state.get("live_flags"), dict) else _live_flags()
    scanner_out = {
        "scanner_enabled": scan.get("scanner_enabled") if scan.get("scanner_enabled") is not None else bool(getattr(cfg, "nse_scanner_enabled", True)),
        "universe_count": scan.get("universe_count"),
        "scanned_count": scan.get("scanned_count"),
        "eligible_count": scan.get("eligible_count"),
        "selected_candidates_count": scan.get("selected_candidates_count"),
        "selected_candidates": scan.get("selected_candidates"),
        "top_rejection_reasons": scan.get("top_rejection_reasons") or scan.get("rejection_summary"),
        "latest_no_trade_reason": cycle.get("no_trade_reason"),
    }
    final30 = final_30_payload()
    lock = final_30_lock_status()
    if final30:
        scanner_out["final_30_count"] = final30.get("final_30_count")
        scanner_out["final_30_source"] = final30.get("final_30_source")
        scanner_out["final_30_health"] = final30.get("final_30_health")
        scanner_out["final_30_symbols"] = final30.get("symbols")
        scanner_out["discovery_complete"] = final30.get("discovery_complete")
        scanner_out["discovery_scanned_count"] = final30.get("symbols_scanned")
        scanner_out["dhan_budget_status"] = final30.get("dhan_budget_status")
        scanner_out["next_allowed_request_time"] = final30.get("next_allowed_request_time")
        scanner_out["discovery_progress_percent"] = final30.get("discovery_progress_percent")
        scanner_out["candidate_pool_count"] = final30.get("candidate_pool_count")
        scanner_out["next_discovery_action"] = final30.get("next_discovery_action")
        if final30.get("provider_status") is not None:
            scanner_out["provider_status"] = final30.get("provider_status")
    scanner_out["final_30_lock_status"] = lock.get("final_30_lock_status")
    scanner_out["final_30_lock_date"] = lock.get("date")
    scanner_out["full_universe_discovery_ran_this_cycle"] = False
    scanner_out["runtime_scan_symbols_count"] = lock.get("runtime_scan_symbols_count") if lock.get("final_30_lock_status") == "LOCKED" else 0
    if lock.get("final_30_lock_status") == "LOCKED":
        scanner_out["final_30_count"] = lock.get("final_30_count")
        scanner_out["final_30_source"] = lock.get("final_30_source")
        scanner_out["final_30_health"] = lock.get("final_30_health")
        scanner_out["final_30_symbols"] = lock.get("final_30_symbols")
    else:
        for key in ("discovery_scanned_count", "discovery_complete", "discovery_progress_percent", "candidate_pool_count", "final_30_count", "final_30_source", "final_30_health", "final_30_symbols", "next_discovery_action"):
            if scan.get(key) is not None:
                scanner_out[key] = scan.get(key)
    discovery = scan.get("discovery") if isinstance(scan.get("discovery"), dict) else {}
    for key in ("discovery_progress_percent", "candidate_pool_count", "next_discovery_action"):
        if scanner_out.get(key) is None and discovery.get(key) is not None:
            scanner_out[key] = discovery.get(key)
    for key in ("provider_status", "last_ltp_success_at", "data_timestamp", "cache_age_seconds", "missing_ltp_count", "fresh_ltp_count", "low_scan_reasons", "scanner_diagnostics", "dhan_budget_status", "next_allowed_request_time"):
        if scan.get(key) is not None:
            scanner_out[key] = scan.get(key)
    adaptive = adaptive_status(cfg)
    scanner_out["current_live_fresh_ltp_count"] = scanner_out.get("fresh_ltp_count") or 0
    scanner_out["locked_final30_symbol_count"] = lock.get("final_30_count") if lock.get("final_30_lock_status") == "LOCKED" else 0
    scanner_out["current_day_validated_symbol_count"] = adaptive.get("validated_symbol_count") or 0
    scanner_out["previous_day_seed_available"] = bool(lock.get("date") and lock.get("date") != datetime.now(IST).date().isoformat())
    scanner_out["provider_status_context"] = "PAPER_CHECK_CONTEXT"
    scanner_out["provider_blocking_readiness"] = False
    if scanner_out.get("fresh_ltp_count") is not None or scanner_out.get("missing_ltp_count") is not None or scan.get("stale_ltp_count") is not None:
        scanner_out["broad_universe_cache_diagnostics"] = {
            "universe_count": scanner_out.get("universe_count"),
            "current_live_fresh_ltp_count": scanner_out.get("current_live_fresh_ltp_count"),
            "missing_ltp_count": scanner_out.get("missing_ltp_count"),
            "stale_ltp_count": scan.get("stale_ltp_count"),
        }
    if adaptive.get("validated_symbol_count") or adaptive.get("validation_breakdown"):
        scanner_out["active_universe_count"] = adaptive.get("active_universe_count")
        scanner_out["active_universe_validation_breakdown"] = adaptive.get("validation_breakdown")
    final30_trade_data: dict[str, Any] = {}
    final30_symbols_for_data = scanner_out.get("final_30_symbols") if isinstance(scanner_out.get("final_30_symbols"), list) else []
    if scanner_out.get("final_30_lock_status") == "LOCKED" and final30_symbols_for_data:
        try:
            from app.final30_hydration import final30_trade_data_preflight

            final30_trade_data = final30_trade_data_preflight(final30_symbols_for_data, cfg)
        except Exception:
            final30_trade_data = {}
        scanner_out.update(
            {
                "final30_trade_data_status": final30_trade_data.get("final30_trade_data_status"),
                "trade_data_ready_count": final30_trade_data.get("trade_data_ready_count"),
                "min_trade_ready_final30": final30_trade_data.get("min_trade_ready_final30"),
                "missing_candle_count": final30_trade_data.get("missing_candle_count"),
                "stale_candle_count": final30_trade_data.get("stale_candle_count"),
                "hydration_pending_count": final30_trade_data.get("hydration_pending_count"),
                "replacement_required_count": final30_trade_data.get("replacement_required_count"),
                "replacements_used_today": len(((final30_trade_data.get("hydration_attempt_status") or {}).get("replacements") or [])),
                "next_data_action": final30_trade_data.get("next_data_action"),
                "final30_trade_data_blocker": final30_trade_data.get("exact_blocker"),
                "final30_trade_data_bad_symbols": final30_trade_data.get("bad_symbols") or [],
            }
        )
    raw_best_symbol = cycle.get("best_rejected_candidate_symbol")
    raw_score = cycle.get("score_components") if isinstance(cycle.get("score_components"), dict) else None
    bad_by_symbol = {
        str(row.get("symbol") or "").upper(): row
        for row in (final30_trade_data.get("bad_symbols") or [])
        if isinstance(row, dict)
    }
    suppressed_bad_symbol = bad_by_symbol.get(str(raw_best_symbol or (raw_score or {}).get("symbol") or "").upper())
    display_score = None if suppressed_bad_symbol else cycle.get("score_components")
    display_best_symbol = None if suppressed_bad_symbol else raw_best_symbol
    display_no_trade_reason = cycle.get("no_trade_reason")
    if final30_trade_data.get("exact_blocker"):
        display_no_trade_reason = str(final30_trade_data.get("exact_blocker"))
    out = {
        "tmux_session": "active" if active else "inactive",
        "tmux_session_name": SESSION_NAME,
        "legacy_tmux_sessions": _legacy_tmux_sessions(),
        "duplicate_session_blocked": _duplicate_session_blocker().get("duplicate_session_blocked"),
        "market_open_supervisor_active": market_open_supervisor_active(),
        "market_open_supervisor_phase": market_open_supervisor_state().get("phase"),
        "market_open_supervisor_status": market_open_supervisor_state().get("status"),
        "pid": state.get("pid"),
        "latest_cycle": state.get("cycle") or cycle.get("cycle"),
        "current_status": state.get("status"),
        "strategy_status": cycle.get("strategy_status"),
        "agent_status": cycle.get("agent_status"),
        "final_decision": cycle.get("final_decision"),
        "no_trade_reason": display_no_trade_reason,
        "best_rejected_candidate_symbol": display_best_symbol,
        "confidence_score": cycle.get("confidence_score"),
        "required_confidence_threshold": cycle.get("required_confidence_threshold"),
        "score_components": display_score,
        "suppressed_missing_data_symbol": raw_best_symbol if suppressed_bad_symbol else None,
        "rejection_summary": cycle.get("rejection_summary") or cycle.get("strategy_rejection_summary"),
        "risk_gate_reason": cycle.get("risk_gate_reason"),
        "candidate_reached_proceed_stage": cycle.get("candidate_reached_proceed_stage"),
        "candidate_id": cycle.get("candidate_id"),
        "paper_order_id": cycle.get("paper_order_id"),
        "current_session_orders_placed": cycle.get("current_session_orders_placed", 0),
        "open_positions_count": cycle.get("open_positions_count") if cycle.get("open_positions_count") is not None else len(open_positions),
        "fast_monitor_status": fast_monitor.get("fast_monitor_status"),
        "fast_monitor_alive": fast_monitor.get("fast_monitor_alive"),
        "fast_monitor_heartbeat_age_seconds": fast_monitor.get("fast_monitor_heartbeat_age_seconds"),
        "fast_monitor_loop_interval_seconds": fast_monitor.get("fast_monitor_loop_interval_seconds"),
        "fast_monitor_last_check_at": fast_monitor.get("fast_monitor_last_check_at"),
        "monitor_blocking_new_entries": fast_monitor.get("monitor_blocking_new_entries"),
        "monitor_block_reason": fast_monitor.get("monitor_block_reason"),
        "open_position_symbols_monitored": fast_monitor.get("open_position_symbols_monitored"),
        "latest_sl_check_at": fast_monitor.get("latest_sl_check_at"),
        "latest_sl_check_status": fast_monitor.get("latest_sl_check_status"),
        "latest_sl_check_source": fast_monitor.get("latest_sl_check_source"),
        "ltp_fresh": fast_monitor.get("ltp_fresh"),
        "position_price_checks": fast_monitor.get("position_price_checks"),
        "max_open_positions": cycle.get("max_open_positions") if cycle.get("max_open_positions") is not None else max_open_positions,
        "remaining_position_slots": cycle.get("remaining_position_slots") if cycle.get("remaining_position_slots") is not None else max(0, max_open_positions - len(open_positions)),
        "paper_trades_today": cycle.get("paper_trades_today") if cycle.get("paper_trades_today") is not None else paper_trades_today(),
        "paper_max_trades_per_day": cycle.get("paper_max_trades_per_day") if cycle.get("paper_max_trades_per_day") is not None else max_trades_per_day_for_mode(cfg),
        "paper_auto_approval": state.get("paper_auto_approval") or cycle.get("paper_auto_approval") or "STOPPED",
        "eod_squareoff_enabled": cycle.get("eod_squareoff_enabled") if cycle.get("eod_squareoff_enabled") is not None else bool(getattr(cfg, "eod_force_close_paper_positions", True)),
        "no_new_entries_after": cycle.get("no_new_entries_after") or getattr(cfg, "nse_no_new_entries_after_ist", "15:10"),
        "force_exit_after": cycle.get("force_exit_after") or getattr(cfg, "nse_force_exit_after_ist", "15:20"),
        "eod_force_close_status": cycle.get("eod_force_close_status"),
        "eod_closed_positions_count": cycle.get("eod_closed_positions_count", 0),
        "state_file_health": state_health.get("state_file_health"),
        "state_file_blockers": [
            name
            for name, row in (state_health.get("files") or {}).items()
            if isinstance(row, dict) and row.get("status") == "CORRUPT_BLOCK_TRADING"
        ],
        "scanner": scanner_out,
        "live_flags": {
            "trading_mode": flags.get("trading_mode"),
            "LIVE_NOT_ALLOWED": bool(flags.get("live_not_allowed")),
            "live_not_allowed": bool(flags.get("live_not_allowed")),
            "live_order_enabled": bool(flags.get("live_order_enabled")),
            "allow_live_trading": bool(flags.get("allow_live_trading")),
            "real_broker_order_path_called": False,
            "credentials_printed": False,
            "state_file_health": state_health.get("state_file_health"),
        },
        "auto_healer": auto_healer_section(),
    }
    runtime = runtime_conflicts()
    out["runtime_ownership"] = runtime.get("ownership_model")
    out["legacy_processes"] = runtime.get("legacy_processes_found")
    out["runtime_contradictions"] = runtime_contradictions(
        {
            "session": {
                "legacy_sessions_detected": out["legacy_tmux_sessions"],
                "duplicate_sessions_detected": out["duplicate_session_blocked"],
                "canonical_paper_session_active": active,
                "paper_session_status": out["current_status"],
            },
            "open_positions_count": out["open_positions_count"],
        }
    )
    out["runtime_consistency"] = "YELLOW_CONTRADICTION" if out["runtime_contradictions"] else "OK"
    healer = out.get("auto_healer") if isinstance(out.get("auto_healer"), dict) else {}
    blockers = healer.get("current_blockers") if isinstance(healer.get("current_blockers"), list) else []
    if "PROVIDER_WARMING_UP" in blockers and out["scanner"].get("provider_status") == "OK":
        out["scanner"]["provider_status"] = "PROVIDER_WARMING_UP"
        out["scanner"]["provider_blocking_readiness"] = True
    daily = read_json("daily_state.json", {}) or {}
    breach = paper_stop_loss_breach(daily)
    protection_source = _breach_closed_position(positions, breach) or latest_closed
    if protection_source:
        protection = _exit_protection(protection_source)
        protection["blocked_new_entries_due_to_sl_breach"] = bool(breach.get("blocked"))
        out["latest_exit_protection"] = protection
    today_ist = datetime.now(IST).date().isoformat()
    out["previous_session_risk"] = previous_session_risk(today_ist)
    out["stale_open_positions"] = stale_open_intraday_positions(today_ist)
    out["stale_open_positions_count"] = out["stale_open_positions"].get("count", 0)
    out.update(position_health)
    inject_canonical_truth(out)
    _attach_integration_operator_truth(out)
    return out


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Operator helpers for the continuous PAPER tmux session.")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("start")
    stop_parser = sub.add_parser("stop")
    stop_parser.add_argument("--wait-seconds", type=int, default=75)
    sub.add_parser("check")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.cmd == "start":
        out = start()
        print(json.dumps(out, indent=2, default=str))
        return 0 if out["status"] in {"PAPER_SESSION_START_REQUESTED", "PAPER_SESSION_ALREADY_RUNNING"} else 1
    if args.cmd == "stop":
        print(json.dumps(stop(wait_seconds=args.wait_seconds), indent=2, default=str))
        return 0
    if args.cmd == "check":
        out = check()
        try:
            out["adaptive_universe"] = adaptive_status(load_config())
        except Exception:
            out["adaptive_universe"] = {"universe_mode": "SAFE_BLOCKED"}
        print(json.dumps(out, indent=2, default=str))
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
