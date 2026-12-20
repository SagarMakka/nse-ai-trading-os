#!/usr/bin/env python3
"""Run the operator-authorized bounded canonical-active startup smoke."""
from __future__ import annotations

import argparse
import json
import signal
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.canonical_active_startup_smoke import CanonicalActiveStartupSmokeError, run


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Bounded canonical-active startup smoke; no provider, approval, or order path.")
    parser.add_argument("--report-path", required=True, type=Path)
    parser.add_argument("--timeout-seconds", type=int, default=30)
    args = parser.parse_args(argv)
    if not 1 <= args.timeout_seconds <= 60:
        parser.error("--timeout-seconds must be between 1 and 60")

    def _deadline(_signum, _frame):
        raise CanonicalActiveStartupSmokeError("CANONICAL_ACTIVE_STARTUP_SMOKE_TIMEOUT")

    previous_term = signal.signal(signal.SIGTERM, _deadline)
    previous_alarm = signal.signal(signal.SIGALRM, _deadline)
    signal.setitimer(signal.ITIMER_REAL, args.timeout_seconds)
    try:
        result = run(report_path=args.report_path)
    except CanonicalActiveStartupSmokeError as exc:
        print(json.dumps({"status": "CANONICAL_ACTIVE_STARTUP_SMOKE_BLOCKED", "reason": str(exc)}, sort_keys=True))
        return 2
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGTERM, previous_term)
        signal.signal(signal.SIGALRM, previous_alarm)
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
