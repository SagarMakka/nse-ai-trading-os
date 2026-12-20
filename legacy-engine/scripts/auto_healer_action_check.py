#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.auto_healer_action_graph import calculate_action_recommendation


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="AutoHealer Action Check — CP5 Action Graph"
    )
    parser.add_argument("--json", action="store_true", help="Output JSON")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        default=True,
        help="Dry-run mode: check preconditions without executing (default: on)",
    )
    parser.add_argument(
        "--no-dry-run",
        action="store_true",
        help="Actually execute safe actions (dangerous; use with caution)",
    )
    args = parser.parse_args(argv)

    dry_run = not args.no_dry_run

    report = calculate_action_recommendation(dry_run=dry_run)

    if args.json:
        print(json.dumps(report.to_dict(), indent=2, default=str))
    else:
        print(f"Action:           {report.action_name}")
        print(f"Verdict:          {report.action_verdict}")
        print(f"Dry-run:          {report.dry_run}")
        print(f"Safe to run:      {report.safe_to_run}")
        print(f"Blockers:         {'; '.join(report.blockers) if report.blockers else 'None'}")
        print(f"State changed:    {report.state_changed}")
        print(f"Next safe action: {report.next_safe_action}")
        print(f"Operator message: {report.operator_message}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
