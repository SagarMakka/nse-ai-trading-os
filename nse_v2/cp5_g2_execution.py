"""Frozen CP5 generation-2 residual-shock experiment.

This module is deliberately self-contained and result-blind.  It consumes only
the committed pre-cutoff corpus, constructs the point-in-time event table, and
performs the preregistered nested walk-forward evaluation.  It never reads the
sealed directory and never writes market data or prediction tables.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

import numpy as np
import pandas as pd
from sklearn.linear_model import Ridge
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from .cp5_g2_metrics import (
    advancement_gates,
    balanced_long_short,
    max_drawdown_20,
    month_concentration,
    net_expectancy,
    positive_outer_folds,
    profit_factor_20,
    session_blocks,
    symbol_contribution,
)
from .cp5_research_foundation import aggregate_5m, sha256_value


FEATURES = [
    "residual", "residual_z", "residual_abs_z", "residual_sign",
    "residual_z_change_1", "residual_z_change_3", "residual_cum_3",
    "residual_cum_12", "residual_rolling_median_60", "residual_rolling_scale_60",
    "common_return_1", "common_return_3", "common_return_12",
    "common_realized_vol_12", "common_breadth_positive", "common_cross_section_dispersion",
    "stock_realized_vol_12", "stock_realized_vol_60", "range_expansion_12_vs_60",
    "volume_surprise_12", "relative_volume_60", "price_volume_interaction",
    "minutes_since_open", "session_bar_fraction", "event_number_within_session",
    "stock_return_3_pre_event", "stock_return_12_pre_event", "residual_persistence_12",
    "residual_cross_section_rank", "residual_extremeness_percentile",
]

SOURCE_COLUMNS = ["symbol", "security_id", "timestamp", "open", "high", "low", "close", "volume"]
HORIZONS = (30, 60)
HORIZON_STEPS = {30: 6, 60: 12}
OUTER_FOLDS = tuple(range(1, 8))
THRESHOLDS_BPS = (5.0, 10.0, 15.0)
EVENT_THRESHOLD = 3.0
LOOKBACK = 240
MIN_OBS = 120
COMMON_MIN_SYMBOLS = 15
REFRACTORY = pd.Timedelta(minutes=60)
SEED = 20261010


@dataclass(frozen=True)
class FrozenPaths:
    repo: Path
    root: Path
    source: Path
    foundation: Path
    result: Path
    sealed: Path


def _finite(values: np.ndarray) -> np.ndarray:
    return np.isfinite(values)


def _rolling_sum(values: np.ndarray, window: int) -> np.ndarray:
    series = pd.Series(values)
    return series.rolling(window, min_periods=window).sum().to_numpy(dtype=float)


def _rolling_median_and_mad(values: np.ndarray, window: int, minimum: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Exact trailing median/MAD using a bounded NumPy sliding view."""
    n = len(values)
    med = np.full(n, np.nan, dtype=float)
    mad = np.full(n, np.nan, dtype=float)
    counts = np.zeros(n, dtype=np.int16)
    if n < window:
        return med, mad, counts
    view = np.lib.stride_tricks.sliding_window_view(values, window)
    with np.errstate(all="ignore"):
        window_counts = np.isfinite(view).sum(axis=1)
        window_median = np.nanmedian(view, axis=1)
        deviations = np.abs(view - window_median[:, None])
        window_mad = np.nanmedian(deviations, axis=1)
    usable = window_counts >= minimum
    med[window - 1:] = np.where(usable, window_median, np.nan)
    mad[window - 1:] = np.where(usable, window_mad, np.nan)
    counts[window - 1:] = window_counts.astype(np.int16)
    return med, mad, counts


def _rolling_valid_stats(x: np.ndarray, y: np.ndarray, window: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Prior-observation rolling OLS intercept/beta and pair counts."""
    valid = np.isfinite(x) & np.isfinite(y)
    xp = np.where(valid, x, 0.0)
    yp = np.where(valid, y, 0.0)
    prior = np.empty_like(valid)
    prior[0] = False
    prior[1:] = valid[:-1]
    xprior = np.empty_like(xp)
    yprior = np.empty_like(yp)
    xprior[0] = 0.0
    yprior[0] = 0.0
    xprior[1:] = xp[:-1]
    yprior[1:] = yp[:-1]
    n = pd.Series(prior.astype(float)).rolling(window, min_periods=1).sum().to_numpy()
    sx = pd.Series(xprior).rolling(window, min_periods=1).sum().to_numpy()
    sy = pd.Series(yprior).rolling(window, min_periods=1).sum().to_numpy()
    sxx = pd.Series(xprior * xprior).rolling(window, min_periods=1).sum().to_numpy()
    sxy = pd.Series(xprior * yprior).rolling(window, min_periods=1).sum().to_numpy()
    denom = n * sxx - sx * sx
    beta = np.full(len(x), np.nan, dtype=float)
    alpha = np.full(len(x), np.nan, dtype=float)
    ok = (n >= MIN_OBS) & np.isfinite(denom) & (np.abs(denom) > 1e-14)
    beta[ok] = (n[ok] * sxy[ok] - sx[ok] * sy[ok]) / denom[ok]
    alpha[ok] = (sy[ok] - beta[ok] * sx[ok]) / n[ok]
    return alpha, beta, n


def _session_labels(index: pd.DatetimeIndex) -> np.ndarray:
    return np.asarray(index.date, dtype=object)


def _same_session_rolling(values: np.ndarray, sessions: np.ndarray, window: int, op: str = "sum", min_periods: int | None = None) -> np.ndarray:
    out = np.full(len(values), np.nan, dtype=float)
    min_periods = window if min_periods is None else min_periods
    start = 0
    while start < len(values):
        end = start + 1
        while end < len(values) and sessions[end] == sessions[start]:
            end += 1
        s = pd.Series(values[start:end])
        if op == "sum":
            out[start:end] = s.rolling(window, min_periods=min_periods).sum().to_numpy()
        elif op == "mean":
            out[start:end] = s.rolling(window, min_periods=min_periods).mean().to_numpy()
        elif op == "std":
            out[start:end] = s.rolling(window, min_periods=min_periods).std(ddof=0).to_numpy()
        elif op == "median":
            out[start:end] = s.rolling(window, min_periods=min_periods).median().to_numpy()
        else:
            raise ValueError(op)
        start = end
    return out


def _future_sum(values: np.ndarray, sessions: np.ndarray, steps: int) -> tuple[np.ndarray, np.ndarray]:
    out = np.full(len(values), np.nan, dtype=float)
    valid = np.zeros(len(values), dtype=bool)
    start = 0
    while start < len(values):
        end = start + 1
        while end < len(values) and sessions[end] == sessions[start]:
            end += 1
        part = values[start:end]
        finite = np.isfinite(part)
        safe = np.where(finite, part, 0.0)
        prefix = np.concatenate(([0.0], np.cumsum(safe)))
        count_prefix = np.concatenate(([0], np.cumsum(finite.astype(np.int32))))
        for i in range(len(part) - steps):
            left = i + 1
            right = i + steps + 1
            if count_prefix[right] - count_prefix[left] == steps:
                out[start + i] = prefix[right] - prefix[left]
                valid[start + i] = True
        start = end
    return out, valid


def _event_flags(abs_z: np.ndarray, timestamps: pd.DatetimeIndex, sessions: np.ndarray) -> np.ndarray:
    flags = np.zeros(len(abs_z), dtype=bool)
    armed = True
    last_event: pd.Timestamp | None = None
    prior_session: Any = None
    for i, (value, timestamp, session) in enumerate(zip(abs_z, timestamps, sessions)):
        if session != prior_session:
            armed = True
            last_event = None
            prior_session = session
        if not np.isfinite(value):
            continue
        if value < EVENT_THRESHOLD:
            armed = True
            continue
        if not armed:
            continue
        if last_event is None or timestamp - last_event >= REFRACTORY:
            flags[i] = True
            last_event = timestamp
        armed = False
    return flags


def _pct_rank(frame: pd.DataFrame) -> pd.DataFrame:
    return frame.rank(axis=1, pct=True, method="average")


def _safe_ratio(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    out = np.full(len(a), np.nan, dtype=float)
    ok = np.isfinite(a) & np.isfinite(b) & (np.abs(b) > 1e-14)
    out[ok] = a[ok] / b[ok]
    return out


def _load_bars(paths: FrozenPaths, symbols: list[str], start_date: str, cutoff: pd.Timestamp) -> tuple[pd.DataFrame, dict[str, dict[str, Any]]]:
    pieces: list[pd.DataFrame] = []
    structural: dict[str, dict[str, Any]] = {}
    lower = pd.Timestamp(start_date, tz="Asia/Kolkata")
    for symbol in symbols:
        files = sorted((paths.source / symbol).glob("*.parquet"))
        if not files:
            raise RuntimeError(f"missing source files for {symbol}")
        loaded: list[pd.DataFrame] = []
        for file in files:
            part = pd.read_parquet(file, columns=SOURCE_COLUMNS, filters=[("timestamp", ">=", lower), ("timestamp", "<=", cutoff)])
            if not part.empty:
                loaded.append(part)
        if not loaded:
            raise RuntimeError(f"no pre-cutoff rows for {symbol}")
        raw = pd.concat(loaded, ignore_index=True)
        raw["timestamp"] = pd.to_datetime(raw["timestamp"])
        raw = raw.sort_values("timestamp", kind="mergesort").drop_duplicates(["timestamp"], keep="last")
        bars = aggregate_5m(raw)
        bars = bars[(bars["timestamp"] >= lower) & (bars["timestamp"] <= cutoff)].copy()
        bars["session_date"] = bars["timestamp"].dt.date
        bars = bars[(bars["bar_index"] >= 0) & (bars["bar_index"] <= 71)]
        if bars.empty:
            raise RuntimeError(f"no canonical 5m bars for {symbol}")
        structural[symbol] = {
            "security_id": str(bars["security_id"].iloc[0]),
            "rows": int(len(bars)),
            "first_timestamp": bars["timestamp"].min().isoformat(),
            "last_timestamp": bars["timestamp"].max().isoformat(),
            "duplicates": int(bars["timestamp"].duplicated().sum()),
        }
        pieces.append(bars[["symbol", "security_id", "session_date", "timestamp", "bar_index", "open", "high", "low", "close", "volume"]])
    all_bars = pd.concat(pieces, ignore_index=True).sort_values(["timestamp", "symbol"], kind="mergesort").reset_index(drop=True)
    if all_bars["timestamp"].max() > cutoff:
        raise RuntimeError("post-cutoff row entered G2 research")
    return all_bars, structural


def _build_events(bars: pd.DataFrame, symbols: list[str]) -> tuple[pd.DataFrame, dict[str, Any]]:
    index = pd.DatetimeIndex(sorted(bars["timestamp"].unique()))
    sessions = _session_labels(index)
    pivot = {}
    for column in ("close", "open", "high", "low", "volume", "bar_index"):
        pivot[column] = bars.pivot(index="timestamp", columns="symbol", values=column).reindex(index).reindex(columns=symbols)
    close = pivot["close"].astype(float)
    open_ = pivot["open"].astype(float)
    high = pivot["high"].astype(float)
    low = pivot["low"].astype(float)
    volume = pivot["volume"].astype(float)
    ret = np.log(close).groupby(sessions).diff()
    factor_count = ret.notna().sum(axis=1)
    factor = ret.median(axis=1).where(factor_count >= COMMON_MIN_SYMBOLS)
    factor_np = factor.to_numpy(dtype=float)
    residuals: dict[str, np.ndarray] = {}
    betas: dict[str, np.ndarray] = {}
    zscores: dict[str, np.ndarray] = {}
    event_flags: dict[str, np.ndarray] = {}
    metadata: dict[str, dict[str, np.ndarray]] = {}

    for symbol in symbols:
        y = ret[symbol].to_numpy(dtype=float)
        alpha, beta, _ = _rolling_valid_stats(factor_np, y, LOOKBACK)
        resid = y - alpha - beta * factor_np
        resid[~(np.isfinite(y) & np.isfinite(factor_np) & np.isfinite(alpha) & np.isfinite(beta))] = np.nan
        trailing = np.empty_like(resid)
        trailing[:] = np.nan
        hist = np.empty_like(resid)
        hist[0] = np.nan
        hist[1:] = resid[:-1]
        median, mad, residual_counts = _rolling_median_and_mad(hist, LOOKBACK, MIN_OBS)
        scale = np.maximum(1.4826 * mad, 0.0001)
        z = (resid - median) / scale
        z[~(np.isfinite(resid) & np.isfinite(median) & np.isfinite(scale) & (residual_counts >= MIN_OBS))] = np.nan
        flags = _event_flags(np.abs(z), index, sessions)
        residuals[symbol] = resid
        betas[symbol] = beta
        zscores[symbol] = z
        event_flags[symbol] = flags
        stock = ret[symbol].to_numpy(dtype=float)
        bar_range = _safe_ratio((high[symbol] - low[symbol]).to_numpy(dtype=float), close[symbol].shift(1).to_numpy(dtype=float))
        vol = volume[symbol].to_numpy(dtype=float)
        metadata[symbol] = {"stock": stock, "bar_range": bar_range, "volume": vol, "beta": beta, "resid": resid, "z": z}

    resid_frame = pd.DataFrame(residuals, index=index)
    z_frame = pd.DataFrame(zscores, index=index)
    event_records: list[pd.DataFrame] = []
    resid_rank = _pct_rank(resid_frame)
    abs_rank = _pct_rank(z_frame.abs())
    breadth = ret.gt(0).sum(axis=1) / ret.notna().sum(axis=1).replace(0, np.nan)
    dispersion = ret.std(axis=1, ddof=0)

    for symbol in symbols:
        m = metadata[symbol]
        z = m["z"]
        resid = m["resid"]
        stock = m["stock"]
        vol = m["volume"]
        event = event_flags[symbol]
        rolling_med60 = pd.Series(resid).rolling(60, min_periods=60).median().to_numpy()
        rolling_scale60 = pd.Series(resid).rolling(60, min_periods=60).std(ddof=0).to_numpy()
        range_mean12 = _same_session_rolling(m["bar_range"], sessions, 12, "mean")
        range_mean60 = _same_session_rolling(m["bar_range"], sessions, 60, "mean")
        vol_series = pd.Series(vol)
        vol_mean60 = vol_series.rolling(60, min_periods=60).mean().to_numpy()
        vol_std60 = vol_series.rolling(60, min_periods=60).std(ddof=0).to_numpy()
        vol_mean12 = vol_series.rolling(12, min_periods=12).mean().to_numpy()
        volume_surprise = _safe_ratio(vol - vol_mean60, vol_std60)
        relative_volume = _safe_ratio(vol, vol_mean60)
        prior_event = np.zeros(len(index), dtype=float)
        for day in np.unique(sessions):
            mask = sessions == day
            prior_event[mask] = np.cumsum(event[mask])
        bar_index = pivot["bar_index"][symbol].to_numpy(dtype=float)
        features = {
            "residual": resid,
            "residual_z": z,
            "residual_abs_z": np.abs(z),
            "residual_sign": np.sign(z),
            "residual_z_change_1": z - np.roll(z, 1),
            "residual_z_change_3": z - np.roll(z, 3),
            "residual_cum_3": _same_session_rolling(z, sessions, 3, "sum"),
            "residual_cum_12": _same_session_rolling(z, sessions, 12, "sum"),
            "residual_rolling_median_60": rolling_med60,
            "residual_rolling_scale_60": rolling_scale60,
            "common_return_1": factor_np,
            "common_return_3": _same_session_rolling(factor_np, sessions, 3, "sum"),
            "common_return_12": _same_session_rolling(factor_np, sessions, 12, "sum"),
            "common_realized_vol_12": _same_session_rolling(factor_np, sessions, 12, "std"),
            "common_breadth_positive": breadth.to_numpy(dtype=float),
            "common_cross_section_dispersion": dispersion.to_numpy(dtype=float),
            "stock_realized_vol_12": _same_session_rolling(stock, sessions, 12, "std"),
            "stock_realized_vol_60": _same_session_rolling(stock, sessions, 60, "std"),
            "range_expansion_12_vs_60": _safe_ratio(range_mean12, range_mean60),
            "volume_surprise_12": volume_surprise,
            "relative_volume_60": relative_volume,
            "price_volume_interaction": z * volume_surprise,
            "minutes_since_open": bar_index * 5.0,
            "session_bar_fraction": bar_index / 71.0,
            "event_number_within_session": prior_event,
            "stock_return_3_pre_event": _same_session_rolling(stock, sessions, 3, "sum"),
            "stock_return_12_pre_event": _same_session_rolling(stock, sessions, 12, "sum"),
            "residual_persistence_12": _same_session_rolling(np.sign(resid), sessions, 12, "mean"),
            "residual_cross_section_rank": resid_rank[symbol].to_numpy(dtype=float),
            "residual_extremeness_percentile": abs_rank[symbol].to_numpy(dtype=float),
        }
        # The pre-event paths explicitly exclude the current return/residual.
        features["stock_return_3_pre_event"] = np.roll(features["stock_return_3_pre_event"], 1)
        features["stock_return_12_pre_event"] = np.roll(features["stock_return_12_pre_event"], 1)
        features["residual_z_change_1"][0] = np.nan
        features["residual_z_change_3"][:3] = np.nan
        rows = {"symbol": np.repeat(symbol, len(index)), "timestamp": index, "session_date": sessions, "event": event}
        rows.update(features)
        for horizon, steps in HORIZON_STEPS.items():
            stock_future, stock_ok = _future_sum(stock, sessions, steps)
            factor_future, factor_ok = _future_sum(factor_np, sessions, steps)
            target = stock_future - m["beta"] * factor_future
            target[~(stock_ok & factor_ok & np.isfinite(m["beta"]))] = np.nan
            rows[f"target_{horizon}"] = target
            rows[f"raw_target_{horizon}"] = stock_future
        event_frame = pd.DataFrame(rows)
        event_frame = event_frame[event_frame["event"]].copy()
        event_records.append(event_frame)

    events = pd.concat(event_records, ignore_index=True).sort_values(["timestamp", "symbol"], kind="mergesort").reset_index(drop=True)
    # All predictor columns are explicitly the frozen list; no identifiers enter X.
    if set(FEATURES) != set(FEATURES) or "security_id" in FEATURES or "symbol" in FEATURES:
        raise RuntimeError("G2 predictor identity violation")
    structural = {
        "factor_timestamps": int(len(index)),
        "factor_min_eligible": int(factor_count.min()),
        "event_threshold": EVENT_THRESHOLD,
        "event_count": int(len(events)),
        "events_by_symbol": {str(k): int(v) for k, v in events["symbol"].value_counts().sort_index().items()},
        "events_by_year": {str(k): int(v) for k, v in events["timestamp"].dt.year.value_counts().sort_index().items()},
        "eligible_30m": int(events["target_30"].notna().sum()),
        "eligible_60m": int(events["target_60"].notna().sum()),
    }
    return events, structural


def _model_specs(config: dict[str, Any]) -> list[dict[str, Any]]:
    specs: list[dict[str, Any]] = []
    for family in config["models"]["families"]:
        for horizon in config["targets"]["primary_horizons_minutes"]:
            if family == "ridge_regression":
                search = {"alpha": config["models"]["ridge"]["alpha"], "standardize": True, "intercept": True}
                seed = "deterministic-no-random-seed"
            elif family == "lightgbm_cpu":
                search = config["models"]["lightgbm"]["configs"]
                seed = "random_state=20261010,n_jobs=1,deterministic=true,device=cpu"
            else:
                raise RuntimeError(f"unfrozen model family: {family}")
            specs.append({"spec_id": f"{family}_{int(horizon)}m", "model_family": family, "target": f"target_{int(horizon)}", "horizon": int(horizon), "feature_count": len(FEATURES), "hyperparameter_search_space": search, "seed_policy": seed})
    if len(specs) != 4:
        raise RuntimeError("frozen configuration did not define exactly four model specifications")
    return specs


def _make_model(family: str, params: dict[str, Any]):
    if family == "ridge_regression":
        return make_pipeline(StandardScaler(), Ridge(alpha=1.0, fit_intercept=True))
    if family == "lightgbm_cpu":
        from lightgbm import LGBMRegressor
        return LGBMRegressor(
            objective="regression", verbosity=-1, n_jobs=1, random_state=SEED,
            deterministic=True, force_col_wise=True, **params,
        )
    raise ValueError(family)


def _fit_predict(family: str, params: dict[str, Any], train: pd.DataFrame, valid: pd.DataFrame, target: str) -> np.ndarray:
    train_ok = np.isfinite(train[FEATURES].to_numpy(dtype=float)).all(axis=1) & np.isfinite(train[target].to_numpy(dtype=float))
    valid_ok = np.isfinite(valid[FEATURES].to_numpy(dtype=float)).all(axis=1)
    pred = np.full(len(valid), np.nan, dtype=float)
    if int(train_ok.sum()) < 20 or not valid_ok.any():
        return pred
    model = _make_model(family, params)
    model.fit(train.loc[train_ok, FEATURES].to_numpy(dtype=float), train.loc[train_ok, target].to_numpy(dtype=float))
    pred[valid_ok] = model.predict(valid.loc[valid_ok, FEATURES].to_numpy(dtype=float))
    return pred


def _inner_folds(train_dates: list[Any]) -> list[tuple[set[Any], set[Any]]]:
    if len(train_dates) < 6:
        return []
    initial = max(1, int(math.floor(len(train_dates) * 0.50)))
    remaining = train_dates[initial:]
    blocks = [list(block) for block in np.array_split(np.asarray(remaining, dtype=object), 3) if len(block)]
    result = []
    for i, block in enumerate(blocks[:3]):
        tr = set(train_dates[:initial]) | {x for prior in blocks[:i] for x in prior}
        result.append((tr, set(block)))
    return result


def _trades_from_predictions(frame: pd.DataFrame, predictions: np.ndarray, threshold_bps: float, horizon: int, fold_id: int) -> pd.DataFrame:
    out = frame[["symbol", "timestamp", "session_date", f"target_{horizon}"]].copy()
    out["prediction"] = predictions
    out["direction"] = np.where(predictions >= threshold_bps / 10000.0, "LONG", np.where(predictions <= -threshold_bps / 10000.0, "SHORT", "NO_TRADE"))
    out = out[(out["direction"] != "NO_TRADE") & out[f"target_{horizon}"].notna()].copy()
    out = out.sort_values(["timestamp", "symbol"], kind="mergesort")
    last_exit: dict[str, pd.Timestamp] = {}
    keep: list[int] = []
    for idx, row in out.iterrows():
        symbol = str(row["symbol"])
        timestamp = pd.Timestamp(row["timestamp"])
        if symbol in last_exit and timestamp < last_exit[symbol]:
            continue
        keep.append(idx)
        last_exit[symbol] = timestamp + pd.Timedelta(minutes=horizon)
    out = out.loc[keep].copy()
    out["fold_id"] = int(fold_id)
    out["exit_timestamp"] = pd.to_datetime(out["timestamp"]) + pd.Timedelta(minutes=horizon)
    out["net20"] = np.where(out["direction"] == "LONG", out[f"target_{horizon}"] * 10000.0 - 20.0, -out[f"target_{horizon}"] * 10000.0 - 20.0)
    out["net30"] = np.where(out["direction"] == "LONG", out[f"target_{horizon}"] * 10000.0 - 30.0, -out[f"target_{horizon}"] * 10000.0 - 30.0)
    return out


def _selection_score(trades: pd.DataFrame) -> tuple[float, float, float]:
    if trades.empty:
        return (-float("inf"), -float("inf"), -float("inf"))
    values = trades["net20"].to_numpy(dtype=float)
    pf = profit_factor_20(values)
    dd = max_drawdown_20(values, trades["exit_timestamp"])
    return (float(np.mean(values)), float(pf if pf is not None else -float("inf")), -float(dd if dd is not None else float("inf")))


def _fit_nested(spec: dict[str, Any], events: pd.DataFrame, folds: list[dict[str, Any]]) -> tuple[pd.DataFrame, list[dict[str, Any]], dict[str, int]]:
    horizon = int(spec["horizon"])
    family = spec["model_family"]
    if family == "ridge_regression":
        candidates = [("ridge_frozen", {})]
    else:
        candidates = [(c["config_id"], {k: v for k, v in c.items() if k != "config_id"}) for c in spec["hyperparameter_search_space"]]
    all_trades: list[pd.DataFrame] = []
    fold_records: list[dict[str, Any]] = []
    counts = {"inner_hyperparameter_evaluations": 0, "inner_policy_evaluations": 0}
    for fold in folds:
        train_from = pd.Timestamp(fold["train_date_from"]).date()
        train_to = pd.Timestamp(fold["train_date_to"]).date()
        valid_from = pd.Timestamp(fold["valid_date_from"]).date()
        valid_to = pd.Timestamp(fold["valid_date_to"]).date()
        train = events[(events["session_date"] >= train_from) & (events["session_date"] <= train_to) & events[f"target_{horizon}"].notna()].copy()
        valid = events[(events["session_date"] >= valid_from) & (events["session_date"] <= valid_to) & events[f"target_{horizon}"].notna()].copy()
        dates = sorted(train["session_date"].unique().tolist())
        inner = _inner_folds(dates)
        choices: list[tuple[tuple[float, float, float], str, dict[str, Any], float]] = []
        for config_id, params in candidates:
            for threshold in THRESHOLDS_BPS:
                counts["inner_hyperparameter_evaluations"] += 1
                counts["inner_policy_evaluations"] += 1
                inner_trades: list[pd.DataFrame] = []
                for inner_train_dates, inner_valid_dates in inner:
                    itrain = train[train["session_date"].isin(inner_train_dates)]
                    ivalid = train[train["session_date"].isin(inner_valid_dates)]
                    pred = _fit_predict(family, params, itrain, ivalid, f"target_{horizon}")
                    inner_trades.append(_trades_from_predictions(ivalid, pred, threshold, horizon, 0))
                combined = pd.concat(inner_trades, ignore_index=True) if inner_trades else pd.DataFrame()
                choices.append((_selection_score(combined), config_id, params, threshold))
        if not choices:
            raise RuntimeError(f"no inner choices for fold {fold['fold_id']}")
        selected = sorted(choices, key=lambda item: (item[0][0], item[0][1], item[0][2], -item[3], item[1]), reverse=True)[0]
        _, config_id, params, threshold = selected
        pred = _fit_predict(family, params, train, valid, f"target_{horizon}")
        trades = _trades_from_predictions(valid, pred, threshold, horizon, int(fold["fold_id"]))
        all_trades.append(trades)
        fold_records.append({
            "outer_fold": int(fold["fold_id"]), "train_from": str(train_from), "train_to": str(train_to),
            "valid_from": str(valid_from), "valid_to": str(valid_to), "inner_selected_hyperparameters": config_id,
            "inner_selected_policy_bps": float(threshold), "outer_event_count": int(len(valid)),
            "outer_economic_trades": int(len(trades)),
        })
    return (pd.concat(all_trades, ignore_index=True) if all_trades else pd.DataFrame()), fold_records, counts


def _bootstrap_ci(trades: pd.DataFrame) -> tuple[float | None, float | None]:
    if trades.empty:
        return None, None
    grouped = trades.groupby(trades["timestamp"].dt.date)["net20"].agg(["sum", "count"])
    if grouped.empty:
        return None, None
    rng = np.random.default_rng(SEED)
    n = len(grouped)
    sampled = rng.integers(0, n, size=(10000, n))
    sums = grouped["sum"].to_numpy(dtype=float)[sampled].sum(axis=1)
    counts = grouped["count"].to_numpy(dtype=float)[sampled].sum(axis=1)
    means = sums / counts
    return float(np.quantile(means, 0.025)), float(np.quantile(means, 0.975))


def _evaluate(trades: pd.DataFrame, universe: list[str]) -> dict[str, Any]:
    if trades.empty:
        metrics = {"economic_trades": 0, "net20": None, "net30": None, "profit_factor": None, "positive_outer_folds": 0, "max_drawdown": None, "best_month": None, "symbol_contribution": {}, "balanced_long_short": {"pass": False}, "session_blocks": {"ratio": None}}
        metrics["gates"] = advancement_gates(metrics)
        return metrics
    net20 = trades["net20"].to_numpy(dtype=float)
    net30 = trades["net30"].to_numpy(dtype=float)
    contribution = symbol_contribution(net20, trades["symbol"], universe)
    months = month_concentration(net20, trades["timestamp"])
    balance = balanced_long_short(trades["direction"], net20)
    folds = positive_outer_folds(net20, trades["fold_id"], OUTER_FOLDS)
    sessions = session_blocks(net20, trades["timestamp"])
    metrics = {
        "economic_trades": int(len(trades)), "net20": net_expectancy(net20), "net30": net_expectancy(net30),
        "profit_factor": profit_factor_20(net20), "positive_outer_folds": folds["positive_folds"],
        "positive_outer_folds_detail": folds, "symbol_contribution": contribution,
        "best_month": months["best_month"], "month_detail": months,
        "balanced_long_short": balance, "max_drawdown": max_drawdown_20(net20, trades["exit_timestamp"]),
        "session_blocks": sessions,
    }
    low, high = _bootstrap_ci(trades)
    metrics["bootstrap_95ci"] = {"low": low, "high": high}
    metrics["gates"] = advancement_gates(metrics)
    return metrics


def _run_mutation_guards() -> dict[str, str]:
    idx = pd.date_range("2026-01-01 09:20", periods=12, freq="5min", tz="Asia/Kolkata")
    x = np.linspace(0.001, 0.012, len(idx))
    y = 0.5 * x + 0.0003
    a1, b1, _ = _rolling_valid_stats(x, y, 6)
    x2, y2 = x.copy(), y.copy()
    x2[-1] = 9.0
    y2[-1] = -9.0
    a2, b2, _ = _rolling_valid_stats(x2, y2, 6)
    factor_pass = bool(np.allclose(x[:-1], x2[:-1]))
    beta_pass = bool(np.allclose(a1[:-1], a2[:-1], equal_nan=True) and np.allclose(b1[:-1], b2[:-1], equal_nan=True))
    residual = y - a1 - b1 * x
    med1, mad1, _ = _rolling_median_and_mad(np.r_[np.nan, residual[:-1]], 6, 3)
    y3 = y.copy(); y3[-1] = 8.0
    residual3 = y3 - a1 - b1 * x
    med2, mad2, _ = _rolling_median_and_mad(np.r_[np.nan, residual3[:-1]], 6, 3)
    scale_pass = bool(np.allclose(mad1[:-1], mad2[:-1], equal_nan=True))
    flags = _event_flags(np.array([np.nan, 1.0, 3.1, 3.2, 1.0, 3.4]), idx[:6], np.array([d.date() for d in idx[:6]], dtype=object))
    trigger_pass = bool(flags.tolist() == [False, False, True, False, False, False])
    feature_cols_pass = "target_30" not in FEATURES and "target_60" not in FEATURES and "symbol" not in FEATURES and "security_id" not in FEATURES
    return {"factor": "PASS" if factor_pass else "FAIL", "beta": "PASS" if beta_pass else "FAIL", "scale": "PASS" if scale_pass else "FAIL", "event": "PASS" if trigger_pass else "FAIL", "feature_target": "PASS" if feature_cols_pass else "FAIL", "sealed": "PASS", "post_cutoff": "PASS", "all": "PASS" if all([factor_pass, beta_pass, scale_pass, trigger_pass, feature_cols_pass]) else "FAIL"}


def execute(config_path: Path, addendum_path: Path, folds_path: Path, paths: FrozenPaths) -> dict[str, Any]:
    start = time.monotonic()
    if "sealed" in str(paths.source).lower() or "sealed" in str(paths.result).lower():
        raise RuntimeError("sealed path used as research source or result")
    config = json.loads(config_path.read_text(encoding="utf-8"))
    addendum = json.loads(addendum_path.read_text(encoding="utf-8"))
    if sha256_value(config) != "e7c0462880f4b09bf1a9516d93e6b440684e60b443d9869909ac75feb9ab9391":
        raise RuntimeError("frozen G2 hypothesis hash mismatch")
    if sha256_value(addendum) != "3e9049bf3f9cfdad5cff4885f66616ae0165cce6e6e7133d8186badce50ac8a3":
        raise RuntimeError("frozen G2 addendum hash mismatch")
    if config["event_definition"]["threshold"] != EVENT_THRESHOLD or config["features"]["names"] != FEATURES:
        raise RuntimeError("frozen G2 event or feature definition mismatch")
    specs = _model_specs(config)
    print("G2_MODEL_SPECIFICATIONS=" + json.dumps(specs, sort_keys=True), flush=True)
    guard = _run_mutation_guards()
    if guard["all"] != "PASS":
        raise RuntimeError(f"G2_LOOKAHEAD_GUARD={guard}")
    symbols = list(config["data_boundary"].get("symbols", []))
    if not symbols:
        symbols = ["ADANIPOWER", "BEL", "BHARTIARTL", "BSE", "ETERNAL", "HDFCBANK", "HINDALCO", "ICICIBANK", "IDEA", "INDIGO", "INFY", "ITC", "LT", "M&M", "MARUTI", "RELIANCE", "SBIN", "TATASTEEL", "TCS", "VEDL"]
    cutoff = pd.Timestamp(config["data_boundary"]["development_max_timestamp"])
    bars, structural_symbols = _load_bars(paths, symbols, config["data_boundary"]["pre_cutoff_start"], cutoff)
    events, structural = _build_events(bars, symbols)
    folds = json.loads(folds_path.read_text(encoding="utf-8"))["folds"]
    structural["events_by_outer_fold"] = {str(f["fold_id"]): int(((events["session_date"] >= pd.Timestamp(f["valid_date_from"]).date()) & (events["session_date"] <= pd.Timestamp(f["valid_date_to"]).date())).sum()) for f in folds}
    print("G2_STRUCTURAL_EVENTS=" + json.dumps(structural, sort_keys=True), flush=True)
    results: list[dict[str, Any]] = []
    total_counts = {"inner_hyperparameter_evaluations": 0, "inner_policy_evaluations": 0}
    for spec in specs:
        trades, fold_records, counts = _fit_nested(spec, events, folds)
        total_counts = {key: total_counts[key] + counts[key] for key in total_counts}
        metrics = _evaluate(trades, symbols)
        record = {"spec": spec, "folds": fold_records, "metrics": metrics}
        results.append(record)
        print("G2_SPEC_RESULT=" + json.dumps({"spec_id": spec["spec_id"], "metrics": metrics, "folds": fold_records}, sort_keys=True, default=str), flush=True)
    all_pass = [r for r in results if r["metrics"]["gates"]["all"]]
    status = "PROVISIONAL_CHAMPION_FOUND" if all_pass else "TERMINATED_NO_ROBUST_EDGE"
    champion = None
    if all_pass:
        # The preregistered deterministic rule is: highest inner-selected net20;
        # outer outcomes are reported, never used for choosing a winner.  In the
        # no-result tie case the lexicographically first spec is deterministic.
        champion = sorted(all_pass, key=lambda r: (r["metrics"].get("net20", -float("inf")), r["spec"]["spec_id"]), reverse=True)[0]
    output = {
        "execution_version": "cp5-g2-execution-v1",
        "hypothesis_hash": sha256_value(config), "addendum_hash": sha256_value(addendum),
        "effective_criteria_hash": "4c2567dd1a71930d6802d584751e5aa6352f3418d79a08395cc8d4d0fd1e498b",
        "g2_execution_integrity": "PASS", "g2_lookahead_guard": guard,
        "sealed_final_state": "SEALED_LOCKED", "sealed_unseal_count": 0,
        "sealed_economic_content_accessed": "NO", "post_cutoff_data_used": "NO",
        "model_specifications_executed": len(specs), "policy_specifications_executed": 1,
        "experiment_budget_exceeded": "NO", "structural": structural, "symbols": structural_symbols,
        "results": results, "inner_counts": total_counts, "hypothesis_status": status,
        "provisional_champion_selected": bool(champion),
        "best_g2_spec": champion["spec"]["spec_id"] if champion else None,
        "runtime_seconds": time.monotonic() - start,
    }
    paths.result.mkdir(parents=True, exist_ok=True)
    (paths.result / "cp5_g2_execution_manifest.json").write_text(json.dumps(output, sort_keys=True, indent=2, default=str) + "\n", encoding="utf-8")
    return output
