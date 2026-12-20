"""CP5 pre-cutoff research foundation primitives.

The module deliberately has no discovery path for ``sealed`` content.  It
operates on the already frozen pre-cutoff one-minute Parquet corpus only.
"""

from __future__ import annotations

import hashlib
import json
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from .cp5_freeze import KNOWN_CLOSURES, OFFICIAL_HOLIDAYS, SPECIAL_SESSIONS

ZONE_NAME = "Asia/Kolkata"
DEVELOPMENT_MAX_DATE = date(2026, 7, 9)
COMMON_CANONICAL_START = time(9, 16)
COMMON_CANONICAL_END = time(15, 15)
COMMON_EXPECTED_1M_BARS = 360
BASE_MINUTES_PER_BAR = 5
BASE_BARS_PER_SESSION = COMMON_EXPECTED_1M_BARS // BASE_MINUTES_PER_BAR
HORIZON_MINUTES = (5, 15, 30, 60)
HORIZON_BARS = {value: value // BASE_MINUTES_PER_BAR for value in HORIZON_MINUTES}
MIN_CROSS_SECTION_SYMBOLS = 15
MAX_FEATURE_LOOKBACK_BARS = 24
FOUNDATION_VERSION = "cp5-research-foundation-v1"
AGGREGATION_VERSION = "cp5-completed-5m-v1"
CONTINUITY_VERSION = "cp5-continuity-no-synthesis-v1"
TARGET_VERSION = "cp5-forward-targets-v1"
FOLD_VERSION = "cp5-expanding-walk-forward-v1"
COST_VERSION = "cp5-cost-evaluation-v1"


def canonical_json(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()


def sha256_value(value: Any) -> str:
    return hashlib.sha256(canonical_json(value)).hexdigest()


def is_regular_trading_date(day: date) -> bool:
    return (
        day.weekday() < 5
        and day not in OFFICIAL_HOLIDAYS
        and day not in KNOWN_CLOSURES
        and day not in SPECIAL_SESSIONS
    )


def expected_trading_dates(start: date = date(2021, 10, 8), end: date = DEVELOPMENT_MAX_DATE) -> list[date]:
    result = []
    current = start
    while current <= end:
        if is_regular_trading_date(current):
            result.append(current)
        current += timedelta(days=1)
    return result


def latest_eligible_decision_time(horizon_minutes: int) -> time:
    if horizon_minutes not in HORIZON_BARS:
        raise ValueError("unsupported horizon")
    anchor = datetime.combine(date(2000, 1, 1), COMMON_CANONICAL_END)
    return (anchor - timedelta(minutes=horizon_minutes)).time()


def assert_pre_cutoff_path(path: Path) -> None:
    resolved = Path(path).resolve()
    if "sealed" in {part.lower() for part in resolved.parts}:
        raise RuntimeError(f"sealed path is forbidden for development research: {resolved}")


FEATURE_COLUMNS = [
    "ret_5m_lag1", "ret_5m_lag3", "ret_5m_lag6", "ret_5m_lag12",
    "momentum_15m", "momentum_30m", "momentum_60m",
    "reversal_5m", "reversal_15m",
    "realized_vol_15m", "realized_vol_30m", "realized_vol_60m", "realized_vol_120m",
    "range_frac", "body_frac", "upper_wick_frac", "lower_wick_frac", "close_location",
    "distance_high_15m", "distance_high_30m", "distance_high_60m",
    "distance_low_15m", "distance_low_30m", "distance_low_60m",
    "volume_log_change_5m", "volume_log_change_15m", "volume_zscore_30m", "volume_zscore_60m",
    "price_volume_interaction", "abs_return_volume_interaction",
    "session_bar_fraction", "minutes_since_open", "opening_range_high_distance", "opening_range_low_distance",
    "gap_from_prior_session", "trend_slope_30m", "trend_slope_60m", "trend_slope_120m", "return_skew_60m",
    "xs_return_5m_rank", "xs_return_15m_rank", "xs_return_30m_rank", "xs_return_60m_rank",
    "universe_mean_return_5m", "universe_dispersion_return_5m", "universe_breadth_positive_5m",
    "universe_breadth_negative_5m", "symbol_relative_return_15m", "symbol_relative_volatility_15m",
    "universe_common_factor_return_15m", "cross_section_symbol_count",
]

TARGET_COLUMNS = [
    f"target_{h}m_raw_return" for h in HORIZON_MINUTES
] + [
    f"target_{h}m_excess_return" for h in HORIZON_MINUTES
] + [
    f"target_{h}m_mfe" for h in HORIZON_MINUTES
] + [
    f"target_{h}m_mae" for h in HORIZON_MINUTES
]

IDENTIFIER_COLUMNS = ["dataset_row_id", "symbol", "security_id", "session_date", "timestamp", "bar_index"]
ELIGIBILITY_COLUMNS = [
    "dataset_row_id", "symbol", "timestamp", "feature_eligible", "cross_section_eligible",
    "target_5m_eligible", "target_15m_eligible", "target_30m_eligible", "target_60m_eligible",
    "all_targets_eligible",
]


def _feature_definition(name: str, formula: str, source_inputs: list[str], lookback: str, minimum_history: int, *, boundary: str = "same_session_only") -> dict[str, Any]:
    return {
        "name": name,
        "formula": formula,
        "source_inputs": source_inputs,
        "lookback": lookback,
        "minimum_history_bars": minimum_history,
        "point_in_time_rule": "uses only completed bars at or before timestamp T",
        "null_behavior": "null until required history and continuity are present",
        "session_boundary_behavior": boundary,
    }


FEATURE_DEFINITIONS = [
    _feature_definition("ret_5m_lag1", "close_T / close_T-1 - 1", ["close"], "1 bar", 1),
    _feature_definition("ret_5m_lag3", "close_T / close_T-3 - 1", ["close"], "3 bars", 3),
    _feature_definition("ret_5m_lag6", "close_T / close_T-6 - 1", ["close"], "6 bars", 6),
    _feature_definition("ret_5m_lag12", "close_T / close_T-12 - 1", ["close"], "12 bars", 12),
    _feature_definition("momentum_15m", "close_T / close_T-3 - 1", ["close"], "15 minutes", 3),
    _feature_definition("momentum_30m", "close_T / close_T-6 - 1", ["close"], "30 minutes", 6),
    _feature_definition("momentum_60m", "close_T / close_T-12 - 1", ["close"], "60 minutes", 12),
    _feature_definition("reversal_5m", "-ret_5m_lag1", ["close"], "1 bar", 1),
    _feature_definition("reversal_15m", "-momentum_15m", ["close"], "15 minutes", 3),
    _feature_definition("realized_vol_15m", "std(ret_5m,3)", ["close"], "15 minutes", 3),
    _feature_definition("realized_vol_30m", "std(ret_5m,6)", ["close"], "30 minutes", 6),
    _feature_definition("realized_vol_60m", "std(ret_5m,12)", ["close"], "60 minutes", 12),
    _feature_definition("realized_vol_120m", "std(ret_5m,24)", ["close"], "120 minutes", 24),
    _feature_definition("range_frac", "(high-low)/previous_close", ["high", "low", "close"], "1 bar", 1),
    _feature_definition("body_frac", "(close-open)/open", ["open", "close"], "1 bar", 0),
    _feature_definition("upper_wick_frac", "(high-max(open,close))/open", ["open", "high", "close"], "1 bar", 0),
    _feature_definition("lower_wick_frac", "(min(open,close)-low)/open", ["open", "low", "close"], "1 bar", 0),
    _feature_definition("close_location", "(close-low)/(high-low)", ["close", "low", "high"], "1 bar", 0),
    _feature_definition("distance_high_15m", "close/rolling_max(close,3)-1", ["close"], "15 minutes", 3),
    _feature_definition("distance_high_30m", "close/rolling_max(close,6)-1", ["close"], "30 minutes", 6),
    _feature_definition("distance_high_60m", "close/rolling_max(close,12)-1", ["close"], "60 minutes", 12),
    _feature_definition("distance_low_15m", "close/rolling_min(close,3)-1", ["close"], "15 minutes", 3),
    _feature_definition("distance_low_30m", "close/rolling_min(close,6)-1", ["close"], "30 minutes", 6),
    _feature_definition("distance_low_60m", "close/rolling_min(close,12)-1", ["close"], "60 minutes", 12),
    _feature_definition("volume_log_change_5m", "log1p(volume_T)-log1p(volume_T-1)", ["volume"], "1 bar", 1),
    _feature_definition("volume_log_change_15m", "log1p(volume_T)-log1p(volume_T-3)", ["volume"], "15 minutes", 3),
    _feature_definition("volume_zscore_30m", "zscore(log1p(volume),6)", ["volume"], "30 minutes", 6),
    _feature_definition("volume_zscore_60m", "zscore(log1p(volume),12)", ["volume"], "60 minutes", 12),
    _feature_definition("price_volume_interaction", "ret_5m_lag1*volume_zscore_30m", ["close", "volume"], "30 minutes", 6),
    _feature_definition("abs_return_volume_interaction", "abs(ret_5m_lag1)*volume_zscore_30m", ["close", "volume"], "30 minutes", 6),
    _feature_definition("session_bar_fraction", "bar_index/71", ["timestamp"], "session", 0),
    _feature_definition("minutes_since_open", "bar_index*5", ["timestamp"], "session", 0),
    _feature_definition("opening_range_high_distance", "close/first_15m_high-1", ["high", "close"], "session first 15m", 3),
    _feature_definition("opening_range_low_distance", "close/first_15m_low-1", ["low", "close"], "session first 15m", 3),
    _feature_definition("gap_from_prior_session", "first_open/prior_session_last_close-1", ["open", "close"], "prior session", 1, boundary="explicit prior-session lag only"),
    _feature_definition("trend_slope_30m", "(log(close_T)-log(close_T-6))/6", ["close"], "30 minutes", 6),
    _feature_definition("trend_slope_60m", "(log(close_T)-log(close_T-12))/12", ["close"], "60 minutes", 12),
    _feature_definition("trend_slope_120m", "(log(close_T)-log(close_T-24))/24", ["close"], "120 minutes", 24),
    _feature_definition("return_skew_60m", "skew(ret_5m,12)", ["close"], "60 minutes", 12),
    _feature_definition("xs_return_5m_rank", "point_in_time_pct_rank(ret_5m_lag1)", ["close"], "same timestamp", 1, boundary="same timestamp across frozen universe"),
    _feature_definition("xs_return_15m_rank", "point_in_time_pct_rank(momentum_15m)", ["close"], "same timestamp", 3, boundary="same timestamp across frozen universe"),
    _feature_definition("xs_return_30m_rank", "point_in_time_pct_rank(momentum_30m)", ["close"], "same timestamp", 6, boundary="same timestamp across frozen universe"),
    _feature_definition("xs_return_60m_rank", "point_in_time_pct_rank(momentum_60m)", ["close"], "same timestamp", 12, boundary="same timestamp across frozen universe"),
    _feature_definition("universe_mean_return_5m", "mean(ret_5m_lag1) at T", ["close"], "same timestamp", 1, boundary="same timestamp across frozen universe"),
    _feature_definition("universe_dispersion_return_5m", "std(ret_5m_lag1) at T", ["close"], "same timestamp", 1, boundary="same timestamp across frozen universe"),
    _feature_definition("universe_breadth_positive_5m", "count(ret_5m_lag1>0)/count(valid)", ["close"], "same timestamp", 1, boundary="same timestamp across frozen universe"),
    _feature_definition("universe_breadth_negative_5m", "count(ret_5m_lag1<0)/count(valid)", ["close"], "same timestamp", 1, boundary="same timestamp across frozen universe"),
    _feature_definition("symbol_relative_return_15m", "momentum_15m - mean(momentum_15m) at T", ["close"], "same timestamp", 3, boundary="same timestamp across frozen universe"),
    _feature_definition("symbol_relative_volatility_15m", "realized_vol_15m - mean(realized_vol_15m) at T", ["close"], "same timestamp", 3, boundary="same timestamp across frozen universe"),
    _feature_definition("universe_common_factor_return_15m", "mean(momentum_15m) at T", ["close"], "same timestamp", 3, boundary="same timestamp across frozen universe"),
    _feature_definition("cross_section_symbol_count", "count(valid ret_5m_lag1) at T", ["close"], "same timestamp", 1, boundary="same timestamp across frozen universe"),
]


TARGET_DEFINITIONS = [
    {
        "horizon_minutes": h,
        "horizon_bars": HORIZON_BARS[h],
        "decision_timestamp": "completed 5-minute bar timestamp T",
        "entry_semantics": "decision at close of completed bar T; no execution model implied",
        "exit_semantics": f"close of completed bar T+{h} minutes within the same continuous session",
        "raw_return": f"close(T+{h}m)/close(T)-1",
        "excess_return": "raw return minus contemporaneous frozen-universe mean raw return at the same exit horizon",
        "mfe": f"max(high(T+5m..T+{h}m))/close(T)-1",
        "mae": f"min(low(T+5m..T+{h}m))/close(T)-1",
        "validity": "all required future 5-minute bars complete, contiguous, same session, and before 15:15",
        "cas_auction": "never included",
    }
    for h in HORIZON_MINUTES
]


def _safe_div(numerator: pd.Series, denominator: pd.Series) -> pd.Series:
    result = numerator / denominator.replace(0, np.nan)
    return result.replace([np.inf, -np.inf], np.nan)


def aggregate_5m(one_minute: pd.DataFrame) -> pd.DataFrame:
    """Aggregate canonical 1-minute bars into completed 5-minute bars.

    Bins are [09:16..09:20], [09:21..09:25], ... with the endpoint timestamp
    equal to the final completed 1-minute bar.  Incomplete or gap-crossing
    bins are discarded; no value is synthesized.
    """
    required = {"symbol", "security_id", "timestamp", "open", "high", "low", "close", "volume"}
    missing = required - set(one_minute.columns)
    if missing:
        raise ValueError(f"missing one-minute columns: {sorted(missing)}")
    frame = one_minute.copy()
    frame["timestamp"] = pd.to_datetime(frame["timestamp"], utc=False)
    frame = frame.sort_values("timestamp", kind="mergesort")
    frame["session_date"] = frame["timestamp"].dt.date
    frame["minute_index"] = (frame["timestamp"].dt.hour * 60 + frame["timestamp"].dt.minute) - (9 * 60 + 16)
    frame = frame[(frame["minute_index"] >= 0) & (frame["minute_index"] < COMMON_EXPECTED_1M_BARS)]
    frame["bar_index"] = frame["minute_index"] // BASE_MINUTES_PER_BAR
    grouped = frame.groupby(["session_date", "bar_index"], sort=True)
    aggregate = grouped.agg(
        symbol=("symbol", "first"),
        security_id=("security_id", "first"),
        timestamp=("timestamp", "last"),
        open=("open", "first"),
        high=("high", "max"),
        low=("low", "min"),
        close=("close", "last"),
        volume=("volume", "sum"),
        row_count=("minute_index", "size"),
        distinct_minutes=("minute_index", "nunique"),
        min_minute=("minute_index", "min"),
        max_minute=("minute_index", "max"),
    ).reset_index()
    valid = (
        (aggregate["row_count"] == BASE_MINUTES_PER_BAR)
        & (aggregate["distinct_minutes"] == BASE_MINUTES_PER_BAR)
        & (aggregate["min_minute"] == aggregate["bar_index"] * BASE_MINUTES_PER_BAR)
        & (aggregate["max_minute"] == aggregate["bar_index"] * BASE_MINUTES_PER_BAR + BASE_MINUTES_PER_BAR - 1)
    )
    aggregate = aggregate.loc[valid, ["symbol", "security_id", "session_date", "timestamp", "bar_index", "open", "high", "low", "close", "volume"]]
    if aggregate.empty:
        return pd.DataFrame(columns=["symbol", "security_id", "session_date", "timestamp", "bar_index", "open", "high", "low", "close", "volume"])
    return aggregate.sort_values(["session_date", "bar_index"], kind="mergesort").reset_index(drop=True)


def _feature_block(group: pd.DataFrame, opening_high: float | None, opening_low: float | None, prior_gap: float | None) -> pd.DataFrame:
    frame = group.sort_values("bar_index", kind="mergesort").copy()
    close = frame["close"]
    open_ = frame["open"]
    high = frame["high"]
    low = frame["low"]
    volume = frame["volume"]
    ret = close.pct_change()
    log_volume = np.log1p(volume)
    frame["ret_5m_lag1"] = close / close.shift(1) - 1
    frame["ret_5m_lag3"] = close / close.shift(3) - 1
    frame["ret_5m_lag6"] = close / close.shift(6) - 1
    frame["ret_5m_lag12"] = close / close.shift(12) - 1
    frame["momentum_15m"] = frame["ret_5m_lag3"]
    frame["momentum_30m"] = frame["ret_5m_lag6"]
    frame["momentum_60m"] = frame["ret_5m_lag12"]
    frame["reversal_5m"] = -frame["ret_5m_lag1"]
    frame["reversal_15m"] = -frame["momentum_15m"]
    for window, name in ((3, "15m"), (6, "30m"), (12, "60m"), (24, "120m")):
        frame[f"realized_vol_{name}"] = ret.rolling(window, min_periods=window).std()
    previous_close = close.shift(1)
    frame["range_frac"] = _safe_div(high - low, previous_close)
    frame["body_frac"] = _safe_div(close - open_, open_)
    frame["upper_wick_frac"] = _safe_div(high - pd.concat([open_, close], axis=1).max(axis=1), open_)
    frame["lower_wick_frac"] = _safe_div(pd.concat([open_, close], axis=1).min(axis=1) - low, open_)
    frame["close_location"] = _safe_div(close - low, high - low)
    for window, name in ((3, "15m"), (6, "30m"), (12, "60m")):
        frame[f"distance_high_{name}"] = _safe_div(close, close.rolling(window, min_periods=window).max()) - 1
        frame[f"distance_low_{name}"] = _safe_div(close, close.rolling(window, min_periods=window).min()) - 1
    frame["volume_log_change_5m"] = log_volume.diff()
    frame["volume_log_change_15m"] = log_volume - log_volume.shift(3)
    for window, name in ((6, "30m"), (12, "60m")):
        mean = log_volume.rolling(window, min_periods=window).mean()
        std = log_volume.rolling(window, min_periods=window).std()
        frame[f"volume_zscore_{name}"] = _safe_div(log_volume - mean, std)
    frame["price_volume_interaction"] = frame["ret_5m_lag1"] * frame["volume_zscore_30m"]
    frame["abs_return_volume_interaction"] = frame["ret_5m_lag1"].abs() * frame["volume_zscore_30m"]
    frame["session_bar_fraction"] = frame["bar_index"] / float(BASE_BARS_PER_SESSION - 1)
    frame["minutes_since_open"] = frame["bar_index"] * BASE_MINUTES_PER_BAR
    frame["opening_range_high_distance"] = _safe_div(close, pd.Series(opening_high, index=frame.index)) - 1 if opening_high is not None else np.nan
    frame["opening_range_low_distance"] = _safe_div(close, pd.Series(opening_low, index=frame.index)) - 1 if opening_low is not None else np.nan
    frame["gap_from_prior_session"] = prior_gap if prior_gap is not None else np.nan
    log_close = np.log(close)
    frame["trend_slope_30m"] = (log_close - log_close.shift(6)) / 6
    frame["trend_slope_60m"] = (log_close - log_close.shift(12)) / 12
    frame["trend_slope_120m"] = (log_close - log_close.shift(24)) / 24
    frame["return_skew_60m"] = ret.rolling(12, min_periods=12).skew()
    return frame


def build_symbol_bars_and_targets(one_minute: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    bars = aggregate_5m(one_minute)
    if bars.empty:
        return bars, bars.copy()
    feature_parts = []
    target_parts = []
    previous_close: float | None = None
    for session_date, day in bars.groupby("session_date", sort=True):
        day = day.sort_values("bar_index", kind="mergesort").copy()
        present = set(int(value) for value in day["bar_index"])
        opening_values = day[day["bar_index"].isin([0, 1, 2])]
        opening_high = float(opening_values["high"].max()) if set([0, 1, 2]).issubset(present) else None
        opening_low = float(opening_values["low"].min()) if set([0, 1, 2]).issubset(present) else None
        prior_gap = None
        if previous_close is not None and 0 in present:
            first_open = float(day.loc[day["bar_index"] == 0, "open"].iloc[0])
            prior_gap = first_open / previous_close - 1
        day["segment_number"] = day["bar_index"].diff().fillna(1).ne(1).cumsum().astype(int)
        for _, segment in day.groupby("segment_number", sort=True):
            feature_parts.append(_feature_block(segment, opening_high, opening_low, prior_gap))
        day_reset = day.reset_index(drop=True)
        bar_index = day_reset["bar_index"].to_numpy(dtype=np.int64)
        segment_number = day_reset["segment_number"].to_numpy(dtype=np.int64)
        close_values = day_reset["close"].to_numpy(dtype=np.float64)
        high_values = day_reset["high"].to_numpy(dtype=np.float64)
        low_values = day_reset["low"].to_numpy(dtype=np.float64)
        target_frame = day_reset[["symbol", "security_id", "session_date", "timestamp", "bar_index"]].copy()
        target_frame["dataset_key"] = target_frame["symbol"].astype(str) + "|" + target_frame["timestamp"].map(lambda value: value.isoformat())
        for horizon, steps in HORIZON_BARS.items():
            raw = np.full(len(day_reset), np.nan, dtype=np.float64)
            mfe = np.full(len(day_reset), np.nan, dtype=np.float64)
            mae = np.full(len(day_reset), np.nan, dtype=np.float64)
            if len(day_reset) > steps:
                starts = np.arange(0, len(day_reset) - steps, dtype=np.int64)
                ends = starts + steps
                valid = (segment_number[starts] == segment_number[ends]) & ((bar_index[ends] - bar_index[starts]) == steps)
                valid_starts = starts[valid]
                valid_ends = ends[valid]
                raw[valid_starts] = close_values[valid_ends] / close_values[valid_starts] - 1
                window_high = np.lib.stride_tricks.sliding_window_view(high_values, steps + 1)[:, 1:]
                window_low = np.lib.stride_tricks.sliding_window_view(low_values, steps + 1)[:, 1:]
                mfe[valid_starts] = window_high[valid, :].max(axis=1) / close_values[valid_starts] - 1
                mae[valid_starts] = window_low[valid, :].min(axis=1) / close_values[valid_starts] - 1
            target_frame[f"target_{horizon}m_raw_return"] = raw
            target_frame[f"target_{horizon}m_mfe"] = mfe
            target_frame[f"target_{horizon}m_mae"] = mae
        target_parts.append(target_frame)
        if 71 in present:
            previous_close = float(day.loc[day["bar_index"] == 71, "close"].iloc[-1])
        else:
            previous_close = None
    features = pd.concat(feature_parts, ignore_index=True) if feature_parts else pd.DataFrame()
    targets = pd.concat(target_parts, ignore_index=True) if target_parts else pd.DataFrame()
    if not features.empty:
        features["dataset_key"] = features["symbol"].astype(str) + "|" + features["timestamp"].astype(str)
    return features, targets


def add_cross_sectional_features(features: pd.DataFrame) -> pd.DataFrame:
    frame = features.sort_values(["timestamp", "symbol"], kind="mergesort").reset_index(drop=True).copy()
    grouped = frame.groupby("timestamp", sort=False)
    ret_columns = {"5m": "ret_5m_lag1", "15m": "momentum_15m", "30m": "momentum_30m", "60m": "momentum_60m"}
    counts = grouped["ret_5m_lag1"].transform("count")
    frame["cross_section_symbol_count"] = counts.astype("float32")
    frame["universe_mean_return_5m"] = grouped["ret_5m_lag1"].transform("mean")
    frame["universe_dispersion_return_5m"] = grouped["ret_5m_lag1"].transform("std")
    positive = grouped["ret_5m_lag1"].transform(lambda value: (value > 0).mean())
    negative = grouped["ret_5m_lag1"].transform(lambda value: (value < 0).mean())
    frame["universe_breadth_positive_5m"] = positive
    frame["universe_breadth_negative_5m"] = negative
    for suffix, column in ret_columns.items():
        ranks = grouped[column].rank(pct=True)
        frame[f"xs_return_{suffix}_rank"] = ranks.where(counts >= MIN_CROSS_SECTION_SYMBOLS)
    momentum_mean = grouped["momentum_15m"].transform("mean")
    volatility_mean = grouped["realized_vol_15m"].transform("mean")
    frame["symbol_relative_return_15m"] = frame["momentum_15m"] - momentum_mean
    frame["symbol_relative_volatility_15m"] = frame["realized_vol_15m"] - volatility_mean
    frame["universe_common_factor_return_15m"] = momentum_mean
    cross_section_valid = counts >= MIN_CROSS_SECTION_SYMBOLS
    for column in [
        "universe_mean_return_5m", "universe_dispersion_return_5m", "universe_breadth_positive_5m",
        "universe_breadth_negative_5m", "symbol_relative_return_15m", "symbol_relative_volatility_15m",
        "universe_common_factor_return_15m",
    ]:
        frame.loc[~cross_section_valid, column] = np.nan
    frame["dataset_key"] = frame["symbol"].astype(str) + "|" + frame["timestamp"].map(lambda value: value.isoformat())
    return frame.sort_values(["symbol", "timestamp"], kind="mergesort").reset_index(drop=True)


def add_excess_targets(targets: pd.DataFrame) -> pd.DataFrame:
    frame = targets.copy()
    for horizon in HORIZON_MINUTES:
        raw = f"target_{horizon}m_raw_return"
        excess = f"target_{horizon}m_excess_return"
        if "timestamp" in frame:
            grouped = frame.groupby("timestamp", sort=False)[raw]
            means = grouped.transform("mean")
            counts = grouped.transform("count")
            frame[excess] = (frame[raw] - means).where(counts >= MIN_CROSS_SECTION_SYMBOLS)
        else:
            frame[excess] = np.nan
    return frame


def build_feature_eligibility(features: pd.DataFrame, targets: pd.DataFrame) -> pd.DataFrame:
    frame = features[["dataset_row_id", "symbol", "timestamp"]].copy()
    feature_ok = features[FEATURE_COLUMNS].notna().all(axis=1)
    cross_ok = features["cross_section_symbol_count"] >= MIN_CROSS_SECTION_SYMBOLS
    frame["feature_eligible"] = feature_ok
    frame["cross_section_eligible"] = cross_ok
    for horizon in HORIZON_MINUTES:
        cols = [
            f"target_{horizon}m_raw_return", f"target_{horizon}m_excess_return",
            f"target_{horizon}m_mfe", f"target_{horizon}m_mae",
        ]
        frame[f"target_{horizon}m_eligible"] = targets[cols].notna().all(axis=1)
    frame["all_targets_eligible"] = frame[[f"target_{h}m_eligible" for h in HORIZON_MINUTES]].all(axis=1)
    return frame


def fold_specs(trading_dates: list[date]) -> list[dict[str, Any]]:
    if len(trading_dates) < 500:
        raise ValueError("insufficient pre-cutoff sessions for frozen multi-fold protocol")
    valid_length = 60
    starts = [252, 384, 516, 648, 780, 912, max(0, len(trading_dates) - valid_length)]
    starts = sorted(set(start for start in starts if start + valid_length <= len(trading_dates)))
    specs = []
    for fold_id, start in enumerate(starts, 1):
        valid_dates = trading_dates[start:start + valid_length]
        train_dates = trading_dates[:start]
        specs.append({
            "fold_id": fold_id,
            "train_date_from": train_dates[0].isoformat(),
            "train_date_to": train_dates[-1].isoformat(),
            "valid_date_from": valid_dates[0].isoformat(),
            "valid_date_to": valid_dates[-1].isoformat(),
            "purge_rule": "remove train rows where timestamp + 60 minutes >= validation session start; target windows may not overlap validation",
            "embargo_rule": "maximum-horizon 60-minute session-aware embargo; no cross-session windows, therefore zero additional rows after a day boundary",
            "max_target_horizon_minutes": 60,
        })
    return specs


def foundation_identity(config: dict[str, Any], fold_definitions: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "foundation_version": FOUNDATION_VERSION,
        "universe_hash": config["universe_hash"],
        "pre_cutoff_corpus_hash": config["pre_cutoff_corpus_hash"],
        "development_max_date": config["development_max_date"],
        "common_session": config["common_session"],
        "aggregation_version": AGGREGATION_VERSION,
        "aggregation_semantics": config["aggregation_semantics"],
        "feature_definitions_hash": sha256_value(config["feature_definitions"]),
        "target_definitions_hash": sha256_value(config["target_definitions"]),
        "continuity_policy": config["continuity_policy"],
        "fold_version": FOLD_VERSION,
        "fold_definitions": fold_definitions,
        "purge_embargo": config["purge_embargo"],
        "cost_evaluation": config["cost_evaluation"],
        "abstention_contract": config["abstention_contract"],
    }
