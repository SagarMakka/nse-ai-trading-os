#!/usr/bin/env python3
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.auto_healer_once import format_status
from app.auto_healer import build_status


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="PAPER-only auto-healer watch loop.")
    parser.add_argument("--interval-seconds", type=int, default=30)
    parser.add_argument("--no-heal", action="store_true")
    args = parser.parse_args(argv)
    while True:
        status = build_status(no_heal=args.no_heal)
        print(format_status(status), flush=True)
        time.sleep(max(5, int(args.interval_seconds)))


if __name__ == "__main__":
    raise SystemExit(main())
