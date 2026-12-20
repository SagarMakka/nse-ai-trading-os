"""Semantics-only processor for the read-only Dhan boundary journal.

It reports packet/open compatibility and timestamp integrity only. It never
loads strategy, PAPER, CP3, ledger, or order modules and never computes a
trading outcome.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path


def process(root: Path) -> dict:
    decoded = root / "decoded-ticker.jsonl"
    rows = []
    if decoded.exists():
        for line in decoded.read_text(encoding="utf-8").splitlines():
            if line.strip():
                rows.append(json.loads(line))
    return {
        "boundary_sample_count": len(rows),
        "first_packet_equals_final_open_count": sum(bool(r.get("first_packet_equals_final_open")) for r in rows),
        "first_packet_equals_final_open_rate": (sum(bool(r.get("first_packet_equals_final_open")) for r in rows) / len(rows) if rows else None),
        "ltt_before_boundary_count": sum(bool(r.get("ltt_before_boundary")) for r in rows),
        "duplicate_ltt_count": sum(bool(r.get("duplicate_ltt")) for r in rows),
        "reconnect_affected_boundaries": sum(bool(r.get("reconnect_affected")) for r in rows),
        "missing_boundary_observations": sum(bool(r.get("missing_boundary")) for r in rows),
        "every_trade_documented_guarantee": "UNVERIFIED_OR_NO_DOCUMENTED_GUARANTEE",
        "live_first_trade_provability": "UNPROVEN",
        "economic_test_run": "NO",
        "sealed_data_opened": "NO",
        "real_order_path_disabled": "YES",
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, required=True)
    args = parser.parse_args()
    result = process(args.root)
    out = args.root / "semantics-only-report.json"
    out.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
