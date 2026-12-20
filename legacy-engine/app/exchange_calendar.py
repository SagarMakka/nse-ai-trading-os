from __future__ import annotations

from datetime import date, datetime, time
from typing import Any

from app.storage import read_json
from app.nse_time import NSE_TZ, to_ist

IST = NSE_TZ
HOLIDAY_FILE = "exchange_holidays.json"


def _parse_ist(value: datetime | None = None) -> datetime:
    return to_ist(value)


def _holidays() -> dict[str, Any] | None:
    data = read_json(HOLIDAY_FILE, None)
    return data if isinstance(data, dict) else None


def calendar_status(segment: str = "NSE_EQ", now: datetime | None = None) -> dict[str, Any]:
    current = _parse_ist(now)
    date_key = current.date().isoformat()
    segment_key = str(segment or "NSE_EQ").upper()
    data = _holidays()
    configured = data.get(segment_key) if isinstance(data, dict) else None
    coverage_valid = isinstance(configured, dict) and bool(configured)
    if coverage_valid:
        try:
            years = {date.fromisoformat(key).year for key in configured}
            coverage_valid = (
                current.year in years
                and all(isinstance(value, str) and value.strip() for value in configured.values())
            )
        except (TypeError, ValueError):
            coverage_valid = False
    if not coverage_valid:
        return {
            "calendar_status": "UNKNOWN_CALENDAR",
            "market_session_status": "UNKNOWN_CALENDAR",
            "market_status": "UNKNOWN_CALENDAR",
            "market_holiday": False,
            "market_open": False,
            "reason": "exchange_holidays.json missing, invalid, or without requested segment/year coverage",
            "date_ist": date_key,
            "time_ist": current.isoformat(),
            "segment": segment_key,
        }

    holiday = configured.get(date_key)
    if holiday:
        return {
            "calendar_status": "EXCHANGE_HOLIDAY",
            "market_session_status": "EXCHANGE_HOLIDAY",
            "market_status": "EXCHANGE_HOLIDAY",
            "market_holiday": True,
            "market_open": False,
            "reason": str(holiday),
            "date_ist": date_key,
            "time_ist": current.isoformat(),
            "segment": segment_key,
        }
    if current.weekday() >= 5:
        return {
            "calendar_status": "WEEKEND_CLOSED",
            "market_session_status": "WEEKEND_CLOSED",
            "market_status": "WEEKEND_CLOSED",
            "market_holiday": True,
            "market_open": False,
            "reason": "Weekend",
            "date_ist": date_key,
            "time_ist": current.isoformat(),
            "segment": segment_key,
        }

    t = current.time()
    if t < time(9, 0):
        status = "PRE_MARKET_PREP"
    elif time(9, 0) <= t < time(9, 15):
        status = "PRE_MARKET"
    elif time(9, 15) <= t <= time(15, 30):
        status = "MARKET_OPEN"
    elif time(15, 30) < t <= time(16, 0):
        status = "POST_MARKET"
    elif t > time(16, 0):
        status = "OUTSIDE_SESSION"
    else:
        status = "POST_MARKET"
    return {
        "calendar_status": status,
        "market_session_status": status,
        "market_status": status,
        "market_holiday": False,
        "market_open": status == "MARKET_OPEN",
        "reason": status,
        "date_ist": date_key,
        "time_ist": current.isoformat(),
        "segment": segment_key,
    }


def should_skip_provider(status: dict[str, Any]) -> bool:
    return str(status.get("calendar_status")) in {
        "EXCHANGE_HOLIDAY",
        "WEEKEND_CLOSED",
        "OUTSIDE_SESSION",
        "PRE_MARKET",
        "POST_MARKET",
        "UNKNOWN_CALENDAR",
    }


def should_skip_provider_for_warmup(status: dict[str, Any]) -> bool:
    return str(status.get("calendar_status")) in {
        "EXCHANGE_HOLIDAY",
        "WEEKEND_CLOSED",
        "OUTSIDE_SESSION",
        "POST_MARKET",
        "UNKNOWN_CALENDAR",
    }
