import unittest

from nse_v2.cp5_g2_metrics import (
    advancement_gates,
    balanced_long_short,
    economic_trade_count,
    max_drawdown_20,
    month_concentration,
    net_expectancy,
    positive_outer_folds,
    profit_factor_20,
    session_blocks,
    symbol_contribution,
)


UNIVERSE = ["A", "B", "C", "D"]


class Cp5G2MetricTests(unittest.TestCase):
    def test_profit_factor_edges(self):
        self.assertAlmostEqual(profit_factor_20([2.0, -1.0]), 2.0)
        self.assertEqual(profit_factor_20([1.0, 2.0]), float("inf"))
        self.assertIsNone(profit_factor_20([0.0, 0.0]))
        self.assertEqual(profit_factor_20([-1.0]), 0.0)

    def test_symbol_concentration_hhi_effective_and_negative_handling(self):
        result = symbol_contribution([3.0, -1.0, 1.0], ["A", "A", "B"], UNIVERSE)
        self.assertAlmostEqual(result["symbol_net_contribution"]["A"], 2.0)
        self.assertAlmostEqual(result["top1"], 2.0 / 3.0)
        self.assertAlmostEqual(result["top3"], 1.0)
        self.assertAlmostEqual(result["pnl_hhi"], (2.0 / 3.0) ** 2 + (1.0 / 3.0) ** 2)
        self.assertAlmostEqual(result["effective_symbol_count"], 1.8)

    def test_zero_symbol_contribution_is_undefined(self):
        result = symbol_contribution([1.0, -1.0], ["A", "A"], UNIVERSE)
        self.assertIsNone(result["top1"])
        self.assertIsNone(result["pnl_hhi"])

    def test_best_month_concentration(self):
        result = month_concentration([2.0, -1.0, 1.0], ["2025-01-02", "2025-01-03", "2025-02-01"])
        self.assertAlmostEqual(result["best_month"], 0.5)
        self.assertIsNone(month_concentration([1.0, -1.0], ["2025-01-01", "2025-01-02"])["best_month"])

    def test_balanced_long_short_pass_and_failures(self):
        passed = balanced_long_short(["LONG", "LONG", "SHORT", "SHORT", "LONG"], [1.0, 2.0, 1.0, 2.0, 1.0])
        self.assertTrue(passed["pass"])
        self.assertFalse(balanced_long_short(["LONG", "LONG"], [1.0, 2.0])["pass"])
        self.assertFalse(balanced_long_short(["LONG"] * 9 + ["SHORT"], [1.0] * 10)["pass"])
        self.assertFalse(balanced_long_short(["LONG", "LONG", "SHORT", "SHORT"], [-1.0, -2.0, 1.0, 2.0])["pass"])

    def test_simultaneous_exit_drawdown_and_zero_trade(self):
        result = max_drawdown_20([3.0, -5.0, 1.0], ["2025-01-01 10:00", "2025-01-01 10:00", "2025-01-01 11:00"])
        self.assertAlmostEqual(result, 2.0)
        self.assertIsNone(max_drawdown_20([], []))

    def test_positive_outer_fold_edges(self):
        result = positive_outer_folds([1.0, 0.0, -1.0], [1, 2, 3])
        self.assertEqual(result["positive_folds"], 1)
        self.assertFalse(result["positive_by_fold"]["2"])
        self.assertFalse(positive_outer_folds([], [], [1, 2, 3])["positive_by_fold"]["1"])

    def test_session_blocks_active_inactive_and_zero_pnl(self):
        result = session_blocks([1.0, -1.0, 0.0], ["2025-01-01", "2025-01-02", "2025-01-03"])
        self.assertEqual(result["total_active"], 3)
        self.assertEqual(result["positive"], 1)
        self.assertAlmostEqual(result["ratio"], 1.0 / 3.0)
        self.assertIsNone(session_blocks([], [])["ratio"])

    def test_trade_count_and_full_precision_gate(self):
        self.assertEqual(economic_trade_count([1.0, 2.0]), 2)
        metrics = {
            "net20": 5.0000000001,
            "net30": 0.0,
            "profit_factor": 1.15,
            "economic_trades": 300,
            "positive_outer_folds": 5,
            "symbol_contribution": {"top1": 0.35, "top3": 0.55, "pnl_hhi": 0.25, "effective_symbol_count": 4.0},
            "best_month": 0.35,
            "balanced_long_short": {"pass": True},
            "max_drawdown": 5000.0,
            "session_blocks": {"ratio": 0.60},
        }
        self.assertTrue(advancement_gates(metrics)["all"])
        metrics["net20"] = 4.9999999999
        self.assertFalse(advancement_gates(metrics)["net20"])


if __name__ == "__main__":
    unittest.main()
