from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any

from app.storage import append_json, read_json

HISTORY_FILE = "auto_healer_attempt_history.json"


def record_attempt(action: str, outcome: str, verified: bool, reason: str, *, history_file: str = HISTORY_FILE, now: datetime | None = None) -> dict[str, Any]:
    timestamp = now or datetime.now(timezone.utc)
    row = {"date": timestamp.date().isoformat(), "action": action, "outcome": outcome, "verified": bool(verified), "reason": reason, "timestamp": timestamp.isoformat()}
    append_json(history_file, row)
    return row


def action_escalated(action: str, threshold: int, *, history_file: str = HISTORY_FILE, on_date: date | None = None) -> dict[str, Any]:
    rows = read_json(history_file, [])
    if not isinstance(rows, list):
        return {"escalated": True, "count": 0, "reason": "HEALER_HISTORY_MALFORMED"}
    day = (on_date or datetime.now(timezone.utc).date()).isoformat()
    count = sum(1 for row in rows if isinstance(row, dict) and row.get("date") == day and row.get("action") == action)
    return {"escalated": count >= threshold, "count": count, "reason": "DAILY_ACTION_THRESHOLD_EXCEEDED" if count >= threshold else None}
