from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from app.adaptive_universe import ACTIVE_FILE, INJECTION_FILE
from app.api_budget_governor import can_check_symbols, record_checks, status as budget_status
from app.event_sources import collect_event_symbols
from app.storage import read_json, write_json
from app.universe_buckets import normalize_symbol, valid_nse_eq_symbol

IST = ZoneInfo("Asia/Kolkata")


def _now() -> datetime:
    return datetime.now(IST)


def _candidate_sources() -> dict[str, list[str]]:
    active = read_json(ACTIVE_FILE, {}) or {}
    rejected = read_json("partial_discovery_candidates.json", {}) or {}
    learning = read_json("learning_watchlist.json", {}) or {}
    out: dict[str, list[str]] = {
        "GAP_OR_ACTIVE_MOMENTUM": [normalize_symbol(s) for s in (active.get("symbols") or [])[:30]],
        "PREVIOUS_REJECTED_INTERESTING": [normalize_symbol(s) for s in (rejected.get("symbols") or [])[:20]] if isinstance(rejected, dict) else [],
        "LEARNING_URGENT": [],
    }
    rows = learning.get("symbols") if isinstance(learning, dict) else learning if isinstance(learning, list) else []
    for row in rows or []:
        symbol = normalize_symbol(row if isinstance(row, str) else row.get("symbol") if isinstance(row, dict) else "")
        if symbol:
            out["LEARNING_URGENT"].append(symbol)
    return out


def run_injection_once(cfg: Any | None = None, *, paper: bool = True) -> dict[str, Any]:
    if not paper:
        return {"status": "BLOCKED", "reason": "PAPER_ONLY_INJECTION_REQUIRED"}
    now = _now()
    if now.time().strftime("%H:%M") >= "14:45":
        return {"status": "SKIPPED", "reason": "INTRADAY_INJECTION_STOP_AFTER_IST", "injection_pool_count": 0}
    sources = _candidate_sources()
    event = collect_event_symbols(now.date().isoformat())
    sources["EVENT_OPTIONAL"] = [row["symbol"] for row in event.get("symbols", [])]
    ordered: list[tuple[str, str]] = []
    seen: set[str] = set()
    for reason, symbols in sources.items():
        for symbol in symbols:
            if valid_nse_eq_symbol(symbol) and symbol not in seen:
                ordered.append((symbol, reason))
                seen.add(symbol)
    planned = min(50, len(ordered))
    budget = can_check_symbols(planned, phase="INTRADAY_INJECTION", cfg=cfg)
    if not budget.get("allowed"):
        return {
            "status": "WAIT_RETRY",
            "reason": budget.get("reason"),
            "injection_pool_count": 0,
            "injection_symbols_checked": 0,
            "injection_budget_remaining": (budget.get("budget_remaining") or {}).get("intraday_injection_live_checks"),
            "injection_next_run_at": budget.get("next_allowed_request_time"),
            "event_source_status": event.get("event_source_status"),
        }
    checked = ordered[:planned]
    record_checks(len(checked), phase="INTRADAY_INJECTION", cfg=cfg)
    pool = [{"symbol": symbol, "reason": reason, "tradable": False, "requires_fresh_market_validation": True} for symbol, reason in checked]
    breakdown: dict[str, int] = {}
    for row in pool:
        breakdown[row["reason"]] = breakdown.get(row["reason"], 0) + 1
    payload = {
        "date": now.date().isoformat(),
        "created_at": now.isoformat(),
        "status": "WATCHLIST_INJECTION_POOL",
        "symbols": [row["symbol"] for row in pool],
        "pool": pool,
        "injection_pool_count": len(pool),
        "injection_symbols_checked": len(checked),
        "injection_reason_breakdown": breakdown,
        "injection_budget_remaining": (budget_status(cfg).get("budget_remaining") or {}).get("intraday_injection_live_checks"),
        "injection_next_run_at": (now + timedelta(seconds=600)).isoformat(),
        "event_injection_enabled": True,
        "event_source_status": event.get("event_source_status"),
        "event_symbols_count": event.get("event_symbols_count"),
        "event_symbols_used_count": breakdown.get("EVENT_OPTIONAL", 0),
        "event_source_unavailable_reason": event.get("event_source_unavailable_reason"),
        "policy": "WATCHLIST_ONLY_UNLESS_VALIDATED_AND_LOCK_POLICY_PERMITS",
    }
    write_json(INJECTION_FILE, payload)
    return payload

