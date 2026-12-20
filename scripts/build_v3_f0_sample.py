"""Fetch only bounded pre-cutoff NSE announcement windows and freeze 50 IDs."""

from __future__ import annotations

import json
from pathlib import Path

import requests

from nse_v2.v3_f0_earnings import sample_hash, select_sample


ROOT = Path(__file__).resolve().parents[1]
URL = "https://www.nseindia.com/api/corporate-announcements"
WINDOWS = [(year, f"01-05-{year}", "09-07-2026" if year == 2026 else f"30-06-{year}") for year in range(2020, 2027)]
QUOTAS = {year: 7 for year in range(2020, 2027)} | {2025: 8}


def main() -> None:
    session = requests.Session()
    session.headers.update({
        "User-Agent": "Mozilla/5.0",
        "Accept": "application/json",
        "Referer": "https://www.nseindia.com/companies-listing/corporate-filings-announcements",
    })
    rows = []
    counts = {}
    for year, start, end in WINDOWS:
        response = session.get(URL, params={"index": "equities", "from_date": start, "to_date": end}, timeout=60)
        response.raise_for_status()
        year_rows = response.json()
        rows.extend(year_rows)
        counts[str(year)] = {
            "window": [start, end],
            "raw_rows": len(year_rows),
            "result_candidates": sum(
                "clarification" not in str(row.get("desc") or "").lower()
                and "revised" not in str(row.get("desc") or "").lower()
                and ("financial results" in str(row.get("desc") or "").lower()
                     or (row.get("desc") == "Outcome of Board Meeting"
                         and "financial results" in str(row.get("attchmntText") or "").lower()))
                and all(row.get(key) for key in ("seq_id", "symbol", "sm_isin", "exchdisstime"))
                for row in year_rows
            ),
        }
    sample = select_sample(rows, QUOTAS, "CP5-RESEARCH-PROGRAM-V3-F0")
    out = {
        "sample_count": len(sample),
        "sample_hash": sample_hash(sample),
        "selection_seed": "CP5-RESEARCH-PROGRAM-V3-F0",
        "quotas": QUOTAS,
        "windows": counts,
        "records": sample,
    }
    path = ROOT / "reports" / "v3-f0-sample-metadata.json"
    path.write_text(json.dumps(out, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({"sample_count": len(sample), "sample_hash": out["sample_hash"], "windows": counts}, sort_keys=True))


if __name__ == "__main__":
    main()
