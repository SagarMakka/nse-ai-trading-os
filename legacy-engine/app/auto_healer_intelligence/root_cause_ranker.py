from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any

from app.auto_healer_intelligence.diagnostics import DiagnosticStatus, DiagnosticFact, DoctorResult
from app.auto_healer_intelligence.failure_taxonomy import FailureCategory, classify_fact
from app.auto_healer_intelligence.confidence import compute_confidence, confidence_from_doctor_facts
from app.auto_healer_intelligence.utils import utc_now


@dataclass
class RootCauseCandidate:
    root_cause_id: str
    category: FailureCategory
    severity: str
    confidence: float
    evidence: list[DiagnosticFact]
    symptoms: list[str]
    trading_impact: str
    safe_healability: str
    human_required: bool
    first_detected_source: str
    recommended_action: str


SYMPTOM_TO_CAUSE: dict[str, str] = {
    "TICK_CACHE_STALE": "TICK_FEED_DISABLED",
    "TICK_CACHE_MISSING": "TICK_FEED_DISABLED",
    "CACHE_SESSION_STALE_DATE": "SESSION",
    "CACHE_SESSION_ACTIVE_BUT_STALE": "SESSION",
    "PROVIDER_STATE_WARMING": "PROVIDER",
    "PROVIDER_COOLDOWN_ACTIVE": "DHAN_PROVIDER_RATE_LIMITED",
    "WATCHDOG": "KILL_SWITCH_HALTED",
}


SEVERITY_ORDER = {"P0": 0, "P1": 1, "P2": 2, "P3": 3, "INFO": 4}

HIGH_RANK_CAUSES: set[str] = {
    "KILL_SWITCH_HALTED",
    "LIVE_FLAGS_UNSAFE",
    "STARTUP_LIVE_FLAGS_UNSAFE",
    "DHAN_TOKEN_EXPIRED",
    "DHAN_TOKEN_MISSING",
    "WS_DEPENDENCY_MISSING",
    "TICK_CACHE_STALE_WITH_OPEN_POSITIONS",
    "PROVIDER_STATE_AUTH_FAILED",
    "FINAL30_NOT_LOCKED",
    "FINAL30_LOCKED_ZERO_COUNT",
    "CACHE_CRITICAL_STATE_BLOCKED",
    "CONTRADICTION_LIVE_FLAGS_UNSAFE_BUT_PAPER_READY",
    "CONTRADICTION_AUTO_APPROVAL_SAFE_WITH_LIVE_FLAGS",
}


def rank_root_causes(doctors: dict[str, DoctorResult]) -> list[RootCauseCandidate]:
    all_facts: list[DiagnosticFact] = []
    for result in doctors.values():
        all_facts.extend(result.facts or [])

    grouped = _group_related_facts(all_facts)
    ranked = _rank_groups(grouped)
    return ranked


def _group_related_facts(facts: list[DiagnosticFact]) -> dict[str, list[DiagnosticFact]]:
    groups: dict[str, list[DiagnosticFact]] = {}
    for f in facts:
        category = classify_fact(f.fact_id).value
        groups.setdefault(category, []).append(f)

    for symptom_fact_id, cause_fact_id in SYMPTOM_TO_CAUSE.items():
        symptom_facts = [f for f in facts if f.fact_id == symptom_fact_id]
        cause_facts = [f for f in facts if f.fact_id == cause_fact_id]
        if symptom_facts and cause_facts:
            cause_category = classify_fact(cause_fact_id).value
            groups.setdefault(cause_category, []).extend(symptom_facts)
            if cause_category in groups and symptom_fact_id in [f.fact_id for f in groups.get(classify_fact(symptom_fact_id).value, [])]:
                pass

    return groups


def _rank_groups(groups: dict[str, list[DiagnosticFact]]) -> list[RootCauseCandidate]:
    candidates: list[RootCauseCandidate] = []
    for category_name, fact_list in groups.items():
        if not fact_list:
            continue
        severity = _group_severity(fact_list)
        category = _safe_category(category_name)
        conf = confidence_from_doctor_facts(fact_list)
        symptoms = [f.fact_id for f in fact_list if f.status not in (DiagnosticStatus.OK.value,)]
        human_req = any(f.human_required for f in fact_list)
        root_cause_id = f"RC_{category_name}_{severity}"
        safe_heal = _assess_safe_healability(category_name, severity, fact_list)

        candidates.append(RootCauseCandidate(
            root_cause_id=root_cause_id,
            category=category,
            severity=severity,
            confidence=conf,
            evidence=fact_list,
            symptoms=symptoms,
            trading_impact=_trading_impact(severity),
            safe_healability=safe_heal,
            human_required=human_req,
            first_detected_source=fact_list[0].source or category_name,
            recommended_action=_recommended_action(category_name, severity, fact_list),
        ))

    candidates.sort(key=_sort_key)
    return candidates


def _group_severity(facts: list[DiagnosticFact]) -> str:
    for s in ("P0", "P1"):
        if any(f.severity == s for f in facts):
            return s
    if any(f.severity == "P2" for f in facts):
        return "P2"
    return "P3"


def _safe_category(name: str) -> FailureCategory:
    try:
        return FailureCategory(name)
    except ValueError:
        return FailureCategory.UNKNOWN


def _assess_safe_healability(category: str, severity: str, facts: list[DiagnosticFact]) -> str:
    if any(f.fact_id in HIGH_RANK_CAUSES for f in facts):
        return "HUMAN_REQUIRED"
    if severity in ("P0", "P1"):
        return "APPROVAL_REQUIRED"
    if any(f.human_required for f in facts):
        return "HUMAN_REQUIRED"
    return "SAFE_AUTO_ELIGIBLE"


def _trading_impact(severity: str) -> str:
    impact_map = {
        "P0": "BLOCKED - trading cannot proceed",
        "P1": "BLOCKED - requires resolution before trading",
        "P2": "DEGRADED - may affect trade quality",
        "P3": "MINOR - low impact on operations",
        "INFO": "NONE - informational only",
    }
    return impact_map.get(severity, "UNKNOWN")


def _recommended_action(category: str, severity: str, facts: list[DiagnosticFact]) -> str:
    for f in facts:
        if f.fact_id == "KILL_SWITCH_HALTED":
            return "Investigate kill switch cause and reset with nse-kill-switch --reset"
        if f.fact_id in ("LIVE_FLAGS_UNSAFE", "STARTUP_LIVE_FLAGS_UNSAFE"):
            return "Set TRADING_MODE=PAPER, disable ALLOW_LIVE_TRADING and DHAN_LIVE_ORDER_ENABLED"
        if f.fact_id in ("DHAN_TOKEN_EXPIRED", "DHAN_TOKEN_MISSING"):
            return "Renew Dhan access token from Dhan web console"
        if f.fact_id == "WS_DEPENDENCY_MISSING":
            return "Install websocket-client: pip install websocket-client"
        if f.fact_id in ("FINAL30_NOT_LOCKED", "FINAL30_LOCKED_ZERO_COUNT"):
            return "Run nse-final-30 to lock Final30 universe"
        if f.fact_id == "CACHE_CRITICAL_STATE_BLOCKED":
            return "Repair corrupted state files or restore from backup"
    if severity in ("P0", "P1"):
        return f"Resolve {category} issue - may require human intervention"
    return f"Monitor {category} - may auto-resolve"


def _sort_key(candidate: RootCauseCandidate) -> tuple:
    severity_order = SEVERITY_ORDER.get(candidate.severity, 99)
    return (severity_order, -candidate.confidence)
