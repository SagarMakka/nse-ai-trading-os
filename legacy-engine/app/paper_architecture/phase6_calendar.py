from __future__ import annotations

from datetime import date, datetime, time
from typing import Any

from .common import ArchitectureError, IST, utc_now


VALID_SESSION_STATUSES = {
    "PRE_MARKET_PREP",
    "PRE_MARKET",
    "MARKET_OPEN",
    "POST_MARKET",
    "OUTSIDE_SESSION",
}


def validate_market_date(
    target_date: str,
    *,
    now: datetime | None = None,
    require_current_date: bool = True,
) -> dict[str, Any]:
    try:
        parsed_date = date.fromisoformat(target_date)
    except ValueError as exc:
        raise ArchitectureError("TARGET_SESSION_DATE_INVALID") from exc
    observed = (now or utc_now()).astimezone(IST)
    probe = datetime.combine(parsed_date, time(12, 0), tzinfo=IST)
    from app.exchange_calendar import calendar_status

    evidence = calendar_status("NSE_EQ", probe)
    status = str(evidence.get("calendar_status") or "UNKNOWN_CALENDAR")
    blockers: list[str] = []
    if evidence.get("date_ist") != target_date:
        blockers.append("CALENDAR_DATE_MISMATCH")
    if status not in VALID_SESSION_STATUSES or evidence.get("market_holiday") is True:
        blockers.append(f"INVALID_TRADING_DATE_{status}")
    if require_current_date and observed.date() != parsed_date:
        blockers.append("TARGET_SESSION_DATE_NOT_CURRENT_IST")
    return {
        "ok": not blockers,
        "target_session_date": target_date,
        "observed_date_ist": observed.date().isoformat(),
        "calendar_status": status,
        "blockers": blockers,
    }


def start_window(
    target_date: str,
    *,
    now: datetime | None = None,
    market_open_ist: time = time(9, 15),
    latest_start_ist: time = time(14, 30),
    hard_deadline_ist: time = time(15, 20),
) -> dict[str, Any]:
    try:
        parsed_date = date.fromisoformat(target_date)
    except ValueError as exc:
        raise ArchitectureError("TARGET_SESSION_DATE_INVALID") from exc
    observed = (now or utc_now()).astimezone(IST)
    opened = datetime.combine(parsed_date, market_open_ist, tzinfo=IST)
    cutoff = datetime.combine(parsed_date, latest_start_ist, tzinfo=IST)
    deadline = datetime.combine(parsed_date, hard_deadline_ist, tzinfo=IST)
    return {
        "market_open_ist": opened.isoformat(),
        "latest_start_cutoff_ist": cutoff.isoformat(),
        "hard_deadline_ist": deadline.isoformat(),
        "market_open": observed >= opened,
        "before_cutoff": observed < cutoff,
        "deadline_future": observed < deadline,
        "within_safe_start_window": opened <= observed < cutoff,
    }
