from copy import deepcopy
from typing import Any

SECTION_NAME = "RESEARCH_LOOP_INTELLIGENCE"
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


def build_research_loop_intelligence(
    *,
    learning_observation: dict | None = None,
    outcome_attribution: dict | None = None,
    hypothesis_research: dict | None = None,
    confidence_calibration: dict | None = None,
    replay_review: dict | None = None,
    warnings: list | None = None,
) -> dict:
    lo = deepcopy(safe_dict(learning_observation))
    oa = deepcopy(safe_dict(outcome_attribution))
    hr = deepcopy(safe_dict(hypothesis_research))
    cc = deepcopy(safe_dict(confidence_calibration))
    rr = deepcopy(safe_dict(replay_review))
    input_warnings = list(safe_list(warnings))

    has_meaningful_artifact = bool(lo or oa or hr or cc or rr)

    research_priorities = _extract_items(
        lo, "priorities", "research_priorities", "next_steps", "review_points",
    )
    research_priorities.extend(
        _extract_items(oa, "priorities", "research_priorities", "next_steps", "review_points"),
    )
    research_priorities.extend(
        _extract_items(hr, "priorities", "research_priorities", "next_steps", "review_points"),
    )
    research_priorities.extend(
        _extract_items(cc, "priorities", "research_priorities", "next_steps", "review_points"),
    )
    research_priorities.extend(
        _extract_items(rr, "priorities", "research_priorities", "next_steps", "review_points"),
    )

    blocking_factors = _extract_items(
        lo, "blockers", "risks", "warnings", "weaknesses",
    )
    blocking_factors.extend(
        _extract_items(oa, "blockers", "risks", "warnings", "weaknesses"),
    )
    blocking_factors.extend(
        _extract_items(hr, "blockers", "risks", "warnings", "weaknesses"),
    )
    blocking_factors.extend(
        _extract_items(cc, "blockers", "risks", "warnings", "weaknesses"),
    )

    calibration_priorities = _extract_items(
        cc, "calibration_priorities", "uncertainty_notes",
    )
    calibration_priorities.extend(
        _extract_items(cc, "calibration_review_points"),
    )

    hypothesis_priorities = _extract_items(
        hr, "hypothesis_priorities", "hypothesis_review_points",
    )

    replay_review_points = _extract_items(
        rr, "replay_notes", "review_points",
    )

    research_review_points: list[str] = []
    seen_review: set[str] = set()

    for item in research_priorities:
        if item and item not in seen_review:
            seen_review.add(item)
            research_review_points.append(item)
    for item in blocking_factors:
        if item and item not in seen_review:
            seen_review.add(item)
            research_review_points.append(item)
    for item in calibration_priorities:
        if item and item not in seen_review:
            seen_review.add(item)
            research_review_points.append(item)
    for item in hypothesis_priorities:
        if item and item not in seen_review:
            seen_review.add(item)
            research_review_points.append(item)
    for item in replay_review_points:
        if item and item not in seen_review:
            seen_review.add(item)
            research_review_points.append(item)

    all_warnings: list[str] = []
    seen_warnings: set[str] = set()
    for item in input_warnings:
        s = _sanitize_text(item)
        if s and s not in seen_warnings:
            seen_warnings.add(s)
            all_warnings.append(s)

    priority_count = len(research_priorities)
    has_blocking = bool(blocking_factors)
    has_calibration_warnings = any("calibration" in s.lower() for s in calibration_priorities)
    has_hypothesis_concerns = bool(hypothesis_priorities)
    has_replay_concerns = bool(replay_review_points)
    has_warn_signal = bool(all_warnings)

    if not has_meaningful_artifact:
        status = "DATA_INSUFFICIENT"
        research_loop_state = "INSUFFICIENT"
    elif has_warn_signal or has_blocking or has_calibration_warnings or has_hypothesis_concerns or has_replay_concerns:
        status = "WARN"
        research_loop_state = "RESEARCH_REVIEW" if has_blocking else "REVIEW"
    else:
        status = "READY"
        research_loop_state = "STABLE"

    if not has_meaningful_artifact:
        research_loop_state = "INSUFFICIENT"

    summary_parts: list[str] = ["Research loop intelligence advisory"]
    summary_parts.append(f"state={research_loop_state}")
    summary_parts.append(f"priorities={priority_count}")
    if blocking_factors:
        summary_parts.append(f"blockers={len(blocking_factors)}")
    if calibration_priorities:
        summary_parts.append(f"calibration={len(calibration_priorities)}")
    if hypothesis_priorities:
        summary_parts.append(f"hypothesis={len(hypothesis_priorities)}")
    if replay_review_points:
        summary_parts.append(f"replay={len(replay_review_points)}")
    if all_warnings:
        summary_parts.append(f"warnings={len(all_warnings)}")

    summary = " | ".join(summary_parts)
    if _contains_actionable(summary):
        summary = "[advisory text sanitized]"

    return {
        "section_name": SECTION_NAME,
        "status": status,
        "summary": summary,
        "research_loop_state": research_loop_state,
        "priority_count": priority_count,
        "research_priorities": research_priorities,
        "blocking_factors": blocking_factors,
        "calibration_priorities": calibration_priorities,
        "hypothesis_priorities": hypothesis_priorities,
        "replay_review_points": replay_review_points,
        "research_review_points": research_review_points,
        "warnings": all_warnings,
        "advisory_only": True,
        "execution_action": "NONE",
        "learning_action": "NONE",
        "mutation_allowed": False,
    }


def summarize_research_loop_intelligence(section: dict | None = None) -> str:
    if not isinstance(section, dict) or not section:
        return "RESEARCH_LOOP_INTELLIGENCE: no data"

    status = _sanitize_text(section.get("status"), "?")
    state = _sanitize_text(section.get("research_loop_state"), "?")
    count = section.get("priority_count", 0)
    count_str = _sanitize_text(str(count)) if count is not None else "0"
    priorities = _sanitize_list(section.get("research_priorities"))
    blockers = _sanitize_list(section.get("blocking_factors"))
    cal_priorities = _sanitize_list(section.get("calibration_priorities"))
    hyp_priorities = _sanitize_list(section.get("hypothesis_priorities"))
    replay_pts = _sanitize_list(section.get("replay_review_points"))
    review_pts = _sanitize_list(section.get("research_review_points"))
    warns = _sanitize_list(section.get("warnings"))

    summary = _sanitize_text(section.get("summary"), "")
    lines: list[str] = [f"Research Loop Intelligence: {status}"]
    if summary:
        lines.append(f"  Summary: {summary}")
    lines.append(f"  State: {state} | Priorities: {count_str}")
    if priorities:
        lines.append(f"  Priorities ({len(priorities)}): {'; '.join(priorities[:3])}")
    if blockers:
        lines.append(f"  Blockers ({len(blockers)}): {'; '.join(blockers[:3])}")
    if cal_priorities:
        lines.append(f"  Calibration ({len(cal_priorities)}): {'; '.join(cal_priorities[:3])}")
    if hyp_priorities:
        lines.append(f"  Hypothesis ({len(hyp_priorities)}): {'; '.join(hyp_priorities[:3])}")
    if replay_pts:
        lines.append(f"  Replay ({len(replay_pts)}): {'; '.join(replay_pts[:3])}")
    if review_pts:
        lines.append(f"  Review ({len(review_pts)}): {'; '.join(review_pts[:3])}")
    if warns:
        lines.append(f"  Warnings ({len(warns)}): {'; '.join(warns[:3])}")
    lines.append("  Advisory only — no execution action.")
    lines.append("  No learning mutation.")

    result = "\n".join(lines)
    if _contains_actionable(result):
        result = (
            "RESEARCH_LOOP_INTELLIGENCE: [advisory text sanitized]\n"
            "  Advisory only — no execution action.\n"
            "  No learning mutation."
        )
    return result
