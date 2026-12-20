"""Run the preregistered CP5 pre-cutoff model research locally on Windows."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from nse_v2.cp5_model_research import run_research


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--plan", type=Path, default=Path(r"C:\NSE2-CP5\repo\config\cp5_model_research_plan_v1.json"))
    parser.add_argument("--output-root", type=Path, default=Path(r"C:\NSE2-CP5\data\processed\cp5_model_research_v1"))
    args = parser.parse_args()
    report = run_research(args.plan, args.output_root)
    print(json.dumps({
        "candidate_count": report["candidate_count"],
        "provisional_champion_selected": report["provisional_champion_selected"],
        "best_candidate_id": report["best_pre_cutoff_candidate"]["candidate_id"] if report["best_pre_cutoff_candidate"] else None,
        "plan_sha256": report["plan_sha256"],
        "runtime_seconds": report["runtime_seconds"],
    }, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
