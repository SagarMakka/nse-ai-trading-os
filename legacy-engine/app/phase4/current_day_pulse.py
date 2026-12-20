from __future__ import annotations

from typing import Any

from app.candle_evidence import current_session_completed_candles
from app.symbol_ltp_freshness import evaluate_symbol_ltp_freshness

MODEL_VERSION = "CURRENT_DAY_MARKET_PULSE_V1"


def safe_float(value: Any, default: float | None = None) -> float | None:
    if value is None:
        return default
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def safe_str(value: Any, default: str = "") -> str:
    if value is None:
        return default
    try:
        return str(value)
    except Exception:
        return default


def safe_list(value: Any, default: list | None = None) -> list:
    if value is None:
        return default if default is not None else []
    if isinstance(value, list):
        return value
    return default if default is not None else []


def clamp_score(value: float, minimum: float = 0.0, maximum: float = 100.0) -> float:
    return max(minimum, min(maximum, float(value)))


def _pick(container: dict, *keys: str) -> Any:
    for k in keys:
        v = container.get(k)
        if v is not None:
            return v
    return None


def _compute_candle_metrics(candles: list | None) -> dict[str, float]:
    if not candles or not isinstance(candles, list):
        return {}
    closes: list[float] = []
    ranges: list[float] = []
    volumes: list[float] = []
    for row in candles[-10:]:
        if not isinstance(row, dict):
            continue
        try:
            close = float(row.get("close", 0))
            high = float(row.get("high", close))
            low = float(row.get("low", close))
            volume = float(row.get("volume", 0) or 0)
            closes.append(close)
            ranges.append(max(0.0, high - low))
            volumes.append(volume)
        except (TypeError, ValueError):
            continue
    if len(closes) < 2:
        return {}
    last = closes[-1]
    first = closes[0]
    price_move_pct = ((last - first) / first * 100.0) if first != 0 else 0.0
    if len(volumes) > 1:
        avg_prev = sum(volumes[:-1]) / len(volumes[:-1])
        volume_ratio = (volumes[-1] / avg_prev) if avg_prev > 0 else 0.0
    else:
        volume_ratio = 0.0
    atr_samples = ranges[-5:]
    atr_value = sum(atr_samples) / len(atr_samples) if atr_samples else 0.0
    atr_expansion_pct = (atr_value / last * 100.0) if last != 0 else 0.0
    return {
        "price_move_pct": round(price_move_pct, 4),
        "volume_ratio": round(volume_ratio, 4),
        "atr_expansion_pct": round(atr_expansion_pct, 4),
    }


def generate_pulse_candidates(
    symbols: list | None = None,
    ltp_cache: dict | None = None,
    candle_cache: dict | None = None,
    quote_cache: dict | None = None,
    sector_map: dict | None = None,
) -> list[dict]:
    sym_list = safe_list(symbols, [])
    if not sym_list:
        return []
    ltp_prices = ltp_cache.get("prices", {}) if isinstance(ltp_cache, dict) else {}
    quotes = quote_cache if isinstance(quote_cache, dict) else {}
    if not quotes and isinstance(ltp_cache, dict):
        quotes = ltp_cache.get("quotes", {}) if isinstance(ltp_cache.get("quotes"), dict) else {}
    candle_data = candle_cache if isinstance(candle_cache, dict) else {}
    results: list[dict] = []
    for symbol in sym_list:
        try:
            sd: dict = {"symbol": symbol}
            freshness = evaluate_symbol_ltp_freshness(
                str(symbol),
                ltp_cache,
                price_overrides=ltp_prices,
            )
            ltp_is_fresh = bool(freshness.get("fresh"))
            if ltp_is_fresh:
                sd["ltp"] = freshness.get("price")
            candle_entry = candle_data.get(symbol, {})
            candles = current_session_completed_candles(candle_entry)["candles"]
            if len(candles) >= 2:
                metrics = _compute_candle_metrics(candles)
                if metrics:
                    sd["price_move_pct"] = metrics["price_move_pct"]
                    sd["volume_ratio"] = metrics["volume_ratio"]
                    sd["atr_expansion_pct"] = metrics["atr_expansion_pct"]
            if ltp_is_fresh and isinstance(quotes, dict):
                quote = quotes.get(symbol, {})
                if isinstance(quote, dict):
                    spread = safe_float(quote.get("spread_pct") or quote.get("spread"), None)
                    if spread is not None:
                        sd["spread_bps"] = spread * 100.0
                    liq = safe_float(quote.get("liquidity_score"), None)
                    if liq is not None:
                        sd["liquidity_score"] = liq
            sector = safe_str(sector_map.get(symbol)) if sector_map and isinstance(sector_map, dict) else ""
            if sector:
                sd["sector"] = sector
            candidate = score_pulse_candidate(symbol_data=sd)
            candidate["source"] = "CURRENT_DAY_PULSE"
            results.append(candidate)
        except Exception:
            results.append({
                "symbol": symbol,
                "pulse_score": 0.0,
                "source": "CURRENT_DAY_PULSE",
                "evidence": [],
                "warnings": ["FAILED_PULSE_GENERATION"],
                "advisory_only": True,
            })
    return results


def build_scan_scope(
    symbols: list | None = None,
    max_symbols: int = 30,
    source: str = "FINAL30_ONLY",
    dhan_calls_made: int = 0,
) -> dict:
    sym_list = safe_list(symbols, [])
    count = len(sym_list)
    bounded = count <= max_symbols and max_symbols > 0
    full_scan = count > max_symbols
    cb_used = count if count <= max_symbols else max_symbols
    resolved_source = source if sym_list else "DATA_INSUFFICIENT"
    return {
        "source": resolved_source,
        "symbol_count": count,
        "max_symbols": max_symbols,
        "dhan_calls_made": dhan_calls_made,
        "call_budget_used": cb_used,
        "bounded": bounded,
        "full_scan_detected": full_scan,
        "advisory_only": True,
    }


def _make_call_budget(
    dhan_calls_made: int = 0,
    runtime_dhan_calls_allowed: int = 0,
) -> dict:
    exceeded = dhan_calls_made > runtime_dhan_calls_allowed
    if exceeded:
        status = "BLOCKING"
        warns = ["DHAN_CALL_BUDGET_EXCEEDED"]
    elif dhan_calls_made > 0 and dhan_calls_made == runtime_dhan_calls_allowed and runtime_dhan_calls_allowed > 0:
        status = "WARNING"
        warns = ["DHAN_CALL_BUDGET_AT_LIMIT"]
    else:
        status = "OK"
        warns = []
    return {
        "runtime_dhan_calls_allowed": runtime_dhan_calls_allowed,
        "dhan_calls_made": dhan_calls_made,
        "within_budget": not exceeded,
        "budget_status": status,
        "warnings": warns,
    }


def score_pulse_candidate(
    symbol_data: dict | None = None,
    sector_context: dict | None = None,
) -> dict:
    sd = symbol_data or {}
    sc = sector_context or {}

    symbol = safe_str(sd.get("symbol"), "UNKNOWN")

    price_move = safe_float(_pick(sd, "price_move_pct", "change_pct", "day_change_pct"), None)
    volume_ratio = safe_float(_pick(sd, "volume_ratio", "volume_acceleration"), None)
    atr_exp = safe_float(_pick(sd, "atr_expansion_pct", "range_expansion_pct"), None)
    gap = safe_float(sd.get("gap_pct"), None)
    rel_strength = safe_float(sd.get("relative_strength"), None)
    spread = safe_float(sd.get("spread_bps"), None)
    liq = safe_float(sd.get("liquidity_score"), None)
    sector = safe_str(_pick(sd, "sector"), "")
    if not sector and sc:
        sector = safe_str(sc.get(symbol), "")
    sector_score = safe_float(sd.get("sector_score"), None)

    evidence: list[str] = []
    warnings: list[str] = []
    score = 50.0

    if price_move is not None:
        abs_move = abs(price_move)
        if abs_move >= 2.0:
            score += 20.0
            evidence.append(f"price_move_pct={price_move:.2f}% strong move")
        elif abs_move >= 1.0:
            score += 10.0
            evidence.append(f"price_move_pct={price_move:.2f}% moderate move")
        elif abs_move >= 0.5:
            score += 5.0
            evidence.append(f"price_move_pct={price_move:.2f}% small move")
    else:
        warnings.append("PRICE_MOVE_MISSING")

    if volume_ratio is not None:
        if volume_ratio >= 2.0:
            score += 15.0
            evidence.append(f"volume_ratio={volume_ratio:.2f}x high volume")
        elif volume_ratio >= 1.5:
            score += 10.0
            evidence.append(f"volume_ratio={volume_ratio:.2f}x above avg")
        elif volume_ratio >= 1.2:
            score += 5.0
            evidence.append(f"volume_ratio={volume_ratio:.2f}x slightly elevated")
    else:
        warnings.append("VOLUME_RATIO_MISSING")

    if atr_exp is not None:
        if atr_exp >= 20.0:
            score += 15.0
            evidence.append(f"atr_expansion={atr_exp:.1f}% high expansion")
        elif atr_exp >= 10.0:
            score += 10.0
            evidence.append(f"atr_expansion={atr_exp:.1f}% moderate expansion")
        elif atr_exp >= 5.0:
            score += 5.0
            evidence.append(f"atr_expansion={atr_exp:.1f}% low expansion")
    else:
        warnings.append("ATR_EXPANSION_MISSING")

    if rel_strength is not None:
        if rel_strength >= 1.2:
            score += 15.0
            evidence.append(f"relative_strength={rel_strength:.2f} strong")
        elif rel_strength >= 1.1:
            score += 10.0
            evidence.append(f"relative_strength={rel_strength:.2f} above avg")
        elif rel_strength >= 1.05:
            score += 5.0
            evidence.append(f"relative_strength={rel_strength:.2f} slightly above avg")
    else:
        warnings.append("RELATIVE_STRENGTH_MISSING")

    if sector_score is not None:
        if sector_score >= 70.0:
            score += 10.0
            evidence.append(f"sector_score={sector_score:.1f} strong sector")
        elif sector_score >= 50.0:
            score += 5.0
            evidence.append(f"sector_score={sector_score:.1f} moderate sector")
    else:
        warnings.append("SECTOR_SCORE_MISSING")

    if spread is not None:
        if spread >= 50.0:
            score -= 15.0
            warnings.append(f"HIGH_SPREAD: {spread:.0f} bps")
        elif spread >= 30.0:
            score -= 10.0
            warnings.append(f"ELEVATED_SPREAD: {spread:.0f} bps")
        elif spread >= 15.0:
            score -= 5.0
            warnings.append(f"MODERATE_SPREAD: {spread:.0f} bps")
    else:
        warnings.append("SPREAD_BPS_MISSING")

    if liq is not None:
        if liq < 30.0:
            score -= 15.0
            warnings.append(f"LOW_LIQUIDITY: score={liq:.1f}")
        elif liq < 50.0:
            score -= 10.0
            warnings.append(f"MODERATE_LIQUIDITY: score={liq:.1f}")
        elif liq < 70.0:
            score -= 5.0
            warnings.append(f"ADEQUATE_LIQUIDITY: score={liq:.1f}")
        else:
            evidence.append(f"liquidity_score={liq:.1f} good")
    else:
        warnings.append("LIQUIDITY_SCORE_MISSING")

    if gap is not None and abs(gap) >= 3.0:
        if volume_ratio is None or volume_ratio < 1.5:
            warnings.append(f"LARGE_GAP={gap:.2f}% without supporting volume")

    pulse = clamp_score(score)

    return {
        "symbol": symbol,
        "pulse_score": pulse,
        "price_move_pct": price_move,
        "volume_ratio": volume_ratio,
        "atr_expansion_pct": atr_exp,
        "gap_pct": gap,
        "relative_strength": rel_strength,
        "spread_bps": spread,
        "liquidity_score": liq,
        "sector": sector,
        "sector_score": sector_score,
        "evidence": evidence,
        "warnings": warnings,
        "advisory_only": True,
    }


def summarize_sector_rotation(candidates: list | None = None) -> dict:
    cand_list = safe_list(candidates, [])
    if not cand_list:
        return {
            "leading_sectors": [],
            "lagging_sectors": [],
            "rotation_signal": "UNKNOWN",
            "sector_scores": {},
            "warnings": ["NO_CANDIDATE_DATA"],
            "advisory_only": True,
        }

    sector_data: dict[str, dict[str, Any]] = {}
    for c in cand_list:
        sec = safe_str(c.get("sector"), "")
        if not sec:
            continue
        if sec not in sector_data:
            sector_data[sec] = {"count": 0, "total_pulse": 0.0, "total_move": 0.0, "move_count": 0}
        sector_data[sec]["count"] += 1
        ps = safe_float(c.get("pulse_score"), 0.0) or 0.0
        sector_data[sec]["total_pulse"] += ps
        pm = safe_float(c.get("price_move_pct"), None)
        if pm is not None:
            sector_data[sec]["total_move"] += pm
            sector_data[sec]["move_count"] += 1

    if not sector_data:
        return {
            "leading_sectors": [],
            "lagging_sectors": [],
            "rotation_signal": "UNKNOWN",
            "sector_scores": {},
            "warnings": ["NO_SECTOR_DATA"],
            "advisory_only": True,
        }

    sector_scores: dict[str, float] = {}
    for sec, sd in sector_data.items():
        avg_pulse = sd["total_pulse"] / sd["count"] if sd["count"] > 0 else 0.0
        sector_scores[sec] = round(avg_pulse, 1)

    sorted_secs = sorted(sector_scores.items(), key=lambda x: x[1], reverse=True)

    all_scores = [s[1] for s in sorted_secs]
    avg_all = sum(all_scores) / len(all_scores) if all_scores else 50.0
    threshold = 10.0

    leading = [s[0] for s in sorted_secs if s[1] > avg_all + threshold]
    lagging = [s[0] for s in sorted_secs if s[1] < avg_all - threshold]

    above_60 = sum(1 for s in all_scores if s >= 60.0)
    below_40 = sum(1 for s in all_scores if s < 40.0)
    total = len(all_scores)

    if leading and lagging:
        signal = "STRONG_SECTOR_ROTATION"
    elif above_60 >= total * 0.6:
        signal = "BROAD_STRENGTH"
    elif below_40 >= total * 0.6:
        signal = "BROAD_WEAKNESS"
    else:
        signal = "RANGE_BOUND"

    warns: list[str] = []
    if leading and lagging:
        warns.append("SECTOR_ROTATION_DETECTED")

    return {
        "leading_sectors": leading,
        "lagging_sectors": lagging,
        "rotation_signal": signal,
        "sector_scores": sector_scores,
        "warnings": warns,
        "advisory_only": True,
    }


def _normalize_symbol_stats(
    symbols: list | None,
    symbol_stats: dict | list | None,
    sector_map: dict | None,
) -> tuple[list[dict], list[str]]:
    warnings: list[str] = []
    result: list[dict] = []

    sym_list = safe_list(symbols, [])

    if isinstance(symbol_stats, dict):
        if sym_list:
            for sym in sym_list:
                entry = symbol_stats.get(sym)
                if entry and isinstance(entry, dict):
                    entry = dict(entry)
                    if "symbol" not in entry:
                        entry["symbol"] = sym
                    result.append(entry)
        else:
            for sym, entry in symbol_stats.items():
                if isinstance(entry, dict):
                    entry = dict(entry)
                    if "symbol" not in entry:
                        entry["symbol"] = sym
                    result.append(entry)
    elif isinstance(symbol_stats, list):
        for entry in symbol_stats:
            if isinstance(entry, dict):
                result.append(dict(entry))

    if not result:
        warnings.append("NO_USABLE_SYMBOL_STATS")

    return result, warnings


def current_day_market_pulse(
    symbols: list | None = None,
    symbol_stats: dict | list | None = None,
    sector_map: dict | None = None,
    provider_context: dict | None = None,
    call_budget: dict | None = None,
) -> dict:
    warnings: list[str] = []
    pc = provider_context or {}
    cb = call_budget or {}

    max_syms = safe_float(cb.get("max_symbols"), 30.0)
    max_syms_int = int(max_syms) if max_syms else 30
    dhan_calls = int(safe_float(cb.get("dhan_calls_made"), 0.0) or 0)

    scope = build_scan_scope(
        symbols=symbols,
        max_symbols=max_syms_int,
        source=safe_str(cb.get("source"), "FINAL30_ONLY"),
        dhan_calls_made=dhan_calls,
    )

    scope_warnings: list[str] = []
    status = "OK"

    if scope.get("full_scan_detected"):
        scope_warnings.append("FULL_SCAN_SCOPE_BLOCKED")
        status = "BLOCKING"

    runtime_allowed = int(safe_float(cb.get("runtime_dhan_calls_allowed"), 0.0) or 0)
    cb_result = _make_call_budget(
        dhan_calls_made=dhan_calls,
        runtime_dhan_calls_allowed=runtime_allowed,
    )
    if cb_result["budget_status"] == "BLOCKING":
        status = "BLOCKING"
    if cb_result["warnings"]:
        scope_warnings.extend(cb_result["warnings"])

    norm_stats, norm_warnings = _normalize_symbol_stats(symbols, symbol_stats, sector_map)
    warnings.extend(norm_warnings)

    is_stale = pc.get("stale") or pc.get("is_stale") or False
    cache_fallback = pc.get("cache_fallback") or False
    data_age = safe_float(_pick(pc, "data_age_seconds"), None)

    if is_stale:
        warnings.append("STALE_PROVIDER_DATA")
        if status == "OK":
            status = "WARNING"
    if cache_fallback:
        warnings.append("CACHE_FALLBACK_DATA")
        if status == "OK":
            status = "WARNING"
    if data_age is not None and data_age > 300:
        warnings.append(f"HIGH_DATA_AGE: {data_age:.0f}s")
        if status == "OK":
            status = "WARNING"

    candidates: list[dict] = []
    for sd in norm_stats:
        sym = safe_str(sd.get("symbol"), "")
        sector_ctx: dict = {}
        if sector_map and isinstance(sector_map, dict) and sym:
            sector_ctx = {sym: sector_map.get(sym, "")}
        candidate = score_pulse_candidate(
            symbol_data=sd,
            sector_context=sector_ctx if sector_ctx else None,
        )
        candidates.append(candidate)

    candidates.sort(key=lambda c: -(safe_float(c.get("pulse_score"), 0.0) or 0.0))

    sector_summary = summarize_sector_rotation(candidates)

    if not symbols and not norm_stats:
        if status != "BLOCKING":
            status = "DATA_INSUFFICIENT"
        scope["source"] = "DATA_INSUFFICIENT"
    if not candidates:
        if status != "BLOCKING":
            status = "DATA_INSUFFICIENT"
        scope["source"] = "DATA_INSUFFICIENT"

    for w in scope_warnings:
        if w not in warnings:
            warnings.append(w)

    for w in sector_summary.get("warnings", []):
        if w not in warnings:
            warnings.append(w)

    candidate_warnings_found = False
    for c in candidates:
        for w in c.get("warnings", []):
            if w not in warnings:
                warnings.append(w)
                candidate_warnings_found = True
    if candidate_warnings_found and status == "OK":
        status = "WARNING"

    return {
        "model_version": MODEL_VERSION,
        "status": status,
        "scan_scope": scope,
        "call_budget": cb_result,
        "pulse_candidates": candidates,
        "sector_summary": sector_summary,
        "warnings": warnings,
        "advisory_only": True,
    }


def summarize_current_day_pulse(pulse: dict) -> str:
    if not isinstance(pulse, dict):
        return "CURRENT_DAY_PULSE: no data"
    status = safe_str(pulse.get("status"), "?")
    scope = pulse.get("scan_scope", {})
    if isinstance(scope, dict):
        sym_count = scope.get("symbol_count", "?")
    else:
        sym_count = "?"
    candidates = safe_list(pulse.get("pulse_candidates"), [])
    top_count = min(3, len(candidates))
    top_str = ""
    if top_count > 0:
        top_syms = []
        for i in range(top_count):
            c = candidates[i]
            sym = safe_str(c.get("symbol"), "?")
            ps = c.get("pulse_score")
            ps_str = f"{ps:.1f}" if isinstance(ps, (int, float)) else "?"
            top_syms.append(f"{sym}({ps_str})")
        top_str = " Top: " + ", ".join(top_syms)
    warns = safe_list(pulse.get("warnings"))
    warn_str = f" Warnings: {'; '.join(warns)}" if warns else ""
    sec = pulse.get("sector_summary", {})
    if isinstance(sec, dict):
        signal = safe_str(sec.get("rotation_signal"), "?")
    else:
        signal = "?"
    return f"Pulse Status: {status} Symbols: {sym_count} Rotation: {signal}{top_str}{warn_str}"
