from copy import deepcopy
from typing import Any

SECTION_NAME = "HYPOTHESIS_RESEARCH_INTELLIGENCE"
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


def _extract_items(container: dict, *keys: str) -> list[str]:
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


def build_hypothesis_research_intelligence(
    *,
    hypotheses: list | None = None,
    validation: dict | None = None,
    evidence: dict | None = None,
    replay_results: dict | None = None,
    warnings: list | None = None,
) -> dict:
    hypotheses_list = deepcopy(safe_list(hypotheses))
    val = deepcopy(safe_dict(validation))
    ev = deepcopy(safe_dict(evidence))
    replay = deepcopy(safe_dict(replay_results))
    input_warnings = list(safe_list(warnings))

    has_meaningful_artifact = bool(hypotheses_list or val or ev or replay)

    hypothesis_count = len(hypotheses_list)

    supporting_evidence = _extract_items(
        ev, "supporting_evidence", "supporting_factors", "positives",
    )
    supporting_evidence.extend(
        _extract_items(val, "supporting_evidence", "supporting_factors", "positives"),
    )

    weaknesses = _extract_items(
        ev, "weaknesses", "blockers", "negatives", "risks",
    )
    weaknesses.extend(
        _extract_items(val, "weaknesses", "blockers", "negatives", "risks"),
    )

    validation_notes = _extract_items(
        val, "validation_notes", "validation", "validator", "notes", "reasons",
    )

    replay_notes = _extract_items(
        replay, "replay_notes", "replay", "notes", "results",
    )

    research_quality_raw = safe_str(ev.get("research_quality", val.get("research_quality", "")))
    research_quality = _sanitize_text(research_quality_raw)
    if not research_quality:
        research_quality = "UNKNOWN"

    all_warnings: list[str] = []
    seen_warnings: set[str] = set()
    for item in input_warnings:
        s = _sanitize_text(item)
        if s and s not in seen_warnings:
            seen_warnings.add(s)
            all_warnings.append(s)

    hypothesis_review_points: list[str] = []
    seen_review: set[str] = set()

    for item in supporting_evidence:
        if item and item not in seen_review:
            seen_review.add(item)
            hypothesis_review_points.append(item)
    for item in weaknesses:
        if item and item not in seen_review:
            seen_review.add(item)
            hypothesis_review_points.append(item)
    for item in validation_notes:
        if item and item not in seen_review:
            seen_review.add(item)
            hypothesis_review_points.append(item)
    for item in replay_notes:
        if item and item not in seen_review:
            seen_review.add(item)
            hypothesis_review_points.append(item)

    has_weaknesses = bool(weaknesses)
    has_validation_blockers = any("block" in s.lower() or "fail" in s.lower() for s in validation_notes)
    has_replay_concern = any("fail" in s.lower() or "concern" in s.lower() for s in replay_notes)
    low_quality = research_quality.upper() == "LOW"
    has_warn_signal = bool(all_warnings)

    if not has_meaningful_artifact:
        status = "DATA_INSUFFICIENT"
        hypothesis_state = "INSUFFICIENT"
    elif has_warn_signal or has_weaknesses or has_validation_blockers or has_replay_concern or low_quality:
        status = "WARN"
        hypothesis_state = "RESEARCH_REVIEW" if has_weaknesses else "REVIEW"
    else:
        status = "READY"
        hypothesis_state = "STABLE"

    if not has_meaningful_artifact:
        hypothesis_state = "INSUFFICIENT"

    summary_parts: list[str] = ["Hypothesis research intelligence advisory"]
    summary_parts.append(f"state={hypothesis_state}")
    summary_parts.append(f"hypotheses={hypothesis_count}")
    summary_parts.append(f"quality={research_quality}")
    if supporting_evidence:
        summary_parts.append(f"evidence={len(supporting_evidence)}")
    if weaknesses:
        summary_parts.append(f"weaknesses={len(weaknesses)}")
    if validation_notes:
        summary_parts.append(f"validation={len(validation_notes)}")
    if replay_notes:
        summary_parts.append(f"replay={len(replay_notes)}")
    if all_warnings:
        summary_parts.append(f"warnings={len(all_warnings)}")

    summary = " | ".join(summary_parts)
    if _contains_actionable(summary):
        summary = "[advisory text sanitized]"

    return {
        "section_name": SECTION_NAME,
        "status": status,
        "summary": summary,
        "hypothesis_state": hypothesis_state,
        "hypothesis_count": hypothesis_count,
        "research_quality": research_quality,
        "supporting_evidence": supporting_evidence,
        "weaknesses": weaknesses,
        "validation_notes": validation_notes,
        "replay_notes": replay_notes,
        "hypothesis_review_points": hypothesis_review_points,
        "warnings": all_warnings,
        "advisory_only": True,
        "execution_action": "NONE",
        "learning_action": "NONE",
        "mutation_allowed": False,
    }


def summarize_hypothesis_research_intelligence(section: dict | None = None) -> str:
    if not isinstance(section, dict) or not section:
        return "HYPOTHESIS_RESEARCH_INTELLIGENCE: no data"

    status = _sanitize_text(section.get("status"), "?")
    state = _sanitize_text(section.get("hypothesis_state"), "?")
    count = section.get("hypothesis_count", 0)
    count_str = _sanitize_text(str(count)) if count is not None else "0"
    quality = _sanitize_text(section.get("research_quality"), "UNKNOWN")
    evidence = _sanitize_list(section.get("supporting_evidence"))
    weaknesses = _sanitize_list(section.get("weaknesses"))
    val_notes = _sanitize_list(section.get("validation_notes"))
    replay_notes = _sanitize_list(section.get("replay_notes"))
    review_pts = _sanitize_list(section.get("hypothesis_review_points"))
    warns = _sanitize_list(section.get("warnings"))

    summary = _sanitize_text(section.get("summary"), "")
    lines: list[str] = [f"Hypothesis Research Intelligence: {status}"]
    if summary:
        lines.append(f"  Summary: {summary}")
    lines.append(f"  State: {state} | Hypotheses: {count_str} | Quality: {quality}")
    if evidence:
        lines.append(f"  Evidence ({len(evidence)}): {'; '.join(evidence[:3])}")
    if weaknesses:
        lines.append(f"  Weaknesses ({len(weaknesses)}): {'; '.join(weaknesses[:3])}")
    if val_notes:
        lines.append(f"  Validation ({len(val_notes)}): {'; '.join(val_notes[:3])}")
    if replay_notes:
        lines.append(f"  Replay ({len(replay_notes)}): {'; '.join(replay_notes[:3])}")
    if review_pts:
        lines.append(f"  Review ({len(review_pts)}): {'; '.join(review_pts[:3])}")
    if warns:
        lines.append(f"  Warnings ({len(warns)}): {'; '.join(warns[:3])}")
    lines.append("  Advisory only — no execution action.")
    lines.append("  No learning mutation.")

    result = "\n".join(lines)
    if _contains_actionable(result):
        result = (
            "HYPOTHESIS_RESEARCH_INTELLIGENCE: [advisory text sanitized]\n"
            "  Advisory only — no execution action.\n"
            "  No learning mutation."
        )
    return result
