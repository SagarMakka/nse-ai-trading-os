from copy import deepcopy
from typing import Any

SECTION_NAME = "OUTCOME_ATTRIBUTION_INTELLIGENCE"
ADVISORY_ONLY = True

_ACTIONABLE_TERMS = frozenset({
    "replace now", "apply replacement", "execute swap", "swap now",
    "trade now", "place order", "send order", "modify order",
    "cancel order", "buy now", "sell now", "exit now", "close now",
    "square off now", "place exit", "send exit", "execute exit",
    "enter now", "approve entry", "take trade",
})

_LEARNING_ACTIONABLE_TERMS = frozenset({
    "promote now", "auto promote", "promote strategy", "promote hypothesis",
    "mutate strategy", "update strategy", "update memory", "write memory",
    "save learning", "apply learning", "change threshold", "change confidence",
    "update confidence", "commit research", "create strategy", "deploy strategy",
    "enable strategy", "disable strategy", "retrain now", "self modify",
    "modify source", "write source", "edit source", "patch code",
})


def safe_dict(value: Any) -> dict:
    if isinstance(value, dict):
        return value
    return {}


def safe_list(value: Any) -> list:
    if isinstance(value, list):
        return value
    return []


def safe_str(value: Any, default: str = "") -> str:
    if value is None:
        return default
    try:
        return str(value)
    except Exception:
        return default


def _sanitize_text(value: Any, default: str = "") -> str:
    text = safe_str(value, default)
    if not text:
        return text
    lower = text.lower()
    for term in _ACTIONABLE_TERMS:
        if term in lower:
            return "[advisory text sanitized]"
    for term in _LEARNING_ACTIONABLE_TERMS:
        if term in lower:
            return "[advisory text sanitized]"
    return text


def _sanitize_list(values: Any) -> list[str]:
    result: list[str] = []
    for item in safe_list(values):
        s = safe_str(item)
        if s:
            result.append(_sanitize_text(s))
    return result


def _contains_actionable(text: str) -> bool:
    lower = text.lower()
    for term in _ACTIONABLE_TERMS:
        if term in lower:
            return True
    for term in _LEARNING_ACTIONABLE_TERMS:
        if term in lower:
            return True
    return False


def _extract_factors(container: dict, *keys: str) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    if not isinstance(container, dict):
        return result
    for key in keys:
        for item in safe_list(container.get(key)):
            s = _sanitize_text(item)
            if s and s not in seen:
                seen.add(s)
                result.append(s)
    return result


def build_outcome_attribution_intelligence(
    *,
    outcomes: list | None = None,
    attribution: dict | None = None,
    trade_quality: dict | None = None,
    execution_quality: dict | None = None,
    market_context: dict | None = None,
    warnings: list | None = None,
) -> dict:
    outcomes_list = deepcopy(safe_list(outcomes))
    attr = deepcopy(safe_dict(attribution))
    tq = deepcopy(safe_dict(trade_quality))
    eq = deepcopy(safe_dict(execution_quality))
    context = deepcopy(safe_dict(market_context))
    input_warnings = list(safe_list(warnings))

    has_meaningful_artifact = bool(outcomes_list or attr or tq or eq or context)

    outcome_count = len(outcomes_list)

    positive_factors = _extract_factors(
        attr, "positive_factors", "positives", "wins", "supporting_factors",
    )
    positive_factors.extend(
        _extract_factors(tq, "positive_factors", "positives", "wins", "supporting_factors"),
    )

    negative_factors = _extract_factors(
        attr, "negative_factors", "negatives", "losses", "blockers", "weaknesses",
    )
    negative_factors.extend(
        _extract_factors(tq, "negative_factors", "negatives", "losses", "blockers", "weaknesses"),
    )

    neutral_factors = _extract_factors(
        attr, "neutral_factors", "neutral", "mixed",
    )
    neutral_factors.extend(
        _extract_factors(tq, "neutral_factors", "neutral", "mixed"),
    )

    execution_factors = _extract_factors(
        eq, "execution_factors", "execution", "slippage", "fill_quality",
    )
    execution_factors.extend(
        _extract_factors(attr, "execution_factors", "execution", "slippage", "fill_quality"),
    )

    market_factors = _extract_factors(
        context, "market_factors", "market", "regime", "sector", "volatility",
    )
    market_factors.extend(
        _extract_factors(attr, "market_factors", "market", "regime", "sector", "volatility"),
    )

    all_warnings: list[str] = []
    seen_warnings: set[str] = set()
    for item in input_warnings:
        s = _sanitize_text(item)
        if s and s not in seen_warnings:
            seen_warnings.add(s)
            all_warnings.append(s)

    outcome_review_points: list[str] = []
    seen_review: set[str] = set()

    for item in positive_factors:
        if item and item not in seen_review:
            seen_review.add(item)
            outcome_review_points.append(item)
    for item in negative_factors:
        if item and item not in seen_review:
            seen_review.add(item)
            outcome_review_points.append(item)
    for item in neutral_factors:
        if item and item not in seen_review:
            seen_review.add(item)
            outcome_review_points.append(item)
    for item in execution_factors:
        if item and item not in seen_review:
            seen_review.add(item)
            outcome_review_points.append(item)
    for item in market_factors:
        if item and item not in seen_review:
            seen_review.add(item)
            outcome_review_points.append(item)

    has_negative = bool(negative_factors)
    has_execution_issues = any("slippage" in s.lower() or "fill" in s.lower() for s in execution_factors)
    has_warn_signal = bool(all_warnings)

    if not has_meaningful_artifact:
        status = "DATA_INSUFFICIENT"
        attribution_state = "INSUFFICIENT"
    elif has_warn_signal or has_negative or has_execution_issues:
        status = "WARN"
        attribution_state = "RISK_REVIEW" if has_negative else "REVIEW"
    else:
        status = "READY"
        attribution_state = "BALANCED"

    if not has_meaningful_artifact:
        attribution_state = "INSUFFICIENT"

    summary_parts: list[str] = ["Outcome attribution intelligence advisory"]
    summary_parts.append(f"state={attribution_state}")
    summary_parts.append(f"outcomes={outcome_count}")
    if positive_factors:
        summary_parts.append(f"positive={len(positive_factors)}")
    if negative_factors:
        summary_parts.append(f"negative={len(negative_factors)}")
    if neutral_factors:
        summary_parts.append(f"neutral={len(neutral_factors)}")
    if execution_factors:
        summary_parts.append(f"execution={len(execution_factors)}")
    if market_factors:
        summary_parts.append(f"market_factors={len(market_factors)}")
    if all_warnings:
        summary_parts.append(f"warnings={len(all_warnings)}")

    summary = " | ".join(summary_parts)
    if _contains_actionable(summary):
        summary = "[advisory text sanitized]"

    return {
        "section_name": SECTION_NAME,
        "status": status,
        "summary": summary,
        "attribution_state": attribution_state,
        "outcome_count": outcome_count,
        "positive_factors": positive_factors,
        "negative_factors": negative_factors,
        "neutral_factors": neutral_factors,
        "execution_factors": execution_factors,
        "market_factors": market_factors,
        "outcome_review_points": outcome_review_points,
        "warnings": all_warnings,
        "advisory_only": True,
        "execution_action": "NONE",
        "learning_action": "NONE",
        "mutation_allowed": False,
    }


def summarize_outcome_attribution_intelligence(section: dict | None = None) -> str:
    if not isinstance(section, dict) or not section:
        return "OUTCOME_ATTRIBUTION_INTELLIGENCE: no data"

    status = _sanitize_text(section.get("status"), "?")
    state = _sanitize_text(section.get("attribution_state"), "?")
    count = section.get("outcome_count", 0)
    count_str = _sanitize_text(str(count)) if count is not None else "0"
    positive = _sanitize_list(section.get("positive_factors"))
    negative = _sanitize_list(section.get("negative_factors"))
    neutral = _sanitize_list(section.get("neutral_factors"))
    exec_factors = _sanitize_list(section.get("execution_factors"))
    market_factors = _sanitize_list(section.get("market_factors"))
    review_pts = _sanitize_list(section.get("outcome_review_points"))
    warns = _sanitize_list(section.get("warnings"))

    summary = _sanitize_text(section.get("summary"), "")
    lines: list[str] = [f"Outcome Attribution Intelligence: {status}"]
    if summary:
        lines.append(f"  Summary: {summary}")
    lines.append(f"  State: {state} | Outcomes: {count_str}")
    if positive:
        lines.append(f"  Positive ({len(positive)}): {'; '.join(positive[:3])}")
    if negative:
        lines.append(f"  Negative ({len(negative)}): {'; '.join(negative[:3])}")
    if neutral:
        lines.append(f"  Neutral ({len(neutral)}): {'; '.join(neutral[:3])}")
    if exec_factors:
        lines.append(f"  Execution ({len(exec_factors)}): {'; '.join(exec_factors[:3])}")
    if market_factors:
        lines.append(f"  Market ({len(market_factors)}): {'; '.join(market_factors[:3])}")
    if review_pts:
        lines.append(f"  Review ({len(review_pts)}): {'; '.join(review_pts[:3])}")
    if warns:
        lines.append(f"  Warnings ({len(warns)}): {'; '.join(warns[:3])}")
    lines.append("  Advisory only — no execution action.")
    lines.append("  No learning mutation.")

    result = "\n".join(lines)
    if _contains_actionable(result):
        result = (
            "OUTCOME_ATTRIBUTION_INTELLIGENCE: [advisory text sanitized]\n"
            "  Advisory only — no execution action.\n"
            "  No learning mutation."
        )
    return result
