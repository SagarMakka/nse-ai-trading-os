#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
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
from app import storage
from app.dhan_market_data import data_status, dhan_auth_diagnostic, get_dhan_ltp_snapshot, provider_readiness_state, warmup_market_data
from app.exchange_calendar import calendar_status
from app.position_monitor import fast_monitor_health
from app.paper_session_control import CANONICAL_PAPER_SESSION, canonical_paper_session_active, canonical_paper_session_evidence, duplicate_session_blocker
from app.runtime_guard import legacy_tmux_session_names, runtime_contradictions, runtime_conflicts
from app.paper_risk_summary import stale_open_intraday_positions
from app.preflight import preflight_matrix
from app.risk_engine import paper_stop_loss_breach
from app.storage import read_json
from app.universe_discovery import final_30_lock_status
from app.auto_healer import auto_healer_section
from app.adaptive_universe import adaptive_status, build_active_universe, create_progressive_lock
from app.final30_hydration import final30_trade_data_preflight, targeted_final30_ltp_refresh
from app.final30_truth import (
    LOCKED as CANONICAL_FINAL30_LOCKED,
    legacy_lock_from_truth,
    reconcile_final30_truth,
    trade_data_view_from_truth,
)
from app.provider_readiness import provider_trading_ready, provider_usable_for_validation
from app.paper_auto_approval_state import STALE_AUTO_APPROVAL_NEUTRALIZER_COMMAND, canonical_paper_auto_approval
from app.paper_runtime_lifecycle import canonical_paper_runtime_lifecycle
from app.state_guard import paper_entry_allowed
from app.runtime_contradictions import partition_runtime_contradictions, runtime_contradiction_is_blocking
from app.startup_control_plane import canonical_next_action
from app.runtime_truth_command_unification import inject_canonical_truth

IST = ZoneInfo("Asia/Kolkata")


def _load_config_latest(reload_env: bool = True) -> Any:
    try:
        return load_config(reload_env=reload_env)
    except TypeError:
        return load_config()


def _live_flags(cfg: Any) -> dict[str, Any]:
    live_not_allowed = str(getattr(cfg, "trading_mode", "")).upper() == "PAPER" and not bool(getattr(cfg, "allow_live_trading", False)) and not bool(getattr(cfg, "dhan_live_order_enabled", False))
    return {
        "trading_mode": str(getattr(cfg, "trading_mode", "")).upper(),
        "LIVE_NOT_ALLOWED": live_not_allowed,
        "live_order_enabled": bool(getattr(cfg, "dhan_live_order_enabled", False)),
        "allow_live_trading": bool(getattr(cfg, "allow_live_trading", False)),
        "paper_auto_approval": canonical_paper_auto_approval(cfg).get("paper_auto_approval"),
        "real_broker_order_path_called": False,
        "credentials_printed": False,
    }


def _open_positions_count() -> int:
    positions = read_json("positions.json", []) or []
    return len([p for p in positions if isinstance(p, dict) and str(p.get("status", "")).upper() == "OPEN" and str(p.get("mode", "PAPER")).upper() == "PAPER"])


def _provider_count(provider: dict[str, Any], data: dict[str, Any], key: str, *fallbacks: str) -> int:
    if key in provider:
        return int(provider.get(key) or 0)
    for fallback in fallbacks:
        if fallback in data:
            return int(data.get(fallback) or 0)
    return 0


def _final30_symbols(final30: dict[str, Any]) -> list[str]:
    symbols = final30.get("final_30_symbols") or final30.get("symbols") or []
    if not symbols:
        for filename in ("final_30_today.json", "final_30_candidates.json"):
            payload = read_json(filename, {}) or {}
            if isinstance(payload, dict):
                symbols = payload.get("final_30_symbols") or payload.get("symbols") or []
                if symbols:
                    break
    return [str(s).upper() for s in symbols if str(s or "").strip()][:30]


def _final30_provider_refresh_needed(provider: dict[str, Any], data: dict[str, Any], final30: dict[str, Any]) -> bool:
    if final30.get("final_30_lock_status") != "LOCKED":
        return False
    provider_state = str(provider.get("provider_readiness_state") or "").upper()
    provider_status = str(provider.get("provider_status") or data.get("provider_status") or "").upper()
    fresh_ltp = _provider_count(provider, data, "fresh_ltp_count", "ltp_count", "fresh_symbols_count")
    fresh_candle = _provider_count(provider, data, "fresh_candle_count", "available_candle_count", "candle_count")
    missing_candle = _provider_count(provider, data, "candle_missing_count", "missing_candle_count", "missing_candle")
    cache_stale = bool(provider.get("cache_stale"))
    no_snapshot = not bool(read_json("dhan_market_snapshot.json", {}) or {})
    no_ltp_cache = not bool((read_json("dhan_ltp_cache.json", {}) or {}).get("prices"))
    candles_missing = fresh_ltp > 0 and fresh_candle == 0 and missing_candle > 0
    return bool(
        no_snapshot
        or no_ltp_cache
        or cache_stale
        or provider_status in {"", "NO_DATA", "EMPTY_CACHE", "ENTITLEMENT_EMPTY"}
        or provider_state in {"PROVIDER_NOT_READY", "PROVIDER_WARMING_UP", "PROVIDER_PARTIAL_READY"}
        or fresh_ltp == 0
        or candles_missing
    )


def _hydrate_final30_provider_if_needed(cfg: Any, provider: dict[str, Any], data: dict[str, Any], final30: dict[str, Any], market_open: bool) -> dict[str, Any] | None:
    if not market_open or str(provider.get("provider_readiness_state") or "").upper() == "PROVIDER_AUTH_FAILED":
        return None
    if not _final30_provider_refresh_needed(provider, data, final30):
        return None
    symbols = _final30_symbols(final30)
    if not symbols:
        return None
    result = warmup_market_data(symbols, cfg, max_symbols=len(symbols), dry_run=False, force=True, mode="active_universe")
    attempts = [result]
    if _morning_candle_warmup_active():
        max_attempts = max(1, int(getattr(cfg, "morning_candle_warmup_attempts", 3) or 3))
        backoff_seconds = max(0, int(getattr(cfg, "morning_candle_warmup_backoff_seconds", 10) or 10))
        while len(attempts) < max_attempts and _warmup_result_needs_candles(result):
            if backoff_seconds:
                time.sleep(backoff_seconds)
            result = warmup_market_data(symbols, cfg, max_symbols=len(symbols), dry_run=False, force=True, mode="active_universe")
            attempts.append(result)
    if len(attempts) > 1:
        result = {
            **(result or {}),
            "morning_candle_warmup": {
                "window": "09:15-09:30 IST",
                "attempt_count": len(attempts),
                "bounded": True,
                "permit_consumed": False,
                "statuses": [attempt.get("status") for attempt in attempts if isinstance(attempt, dict)],
                "candle_counts": [attempt.get("candle_count") for attempt in attempts if isinstance(attempt, dict)],
            },
        }
    return result


def _morning_candle_warmup_active(now: datetime | None = None) -> bool:
    local = (now or datetime.now(IST)).astimezone(IST)
    start = local.replace(hour=9, minute=15, second=0, microsecond=0)
    end = local.replace(hour=9, minute=30, second=0, microsecond=0)
    return start <= local <= end


def _warmup_result_needs_candles(result: dict[str, Any] | None) -> bool:
    if not isinstance(result, dict):
        return True
    try:
        candle_count = int(result.get("candle_count") or result.get("available_candle_count") or 0)
        required = int(result.get("required_candle_count") or result.get("minimum_required_for_strategy") or 1)
    except Exception:
        return True
    reason = str(result.get("provider_block_reason") or result.get("reason") or result.get("status") or "").upper()
    return candle_count < max(1, required) or reason in {"CORE_LTP_ONLY", "DHAN_CANDLE_PROVIDER_ERROR", "DHAN_CANDLES_MISSING", "CANDLES_MISSING"}


def _final30_ltp_refresh_needed(final30: dict[str, Any], trade_data: dict[str, Any]) -> bool:
    if final30.get("final_30_lock_status") != "LOCKED" or not isinstance(trade_data, dict):
        return False
    next_action = str(trade_data.get("next_data_action") or trade_data.get("next_safe_action") or "").upper()
    if next_action != "RUN_FINAL30_LTP_REFRESH":
        return False
    router = trade_data.get("market_data_router") if isinstance(trade_data.get("market_data_router"), dict) else {}
    missing_candles = int(trade_data.get("missing_candle_count") or router.get("missing_candle_count") or 0)
    stale_candles = int(trade_data.get("stale_candle_count") or router.get("stale_candle_count") or 0)
    fresh_candles = int(router.get("fresh_candle_count") or 0)
    failure_summary = trade_data.get("failure_summary") if isinstance(trade_data.get("failure_summary"), dict) else {}
    stale_ltp = int(trade_data.get("stale_ltp_count") or router.get("stale_ltp_count") or failure_summary.get("STALE_LTP") or 0)
    dhan_ltp_gap = int(failure_summary.get("DHAN_LTP_STALE_OR_MISSING") or 0)
    return bool(
        missing_candles == 0
        and stale_candles == 0
        and (fresh_candles > 0 or int(trade_data.get("final30_count") or final30.get("final_30_count") or 0) > 0)
        and (stale_ltp > 0 or dhan_ltp_gap > 0)
    )


_STALE_PROVIDER_BLOCKERS = {
    "PROVIDER_NOT_READY",
    "PROVIDER_WARMING_UP",
    "CACHE_FALLBACK",
    "NO_USABLE_DATA",
    "CONTRADICTION_FINAL30_LOCKED_WITHOUT_PROVIDER",
    "CONTRADICTION_PROVIDER_READY_WITH_ZERO_FRESH_DATA",
}

_NORMAL_STRATEGY_NO_TRADE_REASONS = {
    "CHANGE_PCT_BELOW_THRESHOLD",
    "LOW_CANDLE_VOLUME",
    "STALE_SIGNAL_TIMESTAMP",
    "NO_ELIGIBLE_SYMBOLS",
    "NO_VALID_SETUP",
}


def _final30_provider_ready(report: dict[str, Any]) -> bool:
    final30 = report.get("final30") if isinstance(report.get("final30"), dict) else {}
    required = max(1, min(30, int(final30.get("final_30_count") or 30)))
    provider_status = str(report.get("provider_status") or "").upper()
    provider_state = str(report.get("provider_readiness_state") or "").upper()
    return bool(
        provider_status == "OK"
        and provider_state in {"CORE_DATA_READY", "PROVIDER_READY", "PROVIDER_FRESH_ENOUGH"}
        and int(report.get("provider_fresh_ltp_count") or 0) >= required
        and int(report.get("provider_missing_ltp_count") or 0) == 0
        and int(report.get("provider_stale_ltp_count") or 0) == 0
        and int(report.get("provider_fresh_candle_count") or 0) >= required
        and int(report.get("provider_candle_missing_count") or 0) == 0
        and int(report.get("provider_stale_candle_count") or 0) == 0
        and report.get("provider_validation_usable") is True
        and report.get("provider_trading_ready") is True
    )


def _current_day_readiness_blockers(report: dict[str, Any]) -> list[str]:
    final30 = report.get("final30") if isinstance(report.get("final30"), dict) else {}
    live = report.get("live_flags") if isinstance(report.get("live_flags"), dict) else {}
    gate = report.get("paper_entry_allowed") if isinstance(report.get("paper_entry_allowed"), dict) else {}
    tmux = report.get("tmux") if isinstance(report.get("tmux"), dict) else {}
    today = datetime.now(IST).date().isoformat()
    historical_candidates = {"AGENT_HEALTH_BLOCKED", "STALE_SESSION_DETECTED"}
    paper_blockers = {
        str(item).split(":", 1)[0]
        for item in (gate.get("blockers") or [])
        if str(item).split(":", 1)[0] not in historical_candidates
    }
    paper_contradictions = {
        str(item).split(":", 1)[0]
        for item in (gate.get("runtime_contradictions") or [])
        if runtime_contradiction_is_blocking(str(item))
        if str(item).split(":", 1)[0] not in historical_candidates
    }
    tmux_contradictions, _tmux_warnings = partition_runtime_contradictions(
        tmux.get("runtime_contradictions") or []
    )
    checks = {
        "MARKET_NOT_OPEN": report.get("market_open") is True,
        "MARKET_DATE_NOT_CURRENT": str(report.get("market_date") or "") == today,
        "PROVIDER_FINAL30_NOT_FRESH": _final30_provider_ready(report),
        "FINAL30_DATE_NOT_CURRENT": str(final30.get("date") or "") == today,
        "FINAL30_NOT_LOCKED": final30.get("final_30_lock_status") == "LOCKED",
        "FINAL30_COUNT_NOT_30": int(final30.get("final_30_count") or 0) == 30,
        "FINAL30_HEALTH_NOT_OK": str(final30.get("final_30_health") or "").upper() in {"OK", "HEALTHY"},
        "RUNTIME_SCAN_COUNT_NOT_30": int(final30.get("runtime_scan_symbols_count") or 0) == 30,
        # These two reasons originate in previous-day preflight/war-room state.
        # Prove every current-day fact first, then discard only those candidates.
        "PAPER_ENTRY_GATE_UNSAFE": gate.get("paper_entry_allowed") is True and not paper_blockers and not paper_contradictions,
        "OPEN_POSITIONS_PRESENT": int(report.get("open_positions_count") or 0) == 0,
        "LIVE_SAFETY_FLAGS_UNSAFE": live.get("LIVE_NOT_ALLOWED") is True and live.get("live_order_enabled") is False and live.get("allow_live_trading") is False and live.get("real_broker_order_path_called") is False and live.get("credentials_printed") is False,
        "DUPLICATE_OR_LEGACY_SESSION": not tmux.get("duplicate_session_blocked") and not tmux.get("legacy_tmux_sessions"),
        "RUNTIME_CONTRADICTIONS_PRESENT": not tmux_contradictions,
    }
    return [name for name, passed in checks.items() if not passed]


def _current_day_validated_readiness(report: dict[str, Any]) -> bool:
    """Return true only for a complete, current-day, fail-closed startup proof."""
    return not _current_day_readiness_blockers(report)


def _startup_ready_except_strategy(report: dict[str, Any]) -> bool:
    final30 = report.get("final30") if isinstance(report.get("final30"), dict) else {}
    live = report.get("live_flags") if isinstance(report.get("live_flags"), dict) else {}
    tmux = report.get("tmux") if isinstance(report.get("tmux"), dict) else {}
    paper_gate = report.get("paper_entry_allowed") if isinstance(report.get("paper_entry_allowed"), dict) else {}
    return bool(
        final30.get("final_30_lock_status") == "LOCKED"
        and report.get("provider_trading_ready") is True
        and live.get("LIVE_NOT_ALLOWED") is True
        and live.get("live_order_enabled") is False
        and live.get("allow_live_trading") is False
        and paper_gate.get("safe") is True
        and not tmux.get("legacy_tmux_sessions")
        and not tmux.get("duplicate_session_blocked")
        and int(report.get("open_positions_count") or 0) >= 0
    )


def _stale_agent_health_only(report: dict[str, Any]) -> bool:
    war = report.get("war_room_health") if isinstance(report.get("war_room_health"), dict) else {}
    return bool(
        _current_day_validated_readiness(report)
        and str(war.get("reason") or "").startswith("AGENT_HEALTH_")
        and not war.get("agent_error_details")
        and war.get("war_room_phase") in {"PRE_MARKET_CHECK", "PREOPEN_WAIT", "MARKET_OPEN", "SESSION_CLOSED", None}
        and war.get("war_room_supervisor_status") in {"PRE_MARKET_CHECK", "PREOPEN_WAIT", "SESSION_CLOSED", "OK", None}
    )


def _ready_gate_without_session(report: dict[str, Any]) -> bool:
    final30 = report.get("final30") if isinstance(report.get("final30"), dict) else {}
    live = report.get("live_flags") if isinstance(report.get("live_flags"), dict) else {}
    paper_gate = report.get("paper_entry_allowed") if isinstance(report.get("paper_entry_allowed"), dict) else {}
    return bool(
        report.get("market_open")
        and report.get("provider_trading_ready") is True
        and final30.get("final_30_lock_status") == "LOCKED"
        and live.get("LIVE_NOT_ALLOWED") is True
        and live.get("live_order_enabled") is False
        and live.get("allow_live_trading") is False
        and paper_gate.get("safe") is True
        and int(report.get("open_positions_count") or 0) == 0
    )


def _paper_session_watch_command(report: dict[str, Any]) -> str:
    tmux = report.get("tmux") if isinstance(report.get("tmux"), dict) else {}
    if tmux.get("duplicate_session_blocked"):
        return "nse-paper-watch --once"
    if tmux.get("tmux_session_state") == "RUNNING":
        return "nse-paper-watch --once"
    return "nse-paper-start"


def _normalize_ready_status_display(report: dict[str, Any]) -> None:
    if not _ready_gate_without_session(report):
        return

    if _stale_agent_health_only(report):
        war = report.get("war_room_health") if isinstance(report.get("war_room_health"), dict) else {}
        war["display_status"] = "HISTORICAL_NON_BLOCKING"
        war["historical_agent_status"] = war.get("agent_status")
        war["historical_ready_agents"] = war.get("ready_agents")
        war["historical_blocked_agents"] = war.get("blocked_agents")
        war["historical_war_room_phase"] = war.get("war_room_phase")
        war["historical_war_room_supervisor_status"] = war.get("war_room_supervisor_status")
        war["agent_status"] = "GREEN_READY_GATE_OVERRIDES_STALE_PREMARKET"
        war["ready_agents"] = None
        war["blocked_agents"] = 0
        war["war_room_phase"] = "HISTORICAL_PREMARKET_STATE_NON_BLOCKING"
        war["war_room_supervisor_status"] = "HISTORICAL_PREOPEN_WAIT_NON_BLOCKING"
        war["non_blocking_warning"] = "STALE_WAR_ROOM_PREMARKET_STATE_IGNORED_AFTER_GREEN_GATE"


def _strip_stale_final_blockers(report: dict[str, Any]) -> None:
    provider_ready = _final30_provider_ready(report)
    zero_open_positions = int(report.get("open_positions_count") or 0) == 0
    remove = set()
    if provider_ready:
        remove.update(_STALE_PROVIDER_BLOCKERS)
        remove.update({"PROVIDER_STALE_CACHE_ONLY", "PROVIDER_CACHE_ONLY"})
    tmux = report.get("tmux")
    if isinstance(tmux, dict):
        api_sessions = set(tmux.get("api_runtime_sessions") or [])
        if api_sessions:
            tmux["legacy_tmux_sessions"] = [s for s in (tmux.get("legacy_tmux_sessions") or []) if s not in api_sessions]
            if not tmux["legacy_tmux_sessions"]:
                remove.add("LEGACY_RUNTIME_CONFLICT_DETECTED")
    if zero_open_positions:
        remove.add("CANONICAL_PAPER_SESSION_INACTIVE")
    if _startup_ready_except_strategy(report):
        remove.update(_NORMAL_STRATEGY_NO_TRADE_REASONS)

    paper_gate = report.get("paper_entry_allowed")
    preflight = report.get("preflight_trading_blockers")

    def apply_removals() -> None:
        if isinstance(paper_gate, dict):
            paper_gate["blockers"] = [
                b for b in (paper_gate.get("blockers") or [])
                if str(b).split(":", 1)[0] not in remove and str(b) not in remove
            ]
            paper_gate["runtime_contradictions"] = [
                b for b in (paper_gate.get("runtime_contradictions") or [])
                if not runtime_contradiction_is_blocking(str(b))
                or (str(b).split(":", 1)[0] not in remove and str(b) not in remove)
            ]
        if isinstance(preflight, list):
            report["preflight_trading_blockers"] = [
                b for b in report.get("preflight_trading_blockers") or []
                if str(b).split(":", 1)[0] not in remove and str(b) not in remove
            ]

    # First reconcile stale provider/cache facts. The complete current-day proof
    # can only be evaluated after those contradictions are removed.
    apply_removals()
    if _current_day_validated_readiness(report):
        remove.update({"STALE_SESSION_DETECTED", "AGENT_HEALTH_BLOCKED", "PROVIDER_AUTH_FAILED"})
    if _stale_agent_health_only(report):
        remove.add("AGENT_HEALTH_BLOCKED")
    apply_removals()



def _final_validation_status(report: dict[str, Any], reasons: list[str]) -> str:
    if reasons:
        return "FAIL"
    if _startup_ready_except_strategy(report):
        original_preflight = report.get("preflight_original_trading_blockers") or []
        adaptive = report.get("adaptive_universe") if isinstance(report.get("adaptive_universe"), dict) else {}
        if "NO_ELIGIBLE_SYMBOLS" in original_preflight or adaptive.get("exact_blocker") in {"NO_ELIGIBLE_SYMBOLS", "NO_VALID_SETUP"}:
            return "NO_VALID_SETUP_BUT_SYSTEM_READY"
        if any(str(reason).split(":", 1)[0] in _NORMAL_STRATEGY_NO_TRADE_REASONS for reason in original_preflight):
            return "NO_VALID_SETUP_BUT_SYSTEM_READY"
    return "PASS"


def _sanitize_auto_healer_blockers(report: dict[str, Any]) -> None:
    healer = report.get("auto_healer")
    if not isinstance(healer, dict):
        return
    blockers = [str(b) for b in (healer.get("current_blockers") or []) if b]
    remove = set()
    if _final30_provider_ready(report):
        remove.update(_STALE_PROVIDER_BLOCKERS)
    if int(report.get("open_positions_count") or 0) == 0 and _startup_ready_except_strategy(report):
        remove.add("CANONICAL_PAPER_SESSION_INACTIVE")
        remove.add("NO_ELIGIBLE_SYMBOLS")
    tmux = report.get("tmux") if isinstance(report.get("tmux"), dict) else {}
    if tmux.get("api_runtime_sessions") and not tmux.get("legacy_tmux_sessions"):
        remove.add("LEGACY_RUNTIME_CONFLICT_DETECTED")
    if _stale_agent_health_only(report):
        remove.add("AGENT_HEALTH_BLOCKED")
    healer["current_blockers"] = [b for b in blockers if b not in remove]
    if not healer["current_blockers"] and report.get("validation_status") != "FAIL":
        healer["auto_healer_status"] = "PASS"
        healer["health_classification"] = "GREEN_READY"
        healer["next_safe_command"] = _paper_session_watch_command(report)


def _align_auto_healer_with_validation(report: dict[str, Any]) -> None:
    """Make the embedded healer status consume the final validation verdict."""
    healer = report.get("auto_healer")
    if not isinstance(healer, dict) or report.get("validation_status") != "FAIL":
        return
    reasons = [str(reason) for reason in report.get("new_entries_block_reasons") or [] if reason]
    blockers = [str(reason) for reason in healer.get("current_blockers") or [] if reason]
    lifecycle_closed = bool(
        {"SESSION_CLOSED", "OUTSIDE_SESSION"}
        & set(str(reason).split(":", 1)[0] for reason in reasons)
    )
    healer["current_blockers"] = list(dict.fromkeys(reasons if lifecycle_closed else blockers + reasons))
    healer["paper_entry_allowed_safe"] = False
    healer["paper_entry_allowed_blockers"] = reasons
    healer["auto_healer_status"] = "ACTIVE"
    if lifecycle_closed:
        healer["health_classification"] = "ORANGE_WAIT_RETRY"
    elif healer.get("health_classification") == "GREEN_READY":
        healer["health_classification"] = "ORANGE_WAIT_RETRY"
    repairable_bases = {
        "PROVIDER_NOT_READY",
        "PROVIDER_WARMING_UP",
        "PROVIDER_PARTIAL_READY",
        "NO_DATA_READY_CANDIDATES",
        "FINAL30_TRADE_DATA_INSUFFICIENT",
        "DHAN_LTP_OK_CANDLE_MISSING",
        "DHAN_CANDLE_PROVIDER_ERROR",
        "SYMBOL_ILLIQUID_NO_CANDLES",
    }
    reason_bases = {str(reason).split(":", 1)[0] for reason in reasons}
    final30 = report.get("final30") if isinstance(report.get("final30"), dict) else {}
    final30_repairable = bool(final30.get("exact_blocker") or final30.get("final30_trade_data_status") in {"FINAL30_NOT_TRADE_READY", "FINAL30_DATA_PARTIAL"})
    if not lifecycle_closed and (reason_bases & repairable_bases or final30_repairable):
        healer["health_classification"] = "YELLOW_SELF_HEALING"
        if final30_repairable:
            healer["last_heal_action"] = "HEAL_FINAL30_TRADE_DATA_PARTIAL"
            healer["final30_data_classification"] = final30.get("exact_blocker") or final30.get("final30_trade_data_status")
            healer["next_data_action"] = final30.get("next_data_action") or "RUN_FINAL30_HYDRATION_OR_REPLACEMENT"
    healer["resolution_class"] = "SESSION_CLOSED" if lifecycle_closed else "ENTRY_BLOCKED"
    healer["next_safe_command"] = "nse-market-open-validation --paper --hydrate-and-validate"


def _war_room_health(preflight: dict[str, Any]) -> dict[str, Any]:
    session = read_json("war_room_session.json", {}) or {}
    supervisor = read_json("war_room_supervisor.json", {}) or {}
    agent = preflight.get("agent_health_summary") if isinstance(preflight.get("agent_health_summary"), dict) else {}
    agent_details = preflight.get("agent_health") if isinstance(preflight.get("agent_health"), dict) else {}
    concrete_errors = [
        {
            "agent_name": row.get("agent_name"),
            "status": row.get("status"),
            "reason": row.get("last_error_type") or row.get("current_blocker"),
        }
        for row in (agent_details.get("agents") or [])
        if isinstance(row, dict) and str(row.get("status") or "").upper() in {"ERROR", "DEGRADED"}
    ]
    status = "PASS"
    reason = None
    if agent.get("status") not in {"READY", "OK", "PASS"}:
        status = "FAIL"
        reason = f"AGENT_HEALTH_{agent.get('status') or 'UNKNOWN'}"
    if supervisor and supervisor.get("status") in {"BLOCKED", "ERROR"}:
        status = "FAIL"
        reason = str(supervisor.get("status"))
    return {
        "status": status,
        "reason": reason,
        "agent_status": agent.get("status"),
        "ready_agents": agent.get("ready_count"),
        "blocked_agents": agent.get("blocked_count"),
        "agent_error_details": concrete_errors,
        "war_room_session_active": bool(session.get("active")),
        "war_room_phase": session.get("phase"),
        "war_room_supervisor_status": supervisor.get("status"),
    }


def _eod_squareoff_enabled(cfg: Any) -> bool:
    return bool(getattr(cfg, "eod_force_close_paper_positions", True))


def _blocked_reasons(report: dict[str, Any]) -> list[str]:
    reasons: list[str] = []
    live = report["live_flags"]
    final30 = report["final30"]
    monitor = report["fast_monitor"]
    market_open = report.get("market_open") is True
    if not market_open:
        session_status = str(report.get("paper_session_state") or "").upper()
        reasons.append("SESSION_CLOSED" if session_status in {
            "PAPER_SESSION_STOPPED_OPERATOR",
            "PAPER_SESSION_STOPPED_MARKET_CLOSED",
            "PAPER_SESSION_EOD_RECONCILED",
            "EOD_RECONCILED_OK",
        } else "OUTSIDE_SESSION")
    if not live.get("LIVE_NOT_ALLOWED") or live.get("live_order_enabled") or live.get("allow_live_trading"):
        reasons.append("PAPER_SAFETY_FLAGS_UNSAFE")
    if market_open and not provider_trading_ready(report.get("provider_readiness_state")):
        provider_state = str(report.get("provider_readiness_state") or "PROVIDER_NOT_READY").upper()
        partial_non_blocking = False

        if provider_state in {"PROVIDER_PARTIAL_READY", "PROVIDER_PARTIAL_FRESH"}:
            try:
                from app.provider_readiness import provider_partial_entry_authority

                authority = dict(final30) if isinstance(final30, dict) else {}
                authority.setdefault("lock_status", authority.get("final_30_lock_status"))
                authority.setdefault("trading_date", authority.get("date"))
                authority.setdefault("trade_data_status", authority.get("final30_trade_data_status"))

                safety = {
                    "trading_mode": report.get("trading_mode"),
                    "live_not_allowed": live.get("LIVE_NOT_ALLOWED"),
                    "live_order_enabled": live.get("live_order_enabled"),
                    "allow_live_trading": live.get("allow_live_trading"),
                }

                reconciliation = provider_partial_entry_authority(
                    report,
                    final30_authority=authority,
                    safety=safety,
                    runtime_blockers=[],
                )

                minimum = int(reconciliation.get("minimum_ready_count") or 0)
                provider_ltp_ready = int(report.get("provider_fresh_ltp_count") or 0)
                provider_candle_ready = int(report.get("provider_fresh_candle_count") or 0)

                partial_non_blocking = bool(
                    reconciliation.get("non_blocking")
                    and minimum > 0
                    and provider_ltp_ready >= minimum
                    and provider_candle_ready >= minimum
                )
            except Exception:
                partial_non_blocking = False

        if not partial_non_blocking:
            reasons.append(provider_state)
    if market_open and final30.get("final_30_lock_status") != "LOCKED":
        reasons.append("FINAL30_NOT_LOCKED_BLOCK_NEW_ENTRIES")
    elif market_open and int(final30.get("final_30_count") or 0) <= 0:
        reasons.append("FINAL30_EMPTY_BLOCK_NEW_ENTRIES")
    elif market_open and final30.get("exact_blocker"):
        reasons.append(str(final30.get("exact_blocker")))
    if monitor.get("monitor_blocking_new_entries") and (market_open or int(report.get("open_positions_count") or 0) > 0):
        reasons.append(str(monitor.get("monitor_block_reason") or "FAST_MONITOR_BLOCK_NEW_ENTRIES"))
    if not report.get("eod_squareoff_enabled"):
        reasons.append("EOD_SQUAREOFF_DISABLED_BLOCK_NEW_ENTRIES")
    if int(report.get("stale_open_positions_count") or 0) > 0:
        reasons.append("STALE_OPEN_POSITIONS_BLOCK_NEW_ENTRIES")
    if int(report.get("open_positions_count") or 0) > 0:
        reasons.append("OPEN_POSITIONS_PRESENT_BLOCK_NEW_SESSION")
    lifecycle = report.get("paper_runtime_lifecycle") if isinstance(report.get("paper_runtime_lifecycle"), dict) else {}
    for blocker in lifecycle.get("blockers") or []:
        text = str(blocker)
        if text and text not in reasons:
            reasons.append(text)
    if report.get("sl_breach_active"):
        reasons.append(str(report.get("sl_breach_reason") or "STOP_LOSS_BREACH_BLOCK_NEW_ENTRIES"))
    war = report["war_room_health"]
    if market_open and war.get("status") != "PASS" and not _stale_agent_health_only(report):
        if war.get("agent_error_details"):
            reasons.append("AGENT_HEALTH_BLOCKED:" + ",".join(str(e.get("agent_name") or "UNKNOWN_AGENT") for e in war.get("agent_error_details") or []))
        else:
            reasons.append(str(report["war_room_health"].get("reason") or "AGENT_WAR_ROOM_HEALTH_BLOCKED"))
    tmux = report.get("tmux") or {}
    if tmux.get("duplicate_session_blocked"):
        reasons.append("DUPLICATE_PAPER_SESSION_BLOCKED")
    if tmux.get("legacy_tmux_sessions"):
        reasons.append("LEGACY_RUNTIME_CONFLICT_DETECTED")
    contradiction_blockers, _warnings = partition_runtime_contradictions(
        tmux.get("runtime_contradictions") or []
    )
    reasons.extend(contradiction_blockers)
    for reason in (report.get("preflight_trading_blockers") or []) if market_open else []:
        if reason not in reasons:
            reasons.append(str(reason))
    gate = report.get("paper_entry_allowed") or {}
    if gate.get("blockers"):
        for b in gate["blockers"]:
            if not market_open and str(b).split(":", 1)[0] in {
                "OUTSIDE_SESSION",
                "SESSION_CLOSED",
                "CANONICAL_PAPER_SESSION_INACTIVE",
                "PROVIDER_NOT_READY",
                "PROVIDER_WARMING_UP",
                "NO_DATA",
            }:
                continue
            if b not in reasons:
                reasons.append(b)
    return [r for r in reasons if r]


def _simulated_report(*, state_root: str | None) -> dict[str, Any]:
    isolated_root = storage.validate_isolated_state_root(state_root, purpose="simulation")
    with storage.state_root_context(isolated_root, purpose="simulation"):
        cfg = _load_config_latest(reload_env=False)
        live = _live_flags(cfg)
        active = build_active_universe(
            cfg,
            simulate_market_open=True,
            state_root=str(isolated_root),
        )
        _adaptive_lock = create_progressive_lock(
            active.get("validated_symbols") or [],
            active=active,
            reason="simulate market-open validation",
            paper=True,
            persist=False,
        )
        adaptive = adaptive_status(cfg)
        today_ist = datetime.now(IST).date().isoformat()
        simulated_ready = _adaptive_lock.get("final_30_lock_status") == "LOCKED"
        simulated_count = int(_adaptive_lock.get("final_30_count") or 0)
        return {
            "validation_status": "PASS" if simulated_ready else "BLOCKED",
            "timestamp": datetime.now(IST).isoformat(),
            "market_date": today_ist,
            "trading_mode": "PAPER",
            "simulation": True,
            "market_open": True,
            "market_status": "SIMULATED_MARKET_OPEN",
            "provider_status": "OK",
            "provider_readiness_state": "PROVIDER_FRESH_ENOUGH",
            "provider_fresh_ltp_count": 30,
            "provider_missing_ltp_count": 0,
            "provider_stale_ltp_count": 0,
            "provider_fresh_candle_count": 30,
            "provider_stale_candle_count": 0,
            "provider_cache_age_seconds": 0,
            "provider_cooldown_active": False,
            "provider_next_retry_time": None,
            "final30": {
                "date": today_ist,
                "final_30_lock_status": _adaptive_lock.get("final_30_lock_status"),
                "progressive_lock_status": _adaptive_lock.get("progressive_lock_status"),
                "final_30_count": simulated_count,
                "final_30_health": "OK" if simulated_ready else "BLOCKED",
                "runtime_scan_symbols_count": simulated_count if simulated_ready else 0,
            },
            "adaptive_universe": adaptive,
            **adaptive,
            "live_symbols_checked_count": int(active.get("live_symbols_checked_count") or 0),
            "simulated_symbols_checked_count": int(active.get("simulated_symbols_checked_count") or 0),
            "tmux": {"tmux_session_name": CANONICAL_PAPER_SESSION, "tmux_session_state": "SIMULATED_READY", "legacy_tmux_sessions": [], "duplicate_session_blocked": False},
            "paper_session_state": "SIMULATED_PAPER_SESSION_READY",
            **canonical_paper_auto_approval(cfg, state={"enabled": False, "status": "STOPPED", "date": datetime.now(IST).date().isoformat(), "reason": "simulation_no_auto_start"}),
            "fast_monitor": {
                "fast_monitor_status": "NO_OPEN_POSITIONS",
                "fast_monitor_alive": True,
                "fast_monitor_heartbeat_age_seconds": None,
                "fast_monitor_loop_interval_seconds": 2,
                "fast_monitor_last_check_at": None,
                "monitor_blocking_new_entries": False,
                "monitor_block_reason": None,
            },
            "eod_squareoff_enabled": _eod_squareoff_enabled(cfg),
            "stale_open_positions_count": 0,
            "sl_breach_active": False,
            "sl_breach_target_date": datetime.now(IST).date().isoformat(),
            "sl_breach_reason": None,
            "open_positions_count": 0,
            "live_flags": live,
            "paper_entry_allowed": {"safe": True, "blockers": [], "runtime_contradictions": []},
            "war_room_health": {"status": "PASS", "reason": None, "agent_status": "SIMULATED_READY", "ready_agents": None, "blocked_agents": 0, "war_room_session_active": True, "war_room_phase": "SIMULATED_MARKET_OPEN", "war_room_supervisor_status": "SIMULATED_OK"},
            "preflight_status": "SIMULATED_PASS",
            "preflight_trading_blockers": [],
            "new_entries_blocked": False,
            "new_entries_block_reason": None,
            "new_entries_block_reasons": [],
            "paper_only": True,
            "real_broker_order_path_called": False,
            "credentials_printed": False,
            "next_safe_command": "nse-start-now",
            "auto_healer": auto_healer_section(simulate_market_open=True),
        }


def _auto_approval_neutralizer_required(report: dict[str, Any], auto_policy: dict[str, Any]) -> bool:
    return bool(
        "AUTO_APPROVAL_WITHOUT_SESSION" in (report.get("new_entries_block_reasons") or [])
        or auto_policy.get("paper_auto_approval_blocker") == "AUTO_APPROVAL_WITHOUT_SESSION"
    )


def _select_next_safe_command(report: dict[str, Any], auto_policy: dict[str, Any]) -> str:
    if _auto_approval_neutralizer_required(report, auto_policy):
        return STALE_AUTO_APPROVAL_NEUTRALIZER_COMMAND
    if report["validation_status"] in {"PASS", "NO_VALID_SETUP_BUT_SYSTEM_READY", "PAPER_ORDER_READY"}:
        return _paper_session_watch_command(report)
    return "nse-market-open-validation --paper --hydrate-and-validate"


def _auto_approval_next_safe_command(auto_policy: dict[str, Any]) -> str | None:
    if auto_policy.get("paper_auto_approval_blocker") == "AUTO_APPROVAL_WITHOUT_SESSION":
        return STALE_AUTO_APPROVAL_NEUTRALIZER_COMMAND
    return auto_policy.get("paper_auto_approval_next_safe_command") if auto_policy.get("can_place_paper_order") else None


def build_report(
    *,
    simulate_market_open: bool = False,
    reload_env: bool = True,
    audit_only: bool = False,
    state_root: str | None = None,
) -> dict[str, Any]:
    if state_root is not None and not simulate_market_open:
        raise storage.StateRootSafetyError(
            "state_root is valid only with simulate_market_open=True"
        )
    if simulate_market_open:
        return _simulated_report(state_root=state_root)
    if audit_only:
        with storage.read_only_state_context():
            return _build_live_report(reload_env=reload_env, audit_only=True)
    return _build_live_report(reload_env=reload_env, audit_only=False)


def _build_live_report(*, reload_env: bool, audit_only: bool) -> dict[str, Any]:
    cfg = _load_config_latest(reload_env=reload_env)
    preflight = preflight_matrix(include_live=False)
    data = data_status(
        cfg,
        persist_snapshot=not audit_only,
        mutate_provider_state=not audit_only,
    )
    provider = provider_readiness_state(
        cfg,
        mutate_provider_state=not audit_only,
    )
    try:
        market = calendar_status(getattr(cfg, "dhan_exchange_segment", "NSE_EQ"))
    except Exception:
        market = {}
    canonical_truth: dict[str, Any] = {}
    try:
        canonical_truth = reconcile_final30_truth(cfg=cfg, repair=not audit_only)
    except Exception:
        canonical_truth = {}
    if isinstance(canonical_truth, dict) and canonical_truth.get("lock_status") == CANONICAL_FINAL30_LOCKED:
        final30 = legacy_lock_from_truth(canonical_truth)
    else:
        final30 = final_30_lock_status()
    market_open = bool(market.get("market_open") or preflight.get("calendar_status") == "MARKET_OPEN")
    active_attempt = None
    provider_auth_failed = str(provider.get("provider_readiness_state") or "").upper() == "PROVIDER_AUTH_FAILED"
    if provider_auth_failed and market_open and not audit_only and not bool(provider.get("cooldown_active")):
        auth_probe_symbols = [str(s).upper() for s in (getattr(cfg, "symbols", []) or []) if str(s or "").strip()][:1]
        if auth_probe_symbols:
            get_dhan_ltp_snapshot(auth_probe_symbols, cfg, force_refresh=True)
            data = data_status(cfg)
            provider = provider_readiness_state(cfg)
            provider_auth_failed = str(provider.get("provider_readiness_state") or "").upper() == "PROVIDER_AUTH_FAILED"
    final30_refresh = None if audit_only else _hydrate_final30_provider_if_needed(cfg, provider, data, final30, market_open)
    if final30_refresh:
        data = data_status(cfg)
        provider = provider_readiness_state(cfg, symbols=_final30_symbols(final30))
        provider_auth_failed = str(provider.get("provider_readiness_state") or "").upper() == "PROVIDER_AUTH_FAILED"
    if not audit_only and final30.get("final_30_lock_status") != "LOCKED" and market_open and not provider_auth_failed and not provider_usable_for_validation(provider.get("provider_readiness_state")):
        active_attempt = build_active_universe(cfg)
        data = data_status(cfg)
        provider = provider_readiness_state(cfg)
        try:
            canonical_truth = reconcile_final30_truth(cfg=cfg, repair=True)
        except Exception:
            canonical_truth = {}
        final30 = legacy_lock_from_truth(canonical_truth) if isinstance(canonical_truth, dict) and canonical_truth.get("lock_status") == CANONICAL_FINAL30_LOCKED else final_30_lock_status()
    if not audit_only and final30.get("final_30_lock_status") != "LOCKED" and market_open and provider_usable_for_validation(provider.get("provider_readiness_state")):
        active_attempt = active_attempt or build_active_universe(cfg)
        try:
            canonical_truth = reconcile_final30_truth(cfg=cfg, repair=True)
        except Exception:
            canonical_truth = {}
        final30 = legacy_lock_from_truth(canonical_truth) if isinstance(canonical_truth, dict) and canonical_truth.get("lock_status") == CANONICAL_FINAL30_LOCKED else final_30_lock_status()
    adaptive = adaptive_status(cfg)
    if active_attempt and isinstance(adaptive, dict):
        adaptive = {**adaptive, "active_universe_recovery_attempted": True, "active_universe_warmup_status": (active_attempt.get("active_universe_warmup") or {}).get("status")}
    if final30_refresh and isinstance(adaptive, dict):
        adaptive = {**adaptive, "final30_provider_hydration_attempted": True, "final30_provider_hydration_status": final30_refresh.get("status")}
    final30_trade_data: dict[str, Any] = {}
    if isinstance(canonical_truth, dict) and canonical_truth.get("lock_status") == CANONICAL_FINAL30_LOCKED:
        final30_trade_data = trade_data_view_from_truth(canonical_truth)
    elif final30.get("final_30_lock_status") == "LOCKED":
        try:
            final30_trade_data = final30_trade_data_preflight(_final30_symbols(final30), cfg)
        except Exception as exc:
            final30_trade_data = {
                "final30_trade_data_status": "FINAL30_TRADE_DATA_CHECK_FAILED",
                "exact_blocker": type(exc).__name__,
                "next_data_action": "RUN_FINAL30_HYDRATION_OR_REPLACEMENT",
            }
    final30_ltp_refresh: dict[str, Any] | None = None
    if not audit_only and market_open and _final30_ltp_refresh_needed(final30, final30_trade_data):
        final30_ltp_refresh = targeted_final30_ltp_refresh(
            cfg,
            max_attempts=int(getattr(cfg, "final30_ltp_refresh_max_attempts", 3) or 3),
            backoff_seconds=float(getattr(cfg, "final30_ltp_refresh_backoff_seconds", 1) or 1),
        )
        if isinstance(final30_ltp_refresh.get("after"), dict):
            final30_trade_data = {
                **final30_trade_data,
                **final30_ltp_refresh["after"],
                "final30_ltp_refresh": final30_ltp_refresh,
            }
        else:
            final30_trade_data = {
                **final30_trade_data,
                "exact_blocker": final30_ltp_refresh.get("exact_blocker") or final30_trade_data.get("exact_blocker"),
                "next_data_action": final30_ltp_refresh.get("next_safe_action") or final30_trade_data.get("next_data_action"),
                "final30_ltp_refresh": final30_ltp_refresh,
            }
        data = data_status(cfg)
        provider = provider_readiness_state(cfg, symbols=_final30_symbols(final30))
    router_summary = final30_trade_data.get("market_data_router") if isinstance(final30_trade_data, dict) else {}
    monitor = fast_monitor_health(market_open=bool(preflight.get("calendar_status") == "MARKET_OPEN"))
    today_ist = datetime.now(IST).date().isoformat()
    stale_open = stale_open_intraday_positions(today_ist)
    sl_breach = paper_stop_loss_breach(target_date=today_ist)
    paper_state = read_json("paper_session_state.json", {}) or {}
    legacy_sessions = legacy_tmux_session_names()
    conflicts = runtime_conflicts()
    api_runtime_sessions = set(conflicts.get("api_runtime_sessions") or [])
    if api_runtime_sessions:
        legacy_sessions = [name for name in legacy_sessions if name not in api_runtime_sessions]
    canonical_active = canonical_paper_session_active()
    paper_session_evidence = canonical_paper_session_evidence(
        paper_state if isinstance(paper_state, dict) else {},
        session_process_active=canonical_active,
    )
    open_positions_count = _open_positions_count()
    lifecycle = canonical_paper_runtime_lifecycle(
        cfg=cfg,
        paper_session_state=paper_state if isinstance(paper_state, dict) else {},
        session_process_active=canonical_active,
        session_tmux_active=canonical_active,
        market_open=market_open,
    )
    auto_policy = canonical_paper_auto_approval(
        cfg,
        market_open=market_open,
        session_active=canonical_active,
        session_status=paper_state.get("status"),
        open_positions_count=open_positions_count,
    )
    duplicate = duplicate_session_blocker()
    contradictions = runtime_contradictions(
        {
            "session": {
                "legacy_sessions_detected": legacy_sessions,
                "duplicate_sessions_detected": duplicate.get("duplicate_session_blocked"),
                "canonical_paper_session_active": canonical_active,
                "paper_session_status": paper_state.get("status"),
            },
            "open_positions_count": open_positions_count,
        }
    )
    report: dict[str, Any] = {
        "validation_status": "FAIL",
        "validation_mode": "READ_ONLY_AUDIT" if audit_only else "CONTROLLED_HYDRATION_VALIDATION",
        "timestamp": datetime.now(IST).isoformat(),
        "market_date": today_ist,
        "trading_mode": "PAPER",
        "market_open": bool(market.get("market_open") or preflight.get("calendar_status") == "MARKET_OPEN"),
        "market_status": market.get("market_session_status") or preflight.get("calendar_status"),
        "provider_status": provider.get("provider_status") or data.get("provider_status"),
        "provider_readiness_state": provider.get("provider_readiness_state"),
        "provider_fresh_ltp_count": _provider_count(provider, data, "fresh_ltp_count", "ltp_count", "fresh_symbols_count"),
        "provider_missing_ltp_count": _provider_count(provider, data, "missing_ltp_count", "missing_ltp_count"),
        "provider_stale_ltp_count": _provider_count(provider, data, "stale_ltp_count", "stale_ltp_count"),
        "provider_fresh_candle_count": _provider_count(provider, data, "fresh_candle_count", "available_candle_count", "candle_count"),
        "provider_candle_missing_count": _provider_count(provider, data, "candle_missing_count"),
        "provider_stale_candle_count": _provider_count(provider, data, "stale_candle_count"),
        "provider_cache_age_seconds": provider.get("cache_age_seconds") if provider.get("cache_age_seconds") is not None else data.get("cache_age_seconds"),
        "provider_cooldown_active": provider.get("cooldown_active"),
        "provider_next_retry_time": provider.get("next_retry_time"),
        "last_live_success_at": provider.get("last_live_success_at"),
        "provider_error_summary": provider.get("provider_error_summary"),
        "token_changed_since_last_failure": provider.get("token_changed_since_last_failure"),
        "cooldown_bypassed_due_to_token_change": provider.get("cooldown_bypassed_due_to_token_change"),
        "provider_validation_usable": provider_usable_for_validation(provider.get("provider_readiness_state")),
        "provider_trading_ready": provider_trading_ready(provider.get("provider_readiness_state")),
        "market_data_router": router_summary,
        "final30": {
            "date": final30.get("date") or final30.get("trading_date"),
            "final_30_lock_status": final30.get("final_30_lock_status"),
            "final_30_count": final30.get("final_30_count"),
            # Readiness consumers must verify the actual canonical set.  A
            # declared count alone cannot prove uniqueness or identity.
            "final_30_symbols": _final30_symbols(final30),
            "final_30_health": "OK" if final30.get("final_30_lock_status") == "LOCKED" else (final30.get("final_30_health") or final30.get("health")),
            "runtime_scan_symbols_count": int(final30.get("runtime_scan_symbols_count") or 0),
            "final30_trade_data_status": final30_trade_data.get("final30_trade_data_status"),
            "trade_data_ready_count": final30_trade_data.get("trade_data_ready_count"),
            "min_trade_ready_final30": final30_trade_data.get("min_trade_ready_final30"),
            "missing_candle_count": final30_trade_data.get("missing_candle_count"),
            "stale_candle_count": final30_trade_data.get("stale_candle_count"),
            "exact_blocker": final30_trade_data.get("exact_blocker"),
            "next_data_action": final30_trade_data.get("next_data_action"),
            "market_data_router": router_summary,
            "canonical_source": final30_trade_data.get("canonical_source"),
            "canonical_updated_at": final30_trade_data.get("canonical_updated_at"),
            "trade_readiness_status": final30_trade_data.get("trade_readiness_status"),
        },
        "final30_trade_data": final30_trade_data,
        "final30_provider_hydration": final30_refresh,
        "final30_ltp_refresh": final30_ltp_refresh,
        "final30_ltp_refresh_attempted": bool((final30_ltp_refresh or {}).get("final30_ltp_refresh_attempted")),
        "final30_ltp_requested_symbol_count": (final30_ltp_refresh or {}).get("requested_symbol_count"),
        "final30_ltp_mapped_security_id_count": (final30_ltp_refresh or {}).get("mapped_security_id_count"),
        "final30_ltp_refreshed_ltp_count": (final30_ltp_refresh or {}).get("refreshed_ltp_count"),
        "final30_ltp_stale_ltp_count_after": (final30_ltp_refresh or {}).get("stale_ltp_count_after"),
        "final30_ltp_trade_ready_count_after": (final30_ltp_refresh or {}).get("trade_ready_count_after"),
        "final30_ltp_minimum_trade_ready": (final30_ltp_refresh or {}).get("minimum_trade_ready"),
        "final30_ltp_failed_symbols_sample": (final30_ltp_refresh or {}).get("failed_symbols_sample"),
        "final30_ltp_next_safe_action": (final30_ltp_refresh or {}).get("next_safe_action"),
        "adaptive_universe": adaptive,
        **adaptive,
        "tmux": {
            "tmux_session_name": CANONICAL_PAPER_SESSION,
            "tmux_session_state": "RUNNING" if canonical_active else "STOPPED",
            "legacy_tmux_sessions": legacy_sessions,
            "api_runtime_sessions": sorted(api_runtime_sessions),
            "duplicate_session_blocked": duplicate.get("duplicate_session_blocked"),
            "runtime_ownership": conflicts.get("ownership_model"),
            "legacy_processes": conflicts.get("legacy_processes_found"),
            "runtime_consistency": "YELLOW_CONTRADICTION" if contradictions else "OK",
            "runtime_contradictions": contradictions,
        },
        **paper_session_evidence,
        "paper_runtime_lifecycle": lifecycle,
        "paper_auto_approval_policy": auto_policy.get("paper_auto_approval_policy"),
        "paper_auto_approval_blocker": auto_policy.get("paper_auto_approval_blocker"),
        "can_place_paper_order": auto_policy.get("can_place_paper_order"),
        "paper_auto_approval_next_safe_command": "curl -s -X POST http://127.0.0.1:8080/paperclip/war-room/paper-auto-approval/start -H 'Content-Type: application/json' -d '{\"dry_run\": true}'",
        "fast_monitor": {
            "fast_monitor_status": monitor.get("fast_monitor_status"),
            "fast_monitor_alive": not bool(monitor.get("monitor_blocking_new_entries")) and monitor.get("fast_monitor_status") in {"OK", "NO_OPEN_POSITIONS"},
            "fast_monitor_heartbeat_age_seconds": monitor.get("fast_monitor_heartbeat_age_seconds"),
            "fast_monitor_loop_interval_seconds": monitor.get("fast_monitor_loop_interval_seconds"),
            "fast_monitor_last_check_at": monitor.get("fast_monitor_last_check_at"),
            "monitor_blocking_new_entries": monitor.get("monitor_blocking_new_entries"),
            "monitor_block_reason": monitor.get("monitor_block_reason"),
            "open_position_protection_status": monitor.get("open_position_protection_status"),
            "stale_monitor_fail_safe_state": monitor.get("stale_monitor_fail_safe_state"),
            "stale_monitor_fail_safe_action": monitor.get("stale_monitor_fail_safe_action"),
            "stale_monitor_squareoff_selected": monitor.get("stale_monitor_squareoff_selected"),
        },
        "eod_squareoff_enabled": _eod_squareoff_enabled(cfg),
        "stale_open_positions_count": int(stale_open.get("count") or 0),
        "sl_breach_active": bool(sl_breach.get("blocked")),
        "sl_breach_severity": "CRITICAL" if sl_breach.get("blocked") else "HISTORICAL",
        "sl_breach_report_section": "CURRENT_SESSION_RISK" if sl_breach.get("blocked") else "HISTORICAL_RISK_AUDIT",
        "sl_breach_target_date": today_ist,
        "sl_breach_reason": sl_breach.get("reason"),
        "open_positions_count": open_positions_count,
        "live_flags": _live_flags(cfg),
        "paper_entry_allowed": paper_entry_allowed(cfg),
        "war_room_health": _war_room_health(preflight),
        "preflight_status": preflight.get("final_preflight_status"),
        "preflight_trading_blockers": preflight.get("trading_blockers") or [],
        "preflight_original_trading_blockers": list(preflight.get("trading_blockers") or []),
    }
    if not report["market_open"]:
        report["provider_raw_readiness_state"] = report.get("provider_readiness_state")
        report["provider_readiness_state"] = "NOT_REQUIRED_CLOSED_SESSION"
        report["provider_required"] = False
    else:
        report["provider_required"] = True
    report["live_flags"]["paper_auto_approval"] = auto_policy.get("paper_auto_approval")
    _strip_stale_final_blockers(report)
    reasons = _blocked_reasons(report)
    if reasons:
        gate = report.get("paper_entry_allowed")
        if isinstance(gate, dict):
            gate["safe"] = False
            gate["paper_entry_allowed"] = False
            gate["blockers"] = list(dict.fromkeys([str(item) for item in gate.get("blockers") or []] + reasons))
    report["new_entries_blocked"] = bool(reasons)
    report["new_entries_block_reason"] = reasons[0] if reasons else None
    report["new_entries_block_reasons"] = reasons
    report["validation_status"] = _final_validation_status(report, reasons)
    report["paper_only"] = True
    report["real_broker_order_path_called"] = False
    report["credentials_printed"] = False
    report["next_safe_command"] = _select_next_safe_command(report, auto_policy)
    auto_next = _auto_approval_next_safe_command(auto_policy)
    report["paper_auto_approval_next_safe_command"] = auto_next
    report["auto_healer"] = auto_healer_section(telemetry={
        "provider": provider,
        "final30": {
            **({**final30, "blockers": []} if isinstance(final30, dict) else {}),
            "final30_trade_data_status": final30_trade_data.get("final30_trade_data_status"),
            "trade_data_ready_count": final30_trade_data.get("trade_data_ready_count"),
            "min_trade_ready_final30": final30_trade_data.get("min_trade_ready_final30"),
            "missing_candle_count": final30_trade_data.get("missing_candle_count"),
            "stale_candle_count": final30_trade_data.get("stale_candle_count"),
            "exact_blocker": final30_trade_data.get("exact_blocker"),
            "next_data_action": final30_trade_data.get("next_data_action"),
            "bad_symbols": final30_trade_data.get("bad_symbols") or [],
            "market_data_router": router_summary,
        },
        "adaptive_universe": adaptive,
        "session": {
            "canonical_paper_session_active": canonical_active,
            "legacy_sessions_detected": legacy_sessions or [],
            "api_runtime_sessions": sorted(api_runtime_sessions),
            "duplicate_sessions_detected": bool(duplicate.get("duplicate_session_blocked")),
            "runtime_contradictions": contradictions or [],
        },
        "fast_monitor": {
            "fast_monitor_status": monitor.get("fast_monitor_status"),
            "monitor_blocking_new_entries": monitor.get("monitor_blocking_new_entries"),
            "monitor_block_reason": monitor.get("monitor_block_reason"),
            "open_position_protection_status": monitor.get("open_position_protection_status"),
            "stale_monitor_fail_safe_state": monitor.get("stale_monitor_fail_safe_state"),
            "stale_monitor_fail_safe_action": monitor.get("stale_monitor_fail_safe_action"),
            "stale_monitor_squareoff_selected": monitor.get("stale_monitor_squareoff_selected"),
        },
        "market_open": report["market_open"],
        "open_positions_count": open_positions_count,
        "safety": report["live_flags"],
        "paper_auto_approval": auto_policy,
    }, paper_entry_gate=report["paper_entry_allowed"])
    _sanitize_auto_healer_blockers(report)
    _align_auto_healer_with_validation(report)
    _normalize_ready_status_display(report)
    inject_canonical_truth(report)
    try:
        from app.startup_coordinator import StartupEvidence, align_startup_evidence_with_canonical_final30, decide_startup_state, startup_decision_to_dict

        symbols = _final30_symbols(final30)
        startup_evidence = StartupEvidence(
            trading_date=datetime.now(IST).date().isoformat(),
            market_phase="OPEN" if report.get("market_open") else str(report.get("market_status") or "CLOSED"),
            market_open=bool(report.get("market_open")),
            trading_mode=str(getattr(cfg, "trading_mode", "PAPER")).upper(),
            live_not_allowed=bool((report.get("live_flags") or {}).get("LIVE_NOT_ALLOWED")),
            live_order_enabled=bool((report.get("live_flags") or {}).get("live_order_enabled")),
            allow_live_trading=bool((report.get("live_flags") or {}).get("allow_live_trading")),
            real_broker_order_path_called=bool((report.get("live_flags") or {}).get("real_broker_order_path_called")),
            credentials_printed=bool((report.get("live_flags") or {}).get("credentials_printed")),
            provider_status=provider.get("provider_status"),
            provider_readiness_state=provider.get("provider_readiness_state"),
            provider_error_summary=provider.get("provider_error_summary") or final30_trade_data.get("exact_blocker"),
            provider_cooldown_active=bool(provider.get("cooldown_active")),
            fresh_ltp_count=int(provider.get("fresh_ltp_count") or 0),
            missing_ltp_count=int(provider.get("missing_ltp_count") or 0),
            stale_ltp_count=int(provider.get("stale_ltp_count") or 0),
            fresh_candle_count=int(provider.get("fresh_candle_count") or 0),
            missing_candle_count=int(final30_trade_data.get("missing_candle_count") or provider.get("missing_candle_count") or provider.get("candle_missing_count") or 0),
            stale_candle_count=int(final30_trade_data.get("stale_candle_count") or provider.get("stale_candle_count") or 0),
            market_data_router=router_summary if isinstance(router_summary, dict) else {},
            final30_lock_status=str(final30.get("final_30_lock_status") or "UNKNOWN").upper(),
            final30_source_mode=str((canonical_truth or {}).get("source_mode") or "CURRENT_SNAPSHOT"),
            final30_freshness_class=str((canonical_truth or {}).get("freshness_class") or "CURRENT"),
            final30_current_vs_historical=str((canonical_truth or {}).get("current_vs_historical") or "CURRENT_TRADING_DAY_TRUTH"),
            final30_can_greenlight_today=bool((canonical_truth or {}).get("can_greenlight_entries")) if isinstance(canonical_truth, dict) and canonical_truth else final30_trade_data.get("exact_blocker") is None,
            final30_count=int(final30.get("final_30_count") or len(symbols) or 0),
            final30_symbols=symbols[:30],
            verified_snapshot_status=final30_trade_data.get("final30_trade_data_status") or "UNKNOWN",
            trade_data_ready_count=int(final30_trade_data.get("trade_data_ready_count") or 0),
            threshold=int(final30_trade_data.get("min_trade_ready_final30") or 20),
            trade_data_status=final30_trade_data.get("final30_trade_data_status"),
            trade_data_blocker=final30_trade_data.get("exact_blocker"),
            **paper_session_evidence,
            paper_auto_approval_state=auto_policy.get("paper_auto_approval"),
            auto_approval_can_run_now=bool(auto_policy.get("auto_approval_can_run_now")),
            paper_lifecycle_status=str(lifecycle.get("lifecycle_status") or "UNKNOWN"),
            paper_lifecycle_blockers=list(lifecycle.get("blockers") or []),
            paper_lifecycle_next_safe_action=str(lifecycle.get("next_safe_action") or "CHECK_PAPER_SESSION"),
            monitor_state=monitor.get("fast_monitor_status"),
            monitor_blocking_new_entries=bool(monitor.get("monitor_blocking_new_entries")),
            open_positions=open_positions_count,
            runtime_contradictions=contradictions or [],
            last_cycle_no_trade_reason=None,
        )
        startup_evidence = align_startup_evidence_with_canonical_final30(
            startup_evidence,
            truth=canonical_truth,
        )
        startup_decision = startup_decision_to_dict(
            decide_startup_state(startup_evidence)
        )
        report["startup_coordinator"] = startup_decision
    except Exception as exc:
        report["startup_coordinator"] = {
            "state": "STARTUP_COORDINATOR_UNAVAILABLE",
            "error": type(exc).__name__,
            "reason": str(exc)[:160],
        }
    return report


def _fmt(value: Any) -> str:
    if value is None:
        return "-"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, list):
        return ", ".join(str(v) for v in value) or "-"
    return str(value)


def format_report(report: dict[str, Any]) -> str:
    final30 = report["final30"]
    monitor = report["fast_monitor"]
    live = report["live_flags"]
    war = report["war_room_health"]
    healer = report.get("auto_healer") if isinstance(report.get("auto_healer"), dict) else {}
    adaptive = report.get("adaptive_universe") if isinstance(report.get("adaptive_universe"), dict) else report
    router = report.get("market_data_router") if isinstance(report.get("market_data_router"), dict) else {}
    intelligence = router.get("provider_intelligence_summary") if isinstance(router.get("provider_intelligence_summary"), dict) else {}
    lines = [
        f"VALIDATION: {report.get('validation_status')}",
        f"new_entries_blocked: {_fmt(report.get('new_entries_blocked'))}",
        f"new_entries_block_reason: {_fmt(report.get('new_entries_block_reason'))}",
        f"new_entries_block_reasons: {_fmt(report.get('new_entries_block_reasons'))}",
        f"NEXT_ACTION: {_fmt(canonical_next_action(report.get('next_safe_command'), session_closed=report.get('market_open') is not True))}",
        "",
        "AUTO-HEALER",
        f"auto_healer_status: {_fmt(healer.get('auto_healer_status'))}",
        f"health_classification: {_fmt(healer.get('health_classification'))}",
        f"resolution_class: {_fmt(healer.get('resolution_class'))}",
        f"startup_level: {_fmt((healer.get('startup_hierarchy') or {}).get('first_incomplete_name'))}",
        f"day_state: {_fmt(healer.get('day_state'))}",
        f"last_heal_action: {_fmt(healer.get('last_heal_action'))}",
        f"last_heal_result: {_fmt(healer.get('last_heal_result'))}",
        f"current_blockers: {_fmt(healer.get('current_blockers'))}",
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
        "RUNTIME",
        f"tmux_session_state: {_fmt((report.get('tmux') or {}).get('tmux_session_state'))}",
        f"legacy_tmux_sessions: {_fmt((report.get('tmux') or {}).get('legacy_tmux_sessions'))}",
        f"duplicate_session_blocked: {_fmt((report.get('tmux') or {}).get('duplicate_session_blocked'))}",
        f"legacy_processes: {_fmt((report.get('tmux') or {}).get('legacy_processes'))}",
        f"runtime_consistency: {_fmt((report.get('tmux') or {}).get('runtime_consistency'))}",
        f"runtime_contradictions: {_fmt((report.get('tmux') or {}).get('runtime_contradictions'))}",
        "",
        "MARKET",
        f"market_open: {_fmt(report.get('market_open'))}",
        f"market_status: {_fmt(report.get('market_status'))}",
        "",
        "MARKET DATA",
        f"provider_status: {_fmt(report.get('provider_status'))}",
        f"provider_readiness_state: {_fmt(report.get('provider_readiness_state'))}",
        f"provider_fresh_ltp_count: {_fmt(report.get('provider_fresh_ltp_count'))}",
        f"provider_missing_ltp_count: {_fmt(report.get('provider_missing_ltp_count'))}",
        f"provider_stale_ltp_count: {_fmt(report.get('provider_stale_ltp_count'))}",
        f"provider_fresh_candle_count: {_fmt(report.get('provider_fresh_candle_count'))}",
        f"provider_candle_missing_count: {_fmt(report.get('provider_candle_missing_count'))}",
        f"provider_stale_candle_count: {_fmt(report.get('provider_stale_candle_count'))}",
        f"provider_cache_age_seconds: {_fmt(report.get('provider_cache_age_seconds'))}",
        f"provider_cooldown_active: {_fmt(report.get('provider_cooldown_active'))}",
        f"provider_next_retry_time: {_fmt(report.get('provider_next_retry_time'))}",
        f"last_live_success_at: {_fmt(report.get('last_live_success_at'))}",
        f"provider_error_summary: {_fmt(report.get('provider_error_summary'))}",
        f"token_changed_since_last_failure: {_fmt(report.get('token_changed_since_last_failure'))}",
        f"cooldown_bypassed_due_to_token_change: {_fmt(report.get('cooldown_bypassed_due_to_token_change'))}",
        f"provider_validation_usable: {_fmt(report.get('provider_validation_usable'))}",
        f"provider_trading_ready: {_fmt(report.get('provider_trading_ready'))}",
        f"router_status: {_fmt(router.get('data_router_status'))}",
        f"router_ready_for_entry_count: {_fmt(router.get('ready_for_entry_count'))}",
        f"router_ready_for_exit_monitor_count: {_fmt(router.get('ready_for_exit_monitor_count'))}",
        f"router_provider_disagreement_count: {_fmt(router.get('provider_disagreement_count'))}",
        f"router_selected_ltp_sources: {_fmt(router.get('selected_ltp_sources'))}",
        f"router_selected_candle_sources: {_fmt(router.get('selected_candle_sources'))}",
        f"router_provider_reliability_status: {_fmt((router.get('provider_reliability_scorecard') or {}).get('provider_reliability_status') if isinstance(router.get('provider_reliability_scorecard'), dict) else None)}",
        f"router_provider_demoted_reason: {_fmt((router.get('provider_reliability_scorecard') or {}).get('provider_demoted_reason') if isinstance(router.get('provider_reliability_scorecard'), dict) else None)}",
        f"router_backup_used_count: {_fmt((router.get('provider_reliability_scorecard') or {}).get('backup_used_count') if isinstance(router.get('provider_reliability_scorecard'), dict) else None)}",
        f"provider_intelligence_status: {_fmt(intelligence.get('provider_intelligence_status'))}",
        f"selected_ltp_provider: {_fmt(intelligence.get('selected_ltp_provider'))}",
        f"selected_candle_provider: {_fmt(intelligence.get('selected_candle_provider'))}",
        f"selected_monitor_provider: {_fmt(intelligence.get('selected_monitor_provider'))}",
        f"provider_degraded_reason: {_fmt(intelligence.get('provider_degraded_reason'))}",
        f"backup_provider_available: {_fmt(intelligence.get('backup_provider_available'))}",
        f"backup_provider_used: {_fmt(intelligence.get('backup_provider_used'))}",
        f"enough_evidence: {_fmt(intelligence.get('enough_evidence'))}",
        f"recommended_operator_action: {_fmt(intelligence.get('recommended_operator_action'))}",
        f"router_next_action: {_fmt(router.get('next_action'))}",
        "",
        "FINAL30",
        f"universe_mode: {_fmt(adaptive.get('universe_mode'))}",
        f"base_universe_status: {_fmt(adaptive.get('base_universe_status'))}",
        f"base_universe_date: {_fmt(adaptive.get('base_universe_date'))}",
        f"base_universe_count: {_fmt(adaptive.get('base_universe_count'))}",
        f"base_universe_quality_score: {_fmt(adaptive.get('base_universe_quality_score'))}",
        f"base_bucket_breakdown: {_fmt(adaptive.get('base_bucket_breakdown'))}",
        f"fallback_used: {_fmt(adaptive.get('fallback_used'))}",
        f"active_universe_count: {_fmt(adaptive.get('active_universe_count'))}",
        f"live_symbols_checked_count: {_fmt(adaptive.get('live_symbols_checked_count'))}",
        f"avoided_full_scan_count: {_fmt(adaptive.get('avoided_full_scan_count'))}",
        f"api_load_reduction_estimate: {_fmt(adaptive.get('api_load_reduction_estimate'))}",
        f"api_budget_status: {_fmt(adaptive.get('api_budget_status'))}",
        f"injection_enabled: {_fmt(adaptive.get('injection_enabled'))}",
        f"injection_pool_count: {_fmt(adaptive.get('injection_pool_count'))}",
        f"injection_budget_remaining: {_fmt(adaptive.get('injection_budget_remaining'))}",
        f"event_injection_enabled: {_fmt(adaptive.get('event_injection_enabled'))}",
        f"event_source_status: {_fmt(adaptive.get('event_source_status'))}",
        f"event_symbols_count: {_fmt(adaptive.get('event_symbols_count'))}",
        f"event_symbols_used_count: {_fmt(adaptive.get('event_symbols_used_count'))}",
        f"event_source_unavailable_reason: {_fmt(adaptive.get('event_source_unavailable_reason'))}",
        f"progressive_trading_enabled: {_fmt(adaptive.get('progressive_trading_enabled'))}",
        f"progressive_lock_status: {_fmt(adaptive.get('progressive_lock_status'))}",
        f"partial_symbol_count: {_fmt(adaptive.get('partial_symbol_count'))}",
        f"target_final_count: {_fmt(adaptive.get('target_final_count'))}",
        f"background_discovery_active: {_fmt(adaptive.get('background_discovery_active'))}",
        f"can_trade_partial_universe: {_fmt(adaptive.get('can_trade_partial_universe'))}",
        f"final30_intraday_replacement_enabled: {_fmt(adaptive.get('final30_intraday_replacement_enabled'))}",
        f"replacements_used_today: {_fmt(adaptive.get('replacements_used_today'))}",
        f"full_scan_required: {_fmt(adaptive.get('full_scan_required'))}",
        f"exact_blocker: {_fmt(adaptive.get('exact_blocker'))}",
        f"next_action: {_fmt(adaptive.get('next_action'))}",
        f"final_30_lock_status: {_fmt(final30.get('final_30_lock_status'))}",
        f"final_30_count: {_fmt(final30.get('final_30_count'))}",
        f"final_30_health: {_fmt(final30.get('final_30_health'))}",
        f"runtime_scan_symbols_count: {_fmt(final30.get('runtime_scan_symbols_count'))}",
        f"final30_router_status: {_fmt((final30.get('market_data_router') or {}).get('data_router_status') if isinstance(final30.get('market_data_router'), dict) else None)}",
        "",
        "SESSION",
        f"tmux_session_name: {_fmt((report.get('tmux') or {}).get('tmux_session_name'))}",
        f"tmux_session_state: {_fmt((report.get('tmux') or {}).get('tmux_session_state'))}",
        f"legacy_tmux_sessions: {_fmt((report.get('tmux') or {}).get('legacy_tmux_sessions'))}",
        f"duplicate_session_blocked: {_fmt((report.get('tmux') or {}).get('duplicate_session_blocked'))}",
        f"paper_session_state: {_fmt(report.get('paper_session_state'))}",
        f"paper_auto_approval_policy: {_fmt(report.get('paper_auto_approval_policy'))}",
        f"paper_auto_approval_next_safe_command: {_fmt(report.get('paper_auto_approval_next_safe_command'))}",
        "",
        "POSITION PROTECTION",
        f"fast_monitor_status: {_fmt(monitor.get('fast_monitor_status'))}",
        f"fast_monitor_alive: {_fmt(monitor.get('fast_monitor_alive'))}",
        f"fast_monitor_heartbeat_age_seconds: {_fmt(monitor.get('fast_monitor_heartbeat_age_seconds'))}",
        f"fast_monitor_loop_interval_seconds: {_fmt(monitor.get('fast_monitor_loop_interval_seconds'))}",
        f"fast_monitor_last_check_at: {_fmt(monitor.get('fast_monitor_last_check_at'))}",
        f"open_position_protection_status: {_fmt(monitor.get('open_position_protection_status'))}",
        f"stale_monitor_fail_safe_state: {_fmt(monitor.get('stale_monitor_fail_safe_state'))}",
        f"stale_monitor_fail_safe_action: {_fmt(monitor.get('stale_monitor_fail_safe_action'))}",
        f"stale_monitor_squareoff_selected: {_fmt(monitor.get('stale_monitor_squareoff_selected'))}",
        f"eod_squareoff_enabled: {_fmt(report.get('eod_squareoff_enabled'))}",
        f"stale_open_positions_count: {_fmt(report.get('stale_open_positions_count'))}",
        f"sl_breach_active: {_fmt(report.get('sl_breach_active'))}",
        f"sl_breach_severity: {_fmt(report.get('sl_breach_severity'))}",
        f"sl_breach_report_section: {_fmt(report.get('sl_breach_report_section'))}",
        f"sl_breach_target_date: {_fmt(report.get('sl_breach_target_date'))}",
        f"sl_breach_reason: {_fmt(report.get('sl_breach_reason'))}",
        f"open_positions_count: {_fmt(report.get('open_positions_count'))}",
        "",
        "AGENT / WAR ROOM",
        f"display_status: {_fmt(war.get('display_status'))}",
        f"agent_status: {_fmt(war.get('agent_status'))}",
        f"ready_agents: {_fmt(war.get('ready_agents'))}",
        f"blocked_agents: {_fmt(war.get('blocked_agents'))}",
        f"war_room_session_active: {_fmt(war.get('war_room_session_active'))}",
        f"war_room_phase: {_fmt(war.get('war_room_phase'))}",
        f"war_room_supervisor_status: {_fmt(war.get('war_room_supervisor_status'))}",
        f"non_blocking_warning: {_fmt(war.get('non_blocking_warning'))}",
        "",
        "LIVE FLAGS",
        f"trading_mode: {_fmt(live.get('trading_mode'))}",
        f"LIVE_NOT_ALLOWED: {_fmt(live.get('LIVE_NOT_ALLOWED'))}",
        f"live_order_enabled: {_fmt(live.get('live_order_enabled'))}",
        f"allow_live_trading: {_fmt(live.get('allow_live_trading'))}",
        f"paper_auto_approval: {_fmt(live.get('paper_auto_approval'))}",
        f"real_broker_order_path_called: {_fmt(live.get('real_broker_order_path_called'))}",
        f"credentials_printed: {_fmt(live.get('credentials_printed'))}",
        "",
        "PAPER ENTRY GATE",
        f"paper_entry_allowed: {_fmt(report.get('paper_entry_allowed', {}).get('safe'))}",
        f"paper_entry_blockers: {_fmt(report.get('paper_entry_allowed', {}).get('blockers'))}",
        f"paper_entry_runtime_contradictions: {_fmt(report.get('paper_entry_allowed', {}).get('runtime_contradictions'))}",
    ]
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="PAPER-only market-open validation dashboard.")
    parser.add_argument("--paper", action="store_true")
    parser.add_argument("--simulate-market-open", action="store_true")
    parser.add_argument("--state-root", help="Required non-production state root for --simulate-market-open.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--audit-only",
        action="store_true",
        help="Read-only validation: no provider probe, cache hydration, Final30 repair, or state mutation.",
    )
    mode.add_argument(
        "--hydrate-and-validate",
        action="store_true",
        help="Explicit controlled provider/Final30 hydration followed by validation; never starts runtime or approval.",
    )
    mode.add_argument(
        "--no-auto-approval",
        action="store_true",
        help="Compatibility alias for --audit-only; validation never enables approval.",
    )
    parser.add_argument("--auth-debug", action="store_true", help="Print sanitized Dhan auth diagnostics.")
    parser.add_argument("--json", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.state_root and not args.simulate_market_open:
        parser.error("--state-root requires --simulate-market-open")
    if args.auth_debug and args.simulate_market_open:
        parser.error("--auth-debug cannot be combined with --simulate-market-open")
    if args.auth_debug:
        diag = dhan_auth_diagnostic(reload_env=True)
        lines = [f"{key}: {_fmt(diag.get(key))}" for key in (
            "client_id_present",
            "token_present",
            "token_length",
            "token_dot_count",
            "token_fingerprint_hash",
            "config_source",
            "token_changed_since_last_failure",
            "provider_cooldown_active",
            "cooldown_bypassed_due_to_token_change",
            "auth_result",
            "provider_status",
            "provider_error_summary",
        )]
        print("\n".join(lines))
        return 0 if diag.get("provider_status") not in {"DHAN_TOKEN_MISSING", "DHAN_TOKEN_MALFORMED", "DHAN_TOKEN_UNAUTHORIZED", "DHAN_TOKEN_UNAUTHORIZED_WITH_IP_BLOCK_HINT"} else 1
    report = build_report(
        simulate_market_open=args.simulate_market_open,
        reload_env=True,
        audit_only=not args.hydrate_and_validate,
        state_root=args.state_root,
    )
    if args.json:
        print(json.dumps(report, indent=2, default=str))
    else:
        print(format_report(report))
    return 0 if report.get("validation_status") in {"PASS", "NO_VALID_SETUP_BUT_SYSTEM_READY", "PAPER_ORDER_READY"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
