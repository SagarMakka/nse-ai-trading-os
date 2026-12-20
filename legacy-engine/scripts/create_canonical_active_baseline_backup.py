#!/usr/bin/env python3
"""Create a verified external baseline backup of active canonical PAPER state."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import storage  # noqa: E402
from app.canonical_active_backup import (  # noqa: E402
    CanonicalBaselineBackupError,
    create_canonical_active_baseline_backup,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Back up active canonical SQLite with the SQLite backup API."
    )
    parser.add_argument("--state-root", type=Path, default=storage.PRODUCTION_DATA_ROOT)
    parser.add_argument(
        "--destination-parent",
        type=Path,
        default=Path("/root/nse-trading-engine-backups"),
    )
    parser.add_argument(
        "--confirm-runtime-stopped",
        action="store_true",
        required=True,
        help="Required operator assertion; this command never starts or stops runtime.",
    )
    args = parser.parse_args(argv)
    try:
        result = create_canonical_active_baseline_backup(
            state_root=args.state_root,
            repository_root=ROOT,
            destination_parent=args.destination_parent,
        )
    except (CanonicalBaselineBackupError, OSError) as exc:
        print(
            json.dumps(
                {
                    "ok": False,
                    "status": str(exc),
                    "paper_only": True,
                    "runtime_started": False,
                },
                indent=2,
                sort_keys=True,
            )
        )
        return 2
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
