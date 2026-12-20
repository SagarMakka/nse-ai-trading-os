#!/usr/bin/env python3
"""Runtime Integration Check — read-only master control plane CLI.

Usage:
    env PYTHONPATH=. venv/bin/python scripts/runtime_integration_check.py --json
    env PYTHONPATH=. venv/bin/python scripts/runtime_integration_check.py --human
    env PYTHONPATH=. venv/bin/python scripts/runtime_integration_check.py --dry-run
"""

from __future__ import annotations

import json
import sys
from typing import NoReturn

from app.runtime_integration_control_plane import (
    collect_runtime_integration_report,
    integration_report_to_dict,
    human_readable_summary,
)


def _die(msg: str) -> NoReturn:
    print(msg, file=sys.stderr)
    sys.exit(1)


def main() -> None:
    args = [a for a in sys.argv[1:] if a and not a.startswith("--no-")]

    if not args or "-h" in args or "--help" in args:
        print(__doc__.strip())
        sys.exit(0)

    is_human = "--human" in args
    is_json = "--json" in args
    is_dry_run = "--dry-run" in args

    if not (is_human or is_json or is_dry_run):
        _die("ERROR: specify at least one of --json, --human, --dry-run")

    report = collect_runtime_integration_report(dry_run=True)

    if is_dry_run:
        print(f"FINAL: {report.final_status}")
        print(f"PRIMARY_BLOCKER: {report.primary_blocker or 'NONE'}")
        print(f"NEXT_SAFE_ACTION: {report.next_safe_action}")
        print(f"PAPER_ENTRY_ALLOWED: {str(report.paper_entry_allowed).lower()}")
        print(f"PAPER_RUNTIME_ALLOWED: {str(report.paper_runtime_allowed).lower()}")
        print(f"CAN_START_NEW_SESSION: {str(report.can_start_new_session).lower()}")
        print(f"CAN_RESUME: {str(report.can_resume_existing_session).lower()}")
        print(f"AUTO_HEALER: {'DRY_RUN_ONLY' if report.should_run_auto_healer else 'NOT_NEEDED'}")
        print(f"LTP_FALLBACK: {'AVAILABLE' if report.should_use_ltp_derived_fallback else 'NOT_AVAILABLE'}")
        print(f"EXIT_ATTENTION: {str(report.paper_exit_attention_required).lower()}")
        if report.blockers:
            print(f"BLOCKERS: {'; '.join(report.blockers)}")
        if report.warnings:
            print(f"WARNINGS: {'; '.join(report.warnings)}")
        return

    if is_json:
        data = integration_report_to_dict(report)
        print(json.dumps(data, indent=2, default=str))
        return

    if is_human:
        print(human_readable_summary(report))
        return


if __name__ == "__main__":
    main()
