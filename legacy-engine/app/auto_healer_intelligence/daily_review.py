from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone, timedelta
from typing import Any

from app.auto_healer_intelligence.utils import safe_read_jsonl, safe_read_json, utc_now, write_safe_json
from app.auto_healer_intelligence.constants import INCIDENT_MEMORY_PATH, RECOVERY_JOURNAL_PATH, DOCTOR_LATEST_PATH, DAILY_REVIEW_LATEST_PATH, REPORTS_ROOT
from app.auto_healer_intelligence.learning_engine import analyze_recurrence
from app.auto_healer_intelligence.diagnostics import DoctorResult


@dataclass
class DailyReview:
    date: str
    health_score: float
    top_recurring_issues: list[dict[str, Any]]
    healed_automatically: list[str]
    refused_actions: list[str]
    approval_required_actions: list[str]
    human_required_actions: list[str]
    unresolved_issues: list[str]
    next_session_readiness: str
    dhan_health: str
    websocket_health: str
    tick_feed_health: str
    final30_health: str
    provider_health: str
    position_monitor_health: str
    paper_safety: str
    recommended_next_tasks: list[str]
    timestamp: str = ""


def generate_daily_review(doctors: dict[str, DoctorResult] | None = None) -> DailyReview:
    now = utc_now()
    today = now.date().isoformat()

    incidents = safe_read_jsonl(INCIDENT_MEMORY_PATH, [])
    journal = safe_read_jsonl(RECOVERY_JOURNAL_PATH, [])

    today_incidents = [i for i in incidents if i.get("last_seen", "").startswith(today)]
    recurring = analyze_recurrence()

    health_score = _compute_health_score(doctors, today_incidents, journal)
    top_issues = sorted(recurring, key=lambda r: r.occurrence_count, reverse=True)[:5]

    auto_healed = [e.get("action_id", "") for e in journal if e.get("overall_status") == "OK" and e.get("executed_actions")]
    refused = [e.get("action_id", "") for e in journal if e.get("refused_actions")]
    approval_req = [e.get("action_id", "") for e in journal if e.get("approval_required_actions")]
    human_req = [e.get("action_id", "") for e in journal if e.get("human_required_actions")]

    unresolved = [i.get("issue_id", "") for i in today_incidents if not i.get("last_resolution")]

    drs = _doctor_readiness(doctors)

    next_tasks = _recommend_next_tasks(health_score, unresolved, drs)

    return DailyReview(
        date=today,
        health_score=health_score,
        top_recurring_issues=[{"title": r.title, "occurrences": r.occurrence_count} for r in top_issues],
        healed_automatically=list(set(auto_healed)),
        refused_actions=list(set(refused)),
        approval_required_actions=list(set(approval_req)),
        human_required_actions=list(set(human_req)),
        unresolved_issues=list(set(unresolved)),
        next_session_readiness=_next_session_readiness(drs, unresolved),
        dhan_health=drs.get("dhan_doctor", "UNKNOWN"),
        websocket_health=drs.get("websocket_doctor", "UNKNOWN"),
        tick_feed_health=drs.get("tick_feed_doctor", "UNKNOWN"),
        final30_health=drs.get("final30_doctor", "UNKNOWN"),
        provider_health=drs.get("provider_doctor", "UNKNOWN"),
        position_monitor_health=drs.get("position_safety_doctor", "UNKNOWN"),
        paper_safety=drs.get("paper_safety", "OK"),
        recommended_next_tasks=next_tasks,
        timestamp=now.isoformat(),
    )


def _compute_health_score(
    doctors: dict[str, DoctorResult] | None,
    incidents: list[dict[str, Any]],
    journal: list[dict[str, Any]],
) -> float:
    score = 80.0

    if doctors:
        blocking_count = sum(1 for d in doctors.values() if d.status in ("BLOCKED", "STOP", "HUMAN_REQUIRED"))
        total = len(doctors)
        if total > 0:
            score -= (blocking_count / total) * 40

    if incidents:
        score -= len(incidents) * 5

    today_entries = [j for j in journal if j.get("timestamp", "").startswith(utc_now().date().isoformat())]
    if today_entries:
        fail_count = sum(1 for e in today_entries if e.get("overall_status") in ("BLOCKED", "STOP"))
        score -= fail_count * 5

    return max(0.0, min(100.0, score))


def _doctor_readiness(doctors: dict[str, DoctorResult] | None) -> dict[str, str]:
    if not doctors:
        return {}
    return {name: result.status for name, result in doctors.items()}


def _next_session_readiness(drs: dict[str, str], unresolved: list[str]) -> str:
    if unresolved:
        return f"NOT_READY: {len(unresolved)} unresolved issues"
    blocked = [k for k, v in drs.items() if v in ("BLOCKED", "STOP")]
    if blocked:
        return f"BLOCKED: {', '.join(blocked[:3])}"
    warnings = [k for k, v in drs.items() if v == "WARN"]
    if warnings:
        return f"CONDITIONAL: {', '.join(warnings[:3])}"
    return "READY"


def _recommend_next_tasks(health: float, unresolved: list[str], drs: dict[str, str]) -> list[str]:
    tasks: list[str] = []
    if health < 50:
        tasks.append("Investigate critical system health issues immediately")
    if unresolved:
        tasks.append(f"Resolve {len(unresolved)} unresolved issue(s)")
    if drs.get("dhan_doctor") in ("BLOCKED", "HUMAN_REQUIRED", "STOP"):
        tasks.append("Fix Dhan authentication issues before next session")
    if drs.get("final30_doctor") in ("BLOCKED", "WARN"):
        tasks.append("Run nse-final-30 to lock Final30 universe")
    if drs.get("provider_doctor") in ("BLOCKED", "WARN"):
        tasks.append("Check provider readiness and warmup status")
    if drs.get("websocket_doctor") == "BLOCKED" and drs.get("tick_feed_doctor") == "WARN":
        tasks.append("Install websocket-client and enable tick feed")
    if not tasks:
        tasks.append("No critical tasks - system is healthy")
    return tasks


def write_daily_review(review: DailyReview) -> bool:
    return write_safe_json(DAILY_REVIEW_LATEST_PATH, {
        "date": review.date,
        "health_score": review.health_score,
        "top_recurring_issues": review.top_recurring_issues,
        "healed_automatically": review.healed_automatically,
        "refused_actions": review.refused_actions,
        "approval_required_actions": review.approval_required_actions,
        "human_required_actions": review.human_required_actions,
        "unresolved_issues": review.unresolved_issues,
        "next_session_readiness": review.next_session_readiness,
        "dhan_health": review.dhan_health,
        "websocket_health": review.websocket_health,
        "tick_feed_health": review.tick_feed_health,
        "final30_health": review.final30_health,
        "provider_health": review.provider_health,
        "position_monitor_health": review.position_monitor_health,
        "paper_safety": review.paper_safety,
        "recommended_next_tasks": review.recommended_next_tasks,
        "timestamp": review.timestamp,
    })
