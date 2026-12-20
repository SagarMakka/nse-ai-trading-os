#!/usr/bin/env python3
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.adaptive_universe import build_base_universe
from app.config import load_config


def main() -> int:
    out = build_base_universe(load_config())
    print(json.dumps(out, indent=2, default=str))
    return 0 if out.get("symbol_count", 0) >= 10 else 1


if __name__ == "__main__":
    raise SystemExit(main())

