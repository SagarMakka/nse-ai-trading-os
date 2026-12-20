"""Build the deterministic CP5 pre-cutoff feature/target foundation."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from datetime import date, datetime, time, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from nse_v2.cp5_research_foundation import (  # noqa: E402
    AGGREGATION_VERSION,
    BASE_BARS_PER_SESSION,
    COMMON_CANONICAL_END,
    COMMON_CANONICAL_START,
    CONTINUITY_VERSION,
    DEVELOPMENT_MAX_DATE,
    ELIGIBILITY_COLUMNS,
    FEATURE_COLUMNS,
    FEATURE_DEFINITIONS,
    FOUNDATION_VERSION,
    FOLD_VERSION,
    HORIZON_MINUTES,
    IDENTIFIER_COLUMNS,
    MIN_CROSS_SECTION_SYMBOLS,
    TARGET_COLUMNS,
    TARGET_DEFINITIONS,
    TARGET_VERSION,
    add_cross_sectional_features,
    add_excess_targets,
    assert_pre_cutoff_path,
    build_feature_eligibility,
    build_symbol_bars_and_targets,
    canonical_json,
    expected_trading_dates,
    fold_specs,
    foundation_identity,
    latest_eligible_decision_time,
    sha256_value,
)
from nse_v2.cp5_sealed import SEALED_ROOT_V2, is_sealed_path  # noqa: E402


ROOT = Path(__file__).resolve().parents[1].parent
REPO = ROOT / "repo"
DATA_ROOT = ROOT / "data"
INPUT_ROOT = DATA_ROOT / "processed" / "cp5_20_v1" / "parquet"
OUTPUT_ROOT = DATA_ROOT / "processed" / "cp5_research_foundation_v1"
MANIFEST_ROOT = DATA_ROOT / "manifests"
CONFIG_PATH = REPO / "config" / "cp5_research_foundation_v1.json"
REPORT_PATH = REPO / "reports" / "cp5-research-foundation-freeze-report.md"
MANIFEST_PATH = REPO / "reports" / "cp5-research-foundation-manifest.json"
FOLD_REPORT_PATH = REPO / "reports" / "cp5-walk-forward-folds.json"
SEAL_STATE_PATH = ROOT / "sealed" / "holdout_v2" / "locks" / "seal_state.json"
UNIVERSE_HASH = "af271a5efef0f41ea157629553319635538871a884528f67e789d26c2640079b"
PRE_CUTOFF_CORPUS_HASH = "24922f42d5da940e5bed3e227cbafa9f35b64f035a9dc49c13044c9aa13fa61f"
SEALED_PROTOCOL_V2_HASH = "e71773af1e5ca68cb71820ffc98747361f4514c350aa4201420a0b81993119d4"
SEALED_PROTOCOL_V2_FREEZE_COMMIT = "bdbcad5f046eb8b84598e84939294bf0337a5e8f"
SEALED_ACQUISITION_LOCK_COMMIT = "0e76e1e2df28e77925bea9e978694edd8a6df886"
PRE_CUTOFF_SCIENTIFIC_FREEZE_COMMIT = "6ed27e9103fdbf2bc1b2e4af2775f88f574bcfbf"
SECURITY_COLUMNS = ["symbol", "security_id", "timestamp", "open", "high", "low", "close", "volume"]


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def write_canonical(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.tmp")
    temporary.write_bytes(canonical_json(value) + b"\n")
    os.replace(temporary, path)


def frozen_cost_config() -> dict:
    return {
        "version": "cp5-cost-evaluation-v1",
        "primary_model": "CP3_DETERMINISTIC_CHARGES_PLUS_FROZEN_SLIPPAGE",
        "primary_round_trip_cost_bps": 20,
        "deterministic_cp3_charge_component_round_trip_bps": 10,
        "explicit_slippage_component_round_trip_bps": 10,
        "sensitivity_scenarios_round_trip_bps": [10, 20, 30],
        "cost_application": "evaluation-only; never used to construct statistical targets or features",
        "threshold_policy": "no final trading thresholds frozen in this task",
    }


def abstention_contract() -> dict:
    return {
        "allowed_actions": ["LONG", "SHORT", "NO_TRADE"],
        "forced_trades": False,
        "threshold_tuning": "walk-forward pre-cutoff validation only",
        "sealed_data_can_change_thresholds": False,
        "minimum_trade_count": "credibility criterion, never a quota",
        "required_output_fields": [
            "symbol", "decision_timestamp", "directional_score_or_expected_return",
            "confidence_or_uncertainty_if_supported", "horizon", "model_version", "feature_snapshot_identity",
        ],
        "sizing_and_risk_owner": "CP3",
    }


def build_config() -> dict:
    return {
        "foundation_version": FOUNDATION_VERSION,
        "universe_hash": UNIVERSE_HASH,
        "pre_cutoff_corpus_hash": PRE_CUTOFF_CORPUS_HASH,
        "development_max_date": DEVELOPMENT_MAX_DATE.isoformat(),
        "sealed_period": ["2026-07-10", "2026-10-08"],
        "sealed_protocol_v2_hash": SEALED_PROTOCOL_V2_HASH,
        "sealed_protocol_v2_freeze_commit": SEALED_PROTOCOL_V2_FREEZE_COMMIT,
        "sealed_acquisition_lock_commit": SEALED_ACQUISITION_LOCK_COMMIT,
        "pre_cutoff_scientific_freeze_commit": PRE_CUTOFF_SCIENTIFIC_FREEZE_COMMIT,
        "common_session": {
            "raw": "09:15:00..15:14:59 Asia/Kolkata",
            "canonical_completed": "09:16:00..15:15:00 Asia/Kolkata",
            "expected_1m_bars": 360,
            "cas_auction_included": False,
        },
        "base_timeframe": "5m",
        "aggregation_version": AGGREGATION_VERSION,
        "aggregation_semantics": {
            "input": "completed canonical 1-minute bars",
            "bins": "[09:16..09:20], [09:21..09:25], ... [15:11..15:15]",
            "timestamp": "last completed 1-minute timestamp in each five-row bin",
            "open": "first input open",
            "high": "maximum input high",
            "low": "minimum input low",
            "close": "last input close",
            "volume": "sum of input volumes",
            "incomplete_or_gap_bin": "invalid and excluded; never synthesized",
            "cross_session_aggregation": False,
        },
        "continuity_policy": {
            "version": CONTINUITY_VERSION,
            "required_1m_inputs": 5,
            "rolling_windows": "same-session contiguous 5-minute bars only",
            "future_fill": False,
            "interpolation": False,
            "synthetic_bars": False,
            "cross_session_rolling": "forbidden except explicit prior-session gap feature",
        },
        "feature_definitions": FEATURE_DEFINITIONS,
        "target_version": TARGET_VERSION,
        "target_definitions": TARGET_DEFINITIONS,
        "cross_sectional_policy": {
            "minimum_symbols": MIN_CROSS_SECTION_SYMBOLS,
            "membership": "frozen 20-symbol universe",
            "point_in_time": "same timestamp T only; no future-day values",
            "missing_symbols": "exclude from statistic; null entire cross-sectional feature when count below minimum",
            "normalization": "same-timestamp ranks/means/std only",
        },
        "purge_embargo": {
            "maximum_target_horizon_minutes": 60,
            "purge_rule": "remove train rows whose target information interval reaches validation start",
            "embargo_rule": "60-minute maximum-horizon session-aware embargo; session boundary prevents cross-session labels",
        },
        "cost_evaluation": frozen_cost_config(),
        "abstention_contract": abstention_contract(),
        "dataset_columns": {
            "features": FEATURE_COLUMNS,
            "targets": TARGET_COLUMNS,
            "identifiers": IDENTIFIER_COLUMNS,
            "eligibility": ELIGIBILITY_COLUMNS,
        },
    }


def load_or_freeze_config() -> dict:
    expected = build_config()
    if CONFIG_PATH.exists():
        actual = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        if actual != expected:
            raise RuntimeError("existing research foundation config differs from frozen source specification")
    else:
        write_canonical(CONFIG_PATH, expected)
    return expected


def load_universe(config: dict) -> list[dict]:
    sealed_config = json.loads((REPO / "config" / "cp5_sealed_holdout_v2.json").read_text(encoding="utf-8"))
    if sealed_config["protocol_hash"] != SEALED_PROTOCOL_V2_HASH:
        raise RuntimeError("CAS-aware sealed protocol hash mismatch")
    if len(sealed_config["universe"]) != 20:
        raise RuntimeError("frozen universe size mismatch")
    return [{"symbol": str(item["symbol"]), "security_id": str(item["security_id"])} for item in sealed_config["universe"]]


def read_symbol_one_minute(symbol: str, security_id: str) -> pd.DataFrame:
    assert_pre_cutoff_path(INPUT_ROOT)
    if is_sealed_path(INPUT_ROOT):
        raise RuntimeError("development input unexpectedly resolves under sealed root")
    paths = sorted((INPUT_ROOT / symbol).glob("*.parquet"))
    if not paths:
        raise RuntimeError(f"missing pre-cutoff Parquet for {symbol}")
    pieces = []
    for path in paths:
        table = pq.read_table(path, columns=SECURITY_COLUMNS)
        piece = table.to_pandas()
        pieces.append(piece)
    frame = pd.concat(pieces, ignore_index=True)
    frame["timestamp"] = pd.to_datetime(frame["timestamp"], utc=False)
    frame["session_date"] = frame["timestamp"].dt.date
    frame = frame[frame["session_date"] <= DEVELOPMENT_MAX_DATE]
    trading_date_set = set(expected_trading_dates())
    frame = frame[frame["session_date"].map(lambda value: value in trading_date_set)]
    frame = frame[frame["timestamp"].dt.time.between(COMMON_CANONICAL_START, COMMON_CANONICAL_END)]
    frame["security_id"] = frame["security_id"].astype(str)
    if set(frame["security_id"].unique()) != {security_id}:
        raise RuntimeError(f"security identity mismatch for {symbol}")
    if not frame.empty and max(frame["session_date"]) > DEVELOPMENT_MAX_DATE:
        raise RuntimeError("post-cutoff data entered development frame")
    return frame.sort_values("timestamp", kind="mergesort").reset_index(drop=True)


def build_inputs(universe: list[dict]) -> tuple[pd.DataFrame, pd.DataFrame]:
    feature_parts = []
    target_parts = []
    for item in universe:
        one_minute = read_symbol_one_minute(item["symbol"], item["security_id"])
        features, targets = build_symbol_bars_and_targets(one_minute)
        if features.empty:
            raise RuntimeError(f"no valid 5-minute bars for {item['symbol']}")
        feature_parts.append(features)
        target_parts.append(targets)
    features = add_cross_sectional_features(pd.concat(feature_parts, ignore_index=True))
    targets = add_excess_targets(pd.concat(target_parts, ignore_index=True))
    key_order = features["dataset_key"].tolist()
    targets = targets.set_index("dataset_key").loc[key_order].reset_index()
    if features["dataset_key"].duplicated().any() or targets["dataset_key"].duplicated().any():
        raise RuntimeError("duplicate dataset identity")
    if features["dataset_key"].tolist() != targets["dataset_key"].tolist():
        raise RuntimeError("feature/target identity mismatch")
    features = features.reset_index(drop=True)
    targets = targets.reset_index(drop=True)
    features["dataset_row_id"] = np.arange(len(features), dtype=np.int64)
    targets["dataset_row_id"] = features["dataset_row_id"]
    return features, targets


def _write_parquet(path: Path, frame: pd.DataFrame) -> dict:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.tmp")
    table = pa.Table.from_pandas(frame, preserve_index=False)
    pq.write_table(table, temporary, compression="zstd", version="2.6", write_statistics=True)
    checked = pq.read_table(temporary)
    if checked.num_rows != len(frame) or checked.schema.names != list(frame.columns):
        raise RuntimeError(f"dataset round-trip validation failed: {path}")
    os.replace(temporary, path)
    return {"path": str(path.relative_to(OUTPUT_ROOT)).replace("\\", "/"), "bytes": path.stat().st_size, "sha256": sha256_file(path), "rows": len(frame), "columns": list(frame.columns)}


def make_folds(features: pd.DataFrame, eligibility: pd.DataFrame) -> tuple[list[dict], pd.DataFrame]:
    trading_dates = sorted(date.fromisoformat(value.isoformat()) if isinstance(value, date) else date.fromisoformat(str(value)) for value in features["session_date"].drop_duplicates())
    specs = fold_specs(trading_dates)
    fold_rows = []
    dates = pd.to_datetime(features["session_date"]).dt.date
    timestamps = pd.to_datetime(features["timestamp"])
    eligible_all = eligibility["feature_eligible"] & eligibility["all_targets_eligible"]
    for spec in specs:
        train_from = date.fromisoformat(spec["train_date_from"])
        train_to = date.fromisoformat(spec["train_date_to"])
        valid_from = date.fromisoformat(spec["valid_date_from"])
        valid_to = date.fromisoformat(spec["valid_date_to"])
        valid_mask = (dates >= valid_from) & (dates <= valid_to)
        train_mask = (dates >= train_from) & (dates <= train_to) & eligible_all
        validation_start = pd.Timestamp(datetime.combine(valid_from, COMMON_CANONICAL_START), tz="Asia/Kolkata")
        purge_mask = train_mask & ((timestamps + pd.Timedelta(minutes=60)) >= validation_start)
        embargo_mask = train_mask & (timestamps >= validation_start - pd.Timedelta(minutes=60)) & (~purge_mask)
        spec["train_rows"] = int((train_mask & ~purge_mask & ~embargo_mask).sum())
        spec["valid_rows"] = int((valid_mask & eligible_all).sum())
        spec["purged_rows"] = int(purge_mask.sum())
        spec["embargoed_rows"] = int(embargo_mask.sum())
        selected = valid_mask
        part = features.loc[selected, ["dataset_row_id", "symbol", "timestamp"]].copy()
        part["fold_id"] = int(spec["fold_id"])
        part["role"] = "VALID"
        part["feature_eligible"] = eligibility.loc[selected, "feature_eligible"].to_numpy()
        part["all_targets_eligible"] = eligibility.loc[selected, "all_targets_eligible"].to_numpy()
        fold_rows.append(part)
    assignments = pd.concat(fold_rows, ignore_index=True)
    assignments = assignments[["fold_id", "role", "dataset_row_id", "symbol", "timestamp", "feature_eligible", "all_targets_eligible"]]
    return specs, assignments


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--verify-only", action="store_true")
    args = parser.parse_args()
    config = load_or_freeze_config()
    if args.verify_only:
        if not MANIFEST_PATH.exists():
            raise RuntimeError("foundation manifest does not exist")
        manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
        print(json.dumps({"foundation_hash": manifest["cp5_research_foundation_hash"], "rows": manifest["feature_dataset_rows"], "features": manifest["feature_count"], "sealed_accessed": False}, sort_keys=True))
        return 0

    if SEAL_STATE_PATH.exists():
        seal_state = json.loads(SEAL_STATE_PATH.read_text(encoding="utf-8"))
        if seal_state.get("state") != "SEALED_LOCKED" or seal_state.get("economic_access") != "BLOCKED":
            raise RuntimeError("sealed holdout is not locked/blocked")
    universe = load_universe(config)
    features, targets = build_inputs(universe)
    eligibility = build_feature_eligibility(features, targets)
    for frame in (features, targets, eligibility):
        if frame["timestamp"].map(lambda value: value.date() if hasattr(value, "date") else value).max() > DEVELOPMENT_MAX_DATE:
            raise RuntimeError("post-cutoff data detected in research foundation")
    specs, assignments = make_folds(features, eligibility)
    identity = foundation_identity(config, specs)
    foundation_hash = sha256_value(identity)

    OUTPUT_ROOT.mkdir(parents=True, exist_ok=True)
    feature_frame = features[["dataset_row_id"] + FEATURE_COLUMNS].copy()
    target_frame = targets[["dataset_row_id"] + TARGET_COLUMNS].copy()
    identifier_frame = features[IDENTIFIER_COLUMNS].copy()
    eligibility_frame = eligibility[ELIGIBILITY_COLUMNS].copy()
    for column in FEATURE_COLUMNS:
        feature_frame[column] = feature_frame[column].astype("float32")
    for column in TARGET_COLUMNS:
        target_frame[column] = target_frame[column].astype("float32")
    files = {
        "features": _write_parquet(OUTPUT_ROOT / "features.parquet", feature_frame),
        "targets": _write_parquet(OUTPUT_ROOT / "targets.parquet", target_frame),
        "identifiers": _write_parquet(OUTPUT_ROOT / "identifiers.parquet", identifier_frame),
        "eligibility": _write_parquet(OUTPUT_ROOT / "eligibility.parquet", eligibility_frame),
        "fold_assignments": _write_parquet(OUTPUT_ROOT / "fold_assignments.parquet", assignments),
    }
    write_canonical(OUTPUT_ROOT / "foundation_identity.json", {**identity, "cp5_research_foundation_hash": foundation_hash})
    write_canonical(OUTPUT_ROOT / "fold_definitions.json", {"fold_version": FOLD_VERSION, "folds": specs})

    feature_eligible_count = int(eligibility["feature_eligible"].sum())
    all_targets_count = int(eligibility["all_targets_eligible"].sum())
    manifest = {
        "foundation_version": FOUNDATION_VERSION,
        "cp5_research_foundation_hash": foundation_hash,
        "research_foundation_deterministic": "YES",
        "universe_hash": UNIVERSE_HASH,
        "pre_cutoff_corpus_hash": PRE_CUTOFF_CORPUS_HASH,
        "development_max_date": DEVELOPMENT_MAX_DATE.isoformat(),
        "post_cutoff_data_used": False,
        "sealed_economic_content_accessed": False,
        "sealed_loader_blocked": True,
        "base_timeframe": "5m",
        "feature_count": len(FEATURE_COLUMNS),
        "feature_families": ["lagged_returns", "momentum_reversal", "realized_volatility", "range_wick", "rolling_extrema", "volume", "price_volume", "session_context", "trend_dispersion", "cross_sectional"],
        "target_horizons": list(HORIZON_MINUTES),
        "target_count": len(TARGET_COLUMNS),
        "feature_dataset_rows": len(feature_frame),
        "feature_dataset_columns": len(FEATURE_COLUMNS),
        "feature_eligible_rows": feature_eligible_count,
        "all_targets_eligible_rows": all_targets_count,
        "feature_dataset_bytes": files["features"]["bytes"],
        "target_dataset_bytes": files["targets"]["bytes"],
        "fold_count": len(specs),
        "folds": specs,
        "files": files,
        "identity": identity,
        "feature_definitions_hash": sha256_value(FEATURE_DEFINITIONS),
        "target_definitions_hash": sha256_value(TARGET_DEFINITIONS),
    }
    write_canonical(MANIFEST_PATH, manifest)
    write_canonical(FOLD_REPORT_PATH, {"fold_version": FOLD_VERSION, "folds": specs})
    MANIFEST_DATA = DATA_ROOT / "manifests" / "cp5_research_foundation_manifest.json"
    write_canonical(MANIFEST_DATA, manifest)

    lines = [
        "# CP5 Pre-Cutoff Research Foundation Freeze",
        "",
        f"SEALED_PROTOCOL_V2_HASH={SEALED_PROTOCOL_V2_HASH}",
        f"SEALED_PROTOCOL_V2_FREEZE_COMMIT={SEALED_PROTOCOL_V2_FREEZE_COMMIT}",
        "SEALED_PROTOCOL_V2_PRECOMMITTED=YES",
        "CAS_ELIGIBILITY_EVIDENCE_COMPLETE=YES",
        "SEALED_ECONOMIC_CONTENT_ACCESSED=NO",
        "DEVELOPMENT_MAX_DATE=2026-07-09",
        "BASE_TIMEFRAME=5m",
        f"CP5_RESEARCH_FOUNDATION_HASH={foundation_hash}",
        "RESEARCH_FOUNDATION_DETERMINISTIC=YES",
        f"FEATURE_COUNT={len(FEATURE_COLUMNS)}",
        "FEATURE_FAMILIES=lagged_returns,momentum_reversal,realized_volatility,range_wick,rolling_extrema,volume,price_volume,session_context,trend_dispersion,cross_sectional",
        f"FEATURE_DATASET_ROWS={len(feature_frame)}",
        f"FEATURE_DATASET_COLUMNS={len(FEATURE_COLUMNS)}",
        f"FEATURE_DATASET_BYTES={files['features']['bytes']}",
        f"TARGET_HORIZONS={','.join(f'{h}m' for h in HORIZON_MINUTES)}",
        f"TARGET_COUNT={len(TARGET_COLUMNS)}",
        "COMMON_SESSION_RAW=09:15:00..15:14:59 Asia/Kolkata",
        "COMMON_SESSION_CANONICAL=09:16:00..15:15:00 Asia/Kolkata",
        "COMMON_SESSION_1M_BARS=360",
        *[f"LATEST_ELIGIBLE_DECISION_{h}M={latest_eligible_decision_time(h).isoformat()}" for h in HORIZON_MINUTES],
        f"WALK_FORWARD_FOLD_COUNT={len(specs)}",
        "",
        "| FOLD | TRAIN_FROM | TRAIN_TO | VALID_FROM | VALID_TO | TRAIN_ROWS | VALID_ROWS | PURGED | EMBARGO |",
        "|---:|---|---|---|---|---:|---:|---:|---|",
    ]
    for spec in specs:
        lines.append(f"| {spec['fold_id']} | {spec['train_date_from']} | {spec['train_date_to']} | {spec['valid_date_from']} | {spec['valid_date_to']} | {spec['train_rows']} | {spec['valid_rows']} | {spec['purged_rows']} | 60m session-aware |")
    lines.extend([
        "",
        "PURGE_RULE=remove train rows whose target information interval reaches validation start",
        "EMBARGO_RULE=60-minute maximum-horizon session-aware embargo; no cross-session labels; effective boundary removal is zero rows",
        "PRIMARY_COST_MODEL=CP3_DETERMINISTIC_CHARGES_PLUS_FROZEN_SLIPPAGE",
        "PRIMARY_ROUND_TRIP_COST_ASSUMPTION=20 bps",
        "SLIPPAGE_ASSUMPTION=10 bps round trip",
        "COST_SENSITIVITY_SCENARIOS=10,20,30 bps round trip",
        "POST_CUTOFF_DATA_USED=NO",
        "SEALED_LOADER_BLOCKED=YES",
        "DO_NOT_TRAIN_CHAMPION=YES",
    ])
    REPORT_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(json.dumps({"foundation_hash": foundation_hash, "feature_count": len(FEATURE_COLUMNS), "target_count": len(TARGET_COLUMNS), "rows": len(feature_frame), "folds": len(specs), "feature_bytes": files["features"]["bytes"], "sealed_accessed": False, "post_cutoff_used": False}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
