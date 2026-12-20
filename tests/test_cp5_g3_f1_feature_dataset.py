"""Structural checks for the materialized CP5 G3-F1 dataset.

These tests inspect schema, identity, bounds, eligibility, and fold metadata
only. They do not read economic values or fit a model.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pandas as pd
import pytest

if os.name != "nt":
    pytest.skip("Windows-only materialized G3-F1 dataset path", allow_module_level=True)

from nse_v2.cp5_g3_f1_feature_semantics import FEATURE_NAMES


REPO = Path(__file__).resolve().parents[1]
OUTPUT = Path(r"C:\NSE2-CP5\data\g3_f1\features")
MANIFEST = REPO / "reports" / "cp5-g3-f1-feature-dataset-manifest.json"
CUTOFF = pd.Timestamp("2026-07-09 23:59:59", tz="Asia/Kolkata")


def _manifest() -> dict:
    return json.loads(MANIFEST.read_text(encoding="utf-8"))


def test_real_dataset_release_identity_and_gate():
    manifest = _manifest()
    identity = json.loads((OUTPUT / "dataset_identity.json").read_text(encoding="utf-8"))
    assert manifest["real_dataset_build_integrity"] == "PASS"
    assert manifest["feature_count"] == 16
    assert manifest["g3_f1_model_execution_blocker"] == "NONE"
    assert manifest["cp5_g3_f1_feature_dataset_hash"] == identity["cp5_g3_f1_feature_dataset_hash"]
    assert manifest["feature_dataset_deterministic"] == "YES"
    assert manifest["purge_overlap_count"] == 0
    assert manifest["post_cutoff_data_used"] is False
    assert manifest["sealed_unseal_count"] == 0
    assert manifest["sealed_economic_content_accessed"] is False


def test_real_dataset_schema_and_target_separation():
    features = pd.read_parquet(OUTPUT / "features.parquet", columns=None)
    identifiers = pd.read_parquet(OUTPUT / "identifiers.parquet", columns=["dataset_row_id", "timestamp"])
    targets_30 = pd.read_parquet(OUTPUT / "targets_30m.parquet", columns=["dataset_row_id"])
    targets_60 = pd.read_parquet(OUTPUT / "targets_60m.parquet", columns=["dataset_row_id"])
    assert list(features.columns) == ["dataset_row_id", *FEATURE_NAMES]
    assert not any(column.startswith("target_") for column in features.columns)
    assert len(features) == len(identifiers) == len(targets_30) == len(targets_60)
    timestamps = pd.to_datetime(identifiers["timestamp"])
    assert timestamps.dt.tz is not None
    assert timestamps.max() <= CUTOFF
    assert str(OUTPUT).lower().find("sealed") == -1


def test_real_dataset_fold_contract():
    manifest = _manifest()
    outer = pd.read_parquet(OUTPUT / "outer_fold_assignment.parquet", columns=["horizon_minutes", "fold_id", "role"])
    inner = pd.read_parquet(OUTPUT / "inner_fold_assignment.parquet", columns=["horizon_minutes", "outer_fold_id", "inner_fold_id", "role"])
    assert manifest["outer_fold_count"] == 7
    assert manifest["inner_folds_per_outer"] == 3
    assert set(outer["fold_id"].unique()) == set(range(1, 8))
    assert set(inner["inner_fold_id"].unique()) == set(range(1, 4))
    assert set(outer["role"].unique()) <= {"TRAIN", "VALID"}
    assert set(inner["role"].unique()) <= {"TRAIN", "VALID"}


def test_real_dataset_mutation_and_parity_guards():
    manifest = _manifest()
    assert sum(item["exact_live_recreation"] == "YES" for item in manifest["live_parity"]) == 16
    assert all(manifest["lookahead_guard"]["checks"].values())
