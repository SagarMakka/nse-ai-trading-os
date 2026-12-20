from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from app import storage
from app.candle_evidence import current_session_completed_candles
from app.candidate_normalizer import INCOMPLETE_DATA_REASON, candidate_symbol, normalize_candidates
from app.dhan_market_data import data_status, get_dhan_ltp_snapshot
from app.storage import read_json, write_json
from app.trade_data_readiness import final30_trade_data_status
from app.universe_buckets import intraday_equity_rejection_reasons, is_valid_intraday_equity_symbol
from app.universe import _as_float, _get, _is_tradable_symbol, _read_master_rows
from app.symbol_ltp_freshness import evaluate_symbol_ltp_freshness
from app.strategy_candle_data import load_strategy_candle_cache

SCAN_SNAPSHOT_FILE = "universe_scan_snapshot.json"
SCAN_CANDIDATES_FILE = "universe_scan_candidates.json"


def _final30_trade_data_status(symbols: list[str], cfg: Any) -> dict[str, Any]:
    try:
        from app.final30_hydration import final30_trade_data_preflight

        return final30_trade_data_preflight(symbols, cfg)
    except Exception:
        return final30_trade_data_status(symbols, cfg)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _parse_ts(raw: Any) -> datetime | None:
    try:
        ts = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        return ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)
    except Exception:
        return None


def _bps(spread_pct: Any) -> float | None:
    try:
        return float(spread_pct) * 100.0
    except Exception:
        return None


def _recent_candles(symbol: str, *, cache: dict[str, Any] | None = None, interval: str = "5minute") -> list[dict[str, Any]]:
    cache = cache if cache is not None else load_strategy_candle_cache([symbol], interval=interval)
    key = str(symbol).upper()
    row = _lookup_symbol(cache, key) if isinstance(cache, dict) else None
    return current_session_completed_candles(row)["candles"]


def _candle_metrics(candles: list[dict[str, Any]]) -> dict[str, Any]:
    closes = []
    ranges = []
    volumes = []
    for row in candles[-10:]:
        try:
            close = float(row.get("close"))
            high = float(row.get("high", close))
            low = float(row.get("low", close))
            volume = float(row.get("volume", 0) or 0)
        except Exception:
            continue
        closes.append(close)
        ranges.append(max(0.0, high - low))
        volumes.append(volume)
    last = closes[-1] if closes else 0.0
    atr_pct = ((sum(ranges[-5:]) / max(1, len(ranges[-5:]))) / last * 100.0) if last else 0.0
    change_pct = (((closes[-1] - closes[0]) / closes[0]) * 100.0) if len(closes) >= 2 and closes[0] else 0.0
    avg_volume = sum(volumes[:-1]) / max(1, len(volumes[:-1])) if len(volumes) > 1 else (volumes[0] if volumes else 0.0)
    volume_spike = (volumes[-1] / avg_volume) if avg_volume else 0.0
    return {
        "candle_count": len(candles),
        "atr_pct": round(atr_pct, 4),
        "trend_change_pct": round(change_pct, 4),
        "volume_spike": round(volume_spike, 4),
        "avg_volume": round(avg_volume, 2),
    }


def _master_universe() -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row in _read_master_rows():
        exch = _get(row, ["SEM_EXM_EXCH_ID", "EXCH_ID", "exchange"]).upper()
        segment = _get(row, ["SEM_SEGMENT", "SEGMENT", "segment"]).upper()
        instrument = _get(row, ["SEM_INSTRUMENT_NAME", "INSTRUMENT_NAME", "INSTRUMENT"]).upper()
        sec_id = _get(row, ["SEM_SMST_SECURITY_ID", "SECURITY_ID", "securityId", "security_id"])
        raw_symbol = _get(row, ["SEM_TRADING_SYMBOL", "TRADING_SYMBOL"]).upper()
        symbol = raw_symbol.replace("-EQ", "").strip()
        if not symbol:
            symbol = _get(row, ["SEM_CUSTOM_SYMBOL", "CUSTOM_SYMBOL", "DISPLAY_NAME"]).upper().replace("-EQ", "").strip()
        if exch != "NSE" or (segment and segment not in {"E", "EQ", "EQUITY"}):
            continue
        if instrument and instrument not in {"EQ", "EQUITY", "EQUITIES"}:
            continue
        if symbol in seen:
            continue
        if intraday_equity_rejection_reasons(symbol, row, require_security_id=True):
            continue
        seen.add(symbol)
        out.append(
            {
                "symbol": symbol,
                "security_id": sec_id,
                "static_turnover": _as_float(_get(row, ["SEM_TOT_TRADED_QTY", "TOT_TRADED_QTY", "VOLUME", "volume"])),
                "segment": "NSE_EQ",
            }
        )
    return out


def _symbol_aliases(symbol: str) -> list[str]:
    raw = str(symbol or "").upper().strip()
    base = raw.replace("-EQ", "")
    aliases = [raw, base, f"{base}-EQ"]
    out: list[str] = []
    for alias in aliases:
        if alias and alias not in out:
            out.append(alias)
    return out


def _lookup_symbol(mapping: dict[str, Any], symbol: str) -> Any:
    for alias in _symbol_aliases(symbol):
        if alias in mapping:
            return mapping.get(alias)
    return None


def _cache_age_seconds(cache: dict[str, Any]) -> float | None:
    ts = _parse_ts(cache.get("price_timestamp") or cache.get("timestamp"))
    if not ts:
        return cache.get("cache_age_seconds") if isinstance(cache.get("cache_age_seconds"), (int, float)) else None
    return max(0.0, (datetime.now(timezone.utc) - ts).total_seconds())


def _ltp_cache_metadata() -> dict[str, Any]:
    cache = read_json("dhan_ltp_cache.json", {}) or {}
    if not isinstance(cache, dict):
        cache = {}
    snapshot_meta = _recent_ltp_snapshot_metadata()
    data_timestamp = snapshot_meta.get("data_timestamp") or cache.get("price_timestamp") or cache.get("timestamp")
    return {
        "provider_status": cache.get("provider_status") or snapshot_meta.get("provider_status"),
        "last_ltp_success_at": snapshot_meta.get("last_ltp_success_at") or cache.get("last_provider_success_at"),
        "data_timestamp": data_timestamp,
        "cache_age_seconds": _cache_age_seconds({"timestamp": data_timestamp}),
        "cache_ttl_seconds": cache.get("cache_ttl_seconds"),
        "returned_symbols_count": max(int(cache.get("returned_symbols_count") or 0), int(snapshot_meta.get("returned_symbols_count") or 0), len(cache.get("prices") or {})),
        "requested_symbols_count": cache.get("requested_symbols_count"),
    }


def _snapshot_ts(row: dict[str, Any]) -> datetime | None:
    return _parse_ts(row.get("price_timestamp") or row.get("timestamp") or row.get("generated_at_ist"))


def _iter_ltp_sources() -> list[dict[str, Any]]:
    sources: list[dict[str, Any]] = []
    cache = read_json("dhan_ltp_cache.json", {}) or {}
    if isinstance(cache, dict) and isinstance(cache.get("prices"), dict):
        sources.append(cache)
    snapshots = read_json("market_snapshots.json", []) or []
    if isinstance(snapshots, list):
        for snap in snapshots[-200:]:
            if isinstance(snap, dict) and isinstance(snap.get("prices"), dict):
                sources.append(snap)
    return sources


def _recent_ltp_snapshot_metadata() -> dict[str, Any]:
    latest_ts: datetime | None = None
    latest_success: datetime | None = None
    provider_status = None
    returned = 0
    for source in _iter_ltp_sources():
        prices = source.get("prices") if isinstance(source.get("prices"), dict) else {}
        if not prices:
            continue
        ts = _snapshot_ts(source)
        if ts and (latest_ts is None or ts > latest_ts):
            latest_ts = ts
            provider_status = source.get("provider_status")
        success = _parse_ts(source.get("last_provider_success_at") or source.get("last_successful_ltp_at"))
        if success and (latest_success is None or success > latest_success):
            latest_success = success
        returned = max(returned, len(prices), int(source.get("returned_symbols_count") or 0))
    return {
        "provider_status": provider_status,
        "last_ltp_success_at": latest_success.isoformat() if latest_success else None,
        "data_timestamp": latest_ts.isoformat() if latest_ts else None,
        "returned_symbols_count": returned,
    }


def _ltp_context(symbols: list[str]) -> dict[str, dict[str, Any]]:
    latest: dict[str, dict[str, Any]] = {}
    now = datetime.now(timezone.utc)
    for source in _iter_ltp_sources():
        prices = source.get("prices", {}) if isinstance(source, dict) else {}
        quotes = source.get("quotes", {}) if isinstance(source, dict) else {}
        for raw_symbol, raw_price in prices.items():
            symbol = str(raw_symbol).upper().replace("-EQ", "").strip()
            if raw_price is None or not symbol:
                continue
            evidence = evaluate_symbol_ltp_freshness(
                symbol,
                source,
                price_overrides={symbol: raw_price},
                now=now,
                ttl_seconds=180,
            )
            ts = _parse_ts(evidence.get("event_timestamp"))
            if ts is None or evidence.get("event_timestamp_ambiguous"):
                continue
            existing_ts = latest.get(symbol, {}).get("_ts")
            if existing_ts is not None and ts is not None and existing_ts >= ts:
                continue
            quote = _lookup_symbol(quotes, symbol) if isinstance(quotes, dict) else {}
            quote = quote if isinstance(quote, dict) else {}
            turnover = quote.get("turnover") or quote.get("volume")
            latest[symbol] = {
                "_ts": ts,
                "ltp": raw_price,
                "quote": quote,
                "turnover": float(turnover or 0) if turnover not in {None, ""} else None,
                "spread_bps": _bps(quote.get("spread_pct")),
                "fresh": bool(evidence.get("fresh")),
                "timestamp": evidence.get("event_timestamp"),
                "received_timestamp": evidence.get("received_timestamp"),
                "event_timestamp_source": evidence.get("event_timestamp_source"),
            }
    out: dict[str, dict[str, Any]] = {}
    for symbol in symbols:
        ctx = latest.get(str(symbol).upper())
        out[symbol] = {k: v for k, v in (ctx or {}).items() if k != "_ts"}
        if symbol not in out:
            out[symbol] = {"ltp": None, "quote": {}, "turnover": None, "spread_bps": None, "fresh": False, "timestamp": None}
    return out


def _add_reason(reasons: dict[str, int], reason: str) -> None:
    reasons[reason] = reasons.get(reason, 0) + 1


def scanner_enabled(cfg) -> bool:
    return bool(getattr(cfg, "nse_scanner_enabled", True))


def _refresh_ltp_cache_if_allowed(cfg, symbols: list[str], cache_only: bool, status: dict[str, Any]) -> dict[str, Any]:
    if cache_only or not symbols:
        return status
    target_scan_count = max(50, int(getattr(cfg, "nse_scanner_final_count", 30) or 30))
    existing_fresh = sum(1 for row in _ltp_context(symbols).values() if row.get("fresh"))
    if existing_fresh >= target_scan_count:
        return {**status, "scanner_refresh_skipped": "BROAD_CACHE_FRESH", "scanner_existing_fresh_ltp_count": existing_fresh}
    if str(getattr(cfg, "trading_mode", "PAPER")).upper() != "PAPER":
        return {**status, "scanner_refresh_skipped": "PAPER_ONLY_REQUIRED"}
    if bool(getattr(cfg, "allow_live_trading", False)) or bool(getattr(cfg, "dhan_live_order_enabled", False)):
        return {**status, "scanner_refresh_skipped": "LIVE_FLAGS_ENABLED"}
    if not getattr(cfg, "dhan_client_id", None) or not getattr(cfg, "dhan_access_token", None):
        return {**status, "scanner_refresh_skipped": "DHAN_CREDENTIALS_MISSING"}
    if status.get("cooldown_active"):
        return {**status, "scanner_refresh_skipped": "PROVIDER_COOLDOWN_ACTIVE"}
    prioritized = _scanner_refresh_symbols(symbols, int(getattr(cfg, "nse_scanner_stage1_max_symbols", 300) or 300))
    max_symbols = max(1, int(getattr(cfg, "nse_scanner_stage1_max_symbols", 300) or 300))
    batch_size = max(1, min(50, int(getattr(cfg, "nse_scanner_ltp_batch_size", 50) or 50)))
    refreshed: dict[str, Any] = {}
    for offset in range(0, min(len(prioritized), max_symbols), batch_size):
        batch = prioritized[offset : offset + batch_size]
        refreshed = get_dhan_ltp_snapshot(batch, cfg, force_refresh=False)
        provider_status = str(refreshed.get("provider_status") or "").upper()
        if provider_status in {"RATE_LIMITED", "PROVIDER_COOLDOWN_ACTIVE", "STALE_CACHE", "DHAN_TOKEN_UNAUTHORIZED", "PROVIDER_ERROR"}:
            break
        # Dhan anti-spam guard allows one bundled request per interval; stop
        # after the first successful/cached batch unless explicit config widens it.
        if not bool(getattr(cfg, "nse_scanner_allow_multi_batch_ltp", False)):
            break
    return {**status, **{k: v for k, v in refreshed.items() if k in {"provider_status", "provider_failure_reason", "cooldown_active", "cooldown_until", "cache_age_seconds"}}}


def _scanner_refresh_symbols(master_symbols: list[str], limit: int) -> list[str]:
    ordered: list[str] = []

    def add_many(values: Any) -> None:
        if not isinstance(values, list):
            return
        for value in values:
            symbol = str(value).upper().replace("-EQ", "").strip()
            if symbol and symbol not in ordered:
                ordered.append(symbol)

    cached_universe = read_json("dynamic_universe_cache.json", {}) or {}
    if isinstance(cached_universe, dict):
        add_many(cached_universe.get("symbols"))
    candle_cache = read_json("dhan_candle_cache.json", {}) or {}
    if isinstance(candle_cache, dict):
        add_many(list(candle_cache.keys()))
    add_many(master_symbols)
    return ordered[: max(1, limit)]


def scan_universe(cfg, cache_only: bool = True) -> dict[str, Any]:
    started = datetime.now(timezone.utc)
    status = {}
    try:
        status = data_status(cfg)
    except Exception as exc:
        status = {"provider_status": "PROVIDER_ERROR", "provider_failure_reason": str(exc)[:160]}
    universe = _master_universe()
    symbols = [row["symbol"] for row in universe]
    candle_interval = getattr(cfg, "candle_interval", None) or "5minute"
    status = _refresh_ltp_cache_if_allowed(cfg, symbols, cache_only, status)
    ltp = _ltp_context(symbols)
    cache_meta = _ltp_cache_metadata()
    final_count = max(1, int(getattr(cfg, "nse_scanner_final_count", 30) or 30))
    stage1_limit = max(final_count, int(getattr(cfg, "nse_scanner_stage1_max_symbols", 300) or 300))
    stage2_limit = max(final_count, int(getattr(cfg, "nse_scanner_stage2_max_symbols", 100) or 100))
    min_price = float(getattr(cfg, "nse_scanner_min_price", 50) or 50)
    max_price = float(getattr(cfg, "nse_scanner_max_price", 5000) or 5000)
    min_turnover = float(getattr(cfg, "nse_scanner_min_turnover", 1000000) or 1000000)
    max_spread = float(getattr(cfg, "nse_scanner_max_spread_bps", 40) or 40)
    min_candles = int(getattr(cfg, "nse_scanner_min_candle_count", 3) or 3)
    min_atr = float(getattr(cfg, "nse_scanner_min_atr_pct", 0.25) or 0.25)

    rejected: dict[str, int] = {}
    scanned_ltp_count = 0
    stage1: list[dict[str, Any]] = []
    best_rejected: list[dict[str, Any]] = []
    for row in universe:
        symbol = row["symbol"]
        ctx = ltp.get(symbol, {})
        price = ctx.get("ltp")
        reason = None
        if price is None:
            reason = "NOT_SCANNED_BY_DESIGN"
        elif not ctx.get("fresh"):
            reason = "STALE_LTP"
        else:
            scanned_ltp_count += 1
            try:
                price = float(price)
            except Exception:
                reason = "MISSING_LTP"
        if reason is None and (float(price) < min_price or float(price) > max_price):
            reason = "PRICE_OUT_OF_RANGE"
        liquidity_value = ctx.get("turnover") if ctx.get("turnover") is not None else row.get("static_turnover")
        liquidity_missing = liquidity_value in {None, 0, 0.0, ""}
        liquidity_numeric = None
        if not liquidity_missing:
            try:
                liquidity_numeric = float(liquidity_value)
            except Exception:
                liquidity_missing = True

        eligibility_reasons = intraday_equity_rejection_reasons(symbol, row, ltp=price, min_price=min_price, max_price=max_price)
        if reason is None and eligibility_reasons:
            reason = eligibility_reasons[0]
        elif reason is None and liquidity_missing:
            reason = "TURNOVER_UNAVAILABLE"
        elif reason is None and float(liquidity_numeric or 0) < min_turnover:
            reason = "LOW_TURNOVER"
        elif reason is None and ctx.get("spread_bps") is not None and float(ctx["spread_bps"]) > max_spread:
            reason = "SPREAD_TOO_WIDE"
        if reason:
            _add_reason(rejected, reason)
            if len(best_rejected) < 10:
                best_rejected.append({"symbol": symbol, "reason": reason, "ltp": price, "turnover": ctx.get("turnover") or row.get("static_turnover")})
            continue
        liquidity_score = float(liquidity_numeric)
        stage1.append({**row, **ctx, "turnover_missing": liquidity_missing, "stage1_score": liquidity_score})
    stage1 = sorted(stage1, key=lambda r: (float(r.get("stage1_score") or 0), float(r.get("ltp") or 0)), reverse=True)[:stage1_limit]

    candle_cache = load_strategy_candle_cache(
        [row["symbol"] for row in stage1[:stage2_limit]], interval=candle_interval
    )
    stage2: list[dict[str, Any]] = []
    for row in stage1[:stage2_limit]:
        candles = _recent_candles(row["symbol"], cache=candle_cache, interval=candle_interval)
        metrics = _candle_metrics(candles)
        reason = None
        if metrics["candle_count"] < min_candles:
            reason = "CANDLES_MISSING"
        elif metrics["atr_pct"] < min_atr:
            reason = "LOW_INTRADAY_VOLATILITY"
        if reason:
            _add_reason(rejected, reason)
            if len(best_rejected) < 20:
                best_rejected.append({"symbol": row["symbol"], "reason": reason, **metrics})
            continue
        score = (
            min(100.0, float(row.get("turnover") or row.get("static_turnover") or min_turnover) / max(1.0, min_turnover) * 20.0)
            + min(40.0, metrics["atr_pct"] * 8.0)
            + min(30.0, abs(metrics["trend_change_pct"]) * 10.0)
            + min(20.0, metrics["volume_spike"] * 5.0)
        )
        stage2.append(
            {
                **row,
                **metrics,
                "scanner_score": round(score, 4),
                "score_components": {
                    "turnover": row.get("turnover") or row.get("static_turnover"),
                    "spread_bps": row.get("spread_bps"),
                    "atr_pct": metrics["atr_pct"],
                    "trend_change_pct": metrics["trend_change_pct"],
                    "volume_spike": metrics["volume_spike"],
                    "candle_count": metrics["candle_count"],
                },
            }
        )
    selected = sorted(stage2, key=lambda r: float(r.get("scanner_score") or 0), reverse=True)[:final_count]
    top_rejections = dict(sorted(rejected.items(), key=lambda item: (-item[1], item[0]))[:10])
    low_scan_reasons: list[str] = []
    target_scan_count = max(50, final_count)
    if scanned_ltp_count < target_scan_count:
        if status.get("cooldown_active"):
            low_scan_reasons.append("Dhan budget/cooldown active")
        if rejected.get("MISSING_LTP"):
            low_scan_reasons.append(f"missing LTP for {rejected.get('MISSING_LTP')} symbols")
        if rejected.get("STALE_LTP"):
            low_scan_reasons.append(f"stale LTP for {rejected.get('STALE_LTP')} symbols")
        provider_status = str(status.get("provider_status") or cache_meta.get("provider_status") or "").upper()
        if provider_status in {"PROVIDER_ERROR", "RATE_LIMITED", "STALE_CACHE", "NO_DATA", "EMPTY_CACHE", "DHAN_TOKEN_UNAUTHORIZED"}:
            low_scan_reasons.append(f"provider issue: {provider_status}")
        not_scanned = rejected.get("NOT_SCANNED_BY_DESIGN", 0)
        if not_scanned and not low_scan_reasons:
            low_scan_reasons.append(f"broad universe has {not_scanned} symbols not scanned by design (informational only)")
        if not low_scan_reasons:
            low_scan_reasons.append("fresh broad LTP cache unavailable")
    snapshot = {
        "timestamp": _now(),
        "scanner_enabled": scanner_enabled(cfg),
        "cache_only": cache_only,
        "provider_status": status.get("provider_status") or cache_meta.get("provider_status"),
        "provider_failure_reason": status.get("provider_failure_reason"),
        "last_ltp_success_at": status.get("last_ltp_success_at") or cache_meta.get("last_ltp_success_at"),
        "data_timestamp": cache_meta.get("data_timestamp"),
        "cache_age_seconds": status.get("cache_age_seconds") if status.get("cache_age_seconds") is not None else cache_meta.get("cache_age_seconds"),
        "cache_ttl_seconds": cache_meta.get("cache_ttl_seconds"),
        "universe_count": len(universe),
        "scanned_count": scanned_ltp_count,
        "ltp_available_count": sum(1 for row in ltp.values() if row.get("ltp") is not None),
        "fresh_ltp_count": sum(1 for row in ltp.values() if row.get("fresh")),
        "missing_ltp_count": rejected.get("MISSING_LTP", 0),
        "not_scanned_by_design_count": rejected.get("NOT_SCANNED_BY_DESIGN", 0),
        "stale_ltp_count": rejected.get("STALE_LTP", 0),
        "stage1_eligible_count": len(stage1),
        "stage2_eligible_count": len(stage2),
        "eligible_count": len(selected),
        "selected_candidates_count": len(selected),
        "selected_candidates": [row["symbol"] for row in selected],
        "rejection_summary": dict(sorted(rejected.items(), key=lambda item: (-item[1], item[0]))),
        "top_rejection_reasons": top_rejections,
        "low_scan_reasons": low_scan_reasons,
        "scanner_diagnostics": {
            "target_scan_count": target_scan_count,
            "scan_broad_enough": scanned_ltp_count >= target_scan_count,
            "data_unavailable_count": rejected.get("MISSING_LTP", 0),
            "not_scanned_by_design_count": rejected.get("NOT_SCANNED_BY_DESIGN", 0),
            "stale_data_count": rejected.get("STALE_LTP", 0),
            "price_filter_count": rejected.get("PRICE_OUT_OF_RANGE", 0),
            "turnover_filter_count": rejected.get("LOW_TURNOVER", 0),
            "turnover_unavailable_count": rejected.get("TURNOVER_UNAVAILABLE", 0),
            "volatility_filter_count": rejected.get("LOW_INTRADAY_VOLATILITY", 0),
            "candle_missing_count": rejected.get("CANDLES_MISSING", 0),
            "spread_filter_count": rejected.get("SPREAD_TOO_WIDE", 0),
            "provider_issue": status.get("provider_failure_reason"),
            "cooldown_active": bool(status.get("cooldown_active")),
            "full_universe_discovery_ran_this_cycle": False,
        },
        "broad_universe_diagnostics": {
            "master_universe_count": len(universe),
            "fresh_ltp_count": sum(1 for row in ltp.values() if row.get("fresh")),
            "stale_ltp_count": rejected.get("STALE_LTP", 0),
            "missing_ltp_count": rejected.get("MISSING_LTP", 0),
            "not_scanned_by_design_count": rejected.get("NOT_SCANNED_BY_DESIGN", 0),
            "scanned_fraction": round(scanned_ltp_count / len(universe), 4) if universe else 0.0,
            "full_universe_discovery_ran_this_cycle": False,
            "note": "Broad universe is master reference only. Active/Final30 symbols are the trading universe.",
            "status": (
                "FULLY_SCANNED" if rejected.get("NOT_SCANNED_BY_DESIGN", 0) == 0
                else "NOT_SCANNED_BY_DESIGN" if rejected.get("NOT_SCANNED_BY_DESIGN", 0) >= scanned_ltp_count
                else "PARTIALLY_SCANNED"
            ),
        },
        "best_rejected_candidates": best_rejected[:20],
        "duration_ms": int((datetime.now(timezone.utc) - started).total_seconds() * 1000),
        "config": {
            "final_count": final_count,
            "stage1_max_symbols": stage1_limit,
            "stage2_max_symbols": stage2_limit,
            "min_price": min_price,
            "max_price": max_price,
            "min_turnover": min_turnover,
            "max_spread_bps": max_spread,
            "min_candle_count": min_candles,
            "min_atr_pct": min_atr,
            "active_windows": getattr(cfg, "nse_scanner_active_windows", ""),
            "slow_window": getattr(cfg, "nse_scanner_slow_window", ""),
            "no_new_entry_after": getattr(cfg, "nse_scanner_no_new_entry_after", ""),
        },
    }
    candidates_payload = {"timestamp": snapshot["timestamp"], "symbols": snapshot["selected_candidates"], "candidates": selected}
    write_json(SCAN_SNAPSHOT_FILE, snapshot)
    write_json(SCAN_CANDIDATES_FILE, candidates_payload)
    return {**snapshot, "candidates": selected}


def latest_scan() -> dict[str, Any]:
    return read_json(SCAN_SNAPSHOT_FILE, {}) or {}


def scanner_universe_for_strategy(cfg) -> dict[str, Any]:
    if not scanner_enabled(cfg):
        return {}
    try:
        from app.universe_discovery import FALLBACK_SOURCE, runtime_candidates

        runtime = runtime_candidates(cfg, allow_fallback_scan=True)
        if runtime.get("candidates"):
            candidates = normalize_candidates(runtime.get("candidates"))
            meta = []
            symbols = []
            for row in candidates:
                symbol = candidate_symbol(row)
                if not symbol:
                    continue
                symbols.append(symbol)
                ltp_available = row.get("ltp") not in {None, ""}
                meta.append(
                    {
                        "symbol": symbol,
                        "security_id": row.get("security_id"),
                        "ltp": row.get("ltp"),
                        "ltp_available": ltp_available,
                        "ltp_timestamp": row.get("timestamp"),
                        "data_freshness_status": "FRESH" if ltp_available else "UNKNOWN",
                        "liquidity_score": row.get("turnover") or row.get("static_turnover") or row.get("liquidity_score") or 0,
                        "scanner_score": row.get("adjusted_scanner_score") or row.get("scanner_score"),
                        "skip_reason": None if ltp_available else INCOMPLETE_DATA_REASON,
                        "candidate_normalization_applied": True,
                    }
                )
            trade_data = _final30_trade_data_status(symbols, cfg)
            ready = set(trade_data.get("ready_symbols") or [])
            ready_meta = [row for row in meta if str(row.get("symbol") or "").upper() in ready]
            ready_symbols = [row.get("symbol") for row in ready_meta if row.get("symbol")]
            block_reason = trade_data.get("exact_blocker")
            common = {
                "source": runtime.get("source") or FALLBACK_SOURCE,
                "symbols": ready_symbols,
                "meta": ready_meta,
                "total_symbols_loaded": len(symbols),
                "scanner": runtime.get("payload"),
                "degraded_universe_mode": len(ready_symbols) < int(getattr(cfg, "nse_scanner_final_count", 30) or 30),
                "stale_data_status": "FRESH",
                "final_30_lock_status": runtime.get("final_30_lock_status"),
                "full_universe_discovery_ran_this_cycle": False,
                "runtime_scan_symbols_count": len(symbols),
                "trade_data_ready_count": trade_data.get("trade_data_ready_count"),
                "final30_trade_data": trade_data,
                "data_quality_rejections": trade_data.get("bad_symbols") or [],
            }
            if block_reason:
                return {
                    **common,
                    "block_new_orders": True,
                    "reason": block_reason,
                    "exact_blocker": block_reason,
                }
            return {
                **common,
                "block_new_orders": False,
            }
    except Exception:
        pass

    scan = scan_universe(cfg, cache_only=False)
    candidates = normalize_candidates(scan.get("candidates") or scan.get("selected_candidates") or [])
    if not candidates:
        return {
            "source": "NSE_SCANNER_EMPTY",
            "symbols": [],
            "meta": [],
            "total_symbols_loaded": 0,
            "scanner": scan,
            "degraded_universe_mode": True,
            "stale_data_status": "FRESH",
        }
    meta = []
    symbols = []
    for row in candidates:
        symbol = candidate_symbol(row)
        if not symbol:
            continue
        symbols.append(symbol)
        ltp_available = row.get("ltp") not in {None, ""}
        meta.append(
            {
                "symbol": symbol,
                "security_id": row.get("security_id"),
                "ltp": row.get("ltp"),
                "ltp_available": ltp_available,
                "ltp_timestamp": row.get("timestamp"),
                "data_freshness_status": "FRESH" if ltp_available else "UNKNOWN",
                "liquidity_score": row.get("turnover") or row.get("static_turnover") or 0,
                "scanner_score": row.get("scanner_score"),
                "skip_reason": None if ltp_available else INCOMPLETE_DATA_REASON,
                "candidate_normalization_applied": True,
            }
        )
    return {
        "source": "NSE_SCANNER",
        "symbols": symbols,
        "meta": meta,
        "total_symbols_loaded": len(candidates),
        "scanner": scan,
        "degraded_universe_mode": len(candidates) < int(getattr(cfg, "nse_scanner_final_count", 30) or 30),
        "stale_data_status": "FRESH",
    }
