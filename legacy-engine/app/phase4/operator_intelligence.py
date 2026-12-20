from __future__ import annotations

from copy import deepcopy
from typing import Any

SECTION_NAME = "OPERATOR_INTELLIGENCE"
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


def _pick_status(*values: Any) -> str:
    for v in values:
        if isinstance(v, str) and v.upper() in _WARN_STATUSES:
            return "WARN"
    for v in values:
        if isinstance(v, str) and (v.upper() in _GOOD_STATUSES or v == "OK"):
            return "READY"
    return "DATA_INSUFFICIENT"


def _collect_warnings(
    regime: dict,
    pulse: dict,
    evidence: dict,
    playbook: dict,
    replacement: dict,
    trade_quality: dict,
    smart_exit: dict,
    runtime_health: dict,
    input_warnings: list,
) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()

    for w in input_warnings:
        ws = _sanitize_text(w)
        if ws and ws not in seen:
            seen.add(ws)
            result.append(ws)

    for container, status_key in [
        (regime, "regime_quality"),
        (pulse, "pulse_status"),
        (evidence, "status"),
        (playbook, "route_status"),
        (replacement, "status"),
        (trade_quality, "status"),
        (smart_exit, "status"),
        (runtime_health, "health_status"),
    ]:
        if isinstance(container, dict):
            for k in (status_key, "status", "warnings"):
                raw = container.get(k)
                if isinstance(raw, str) and raw.upper() in _WARN_STATUSES:
                    label = safe_str(container.get("section_name", SECTION_NAME))
                    msg = f"{label}: {k}={raw}"
                    if msg not in seen:
                        seen.add(msg)
                        result.append(msg)
                elif isinstance(raw, list):
                    for item in raw:
                        istr = _sanitize_text(item)
                        if istr and istr not in seen:
                            seen.add(istr)
                            result.append(istr)

    return result


def _build_operator_notes(
    status: str,
    regime: dict,
    pulse: dict,
    evidence: dict,
    playbook: dict,
    replacement: dict,
    warnings: list,
) -> list[str]:
    notes: list[str] = []
    if status == "DATA_INSUFFICIENT":
        notes.append("Operator review: insufficient data to produce intelligence pack.")
        return notes

    if regime:
        r = safe_str(regime.get("regime"), "?")
        q = safe_str(regime.get("regime_quality"), "?")
        notes.append(f"Market regime: {r} (quality: {q}) — review regime classification.")

    if pulse:
        p = safe_str(pulse.get("pulse_status"), "?")
        notes.append(f"Current day pulse: {p} — review pulse analysis.")

    if evidence:
        s = safe_str(evidence.get("status"), "?")
        notes.append(f"Evidence board status: {s} — review evidence details.")

    if playbook:
        rs = safe_str(playbook.get("route_status"), "?")
        pb = safe_str(playbook.get("playbook_id"), "?")
        notes.append(f"Playbook route: {pb} (status: {rs}) — review routing quality.")

    if replacement:
        rs = safe_str(replacement.get("status"), "?")
        notes.append(f"Replacement advisory: {rs} — review replacement suggestions.")

    if warnings:
        notes.append(f"Active warnings ({len(warnings)}) — review before next cycle.")

    if not notes:
        notes.append("Operator review: all sections nominal.")

    return notes


def _build_summary(
    status: str,
    regime: dict,
    pulse: dict,
    evidence: dict,
    playbook: dict,
    replacement: dict,
    trade_quality: dict,
    smart_exit: dict,
    runtime_health: dict,
    warnings: list,
) -> str:
    if status == "DATA_INSUFFICIENT":
        return "Operator intelligence: insufficient data for advisory."

    parts: list[str] = ["Operator intelligence advisory"]
    if regime:
        r = safe_str(regime.get("regime"), "?")
        parts.append(f"regime={r}")
    if pulse:
        p = safe_str(pulse.get("pulse_status"), "?")
        parts.append(f"pulse={p}")
    if evidence:
        s = safe_str(evidence.get("status"), "?")
        parts.append(f"evidence={s}")
    if playbook:
        rs = safe_str(playbook.get("route_status"), "?")
        parts.append(f"playbook_route={rs}")
    if replacement:
        rs = safe_str(replacement.get("status"), "?")
        parts.append(f"replacement={rs}")
    if warnings:
        parts.append(f"warnings={len(warnings)}")

    summary = " | ".join(parts)

    if _contains_actionable(summary):
        summary = "[advisory text sanitized]"

    return summary


def build_operator_intelligence_pack(
    *,
    market_regime: dict | None = None,
    current_day_pulse: dict | None = None,
    evidence_board: dict | None = None,
    playbook_route: dict | None = None,
    playbook_governance: dict | None = None,
    replacement_advisory: dict | None = None,
    trade_quality: dict | None = None,
    smart_exit: dict | None = None,
    runtime_health: dict | None = None,
    warnings: list | None = None,
) -> dict:
    regime = deepcopy(safe_dict(market_regime))
    pulse = deepcopy(safe_dict(current_day_pulse))
    evidence = deepcopy(safe_dict(evidence_board))
    playbook = deepcopy(safe_dict(playbook_route))
    governance = deepcopy(safe_dict(playbook_governance))
    replacement = deepcopy(safe_dict(replacement_advisory))
    tq = deepcopy(safe_dict(trade_quality))
    se = deepcopy(safe_dict(smart_exit))
    rh = deepcopy(safe_dict(runtime_health))
    input_warnings = list(safe_list(warnings))

    has_meaningful_artifact = bool(
        regime or pulse or evidence or playbook or governance
        or replacement or tq or se or rh
    )

    accumulated_warnings = _collect_warnings(
        regime, pulse, evidence, playbook, replacement,
        tq, se, rh, input_warnings,
    )

    statuses_to_check: list[str] = []
    for container, keys in [
        (regime, ["regime_quality", "status"]),
        (pulse, ["pulse_status", "status"]),
        (evidence, ["status"]),
        (playbook, ["route_status", "status"]),
        (governance, ["governance_status", "status"]),
        (replacement, ["status"]),
        (tq, ["grade", "status"]),
        (se, ["status"]),
        (rh, ["health_status", "status"]),
    ]:
        if isinstance(container, dict):
            for k in keys:
                v = container.get(k)
                if isinstance(v, str):
                    statuses_to_check.append(v)

    if accumulated_warnings:
        final_status = "WARN"
    elif has_meaningful_artifact:
        check = _pick_status(*statuses_to_check)
        if check == "DATA_INSUFFICIENT" and not accumulated_warnings and has_meaningful_artifact:
            final_status = "READY"
        else:
            final_status = check
    else:
        final_status = "DATA_INSUFFICIENT"

    if final_status == "DATA_INSUFFICIENT" and has_meaningful_artifact and not accumulated_warnings:
        final_status = "READY"

    summary = _build_summary(
        final_status, regime, pulse, evidence, playbook, replacement,
        tq, se, rh, accumulated_warnings,
    )

    operator_notes = _build_operator_notes(
        final_status, regime, pulse, evidence, playbook, replacement,
        accumulated_warnings,
    )

    return {
        "section_name": SECTION_NAME,
        "status": final_status,
        "summary": summary,
        "regime": regime,
        "pulse": pulse,
        "evidence": evidence,
        "playbook": playbook,
        "governance": governance,
        "replacement": replacement,
        "trade_quality": tq,
        "smart_exit": se,
        "runtime_health": rh,
        "warnings": accumulated_warnings,
        "operator_notes": operator_notes,
        "advisory_only": True,
        "execution_action": "NONE",
    }


def summarize_operator_intelligence(pack: dict | None = None) -> str:
    if not isinstance(pack, dict) or not pack:
        return "OPERATOR_INTELLIGENCE: no data"

    status = _sanitize_text(pack.get("status"), "?")
    summary = _sanitize_text(pack.get("summary"), "")
    warnings = _sanitize_list(pack.get("warnings"))
    notes = _sanitize_list(pack.get("operator_notes"))

    lines: list[str] = [f"Operator Intelligence: {status}"]
    if summary:
        lines.append(f"  Summary: {summary}")
    if warnings:
        lines.append(f"  Warnings ({len(warnings)}): {'; '.join(warnings[:5])}")
    if notes:
        lines.append(f"  Notes ({len(notes)}): {'; '.join(notes[:3])}")

    lines.append("  Advisory only — no execution action.")

    return "\n".join(lines)
