#!/usr/bin/env python3
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.storage import read_json


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Compact rolling PAPER learning watch.")
    parser.add_argument("--last-days", type=int, default=5)
    args = parser.parse_args(argv)
    runs = (read_json("learning_runs.json", []) or [])[-args.last_days :]
    rec = read_json("learning_recommendations.json", {}) or {}
    print("PAPER LEARNING WATCH")
    print(f"last_days: {args.last_days}")
    print(f"runs: {len(runs)}")
    print(f"final_recommendation: {rec.get('final_recommendation', 'INSUFFICIENT_DATA')}")
    print(f"pending_review_count: {len(rec.get('manual_review_required') or [])}")
    for run in runs:
        print(f"- {run.get('date')}: trades={run.get('closed_trades_ingested')} patterns={run.get('patterns')} hypotheses={run.get('hypotheses')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
