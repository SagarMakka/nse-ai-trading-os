import unittest

import numpy as np

from nse_v2.cp5_model_research import _base_economic_metrics, _policy_indices


class Cp5ModelResearchTests(unittest.TestCase):
    def test_zero_policy_has_no_trades(self):
        timestamps = np.array(["2025-01-01T09:20:00", "2025-01-01T09:25:00"], dtype="datetime64[ns]")
        symbols = np.array(["AAA", "AAA"])
        selected = _policy_indices(np.zeros(2), timestamps, symbols, 15, 0.0)
        self.assertEqual(len(selected), 0)

    def test_non_overlap_skips_inside_horizon(self):
        timestamps = np.array(["2025-01-01T09:20:00", "2025-01-01T09:25:00", "2025-01-01T09:40:00"], dtype="datetime64[ns]")
        symbols = np.array(["AAA", "AAA", "AAA"])
        selected = _policy_indices(np.array([0.01, 0.02, 0.03]), timestamps, symbols, 15, 0.0)
        self.assertEqual(selected.tolist(), [0, 2])

    def test_empty_economic_metrics_are_explicit(self):
        metrics = _base_economic_metrics(np.array([]), np.array([]), 10)
        self.assertEqual(metrics["trade_count"], 0)
        self.assertEqual(metrics["no_trade_rate"], 1.0)
        self.assertIsNone(metrics["net_expectancy_bps"])


if __name__ == "__main__":
    unittest.main()
