from __future__ import annotations

import re
from typing import Any

MODEL_VERSION = "PLAYBOOK_ROUTER_V1"

_FAMILY_RULES: list[tuple[set[str], str]] = [
    ({"breakout", "range_breakout", "break_out", "expansion"}, "BREAKOUT"),
    ({"momentum", "vwap", "continuation", "pullback", "trend_follow", "trendfollowing", "trend", "relative_strength"}, "MOMENTUM"),
    ({"mean_reversion", "meanreversion", "reversal", "fade", "contrarian", "revert", "reversion"}, "MEAN_REVERSION"),
    ({"defensive", "no_trade", "avoidance", "avoid", "defend", "protect", "safe", "shelter"}, "DEFENSIVE"),
    ({"wait", "confirmation", "mixed_signal", "mixed", "neutral", "hold", "pause", "sit_out"}, "WAIT_CONFIRMATION"),
]

_REGIME_FAVORED: dict[str, list[str]] = {
    "TRENDING_UP": ["MOMENTUM", "BREAKOUT"],
    "TRENDING_DOWN": ["DEFENSIVE", "MEAN_REVERSION"],
    "RANGE_BOUND": ["MEAN_REVERSION"],
    "VOLATILE": ["DEFENSIVE"],
    "WEAK": ["DEFENSIVE"],
    "MIXED": ["WAIT_CONFIRMATION"],
    "DATA_INSUFFICIENT": ["WAIT_CONFIRMATION", "DEFENSIVE"],
}

_MATURITY_STATES = frozenset({
    "EXPERIMENTAL", "WATCH", "ACTIVE", "DEGRADED", "RETIRED",
})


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


def _infer_family_from_text(text: str) -> str:
    lower = text.lower()
    tokens = re.split(r'[\s_\-]+', lower)
    if "rs" in tokens:
        return "MOMENTUM"
    normalized = lower.replace("-", "_").replace(" ", "_")
    for keywords, family in _FAMILY_RULES:
        for kw in keywords:
            if kw in normalized:
                return family
    return "UNKNOWN"


def _resolve_playbook_family(
    candidate: dict | None,
    regime: dict | None,
) -> str:
    if candidate:
        family = safe_str(candidate.get("playbook_family"))
        if family and family != "UNKNOWN":
            return family

        strat = safe_str(candidate.get("strategy"))
        strat_name = safe_str(candidate.get("strategy_name"))
        sig_type = safe_str(candidate.get("signal_type"))
        combined = f"{strat} {strat_name} {sig_type}"
        if combined.strip():
            inferred = _infer_family_from_text(combined)
            if inferred != "UNKNOWN":
                return inferred

    if regime:
        allowed = safe_list(regime.get("allowed_playbooks"))
        if allowed:
            first = safe_str(allowed[0])
            if first:
                inferred = _infer_family_from_text(first)
                if inferred != "UNKNOWN":
                    return inferred

    return "UNKNOWN"


def _compute_confidence_adjustment(
    trade_quality: dict | None,
    execution_quality: dict | None,
    playbook_memory: dict | None,
) -> float:
    adj = 0.0

    if playbook_memory:
        mem_adj = safe_float(playbook_memory.get("confidence_adjustment"))
        if mem_adj is not None:
            adj += mem_adj

    if trade_quality:
        tq_score = safe_float(trade_quality.get("score"))
        if tq_score is not None:
            if tq_score >= 80:
                adj += 2.0
            elif tq_score < 40:
                adj -= 5.0
        grade = safe_str(trade_quality.get("grade")).upper()
        if grade in ("D", "F", "UNKNOWN"):
            adj -= 2.0

    if execution_quality:
        eq_score = safe_float(execution_quality.get("score"))
        if eq_score is not None and eq_score < 40:
            adj -= 3.0
        flags = safe_list(execution_quality.get("flags"))
        adj -= 2.0 * len(flags)

    return clamp_score(adj, -10.0, 10.0)


def _has_sufficient_candidate_context(candidate: dict | None) -> bool:
    if not candidate:
        return False
    identity_keys = [
        "strategy", "strategy_name", "playbook_id", "playbook_family",
        "signal_type", "direction", "symbol",
    ]
    for key in identity_keys:
        if safe_str(candidate.get(key)):
            return True
    score = safe_float(candidate.get("score"))
    confidence = safe_float(candidate.get("confidence"))
    has_score = score is not None
    has_context = bool(safe_str(candidate.get("symbol")) or safe_str(candidate.get("reason")))
    if has_score and has_context:
        return True
    if confidence is not None and has_context:
        return True
    return False


def route_playbook(
    candidate: dict | None = None,
    regime: dict | None = None,
    trade_quality: dict | None = None,
    execution_quality: dict | None = None,
    market_pulse: dict | None = None,
    playbook_memory: dict | None = None,
) -> dict:
    cand = candidate or {}
    reg = regime or {}
    tq = trade_quality or {}
    eq = execution_quality or {}
    mp = market_pulse or {}
    mem = playbook_memory or {}

    inputs_used: list[str] = []
    if candidate is not None:
        inputs_used.append("candidate")
    if regime is not None:
        inputs_used.append("regime")
    if trade_quality is not None:
        inputs_used.append("trade_quality")
    if execution_quality is not None:
        inputs_used.append("execution_quality")
    if market_pulse is not None:
        inputs_used.append("market_pulse")
    if playbook_memory is not None:
        inputs_used.append("playbook_memory")

    reasons: list[str] = []
    warnings_list: list[str] = []

    if not inputs_used or not _has_sufficient_candidate_context(candidate):
        return {
            "model_version": MODEL_VERSION,
            "route_status": "UNKNOWN",
            "playbook_id": "",
            "playbook_family": "UNKNOWN",
            "maturity_state": "UNKNOWN",
            "confidence_score": 0.0,
            "confidence_adjustment": 0.0,
            "allowed_playbooks": [],
            "blocked_playbooks": [],
            "reasons": ["INSUFFICIENT_CANDIDATE_CONTEXT"],
            "warnings": ["INSUFFICIENT_CANDIDATE_CONTEXT"],
            "inputs_used": list(inputs_used),
            "advisory_only": True,
        }

    playbook_family = _resolve_playbook_family(cand, reg)

    playbook_id = safe_str(cand.get("playbook_id"))
    if not playbook_id:
        symbol = safe_str(cand.get("symbol"))
        if symbol:
            playbook_id = f"{symbol}_{playbook_family}"
        else:
            playbook_id = playbook_family

    maturity_state = safe_str(mem.get("maturity_state"))
    if maturity_state not in _MATURITY_STATES:
        maturity_state = "EXPERIMENTAL"

    base_confidence = 50.0
    cand_conf = safe_float(cand.get("score")) or safe_float(cand.get("confidence"))
    if cand_conf is not None:
        base_confidence = cand_conf
    else:
        reg_conf = safe_float(reg.get("confidence"))
        if reg_conf is not None:
            base_confidence = reg_conf

    confidence_adjustment = _compute_confidence_adjustment(
        tq if trade_quality is not None else None,
        eq if execution_quality is not None else None,
        mem if playbook_memory is not None else None,
    )

    if maturity_state == "RETIRED":
        warnings_list.append("Playbook is RETIRED — advisory only, no live trading recommended")
        confidence_adjustment = min(confidence_adjustment, -5.0)
    elif maturity_state == "DEGRADED":
        warnings_list.append("Playbook is DEGRADED — review before use")
        confidence_adjustment = min(confidence_adjustment, -3.0)
    elif maturity_state == "ACTIVE":
        confidence_adjustment = min(confidence_adjustment + 2.0, 10.0)
    elif maturity_state == "EXPERIMENTAL":
        warnings_list.append("Playbook is EXPERIMENTAL — monitor closely")
        confidence_adjustment = max(confidence_adjustment - 1.0, -10.0)

    if tq:
        tq_score_val = safe_float(tq.get("score"))
        if tq_score_val is not None and tq_score_val < 40:
            warnings_list.append(f"Low trade quality score ({tq_score_val:.1f})")
    if eq:
        eq_score_val = safe_float(eq.get("score"))
        if eq_score_val is not None and eq_score_val < 40:
            warnings_list.append(f"Low execution quality score ({eq_score_val:.1f})")
        flags = safe_list(eq.get("flags"))
        for flag in flags:
            flag_str = safe_str(flag)
            if flag_str:
                warnings_list.append(f"Execution flag: {flag_str}")

    reg_warnings = safe_list(reg.get("warnings"))
    for w in reg_warnings:
        w_str = safe_str(w)
        if w_str and w_str not in warnings_list:
            warnings_list.append(w_str)

    if mp:
        mp_warnings = safe_list(mp.get("warnings"))
        for w in mp_warnings:
            w_str = safe_str(w)
            if w_str and w_str not in warnings_list:
                warnings_list.append(w_str)

    allowed: set[str] = set()
    blocked: set[str] = set()
    reg_allowed = safe_list(reg.get("allowed_playbooks"))
    for pb in reg_allowed:
        pb_str = safe_str(pb)
        if pb_str:
            allowed.add(pb_str)
    allowed.add(playbook_family)

    reg_blocked = safe_list(reg.get("blocked_playbooks"))
    for pb in reg_blocked:
        pb_str = safe_str(pb)
        if pb_str:
            blocked.add(pb_str)

    candidate_blocked = False
    blocked_upper = {safe_str(pb).upper() for pb in blocked if safe_str(pb)}
    if playbook_family.upper() in blocked_upper:
        candidate_blocked = True
        warnings_list.append(
            f"Playbook family '{playbook_family}' is in blocked playbooks"
        )
    if playbook_id.upper() in blocked_upper:
        candidate_blocked = True
        warnings_list.append(f"Playbook '{playbook_id}' is in blocked playbooks")

    if candidate_blocked:
        route_status = "BLOCKING"
    elif warnings_list:
        route_status = "WARNING"
    else:
        route_status = "OK"

    confidence_score = clamp_score(base_confidence + confidence_adjustment)
    confidence_adjustment = clamp_score(confidence_adjustment, -10.0, 10.0)

    return {
        "model_version": MODEL_VERSION,
        "route_status": route_status,
        "playbook_id": playbook_id,
        "playbook_family": playbook_family,
        "maturity_state": maturity_state,
        "confidence_score": confidence_score,
        "confidence_adjustment": confidence_adjustment,
        "allowed_playbooks": sorted(allowed),
        "blocked_playbooks": sorted(blocked),
        "reasons": list(reasons),
        "warnings": list(warnings_list),
        "inputs_used": list(inputs_used),
        "advisory_only": True,
    }


def summarize_playbook_route(route: dict) -> str:
    if not isinstance(route, dict):
        return "PLAYBOOK_ROUTE: no data"
    family = safe_str(route.get("playbook_family"), "?")
    pb_id = safe_str(route.get("playbook_id"), "?")
    status = safe_str(route.get("route_status"), "?")
    confidence = route.get("confidence_score")
    conf_str = f"{confidence:.1f}" if isinstance(confidence, (int, float)) else "?"
    warns = safe_list(route.get("warnings"))
    warn_str = f" Warnings: {'; '.join(warns)}" if warns else ""
    return f"Route: {pb_id} ({family})  Status: {status}  Confidence: {conf_str}{warn_str}"
