"""Pre-result CP5 G3-F1 model and policy semantics.

This module is intentionally result-independent.  It defines the four allowed
model specifications, the one policy family, deterministic inner selection,
and deterministic final winner selection.  It does not load the real G3-F1
dataset, access targets, fit a model, or read the sealed holdout.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable, Mapping, Sequence

import numpy as np

from nse_v2.cp5_g3_f1_feature_semantics import FEATURE_NAMES, sha256_value


ORIGINAL_G3_F1_HYPOTHESIS_HASH = "b1a2c334c599c700f2031d07bc8646846d01e0415140bb77b0d4880b975c43da"
G3_F1_EFFECTIVE_HYPOTHESIS_HASH = "c9d8caf2a9b7b16910515cd086b8d0869d0e21cd913d5b6c9f256ca2b4a7115f"
G3_F1_FEATURE_SEMANTICS_ADDENDUM_HASH = "f1015f0e472168ec8fc5d2bc4cd751f4ef0fc1031650954507b2ec938933cb8e"
G3_F1_FEATURE_DATASET_HASH = "fc072f1c063b04751389b3b42c508865dcc4dc427e1ce401eb5ea3de0a855b71"
G3_F1_ADVANCEMENT_CRITERIA_HASH = "424f40cc9b82245ba0702f1b2ef7ab44458fcf4f309bf8a4c2469f551b37c3a3"

GLOBAL_RANDOM_SEED = 20261011
POLICY_ID = "SYMMETRIC_PREDICTED_RETURN_THRESHOLD_V1"
POLICY_THRESHOLD_BPS_CANDIDATES = (0, 5, 10, 20, 30)
POLICY_SPECIFICATION_COUNT = 1
INNER_MIN_TRADES_PER_FOLD = 10
INNER_MIN_TOTAL_TRADES = 60
MAX_MODEL_SPECIFICATIONS = 4
MAX_POLICY_SPECIFICATIONS = 1
PRIMARY_COST_BPS = 20
ROBUSTNESS_COST_BPS = 30

RIDGE_ALPHA_CANDIDATES = (100.0, 1000.0, 10000.0)
RIDGE_CANDIDATE_IDS = ("RIDGE_A100", "RIDGE_A1000", "RIDGE_A10000")

_LGBM_COMMON = {
    "boosting_type": "gbdt",
    "objective": "regression",
    "verbosity": -1,
    "subsample": 1.0,
    "subsample_freq": 0,
    "colsample_bytree": 1.0,
    "max_bin": 255,
    "n_jobs": 4,
    "deterministic": True,
    "force_col_wise": True,
    "random_state": GLOBAL_RANDOM_SEED,
    "bagging_seed": GLOBAL_RANDOM_SEED,
    "feature_fraction_seed": GLOBAL_RANDOM_SEED,
    "data_random_seed": GLOBAL_RANDOM_SEED,
}
_LGBM_CANDIDATES = {
    "LGBM_A": {"n_estimators": 300, "learning_rate": 0.03, "num_leaves": 15, "max_depth": 5, "min_child_samples": 1000, "min_split_gain": 0.0, "reg_alpha": 0.0, "reg_lambda": 5.0},
    "LGBM_B": {"n_estimators": 400, "learning_rate": 0.03, "num_leaves": 31, "max_depth": 6, "min_child_samples": 500, "min_split_gain": 0.0, "reg_alpha": 0.0, "reg_lambda": 5.0},
    "LGBM_C": {"n_estimators": 500, "learning_rate": 0.02, "num_leaves": 31, "max_depth": 6, "min_child_samples": 1000, "min_split_gain": 0.0, "reg_alpha": 1.0, "reg_lambda": 10.0},
}
LGBM_CANDIDATE_IDS = tuple(_LGBM_CANDIDATES)


@dataclass(frozen=True)
class ModelSpecification:
    spec_id: str
    model_family: str
    target: str
    horizon_minutes: int
    feature_count: int = 16


MODEL_SPECIFICATIONS = (
    ModelSpecification("ridge_regression_30m", "Ridge regression", "target_30m_raw_return", 30),
    ModelSpecification("ridge_regression_60m", "Ridge regression", "target_60m_raw_return", 60),
    ModelSpecification("lightgbm_regression_30m", "LightGBM regression", "target_30m_raw_return", 30),
    ModelSpecification("lightgbm_regression_60m", "LightGBM regression", "target_60m_raw_return", 60),
)


def model_specifications() -> tuple[ModelSpecification, ...]:
    """Return the exact four conceptual specifications in fixed order."""
    if len(MODEL_SPECIFICATIONS) != MAX_MODEL_SPECIFICATIONS:
        raise AssertionError("model specification budget changed")
    if any(spec.feature_count != len(FEATURE_NAMES) for spec in MODEL_SPECIFICATIONS):
        raise AssertionError("feature count changed")
    return MODEL_SPECIFICATIONS


def ridge_candidate_parameters(candidate_id: str) -> dict[str, Any]:
    if candidate_id not in RIDGE_CANDIDATE_IDS:
        raise ValueError(f"unknown Ridge candidate: {candidate_id}")
    alpha = dict(zip(RIDGE_CANDIDATE_IDS, RIDGE_ALPHA_CANDIDATES))[candidate_id]
    return {"alpha": alpha, "fit_intercept": True, "solver": "auto"}


def lightgbm_candidate_parameters(candidate_id: str) -> dict[str, Any]:
    if candidate_id not in LGBM_CANDIDATE_IDS:
        raise ValueError(f"unknown LightGBM candidate: {candidate_id}")
    return {**_LGBM_COMMON, **_LGBM_CANDIDATES[candidate_id]}


def canonical_training_order(frame: Any, *, timestamp_column: str = "timestamp", symbol_column: str = "symbol") -> Any:
    """Sort training rows without shuffling or using validation information."""
    missing = {timestamp_column, symbol_column} - set(frame.columns)
    if missing:
        raise ValueError(f"missing training-order columns: {sorted(missing)}")
    return frame.sort_values([timestamp_column, symbol_column], kind="mergesort").reset_index(drop=True)


def fit_ridge_training_only(X_train: Any, y_train: Any, *, candidate_id: str) -> Any:
    """Fit a Ridge pipeline; callers must pass training rows only."""
    from sklearn.linear_model import Ridge
    from sklearn.pipeline import Pipeline
    from sklearn.preprocessing import StandardScaler

    params = ridge_candidate_parameters(candidate_id)
    return Pipeline([
        ("scaler", StandardScaler(with_mean=True, with_std=True)),
        ("model", Ridge(**params)),
    ]).fit(X_train, y_train)


def make_lightgbm_regressor(candidate_id: str) -> Any:
    """Construct, but do not fit, the frozen LightGBM candidate."""
    try:
        from lightgbm import LGBMRegressor
    except ImportError as exc:
        raise RuntimeError("LightGBM is required only when executing the frozen experiment") from exc
    return LGBMRegressor(**lightgbm_candidate_parameters(candidate_id))


def policy_direction(predictions: Iterable[float], threshold_bps: int) -> np.ndarray:
    """Apply the one symmetric predicted-return threshold policy."""
    if threshold_bps not in POLICY_THRESHOLD_BPS_CANDIDATES:
        raise ValueError(f"threshold is not frozen: {threshold_bps}")
    values = np.asarray(list(predictions), dtype=float)
    if not np.isfinite(values).all():
        raise ValueError("policy predictions must be finite")
    threshold = threshold_bps / 10_000.0
    result = np.full(values.shape, "ABSTAIN", dtype="U8")
    if threshold == 0.0:
        result[values > 0.0] = "LONG"
        result[values < 0.0] = "SHORT"
    else:
        result[values >= threshold] = "LONG"
        result[values <= -threshold] = "SHORT"
    return result


def suppress_overlapping_signals(signals: Any, *, horizon_minutes: int) -> Any:
    """Keep one active signal per symbol/horizon; suppress flips and pyramids."""
    required = {"symbol", "timestamp", "direction"}
    missing = required - set(signals.columns)
    if missing or horizon_minutes <= 0:
        raise ValueError(f"invalid signal frame or horizon: {sorted(missing)}")
    result = signals.copy()
    result["economic_trade"] = False
    active_until: dict[str, Any] = {}
    for index, row in result.sort_values(["timestamp", "symbol"], kind="mergesort").iterrows():
        direction = str(row["direction"])
        if direction == "ABSTAIN":
            continue
        symbol = str(row["symbol"])
        timestamp = row["timestamp"]
        if symbol in active_until and timestamp < active_until[symbol]:
            continue
        result.at[index, "economic_trade"] = True
        active_until[symbol] = timestamp + np.timedelta64(horizon_minutes, "m")
    return result


def inner_candidate_admissible(fold_trade_counts: Sequence[int], total_trades: int) -> bool:
    return len(fold_trade_counts) == 3 and all(count >= INNER_MIN_TRADES_PER_FOLD for count in fold_trade_counts) and total_trades >= INNER_MIN_TOTAL_TRADES


def inner_selection_key(candidate: Mapping[str, Any]) -> tuple[float, float, float, int, int]:
    counts = tuple(int(value) for value in candidate["fold_trade_counts"])
    total = int(candidate["total_trades"])
    if not inner_candidate_admissible(counts, total):
        raise ValueError("candidate is not admissible")
    expectancies = tuple(float(value) for value in candidate["fold_expectancies"])
    pooled = float(candidate["pooled_expectancy"])
    return (-float(np.median(expectancies)), -min(expectancies), -pooled, -total, int(candidate["candidate_order"]))


def select_inner_candidate(candidates: Sequence[Mapping[str, Any]]) -> Mapping[str, Any] | None:
    admissible = [candidate for candidate in candidates if inner_candidate_admissible(candidate["fold_trade_counts"], candidate["total_trades"])]
    return min(admissible, key=inner_selection_key) if admissible else None


def select_final_winner(candidates: Sequence[Mapping[str, Any]]) -> Mapping[str, Any] | None:
    passing = [candidate for candidate in candidates if candidate.get("all_gates_pass") is True]
    if not passing:
        return None
    return min(passing, key=lambda candidate: (
        -float(candidate["net20_expectancy"]),
        -float(candidate["net30_expectancy"]),
        -int(candidate["positive_outer_folds"]),
        float(candidate["top1_symbol_concentration"]),
        float(candidate["max_drawdown_20_bps"]),
        int(candidate["specification_order"]),
    ))


def experiment_identity_inputs(addendum_hash: str) -> dict[str, str]:
    return {
        "effective_hypothesis_hash": G3_F1_EFFECTIVE_HYPOTHESIS_HASH,
        "feature_dataset_hash": G3_F1_FEATURE_DATASET_HASH,
        "advancement_criteria_hash": G3_F1_ADVANCEMENT_CRITERIA_HASH,
        "model_policy_addendum_hash": addendum_hash,
    }


def model_policy_identity(addendum_hash: str) -> dict[str, Any]:
    """Return the canonical pre-result identity payload for this addendum."""
    return {
        "schema_version": "cp5-g3-f1-model-policy-addendum-v1",
        "scope": "pre_result_model_policy_semantics_only",
        "original_g3_f1_hypothesis_hash": ORIGINAL_G3_F1_HYPOTHESIS_HASH,
        "g3_f1_effective_hypothesis_hash": G3_F1_EFFECTIVE_HYPOTHESIS_HASH,
        "g3_f1_feature_semantics_addendum_hash": G3_F1_FEATURE_SEMANTICS_ADDENDUM_HASH,
        "g3_f1_feature_dataset_hash": G3_F1_FEATURE_DATASET_HASH,
        "g3_f1_advancement_criteria_hash": G3_F1_ADVANCEMENT_CRITERIA_HASH,
        "model_policy_addendum_hash": addendum_hash,
        "model_specification_count": len(MODEL_SPECIFICATIONS),
        "policy_specification_count": POLICY_SPECIFICATION_COUNT,
        "feature_names": list(FEATURE_NAMES),
        "horizons_minutes": [30, 60],
        "primary_cost_bps": PRIMARY_COST_BPS,
        "robustness_cost_bps": ROBUSTNESS_COST_BPS,
        "sealed_policy": "SEALED_LOCKED; unseal_count=0; no economic access",
    }


def effective_experiment_hash(addendum_hash: str) -> str:
    """Hash the immutable inputs that identify the eventual experiment."""
    return sha256_value(experiment_identity_inputs(addendum_hash))


__all__ = [
    "GLOBAL_RANDOM_SEED", "POLICY_ID", "POLICY_THRESHOLD_BPS_CANDIDATES", "POLICY_SPECIFICATION_COUNT",
    "PRIMARY_COST_BPS", "ROBUSTNESS_COST_BPS",
    "INNER_MIN_TRADES_PER_FOLD", "INNER_MIN_TOTAL_TRADES", "RIDGE_ALPHA_CANDIDATES", "RIDGE_CANDIDATE_IDS",
    "LGBM_CANDIDATE_IDS", "MODEL_SPECIFICATIONS", "ModelSpecification", "model_specifications",
    "ridge_candidate_parameters", "lightgbm_candidate_parameters", "canonical_training_order",
    "fit_ridge_training_only", "make_lightgbm_regressor", "policy_direction", "suppress_overlapping_signals",
    "inner_candidate_admissible", "inner_selection_key", "select_inner_candidate", "select_final_winner",
    "experiment_identity_inputs", "model_policy_identity", "effective_experiment_hash",
]
