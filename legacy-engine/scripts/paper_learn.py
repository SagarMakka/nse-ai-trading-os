#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.learning_engine import eod_run


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run PAPER-only learning ingestion and review.")
    parser.add_argument("--date", required=True)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    out = eod_run(args.date)
    if args.json:
        print(json.dumps(out, indent=2, default=str))
    else:
        run = out.get("run", {})
        print("PAPER LEARNING RUN")
        print(f"date: {args.date}")
        print(f"status: {out.get('status')}")
        print(f"closed_trades_ingested: {run.get('closed_trades_ingested')}")
        print(f"cycle_reviews: {run.get('cycle_reviews')}")
        print(f"rejected_candidates: {run.get('rejected_candidates')}")
        print(f"patterns: {run.get('patterns')}")
        print(f"hypotheses: {run.get('hypotheses')}")
        print(f"broadcast_items: {run.get('broadcast_items')}")
        print("orders_placed: 0")
    return 0 if out.get("status") == "OK" else 1


if __name__ == "__main__":
    raise SystemExit(main())
