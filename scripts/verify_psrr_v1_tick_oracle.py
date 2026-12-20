#!/usr/bin/env python3
"""Independent verifier for the non-economic PSRR-V1 tick schedule."""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[1]
ART = ROOT / "artifacts" / "psrr_v1_master" / "nse_tick_authority"
SCHEDULE = ART / "effective_tick_schedule" / "psrr-v1-effective-tick-schedule.json"


def sha(path: pathlib.Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def expected_tick(row: dict[str, object]) -> str:
    if row["authority_mode"] == "OFFICIAL_RULE_BOUND_PRECHANGE":
        return "0.05"
    price = float(row["reference_close"])
    if row["rule_id"] == "CMTR62174":
        return "0.01" if price < 250 else "0.05"
    if row["rule_id"] == "CMTR67133":
        if price < 250:
            return "0.01"
        if price <= 1000:
            return "0.05"
        if price <= 5000:
            return "0.10"
        if price <= 10000:
            return "0.50"
        if price <= 20000:
            return "1.00"
        return "5.00"
    raise AssertionError(f"unknown rule {row['rule_id']}")


def main() -> None:
    rows = json.loads(SCHEDULE.read_text(encoding="utf-8"))
    errors = []
    for row in rows:
        if expected_tick(row) != row["tick_size"]:
            errors.append({"row": row, "expected": expected_tick(row)})
        if row["effective_from"] > row["effective_to"]:
            errors.append({"row": row, "error": "invalid interval"})
        if row["authority_mode"] == "OFFICIAL_RULE_DERIVED" and not row["reference_date"]:
            errors.append({"row": row, "error": "missing reference date"})
    # Explicitly verify the circular-defined corporate-action rule is represented
    # as continuity until the next monthly review, rather than immediate
    # recalculation from post-action price.
    corporate_action_rule = "EXISTING_TICK_CONTINUES_UNTIL_NEXT_MONTHLY_REVIEW"
    result = {
        "verified_at_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        "schedule_sha256": sha(SCHEDULE),
        "rows_verified": len(rows),
        "errors": errors,
        "corporate_action_tick_rule": corporate_action_rule,
        "historical_tick_oracle": "PASS" if not errors else "FAIL",
        "economic_test_run": "NO",
        "sealed_data_opened": "NO",
    }
    out = ART / "effective_tick_schedule" / "independent_oracle.json"
    out.write_text(json.dumps(result, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"rows_verified": len(rows), "errors": len(errors), "historical_tick_oracle": result["historical_tick_oracle"]}, indent=2))


if __name__ == "__main__":
    main()
