#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.universe_discovery import run_discovery


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="PAPER-safe NSE market-open broad universe discovery.")
    parser.add_argument("--paper", action="store_true", required=True)
    parser.add_argument("--reset", action="store_true", help="Reset saved discovery progress before scanning.")
    parser.add_argument("--json", action="store_true", help="Print full JSON payload.")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    out = run_discovery(paper=args.paper, reset=args.reset)
    if args.json:
        print(json.dumps(out, indent=2, default=str))
    else:
        keys = [
            "status",
            "total_universe_count",
            "chunks_attempted",
            "symbols_scanned",
            "fresh_ltp_count",
            "missing_ltp_count",
            "discovery_complete",
            "discovery_progress_percent",
            "candidate_pool_count",
            "final_30_count",
            "final_30_source",
            "final_30_health",
            "next_discovery_action",
            "provider_status",
            "dhan_budget_status",
            "next_allowed_request_time",
        ]
        for key in keys:
            print(f"{key}: {out.get(key)}")
        print("final_30_symbols: " + ", ".join(out.get("final_30_symbols") or []))
    return 0 if out.get("status") == "OK" else 1


if __name__ == "__main__":
    raise SystemExit(main())
