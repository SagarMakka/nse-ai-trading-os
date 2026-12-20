#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.autofix_engine import run_all_playbooks, summary, ALL_PLAYBOOKS


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="NSE Morning auto-fix")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="Show what would be repaired without applying (default)")
    mode.add_argument("--apply", action="store_true", help="Explicitly apply repairs")
    parser.add_argument("--json", action="store_true", help="JSON output")
    parser.add_argument("--playbook", action="append", help="Specific playbook to run (repeatable)")
    args = parser.parse_args(argv)

    dry_run = not args.apply
    playbook_ids = args.playbook if args.playbook else None

    results = run_all_playbooks(dry_run=dry_run, playbook_ids=playbook_ids)
    counts = summary(results)

    output = {
        "dry_run": dry_run,
        "applied": args.apply,
        "summary": counts,
        "results": [r.to_dict() for r in results],
    }

    if args.json:
        print(json.dumps(output, indent=2, default=str))
    else:
        print(f"Mode: {'DRY RUN' if dry_run else 'APPLY'}")
        print(f"OK: {counts.get('OK', 0)}")
        print(f"Repaired: {counts.get('REPAIRED', 0)}")
        print(f"Repair needed: {counts.get('REPAIR_NEEDED', 0)}")
        print(f"Dry-run would repair: {counts.get('DRY_RUN_WOULD_REPAIR', 0)}")
        print(f"Blockers: {counts.get('BLOCKER', 0)}")
        print(f"Failed: {counts.get('FAILED', 0)}")
        print(f"Skipped: {counts.get('SKIPPED', 0)}")
        print()
        for r in results:
            status_char = {"OK": "O", "REPAIRED": "R", "REPAIR_NEEDED": "!", "BLOCKER": "X", "FAILED": "F", "DRY_RUN_WOULD_REPAIR": "D"}.get(r.status, "?")
            print(f"[{status_char}] {r.playbook_id}: {r.message[:120]}")

    return 1 if counts.get("BLOCKER", 0) > 0 else 0


if __name__ == "__main__":
    raise SystemExit(main())
