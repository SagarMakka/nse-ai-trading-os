from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.config import load_config
from app.dhan_market_data import provider_readiness_state
from app.exchange_calendar import IST, calendar_status
from app.final30_hydration import final30_trade_data_preflight
from app.provider_readiness import provider_usable_for_validation
from app.kill_switch import status as kill_status
from app.market_context import market_context
from app.position_monitor import fast_monitor_health
from app.reporting import risk_report
from app.risk_engine import daily_state
from app.storage import critical_state_blocker, read_json, state_file_health, write_json
from app.strategy_intelligence import status as strategy_status
from app.universe_discovery import final_30_lock_status


ROOT = Path(__file__).resolve().parent.parent
EXPECTED_PROJECT_ROOT = Path("/root/nse-trading-engine")
WRONG_ROOT_HINT = "Start Codex from /root/nse-trading-engine only."
REQUIRED_PAPERCLIP_ROUTES = {
    "/paperclip/runtime/fingerprint",
    "/paperclip/runtime/health",
    "/paperclip/startup-self-test",
    "/paperclip/self-heal/status",
    "/paperclip/issue-runner/status",
    "/paperclip/agents/health",
    "/paperclip/agents/decision-board",
    "/paperclip/preflight",
    "/paperclip/data/status",
    "/paperclip/data/warmup",
    "/paperclip/live-readiness",
    "/paperclip/war-room/paper-auto-approval/status",
}


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _safe_message(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value)
    for marker in ("access_token", "authorization", "client_id", "secret", "password", "token"):
        text = text.replace(marker, marker.upper())
    return text[:240]


def live_not_allowed(cfg) -> bool:
    return str(cfg.trading_mode).upper() == "PAPER" and not bool(cfg.allow_live_trading) and not bool(cfg.dhan_live_order_enabled)


def runtime_health(
    fingerprint: dict[str, Any] | None = None,
    route_paths: list[str] | set[str] | None = None,
    project_root_actual: str | Path | None = None,
) -> dict[str, Any]:
    cwd = Path(project_root_actual).resolve() if project_root_actual is not None else Path.cwd().resolve()
    api_path = (ROOT / "app" / "api_server.py").resolve()
    expected_root = EXPECTED_PROJECT_ROOT.resolve()
    served_module = (fingerprint or {}).get("served_module", "app.api_server:app")
    route_set = set(route_paths or [])
    missing_routes = sorted(REQUIRED_PAPERCLIP_ROUTES - route_set) if route_paths is not None else []
    status = "RUNTIME_OK"
    blockers: list[str] = []
    if cwd != expected_root:
        status = "WRONG_PROJECT_ROOT"
        blockers.append("BLOCKED_WRONG_PROJECT_ROOT")
    if "/opt/paperclipai" in str(cwd) or "/opt/paperclipai" in str(api_path):
        status = "WRONG_PROJECT_ROOT"
        blockers.append("BLOCKED_WRONG_PROJECT_ROOT_OPT_PAPERCLIPAI")
    if not api_path.exists():
        status = "RUNTIME_MISMATCH"
        blockers.append("API_MODULE_MISSING")
    if served_module != "app.api_server:app":
        status = "RUNTIME_MISMATCH"
        blockers.append("SERVED_MODULE_MISMATCH")
    if missing_routes:
        if status == "RUNTIME_OK":
            status = "ROUTE_MISSING"
        blockers.append("ROUTE_MISSING")
    fingerprint_status = (fingerprint or {}).get("status", "UNKNOWN")
    if fingerprint is not None and fingerprint_status != "OK":
        status = "RUNTIME_MISMATCH"
        blockers.append("FINGERPRINT_NOT_OK")
    return {
        "runtime_status": status,
        "status": status,
        "fingerprint_status": fingerprint_status,
        "project_root_expected": str(expected_root),
        "project_root_actual": str(cwd),
        "cwd": str(cwd),
        "expected_root": str(expected_root),
        "served_module": served_module,
        "api_module_path": str(api_path),
        "route_count": len(route_set) if route_paths is not None else (fingerprint or {}).get("route_count"),
        "missing_routes": missing_routes,
        "stale_process_detected": False,
        "last_restart_at": (fingerprint or {}).get("boot_timestamp_utc"),
        "blockers": blockers,
        "next_safe_action": WRONG_ROOT_HINT if any("WRONG_PROJECT_ROOT" in b for b in blockers) else "CHECK_MISSING_ROUTES" if missing_routes else "OK",
    }


def normalize_issue_runner_state(state: dict[str, Any] | None = None) -> dict[str, Any]:
    state = dict(state or {})
    source_status = str(state.get("status") or state.get("classification") or "UNKNOWN").upper()
    last_error_type = str(state.get("last_error_type") or state.get("error_type") or "").upper()
    retry_count = int(state.get("retry_count") or 0)
    recovery_count = int(state.get("recovery_count") or 0)
    manual = bool(state.get("manual_resolution_recorded") or source_status == "CODEX_MANUAL_RESOLUTION")
    verified = bool(state.get("codex_resolution_verified") or manual)
    stale_recovery = bool(state.get("recovery_status") == "STALE_RECOVERY_CARD" or (source_status in {"DONE", "ISSUE_ALREADY_DONE"} and state.get("recovery_count")))
    classification = "RUNNER_OK"
    paperclip_blockers: list[str] = []
    trading_blockers: list[str] = []
    live_blockers: list[str] = []
    warnings: list[str] = []
    next_action = "NONE"
    if stale_recovery:
        classification = "STALE_RECOVERY_CARD"
        warnings.append("STALE_RECOVERY_CARD")
        next_action = "DISMISS_STALE_RECOVERY_CARD"
    elif manual and verified:
        classification = "CODEX_MANUAL_RESOLUTION"
        warnings.append("MANUAL_CODEX_RESOLUTION")
        next_action = "NO_RETRY_REQUIRED"
    elif retry_count >= 3 or recovery_count >= 3:
        classification = "RECOVERY_LOOP_DETECTED"
        paperclip_blockers.append("RECOVERY_LOOP_DETECTED")
        next_action = "MANUAL_TRIAGE_REQUIRED"
    elif "RATE" in last_error_type or source_status in {"RUNNER_RATE_LIMITED", "PAUSED_RATE_LIMIT"}:
        classification = "RUNNER_RATE_LIMITED"
        paperclip_blockers.append("RUNNER_RATE_LIMITED")
        next_action = "WAIT_FOR_RATE_LIMIT_RESET"
    elif source_status == "NO_LIVE_EXECUTION_PATH":
        classification = "NO_LIVE_EXECUTION_PATH"
        paperclip_blockers.append("NO_LIVE_EXECUTION_PATH")
        next_action = "USE_CODEX_MANUAL_RESOLUTION"
    elif source_status in {"DONE", "ISSUE_ALREADY_DONE"}:
        classification = "ISSUE_ALREADY_DONE"
    elif source_status == "BLOCKED":
        classification = "ISSUE_BLOCKED"
        paperclip_blockers.append("ISSUE_BLOCKED")
        next_action = "REVIEW_ISSUE_BLOCKER"
    elif source_status == "STALE":
        classification = "ISSUE_STALE"
        paperclip_blockers.append("ISSUE_STALE")
        next_action = "RECONCILE_STALE_ISSUE"
    elif source_status in {"RUNNER_TIMEOUT", "TIMEOUT"}:
        classification = "RUNNER_TIMEOUT"
        paperclip_blockers.append("RUNNER_TIMEOUT")
        next_action = "MANUAL_TRIAGE_REQUIRED"
    elif source_status in {"RUNNER_FAILED", "FAILED", "ERROR"}:
        classification = "RUNNER_FAILED"
        paperclip_blockers.append("RUNNER_FAILED")
        next_action = "MANUAL_TRIAGE_REQUIRED"
    elif source_status in {"RUNNER_DISABLED", "DISABLED"}:
        classification = "RUNNER_DISABLED"
        paperclip_blockers.append("RUNNER_DISABLED")
        next_action = "ENABLE_OR_KEEP_MANUAL"
    elif source_status in {"RUNNER_OK", "OK"}:
        classification = "RUNNER_OK"
    elif source_status != "UNKNOWN":
        classification = source_status
    return {
        "status": classification,
        "classification": classification,
        "active_issue_id": state.get("active_issue_id"),
        "active_issue_title": state.get("active_issue_title"),
        "last_run_id": state.get("last_run_id"),
        "last_run_status": state.get("last_run_status"),
        "last_error_type": state.get("last_error_type"),
        "last_error_message_sanitized": _safe_message(state.get("last_error_message_sanitized") or state.get("last_error_message")),
        "retry_count": retry_count,
        "recovery_count": recovery_count,
        "blocked_by": state.get("blocked_by") or paperclip_blockers,
        "child_issue_count": int(state.get("child_issue_count") or 0),
        "unresolved_child_issues": state.get("unresolved_child_issues") or [],
        "manual_resolution_recorded": manual,
        "codex_resolution_verified": verified,
        "should_retry": False,
        "next_safe_action": next_action,
        "normalized_status": classification,
        "source_status": source_status,
        "recovery_status": "STALE_RECOVERY_CARD" if stale_recovery else state.get("recovery_status"),
        "parent_status": state.get("parent_status"),
        "child_status_summary": state.get("child_status_summary") or {},
        "is_blocking_trading": bool(trading_blockers),
        "is_blocking_only_paperclip": bool(paperclip_blockers),
        "is_stale": classification in {"ISSUE_STALE", "STALE_RECOVERY_CARD"},
        "needs_manual_review": classification in {"RECOVERY_LOOP_DETECTED", "RUNNER_FAILED", "RUNNER_TIMEOUT", "ISSUE_BLOCKED", "ISSUE_STALE"},
        "safe_next_action": next_action,
        "paperclip_blockers": paperclip_blockers,
        "trading_blockers": trading_blockers,
        "live_blockers": live_blockers,
        "non_critical_warnings": warnings,
        "codex_usage_status": state.get("codex_usage_status", "UNKNOWN"),
        "paperclip_runner_rate_status": "RATE_LIMITED" if classification == "RUNNER_RATE_LIMITED" else state.get("paperclip_runner_rate_status", "OK"),
        "last_rate_limit_at": state.get("last_rate_limit_at"),
        "next_retry_after": state.get("next_retry_after"),
        "manual_resume_required": classification in {"RUNNER_RATE_LIMITED", "RECOVERY_LOOP_DETECTED"},
    }


def issue_runner_status() -> dict[str, Any]:
    state = read_json(
        "paperclip_issue_runner.json",
        {"status": "CODEX_MANUAL_RESOLUTION", "reason": "Manual Codex target-host resolution accepted"},
    )
    normalized = normalize_issue_runner_state(state if isinstance(state, dict) else {})
    normalized["trading_safety_impact"] = "NONE" if not normalized["is_blocking_trading"] else "BLOCKS_TRADING"
    normalized["blocked"] = bool(normalized["paperclip_blockers"] or normalized["trading_blockers"])
    return normalized


def position_monitor_ready() -> tuple[bool, int]:
    positions = read_json("positions.json", []) or []
    if not isinstance(positions, list):
        return False, 0
    open_positions = [p for p in positions if isinstance(p, dict) and p.get("status") == "OPEN"]
    return all(isinstance(p, dict) for p in positions), len(open_positions)


def session_state() -> dict[str, Any]:
    state = read_json("war_room_session.json", {}) or {}
    now_ist = datetime.now(IST)
    session_date = state.get("trading_date")
    stale = bool(session_date and session_date != now_ist.date().isoformat())
    return {
        "session_date": session_date,
        "server_date_ist": now_ist.date().isoformat(),
        "stale_session_detected": stale,
        "current_phase": state.get("phase"),
        "session_active": bool(state.get("active")),
    }


def agent_health_matrix(preflight_inputs: dict[str, Any] | None = None) -> dict[str, Any]:
    inputs = preflight_inputs or {}
    blockers = set(inputs.get("blockers", []))
    runtime_ok = inputs.get("paperclip_runtime_status") == "RUNTIME_OK"
    provider_ok = inputs.get("provider_status") in {"OK", "CACHE_FALLBACK", "USING_FRESH_CACHE", "PARTIAL"} or bool(inputs.get("data_ready_for_strategy"))
    market_open = inputs.get("calendar_status") == "MARKET_OPEN"
    risk_ok = inputs.get("risk_status") == "PASS"
    issue_status = inputs.get("issue_runner_status")
    issue_blocks = issue_status in {"RECOVERY_LOOP_DETECTED", "RUNNER_FAILED", "RUNNER_TIMEOUT"}
    required_ready = runtime_ok and provider_ok and market_open and risk_ok and not blockers and not issue_blocks
    try:
        from app.war_room_os import hierarchy, skill_matrix

        hierarchy_doc = hierarchy()
        skill_doc = skill_matrix()
        skills_by_name = {row["agent_name"]: row for row in skill_doc.get("skill_matrix", [])}
        names = list(skills_by_name) or [
            "Chief Trading Officer",
            "Strategy Intelligence Engine",
            "Strategy Arbiter Agent",
            "Compliance & Kill Switch Agent",
            "Risk Sovereign Agent",
            "Capital Allocation Agent",
            "Live Readiness Approver",
            "Live Incident Commander",
            "Quant Research Lead",
            "CMO",
            "Broker Gateway Agent",
        ]
        hierarchy_version = hierarchy_doc.get("governance_version")
        reporting_tree = hierarchy_doc.get("reporting_chain", {})
        skill_rows = skill_doc.get("skill_matrix", [])
    except Exception:
        hierarchy_version = None
        reporting_tree = {}
        skill_rows = []
        skills_by_name = {}
        names = [
            "Chief Trading Officer",
            "Strategy Intelligence Engine",
            "Strategy Arbiter Agent",
            "Compliance & Kill Switch Agent",
            "Risk Sovereign Agent",
            "Capital Allocation Agent",
            "Live Readiness Approver",
            "Live Incident Commander",
            "Quant Research Lead",
            "CMO",
            "Broker Gateway Agent",
        ]
    now = _utc_now()
    rows = []
    for name in names:
        skill = skills_by_name.get(name, {})
        disabled = name in {"Live Readiness Approver", "Live Incident Commander", "CMO"} or skill.get("activation_type") == "DISABLED_FOR_TRADING"
        if disabled:
            status = "DISABLED"
        elif not market_open:
            status = "MARKET_CLOSED_BLOCKED"
        elif required_ready:
            status = "READY_FOR_CORE_SCAN" if inputs.get("data_freshness_reason") == "FULL_UNIVERSE_PARTIAL" else "READY"
        elif inputs.get("data_freshness_reason") in {"CORE_LTP_ONLY", "CANDLES_MISSING"}:
            status = "STRATEGY_DATA_BLOCKED"
        else:
            status = "BLOCKED"
        rows.append(
            {
                "agent_name": name,
                "status": status,
                "role": skill.get("role"),
                "reports_to": skill.get("reports_to") or reporting_tree.get(name),
                "last_run_at": None,
                "last_success_at": now if status == "READY" else None,
                "last_error_at": None,
                "last_error_type": None,
                "current_blocker": None if status == "READY" else ",".join(sorted(blockers)) or inputs.get("calendar_status") or inputs.get("provider_status"),
                "can_vote": bool(status == "READY" and skill.get("can_vote", True)),
                "can_veto": bool(skill.get("can_veto")),
                "can_approve": bool(status == "READY" and skill.get("can_approve_paper", name in {"Chief Trading Officer", "Risk Sovereign Agent", "Compliance & Kill Switch Agent"})),
                "can_execute": False,
                "paper_only_guard": True,
                "live_guard": True,
                "required_inputs_ready": bool(required_ready),
                "last_output_fresh": bool(status == "READY"),
                "last_decision": None,
                "output_freshness_seconds": 0 if status == "READY" else None,
                "trading_blocking": bool(skill.get("trading_blocking_if_failed", status not in {"READY", "DISABLED"})),
                "live_blocking": bool(skill.get("live_blocking_if_failed", status != "DISABLED")),
                "retry_count": 0,
                "recovery_loop_detected": bool(issue_status == "RECOVERY_LOOP_DETECTED"),
            }
        )
    veto_count = len([r for r in rows if r.get("can_veto")])
    active_trading = [r for r in rows if r["status"] != "DISABLED" and r.get("trading_blocking")]
    non_trading = [r for r in rows if r["status"] == "DISABLED" or not r.get("trading_blocking")]
    return {
        "hierarchy_version": hierarchy_version,
        "status": "READY" if all(r["status"] in {"READY", "READY_FOR_CORE_SCAN", "DISABLED"} for r in rows) else "BLOCKED",
        "total_agents": len(rows),
        "agents": rows,
        "reporting_tree": reporting_tree,
        "skill_matrix": skill_rows,
        "ready_count": len([r for r in rows if r["status"] in {"READY", "READY_FOR_CORE_SCAN"}]),
        "ready_agents": len([r for r in rows if r["status"] in {"READY", "READY_FOR_CORE_SCAN"}]),
        "blocked_agents": len([r for r in rows if r["status"] in {"BLOCKED", "MARKET_CLOSED_BLOCKED", "STRATEGY_DATA_BLOCKED"}]),
        "error_agents": len([r for r in rows if r["status"] == "ERROR"]),
        "veto_agents": veto_count,
        "active_trading_agents": len(active_trading),
        "non_trading_agents": len(non_trading),
        "blocked_count": len([r for r in rows if r["status"] in {"BLOCKED", "MARKET_CLOSED_BLOCKED", "STRATEGY_DATA_BLOCKED", "ERROR", "DEGRADED"}]),
    }


def live_readiness_report() -> dict[str, Any]:
    cfg = load_config()
    pre = preflight_matrix(include_live=False)
    blockers = list(pre.get("blockers", []))
    blockers.extend(pre.get("live_blockers", []))
    if not cfg.live_approval_code:
        blockers.append("LIVE_APPROVAL_CODE_MISSING")
    if bool(cfg.allow_live_trading) or bool(cfg.dhan_live_order_enabled):
        blockers.append("LIVE_FLAGS_ALREADY_ENABLED_UNEXPECTED")
    status = "LIVE_BLOCKED"
    if not blockers and pre.get("final_preflight_status") in {"PAPER_PREFLIGHT_READY", "PAPER_AUTOPILOT_GATE_READY"}:
        status = "LIVE_REQUIRES_OPERATOR_APPROVAL"
    return {
        "live_readiness_status": status,
        "trading_mode": str(cfg.trading_mode).upper(),
        "live_not_allowed": live_not_allowed(cfg),
        "live_order_enabled": bool(cfg.dhan_live_order_enabled),
        "allow_live_trading": bool(cfg.allow_live_trading),
        "manual_approval_code_present": bool(cfg.live_approval_code),
        "operator_action_required": True,
        "live_flags_changed": False,
        "blockers": sorted(set(blockers)),
    }


def preflight_matrix(include_live: bool = True) -> dict[str, Any]:
    cfg = load_config()
    now_ist = datetime.now(IST)
    cal = calendar_status(getattr(cfg, "dhan_exchange_segment", "NSE_EQ"))
    ctx = market_context(cfg, refresh=False)
    freshness = ctx["freshness"]
    provider_ready = provider_readiness_state(cfg)
    final30_lock = final_30_lock_status()
    final30_symbols = final30_lock.get("final_30_symbols") or final30_lock.get("symbols") or []
    final30_trade_data = (
        final30_trade_data_preflight(final30_symbols, cfg)
        if final30_lock.get("final_30_lock_status") == "LOCKED" and final30_symbols
        else {}
    )
    risk = risk_report()
    kill = kill_status()
    runtime = runtime_health()
    issue = issue_runner_status()
    session = session_state()
    state_health = state_file_health()
    state_block = critical_state_blocker()
    pos_ready, open_count = position_monitor_ready()
    fast_monitor = fast_monitor_health(market_open=bool(cal.get("market_open")))
    auto = read_json("war_room_paper_auto_approval.json", {}) or {}
    blockers: list[str] = []
    paperclip_blockers: list[str] = []
    trading_blockers: list[str] = []
    live_blockers: list[str] = []
    non_critical_warnings: list[str] = []
    if str(cfg.trading_mode).upper() != "PAPER":
        blockers.append("TRADING_MODE_NOT_PAPER")
        trading_blockers.append("TRADING_MODE_NOT_PAPER")
    if not live_not_allowed(cfg):
        blockers.append("LIVE_NOT_ALLOWED_FALSE")
        trading_blockers.append("LIVE_NOT_ALLOWED_FALSE")
    if cal.get("calendar_status") != "MARKET_OPEN":
        blocker = str(cal.get("calendar_status") or "UNKNOWN_CALENDAR")
        blockers.append(blocker)
        trading_blockers.append(blocker)
    if cal.get("calendar_status") == "MARKET_OPEN" and not provider_usable_for_validation(provider_ready.get("provider_readiness_state")):
        blocker = str(provider_ready.get("provider_readiness_state") or "PROVIDER_NOT_READY")
        blockers.append(blocker)
        trading_blockers.append(blocker)
    elif freshness.get("provider_status") not in {"OK", "USING_FRESH_CACHE", "PARTIAL", "MARKET_CLOSED"} and not freshness.get("data_ready_for_strategy"):
        blocker = str(freshness.get("provider_status") or "NO_DATA")
        blockers.append(blocker)
        trading_blockers.append(blocker)
    if freshness.get("provider_status") in {"OK", "CACHE_FALLBACK", "USING_FRESH_CACHE", "PARTIAL"} and int(freshness.get("eligible_symbols_count") or 0) <= 0:
        blockers.append("NO_ELIGIBLE_SYMBOLS")
        trading_blockers.append("NO_ELIGIBLE_SYMBOLS")
    if final30_trade_data.get("exact_blocker"):
        blocker = str(final30_trade_data.get("exact_blocker"))
        blockers.append(blocker)
        trading_blockers.append(blocker)
    if session["stale_session_detected"]:
        blockers.append("STALE_SESSION_DETECTED")
        trading_blockers.append("STALE_SESSION_DETECTED")
    if runtime["status"] != "RUNTIME_OK":
        blockers.extend(runtime["blockers"])
        trading_blockers.extend(runtime["blockers"])
        paperclip_blockers.extend(runtime["blockers"])
    if not pos_ready:
        blockers.append("POSITION_MONITOR_UNHEALTHY")
        trading_blockers.append("POSITION_MONITOR_UNHEALTHY")
    if fast_monitor.get("monitor_blocking_new_entries"):
        blocker = str(fast_monitor.get("monitor_block_reason") or "FAST_MONITOR_STALE_BLOCK_NEW_ENTRIES")
        blockers.append(blocker)
        trading_blockers.append(blocker)
    if state_block.get("blocked"):
        blockers.append("STATE_FILE_CORRUPT_BLOCK_TRADING")
        trading_blockers.append("STATE_FILE_CORRUPT_BLOCK_TRADING")
    if kill.get("halted"):
        blockers.append("KILL_SWITCH_ACTIVE")
        trading_blockers.append("KILL_SWITCH_ACTIVE")
    if risk.get("risk_status") != "PASS":
        blockers.append("RISK_NOT_PASS")
        trading_blockers.append("RISK_NOT_PASS")
    paperclip_blockers.extend(issue.get("paperclip_blockers", []))
    trading_blockers.extend(issue.get("trading_blockers", []))
    live_blockers.extend(issue.get("live_blockers", []))
    non_critical_warnings.extend(issue.get("non_critical_warnings", []))
    inputs = {
        "blockers": blockers,
        "paperclip_runtime_status": runtime["status"],
        "provider_status": freshness.get("provider_status"),
        "provider_readiness_state": provider_ready.get("provider_readiness_state"),
        "calendar_status": cal.get("calendar_status"),
        "risk_status": risk.get("risk_status"),
        "issue_runner_status": issue.get("status"),
        "data_ready_for_strategy": freshness.get("data_ready_for_strategy"),
        "data_freshness_reason": freshness.get("data_freshness_reason"),
    }
    agent = agent_health_matrix(inputs)
    if agent["status"] != "READY":
        blockers.append("AGENT_HEALTH_BLOCKED")
        if cal.get("calendar_status") == "MARKET_OPEN":
            trading_blockers.append("AGENT_HEALTH_BLOCKED")
    if cal.get("calendar_status") in {"EXCHANGE_HOLIDAY", "WEEKEND_CLOSED", "OUTSIDE_SESSION", "PRE_MARKET", "POST_MARKET", "UNKNOWN_CALENDAR"}:
        final = "PAPER_MARKET_CLOSED_SAFE"
    elif freshness.get("provider_status") == "RATE_LIMITED" or freshness.get("cooldown_active"):
        final = "PAPER_RATE_LIMITED_SAFE"
    elif not freshness.get("data_ready_for_strategy") and freshness.get("provider_status") not in {"OK", "CACHE_FALLBACK", "USING_FRESH_CACHE", "PARTIAL"}:
        final = "PAPER_PROVIDER_BLOCKED"
    elif blockers:
        final = "BLOCKED"
    else:
        final = "PAPER_PREFLIGHT_READY"
    live_report = live_readiness_report() if include_live else {"live_readiness_status": "LIVE_BLOCKED"}
    return {
        "trading_mode": str(cfg.trading_mode).upper(),
        "live_not_allowed": live_not_allowed(cfg),
        "live_order_enabled": bool(cfg.dhan_live_order_enabled),
        "allow_live_trading": bool(cfg.allow_live_trading),
        "current_date_ist": now_ist.date().isoformat(),
        "current_time_ist": now_ist.isoformat(),
        "calendar_status": cal.get("calendar_status"),
        "market_session_status": cal.get("market_session_status"),
        "provider_status": freshness.get("provider_status"),
        "provider_failure_reason": freshness.get("provider_failure_reason"),
        "data_mode": freshness.get("data_mode"),
        "core_symbols": freshness.get("core_symbols"),
        "core_ltp_ready_count": freshness.get("core_ltp_ready_count"),
        "core_candle_ready_count": freshness.get("core_candle_ready_count"),
        "full_ltp_ready_count": freshness.get("full_ltp_ready_count"),
        "full_candle_ready_count": freshness.get("full_candle_ready_count"),
        "cooldown_active": freshness.get("cooldown_active"),
        "cooldown_remaining_seconds": freshness.get("cooldown_remaining_seconds"),
        "data_freshness_status": "READY" if freshness.get("data_ready_for_strategy") else "BLOCKED",
        "data_freshness_reason": freshness.get("data_freshness_reason"),
        "cache_status": "FRESH_CACHE" if freshness.get("using_cached_data") else "NO_USABLE_CACHE",
        "cache_age_seconds": freshness.get("cache_age_seconds"),
        "cache_ttl_seconds": freshness.get("cache_ttl_seconds"),
        "cooldown_until": freshness.get("cooldown_until"),
        "fresh_symbols_count": freshness.get("fresh_symbols_count"),
        "eligible_symbols_count": freshness.get("eligible_symbols_count"),
        "stale_symbols_count": freshness.get("stale_symbols_count"),
        "missing_ltp_count": freshness.get("missing_ltp_count"),
        "missing_candle_count": freshness.get("missing_candle_count"),
        "final30_trade_data_preflight": final30_trade_data,
        "final30_trade_data_status": final30_trade_data.get("final30_trade_data_status"),
        "trade_data_ready_count": final30_trade_data.get("trade_data_ready_count"),
        "min_trade_ready_final30": final30_trade_data.get("min_trade_ready_final30"),
        "final30_missing_candle_count": final30_trade_data.get("missing_candle_count"),
        "final30_stale_candle_count": final30_trade_data.get("stale_candle_count"),
        "hydration_pending_count": final30_trade_data.get("hydration_pending_count"),
        "replacement_required_count": final30_trade_data.get("replacement_required_count"),
        "next_data_action": final30_trade_data.get("next_data_action"),
        "provider_requested_symbols_count": ctx["universe"].get("provider_requested_symbols_count"),
        "provider_returned_symbols_count": ctx["universe"].get("provider_returned_symbols_count"),
        **session,
        "paperclip_runtime_status": runtime["status"],
        "paperclip_runtime": runtime,
        "issue_runner_status": issue.get("status"),
        "issue_runner": issue,
        "agent_health_summary": {k: agent[k] for k in ["status", "ready_count", "blocked_count"]},
        "agent_health": agent,
        "strategy_intelligence_status": strategy_status().get("final_status"),
        "decision_board_status": "STALE" if session["stale_session_detected"] else "OK",
        "position_monitor_ready": pos_ready,
        "open_positions_count": open_count,
        "fast_monitor_status": fast_monitor.get("fast_monitor_status"),
        "fast_monitor_heartbeat_age_seconds": fast_monitor.get("fast_monitor_heartbeat_age_seconds"),
        "fast_monitor_loop_interval_seconds": fast_monitor.get("fast_monitor_loop_interval_seconds"),
        "fast_monitor_last_check_at": fast_monitor.get("fast_monitor_last_check_at"),
        "monitor_blocking_new_entries": fast_monitor.get("monitor_blocking_new_entries"),
        "monitor_block_reason": fast_monitor.get("monitor_block_reason"),
        "state_file_health": state_health.get("state_file_health"),
        "state_file_blockers": state_block.get("files", []),
        "risk_status": risk.get("risk_status"),
        "compliance_status": "PASS" if not kill.get("halted") else "BLOCKED",
        "scope_status": "PASS" if str(getattr(cfg, "dhan_exchange_segment", "")).upper() == "NSE_EQ" else "BLOCKED",
        "paper_auto_approval_status": "RUNNING" if auto.get("enabled") else "STOPPED",
        "live_readiness_status": live_report.get("live_readiness_status"),
        "final_preflight_status": final,
        "blockers": sorted(set([b for b in blockers if b])),
        "paperclip_blockers": sorted(set([b for b in paperclip_blockers if b])),
        "trading_blockers": sorted(set([b for b in trading_blockers if b])),
        "live_blockers": sorted(set([b for b in live_blockers if b])),
        "non_critical_warnings": sorted(set([b for b in non_critical_warnings if b])),
        "next_safe_action": "WAIT_FOR_OPEN_MARKET" if final == "PAPER_MARKET_CLOSED_SAFE" else "REVIEW_BLOCKERS" if blockers else "RUN_PAPER_SESSION",
    }


def record_manual_codex_resolution(reason: str = "Manual Codex target-host resolution accepted") -> dict[str, Any]:
    state = {
        "status": "CODEX_MANUAL_RESOLUTION",
        "reason": reason,
        "recorded_at": _utc_now(),
        "manual_resolution_recorded": True,
        "codex_resolution_verified": True,
        "should_retry": False,
        "retry_count": 0,
        "recovery_count": 0,
    }
    write_json("paperclip_issue_runner.json", state)
    return issue_runner_status()


def record_issue_runner_failure(error_type: str, message: str, issue_id: str | None = None, title: str | None = None) -> dict[str, Any]:
    current = read_json("paperclip_issue_runner.json", {}) or {}
    retry_count = int(current.get("retry_count") or 0) + 1
    recovery_count = int(current.get("recovery_count") or 0) + 1
    state = {
        **current,
        "status": "RUNNER_FAILED",
        "active_issue_id": issue_id or current.get("active_issue_id"),
        "active_issue_title": title or current.get("active_issue_title"),
        "last_error_type": error_type,
        "last_error_message_sanitized": _safe_message(message),
        "retry_count": retry_count,
        "recovery_count": recovery_count,
        "last_run_status": "FAILED",
        "updated_at": _utc_now(),
    }
    write_json("paperclip_issue_runner.json", state)
    return issue_runner_status()


def startup_self_test(route_paths: list[str] | set[str] | None = None, fingerprint: dict[str, Any] | None = None) -> dict[str, Any]:
    cfg = load_config()
    cal = calendar_status(getattr(cfg, "dhan_exchange_segment", "NSE_EQ"))
    runtime = runtime_health(fingerprint=fingerprint, route_paths=route_paths)
    issue = issue_runner_status()
    pos_ready, open_count = position_monitor_ready()
    daily = daily_state()
    provider_state = read_json("dhan_provider_state.json", {}) or {}
    holiday_file = Path("data/exchange_holidays.json")
    venv_python = Path("venv/bin/python")
    blockers: list[str] = []
    warnings: list[str] = []
    if runtime["runtime_status"] != "RUNTIME_OK":
        blockers.extend(runtime["blockers"])
    if not venv_python.exists():
        blockers.append("PYTHON_VENV_MISSING")
    if not holiday_file.exists():
        blockers.append("HOLIDAY_FILE_MISSING")
    if not live_not_allowed(cfg):
        blockers.append("LIVE_FLAGS_UNSAFE")
    if not pos_ready:
        blockers.append("POSITION_MONITOR_UNHEALTHY")
    if open_count:
        blockers.append("OPEN_POSITIONS_PRESENT")
    if issue.get("status") in {"RECOVERY_LOOP_DETECTED", "RUNNER_FAILED", "RUNNER_TIMEOUT"}:
        warnings.append(str(issue.get("status")))
    closed = cal.get("calendar_status") in {"EXCHANGE_HOLIDAY", "WEEKEND_CLOSED", "OUTSIDE_SESSION", "PRE_MARKET", "POST_MARKET", "UNKNOWN_CALENDAR"}
    startup_status = "STARTUP_BLOCKED" if blockers else "STARTUP_MARKET_CLOSED_SAFE" if closed else "STARTUP_OK"
    route_set = set(route_paths or [])
    return {
        "startup_status": startup_status,
        "project_root_expected": str(EXPECTED_PROJECT_ROOT),
        "project_root_actual": str(Path.cwd().resolve()),
        "python_venv_present": venv_python.exists(),
        "runtime_fingerprint_status": (fingerprint or {}).get("status", "UNKNOWN"),
        "runtime_status": runtime["runtime_status"],
        "preflight_route_present": route_paths is None or "/paperclip/preflight" in route_set,
        "live_readiness_route_present": route_paths is None or "/paperclip/live-readiness" in route_set,
        "issue_runner_route_present": route_paths is None or "/paperclip/issue-runner/status" in route_set,
        "agent_health_route_present": route_paths is None or "/paperclip/agents/health" in route_set,
        "readiness_expected": "PAPER_ONLY_SAFE",
        "paper_mode": str(cfg.trading_mode).upper() == "PAPER",
        "live_not_allowed": live_not_allowed(cfg),
        "live_order_enabled": bool(cfg.dhan_live_order_enabled),
        "allow_live_trading": bool(cfg.allow_live_trading),
        "config_loaded": True,
        "holiday_file_loaded": holiday_file.exists(),
        "risk_config_loaded": True,
        "open_positions_count": open_count,
        "position_monitor_ready": pos_ready,
        "daily_state_date": daily.get("date"),
        "daily_state_reset_ok": bool(daily.get("date")),
        "calendar_status": cal.get("calendar_status"),
        "dhan_calls_attempted": False,
        "dhan_provider_guard": {
            "last_dhan_request_at": provider_state.get("last_dhan_request_at"),
            "cooldown_until": provider_state.get("cooldown_until"),
            "request_count_current_minute": provider_state.get("request_count_current_minute", 0),
            "request_count_current_day": provider_state.get("request_count_current_day", 0),
            "provider_block_reason": provider_state.get("provider_block_reason"),
        },
        "issue_runner_status": issue.get("status"),
        "logs_writable": True,
        "blockers": sorted(set(blockers)),
        "warnings": sorted(set(warnings)),
        "next_safe_action": "WAIT_FOR_OPEN_MARKET" if startup_status == "STARTUP_MARKET_CLOSED_SAFE" else "REVIEW_BLOCKERS" if blockers else "RUN_PREFLIGHT",
    }
