"""Acquire bounded, pre-cutoff daily inputs for the frozen universe policy."""

from __future__ import annotations

import csv
import hashlib
import json
import time
from datetime import date, datetime, timezone
from pathlib import Path
from urllib.parse import quote
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1].parent
SNAPSHOT = ROOT / "data" / "universe" / "source" / "nifty100_snapshot.csv"
OUT = ROOT / "data" / "universe" / "daily_pre_cutoff"
MANIFEST = ROOT / "data" / "universe" / "source" / "daily_pre_cutoff_manifest.json"
START = date(2023, 4, 1)
END = date(2026, 7, 9)
PERIOD1 = int(datetime(START.year, START.month, START.day, tzinfo=timezone.utc).timestamp())
PERIOD2 = int(datetime(2026, 7, 10, tzinfo=timezone.utc).timestamp())


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _fetch(symbol: str) -> list[dict[str, object]]:
    yahoo_symbol = quote(f"{symbol}.NS", safe="")
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{yahoo_symbol}?period1={PERIOD1}&period2={PERIOD2}&interval=1d&events=div%2Csplits&includeAdjustedClose=false"
    request = Request(url, headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json"})
    with urlopen(request, timeout=30) as response:
        payload = json.load(response)
    result = (payload.get("chart") or {}).get("result") or []
    if len(result) != 1:
        raise RuntimeError(f"no unique chart result for {symbol}")
    timestamps = result[0].get("timestamp") or []
    quote_data = ((result[0].get("indicators") or {}).get("quote") or [{}])[0]
    rows = []
    for index, timestamp in enumerate(timestamps):
        stamp = datetime.fromtimestamp(timestamp, tz=timezone.utc).date()
        if stamp < START or stamp > END:
            raise RuntimeError(f"future or out-of-window row for {symbol}: {stamp.isoformat()}")
        close = (quote_data.get("close") or [None])[index]
        volume = (quote_data.get("volume") or [None])[index]
        if close is None or volume is None:
            continue
        rows.append({"date": stamp.isoformat(), "close": float(close), "volume": int(volume)})
    return rows


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    with SNAPSHOT.open("r", encoding="utf-8-sig", newline="") as handle:
        candidates = list(csv.DictReader(handle))
    if len(candidates) != 100 or any(row.get("Series") != "EQ" for row in candidates):
        raise RuntimeError("candidate snapshot is not exactly 100 ordinary EQ rows")
    files = []
    for number, row in enumerate(sorted(candidates, key=lambda item: item["Symbol"]), start=1):
        symbol = row["Symbol"]
        output = OUT / f"{symbol}.json"
        records = _fetch(symbol)
        output.write_bytes(json.dumps({"symbol": symbol, "start": START.isoformat(), "end": END.isoformat(), "rows": records}, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode() + b"\n")
        files.append({"symbol": symbol, "path": str(output), "sha256": _sha256(output), "rows": len(records)})
        print(f"{number}/100 {symbol} rows={len(records)}", flush=True)
        time.sleep(0.15)
    manifest = {
        "source": "Yahoo Finance chart API bounded daily OHLCV fallback",
        "candidate_snapshot": str(SNAPSHOT),
        "start": START.isoformat(),
        "end": END.isoformat(),
        "period1": PERIOD1,
        "period2_exclusive": PERIOD2,
        "future_rows_rejected": True,
        "files": files,
    }
    MANIFEST.write_bytes(json.dumps(manifest, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode() + b"\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
