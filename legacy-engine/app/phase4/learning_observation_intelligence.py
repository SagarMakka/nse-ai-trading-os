from copy import deepcopy
from typing import Any

SECTION_NAME = "LEARNING_OBSERVATION_INTELLIGENCE"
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


def build_learning_observation_intelligence(
    *,
    observations: list | None = None,
    feature_drift: dict | None = None,
    pattern_observations: dict | None = None,
    market_context: dict | None = None,
    warnings: list | None = None,
) -> dict:
    obs_list = deepcopy(safe_list(observations))
    drift = deepcopy(safe_dict(feature_drift))
    patterns = deepcopy(safe_dict(pattern_observations))
    context = deepcopy(safe_dict(market_context))
    input_warnings = list(safe_list(warnings))

    has_meaningful_artifact = bool(obs_list or drift or patterns or context)

    observation_count = len(obs_list)

    feature_drift_items: list[str] = []
    pattern_notes: list[str] = []
    market_context_notes: list[str] = []
    learning_review_points: list[str] = []
    all_warnings: list[str] = []
    seen: set[str] = set()

    for item in drift.get("items", []):
        s = _sanitize_text(item)
        if s and s not in seen:
            seen.add(s)
            feature_drift_items.append(s)
    for item in drift.get("drift", []):
        s = _sanitize_text(item)
        if s and s not in seen:
            seen.add(s)
            feature_drift_items.append(s)

    drift_warnings = safe_list(drift.get("warnings"))
    for item in drift_warnings:
        s = _sanitize_text(item)
        if s and s not in seen:
            seen.add(s)
            all_warnings.append(s)

    for item in patterns.get("patterns", []):
        s = _sanitize_text(item)
        if s and s not in seen:
            seen.add(s)
            pattern_notes.append(s)
    for item in patterns.get("notes", []):
        s = _sanitize_text(item)
        if s and s not in seen:
            seen.add(s)
            pattern_notes.append(s)
    for item in patterns.get("observations", []):
        s = _sanitize_text(item)
        if s and s not in seen:
            seen.add(s)
            pattern_notes.append(s)

    for item in context.get("notes", []):
        s = _sanitize_text(item)
        if s and s not in seen:
            seen.add(s)
            market_context_notes.append(s)
    regime_str = _sanitize_text(context.get("regime"))
    if regime_str and regime_str not in seen:
        seen.add(regime_str)
        market_context_notes.append(f"Regime: {regime_str}")
    session_str = _sanitize_text(context.get("session"))
    if session_str and session_str not in seen:
        seen.add(session_str)
        market_context_notes.append(f"Session: {session_str}")

    for item in input_warnings:
        s = _sanitize_text(item)
        if s and s not in seen:
            seen.add(s)
            all_warnings.append(s)

    seen_review: set[str] = set()

    for item in obs_list:
        s = _sanitize_text(item)
        if s and s not in seen_review:
            seen_review.add(s)
            learning_review_points.append(s)

    for item in feature_drift_items:
        if item and item not in seen_review:
            seen_review.add(item)
            learning_review_points.append(item)

    for item in pattern_notes:
        if item and item not in seen_review:
            seen_review.add(item)
            learning_review_points.append(item)

    for item in market_context_notes:
        if item and item not in seen_review:
            seen_review.add(item)
            learning_review_points.append(item)

    has_drift_warning = bool(drift_warnings)
    has_instability = any("instability" in s.lower() or "anomaly" in s.lower() or "conflict" in s.lower() for s in pattern_notes)
    has_warn_signal = bool(all_warnings)

    if not has_meaningful_artifact:
        status = "DATA_INSUFFICIENT"
        observation_state = "INSUFFICIENT"
    elif has_warn_signal or has_drift_warning or has_instability:
        status = "WARN"
        if has_drift_warning:
            observation_state = "DRIFT_REVIEW"
        else:
            observation_state = "REVIEW"
    else:
        status = "READY"
        observation_state = "STABLE"

    if not has_meaningful_artifact:
        observation_state = "INSUFFICIENT"

    summary_parts: list[str] = ["Learning observation intelligence advisory"]
    summary_parts.append(f"state={observation_state}")
    summary_parts.append(f"observations={observation_count}")
    if feature_drift_items:
        summary_parts.append(f"drift_items={len(feature_drift_items)}")
    if pattern_notes:
        summary_parts.append(f"pattern_notes={len(pattern_notes)}")
    if market_context_notes:
        summary_parts.append(f"context_notes={len(market_context_notes)}")
    if learning_review_points:
        summary_parts.append(f"review_points={len(learning_review_points)}")
    if all_warnings:
        summary_parts.append(f"warnings={len(all_warnings)}")

    summary = " | ".join(summary_parts)
    if _contains_actionable(summary):
        summary = "[advisory text sanitized]"

    return {
        "section_name": SECTION_NAME,
        "status": status,
        "summary": summary,
        "observation_state": observation_state,
        "observation_count": observation_count,
        "feature_drift_items": feature_drift_items,
        "pattern_notes": pattern_notes,
        "market_context_notes": market_context_notes,
        "learning_review_points": learning_review_points,
        "warnings": all_warnings,
        "advisory_only": True,
        "execution_action": "NONE",
        "learning_action": "NONE",
        "mutation_allowed": False,
    }


def summarize_learning_observation_intelligence(section: dict | None = None) -> str:
    if not isinstance(section, dict) or not section:
        return "LEARNING_OBSERVATION_INTELLIGENCE: no data"

    status = _sanitize_text(section.get("status"), "?")
    state = _sanitize_text(section.get("observation_state"), "?")
    count = section.get("observation_count", 0)
    count_str = _sanitize_text(str(count)) if count is not None else "0"
    drift_items = _sanitize_list(section.get("feature_drift_items"))
    pattern_notes = _sanitize_list(section.get("pattern_notes"))
    context_notes = _sanitize_list(section.get("market_context_notes"))
    review_pts = _sanitize_list(section.get("learning_review_points"))
    warns = _sanitize_list(section.get("warnings"))

    summary = _sanitize_text(section.get("summary"), "")
    lines: list[str] = [f"Learning Observation Intelligence: {status}"]
    if summary:
        lines.append(f"  Summary: {summary}")
    lines.append(f"  State: {state} | Count: {count_str}")
    if drift_items:
        lines.append(f"  Drift Items ({len(drift_items)}): {'; '.join(drift_items[:3])}")
    if pattern_notes:
        lines.append(f"  Pattern Notes ({len(pattern_notes)}): {'; '.join(pattern_notes[:3])}")
    if context_notes:
        lines.append(f"  Context Notes ({len(context_notes)}): {'; '.join(context_notes[:3])}")
    if review_pts:
        lines.append(f"  Review ({len(review_pts)}): {'; '.join(review_pts[:3])}")
    if warns:
        lines.append(f"  Warnings ({len(warns)}): {'; '.join(warns[:3])}")
    lines.append("  Advisory only — no execution action.")
    lines.append("  No learning mutation.")

    result = "\n".join(lines)
    if _contains_actionable(result):
        result = (
            "LEARNING_OBSERVATION_INTELLIGENCE: [advisory text sanitized]\n"
            "  Advisory only — no execution action.\n"
            "  No learning mutation."
        )
    return result
