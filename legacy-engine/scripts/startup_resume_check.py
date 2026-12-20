#!/usr/bin/env python3
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.startup_resume_planner import (
    safe_collect_startup_resume_plan,
    startup_resume_plan_to_dict,
    render_startup_resume_human,
)


def main() -> int:
    import argparse
    parser = argparse.ArgumentParser(
        description="IP3 Startup/Resume Diagnostic Check"
    )
    parser.add_argument("--json", action="store_true", help="Output JSON")
    parser.add_argument("--human", action="store_true", help="Human-readable output")
    parser.add_argument("--dry-run", action="store_true", help="Alias for --human")
    args = parser.parse_args()

    if args.dry_run:
        args.human = True
    if not (args.json or args.human):
        args.human = True

    plan = safe_collect_startup_resume_plan()

    if args.json:
        output = startup_resume_plan_to_dict(plan)
        print(json.dumps(output, indent=2, default=str))
    else:
        print("=== IP3 STARTUP RESUME CHECK ===")
        print(render_startup_resume_human(plan))

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
