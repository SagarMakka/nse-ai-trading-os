from copy import deepcopy
from typing import Any

SECTION_NAME = "CONFIDENCE_CALIBRATION_INTELLIGENCE"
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


def _extract_band(calibration: dict, confidence_stats: dict) -> str:
    containers = [calibration, confidence_stats]
    for c in containers:
        if not isinstance(c, dict):
            continue
        raw = safe_str(c.get("confidence_band", c.get("band", "")))
        if raw:
            upper = raw.upper()
            if upper in ("UNKNOWN", "LOW", "MEDIUM", "HIGH", "MIXED"):
                return upper
    return "UNKNOWN"


def build_confidence_calibration_intelligence(
    *,
    predictions: list | None = None,
    outcomes: list | None = None,
    calibration: dict | None = None,
    confidence_stats: dict | None = None,
    warnings: list | None = None,
) -> dict:
    pred_list = deepcopy(safe_list(predictions))
    outc_list = deepcopy(safe_list(outcomes))
    cal = deepcopy(safe_dict(calibration))
    stats = deepcopy(safe_dict(confidence_stats))
    input_warnings = list(safe_list(warnings))

    has_meaningful_artifact = bool(pred_list or outc_list or cal or stats)

    prediction_count = len(pred_list)
    outcome_count = len(outc_list)

    confidence_band = _extract_band(cal, stats)

    overconfidence_signals: list[str] = []
    underconfidence_signals: list[str] = []
    uncertainty_notes: list[str] = []
    calibration_review_points: list[str] = []
    all_warnings: list[str] = []
    seen: set[str] = set()

    for container in (cal, stats):
        if not isinstance(container, dict):
            continue
        for item in safe_list(container.get("overconfidence", container.get("over_confidence", container.get("high_confidence_miss", [])))):
            s = _sanitize_text(item)
            if s and s not in seen:
                seen.add(s)
                overconfidence_signals.append(s)
        for item in safe_list(container.get("underconfidence", container.get("under_confidence", container.get("low_confidence_hit", [])))):
            s = _sanitize_text(item)
            if s and s not in seen:
                seen.add(s)
                underconfidence_signals.append(s)
        for item in safe_list(container.get("uncertainty", container.get("variance", container.get("mixed", container.get("notes", []))))):
            s = _sanitize_text(item)
            if s and s not in seen:
                seen.add(s)
                uncertainty_notes.append(s)

    for item in input_warnings:
        s = _sanitize_text(item)
        if s and s not in seen:
            seen.add(s)
            all_warnings.append(s)

    seen_cal: set[str] = set()
    for item in overconfidence_signals:
        if item and item not in seen_cal:
            seen_cal.add(item)
            calibration_review_points.append(item)
    for item in underconfidence_signals:
        if item and item not in seen_cal:
            seen_cal.add(item)
            calibration_review_points.append(item)
    for item in uncertainty_notes:
        if item and item not in seen_cal:
            seen_cal.add(item)
            calibration_review_points.append(item)

    has_over = bool(overconfidence_signals)
    has_under = bool(underconfidence_signals)
    has_uncertainty = bool(uncertainty_notes)
    has_warn_signal = bool(all_warnings)

    if not has_meaningful_artifact:
        status = "DATA_INSUFFICIENT"
        calibration_state = "INSUFFICIENT"
    elif has_warn_signal or has_over or has_under or has_uncertainty:
        status = "WARN"
        if has_over or has_under:
            calibration_state = "CALIBRATION_REVIEW"
        else:
            calibration_state = "REVIEW"
    else:
        status = "READY"
        calibration_state = "CALIBRATED"

    if not has_meaningful_artifact:
        calibration_state = "INSUFFICIENT"

    summary_parts: list[str] = ["Confidence calibration intelligence advisory"]
    summary_parts.append(f"state={calibration_state}")
    summary_parts.append(f"predictions={prediction_count}")
    summary_parts.append(f"outcomes={outcome_count}")
    summary_parts.append(f"band={confidence_band}")
    if overconfidence_signals:
        summary_parts.append(f"overconfidence={len(overconfidence_signals)}")
    if underconfidence_signals:
        summary_parts.append(f"underconfidence={len(underconfidence_signals)}")
    if uncertainty_notes:
        summary_parts.append(f"uncertainty={len(uncertainty_notes)}")
    if all_warnings:
        summary_parts.append(f"warnings={len(all_warnings)}")

    summary = " | ".join(summary_parts)
    if _contains_actionable(summary):
        summary = "[advisory text sanitized]"

    return {
        "section_name": SECTION_NAME,
        "status": status,
        "summary": summary,
        "calibration_state": calibration_state,
        "prediction_count": prediction_count,
        "outcome_count": outcome_count,
        "confidence_band": confidence_band,
        "overconfidence_signals": overconfidence_signals,
        "underconfidence_signals": underconfidence_signals,
        "uncertainty_notes": uncertainty_notes,
        "calibration_review_points": calibration_review_points,
        "warnings": all_warnings,
        "advisory_only": True,
        "execution_action": "NONE",
        "learning_action": "NONE",
        "mutation_allowed": False,
    }


def summarize_confidence_calibration_intelligence(section: dict | None = None) -> str:
    if not isinstance(section, dict) or not section:
        return "CONFIDENCE_CALIBRATION_INTELLIGENCE: no data"

    status = _sanitize_text(section.get("status"), "?")
    state = _sanitize_text(section.get("calibration_state"), "?")
    pred_count = section.get("prediction_count", 0)
    pred_str = _sanitize_text(str(pred_count)) if pred_count is not None else "0"
    outc_count = section.get("outcome_count", 0)
    outc_str = _sanitize_text(str(outc_count)) if outc_count is not None else "0"
    band = _sanitize_text(section.get("confidence_band"), "UNKNOWN")
    over = _sanitize_list(section.get("overconfidence_signals"))
    under = _sanitize_list(section.get("underconfidence_signals"))
    uncertainty = _sanitize_list(section.get("uncertainty_notes"))
    review_pts = _sanitize_list(section.get("calibration_review_points"))
    warns = _sanitize_list(section.get("warnings"))

    summary = _sanitize_text(section.get("summary"), "")
    lines: list[str] = [f"Confidence Calibration Intelligence: {status}"]
    if summary:
        lines.append(f"  Summary: {summary}")
    lines.append(f"  State: {state} | Predictions: {pred_str} | Outcomes: {outc_str} | Band: {band}")
    if over:
        lines.append(f"  Overconfidence ({len(over)}): {'; '.join(over[:3])}")
    if under:
        lines.append(f"  Underconfidence ({len(under)}): {'; '.join(under[:3])}")
    if uncertainty:
        lines.append(f"  Uncertainty ({len(uncertainty)}): {'; '.join(uncertainty[:3])}")
    if review_pts:
        lines.append(f"  Review ({len(review_pts)}): {'; '.join(review_pts[:3])}")
    if warns:
        lines.append(f"  Warnings ({len(warns)}): {'; '.join(warns[:3])}")
    lines.append("  Advisory only — no execution action.")
    lines.append("  No learning mutation.")

    result = "\n".join(lines)
    if _contains_actionable(result):
        result = (
            "CONFIDENCE_CALIBRATION_INTELLIGENCE: [advisory text sanitized]\n"
            "  Advisory only — no execution action.\n"
            "  No learning mutation."
        )
    return result
