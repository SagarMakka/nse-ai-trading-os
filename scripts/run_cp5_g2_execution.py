"""Execute the frozen CP5 G2 experiment on the local Windows pre-cutoff corpus."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from nse_v2.cp5_g2_execution import FrozenPaths, execute


ROOT = Path(r"C:\NSE2-CP5")
REPO = ROOT / "repo"


def main() -> None:
    paths = FrozenPaths(
        repo=REPO,
        root=ROOT,
        source=ROOT / "data" / "processed" / "cp5_20_v1" / "parquet",
        foundation=ROOT / "data" / "processed" / "cp5_research_foundation_v1",
        result=ROOT / "data" / "processed" / "cp5_g2_execution_v1",
        sealed=ROOT / "sealed" / "holdout_v1",
    )
    output = execute(
        REPO / "config" / "cp5_g2_residual_shock_hypothesis_v1.json",
        REPO / "config" / "cp5_g2_metric_semantics_addendum_v1.json",
        REPO / "reports" / "cp5-walk-forward-folds.json",
        paths,
    )
    print(json.dumps({
        "status": output["hypothesis_status"],
        "events": output["structural"]["event_count"],
        "eligible_30m": output["structural"]["eligible_30m"],
        "eligible_60m": output["structural"]["eligible_60m"],
        "specs": output["model_specifications_executed"],
        "runtime_seconds": output["runtime_seconds"],
    }, sort_keys=True))


if __name__ == "__main__":
    main()
