from __future__ import annotations

import os
import time
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from app import storage
from app.candidate_normalizer import candidate_symbol, normalize_candidates
from app.candidate_normalizer import INCOMPLETE_DATA_REASON
from app.config import load_config
from app.dhan_market_data import get_dhan_ltp_snapshot
from app.storage import read_json, write_json
from app.universe_buckets import normalize_symbol, valid_nse_eq_symbol
from app.universe_scanner import (
    SCAN_CANDIDATES_FILE,
    SCAN_SNAPSHOT_FILE,
    _candle_metrics,
    _ltp_context,
    _master_universe,
    _recent_candles,
    scan_universe,
)
from app.strategy_candle_data import load_strategy_candle_cache

DISCOVERY_FILE = "market_open_discovery.json"
FINAL_30_FILE = "final_30_candidates.json"
FINAL_30_TODAY_FILE = "final_30_today.json"
PARTIAL_DISCOVERY_FILE = "partial_discovery_candidates.json"
PROGRESS_FILE = "market_open_discovery_progress.json"
FINAL_COUNT = 30
IST = ZoneInfo("Asia/Kolkata")

FULL_SOURCE = "FULL_UNIVERSE_DISCOVERY"
ADAPTIVE_SOURCE = "ADAPTIVE_UNIVERSE"
PARTIAL_SOURCE = "PARTIAL_DISCOVERY_30_READY"
FALLBACK_SOURCE = "FALLBACK_BATCH_SCAN"
PREVIOUS_HEALTHY_SOURCE = "PREVIOUS_HEALTHY_FINAL30"
INSUFFICIENT_SOURCE = "INSUFFICIENT_DISCOVERY_BLOCK_NEW_ORDERS"
HEALTHY_SOURCES = {FULL_SOURCE, PARTIAL_SOURCE, FALLBACK_SOURCE, PREVIOUS_HEALTHY_SOURCE}
LOCKABLE_SOURCES = {FULL_SOURCE, PREVIOUS_HEALTHY_SOURCE, ADAPTIVE_SOURCE}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _today() -> str:
    return datetime.now(IST).date().isoformat()


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        if value in {None, ""}:
            return default
        return float(value)
    except Exception:
        return default


def _parse_ts(raw: Any) -> datetime | None:
    try:
        ts = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        return ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)
    except Exception:
        return None


def _stale_for_today(ts: datetime | None) -> bool:
    if not ts:
        return False
    return ts.astimezone(IST).date().isoformat() < _today()


def _chunk_size(cfg: Any) -> int:
    raw = getattr(cfg, "nse_discovery_chunk_size", None) or os.getenv("NSE_DISCOVERY_CHUNK_SIZE") or 50
    return max(1, min(50, int(raw)))


def _max_chunks(cfg: Any) -> int:
    raw = getattr(cfg, "nse_discovery_max_chunks", None) or os.getenv("NSE_DISCOVERY_MAX_CHUNKS") or 1000
    return max(1, int(raw))


def _progress_percent(scanned: int, total: int) -> float:
    return round((scanned / total * 100.0), 2) if total else 0.0



def _candidate_symbols(payload: dict[str, Any]) -> list[str]:
    rows = normalize_candidates(payload.get("candidates") or payload.get("symbols") or payload.get("final_30_symbols"))
    symbols: list[str] = []
    seen: set[str] = set()
    for row in rows:
        symbol = normalize_symbol(row.get("symbol") if isinstance(row, dict) else row)
        if symbol and symbol not in seen:
            symbols.append(symbol)
            seen.add(symbol)
    return symbols


def _invalid_final30_symbols(symbols: list[str]) -> list[str]:
    return [symbol for symbol in symbols if not valid_nse_eq_symbol(symbol)]


def _is_healthy_final30(payload: dict[str, Any]) -> bool:
    if not isinstance(payload, dict):
        return False
    symbols = _candidate_symbols(payload)
    source = str(payload.get("final_30_source") or payload.get("source") or "")
    return len(symbols) >= FINAL_COUNT and not _invalid_final30_symbols(symbols) and source in HEALTHY_SOURCES


def _is_lockable_final30(payload: dict[str, Any]) -> bool:
    if not isinstance(payload, dict):
        return False
    symbols = _candidate_symbols(payload)
    source = str(payload.get("final_30_source") or payload.get("source") or "")
    operator_approved = bool(payload.get("operator_approved_fallback") or payload.get("operator_approved"))
    full_discovery = source == FULL_SOURCE and bool(payload.get("discovery_complete"))
    adaptive = source == ADAPTIVE_SOURCE
    approved_fallback = source == PREVIOUS_HEALTHY_SOURCE and operator_approved
    provider_status = str(payload.get("provider_status") or "").upper()
    provider_readiness = str(payload.get("provider_readiness_state") or "").upper()
    cache_only = provider_status in {"CACHE_FALLBACK", "STALE_CACHE"} or provider_readiness in {"PROVIDER_CACHE_ONLY", "PROVIDER_STALE_CACHE_ONLY", "PROVIDER_AUTH_FAILED", "PROVIDER_FAILED", "PROVIDER_RATE_LIMITED"}
    freshness = payload.get("freshness_summary") if isinstance(payload.get("freshness_summary"), dict) else {}
    validation = payload.get("validation_summary") if isinstance(payload.get("validation_summary"), dict) else {}
    adaptive_fresh = bool(
        adaptive
        and payload.get("date") == _today()
        and not bool(freshness.get("cache_only"))
        and not bool(payload.get("cache_fallback_tradable"))
        and bool(freshness.get("current_day_fresh_validation") or validation.get("current_day_fresh_validation") or payload.get("current_day_fresh_validation"))
    )
    if cache_only:
        return False
    if _invalid_final30_symbols(symbols):
        return False
    if adaptive:
        status = str(payload.get("status") or payload.get("progressive_lock_status") or "").upper()
        count_ok = (
            status in {"FINAL30_LOCKED", "LOCKED"}
            and len(symbols) == FINAL_COUNT
        )
        return adaptive_fresh and count_ok and len(set(symbols)) == len(symbols)
    return len(symbols) == FINAL_COUNT and len(set(symbols)) == FINAL_COUNT and source not in {INSUFFICIENT_SOURCE, ""} and (full_discovery or approved_fallback)


def _lock_file_for_date(date: str | None = None) -> str:
    return f"final_30_locked_{date or _today()}.json"


def _lock_payload_from_final(payload: dict[str, Any], *, date: str | None = None) -> dict[str, Any]:
    candidates = normalize_candidates(payload.get("candidates") or payload.get("symbols") or payload.get("final_30_symbols"))
    symbols = _candidate_symbols({**payload, "candidates": candidates})[:FINAL_COUNT]
    invalid_symbols = _invalid_final30_symbols(symbols)
    source = str(payload.get("final_30_source") or payload.get("source") or "")
    locked = _is_lockable_final30({**payload, "symbols": symbols, "candidates": candidates[:FINAL_COUNT]})
    return {
        "date": date or _today(),
        "created_at": payload.get("timestamp") or payload.get("generated_at") or _now(),
        "generated_at": payload.get("timestamp") or payload.get("generated_at") or _now(),
        "locked_at": _now(),
        "last_updated_at": _now(),
        "source": source,
        "final_30_source": source,
        "discovery_complete": bool(payload.get("discovery_complete")),
        "universe_count": payload.get("total_universe_count") or payload.get("universe_count"),
        "total_universe_count": payload.get("total_universe_count"),
        "discovery_scanned_count": payload.get("symbols_scanned") or payload.get("discovery_scanned_count"),
        "symbols_scanned": payload.get("symbols_scanned"),
        "discovery_progress_percent": payload.get("discovery_progress_percent"),
        "provider_status": payload.get("provider_status"),
        "provider_readiness_state": payload.get("provider_readiness_state"),
        "fresh_ltp_count": payload.get("fresh_ltp_count"),
        "missing_ltp_count": payload.get("missing_ltp_count"),
        "stale_ltp_count": payload.get("stale_ltp_count"),
        "fresh_candle_count": payload.get("fresh_candle_count"),
        "stale_candle_count": payload.get("stale_candle_count"),
        "dhan_budget_status": payload.get("dhan_budget_status"),
        "final_30_count": len(symbols),
        "final_30_symbols": symbols,
        "symbols": symbols,
        "candidates": candidates[:FINAL_COUNT],
        "health": "HEALTHY" if locked else "BLOCK_NEW_ORDERS",
        "status": "LOCKED" if locked else "BLOCK_NEW_ORDERS",
        "final_30_health": "HEALTHY" if locked else "BLOCK_NEW_ORDERS",
        "selection_reason": "Top 30 by adjusted scanner score after learning penalties" if locked else "Insufficient healthy discovery candidates",
        "scoring_summary": {
            "candidate_pool_count": payload.get("candidate_pool_count"),
            "rank_key": "adjusted_scanner_score, scanner_score",
            "learning_adjustments_applied": True,
        },
        "full_universe_discovery_ran_this_cycle": False,
        "runtime_scan_symbols_count": len(symbols) if len(symbols) == FINAL_COUNT else 0,
        "paper_only_safety": {
            "LIVE_NOT_ALLOWED": True,
            "live_order_enabled": False,
            "allow_live_trading": False,
            "paper_auto_approval": "STOPPED",
            "real_broker_order_path_called": False,
        },
    }


def _with_current_day_next_allowed(payload: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(payload, dict):
        return payload
    ts = _parse_ts(payload.get("next_allowed_request_time"))
    if _stale_for_today(ts):
        out = {**payload, "next_allowed_request_time": None, "stale_discovery_cooldown_ignored": True}
        if str(out.get("next_discovery_action") or "").startswith("RESUME_AFTER"):
            out["next_discovery_action"] = "RUN_CURRENT_DAY_VALIDATION"
        return out
    return payload


def final_30_lock_payload(date: str | None = None) -> dict[str, Any]:
    today = date or _today()
    try:
        from app.final30_truth import legacy_lock_from_truth, reconcile_final30_truth

        truth = reconcile_final30_truth(repair=False, trading_date=today)
        if isinstance(truth, dict) and truth.get("lock_status") == "LOCKED":
            legacy_base = read_json(FINAL_30_TODAY_FILE, {}) or {}
            if not isinstance(legacy_base, dict) or legacy_base.get("date") != today:
                legacy_base = read_json(_lock_file_for_date(today), {}) or {}
            return _with_current_day_next_allowed(
                legacy_lock_from_truth(truth, base=legacy_base if isinstance(legacy_base, dict) else {})
            )
    except Exception:
        pass
    payload = read_json(FINAL_30_TODAY_FILE, {}) or {}
    if isinstance(payload, dict) and payload.get("date") == today:
        return _with_current_day_next_allowed(payload)
    dated = read_json(_lock_file_for_date(today), {}) or {}
    return _with_current_day_next_allowed(dated) if isinstance(dated, dict) else {}


def final_30_lock_status(date: str | None = None) -> dict[str, Any]:
    today = date or _today()
    payload = final_30_lock_payload(today)
    if not payload:
        return {
            "date": today,
            "final_30_lock_status": "MISSING",
            "status": "MISSING",
            "final_30_count": 0,
            "final_30_symbols": [],
            "full_universe_discovery_ran_this_cycle": False,
            "runtime_scan_symbols_count": 0,
            "block_new_orders": True,
            "reason": "INSUFFICIENT_MORNING_DISCOVERY_BLOCK_NEW_ORDERS",
        }
    symbols = _candidate_symbols(payload)
    invalid_symbols = _invalid_final30_symbols(symbols)
    source = str(payload.get("final_30_source") or payload.get("source") or "")
    status = "LOCKED" if payload.get("date") == today and not invalid_symbols and _is_lockable_final30({**payload, "symbols": symbols}) else "BLOCK_NEW_ORDERS"
    if payload.get("date") != today:
        status = "STALE"
    return {
        **payload,
        "date": today,
        "final_30_lock_status": status,
        "status": status,
        "final_30_source": source,
        "source": source,
        "final_30_count": len(symbols),
        "final_30_symbols": symbols,
        "symbols": symbols,
        "health": "HEALTHY" if status == "LOCKED" else "BLOCK_NEW_ORDERS",
        "final_30_health": "HEALTHY" if status == "LOCKED" else "BLOCK_NEW_ORDERS",
        "full_universe_discovery_ran_this_cycle": False,
        "runtime_scan_symbols_count": len(symbols) if status == "LOCKED" else 0,
        "block_new_orders": status != "LOCKED",
        "reason": None if status == "LOCKED" else "INSUFFICIENT_MORNING_DISCOVERY_BLOCK_NEW_ORDERS",
    }


def lock_final_30_for_today(payload: dict[str, Any] | None = None, *, date: str | None = None) -> dict[str, Any]:

    # R20_1_SAME_DAY_FINAL30_IMMUTABILITY
    # A healthy same-day full lock owns membership for the rest of the day.
    # A later valid discovery payload may not replace that membership.
    # An explicitly non-lockable payload must still retain its fail-closed
    # BLOCK_NEW_ORDERS semantics; provider/readiness degradation is separate
    # from Final30 membership ownership.
    target_date = date or _today()
    incoming_payload = payload if isinstance(payload, dict) else None
    existing_lock = final_30_lock_status(target_date)
    existing_symbols = (
        existing_lock.get("final_30_symbols")
        or existing_lock.get("symbols")
        or []
    )
    incoming_lockable = (
        incoming_payload is None
        or _is_lockable_final30(incoming_payload)
    )

    if (
        incoming_lockable
        and str(existing_lock.get("date") or "") == str(target_date)
        and str(existing_lock.get("final_30_lock_status") or "").upper() == "LOCKED"
        and len(existing_symbols) == FINAL_COUNT
    ):
        return existing_lock

    payload = payload or final_30_payload(ignore_lock=True)
    lock = _lock_payload_from_final(payload, date=date)
    from app.final30_mutation_service import commit_final30_lock_payload

    commit_final30_lock_payload(
        lock,
        source_name="universe_discovery.lock_final_30_for_today",
        write_legacy=True,
        mutation_reason="UNIVERSE_DISCOVERY_LOCK",
    )
    return lock


def ensure_final_30_lock(cfg: Any | None = None, paper: bool = True, *, run_if_missing: bool = True) -> dict[str, Any]:
    status = final_30_lock_status()
    if status.get("final_30_lock_status") == "LOCKED":
        return {**status, "discovery_ran": False}
    if not run_if_missing:
        return {**status, "discovery_ran": False}
    out = run_discovery(cfg, paper=paper, reset=False)
    final_payload = final_30_payload(ignore_lock=True)
    if _is_lockable_final30(final_payload):
        lock = lock_final_30_for_today(final_payload)
        return {**final_30_lock_status(), "lock": lock, "discovery_ran": True, "discovery_result": out}
    return {
        **final_30_lock_status(),
        "discovery_ran": True,
        "discovery_result": out,
        "reason": "INSUFFICIENT_MORNING_DISCOVERY_BLOCK_NEW_ORDERS",
    }


def morning_discovery_orchestration(
    cfg: Any | None = None,
    paper: bool = True,
    *,
    timeout_seconds: int | None = None,
    sleep_cap_seconds: int | None = None,
) -> dict[str, Any]:
    cfg = cfg or load_config()
    timeout = int(timeout_seconds if timeout_seconds is not None else os.getenv("NSE_MORNING_DISCOVERY_TIMEOUT_SECONDS", "300"))
    sleep_cap = int(sleep_cap_seconds if sleep_cap_seconds is not None else os.getenv("NSE_MORNING_DISCOVERY_SLEEP_CAP_SECONDS", "30"))
    started = time.monotonic()
    attempts = 0
    last: dict[str, Any] = final_30_lock_status()
    if last.get("final_30_lock_status") == "LOCKED":
        return {"status": "LOCKED", "attempts": 0, "lock": last, "discovery_ran": False, "next_action": "START_PAPER_SESSION"}

    while time.monotonic() - started <= max(0, timeout):
        attempts += 1
        last = resume_discovery(cfg, paper=paper)
        final_payload = final_30_payload(ignore_lock=True)
        if _is_lockable_final30(final_payload):
            lock = lock_final_30_for_today(final_payload)
            return {
                "status": "LOCKED",
                "attempts": attempts,
                "lock": final_30_lock_status(),
                "discovery_result": last,
                "discovery_ran": True,
                "next_action": "START_PAPER_SESSION",
            }
        provider_status = str(last.get("provider_status") or "").upper()
        if provider_status in {"DHAN_TOKEN_UNAUTHORIZED", "RATE_LIMITED"}:
            break
        next_allowed = _parse_ts(last.get("next_allowed_request_time"))
        if not next_allowed:
            continue
        wait = (next_allowed - datetime.now(timezone.utc)).total_seconds()
        remaining = timeout - (time.monotonic() - started)
        if wait <= 0:
            continue
        if remaining <= 0 or wait > remaining:
            break
        time.sleep(min(max(0.0, wait), max(0, sleep_cap)))

    lock = final_30_lock_status()
    progress = discovery_progress()
    discovery_state = read_json(DISCOVERY_FILE, {}) or {}
    return {
        "status": "BLOCK_NEW_ORDERS",
        "attempts": attempts,
        "lock": lock,
        "discovery_result": last,
        "discovery_ran": attempts > 0,
        "next_action": "RUN nse-market-open-validation --paper --hydrate-and-validate",
        "reason": "INSUFFICIENT_MORNING_DISCOVERY_BLOCK_NEW_ORDERS",
        "total_universe_count": discovery_state.get("total_universe_count") or progress.get("total_universe_count"),
        "symbols_scanned": discovery_state.get("symbols_scanned") or progress.get("scanned_symbols_count"),
        "discovery_progress_percent": discovery_state.get("discovery_progress_percent") or progress.get("discovery_progress_percent"),
        "candidate_pool_count": discovery_state.get("candidate_pool_count") or progress.get("partial_candidate_count"),
        "provider_status": discovery_state.get("provider_status") or last.get("provider_status"),
        "dhan_budget_status": discovery_state.get("dhan_budget_status") or last.get("dhan_budget_status"),
        "next_allowed_request_time": discovery_state.get("next_allowed_request_time") or last.get("next_allowed_request_time"),
    }


def _top30_source(discovery_complete: bool, candidate_count: int, previous: dict[str, Any]) -> str:
    if discovery_complete and candidate_count >= FINAL_COUNT:
        return FULL_SOURCE
    if not discovery_complete and candidate_count >= FINAL_COUNT:
        return PARTIAL_SOURCE
    if _is_healthy_final30(previous):
        return PREVIOUS_HEALTHY_SOURCE
    return INSUFFICIENT_SOURCE


def _learning_adjustments() -> dict[str, dict[str, Any]]:
    scorecard = read_json("learning_symbol_strategy_scorecard.json", {}) or {}
    pairs = scorecard.get("pairs") if isinstance(scorecard, dict) else []
    out: dict[str, dict[str, Any]] = {}
    if not isinstance(pairs, list):
        return out
    for row in pairs:
        if not isinstance(row, dict):
            continue
        symbol = str(row.get("symbol") or "").upper()
        if not symbol:
            continue
        current = out.setdefault(symbol, {"penalty": 0.0, "lockout": False, "cooldown": False, "reasons": []})
        if row.get("active_lockout"):
            current["lockout"] = True
            current["penalty"] += 1000.0
            current["reasons"].append("LEARNING_LOCKOUT")
        if row.get("active_cooldown"):
            current["cooldown"] = True
            current["penalty"] += 25.0
            current["reasons"].append("LEARNING_COOLDOWN")
        current["penalty"] += abs(_safe_float(row.get("adaptive_score_adjustment"), 0.0))
    return out


def _budget_status(provider_status: dict[str, Any], provider_state: dict[str, Any]) -> dict[str, Any]:
    cooldown_until = provider_status.get("cooldown_until") or provider_state.get("cooldown_until")
    cooldown_ts = _parse_ts(cooldown_until)
    stale_ignored = _stale_for_today(cooldown_ts)
    next_allowed = None if stale_ignored else cooldown_until
    last_request = _parse_ts(provider_state.get("last_dhan_request_at"))
    if not next_allowed and last_request and not _stale_for_today(last_request):
        next_allowed = (last_request + timedelta(seconds=int(os.getenv("DHAN_LTP_MIN_REFRESH_INTERVAL_SECONDS", "45")))).isoformat()
    status = "AVAILABLE"
    reason = provider_status.get("provider_failure_reason") or provider_status.get("provider_block_reason") or provider_state.get("provider_block_reason")
    if provider_status.get("cooldown_active") or reason in {"PROVIDER_COOLDOWN_ACTIVE", "DHAN_ANTI_SPAM_GUARD_ACTIVE"}:
        status = "COOLDOWN_ACTIVE" if reason == "PROVIDER_COOLDOWN_ACTIVE" else "MIN_REFRESH_INTERVAL_ACTIVE"
    elif str(provider_status.get("provider_status") or "").upper() in {"RATE_LIMITED", "STALE_CACHE", "DHAN_TOKEN_UNAUTHORIZED", "PROVIDER_ERROR"}:
        status = str(provider_status.get("provider_status")).upper()
    return {
        "dhan_budget_status": status,
        "provider_block_reason": reason,
        "next_allowed_request_time": next_allowed,
        "stale_discovery_cooldown_ignored": stale_ignored,
        "request_count_current_minute": provider_state.get("request_count_current_minute", 0),
        "request_count_current_day": provider_state.get("request_count_current_day", 0),
    }


def _score_symbol(
    row: dict[str, Any],
    ctx: dict[str, Any],
    cfg: Any,
    learning: dict[str, dict[str, Any]],
    candle_cache: dict[str, Any] | None = None,
) -> tuple[dict[str, Any] | None, str | None]:
    symbol = str(row.get("symbol") or "").upper()
    price = _safe_float(ctx.get("ltp"), 0.0)
    if price <= 0:
        return None, "MISSING_LTP"
    if not ctx.get("fresh"):
        return None, "STALE_LTP"
    min_price = _safe_float(getattr(cfg, "nse_scanner_min_price", 50), 50.0)
    max_price = _safe_float(getattr(cfg, "nse_scanner_max_price", 5000), 5000.0)
    if price < min_price or price > max_price:
        return None, "PRICE_OUT_OF_RANGE"

    candles = _recent_candles(
        symbol,
        cache=candle_cache,
        interval=getattr(cfg, "candle_interval", None) or "5minute",
    )
    metrics = _candle_metrics(candles)
    min_candles = int(getattr(cfg, "nse_scanner_min_candle_count", 3) or 3)
    min_atr = _safe_float(getattr(cfg, "nse_scanner_min_atr_pct", 0.25), 0.25)
    if metrics["candle_count"] < min_candles:
        return None, "CANDLES_MISSING"
    if metrics["atr_pct"] < min_atr:
        return None, "LOW_INTRADAY_VOLATILITY"

    liquidity_value = ctx.get("turnover") if ctx.get("turnover") is not None else row.get("static_turnover")
    min_turnover = _safe_float(getattr(cfg, "nse_scanner_min_turnover", 1000000), 1000000.0)
    if liquidity_value in {None, ""}:
        volume = _safe_float(ctx.get("volume") or row.get("volume"), 0.0)
        spread_pct = _safe_float(ctx.get("spread_pct"), -1.0)
        if volume <= 0 or spread_pct < 0:
            return None, "LIQUIDITY_EVIDENCE_UNKNOWN"
        liquidity_value = volume * price
    if not isinstance(liquidity_value, (int, float)) or isinstance(liquidity_value, bool):
        return None, "INVALID_LIQUIDITY_TYPE"
    if _safe_float(liquidity_value) <= 0:
        return None, "INVALID_TURNOVER"
    if _safe_float(liquidity_value) < min_turnover:
        return None, "LOW_TURNOVER"

    liquidity_score = min(100.0, _safe_float(liquidity_value, min_turnover) / max(1.0, min_turnover) * 20.0)
    volatility_score = min(40.0, metrics["atr_pct"] * 8.0)
    trend_score = min(30.0, abs(metrics["trend_change_pct"]) * 10.0)
    volume_score = min(20.0, metrics["volume_spike"] * 5.0)
    freshness_score = 10.0
    scanner_score = liquidity_score + volatility_score + trend_score + volume_score + freshness_score
    adj = learning.get(symbol, {})
    if adj.get("lockout"):
        return None, "LEARNING_LOCKOUT"
    adjusted = scanner_score - _safe_float(adj.get("penalty"), 0.0)
    return (
        {
            **row,
            **ctx,
            **metrics,
            "scanner_score": round(scanner_score, 4),
            "adjusted_scanner_score": round(adjusted, 4),
            "data_freshness_score": freshness_score,
            "liquidity_score": round(liquidity_score, 4),
            "learning_penalty": round(_safe_float(adj.get("penalty"), 0.0), 4),
            "learning_reasons": adj.get("reasons", []),
            "final_30_source": None,
        },
        None,
    )


def _merge_candidates(existing: list[dict[str, Any]], incoming: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_symbol = {str(row.get("symbol") or "").upper(): row for row in existing if isinstance(row, dict) and row.get("symbol")}
    for row in incoming:
        symbol = str(row.get("symbol") or "").upper()
        if not symbol:
            continue
        prev = by_symbol.get(symbol)
        if not prev or _safe_float(row.get("adjusted_scanner_score")) > _safe_float(prev.get("adjusted_scanner_score")):
            by_symbol[symbol] = row
    return list(by_symbol.values())


def _select_final(candidates: list[dict[str, Any]], source: str, count: int = FINAL_COUNT) -> list[dict[str, Any]]:
    selected = sorted(candidates, key=lambda r: (_safe_float(r.get("adjusted_scanner_score")), _safe_float(r.get("scanner_score"))), reverse=True)[:count]
    return [{**row, "rank": idx + 1, "final_30_source": source} for idx, row in enumerate(selected)]


def _final_health(source: str, count: int) -> str:
    if source == INSUFFICIENT_SOURCE:
        return "BLOCK_NEW_ORDERS"
    if count >= FINAL_COUNT and source in HEALTHY_SOURCES:
        return "HEALTHY"
    return "WEAK_PARTIAL"


def _fallback_batch_candidates(cfg: Any, universe_symbols: list[str] | None = None, fill_placeholders: bool = False, include_rejected: bool = False) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    scan = scan_universe(cfg, cache_only=True)
    rows = normalize_candidates(scan.get("candidates") or scan.get("selected_candidates"))
    if include_rejected and len(rows) < FINAL_COUNT:
        rows = _merge_candidates(rows, normalize_candidates(scan.get("best_rejected_candidates")))
    if fill_placeholders and len(rows) < FINAL_COUNT:
        existing_symbols = {symbol for symbol in (candidate_symbol(row) for row in rows) if symbol}
        for symbol in (universe_symbols or [])[:FINAL_COUNT]:
            if symbol in existing_symbols:
                continue
            rows.append({"symbol": symbol, "skip_reason": INCOMPLETE_DATA_REASON, "scanner_score": 0.0, "adjusted_scanner_score": 0.0})
            existing_symbols.add(symbol)
            if len(existing_symbols) >= FINAL_COUNT:
                break
    return _select_final(rows, FALLBACK_SOURCE), scan


def _progress_payload(summary: dict[str, Any]) -> dict[str, Any]:
    total = int(summary.get("total_universe_count") or 0)
    scanned = int(summary.get("symbols_scanned") or 0)
    chunk_size = max(1, int(summary.get("chunk_size") or 1))
    remaining = max(0, total - scanned)
    return {
        "timestamp": summary["timestamp"],
        "total_universe_count": total,
        "scanned_symbols_count": scanned,
        "next_start_index": min(total, scanned),
        "chunks_completed": int(summary.get("chunks_completed") or summary.get("chunks_attempted") or 0),
        "chunks_remaining": (remaining + chunk_size - 1) // chunk_size,
        "discovery_complete": bool(summary.get("discovery_complete")),
        "fresh_ltp_count": int(summary.get("fresh_ltp_count") or 0),
        "missing_ltp_count": int(summary.get("missing_ltp_count") or 0),
        "partial_candidate_count": int(summary.get("candidate_pool_count") or 0),
        "last_provider_status": summary.get("provider_status"),
        "next_allowed_request_time": summary.get("next_allowed_request_time"),
        "discovery_progress_percent": _progress_percent(scanned, total),
    }


def _write_outputs(summary: dict[str, Any], final_candidates: list[dict[str, Any]], *, write_final: bool = True) -> dict[str, Any]:
    symbols = [str(row.get("symbol")) for row in final_candidates if row.get("symbol")]
    final_payload = {
        "timestamp": summary["timestamp"],
        "source": summary["final_30_source"],
        "final_30_source": summary["final_30_source"],
        "discovery_complete": summary["discovery_complete"],
        "total_universe_count": summary["total_universe_count"],
        "symbols_scanned": summary["symbols_scanned"],
        "final_30_count": len(final_candidates),
        "final_30_health": summary.get("final_30_health") or _final_health(str(summary.get("final_30_source")), len(final_candidates)),
        "discovery_progress_percent": summary.get("discovery_progress_percent"),
        "candidate_pool_count": summary.get("candidate_pool_count"),
        "next_discovery_action": summary.get("next_discovery_action"),
        "symbols": symbols,
        "candidates": final_candidates,
        "provider_status": summary.get("provider_status"),
        "provider_readiness_state": summary.get("provider_readiness_state"),
        "fresh_ltp_count": summary.get("fresh_ltp_count"),
        "missing_ltp_count": summary.get("missing_ltp_count"),
        "stale_ltp_count": summary.get("stale_ltp_count"),
        "fresh_candle_count": summary.get("fresh_candle_count"),
        "stale_candle_count": summary.get("stale_candle_count"),
        "dhan_budget_status": summary.get("dhan_budget_status"),
        "next_allowed_request_time": summary.get("next_allowed_request_time"),
    }
    snapshot = {
        "timestamp": summary["timestamp"],
        "scanner_enabled": True,
        "source": summary["final_30_source"],
        "final_30_source": summary["final_30_source"],
        "universe_count": summary["total_universe_count"],
        "discovery_scanned_count": summary["symbols_scanned"],
        "discovery_complete": summary["discovery_complete"],
        "discovery_progress_percent": summary.get("discovery_progress_percent"),
        "candidate_pool_count": summary.get("candidate_pool_count"),
        "final_30_count": len(final_candidates),
        "final_30_health": final_payload["final_30_health"],
        "final_30_symbols": symbols,
        "next_discovery_action": summary.get("next_discovery_action"),
        "scanned_count": summary["fresh_ltp_count"],
        "selected_candidates_count": len(final_candidates),
        "selected_candidates": symbols,
        "provider_status": summary.get("provider_status"),
        "provider_readiness_state": summary.get("provider_readiness_state"),
        "dhan_budget_status": summary.get("dhan_budget_status"),
        "next_allowed_request_time": summary.get("next_allowed_request_time"),
        "fresh_ltp_count": summary["fresh_ltp_count"],
        "missing_ltp_count": summary["missing_ltp_count"],
        "top_rejection_reasons": summary.get("top_rejection_reasons"),
        "discovery": summary,
    }
    write_json(DISCOVERY_FILE, summary)
    write_json(PROGRESS_FILE, _progress_payload(summary))
    if write_final:
        write_json(FINAL_30_FILE, final_payload)
        if _is_lockable_final30(final_payload):
            lock_final_30_for_today(final_payload)
    write_json(SCAN_SNAPSHOT_FILE, snapshot)
    write_json(SCAN_CANDIDATES_FILE, {"timestamp": summary["timestamp"], "symbols": symbols, "candidates": final_candidates})
    return final_payload


def _next_action(summary: dict[str, Any]) -> str:
    if summary.get("discovery_complete"):
        return "DISCOVERY_COMPLETE"
    if summary.get("next_allowed_request_time"):
        return f"RESUME_AFTER {summary.get('next_allowed_request_time')}"
    return "RUN nse-market-open-validation --paper --hydrate-and-validate"


def run_discovery(cfg: Any | None = None, paper: bool = True, *, reset: bool = False, max_chunks: int | None = None) -> dict[str, Any]:
    cfg = cfg or load_config()
    if paper and (str(getattr(cfg, "trading_mode", "PAPER")).upper() != "PAPER" or bool(getattr(cfg, "allow_live_trading", False)) or bool(getattr(cfg, "dhan_live_order_enabled", False))):
        return {"status": "NO_TRADE", "reason": "PAPER_ONLY_DISCOVERY_REQUIRED"}

    universe = _master_universe()
    symbols = [row["symbol"] for row in universe]
    existing = {} if reset else (read_json(DISCOVERY_FILE, {}) or {})
    previous_final = read_json(FINAL_30_FILE, {}) or {}
    previous_candidates = existing.get("candidate_pool") if isinstance(existing, dict) else []
    if not isinstance(previous_candidates, list):
        previous_candidates = []
    candidate_pool = [row for row in previous_candidates if isinstance(row, dict)]
    scanned_symbols = set(existing.get("scanned_symbols") or []) if isinstance(existing, dict) else set()
    progress = {} if reset else (read_json(PROGRESS_FILE, {}) or {})
    start_index = int(progress.get("next_start_index") or 0) if isinstance(progress, dict) else 0
    learning = _learning_adjustments()
    chunk = _chunk_size(cfg)
    chunk_limit = max_chunks if max_chunks is not None else _max_chunks(cfg)
    chunks_attempted = 0
    rejected: dict[str, int] = {}
    fresh_ltp_symbols: set[str] = set()
    latest_provider: dict[str, Any] = {}

    ordered = symbols[start_index:] + symbols[:start_index]
    row_by_symbol = {row["symbol"]: row for row in universe}
    for offset in range(0, len(ordered), chunk):
        if chunks_attempted >= chunk_limit:
            break
        batch = ordered[offset : offset + chunk]
        if not batch:
            continue
        chunks_attempted += 1
        latest_provider = get_dhan_ltp_snapshot(batch, cfg, force_refresh=False)
        status = str(latest_provider.get("provider_status") or "").upper()
        ctx = _ltp_context(batch)
        candle_cache = load_strategy_candle_cache(batch, interval=getattr(cfg, "candle_interval", None) or "5minute")
        scored: list[dict[str, Any]] = []
        for symbol in batch:
            scanned_symbols.add(symbol)
            if ctx.get(symbol, {}).get("fresh"):
                fresh_ltp_symbols.add(symbol)
            scored_row, reason = _score_symbol(
                row_by_symbol.get(symbol, {"symbol": symbol}),
                ctx.get(symbol, {}),
                cfg,
                learning,
                candle_cache,
            )
            if scored_row:
                scored.append(scored_row)
            elif reason:
                rejected[reason] = rejected.get(reason, 0) + 1
        candidate_pool = _merge_candidates(candidate_pool, scored)
        if status in {"RATE_LIMITED", "STALE_CACHE", "DHAN_TOKEN_UNAUTHORIZED", "PROVIDER_ERROR", "PROVIDER_COOLDOWN_ACTIVE"}:
            break
        if latest_provider.get("provider_failure_reason") in {"DHAN_ANTI_SPAM_GUARD_ACTIVE", "PROVIDER_COOLDOWN_ACTIVE"}:
            break

    discovery_complete = len(scanned_symbols) >= len(symbols) and bool(symbols)
    selected_pool = _select_final(candidate_pool, FULL_SOURCE if discovery_complete else PARTIAL_SOURCE)
    source = _top30_source(discovery_complete, len(candidate_pool), previous_final if isinstance(previous_final, dict) else {})
    fallback_scan: dict[str, Any] = {}
    write_final = True
    if source in {FULL_SOURCE, PARTIAL_SOURCE}:
        final_candidates = _select_final(candidate_pool, source)
    elif source == PREVIOUS_HEALTHY_SOURCE:
        final_candidates = _select_final(normalize_candidates(previous_final.get("candidates") or previous_final.get("symbols")), source)
        write_final = True
    else:
        final_candidates = []
        write_final = True
    provider_state = read_json("dhan_provider_state.json", {}) or {}
    budget = _budget_status(latest_provider, provider_state if isinstance(provider_state, dict) else {})
    try:
        from app.dhan_market_data import provider_readiness_state

        readiness = provider_readiness_state(cfg, symbols)
    except Exception:
        readiness = {}
    summary = {
        "timestamp": _now(),
        "status": "OK",
        "trading_mode": "PAPER",
        "total_universe_count": len(symbols),
        "chunks_attempted": chunks_attempted,
        "chunks_completed": int((progress or {}).get("chunks_completed") or 0) + chunks_attempted if isinstance(progress, dict) else chunks_attempted,
        "chunk_size": chunk,
        "symbols_scanned": len(scanned_symbols),
        "scanned_symbols": sorted(scanned_symbols),
        "fresh_ltp_count": len(fresh_ltp_symbols),
        "missing_ltp_count": max(0, len(symbols) - len(fresh_ltp_symbols)),
        "candidate_pool_count": len(candidate_pool),
        "candidate_pool": candidate_pool,
        "discovery_complete": discovery_complete,
        "final_30_count": len(final_candidates),
        "final_30_source": source,
        "final_30_health": _final_health(source, len(final_candidates)),
        "final_30_symbols": [row["symbol"] for row in final_candidates],
        "provider_status": latest_provider.get("provider_status") or fallback_scan.get("provider_status"),
        "provider_readiness_state": readiness.get("provider_readiness_state"),
        "provider_failure_reason": latest_provider.get("provider_failure_reason") or fallback_scan.get("provider_failure_reason"),
        "top_rejection_reasons": dict(sorted((fallback_scan.get("top_rejection_reasons") or fallback_scan.get("rejection_summary") or rejected).items(), key=lambda item: (-item[1], item[0]))[:10]),
        **budget,
        "stale_ltp_count": int(readiness.get("stale_ltp_count") or 0),
        "fresh_candle_count": int(readiness.get("fresh_candle_count") or 0),
        "stale_candle_count": int(readiness.get("stale_candle_count") or 0),
        "paper_only_safety": {
            "LIVE_NOT_ALLOWED": True,
            "live_order_enabled": False,
            "allow_live_trading": False,
            "paper_auto_approval": "STOPPED",
            "real_broker_order_path_called": False,
        },
    }
    summary["discovery_progress_percent"] = _progress_percent(summary["symbols_scanned"], summary["total_universe_count"])
    summary["next_discovery_action"] = _next_action(summary)
    partial_payload = {
        "timestamp": summary["timestamp"],
        "candidate_count": len(selected_pool),
        "symbols": [row.get("symbol") for row in selected_pool],
        "candidates": selected_pool,
        "source": "WEAK_PARTIAL" if len(selected_pool) < FINAL_COUNT else source,
    }
    write_json(PARTIAL_DISCOVERY_FILE, partial_payload)
    if source == PREVIOUS_HEALTHY_SOURCE:
        summary["weak_partial_prevented_from_overwriting_final30"] = True
    elif source == INSUFFICIENT_SOURCE:
        summary["weak_partial_prevented_from_overwriting_final30"] = bool(candidate_pool)
    _write_outputs(summary, final_candidates, write_final=write_final)
    return summary


def final_30_payload(*, ignore_lock: bool = False) -> dict[str, Any]:
    if not ignore_lock:
        locked = final_30_lock_status()
        if locked.get("final_30_lock_status") == "LOCKED":
            return {
                "timestamp": locked.get("generated_at") or locked.get("locked_at"),
                "date": locked.get("date"),
                "source": locked.get("source"),
                "final_30_source": locked.get("final_30_source"),
                "discovery_complete": locked.get("discovery_complete"),
                "total_universe_count": locked.get("total_universe_count"),
                "symbols_scanned": locked.get("symbols_scanned"),
                "final_30_count": locked.get("final_30_count"),
                "final_30_health": locked.get("final_30_health"),
                "symbols": locked.get("final_30_symbols") or locked.get("symbols") or [],
                "candidates": locked.get("candidates") or normalize_candidates(locked.get("final_30_symbols") or locked.get("symbols")),
                "final_30_lock_status": "LOCKED",
                "full_universe_discovery_ran_this_cycle": False,
                "runtime_scan_symbols_count": locked.get("runtime_scan_symbols_count"),
            }
    payload = read_json(FINAL_30_FILE, {}) or {}
    if not isinstance(payload, dict):
        return {}
    return _with_current_day_next_allowed(payload)


def discovery_progress() -> dict[str, Any]:
    progress = read_json(PROGRESS_FILE, {}) or {}
    return progress if isinstance(progress, dict) else {}


def resume_discovery(cfg: Any | None = None, paper: bool = True, *, reset: bool = False) -> dict[str, Any]:
    cfg = cfg or load_config()
    progress = {} if reset else discovery_progress()
    next_allowed = _parse_ts(progress.get("next_allowed_request_time")) if isinstance(progress, dict) else None
    stale_ignored = _stale_for_today(next_allowed)
    if stale_ignored:
        next_allowed = None
    if next_allowed and datetime.now(timezone.utc) < next_allowed:
        final_payload = final_30_payload()
        return {
            "status": "WAITING_FOR_DHAN_BUDGET",
            "reason": "MIN_REFRESH_INTERVAL_ACTIVE",
            "next_allowed_request_time": next_allowed.isoformat(),
            "total_universe_count": progress.get("total_universe_count"),
            "symbols_scanned": progress.get("scanned_symbols_count"),
            "discovery_complete": progress.get("discovery_complete"),
            "final_30_count": final_payload.get("final_30_count"),
            "final_30_source": final_payload.get("final_30_source"),
            "final_30_health": final_payload.get("final_30_health"),
            "next_discovery_action": f"RESUME_AFTER {next_allowed.isoformat()}",
            "stale_discovery_cooldown_ignored": False,
        }
    out = run_discovery(cfg, paper=paper, reset=reset, max_chunks=1)
    if stale_ignored:
        out["stale_discovery_cooldown_ignored"] = True
    return out


def runtime_candidates(cfg: Any | None = None, allow_fallback_scan: bool = True) -> dict[str, Any]:
    cfg = cfg or load_config()
    lock = final_30_lock_status()
    if lock.get("final_30_lock_status") == "LOCKED":
        candidates = normalize_candidates(lock.get("candidates") or lock.get("final_30_symbols") or lock.get("symbols"))
        return {
            "source": lock.get("final_30_source") or lock.get("source"),
            "symbols": [row["symbol"] for row in candidates],
            "candidates": candidates,
            "payload": lock,
            "fallback_used": False,
            "final_30_lock_status": "LOCKED",
            "progressive_lock_status": lock.get("progressive_lock_status"),
            "current_tradable_universe_source": lock.get("current_tradable_universe_source") or lock.get("progressive_lock_status") or "FINAL30_LOCKED",
            "full_universe_discovery_ran_this_cycle": False,
            "runtime_scan_symbols_count": len(candidates),
            "block_new_orders": False,
        }
    payload = final_30_payload(ignore_lock=True)
    progress = discovery_progress()
    discovery_state = read_json(DISCOVERY_FILE, {}) or {}
    candidates = normalize_candidates(payload.get("candidates") or payload.get("symbols"))
    source = str(payload.get("final_30_source") or payload.get("source") or "")
    return {
        "source": source or INSUFFICIENT_SOURCE,
        "symbols": [],
        "candidates": [],
        "payload": payload or lock,
        "fallback_used": False,
        "block_new_orders": True,
        "reason": "INSUFFICIENT_MORNING_DISCOVERY_BLOCK_NEW_ORDERS",
        "final_30_lock_status": lock.get("final_30_lock_status"),
        "full_universe_discovery_ran_this_cycle": False,
        "runtime_scan_symbols_count": 0,
        "discovery_state_present": bool(payload or progress or discovery_state),
    }
