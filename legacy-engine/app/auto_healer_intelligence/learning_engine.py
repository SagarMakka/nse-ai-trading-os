from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone, timedelta
from typing import Any

from app.auto_healer_intelligence.utils import safe_read_jsonl, utc_now
from app.auto_healer_intelligence.constants import INCIDENT_MEMORY_PATH, RECOVERY_JOURNAL_PATH


RECURRENCE_PATTERNS: dict[str, dict[str, Any]] = {
    "DHAN_TOKEN_EXPIRED": {
        "title": "Repeated token expiry",
        "description": "Dhan token has expired multiple times. Consider setting up token expiry monitoring or a longer-lived token.",
        "recommendation": "Set up calendar reminder for token renewal before expiry",
        "category": "DHAN_AUTH",
    },
    "PROVIDER_STATE_AUTH_FAILED": {
        "title": "Repeated provider auth failures",
        "description": "Provider authentication has failed multiple times. This may indicate a credential issue.",
        "recommendation": "Verify Dhan credentials are correct and not revoked",
        "category": "PROVIDER",
    },
    "PROVIDER_COOLDOWN_ACTIVE": {
        "title": "Repeated provider cooldowns",
        "description": "Provider enters cooldown frequently. Possible rate-limit threshold issue.",
        "recommendation": "Reduce API call frequency or increase cooldown duration",
        "category": "PROVIDER",
    },
    "WS_DEPENDENCY_MISSING": {
        "title": "WebSocket dependency not installed",
        "description": "websocket-client package is repeatedly found missing when WS feed is enabled.",
        "recommendation": "Add websocket-client to requirements.txt and ensure it's installed in venv",
        "category": "WEBSOCKET",
    },
    "TICK_CACHE_STALE_WITH_OPEN_POSITIONS": {
        "title": "Stale tick cache with open positions",
        "description": "Tick feed cache is repeatedly stale while positions are open.",
        "recommendation": "Check tick feed health and restart if necessary",
        "category": "TICK_FEED",
    },
    "FINAL30_NOT_LOCKED": {
        "title": "Final30 repeatedly not locked",
        "description": "Final30 universe is repeatedly not locked when expected.",
        "recommendation": "Check Final30 discovery process and schedule",
        "category": "FINAL30",
    },
    "KILL_SWITCH_HALTED": {
        "title": "Kill switch repeatedly halted",
        "description": "Kill switch has been halted multiple times. Investigate underlying causes.",
        "recommendation": "Review kill switch triggers and address root causes",
        "category": "PAPER_SAFETY",
    },
}


@dataclass
class LearningRecommendation:
    issue_id: str
    title: str
    description: str
    recommendation: str
    category: str
    occurrence_count: int
    is_actionable: bool


def analyze_recurrence() -> list[LearningRecommendation]:
    incidents = safe_read_jsonl(INCIDENT_MEMORY_PATH, [])
    recommendations: list[LearningRecommendation] = []

    for rec in incidents:
        issue_id = rec.get("issue_id", "")
        occurrence_count = int(rec.get("occurrence_count", 1))
        is_recurring = rec.get("recurring_pattern", False) or occurrence_count >= 3

        if not is_recurring:
            continue

        pattern = RECURRENCE_PATTERNS.get(issue_id)
        if pattern:
            recommendations.append(LearningRecommendation(
                issue_id=issue_id,
                title=pattern["title"],
                description=pattern["description"],
                recommendation=pattern["recommendation"],
                category=pattern["category"],
                occurrence_count=occurrence_count,
                is_actionable=True,
            ))
        else:
            recommendations.append(LearningRecommendation(
                issue_id=issue_id,
                title=f"Recurring issue: {issue_id}",
                description=f"Issue {issue_id} has occurred {occurrence_count} times",
                recommendation="Monitor and investigate recurring pattern",
                category="UNKNOWN",
                occurrence_count=occurrence_count,
                is_actionable=False,
            ))

    return recommendations


def learn_from_journal() -> list[dict[str, Any]]:
    entries = safe_read_jsonl(RECOVERY_JOURNAL_PATH, [])
    insights: list[dict[str, Any]] = []

    if not entries:
        return insights

    statuses = {}
    for entry in entries:
        status = entry.get("overall_status", "UNKNOWN")
        statuses[status] = statuses.get(status, 0) + 1

    insights.append({
        "insight": "recovery_status_summary",
        "data": statuses,
        "total_cycles": len(entries),
    })

    failure_entries = [e for e in entries if e.get("overall_status") in ("BLOCKED", "STOP", "HUMAN_REQUIRED")]
    if len(failure_entries) >= 3:
        insights.append({
            "insight": "repeated_failures",
            "description": f"{len(failure_entries)} of last {len(entries)} cycles ended in blocked/stop state",
            "recommendation": "Review system configuration and operational readiness",
        })

    return insights
