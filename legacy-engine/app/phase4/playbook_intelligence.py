from __future__ import annotations

from copy import deepcopy
from typing import Any

SECTION_NAME = "PLAYBOOK_INTELLIGENCE"
ADVISORY_ONLY = True

_ACTIONABLE_TERMS = frozenset({
    "replace now", "apply replacement", "execute swap", "swap now",
    "trade now", "place order", "send order", "modify order",
    "cancel order", "buy now", "sell now",
})

_WARN_ROUTE_STATUSES = frozenset({
    "BLOCKED", "BLOCKING", "REJECTED", "WARNING", "UNKNOWN",
})

_GOOD_ROUTE_STATUSES = frozenset({
    "OK", "ACCEPTED", "APPROVED", "READY",
})

_WARN_GOVERNANCE_STATUSES = frozenset({
    "WARNING", "BLOCKED", "REJECTED", "UNKNOWN",
})

_GOOD_GOVERNANCE_STATUSES = frozenset({
    "OK", "APPROVED", "ACCEPTED", "READY",
})

_DEGRADED_MATURITY = frozenset({
    "DEGRADED", "RETIRED",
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


def _extract_selected_playbook(route: dict, governance: dict) -> str:
    pb = safe_str(route.get("playbook_id"))
    if pb:
        return pb
    pb = safe_str(governance.get("playbook_id"))
    if pb:
        return pb
    pb = safe_str(route.get("playbook_family"))
    if pb:
        return pb
    return ""


def _extract_confidence_band(route: dict) -> str:
    score = route.get("confidence_score")
    if isinstance(score, (int, float)):
        if score >= 70:
            return "HIGH"
        elif score >= 45:
            return "MEDIUM"
        else:
            return "LOW"
    return "UNKNOWN"


def _extract_supporting_factors(
    route: dict,
    governance: dict,
    market_regime: dict,
    evidence_board: dict,
    current_day_pulse: dict,
) -> list[str]:
    factors: list[str] = []
    seen: set[str] = set()

    route_status = safe_str(route.get("route_status"))
    if route_status.upper() in _GOOD_ROUTE_STATUSES:
        msg = f"Route status: {route_status}"
        if msg not in seen:
            seen.add(msg)
            factors.append(msg)

    gov_status = safe_str(governance.get("governance_status"))
    if gov_status.upper() in _GOOD_GOVERNANCE_STATUSES:
        msg = f"Governance status: {gov_status}"
        if msg not in seen:
            seen.add(msg)
            factors.append(msg)

    if route.get("confidence_score") is not None:
        score = route["confidence_score"]
        if isinstance(score, (int, float)) and score >= 50:
            msg = f"Confidence score: {score:.1f}"
            if msg not in seen:
                seen.add(msg)
                factors.append(msg)

    maturity = safe_str(route.get("maturity_state"))
    if maturity and maturity.upper() not in _DEGRADED_MATURITY:
        msg = f"Maturity: {maturity}"
        if msg not in seen:
            seen.add(msg)
            factors.append(msg)

    regime_val = safe_str(market_regime.get("regime"))
    if regime_val:
        msg = f"Market regime: {regime_val}"
        if msg not in seen:
            seen.add(msg)
            factors.append(msg)

    pulse_status = safe_str(current_day_pulse.get("pulse_status"))
    if pulse_status and pulse_status.upper() in _GOOD_STATUSES:
        msg = f"Pulse status: {pulse_status}"
        if msg not in seen:
            seen.add(msg)
            factors.append(msg)

    evidence_status = safe_str(evidence_board.get("status"))
    if evidence_status and evidence_status.upper() in _GOOD_STATUSES:
        msg = f"Evidence status: {evidence_status}"
        if msg not in seen:
            seen.add(msg)
            factors.append(msg)

    return factors


def _extract_weaknesses(
    route: dict,
    governance: dict,
    market_regime: dict,
    evidence_board: dict,
    current_day_pulse: dict,
) -> list[str]:
    weak: list[str] = []
    seen: set[str] = set()

    route_status = safe_str(route.get("route_status"))
    if route_status and route_status.upper() not in _GOOD_ROUTE_STATUSES:
        msg = f"Route status: {route_status}"
        if msg not in seen:
            seen.add(msg)
            weak.append(msg)

    gov_status = safe_str(governance.get("governance_status"))
    if gov_status and gov_status.upper() not in _GOOD_GOVERNANCE_STATUSES:
        msg = f"Governance status: {gov_status}"
        if msg not in seen:
            seen.add(msg)
            weak.append(msg)

    if route.get("confidence_score") is not None:
        score = route["confidence_score"]
        if isinstance(score, (int, float)) and score < 50:
            msg = f"Low confidence: {score:.1f}"
            if msg not in seen:
                seen.add(msg)
                weak.append(msg)

    maturity = safe_str(route.get("maturity_state"))
    if maturity and maturity.upper() in _DEGRADED_MATURITY:
        msg = f"Maturity: {maturity}"
        if msg not in seen:
            seen.add(msg)
            weak.append(msg)

    if governance and governance.get("eligible_for_demotion"):
        msg = "Eligible for demotion"
        if msg not in seen:
            seen.add(msg)
            weak.append(msg)

    regime_quality = safe_str(market_regime.get("regime_quality"))
    if regime_quality and regime_quality.upper() in ("LOW", "DATA_INSUFFICIENT"):
        msg = f"Regime quality: {regime_quality}"
        if msg not in seen:
            seen.add(msg)
            weak.append(msg)

    evidence_status = safe_str(evidence_board.get("status"))
    if evidence_status and evidence_status.upper() in ("BLOCKING", "WARNING", "UNKNOWN"):
        msg = f"Evidence status: {evidence_status}"
        if msg not in seen:
            seen.add(msg)
            weak.append(msg)

    return weak


def _extract_blockers(
    route: dict,
    governance: dict,
    market_regime: dict,
    evidence_board: dict,
    current_day_pulse: dict,
    input_warnings: list,
) -> list[str]:
    blockers: list[str] = []
    seen: set[str] = set()

    for w in input_warnings:
        ws = _sanitize_text(w)
        if ws and ws not in seen:
            seen.add(ws)
            blockers.append(ws)

    route_warnings = safe_list(route.get("warnings"))
    for w in route_warnings:
        ws = _sanitize_text(w)
        if ws and ws not in seen:
            seen.add(ws)
            blockers.append(ws)

    gov_warnings = safe_list(governance.get("warnings"))
    for w in gov_warnings:
        ws = _sanitize_text(w)
        if ws and ws not in seen:
            seen.add(ws)
            blockers.append(ws)

    if route.get("route_status") and safe_str(route["route_status"]).upper() in _WARN_ROUTE_STATUSES:
        msg = f"Route blocked: {route['route_status']}"
        if msg not in seen:
            seen.add(msg)
            blockers.append(msg)

    if governance.get("governance_status") and safe_str(governance["governance_status"]).upper() in _WARN_GOVERNANCE_STATUSES:
        msg = f"Governance blocked: {governance['governance_status']}"
        if msg not in seen:
            seen.add(msg)
            blockers.append(msg)

    evidence_blockers = safe_list(evidence_board.get("blockers"))
    for b in evidence_blockers:
        bs = _sanitize_text(b)
        if bs and bs not in seen:
            seen.add(bs)
            blockers.append(bs)

    return blockers


def _build_summary(
    selected_playbook: str,
    route_status: str,
    maturity_state: str,
    confidence_band: str,
    supporting_factors: list,
    weaknesses: list,
    blockers: list,
) -> str:
    parts: list[str] = [f"Playbook intelligence advisory"]

    if selected_playbook:
        parts.append(f"selected={selected_playbook}")
    parts.append(f"route={route_status}")
    if maturity_state:
        parts.append(f"maturity={maturity_state}")
    parts.append(f"confidence={confidence_band}")
    if supporting_factors:
        parts.append(f"factors={len(supporting_factors)}")
    if weaknesses:
        parts.append(f"weaknesses={len(weaknesses)}")
    if blockers:
        parts.append(f"blockers={len(blockers)}")

    summary = " | ".join(parts)

    if _contains_actionable(summary):
        summary = "[advisory text sanitized]"

    return summary


def build_playbook_intelligence(
    *,
    playbook_route: dict | None = None,
    playbook_governance: dict | None = None,
    market_regime: dict | None = None,
    evidence_board: dict | None = None,
    current_day_pulse: dict | None = None,
    warnings: list | None = None,
) -> dict:
    route = deepcopy(safe_dict(playbook_route))
    governance = deepcopy(safe_dict(playbook_governance))
    regime = deepcopy(safe_dict(market_regime))
    evidence = deepcopy(safe_dict(evidence_board))
    pulse = deepcopy(safe_dict(current_day_pulse))
    input_warnings = list(safe_list(warnings))

    has_any_input = bool(
        route or governance or regime or evidence or pulse or input_warnings
    )

    selected_playbook = _sanitize_text(_extract_selected_playbook(route, governance))
    route_status_raw = safe_str(route.get("route_status"), "UNKNOWN")
    maturity_state = safe_str(route.get("maturity_state"), "")
    confidence_band = _extract_confidence_band(route)

    supporting_factors = _extract_supporting_factors(
        route, governance, regime, evidence, pulse,
    )
    weaknesses = _extract_weaknesses(
        route, governance, regime, evidence, pulse,
    )
    blockers = _extract_blockers(
        route, governance, regime, evidence, pulse, input_warnings,
    )
    diagnostics: list[str] = []

    if route:
        diagnostics.append(f"Route family: {safe_str(route.get('playbook_family', ''))}")
        inputs = _sanitize_list(route.get("inputs_used"))
        if inputs:
            diagnostics.append(f"Inputs: {', '.join(inputs)}")

    if governance:
        prev_state = safe_str(governance.get("previous_state", ""))
        rec_state = safe_str(governance.get("recommended_state", ""))
        if prev_state and rec_state:
            diagnostics.append(f"Governance: {prev_state} -> {rec_state}")
        reasons = safe_list(governance.get("reasons"))
        for r in reasons[:3]:
            rs = _sanitize_text(r)
            if rs:
                diagnostics.append(f"Reason: {rs}")

    all_warnings: list[str] = []
    seen: set[str] = set()
    for item in input_warnings + safe_list(route.get("warnings")) + safe_list(governance.get("warnings")):
        ws = _sanitize_text(item)
        if ws and ws not in seen:
            seen.add(ws)
            all_warnings.append(ws)

    if not has_any_input:
        status = "DATA_INSUFFICIENT"
        selected_playbook = ""
        route_status_raw = "UNKNOWN"
        maturity_state = ""
        confidence_band = "UNKNOWN"
        supporting_factors = []
        weaknesses = []
        blockers = []
        diagnostics = []
    elif ((route and route_status_raw.upper() in _WARN_ROUTE_STATUSES)
          or (governance and safe_str(governance.get("governance_status", "")).upper() in _WARN_GOVERNANCE_STATUSES)
          or all_warnings):
        status = "WARN"
    elif ((route and route_status_raw.upper() in _GOOD_ROUTE_STATUSES)
          or (governance and safe_str(governance.get("governance_status", "")).upper() in _GOOD_GOVERNANCE_STATUSES)):
        status = "READY"
    else:
        status = "READY"

    if not route and not governance and has_any_input:
        pass

    summary = _build_summary(
        selected_playbook, route_status_raw, maturity_state,
        confidence_band, supporting_factors, weaknesses, blockers,
    )

    return {
        "section_name": SECTION_NAME,
        "status": status,
        "summary": summary,
        "selected_playbook": selected_playbook,
        "route_status": route_status_raw,
        "maturity_state": maturity_state,
        "confidence_band": confidence_band,
        "supporting_factors": supporting_factors,
        "weaknesses": weaknesses,
        "blockers": blockers,
        "diagnostics": diagnostics,
        "warnings": all_warnings,
        "advisory_only": True,
        "execution_action": "NONE",
    }


_GOOD_STATUSES = frozenset({
    "OK", "READY", "ACCEPTED", "APPROVED", "APPROVED_ADVISORY",
    "PASS", "ACTIVE",
})


def summarize_playbook_intelligence(section: dict | None = None) -> str:
    if not isinstance(section, dict) or not section:
        return "PLAYBOOK_INTELLIGENCE: no data"

    status = _sanitize_text(section.get("status"), "?")
    selected = _sanitize_text(section.get("selected_playbook"), "?")
    route_st = _sanitize_text(section.get("route_status"), "?")
    maturity = _sanitize_text(section.get("maturity_state"), "?")
    conf_band = _sanitize_text(section.get("confidence_band"), "?")
    factors = _sanitize_list(section.get("supporting_factors"))
    weaknesses = _sanitize_list(section.get("weaknesses"))
    blockers = _sanitize_list(section.get("blockers"))
    warns = _sanitize_list(section.get("warnings"))

    lines: list[str] = [f"Playbook Intelligence: {status}"]
    lines.append(f"  Playbook: {selected}")
    lines.append(f"  Route: {route_st} | Maturity: {maturity} | Confidence: {conf_band}")
    if factors:
        lines.append(f"  Factors ({len(factors)}): {'; '.join(factors[:3])}")
    if weaknesses:
        lines.append(f"  Weaknesses ({len(weaknesses)}): {'; '.join(weaknesses[:3])}")
    if blockers:
        lines.append(f"  Blockers ({len(blockers)}): {'; '.join(blockers[:3])}")
    if warns:
        lines.append(f"  Warnings ({len(warns)}): {'; '.join(warns[:3])}")
    lines.append("  Advisory only — no execution action.")

    return "\n".join(lines)
