"""Small invariant helpers for Route B execution audits.

These helpers are intentionally side-effect free and are also used as the
independent reference calculator for synthetic regression fixtures.
"""
from __future__ import annotations

import math


def round_trip_cost(entry_notional: float, floor_bps: float) -> float:
    if not math.isfinite(entry_notional) or entry_notional < 0:
        raise ValueError("invalid entry notional")
    return entry_notional * floor_bps / 10_000.0


def size_for_nav(nav: float, entry: float, stop_fraction: float, risk_fraction: float = .001, notional_fraction: float = .10) -> int:
    if not all(math.isfinite(x) for x in (nav, entry, stop_fraction)) or nav <= 0 or entry <= 0 or stop_fraction <= 0:
        return 0
    return max(0, math.floor(min(risk_fraction * nav / (stop_fraction * entry), notional_fraction * nav / entry)))


def daily_loss_blocked(day_pnl: float, nav_at_day_start: float, limit_fraction: float = .0075) -> bool:
    if not math.isfinite(day_pnl) or not math.isfinite(nav_at_day_start) or nav_at_day_start <= 0:
        return True
    return day_pnl <= -limit_fraction * nav_at_day_start


def drawdown_series(nav_series: list[float]) -> list[float]:
    if not nav_series:
        return []
    peak = -math.inf
    out = []
    for nav in nav_series:
        if not math.isfinite(nav):
            raise ValueError("invalid NAV")
        peak = max(peak, nav)
        out.append(nav / peak - 1.0 if peak else -math.inf)
    return out


def exposure_allowed(current_nav: float, current_gross: float, new_gross: float, max_fraction: float = .50, positions: int = 0, max_positions: int = 5, new_positions: int = 1) -> bool:
    return (math.isfinite(current_nav) and current_nav > 0 and current_gross >= 0 and new_gross >= 0
            and current_gross + new_gross <= max_fraction * current_nav
            and positions + new_positions <= max_positions)


def atomic_pair_accept(first_ok: bool, second_ok: bool) -> bool:
    return bool(first_ok and second_ok)


def symmetric_target_stop(entry: float, target: float) -> float:
    if not math.isfinite(entry) or not math.isfinite(target) or entry <= 0:
        raise ValueError("invalid symmetric target inputs")
    return 2.0 * entry - target
