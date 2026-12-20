#!/usr/bin/env python3
from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.paper_watch import build_snapshot, format_live_monitor

LOG_FILE = ROOT / "logs" / "paper_session.log"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Live NSE PAPER operator monitor.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--human", action="store_true", help="Show the concise operator dashboard (default).")
    mode.add_argument("--raw", action="store_true", help="Preserve the original raw paper-session log tail.")
    parser.add_argument("--once", action="store_true", help="Print once and exit.")
    parser.add_argument("--verbose", action="store_true", help="Show all warnings and Final30 symbols in human mode.")
    parser.add_argument("--interval-seconds", type=int, default=30, help="Human dashboard refresh interval.")
    return parser


def raw_tail(*, once: bool) -> int:
    if not LOG_FILE.exists():
        return 0
    if not once:
        os.execvp("tail", ["tail", "-f", str(LOG_FILE)])
    lines = [line for line in LOG_FILE.read_text(errors="replace").splitlines() if line.strip()]
    if lines:
        print(lines[-1])
    return 0


def human_monitor(*, once: bool, verbose: bool, interval_seconds: int) -> int:
    interval = max(1, interval_seconds)
    while True:
        snapshot = build_snapshot(interval_seconds=interval)
        print(format_live_monitor(snapshot, verbose=verbose), flush=True)
        if once:
            return 0
        time.sleep(interval)
        print(flush=True)


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.raw:
        return raw_tail(once=args.once)
    return human_monitor(once=args.once, verbose=args.verbose, interval_seconds=args.interval_seconds)


if __name__ == "__main__":
    raise SystemExit(main())
