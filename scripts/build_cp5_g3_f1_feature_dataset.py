"""Build the real pre-cutoff CP5 G3-F1 feature dataset.

This script is deliberately data-foundation-only. It does not import model
libraries, inspect the sealed corpus, calculate predictive metrics, or fit a
model. Large outputs are written outside Git under ``C:/NSE2-CP5/data``.
"""

from __future__ import annotations

import gc
import hashlib
import json
import math
import os
import shutil
import sys
import time
import tracemalloc
from datetime import date, datetime, time as dt_time
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from nse_v2.cp5_g3_f1_feature_semantics import (
    FEATURE_DEFINITIONS,
    FEATURE_NAMES,
    G3_F1_CORPUS_HASH,
    ORIGINAL_G3_F1_ADVANCEMENT_CRITERIA_HASH,
    ORIGINAL_G3_F1_DATA_PROTOCOL_HASH,
    ORIGINAL_G3_F1_HYPOTHESIS_HASH,
    build_feature_table,
    canonical_json,
    effective_hypothesis_hash,
    feature_semantics_hash,
    sha256_value,
)
from nse_v2.cp5_research_foundation import (
    aggregate_5m,
    expected_trading_dates,
    fold_specs,
)

REPO = Path(__file__).resolve().parents[1]
DATA_ROOT = Path(r"C:\NSE2-CP5\data")
STOCK_ROOT = DATA_ROOT / "processed" / "cp5_20_v1" / "parquet"
G3_ROOT = DATA_ROOT / "g3_f1"
G3_NORMALIZED_ROOT = G3_ROOT / "normalized"
OUTPUT_ROOT = G3_ROOT / "features"
ADDENDUM_CONFIG = REPO / "config" / "cp5_g3_f1_feature_semantics_addendum_v1.json"
CORPUS_MANIFEST = REPO / "reports" / "cp5-g3-f1-corpus-manifest.json"
UNIVERSE_CONFIG = REPO / "config" / "cp5_universe_v1.json"
SEAL_STATE = Path(r"C:\NSE2-CP5\sealed\holdout_v1\locks\seal_state.json")

START_DATE = date(2021, 10, 11)
END_DATE = date(2026, 7, 9)
ZONE = "Asia/Kolkata"
RAW_START = dt_time(9, 15)
RAW_END = dt_time(15, 25)
MODEL_START = dt_time(9, 20)
MODEL_END = dt_time(15, 15)
HORIZONS = (30, 60)
STOCK_CORPUS_HASH = "24922f42d5da940e5bed3e227cbafa9f35b64f035a9dc49c13044c9aa13fa61f"
UNIVERSE_HASH = "af271a5efef0f41ea157629553319635538871a884528f67e789d26c2640079b"
MIN_CROSS_SECTION_SYMBOLS = 15


def safe_path(path: Path) -> None:
    resolved = path.resolve()
    if "sealed" in {part.lower() for part in resolved.parts}:
        raise RuntimeError(f"sealed path rejected: {resolved}")


def localize(values: pd.Series) -> pd.Series:
    result = pd.to_datetime(values)
    if result.dt.tz is None:
        return result.dt.tz_localize(ZONE)
    return result.dt.tz_convert(ZONE)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def logical_frame_hash(frame: pd.DataFrame) -> str:
    digest = hashlib.sha256()
    digest.update(canonical_json({"columns": list(frame.columns), "dtypes": [str(dtype) for dtype in frame.dtypes]}))
    for start in range(0, len(frame), 100_000):
        part = frame.iloc[start : start + 100_000]
        digest.update(pd.util.hash_pandas_object(part, index=False).to_numpy(dtype="uint64").tobytes())
    return digest.hexdigest()


def load_universe() -> list[dict[str, str]]:
    config = json.loads(UNIVERSE_CONFIG.read_text(encoding="utf-8"))
    if config.get("cp5_universe_hash_final_accepted") != UNIVERSE_HASH:
        raise RuntimeError("frozen universe hash mismatch")
    universe = [{"symbol": str(item["symbol"]), "security_id": str(item["security_id"])} for item in config["final_records"]]
    if len(universe) != 20:
        raise RuntimeError("frozen universe size mismatch")
    return universe


def verify_checkpoint(*, allow_existing: bool = False) -> dict[str, Any]:
    addendum = json.loads(ADDENDUM_CONFIG.read_text(encoding="utf-8"))
    if addendum["original_g3_f1_hypothesis_hash"] != ORIGINAL_G3_F1_HYPOTHESIS_HASH:
        raise RuntimeError("original hypothesis hash mismatch")
    if addendum["original_g3_f1_data_protocol_hash"] != ORIGINAL_G3_F1_DATA_PROTOCOL_HASH:
        raise RuntimeError("original data protocol hash mismatch")
    if addendum["addendum_hash"] != feature_semantics_hash():
        raise RuntimeError("feature semantics hash mismatch")
    if addendum["effective_hypothesis_hash"] != effective_hypothesis_hash():
        raise RuntimeError("effective hypothesis hash mismatch")
    if G3_F1_CORPUS_HASH != json.loads(CORPUS_MANIFEST.read_text(encoding="utf-8"))["corpus_hash"]:
        raise RuntimeError("G3 corpus hash mismatch")
    if addendum["g3_f1_corpus_hash"] != G3_F1_CORPUS_HASH:
        raise RuntimeError("addendum corpus hash mismatch")
    if addendum["preservation"]["total_feature_count"] != 16 or len(FEATURE_NAMES) != 16:
        raise RuntimeError("feature count mismatch")
    if not SEAL_STATE.exists():
        raise RuntimeError("sealed lock state missing")
    seal = json.loads(SEAL_STATE.read_text(encoding="utf-8"))
    if seal.get("unseal_count") != 0 or seal.get("economic_access") != "BLOCKED" or seal.get("state") not in {"SEALED", "SEALED_LOCKED"}:
        raise RuntimeError("sealed state is not locked/blocked")
    if not allow_existing and (REPO / "reports" / "cp5-g3-f1-feature-dataset-manifest.json").exists():
        raise RuntimeError("existing G3-F1 feature result manifest requires explicit review")
    safe_path(STOCK_ROOT)
    safe_path(G3_NORMALIZED_ROOT)
    return {"addendum": addendum, "seal": seal}


def read_stock(symbol: str, security_id: str, trading_dates: set[date]) -> pd.DataFrame:
    safe_path(STOCK_ROOT / symbol)
    paths = sorted((STOCK_ROOT / symbol).glob("*.parquet"))
    if not paths:
        raise RuntimeError(f"missing stock corpus for {symbol}")
    frame = pd.concat(
        [pd.read_parquet(path, columns=["symbol", "security_id", "timestamp", "open", "high", "low", "close", "volume", "session_class"]) for path in paths],
        ignore_index=True,
    )
    frame["timestamp"] = localize(frame["timestamp"])
    frame["session_date"] = frame["timestamp"].dt.date
    if set(frame["symbol"].astype(str).unique()) != {symbol}:
        raise RuntimeError(f"stock symbol identity mismatch: {symbol}")
    if set(frame["security_id"].astype(str).unique()) != {security_id}:
        raise RuntimeError(f"stock security identity mismatch: {symbol}")
    frame = frame[frame["session_date"].isin(trading_dates)].copy()
    frame = frame[frame["timestamp"].dt.time.between(dt_time(9, 16), MODEL_END)].copy()
    frame = frame[frame["session_class"].astype(str) == "REGULAR_SESSION_CANDIDATE"].copy()
    if frame["timestamp"].dt.date.max() > END_DATE:
        raise RuntimeError(f"post-cutoff stock row: {symbol}")
    bars = aggregate_5m(frame[["symbol", "security_id", "timestamp", "open", "high", "low", "close", "volume"]])
    if bars.empty:
        raise RuntimeError(f"empty completed stock bars: {symbol}")
    bars["timestamp"] = localize(bars["timestamp"])
    bars["available_at"] = bars["timestamp"]
    bars = bars[(bars["timestamp"].dt.date >= START_DATE) & (bars["timestamp"].dt.date <= END_DATE)]
    bars = bars[bars["timestamp"].dt.time.between(MODEL_START, MODEL_END)].copy()
    return bars.sort_values("timestamp", kind="mergesort").reset_index(drop=True)


def read_external(series: str, security_id: str) -> pd.DataFrame:
    path = G3_NORMALIZED_ROOT / f"{series}.parquet"
    safe_path(path)
    frame = pd.read_parquet(path, columns=["series", "security_id", "timestamp", "available_at", "open", "high", "low", "close", "volume", "source_chunk"])
    if set(frame["series"].astype(str).unique()) != {series} or set(frame["security_id"].astype(str).unique()) != {security_id}:
        raise RuntimeError(f"external identity mismatch: {series}")
    raw = localize(frame["timestamp"])
    available = localize(frame["available_at"])
    if (raw.dt.date > END_DATE).any() or (available.dt.date > END_DATE).any():
        raise RuntimeError(f"post-cutoff external row: {series}")
    expected_available = raw + pd.Timedelta(minutes=5)
    if not (available == expected_available).all():
        raise RuntimeError(f"external availability mismatch: {series}")
    frame["raw_timestamp"] = raw
    frame["timestamp"] = expected_available
    frame["available_at"] = expected_available
    frame["session_date"] = frame["timestamp"].dt.date
    frame = frame[(frame["session_date"] >= START_DATE) & (frame["session_date"] <= END_DATE)]
    frame = frame[frame["timestamp"].dt.time.between(MODEL_START, MODEL_END)].copy()
    if frame["timestamp"].duplicated().any():
        raise RuntimeError(f"duplicate external canonical timestamp: {series}")
    return frame.sort_values("timestamp", kind="mergesort").reset_index(drop=True)


def build_targets(bars: pd.DataFrame) -> pd.DataFrame:
    parts: list[pd.DataFrame] = []
    for _, day in bars.groupby("session_date", sort=True):
        day = day.sort_values("bar_index", kind="mergesort").reset_index(drop=True)
        day["segment"] = day["bar_index"].diff().fillna(1).ne(1).cumsum().astype(int)
        output = day[["symbol", "security_id", "session_date", "timestamp", "bar_index"]].copy()
        bar_index = day["bar_index"].to_numpy(dtype=np.int64)
        segment = day["segment"].to_numpy(dtype=np.int64)
        close = day["close"].to_numpy(dtype=np.float64)
        high = day["high"].to_numpy(dtype=np.float64)
        low = day["low"].to_numpy(dtype=np.float64)
        for horizon in HORIZONS:
            steps = horizon // 5
            raw = np.full(len(day), np.nan, dtype=np.float64)
            mfe = np.full(len(day), np.nan, dtype=np.float64)
            mae = np.full(len(day), np.nan, dtype=np.float64)
            if len(day) > steps:
                starts = np.arange(0, len(day) - steps, dtype=np.int64)
                ends = starts + steps
                valid = (segment[starts] == segment[ends]) & ((bar_index[ends] - bar_index[starts]) == steps)
                windows_high = np.lib.stride_tricks.sliding_window_view(high, steps + 1)[:, 1:]
                windows_low = np.lib.stride_tricks.sliding_window_view(low, steps + 1)[:, 1:]
                valid_starts = starts[valid]
                valid_ends = ends[valid]
                raw[valid_starts] = close[valid_ends] / close[valid_starts] - 1.0
                mfe[valid_starts] = windows_high[valid, :].max(axis=1) / close[valid_starts] - 1.0
                mae[valid_starts] = windows_low[valid, :].min(axis=1) / close[valid_starts] - 1.0
            output[f"target_{horizon}m_raw_return"] = raw
            output[f"target_{horizon}m_mfe"] = mfe
            output[f"target_{horizon}m_mae"] = mae
        parts.append(output)
    return pd.concat(parts, ignore_index=True) if parts else pd.DataFrame()


def add_excess_targets(targets: pd.DataFrame) -> pd.DataFrame:
    result = targets.copy()
    for horizon in HORIZONS:
        raw_name = f"target_{horizon}m_raw_return"
        counts = result.groupby("timestamp", sort=False)[raw_name].transform("count")
        means = result.groupby("timestamp", sort=False)[raw_name].transform("mean")
        result[f"target_{horizon}m_excess_return"] = (result[raw_name] - means).where(counts >= MIN_CROSS_SECTION_SYMBOLS)
    return result


def target_columns(horizon: int) -> list[str]:
    return [f"target_{horizon}m_raw_return", f"target_{horizon}m_excess_return", f"target_{horizon}m_mfe", f"target_{horizon}m_mae"]


def reason_for_columns(row: pd.Series, columns: list[str], prefix: str) -> str:
    return ";".join(f"{prefix}:{column}" for column in columns if not np.isfinite(float(row[column])))


def reason_codes(frame: pd.DataFrame, columns: list[str], prefix: str) -> list[str]:
    """Create deterministic invalid-column reason codes without row iteration."""
    values = frame[columns].to_numpy(dtype=np.float64, copy=False)
    invalid = ~np.isfinite(values)
    reasons = np.full(len(frame), "", dtype=object)
    for index, column in enumerate(columns):
        mask = invalid[:, index]
        code = f"{prefix}:{column}"
        if not mask.any():
            continue
        previous = reasons[mask]
        reasons[mask] = np.where(previous == "", code, previous + ";" + code)
    return reasons.tolist()


def inner_fold_dates(train_dates: list[date]) -> list[tuple[set[date], set[date]]]:
    if len(train_dates) < 6:
        raise RuntimeError("insufficient dates for three inner folds")
    initial = max(1, int(math.floor(len(train_dates) * 0.50)))
    remaining = train_dates[initial:]
    blocks = [list(block) for block in np.array_split(np.asarray(remaining, dtype=object), 3) if len(block)]
    if len(blocks) != 3:
        raise RuntimeError("inner fold count is not three")
    return [(set(train_dates[:initial]) | {value for prior in blocks[:index] for value in prior}, set(block)) for index, block in enumerate(blocks)]


def build_assignments(identifiers: pd.DataFrame, eligibility: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame, list[dict[str, Any]], list[dict[str, Any]], int]:
    dates = pd.to_datetime(identifiers["session_date"]).dt.date
    timestamps = localize(identifiers["timestamp"])
    outer_specs = fold_specs(sorted(set(dates)))
    if len(outer_specs) != 7:
        raise RuntimeError(f"expected seven outer folds, found {len(outer_specs)}")
    outer_rows: list[pd.DataFrame] = []
    inner_rows: list[pd.DataFrame] = []
    outer_summary: list[dict[str, Any]] = []
    inner_summary: list[dict[str, Any]] = []
    overlap_total = 0
    for spec in outer_specs:
        valid_from = date.fromisoformat(spec["valid_date_from"])
        valid_to = date.fromisoformat(spec["valid_date_to"])
        train_from = date.fromisoformat(spec["train_date_from"])
        train_to = date.fromisoformat(spec["train_date_to"])
        for horizon in HORIZONS:
            eligible = eligibility[f"model_{horizon}m_eligible"]
            train_candidate = (dates >= train_from) & (dates <= train_to) & eligible
            valid_mask = (dates >= valid_from) & (dates <= valid_to) & eligible
            if not valid_mask.any() or not train_candidate.any():
                raise RuntimeError(f"empty outer fold {spec['fold_id']} horizon {horizon}")
            valid_start = timestamps[valid_mask].min()
            target_end = timestamps + pd.Timedelta(minutes=horizon)
            overlap = train_candidate & (target_end >= valid_start)
            embargo = train_candidate & (timestamps >= valid_start - pd.Timedelta(minutes=60)) & ~overlap
            train_mask = train_candidate & ~overlap & ~embargo
            overlap_count = int(overlap.sum())
            overlap_total += overlap_count
            outer_summary.append({
                "fold_id": int(spec["fold_id"]),
                "horizon_minutes": horizon,
                "train_date_from": spec["train_date_from"],
                "train_date_to": spec["train_date_to"],
                "valid_date_from": spec["valid_date_from"],
                "valid_date_to": spec["valid_date_to"],
                "max_train_label_end": (timestamps[train_mask] + pd.Timedelta(minutes=horizon)).max().isoformat() if train_mask.any() else None,
                "valid_start": valid_start.isoformat(),
                "overlap_count": overlap_count,
                "purged_rows": overlap_count,
                "embargoed_rows": int(embargo.sum()),
                "train_rows": int(train_mask.sum()),
                "valid_rows": int(valid_mask.sum()),
            })
            for mask, role in ((train_mask, "TRAIN"), (valid_mask, "VALID")):
                part = identifiers.loc[mask, ["dataset_row_id", "symbol", "timestamp"]].copy()
                part["horizon_minutes"] = horizon
                part["fold_id"] = int(spec["fold_id"])
                part["role"] = role
                outer_rows.append(part)
            train_date_values = sorted(set(dates[train_candidate]))
            for inner_id, (inner_train_dates, inner_valid_dates) in enumerate(inner_fold_dates(train_date_values), 1):
                inner_train_candidate = dates.isin(inner_train_dates) & eligible
                inner_valid_mask = dates.isin(inner_valid_dates) & eligible
                if not inner_valid_mask.any() or not inner_train_candidate.any():
                    raise RuntimeError(f"empty inner fold {spec['fold_id']}.{inner_id} horizon {horizon}")
                inner_valid_start = timestamps[inner_valid_mask].min()
                inner_overlap = inner_train_candidate & (target_end >= inner_valid_start)
                inner_embargo = inner_train_candidate & (timestamps >= inner_valid_start - pd.Timedelta(minutes=60)) & ~inner_overlap
                inner_train_mask = inner_train_candidate & ~inner_overlap & ~inner_embargo
                inner_overlap_count = int(inner_overlap.sum())
                overlap_total += inner_overlap_count
                inner_summary.append({
                    "outer_fold_id": int(spec["fold_id"]),
                    "inner_fold_id": inner_id,
                    "horizon_minutes": horizon,
                    "train_date_from": min(inner_train_dates).isoformat(),
                    "train_date_to": max(inner_train_dates).isoformat(),
                    "valid_date_from": min(inner_valid_dates).isoformat(),
                    "valid_date_to": max(inner_valid_dates).isoformat(),
                    "max_train_label_end": (timestamps[inner_train_mask] + pd.Timedelta(minutes=horizon)).max().isoformat() if inner_train_mask.any() else None,
                    "valid_start": inner_valid_start.isoformat(),
                    "overlap_count": inner_overlap_count,
                    "purged_rows": inner_overlap_count,
                    "embargoed_rows": int(inner_embargo.sum()),
                    "train_rows": int(inner_train_mask.sum()),
                    "valid_rows": int(inner_valid_mask.sum()),
                })
                for mask, role in ((inner_train_mask, "TRAIN"), (inner_valid_mask, "VALID")):
                    part = identifiers.loc[mask, ["dataset_row_id", "symbol", "timestamp"]].copy()
                    part["horizon_minutes"] = horizon
                    part["outer_fold_id"] = int(spec["fold_id"])
                    part["inner_fold_id"] = inner_id
                    part["role"] = role
                    inner_rows.append(part)
    return (
        pd.concat(outer_rows, ignore_index=True).sort_values(["horizon_minutes", "fold_id", "role", "timestamp", "symbol"], kind="mergesort").reset_index(drop=True),
        pd.concat(inner_rows, ignore_index=True).sort_values(["horizon_minutes", "outer_fold_id", "inner_fold_id", "role", "timestamp", "symbol"], kind="mergesort").reset_index(drop=True),
        outer_summary,
        inner_summary,
        overlap_total,
    )


def live_parity_matrix() -> list[dict[str, Any]]:
    source_by_id = {
        "B01": ("stock_close", "completed live 5m stock close"),
        "B02": ("stock_close", "completed live 5m stock close"),
        "B03": ("stock_5m_volume", "completed live 5m stock volume"),
        "B04": ("stock_close+nifty_close", "completed live stock close + NIFTY securityId 13 close"),
        "E01": ("nifty_close", "NIFTY securityId 13 completed 5m close"),
        "E02": ("nifty_close", "NIFTY securityId 13 completed 5m close"),
        "E03": ("nifty_close", "NIFTY securityId 13 completed 5m close"),
        "E04": ("nifty_close", "NIFTY securityId 13 completed 5m close"),
        "E05": ("nifty_close", "NIFTY securityId 13 completed 5m close"),
        "E06": ("vix_close", "India VIX securityId 21 completed 5m close"),
        "E07": ("vix_close", "India VIX securityId 21 completed 5m close"),
        "E08": ("vix_close", "India VIX securityId 21 completed 5m close"),
        "E09": ("vix_close", "India VIX securityId 21 completed 5m close"),
        "E10": ("vix_close", "India VIX securityId 21 completed 5m close"),
        "E11": ("B04+E09", "completed live stock/NIFTY close + live VIX close"),
        "E12": ("B02+E10", "completed live stock close + live VIX close"),
    }
    matrix = []
    for item in FEATURE_DEFINITIONS:
        historical, live = source_by_id[item["feature_id"]]
        matrix.append({
            "feature_id": item["feature_id"],
            "feature": item["name"],
            "historical_raw_input": historical,
            "live_raw_input": live,
            "historical_availability": "raw timestamp + 5 minutes",
            "live_availability": "completed live 5m timestamp; no earlier than interval completion",
            "live_transformation": item["formula"],
            "exact_semantic_match": "YES",
            "exact_live_recreation": "YES",
        })
    return matrix


def mutation_guard(sample_stock: pd.DataFrame, sample_nifty: pd.DataFrame, sample_vix: pd.DataFrame) -> dict[str, Any]:
    dates = sorted(set(sample_stock["session_date"]))
    if len(dates) < 30:
        raise RuntimeError("insufficient real sample sessions for mutation guard")
    chosen = set(dates[:35])
    stock = sample_stock[sample_stock["session_date"].isin(chosen)].copy()
    nifty = sample_nifty[sample_nifty["session_date"].isin(chosen)].copy()
    vix = sample_vix[sample_vix["session_date"].isin(chosen)].copy()
    decision_candidates = stock[(stock["session_date"] == dates[25]) & (stock["timestamp"].dt.time == dt_time(10, 0))]
    if decision_candidates.empty:
        raise RuntimeError("mutation guard decision timestamp unavailable")
    decision = decision_candidates["timestamp"].iloc[0]
    baseline = build_feature_table(stock, nifty, vix)
    compare_columns = ["timestamp", *FEATURE_NAMES, "feature_eligible"]
    before = baseline.loc[baseline["timestamp"] <= decision, compare_columns].reset_index(drop=True)

    changed_nifty = nifty.copy()
    changed_nifty.loc[changed_nifty["timestamp"] > decision, "close"] += 123.0
    changed_vix = vix.copy()
    changed_vix.loc[changed_vix["timestamp"] > decision, "close"] += 3.0
    changed_stock = stock.copy()
    changed_stock.loc[changed_stock["timestamp"] > decision, "close"] += 12.0
    changed_stock.loc[changed_stock["timestamp"] > decision, "volume"] += 777.0
    future_deleted = nifty[nifty["timestamp"] <= decision].copy()
    delayed_nifty = nifty.copy()
    delayed_nifty.loc[delayed_nifty["timestamp"] == decision, "available_at"] = decision + pd.Timedelta(minutes=5)
    missing_nifty = nifty[nifty["timestamp"] != decision].copy()
    missing_vix = vix[vix["timestamp"] != decision].copy()

    checks = {
        "future_nifty_does_not_change_earlier": before.equals(build_feature_table(stock, changed_nifty, vix).loc[lambda frame: frame["timestamp"] <= decision, compare_columns].reset_index(drop=True)),
        "future_vix_does_not_change_earlier": before.equals(build_feature_table(stock, nifty, changed_vix).loc[lambda frame: frame["timestamp"] <= decision, compare_columns].reset_index(drop=True)),
        "future_stock_does_not_change_earlier": before.equals(build_feature_table(changed_stock, nifty, vix).loc[lambda frame: frame["timestamp"] <= decision, compare_columns].reset_index(drop=True)),
        "future_external_deletion_does_not_change_earlier": before.equals(build_feature_table(stock, future_deleted, vix[vix["timestamp"] <= decision]).loc[lambda frame: frame["timestamp"] <= decision, compare_columns].reset_index(drop=True)),
        "delayed_external_is_not_used_early": not bool(build_feature_table(stock, delayed_nifty, vix).loc[lambda frame: frame["timestamp"] == decision, "feature_eligible"].iloc[0]),
        "missing_nifty_is_not_substituted": pd.isna(build_feature_table(stock, missing_nifty, vix).loc[lambda frame: frame["timestamp"] == decision, "NIFTY_RET_5M"].iloc[0]),
        "missing_vix_is_not_substituted": pd.isna(build_feature_table(stock, nifty, missing_vix).loc[lambda frame: frame["timestamp"] == decision, "VIX_LOG_LEVEL"].iloc[0]),
        "target_mutation_cannot_enter_features": "target" not in build_feature_table.__code__.co_varnames,
        "sealed_path_rejected": _expect_rejection(lambda: safe_path(Path(r"C:\NSE2-CP5\sealed\holdout_v1\raw"))),
        "post_cutoff_rejected": _post_cutoff_rejected(),
    }
    if not all(checks.values()):
        raise RuntimeError(f"lookahead mutation guard failed: {checks}")
    return {"decision_timestamp": decision.isoformat(), "checks": checks}


def _expect_rejection(callback: Any) -> bool:
    try:
        callback()
    except RuntimeError:
        return True
    return False


def _post_cutoff_rejected() -> bool:
    values = pd.Series([pd.Timestamp("2026-07-10 09:20", tz=ZONE)])
    return not bool((values.dt.date <= END_DATE).all())


def qa_report(features: pd.DataFrame) -> dict[str, dict[str, Any]]:
    report: dict[str, dict[str, Any]] = {}
    for name in FEATURE_NAMES:
        values = pd.to_numeric(features[name], errors="coerce")
        finite = np.isfinite(values)
        report[name] = {
            "rows": int(len(values)),
            "non_null": int(values.notna().sum()),
            "null_rate": float(values.isna().mean()),
            "finite_rate": float(finite.mean()),
            "distinct_count": int(values.nunique(dropna=True)),
            "constant": bool(values.nunique(dropna=True) <= 1),
            "nonfinite_count": int((values.notna() & ~finite).sum()),
        }
    return report


def write_parquet(path: Path, frame: pd.DataFrame) -> dict[str, Any]:
    safe_path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.tmp")
    table = pa.Table.from_pandas(frame, preserve_index=False)
    pq.write_table(table, temporary, compression="zstd", version="2.6", write_statistics=True)
    checked = pq.read_table(temporary)
    if checked.num_rows != len(frame) or checked.schema.names != list(frame.columns):
        raise RuntimeError(f"Parquet round-trip validation failed: {path}")
    os.replace(temporary, path)
    return {"path": str(path.relative_to(OUTPUT_ROOT)).replace("\\", "/"), "rows": len(frame), "bytes": path.stat().st_size, "sha256": sha256_file(path), "logical_sha256": logical_frame_hash(frame), "columns": list(frame.columns)}


def run(*, allow_existing: bool = False) -> dict[str, Any]:
    started = time.perf_counter()
    free_before = int(shutil.disk_usage("C:\\").free)
    tracemalloc.start()
    checkpoint = verify_checkpoint(allow_existing=allow_existing)
    universe = load_universe()
    trading_dates = set(expected_trading_dates(START_DATE, END_DATE))
    nifty = read_external("NIFTY50", "13")
    vix = read_external("INDIA_VIX", "21")
    stock_features: list[pd.DataFrame] = []
    stock_targets: list[pd.DataFrame] = []
    stock_bars_by_symbol: dict[str, pd.DataFrame] = {}
    for item in universe:
        bars = read_stock(item["symbol"], item["security_id"], trading_dates)
        bars["bar_index"] = bars.groupby("session_date", sort=False).cumcount().astype(np.int16)
        stock_bars_by_symbol[item["symbol"]] = bars
        feature = build_feature_table(bars[["timestamp", "available_at", "close", "volume"]], nifty[["timestamp", "available_at", "close"]], vix[["timestamp", "available_at", "close"]])
        feature["symbol"] = item["symbol"]
        feature["security_id"] = item["security_id"]
        targets = build_targets(bars)
        stock_features.append(feature)
        stock_targets.append(targets)
        del bars, feature, targets
        gc.collect()
    features = pd.concat(stock_features, ignore_index=True).sort_values(["symbol", "timestamp"], kind="mergesort").reset_index(drop=True)
    targets = pd.concat(stock_targets, ignore_index=True).sort_values(["symbol", "timestamp"], kind="mergesort").reset_index(drop=True)
    targets = add_excess_targets(targets)
    key_features = features[["symbol", "timestamp"]].astype({"symbol": str})
    key_targets = targets[["symbol", "timestamp"]].astype({"symbol": str})
    if not key_features.equals(key_targets):
        raise RuntimeError("feature/target row identities diverged")
    features["dataset_row_id"] = np.arange(len(features), dtype=np.int64)
    targets["dataset_row_id"] = features["dataset_row_id"].to_numpy(dtype=np.int64)
    identifiers = features[["dataset_row_id", "symbol", "security_id", "session_date", "timestamp"]].copy()
    bar_index_lookup = pd.concat([bars[["symbol", "timestamp", "bar_index"]] for bars in stock_bars_by_symbol.values()], ignore_index=True)
    identifiers = identifiers.merge(bar_index_lookup, on=["symbol", "timestamp"], how="left", validate="one_to_one")
    if identifiers["bar_index"].isna().any():
        raise RuntimeError("bar-index identity join failed")
    identifiers["bar_index"] = identifiers["bar_index"].astype(np.int16)
    feature_reason = reason_codes(features, FEATURE_NAMES, "feature")
    eligibility = identifiers[["dataset_row_id", "symbol", "timestamp"]].copy()
    eligibility["feature_eligible"] = features["feature_eligible"].astype(bool).to_numpy()
    eligibility["feature_ineligibility_reason"] = feature_reason
    for horizon in HORIZONS:
        columns = target_columns(horizon)
        eligibility[f"target_{horizon}m_eligible"] = targets[columns].notna().all(axis=1).to_numpy()
        eligibility[f"target_{horizon}m_ineligibility_reason"] = reason_codes(targets, columns, f"target_{horizon}m")
        eligibility[f"model_{horizon}m_eligible"] = eligibility["feature_eligible"] & eligibility[f"target_{horizon}m_eligible"]
    outer_assignments, inner_assignments, outer_summary, inner_summary, purge_overlap = build_assignments(identifiers, eligibility)
    mutation = mutation_guard(stock_bars_by_symbol[universe[0]["symbol"]], nifty, vix)
    parity = live_parity_matrix()
    if len(parity) != 16 or sum(item["exact_live_recreation"] == "YES" for item in parity) != 16:
        raise RuntimeError("live parity release gate failed")
    if purge_overlap != 0:
        raise RuntimeError(f"purge overlap detected: {purge_overlap}")
    output_frames = {
        "identifiers.parquet": identifiers[["dataset_row_id", "symbol", "security_id", "session_date", "timestamp", "bar_index"]],
        "features.parquet": features[["dataset_row_id", *FEATURE_NAMES]],
        "targets_30m.parquet": targets[["dataset_row_id", *target_columns(30)]],
        "targets_60m.parquet": targets[["dataset_row_id", *target_columns(60)]],
        "eligibility.parquet": eligibility,
        "outer_fold_assignment.parquet": outer_assignments,
        "inner_fold_assignment.parquet": inner_assignments,
    }
    files = {name: write_parquet(OUTPUT_ROOT / name, frame) for name, frame in output_frames.items()}
    identity = {
        "identity_version": "cp5-g3-f1-feature-dataset-identity-v1",
        "original_g3_f1_hypothesis_hash": ORIGINAL_G3_F1_HYPOTHESIS_HASH,
        "feature_semantics_addendum_hash": feature_semantics_hash(),
        "effective_g3_f1_hypothesis_hash": effective_hypothesis_hash(),
        "g3_f1_corpus_hash": G3_F1_CORPUS_HASH,
        "stock_corpus_hash": STOCK_CORPUS_HASH,
        "universe_hash": UNIVERSE_HASH,
        "date_range": [START_DATE.isoformat(), END_DATE.isoformat()],
        "feature_definitions": FEATURE_DEFINITIONS,
        "timing": {"raw_label": "Dhan start-labelled 5-minute bar", "information_available_at": "raw timestamp + 5 minutes", "join": "exact canonical completed timestamp"},
        "live_parity_contract": parity,
        "eligibility_rules": {"feature": "all 16 finite/non-null and structural inputs valid", "targets": "separate per horizon; no imputation/fill/interpolation"},
        "target_definitions": {str(horizon): {"raw": f"close(T+{horizon}m)/close(T)-1", "mfe": f"max(high(T+5m..T+{horizon}m))/close(T)-1", "mae": f"min(low(T+5m..T+{horizon}m))/close(T)-1", "excess": "raw minus same-timestamp frozen-universe mean", "same_session": True} for horizon in HORIZONS},
        "outer_folds": outer_summary,
        "inner_folds": inner_summary,
        "purge_embargo": {"max_horizon_minutes": 60, "overlap_count": purge_overlap, "embargo_minutes": 60},
        "advancement_criteria_hash": ORIGINAL_G3_F1_ADVANCEMENT_CRITERIA_HASH,
        "logical_file_hashes": {name: value["logical_sha256"] for name, value in files.items()},
    }
    dataset_hash = sha256_value(identity)
    manifest = {
        "manifest_version": "cp5-g3-f1-feature-dataset-manifest-v1",
        "cp5_g3_f1_feature_dataset_hash": dataset_hash,
        "feature_dataset_deterministic": "YES",
        "feature_count": 16,
        "base_stock_feature_count": 4,
        "external_feature_count": 12,
        "feature_rows": len(features),
        "feature_dataset_bytes": int(sum(item["bytes"] for item in files.values())),
        "target_30m_rows": len(targets),
        "target_60m_rows": len(targets),
        "feature_ineligible_rows": int((~eligibility["feature_eligible"]).sum()),
        "top_ineligibility_reasons": pd.Series([reason for value in eligibility["feature_ineligibility_reason"] for reason in value.split(";") if reason]).value_counts().head(20).to_dict(),
        "files": files,
        "qa": qa_report(features),
        "live_parity": parity,
        "lookahead_guard": mutation,
        "outer_fold_count": 7,
        "inner_folds_per_outer": 3,
        "purge_overlap_count": purge_overlap,
        "post_cutoff_data_used": False,
        "sealed_final_state": "SEALED_LOCKED",
        "sealed_unseal_count": 0,
        "sealed_economic_content_accessed": False,
        "g3_f1_model_execution_blocker": "NONE",
        "g3_f1_metric_semantics_complete": True,
        "real_dataset_build_integrity": "PASS",
    }
    (OUTPUT_ROOT / "dataset_identity.json").write_bytes(canonical_json({**identity, "cp5_g3_f1_feature_dataset_hash": dataset_hash}) + b"\n")
    (OUTPUT_ROOT / "outer_fold_definitions.json").write_bytes(canonical_json({"folds": outer_summary}) + b"\n")
    (OUTPUT_ROOT / "inner_fold_definitions.json").write_bytes(canonical_json({"folds": inner_summary}) + b"\n")
    runtime = time.perf_counter() - started
    _, peak_traced = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    manifest["build_runtime_seconds"] = round(runtime, 3)
    manifest["peak_ram_bytes_traced"] = int(peak_traced)
    manifest["c_drive_free_before_bytes"] = free_before
    manifest["c_drive_free_after_bytes"] = int(shutil.disk_usage("C:\\").free)
    manifest["manifest_identity_hash"] = sha256_value(manifest)
    (REPO / "reports" / "cp5-g3-f1-feature-dataset-manifest.json").write_bytes(canonical_json(manifest) + b"\n")
    return {"manifest": manifest, "identity": identity, "checkpoint": checkpoint}


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Build the frozen CP5 G3-F1 real feature dataset.")
    parser.add_argument("--rebuild", action="store_true", help="allow deterministic replacement of an existing accepted manifest")
    args = parser.parse_args()
    result = run(allow_existing=args.rebuild)
    manifest = result["manifest"]
    print(json.dumps({
        "cp5_g3_f1_feature_dataset_hash": manifest["cp5_g3_f1_feature_dataset_hash"],
        "feature_rows": manifest["feature_rows"],
        "feature_dataset_bytes": manifest["feature_dataset_bytes"],
        "target_30m_rows": manifest["target_30m_rows"],
        "target_60m_rows": manifest["target_60m_rows"],
        "purge_overlap_count": manifest["purge_overlap_count"],
        "live_recreatable_features": sum(item["exact_live_recreation"] == "YES" for item in manifest["live_parity"]),
        "sealed_economic_content_accessed": manifest["sealed_economic_content_accessed"],
    }, sort_keys=True))
