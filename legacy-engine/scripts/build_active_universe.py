#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.adaptive_universe import build_active_universe
from app import storage
from app.config import load_config


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build capped adaptive active universe.")
    parser.add_argument("--simulate-market-open", action="store_true")
    parser.add_argument("--state-root", help="Required non-production state root for --simulate-market-open.")
    args = parser.parse_args(argv)
    state_root = args.state_root
    if state_root and not args.simulate_market_open:
        parser.error("--state-root requires --simulate-market-open")
    if args.simulate_market_open:
        isolated_root = storage.validate_isolated_state_root(state_root, purpose="simulation")
        with storage.state_root_context(isolated_root, purpose="simulation"):
            out = build_active_universe(
                load_config(),
                simulate_market_open=True,
                state_root=str(isolated_root),
            )
    else:
        out = build_active_universe(load_config())
    print(json.dumps(out, indent=2, default=str))
    return 0 if out.get("status") != "SAFE_BLOCKED" else 1


if __name__ == "__main__":
    raise SystemExit(main())
