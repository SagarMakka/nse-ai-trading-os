#!/usr/bin/env python3
"""Acquire only the official NSE reference-date bhavcopies for PSRR ticks."""
from __future__ import annotations

import csv
import datetime as dt
import hashlib
import io
import json
import pathlib
import zipfile
import time
import requests

ROOT = pathlib.Path(__file__).resolve().parents[1]
ART = ROOT / "artifacts" / "psrr_v1_master" / "nse_tick_authority"
RAW = ART / "raw" / "reference_bhavcopies"
RAW.mkdir(parents=True, exist_ok=True)
DAILY = ART / "dhan_daily_reference"
CFG = ROOT / "artifacts" / "psrr_v1_master" / "dhan_instrument_master" / "fixed-20-normalized-2026-10-14.json"


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def session_dates() -> list[dt.date]:
    sid = json.loads(CFG.read_text(encoding="utf-8"))["records"][0]["security_id"]
    obj = json.loads((DAILY / f"{sid}.json").read_text(encoding="utf-8"))
    from zoneinfo import ZoneInfo
    return sorted({dt.datetime.fromtimestamp(float(ts), dt.timezone.utc).astimezone(ZoneInfo("Asia/Kolkata")).date() for ts in obj["timestamp"]})


def main() -> None:
    dates = session_dates()
    by_month: dict[tuple[int, int], list[dt.date]] = {}
    for value in dates:
        by_month.setdefault((value.year, value.month), []).append(value)
    refs = {dt.date(2024, 5, 31), dt.date(2025, 3, 28)}
    for y, m in [(2024, 6), (2024, 7), (2024, 8), (2024, 9), (2024, 10), (2024, 11), (2024, 12), (2025, 1), (2025, 2), (2025, 3), (2025, 4), (2025, 5), (2025, 6), (2025, 7), (2025, 8), (2025, 9), (2025, 10), (2025, 11), (2025, 12), (2026, 1), (2026, 2), (2026, 3), (2026, 4), (2026, 5), (2026, 6), (2026, 7)]:
        prior = (y, m - 1) if m > 1 else (y - 1, 12)
        if prior in by_month:
            refs.add(max(by_month[prior]))
    refs = sorted(refs)
    requested = []
    for value in refs:
        if value < dt.date(2024, 7, 8):
            filename = f"cm{value.strftime('%d%b%Y').upper()}bhav.csv.zip"
            url = f"https://nsearchives.nseindia.com/content/historical/EQUITIES/{value.strftime('%Y')}/{value.strftime('%b').upper()}/{filename}"
            fmt = "LEGACY_CM_BHAVCOPY"
        else:
            filename = f"BhavCopy_NSE_CM_0_0_0_{value.strftime('%Y%m%d')}_F_0000.csv.zip"
            url = f"https://nsearchives.nseindia.com/content/cm/{filename}"
            fmt = "CM_UDIFF_COMMON_BHAVCOPY_FINAL"
        requested.append({"reference_date": value.isoformat(), "filename": filename, "url": url, "format": fmt})
    req = ART / "required_reference_bhavcopy_dates.json"
    req.write_text(json.dumps({"generated_at_utc": dt.datetime.now(dt.timezone.utc).isoformat(), "dates": requested}, indent=2) + "\n", encoding="utf-8")

    session = requests.Session()
    h = {"User-Agent": "Mozilla/5.0", "Accept": "application/zip", "Referer": "https://www.nseindia.com/all-reports"}
    session.get("https://www.nseindia.com", headers=h, timeout=30)
    results = []
    for item in requested:
        dest = RAW / item["filename"]
        if dest.exists():
            body = dest.read_bytes(); status = "CACHED"
        else:
            response = session.get(item["url"], headers=h, timeout=60)
            body = response.content
            status = "ACQUIRED" if response.status_code == 200 and body[:2] == b"PK" else f"HTTP_{response.status_code}"
            if status == "ACQUIRED": dest.write_bytes(body)
            time.sleep(0.35)
        results.append({**item, "status": status, "bytes": len(body), "sha256": sha(body) if status in ("ACQUIRED", "CACHED") else None})
    manifest = {"source": "official NSE historical/CM report workflow", "required_manifest": str(req), "requested_count": len(requested), "acquired_count": sum(x["status"] in ("ACQUIRED", "CACHED") for x in results), "failed": [x for x in results if x["status"] not in ("ACQUIRED", "CACHED")], "results": results, "economic_test_run": "NO", "sealed_data_opened": "NO"}
    (ART / "reference_bhavcopy_manifest.json").write_text(json.dumps(manifest, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"requested": len(requested), "acquired": manifest["acquired_count"], "failed": len(manifest["failed"])}, indent=2))


if __name__ == "__main__":
    main()
