from __future__ import annotations

from datetime import date, datetime, time
from zoneinfo import ZoneInfo
from nse_v2.calendar import ExchangeClock, MarketPhase, SessionState


IST = ZoneInfo("Asia/Kolkata")
QUALIFICATION_START = time(9, 15)
QUALIFICATION_END = time(15, 30)


def snapshot(now: datetime | None = None) -> dict:
    clock = ExchangeClock(now_fn=(lambda: now) if now else None)
    current = clock.snapshot()
    return {"trading_date": current.trading_date.isoformat(), "is_trading_day": current.is_trading_day,
            "phase": current.phase.value, "session_state": current.session_state.value if current.session_state else None,
            "calendar_valid": current.holiday_calendar_valid}


def capture_allowed(now: datetime | None = None) -> bool:
    current = snapshot(now)
    return current["is_trading_day"] and current["session_state"] == SessionState.CONTINUOUS.value


def session_end(session_date: date) -> datetime:
    return datetime.combine(session_date, QUALIFICATION_END, tzinfo=IST)


def capture_phase(now: datetime | None = None) -> str:
    current = (now or datetime.now(IST)).astimezone(IST)
    if current.time() < QUALIFICATION_START:
        return "PRE_OPEN"
    if current.time() < QUALIFICATION_END:
        return "ORDINARY"
    return "CLOSE_BOUNDARY_REACHED"


def capture_should_stop(session_date: date, now: datetime | None = None) -> bool:
    current = (now or datetime.now(IST)).astimezone(IST)
    return current.date() > session_date or (
        current.date() == session_date and current.time() >= QUALIFICATION_END
    )


def time_monotonic_ns() -> int:
    import time as _time
    return _time.monotonic_ns()


def absolute_end_monotonic_ns(session_date: date, *, wall_now: datetime | None = None,
                              monotonic_now_ns: int | None = None) -> int:
    wall = (wall_now or datetime.now(IST)).astimezone(IST)
    mono = time_monotonic_ns() if monotonic_now_ns is None else monotonic_now_ns
    remaining_ns = int((session_end(session_date) - wall).total_seconds() * 1_000_000_000)
    return mono + max(0, remaining_ns)

