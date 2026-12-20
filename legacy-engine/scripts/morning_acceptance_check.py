#!/usr/bin/env python3
"""IP6: Morning Acceptance / One-Command Flow diagnostic.

Read-only. Does not start sessions, write files, call broker order paths, or
print credentials.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.morning_acceptance import (
    collect_morning_acceptance_report,
    morning_acceptance_report_to_dict,
    render_morning_acceptance_human,
)


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or "-h" in args or "--help" in args:
        print(__doc__.strip())
        print("\nUsage: morning_acceptance_check.py --json|--human|--dry-run")
        return 0

    use_json = "--json" in args
    use_human = "--human" in args
    dry_run = "--dry-run" in args

    if not (use_json or use_human or dry_run):
        print("ERROR: specify --json, --human, or --dry-run", file=sys.stderr)
        return 2

    report = collect_morning_acceptance_report(dry_run=True)

    if use_json:
        print(json.dumps(morning_acceptance_report_to_dict(report), indent=2, default=str))
        return 0

    if dry_run:
        print(f"MORNING_ACCEPTANCE: {report.final_verdict}")
        print(f"READY_TO_RUN_PAPER: {str(report.ready_to_run_paper).lower()}")
        print(f"CAN_START_NOW: {str(report.can_start_now).lower()}")
        print(f"CAN_RESUME_NOW: {str(report.can_resume_now).lower()}")
        print(f"PRIMARY_BLOCKER: {report.primary_blocker or 'NONE'}")
        print(f"NEXT_SAFE_ACTION: {report.next_safe_action}")
        print(f"COMMAND_GUIDANCE: {report.command_guidance}")
        return 0

    if use_human:
        print(render_morning_acceptance_human(report))
        return 0

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
