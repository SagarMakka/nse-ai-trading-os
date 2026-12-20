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
from app.opportunity_injection import run_injection_once


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run one capped opportunity injection pass.")
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--paper", action="store_true")
    args = parser.parse_args(argv)
    out = run_injection_once(load_config(), paper=args.paper or True)
    print(json.dumps(out, indent=2, default=str))
    return 0 if out.get("status") not in {"BLOCKED"} else 1


if __name__ == "__main__":
    raise SystemExit(main())

