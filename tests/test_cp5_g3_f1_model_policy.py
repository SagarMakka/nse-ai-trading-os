"""Synthetic-only tests for the CP5 G3-F1 model/policy addendum."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

from nse_v2.cp5_g3_f1_feature_semantics import FEATURE_NAMES
from nse_v2.cp5_g3_f1_model_policy import (
    GLOBAL_RANDOM_SEED,
    LGBM_CANDIDATE_IDS,
    POLICY_ID,
    POLICY_THRESHOLD_BPS_CANDIDATES,
    RIDGE_ALPHA_CANDIDATES,
    canonical_training_order,
    effective_experiment_hash,
    experiment_identity_inputs,
    fit_ridge_training_only,
    inner_candidate_admissible,
    inner_selection_key,
    lightgbm_candidate_parameters,
    model_specifications,
    policy_direction,
    select_final_winner,
    select_inner_candidate,
    suppress_overlapping_signals,
)


REPO = Path(__file__).resolve().parents[1]
CONFIG = REPO / "config" / "cp5_g3_f1_model_policy_addendum_v1.json"


def test_exact_four_specs_and_frozen_candidate_spaces() -> None:
    config = json.loads(CONFIG.read_text(encoding="utf-8"))
    specs = model_specifications()
    assert len(specs) == 4
    assert [spec.spec_id for spec in specs] == [
        "ridge_regression_30m",
        "ridge_regression_60m",
        "lightgbm_regression_30m",
        "lightgbm_regression_60m",
    ]
    assert all(spec.feature_count == 16 for spec in specs)
    assert all(config_spec["feature_count"] == 16 for config_spec in config["model_specifications"])
    assert config["feature_names"] == FEATURE_NAMES
    assert RIDGE_ALPHA_CANDIDATES == (100.0, 1000.0, 10000.0)
    assert LGBM_CANDIDATE_IDS == ("LGBM_A", "LGBM_B", "LGBM_C")
    assert config["budgets"]["model_specifications_max"] == 4
    assert config["budgets"]["policy_specifications_max"] == 1


def test_ridge_scaler_is_fit_on_training_partition_only() -> None:
    x_train = np.asarray([[1.0, 10.0], [2.0, 20.0], [3.0, 30.0]])
    y_train = np.asarray([0.1, 0.2, 0.3])
    fitted = fit_ridge_training_only(x_train, y_train, candidate_id="RIDGE_A100")
    scaler = fitted.named_steps["scaler"]
    assert np.allclose(scaler.mean_, [2.0, 20.0])
    assert np.allclose(scaler.var_, [2.0 / 3.0, 200.0 / 3.0])
    assert fitted.named_steps["model"].alpha == 100.0


def test_lightgbm_candidates_and_seed_policy_are_exact() -> None:
    config = json.loads(CONFIG.read_text(encoding="utf-8"))
    assert GLOBAL_RANDOM_SEED == 20261011
    assert config["random_seed_policy"]["global_random_seed"] == GLOBAL_RANDOM_SEED
    assert config["random_seed_policy"]["shuffle_training_rows"] is False
    candidate = lightgbm_candidate_parameters("LGBM_C")
    assert candidate["n_estimators"] == 500
    assert candidate["learning_rate"] == 0.02
    assert candidate["min_child_samples"] == 1000
    assert candidate["reg_alpha"] == 1.0
    assert candidate["reg_lambda"] == 10.0
    assert candidate["random_state"] == GLOBAL_RANDOM_SEED
    assert candidate["bagging_seed"] == GLOBAL_RANDOM_SEED
    assert candidate["feature_fraction_seed"] == GLOBAL_RANDOM_SEED
    assert candidate["data_random_seed"] == GLOBAL_RANDOM_SEED


def test_training_row_order_is_timestamp_then_symbol_without_shuffle() -> None:
    frame = pd.DataFrame({
        "timestamp": pd.to_datetime(["2024-01-02", "2024-01-01", "2024-01-01"]),
        "symbol": ["BBB", "CCC", "AAA"],
        "x": [1, 2, 3],
    })
    ordered = canonical_training_order(frame)
    assert ordered[["timestamp", "symbol"]].to_records(index=False).tolist() == [
        (pd.Timestamp("2024-01-01"), "AAA"),
        (pd.Timestamp("2024-01-01"), "CCC"),
        (pd.Timestamp("2024-01-02"), "BBB"),
    ]


def test_policy_boundaries_and_exact_zero_abstention() -> None:
    assert POLICY_ID == "SYMMETRIC_PREDICTED_RETURN_THRESHOLD_V1"
    assert POLICY_THRESHOLD_BPS_CANDIDATES == (0, 5, 10, 20, 30)
    predictions = [-0.001, -0.0005, -0.00049, 0.0, 0.00049, 0.0005, 0.001]
    assert policy_direction(predictions, 5).tolist() == ["SHORT", "SHORT", "ABSTAIN", "ABSTAIN", "ABSTAIN", "LONG", "LONG"]
    assert policy_direction(predictions, 0).tolist() == ["SHORT", "SHORT", "SHORT", "ABSTAIN", "LONG", "LONG", "LONG"]


def test_policy_suppresses_overlap_opposite_signals_and_pyramids() -> None:
    signals = pd.DataFrame({
        "symbol": ["AAA", "AAA", "AAA", "AAA", "BBB"],
        "timestamp": pd.to_datetime([
            "2024-01-01 10:00", "2024-01-01 10:10", "2024-01-01 10:30",
            "2024-01-01 10:31", "2024-01-01 10:05",
        ]),
        "direction": ["LONG", "SHORT", "SHORT", "LONG", "LONG"],
    })
    result = suppress_overlapping_signals(signals, horizon_minutes=30)
    selected = result.sort_values(["timestamp", "symbol"], kind="mergesort")["economic_trade"].tolist()
    assert selected == [True, True, False, True, False]


def test_inner_admissibility_and_lexicographic_selection() -> None:
    assert inner_candidate_admissible([10, 10, 10], 60) is True
    assert inner_candidate_admissible([9, 30, 30], 69) is False
    assert inner_candidate_admissible([10, 10, 10], 59) is False
    candidate_a = {
        "candidate_order": 1,
        "fold_trade_counts": [20, 20, 20],
        "fold_expectancies": [1.0, 2.0, 3.0],
        "pooled_expectancy": 2.0,
        "total_trades": 60,
    }
    candidate_b = {
        "candidate_order": 2,
        "fold_trade_counts": [20, 20, 20],
        "fold_expectancies": [1.0, 2.0, 4.0],
        "pooled_expectancy": 2.2,
        "total_trades": 60,
    }
    assert inner_selection_key(candidate_b) < inner_selection_key(candidate_a)
    assert select_inner_candidate([candidate_a, candidate_b]) is candidate_b
    assert select_inner_candidate([{
        "candidate_order": 1,
        "fold_trade_counts": [9, 30, 30],
        "fold_expectancies": [100.0, 100.0, 100.0],
        "pooled_expectancy": 100.0,
        "total_trades": 69,
    }]) is None


def test_inner_tie_uses_fixed_candidate_order_and_ignores_net30() -> None:
    base = {
        "fold_trade_counts": [20, 20, 20],
        "fold_expectancies": [1.0, 2.0, 3.0],
        "pooled_expectancy": 2.0,
        "total_trades": 60,
    }
    first = {**base, "candidate_order": 1, "net30": -999.0}
    second = {**base, "candidate_order": 2, "net30": 999.0}
    assert select_inner_candidate([second, first]) is first


def test_final_winner_is_deterministic_and_uses_passing_candidates_only() -> None:
    failing = {
        "all_gates_pass": False,
        "net20_expectancy": 999.0,
        "specification_order": 1,
    }
    first = {
        "all_gates_pass": True,
        "net20_expectancy": 5.0,
        "net30_expectancy": 1.0,
        "positive_outer_folds": 5,
        "top1_symbol_concentration": 0.20,
        "max_drawdown_20_bps": 10.0,
        "specification_order": 1,
    }
    second = {**first, "net20_expectancy": 5.0, "specification_order": 2}
    assert select_final_winner([failing, second, first]) is first
    assert select_final_winner([failing]) is None


def test_identity_is_based_on_frozen_inputs_and_not_real_results() -> None:
    addendum_hash = "a" * 64
    identity = experiment_identity_inputs(addendum_hash)
    assert identity["model_policy_addendum_hash"] == addendum_hash
    assert set(identity) == {
        "effective_hypothesis_hash",
        "feature_dataset_hash",
        "advancement_criteria_hash",
        "model_policy_addendum_hash",
    }
    assert effective_experiment_hash(addendum_hash) == effective_experiment_hash(addendum_hash)


def test_committed_identity_manifest_matches_canonical_config() -> None:
    config = json.loads(CONFIG.read_text(encoding="utf-8"))
    manifest = json.loads((REPO / "reports" / "cp5-g3-f1-model-policy-manifest.json").read_text(encoding="utf-8"))
    import hashlib

    canonical = json.dumps(config, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
    addendum_hash = hashlib.sha256(canonical).hexdigest()
    assert manifest["cp5_g3_f1_model_policy_addendum_hash"] == addendum_hash
    assert manifest["cp5_g3_f1_effective_experiment_hash"] == effective_experiment_hash(addendum_hash)
    assert manifest["model_specification_count"] == 4
    assert manifest["policy_specification_count"] == 1
    assert manifest["real_model_fitted"] is False
    assert manifest["economic_results_generated"] is False
    assert manifest["sealed_final_state"] == "SEALED_LOCKED"
