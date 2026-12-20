"""Diagnostic-only ablations and validation permutation importance for CP5."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from nse_v2.cp5_model_research import _fit_task, _load_inputs


def _masks(data: dict, definition: dict, horizon: int):
    base = data["eligibility"]["feature_eligible"] & data["eligibility"][f"target_{horizon}m_eligible"]
    train_dates = (data["session_dates"] >= np.datetime64(definition["train_date_from"]).astype(object)) & (data["session_dates"] <= np.datetime64(definition["train_date_to"]).astype(object))
    valid_dates = (data["session_dates"] >= np.datetime64(definition["valid_date_from"]).astype(object)) & (data["session_dates"] <= np.datetime64(definition["valid_date_to"]).astype(object))
    return np.flatnonzero(base & train_dates), np.flatnonzero(base & valid_dates)


def _permutation_importance(data: dict, plan: dict, folds: list[dict], feature_names: list[str], seed: int) -> list[dict]:
    from lightgbm import LGBMRegressor

    feature_indices = [data["feature_names"].index(name) for name in feature_names]
    deltas = {name: [] for name in feature_names}
    y = data["targets"]["target_5m_raw_return"]
    for definition in folds:
        train_idx, valid_idx = _masks(data, definition, 5)
        config = plan["candidates"]["nonlinear"]["configs"][0]
        params = {key: value for key, value in config.items() if key in {"n_estimators", "learning_rate", "num_leaves", "max_depth", "min_child_samples", "subsample", "subsample_freq", "colsample_bytree", "reg_lambda", "reg_alpha"}}
        model = LGBMRegressor(objective="regression", random_state=seed, n_jobs=int(plan["resource_contract"]["fit_cpu_threads"]), verbosity=-1, deterministic=True, force_col_wise=True, **params)
        model.fit(data["X"][train_idx], y[train_idx])
        valid_x = data["X"][valid_idx]
        baseline = model.predict(valid_x)
        baseline_mse = float(np.mean((baseline - y[valid_idx]) ** 2))
        for name, index in zip(feature_names, feature_indices):
            mutated = valid_x.copy()
            permutation = np.random.default_rng(seed + int(definition["fold_id"]) * 1000 + index).permutation(len(mutated))
            mutated[:, index] = mutated[permutation, index]
            permuted = model.predict(mutated)
            deltas[name].append(float(np.mean((permuted - y[valid_idx]) ** 2) - baseline_mse))
    return [{"feature": name, "mean_delta_mse": float(np.mean(values)), "fold_delta_mse": values} for name, values in deltas.items()]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--plan", type=Path, default=Path(r"C:\NSE2-CP5\repo\config\cp5_model_research_plan_v1.json"))
    parser.add_argument("--output", type=Path, default=Path(r"C:\NSE2-CP5\data\processed\cp5_model_research_v1\cp5-original-diagnostic-ablations.json"))
    args = parser.parse_args()
    plan = json.loads(args.plan.read_text(encoding="utf-8"))
    data = _load_inputs(Path(plan["foundation"]["foundation_root"]))
    folds = json.loads((args.plan.parents[1] / "reports" / "cp5-walk-forward-folds.json").read_text(encoding="utf-8"))["folds"]
    seed = int(plan["resource_contract"]["random_seed"])
    base_candidate = {"candidate_id": "lgbm_compact_a__raw_return__5m", "family": "lightgbm_cpu", **plan["candidates"]["nonlinear"]["configs"][0]}
    families = {
        "top_single_close_location": ["close_location"],
        "top_range_wick_family": ["range_frac", "body_frac", "upper_wick_frac", "lower_wick_frac", "close_location"],
        "session_context_family": ["session_bar_fraction", "minutes_since_open", "opening_range_high_distance", "opening_range_low_distance", "gap_from_prior_session"],
        "cross_sectional_family": ["xs_return_5m_rank", "xs_return_15m_rank", "xs_return_30m_rank", "xs_return_60m_rank", "universe_mean_return_5m", "universe_dispersion_return_5m", "universe_breadth_positive_5m", "universe_breadth_negative_5m", "symbol_relative_return_15m", "symbol_relative_volatility_15m", "universe_common_factor_return_15m", "cross_section_symbol_count"],
    }
    ablations = {}
    for name, removed in families.items():
        keep = [i for i, feature in enumerate(data["feature_names"]) if feature not in removed]
        mutated = dict(data)
        mutated["X"] = data["X"][:, keep]
        mutated["feature_names"] = [data["feature_names"][i] for i in keep]
        candidate = dict(base_candidate, candidate_id=f"{base_candidate['candidate_id']}__diagnostic_{name}")
        result = _fit_task(mutated, plan, folds, 5, "raw_return", candidate, seed)
        ablations[name] = {"removed_features": removed, "primary_economic": result["primary_economic"], "predictive": result["predictive"], "selected_threshold_bps": result["selected_threshold_bps"], "per_fold_primary_economic": result["per_fold_primary_economic"]}
    permutation_features = ["close_location", "lower_wick_frac", "body_frac", "realized_vol_120m", "upper_wick_frac", "range_frac", "universe_mean_return_5m", "session_bar_fraction"]
    report = {
        "report_version": "cp5-original-diagnostic-ablations-v1",
        "candidate_control": base_candidate["candidate_id"],
        "ablations": ablations,
        "validation_permutation_importance": _permutation_importance(data, plan, folds, permutation_features, seed),
        "selection_authority": "diagnostic_only; no ablated or permuted result may be selected",
        "sealed_holdout_used": False,
        "post_cutoff_data_used": False,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, sort_keys=True, allow_nan=False) + "\n", encoding="utf-8")
    print(json.dumps({"ablations": len(ablations), "permutation_features": len(permutation_features), "output": str(args.output)}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
