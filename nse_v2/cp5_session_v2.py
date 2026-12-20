"""Frozen CP5 market-session regime rules after NSE CAS introduction."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta

from nse_v2.cp5_freeze import KNOWN_CLOSURES, OFFICIAL_HOLIDAYS, SPECIAL_SESSIONS


CAS_EFFECTIVE_DATE = date(2026, 8, 3)
RAW_START = time(9, 15)
PRE_CAS_RAW_END = time(15, 29)
CAS_RAW_END = time(15, 14)
COMMON_RAW_END = CAS_RAW_END
CAS_AUCTION_START = time(15, 15)
CAS_AUCTION_END = time(15, 35)
NON_CAS_CTS_END = time(15, 30)
COMMON_CANONICAL_START = time(9, 16)
COMMON_CANONICAL_END = time(15, 15)
PRE_CAS_EXPECTED_BARS = 375
CAS_EXPECTED_BARS = 360
COMMON_EXPECTED_BARS = 360
HORIZONS_MINUTES = (5, 15, 30, 60)


def is_regular_trading_date(day: date) -> bool:
    return (
        day.weekday() < 5
        and day not in OFFICIAL_HOLIDAYS
        and day not in KNOWN_CLOSURES
        and day not in SPECIAL_SESSIONS
    )


def regime_for(day: date, cas_eligible: bool) -> str:
    if day < CAS_EFFECTIVE_DATE:
        return "REGIME_PRE_CAS"
    return "REGIME_CAS_ELIGIBLE" if cas_eligible else "REGIME_NON_CAS"


def raw_end_for(day: date, cas_eligible: bool) -> time:
    regime = regime_for(day, cas_eligible)
    if regime == "REGIME_CAS_ELIGIBLE":
        return CAS_RAW_END
    return PRE_CAS_RAW_END


def expected_bars_for(day: date, cas_eligible: bool) -> int:
    if not is_regular_trading_date(day):
        return 0
    return CAS_EXPECTED_BARS if regime_for(day, cas_eligible) == "REGIME_CAS_ELIGIBLE" else PRE_CAS_EXPECTED_BARS


def raw_grid(day: date, cas_eligible: bool) -> tuple[datetime, ...]:
    expected = expected_bars_for(day, cas_eligible)
    if expected == 0:
        return ()
    cursor = datetime.combine(day, RAW_START)
    return tuple(cursor + timedelta(minutes=offset) for offset in range(expected))


def canonical_grid(day: date, cas_eligible: bool) -> tuple[datetime, ...]:
    return tuple(stamp + timedelta(minutes=1) for stamp in raw_grid(day, cas_eligible))


def common_raw_grid(day: date) -> tuple[datetime, ...]:
    if not is_regular_trading_date(day):
        return ()
    cursor = datetime.combine(day, RAW_START)
    return tuple(cursor + timedelta(minutes=offset) for offset in range(COMMON_EXPECTED_BARS))


def common_canonical_grid(day: date) -> tuple[datetime, ...]:
    return tuple(stamp + timedelta(minutes=1) for stamp in common_raw_grid(day))


def latest_common_decision_time(horizon_minutes: int) -> time:
    if horizon_minutes not in HORIZONS_MINUTES:
        raise ValueError(f"unsupported frozen horizon: {horizon_minutes}")
    return (datetime.combine(date(2000, 1, 1), COMMON_CANONICAL_END) - timedelta(minutes=horizon_minutes)).time()


def is_cas_auction_timestamp(stamp: datetime) -> bool:
    return CAS_AUCTION_START <= stamp.time() < CAS_AUCTION_END
