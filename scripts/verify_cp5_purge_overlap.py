"""Prove CP5 walk-forward target-information overlap is zero before fitting."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

import pandas as pd


HORIZONS = (5, 15, 30, 60)


def canonical_hash(value: object) -> str:
    payload = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def verify(root: Path) -> dict:
    identifiers = pd.read_parquet(root / "identifiers.parquet", columns=["dataset_row_id", "symbol", "timestamp", "session_date"])
    eligibility = pd.read_parquet(root / "eligibility.parquet", columns=["dataset_row_id", "all_targets_eligible"])
    folds = json.loads((Path(__file__).resolve().parents[1] / "reports" / "cp5-walk-forward-folds.json").read_text(encoding="utf-8"))["folds"]
    fold = identifiers.merge(eligibility, on="dataset_row_id", how="inner", validate="one_to_one")
    fold["timestamp"] = pd.to_datetime(fold["timestamp"], utc=True)
    fold["session_date"] = pd.to_datetime(fold["session_date"]).dt.date
    rows = []
    for definition in folds:
        fold_id = int(definition["fold_id"])
        train = fold[
            (fold["session_date"] >= pd.Timestamp(definition["train_date_from"]).date())
            & (fold["session_date"] <= pd.Timestamp(definition["train_date_to"]).date())
            & fold["all_targets_eligible"]
        ]
        valid = fold[
            (fold["session_date"] >= pd.Timestamp(definition["valid_date_from"]).date())
            & (fold["session_date"] <= pd.Timestamp(definition["valid_date_to"]).date())
            & fold["all_targets_eligible"]
        ]
        validation_start = valid["timestamp"].min()
        for horizon in HORIZONS:
            train_label_end = train["timestamp"] + pd.Timedelta(minutes=horizon)
            overlap = int((train_label_end >= validation_start).sum())
            rows.append({
                "fold_id": int(fold_id),
                "horizon_minutes": int(horizon),
                "train_rows": int(len(train)),
                "validation_rows": int(len(valid)),
                "max_train_timestamp": train["timestamp"].max().isoformat(),
                "max_train_label_end": train_label_end.max().isoformat(),
                "validation_start": validation_start.isoformat(),
                "overlap_count": overlap,
                "purge_count": overlap,
                "embargo_count": overlap,
                "status": "PASS" if overlap == 0 else "FAIL",
            })
    result = {
        "report_version": "cp5-purge-overlap-proof-v1",
        "foundation_root": str(root),
        "horizons_minutes": list(HORIZONS),
        "fold_count": int(len(folds)),
        "rows": rows,
        "all_overlap_zero": all(row["overlap_count"] == 0 for row in rows),
        "proof_hash": canonical_hash(rows),
    }
    return result


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = verify(args.root)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({"all_overlap_zero": result["all_overlap_zero"], "proof_hash": result["proof_hash"]}, sort_keys=True))
    return 0 if result["all_overlap_zero"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
