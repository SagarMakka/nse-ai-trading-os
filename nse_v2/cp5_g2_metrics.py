"""Deterministic, result-independent CP5 G2 advancement metrics.

This module intentionally operates only on caller-supplied metric arrays. It
does not load market data, construct G2 events, fit models, or access sealed
paths.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any, Iterable, Sequence

import numpy as np
import pandas as pd


def _as_float_array(values: Iterable[float]) -> np.ndarray:
    return np.asarray(list(values), dtype=np.float64)


def net_expectancy(net_values: Iterable[float]) -> float | None:
    values = _as_float_array(net_values)
    if len(values) == 0 or not np.all(np.isfinite(values)):
        return None
    return float(np.mean(values))


def profit_factor_20(net20: Iterable[float]) -> float | None:
    values = _as_float_array(net20)
    if len(values) == 0 or not np.all(np.isfinite(values)):
        return None
    gross_profit = float(np.sum(np.maximum(values, 0.0)))
    gross_loss = float(abs(np.sum(np.minimum(values, 0.0))))
    if gross_loss > 0.0:
        return float(gross_profit / gross_loss)
    if gross_profit > 0.0:
        return float("inf")
    return None


def symbol_contribution(net20: Iterable[float], symbols: Iterable[str], universe: Sequence[str]) -> dict[str, Any]:
    values = _as_float_array(net20)
    labels = [str(value) for value in symbols]
    if len(values) != len(labels) or not np.all(np.isfinite(values)):
        return {"symbol_net_contribution": {}, "symbol_weights": {}, "total_abs": 0.0, "top1": None, "top3": None, "pnl_hhi": None, "effective_symbol_count": None}
    totals = {str(symbol): 0.0 for symbol in universe}
    for symbol, value in zip(labels, values):
        if symbol not in totals:
            raise ValueError(f"symbol outside frozen universe: {symbol}")
        totals[symbol] += float(value)
    absolute = {symbol: abs(value) for symbol, value in totals.items()}
    total_abs = float(sum(absolute.values()))
    if total_abs == 0.0:
        return {"symbol_net_contribution": totals, "symbol_weights": {symbol: 0.0 for symbol in totals}, "total_abs": 0.0, "top1": None, "top3": None, "pnl_hhi": None, "effective_symbol_count": None}
    weights = {symbol: value / total_abs for symbol, value in absolute.items()}
    ordered = sorted(weights.values(), reverse=True)
    hhi = float(sum(value * value for value in ordered))
    return {"symbol_net_contribution": totals, "symbol_weights": weights, "total_abs": total_abs, "top1": float(ordered[0]), "top3": float(sum(ordered[:3])), "pnl_hhi": hhi, "effective_symbol_count": float(1.0 / hhi) if hhi > 0.0 else None}


def month_concentration(net20: Iterable[float], decision_timestamps: Iterable[Any]) -> dict[str, Any]:
    values = _as_float_array(net20)
    timestamps = pd.to_datetime(list(decision_timestamps))
    if len(values) == 0 or len(values) != len(timestamps) or not np.all(np.isfinite(values)):
        return {"month_net_contribution": {}, "total_abs": 0.0, "best_month": None}
    totals: dict[str, float] = defaultdict(float)
    for timestamp, value in zip(timestamps, values):
        totals[str(timestamp.to_period("M"))] += float(value)
    absolute = {month: abs(value) for month, value in totals.items()}
    total_abs = float(sum(absolute.values()))
    if total_abs == 0.0:
        return {"month_net_contribution": dict(totals), "total_abs": 0.0, "best_month": None}
    return {"month_net_contribution": dict(totals), "total_abs": total_abs, "best_month": float(max(absolute.values()) / total_abs)}


def balanced_long_short(directions: Iterable[str], net20: Iterable[float]) -> dict[str, Any]:
    directions = [str(value).upper() for value in directions]
    values = _as_float_array(net20)
    n = len(values)
    long_values = values[np.asarray([direction == "LONG" for direction in directions], dtype=bool)] if len(values) == len(directions) else np.asarray([], dtype=np.float64)
    short_values = values[np.asarray([direction == "SHORT" for direction in directions], dtype=bool)] if len(values) == len(directions) else np.asarray([], dtype=np.float64)
    if n == 0 or len(directions) != n or not np.all(np.isfinite(values)):
        return {"pass": False, "long_trades": 0, "short_trades": 0, "long_share": None, "short_share": None, "long_net20": None, "short_net20": None}
    long_share = len(long_values) / n
    short_share = len(short_values) / n
    long_net = float(np.mean(long_values)) if len(long_values) else None
    short_net = float(np.mean(short_values)) if len(short_values) else None
    passed = bool(len(long_values) > 0 and len(short_values) > 0 and long_share >= 0.20 and short_share >= 0.20 and long_net > 0.0 and short_net > 0.0)
    return {"pass": passed, "long_trades": int(len(long_values)), "short_trades": int(len(short_values)), "long_share": float(long_share), "short_share": float(short_share), "long_net20": long_net, "short_net20": short_net}


def max_drawdown_20(net20: Iterable[float], exit_timestamps: Iterable[Any]) -> float | None:
    values = _as_float_array(net20)
    timestamps = pd.to_datetime(list(exit_timestamps))
    if len(values) == 0 or len(values) != len(timestamps) or not np.all(np.isfinite(values)):
        return None
    buckets: dict[pd.Timestamp, float] = defaultdict(float)
    for timestamp, value in zip(timestamps, values):
        buckets[pd.Timestamp(timestamp)] += float(value)
    equity = 0.0
    peak = 0.0
    drawdown = 0.0
    for timestamp in sorted(buckets):
        equity += buckets[timestamp]
        peak = max(peak, equity)
        drawdown = max(drawdown, peak - equity)
    return float(drawdown)


def positive_outer_folds(net20: Iterable[float], fold_ids: Iterable[int], outer_folds: Sequence[int] = (1, 2, 3, 4, 5, 6, 7)) -> dict[str, Any]:
    values = _as_float_array(net20)
    folds = list(fold_ids)
    counts = {int(fold): 0 for fold in outer_folds}
    pnl = {int(fold): 0.0 for fold in outer_folds}
    if len(values) != len(folds) or not np.all(np.isfinite(values)):
        return {"counts": counts, "pnl": pnl, "positive_folds": 0, "positive_by_fold": {str(fold): False for fold in counts}}
    for fold, value in zip(folds, values):
        fold = int(fold)
        if fold not in counts:
            raise ValueError(f"fold outside frozen outer folds: {fold}")
        counts[fold] += 1
        pnl[fold] += float(value)
    positive = {str(fold): bool(counts[fold] >= 1 and pnl[fold] > 0.0) for fold in counts}
    return {"counts": counts, "pnl": pnl, "positive_folds": int(sum(positive.values())), "positive_by_fold": positive}


def session_blocks(net20: Iterable[float], decision_dates: Iterable[Any]) -> dict[str, Any]:
    values = _as_float_array(net20)
    dates = [str(pd.Timestamp(value).date()) for value in decision_dates]
    if len(values) != len(dates) or not np.all(np.isfinite(values)):
        return {"total_active": 0, "positive": 0, "ratio": None, "pnl_by_date": {}}
    totals: dict[str, float] = defaultdict(float)
    counts: dict[str, int] = defaultdict(int)
    for date, value in zip(dates, values):
        totals[date] += float(value)
        counts[date] += 1
    active = {date: totals[date] for date, count in counts.items() if count >= 1}
    positive = sum(value > 0.0 for value in active.values())
    return {"total_active": int(len(active)), "positive": int(positive), "ratio": float(positive / len(active)) if active else None, "pnl_by_date": dict(active)}


def advancement_gates(metrics: dict[str, Any]) -> dict[str, bool]:
    """Apply the frozen numeric gates using full-precision supplied values."""
    concentration = metrics.get("symbol_contribution", {})
    balanced = metrics.get("balanced_long_short", {})
    sessions = metrics.get("session_blocks", {})
    checks = {
        "net20": metrics.get("net20") is not None and metrics["net20"] >= 5.0,
        "net30": metrics.get("net30") is not None and metrics["net30"] >= 0.0,
        "profit_factor": metrics.get("profit_factor") is not None and metrics["profit_factor"] >= 1.15,
        "economic_trades": metrics.get("economic_trades", 0) >= 300,
        "positive_outer_folds": metrics.get("positive_outer_folds", 0) >= 5,
        "top1": concentration.get("top1") is not None and concentration["top1"] <= 0.35,
        "top3": concentration.get("top3") is not None and concentration["top3"] <= 0.55,
        "pnl_hhi": concentration.get("pnl_hhi") is not None and concentration["pnl_hhi"] <= 0.25,
        "effective_symbols": concentration.get("effective_symbol_count") is not None and concentration["effective_symbol_count"] >= 4.0,
        "best_month": metrics.get("best_month") is not None and metrics["best_month"] <= 0.35,
        "balanced_long_short": bool(balanced.get("pass", False)),
        "max_drawdown": metrics.get("max_drawdown") is not None and metrics["max_drawdown"] <= 5000.0,
        "positive_session_blocks": sessions.get("ratio") is not None and sessions["ratio"] >= 0.60,
    }
    checks["all"] = all(checks.values())
    return checks


def economic_trade_count(net20: Iterable[float]) -> int:
    return int(len(list(net20)))
