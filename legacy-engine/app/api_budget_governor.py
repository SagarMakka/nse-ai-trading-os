from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from app.storage import read_json, write_json

BUDGET_FILE = "api_budget_governor.json"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _today() -> str:
    return _now().date().isoformat()


def budget_limits(cfg: Any | None = None) -> dict[str, int]:
    return {
        "morning_live_checks": int(getattr(cfg, "morning_active_universe_max_live_checks", 650) if cfg else 650),
        "intraday_injection_live_checks": int(getattr(cfg, "intraday_injection_max_live_checks_per_day", 300) if cfg else 300),
        "dhan_max_calls_per_minute": int(getattr(cfg, "dhan_max_calls_per_minute", 45) if cfg else 45),
        "retry_backoff_seconds": int(getattr(cfg, "provider_retry_backoff_seconds", 60) if cfg else 60),
    }


def load_budget(cfg: Any | None = None) -> dict[str, Any]:
    state = read_json(BUDGET_FILE, {}) or {}
    if not isinstance(state, dict) or state.get("date") != _today():
        state = {
            "date": _today(),
            "dhan_calls": [],
            "live_symbols_checked": 0,
            "morning_live_symbols_checked": 0,
            "intraday_injection_live_symbols_checked": 0,
            "ltp_calls": 0,
            "candle_calls": 0,
            "retries": 0,
            "cooldown_until": None,
        }
        write_json(BUDGET_FILE, state)
    else:
        state = _repair_morning_overdebit_if_proven(state, cfg)
    return state


def _repair_morning_overdebit_if_proven(state: dict[str, Any], cfg: Any | None = None) -> dict[str, Any]:
    """Repair the old pre-warmup debit bug only when runtime state proves zero checks ran."""
    limits = budget_limits(cfg)
    morning_limit = limits["morning_live_checks"]
    if int(state.get("morning_live_symbols_checked") or 0) < morning_limit:
        return state
    if state.get("morning_overdebit_repair_date") == _today():
        return state
    if state.get("cooldown_until"):
        return state

    active = read_json("active_universe_today.json", {}) or {}
    if not isinstance(active, dict) or active.get("date") != _today():
        return state
    breakdown = active.get("validation_breakdown") if isinstance(active.get("validation_breakdown"), dict) else {}
    warmup = active.get("active_universe_warmup") if isinstance(active.get("active_universe_warmup"), dict) else {}
    if int(active.get("live_symbols_checked_count") or 0) != 0:
        return state
    if int(breakdown.get("budget_blocked") or 0) <= 0:
        return state
    if str(warmup.get("status") or "").upper() != "SKIPPED":
        return state

    intraday = max(0, int(state.get("intraday_injection_live_symbols_checked") or 0))
    previous_morning = int(state.get("morning_live_symbols_checked") or 0)
    state["morning_live_symbols_checked"] = 0
    state["live_symbols_checked"] = intraday
    state["morning_overdebit_repair_date"] = _today()
    state["morning_overdebit_repaired_at"] = _now().isoformat()
    state["morning_overdebit_previous_count"] = previous_morning
    state["morning_overdebit_repair_reason"] = "ACTIVE_UNIVERSE_SKIPPED_WITH_ZERO_LIVE_CHECKS"
    write_json(BUDGET_FILE, state)
    return state


def _ignore_stale_cooldown(state: dict[str, Any]) -> bool:
    raw = state.get("cooldown_until")
    if not raw:
        return False
    try:
        ts = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
    except Exception:
        return False
    if ts <= _now() or ts.date().isoformat() < _today():
        state["cooldown_until"] = None
        state["stale_discovery_cooldown_ignored"] = True
        write_json(BUDGET_FILE, state)
        return True
    return False


def _recent_calls(state: dict[str, Any]) -> list[str]:
    cutoff = _now() - timedelta(seconds=60)
    calls = []
    for raw in state.get("dhan_calls") or []:
        try:
            ts = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
            if ts.tzinfo is None:
                ts = ts.replace(tzinfo=timezone.utc)
            if ts >= cutoff:
                calls.append(ts.isoformat())
        except Exception:
            continue
    return calls


def can_check_symbols(count: int, *, phase: str, cfg: Any | None = None) -> dict[str, Any]:
    state = load_budget(cfg)
    limits = budget_limits(cfg)
    recent = _recent_calls(state)
    now = _now()
    cooldown_until = state.get("cooldown_until")
    stale_ignored = _ignore_stale_cooldown(state)
    cooldown_until = state.get("cooldown_until")
    if cooldown_until:
        try:
            until = datetime.fromisoformat(str(cooldown_until).replace("Z", "+00:00"))
            if until.tzinfo is None:
                until = until.replace(tzinfo=timezone.utc)
            if until > now:
                return status(cfg) | {"allowed": False, "reason": "API_BUDGET_COOLDOWN_ACTIVE", "stale_discovery_cooldown_ignored": stale_ignored}
        except Exception:
            pass
    if len(recent) >= limits["dhan_max_calls_per_minute"]:
        next_allowed = now + timedelta(seconds=limits["retry_backoff_seconds"])
        state["cooldown_until"] = next_allowed.isoformat()
        state["dhan_calls"] = recent
        write_json(BUDGET_FILE, state)
        return status(cfg) | {"allowed": False, "reason": "DHAN_MAX_CALLS_PER_MINUTE_EXHAUSTED", "stale_discovery_cooldown_ignored": stale_ignored}
    phase_key = "intraday_injection_live_symbols_checked" if phase == "INTRADAY_INJECTION" else "morning_live_symbols_checked"
    max_allowed = limits["intraday_injection_live_checks"] if phase == "INTRADAY_INJECTION" else limits["morning_live_checks"]
    remaining = max(0, max_allowed - int(state.get(phase_key) or 0))
    return status(cfg) | {"allowed": count <= remaining, "reason": None if count <= remaining else "LIVE_SYMBOL_CHECK_BUDGET_EXHAUSTED", "phase_remaining": remaining, "stale_discovery_cooldown_ignored": stale_ignored}


def record_checks(count: int, *, phase: str, ltp_calls: int = 1, candle_calls: int = 0, cfg: Any | None = None) -> dict[str, Any]:
    state = load_budget(cfg)
    state["dhan_calls"] = _recent_calls(state) + [_now().isoformat()]
    state["live_symbols_checked"] = int(state.get("live_symbols_checked") or 0) + max(0, int(count))
    key = "intraday_injection_live_symbols_checked" if phase == "INTRADAY_INJECTION" else "morning_live_symbols_checked"
    state[key] = int(state.get(key) or 0) + max(0, int(count))
    state["ltp_calls"] = int(state.get("ltp_calls") or 0) + max(0, int(ltp_calls))
    state["candle_calls"] = int(state.get("candle_calls") or 0) + max(0, int(candle_calls))
    write_json(BUDGET_FILE, state)
    return status(cfg)


def status(cfg: Any | None = None) -> dict[str, Any]:
    state = load_budget(cfg)
    stale_ignored = _ignore_stale_cooldown(state)
    limits = budget_limits(cfg)
    recent = _recent_calls(state)
    next_allowed = state.get("cooldown_until")
    budget_remaining = {
        "morning_live_checks": max(0, limits["morning_live_checks"] - int(state.get("morning_live_symbols_checked") or 0)),
        "intraday_injection_live_checks": max(0, limits["intraday_injection_live_checks"] - int(state.get("intraday_injection_live_symbols_checked") or 0)),
        "calls_this_minute": max(0, limits["dhan_max_calls_per_minute"] - len(recent)),
    }
    return {
        "api_budget_status": "COOLDOWN" if next_allowed else "AVAILABLE",
        "live_symbols_checked_count": int(state.get("live_symbols_checked") or 0),
        "candle_calls": int(state.get("candle_calls") or 0),
        "ltp_calls": int(state.get("ltp_calls") or 0),
        "retries": int(state.get("retries") or 0),
        "budget_remaining": budget_remaining,
        "next_allowed_request_time": next_allowed,
        "cooldown_active": bool(next_allowed),
        "stale_discovery_cooldown_ignored": bool(stale_ignored or state.get("stale_discovery_cooldown_ignored")),
        "dhan_calls_per_minute_used": len(recent),
        "dhan_max_calls_per_minute": limits["dhan_max_calls_per_minute"],
    }
