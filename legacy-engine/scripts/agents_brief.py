#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.learning_engine import agent_brief, format_agent_brief


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Show agent learning brief.")
    parser.add_argument("--date")
    parser.add_argument("--today", action="store_true")
    parser.add_argument("--agent", choices=["risk", "strategy", "scanner", "execution", "war_room", "operator"])
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    date = args.date
    if args.today and not date:
        from datetime import datetime, timezone

        date = datetime.now(timezone.utc).date().isoformat()
    payload = agent_brief(agent=args.agent, date=date)
    print(json.dumps(payload, indent=2, default=str) if args.json else format_agent_brief(payload))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
