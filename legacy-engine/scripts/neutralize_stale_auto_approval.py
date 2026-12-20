#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.stale_auto_approval_neutralizer import neutralize_stale_auto_approval
from app.storage import read_only_state_context


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Safely neutralize stale PAPER auto-approval when no paper session is active."
    )
    parser.add_argument("--paper", action="store_true", help="Required PAPER-only guard.")
    parser.add_argument("--reason", default="AUTO_APPROVAL_WITHOUT_SESSION")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="Preview only (default)")
    mode.add_argument("--apply", action="store_true", help="Explicitly apply neutralization")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if not args.paper:
        print(json.dumps({
            "status": "BLOCKED",
            "STALE_AUTO_APPROVAL_NEUTRALIZED": False,
            "reason": "PAPER_FLAG_REQUIRED",
            "next_safe_action": "CHECK_PAPER_RUNTIME_LIFECYCLE",
        }, indent=2, default=str))
        return 2
    dry_run = not args.apply
    if dry_run:
        with read_only_state_context():
            out = neutralize_stale_auto_approval(reason=args.reason, dry_run=True)
    else:
        out = neutralize_stale_auto_approval(reason=args.reason, dry_run=False)
    print(json.dumps(out, indent=2, default=str))
    return 0 if out.get("STALE_AUTO_APPROVAL_NEUTRALIZED") is True or out.get("status") == "DRY_RUN" else 2


if __name__ == "__main__":
    raise SystemExit(main())
