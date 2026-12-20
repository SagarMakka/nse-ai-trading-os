"""Fail-closed V3-E1 preregistration and research-boundary primitives."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import time
from typing import Mapping


E1_ID = "V3_E1_EARNINGS_CONTINUATION_V1"
E1_DATA_ADMISSION_PENDING = "PREREGISTERED_DATA_ADMISSION_PENDING"
ALLOWED_PRE_ADMISSION_OPERATIONS = frozenset({
    "data_provenance", "event_counts", "coverage", "timestamps", "identity", "sample_adequacy_estimates",
})


class E1EconomicAccessBlocked(RuntimeError):
    """Raised before any E1 economic metric can be calculated."""


def require_e1_data_admission(status: str) -> None:
    if status != "PASS":
        raise E1EconomicAccessBlocked("E1_DATA_ADMISSION_REQUIRED_BEFORE_ECONOMIC_ACCESS")


def assert_pre_admission_operation(operation: str) -> None:
    if operation not in ALLOWED_PRE_ADMISSION_OPERATIONS:
        raise E1EconomicAccessBlocked("E1_PRE_ADMISSION_OPERATION_NOT_ALLOWED")


def calculate_post_entry_return(*_args: object, data_admission: str = E1_DATA_ADMISSION_PENDING, **_kwargs: object) -> None:
    require_e1_data_admission(data_admission)
    raise NotImplementedError("E1_ECONOMIC_EXECUTION_NOT_IMPLEMENTED_IN_PREREGISTRATION")


def calculate_trade_pnl(*_args: object, data_admission: str = E1_DATA_ADMISSION_PENDING, **_kwargs: object) -> None:
    require_e1_data_admission(data_admission)
    raise NotImplementedError("E1_ECONOMIC_EXECUTION_NOT_IMPLEMENTED_IN_PREREGISTRATION")


def calculate_profit_factor(*_args: object, data_admission: str = E1_DATA_ADMISSION_PENDING, **_kwargs: object) -> None:
    require_e1_data_admission(data_admission)
    raise NotImplementedError("E1_ECONOMIC_EXECUTION_NOT_IMPLEMENTED_IN_PREREGISTRATION")


def calculate_drawdown(*_args: object, data_admission: str = E1_DATA_ADMISSION_PENDING, **_kwargs: object) -> None:
    require_e1_data_admission(data_admission)
    raise NotImplementedError("E1_ECONOMIC_EXECUTION_NOT_IMPLEMENTED_IN_PREREGISTRATION")


def calculate_strategy_expectancy(*_args: object, data_admission: str = E1_DATA_ADMISSION_PENDING, **_kwargs: object) -> None:
    require_e1_data_admission(data_admission)
    raise NotImplementedError("E1_ECONOMIC_EXECUTION_NOT_IMPLEMENTED_IN_PREREGISTRATION")


def e1_event_eligibility(*, original: bool, after_previous_close: bool, available_by_0845: bool,
                         consolidated_diluted_eps: bool, comparable_eps: bool, twelve_quarters: bool,
                         units_comparable: bool, in_parent_universe: bool, trading_eligible: bool) -> bool:
    return all((original, after_previous_close, available_by_0845, consolidated_diluted_eps,
                comparable_eps, twelve_quarters, units_comparable, in_parent_universe, trading_eligible))


def seasonal_earnings_surprise_proxy(eps: Mapping[int, float], q: int) -> float:
    """Return S_q using only the preregistered EPS differences."""
    required = [q - i for i in range(0, 13)]
    if any(index not in eps for index in required):
        raise ValueError("E1_EPS_WARMUP_REQUIRES_12_PRECEDING_QUARTERS")
    current = eps[q] - eps[q - 4]
    prior = [eps[q - k] - eps[q - k - 4] for k in range(1, 9)]
    mean = sum(prior) / len(prior)
    variance = sum((value - mean) ** 2 for value in prior) / (len(prior) - 1)
    sample_sd = variance ** 0.5
    if sample_sd <= 0:
        raise ValueError("E1_EARNINGS_PROXY_ZERO_SAMPLE_SD")
    return (current - mean) / sample_sd


def opening_confirmation(stock_opening_return: float, nifty_opening_return: float) -> bool:
    return stock_opening_return > 0 and stock_opening_return - nifty_opening_return > 0


def entry_window_allows(timestamp: time) -> bool:
    return time(9, 46) <= timestamp <= time(9, 47)


def stop_distance_allowed(entry_price: float, opening_low: float) -> bool:
    if entry_price <= 0:
        return False
    distance = (entry_price - opening_low) / entry_price
    tolerance = 1e-12
    return 0.003 - tolerance <= distance <= 0.02 + tolerance


def candidate_sort_key(score: float, liquidity: float, isin: str) -> tuple[float, float, str]:
    return (-score, -liquidity, isin)


def cp3_tightened_limits(cp3: Mapping[str, float], e1: Mapping[str, float]) -> dict[str, float]:
    """Return the tighter limits; E1 can never expand CP3 authority."""
    keys = set(cp3) | set(e1)
    return {key: min(float(cp3[key]), float(e1[key])) for key in keys if key in cp3 and key in e1}


@dataclass(frozen=True)
class E1FrozenBoundaries:
    observation_end: time = time(9, 45)
    entry_start: time = time(9, 46)
    entry_end: time = time(9, 47)
    time_exit: time = time(14, 45)
    max_positions: int = 5
    max_participation: float = 0.01


__all__ = [
    "ALLOWED_PRE_ADMISSION_OPERATIONS", "E1_DATA_ADMISSION_PENDING", "E1_ID",
    "E1EconomicAccessBlocked", "E1FrozenBoundaries", "assert_pre_admission_operation",
    "calculate_drawdown", "calculate_post_entry_return", "calculate_profit_factor",
    "calculate_strategy_expectancy", "calculate_trade_pnl", "candidate_sort_key",
    "cp3_tightened_limits", "e1_event_eligibility", "entry_window_allows",
    "opening_confirmation", "require_e1_data_admission", "seasonal_earnings_surprise_proxy",
    "stop_distance_allowed",
]
