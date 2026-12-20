from copy import deepcopy
from typing import Any

SECTION_NAME = "POSITION_LIFECYCLE_INTELLIGENCE"
ADVISORY_ONLY = True

_ACTIONABLE_TERMS = frozenset({
    "replace now", "apply replacement", "execute swap", "swap now",
    "trade now", "place order", "send order", "modify order",
    "cancel order", "buy now", "sell now", "exit now", "close now",
    "square off now", "place exit", "send exit", "execute exit",
    "enter now", "approve entry", "take trade",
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
    return False


def _extract_diagnostics_items(
    diagnostics: dict,
    *keys: str,
) -> list[str]:
    result: list[str] = []
    if not isinstance(diagnostics, dict):
        return result
    seen: set[str] = set()
    for key in keys:
        val = diagnostics.get(key)
        if isinstance(val, list):
            for item in val:
                sv = _sanitize_text(item)
                if sv and sv not in seen:
                    seen.add(sv)
                    result.append(sv)
        elif isinstance(val, str) and val.strip():
            sv = _sanitize_text(val)
            if sv and sv not in seen:
                seen.add(sv)
                result.append(sv)
    return result


def build_position_lifecycle_intelligence(
    *,
    positions: list | None = None,
    orders: list | None = None,
    journal: list | None = None,
    lifecycle_diagnostics: dict | None = None,
    smart_exit: dict | None = None,
    warnings: list | None = None,
) -> dict:
    pos_list = list(safe_list(positions))
    ord_list = list(safe_list(orders))
    jnl_list = list(safe_list(journal))
    diag = deepcopy(safe_dict(lifecycle_diagnostics))
    se = deepcopy(safe_dict(smart_exit))
    input_warnings = list(safe_list(warnings))

    has_meaningful_artifact = bool(
        pos_list or ord_list or jnl_list or diag or se
    )

    hold_review_items = _extract_diagnostics_items(
        diag, "hold_review_items", "hold_risk", "holding_risk",
    )
    for item in _extract_diagnostics_items(se, "hold_review_items", "hold_risk", "holding_risk"):
        if item not in hold_review_items:
            hold_review_items.append(item)

    exit_review_items = _extract_diagnostics_items(
        diag, "exit_review_items", "exit_pressure", "exit_signals",
    )
    for item in _extract_diagnostics_items(se, "exit_review_items", "exit_pressure", "exit_signals"):
        if item not in exit_review_items:
            exit_review_items.append(item)

    stale_position_risk = _extract_diagnostics_items(
        diag, "stale_position_risk", "stale_risk", "aged_positions",
    )
    for item in _extract_diagnostics_items(se, "stale_position_risk", "stale_risk", "aged_positions"):
        if item not in stale_position_risk:
            stale_position_risk.append(item)

    duplicate_or_orphan_risk = _extract_diagnostics_items(
        diag, "duplicate_or_orphan_risk", "duplicate_risk", "orphan_risk",
    )
    for item in _extract_diagnostics_items(se, "duplicate_or_orphan_risk", "duplicate_risk", "orphan_risk"):
        if item not in duplicate_or_orphan_risk:
            duplicate_or_orphan_risk.append(item)

    operator_review_points: list[str] = []
    seen: set[str] = set()
    for item in hold_review_items:
        if item not in seen:
            seen.add(item)
            operator_review_points.append(item)
    for item in exit_review_items:
        if item not in seen:
            seen.add(item)
            operator_review_points.append(item)
    for item in stale_position_risk:
        if item not in seen:
            seen.add(item)
            operator_review_points.append(item)
    for item in duplicate_or_orphan_risk:
        if item not in seen:
            seen.add(item)
            operator_review_points.append(item)

    all_warnings: list[str] = []
    seen_warnings: set[str] = set()
    for item in input_warnings:
        ws = _sanitize_text(item)
        if ws and ws not in seen_warnings:
            seen_warnings.add(ws)
            all_warnings.append(ws)

    for container in (diag, se):
        if not isinstance(container, dict):
            continue
        for item in safe_list(container.get("warnings")):
            ws = _sanitize_text(item)
            if ws and ws not in seen_warnings:
                seen_warnings.add(ws)
                all_warnings.append(ws)

    for item in all_warnings:
        if item not in seen:
            seen.add(item)
            operator_review_points.append(item)

    position_count = len(pos_list)
    order_count = len(ord_list)
    journal_event_count = len(jnl_list)

    has_stale = bool(stale_position_risk)
    has_duplicate = bool(duplicate_or_orphan_risk)
    has_exit_pressure = bool(exit_review_items)
    has_warn_signal = bool(all_warnings)

    if not has_meaningful_artifact:
        status = "DATA_INSUFFICIENT"
        lifecycle_state = "INSUFFICIENT"
    elif has_stale or has_duplicate or has_warn_signal:
        status = "WARN"
        lifecycle_state = "RISK_REVIEW"
    elif has_exit_pressure:
        status = "WARN"
        lifecycle_state = "REVIEW"
    else:
        status = "READY"
        lifecycle_state = "STABLE"

    summary_parts: list[str] = ["Position lifecycle intelligence advisory"]
    summary_parts.append(f"positions={position_count}")
    summary_parts.append(f"state={lifecycle_state}")
    if operator_review_points:
        summary_parts.append(f"review_items={len(operator_review_points)}")
    if all_warnings:
        summary_parts.append(f"warnings={len(all_warnings)}")

    summary = " | ".join(summary_parts)
    if _contains_actionable(summary):
        summary = "[advisory text sanitized]"

    return {
        "section_name": SECTION_NAME,
        "status": status,
        "summary": summary,
        "lifecycle_state": lifecycle_state,
        "position_count": position_count,
        "order_count": order_count,
        "journal_event_count": journal_event_count,
        "hold_review_items": hold_review_items,
        "exit_review_items": exit_review_items,
        "stale_position_risk": stale_position_risk,
        "duplicate_or_orphan_risk": duplicate_or_orphan_risk,
        "operator_review_points": operator_review_points,
        "warnings": all_warnings,
        "advisory_only": True,
        "execution_action": "NONE",
    }


def summarize_position_lifecycle_intelligence(section: dict | None = None) -> str:
    if not isinstance(section, dict) or not section:
        return "POSITION_LIFECYCLE_INTELLIGENCE: no data"

    status = _sanitize_text(section.get("status"), "?")
    lc_state = _sanitize_text(section.get("lifecycle_state"), "?")
    pos_count = section.get("position_count", 0)
    ord_count = section.get("order_count", 0)
    jnl_count = section.get("journal_event_count", 0)
    hold = _sanitize_list(section.get("hold_review_items"))
    exit_rev = _sanitize_list(section.get("exit_review_items"))
    stale = _sanitize_list(section.get("stale_position_risk"))
    dupe = _sanitize_list(section.get("duplicate_or_orphan_risk"))
    review_pts = _sanitize_list(section.get("operator_review_points"))
    warns = _sanitize_list(section.get("warnings"))

    summary = _sanitize_text(section.get("summary"), "")
    lines: list[str] = [f"Position Lifecycle Intelligence: {status}"]
    if summary:
        lines.append(f"  Summary: {summary}")
    lines.append(f"  Positions: {pos_count} | Orders: {ord_count} | Journal: {jnl_count}")
    lines.append(f"  State: {lc_state}")
    if hold:
        lines.append(f"  Hold review ({len(hold)}): {'; '.join(hold[:3])}")
    if exit_rev:
        lines.append(f"  Exit review ({len(exit_rev)}): {'; '.join(exit_rev[:3])}")
    if stale:
        lines.append(f"  Stale risk ({len(stale)}): {'; '.join(stale[:3])}")
    if dupe:
        lines.append(f"  Duplicate/orphan ({len(dupe)}): {'; '.join(dupe[:3])}")
    if review_pts:
        lines.append(f"  Review items ({len(review_pts)}): {'; '.join(review_pts[:3])}")
    if warns:
        lines.append(f"  Warnings ({len(warns)}): {'; '.join(warns[:3])}")
    lines.append("  Advisory only — no execution action.")

    result = "\n".join(lines)
    if _contains_actionable(result):
        result = (
            "POSITION_LIFECYCLE_INTELLIGENCE: [advisory text sanitized]\n"
            "  Advisory only — no execution action."
        )
    return result
