#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
IST = ZoneInfo("Asia/Kolkata")

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.morning_start_now import phase2_previous_day_cleanup


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="NSE Morning Cleanup — archive previous-day runtime and clear stale state")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="Show what would be cleaned without applying (default)")
    mode.add_argument("--apply", action="store_true", help="Explicitly apply cleanup")
    args = parser.parse_args(argv)

    result = phase2_previous_day_cleanup(dry_run=not args.apply)
    print(json.dumps(result, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
