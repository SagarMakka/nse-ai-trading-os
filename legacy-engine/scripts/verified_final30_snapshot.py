#!/usr/bin/env python3
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.verified_final30_snapshot import (
    build_verified_final30_snapshot,
    verified_snapshot_to_dict,
    human_summary,
)


def main(argv: list[str] | None = None) -> int:
    import argparse
    parser = argparse.ArgumentParser(
        description="CP3 VerifiedFinal30Snapshot — trade-readiness verification for every Final30 symbol."
    )
    parser.add_argument("--json", action="store_true", default=True,
                        help="Print JSON (default)")
    parser.add_argument("--human", action="store_true",
                        help="Print human-readable summary instead of JSON")
    parser.add_argument("--compact", action="store_true",
                        help="Compact single-line JSON")
    args = parser.parse_args(argv or sys.argv[1:])

    snapshot = build_verified_final30_snapshot()

    if args.human:
        print(human_summary(snapshot))
    else:
        data = verified_snapshot_to_dict(snapshot)
        indent = None if args.compact else 2
        print(json.dumps(data, indent=indent, default=str))

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
