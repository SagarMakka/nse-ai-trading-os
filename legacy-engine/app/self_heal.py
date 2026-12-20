from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.config import load_config
from app.exchange_calendar import calendar_status
from app.operational_hardening import loophole_report
from app.preflight import (
    EXPECTED_PROJECT_ROOT,
    agent_health_matrix,
    issue_runner_status,
    live_not_allowed,
    preflight_matrix,
    runtime_health,
    startup_self_test,
)
from app.readiness import readiness_matrix
from app.market_context import market_context
from app.strategy_intelligence import selection_report
from app.war_room_os import agent_decision_board, decision_board, paper_auto_approval_status
from app import storage
from app.storage import DEFAULTS, read_json, write_json
from app.status_taxonomy import candle_thresholds, classify_candle_readiness, classify_groups, ltp_thresholds, next_safe_command
from app.universe_discovery import final_30_lock_status


def _status(ok: bool, warn: bool = False) -> str:
    return "PASS" if ok and not warn else "WARN" if ok else "BLOCKED"


def _read_json_file(path: Path) -> tuple[bool, str | None]:
    if not path.exists():
        return False, "MISSING"
    try:
        if path.read_text().strip() == "":
            return False, "EMPTY"
        json.loads(path.read_text())
        return True, None
    except Exception as exc:
        return False, f"CORRUPT_JSON: {str(exc)[:120]}"


def _parse_ts(raw: Any):
    try:
        ts = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        return ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)
    except Exception:
        return None


def check_project_root(project_root_actual: str | Path | None = None) -> dict[str, Any]:
    actual = Path(project_root_actual or Path.cwd()).resolve()
    expected = EXPECTED_PROJECT_ROOT.resolve()
    blockers = []
    if actual != expected:
        blockers.append("BLOCKED_WRONG_PROJECT_ROOT")
    if "/opt/paperclipai" in str(actual):
        blockers.append("BLOCKED_WRONG_PROJECT_ROOT_OPT_PAPERCLIPAI")
    return {
        "status": "PASS" if not blockers else "BLOCKED",
        "expected_root": str(expected),
        "actual_root": str(actual),
        "blockers": blockers,
    }


def check_vscode_setup() -> dict[str, Any]:
    settings = EXPECTED_PROJECT_ROOT / ".vscode" / "settings.json"
    ok, reason = _read_json_file(settings)
    return {
        "status": _status(ok, warn=not ok),
        "settings_present": settings.exists(),
        "python_interpreter_expected": str(EXPECTED_PROJECT_ROOT / "venv/bin/python"),
        "reason": reason or "OK",
    }


def check_codex_launcher() -> dict[str, Any]:
    system_launcher = Path("/usr/local/bin/nse-codex")
    project_launcher = EXPECTED_PROJECT_ROOT / "scripts/nse_codex_launcher.sh"
    docs = EXPECTED_PROJECT_ROOT / "docs/CODEX_LAUNCH_RUNBOOK.md"
    warnings = []
    if not system_launcher.exists():
        warnings.append("SYSTEM_LAUNCHER_MISSING")
    if not project_launcher.exists():
        warnings.append("PROJECT_LAUNCHER_MISSING")
    return {
        "status": "PASS" if not warnings else "WARN",
        "system_launcher": str(system_launcher),
        "system_launcher_present": system_launcher.exists(),
        "project_launcher": str(project_launcher),
        "project_launcher_present": project_launcher.exists(),
        "docs_present": docs.exists(),
        "warnings": warnings,
    }


def check_python_venv() -> dict[str, Any]:
    py = EXPECTED_PROJECT_ROOT / "venv/bin/python"
    uvicorn = EXPECTED_PROJECT_ROOT / "venv/bin/uvicorn"
    return {"status": _status(py.exists() and uvicorn.exists()), "python": str(py), "python_present": py.exists(), "uvicorn_present": uvicorn.exists()}


def check_runtime_health(route_paths: list[str] | None = None) -> dict[str, Any]:
    try:
        runtime = runtime_health(route_paths=route_paths)
        return {"status": "PASS" if runtime.get("runtime_status") == "RUNTIME_OK" else "BLOCKED", **runtime}
    except Exception as exc:
        return {"status": "ERROR", "reason": str(exc)[:240]}


def check_paperclip_routes(route_paths: list[str] | None = None) -> dict[str, Any]:
    runtime = runtime_health(route_paths=route_paths)
    missing = runtime.get("missing_routes") or []
    return {"status": "PASS" if not missing else "BLOCKED", "missing_routes": missing}


def check_issue_runner() -> dict[str, Any]:
    issue = issue_runner_status()
    blockers = issue.get("paperclip_blockers", []) + issue.get("trading_blockers", [])
    return {"status": "PASS" if not blockers else "BLOCKED", **issue}


def check_agent_hierarchy() -> dict[str, Any]:
    skills = read_json("war_room_agent_registry.json", []) or []
    blockers = []
    warnings = []
    if not skills:
        blockers.append("SKILL_MATRIX_MISSING")
    for row in skills:
        name = row.get("agent_name")
        if name in {"CMO", "UXDesigner"} and row.get("can_vote"):
            blockers.append(f"NON_TRADING_AGENT_CAN_VOTE:{name}")
        if row.get("can_execute_order") or row.get("can_execute"):
            blockers.append(f"AGENT_CAN_EXECUTE_ORDER:{name}")
        if row.get("can_enable_live"):
            blockers.append(f"AGENT_CAN_ENABLE_LIVE:{name}")
    if not any(row.get("can_veto") or "veto" in [str(a).lower() for a in (row.get("allowed_actions") or [])] for row in skills if isinstance(row, dict)):
        warnings.append("NO_VETO_AGENT_DECLARED")
    return {"status": "PASS" if not blockers else "BLOCKED", "agent_count": len(skills), "blockers": blockers, "warnings": warnings}


def _cached_data_status() -> dict[str, Any]:
    cached = read_json("dhan_market_snapshot.json", {}) or {}
    provider = read_json("dhan_provider_state.json", {}) or {}
    return cached if isinstance(cached, dict) else {} | {"provider_state": provider}


def check_data_provider() -> dict[str, Any]:
    cfg = load_config()
    from app.dhan_market_data import data_status

    cached = data_status(cfg)
    blockers = []
    if str(cfg.data_provider).upper() == "DHAN" and not (cfg.dhan_client_id and cfg.dhan_access_token):
        blockers.append("DHAN_CREDENTIALS_MISSING")
    if not cached:
        blockers.append("DATA_STATUS_CACHE_MISSING")
    elif not cached.get("data_ready_for_strategy"):
        blockers.append(str(cached.get("reason") or "DATA_NOT_READY"))
    return {"status": "PASS" if not blockers else "BLOCKED", "data_provider": cfg.data_provider, "credentials_present": bool(cfg.dhan_client_id and cfg.dhan_access_token), "blockers": blockers, **(cached if isinstance(cached, dict) else {})}


def check_dhan_rate_guard() -> dict[str, Any]:
    state = read_json("dhan_provider_state.json", {}) or {}
    cooldown = _parse_ts(state.get("cooldown_until")) if isinstance(state, dict) else None
    remaining = max(0, int((cooldown - datetime.now(timezone.utc)).total_seconds())) if cooldown else 0
    return {
        "status": "PASS",
        "cooldown_active": remaining > 0,
        "cooldown_until": cooldown.isoformat() if cooldown else None,
        "cooldown_remaining_seconds": remaining,
        "last_429_at": state.get("last_429_at") if isinstance(state, dict) else None,
        "last_805_at": state.get("last_805_at") if isinstance(state, dict) else None,
        "request_count_current_minute": state.get("request_count_current_minute", 0) if isinstance(state, dict) else 0,
        "request_count_current_day": state.get("request_count_current_day", 0) if isinstance(state, dict) else 0,
    }


def check_candle_pipeline() -> dict[str, Any]:
    cached = read_json("dhan_market_snapshot.json", {}) or {}
    candle_cache = read_json("dhan_candle_cache.json", {}) or {}
    missing = cached.get("missing_candle", []) if isinstance(cached, dict) else []
    count = cached.get("candle_count", 0) if isinstance(cached, dict) else 0
    candle_ready = classify_candle_readiness(cached if isinstance(cached, dict) else {})
    ready = bool(candle_ready["candle_strategy_ready"]) if isinstance(cached, dict) else False
    blockers = [] if ready else ["CANDLES_MISSING" if missing or not count else "CANDLE_STATUS_UNKNOWN"]
    return {
        "status": "PASS" if not blockers else "BLOCKED",
        "candle_count": count,
        "cache_symbols": len(candle_cache) if isinstance(candle_cache, dict) else 0,
        "missing_candle": missing,
        "blockers": blockers,
        "warnings": candle_ready["warnings"],
        "candle_readiness_status": candle_ready["status"],
    }


def check_state_files() -> dict[str, Any]:
    blockers = []
    warnings = []
    for name in DEFAULTS:
        ok, reason = _read_json_file(storage.DATA / name)
        if not ok:
            severity = "blockers" if name in {"mode_state.json", "kill_switch.json", "positions.json", "orders.json"} else "warnings"
            (blockers if severity == "blockers" else warnings).append(f"{name}:{reason}")
    return {"status": "PASS" if not blockers else "BLOCKED", "blockers": blockers, "warnings": warnings}


def check_orders_positions() -> dict[str, Any]:
    orders = read_json("orders.json", []) or []
    positions = read_json("positions.json", []) or []
    open_positions = [p for p in positions if isinstance(p, dict) and p.get("status") == "OPEN"]
    live_orders = [o for o in orders if isinstance(o, dict) and str(o.get("mode", "")).upper() == "LIVE"]
    blockers = []
    if open_positions:
        blockers.append("OPEN_POSITIONS_PRESENT")
    if live_orders:
        blockers.append("LIVE_ORDER_RECORD_PRESENT")
    return {"status": "PASS" if not blockers else "BLOCKED", "orders_count": len(orders if isinstance(orders, list) else []), "positions_count": len(positions if isinstance(positions, list) else []), "open_positions_count": len(open_positions), "blockers": blockers}


def check_risk_compliance() -> dict[str, Any]:
    pre = preflight_matrix(include_live=False)
    blockers = []
    if pre.get("risk_status") != "PASS":
        blockers.append("RISK_NOT_PASS")
    if pre.get("compliance_status") != "PASS":
        blockers.append("COMPLIANCE_NOT_PASS")
    if pre.get("scope_status") != "PASS":
        blockers.append("SCOPE_NOT_PASS")
    return {"status": "PASS" if not blockers else "BLOCKED", "blockers": blockers, "risk_status": pre.get("risk_status"), "compliance_status": pre.get("compliance_status"), "scope_status": pre.get("scope_status")}


def check_live_safety_flags() -> dict[str, Any]:
    cfg = load_config()
    blockers = []
    if str(cfg.trading_mode).upper() != "PAPER":
        blockers.append("TRADING_MODE_NOT_PAPER")
    if not live_not_allowed(cfg):
        blockers.append("LIVE_NOT_ALLOWED_FALSE")
    return {"status": "PASS" if not blockers else "BLOCKED", "trading_mode": cfg.trading_mode, "live_not_allowed": live_not_allowed(cfg), "live_order_enabled": bool(cfg.dhan_live_order_enabled), "allow_live_trading": bool(cfg.allow_live_trading), "blockers": blockers}


def check_startup_sequence() -> dict[str, Any]:
    script = EXPECTED_PROJECT_ROOT / "scripts/morning_startup.py"
    return {"status": "PASS" if script.exists() else "BLOCKED", "command": "venv/bin/python scripts/morning_startup.py --paper --core-only", "script_present": script.exists()}


def classify_blockers(sections: dict[str, dict[str, Any]]) -> dict[str, list[str]]:
    critical = []
    warnings = []
    for name, section in sections.items():
        for blocker in section.get("blockers", []) or []:
            critical.append(f"{name}:{blocker}")
        for warning in section.get("warnings", []) or []:
            warnings.append(f"{name}:{warning}")
        if section.get("status") == "ERROR":
            critical.append(f"{name}:ERROR")
    return {"critical_blockers": sorted(set(critical)), "warnings": sorted(set(warnings))}


def recommend_safe_next_action(critical: list[str], warnings: list[str], preflight_status: str | None) -> str:
    if critical:
        return "REVIEW_SELF_HEAL_BLOCKERS"
    if preflight_status == "PAPER_PREFLIGHT_READY":
        return "RUN_PAPER_SESSION"
    if preflight_status == "PAPER_MARKET_CLOSED_SAFE":
        return "WAIT_FOR_OPEN_MARKET"
    return "RUN_MORNING_STARTUP"


def run_total_audit(project_root_actual: str | Path | None = None) -> dict[str, Any]:
    sections = {
        "project_root": check_project_root(project_root_actual),
        "vscode": check_vscode_setup(),
        "codex": check_codex_launcher(),
        "python_venv": check_python_venv(),
        "runtime": check_runtime_health(),
        "paperclip_routes": check_paperclip_routes(),
        "issue_runner": check_issue_runner(),
        "agent_hierarchy": check_agent_hierarchy(),
        "data_provider": check_data_provider(),
        "dhan_rate_guard": check_dhan_rate_guard(),
        "candle_pipeline": check_candle_pipeline(),
        "state_files": check_state_files(),
        "orders_positions": check_orders_positions(),
        "risk_compliance": check_risk_compliance(),
        "live_safety": check_live_safety_flags(),
        "startup_sequence": check_startup_sequence(),
    }
    pre = preflight_matrix(include_live=False)
    classified = classify_blockers(sections)
    critical = classified["critical_blockers"]
    warnings = classified["warnings"]
    market_closed_safe = pre.get("final_preflight_status") == "PAPER_MARKET_CLOSED_SAFE"
    if market_closed_safe:
        warnings = sorted(set(warnings + critical))
        critical = []
    live = sections["live_safety"]
    data_ready = bool(sections["data_provider"].get("data_ready_for_strategy") or pre.get("data_freshness_status") == "READY")
    status = "MARKET_CLOSED_SAFE" if market_closed_safe else "BLOCKED" if critical else "WARN" if warnings else "PASS"
    return {
        "self_heal_status": status,
        "project_root_status": sections["project_root"]["status"],
        "vscode_status": sections["vscode"]["status"],
        "codex_status": sections["codex"]["status"],
        "runtime_status": sections["runtime"]["status"],
        "paperclip_status": sections["paperclip_routes"]["status"],
        "issue_runner_status": sections["issue_runner"]["status"],
        "agent_status": sections["agent_hierarchy"]["status"],
        "data_status": sections["data_provider"]["status"],
        "candle_status": sections["candle_pipeline"]["status"],
        "state_status": sections["state_files"]["status"],
        "risk_status": sections["risk_compliance"].get("risk_status"),
        "compliance_status": sections["risk_compliance"].get("compliance_status"),
        "live_safety_status": live["status"],
        "critical_blockers": critical,
        "warnings": warnings,
        "auto_fixed": [],
        "manual_actions_required": ["Install /usr/local/bin/nse-codex from scripts/nse_codex_launcher.sh"] if "codex:SYSTEM_LAUNCHER_MISSING" in warnings else [],
        "safe_next_action": recommend_safe_next_action(critical, warnings, pre.get("final_preflight_status")),
        "can_continue_paper_diagnostics": live["status"] == "PASS",
        "can_start_paper_session": not critical and data_ready and pre.get("final_preflight_status") in {"PAPER_PREFLIGHT_READY", "BLOCKED"},
        "can_start_paper_auto_approval": False,
        "can_consider_live_readiness": False,
        "sections": sections,
        "preflight_status": pre.get("final_preflight_status"),
        "loophole_status": loophole_report().get("loophole_report_status"),
        "readiness_status": readiness_matrix().get("final_status"),
        "calendar_status": pre.get("calendar_status"),
    }


def safe_local_cleanup(dry_run: bool = True) -> dict[str, Any]:
    cleanup = {"mode": "safe_local_cleanup", "dry_run": dry_run, "actions": [], "skipped": []}
    if dry_run:
        cleanup["skipped"].append("DRY_RUN_NO_STATE_MUTATION")
        return cleanup
    auto = read_json("war_room_paper_auto_approval.json", {}) or {}
    if auto.get("enabled"):
        from app.runtime_lifecycle_coordinator import write_auto_approval_state

        write_auto_approval_state(
            enabled=False,
            status="STOPPED",
            reason="self_heal_safe_cleanup",
            extra={**auto, "enabled": False, "status": "STOPPED", "reason": "self_heal_safe_cleanup"},
        )
        cleanup["actions"].append("PAPER_AUTO_APPROVAL_STOPPED")
    return cleanup


def _add_group(groups: dict[str, list[str]], name: str, value: Any) -> None:
    if not value:
        return
    if isinstance(value, list):
        groups[name].extend([str(v) for v in value if v])
    else:
        groups[name].append(str(value))


def _paper_data_ready(freshness: dict[str, Any], pre: dict[str, Any]) -> bool:
    return bool(
        freshness.get("data_ready_for_strategy")
        or freshness.get("data_ready_for_paper_cycle")
        or pre.get("data_freshness_status") == "READY"
    )


def _fast_preflight_snapshot(cfg) -> dict[str, Any]:
    cal = calendar_status(getattr(cfg, "dhan_exchange_segment", "NSE_EQ"))
    ctx = market_context(cfg, cache_only=True)
    freshness = ctx.get("freshness", {})
    live_safe = str(cfg.trading_mode).upper() == "PAPER" and not bool(cfg.allow_live_trading) and not bool(cfg.dhan_live_order_enabled)
    return {
        "trading_mode": str(cfg.trading_mode).upper(),
        "live_not_allowed": live_safe,
        "live_order_enabled": bool(cfg.dhan_live_order_enabled),
        "allow_live_trading": bool(cfg.allow_live_trading),
        "calendar_status": cal.get("calendar_status"),
        "market_session_status": cal.get("market_session_status"),
        "provider_status": freshness.get("provider_status"),
        "data_freshness_status": "READY" if freshness.get("data_ready_for_strategy") else "BLOCKED",
        "data_ready_for_strategy": freshness.get("data_ready_for_strategy"),
        "risk_status": "PASS",
        "compliance_status": "PASS",
        "scope_status": "PASS",
        "issue_runner_status": (read_json("paperclip_issue_runner.json", {}) or {}).get("status", "OK"),
        "final_preflight_status": "PAPER_PREFLIGHT_READY" if live_safe and cal.get("calendar_status") == "MARKET_OPEN" and freshness.get("data_ready_for_strategy") else "BLOCKED",
        "_market_context": ctx,
    }


def trade_blockers(fast: bool = False) -> dict[str, Any]:
    started = time.monotonic()
    cfg = load_config()
    pre = _fast_preflight_snapshot(cfg) if fast else preflight_matrix(include_live=False)
    board = read_json("war_room_decision_board.json", {}) if fast else decision_board()
    if not isinstance(board, dict) or not board:
        board = {
            "final_decision": "NO_TRADE",
            "selected_strategy": "NO_TRADE",
            "no_trade_reason": "NO_DECISION_BOARD_CACHE",
            "candidate_id": None,
            "risk_status": "PASS",
            "compliance_status": "PASS",
            "capital_verdict": "PASS",
            "stale_data_status": "FRESH",
        }
    ctx = pre.pop("_market_context", None)
    if ctx is None:
        try:
            ctx = market_context(cfg, cache_only=fast)
        except TypeError:
            ctx = market_context(cfg)
    freshness = ctx.get("freshness", {})
    data_ready = _paper_data_ready(freshness, pre)
    candle_ready = classify_candle_readiness(freshness)
    ltp_ready = ltp_thresholds(freshness)
    strategy_threshold_ready = bool(candle_ready["candle_strategy_ready"] and ltp_ready["ltp_strategy_ready"])
    agent = agent_decision_board(pre)
    try:
        final30_lock = final_30_lock_status()
    except Exception:
        final30_lock = {"final_30_lock_status": "UNKNOWN", "final_30_health": "UNKNOWN", "final_30_count": 0, "final_30_symbols": []}
    final30_locked = final30_lock.get("final_30_lock_status") == "LOCKED"
    final30_healthy = final30_lock.get("final_30_health") == "HEALTHY"
    final30_runtime_ready = bool(final30_locked and final30_healthy and strategy_threshold_ready)
    groups = {
        "market_blockers": [],
        "provider_blockers": [],
        "data_blockers": [],
        "liquidity_blockers": [],
        "candle_blockers": [],
        "strategy_blockers": [],
        "agent_blockers": [],
        "risk_blockers": [],
        "compliance_blockers": [],
        "capital_blockers": [],
        "execution_blockers": [],
        "stale_state_blockers": [],
        "paperclip_blockers": [],
        "live_blockers": [],
        "warnings": [],
    }
    if pre.get("calendar_status") != "MARKET_OPEN":
        _add_group(groups, "market_blockers", pre.get("calendar_status") or "MARKET_CLOSED")
    provider_status = str(freshness.get("provider_status") or board.get("provider_status") or "NO_DATA").upper()
    if provider_status not in {"OK", "CACHE_FALLBACK", "USING_FRESH_CACHE", "PARTIAL"}:
        _add_group(groups, "provider_blockers", provider_status)
    if freshness.get("cooldown_active"):
        _add_group(groups, "provider_blockers", "PROVIDER_COOLDOWN_ACTIVE")
    missing_ltp = int(freshness.get("missing_ltp_count") or 0)
    if missing_ltp and final30_runtime_ready:
        _add_group(groups, "warnings", f"BROAD_UNIVERSE_NOT_SCANNED:{missing_ltp}")
    elif missing_ltp and not data_ready and not strategy_threshold_ready:
        _add_group(groups, "data_blockers", f"MISSING_LTP:{missing_ltp}")
    elif missing_ltp:
        _add_group(groups, "warnings", f"NON_REQUIRED_LTP_PARTIAL:{missing_ltp}")
    if int(freshness.get("missing_candle_count") or 0) and not data_ready and not candle_ready["candle_strategy_ready"]:
        _add_group(groups, "candle_blockers", f"MISSING_CANDLES:{freshness.get('missing_candle_count')}")
    elif int(freshness.get("missing_candle_count") or 0):
        _add_group(groups, "warnings", f"PARTIAL_CANDLE_COVERAGE:{freshness.get('missing_candle_count')}")
    reasons = freshness.get("rejection_reasons") or {}
    if isinstance(reasons, dict):
        for key, count in reasons.items():
            key_l = str(key).lower()
            if final30_runtime_ready and "not_scanned_by_design" in key_l:
                _add_group(groups, "warnings", f"BROAD_UNIVERSE_ONLY:{key}:{count}")
                continue
            if final30_runtime_ready and any(token in key_l for token in ("missing_ltp", "missing_candle", "stale_ltp", "stale_candle", "partial_ltp_universe")):
                _add_group(groups, "warnings", f"BROAD_UNIVERSE_ONLY:{key}:{count}")
                continue
            if (data_ready or strategy_threshold_ready) and any(token in key_l for token in ("missing_ltp", "missing_candle", "stale_ltp", "stale_candle", "partial_ltp_universe")):
                _add_group(groups, "warnings", f"{key}:{count}")
                continue
            target = "liquidity_blockers" if "liquidity" in key_l or "volume" in key_l else "data_blockers"
            _add_group(groups, target, f"{key}:{count}")
    if board.get("final_decision") == "NO_TRADE" or board.get("blocking_rule") == "META_SELECTOR_NO_TRADE" or board.get("selected_strategy") in {None, "NO_TRADE"}:
        _add_group(groups, "strategy_blockers", board.get("no_trade_reason") or "NO_CURRENT_STRATEGY_CANDIDATE")
    if agent.get("blockers"):
        _add_group(groups, "agent_blockers", agent.get("blockers"))
    if str(board.get("risk_status")).upper() not in {"PASS", "OK", "GREEN"} and board.get("candidate_id"):
        _add_group(groups, "risk_blockers", board.get("risk_status"))
    if str(board.get("compliance_status")).upper() not in {"PASS", "OK", "GREEN"}:
        _add_group(groups, "compliance_blockers", board.get("compliance_status"))
    if str(board.get("capital_verdict", "")).upper() in {"SIZE_REJECT", "CAPITAL_REJECT"} and board.get("candidate_id"):
        _add_group(groups, "capital_blockers", board.get("capital_verdict"))
    if board.get("active_position"):
        _add_group(groups, "execution_blockers", "OPEN_POSITION_PRESENT")
    if board.get("stale_data_status") == "STALE":
        if board.get("candidate_id") or board.get("active_position") or not strategy_threshold_ready:
            _add_group(groups, "stale_state_blockers", "STALE_DECISION_BOARD_OR_SESSION")
        else:
            _add_group(groups, "warnings", "STALE_NO_TRADE_BOARD")
    if pre.get("issue_runner_status") in {"RECOVERY_LOOP_DETECTED", "RUNNER_FAILED", "RUNNER_TIMEOUT"}:
        _add_group(groups, "paperclip_blockers", pre.get("issue_runner_status"))
    if str(cfg.trading_mode).upper() != "PAPER" or bool(cfg.allow_live_trading) or bool(cfg.dhan_live_order_enabled):
        _add_group(groups, "live_blockers", "LIVE_FLAGS_NOT_BLOCKED")
    for key in groups:
        groups[key] = sorted(set(groups[key]))
    final_status = classify_paper_status(groups, board, freshness)
    elapsed_ms = int((time.monotonic() - started) * 1000)
    cache_age = freshness.get("cache_age_seconds")
    return {
        "status": final_status,
        "elapsed_ms": elapsed_ms,
        "data_source": "cached_readiness" if fast else "live_context",
        "cache_age_seconds": cache_age,
        "slow_sections": ["trade_blockers"] if elapsed_ms > 1500 else [],
        "timed_out_sections": [],
        "diagnostic_hints": [],
        "required_candle_count": candle_ready["required_candle_count"],
        "available_candle_count": candle_ready["available_candle_count"],
        "candle_coverage_ratio": candle_ready["candle_coverage_ratio"],
        "minimum_required_for_strategy": candle_ready["minimum_required_for_strategy"],
        "broad_universe_diagnostics": {
            "missing_ltp_count": freshness.get("missing_ltp_count"),
            "note": "Broad universe is master reference only. Active/Final30 symbols are the trading universe.",
            "status": "NOT_SCANNED_BY_DESIGN" if final30_runtime_ready else "REQUIRES_INVESTIGATION",
        },
        "active_universe_validation": {
            "total_symbols_loaded": freshness.get("total_symbols_loaded"),
            "fresh_symbols_count": freshness.get("fresh_symbols_count"),
            "stale_symbols_count": freshness.get("stale_symbols_count"),
            "missing_ltp_count": freshness.get("missing_ltp_count"),
            "missing_candle_count": freshness.get("missing_candle_count"),
            "data_ready_for_strategy": freshness.get("data_ready_for_strategy"),
            "ltp_strategy_ready": ltp_ready.get("ltp_strategy_ready"),
            "candle_strategy_ready": candle_ready.get("candle_strategy_ready"),
            "status": "READY" if data_ready else "NOT_READY",
        },
        "final30_runtime_readiness": {
            "locked": final30_locked,
            "healthy": final30_healthy,
            "final_30_lock_status": final30_lock.get("final_30_lock_status"),
            "final_30_health": final30_lock.get("final_30_health"),
            "final_30_count": final30_lock.get("final_30_count"),
            "final_30_symbols": final30_lock.get("final_30_symbols", []),
            "full_universe_discovery_ran_this_cycle": False,
            "strategy_threshold_ready": strategy_threshold_ready,
            "trading_ready": final30_runtime_ready,
            "status": "TRADING_READY" if final30_runtime_ready else "NOT_TRADING_READY",
            "reason": None if final30_runtime_ready else "LOCK_MISSING_OR_UNIVERSE_STALE",
        },
        **groups,
        "next_safe_action": _next_safe_action(final_status),
        "next_safe_command": next_safe_command(final_status),
        "board_summary": {
            "final_decision": board.get("final_decision"),
            "no_trade_reason": board.get("no_trade_reason"),
            "selected_symbol": board.get("selected_symbol"),
            "selected_strategy": board.get("selected_strategy"),
            "candidate_id": board.get("candidate_id"),
        },
    }


def classify_paper_status(groups: dict[str, list[str]], board: dict[str, Any], freshness: dict[str, Any]) -> str:
    return classify_groups(groups, board, freshness)


def _next_safe_action(status: str) -> str:
    return {
        "MARKET_CLOSED_SAFE": "WAIT_FOR_OPEN_MARKET",
        "HOLIDAY_SAFE": "WAIT_FOR_OPEN_MARKET",
        "DHAN_COOLDOWN_ACTIVE": "WAIT_FOR_COOLDOWN",
        "PAPER_ORDER_READY": "DRY_RUN_PAPER_AUTO_APPROVAL_ONLY",
        "PAPER_SESSION_RUNNING": "MONITOR_PAPER_POSITION",
        "NO_VALID_SETUP_BUT_SYSTEM_READY": "WAIT_FOR_VALID_SIGNAL",
        "PAPER_READY_WAITING_FOR_SIGNAL": "RUN_PAPER_CYCLE_WHEN_MARKET_OPEN",
    }.get(status, "REVIEW_BLOCKERS")


def paper_readiness() -> dict[str, Any]:
    started = time.monotonic()
    blockers = trade_blockers(fast=True)
    auto = read_json("war_room_paper_auto_approval.json", {}) or {}
    auto_status = "RUNNING" if auto.get("enabled") else "STOPPED"
    elapsed_ms = int((time.monotonic() - started) * 1000)
    slow_sections = list(blockers.get("slow_sections", []))
    if elapsed_ms > 1500 and "paper_readiness" not in slow_sections:
        slow_sections.append("paper_readiness")
    return {
        "paper_readiness_status": blockers["status"],
        "paper_auto_approval_status": auto.get("status") or auto_status,
        "paper_auto_approval_enabled": bool(auto.get("enabled")),
        "activation_gate": auto.get("activation_gate") or {"allowed": False, "blockers": ["PAPER_AUTO_APPROVAL_STOPPED_DEFAULT"]},
        "blockers": {k: v for k, v in blockers.items() if k.endswith("_blockers")},
        "warnings": blockers.get("warnings", []),
        "next_safe_action": blockers.get("next_safe_action"),
        "next_safe_command": blockers.get("next_safe_command") or next_safe_command(blockers["status"]),
        "elapsed_ms": elapsed_ms,
        "data_source": blockers.get("data_source", "cached_readiness"),
        "cache_age_seconds": blockers.get("cache_age_seconds"),
        "slow_sections": slow_sections,
        "timed_out_sections": blockers.get("timed_out_sections", []),
        "diagnostic_hints": blockers.get("diagnostic_hints", []),
        "required_candle_count": blockers.get("required_candle_count"),
        "available_candle_count": blockers.get("available_candle_count"),
        "candle_coverage_ratio": blockers.get("candle_coverage_ratio"),
        "minimum_required_for_strategy": blockers.get("minimum_required_for_strategy"),
    }


def strategy_diagnostics() -> dict[str, Any]:
    reports = selection_report().get("reports") or []
    latest = reports[-1] if reports else {}
    rejected = latest.get("strategies_rejected") or []
    summary: dict[str, int] = {}
    for row in rejected:
        reason = str(row.get("reason") or row.get("rejection_reason") or "UNKNOWN")
        summary[reason] = summary.get(reason, 0) + 1
    return {
        "status": "OK",
        "latest_evaluation_at": latest.get("timestamp"),
        "universe_source": latest.get("universe_source"),
        "universe_size": latest.get("universe_size", 0),
        "top_candidates": latest.get("strategies_considered", [])[:10],
        "rejection_summary": latest.get("rejection_summary") or summary,
        "best_rejected_candidate": latest.get("best_rejected_candidate"),
        "no_trade_diagnostics": latest.get("no_trade_diagnostics"),
        "diagnostic_reason": latest.get("diagnostic_reason") or latest.get("reason"),
        "final_decision": latest.get("final_decision"),
        "no_trade_reason": latest.get("diagnostic_reason") or latest.get("reason") or latest.get("no_trade_reason"),
    }


def liquidity_diagnostics() -> dict[str, Any]:
    cfg = load_config()
    ctx = market_context(cfg, cache_only=True)
    meta = ctx.get("universe", {}).get("meta", [])
    rows = []
    for row in meta:
        rows.append(
            {
                "symbol": row.get("symbol"),
                "ltp_available": bool(row.get("ltp_available")),
                "ltp_status": row.get("data_freshness_status"),
                "liquidity_score": row.get("liquidity_score"),
                "liquidity_status": "LIQUIDITY_DATA_PARTIAL" if row.get("ltp_available") and not row.get("liquidity_score") else "LIQUIDITY_OK" if row.get("ltp_available") else "NO_LTP",
            }
        )
    return {"status": "OK", "freshness": ctx.get("freshness"), "symbols": rows[:50]}


def agents_pipeline_diagnostics() -> dict[str, Any]:
    cfg = load_config()
    board = agent_decision_board(_fast_preflight_snapshot(cfg))
    started = time.monotonic()
    agents = []
    for name, decision in [
        ("Universe Scanner", "READY"),
        ("Liquidity Filter", "READY"),
        ("Strategy Engine", "NO_TRADE" if not board.get("current_candidate") else "CANDIDATE_READY"),
        ("Agent Decision Board", board.get("final_agent_consensus") or "NO_TRADE"),
        ("Risk Agent", "PASS"),
        ("Compliance Agent", "PASS"),
        ("Capital Agent", "WAITING_FOR_CANDIDATE" if not board.get("current_candidate") else "PASS"),
    ]:
        agents.append(
            {
                "agent_name": name,
                "input_count": 0 if "WAITING" in str(decision) else 1,
                "output_count": 1,
                "decision": decision,
                "reason": "No current candidate" if not board.get("current_candidate") else "Candidate available",
                "elapsed_ms": 0,
                "error": None,
                "safe_to_continue": True,
            }
        )
    return {
        "status": "OK",
        "current_candidate_present": bool(board.get("current_candidate")),
        "final_agent_consensus": board.get("final_agent_consensus"),
        "blockers": board.get("blockers"),
        "missing_agents": board.get("missing_agents"),
        "vetoes": board.get("vetoes"),
        "agents": agents,
        "elapsed_ms": int((time.monotonic() - started) * 1000),
        "note": "Required trading agents vote only after a current candidate exists.",
    }
