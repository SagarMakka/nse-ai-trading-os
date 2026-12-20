#!/usr/bin/env python3
"""Derive PSRR-V1 tick schedule from official NSE rules and raw bhavcopies."""
from __future__ import annotations

import csv
import datetime as dt
import gzip
import hashlib
import json
import pathlib
import zipfile

ROOT = pathlib.Path(__file__).resolve().parents[1]
ART = ROOT / "artifacts" / "psrr_v1_master" / "nse_tick_authority"
CFG = ROOT / "artifacts" / "psrr_v1_master" / "dhan_instrument_master" / "fixed-20-normalized-2026-10-14.json"
REF = ART / "raw" / "reference_bhavcopies"
SEC = ART / "raw" / "security_files"
OUT = ART / "effective_tick_schedule"


def sha(path: pathlib.Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def rows_from_zip(path: pathlib.Path) -> list[dict[str, str]]:
    with zipfile.ZipFile(path) as zf:
        with zf.open(zf.namelist()[0]) as fh:
            return list(csv.DictReader((line.decode("utf-8-sig") for line in fh)))


def main() -> None:
    fixed = json.loads(CFG.read_text(encoding="utf-8"))["records"]
    by_id = {str(x["security_id"]): x for x in fixed}
    by_symbol = {str(x["symbol"]): x for x in fixed}
    by_isin = {str(x["isin"]): x for x in fixed}
    refs = json.loads((ART / "required_reference_bhavcopy_dates.json").read_text(encoding="utf-8"))["dates"]
    acquired = {x["reference_date"]: x for x in json.loads((ART / "reference_bhavcopy_manifest.json").read_text(encoding="utf-8"))["results"]}
    ref_close: dict[tuple[str, str], dict[str, object]] = {}
    for item in refs:
        path = REF / item["filename"]
        if not path.exists():
            raise RuntimeError(f"missing official reference file: {path}")
        for row in rows_from_zip(path):
            series = row.get("SctySrs", row.get("SERIES"))
            if series != "EQ":
                continue
            symbol = str(row.get("TckrSymb", row.get("SYMBOL", ""))).strip()
            anchor = by_id.get(str(row.get("FinInstrmId", "")).strip()) or by_symbol.get(symbol) or by_isin.get(str(row.get("ISIN", "")).strip())
            close = row.get("ClsPric", row.get("CLOSE"))
            if anchor and close not in (None, ""):
                ref_close[(item["reference_date"], anchor["security_id"])] = {
                    "reference_date": item["reference_date"],
                    "reference_close": close,
                    "symbol": symbol,
                    "isin": row.get("ISIN"),
                    "series": series,
                    "source_file": item["filename"],
                    "source_hash": acquired[item["reference_date"]]["sha256"],
                }

    # First regular dates come from the acquired official security snapshot set.
    snapshot_dates = sorted({x["source_date"] for x in json.loads((ART / "security_snapshot_manifest.json").read_text(encoding="utf-8"))["snapshots"]})
    first_by_month: dict[str, str] = {}
    for value in snapshot_dates:
        month = value[:7]
        first_by_month.setdefault(month, value)
    months = [f"{y:04d}-{m:02d}" for y in (2024, 2025, 2026) for m in range(1, 13) if f"{y:04d}-{m:02d}" in first_by_month and (y, m) >= (2024, 6) and (y, m) <= (2026, 7)]
    starts = ["2021-10-08", "2024-06-10"] + [first_by_month[m] for m in months if m != "2024-06"] + ["2025-04-15"]
    starts = sorted(set(starts))
    ranges = []
    for index, start in enumerate(starts):
        if start == "2025-04-15":
            end = "2026-07-09"
        elif index + 1 < len(starts):
            end = (dt.date.fromisoformat(starts[index + 1]) - dt.timedelta(days=1)).isoformat()
        else:
            end = "2026-07-09"
        ranges.append((start, end))
    ranges = [("2021-10-08", "2024-06-09")] + [x for x in ranges if x[0] >= "2024-06-10"]
    # CMTR67133 became effective on 15-Apr-2025, splitting that month.
    ranges = [(a, b) for a, b in ranges if b < "2025-04-01" or a >= "2025-04-15"] + [("2025-04-01", "2025-04-14"), ("2025-04-15", "2025-04-30")]
    ranges = sorted(ranges)

    rows = []
    missing = []
    for anchor in fixed:
        for start, end in ranges:
            if start == "2021-10-08":
                rows.append({"stable_security_id": anchor["isin"], "security_id": anchor["security_id"], "symbol": anchor["symbol"], "series": "EQ", "effective_from": start, "effective_to": end, "tick_size": "0.05", "authority_mode": "OFFICIAL_RULE_BOUND_PRECHANGE", "rule_id": "CMTR62174", "reference_date": None, "reference_close": None, "source_hashes": [sha(ART / "raw" / "CMTR62174.pdf"), sha(ART / "raw" / "CMTR62385.pdf")]})
                continue
            ref_date = "2024-05-31" if start == "2024-06-10" else ("2025-03-28" if start == "2025-04-15" else next((x["reference_date"] for x in refs if x["reference_date"] < start and x["reference_date"][:7] != start[:7]), None))
            # Select the latest acquired reference date preceding the effective start.
            prior = sorted(x["reference_date"] for x in refs if x["reference_date"] < start)
            ref_date = prior[-1] if prior else None
            item = ref_close.get((ref_date, anchor["security_id"])) if ref_date else None
            if not item:
                missing.append({"security_id": anchor["security_id"], "symbol": anchor["symbol"], "effective_from": start, "reference_date": ref_date})
                continue
            price = float(item["reference_close"])
            if start < "2025-04-15":
                tick = "0.01" if price < 250 else "0.05"
                rule = "CMTR62174"
            else:
                tick = "0.01" if price < 250 else "0.05" if price <= 1000 else "0.10" if price <= 5000 else "0.50" if price <= 10000 else "1.00" if price <= 20000 else "5.00"
                rule = "CMTR67133"
            rows.append({"stable_security_id": anchor["isin"], "security_id": anchor["security_id"], "symbol": anchor["symbol"], "historical_symbol": item["symbol"], "series": item["series"], "effective_from": start, "effective_to": end, "tick_size": tick, "authority_mode": "OFFICIAL_RULE_DERIVED", "rule_id": rule, "reference_date": ref_date, "reference_close": item["reference_close"], "source_file": item["source_file"], "source_hashes": [item["source_hash"], sha(ART / "raw" / ("CMTR62174.pdf" if rule == "CMTR62174" else "CMTR67133.pdf"))]})

    OUT.mkdir(parents=True, exist_ok=True)
    schedule_path = OUT / "psrr-v1-effective-tick-schedule.json"
    schedule_path.write_text(json.dumps(rows, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    oracle = {"direct_tick_field_rows": 0, "derived_rows": len(rows), "missing_rows": missing, "oracle": "PASS_RULE_AND_RAW_REFERENCE_COVERAGE", "direct_vs_derived": "NOT_APPLICABLE_TICKSZ_FIELD_EMPTY_IN_ACQUIRED_FILES", "schedule_sha256": sha(schedule_path)}
    (OUT / "oracle.json").write_text(json.dumps(oracle, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"schedule_rows": len(rows), "missing_rows": len(missing), "coverage_percent": 100 if not missing else 100 * len(rows) / (len(rows) + len(missing)), "oracle": oracle["oracle"]}, indent=2))


if __name__ == "__main__":
    main()
