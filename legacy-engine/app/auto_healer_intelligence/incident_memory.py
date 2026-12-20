from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone, timedelta
from typing import Any
from uuid import uuid4

from app.auto_healer_intelligence.constants import INCIDENT_MEMORY_PATH, REPORTS_ROOT
from app.auto_healer_intelligence.utils import safe_read_jsonl, write_safe_jsonl, utc_now, sanitize_report


@dataclass
class IncidentRecord:
    issue_id: str
    root_cause_id: str
    first_seen: str
    last_seen: str
    occurrence_count: int = 1
    affected_sessions: list[str] = field(default_factory=list)
    last_action_taken: str = ""
    action_success_count: int = 0
    action_failure_count: int = 0
    human_required_count: int = 0
    last_resolution: str = ""
    recurring_pattern: bool = False


def record_incident(
    root_cause_id: str,
    issue_id: str,
    session_id: str = "",
    action_taken: str = "",
    action_success: bool = False,
    human_required: bool = False,
    resolution: str = "",
) -> bool:
    now = utc_now().isoformat()
    today = utc_now().date().isoformat()

    records = safe_read_jsonl(INCIDENT_MEMORY_PATH, [])
    existing = None
    for rec in records:
        if rec.get("issue_id") == issue_id and rec.get("root_cause_id") == root_cause_id:
            existing = rec
            break

    if existing:
        existing["last_seen"] = now
        existing["occurrence_count"] = int(existing.get("occurrence_count", 1)) + 1
        if session_id and session_id not in existing.get("affected_sessions", []):
            existing.setdefault("affected_sessions", []).append(session_id)
        if action_taken:
            existing["last_action_taken"] = action_taken
        if action_success:
            existing["action_success_count"] = int(existing.get("action_success_count", 0)) + 1
        else:
            existing["action_failure_count"] = int(existing.get("action_failure_count", 0)) + 1
        if human_required:
            existing["human_required_count"] = int(existing.get("human_required_count", 0)) + 1
        if resolution:
            existing["last_resolution"] = resolution
        if existing.get("occurrence_count", 0) >= 3:
            existing["recurring_pattern"] = True

        if not _overwrite_incident_record(existing):
            return False
    else:
        record = {
            "issue_id": issue_id,
            "root_cause_id": root_cause_id,
            "first_seen": now,
            "last_seen": now,
            "occurrence_count": 1,
            "affected_sessions": [session_id] if session_id else [today],
            "last_action_taken": action_taken,
            "action_success_count": 1 if action_success else 0,
            "action_failure_count": 0 if action_success else 1,
            "human_required_count": 1 if human_required else 0,
            "last_resolution": resolution,
            "recurring_pattern": False,
        }
        return write_safe_jsonl(INCIDENT_MEMORY_PATH, record)

    return True


def _overwrite_incident_record(updated: dict[str, Any]) -> bool:
    records = safe_read_jsonl(INCIDENT_MEMORY_PATH, [])
    filtered = [r for r in records if not (r.get("issue_id") == updated.get("issue_id") and r.get("root_cause_id") == updated.get("root_cause_id"))]
    filtered.append(updated)
    try:
        INCIDENT_MEMORY_PATH.parent.mkdir(parents=True, exist_ok=True)
        sanitized = [sanitize_report(r) for r in filtered]
        INCIDENT_MEMORY_PATH.write_text(
            "\n".join(__import__("json").dumps(r, default=str) for r in sanitized) + "\n",
            encoding="utf-8",
        )
        return True
    except Exception:
        return False


def get_recent_incidents(days: int = 7) -> list[dict[str, Any]]:
    records = safe_read_jsonl(INCIDENT_MEMORY_PATH, [])
    cutoff = utc_now().timestamp() - days * 86400
    recent = []
    for rec in records:
        try:
            last_seen_ts = datetime.fromisoformat(rec.get("last_seen", "")).timestamp()
            if last_seen_ts >= cutoff:
                recent.append(rec)
        except (ValueError, TypeError):
            recent.append(rec)
    return recent


def detect_recurrence(issue_id: str) -> dict[str, Any] | None:
    records = safe_read_jsonl(INCIDENT_MEMORY_PATH, [])
    matching = [rec for rec in records if rec.get("issue_id") == issue_id]
    if not matching:
        return None
    total = sum(rec.get("occurrence_count", 1) for rec in matching)
    return {
        "issue_id": issue_id,
        "total_occurrences": total,
        "unique_records": len(matching),
        "is_recurring": total >= 3,
    }
