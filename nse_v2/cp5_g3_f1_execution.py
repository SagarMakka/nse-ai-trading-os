"""Execute the frozen CP5 G3-F1 nested walk-forward experiment.

The runner consumes the already-frozen pre-cutoff feature, target, eligibility,
and fold-assignment artifacts.  It writes only compact fold/metric manifests;
prediction arrays, fitted models, raw data, and sealed data are never written
or read by this module.
"""

from __future__ import annotations

import gc
import json
import os
import shutil
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

import numpy as np
import pandas as pd

from .cp5_g2_metrics import (
    advancement_gates,
    balanced_long_short,
    max_drawdown_20,
    month_concentration,
    net_expectancy,
    positive_outer_folds,
    profit_factor_20,
    session_blocks,
    symbol_contribution,
)
from .cp5_g3_f1_feature_semantics import FEATURE_NAMES, sha256_value
from .cp5_g3_f1_model_policy import (
    G3_F1_ADVANCEMENT_CRITERIA_HASH,
    G3_F1_EFFECTIVE_HYPOTHESIS_HASH,
    G3_F1_FEATURE_DATASET_HASH,
    G3_F1_FEATURE_SEMANTICS_ADDENDUM_HASH,
    GLOBAL_RANDOM_SEED,
    INNER_MIN_TOTAL_TRADES,
    INNER_MIN_TRADES_PER_FOLD,
    LGBM_CANDIDATE_IDS,
    MODEL_SPECIFICATIONS,
    POLICY_ID,
    POLICY_SPECIFICATION_COUNT,
    POLICY_THRESHOLD_BPS_CANDIDATES,
    PRIMARY_COST_BPS,
    ROBUSTNESS_COST_BPS,
    RIDGE_CANDIDATE_IDS,
    effective_experiment_hash,
    fit_ridge_training_only,
    lightgbm_candidate_parameters,
    make_lightgbm_regressor,
    model_specifications,
    policy_direction,
    select_final_winner,
    select_inner_candidate,
)


ROOT = Path(r"C:\NSE2-CP5")
REPO = ROOT / "repo"
FEATURE_ROOT = ROOT / "data" / "g3_f1" / "features"
SEALED_ROOT = ROOT / "sealed" / "holdout_v1"
SEAL_STATE = SEALED_ROOT / "locks" / "seal_state.json"
REPORT_PATH = REPO / "reports" / "cp5-g3-f1-execution-report.md"
MANIFEST_PATH = REPO / "reports" / "cp5-g3-f1-execution-manifest.json"
MODEL_POLICY_CONFIG = REPO / "config" / "cp5_g3_f1_model_policy_addendum_v1.json"
MODEL_POLICY_MANIFEST = REPO / "reports" / "cp5-g3-f1-model-policy-manifest.json"
DATASET_MANIFEST = REPO / "reports" / "cp5-g3-f1-feature-dataset-manifest.json"
DATASET_IDENTITY = FEATURE_ROOT / "dataset_identity.json"
OUTER_DEFINITIONS = FEATURE_ROOT / "outer_fold_definitions.json"
INNER_DEFINITIONS = FEATURE_ROOT / "inner_fold_definitions.json"
CUTOFF = pd.Timestamp("2026-07-09 23:59:59", tz="Asia/Kolkata")
ZONE = "Asia/Kolkata"
OUTER_FOLDS = tuple(range(1, 8))
INNER_FOLDS = tuple(range(1, 4))
HORIZONS = (30, 60)
MODEL_HYPERPARAMETER_CANDIDATES = 3
POLICY_PARAMETER_VALUES = 5


@dataclass(frozen=True)
class CoreDataset:
    identifiers: pd.DataFrame
    features: np.ndarray
    targets: dict[int, np.ndarray]
    symbols: np.ndarray
    timestamps: pd.DatetimeIndex


def _canonical_json(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False).encode("utf-8")


def _jsonable(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    if isinstance(value, np.integer):
        return int(value)
    if isinstance(value, np.floating):
        return float(value) if np.isfinite(value) else None
    if isinstance(value, float):
        return value if np.isfinite(value) else None
    if isinstance(value, (pd.Timestamp, pd.Timedelta)):
        return str(value)
    return value


def _assert_local_path(path: Path, *, allow_seal_metadata: bool = False) -> None:
    resolved = path.resolve()
    normalized = str(resolved).replace("\\", "/").lower()
    root_normalized = str(ROOT.resolve()).replace("\\", "/").lower()
    if not normalized.startswith(root_normalized):
        raise RuntimeError(f"path outside local CP5 root rejected: {resolved}")
    if ("/sealed/" in normalized or normalized.endswith("/sealed")
            or "/sealed\\" in normalized) and not allow_seal_metadata:
        raise RuntimeError(f"sealed path rejected: {resolved}")


def _read_json(path: Path) -> dict[str, Any]:
    _assert_local_path(path)
    return json.loads(path.read_text(encoding="utf-8"))


def _git_clean() -> bool:
    result = subprocess.run(["git", "status", "--porcelain"], cwd=REPO, check=True, capture_output=True, text=True)
    return not result.stdout.strip()


def _git_commit_present(commit: str) -> bool:
    result = subprocess.run(["git", "cat-file", "-e", f"{commit}^{{commit}}"], cwd=REPO, capture_output=True)
    return result.returncode == 0


def verify_execution_integrity() -> dict[str, Any]:
    if not _git_clean():
        raise RuntimeError("execution requires a clean working tree")
    if not all(_git_commit_present(commit) for commit in ("f5001eeacf5e50158c7a791c8c5f0e8c18a3f90e", "a322ad1df55bc24a12343ddbf564b67947653283", "df4b529623443389a776dfedcc1e5d0bf2875c66")):
        raise RuntimeError("required prerequisite commit is missing")
    config = _read_json(MODEL_POLICY_CONFIG)
    model_policy_manifest = _read_json(MODEL_POLICY_MANIFEST)
    dataset_manifest = _read_json(DATASET_MANIFEST)
    dataset_identity = _read_json(DATASET_IDENTITY)
    seal = json.loads(SEAL_STATE.read_text(encoding="utf-8"))
    addendum_hash = sha256_value(config)
    if addendum_hash != "03798492e27c9cd2a795176aec62dc313ed8351d0ea29c5bd343f309718d0b68":
        raise RuntimeError("model-policy addendum hash mismatch")
    if model_policy_manifest["cp5_g3_f1_model_policy_addendum_hash"] != addendum_hash:
        raise RuntimeError("model-policy manifest hash mismatch")
    if model_policy_manifest["cp5_g3_f1_effective_experiment_hash"] != effective_experiment_hash(addendum_hash):
        raise RuntimeError("effective experiment hash mismatch")
    if dataset_manifest["cp5_g3_f1_feature_dataset_hash"] != G3_F1_FEATURE_DATASET_HASH:
        raise RuntimeError("feature dataset manifest hash mismatch")
    if dataset_identity["cp5_g3_f1_feature_dataset_hash"] != G3_F1_FEATURE_DATASET_HASH:
        raise RuntimeError("feature dataset identity hash mismatch")
    if config["feature_count"] != len(FEATURE_NAMES) or len(model_specifications()) != 4:
        raise RuntimeError("frozen feature/model specification mismatch")
    if dataset_manifest.get("g3_f1_model_execution_blocker") != "NONE":
        raise RuntimeError("dataset release blocker is not NONE")
    if dataset_manifest.get("post_cutoff_data_used") is not False or dataset_manifest.get("sealed_unseal_count") != 0:
        raise RuntimeError("dataset firewall metadata failed")
    if seal.get("unseal_count") != 0 or seal.get("economic_access") != "BLOCKED" or seal.get("state") not in {"SEALED", "SEALED_LOCKED"}:
        raise RuntimeError("sealed holdout is not locked")
    if REPORT_PATH.exists() or MANIFEST_PATH.exists():
        raise RuntimeError("previous G3-F1 execution result artifact exists")
    for path in (FEATURE_ROOT, MODEL_POLICY_CONFIG, MODEL_POLICY_MANIFEST, DATASET_MANIFEST):
        _assert_local_path(path)
    return {
        "integrity": "PASS",
        "effective_experiment_hash": effective_experiment_hash(addendum_hash),
        "dataset_hash": G3_F1_FEATURE_DATASET_HASH,
        "sealed": seal,
        "model_policy_addendum_hash": addendum_hash,
    }


def _load_core() -> CoreDataset:
    for path in (FEATURE_ROOT / "identifiers.parquet", FEATURE_ROOT / "features.parquet", FEATURE_ROOT / "targets_30m.parquet", FEATURE_ROOT / "targets_60m.parquet"):
        _assert_local_path(path)
    identifiers = pd.read_parquet(FEATURE_ROOT / "identifiers.parquet", columns=["dataset_row_id", "symbol", "timestamp"])
    features = pd.read_parquet(FEATURE_ROOT / "features.parquet", columns=["dataset_row_id", *FEATURE_NAMES])
    target_30 = pd.read_parquet(FEATURE_ROOT / "targets_30m.parquet", columns=["dataset_row_id", "target_30m_raw_return"])
    target_60 = pd.read_parquet(FEATURE_ROOT / "targets_60m.parquet", columns=["dataset_row_id", "target_60m_raw_return"])
    row_ids = np.arange(len(identifiers), dtype=np.int64)
    for frame, name in ((identifiers, "identifiers"), (features, "features"), (target_30, "targets_30m"), (target_60, "targets_60m")):
        if not np.array_equal(frame["dataset_row_id"].to_numpy(dtype=np.int64), row_ids):
            raise RuntimeError(f"{name} row identity mismatch")
    timestamps = pd.DatetimeIndex(pd.to_datetime(identifiers["timestamp"]).dt.tz_convert(ZONE))
    if timestamps.max() > CUTOFF:
        raise RuntimeError("post-cutoff row in execution dataset")
    matrix = features[FEATURE_NAMES].to_numpy(dtype=np.float64, copy=True)
    if not np.isfinite(matrix[np.isfinite(matrix)]).all():
        raise RuntimeError("unexpected non-finite feature representation")
    return CoreDataset(
        identifiers=identifiers,
        features=matrix,
        targets={30: target_30["target_30m_raw_return"].to_numpy(dtype=np.float64), 60: target_60["target_60m_raw_return"].to_numpy(dtype=np.float64)},
        symbols=identifiers["symbol"].astype(str).to_numpy(),
        timestamps=timestamps,
    )


def _load_assignment(path: Path, filters: list[tuple[str, str, Any]], *, allow_inner_reuse: bool = False) -> pd.DataFrame:
    _assert_local_path(path)
    frame = pd.read_parquet(path, filters=filters)
    if frame.empty:
        raise RuntimeError(f"empty fold assignment for {filters}")
    frame["timestamp"] = pd.to_datetime(frame["timestamp"]).dt.tz_convert(ZONE)
    if frame["timestamp"].max() > CUTOFF:
        raise RuntimeError("post-cutoff fold assignment")
    if allow_inner_reuse:
        duplicate_key = ["dataset_row_id", "inner_fold_id", "role"]
        if frame.duplicated(duplicate_key).any():
            raise RuntimeError(f"duplicate dataset row within inner split: {filters}")
    elif frame["dataset_row_id"].duplicated().any():
        raise RuntimeError(f"duplicate dataset row in fold assignment: {filters}")
    return frame.sort_values(["timestamp", "symbol"], kind="mergesort").reset_index(drop=True)


def _ordered_row_ids(frame: pd.DataFrame) -> np.ndarray:
    return frame["dataset_row_id"].to_numpy(dtype=np.int64)


def _fit_predict(family: str, candidate_id: str, train_ids: np.ndarray, valid_ids: np.ndarray, core: CoreDataset, horizon: int) -> np.ndarray:
    target = core.targets[horizon]
    train_ok = np.isfinite(target[train_ids]) & np.isfinite(core.features[train_ids]).all(axis=1)
    valid_ok = np.isfinite(core.features[valid_ids]).all(axis=1)
    if int(train_ok.sum()) < 20 or not valid_ok.any():
        return np.full(len(valid_ids), np.nan, dtype=np.float64)
    x_train = core.features[train_ids[train_ok]]
    y_train = target[train_ids[train_ok]]
    x_valid = core.features[valid_ids]
    if family == "Ridge regression":
        model = fit_ridge_training_only(x_train, y_train, candidate_id=candidate_id)
    elif family == "LightGBM regression":
        model = make_lightgbm_regressor(candidate_id)
        model.fit(x_train, y_train)
    else:
        raise RuntimeError(f"unfrozen model family: {family}")
    result = np.full(len(valid_ids), np.nan, dtype=np.float64)
    result[valid_ok] = np.asarray(model.predict(x_valid[valid_ok]), dtype=np.float64)
    return result


def _economic_trades(assign: pd.DataFrame, predictions: np.ndarray, target: np.ndarray, horizon: int, fold_id: int) -> pd.DataFrame:
    if len(assign) != len(predictions):
        raise RuntimeError("prediction/assignment length mismatch")
    directions = policy_direction(predictions, int(assign.attrs["threshold_bps"]))
    work = assign[["dataset_row_id", "symbol", "timestamp"]].copy()
    work["prediction"] = predictions
    work["direction"] = directions
    work["target"] = target[work["dataset_row_id"].to_numpy(dtype=np.int64)]
    work = work[(work["direction"] != "ABSTAIN") & np.isfinite(work["prediction"]) & np.isfinite(work["target"])].copy()
    work = work.sort_values(["timestamp", "symbol"], kind="mergesort")
    active_until: dict[str, pd.Timestamp] = {}
    keep: list[int] = []
    for index, row in work.iterrows():
        symbol = str(row["symbol"])
        timestamp = pd.Timestamp(row["timestamp"])
        if symbol in active_until and timestamp < active_until[symbol]:
            continue
        keep.append(index)
        active_until[symbol] = timestamp + pd.Timedelta(minutes=horizon)
    work = work.loc[keep].copy()
    signed_return_bps = np.where(work["direction"].eq("LONG"), work["target"] * 10000.0, -work["target"] * 10000.0)
    work["net20"] = signed_return_bps - PRIMARY_COST_BPS
    work["net30"] = signed_return_bps - ROBUSTNESS_COST_BPS
    work["exit_timestamp"] = work["timestamp"] + pd.Timedelta(minutes=horizon)
    work["fold_id"] = int(fold_id)
    return work.reset_index(drop=True)


def _selection_candidates(spec: Any, outer_fold: int, core: CoreDataset, outer_train: pd.DataFrame, inner_assignment: pd.DataFrame, counts: dict[str, int]) -> tuple[Any | None, list[dict[str, Any]]]:
    if spec.model_family == "Ridge regression":
        candidates = list(RIDGE_CANDIDATE_IDS)
    else:
        candidates = list(LGBM_CANDIDATE_IDS)
    candidate_records: list[dict[str, Any]] = []
    for model_order, candidate_id in enumerate(candidates, start=1):
        fold_predictions: dict[int, np.ndarray] = {}
        fold_assignments: dict[int, pd.DataFrame] = {}
        for inner_id in INNER_FOLDS:
            train_assign = inner_assignment[(inner_assignment["inner_fold_id"] == inner_id) & (inner_assignment["role"] == "TRAIN")]
            valid_assign = inner_assignment[(inner_assignment["inner_fold_id"] == inner_id) & (inner_assignment["role"] == "VALID")]
            if train_assign.empty or valid_assign.empty:
                raise RuntimeError(f"empty inner split {outer_fold}.{inner_id}")
            train_ids = _ordered_row_ids(train_assign)
            valid_ids = _ordered_row_ids(valid_assign)
            fold_predictions[inner_id] = _fit_predict(spec.model_family, candidate_id, train_ids, valid_ids, core, spec.horizon_minutes)
            fold_assignments[inner_id] = valid_assign
            counts["inner_model_fits"] += 1
        for threshold_index, threshold in enumerate(POLICY_THRESHOLD_BPS_CANDIDATES, start=1):
            fold_trade_counts: list[int] = []
            fold_expectancies: list[float] = []
            inner_trade_frames: list[pd.DataFrame] = []
            for inner_id in INNER_FOLDS:
                valid_assign = fold_assignments[inner_id].copy()
                valid_assign.attrs["threshold_bps"] = int(threshold)
                trades = _economic_trades(valid_assign, fold_predictions[inner_id], core.targets[spec.horizon_minutes], spec.horizon_minutes, 0)
                fold_trade_counts.append(int(len(trades)))
                fold_expectancies.append(float(net_expectancy(trades["net20"]) if not trades.empty else -np.inf))
                inner_trade_frames.append(trades)
            pooled = pd.concat(inner_trade_frames, ignore_index=True) if inner_trade_frames else pd.DataFrame()
            candidate = {
                "candidate_id": candidate_id,
                "threshold_bps": int(threshold),
                "candidate_order": (model_order - 1) * POLICY_PARAMETER_VALUES + threshold_index,
                "fold_trade_counts": fold_trade_counts,
                "fold_expectancies": fold_expectancies,
                "pooled_expectancy": float(net_expectancy(pooled["net20"]) if not pooled.empty else -np.inf),
                "total_trades": int(len(pooled)),
            }
            candidate_records.append(candidate)
            counts["inner_policy_parameter_evaluations"] += len(INNER_FOLDS)
    admissible = [candidate for candidate in candidate_records if all(value >= INNER_MIN_TRADES_PER_FOLD for value in candidate["fold_trade_counts"]) and candidate["total_trades"] >= INNER_MIN_TOTAL_TRADES]
    selected = select_inner_candidate(admissible) if admissible else None
    return selected, candidate_records


def _fold_definitions() -> dict[tuple[int, int], dict[str, Any]]:
    definitions = _read_json(OUTER_DEFINITIONS)["folds"]
    result = {}
    for item in definitions:
        result[(int(item["fold_id"]), int(item["horizon_minutes"]))] = item
    if len(result) != 14:
        raise RuntimeError("outer fold definitions are not exactly 7 x 2")
    return result


def _metrics(trades: pd.DataFrame, universe: list[str]) -> dict[str, Any]:
    if trades.empty:
        empty = {
            "economic_trades": 0,
            "net20_expectancy": None,
            "net30_expectancy": None,
            "pf20": None,
            "positive_outer_folds": 0,
            "top1_symbol": None,
            "top1_symbol_concentration": None,
            "top3_symbols": [],
            "top3_symbol_concentration": None,
            "pnl_hhi": None,
            "effective_symbol_count": None,
            "best_month_concentration": None,
            "long_trades": 0,
            "short_trades": 0,
            "long_trade_share": None,
            "short_trade_share": None,
            "long_net20_expectancy": None,
            "short_net20_expectancy": None,
            "max_drawdown_20_bps": None,
            "total_active_session_blocks": 0,
            "positive_session_blocks": 0,
            "positive_session_block_ratio": None,
            "symbol_contribution": {},
            "month_contribution": {},
        }
        empty["gates"] = advancement_gates({"economic_trades": 0, "net20": None, "net30": None, "profit_factor": None, "positive_outer_folds": 0, "symbol_contribution": {}, "best_month": None, "balanced_long_short": {}, "max_drawdown": None, "session_blocks": {}})
        return empty
    net20 = trades["net20"].to_numpy(dtype=float)
    net30 = trades["net30"].to_numpy(dtype=float)
    contribution = symbol_contribution(net20, trades["symbol"], universe)
    months = month_concentration(net20, trades["timestamp"])
    balance = balanced_long_short(trades["direction"], net20)
    folds = positive_outer_folds(net20, trades["fold_id"], OUTER_FOLDS)
    sessions = session_blocks(net20, trades["timestamp"])
    weights = contribution.get("symbol_weights", {})
    ordered_symbols = sorted(weights, key=lambda symbol: (-weights[symbol], symbol))
    gates_input = {
        "economic_trades": len(trades),
        "net20": net_expectancy(net20),
        "net30": net_expectancy(net30),
        "profit_factor": profit_factor_20(net20),
        "positive_outer_folds": folds["positive_folds"],
        "symbol_contribution": contribution,
        "best_month": months["best_month"],
        "balanced_long_short": balance,
        "max_drawdown": max_drawdown_20(net20, trades["exit_timestamp"]),
        "session_blocks": sessions,
    }
    gates = advancement_gates(gates_input)
    return {
        "economic_trades": int(len(trades)),
        "net20_expectancy": gates_input["net20"],
        "net30_expectancy": gates_input["net30"],
        "pf20": gates_input["profit_factor"],
        "positive_outer_folds": int(folds["positive_folds"]),
        "top1_symbol": ordered_symbols[0] if ordered_symbols else None,
        "top1_symbol_concentration": contribution.get("top1"),
        "top3_symbols": ordered_symbols[:3],
        "top3_symbol_concentration": contribution.get("top3"),
        "pnl_hhi": contribution.get("pnl_hhi"),
        "effective_symbol_count": contribution.get("effective_symbol_count"),
        "best_month_concentration": months.get("best_month"),
        "long_trades": balance.get("long_trades", 0),
        "short_trades": balance.get("short_trades", 0),
        "long_trade_share": balance.get("long_share"),
        "short_trade_share": balance.get("short_share"),
        "long_net20_expectancy": balance.get("long_net20"),
        "short_net20_expectancy": balance.get("short_net20"),
        "max_drawdown_20_bps": gates_input["max_drawdown"],
        "total_active_session_blocks": sessions.get("total_active", 0),
        "positive_session_blocks": sessions.get("positive", 0),
        "positive_session_block_ratio": sessions.get("ratio"),
        "symbol_contribution": contribution,
        "month_contribution": months,
        "positive_outer_folds_detail": folds,
        "gates": gates,
    }


def _fold_result(assign: pd.DataFrame, trades: pd.DataFrame, definition: dict[str, Any], selected: Any | None, spec: Any, outer_fold: int) -> dict[str, Any]:
    return {
        "fold_id": outer_fold,
        "train_from": definition["train_date_from"],
        "train_to": definition["train_date_to"],
        "valid_from": definition["valid_date_from"],
        "valid_to": definition["valid_date_to"],
        "selected_model_candidate": selected["candidate_id"] if selected else None,
        "selected_policy_threshold_bps": selected["threshold_bps"] if selected else None,
        "inner_selection_status": "SELECTED" if selected else "NO_ADMISSIBLE_CANDIDATE",
        "validation_eligible_rows": int(len(assign)),
        "economic_trades": int(len(trades)),
        "net20_expectancy": net_expectancy(trades["net20"]) if not trades.empty else None,
        "net20_pnl": float(trades["net20"].sum()) if not trades.empty else 0.0,
        "net30_expectancy": net_expectancy(trades["net30"]) if not trades.empty else None,
        "net30_pnl": float(trades["net30"].sum()) if not trades.empty else 0.0,
        "positive_fold": bool(not trades.empty and float(trades["net20"].sum()) > 0.0),
        "horizon_minutes": int(spec.horizon_minutes),
        "spec_id": spec.spec_id,
    }


def _selection_counts(records: Iterable[dict[str, Any]]) -> dict[str, int]:
    result: dict[str, int] = {}
    for record in records:
        value = record.get("selected_model_candidate")
        if value is not None:
            result[str(value)] = result.get(str(value), 0) + 1
    return dict(sorted(result.items()))


def _run_spec(spec: Any, core: CoreDataset, definitions: dict[tuple[int, int], dict[str, Any]], accounting: dict[str, int]) -> dict[str, Any]:
    all_trades: list[pd.DataFrame] = []
    folds: list[dict[str, Any]] = []
    for outer_fold in OUTER_FOLDS:
        outer = _load_assignment(FEATURE_ROOT / "outer_fold_assignment.parquet", [("horizon_minutes", "==", spec.horizon_minutes), ("fold_id", "==", outer_fold)])
        outer_train = outer[outer["role"] == "TRAIN"].copy()
        outer_valid = outer[outer["role"] == "VALID"].copy()
        inner = _load_assignment(FEATURE_ROOT / "inner_fold_assignment.parquet", [("horizon_minutes", "==", spec.horizon_minutes), ("outer_fold_id", "==", outer_fold)], allow_inner_reuse=True)
        selected, _ = _selection_candidates(spec, outer_fold, core, outer_train, inner, accounting)
        if selected is None:
            trades = pd.DataFrame(columns=["symbol", "timestamp", "direction", "target", "net20", "net30", "exit_timestamp", "fold_id"])
        else:
            train_ids = _ordered_row_ids(outer_train)
            valid_ids = _ordered_row_ids(outer_valid)
            predictions = _fit_predict(spec.model_family, selected["candidate_id"], train_ids, valid_ids, core, spec.horizon_minutes)
            outer_valid.attrs["threshold_bps"] = int(selected["threshold_bps"])
            trades = _economic_trades(outer_valid, predictions, core.targets[spec.horizon_minutes], spec.horizon_minutes, outer_fold)
            accounting["outer_final_fits"] += 1
        all_trades.append(trades)
        folds.append(_fold_result(outer_valid, trades, definitions[(outer_fold, spec.horizon_minutes)], selected, spec, outer_fold))
        del outer, outer_train, outer_valid, inner, trades
        gc.collect()
    combined = pd.concat(all_trades, ignore_index=True) if all_trades else pd.DataFrame()
    universe = sorted(set(core.symbols.tolist()))
    return {
        "spec_id": spec.spec_id,
        "model_family": spec.model_family,
        "horizon_minutes": spec.horizon_minutes,
        "target": spec.target,
        "feature_count": spec.feature_count,
        "folds": folds,
        "metrics": _metrics(combined, universe),
    }


def execute() -> dict[str, Any]:
    started = time.perf_counter()
    integrity = verify_execution_integrity()
    free_before = int(shutil.disk_usage("C:\\").free)
    core = _load_core()
    definitions = _fold_definitions()
    accounting = {
        "inner_model_fits": 0,
        "inner_policy_parameter_evaluations": 0,
        "outer_final_fits": 0,
        "ridge_fits": 0,
        "lightgbm_fits": 0,
        "ridge_30m_fits": 0,
        "ridge_60m_fits": 0,
        "lightgbm_30m_fits": 0,
        "lightgbm_60m_fits": 0,
    }
    results: list[dict[str, Any]] = []
    specs = model_specifications()
    for spec in specs:
        before = accounting["inner_model_fits"]
        record = _run_spec(spec, core, definitions, accounting)
        results.append(record)
        model_fit_delta = accounting["inner_model_fits"] - before
        family_key = "ridge_fits" if spec.model_family == "Ridge regression" else "lightgbm_fits"
        accounting[family_key] += model_fit_delta
        accounting[f"{('ridge' if spec.model_family == 'Ridge regression' else 'lightgbm')}_{spec.horizon_minutes}m_fits"] += model_fit_delta
    selection_records = [fold for result in results for fold in result["folds"]]
    zero_trade_outer_folds = sum(fold["economic_trades"] == 0 for fold in selection_records)
    no_admissible_outer_folds = sum(fold["inner_selection_status"] == "NO_ADMISSIBLE_CANDIDATE" for fold in selection_records)
    candidates = []
    for order, result in enumerate(results, start=1):
        metrics = result["metrics"]
        candidates.append({
            "spec_id": result["spec_id"],
            "specification_order": order,
            "all_gates_pass": bool(metrics["gates"]["all"]),
            "net20_expectancy": metrics["net20_expectancy"] if metrics["net20_expectancy"] is not None else -np.inf,
            "net30_expectancy": metrics["net30_expectancy"] if metrics["net30_expectancy"] is not None else -np.inf,
            "positive_outer_folds": metrics["positive_outer_folds"],
            "top1_symbol_concentration": metrics["top1_symbol_concentration"] if metrics["top1_symbol_concentration"] is not None else np.inf,
            "max_drawdown_20_bps": metrics["max_drawdown_20_bps"] if metrics["max_drawdown_20_bps"] is not None else np.inf,
        })
    winner = select_final_winner(candidates)
    status = "PROVISIONAL_CHAMPION_FOUND" if winner is not None else "TERMINATED_NO_ROBUST_EDGE"
    result_identity = {
        "effective_experiment_hash": integrity["effective_experiment_hash"],
        "feature_dataset_hash": G3_F1_FEATURE_DATASET_HASH,
        "outer_fold_selections": [
            {
                "spec_id": fold["spec_id"],
                "fold_id": fold["fold_id"],
                "selected_model_candidate": fold["selected_model_candidate"],
                "selected_policy_threshold_bps": fold["selected_policy_threshold_bps"],
                "inner_selection_status": fold["inner_selection_status"],
            }
            for fold in selection_records
        ],
        "outer_fold_results": selection_records,
        "aggregate_metrics": {result["spec_id"]: result["metrics"] for result in results},
        "all_gates": {result["spec_id"]: result["metrics"]["gates"] for result in results},
        "final_decision": {"status": status, "provisional_champion_selected": winner is not None, "best_spec": winner["spec_id"] if winner else None},
    }
    result_hash = sha256_value(_jsonable(result_identity))
    runtime = time.perf_counter() - started
    output = {
        "manifest_version": "cp5-g3-f1-execution-manifest-v1",
        "g3_f1_execution_integrity": integrity["integrity"],
        "g3_f1_effective_experiment_hash": integrity["effective_experiment_hash"],
        "g3_f1_feature_dataset_hash": G3_F1_FEATURE_DATASET_HASH,
        "g3_f1_model_policy_addendum_hash": integrity["model_policy_addendum_hash"],
        "g3_f1_advancement_criteria_hash": G3_F1_ADVANCEMENT_CRITERIA_HASH,
        "g3_f1_model_specifications_executed": len(specs),
        "g3_f1_policy_specifications_executed": POLICY_SPECIFICATION_COUNT,
        "inner_model_fits": accounting["inner_model_fits"],
        "inner_policy_parameter_evaluations": accounting["inner_policy_parameter_evaluations"],
        "outer_final_fits": accounting["outer_final_fits"],
        "fit_accounting": accounting,
        "inner_model_fits_max": 252,
        "inner_policy_parameter_evaluations_max": 1260,
        "outer_final_fits_max": 28,
        "g3_f1_experiment_budget_exceeded": "YES" if accounting["inner_model_fits"] > 252 or accounting["inner_policy_parameter_evaluations"] > 1260 or accounting["outer_final_fits"] > 28 else "NO",
        "no_admissible_outer_folds": no_admissible_outer_folds,
        "zero_trade_outer_folds": zero_trade_outer_folds,
        "results": results,
        "ridge_alpha_selection_counts": _selection_counts([fold for fold in selection_records if fold["spec_id"].startswith("ridge_")]),
        "lightgbm_config_selection_counts": _selection_counts([fold for fold in selection_records if fold["spec_id"].startswith("lightgbm_")]),
        "policy_threshold_selection_counts": _selection_counts([{"selected_model_candidate": str(fold["selected_policy_threshold_bps"])} for fold in selection_records if fold["selected_policy_threshold_bps"] is not None]),
        "best_g3_f1_spec": winner["spec_id"] if winner else "NONE",
        "g3_f1_status": status,
        "g3_f1_provisional_champion_selected": winner is not None,
        "champion": winner,
        "cp5_g3_f1_execution_result_hash": result_hash,
        "sealed_final_state": "SEALED_LOCKED",
        "sealed_unseal_count": 0,
        "sealed_economic_content_accessed": "NO",
        "post_cutoff_data_used": "NO",
        "edge_proven": "NO",
        "paper_auto_ready": "NO",
        "c_drive_free_before_bytes": free_before,
        "c_drive_free_after_bytes": int(shutil.disk_usage("C:\\").free),
        "runtime_seconds": round(runtime, 3),
    }
    return {"output": _jsonable(output), "identity": _jsonable(result_identity)}


def _gate_lines(gates: dict[str, bool]) -> str:
    names = [
        ("NET20_GATE", "net20"), ("NET30_GATE", "net30"), ("PF_GATE", "profit_factor"),
        ("TRADE_COUNT_GATE", "economic_trades"), ("POSITIVE_FOLDS_GATE", "positive_outer_folds"),
        ("TOP1_GATE", "top1"), ("TOP3_GATE", "top3"), ("HHI_GATE", "pnl_hhi"),
        ("EFFECTIVE_SYMBOL_COUNT_GATE", "effective_symbols"), ("BEST_MONTH_GATE", "best_month"),
        ("LONG_SHORT_GATE", "balanced_long_short"), ("MAX_DRAWDOWN_GATE", "max_drawdown"),
        ("SESSION_BLOCK_GATE", "positive_session_blocks"),
    ]
    return "\n".join(f"{label}={'PASS' if gates.get(key) else 'FAIL'}" for label, key in names)


def write_artifacts(bundle: dict[str, Any]) -> None:
    output = bundle["output"]
    identity = bundle["identity"]
    REPORT_PATH.write_text(_render_report(output), encoding="utf-8", newline="\n")
    MANIFEST_PATH.write_bytes(_canonical_json(output) + b"\n")


def _render_report(output: dict[str, Any]) -> str:
    lines = [
        "# CP5 G3-F1 frozen nested walk-forward execution",
        "",
        "This report contains the one permitted real-data development execution. No sealed holdout data, post-cutoff rows, prediction arrays, or fitted model files were read or written.",
        "",
        f"- Execution integrity: `{output['g3_f1_execution_integrity']}`",
        f"- Effective experiment hash: `{output['g3_f1_effective_experiment_hash']}`",
        f"- Result hash: `{output['cp5_g3_f1_execution_result_hash']}`",
        f"- Status: `{output['g3_f1_status']}`",
        f"- Budget exceeded: `{output['g3_f1_experiment_budget_exceeded']}`",
        "",
        "## Accounting",
        "",
        f"- Model specifications executed: {output['g3_f1_model_specifications_executed']}",
        f"- Policy specifications executed: {output['g3_f1_policy_specifications_executed']} ({POLICY_ID})",
        f"- Inner model fits: {output['inner_model_fits']} / 252",
        f"- Inner policy-parameter evaluations: {output['inner_policy_parameter_evaluations']} / 1260",
        f"- Outer final fits: {output['outer_final_fits']} / 28",
        f"- No-admissible outer folds: {output['no_admissible_outer_folds']}",
        f"- Zero-trade outer folds: {output['zero_trade_outer_folds']}",
        "",
    ]
    for result in output["results"]:
        metrics = result["metrics"]
        lines.extend([
            f"## {result['spec_id']}",
            "",
            f"MODEL_FAMILY={result['model_family']}",
            f"HORIZON={result['horizon_minutes']}m",
            f"ECONOMIC_TRADES={metrics['economic_trades']}",
            f"NET20_EXPECTANCY={metrics['net20_expectancy']}",
            f"NET30_EXPECTANCY={metrics['net30_expectancy']}",
            f"PF20={metrics['pf20']}",
            f"POSITIVE_OUTER_FOLDS={metrics['positive_outer_folds']}",
            f"TOP1_SYMBOL={metrics['top1_symbol']}",
            f"TOP1_SYMBOL_CONCENTRATION={metrics['top1_symbol_concentration']}",
            f"TOP3_SYMBOLS={','.join(metrics['top3_symbols'])}",
            f"TOP3_SYMBOL_CONCENTRATION={metrics['top3_symbol_concentration']}",
            f"PNL_HHI={metrics['pnl_hhi']}",
            f"EFFECTIVE_SYMBOL_COUNT={metrics['effective_symbol_count']}",
            f"BEST_MONTH_CONCENTRATION={metrics['best_month_concentration']}",
            f"LONG_TRADES={metrics['long_trades']}",
            f"SHORT_TRADES={metrics['short_trades']}",
            f"LONG_TRADE_SHARE={metrics['long_trade_share']}",
            f"SHORT_TRADE_SHARE={metrics['short_trade_share']}",
            f"LONG_NET20_EXPECTANCY={metrics['long_net20_expectancy']}",
            f"SHORT_NET20_EXPECTANCY={metrics['short_net20_expectancy']}",
            f"MAX_DRAWDOWN_20_BPS={metrics['max_drawdown_20_bps']}",
            f"TOTAL_ACTIVE_SESSION_BLOCKS={metrics['total_active_session_blocks']}",
            f"POSITIVE_SESSION_BLOCK_RATIO={metrics['positive_session_block_ratio']}",
            _gate_lines(metrics["gates"]),
            f"ALL_GATES_PASS={'YES' if metrics['gates']['all'] else 'NO'}",
            "",
            "### Outer folds",
            "",
        ])
        for fold in result["folds"]:
            lines.append(
                f"fold={fold['fold_id']} train={fold['train_from']}..{fold['train_to']} valid={fold['valid_from']}..{fold['valid_to']} "
                f"candidate={fold['selected_model_candidate']} threshold_bps={fold['selected_policy_threshold_bps']} "
                f"status={fold['inner_selection_status']} eligible={fold['validation_eligible_rows']} trades={fold['economic_trades']} "
                f"net20={fold['net20_expectancy']} pnl20={fold['net20_pnl']} net30={fold['net30_expectancy']} positive={fold['positive_fold']}"
            )
        lines.append("")
    lines.extend([
        "## Final decision",
        "",
        f"BEST_G3_F1_SPEC={output['best_g3_f1_spec']}",
        f"G3_F1_STATUS={output['g3_f1_status']}",
        f"G3_F1_PROVISIONAL_CHAMPION_SELECTED={'YES' if output['g3_f1_provisional_champion_selected'] else 'NO'}",
        f"RIDGE_ALPHA_SELECTION_COUNTS={output['ridge_alpha_selection_counts']}",
        f"LIGHTGBM_CONFIG_SELECTION_COUNTS={output['lightgbm_config_selection_counts']}",
        f"POLICY_THRESHOLD_SELECTION_COUNTS={output['policy_threshold_selection_counts']}",
        "",
        "SEALED_FINAL_STATE=SEALED_LOCKED",
        "SEALED_UNSEAL_COUNT=0",
        "SEALED_ECONOMIC_CONTENT_ACCESSED=NO",
        "POST_CUTOFF_DATA_USED=NO",
        "EDGE_PROVEN=NO",
        "PAPER_AUTO_READY=NO",
        "",
    ])
    return "\n".join(lines)


__all__ = ["execute", "write_artifacts", "verify_execution_integrity"]
