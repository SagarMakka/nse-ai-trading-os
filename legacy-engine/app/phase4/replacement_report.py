from __future__ import annotations

from copy import deepcopy
from typing import Any

SECTION_NAME = "CONTROLLED_REPLACEMENT_ADVISORY"

_ALLOWED_RECOMMENDATION_KEYS = frozenset({
    "candidate_symbol", "replace_symbol", "replacement_score",
    "candidate_pulse_score", "removal_reason", "acceptance_reasons",
    "warnings", "advisory_only",
})

_ALLOWED_OVERRIDE_KEYS = frozenset({
    "symbol", "rank", "pulse_score", "sector",
    "reasons", "warnings", "advisory_only",
})

_ALLOWED_BLOCKED_KEYS = frozenset({
    "symbol", "reason", "reasons", "warnings", "advisory_only",
})

_ALLOWED_RETAINED_KEYS = frozenset({
    "symbol", "reason", "protected", "advisory_only",
})

_PRIVATE_KEYS = frozenset({
    "accepted", "blocked", "blocked_reason", "_internal", "_debug",
    "debug", "traceback", "exception", "stack", "raw", "private",
    "replacement_applied",
})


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


def _strip_private_keys(item: dict, allowed_keys: frozenset[str]) -> dict:
    result: dict[str, Any] = {}
    for k, v in item.items():
        if k in _PRIVATE_KEYS:
            continue
        if k not in allowed_keys:
            continue
        result[k] = deepcopy(v)
    return result


def _ensure_advisory_only(item: dict) -> dict:
    if "advisory_only" in item:
        item["advisory_only"] = True
    return item


def _remove_embedded_replacement_applied(item: dict) -> dict:
    item.pop("replacement_applied", None)
    return item


def _sanitize_recommendation(rec: dict) -> dict:
    cleaned = _strip_private_keys(rec, _ALLOWED_RECOMMENDATION_KEYS)
    cleaned = _ensure_advisory_only(cleaned)
    cleaned = _remove_embedded_replacement_applied(cleaned)
    if "acceptance_reasons" in cleaned and not isinstance(cleaned["acceptance_reasons"], list):
        cleaned["acceptance_reasons"] = []
    if "warnings" in cleaned and not isinstance(cleaned["warnings"], list):
        cleaned["warnings"] = []
    return cleaned


def _sanitize_override_slot(slot: dict) -> dict:
    cleaned = _strip_private_keys(slot, _ALLOWED_OVERRIDE_KEYS)
    cleaned = _ensure_advisory_only(cleaned)
    cleaned = _remove_embedded_replacement_applied(cleaned)
    if "reasons" in cleaned and not isinstance(cleaned["reasons"], list):
        cleaned["reasons"] = []
    if "warnings" in cleaned and not isinstance(cleaned["warnings"], list):
        cleaned["warnings"] = []
    return cleaned


def _sanitize_blocked_symbol(bs: dict) -> dict:
    cleaned = _strip_private_keys(bs, _ALLOWED_BLOCKED_KEYS)
    cleaned = _ensure_advisory_only(cleaned)
    cleaned = _remove_embedded_replacement_applied(cleaned)
    if "reasons" in cleaned and not isinstance(cleaned["reasons"], list):
        cleaned["reasons"] = []
    if "warnings" in cleaned and not isinstance(cleaned["warnings"], list):
        cleaned["warnings"] = []
    return cleaned


def _sanitize_retained_symbol(rs: dict) -> dict:
    cleaned = _strip_private_keys(rs, _ALLOWED_RETAINED_KEYS)
    cleaned = _ensure_advisory_only(cleaned)
    cleaned = _remove_embedded_replacement_applied(cleaned)
    return cleaned


def _not_available_result() -> dict:
    return {
        "section_name": SECTION_NAME,
        "status": "NOT_AVAILABLE",
        "summary": "Controlled replacement plan not computed. No advisory available.",
        "override_slots": [],
        "replacement_recommendations": [],
        "blocked_symbols": [],
        "retained_symbols": [],
        "warnings": ["NO_PLAN_DATA"],
        "reasons": ["NO_PLAN_DATA"],
        "advisory_only": True,
        "replacement_applied": False,
    }


def build_replacement_report_section(
    plan: dict | None = None,
) -> dict:
    if not isinstance(plan, dict) or not plan:
        return _not_available_result()

    raw_status = safe_str(plan.get("status"), "NOT_AVAILABLE").upper()
    allowed_statuses = frozenset({
        "BLOCKED", "APPROVED_ADVISORY", "REJECTED", "DATA_INSUFFICIENT",
    })

    if raw_status not in allowed_statuses:
        return {
            "section_name": SECTION_NAME,
            "status": "NOT_AVAILABLE",
            "summary": "Controlled replacement plan not computed. No advisory available.",
            "override_slots": [],
            "replacement_recommendations": [],
            "blocked_symbols": [],
            "retained_symbols": [],
            "warnings": ["UNKNOWN_PLAN_STATUS"],
            "reasons": ["UNKNOWN_PLAN_STATUS"],
            "advisory_only": True,
            "replacement_applied": False,
        }

    raw_override_slots = safe_list(plan.get("override_slots"), [])
    raw_recommendations = safe_list(plan.get("replacement_recommendations"), [])
    raw_blocked = safe_list(plan.get("blocked_symbols"), [])
    raw_retained = safe_list(plan.get("retained_symbols"), [])
    raw_warnings = safe_list(plan.get("warnings"), [])
    raw_reasons = safe_list(plan.get("reasons"), [])

    override_slots = [_sanitize_override_slot(s) for s in raw_override_slots if isinstance(s, dict)]
    blocked_symbols = [_sanitize_blocked_symbol(b) for b in raw_blocked if isinstance(b, dict)]
    retained_symbols = [_sanitize_retained_symbol(r) for r in raw_retained if isinstance(r, dict)]

    warnings = [safe_str(w) for w in raw_warnings if isinstance(w, str)]
    reasons = [safe_str(r) for r in raw_reasons if isinstance(r, str)]

    if raw_status in ("BLOCKED", "REJECTED", "DATA_INSUFFICIENT"):
        replacement_recommendations: list[dict] = []
    else:
        replacement_recommendations = [
            _sanitize_recommendation(r) for r in raw_recommendations if isinstance(r, dict)
        ]

    if raw_status == "BLOCKED":
        summary = (
            "Controlled replacement blocked. "
            "Advisory only — no replacement applied."
        )
    elif raw_status == "REJECTED":
        summary = (
            "Controlled replacement rejected. "
            "Advisory only — no replacement applied."
        )
    elif raw_status == "DATA_INSUFFICIENT":
        summary = (
            "Controlled replacement data insufficient. "
            "Advisory unavailable — no replacement applied."
        )
    else:
        summary = (
            "Controlled replacement approved as advisory. "
            "Display only — no replacement applied."
        )

    return {
        "section_name": SECTION_NAME,
        "status": raw_status,
        "summary": summary,
        "override_slots": override_slots,
        "replacement_recommendations": replacement_recommendations,
        "blocked_symbols": blocked_symbols,
        "retained_symbols": retained_symbols,
        "warnings": warnings,
        "reasons": reasons,
        "advisory_only": True,
        "replacement_applied": False,
    }


_SAFETY_SUFFIX = " Advisory only; no replacement applied."
_ADVISORY_SUFFIX_MAX = 499


def summarize_replacement_report_section(
    section: dict | None = None,
) -> str:
    if not isinstance(section, dict) or not section:
        return "Controlled replacement report not available — advisory only; no replacement applied."

    status = safe_str(section.get("status"), "NOT_AVAILABLE")
    recs = safe_list(section.get("replacement_recommendations"), [])
    blocked = safe_list(section.get("blocked_symbols"), [])
    retained = safe_list(section.get("retained_symbols"), [])
    override_count = len(safe_list(section.get("override_slots"), []))
    rec_count = len(recs)
    blocked_count = len(blocked)
    retained_count = len(retained)
    warn_count = len(safe_list(section.get("warnings"), []))

    top_recs = ""
    if recs:
        top_parts: list[str] = []
        for r in recs[:3]:
            cs = safe_str(r.get("candidate_symbol"), "?")
            rs = safe_str(r.get("replace_symbol"), "?")
            s = f"{cs}->{rs}"
            score = r.get("replacement_score")
            if isinstance(score, (int, float)):
                s += f"({score:.1f})"
            top_parts.append(s)
        top_recs = " Recs: " + ", ".join(top_parts)

    warn_str = f" Warnings: {warn_count}" if warn_count else ""

    summary = (
        f"Report Status: {status}"
        f" Slots: {override_count}"
        f" Replacements: {rec_count}"
        f" Blocked: {blocked_count}"
        f" Retained: {retained_count}"
        f"{top_recs}{warn_str}{_SAFETY_SUFFIX}"
    )

    if len(summary) > _ADVISORY_SUFFIX_MAX:
        max_body = _ADVISORY_SUFFIX_MAX - len(_SAFETY_SUFFIX)
        summary = summary[:max_body] + _SAFETY_SUFFIX

    return summary
