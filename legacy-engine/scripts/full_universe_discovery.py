#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import load_config
from app.universe_discovery import run_discovery


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Explicit forced full universe discovery. Never default.")
    parser.add_argument("--force", action="store_true", required=True)
    parser.add_argument("--paper", action="store_true", required=True)
    args = parser.parse_args(argv)
    out = run_discovery(load_config(), paper=args.paper, reset=True, max_chunks=None)
    out["universe_mode"] = "FULL_FORCED"
    out["full_scan_allowed"] = bool(args.force and args.paper)
    out["full_scan_used"] = bool(args.force and args.paper)
    print(json.dumps(out, indent=2, default=str))
    return 0 if out.get("status") == "OK" else 1


if __name__ == "__main__":
    raise SystemExit(main())

