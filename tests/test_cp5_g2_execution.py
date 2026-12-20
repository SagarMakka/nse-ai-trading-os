import json
import unittest
from pathlib import Path

from nse_v2.cp5_g2_execution import FEATURES, _model_specs, _run_mutation_guards


class Cp5G2ExecutionTests(unittest.TestCase):
    def test_frozen_spec_enumeration_is_exactly_four(self):
        root = Path(__file__).resolve().parents[1]
        config = json.loads((root / "config" / "cp5_g2_residual_shock_hypothesis_v1.json").read_text(encoding="utf-8"))
        specs = _model_specs(config)
        self.assertEqual(len(specs), 4)
        self.assertEqual({spec["model_family"] for spec in specs}, {"ridge_regression", "lightgbm_cpu"})
        self.assertEqual({spec["horizon"] for spec in specs}, {30, 60})
        self.assertTrue(all(spec["feature_count"] == 30 for spec in specs))

    def test_predictors_exclude_identity_and_targets(self):
        self.assertEqual(len(FEATURES), 30)
        self.assertNotIn("symbol", FEATURES)
        self.assertNotIn("security_id", FEATURES)
        self.assertNotIn("target_30", FEATURES)
        self.assertNotIn("target_60", FEATURES)

    def test_lookahead_mutations_pass(self):
        guard = _run_mutation_guards()
        self.assertEqual(guard["all"], "PASS")


if __name__ == "__main__":
    unittest.main()
