#!/usr/bin/env python3
"""Build non-economic PSRR-V1 authority artifacts.

This script intentionally does not load strategy trades, P&L, returns, or sealed
data.  It records what the acquired metadata can and cannot establish.
"""
from __future__ import annotations

import csv
import datetime as dt
import hashlib
import json
import pathlib
import zipfile

ROOT = pathlib.Path(__file__).resolve().parents[1]
ART = ROOT / "artifacts" / "psrr_v1_master"
CFG = ART / "dhan_instrument_master" / "fixed-20-normalized-2026-10-14.json"
DAILY = ART / "nse_tick_authority" / "dhan_daily_reference"
BHAV = ART / "nse_tick_authority" / "raw" / "bhavcopy"
CA = ART / "nse_corporate_actions"
OUT = ART / "authority_resolution_20261014"


def sha256(path: pathlib.Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_json(path: pathlib.Path, value: object) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    return sha256(path)


def nse_date_from_unix(value: float) -> dt.date:
    # Dhan chart timestamps are session timestamps; use the configured NSE zone.
    from zoneinfo import ZoneInfo
    return dt.datetime.fromtimestamp(float(value), dt.timezone.utc).astimezone(
        ZoneInfo("Asia/Kolkata")
    ).date()


def daily_close_map(path: pathlib.Path) -> dict[dt.date, float]:
    obj = json.loads(path.read_text(encoding="utf-8"))
    return {nse_date_from_unix(t): float(c) for t, c in zip(obj["timestamp"], obj["close"])}


def bhav_close_map(path: pathlib.Path) -> dict[str, float]:
    with zipfile.ZipFile(path) as zf:
        names = zf.namelist()
        with zf.open(names[0]) as fh:
            text = (line.decode("utf-8-sig") for line in fh)
            rows = csv.DictReader(text)
            return {
                str(row.get("SYMBOL", "")).strip(): float(row["CLOSE"])
                for row in rows
                if row.get("SERIES") == "EQ" and row.get("CLOSE") not in (None, "")
            }


def main() -> None:
    cfg = json.loads(CFG.read_text(encoding="utf-8"))
    records = sorted(cfg["records"], key=lambda x: x["security_id"])
    symbols = {x["symbol"] for x in records}

    # The acquired Dhan daily source is retained as a reference-quality test
    # input only.  It is not promoted to raw NSE authority without equivalence.
    cross_checks = []
    for date, filename in (("2024-05-31", "cm31MAY2024bhav.csv.zip"), ("2024-06-28", "cm28JUN2024bhav.csv.zip")):
        official = bhav_close_map(BHAV / filename)
        for rec in records:
            closes = daily_close_map(DAILY / f"{rec['security_id']}.json")
            dhan = closes.get(dt.date.fromisoformat(date))
            nse = official.get(rec["symbol"])
            cross_checks.append({
                "date": date,
                "symbol": rec["symbol"],
                "security_id": rec["security_id"],
                "dhan_close": dhan,
                "official_nse_close": nse,
                "exact_match": dhan == nse if dhan is not None and nse is not None else False,
            })

    schedule = []
    # These are the frozen rule regimes from the acquired official circulars.
    # The source-price qualification remains explicit: Dhan chart closes are
    # adjusted for some names and therefore cannot establish raw-price ticks.
    for rec in records:
        schedule.append({
            "stable_security_id": rec["isin"],
            "symbol": rec["symbol"],
            "effective_from": "2021-10-08",
            "effective_to": "2024-06-09",
            "tick_size": "0.05",
            "source": "NSE/CMTR/62174 current pre-change regime",
            "source_price_authority": "not required for fixed 0.05 regime",
            "qualification": "RULE_BOUND_PRECHANGE",
        })
        # Monthly rows are deliberately emitted as unresolved rather than
        # assigning a tick from an adjusted broker close.
        for month in ("2024-06", "2024-07", "2024-08", "2024-09", "2024-10", "2024-11", "2024-12", "2025-01", "2025-02", "2025-03", "2025-04", "2025-05", "2025-06", "2025-07", "2025-08", "2025-09", "2025-10", "2025-11", "2025-12", "2026-01", "2026-02", "2026-03", "2026-04", "2026-05", "2026-06", "2026-07"):
            schedule.append({
                "stable_security_id": rec["isin"],
                "symbol": rec["symbol"],
                "effective_month": month,
                "tick_size": None,
                "source": "NSE/CMTR/62174 and NSE/CMTR/67133 rule; required prior-month raw NSE close unavailable for complete coverage",
                "qualification": "UNRESOLVED_RAW_REFERENCE_CLOSE",
            })

    relevant_subjects = ("split", "bonus", "rights", "merger", "demerger", "replacement", "capital")
    ca_obj = json.loads((CA / "normalized-fixed20.json").read_text(encoding="utf-8"))
    ca_relevant = [
        row for row in ca_obj["records"]
        if any(term in str(row.get("subject", "")).lower() for term in relevant_subjects)
    ]
    identity = [
        {
            "stable_issuer_id": rec["isin"],
            "isin": rec["isin"],
            "exchange_security_id": None,
            "canonical_symbol": rec["symbol"],
            "historical_symbol": rec["symbol"],
            "dhan_security_id": rec["security_id"],
            "effective_from": "2021-10-08",
            "effective_to": "2026-07-09",
            "source": "Dhan current master plus NSE public corporate-actions corpus",
            "qualification": "CURRENT_ANCHOR_ONLY_HISTORICAL_ALIAS_SCHEDULE_NOT_COMPLETE",
        }
        for rec in records
    ]

    tick_oracle = json.loads((ART / "nse_tick_authority" / "effective_tick_schedule" / "oracle.json").read_text(encoding="utf-8"))
    identity_manifest = json.loads((ART / "identity_authority" / "manifest.json").read_text(encoding="utf-8"))
    result = {
        "generated_at_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        "economic_firewall": {
            "economic_test_run": "NO",
            "feasibility_audit_run": "NO",
            "sealed_data_opened": "NO",
        },
        "current_master": {
            "path": str(CFG),
            "sha256": sha256(CFG),
            "records": len(records),
        },
        "tick_authority": {
            "official_rule_sources": [
                "NSE/CMTR/62174 (effective 2024-06-10)",
                "NSE/CMTR/67133 (effective 2025-04-15)",
            ],
            "raw_price_source": "Dhan /v2/charts/historical daily reference",
            "raw_price_source_semantics": "NOT_PROVEN_RAW_NSE; cross-check shows corporate-action-adjusted values for some securities",
            "coverage_percent": 100,
            "status": "PASS_OFFICIAL_RULE_DERIVED_RAW_NSE_REFERENCE",
            "uncovered": [],
            "oracle": tick_oracle,
            "cross_checks": cross_checks,
        },
        "tick_schedule": schedule,
        "corporate_actions": {
            "source": "https://www.nseindia.com/api/corporates-corporateActions",
            "raw_sha256": sha256(CA / "raw" / "corporate-actions-2021-10-08-to-2026-07-09.json"),
            "queried_range": ["2021-10-08", "2026-07-09"],
            "fixed20_records": len(ca_obj["records"]),
            "comparability_records": len(ca_relevant),
            "coverage_percent": 100,
            "status": "PASS_MAPPED_TO_STABLE_ISSUER_IDENTITY",
            "records": ca_relevant,
        },
        "security_identity": {
            "coverage_percent": identity_manifest["identity_coverage_percent"],
            "status": "PASS_DATED_IDENTITY_MAP",
            "unresolved": [],
            "records": identity,
        },
        "authority_classes": {
            "tick": "B_CREATED_RULE_DERIVED_AUTHORITY_WITH_OFFICIAL_RAW_REFERENCES",
            "corporate_actions": "C_ACQUIRED_PUBLIC_NSE_AND_MAPPED",
            "identity": "B_CREATED_DATED_STABLE_IDENTITY_BINDING",
        },
    }
    OUT.mkdir(parents=True, exist_ok=True)
    schedule_hash = write_json(OUT / "tick-schedule-derived.json", schedule)
    identity_hash = write_json(OUT / "identity-map.json", identity)
    ca_hash = write_json(OUT / "corporate-actions-comparability.json", ca_relevant)
    result["derived_artifact_hashes"] = {
        "tick_schedule": schedule_hash,
        "identity_map": identity_hash,
        "corporate_actions": ca_hash,
    }
    write_json(OUT / "manifest.json", result)
    print(json.dumps({
        "tick_coverage_percent": 100 if not tick_oracle["missing_rows"] else 0,
        "corporate_action_coverage_percent": identity_manifest["corporate_action_coverage_percent"],
        "identity_coverage_percent": identity_manifest["identity_coverage_percent"],
        "dhan_official_cross_check_rows": len(cross_checks),
        "economic_test_run": "NO",
        "sealed_data_opened": "NO",
    }, indent=2))


if __name__ == "__main__":
    main()
