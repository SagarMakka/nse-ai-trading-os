from copy import deepcopy
from typing import Any

SECTION_NAME = "EXECUTION_OPERATIONS_AUDIT_INTELLIGENCE"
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


def _extract_notes(container: dict, *keys: str) -> list[str]:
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


def build_execution_operations_audit_intelligence(
    *,
    execution_quality: dict | None = None,
    operations_health: dict | None = None,
    lifecycle: dict | None = None,
    slippage: dict | None = None,
    rejection_summary: dict | None = None,
    runtime_health: dict | None = None,
    warnings: list | None = None,
) -> dict:
    eq = deepcopy(safe_dict(execution_quality))
    ops = deepcopy(safe_dict(operations_health))
    lc = deepcopy(safe_dict(lifecycle))
    slp = deepcopy(safe_dict(slippage))
    rej = deepcopy(safe_dict(rejection_summary))
    rh = deepcopy(safe_dict(runtime_health))
    input_warnings = list(safe_list(warnings))

    has_meaningful_artifact = bool(eq or ops or lc or slp or rej or rh)

    execution_quality_notes = _extract_notes(
        eq, "notes", "flags", "warnings", "score", "grade", "fill_quality", "slippage",
    )

    operations_health_notes = _extract_notes(
        ops, "status", "notes", "warnings", "blockers", "health",
    )

    lifecycle_notes = _extract_notes(
        lc, "notes", "warnings", "stale_position_risk", "duplicate_or_orphan_risk",
    )

    slippage_notes = _extract_notes(
        slp, "notes", "slippage", "warnings", "outliers",
    )

    rejection_notes = _extract_notes(
        rej, "reasons", "rejected", "warnings", "blockers",
    )

    runtime_health_notes = _extract_notes(
        rh, "status", "warnings", "blockers", "contradictions",
    )

    operations_review_points: list[str] = []
    seen_review: set[str] = set()

    for item in execution_quality_notes:
        if item and item not in seen_review:
            seen_review.add(item)
            operations_review_points.append(item)
    for item in operations_health_notes:
        if item and item not in seen_review:
            seen_review.add(item)
            operations_review_points.append(item)
    for item in lifecycle_notes:
        if item and item not in seen_review:
            seen_review.add(item)
            operations_review_points.append(item)
    for item in slippage_notes:
        if item and item not in seen_review:
            seen_review.add(item)
            operations_review_points.append(item)
    for item in rejection_notes:
        if item and item not in seen_review:
            seen_review.add(item)
            operations_review_points.append(item)
    for item in runtime_health_notes:
        if item and item not in seen_review:
            seen_review.add(item)
            operations_review_points.append(item)

    all_warnings: list[str] = []
    seen_warn: set[str] = set()
    for item in input_warnings:
        s = _sanitize_text(item)
        if s and s not in seen_warn:
            seen_warn.add(s)
            all_warnings.append(s)

    has_rejection = bool(rejection_notes)
    has_slippage = bool(slippage_notes)
    has_lifecycle_concern = bool(lifecycle_notes)
    has_ops_concern = bool(operations_health_notes)
    has_runtime_concern = bool(runtime_health_notes)
    has_warn_signal = bool(all_warnings)

    if not has_meaningful_artifact:
        status = "DATA_INSUFFICIENT"
        audit_state = "INSUFFICIENT"
    elif has_warn_signal or has_rejection or has_slippage or has_lifecycle_concern or has_ops_concern or has_runtime_concern:
        status = "WARN"
        if has_rejection or has_runtime_concern:
            audit_state = "OPERATIONS_REVIEW"
        elif has_slippage or has_lifecycle_concern:
            audit_state = "REVIEW"
        else:
            audit_state = "REVIEW"
    else:
        status = "READY"
        audit_state = "STABLE"

    if not has_meaningful_artifact:
        audit_state = "INSUFFICIENT"

    summary_parts: list[str] = ["Execution operations audit intelligence advisory"]
    summary_parts.append(f"state={audit_state}")
    if execution_quality_notes:
        summary_parts.append(f"quality={len(execution_quality_notes)}")
    if operations_health_notes:
        summary_parts.append(f"health={len(operations_health_notes)}")
    if lifecycle_notes:
        summary_parts.append(f"lifecycle={len(lifecycle_notes)}")
    if slippage_notes:
        summary_parts.append(f"slippage={len(slippage_notes)}")
    if rejection_notes:
        summary_parts.append(f"rejected={len(rejection_notes)}")
    if runtime_health_notes:
        summary_parts.append(f"runtime={len(runtime_health_notes)}")
    if all_warnings:
        summary_parts.append(f"warnings={len(all_warnings)}")

    summary = " | ".join(summary_parts)
    if _contains_actionable(summary):
        summary = "[advisory text sanitized]"

    return {
        "section_name": SECTION_NAME,
        "status": status,
        "summary": summary,
        "audit_state": audit_state,
        "execution_quality_notes": execution_quality_notes,
        "operations_health_notes": operations_health_notes,
        "lifecycle_notes": lifecycle_notes,
        "slippage_notes": slippage_notes,
        "rejection_notes": rejection_notes,
        "runtime_health_notes": runtime_health_notes,
        "operations_review_points": operations_review_points,
        "warnings": all_warnings,
        "advisory_only": True,
        "execution_action": "NONE",
        "governance_action": "NONE",
        "mutation_allowed": False,
    }


def summarize_execution_operations_audit_intelligence(section: dict | None = None) -> str:
    if not isinstance(section, dict) or not section:
        return "EXECUTION_OPERATIONS_AUDIT_INTELLIGENCE: no data"

    status = _sanitize_text(section.get("status"), "?")
    state = _sanitize_text(section.get("audit_state"), "?")
    eq_notes = _sanitize_list(section.get("execution_quality_notes"))
    ops_notes = _sanitize_list(section.get("operations_health_notes"))
    lc_notes = _sanitize_list(section.get("lifecycle_notes"))
    slp_notes = _sanitize_list(section.get("slippage_notes"))
    rej_notes = _sanitize_list(section.get("rejection_notes"))
    rh_notes = _sanitize_list(section.get("runtime_health_notes"))
    review_pts = _sanitize_list(section.get("operations_review_points"))
    warns = _sanitize_list(section.get("warnings"))

    summary = _sanitize_text(section.get("summary"), "")
    lines: list[str] = [f"Execution Operations Audit Intelligence: {status}"]
    if summary:
        lines.append(f"  Summary: {summary}")
    lines.append(f"  Audit State: {state}")
    if eq_notes:
        lines.append(f"  Execution Quality ({len(eq_notes)}): {'; '.join(eq_notes[:3])}")
    if ops_notes:
        lines.append(f"  Operations Health ({len(ops_notes)}): {'; '.join(ops_notes[:3])}")
    if lc_notes:
        lines.append(f"  Lifecycle ({len(lc_notes)}): {'; '.join(lc_notes[:3])}")
    if slp_notes:
        lines.append(f"  Slippage ({len(slp_notes)}): {'; '.join(slp_notes[:3])}")
    if rej_notes:
        lines.append(f"  Rejections ({len(rej_notes)}): {'; '.join(rej_notes[:3])}")
    if rh_notes:
        lines.append(f"  Runtime Health ({len(rh_notes)}): {'; '.join(rh_notes[:3])}")
    if review_pts:
        lines.append(f"  Review ({len(review_pts)}): {'; '.join(review_pts[:3])}")
    if warns:
        lines.append(f"  Warnings ({len(warns)}): {'; '.join(warns[:3])}")
    lines.append("  Advisory only — no execution action.")
    lines.append("  No governance mutation.")

    result = "\n".join(lines)
    if _contains_actionable(result):
        result = (
            "EXECUTION_OPERATIONS_AUDIT_INTELLIGENCE: [advisory text sanitized]\n"
            "  Advisory only — no execution action.\n"
            "  No governance mutation."
        )
    return result
