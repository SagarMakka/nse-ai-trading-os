from __future__ import annotations

from datetime import datetime, time
from zoneinfo import ZoneInfo


NSE_TZ = ZoneInfo("Asia/Kolkata")
MARKET_OPEN = time(9, 15)
MARKET_CLOSE = time(15, 30)


def now_ist() -> datetime:
    return datetime.now(NSE_TZ)


def to_ist(value: datetime | None = None) -> datetime:
    if value is None:
        return now_ist()
    if value.tzinfo is None:
        return value.replace(tzinfo=NSE_TZ)
    return value.astimezone(NSE_TZ)


def is_market_open_window(value: datetime | None = None) -> bool:
    current = to_ist(value)
    return current.weekday() < 5 and MARKET_OPEN <= current.time() <= MARKET_CLOSE


def calendar_market_phase(calendar: dict | None) -> str:
    if not isinstance(calendar, dict) or not calendar:
        return "TRUE_BLOCKED"

    status = str(
        calendar.get("calendar_status")
        or calendar.get("market_session_status")
        or calendar.get("market_status")
        or ""
    ).upper()
    if calendar.get("market_holiday") or status in {"EXCHANGE_HOLIDAY", "WEEKEND_CLOSED"}:
        return "MARKET_HOLIDAY_CLOSED"
    if calendar.get("market_open") or status in {"MARKET_OPEN", "OPEN"}:
        return "MARKET_OPEN_HYDRATING"
    if status in {"PRE_MARKET", "PREOPEN", "PRE_MARKET_PREP"}:
        return "PRE_MARKET_WAITING_FOR_OPEN" if status != "PRE_MARKET_PREP" else "PRE_MARKET_PREP"
    if status in {"POST_MARKET", "CLOSED", "OUTSIDE_SESSION"}:
        return "POST_MARKET_RECONCILED"
    return "TRUE_BLOCKED"
