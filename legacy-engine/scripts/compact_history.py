#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.history_retention import (  # noqa: E402
    RETENTION_POLICIES,
    compact_json_history,
    compact_jsonl_history,
    retention_plan,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Dry-run-first operational history compaction tool.")
    parser.add_argument("--file", choices=sorted(RETENTION_POLICIES), action="append")
    parser.add_argument("--keep-last", type=int, default=None)
    parser.add_argument("--apply", action="store_true", help="Actually archive and compact selected files.")
    parser.add_argument("--archive-dir", type=Path, default=None)
    args = parser.parse_args(argv)

    files = args.file or sorted(RETENTION_POLICIES)
    results = []
    for name in files:
        if name.endswith(".jsonl"):
            results.append(
                compact_jsonl_history(
                    name,
                    keep_last=args.keep_last,
                    dry_run=not args.apply,
                    archive_dir=args.archive_dir,
                )
            )
        else:
            results.append(
                compact_json_history(
                    name,
                    keep_last=args.keep_last,
                    dry_run=not args.apply,
                    archive_dir=args.archive_dir,
                )
            )
    print(json.dumps({"retention": retention_plan(), "results": results}, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
