import unittest
from datetime import date, datetime, timedelta
import json
from pathlib import Path

import numpy as np
import pandas as pd

from nse_v2.cp5_research_foundation import (
    COMMON_CANONICAL_END,
    COMMON_CANONICAL_START,
    FEATURE_COLUMNS,
    HORIZON_MINUTES,
    TARGET_COLUMNS,
    add_cross_sectional_features,
    aggregate_5m,
    assert_pre_cutoff_path,
    build_symbol_bars_and_targets,
    fold_specs,
    foundation_identity,
    latest_eligible_decision_time,
    sha256_value,
)
from nse_v2.cp5_sealed import SEALED_ROOT_V2


def minute_frame(symbol="TEST", count=360, *, drop_minutes=()):
    start = pd.Timestamp("2026-07-01 09:16:00", tz="Asia/Kolkata")
    rows = []
    for index in range(count):
        if index in set(drop_minutes):
            continue
        stamp = start + pd.Timedelta(minutes=index)
        value = 100.0 + index * 0.01
        rows.append({
            "symbol": symbol,
            "security_id": "1",
            "timestamp": stamp,
            "open": value,
            "high": value + 0.2,
            "low": value - 0.2,
            "close": value + 0.1,
            "volume": 1000.0 + index,
        })
    return pd.DataFrame(rows)


class CP5ResearchFoundationTests(unittest.TestCase):
    def test_5m_aggregation_requires_five_contiguous_inputs(self):
        complete = aggregate_5m(minute_frame(count=10))
        self.assertEqual(len(complete), 2)
        self.assertEqual(complete.iloc[0]["timestamp"].time().isoformat(), "09:20:00")
        incomplete = aggregate_5m(minute_frame(count=10, drop_minutes=(2,)))
        self.assertEqual(len(incomplete), 1)
        self.assertEqual(incomplete.iloc[0]["timestamp"].time().isoformat(), "09:25:00")

    def test_session_window_is_common_and_cas_auction_is_not_input(self):
        frame = minute_frame(count=360)
        frame = pd.concat([frame, minute_frame(count=1).assign(timestamp=pd.Timestamp("2026-07-01 15:16:00", tz="Asia/Kolkata"))], ignore_index=True)
        bars = aggregate_5m(frame)
        self.assertEqual(len(bars), 72)
        self.assertEqual(bars.iloc[0]["timestamp"].time(), datetime.strptime("09:20", "%H:%M").time())
        self.assertEqual(bars.iloc[-1]["timestamp"].time(), COMMON_CANONICAL_END)
        self.assertEqual(COMMON_CANONICAL_START.isoformat(), "09:16:00")

    def test_each_target_horizon_has_frozen_latest_decision_time(self):
        expected = {5: "15:10:00", 15: "15:00:00", 30: "14:45:00", 60: "14:15:00"}
        for horizon in HORIZON_MINUTES:
            self.assertEqual(latest_eligible_decision_time(horizon).isoformat(), expected[horizon])

    def test_future_mutation_changes_target_not_earlier_features(self):
        source = minute_frame()
        features_a, targets_a = build_symbol_bars_and_targets(source)
        decision = pd.Timestamp("2026-07-01 12:00:00", tz="Asia/Kolkata")
        changed = source.copy()
        changed.loc[changed["timestamp"] > decision, "close"] += 50.0
        changed.loc[changed["timestamp"] > decision, "high"] += 50.0
        changed.loc[changed["timestamp"] > decision, "open"] += 50.0
        features_b, targets_b = build_symbol_bars_and_targets(changed)
        comparable_features = [column for column in FEATURE_COLUMNS if column in features_a.columns]
        row_a = features_a.loc[features_a["timestamp"] == decision, comparable_features].iloc[0]
        row_b = features_b.loc[features_b["timestamp"] == decision, comparable_features].iloc[0]
        pd.testing.assert_series_equal(row_a, row_b, check_names=False)
        target_a = targets_a.loc[targets_a["timestamp"] == decision, "target_60m_raw_return"].iloc[0]
        target_b = targets_b.loc[targets_b["timestamp"] == decision, "target_60m_raw_return"].iloc[0]
        self.assertNotEqual(float(target_a), float(target_b))

    def test_cross_sectional_features_are_point_in_time(self):
        rows = []
        base = pd.Timestamp("2026-07-01 09:20:00", tz="Asia/Kolkata")
        for symbol_index in range(15):
            for stamp in (base, base + pd.Timedelta(minutes=5)):
                rows.append({
                    "symbol": f"S{symbol_index:02d}",
                    "timestamp": stamp,
                    "ret_5m_lag1": float(symbol_index) / 100,
                    "momentum_15m": float(symbol_index) / 100,
                    "momentum_30m": float(symbol_index) / 100,
                    "momentum_60m": float(symbol_index) / 100,
                    "realized_vol_15m": float(symbol_index + 1) / 100,
                })
        first = pd.DataFrame(rows)
        first_result = add_cross_sectional_features(first)
        mutated = first.copy()
        later = mutated["timestamp"] > base
        mutated.loc[later, "ret_5m_lag1"] += 1000
        second_result = add_cross_sectional_features(mutated)
        cols = ["xs_return_5m_rank", "universe_mean_return_5m", "universe_dispersion_return_5m"]
        pd.testing.assert_frame_equal(
            first_result.loc[first_result["timestamp"] == base, cols].reset_index(drop=True),
            second_result.loc[second_result["timestamp"] == base, cols].reset_index(drop=True),
        )

    def test_target_columns_are_separate_from_features(self):
        self.assertTrue(set(FEATURE_COLUMNS).isdisjoint(TARGET_COLUMNS))
        self.assertEqual(len(TARGET_COLUMNS), 16)

    def test_frozen_dataset_identity_recomputes(self):
        repo = Path(__file__).resolve().parents[1]
        config = json.loads((repo / "config" / "cp5_research_foundation_v1.json").read_text(encoding="utf-8"))
        folds = json.loads((repo / "reports" / "cp5-walk-forward-folds.json").read_text(encoding="utf-8"))["folds"]
        manifest = json.loads((repo / "reports" / "cp5-research-foundation-manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(sha256_value(foundation_identity(config, folds)), manifest["cp5_research_foundation_hash"])

    def test_walk_forward_folds_are_chronological_and_deterministic(self):
        dates = [date(2021, 10, 8) + timedelta(days=index) for index in range(900)]
        first = fold_specs(dates)
        second = fold_specs(dates)
        self.assertEqual(first, second)
        self.assertGreaterEqual(len(first), 5)
        for fold in first:
            self.assertLess(fold["train_date_to"], fold["valid_date_from"])
            self.assertEqual(fold["max_target_horizon_minutes"], 60)

    def test_sealed_path_is_rejected(self):
        with self.assertRaises(RuntimeError):
            assert_pre_cutoff_path(SEALED_ROOT_V2 / "raw")


if __name__ == "__main__":
    unittest.main()
