#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.learning_engine import format_report, report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Human-readable PAPER learning report.")
    parser.add_argument("--date", required=True)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    payload = report(args.date)
    print(json.dumps(payload, indent=2, default=str) if args.json else format_report(payload))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
