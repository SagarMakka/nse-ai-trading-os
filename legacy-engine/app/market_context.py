from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from app.storage import read_json
from app.universe import load_cached_universe, resolve_dynamic_universe
from app.data_provider import get_snapshot
from app.dhan_market_data import data_status
from app.status_taxonomy import classify_candle_readiness, ltp_thresholds
from app.candle_evidence import current_session_completed_candles
from app.strategy_candle_data import load_strategy_candle_cache
from app.symbol_ltp_freshness import evaluate_symbol_ltp_freshness


def _parse_ts(raw: Any) -> datetime | None:
    try:
        ts = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        return ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)
    except Exception:
        return None


def freshness_metrics(universe: dict[str, Any], *, interval: str = "5minute") -> dict[str, Any]:
    meta = universe.get("meta", []) or []
    candle_cache = load_strategy_candle_cache(
        [str(row.get("symbol", "")).upper() for row in meta if isinstance(row, dict)],
        interval=interval,
    )
    now = datetime.now(timezone.utc)

    missing_ltp = 0
    stale_ltp = 0
    missing_candle = 0
    stale_candle = 0
    fresh_symbols = 0
    ltp_only_symbols = 0
    candle_ready_symbols = 0
    low_liquidity = 0
    rejected: dict[str, int] = {}
    status_fields = _provider_status_fields(universe)
    core_symbols = [str(s).upper() for s in universe.get("core_symbols", [])]
    core_set = set(core_symbols)
    core_ltp_ready = 0
    core_candle_ready = 0
    full_mode = str(universe.get("data_mode") or "").upper() == "FULL"

    for row in meta:
        sym = str(row.get("symbol", "")).upper()
        ltp_ok = bool(row.get("ltp_available"))
        ltp_fresh = ltp_ok and row.get("data_freshness_status") != "STALE"
        candle_row = candle_cache.get(sym) if isinstance(candle_cache, dict) else None
        candle_evidence = current_session_completed_candles(candle_row, now=now) if isinstance(candle_row, dict) else {"count": 0, "latest_event_time": None}
        candle_ts = candle_evidence.get("latest_event_time")
        candle_stale = bool(candle_ts is None or (now - candle_ts).total_seconds() > 900)
        candle_ok = bool(candle_evidence.get("count", 0) >= 5 and not candle_stale)

        if not ltp_ok:
            missing_ltp += 1
        if row.get("data_freshness_status") == "STALE":
            stale_ltp += 1
        if not candle_ok:
            missing_candle += 1
        if not candle_ok and (row.get("data_freshness_status") == "STALE" or candle_stale):
            stale_candle += 1
        # Master-file liquidity can be absent for otherwise tradeable NSE_EQ
        # symbols. Strategy-level liquidity scoring uses fresh LTP, candles,
        # candle volume, and optional quote/depth; do not hard-classify a
        # missing static liquidity field as low liquidity here.
        if str(row.get("liquidity_status", "")).upper() in {"LOW_CANDLE_VOLUME", "SPREAD_TOO_WIDE"}:
            low_liquidity += 1
        if ltp_fresh:
            fresh_symbols += 1
            if candle_ok:
                candle_ready_symbols += 1
            else:
                ltp_only_symbols += 1
        if sym in core_set and ltp_fresh:
            core_ltp_ready += 1
        if sym in core_set and ltp_fresh and candle_ok:
            core_candle_ready += 1

    if missing_ltp:
        rejected["missing_ltp"] = missing_ltp
    if missing_candle:
        rejected["missing_candle"] = missing_candle
    if stale_ltp:
        rejected["stale_ltp"] = stale_ltp
    if stale_candle:
        rejected["stale_candle"] = stale_candle
    if low_liquidity:
        rejected["low_liquidity"] = low_liquidity

    total = len(meta)
    stale_symbols = len([row for row in meta if row.get("data_freshness_status") == "STALE"])
    cache = read_json("dhan_ltp_cache.json", {}) or {}
    cached_prices = cache.get("prices", {}) if isinstance(cache, dict) and isinstance(cache.get("prices"), dict) else {}
    cached_stale_symbols = sum(
        1
        for row in meta
        if isinstance(row, dict)
        and cached_prices.get(str(row.get("symbol", "")).upper()) is not None
        and evaluate_symbol_ltp_freshness(
            str(row.get("symbol", "")).upper(),
            cache,
            now=now,
            ttl_seconds=float(status_fields.get("cache_ttl_seconds") or 180),
        ).get("reason")
        == "SYMBOL_LTP_STALE"
    )
    stale_symbols = max(stale_symbols, cached_stale_symbols)
    stale_ltp = max(stale_ltp, cached_stale_symbols)
    rejected_count = max(0, total - fresh_symbols)
    if fresh_symbols and missing_ltp:
        rejected["partial_ltp_universe"] = missing_ltp

    data_mode = universe.get("data_mode") or status_fields.get("data_mode") or "FULL"
    min_core_symbols = int(universe.get("min_core_eligible_symbols") or 3)
    min_core_candles = int(universe.get("min_core_candle_ready_symbols") or 3)
    status_available_candles = int(status_fields.get("available_candle_count") or status_fields.get("candle_count") or 0)
    status_ltp_count = int(status_fields.get("ltp_count") or 0)
    effective_core_ltp = max(core_ltp_ready, status_ltp_count if status_ltp_count >= min_core_symbols else 0)
    effective_core_candles = max(core_candle_ready, status_available_candles)
    core_ready = bool(core_symbols and effective_core_ltp >= min_core_symbols and effective_core_candles >= min_core_candles)
    full_ready = bool(total and fresh_symbols == total and missing_candle == 0)
    available_for_strategy = max(candle_ready_symbols, status_available_candles, effective_core_candles)
    threshold_source = {
        **status_fields,
        "available_candle_count": available_for_strategy,
        "required_candle_count": min_core_candles,
        "minimum_required_for_strategy": min_core_candles,
        "ltp_count": max(effective_core_ltp, status_ltp_count, fresh_symbols),
        "min_core_eligible_symbols": min_core_symbols,
        "total_symbols_loaded": total,
        "missing_candle_count": missing_candle,
    }
    candle_ready = classify_candle_readiness(threshold_source)
    ltp_ready = ltp_thresholds(threshold_source)
    strategy_ready = bool(status_fields.get("data_ready_for_strategy") or (candle_ready["candle_strategy_ready"] and ltp_ready["ltp_strategy_ready"]))
    freshness_reason = status_fields.get("data_freshness_reason")
    if freshness_reason == "CANDLES_MISSING" and candle_ready["candle_strategy_ready"]:
        freshness_reason = "FULL_UNIVERSE_PARTIAL" if missing_candle else "CORE_DATA_READY"
    return {
        "data_mode": data_mode,
        "core_symbols": core_symbols,
        "core_ltp_ready_count": effective_core_ltp,
        "core_candle_ready_count": available_for_strategy,
        "full_ltp_ready_count": fresh_symbols,
        "full_candle_ready_count": max(candle_ready_symbols, status_available_candles),
        "total_symbols_loaded": total,
        "min_core_eligible_symbols": min_core_symbols,
        "min_core_candle_ready_symbols": min_core_candles,
        "required_candle_count": min_core_candles,
        "available_candle_count": available_for_strategy,
        "candle_coverage_ratio": round((candle_ready_symbols / total), 4) if total else 0.0,
        "minimum_required_for_strategy": min_core_candles,
        "data_ready_for_strategy": strategy_ready,
        "data_ready_for_paper_cycle": strategy_ready,
        "fresh_symbols_count": fresh_symbols,
        "stale_symbols_count": stale_symbols,
        "missing_ltp_count": missing_ltp,
        "missing_candle_count": missing_candle,
        "eligible_symbols_count": fresh_symbols,
        "ltp_only_symbols_count": ltp_only_symbols,
        "candle_ready_symbols_count": candle_ready_symbols,
        "rejected_count": rejected_count,
        "rejection_reasons": rejected,
        "data_freshness_reason": freshness_reason or _freshness_reason(total, fresh_symbols, missing_ltp, stale_ltp, missing_candle, data_mode, core_ready, effective_core_ltp, available_for_strategy, bool(status_fields.get("cooldown_active"))),
        **status_fields,
        "core_ltp_ready_count": effective_core_ltp,
        "core_candle_ready_count": available_for_strategy,
        "full_candle_ready_count": max(candle_ready_symbols, status_available_candles),
        "required_candle_count": min_core_candles,
        "available_candle_count": available_for_strategy,
        "candle_coverage_ratio": round((available_for_strategy / total), 4) if total else 0.0,
        "minimum_required_for_strategy": min_core_candles,
        "data_ready_for_strategy": strategy_ready,
        "data_ready_for_paper_cycle": strategy_ready,
        "data_freshness_reason": freshness_reason or _freshness_reason(total, fresh_symbols, missing_ltp, stale_ltp, missing_candle, data_mode, core_ready, effective_core_ltp, available_for_strategy, bool(status_fields.get("cooldown_active"))),
    }


def _provider_status_fields(source: dict[str, Any] | None) -> dict[str, Any]:
    source = source or {}
    return {
        "provider_status": source.get("provider_status") or "NO_DATA",
        "provider_failure_reason": source.get("provider_failure_reason"),
        "last_provider_success_at": source.get("last_provider_success_at"),
        "last_provider_error_at": source.get("last_provider_error_at"),
        "cache_age_seconds": source.get("cache_age_seconds"),
        "cache_ttl_seconds": source.get("cache_ttl_seconds"),
        "cooldown_until": source.get("cooldown_until"),
        "using_cached_data": bool(source.get("using_cached_data", False)),
        "last_dhan_request_at": source.get("last_dhan_request_at"),
        "request_count_current_minute": source.get("request_count_current_minute", 0),
        "request_count_current_day": source.get("request_count_current_day", 0),
        "last_429_at": source.get("last_429_at"),
        "last_successful_ltp_at": source.get("last_successful_ltp_at"),
        "last_empty_data_at": source.get("last_empty_data_at"),
        "last_market_closed_skip_at": source.get("last_market_closed_skip_at"),
        "last_forced_diagnostic_at": source.get("last_forced_diagnostic_at"),
        "provider_block_reason": source.get("provider_block_reason"),
        "cooldown_active": bool(source.get("cooldown_active", False)),
        "cooldown_remaining_seconds": source.get("cooldown_remaining_seconds", 0),
        "data_mode": source.get("data_mode"),
        "data_ready_for_strategy": source.get("data_ready_for_strategy"),
        "data_ready_for_paper_cycle": source.get("data_ready_for_paper_cycle"),
        "data_freshness_reason": source.get("reason") or source.get("data_freshness_reason"),
        "ltp_count": source.get("ltp_count"),
        "candle_count": source.get("candle_count"),
        "required_candle_count": source.get("required_candle_count"),
        "available_candle_count": source.get("available_candle_count"),
        "candle_coverage_ratio": source.get("candle_coverage_ratio"),
        "minimum_required_for_strategy": source.get("minimum_required_for_strategy"),
    }


def _latest_provider_snapshot() -> dict[str, Any]:
    snapshots = read_json("market_snapshots.json", [])
    for snap in reversed(snapshots):
        if snap.get("provider_status") or str(snap.get("source", "")).startswith("DHAN_LTP"):
            return snap
    return {}


def _freshness_reason(total: int, fresh: int, missing_ltp: int, stale_ltp: int, missing_candle: int, data_mode: str = "FULL", core_ready: bool = False, core_ltp: int = 0, core_candles: int = 0, cooldown_active: bool = False) -> str | None:
    if cooldown_active:
        return "PROVIDER_COOLDOWN_ACTIVE"
    if total == 0:
        return "NO_SYMBOLS_IN_UNIVERSE"
    if str(data_mode).upper() == "CORE_FIRST" or core_ltp or core_candles:
        if core_ready and missing_candle:
            return "FULL_UNIVERSE_PARTIAL"
        if core_ready:
            return "CORE_DATA_READY"
        if core_ltp and not core_candles:
            return "CORE_LTP_ONLY"
        if missing_candle:
            return "CANDLES_MISSING"
    if fresh == total and missing_candle == 0:
        return "ALL_SYMBOLS_FRESH"
    if fresh and missing_ltp:
        return f"PARTIAL_LTP_UNIVERSE: {fresh}/{total} symbols have fresh LTP; {missing_ltp} missing LTP"
    if fresh and missing_candle:
        return f"LTP_ONLY_AVAILABLE: {fresh}/{total} symbols have fresh LTP; {missing_candle} missing candle history"
    if missing_ltp == total:
        return "ALL_SYMBOLS_MISSING_LTP"
    if stale_ltp == total:
        return "ALL_SYMBOLS_STALE_LTP"
    return "PARTIAL_DATA_AVAILABLE"


def _configured_universe(cfg, source: str = "CONFIGURED_SYMBOLS") -> dict[str, Any]:
    symbols = [str(s).upper() for s in getattr(cfg, "symbols", [])]
    return {
        "source": source,
        "symbols": symbols,
        "meta": [{"symbol": s, "ltp_available": False, "data_freshness_status": "MISSING"} for s in symbols],
        "total_symbols_loaded": len(symbols),
        "stale_data_status": "STALE",
    }


def _hydrate_cached_meta_from_ltp(universe: dict[str, Any], status: dict[str, Any]) -> dict[str, Any]:
    cache = read_json("dhan_ltp_cache.json", {}) or {}
    prices = cache.get("prices", {}) if isinstance(cache, dict) else {}
    symbols = [str(s).upper() for s in (universe.get("symbols") or status.get("symbols_requested") or [])]
    if not symbols:
        return universe
    now = datetime.now(timezone.utc)
    ttl = int(status.get("cache_ttl_seconds") or 180)
    meta = []
    by_symbol = {str(row.get("symbol", "")).upper(): row for row in universe.get("meta", []) if isinstance(row, dict)}
    for symbol in symbols:
        row = dict(by_symbol.get(symbol, {"symbol": symbol}))
        if prices.get(symbol) is not None:
            evidence = evaluate_symbol_ltp_freshness(symbol, cache, now=now, ttl_seconds=ttl)
            if evidence.get("event_timestamp") and not evidence.get("event_timestamp_ambiguous"):
                row.update({"ltp": prices.get(symbol), "ltp_available": True, "ltp_timestamp": evidence.get("event_timestamp"), "data_freshness_status": "FRESH" if evidence.get("fresh") else "STALE", "ltp_source": cache.get("source")})
            else:
                row.update({"ltp_available": False, "data_freshness_status": "MISSING", "ltp_timestamp": None})
        else:
            row.setdefault("ltp_available", False)
            row.setdefault("data_freshness_status", "MISSING")
        meta.append(row)
    return {**universe, "symbols": symbols, "meta": meta, "total_symbols_loaded": len(symbols), "stale_data_status": "STALE" if any(r.get("data_freshness_status") == "STALE" for r in meta) else "FRESH"}


def market_context(cfg, refresh: bool = False, refresh_symbols: list[str] | None = None, cache_only: bool = False) -> dict[str, Any]:
    provider_snapshot = None
    provider_error = None
    if refresh and str(getattr(cfg, "data_provider", "")).upper() == "DHAN":
        try:
            symbols = refresh_symbols or [str(s).upper() for s in getattr(cfg, "symbols", [])]
            provider_snapshot = get_snapshot(symbols, cfg=cfg)
        except Exception as exc:
            provider_error = str(exc)
    try:
        status = data_status(cfg)
        universe = load_cached_universe(cfg) if cache_only else resolve_dynamic_universe(cfg)
        if cache_only:
            universe = _hydrate_cached_meta_from_ltp(universe, status)
        universe.update(_provider_status_fields(status))
        universe["provider_requested_symbols_count"] = len(status.get("symbols_requested") or [])
        universe["provider_returned_symbols_count"] = len(status.get("symbols_returned") or [])
        universe["data_mode"] = status.get("data_mode") or universe.get("data_mode")
        universe["core_symbols"] = status.get("core_symbols") or universe.get("core_symbols")
        universe["min_core_eligible_symbols"] = getattr(cfg, "min_core_eligible_symbols", 3)
        universe["min_core_candle_ready_symbols"] = getattr(cfg, "min_core_candle_ready_symbols", 3)
    except Exception:
        universe = load_cached_universe(cfg) if cache_only else _configured_universe(cfg, "UNIVERSE_CONTEXT_FALLBACK")
    status_source = provider_snapshot or ({} if cache_only else _latest_provider_snapshot())
    if status_source:
        universe.update(_provider_status_fields(status_source))
        universe["provider_requested_symbols_count"] = status_source.get("requested_symbols_count")
        universe["provider_returned_symbols_count"] = status_source.get("returned_symbols_count")
    elif provider_error:
        universe["provider_status"] = "PROVIDER_ERROR"
        universe["provider_failure_reason"] = provider_error
        universe["last_provider_error_at"] = datetime.now(timezone.utc).isoformat()
        universe["using_cached_data"] = False
    metrics = freshness_metrics(universe, interval=getattr(cfg, "candle_interval", None) or "5minute")
    return {"universe": universe, "freshness": metrics}
