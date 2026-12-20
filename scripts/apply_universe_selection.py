"""Apply the frozen Stage-A pre-cutoff universe rule and emit an audit ranking."""

from __future__ import annotations

import csv
import hashlib
import json
import statistics
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from nse_v2.universe_selection import select_with_sector_cap


ROOT = Path(__file__).resolve().parents[1].parent
SNAPSHOT = ROOT / "data" / "universe" / "source" / "nifty100_snapshot.csv"
INPUT_DIR = ROOT / "data" / "universe" / "daily_pre_cutoff"
OUTPUT = ROOT / "data" / "universe" / "ranking_stage_a.json"
CUTOFF = date(2026, 7, 9)


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> int:
    with SNAPSHOT.open("r", encoding="utf-8-sig", newline="") as handle:
        rows = {row["Symbol"]: row for row in csv.DictReader(handle)}
    ranked_input = []
    audit = []
    for symbol, candidate in sorted(rows.items()):
        payload = json.loads((INPUT_DIR / f"{symbol}.json").read_text(encoding="utf-8"))
        daily = payload["rows"]
        dates = [date.fromisoformat(row["date"]) for row in daily]
        history_sessions = len(daily)
        history_span_days = (max(dates) - min(dates)).days if dates else 0
        history_ok = history_sessions >= 756 and history_span_days >= 1095 and max(dates) <= CUTOFF
        window = daily[-120:]
        valid_window = [row for row in window if row["close"] > 0 and row["volume"] >= 0]
        metric = statistics.median(row["close"] * row["volume"] for row in valid_window) if valid_window else 0.0
        liquidity_ok = len(valid_window) >= 100 and metric >= 1_000_000_000
        instrument_ok = candidate.get("Series") == "EQ"
        reasons = []
        if not history_ok:
            reasons.append("HISTORY_INELIGIBLE")
        if not liquidity_ok:
            reasons.append("LIQUIDITY_FLOOR_OR_COVERAGE")
        if not instrument_ok:
            reasons.append("NON_EQ_SERIES")
        item = {
            "symbol": symbol,
            "company_name": candidate["Company Name"],
            "isin": candidate["ISIN Code"],
            "sector": candidate["Industry"],
            "history_sessions": history_sessions,
            "history_span_days": history_span_days,
            "history_eligible": history_ok,
            "liquidity_metric": round(metric, 2),
            "liquidity_valid_sessions": len(valid_window),
            "liquidity_eligible": liquidity_ok,
            "instrument_eligible": instrument_ok,
            "exclusion_reason": ";".join(reasons) or "",
            "latest_daily_date": max(dates).isoformat() if dates else None,
        }
        audit.append(item)
        if not reasons:
            ranked_input.append(item)
    selected, excluded = select_with_sector_cap(ranked_input, target_size=20, sector_cap=4)
    selected_symbols = {item["symbol"] for item in selected}
    ranking = []
    for rank, item in enumerate(sorted(audit, key=lambda row: (-row["liquidity_metric"], row["symbol"])), start=1):
        if item["symbol"] in selected_symbols:
            reason = "STAGE_A_SELECTED"
        elif item["exclusion_reason"]:
            reason = item["exclusion_reason"]
        else:
            reason = next((row["exclusion_reason"] for row in excluded if row["symbol"] == item["symbol"]), "TARGET_SIZE_REACHED")
        ranking.append({"rank": rank, **item, "stage_a_selected": item["symbol"] in selected_symbols, "selection_reason": reason})
    output = {
        "selection_cutoff": CUTOFF.isoformat(),
        "candidate_index": "NIFTY 100",
        "candidate_snapshot_sha256": sha256(SNAPSHOT),
        "candidate_count": len(rows),
        "liquidity_lookback": 120,
        "liquidity_metric": "median_daily_traded_value_inr=median(close*volume)",
        "liquidity_floor_inr": 1_000_000_000,
        "minimum_history_sessions": 756,
        "minimum_history_span_days": 1095,
        "eligible_before_sector_cap": len(ranked_input),
        "stage_a_selected_count": len(selected),
        "ranking": ranking,
    }
    OUTPUT.write_bytes(json.dumps(output, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode() + b"\n")
    print(json.dumps({"eligible_before_sector_cap": len(ranked_input), "stage_a_selected_count": len(selected), "symbols": [row["symbol"] for row in selected]}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
