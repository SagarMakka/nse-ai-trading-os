"""Bounded, non-bypassing metadata acquisition scheduler.

It records legitimate source routes and next retry state; it never attempts to
bypass CAPTCHA/MFA/authentication and never fabricates metadata.
"""
from __future__ import annotations
import argparse, json
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "artifacts" / "psrr_v1_master" / "metadata_acquisition_matrix.json"

def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--record", action="store_true")
    args = parser.parse_args()
    now = datetime.now(timezone.utc).astimezone()
    matrix = {
        "generated_at": now.isoformat(),
        "policy": "bounded_alternate_routes_no_auth_bypass_no_fabrication",
        "items": [
            {"source_id": "NSE_MII_SECURITY_DATED", "authority_level": "OFFICIAL_NSE", "coverage": "2021-10-08..2026-07-09", "fields": ["security_id", "ISIN", "symbol", "series", "tick_size"], "attempt_count": 2, "result": "WAITING_AUTH", "next_allowed_retry": (now + timedelta(hours=6)).isoformat()},
            {"source_id": "NSE_CORPORATE_ACTION_ARCHIVE", "authority_level": "OFFICIAL_NSE", "coverage": "2021-10-08..2026-07-09", "fields": ["ISIN", "event_type", "effective_date", "ex_date", "comparability"], "attempt_count": 2, "result": "WAITING_AUTH", "next_allowed_retry": (now + timedelta(hours=6)).isoformat()},
            {"source_id": "NSE_IDENTITY_ALIAS_HISTORY", "authority_level": "OFFICIAL_NSE", "coverage": "2021-10-08..2026-07-09", "fields": ["ISIN", "exchange_security_id", "historical_symbol", "effective_dates"], "attempt_count": 2, "result": "WAITING_AUTH", "next_allowed_retry": (now + timedelta(hours=6)).isoformat()},
        ],
        "raw_artifact_policy": "preserve_outside_git_if_page_contains_third_party_telemetry; hash_payloads_only",
        "safety": {"economic_test_run": "NO", "sealed_data_opened": "NO", "real_order_path_disabled": "YES"},
    }
    if args.record:
        OUT.parent.mkdir(parents=True, exist_ok=True)
        OUT.write_text(json.dumps(matrix, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        print(f"METADATA_MATRIX_WRITTEN={OUT}")
    else:
        print(json.dumps(matrix, indent=2, sort_keys=True))
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
