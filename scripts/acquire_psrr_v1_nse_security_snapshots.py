#!/usr/bin/env python3
"""Acquire the bounded official NSE CM-MII snapshots needed by PSRR-V1."""
from __future__ import annotations

import csv
import datetime as dt
import gzip
import hashlib
import io
import json
import pathlib
import time
import requests

ROOT = pathlib.Path(__file__).resolve().parents[1]
ART = ROOT / "artifacts" / "psrr_v1_master" / "nse_tick_authority"
CFG = ROOT / "artifacts" / "psrr_v1_master" / "dhan_instrument_master" / "fixed-20-normalized-2026-10-14.json"
RAW = ART / "raw" / "security_files"
RAW.mkdir(parents=True, exist_ok=True)


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def dates_from_dhan() -> list[dt.date]:
    sid = json.loads(CFG.read_text(encoding="utf-8"))["records"][0]["security_id"]
    obj = json.loads((ART / "dhan_daily_reference" / f"{sid}.json").read_text(encoding="utf-8"))
    from zoneinfo import ZoneInfo
    return sorted({dt.datetime.fromtimestamp(float(ts), dt.timezone.utc).astimezone(ZoneInfo("Asia/Kolkata")).date() for ts in obj["timestamp"]})


def required_dates() -> list[dt.date]:
    dates = dates_from_dhan()
    by_month: dict[tuple[int, int], list[dt.date]] = {}
    for value in dates:
        by_month.setdefault((value.year, value.month), []).append(value)
    out = {dt.date(2024, 2, 29), dt.date(2024, 5, 31), dt.date(2024, 6, 28)}
    for year, month in [(y, m) for y in (2024, 2025, 2026) for m in range(1, 13) if (y, m) in by_month]:
        if (year, month) < (2024, 6) or (year, month) > (2026, 7):
            continue
        out.add(min(by_month[(year, month)]))
    out.add(dt.date(2025, 4, 15))
    return sorted(out)


def main() -> None:
    dates = required_dates()
    requested = [{
        "source_date": value.isoformat(),
        "filename": f"NSE_CM_security_{value.strftime('%d%m%Y')}.csv.gz",
        "url": f"https://nsearchives.nseindia.com/content/cm/NSE_CM_security_{value.strftime('%d%m%Y')}.csv.gz",
        "purpose": "first applicable trading-day security/tick snapshot or rule validation",
    } for value in dates]
    req_path = ART / "required_security_snapshot_dates.json"
    req_path.write_text(json.dumps({"generated_at_utc": dt.datetime.now(dt.timezone.utc).isoformat(), "dates": requested}, indent=2) + "\n", encoding="utf-8")

    session = requests.Session()
    headers = {"User-Agent": "Mozilla/5.0", "Accept": "application/octet-stream", "Referer": "https://www.nseindia.com/all-reports"}
    session.get("https://www.nseindia.com", headers=headers, timeout=30)
    results = []
    for item in requested:
        destination = RAW / item["filename"]
        if destination.exists():
            body = destination.read_bytes()
            status = "CACHED"
        else:
            response = session.get(item["url"], headers=headers, timeout=60)
            body = response.content
            status = "ACQUIRED" if response.status_code == 200 and body[:2] == b"\x1f\x8b" else f"HTTP_{response.status_code}"
            if status == "ACQUIRED":
                destination.write_bytes(body)
            time.sleep(0.35)
        results.append({"source_date": item["source_date"], "filename": item["filename"], "url": item["url"], "status": status, "bytes": len(body), "sha256": sha256_bytes(body) if status in ("ACQUIRED", "CACHED") else None})

    fixed = json.loads(CFG.read_text(encoding="utf-8"))["records"]
    wanted = {(x["symbol"], x["isin"]): x for x in fixed}
    wanted_ids = {str(x["security_id"]): x for x in fixed}
    snapshots = []
    for item in results:
        if item["status"] not in ("ACQUIRED", "CACHED"):
            continue
        path = RAW / item["filename"]
        with gzip.open(path, "rt", encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream)
            for row in reader:
                key = (str(row.get("TckrSymb", "")).strip(), str(row.get("ISIN", "")).strip())
                anchor = wanted.get(key) or wanted_ids.get(str(row.get("FinInstrmId", "")).strip())
                if anchor and row.get("SctySrs") == "EQ":
                    snapshots.append({
                        "source_date": item["source_date"],
                        "source_file": item["filename"],
                        "source_hash": item["sha256"],
                        "security_id": row.get("FinInstrmId"),
                        "anchor_symbol": anchor["symbol"],
                        "anchor_isin": anchor["isin"],
                        "symbol": row.get("TckrSymb"),
                        "series": row.get("SctySrs"),
                        "isin": row.get("ISIN"),
                        "security_name": row.get("FinInstrmNm"),
                        "tick_size": row.get("TickSz"),
                    })
    manifest = {
        "source": "official NSE all-reports CM-MII security file",
        "source_path_template": "https://nsearchives.nseindia.com/content/cm/NSE_CM_security_ddmmyyyy.csv.gz",
        "required_date_manifest": str(req_path),
        "requested_count": len(requested),
        "acquired_count": sum(x["status"] in ("ACQUIRED", "CACHED") for x in results),
        "failed_dates": [x for x in results if x["status"] not in ("ACQUIRED", "CACHED")],
        "fixed20_snapshot_rows": len(snapshots),
        "results": results,
        "snapshots": snapshots,
        "economic_test_run": "NO",
        "sealed_data_opened": "NO",
    }
    (ART / "security_snapshot_manifest.json").write_text(json.dumps(manifest, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"requested": len(requested), "acquired": manifest["acquired_count"], "failed": len(manifest["failed_dates"]), "fixed20_rows": len(snapshots)}, indent=2))


if __name__ == "__main__":
    main()
