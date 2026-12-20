from __future__ import annotations

from typing import Any

MODEL_VERSION = "MARKET_REGIME_ENGINE_V1"

_PLAYBOOK_MAP: dict[str, dict[str, list[str]]] = {
    "TRENDING_UP": {
        "allowed": ["RS_MOMENTUM", "VWAP_PULLBACK", "BREAKOUT_CONTINUATION"],
        "blocked": ["GAP_FADE_AGGRESSIVE"],
    },
    "TRENDING_DOWN": {
        "allowed": ["SHORT_AVOIDANCE", "DEFENSIVE_NO_TRADE", "MEAN_REVERSION_SMALL"],
        "blocked": ["LONG_BREAKOUT_AGGRESSIVE"],
    },
    "RANGE_BOUND": {
        "allowed": ["MEAN_REVERSION", "RANGE_BREAKOUT_WAIT"],
        "blocked": ["AGGRESSIVE_TREND_FOLLOW"],
    },
    "VOLATILE": {
        "allowed": ["VOLATILITY_FILTERED_SETUP", "DEFENSIVE_NO_TRADE"],
        "blocked": ["LOW_STOP_TIGHT_ENTRY"],
    },
    "WEAK": {
        "allowed": ["NO_TRADE_REVIEW", "DEFENSIVE_NO_TRADE"],
        "blocked": ["MOMENTUM_CHASE"],
    },
    "MIXED": {
        "allowed": ["WAIT_FOR_CONFIRMATION"],
        "blocked": ["HIGH_CONVICTION_TREND"],
    },
    "DATA_INSUFFICIENT": {
        "allowed": ["NO_TRADE_REVIEW"],
        "blocked": ["ALL_AGGRESSIVE_PLAYBOOKS"],
    },
}

_ALL_BLOCKED_AGGRESSIVE = [
    "GAP_FADE_AGGRESSIVE", "LONG_BREAKOUT_AGGRESSIVE", "AGGRESSIVE_TREND_FOLLOW",
    "LOW_STOP_TIGHT_ENTRY", "MOMENTUM_CHASE", "HIGH_CONVICTION_TREND",
]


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


def _make_result(regime: str, confidence: float, evidence: list[str],
                 invalidating_evidence: list[str], metrics: dict,
                 warnings: list[str]) -> dict:
    pb = _PLAYBOOK_MAP.get(regime, _PLAYBOOK_MAP["DATA_INSUFFICIENT"])
    confidence = clamp_score(confidence)
    if regime == "DATA_INSUFFICIENT":
        regime_quality = "DATA_INSUFFICIENT"
    elif confidence >= 70:
        regime_quality = "HIGH"
    elif confidence >= 45:
        regime_quality = "MEDIUM"
    else:
        regime_quality = "LOW"
    if warnings and regime_quality not in ("DATA_INSUFFICIENT", "LOW"):
        regime_quality = "MEDIUM" if regime_quality == "HIGH" else regime_quality
    return {
        "model_version": MODEL_VERSION,
        "regime": regime,
        "confidence": confidence,
        "regime_quality": regime_quality,
        "evidence": evidence,
        "invalidating_evidence": invalidating_evidence,
        "allowed_playbooks": list(pb["allowed"]),
        "blocked_playbooks": list(pb["blocked"]),
        "metrics": dict(metrics),
        "warnings": list(warnings),
        "advisory_only": True,
    }


def classify_market_regime(
    market_context: dict[str, Any] | None = None,
    final30_stats: dict[str, Any] | None = None,
    candles: Any = None,
) -> dict:
    mc = market_context or {}
    f30 = final30_stats or {}

    evidence: list[str] = []
    invalidating: list[str] = []
    metrics: dict[str, Any] = {}
    warnings: list[str] = []

    has_candles = candles is not None
    if has_candles and isinstance(candles, dict):
        for k, v in candles.items():
            safe_k = safe_str(k)
            if safe_k:
                metrics[f"candle_{safe_k}"] = v

    valid_count = safe_float(_pick(f30, "valid_symbol_count", "symbol_count"), 0)
    metrics["valid_symbol_count"] = valid_count

    if valid_count < 5:
        msg = f"valid_symbol_count={valid_count} < 5"
        evidence.append(msg)
        invalidating.append("Insufficient symbols for regime classification")
        warnings.append("DATA_INSUFFICIENT: too few symbols")
        return _make_result("DATA_INSUFFICIENT", 20.0, evidence, invalidating, metrics, warnings)

    provider_status = safe_str(_pick(mc, "provider_status", "provider_readiness_state", "provider_state"))
    if provider_status and "unavailable" in provider_status.lower():
        evidence.append(f"Provider status: {provider_status}")
        invalidating.append("Provider unavailable")
        warnings.append("DATA_INSUFFICIENT: provider unavailable")
        return _make_result("DATA_INSUFFICIENT", 15.0, evidence, invalidating, metrics, warnings)

    breadth_pct = safe_float(_pick(mc, "breadth_pct", "advance_decline_ratio"), None)
    adv_count = safe_float(_pick(f30, "advancing_count"), None)
    dec_count = safe_float(_pick(f30, "declining_count"), None)

    avg_change_pct = safe_float(_pick(f30, "avg_change_pct", "median_change_pct"), None)
    if avg_change_pct is None:
        avg_change_pct = safe_float(_pick(mc, "avg_change_pct"), None)

    avg_atr_pct = safe_float(_pick(f30, "avg_atr_pct"), None)
    if avg_atr_pct is None:
        avg_atr_pct = safe_float(_pick(mc, "avg_atr_pct"), None)

    avg_range_pct = safe_float(_pick(f30, "avg_range_pct"), None)
    if avg_range_pct is None:
        avg_range_pct = safe_float(_pick(mc, "avg_range_pct"), None)

    avg_volume_ratio = safe_float(_pick(f30, "avg_volume_ratio"), None)
    if avg_volume_ratio is None:
        avg_volume_ratio = safe_float(_pick(mc, "volume_ratio"), None)

    high_range_count = safe_float(_pick(f30, "high_range_count"), None)
    gap_count = safe_float(_pick(f30, "gap_count"), None)
    jump_count = safe_float(_pick(f30, "jump_count"), None)

    strong_up_count = safe_float(_pick(f30, "strong_up_count"), None)
    strong_down_count = safe_float(_pick(f30, "strong_down_count"), None)

    trend_score = safe_float(_pick(mc, "trend_score"), None)
    volatility_score = safe_float(_pick(mc, "volatility_score"), None)

    breadth_pct_from_counts: float | None = None
    if adv_count is not None and dec_count is not None and (adv_count + dec_count) > 0:
        breadth_pct_from_counts = (adv_count / (adv_count + dec_count)) * 100.0
        metrics["breadth_pct_from_adv_dec"] = round(breadth_pct_from_counts, 2)

    final_breadth = breadth_pct if breadth_pct is not None else breadth_pct_from_counts
    if final_breadth is not None:
        metrics["breadth_pct"] = round(final_breadth, 2)

    if avg_change_pct is not None:
        metrics["avg_change_pct"] = round(avg_change_pct, 4)
    if avg_range_pct is not None:
        metrics["avg_range_pct"] = round(avg_range_pct, 4)
    if avg_atr_pct is not None:
        metrics["avg_atr_pct"] = round(avg_atr_pct, 4)
    if avg_volume_ratio is not None:
        metrics["avg_volume_ratio"] = round(avg_volume_ratio, 4)
    if trend_score is not None:
        metrics["trend_score"] = round(trend_score, 4)
    if volatility_score is not None:
        metrics["volatility_score"] = round(volatility_score, 4)

    is_stale = mc.get("is_stale", False) or mc.get("stale", False)
    cache_fallback = mc.get("cache_fallback", False)
    data_freshness = safe_str(_pick(mc, "data_freshness", "freshness", "data_status"))
    if is_stale or cache_fallback:
        warnings.append("STALE_OR_CACHE_DATA")
        evidence.append("Using stale/cache fallback data — regime confidence reduced")
    if data_freshness and "stale" in data_freshness.lower():
        if "STALE_OR_CACHE_DATA" not in warnings:
            warnings.append("STALE_OR_CACHE_DATA")
    if data_freshness and "cache" in data_freshness.lower():
        if "STALE_OR_CACHE_DATA" not in warnings:
            warnings.append("STALE_OR_CACHE_DATA")

    regime_confidences: dict[str, float] = {}

    score_trending_up = 0.0
    score_trending_down = 0.0
    score_volatile = 0.0
    score_range_bound = 0.0
    score_weak = 0.0
    trending_up_evidence: list[str] = []
    trending_down_evidence: list[str] = []
    volatile_evidence: list[str] = []
    range_bound_evidence: list[str] = []
    weak_evidence: list[str] = []

    is_volatile = False
    if avg_range_pct is not None and avg_range_pct >= 2.5:
        score_volatile += 35.0
        volatile_evidence.append(f"avg_range_pct={avg_range_pct:.2f}% >= 2.5%")
    if avg_atr_pct is not None and avg_atr_pct >= 2.0:
        score_volatile += 30.0
        volatile_evidence.append(f"avg_atr_pct={avg_atr_pct:.2f}% >= 2.0%")
    if high_range_count is not None and high_range_count >= 15:
        score_volatile += 25.0
        volatile_evidence.append(f"high_range_count={high_range_count:.0f} >= 15")
    elif high_range_count is not None and high_range_count >= 8:
        score_volatile += 15.0
        volatile_evidence.append(f"high_range_count={high_range_count:.0f} >= 8")
    if gap_count is not None and gap_count >= 5:
        score_volatile += 10.0
        volatile_evidence.append(f"gap_count={gap_count:.0f} >= 5")
    if jump_count is not None and jump_count >= 5:
        score_volatile += 10.0
        volatile_evidence.append(f"jump_count={jump_count:.0f} >= 5")
    if volatility_score is not None:
        if volatility_score >= 70:
            score_volatile += 25.0
            volatile_evidence.append(f"volatility_score={volatility_score:.1f} >= 70")
        elif volatility_score >= 50:
            score_volatile += 15.0
            volatile_evidence.append(f"volatility_score={volatility_score:.1f} >= 50")

    is_trending_up = False
    is_trending_down = False

    if final_breadth is not None:
        if final_breadth >= 60:
            score_trending_up += 30.0
            trending_up_evidence.append(f"breadth_pct={final_breadth:.1f}% >= 60%")
        elif final_breadth >= 55:
            score_trending_up += 15.0
            trending_up_evidence.append(f"breadth_pct={final_breadth:.1f}% >= 55%")
        if final_breadth <= 40:
            score_trending_down += 30.0
            trending_down_evidence.append(f"breadth_pct={final_breadth:.1f}% <= 40%")
        elif final_breadth <= 45:
            score_trending_down += 15.0
            trending_down_evidence.append(f"breadth_pct={final_breadth:.1f}% <= 45%")

    if strong_up_count is not None and dec_count is not None and dec_count > 0:
        ratio = strong_up_count / dec_count if dec_count else 0
        if ratio >= 2.0:
            score_trending_up += 25.0
            trending_up_evidence.append(f"strong_up/declining ratio={ratio:.2f} >= 2.0")
        elif ratio >= 1.5:
            score_trending_up += 15.0
            trending_up_evidence.append(f"strong_up/declining ratio={ratio:.2f} >= 1.5")

    if strong_down_count is not None and adv_count is not None and adv_count > 0:
        ratio = strong_down_count / adv_count if adv_count else 0
        if ratio >= 2.0:
            score_trending_down += 25.0
            trending_down_evidence.append(f"strong_down/advancing ratio={ratio:.2f} >= 2.0")
        elif ratio >= 1.5:
            score_trending_down += 15.0
            trending_down_evidence.append(f"strong_down/advancing ratio={ratio:.2f} >= 1.5")

    if avg_change_pct is not None:
        if avg_change_pct >= 0.3:
            score_trending_up += 25.0
            trending_up_evidence.append(f"avg_change_pct={avg_change_pct:.2f}% >= 0.3%")
        elif avg_change_pct >= 0.1:
            score_trending_up += 10.0
            trending_up_evidence.append(f"avg_change_pct={avg_change_pct:.2f}% >= 0.1%")
        if avg_change_pct <= -0.3:
            score_trending_down += 25.0
            trending_down_evidence.append(f"avg_change_pct={avg_change_pct:.2f}% <= -0.3%")
        elif avg_change_pct <= -0.1:
            score_trending_down += 10.0
            trending_down_evidence.append(f"avg_change_pct={avg_change_pct:.2f}% <= -0.1%")

    if trend_score is not None:
        if trend_score >= 20:
            score_trending_up += 20.0
            trending_up_evidence.append(f"trend_score={trend_score:.1f} >= 20")
        elif trend_score >= 10:
            score_trending_up += 10.0
            trending_up_evidence.append(f"trend_score={trend_score:.1f} >= 10")
        if trend_score <= -20:
            score_trending_down += 20.0
            trending_down_evidence.append(f"trend_score={trend_score:.1f} <= -20")
        elif trend_score <= -10:
            score_trending_down += 10.0
            trending_down_evidence.append(f"trend_score={trend_score:.1f} <= -10")

    if avg_volume_ratio is not None and avg_volume_ratio < 0.7:
        score_weak += 30.0
        weak_evidence.append(f"avg_volume_ratio={avg_volume_ratio:.2f} < 0.7")
    if avg_volume_ratio is not None and avg_volume_ratio < 0.5:
        score_weak += 15.0
        weak_evidence.append(f"avg_volume_ratio={avg_volume_ratio:.2f} < 0.5 — very low participation")

    if is_stale or cache_fallback:
        score_weak += 20.0
        weak_evidence.append("Data is stale or cache fallback")

    low_participation = (avg_volume_ratio is not None and avg_volume_ratio < 0.7) or is_stale or cache_fallback

    if avg_change_pct is not None and abs(avg_change_pct) < 0.3 and score_volatile < 50 and not low_participation:
        score_range_bound += 30.0
        range_bound_evidence.append(f"avg_change_pct={avg_change_pct:.2f}% near zero")
    if final_breadth is not None and 40 <= final_breadth <= 60 and score_trending_up < 30 and score_trending_down < 30:
        score_range_bound += 20.0
        range_bound_evidence.append(f"breadth balanced at {final_breadth:.1f}%")
    if avg_range_pct is not None and avg_range_pct < 2.0 and score_volatile < 30:
        score_range_bound += 15.0
        range_bound_evidence.append(f"avg_range_pct={avg_range_pct:.2f}% < 2.0%")

    regime_confidences["TRENDING_UP"] = clamp_score(score_trending_up)
    regime_confidences["TRENDING_DOWN"] = clamp_score(score_trending_down)
    regime_confidences["VOLATILE"] = clamp_score(score_volatile)
    regime_confidences["RANGE_BOUND"] = clamp_score(score_range_bound)
    regime_confidences["WEAK"] = clamp_score(score_weak)
    metrics["regime_confidences"] = dict(regime_confidences)

    scores_for_comparison = {
        "TRENDING_UP": score_trending_up,
        "TRENDING_DOWN": score_trending_down,
        "VOLATILE": score_volatile,
        "RANGE_BOUND": score_range_bound,
        "WEAK": score_weak,
    }
    sorted_scores = sorted(scores_for_comparison.items(), key=lambda x: x[1], reverse=True)
    top_regime = sorted_scores[0][0]
    top_score = sorted_scores[0][1]
    second_score = sorted_scores[1][1] if len(sorted_scores) > 1 else 0.0

    if warnings:
        for w in warnings:
            evidence.append(w)

    all_evidence_list: list[str] = (
        trending_up_evidence + 
        trending_down_evidence + 
        volatile_evidence + 
        range_bound_evidence + 
        weak_evidence
    )

    if top_score < 30:
        if not all_evidence_list:
            all_evidence_list.append("No dominant regime signal detected")
        evidence.extend(all_evidence_list)
        invalidating.append("All regime scores below 30 threshold")
        return _make_result("DATA_INSUFFICIENT", 25.0, evidence, invalidating, metrics, warnings)

    is_mixed = (top_score - second_score) < 20.0 and top_score < 65 and second_score >= 20

    if is_mixed:
        conflicting: list[str] = []
        if top_regime == "TRENDING_UP":
            conflicting.extend(trending_up_evidence)
            if score_trending_down >= 20:
                conflicting.append("Contradictory TRENDING_DOWN signal present")
            if score_volatile >= 25:
                conflicting.append("Contradictory VOLATILE signal present")
        elif top_regime == "TRENDING_DOWN":
            conflicting.extend(trending_down_evidence)
            if score_trending_up >= 20:
                conflicting.append("Contradictory TRENDING_UP signal present")
            if score_volatile >= 25:
                conflicting.append("Contradictory VOLATILE signal present")
        elif top_regime == "VOLATILE":
            conflicting.extend(volatile_evidence)
        else:
            conflicting.extend(all_evidence_list if top_regime == "WEAK" else range_bound_evidence)

        for i, r in enumerate(conflicting):
            evidence.append(r) if r not in evidence else None
        invalidating.append(f"Conflicting evidence: top {top_regime} vs next {sorted_scores[1][0]}")
        return _make_result("MIXED", clamp_score(top_score + 15.0), evidence, invalidating, metrics, warnings)

    if top_regime == "TRENDING_UP":
        evidence.extend(trending_up_evidence)
        if score_volatile >= 40:
            invalidating.append(f"Volatility score ({score_volatile:.1f}) may contradict trending up")
            warnings.append("HIGH_VOLATILITY_COUNTERS_TREND")

        if is_stale or cache_fallback:
            invalidating.append("Data staleness reduces regime confidence")

        return _make_result("TRENDING_UP", clamp_score(top_score), evidence, invalidating, metrics, warnings)

    if top_regime == "TRENDING_DOWN":
        evidence.extend(trending_down_evidence)
        if score_volatile >= 40:
            invalidating.append(f"Volatility score ({score_volatile:.1f}) may contradict trending down")
            warnings.append("HIGH_VOLATILITY_COUNTERS_TREND")
        return _make_result("TRENDING_DOWN", clamp_score(top_score), evidence, invalidating, metrics, warnings)

    if top_regime == "VOLATILE":
        evidence.extend(volatile_evidence)
        return _make_result("VOLATILE", clamp_score(top_score), evidence, invalidating, metrics, warnings)

    if top_regime == "RANGE_BOUND":
        evidence.extend(range_bound_evidence)
        return _make_result("RANGE_BOUND", clamp_score(top_score), evidence, invalidating, metrics, warnings)

    if top_regime == "WEAK":
        evidence.extend(weak_evidence)
        if not weak_evidence:
            evidence.append("Low participation or stale/cache data")
        return _make_result("WEAK", clamp_score(top_score), evidence, invalidating, metrics, warnings)

    evidence.append(f"Unclassified regime — best match: {top_regime}")
    return _make_result("MIXED", clamp_score(top_score), evidence, invalidating, metrics, warnings)


def summarize_market_regime(regime_dict: dict) -> str:
    if not isinstance(regime_dict, dict):
        return "MARKET_REGIME: no data"
    regime = safe_str(regime_dict.get("regime"), "?")
    quality = safe_str(regime_dict.get("regime_quality"), "?")
    confidence = regime_dict.get("confidence")
    conf_str = f"{confidence:.1f}" if isinstance(confidence, (int, float)) else "?"
    warns = safe_list(regime_dict.get("warnings"))
    warn_str = f" Warnings: {'; '.join(warns)}" if warns else ""
    return f"Regime: {regime}  Quality: {quality}  Confidence: {conf_str}{warn_str}"
