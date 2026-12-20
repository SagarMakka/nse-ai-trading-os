"""Perform the bounded final-symbol Dhan mapping/feasibility audit."""

from __future__ import annotations

import csv
import hashlib
import io
import json
import sys
from pathlib import Path
from urllib.request import Request, urlopen

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

ROOT = Path(__file__).resolve().parents[1].parent
RANKING = ROOT / "data" / "universe" / "ranking_stage_a.json"
OUTPUT = ROOT / "data" / "universe" / "intraday_feasibility.json"
MASTER_URL = "https://images.dhan.co/api-data/api-scrip-master.csv"


def main() -> int:
    ranking = json.loads(RANKING.read_text(encoding="utf-8"))
    selected = [row for row in ranking["ranking"] if row["stage_a_selected"]]
    response = urlopen(Request(MASTER_URL, headers={"User-Agent": "Mozilla/5.0"}), timeout=60)
    body = response.read()
    master_hash = hashlib.sha256(body).hexdigest()
    matches = {}
    for row in csv.DictReader(io.StringIO(body.decode("utf-8-sig", errors="replace"))):
        symbol = (row.get("SEM_TRADING_SYMBOL") or row.get("SYMBOL_NAME") or "").strip()
        exchange = (row.get("SEM_EXM_EXCH_ID") or row.get("EXCH_ID") or "").strip()
        if symbol in {item["symbol"] for item in selected} and exchange in {"NSE", "NSE_EQ"}:
            matches[symbol] = {
                "exchange": exchange,
                "provider_security_id": row.get("SEM_SMST_SECURITY_ID") or row.get("SECURITY_ID"),
                "instrument": row.get("SEM_INSTRUMENT_NAME") or row.get("INSTRUMENT"),
            }
    credentials_present = bool(__import__("os").environ.get("DHAN_ACCESS_TOKEN") and __import__("os").environ.get("DHAN_CLIENT_ID"))
    records = []
    for item in selected:
        mapping = matches.get(item["symbol"])
        records.append({
            "symbol": item["symbol"],
            "mapping_status": "PASS" if mapping else "FAIL",
            "mapping": mapping,
            "historical_api_support": "IMPLEMENTED_IN_LOCAL_READ_ONLY_ADAPTER",
            "representative_old_date": "UNVERIFIED_NO_LOCAL_DHAN_CREDENTIALS" if not credentials_present else "NOT_RUN",
            "representative_recent_date": "UNVERIFIED_NO_LOCAL_DHAN_CREDENTIALS" if not credentials_present else "NOT_RUN",
            "intraday_feasible": False,
            "reason": "Dhan read-only credentials unavailable; no historical API request attempted" if not credentials_present else "not_run",
        })
    result = {
        "source": MASTER_URL,
        "source_sha256": master_hash,
        "selection_cutoff": "2026-07-09",
        "credentials_present": credentials_present,
        "records": records,
        "gate": "FAIL_UNVERIFIED" if not all(item["intraday_feasible"] for item in records) else "PASS",
    }
    OUTPUT.write_bytes(json.dumps(result, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode() + b"\n")
    print(json.dumps({"mapping_pass": sum(item["mapping_status"] == "PASS" for item in records), "selected": len(records), "gate": result["gate"]}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
