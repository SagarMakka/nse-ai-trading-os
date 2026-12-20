#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.universe_discovery import final_30_lock_status
from app.storage import read_only_state_context


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Show today's PAPER final-30 discovery lock status.")
    parser.add_argument("--json", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    with read_only_state_context():
        payload = final_30_lock_status()
    if args.json:
        print(json.dumps(payload, indent=2, default=str))
        return 0
    print(f"date: {payload.get('date')}")
    print(f"final_30_lock_status: {payload.get('final_30_lock_status')}")
    print(f"final_30_source: {payload.get('final_30_source') or payload.get('source')}")
    print(f"final_30_count: {payload.get('final_30_count')}")
    print(f"health: {payload.get('health') or payload.get('final_30_health')}")
    print(f"discovery_complete: {payload.get('discovery_complete')}")
    print(f"total_universe_count: {payload.get('total_universe_count')}")
    print(f"symbols_scanned: {payload.get('symbols_scanned')}")
    print(f"full_universe_discovery_ran_this_cycle: {payload.get('full_universe_discovery_ran_this_cycle')}")
    print(f"runtime_scan_symbols_count: {payload.get('runtime_scan_symbols_count')}")
    print("final_30_symbols: " + ", ".join(payload.get("final_30_symbols") or []))
    if payload.get("reason"):
        print(f"reason: {payload.get('reason')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
