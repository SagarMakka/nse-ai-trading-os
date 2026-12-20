from dataclasses import dataclass
from datetime import date, datetime, time
from enum import StrEnum
from zoneinfo import ZoneInfo


CAS_EFFECTIVE_DATE = date(2026, 8, 3)
CAS_AUCTION_START = time(15, 15)
CAS_AUCTION_END = time(15, 35)


class SessionState(StrEnum):
    PRE_OPEN = "PRE_OPEN"
    CONTINUOUS = "CONTINUOUS"
    CLOSING_AUCTION = "CLOSING_AUCTION"
    POST_MARKET = "POST_MARKET"
    CLOSED = "CLOSED"


class MarketPhase(StrEnum):
    CLOSED = "CLOSED"
    PREOPEN_OR_WAITING = "PREOPEN_OR_WAITING"
    OPEN = "OPEN"
    POSTCLOSE = "POSTCLOSE"


# Keep this deliberately small and replaceable; dates are derived from the clock,
# never copied into runtime state files.
NSE_HOLIDAYS = {date(2026, 1, 26), date(2026, 3, 3), date(2026, 4, 3),
                date(2026, 5, 1), date(2026, 8, 15), date(2026, 10, 2),
                date(2026, 10, 20), date(2026, 11, 9), date(2026, 12, 25)}


@dataclass(frozen=True)
class ExchangeSnapshot:
    now: datetime
    trading_date: date
    is_trading_day: bool
    phase: MarketPhase
    holiday_calendar_valid: bool = True
    session_state: SessionState | None = None
    cas_eligible: bool = False

    @property
    def continuous_entry_allowed(self) -> bool:
        # Compatibility for deterministic engineering fixtures constructed
        # before explicit CAS state existed; live ExchangeClock snapshots
        # always carry an explicit state.
        return self.session_state == SessionState.CONTINUOUS or (
            self.session_state is None and self.phase == MarketPhase.OPEN
        )


def session_state_for(now: datetime, *, is_trading_day: bool,
                      cas_eligible: bool = True) -> SessionState:
    if not is_trading_day:
        return SessionState.CLOSED
    clock = now.time()
    if clock < time(9, 15):
        return SessionState.PRE_OPEN
    if cas_eligible and now.date() >= CAS_EFFECTIVE_DATE:
        if CAS_AUCTION_START <= clock < CAS_AUCTION_END:
            return SessionState.CLOSING_AUCTION
        if clock >= CAS_AUCTION_END:
            return SessionState.POST_MARKET
    elif clock >= time(15, 30):
        return SessionState.POST_MARKET
    return SessionState.CONTINUOUS


class ExchangeClock:
    zone = ZoneInfo("Asia/Kolkata")

    def __init__(self, now_fn=None, holidays=None, calendar_valid=True):
        self.now_fn = now_fn or (lambda: datetime.now(self.zone))
        self.holidays = set(NSE_HOLIDAYS if holidays is None else holidays)
        self.calendar_valid = calendar_valid

    def snapshot(self) -> ExchangeSnapshot:
        now = self.now_fn().astimezone(self.zone)
        trading = now.weekday() < 5 and now.date() not in self.holidays
        state = session_state_for(now, is_trading_day=trading)
        phase = {
            SessionState.CLOSED: MarketPhase.CLOSED,
            SessionState.PRE_OPEN: MarketPhase.PREOPEN_OR_WAITING,
            SessionState.CONTINUOUS: MarketPhase.OPEN,
            SessionState.CLOSING_AUCTION: MarketPhase.POSTCLOSE,
            SessionState.POST_MARKET: MarketPhase.POSTCLOSE,
        }[state]
        return ExchangeSnapshot(now, now.date(), trading, phase, self.calendar_valid,
                                state, now.date() >= CAS_EFFECTIVE_DATE)
