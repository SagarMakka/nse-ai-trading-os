"""CP5 pre-cutoff walk-forward model research.

This module is deliberately bounded and validation-only.  It reads the frozen
pre-cutoff foundation, fits only the candidates in the committed research
plan, and writes aggregate research evidence outside the repository.  It has
no sealed-data or execution authority.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import time
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd


HORIZONS = (5, 15, 30, 60)
FORMULATIONS = ("raw_return", "excess_return")
PRIMARY_COST_BPS = 20.0


def canonical_sha256(value: Any) -> str:
    payload = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _finite(value: Any) -> float | None:
    value = float(value)
    return value if math.isfinite(value) else None


def _safe_corr(left: np.ndarray, right: np.ndarray) -> float | None:
    if len(left) < 2 or np.std(left) == 0.0 or np.std(right) == 0.0:
        return None
    return _finite(np.corrcoef(left, right)[0, 1])


def _predictive_metrics(pred: np.ndarray, target: np.ndarray) -> dict[str, Any]:
    mask = np.isfinite(pred) & np.isfinite(target)
    pred = pred[mask].astype(np.float64, copy=False)
    target = target[mask].astype(np.float64, copy=False)
    if len(pred) == 0:
        return {"n": 0, "pearson_ic": None, "spearman_rank_ic": None, "rmse": None, "mae": None, "directional_accuracy": None}
    from scipy.stats import spearmanr

    rank = spearmanr(pred, target).statistic if len(pred) > 1 and np.std(pred) > 0.0 and np.std(target) > 0.0 else None
    return {
        "n": int(len(pred)),
        "pearson_ic": _safe_corr(pred, target),
        "spearman_rank_ic": _finite(rank) if rank is not None else None,
        "rmse": _finite(np.sqrt(np.mean((pred - target) ** 2))),
        "mae": _finite(np.mean(np.abs(pred - target))),
        "directional_accuracy": _finite(np.mean(np.sign(pred) == np.sign(target))),
    }


def _drawdown(values: np.ndarray) -> float:
    if len(values) == 0:
        return 0.0
    cumulative = np.cumsum(values, dtype=np.float64)
    peaks = np.maximum.accumulate(np.concatenate(([0.0], cumulative)))
    return float(np.max(peaks[1:] - cumulative))


def _base_economic_metrics(gross: np.ndarray, net: np.ndarray, observation_count: int) -> dict[str, Any]:
    if len(net) == 0:
        return {
            "trade_count": 0, "long_count": 0, "short_count": 0,
            "no_trade_rate": 1.0, "gross_expectancy_bps": None,
            "net_expectancy_bps": None, "net_pnl_bps": 0.0,
            "profit_factor": None, "win_rate": None,
            "average_win_bps": None, "average_loss_bps": None,
            "max_drawdown_bps": 0.0, "turnover_proxy": 0.0,
        }
    winners = net[net > 0]
    losers = net[net < 0]
    return {
        "trade_count": int(len(net)),
        "long_count": int(np.sum(gross != 0) if False else 0),
        "short_count": 0,
        "no_trade_rate": _finite(1.0 - len(net) / max(1, observation_count)),
        "gross_expectancy_bps": _finite(np.mean(gross)),
        "net_expectancy_bps": _finite(np.mean(net)),
        "net_pnl_bps": _finite(np.sum(net)),
        "profit_factor": _finite(np.sum(winners) / abs(np.sum(losers))) if len(losers) else (float("inf") if len(winners) else None),
        "win_rate": _finite(np.mean(net > 0)),
        "average_win_bps": _finite(np.mean(winners)) if len(winners) else None,
        "average_loss_bps": _finite(-np.mean(losers)) if len(losers) else None,
        "max_drawdown_bps": _finite(_drawdown(net)),
        "turnover_proxy": _finite(len(net) / max(1, observation_count)),
    }


def _policy_indices(pred: np.ndarray, timestamps: np.ndarray, symbols: np.ndarray, horizon: int, threshold_bps: float) -> np.ndarray:
    threshold = float(threshold_bps) / 10000.0
    timestamp_ns = timestamps.astype("datetime64[ns]").astype(np.int64)
    order = np.lexsort((timestamp_ns, symbols))
    next_allowed: dict[str, int] = {}
    selected: list[int] = []
    hold_ns = int(horizon * 60 * 1_000_000_000)
    for position in order:
        score = float(pred[position])
        if not math.isfinite(score) or score == 0.0 or abs(score) < threshold:
            continue
        symbol = str(symbols[position])
        current = int(timestamp_ns[position])
        if current < next_allowed.get(symbol, -1):
            continue
        selected.append(int(position))
        next_allowed[symbol] = current + hold_ns
    return np.asarray(selected, dtype=np.int64)


def _concentration(values: np.ndarray, groups: np.ndarray) -> float | None:
    if len(values) == 0:
        return None
    table = pd.DataFrame({"group": groups.astype(str), "value": values}).groupby("group", sort=False)["value"].sum()
    positive = table[table > 0]
    if len(positive) == 0 or positive.sum() <= 0:
        return 0.0
    return _finite(float(positive.max() / positive.sum()))


def _policy_metrics(
    pred: np.ndarray,
    raw: np.ndarray,
    timestamps: np.ndarray,
    symbols: np.ndarray,
    folds: np.ndarray,
    horizon: int,
    threshold_bps: float,
    cost_bps: float,
) -> dict[str, Any]:
    selected = _policy_indices(pred, timestamps, symbols, horizon, threshold_bps)
    if len(selected) == 0:
        metrics = _base_economic_metrics(np.asarray([], dtype=np.float64), np.asarray([], dtype=np.float64), len(pred))
        metrics.update({"threshold_bps": float(threshold_bps), "round_trip_cost_bps": float(cost_bps), "positive_fold_count": 0, "single_symbol_positive_concentration": 0.0, "single_year_positive_concentration": 0.0, "top_decile_abs_net_contribution": 0.0})
        return metrics
    direction = np.where(pred[selected] > 0.0, 1.0, -1.0)
    gross = direction * raw[selected] * 10000.0
    net = gross - float(cost_bps)
    chronological = np.lexsort((symbols[selected].astype(str), timestamps[selected].astype("datetime64[ns]").astype(np.int64)))
    gross = gross[chronological]
    net = net[chronological]
    selected = selected[chronological]
    metrics = _base_economic_metrics(gross, net, len(pred))
    metrics["long_count"] = int(np.sum(direction[chronological] > 0))
    metrics["short_count"] = int(np.sum(direction[chronological] < 0))
    years = pd.DatetimeIndex(timestamps[selected]).year.to_numpy()
    metrics.update({
        "threshold_bps": float(threshold_bps),
        "round_trip_cost_bps": float(cost_bps),
        "positive_fold_count": int(sum(np.sum(net[folds[selected] == fold] > 0) > 0 and np.mean(net[folds[selected] == fold]) > 0 for fold in np.unique(folds))),
        "single_symbol_positive_concentration": _concentration(net, symbols[selected]),
        "single_year_positive_concentration": _concentration(net, years.astype(str)),
        "top_decile_abs_net_contribution": _finite(float(np.sum(np.sort(np.abs(net))[-max(1, len(net) // 10):]) / max(1e-12, np.sum(np.abs(net))))),
    })
    symbol_net = pd.DataFrame({"symbol": symbols[selected].astype(str), "net": net}).groupby("symbol", sort=False)["net"].sum()
    absolute = symbol_net.abs()
    absolute_total = float(absolute.sum())
    if absolute_total > 0.0:
        weights = absolute / absolute_total
        metrics["symbol_net_hhi_absolute"] = _finite(float(np.sum(np.square(weights))))
        metrics["symbol_net_effective_count_absolute"] = _finite(float(1.0 / np.sum(np.square(weights))))
    else:
        metrics["symbol_net_hhi_absolute"] = 0.0
        metrics["symbol_net_effective_count_absolute"] = 0.0
    positive = symbol_net[symbol_net > 0.0]
    positive_total = float(positive.sum())
    if positive_total > 0.0:
        positive_weights = positive / positive_total
        metrics["symbol_net_hhi_positive"] = _finite(float(np.sum(np.square(positive_weights))))
        metrics["symbol_net_effective_count_positive"] = _finite(float(1.0 / np.sum(np.square(positive_weights))))
    else:
        metrics["symbol_net_hhi_positive"] = 0.0
        metrics["symbol_net_effective_count_positive"] = 0.0
    return metrics


def _fold_policy_metrics(pred: np.ndarray, raw: np.ndarray, timestamps: np.ndarray, symbols: np.ndarray, folds: np.ndarray, horizon: int, threshold_bps: float, cost_bps: float) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    for fold in sorted(np.unique(folds).astype(int)):
        mask = folds == fold
        result[str(fold)] = _policy_metrics(pred[mask], raw[mask], timestamps[mask], symbols[mask], folds[mask], horizon, threshold_bps, cost_bps)
    return result


def _prepare_ridge(X_train: np.ndarray, X_valid: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    median = np.nanmedian(X_train, axis=0)
    median[~np.isfinite(median)] = 0.0
    train = np.where(np.isfinite(X_train), X_train, median).astype(np.float64, copy=False)
    valid = np.where(np.isfinite(X_valid), X_valid, median).astype(np.float64, copy=False)
    mean = train.mean(axis=0)
    scale = train.std(axis=0)
    scale[(~np.isfinite(scale)) | (scale < 1e-8)] = 1.0
    return (train - mean) / scale, (valid - mean) / scale


def _load_inputs(root: Path) -> dict[str, Any]:
    resolved = root.resolve()
    if "sealed" in {part.lower() for part in resolved.parts}:
        raise RuntimeError("sealed path is forbidden")
    features = pd.read_parquet(root / "features.parquet")
    targets = pd.read_parquet(root / "targets.parquet")
    identifiers = pd.read_parquet(root / "identifiers.parquet", columns=["dataset_row_id", "symbol", "timestamp", "session_date"])
    eligibility = pd.read_parquet(root / "eligibility.parquet")
    if not features["dataset_row_id"].equals(targets["dataset_row_id"]) or not features["dataset_row_id"].equals(identifiers["dataset_row_id"]):
        raise RuntimeError("foundation row identities do not align")
    if identifiers["timestamp"].max() > pd.Timestamp("2026-07-09 15:15:00", tz="Asia/Kolkata"):
        raise RuntimeError("post-cutoff data detected")
    feature_names = [name for name in features.columns if name != "dataset_row_id"]
    return {
        "X": features[feature_names].to_numpy(dtype=np.float32, na_value=np.nan),
        "feature_names": feature_names,
        "targets": {name: targets[name].to_numpy(dtype=np.float32, na_value=np.nan) for name in targets.columns if name != "dataset_row_id"},
        "symbols": identifiers["symbol"].astype(str).to_numpy(),
        "timestamps": identifiers["timestamp"].to_numpy(dtype="datetime64[ns]"),
        "session_dates": pd.to_datetime(identifiers["session_date"]).dt.date.to_numpy(),
        "eligibility": {name: eligibility[name].to_numpy(dtype=bool) for name in eligibility.columns if name != "dataset_row_id"},
        "row_count": int(len(features)),
    }


def _candidate_feature_indices(data: dict[str, Any], candidate: dict[str, Any]) -> np.ndarray:
    feature_mode = candidate.get("feature_mode", "all")
    if feature_mode == "all":
        return np.arange(len(data["feature_names"]), dtype=np.int64)
    if feature_mode == "cross_sectional_only":
        prefixes = ("xs_", "universe_", "symbol_relative_", "cross_section_")
        names = [name for name in data["feature_names"] if name.startswith(prefixes)]
        if not names:
            raise RuntimeError("cross-sectional feature subset is empty")
        return np.asarray([data["feature_names"].index(name) for name in names], dtype=np.int64)
    raise ValueError(f"unknown feature mode: {feature_mode}")


def _target_and_policy_scale(data: dict[str, Any], target: np.ndarray, candidate: dict[str, Any]) -> tuple[np.ndarray, np.ndarray]:
    transform = candidate.get("target_transform", "none")
    if transform == "none":
        return target, np.ones(len(target), dtype=np.float32)
    if transform == "volatility_normalized":
        feature_index = data["feature_names"].index("realized_vol_120m")
        volatility = data["X"][:, feature_index].astype(np.float64, copy=False)
        floor = float(candidate.get("volatility_floor", 0.0005))
        scale = np.maximum(np.abs(volatility), floor)
        scale[~np.isfinite(scale)] = floor
        return (target.astype(np.float64) / scale).astype(np.float32), scale.astype(np.float32)
    raise ValueError(f"unknown target transform: {transform}")


def _policy_scale_for_rows(data: dict[str, Any], candidate: dict[str, Any], indices: np.ndarray) -> np.ndarray:
    if candidate.get("target_transform", "none") == "none":
        return np.ones(len(indices), dtype=np.float32)
    feature_index = data["feature_names"].index("realized_vol_120m")
    floor = float(candidate.get("volatility_floor", 0.0005))
    volatility = data["X"][indices, feature_index].astype(np.float64, copy=False)
    scale = np.maximum(np.abs(volatility), floor)
    scale[~np.isfinite(scale)] = floor
    return scale.astype(np.float32)


def _fit_task(data: dict[str, Any], plan: dict[str, Any], fold_defs: list[dict[str, Any]], horizon: int, formulation: str, candidate: dict[str, Any], seed: int, *, return_oof: bool = False) -> dict[str, Any]:
    feature_indices = _candidate_feature_indices(data, candidate)
    X = data["X"][:, feature_indices]
    target_name = f"target_{horizon}m_{formulation}"
    raw_name = f"target_{horizon}m_raw_return"
    y, _ = _target_and_policy_scale(data, data["targets"][target_name], candidate)
    raw = data["targets"][raw_name]
    feature_mask = data["eligibility"]["feature_eligible"]
    target_mask = data["eligibility"][f"target_{horizon}m_eligible"]
    base_mask = feature_mask & target_mask & np.isfinite(y) & np.isfinite(raw)
    predictions: list[np.ndarray] = []
    actual: list[np.ndarray] = []
    raw_actual: list[np.ndarray] = []
    policy_predictions: list[np.ndarray] = []
    timestamps: list[np.ndarray] = []
    symbols: list[np.ndarray] = []
    fold_labels: list[np.ndarray] = []
    importance: list[np.ndarray] = []
    split_importance: list[np.ndarray] = []
    fit_rows: dict[str, int] = {}
    started = time.perf_counter()
    for definition in fold_defs:
        fold = int(definition["fold_id"])
        train_dates = (data["session_dates"] >= np.datetime64(definition["train_date_from"]).astype(object)) & (data["session_dates"] <= np.datetime64(definition["train_date_to"]).astype(object))
        valid_dates = (data["session_dates"] >= np.datetime64(definition["valid_date_from"]).astype(object)) & (data["session_dates"] <= np.datetime64(definition["valid_date_to"]).astype(object))
        train_mask = base_mask & train_dates
        valid_mask = base_mask & valid_dates
        train_idx = np.flatnonzero(train_mask)
        valid_idx = np.flatnonzero(valid_mask)
        if len(train_idx) == 0 or len(valid_idx) == 0:
            raise RuntimeError(f"empty fold {fold} for {candidate['candidate_id']}")
        fit_rows[str(fold)] = int(len(train_idx))
        train_weights = None
        if candidate.get("training_weighting", "none") == "equal_symbol":
            train_symbols = data["symbols"][train_idx]
            unique_symbols, counts = np.unique(train_symbols, return_counts=True)
            per_symbol = {str(symbol): float(count) for symbol, count in zip(unique_symbols, counts)}
            train_weights = np.asarray([1.0 / per_symbol[str(symbol)] for symbol in train_symbols], dtype=np.float64)
            train_weights *= len(train_weights) / max(1e-12, float(np.sum(train_weights)))
        elif candidate.get("training_weighting", "none") != "none":
            raise ValueError(f"unknown training weighting: {candidate.get('training_weighting')}")
        if candidate["family"] == "baseline":
            prediction = np.zeros(len(valid_idx), dtype=np.float32)
        elif candidate["family"] == "ridge":
            from sklearn.linear_model import Ridge

            train_x, valid_x = _prepare_ridge(X[train_idx], X[valid_idx])
            model = Ridge(alpha=float(candidate["alpha"]), fit_intercept=True, max_iter=int(candidate.get("max_iter", 1000)))
            model.fit(train_x, y[train_idx].astype(np.float64), sample_weight=train_weights)
            prediction = model.predict(valid_x).astype(np.float32)
            importance.append(np.abs(model.coef_).astype(np.float64))
        elif candidate["family"] == "lightgbm_cpu":
            from lightgbm import LGBMRegressor

            params = {key: value for key, value in candidate.items() if key in {"n_estimators", "learning_rate", "num_leaves", "max_depth", "min_child_samples", "subsample", "subsample_freq", "colsample_bytree", "reg_lambda", "reg_alpha"}}
            model = LGBMRegressor(
                objective="regression", random_state=seed, n_jobs=int(plan["resource_contract"]["fit_cpu_threads"]),
                verbosity=-1, deterministic=True, force_col_wise=True, **params,
            )
            model.fit(X[train_idx], y[train_idx], sample_weight=train_weights)
            prediction = model.predict(X[valid_idx]).astype(np.float32)
            importance.append(model.booster_.feature_importance(importance_type="gain").astype(np.float64))
            split_importance.append(model.booster_.feature_importance(importance_type="split").astype(np.float64))
        else:
            raise ValueError(candidate["family"])
        predictions.append(prediction)
        actual.append(y[valid_idx])
        raw_actual.append(raw[valid_idx])
        policy_scale = _policy_scale_for_rows(data, candidate, valid_idx)
        policy_predictions.append((prediction * policy_scale).astype(np.float32))
        timestamps.append(data["timestamps"][valid_idx])
        symbols.append(data["symbols"][valid_idx])
        fold_labels.append(np.full(len(valid_idx), fold, dtype=np.int16))
    pred = np.concatenate(predictions)
    actual_y = np.concatenate(actual)
    raw_y = np.concatenate(raw_actual)
    policy_pred = np.concatenate(policy_predictions)
    ts = np.concatenate(timestamps)
    syms = np.concatenate(symbols)
    folds = np.concatenate(fold_labels)
    threshold_candidates = [float(value) for value in plan["abstention"]["score_threshold_bps"]]
    threshold_rows = [_policy_metrics(policy_pred, raw_y, ts, syms, folds, horizon, threshold, PRIMARY_COST_BPS) for threshold in threshold_candidates]
    selected = max(threshold_rows, key=lambda row: ((row["net_expectancy_bps"] if row["net_expectancy_bps"] is not None else -float("inf")), (row["profit_factor"] if row["profit_factor"] is not None else -float("inf")), -row["max_drawdown_bps"], -row["threshold_bps"]))
    selected_threshold = float(selected["threshold_bps"])
    costs = {str(int(cost)): _policy_metrics(policy_pred, raw_y, ts, syms, folds, horizon, selected_threshold, float(cost)) for cost in plan["economic_evaluation"]["sensitivity_round_trip_cost_bps"]}
    fold_metrics = _fold_policy_metrics(policy_pred, raw_y, ts, syms, folds, horizon, selected_threshold, PRIMARY_COST_BPS)
    importance_summary = []
    if importance:
        mean_importance = np.mean(np.vstack(importance), axis=0)
        ranked = np.argsort(-mean_importance)[:10]
        feature_names = [data["feature_names"][int(index)] for index in feature_indices]
        importance_summary = [{"feature": feature_names[int(index)], "importance": _finite(mean_importance[index])} for index in ranked]
    result = {
        "candidate_id": candidate["candidate_id"],
        "family": candidate["family"],
        "horizon_minutes": horizon,
        "target_formulation": formulation,
        "target_column": target_name,
        "target_transform": candidate.get("target_transform", "none"),
        "training_weighting": candidate.get("training_weighting", "none"),
        "feature_mode": candidate.get("feature_mode", "all"),
        "feature_count": int(len(feature_indices)),
        "fit_rows_by_fold": fit_rows,
        "oof_rows": int(len(pred)),
        "predictive": _predictive_metrics(pred, actual_y),
        "selected_threshold_bps": selected_threshold,
        "threshold_grid_primary_cost": threshold_rows,
        "primary_economic": costs[str(int(PRIMARY_COST_BPS))],
        "cost_sensitivity": costs,
        "per_fold_primary_economic": fold_metrics,
        "feature_importance_top10": importance_summary,
        "runtime_seconds": _finite(time.perf_counter() - started),
    }
    if return_oof:
        result["_oof"] = {
            "prediction": pred,
            "policy_prediction": policy_pred,
            "target": actual_y,
            "raw_target": raw_y,
            "timestamps": ts,
            "symbols": syms,
            "folds": folds,
        }
        result["_gain_importance_by_fold"] = [item.tolist() for item in importance]
        result["_split_importance_by_fold"] = [item.tolist() for item in split_importance]
    return result


def _candidate_specs(plan: dict[str, Any]) -> list[dict[str, Any]]:
    if "bounded_candidates" in plan.get("candidates", {}):
        specs = []
        if plan["candidates"].get("include_zero_baseline", True):
            specs.append({"candidate_id": "zero_no_signal", "family": "baseline", "allowed_formulations": FORMULATIONS})
        configs_by_id = {config["config_id"]: config for config in plan["candidates"].get("base_configs", [])}
        for definition in plan["candidates"]["bounded_candidates"]:
            config = dict(configs_by_id[definition["base_config_id"]])
            config.update(definition)
            config["family"] = "lightgbm_cpu"
            config.pop("base_config_id", None)
            specs.append(config)
        return specs
    candidates: list[dict[str, Any]] = [{"candidate_id": "zero_no_signal", "family": "baseline"}]
    for alpha in plan["candidates"]["baselines"][1]["alpha"]:
        candidates.append({"candidate_id": f"ridge_alpha_{alpha:g}", "family": "ridge", "alpha": alpha, "max_iter": 1000})
    candidates.extend({"candidate_id": config["config_id"], "family": "lightgbm_cpu", **config} for config in plan["candidates"]["nonlinear"]["configs"])
    return candidates


def run_research(plan_path: Path, output_root: Path) -> dict[str, Any]:
    started = time.perf_counter()
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    plan_hash = file_sha256(plan_path)
    manifest_name = plan.get("manifest_file", "reports/cp5-model-research-plan-manifest.json")
    manifest_path = plan_path.parents[1] / manifest_name
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest["plan_sha256"] != plan_hash:
        raise RuntimeError("research plan hash mismatch")
    root = Path(plan["foundation"]["foundation_root"])
    data = _load_inputs(root)
    fold_defs = json.loads((plan_path.parents[1] / "reports" / "cp5-walk-forward-folds.json").read_text(encoding="utf-8"))["folds"]
    seed = int(plan["resource_contract"]["random_seed"])
    results: list[dict[str, Any]] = []
    candidates = _candidate_specs(plan)
    horizons = tuple(int(value) for value in plan.get("research_scope", {}).get("horizons_minutes", HORIZONS))
    default_formulations = tuple(plan.get("research_scope", {}).get("formulations", FORMULATIONS))
    for candidate in candidates:
        allowed_formulations = tuple(candidate.get("allowed_formulations", default_formulations))
        for horizon in horizons:
            for formulation in allowed_formulations:
                task_candidate = dict(candidate)
                task_candidate["candidate_id"] = f"{candidate['candidate_id']}__{formulation}__{horizon}m"
                results.append(_fit_task(data, plan, fold_defs, horizon, formulation, task_candidate, seed))
    zero = [row for row in results if row["candidate_id"].startswith("zero_no_signal__")]
    zero_primary = max((row["primary_economic"] for row in zero), key=lambda row: row["trade_count"])
    ranked = sorted(results, key=lambda row: ((row["primary_economic"]["net_expectancy_bps"] if row["primary_economic"]["net_expectancy_bps"] is not None else -float("inf")), row["primary_economic"]["profit_factor"] or -float("inf")), reverse=True)
    best = ranked[0] if ranked else None
    gate = plan["provisional_champion_gate"]
    eligible = []
    for row in results:
        primary = row["primary_economic"]
        costs = row["cost_sensitivity"]
        if primary["trade_count"] < int(gate["minimum_primary_trade_count"]):
            continue
        positive_folds = sum(1 for fold in row["per_fold_primary_economic"].values() if (fold["net_expectancy_bps"] or 0.0) > 0.0)
        if positive_folds < int(gate["minimum_positive_folds"]):
            continue
        if (primary["net_expectancy_bps"] or -float("inf")) <= float(gate["minimum_net_expectancy_bps"]):
            continue
        if (primary["profit_factor"] or -float("inf")) < float(gate["minimum_profit_factor"]):
            continue
        if (primary["single_symbol_positive_concentration"] or 1.0) > float(gate["maximum_single_symbol_net_contribution"]):
            continue
        if (primary["single_year_positive_concentration"] or 1.0) > float(gate["maximum_single_year_net_contribution"]):
            continue
        if float(costs["10"]["net_expectancy_bps"] or -float("inf")) <= 0.0:
            continue
        if float(costs["30"]["net_expectancy_bps"] or -float("inf")) < 0.0:
            continue
        eligible.append(row)
    champion = max(eligible, key=lambda row: row["primary_economic"]["net_expectancy_bps"]) if eligible else None
    output_root.mkdir(parents=True, exist_ok=True)
    report = {
        "report_version": "cp5-model-research-report-v1",
        "plan_sha256": plan_hash,
        "plan_commit": manifest["plan_commit_parent"],
        "foundation_hash": plan["foundation"]["foundation_hash"],
        "pre_cutoff_corpus_hash": plan["foundation"]["pre_cutoff_corpus_hash"],
        "universe_hash": plan["foundation"]["universe_hash"],
        "sealed_holdout_used": False,
        "post_cutoff_data_used": False,
        "candidate_count": len(results),
        "candidates": results,
        "zero_baseline": zero_primary,
        "best_pre_cutoff_candidate": best,
        "provisional_champion_selected": champion is not None,
        "provisional_champion": champion,
        "provisional_champion_reason": "meets all preregistered validation-only credibility gates" if champion else "no candidate met all preregistered validation-only credibility gates",
        "selection_criteria_hash": canonical_sha256(gate),
        "selection_criteria_hash_expected": plan.get("selection_criteria_hash_expected"),
        "candidate_summary": [
            {
                "candidate_id": row["candidate_id"],
                "horizon_minutes": row["horizon_minutes"],
                "target_formulation": row["target_formulation"],
                "trade_count": row["primary_economic"]["trade_count"],
                "positive_folds": sum(1 for fold in row["per_fold_primary_economic"].values() if (fold["net_expectancy_bps"] or 0.0) > 0.0),
                "net_20_bps": row["primary_economic"]["net_expectancy_bps"],
                "net_30_bps": row["cost_sensitivity"]["30"]["net_expectancy_bps"],
                "profit_factor": row["primary_economic"]["profit_factor"],
                "max_drawdown_bps": row["primary_economic"]["max_drawdown_bps"],
                "top1_symbol_concentration": row["primary_economic"]["single_symbol_positive_concentration"],
                "symbol_hhi_absolute": row["primary_economic"].get("symbol_net_hhi_absolute"),
                "symbol_effective_count_absolute": row["primary_economic"].get("symbol_net_effective_count_absolute"),
                "selected_threshold_bps": row["selected_threshold_bps"],
                "original_gates_pass": row in eligible,
            }
            for row in results
        ],
        "resource": {
            "threads": int(plan["resource_contract"]["fit_cpu_threads"]),
            "seed": seed,
            "python": os.sys.version,
            "lightgbm_version": __import__("lightgbm").__version__,
            "sklearn_version": __import__("sklearn").__version__,
        },
        "runtime_seconds": _finite(time.perf_counter() - started),
    }
    report_path = output_root / "cp5-model-research-report.json"
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True, allow_nan=False) + "\n", encoding="utf-8")
    summary = {key: report[key] for key in ("report_version", "plan_sha256", "candidate_count", "best_pre_cutoff_candidate", "provisional_champion_selected", "provisional_champion_reason", "selection_criteria_hash", "resource", "runtime_seconds")}
    (output_root / "cp5-model-research-summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True, allow_nan=False) + "\n", encoding="utf-8")
    return report
