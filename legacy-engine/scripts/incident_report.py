#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.incident_manager import create_incident_report
from app.telemetry import collect_telemetry


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate a sanitized PAPER auto-healer incident report.")
    parser.add_argument("--reason", default="OPERATOR_REQUEST")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    out = create_incident_report(args.reason, collect_telemetry(), playbook="REPORT_ONLY")
    if args.json:
        print(json.dumps(out, indent=2, default=str))
    else:
        print(f"status: {out.get('status')}")
        print(f"reason: {out.get('reason')}")
        print(f"path: {out.get('path')}")
        print("credentials_printed: false")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
