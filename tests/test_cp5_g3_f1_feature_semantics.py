from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from nse_v2.cp5_g3_f1_feature_semantics import (
    FEATURE_NAMES,
    FEATURE_DEFINITIONS,
    build_feature_table,
    canonicalize_start_labelled_5m,
    effective_date_guard,
    effective_hypothesis_hash,
    feature_semantics_hash,
    robust_z_same_tod_20d,
)


ZONE = "Asia/Kolkata"


def _synthetic_series(days: int = 22, bars: int = 13) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    rows_stock: list[dict] = []
    rows_nifty: list[dict] = []
    rows_vix: list[dict] = []
    first = pd.Timestamp("2024-01-02", tz=ZONE)
    for day_index in range(days):
        session = first + pd.Timedelta(days=day_index)
        for bar_index in range(bars):
            timestamp = session + pd.Timedelta(hours=9, minutes=20) + pd.Timedelta(minutes=5 * bar_index)
            rows_stock.append({
                "timestamp": timestamp,
                "available_at": timestamp,
                "close": 100.0 + day_index * 0.7 + bar_index * 0.2 + (day_index % 3) * bar_index * 0.01,
                "volume": 1000.0 + day_index * 17.0 + bar_index * 11.0,
            })
            rows_nifty.append({
                "timestamp": timestamp,
                "available_at": timestamp,
                "close": 20000.0 + day_index * 2.0 + bar_index * 0.6 + (day_index % 4) * bar_index * 0.02,
            })
            rows_vix.append({
                "timestamp": timestamp,
                "available_at": timestamp,
                "close": 15.0 + day_index * 0.11 + bar_index * (0.01 + (day_index % 5) * 0.001),
            })
    return pd.DataFrame(rows_stock), pd.DataFrame(rows_nifty), pd.DataFrame(rows_vix)


def test_inventory_is_exactly_sixteen_and_machine_readable() -> None:
    config = json.loads((Path(__file__).parents[1] / "config" / "cp5_g3_f1_feature_semantics_addendum_v1.json").read_text(encoding="utf-8"))
    assert len(FEATURE_DEFINITIONS) == 16
    assert len(config["features"]) == 16
    assert [item["name"] for item in config["features"]] == FEATURE_NAMES
    assert config["preservation"]["hypothesis_materially_changed"] is False
    assert config["preservation"]["numeric_gates_changed"] is False
    assert config["addendum_hash"] == feature_semantics_hash()
    assert config["effective_hypothesis_hash"] == effective_hypothesis_hash()


def test_start_labelled_bar_becomes_available_only_at_completed_timestamp() -> None:
    raw = pd.DataFrame({"timestamp": [pd.Timestamp("2024-01-02 10:00", tz=ZONE)], "close": [1.0]})
    completed = canonicalize_start_labelled_5m(raw)
    assert completed.loc[0, "raw_timestamp"] == pd.Timestamp("2024-01-02 10:00", tz=ZONE)
    assert completed.loc[0, "timestamp"] == pd.Timestamp("2024-01-02 10:05", tz=ZONE)
    assert completed.loc[0, "available_at"] == completed.loc[0, "timestamp"]


def test_robust_z_uses_exactly_twenty_prior_sessions_and_excludes_current() -> None:
    timestamps = [pd.Timestamp("2024-01-01", tz=ZONE) + pd.Timedelta(days=index) + pd.Timedelta(hours=10) for index in range(21)]
    values = pd.Series(list(range(1, 21)) + [40.0])
    result = robust_z_same_tod_20d(values, pd.Series(timestamps))
    reference = np.arange(1.0, 21.0)
    median = np.median(reference)
    scale = 1.4826 * np.median(np.abs(reference - median))
    assert np.isclose(result.iloc[-1], (40.0 - median) / scale)
    assert result.iloc[-2] != result.iloc[-1]


def test_robust_z_zero_mad_is_null() -> None:
    timestamps = [pd.Timestamp("2024-01-01", tz=ZONE) + pd.Timedelta(days=index) + pd.Timedelta(hours=10) for index in range(21)]
    result = robust_z_same_tod_20d(pd.Series([5.0] * 21), pd.Series(timestamps))
    assert result.iloc[-1] != result.iloc[-1]


def test_synthetic_feature_build_has_sixteen_features_and_no_target_or_identifier_columns() -> None:
    stock, nifty, vix = _synthetic_series()
    result = build_feature_table(stock, nifty, vix)
    assert set(FEATURE_NAMES).issubset(result.columns)
    assert len([column for column in result.columns if column in FEATURE_NAMES]) == 16
    assert not any(column.startswith("target_") for column in result.columns)
    assert "symbol" not in result.columns
    assert "security_id" not in result.columns
    assert result["feature_eligible"].any()


def test_same_session_gap_makes_return_null_and_no_overnight_return() -> None:
    stock, nifty, vix = _synthetic_series(days=1, bars=3)
    stock.loc[2, "timestamp"] = stock.loc[1, "timestamp"] + pd.Timedelta(minutes=10)
    stock.loc[2, "available_at"] = stock.loc[2, "timestamp"]
    result = build_feature_table(stock, nifty, vix)
    assert pd.isna(result.loc[2, "STOCK_RET_5M"])

    stock2, nifty2, vix2 = _synthetic_series(days=2, bars=1)
    stock2.loc[1, "timestamp"] = stock2.loc[1, "timestamp"] + pd.Timedelta(days=1)
    stock2.loc[1, "available_at"] = stock2.loc[1, "timestamp"]
    nifty2.loc[1, "timestamp"] = stock2.loc[1, "timestamp"]
    nifty2.loc[1, "available_at"] = nifty2.loc[1, "timestamp"]
    vix2.loc[1, "timestamp"] = stock2.loc[1, "timestamp"]
    vix2.loc[1, "available_at"] = vix2.loc[1, "timestamp"]
    result2 = build_feature_table(stock2, nifty2, vix2)
    assert pd.isna(result2.loc[1, "STOCK_RET_5M"])


def test_missing_or_future_external_timestamp_is_ineligible_without_fill() -> None:
    stock, nifty, vix = _synthetic_series(days=1, bars=2)
    nifty = nifty.iloc[[1]].copy()
    vix = vix.iloc[[1]].copy()
    result = build_feature_table(stock, nifty, vix)
    assert not bool(result.loc[0, "feature_eligible"])
    assert pd.isna(result.loc[0, "NIFTY_RET_5M"])
    assert pd.isna(result.loc[0, "VIX_LOG_LEVEL"])


def test_late_availability_is_not_used_at_same_timestamp() -> None:
    stock, nifty, vix = _synthetic_series(days=1, bars=2)
    nifty.loc[0, "available_at"] = nifty.loc[0, "timestamp"] + pd.Timedelta(minutes=5)
    vix.loc[0, "available_at"] = vix.loc[0, "timestamp"] + pd.Timedelta(minutes=5)
    result = build_feature_table(stock, nifty, vix)
    assert pd.isna(result.loc[0, "NIFTY_RET_5M"])
    assert pd.isna(result.loc[0, "VIX_LOG_LEVEL"])


def test_target_mutation_cannot_change_feature_output() -> None:
    stock, nifty, vix = _synthetic_series()
    first = build_feature_table(stock, nifty, vix)
    stock_with_target = stock.assign(target_30m=np.arange(len(stock), dtype=float))
    second = build_feature_table(stock_with_target, nifty, vix)
    pd.testing.assert_frame_equal(first[["timestamp", *FEATURE_NAMES]], second[["timestamp", *FEATURE_NAMES]])


def test_post_cutoff_guard_is_fail_closed() -> None:
    timestamps = pd.Series([pd.Timestamp("2026-07-09 15:15", tz=ZONE), pd.Timestamp("2026-07-10 09:20", tz=ZONE)])
    assert effective_date_guard(timestamps).tolist() == [True, False]
