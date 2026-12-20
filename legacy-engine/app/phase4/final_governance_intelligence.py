from copy import deepcopy
from typing import Any

SECTION_NAME = "FINAL_GOVERNANCE_INTELLIGENCE"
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

_GOVERNANCE_ACTIONABLE_TERMS = frozenset({
    "enable live", "switch live", "disable paper", "bypass guard",
    "bypass risk", "ignore blocker", "clear blocker", "force approve",
    "force entry", "force exit", "override gate", "override risk",
    "run runtime", "start runtime", "start watch", "call dhan",
    "fetch live", "fetch candle", "fetch quote", "scan nse",
    "full scan", "unlock final30", "mutate final30", "write report",
    "send email", "auto fix runtime", "restart loop",
})

_PROVIDER_ACTIONABLE_TERMS = frozenset({
    "call provider", "call dhan", "fetch live", "fetch quote",
    "fetch candle", "fetch ltp", "live quote", "live candle",
    "provider request", "api request", "dhan request", "query dhan",
    "scan market", "scan all symbols", "scan nse", "full scan",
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
    for term in _GOVERNANCE_ACTIONABLE_TERMS:
        if term in lower:
            return "[advisory text sanitized]"
    for term in _PROVIDER_ACTIONABLE_TERMS:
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
    for term in _GOVERNANCE_ACTIONABLE_TERMS:
        if term in lower:
            return True
    for term in _PROVIDER_ACTIONABLE_TERMS:
        if term in lower:
            return True
    return False


def _extract_status_group(section: dict, ready_set: set, warning_set: set, insufficient_set: set) -> dict:
    if not isinstance(section, dict):
        return {"ready": False, "warning": False, "insufficient": False}
    status_raw = safe_str(section.get("status", ""))
    status = status_raw.upper().strip()
    ready = status in ("READY", "PASS", "OK")
    warning = status in ("WARN", "PARTIAL", "FAIL", "FAILED", "BLOCKED", "REJECTED")
    insufficient = status in ("DATA_INSUFFICIENT", "NOT_AVAILABLE", "MISSING")
    return {"ready": ready, "warning": warning, "insufficient": insufficient}


def build_final_governance_intelligence(
    *,
    phase4_sections: list | None = None,
    safety_invariants: dict | None = None,
    runtime_contract: dict | None = None,
    regression_status: dict | None = None,
    warnings: list | None = None,
) -> dict:
    sections = deepcopy(safe_list(phase4_sections))
    invariants = deepcopy(safe_dict(safety_invariants))
    contract = deepcopy(safe_dict(runtime_contract))
    regression = deepcopy(safe_dict(regression_status))
    input_warnings = list(safe_list(warnings))

    has_meaningful_artifact = bool(sections or invariants or contract or regression)

    ready_sections: list[str] = []
    warning_sections: list[str] = []
    insufficient_sections: list[str] = []
    seen_ready: set[str] = set()
    seen_warning: set[str] = set()
    seen_insufficient: set[str] = set()

    for section in sections:
        if not isinstance(section, dict):
            continue
        section_name = _sanitize_text(section.get("section_name", section.get("name", "")))
        group = _extract_status_group(section, set(), set(), set())
        if group["ready"] and section_name and section_name not in seen_ready:
            seen_ready.add(section_name)
            ready_sections.append(section_name)
        elif group["warning"] and section_name and section_name not in seen_warning:
            seen_warning.add(section_name)
            warning_sections.append(section_name)
        elif group["insufficient"] and section_name and section_name not in seen_insufficient:
            seen_insufficient.add(section_name)
            insufficient_sections.append(section_name)

    section_count = len(ready_sections) + len(warning_sections) + len(insufficient_sections)

    missing_sections: list[str] = []
    for source in (contract, invariants):
        if not isinstance(source, dict):
            continue
        for key in ("missing_sections", "missing", "absent_sections"):
            for item in safe_list(source.get(key)):
                s = _sanitize_text(item)
                if s and s not in seen_ready and s not in seen_warning and s not in seen_insufficient:
                    missing_sections.append(s)

    safety_invariant_notes: list[str] = []
    for key in ("notes", "warnings", "invariant_notes", "safety_notes"):
        for item in safe_list(invariants.get(key)):
            s = _sanitize_text(item)
            if s:
                safety_invariant_notes.append(s)

    runtime_contract_notes: list[str] = []
    for key in ("notes", "warnings", "contract_notes", "runtime_notes"):
        for item in safe_list(contract.get(key)):
            s = _sanitize_text(item)
            if s:
                runtime_contract_notes.append(s)

    regression_notes: list[str] = []
    for key in ("notes", "failures", "failed", "warnings", "regression_notes"):
        for item in safe_list(regression.get(key)):
            s = _sanitize_text(item)
            if s:
                regression_notes.append(s)

    regression_failures_raw = safe_str(regression.get("status", regression.get("result", "")))
    has_regression_failure = regression_failures_raw.upper() in ("FAIL", "FAILED", "WARN")

    governance_review_points: list[str] = []
    seen_review: set[str] = set()

    for item in safety_invariant_notes:
        if item and item not in seen_review:
            seen_review.add(item)
            governance_review_points.append(item)
    for item in runtime_contract_notes:
        if item and item not in seen_review:
            seen_review.add(item)
            governance_review_points.append(item)
    for item in regression_notes:
        if item and item not in seen_review:
            seen_review.add(item)
            governance_review_points.append(item)

    all_warnings: list[str] = []
    seen_warn: set[str] = set()
    for item in input_warnings:
        s = _sanitize_text(item)
        if s and s not in seen_warn:
            seen_warn.add(s)
            all_warnings.append(s)

    has_safety_warnings = bool(safety_invariant_notes)
    has_contract_concerns = bool(runtime_contract_notes)
    has_regression_concern = has_regression_failure or bool(regression_notes)
    has_missing = bool(missing_sections)
    has_insufficient = bool(insufficient_sections)
    has_warning = bool(warning_sections)
    has_warn_signal = bool(all_warnings)

    meaningful_sections = bool(section_count)
    meaningful_invariants = bool(invariants and any(invariants.values()))
    meaningful_contract = bool(contract and any(contract.values()))

    has_any_meaningful = meaningful_sections or meaningful_invariants or meaningful_contract or bool(regression)

    if not has_any_meaningful:
        status = "DATA_INSUFFICIENT"
        governance_state = "INSUFFICIENT"
    elif has_warn_signal or has_warning or has_insufficient or has_missing or has_safety_warnings or has_contract_concerns or has_regression_concern:
        status = "WARN"
        if has_safety_warnings or has_contract_concerns or has_regression_concern:
            governance_state = "GOVERNANCE_REVIEW"
        elif has_missing or has_insufficient:
            governance_state = "REVIEW"
        else:
            governance_state = "REVIEW"
    else:
        status = "READY"
        governance_state = "READY_REVIEW"

    if not has_any_meaningful:
        governance_state = "INSUFFICIENT"

    summary_parts: list[str] = ["Final governance intelligence advisory"]
    summary_parts.append(f"state={governance_state}")
    summary_parts.append(f"sections={section_count}")
    if ready_sections:
        summary_parts.append(f"ready={len(ready_sections)}")
    if warning_sections:
        summary_parts.append(f"warnings={len(warning_sections)}")
    if insufficient_sections:
        summary_parts.append(f"insufficient={len(insufficient_sections)}")
    if missing_sections:
        summary_parts.append(f"missing={len(missing_sections)}")
    if safety_invariant_notes:
        summary_parts.append(f"safety={len(safety_invariant_notes)}")
    if runtime_contract_notes:
        summary_parts.append(f"contract={len(runtime_contract_notes)}")
    if regression_notes:
        summary_parts.append(f"regression={len(regression_notes)}")
    if all_warnings:
        summary_parts.append(f"warnings={len(all_warnings)}")

    summary = " | ".join(summary_parts)
    if _contains_actionable(summary):
        summary = "[advisory text sanitized]"

    return {
        "section_name": SECTION_NAME,
        "status": status,
        "summary": summary,
        "governance_state": governance_state,
        "section_count": section_count,
        "ready_sections": ready_sections,
        "warning_sections": warning_sections,
        "insufficient_sections": insufficient_sections,
        "missing_sections": missing_sections,
        "safety_invariant_notes": safety_invariant_notes,
        "runtime_contract_notes": runtime_contract_notes,
        "regression_notes": regression_notes,
        "governance_review_points": governance_review_points,
        "warnings": all_warnings,
        "advisory_only": True,
        "execution_action": "NONE",
        "governance_action": "NONE",
        "mutation_allowed": False,
    }


def summarize_final_governance_intelligence(section: dict | None = None) -> str:
    if not isinstance(section, dict) or not section:
        return "FINAL_GOVERNANCE_INTELLIGENCE: no data"

    status = _sanitize_text(section.get("status"), "?")
    state = _sanitize_text(section.get("governance_state"), "?")
    count = section.get("section_count", 0)
    count_str = _sanitize_text(str(count)) if count is not None else "0"
    ready = _sanitize_list(section.get("ready_sections"))
    warning_secs = _sanitize_list(section.get("warning_sections"))
    insufficient = _sanitize_list(section.get("insufficient_sections"))
    missing = _sanitize_list(section.get("missing_sections"))
    safety_notes = _sanitize_list(section.get("safety_invariant_notes"))
    contract_notes = _sanitize_list(section.get("runtime_contract_notes"))
    regression_notes = _sanitize_list(section.get("regression_notes"))
    review_pts = _sanitize_list(section.get("governance_review_points"))
    warns = _sanitize_list(section.get("warnings"))

    summary = _sanitize_text(section.get("summary"), "")
    lines: list[str] = [f"Final Governance Intelligence: {status}"]
    if summary:
        lines.append(f"  Summary: {summary}")
    lines.append(f"  Governance State: {state} | Sections: {count_str}")
    if ready:
        lines.append(f"  Ready ({len(ready)}): {'; '.join(ready[:3])}")
    if warning_secs:
        lines.append(f"  Warning ({len(warning_secs)}): {'; '.join(warning_secs[:3])}")
    if insufficient:
        lines.append(f"  Insufficient ({len(insufficient)}): {'; '.join(insufficient[:3])}")
    if missing:
        lines.append(f"  Missing ({len(missing)}): {'; '.join(missing[:3])}")
    if safety_notes:
        lines.append(f"  Safety ({len(safety_notes)}): {'; '.join(safety_notes[:3])}")
    if contract_notes:
        lines.append(f"  Contract ({len(contract_notes)}): {'; '.join(contract_notes[:3])}")
    if regression_notes:
        lines.append(f"  Regression ({len(regression_notes)}): {'; '.join(regression_notes[:3])}")
    if review_pts:
        lines.append(f"  Review ({len(review_pts)}): {'; '.join(review_pts[:3])}")
    if warns:
        lines.append(f"  Warnings ({len(warns)}): {'; '.join(warns[:3])}")
    lines.append("  Advisory only — no execution action.")
    lines.append("  No governance mutation.")

    result = "\n".join(lines)
    if _contains_actionable(result):
        result = (
            "FINAL_GOVERNANCE_INTELLIGENCE: [advisory text sanitized]\n"
            "  Advisory only — no execution action.\n"
            "  No governance mutation."
        )
    return result
