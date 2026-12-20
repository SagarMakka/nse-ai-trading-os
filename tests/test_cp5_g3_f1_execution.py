"""Synthetic-only checks for frozen G3-F1 execution mechanics."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from nse_v2.cp5_g3_f1_execution import _assert_local_path, _economic_trades, _metrics


def test_synthetic_economic_trade_policy_is_symmetric_and_non_overlapping() -> None:
    assign = pd.DataFrame({
        "dataset_row_id": [0, 1, 2, 3],
        "symbol": ["AAA", "AAA", "AAA", "BBB"],
        "timestamp": pd.to_datetime([
            "2024-01-02 10:00", "2024-01-02 10:10", "2024-01-02 10:30", "2024-01-02 10:05",
        ]).tz_localize("Asia/Kolkata"),
    })
    target = np.asarray([0.002, -0.004, 0.003, -0.001], dtype=float)
    assign.attrs["threshold_bps"] = 5
    trades = _economic_trades(assign, np.asarray([0.001, -0.001, 0.001, -0.001]), target, 30, 1)
    assert trades["symbol"].tolist() == ["AAA", "BBB", "AAA"]
    assert trades["direction"].tolist() == ["LONG", "SHORT", "LONG"]
    assert trades["net20"].tolist() == [0.002 * 10000 - 20, 0.001 * 10000 - 20, 0.003 * 10000 - 20]


def test_synthetic_metrics_and_gate_shape_is_deterministic() -> None:
    trades = pd.DataFrame({
        "symbol": ["AAA", "BBB", "AAA", "BBB"],
        "timestamp": pd.to_datetime([
            "2024-01-02 10:00", "2024-01-02 10:05", "2024-02-02 10:00", "2024-02-02 10:05",
        ]).tz_localize("Asia/Kolkata"),
        "direction": ["LONG", "SHORT", "LONG", "SHORT"],
        "net20": [10.0, 12.0, 8.0, 9.0],
        "net30": [0.0, 2.0, -2.0, -1.0],
        "exit_timestamp": pd.to_datetime([
            "2024-01-02 10:30", "2024-01-02 10:35", "2024-02-02 10:30", "2024-02-02 10:35",
        ]).tz_localize("Asia/Kolkata"),
        "fold_id": [1, 1, 2, 2],
    })
    first = _metrics(trades, ["AAA", "BBB"])
    second = _metrics(trades, ["AAA", "BBB"])
    assert first == second
    assert first["economic_trades"] == 4
    assert first["long_trades"] == 2
    assert first["short_trades"] == 2
    assert set(first["gates"]) == {
        "net20", "net30", "profit_factor", "economic_trades", "positive_outer_folds",
        "top1", "top3", "pnl_hhi", "effective_symbols", "best_month",
        "balanced_long_short", "max_drawdown", "positive_session_blocks", "all",
    }


def test_execution_rejects_sealed_paths() -> None:
    with pytest.raises(RuntimeError):
        _assert_local_path(__import__("pathlib").Path(r"C:\NSE2-CP5\sealed\holdout_v1\raw"))
