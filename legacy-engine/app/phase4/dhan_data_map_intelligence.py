from copy import deepcopy
from typing import Any

SECTION_NAME = "DHAN_DATA_MAP_INTELLIGENCE"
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


def _extract_sources(container: dict, *keys: str) -> list[str]:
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


def build_dhan_data_map_intelligence(
    *,
    data_contract: dict | None = None,
    provider_map: dict | None = None,
    required_fields: dict | None = None,
    freshness: dict | None = None,
    warnings: list | None = None,
) -> dict:
    dc = deepcopy(safe_dict(data_contract))
    pm = deepcopy(safe_dict(provider_map))
    rf = deepcopy(safe_dict(required_fields))
    fr = deepcopy(safe_dict(freshness))
    input_warnings = list(safe_list(warnings))

    has_meaningful_artifact = bool(dc or pm or rf or fr)

    approved_sources = _extract_sources(
        dc, "approved_sources", "allowed_sources", "primary_sources", "sources",
    )
    approved_sources.extend(
        _extract_sources(pm, "approved_sources", "allowed_sources", "primary_sources", "sources"),
    )

    forbidden_sources = _extract_sources(
        dc, "forbidden_sources", "disallowed_sources", "external_sources", "unsafe_sources",
    )
    forbidden_sources.extend(
        _extract_sources(pm, "forbidden_sources", "disallowed_sources", "external_sources", "unsafe_sources"),
    )

    missing_fields: list[str] = []
    seen_missing: set[str] = set()
    for source in (rf, dc, pm):
        for key in ("missing", "missing_fields", "absent_fields"):
            for item in safe_list(source.get(key)):
                s = _sanitize_text(item)
                if s and s not in seen_missing:
                    seen_missing.add(s)
                    missing_fields.append(s)

    stale_fields: list[str] = []
    seen_stale: set[str] = set()
    for source in (fr, dc):
        for key in ("stale", "stale_fields", "outdated_fields"):
            for item in safe_list(source.get(key)):
                s = _sanitize_text(item)
                if s and s not in seen_stale:
                    seen_stale.add(s)
                    stale_fields.append(s)

    provider_contract_notes: list[str] = []
    for key in ("notes", "warnings", "contract_notes", "provider_notes"):
        for item in safe_list(pm.get(key)):
            s = _sanitize_text(item)
            if s:
                provider_contract_notes.append(s)

    data_contract_notes: list[str] = []
    for key in ("notes", "contract_notes", "warnings", "fields"):
        for item in safe_list(dc.get(key)):
            s = _sanitize_text(item)
            if s:
                data_contract_notes.append(s)

    data_review_points: list[str] = []
    seen_review: set[str] = set()

    for item in approved_sources:
        if item and item not in seen_review:
            seen_review.add(item)
            data_review_points.append(item)
    for item in forbidden_sources:
        if item and item not in seen_review:
            seen_review.add(item)
            data_review_points.append(item)
    for item in missing_fields:
        if item and item not in seen_review:
            seen_review.add(item)
            data_review_points.append(item)
    for item in stale_fields:
        if item and item not in seen_review:
            seen_review.add(item)
            data_review_points.append(item)
    for item in provider_contract_notes:
        if item and item not in seen_review:
            seen_review.add(item)
            data_review_points.append(item)
    for item in data_contract_notes:
        if item and item not in seen_review:
            seen_review.add(item)
            data_review_points.append(item)

    all_warnings: list[str] = []
    seen_warn: set[str] = set()
    for item in input_warnings:
        s = _sanitize_text(item)
        if s and s not in seen_warn:
            seen_warn.add(s)
            all_warnings.append(s)

    has_forbidden = bool(forbidden_sources)
    has_missing = bool(missing_fields)
    has_stale = bool(stale_fields)
    has_provider_warnings = bool(provider_contract_notes)
    has_warn_signal = bool(all_warnings)

    if not has_meaningful_artifact:
        status = "DATA_INSUFFICIENT"
        data_map_state = "INSUFFICIENT"
    elif has_warn_signal or has_forbidden or has_missing or has_stale or has_provider_warnings:
        status = "WARN"
        if has_forbidden or has_provider_warnings:
            data_map_state = "DATA_REVIEW"
        elif has_missing or has_stale:
            data_map_state = "REVIEW"
        else:
            data_map_state = "REVIEW"
    else:
        status = "READY"
        data_map_state = "CONTRACT_READY"

    if not has_meaningful_artifact:
        data_map_state = "INSUFFICIENT"

    summary_parts: list[str] = ["Dhan data map intelligence advisory"]
    summary_parts.append(f"state={data_map_state}")
    if approved_sources:
        summary_parts.append(f"approved={len(approved_sources)}")
    if forbidden_sources:
        summary_parts.append(f"forbidden={len(forbidden_sources)}")
    if missing_fields:
        summary_parts.append(f"missing={len(missing_fields)}")
    if stale_fields:
        summary_parts.append(f"stale={len(stale_fields)}")
    if provider_contract_notes:
        summary_parts.append(f"provider={len(provider_contract_notes)}")
    if data_contract_notes:
        summary_parts.append(f"contract={len(data_contract_notes)}")
    if all_warnings:
        summary_parts.append(f"warnings={len(all_warnings)}")

    summary = " | ".join(summary_parts)
    if _contains_actionable(summary):
        summary = "[advisory text sanitized]"

    return {
        "section_name": SECTION_NAME,
        "status": status,
        "summary": summary,
        "data_map_state": data_map_state,
        "approved_sources": approved_sources,
        "forbidden_sources": forbidden_sources,
        "missing_fields": missing_fields,
        "stale_fields": stale_fields,
        "provider_contract_notes": provider_contract_notes,
        "data_contract_notes": data_contract_notes,
        "data_review_points": data_review_points,
        "warnings": all_warnings,
        "advisory_only": True,
        "execution_action": "NONE",
        "governance_action": "NONE",
        "mutation_allowed": False,
    }


def summarize_dhan_data_map_intelligence(section: dict | None = None) -> str:
    if not isinstance(section, dict) or not section:
        return "DHAN_DATA_MAP_INTELLIGENCE: no data"

    status = _sanitize_text(section.get("status"), "?")
    state = _sanitize_text(section.get("data_map_state"), "?")
    approved = _sanitize_list(section.get("approved_sources"))
    forbidden = _sanitize_list(section.get("forbidden_sources"))
    missing = _sanitize_list(section.get("missing_fields"))
    stale = _sanitize_list(section.get("stale_fields"))
    provider_notes = _sanitize_list(section.get("provider_contract_notes"))
    contract_notes = _sanitize_list(section.get("data_contract_notes"))
    review_pts = _sanitize_list(section.get("data_review_points"))
    warns = _sanitize_list(section.get("warnings"))

    summary = _sanitize_text(section.get("summary"), "")
    lines: list[str] = [f"Dhan Data Map Intelligence: {status}"]
    if summary:
        lines.append(f"  Summary: {summary}")
    lines.append(f"  Data Map State: {state}")
    if approved:
        lines.append(f"  Approved ({len(approved)}): {'; '.join(approved[:3])}")
    if forbidden:
        lines.append(f"  Forbidden ({len(forbidden)}): {'; '.join(forbidden[:3])}")
    if missing:
        lines.append(f"  Missing ({len(missing)}): {'; '.join(missing[:3])}")
    if stale:
        lines.append(f"  Stale ({len(stale)}): {'; '.join(stale[:3])}")
    if provider_notes:
        lines.append(f"  Provider Contract ({len(provider_notes)}): {'; '.join(provider_notes[:3])}")
    if contract_notes:
        lines.append(f"  Data Contract ({len(contract_notes)}): {'; '.join(contract_notes[:3])}")
    if review_pts:
        lines.append(f"  Review ({len(review_pts)}): {'; '.join(review_pts[:3])}")
    if warns:
        lines.append(f"  Warnings ({len(warns)}): {'; '.join(warns[:3])}")
    lines.append("  Advisory only — no execution action.")
    lines.append("  No governance mutation.")

    result = "\n".join(lines)
    if _contains_actionable(result):
        result = (
            "DHAN_DATA_MAP_INTELLIGENCE: [advisory text sanitized]\n"
            "  Advisory only — no execution action.\n"
            "  No governance mutation."
        )
    return result
