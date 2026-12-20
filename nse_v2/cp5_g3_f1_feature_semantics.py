"""Pre-result CP5 G3-F1 feature semantics.

This module contains only deterministic feature mathematics and timing guards.
It is intentionally usable with synthetic frames in tests and does not discover
or load the real G3-F1 corpus.
"""

from __future__ import annotations

import hashlib
import json
from datetime import date
from typing import Any

import numpy as np
import pandas as pd

ZONE_NAME = "Asia/Kolkata"
BAR_MINUTES = 5
ORIGINAL_G3_F1_HYPOTHESIS_HASH = "b1a2c334c599c700f2031d07bc8646846d01e0415140bb77b0d4880b975c43da"
ORIGINAL_G3_F1_DATA_PROTOCOL_HASH = "5147fc076cf6c25ace2af1ddcfa032dc679aef1d056e84b381ef70474bd04268"
ORIGINAL_G3_F1_ADVANCEMENT_CRITERIA_HASH = "424f40cc9b82245ba0702f1b2ef7ab44458fcf4f309bf8a4c2469f551b37c3a3"
ORIGINAL_G3_F1_PREREGISTRATION_COMMIT = "ea58b94c228db33918b384e7fa6ca8f881f54fa3"
G3_F1_CORPUS_HASH = "f16178ede42912a4c87a2489c8d1de7ee5740347f801d86992fa479d65ff5996"


def canonical_json(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")


def sha256_value(value: Any) -> str:
    return hashlib.sha256(canonical_json(value)).hexdigest()


FEATURE_DEFINITIONS: list[dict[str, Any]] = [
    {
        "feature_id": "B01",
        "name": "STOCK_RET_5M",
        "family": "base_stock",
        "formula": "ln(stock_close_T / stock_close_(T-5m))",
        "raw_inputs": ["stock_close"],
        "lookback": "1 completed prior 5m bar",
        "minimum_history": "2 consecutive completed 5m closes within the same session",
        "null_policy": "NULL if continuity fails or either close is unavailable",
    },
    {
        "feature_id": "B02",
        "name": "STOCK_RV_30M",
        "family": "base_stock",
        "formula": "sqrt(sum(last 6 valid stock 5m log returns^2))",
        "raw_inputs": ["stock_close"],
        "lookback": "6 consecutive 5m returns = 30 minutes",
        "minimum_history": "all 6 returns available inside the current session",
        "null_policy": "NULL if any component is missing, quarantined, or gap-crossing",
    },
    {
        "feature_id": "B03",
        "name": "STOCK_REL_VOLUME_TOD_Z20",
        "family": "base_stock",
        "formula": "ROBUST_Z_SAME_TOD_20D(ln(1 + stock_5m_volume_T))",
        "raw_inputs": ["stock_5m_volume"],
        "lookback": "same completed 5m clock slot across prior 20 eligible sessions",
        "minimum_history": "20 valid prior same-TOD observations",
        "null_policy": "canonical robust-z NULL policy",
    },
    {
        "feature_id": "B04",
        "name": "STOCK_EXCESS_RET_30M",
        "family": "base_stock_external_interaction",
        "formula": "ln(stock_close_T / stock_close_(T-30m)) - ln(nifty_close_T / nifty_close_(T-30m))",
        "raw_inputs": ["stock_close", "nifty_close"],
        "lookback": "6 consecutive 5m intervals for both series",
        "minimum_history": "7 same-session consecutive closes for stock and NIFTY",
        "null_policy": "NULL if either side is unavailable or continuity-invalid",
    },
    {
        "feature_id": "E01",
        "name": "NIFTY_RET_5M",
        "family": "nifty_state",
        "formula": "ln(nifty_close_T / nifty_close_(T-5m))",
        "raw_inputs": ["nifty_close"],
        "lookback": "1 completed prior 5m bar",
        "minimum_history": "2 same-session consecutive NIFTY closes",
        "null_policy": "NULL if required completed bar or continuity is unavailable",
    },
    {
        "feature_id": "E02",
        "name": "NIFTY_RET_30M",
        "family": "nifty_state",
        "formula": "ln(nifty_close_T / nifty_close_(T-30m))",
        "raw_inputs": ["nifty_close"],
        "lookback": "6 consecutive 5m intervals",
        "minimum_history": "7 same-session consecutive NIFTY closes",
        "null_policy": "NULL if any required completed bar is missing or gap-crossing",
    },
    {
        "feature_id": "E03",
        "name": "NIFTY_RET_60M",
        "family": "nifty_state",
        "formula": "ln(nifty_close_T / nifty_close_(T-60m))",
        "raw_inputs": ["nifty_close"],
        "lookback": "12 consecutive 5m intervals",
        "minimum_history": "13 same-session consecutive NIFTY closes",
        "null_policy": "NULL if any required completed bar is missing or gap-crossing",
    },
    {
        "feature_id": "E04",
        "name": "NIFTY_RV_30M",
        "family": "nifty_state",
        "formula": "sqrt(sum(last 6 NIFTY 5m log returns^2))",
        "raw_inputs": ["nifty_close"],
        "lookback": "6 consecutive 5m returns",
        "minimum_history": "7 same-session consecutive NIFTY closes",
        "null_policy": "NULL if any required completed bar is missing or gap-crossing",
    },
    {
        "feature_id": "E05",
        "name": "NIFTY_RV_60M",
        "family": "nifty_state",
        "formula": "sqrt(sum(last 12 NIFTY 5m log returns^2))",
        "raw_inputs": ["nifty_close"],
        "lookback": "12 consecutive 5m returns",
        "minimum_history": "13 same-session consecutive NIFTY closes",
        "null_policy": "NULL if any required completed bar is missing or gap-crossing",
    },
    {
        "feature_id": "E06",
        "name": "VIX_LOG_LEVEL",
        "family": "india_vix_state",
        "formula": "ln(VIX_close_T)",
        "raw_inputs": ["vix_close"],
        "lookback": "current completed 5m bar",
        "minimum_history": "1 positive completed VIX close",
        "null_policy": "NULL if VIX is unavailable or non-positive",
    },
    {
        "feature_id": "E07",
        "name": "VIX_CHANGE_5M",
        "family": "india_vix_state",
        "formula": "ln(VIX_T / VIX_(T-5m))",
        "raw_inputs": ["vix_close"],
        "lookback": "1 completed prior 5m bar",
        "minimum_history": "2 positive same-session VIX closes",
        "null_policy": "NULL if either VIX close is unavailable, non-positive, or discontinuous",
    },
    {
        "feature_id": "E08",
        "name": "VIX_CHANGE_30M",
        "family": "india_vix_state",
        "formula": "ln(VIX_T / VIX_(T-30m))",
        "raw_inputs": ["vix_close"],
        "lookback": "6 consecutive 5m intervals",
        "minimum_history": "7 positive same-session VIX closes",
        "null_policy": "NULL if required VIX history is unavailable or discontinuous",
    },
    {
        "feature_id": "E09",
        "name": "VIX_LEVEL_TOD_Z20",
        "family": "india_vix_state",
        "formula": "ROBUST_Z_SAME_TOD_20D(ln(VIX_T))",
        "raw_inputs": ["vix_close"],
        "lookback": "same completed 5m clock slot across prior 20 eligible sessions",
        "minimum_history": "20 valid prior same-TOD VIX log levels",
        "null_policy": "canonical robust-z NULL policy",
    },
    {
        "feature_id": "E10",
        "name": "VIX_CHANGE_TOD_Z20",
        "family": "india_vix_state",
        "formula": "ROBUST_Z_SAME_TOD_20D(ln(VIX_T / VIX_(T-5m)))",
        "raw_inputs": ["vix_close"],
        "lookback": "same completed 5m clock slot across prior 20 eligible sessions",
        "minimum_history": "20 valid prior same-TOD VIX log changes plus current change",
        "null_policy": "canonical robust-z NULL policy; no overnight change",
    },
    {
        "feature_id": "E11",
        "name": "EXCESS_RET30_X_VIX_LEVEL_Z",
        "family": "interaction",
        "formula": "B04 * E09",
        "raw_inputs": ["B04", "E09"],
        "lookback": "maximum lookback of B04 and E09",
        "minimum_history": "both component features finite",
        "null_policy": "NULL if either component is NULL",
    },
    {
        "feature_id": "E12",
        "name": "STOCK_RV30_X_ABS_VIX_SHOCK_Z",
        "family": "interaction",
        "formula": "B02 * abs(E10)",
        "raw_inputs": ["B02", "E10"],
        "lookback": "maximum lookback of B02 and E10",
        "minimum_history": "both component features finite",
        "null_policy": "NULL if either component is NULL",
    },
]

FEATURE_NAMES = [item["name"] for item in FEATURE_DEFINITIONS]


def addendum_identity() -> dict[str, Any]:
    return {
        "schema_version": "cp5-g3-f1-feature-semantics-addendum-v1",
        "scope": "pre_result_feature_mathematics_only",
        "original_g3_f1_hypothesis_hash": ORIGINAL_G3_F1_HYPOTHESIS_HASH,
        "original_g3_f1_data_protocol_hash": ORIGINAL_G3_F1_DATA_PROTOCOL_HASH,
        "original_g3_f1_advancement_criteria_hash": ORIGINAL_G3_F1_ADVANCEMENT_CRITERIA_HASH,
        "original_g3_f1_preregistration_commit": ORIGINAL_G3_F1_PREREGISTRATION_COMMIT,
        "g3_f1_corpus_hash": G3_F1_CORPUS_HASH,
        "canonical_time_grid": {
            "bar_interval": "5m",
            "raw_external_timestamp_label": "Dhan start-labelled 5-minute bar",
            "completed_timestamp": "raw source timestamp plus 5 minutes",
            "model_timestamps": "09:20,09:25,...,15:15 Asia/Kolkata",
            "same_session_only": True,
            "centered_windows": False,
            "future_asof_join": False,
        },
        "primitives": {
            "log_return": "ln(X_T / X_(T-k))",
            "realized_volatility": "sqrt(sum(r_j^2)) over exact trailing returns including return ending at T",
            "annualization": False,
            "numeric_units": "decimal",
            "calculation_dtype": "float64",
            "persist_dtype": "float32 only after deterministic equivalence verification",
        },
        "robust_z": {
            "reference": "same completed 5-minute clock slot from exactly prior 20 eligible sessions, current session excluded",
            "location": "median(reference)",
            "mad": "median(abs(reference - median(reference)))",
            "scale": "1.4826 * MAD",
            "minimum_reference_count": 20,
            "zero_scale_policy": "NULL",
            "fallback_standard_deviation": False,
            "full_sample_normalization": False,
        },
        "features": FEATURE_DEFINITIONS,
        "row_eligibility": {
            "feature_row_eligible": "all 16 features finite and non-null plus all frozen structural eligibility conditions",
            "imputation": False,
            "mean_fill": False,
            "zero_fill": False,
            "forward_fill": False,
            "backward_fill": False,
            "interpolation": False,
            "missingness_indicators": False,
        },
        "join_policy": "exact canonical completed timestamp matching after source information-availability transformation; unavailable exact timestamp makes row ineligible",
        "timestamp_availability": "raw 5-minute bar at 10:00 is available no earlier than 10:05; no source is usable before raw timestamp plus 5 minutes",
        "target_policy": {
            "horizons_minutes": [30, 60],
            "unchanged": True,
            "separate_from_predictive_matrix": True,
        },
        "live_parity_contract": {
            "historical_stock_source": "frozen completed 5-minute stock OHLCV corpus",
            "live_stock_source": "V2 live stock OHLCV finalized at completed 5-minute timestamp",
            "historical_nifty_source": "Dhan securityId 13 / IDX_I / INDEX historical 5-minute series",
            "live_nifty_source": "live NIFTY 50 securityId 13 / IDX_I / INDEX finalized 5-minute series",
            "historical_vix_source": "Dhan securityId 21 / IDX_I / INDEX historical 5-minute series",
            "live_vix_source": "live India VIX securityId 21 / IDX_I / INDEX finalized 5-minute series",
            "availability_semantics": "same completed-bar timestamp and no earlier availability",
            "exact_live_recreation_status": "PENDING_VERIFICATION_AT_FEATURE_BUILD",
            "features": [
                {
                    "feature_id": item["feature_id"],
                    "name": item["name"],
                    "raw_inputs": item["raw_inputs"],
                    "required_transformation": item["formula"],
                    "exact_live_recreation": "PENDING_VERIFICATION",
                }
                for item in FEATURE_DEFINITIONS
            ],
        },
        "preservation": {
            "hypothesis_id": "CP5_G3_F1_VOLATILITY_REGIME_CONDITIONAL_ALPHA",
            "hypothesis_materially_changed": False,
            "numeric_gates_changed": False,
            "primary_horizons_minutes": [30, 60],
            "base_stock_feature_count": 4,
            "external_feature_count": 12,
            "total_feature_count": 16,
            "model_families_changed": False,
            "costs_changed": False,
            "sealed_policy_changed": False,
        },
    }


def feature_semantics_hash() -> str:
    return sha256_value(addendum_identity())


def effective_hypothesis_hash() -> str:
    return sha256_value(
        {
            "original_g3_f1_hypothesis_hash": ORIGINAL_G3_F1_HYPOTHESIS_HASH,
            "feature_semantics_addendum_hash": feature_semantics_hash(),
        }
    )


def _localize(values: pd.Series) -> pd.Series:
    result = pd.to_datetime(values)
    if result.dt.tz is None:
        return result.dt.tz_localize(ZONE_NAME)
    return result.dt.tz_convert(ZONE_NAME)


def canonicalize_start_labelled_5m(frame: pd.DataFrame, *, timestamp_col: str = "timestamp") -> pd.DataFrame:
    """Convert raw start-labelled bars to completed canonical timestamps."""
    if timestamp_col not in frame.columns:
        raise ValueError(f"missing timestamp column: {timestamp_col}")
    result = frame.copy()
    raw = _localize(result[timestamp_col])
    result["raw_timestamp"] = raw
    result["timestamp"] = raw + pd.Timedelta(minutes=BAR_MINUTES)
    result["available_at"] = result["timestamp"]
    result["session_date"] = result["timestamp"].dt.date
    return result


def _require_frame(frame: pd.DataFrame, name: str, columns: set[str]) -> pd.DataFrame:
    missing = columns - set(frame.columns)
    if missing:
        raise ValueError(f"{name} missing columns: {sorted(missing)}")
    result = frame.copy()
    result["timestamp"] = _localize(result["timestamp"])
    result["available_at"] = _localize(result["available_at"])
    result["session_date"] = result["timestamp"].dt.date
    result = result.sort_values("timestamp", kind="mergesort").reset_index(drop=True)
    if result["timestamp"].duplicated().any():
        raise ValueError(f"{name} has duplicate canonical timestamps")
    return result


def _is_contiguous(window: pd.DataFrame) -> bool:
    if len(window) < 2:
        return True
    if window["session_date"].nunique() != 1:
        return False
    deltas = window["timestamp"].diff().dropna()
    return bool((deltas == pd.Timedelta(minutes=BAR_MINUTES)).all())


def _log_return_at(frame: pd.DataFrame, close_col: str, index: int, bars: int) -> float:
    start = index - bars
    if start < 0:
        return np.nan
    window = frame.iloc[start : index + 1]
    if len(window) != bars + 1 or not _is_contiguous(window):
        return np.nan
    values = pd.to_numeric(window[close_col], errors="coerce").to_numpy(dtype=float)
    if not np.isfinite(values).all() or (values <= 0).any():
        return np.nan
    return float(np.log(values[-1] / values[0]))


def _realized_vol_at(frame: pd.DataFrame, close_col: str, index: int, returns: int) -> float:
    start = index - returns
    if start < 0:
        return np.nan
    window = frame.iloc[start : index + 1]
    if len(window) != returns + 1 or not _is_contiguous(window):
        return np.nan
    values = pd.to_numeric(window[close_col], errors="coerce").to_numpy(dtype=float)
    if not np.isfinite(values).all() or (values <= 0).any():
        return np.nan
    log_returns = np.diff(np.log(values))
    return float(np.sqrt(np.sum(log_returns**2)))


def robust_z_same_tod_20d(values: pd.Series, timestamps: pd.Series, *, valid: pd.Series | None = None) -> pd.Series:
    """Return same-clock-slot robust z-scores using exactly 20 prior sessions."""
    ts = _localize(timestamps).reset_index(drop=True)
    value_series = pd.Series(pd.to_numeric(values, errors="coerce"), dtype=float).reset_index(drop=True)
    valid_series = pd.Series(True, index=value_series.index) if valid is None else valid.astype(bool).reset_index(drop=True)
    dates = ts.dt.date
    tod = ts.dt.strftime("%H:%M:%S")
    result = pd.Series(np.nan, index=value_series.index, dtype=float)
    work = pd.DataFrame({"date": dates, "tod": tod, "value": value_series, "valid": valid_series})
    def _mad(window: np.ndarray) -> float:
        median = float(np.median(window))
        return float(np.median(np.abs(window - median)))

    for _, group in work.groupby("tod", sort=True):
        # Collapse to one valid observation per session, then shift before the
        # rolling window so the current session can never enter its reference.
        by_date = (
            group[group["valid"] & np.isfinite(group["value"])]
            .sort_values("date", kind="mergesort")
            .drop_duplicates("date", keep="first")
            .set_index("date")["value"]
        )
        if by_date.empty:
            continue
        references = by_date.shift(1)
        medians = references.rolling(20, min_periods=20).median()
        mads = references.rolling(20, min_periods=20).apply(_mad, raw=True)
        scales = 1.4826 * mads
        date_scores = (by_date - medians).div(scales).where(scales.gt(0) & np.isfinite(scales))
        current_scores = group["date"].map(date_scores)
        current_valid = group["valid"] & np.isfinite(group["value"])
        result.loc[group.index] = current_scores.where(current_valid).to_numpy(dtype=float)
    return result


def _available_value(frame: pd.DataFrame, column: str, index: int) -> float:
    timestamp = frame.at[index, "timestamp"]
    available_at = frame.at[index, "available_at"]
    value = pd.to_numeric(pd.Series([frame.at[index, column]]), errors="coerce").iloc[0]
    if pd.isna(available_at) or available_at > timestamp or not np.isfinite(value):
        return np.nan
    return float(value)


def _same_session_step_valid(frame: pd.DataFrame, value_column: str) -> pd.Series:
    values = pd.to_numeric(frame[value_column], errors="coerce")
    return (
        frame["session_date"].eq(frame["session_date"].shift(1))
        & frame["timestamp"].diff().eq(pd.Timedelta(minutes=BAR_MINUTES))
        & values.notna()
        & np.isfinite(values)
    )


def _vector_log_return(frame: pd.DataFrame, value_column: str, bars: int) -> pd.Series:
    values = pd.to_numeric(frame[value_column], errors="coerce")
    previous = values.shift(bars)
    raw = np.log(values / previous)
    step_valid = _same_session_step_valid(frame, value_column)
    complete = step_valid.astype(int).rolling(bars, min_periods=bars).sum().eq(bars)
    valid = complete & values.gt(0) & previous.gt(0) & np.isfinite(raw)
    return raw.where(valid)


def _vector_realized_vol(frame: pd.DataFrame, value_column: str, returns: int) -> pd.Series:
    values = pd.to_numeric(frame[value_column], errors="coerce")
    log_return = np.log(values / values.shift(1))
    step_valid = _same_session_step_valid(frame, value_column) & values.gt(0) & values.shift(1).gt(0) & np.isfinite(log_return)
    squared = log_return.pow(2).where(step_valid)
    complete = step_valid.astype(int).rolling(returns, min_periods=returns).sum().eq(returns)
    return np.sqrt(squared.rolling(returns, min_periods=returns).sum()).where(complete)


def build_feature_table(stock: pd.DataFrame, nifty: pd.DataFrame, vix: pd.DataFrame) -> pd.DataFrame:
    """Build the exact 16-feature table from completed canonical synthetic frames.

    The function performs exact timestamp matching only. It does not accept a
    target frame, cannot inspect sealed paths, and never fills or interpolates.
    """
    stock_frame = _require_frame(stock, "stock", {"timestamp", "available_at", "close", "volume"})
    nifty_frame = _require_frame(nifty, "nifty", {"timestamp", "available_at", "close"})
    vix_frame = _require_frame(vix, "vix", {"timestamp", "available_at", "close"})
    external = nifty_frame[["timestamp", "available_at", "close"]].rename(columns={"available_at": "nifty_available_at", "close": "nifty_close"})
    external = external.merge(
        vix_frame[["timestamp", "available_at", "close"]].rename(columns={"available_at": "vix_available_at", "close": "vix_close"}),
        on="timestamp",
        how="outer",
        validate="one_to_one",
    )
    result = stock_frame[["timestamp", "session_date", "available_at", "close", "volume"]].rename(columns={"available_at": "stock_available_at", "close": "stock_close", "volume": "stock_volume"})
    result = result.merge(external, on="timestamp", how="left", validate="one_to_one")
    result = result.sort_values("timestamp", kind="mergesort").reset_index(drop=True)
    result["session_date"] = result["timestamp"].dt.date
    result["stock_close_effective"] = result["stock_close"].where(result["stock_available_at"] <= result["timestamp"])
    result["stock_volume_effective"] = result["stock_volume"].where(result["stock_available_at"] <= result["timestamp"])
    result["nifty_close_effective"] = [
        value if pd.notna(value) and pd.notna(available) and available <= timestamp else np.nan
        for value, available, timestamp in zip(result["nifty_close"], result["nifty_available_at"], result["timestamp"])
    ]
    result["vix_close_effective"] = [
        value if pd.notna(value) and pd.notna(available) and available <= timestamp else np.nan
        for value, available, timestamp in zip(result["vix_close"], result["vix_available_at"], result["timestamp"])
    ]
    feature_values = {name: np.full(len(result), np.nan, dtype=float) for name in FEATURE_NAMES}
    stock_close = "stock_close_effective"
    nifty_close = "nifty_close_effective"
    vix_close = "vix_close_effective"
    feature_values["STOCK_RET_5M"] = _vector_log_return(result, stock_close, 1).to_numpy(dtype=float)
    feature_values["STOCK_RV_30M"] = _vector_realized_vol(result, stock_close, 6).to_numpy(dtype=float)
    stock_ret_30 = _vector_log_return(result, stock_close, 6)
    nifty_ret_30 = _vector_log_return(result, nifty_close, 6)
    feature_values["STOCK_EXCESS_RET_30M"] = (stock_ret_30 - nifty_ret_30).to_numpy(dtype=float)
    feature_values["NIFTY_RET_5M"] = _vector_log_return(result, nifty_close, 1).to_numpy(dtype=float)
    feature_values["NIFTY_RET_30M"] = nifty_ret_30.to_numpy(dtype=float)
    feature_values["NIFTY_RET_60M"] = _vector_log_return(result, nifty_close, 12).to_numpy(dtype=float)
    feature_values["NIFTY_RV_30M"] = _vector_realized_vol(result, nifty_close, 6).to_numpy(dtype=float)
    feature_values["NIFTY_RV_60M"] = _vector_realized_vol(result, nifty_close, 12).to_numpy(dtype=float)
    vix_positive = pd.to_numeric(result[vix_close], errors="coerce").gt(0)
    feature_values["VIX_LOG_LEVEL"] = np.log(pd.to_numeric(result[vix_close], errors="coerce")).where(vix_positive).to_numpy(dtype=float)
    feature_values["VIX_CHANGE_5M"] = _vector_log_return(result, vix_close, 1).to_numpy(dtype=float)
    feature_values["VIX_CHANGE_30M"] = _vector_log_return(result, vix_close, 6).to_numpy(dtype=float)
    stock_volume = pd.to_numeric(result["stock_volume_effective"], errors="coerce")
    stock_volume_log = np.log1p(stock_volume.where(stock_volume.ge(0)))
    result = result[["timestamp", "session_date"]].copy()
    for name, values in feature_values.items():
        result[name] = values
    result["STOCK_REL_VOLUME_TOD_Z20"] = robust_z_same_tod_20d(stock_volume_log, stock_frame["timestamp"], valid=stock_volume_log.notna())
    result["VIX_LEVEL_TOD_Z20"] = robust_z_same_tod_20d(result["VIX_LOG_LEVEL"], result["timestamp"])
    result["VIX_CHANGE_TOD_Z20"] = robust_z_same_tod_20d(result["VIX_CHANGE_5M"], result["timestamp"])
    result["EXCESS_RET30_X_VIX_LEVEL_Z"] = result["STOCK_EXCESS_RET_30M"] * result["VIX_LEVEL_TOD_Z20"]
    result["STOCK_RV30_X_ABS_VIX_SHOCK_Z"] = result["STOCK_RV_30M"] * result["VIX_CHANGE_TOD_Z20"].abs()
    result["feature_eligible"] = np.isfinite(result[FEATURE_NAMES].to_numpy(dtype=float)).all(axis=1)
    result["ineligibility_reason"] = [
        "" if eligible else ";".join(f"missing_or_invalid:{name}" for name in FEATURE_NAMES if not np.isfinite(float(row[name])))
        for eligible, (_, row) in zip(result["feature_eligible"], result.iterrows())
    ]
    return result


def effective_date_guard(timestamp: pd.Series, maximum: date = date(2026, 7, 9)) -> pd.Series:
    local = _localize(timestamp)
    return local.dt.date <= maximum


__all__ = [
    "FEATURE_DEFINITIONS",
    "FEATURE_NAMES",
    "addendum_identity",
    "build_feature_table",
    "canonical_json",
    "canonicalize_start_labelled_5m",
    "effective_date_guard",
    "effective_hypothesis_hash",
    "feature_semantics_hash",
    "robust_z_same_tod_20d",
    "sha256_value",
]
