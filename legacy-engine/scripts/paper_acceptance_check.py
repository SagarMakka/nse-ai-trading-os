#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.offline_acceptance import run_offline_acceptance


def main() -> int:
    parser = argparse.ArgumentParser(description="Offline fixture-based paper pipeline acceptance check.")
    parser.add_argument("--offline-fixtures", action="store_true", required=True, help="Use isolated deterministic fixtures. Never calls Dhan.")
    args = parser.parse_args()
    if not args.offline_fixtures:
        print(json.dumps({"final_verdict": "OFFLINE_PAPER_PIPELINE_ACCEPTANCE_BLOCKED", "reason": "OFFLINE_FIXTURES_REQUIRED"}, indent=2))
        return 2

    result = run_offline_acceptance(allow_paper_order=True)
    keys = [
        "dynamic_universe_status",
        "symbols_selected",
        "symbols_evaluated",
        "ltp_status",
        "candle_status",
        "quote_depth_status",
        "liquidity_status",
        "candidate_status",
        "agent_status",
        "risk_status",
        "compliance_status",
        "capital_status",
        "paper_order_status",
        "paper_exit_status",
        "live_flags",
        "final_verdict",
    ]
    print(json.dumps({key: result.get(key) for key in keys}, indent=2, default=str))
    return 0 if result.get("final_verdict") == "OFFLINE_PAPER_PIPELINE_ACCEPTANCE_PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
