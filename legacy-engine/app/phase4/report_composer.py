from __future__ import annotations

from copy import deepcopy
from typing import Any

from app.phase4.operator_intelligence import (
    build_operator_intelligence_pack,
    summarize_operator_intelligence,
)
from app.phase4.playbook_intelligence import (
    build_playbook_intelligence,
    summarize_playbook_intelligence,
)

REPORT_NAME = "PHASE4_BATCH_A_REPORT"
ADVISORY_ONLY = True

_ACTIONABLE_TERMS = frozenset({
    "replace now", "apply replacement", "execute swap", "swap now",
    "trade now", "place order", "send order", "modify order",
    "cancel order", "buy now", "sell now",
})

_WARN_STATUSES = frozenset({
    "BLOCKED", "REJECTED", "WARNING", "WARN", "DEGRADED",
    "INSUFFICIENT", "DATA_INSUFFICIENT", "BLOCKING",
})

_GOOD_STATUSES = frozenset({
    "OK", "READY", "ACCEPTED", "APPROVED", "APPROVED_ADVISORY",
    "PASS", "ACTIVE",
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


def _aggregate_report_status(
    operator_intel: dict,
    playbook_intel: dict,
) -> str:
    has_operator = bool(operator_intel)
    has_playbook = bool(playbook_intel)

    if not has_operator and not has_playbook:
        return "DATA_INSUFFICIENT"

    for section in (operator_intel, playbook_intel):
        if isinstance(section, dict):
            s = safe_str(section.get("status"))
            if s.upper() in _WARN_STATUSES:
                return "WARN"

    if has_operator or has_playbook:
        return "READY"

    return "DATA_INSUFFICIENT"


def _collect_report_warnings(
    operator_intel: dict,
    playbook_intel: dict,
    extra_sections: list,
    metadata: dict,
    input_warnings: list,
) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()

    for w in input_warnings:
        ws = _sanitize_text(w)
        if ws and ws not in seen:
            seen.add(ws)
            result.append(ws)

    for section in (operator_intel, playbook_intel):
        if isinstance(section, dict):
            sec_warns = safe_list(section.get("warnings"))
            for w in sec_warns:
                ws = _sanitize_text(w)
                if ws and ws not in seen:
                    seen.add(ws)
                    result.append(ws)

    for es in extra_sections:
        if isinstance(es, dict):
            es_warns = safe_list(es.get("warnings"))
            for w in es_warns:
                ws = _sanitize_text(w)
                if ws and ws not in seen:
                    seen.add(ws)
                    result.append(ws)

    return result


def _sanitize_extra_sections(extra_sections: list | None) -> list:
    raw = safe_list(extra_sections)
    result: list[dict] = []
    for item in raw:
        if isinstance(item, dict):
            safe_item: dict[str, Any] = {}
            for k in ("name", "status", "summary", "section_name"):
                if k in item:
                    safe_item[k] = _sanitize_text(item[k])
            if not safe_item:
                safe_item["name"] = _sanitize_text(item.get("name", "extra_section"))
            result.append(safe_item)
    return result


def build_phase4_batch_a_report_pack(
    *,
    operator_intelligence: dict | None = None,
    playbook_intelligence: dict | None = None,
    replacement_preview: str | None = None,
    extra_sections: list | None = None,
    metadata: dict | None = None,
) -> dict:
    operator_intel = deepcopy(safe_dict(operator_intelligence))
    playbook_intel = deepcopy(safe_dict(playbook_intelligence))
    safe_preview = _sanitize_text(replacement_preview, "")
    safe_extra = _sanitize_extra_sections(extra_sections)
    safe_meta = deepcopy(safe_dict(metadata))

    report_status = _aggregate_report_status(operator_intel, playbook_intel)

    report_warnings = _collect_report_warnings(
        operator_intel, playbook_intel, safe_extra, safe_meta, [],
    )

    summary_parts: list[str] = [f"Phase 4 Batch-A report"]
    if operator_intel:
        op_status = safe_str(operator_intel.get("status"), "?")
        summary_parts.append(f"operator={op_status}")
    if playbook_intel:
        pb_status = safe_str(playbook_intel.get("status"), "?")
        summary_parts.append(f"playbook={pb_status}")
    if report_warnings:
        summary_parts.append(f"warnings={len(report_warnings)}")

    summary = " | ".join(summary_parts)
    if _contains_actionable(summary):
        summary = "[advisory text sanitized]"

    return {
        "report_name": REPORT_NAME,
        "status": report_status,
        "summary": summary,
        "operator_intelligence": operator_intel,
        "playbook_intelligence": playbook_intel,
        "replacement_preview": safe_preview,
        "extra_sections": safe_extra,
        "metadata": safe_meta,
        "warnings": report_warnings,
        "advisory_only": True,
        "execution_action": "NONE",
    }


def compose_phase4_batch_a_report(
    *,
    market_regime: dict | None = None,
    current_day_pulse: dict | None = None,
    evidence_board: dict | None = None,
    playbook_route: dict | None = None,
    playbook_governance: dict | None = None,
    replacement_advisory: dict | None = None,
    replacement_preview: str | None = None,
    trade_quality: dict | None = None,
    smart_exit: dict | None = None,
    runtime_health: dict | None = None,
    warnings: list | None = None,
    metadata: dict | None = None,
    extra_sections: list | None = None,
) -> dict:
    input_warnings = list(safe_list(warnings))

    operator_intel = build_operator_intelligence_pack(
        market_regime=market_regime,
        current_day_pulse=current_day_pulse,
        evidence_board=evidence_board,
        playbook_route=playbook_route,
        playbook_governance=playbook_governance,
        replacement_advisory=replacement_advisory,
        trade_quality=trade_quality,
        smart_exit=smart_exit,
        runtime_health=runtime_health,
        warnings=input_warnings,
    )

    playbook_intel = build_playbook_intelligence(
        playbook_route=playbook_route,
        playbook_governance=playbook_governance,
        market_regime=market_regime,
        evidence_board=evidence_board,
        current_day_pulse=current_day_pulse,
        warnings=input_warnings,
    )

    return build_phase4_batch_a_report_pack(
        operator_intelligence=operator_intel,
        playbook_intelligence=playbook_intel,
        replacement_preview=replacement_preview,
        extra_sections=extra_sections,
        metadata=metadata,
    )


def render_phase4_batch_a_report(report_pack: dict | None = None) -> str:
    if not isinstance(report_pack, dict) or not report_pack:
        return _render_baseline()

    report_name = safe_str(report_pack.get("report_name"), REPORT_NAME)
    status = safe_str(report_pack.get("status"), "?")
    summary = _sanitize_text(report_pack.get("summary"), "")

    operator_intel = safe_dict(report_pack.get("operator_intelligence"))
    playbook_intel = safe_dict(report_pack.get("playbook_intelligence"))
    replacement_preview = _sanitize_text(report_pack.get("replacement_preview"), "")
    extra_sections = safe_list(report_pack.get("extra_sections"))
    metadata = safe_dict(report_pack.get("metadata"))
    warnings_list = _sanitize_list(report_pack.get("warnings"))

    lines: list[str] = [
        f"=== {report_name} ===",
        f"Status: {status}",
        f"Summary: {summary}",
        "",
    ]

    if operator_intel:
        lines.append("--- OPERATOR_INTELLIGENCE ---")
        lines.append(summarize_operator_intelligence(operator_intel))
        lines.append("")
    else:
        lines.append("--- OPERATOR_INTELLIGENCE ---")
        lines.append("No operator intelligence data.")
        lines.append("")

    if playbook_intel:
        lines.append("--- PLAYBOOK_INTELLIGENCE ---")
        lines.append(summarize_playbook_intelligence(playbook_intel))
        lines.append("")
    else:
        lines.append("--- PLAYBOOK_INTELLIGENCE ---")
        lines.append("No playbook intelligence data.")
        lines.append("")

    if replacement_preview:
        lines.append("--- REPLACEMENT_PREVIEW ---")
        lines.append(replacement_preview)
        lines.append("")

    if extra_sections:
        lines.append("--- EXTRA SECTIONS ---")
        for es in extra_sections:
            if isinstance(es, dict):
                es_name = _sanitize_text(es.get("name") or es.get("section_name"), "?")
                es_status = _sanitize_text(es.get("status"), "?")
                es_summary = _sanitize_text(es.get("summary"), "")
                lines.append(f"  [{es_name}] status={es_status} summary={es_summary}")
        lines.append("")

    if metadata:
        lines.append("--- METADATA ---")
        for k, v in metadata.items():
            lines.append(f"  {_sanitize_text(k)}: {_sanitize_text(v)}")
        lines.append("")

    if warnings_list:
        lines.append("--- WARNINGS ---")
        for w in warnings_list:
            lines.append(f"  - {w}")
        lines.append("")

    lines.append("--- ADVISORY ONLY ---")
    lines.append("This report is advisory only. No execution action required.")
    lines.append("No execution action.")

    result = "\n".join(lines)

    if _contains_actionable(result):
        return (
            "=== PHASE4_BATCH_A_REPORT ===\n"
            "Status: WARN\n"
            "Summary: [advisory text sanitized]\n"
            "\n"
            "--- OPERATOR_INTELLIGENCE ---\n"
            "[advisory text sanitized]\n"
            "\n"
            "--- PLAYBOOK_INTELLIGENCE ---\n"
            "[advisory text sanitized]\n"
            "\n"
            "--- ADVISORY ONLY ---\n"
            "This report is advisory only. No execution action required.\n"
            "No execution action.\n"
        )

    return result


def _render_baseline() -> str:
    return (
        "=== PHASE4_BATCH_A_REPORT ===\n"
        "Status: DATA_INSUFFICIENT\n"
        "Summary: No report data available.\n"
        "\n"
        "--- OPERATOR_INTELLIGENCE ---\n"
        "No operator intelligence data.\n"
        "\n"
        "--- PLAYBOOK_INTELLIGENCE ---\n"
        "No playbook intelligence data.\n"
        "\n"
        "--- ADVISORY ONLY ---\n"
        "This report is advisory only. No execution action required.\n"
        "No execution action.\n"
    )
