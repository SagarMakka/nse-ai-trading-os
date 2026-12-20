from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from app.auto_healer_intelligence.diagnostics import DiagnosticStatus, DiagnosticFact, DoctorResult
from app.auto_healer_intelligence.constants import DIAGNOSTICS_VERSION
from app.auto_healer_intelligence.utils import utc_now


@dataclass
class OverallReadiness:
    overall_status: str
    blockers: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    human_required_items: list[str] = field(default_factory=list)
    confidence_score: float = 0.0
    one_line_summary: str = ""
    doctors: dict[str, DoctorResult] = field(default_factory=dict)
    root_cause_candidates: list[dict[str, Any]] = field(default_factory=list)
    recommended_next_action: str = ""
    diagnostics_version: str = DIAGNOSTICS_VERSION
    timestamp: str = ""


def build_readiness(doctor_results: dict[str, DoctorResult]) -> OverallReadiness:
    all_blockers: list[str] = []
    all_warnings: list[str] = []
    human_required_items: list[str] = []
    confidence_scores: list[float] = []

    for name, result in doctor_results.items():
        all_blockers.extend(result.blockers or [])
        all_warnings.extend(result.warnings or [])
        if result.human_required:
            human_required_items.append(name)
        if result.confidence > 0:
            confidence_scores.append(result.confidence)

    overall_status = _derive_overall(doctor_results)
    line = _one_line_summary(overall_status, all_blockers, all_warnings, human_required_items)

    return OverallReadiness(
        overall_status=overall_status,
        blockers=sorted(set(all_blockers)),
        warnings=sorted(set(all_warnings)),
        human_required_items=human_required_items,
        confidence_score=sum(confidence_scores) / len(confidence_scores) if confidence_scores else 0.0,
        one_line_summary=line,
        doctors=doctor_results,
        recommended_next_action=_recommend(overall_status, all_blockers),
        diagnostics_version=DIAGNOSTICS_VERSION,
        timestamp=utc_now().isoformat(),
    )


def _derive_overall(doctors: dict[str, DoctorResult]) -> str:
    status_order = [
        DiagnosticStatus.STOP.value,
        DiagnosticStatus.HUMAN_REQUIRED.value,
        DiagnosticStatus.BLOCKED.value,
        DiagnosticStatus.WARN.value,
        DiagnosticStatus.OK.value,
        DiagnosticStatus.UNKNOWN.value,
    ]
    current_rank = len(status_order) - 1
    for result in doctors.values():
        if result.status in status_order:
            rank = status_order.index(result.status)
            if rank < current_rank:
                current_rank = rank
    return status_order[current_rank]


def _one_line_summary(status: str, blockers: list[str], warnings: list[str], human_items: list[str]) -> str:
    if status == DiagnosticStatus.STOP.value:
        return f"STOP: {', '.join(blockers[:3])}"
    if status == DiagnosticStatus.HUMAN_REQUIRED.value:
        return f"HUMAN_REQUIRED: {', '.join(human_items[:3])}"
    if status == DiagnosticStatus.BLOCKED.value:
        return f"BLOCKED: {', '.join(blockers[:3])}"
    if status == DiagnosticStatus.WARN.value:
        return f"WARN: {', '.join(warnings[:3])}"
    return "READY"


def _recommend(status: str, blockers: list[str]) -> str:
    if status == DiagnosticStatus.STOP.value:
        return "STOP conditions detected - immediate investigation required"
    if status == DiagnosticStatus.HUMAN_REQUIRED.value:
        return "Human action required before proceeding"
    if status == DiagnosticStatus.BLOCKED.value:
        return "Resolve blockers: " + "; ".join(blockers[:5])
    if status == DiagnosticStatus.WARN.value:
        return "Address warnings for optimal operation"
    return "System is ready"
