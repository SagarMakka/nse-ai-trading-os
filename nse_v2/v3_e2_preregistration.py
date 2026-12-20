"""Deterministic V3-E2 preregistration and fail-closed admission primitives."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import time
from statistics import median
from typing import Iterable, Mapping, Sequence


E2_ID = "V3_E2_HIGH_RVOL_OPENING_CONTINUATION_V1"
E2_DATA_ADMISSION_PENDING = "PREREGISTERED_DATA_ADMISSION_PENDING"
ALLOWED_PRE_ADMISSION_OPERATIONS = frozenset({
    "coverage", "counts", "missingness", "timestamps", "universe_identity",
    "signal_opportunity_counts_without_future_returns",
})


class E2EconomicAccessBlocked(RuntimeError):
    pass


def require_e2_data_admission(status: str) -> None:
    if status != "PASS":
        raise E2EconomicAccessBlocked("E2_DATA_ADMISSION_REQUIRED_BEFORE_ECONOMIC_ACCESS")


def assert_pre_admission_operation(operation: str) -> None:
    if operation not in ALLOWED_PRE_ADMISSION_OPERATIONS:
        raise E2EconomicAccessBlocked("E2_PRE_ADMISSION_OPERATION_NOT_ALLOWED")


def _blocked_metric(*_args: object, data_admission: str = E2_DATA_ADMISSION_PENDING, **_kwargs: object) -> None:
    require_e2_data_admission(data_admission)
    raise NotImplementedError("E2_ECONOMIC_EXECUTION_NOT_IMPLEMENTED_IN_PREREGISTRATION")


calculate_trade_return = _blocked_metric
calculate_trade_pnl = _blocked_metric
calculate_profit_factor = _blocked_metric
calculate_drawdown = _blocked_metric
calculate_expectancy = _blocked_metric
calculate_hit_rate = _blocked_metric


def prior_60_session_median(values: Sequence[float]) -> float:
    if len(values) != 60:
        raise ValueError("E2_LIQUIDITY_REQUIRES_EXACTLY_60_COMPLETED_SESSIONS")
    return float(median(values))


def rank_parent_universe(records: Iterable[Mapping[str, object]]) -> list[tuple[str, float]]:
    ranked = []
    for record in records:
        symbol = str(record["symbol"])
        isin = str(record["isin"])
        values = [float(value) for value in record["daily_traded_value"]]  # type: ignore[index]
        ranked.append((symbol, prior_60_session_median(values), isin))
    ranked.sort(key=lambda item: (-item[1], item[2], item[0]))
    return [(symbol, score) for symbol, score, _isin in ranked]


def select_top_e2(parent_ranked: Sequence[tuple[str, float]]) -> tuple[str, ...]:
    return tuple(symbol for symbol, _score in parent_ranked[:200])


def opening_rvol(today_volume: float, prior_same_clock_volumes: Sequence[float]) -> float:
    if len(prior_same_clock_volumes) != 20:
        raise ValueError("E2_RVOL_REQUIRES_EXACTLY_20_PRIOR_SESSIONS")
    baseline = float(median(prior_same_clock_volumes))
    if baseline <= 0 or today_volume < 0:
        raise ValueError("E2_INVALID_VOLUME_BASELINE")
    return today_volume / baseline


def rvol_qualifies(today_volume: float, prior_same_clock_volumes: Sequence[float]) -> bool:
    return opening_rvol(today_volume, prior_same_clock_volumes) >= 1.50


def opening_range(bars: Iterable[Mapping[str, float]]) -> tuple[float, float]:
    eligible = [bar for bar in bars if 9 * 60 + 15 <= int(bar["end_minute"]) <= 9 * 60 + 45]
    if not eligible:
        raise ValueError("E2_OPENING_RANGE_MISSING")
    return max(float(bar["high"]) for bar in eligible), min(float(bar["low"]) for bar in eligible)


def first_breakout(bars: Iterable[Mapping[str, float]], high: float, low: float) -> tuple[str, int] | None:
    eligible = sorted(
        (bar for bar in bars if 9 * 60 + 50 <= int(bar["end_minute"]) <= 11 * 60),
        key=lambda bar: int(bar["end_minute"]),
    )
    for bar in eligible:
        close = float(bar["close"])
        if close > high:
            return "LONG", int(bar["end_minute"])
        if close < low:
            return "SHORT", int(bar["end_minute"])
    return None


def direction_confirmed(direction: str, stock_return: float, nifty_return: float) -> bool:
    excess = stock_return - nifty_return
    return (direction == "LONG" and stock_return > 0 and excess > 0) or (direction == "SHORT" and stock_return < 0 and excess < 0)


def entry_minute_after(signal_end_minute: int) -> int:
    return signal_end_minute + 1


def stop_distance_allowed(direction: str, entry: float, opening_high: float, opening_low: float) -> bool:
    stop = opening_low if direction == "LONG" else opening_high if direction == "SHORT" else None
    if stop is None or entry <= 0:
        return False
    distance = abs(entry - stop) / entry
    tolerance = 1e-12
    return 0.003 - tolerance <= distance <= 0.02 + tolerance


def known_event_excluded(known_before_signal: bool) -> bool:
    return known_before_signal


def one_attempt_per_issuer_day(attempts: int) -> bool:
    return attempts == 0


def cp3_tightened_limits(cp3: Mapping[str, float], e2: Mapping[str, float]) -> dict[str, float]:
    return {key: min(float(cp3[key]), float(e2[key])) for key in set(cp3) & set(e2)}


@dataclass(frozen=True)
class E2FrozenBoundaries:
    opening_start: time = time(9, 15)
    opening_end: time = time(9, 45)
    signal_start: time = time(9, 50)
    signal_end: time = time(11, 0)
    time_exit: time = time(14, 45)
