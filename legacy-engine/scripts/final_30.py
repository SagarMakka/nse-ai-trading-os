#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.universe_discovery import final_30_lock_status, final_30_payload
from app.storage import read_only_state_context


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Show current NSE PAPER final 30 discovery candidates.")
    parser.add_argument("--json", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    with read_only_state_context():
        payload = final_30_payload()
        lock = final_30_lock_status()
    if args.json:
        print(json.dumps({"lock": lock, "final_30": payload}, indent=2, default=str))
        return 0
    print(f"final_30_lock_status: {lock.get('final_30_lock_status')}")
    print(f"final_30_lock_date: {lock.get('date')}")
    print(f"final_30_source: {payload.get('final_30_source')}")
    print(f"discovery_complete: {payload.get('discovery_complete')}")
    print(f"total_universe_count: {payload.get('total_universe_count')}")
    print(f"symbols_scanned: {payload.get('symbols_scanned')}")
    print(f"final_30_count: {payload.get('final_30_count')}")
    print(f"final_30_health: {payload.get('final_30_health')}")
    print("final_30_symbols: " + ", ".join(payload.get("symbols") or []))
    print(f"provider_status: {payload.get('provider_status')}")
    print(f"dhan_budget_status: {payload.get('dhan_budget_status')}")
    print(f"next_allowed_request_time: {payload.get('next_allowed_request_time')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
