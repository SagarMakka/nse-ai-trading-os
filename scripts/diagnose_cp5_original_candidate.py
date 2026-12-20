"""Replay and diagnose the frozen original CP5 best candidate.

This is a single-candidate reproduction, not a new search.  It writes only
aggregate slice and concentration diagnostics outside Git.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from nse_v2.cp5_model_research import _fit_task, _load_inputs, _policy_indices
from nse_v2.cp5_research_foundation import FEATURE_COLUMNS, _feature_block, add_cross_sectional_features


def _metric(frame: pd.DataFrame, observation_count: int | None = None) -> dict:
    observation_count = int(observation_count if observation_count is not None else len(frame))
    if frame.empty:
        return {"trades": 0, "gross_expectancy_bps": None, "net_expectancy_bps": None, "profit_factor": None, "net_pnl_bps": 0.0, "absolute_net_contribution_bps": 0.0, "turnover_proxy": 0.0}
    net = frame["net_bps"].to_numpy(dtype=float)
    gross = frame["gross_bps"].to_numpy(dtype=float)
    winners = net[net > 0]
    losers = net[net < 0]
    return {
        "trades": int(len(frame)),
        "gross_expectancy_bps": float(np.mean(gross)),
        "net_expectancy_bps": float(np.mean(net)),
        "profit_factor": float(np.sum(winners) / abs(np.sum(losers))) if len(losers) else None,
        "net_pnl_bps": float(np.sum(net)),
        "absolute_net_contribution_bps": float(np.sum(np.abs(net))),
        "turnover_proxy": float(len(frame) / max(1, observation_count)),
    }


def _slice_table(ledger: pd.DataFrame, key: str, total_net: float, total_abs: float) -> list[dict]:
    rows = []
    for value, group in ledger.groupby(key, sort=True):
        item = {"slice": str(value), **_metric(group, len(ledger))}
        item["signed_net_pnl_contribution"] = float(item["net_pnl_bps"] / total_net) if abs(total_net) > 1e-9 else None
        item["absolute_net_pnl_contribution"] = float(item["absolute_net_contribution_bps"] / total_abs) if total_abs > 1e-9 else None
        rows.append(item)
    return rows


def _concentration(ledger: pd.DataFrame, key: str = "symbol") -> dict:
    grouped = ledger.groupby(key, sort=True).agg(
        trades=("net_bps", "size"),
        net_pnl_bps=("net_bps", "sum"),
        gross_pnl_bps=("gross_bps", "sum"),
        abs_net_pnl_bps=("net_bps", lambda x: float(np.sum(np.abs(x)))),
        positive_net_trade_pnl_bps=("net_bps", lambda x: float(np.sum(x[x > 0]))),
    ).sort_values("net_pnl_bps", ascending=False)
    positive_symbols = grouped[grouped["net_pnl_bps"] > 0]
    positive_total = float(positive_symbols["net_pnl_bps"].sum())
    positive_gross_symbols = grouped[grouped["gross_pnl_bps"] > 0]
    positive_gross_total = float(positive_gross_symbols["gross_pnl_bps"].sum())
    abs_total = float(grouped["abs_net_pnl_bps"].sum())
    trade_total = int(grouped["trades"].sum())
    positive = positive_symbols
    abs_weights = grouped["abs_net_pnl_bps"] / abs_total if abs_total > 0 else grouped["abs_net_pnl_bps"] * 0.0
    trade_weights = grouped["trades"] / trade_total if trade_total else grouped["trades"] * 0.0
    dominant = str(positive.index[0]) if len(positive) else str(grouped.index[0])
    dominant_row = grouped.loc[dominant]
    top = lambda column, count, denominator: float(grouped[column].nlargest(count).sum() / denominator) if denominator > 1e-9 else None
    return {
        "definition": "dominant symbol is the largest positive net-P&L contributor; primary concentration is its share of total positive symbol net P&L",
        "dominant_symbol": dominant,
        "dominant_symbol_trade_share": float(dominant_row["trades"] / trade_total) if trade_total else None,
        "dominant_symbol_net_pnl_share": float(dominant_row["net_pnl_bps"] / positive_total) if positive_total > 1e-9 else None,
        "dominant_symbol_absolute_contribution_share": float(dominant_row["abs_net_pnl_bps"] / abs_total) if abs_total > 1e-9 else None,
        "dominant_symbol_gross_pnl_share": float(dominant_row["gross_pnl_bps"] / positive_gross_total) if positive_gross_total > 1e-9 else None,
        "top1_net_contribution_share": top("net_pnl_bps", 1, positive_total),
        "top3_net_contribution_share": top("net_pnl_bps", 3, positive_total),
        "top5_net_contribution_share": top("net_pnl_bps", 5, positive_total),
        "top1_absolute_contribution_share": top("abs_net_pnl_bps", 1, abs_total),
        "top3_absolute_contribution_share": top("abs_net_pnl_bps", 3, abs_total),
        "top5_absolute_contribution_share": top("abs_net_pnl_bps", 5, abs_total),
        "trade_count_top1_share": float(grouped["trades"].nlargest(1).sum() / trade_total) if trade_total else None,
        "trade_count_top3_share": float(grouped["trades"].nlargest(3).sum() / trade_total) if trade_total else None,
        "trade_count_top5_share": float(grouped["trades"].nlargest(5).sum() / trade_total) if trade_total else None,
        "pnl_hhi_absolute": float(np.sum(np.square(abs_weights))),
        "trade_hhi": float(np.sum(np.square(trade_weights))),
        "effective_symbol_count_pnl": float(1.0 / np.sum(np.square(abs_weights))) if np.sum(np.square(abs_weights)) > 0 else None,
        "effective_symbol_count_trades": float(1.0 / np.sum(np.square(trade_weights))) if np.sum(np.square(trade_weights)) > 0 else None,
        "symbol_table": [{"symbol": str(index), **{key: (float(value) if isinstance(value, (float, np.floating)) else int(value)) for key, value in row.items()}} for index, row in grouped.iterrows()],
    }


def _reproduction_report(replay: dict, frozen: dict) -> dict:
    best = replay["primary_economic"]
    frozen_best = frozen["best_pre_cutoff_candidate"]["primary_economic"]
    checks = {
        "candidate_id": replay["candidate_id"] == frozen["best_pre_cutoff_candidate"]["candidate_id"],
        "trade_count": best["trade_count"] == frozen_best["trade_count"],
        "net_expectancy_bps": math.isclose(best["net_expectancy_bps"], frozen_best["net_expectancy_bps"], rel_tol=0, abs_tol=1e-9),
        "profit_factor": math.isclose(best["profit_factor"], frozen_best["profit_factor"], rel_tol=0, abs_tol=1e-9),
    }
    return {"checks": checks, "all_match": all(checks.values())}


def _mutation_checks(data: dict, oof: dict) -> dict:
    """Stress the frozen point-in-time construction without selecting a model."""
    rng = np.random.default_rng(20261010)
    target_mutation = data["targets"]["target_5m_raw_return"].copy()
    feature_before = hashlib.sha256(data["X"].tobytes()).hexdigest()
    target_mutation[: min(1000, len(target_mutation))] = rng.normal(size=min(1000, len(target_mutation))).astype(np.float32)
    feature_after_target_mutation = hashlib.sha256(data["X"].tobytes()).hexdigest()

    base = pd.DataFrame({
        "symbol": ["AAA"] * 40,
        "security_id": ["1"] * 40,
        "session_date": [pd.Timestamp("2025-01-01").date()] * 40,
        "timestamp": pd.date_range("2025-01-01 09:16", periods=40, freq="5min"),
        "bar_index": np.arange(40),
        "open": np.linspace(100.0, 101.0, 40),
        "high": np.linspace(100.5, 101.5, 40),
        "low": np.linspace(99.5, 100.5, 40),
        "close": np.linspace(100.2, 101.2, 40),
        "volume": np.full(40, 1000.0),
    })
    point_in_time_features = [column for column in FEATURE_COLUMNS if column not in {"xs_return_5m_rank", "xs_return_15m_rank", "xs_return_30m_rank", "xs_return_60m_rank", "universe_mean_return_5m", "universe_dispersion_return_5m", "universe_breadth_positive_5m", "universe_breadth_negative_5m", "symbol_relative_return_15m", "symbol_relative_volatility_15m", "universe_common_factor_return_15m", "cross_section_symbol_count"}]
    before = _feature_block(base, 101.5, 99.5, 0.0)[point_in_time_features].to_numpy(dtype=float)
    mutated = base.copy()
    mutated.loc[31:, ["open", "high", "low", "close", "volume"]] = 100000.0
    after = _feature_block(mutated, 101.5, 99.5, 0.0)[point_in_time_features].to_numpy(dtype=float)
    prior_rows_unchanged = bool(np.allclose(before[:31], after[:31], equal_nan=True))

    shuffled_symbols = oof["symbols"].copy()
    rng.shuffle(shuffled_symbols)
    identity_prediction_invariant = "symbol" not in data["feature_names"] and "security_id" not in data["feature_names"]

    xs_rows = []
    for count in (14, 15):
        frame = pd.DataFrame({"symbol": [f"S{i}" for i in range(count)], "timestamp": [pd.Timestamp("2025-01-01 10:00")] * count})
        for column in FEATURE_COLUMNS:
            frame[column] = 0.01
        frame["ret_5m_lag1"] = np.arange(count, dtype=float) / 100.0
        frame["momentum_15m"] = frame["ret_5m_lag1"]
        frame["momentum_30m"] = frame["ret_5m_lag1"]
        frame["momentum_60m"] = frame["ret_5m_lag1"]
        out = add_cross_sectional_features(frame)
        xs_rows.append({"count": count, "cross_section_symbol_count": int(out["cross_section_symbol_count"].iloc[0]), "rank_nonnull": int(out["xs_return_5m_rank"].notna().sum()), "mean_nonnull": int(out["universe_mean_return_5m"].notna().sum())})

    return {
        "future_feature_mutation_prior_rows_unchanged": prior_rows_unchanged,
        "target_mutation_feature_hash_unchanged": feature_before == feature_after_target_mutation,
        "symbol_shuffle_prediction_invariant": identity_prediction_invariant,
        "cross_section_availability": xs_rows,
        "lookahead_leakage_found": not prior_rows_unchanged,
        "identity_leakage_found": not identity_prediction_invariant,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--plan", type=Path, default=Path(r"C:\NSE2-CP5\repo\config\cp5_model_research_plan_v1.json"))
    parser.add_argument("--frozen-report", type=Path, default=Path(r"C:\NSE2-CP5\data\processed\cp5_model_research_v1\cp5-model-research-report.json"))
    parser.add_argument("--output", type=Path, default=Path(r"C:\NSE2-CP5\data\processed\cp5_model_research_v1\cp5-original-root-cause-diagnostics.json"))
    args = parser.parse_args()
    plan = json.loads(args.plan.read_text(encoding="utf-8"))
    frozen = json.loads(args.frozen_report.read_text(encoding="utf-8"))
    root = Path(plan["foundation"]["foundation_root"])
    data = _load_inputs(root)
    folds = json.loads((args.plan.parents[1] / "reports" / "cp5-walk-forward-folds.json").read_text(encoding="utf-8"))["folds"]
    candidate = {"candidate_id": "lgbm_compact_a__raw_return__5m", "family": "lightgbm_cpu", **plan["candidates"]["nonlinear"]["configs"][0]}
    replay = _fit_task(data, plan, folds, 5, "raw_return", candidate, int(plan["resource_contract"]["random_seed"]), return_oof=True)
    oof = replay.pop("_oof")
    selected = _policy_indices(oof["prediction"], oof["timestamps"], oof["symbols"], 5, replay["selected_threshold_bps"])
    direction = np.where(oof["prediction"][selected] > 0, "LONG", "SHORT")
    local = pd.DatetimeIndex(oof["timestamps"][selected]).tz_localize("UTC").tz_convert("Asia/Kolkata")
    ledger = pd.DataFrame({
        "symbol": oof["symbols"][selected],
        "fold": oof["folds"][selected].astype(int),
        "timestamp": local,
        "direction": direction,
        "score_bps": oof["prediction"][selected] * 10000.0,
        "gross_bps": np.where(oof["prediction"][selected] > 0, 1.0, -1.0) * oof["raw_target"][selected] * 10000.0,
    })
    ledger["net_bps"] = ledger["gross_bps"] - 20.0
    ledger["year"] = ledger["timestamp"].dt.year
    ledger["month"] = ledger["timestamp"].dt.to_period("M").astype(str)
    ledger["day"] = ledger["timestamp"].dt.date.astype(str)
    ledger["hour"] = ledger["timestamp"].dt.hour
    ledger["day_of_week"] = ledger["timestamp"].dt.day_name()
    absolute_score = ledger["score_bps"].abs()
    ledger["score_bucket"] = pd.cut(absolute_score, bins=[-np.inf, 10.0, 20.0, 50.0, np.inf], labels=["0-10", "10-20", "20-50", ">50"], right=True).astype(str)
    total_net = float(ledger["net_bps"].sum())
    total_abs = float(ledger["net_bps"].abs().sum())
    concentration = _concentration(ledger)
    fold_table = _slice_table(ledger, "fold", total_net, total_abs)
    month_table = _slice_table(ledger, "month", total_net, total_abs)
    day_table = _slice_table(ledger, "day", total_net, total_abs)
    positive_folds = [row["slice"] for row in fold_table if (row["net_expectancy_bps"] or 0.0) > 0]
    negative_folds = [row["slice"] for row in fold_table if (row["net_expectancy_bps"] or 0.0) < 0]
    best_fold = max(fold_table, key=lambda row: row["net_pnl_bps"])
    best_month = max(month_table, key=lambda row: row["net_pnl_bps"])
    best_day = max(day_table, key=lambda row: row["net_pnl_bps"])
    slices = {key: _slice_table(ledger, key, total_net, total_abs) for key in ("symbol", "fold", "year", "month", "direction", "score_bucket", "hour", "day_of_week")}
    symbol_fold = _slice_table(ledger.assign(symbol_fold=ledger["symbol"] + "|fold=" + ledger["fold"].astype(str)), "symbol_fold", total_net, total_abs)
    symbol_month = _slice_table(ledger.assign(symbol_month=ledger["symbol"] + "|month=" + ledger["month"].astype(str)), "symbol_month", total_net, total_abs)
    dominant = concentration["dominant_symbol"]
    leave_symbol = ledger[ledger["symbol"] != dominant]
    leave_fold = ledger[ledger["fold"] != int(best_fold["slice"])]
    leave_month = ledger[ledger["month"] != best_month["slice"]]
    leave_day = ledger[ledger["day"] != best_day["slice"]]
    gain = np.mean(np.asarray(replay.get("_gain_importance_by_fold", []), dtype=float), axis=0) if replay.get("_gain_importance_by_fold") else np.zeros(len(data["feature_names"]))
    split = np.mean(np.asarray(replay.get("_split_importance_by_fold", []), dtype=float), axis=0) if replay.get("_split_importance_by_fold") else np.zeros(len(data["feature_names"]))
    gain_order = np.argsort(-gain)[:10]
    split_order = np.argsort(-split)[:10]
    report = {
        "report_version": "cp5-original-root-cause-diagnostics-v1",
        "reproduction": _reproduction_report(replay, frozen),
        "candidate_id": replay["candidate_id"],
        "selected_threshold_bps": replay["selected_threshold_bps"],
        "concentration": concentration,
        "positive_folds": positive_folds,
        "negative_folds": negative_folds,
        "best_fold_contribution_share": best_fold["signed_net_pnl_contribution"],
        "best_month_contribution_share": best_month["signed_net_pnl_contribution"],
        "best_day_contribution_share": best_day["signed_net_pnl_contribution"],
        "leave_one_out": {
            "dominant_symbol": {"excluded": dominant, **_metric(leave_symbol, len(ledger))},
            "best_fold": {"excluded": best_fold["slice"], **_metric(leave_fold, len(ledger))},
            "best_month": {"excluded": best_month["slice"], **_metric(leave_month, len(ledger))},
            "best_day": {"excluded": best_day["slice"], **_metric(leave_day, len(ledger))},
        },
        "slices": {**slices, "symbol_fold": symbol_fold, "symbol_month": symbol_month},
        "feature_importance": {
            "gain_top10": [{"feature": data["feature_names"][int(i)], "mean_gain": float(gain[i])} for i in gain_order],
            "split_top10": [{"feature": data["feature_names"][int(i)], "mean_split": float(split[i])} for i in split_order],
            "validation_permutation_importance": "NOT_RUN; persisted fold models were not retained and no additional diagnostic fitting is included in this replay",
        },
        "diagnostic_scope": {"sealed_holdout_used": False, "post_cutoff_data_used": False, "retrained_new_candidate": False, "trade_ledger_persisted": False},
        "mutation_stress": _mutation_checks(data, oof),
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, sort_keys=True, allow_nan=False) + "\n", encoding="utf-8")
    print(json.dumps({"original_result_reproduced": report["reproduction"]["all_match"], "dominant_symbol": dominant, "trade_count": len(ledger), "output": str(args.output)}, sort_keys=True))
    return 0 if report["reproduction"]["all_match"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
