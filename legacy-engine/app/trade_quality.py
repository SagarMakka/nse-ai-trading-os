from __future__ import annotations

from typing import Any

MODEL_VERSION = "ADVISORY_TRADE_QUALITY_V1"

_WEIGHTS = {
    "data_freshness": 0.20,
    "volatility_quality": 0.15,
    "spread_quality": 0.15,
    "slippage_risk": 0.10,
    "risk_reward_quality": 0.20,
    "capital_safety": 0.10,
    "confidence_quality": 0.10,
}

_PENALTIES: dict[str, float] = {
    "STALE_DATA_RISK": 10.0,
    "CACHE_FALLBACK_RISK": 10.0,
    "GAP_RISK": 8.0,
    "JUMP_RISK": 8.0,
    "HIGH_SPREAD_RISK": 10.0,
    "HIGH_SLIPPAGE_RISK": 8.0,
    "WEAK_RR": 10.0,
    "LOW_CONFIDENCE": 5.0,
    "BLOCKED_CANDIDATE": 15.0,
}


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


def clamp_score(value: float) -> float:
    return max(0.0, min(100.0, float(value)))


def grade_from_score(score: float, missing_count: int = 0) -> str:
    if missing_count >= 4:
        return "UNKNOWN"
    if score >= 85:
        return "A"
    if score >= 70:
        return "B"
    if score >= 50:
        return "C"
    return "D"


def _resolve_field(
    field: str,
    metadata: dict[str, Any] | None,
    candidate: dict[str, Any] | None,
    decision: dict[str, Any] | None,
) -> Any:
    for source in (metadata, candidate, decision):
        if source is not None and field in source:
            val = source[field]
            if val is not None:
                return val
    return None


def _resolve_nested_field(
    outer_field: str,
    inner_field: str,
    metadata: dict[str, Any] | None,
    candidate: dict[str, Any] | None,
    decision: dict[str, Any] | None,
) -> Any:
    for source in (metadata, candidate, decision):
        if source is not None:
            nested = source.get(outer_field)
            if isinstance(nested, dict) and inner_field in nested:
                val = nested[inner_field]
                if val is not None:
                    return val
    return None


def _compute_data_freshness(
    metadata: dict[str, Any] | None,
    candidate: dict[str, Any] | None,
    decision: dict[str, Any] | None,
    used_fields: list[str],
    missing_fields: list[str],
    flags: list[str],
) -> float:
    score_val = _resolve_field("data_freshness_score", metadata, candidate, decision)
    if score_val is not None:
        used_fields.append("data_freshness_score")
        return clamp_score(safe_float(score_val, 50))

    age_seconds = _resolve_field("provider_age_seconds", metadata, candidate, decision)
    if age_seconds is not None:
        used_fields.append("provider_age_seconds")
        age = safe_float(age_seconds, 999)
        if age <= 30:
            return 100.0
        elif age <= 120:
            return 75.0
        return 40.0

    is_stale = _resolve_field("is_stale", metadata, candidate, decision)
    if is_stale is None:
        is_stale = _resolve_field("stale", metadata, candidate, decision)
    if is_stale:
        used_fields.append("is_stale")
        flags.append("STALE_DATA_RISK")
        return 40.0

    cache_fallback = _resolve_field("cache_fallback", metadata, candidate, decision)
    if cache_fallback:
        used_fields.append("cache_fallback")
        flags.append("CACHE_FALLBACK_RISK")
        return 40.0

    provider_state = _resolve_field("provider_readiness_state", metadata, candidate, decision)
    if provider_state is not None:
        used_fields.append("provider_readiness_state")
        state = safe_str(provider_state)
        if "CACHE" in state:
            flags.append("CACHE_FALLBACK_RISK")
        if "STALE" in state:
            flags.append("STALE_DATA_RISK")
        return 20.0

    missing_fields.append("data_freshness_score")
    return 50.0


def _compute_volatility_quality(
    metadata: dict[str, Any] | None,
    candidate: dict[str, Any] | None,
    decision: dict[str, Any] | None,
    used_fields: list[str],
    missing_fields: list[str],
    flags: list[str],
) -> float:
    atr_pct = _resolve_field("atr_pct", metadata, candidate, decision)
    if atr_pct is None:
        atr_pct = _resolve_field("atr_value", metadata, candidate, decision)
    if atr_pct is None:
        atr_pct = _resolve_field("atr", metadata, candidate, decision)

    candle_range = _resolve_field("candle_range_pct", metadata, candidate, decision)

    if atr_pct is not None:
        used_fields.append("atr_pct")
        a = safe_float(atr_pct, 0)
        if a < 0.1:
            flags.append("LOW_VOLATILITY_QUALITY")
            return 40.0
        elif a > 3.0:
            flags.append("VOLATILITY_RISK")
            return 40.0
        elif a <= 1.5:
            return 75.0
        else:
            return 100.0

    if candle_range is not None:
        used_fields.append("candle_range_pct")
        cr = safe_float(candle_range, 0)
        if cr < 0.1:
            flags.append("LOW_VOLATILITY_QUALITY")
            return 40.0
        elif cr > 5.0:
            flags.append("VOLATILITY_RISK")
            return 40.0
        elif cr <= 2.0:
            return 75.0
        else:
            return 100.0

    gap_pct = _resolve_field("price_gap_pct", metadata, candidate, decision)
    if gap_pct is not None:
        used_fields.append("price_gap_pct")
        g = abs(safe_float(gap_pct, 0))
        if g > 2.5:
            flags.append("GAP_RISK")
            return 40.0
        return 75.0

    jump_pct = _resolve_field("price_jump_pct", metadata, candidate, decision)
    if jump_pct is not None:
        used_fields.append("price_jump_pct")
        j = abs(safe_float(jump_pct, 0))
        if j > 3.0:
            flags.append("JUMP_RISK")
            return 40.0
        return 75.0

    missing_fields.append("volatility_quality")
    return 50.0


def _compute_spread_quality(
    metadata: dict[str, Any] | None,
    candidate: dict[str, Any] | None,
    decision: dict[str, Any] | None,
    used_fields: list[str],
    missing_fields: list[str],
    flags: list[str],
) -> float:
    spread_pct = _resolve_field("spread_pct", metadata, candidate, decision)
    spread_ratio = _resolve_field("spread_to_sl_ratio", metadata, candidate, decision)

    if spread_pct is not None:
        used_fields.append("spread_pct")
        s = safe_float(spread_pct, 1)
        if s <= 0.05:
            if spread_ratio is not None and safe_float(spread_ratio, 1) <= 0.15:
                used_fields.append("spread_to_sl_ratio")
                return 100.0
            return 75.0
        elif s <= 0.10:
            if spread_ratio is not None and safe_float(spread_ratio, 1) <= 0.30:
                used_fields.append("spread_to_sl_ratio")
                return 75.0
            return 75.0
        else:
            flags.append("HIGH_SPREAD_RISK")
            if spread_ratio is not None and safe_float(spread_ratio, 1) > 0.30:
                used_fields.append("spread_to_sl_ratio")
                flags.append("SPREAD_CONSUMES_STOP")
            return 40.0

    if spread_ratio is not None:
        used_fields.append("spread_to_sl_ratio")
        r = safe_float(spread_ratio, 1)
        if r > 0.30:
            flags.append("SPREAD_CONSUMES_STOP")
            flags.append("HIGH_SPREAD_RISK")
            return 40.0
        return 75.0

    missing_fields.append("spread_quality")
    return 50.0


def _compute_slippage_risk(
    metadata: dict[str, Any] | None,
    candidate: dict[str, Any] | None,
    decision: dict[str, Any] | None,
    used_fields: list[str],
    missing_fields: list[str],
    flags: list[str],
) -> float:
    slippage = _resolve_field("expected_slippage_bps", metadata, candidate, decision)
    if slippage is None:
        slippage = _resolve_field("entry_slippage_bps", metadata, candidate, decision)
    if slippage is None:
        slippage = _resolve_field("slippage_bps", metadata, candidate, decision)
    if slippage is None:
        slippage = _resolve_nested_field("execution_quality_audit", "entry_slippage_bps", metadata, candidate, decision)

    if slippage is not None:
        used_fields.append("slippage_bps")
        sb = safe_float(slippage, 999)
        if sb <= 5:
            return 100.0
        elif sb <= 15:
            return 75.0
        else:
            flags.append("HIGH_SLIPPAGE_RISK")
            return 40.0

    missing_fields.append("slippage_risk")
    return 50.0


def _compute_risk_reward_quality(
    metadata: dict[str, Any] | None,
    candidate: dict[str, Any] | None,
    decision: dict[str, Any] | None,
    used_fields: list[str],
    missing_fields: list[str],
    flags: list[str],
) -> float:
    rr = _resolve_field("planned_rr", metadata, candidate, decision)
    if rr is None:
        rr = _resolve_field("actual_rr", metadata, candidate, decision)
    if rr is None:
        rr = _resolve_field("risk_reward", metadata, candidate, decision)
    if rr is None:
        rr = _resolve_field("rr", metadata, candidate, decision)

    if rr is not None:
        used_fields.append("risk_reward_ratio")
        r = safe_float(rr, 0)
        if r >= 2.0:
            return 100.0
        elif r >= 1.5:
            return 80.0
        elif r >= 1.0:
            return 50.0
        else:
            flags.append("WEAK_RR")
            return 30.0

    target_pct = _resolve_field("target_pct", metadata, candidate, decision)
    sl_pct = _resolve_field("sl_pct", metadata, candidate, decision)
    if target_pct is not None and sl_pct is not None and safe_float(sl_pct, 0) > 0:
        used_fields.extend(["target_pct", "sl_pct"])
        implied_rr = safe_float(target_pct, 0) / safe_float(sl_pct, 1)
        if implied_rr >= 2.0:
            return 100.0
        elif implied_rr >= 1.5:
            return 80.0
        elif implied_rr >= 1.0:
            return 50.0
        else:
            flags.append("WEAK_RR")
            return 30.0

    missing_fields.append("risk_reward_quality")
    return 50.0


def _compute_capital_safety(
    metadata: dict[str, Any] | None,
    candidate: dict[str, Any] | None,
    decision: dict[str, Any] | None,
    used_fields: list[str],
    missing_fields: list[str],
    flags: list[str],
) -> float:
    notional = _resolve_field("notional", metadata, candidate, decision)
    if notional is None:
        notional = _resolve_field("trade_notional", metadata, candidate, decision)
    max_notional = _resolve_field("max_notional_per_trade", metadata, candidate, decision)
    exposure = _resolve_field("current_exposure", metadata, candidate, decision)
    total_after = _resolve_field("total_exposure_after", metadata, candidate, decision)
    max_exposure = _resolve_field("max_total_exposure", metadata, candidate, decision)
    exposure_pct = _resolve_field("exposure_pct", metadata, candidate, decision)

    if exposure_pct is not None:
        used_fields.append("exposure_pct")
        ep = safe_float(exposure_pct, 100)
        if ep <= 60:
            return 100.0
        elif ep <= 85:
            return 70.0
        else:
            flags.append("CAPITAL_PRESSURE")
            return 30.0

    if notional is not None and max_notional is not None:
        used_fields.extend(["notional", "max_notional_per_trade"])
        ratio = safe_float(notional, 999) / safe_float(max_notional, 1)
        if ratio <= 0.6:
            return 100.0
        elif ratio <= 0.85:
            return 70.0
        else:
            flags.append("CAPITAL_PRESSURE")
            return 30.0

    if exposure is not None and max_exposure is not None:
        used_fields.extend(["current_exposure", "max_total_exposure"])
        ratio = safe_float(exposure, 999) / safe_float(max_exposure, 1)
        if ratio <= 0.6:
            return 100.0
        elif ratio <= 0.85:
            return 70.0
        else:
            flags.append("CAPITAL_PRESSURE")
            return 30.0

    if total_after is not None and max_exposure is not None:
        used_fields.extend(["total_exposure_after", "max_total_exposure"])
        ratio = safe_float(total_after, 999) / safe_float(max_exposure, 1)
        if ratio <= 0.6:
            return 100.0
        elif ratio <= 0.85:
            return 70.0
        else:
            flags.append("CAPITAL_PRESSURE")
            return 30.0

    if notional is not None:
        used_fields.append("notional")
        n = safe_float(notional, 0)
        if n <= 50000:
            return 100.0
        elif n <= 200000:
            return 70.0
        else:
            flags.append("CAPITAL_PRESSURE")
            return 30.0

    if exposure is not None:
        used_fields.append("current_exposure")
        e = safe_float(exposure, 0)
        if e <= 50000:
            return 100.0
        elif e <= 200000:
            return 70.0
        else:
            flags.append("CAPITAL_PRESSURE")
            return 30.0

    missing_fields.append("capital_safety")
    return 50.0


def _compute_confidence_quality(
    metadata: dict[str, Any] | None,
    candidate: dict[str, Any] | None,
    decision: dict[str, Any] | None,
    used_fields: list[str],
    missing_fields: list[str],
    flags: list[str],
) -> float:
    confidence = _resolve_field("confidence", metadata, candidate, decision)
    if confidence is None:
        confidence = _resolve_field("final_strategy_score", metadata, candidate, decision)
    if confidence is None:
        confidence = _resolve_field("score", metadata, candidate, decision)
    if confidence is None:
        confidence = _resolve_field("strategy_score", metadata, candidate, decision)

    if confidence is not None:
        used_fields.append("confidence")
        c = safe_float(confidence, 0)
        if c > 1:
            c = c / 100.0
        c = clamp_score(c * 100.0)
        if c >= 80:
            return 100.0
        elif c >= 60:
            return 75.0
        else:
            flags.append("LOW_CONFIDENCE")
            return 40.0

    missing_fields.append("confidence_quality")
    return 50.0


def advisory_trade_quality(
    candidate: dict[str, Any] | None = None,
    metadata: dict[str, Any] | None = None,
    decision: dict[str, Any] | None = None,
) -> dict[str, Any]:
    used_fields: list[str] = []
    missing_fields: list[str] = []
    flags: list[str] = []

    components = {
        "data_freshness": _compute_data_freshness(metadata, candidate, decision, used_fields, missing_fields, flags),
        "volatility_quality": _compute_volatility_quality(metadata, candidate, decision, used_fields, missing_fields, flags),
        "spread_quality": _compute_spread_quality(metadata, candidate, decision, used_fields, missing_fields, flags),
        "slippage_risk": _compute_slippage_risk(metadata, candidate, decision, used_fields, missing_fields, flags),
        "risk_reward_quality": _compute_risk_reward_quality(metadata, candidate, decision, used_fields, missing_fields, flags),
        "capital_safety": _compute_capital_safety(metadata, candidate, decision, used_fields, missing_fields, flags),
        "confidence_quality": _compute_confidence_quality(metadata, candidate, decision, used_fields, missing_fields, flags),
    }

    score = sum(components[k] * _WEIGHTS[k] for k in _WEIGHTS)

    missing_count = len(missing_fields)
    for flag in flags:
        penalty = _PENALTIES.get(flag, 0.0)
        score -= penalty

    if missing_count >= 3:
        flags.append("MISSING_COMPONENTS")
        score -= 5.0

    blocked = _resolve_field("blocked", metadata, candidate, decision)
    approved = _resolve_field("approved", metadata, candidate, decision)
    if blocked or approved is False:
        flags.append("BLOCKED_CANDIDATE")

    score = clamp_score(score)

    grade = grade_from_score(score, missing_count)

    if grade in ("A", "B") and not any(f in flags for f in (
        "STALE_DATA_RISK", "CACHE_FALLBACK_RISK", "GAP_RISK", "JUMP_RISK",
        "HIGH_SPREAD_RISK", "HIGH_SLIPPAGE_RISK", "WEAK_RR",
        "BLOCKED_CANDIDATE", "MISSING_COMPONENTS",
    )):
        flags.append("STRONG_SETUP")

    return {
        "model_version": MODEL_VERSION,
        "score": score,
        "grade": grade,
        "components": components,
        "flags": sorted(set(flags)),
        "advisory_only": True,
        "used_fields": sorted(set(used_fields)),
        "missing_fields": sorted(set(missing_fields)),
    }


def summarize_trade_quality(score_dict: dict[str, Any]) -> str:
    if not isinstance(score_dict, dict):
        return "TRADE_QUALITY: N/A"
    grade = score_dict.get("grade", "?")
    score_val = score_dict.get("score", 0.0)
    try:
        score_display = f"{float(score_val):.0f}"
    except (TypeError, ValueError):
        score_display = "?"
    flags = score_dict.get("flags", [])
    flag_str = ",".join(flags[:4]) if flags else "none"
    used = len(score_dict.get("used_fields", []))
    missing = len(score_dict.get("missing_fields", []))
    summary = f"TQ grade={grade} score={score_display} flags={flag_str} used={used} missing={missing}"
    if len(summary) > 200:
        summary = summary[:197] + "..."
    return summary
