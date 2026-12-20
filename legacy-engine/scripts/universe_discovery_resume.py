#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.universe_discovery import resume_discovery


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Resume PAPER-safe NSE universe discovery by one API-safe chunk.")
    parser.add_argument("--paper", action="store_true", required=True)
    parser.add_argument("--reset", action="store_true", help="Reset saved discovery progress before resuming.")
    parser.add_argument("--json", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    out = resume_discovery(paper=args.paper, reset=args.reset)
    if args.json:
        print(json.dumps(out, indent=2, default=str))
    else:
        for key in (
            "status",
            "total_universe_count",
            "symbols_scanned",
            "discovery_complete",
            "final_30_count",
            "final_30_source",
            "final_30_health",
            "next_allowed_request_time",
            "next_discovery_action",
        ):
            print(f"{key}: {out.get(key)}")
        print("final_30_symbols: " + ", ".join(out.get("final_30_symbols") or []))
    return 0 if out.get("status") in {"OK", "WAITING_FOR_DHAN_BUDGET"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
