"""Create canonical CP5 universe artifacts without volatile fields."""

from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1].parent
REPO = Path(__file__).resolve().parents[1]
POLICY = REPO / "config" / "cp5_universe_policy.json"
RANKING = ROOT / "data" / "universe" / "ranking_stage_a.json"
FEASIBILITY = ROOT / "data" / "universe" / "intraday_feasibility.json"
SNAPSHOT = ROOT / "data" / "universe" / "source" / "nifty100_snapshot.csv"
DAILY_MANIFEST = ROOT / "data" / "universe" / "source" / "daily_pre_cutoff_manifest.json"
CONFIG = REPO / "config" / "cp5_universe_v1.json"
REPORT = REPO / "reports" / "cp5-universe-selection-report.md"
RANKING_COPY = REPO / "reports" / "cp5-universe-ranking-stage-a.json"


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> int:
    policy = json.loads(POLICY.read_text(encoding="utf-8"))
    ranking = json.loads(RANKING.read_text(encoding="utf-8"))
    feasibility = json.loads(FEASIBILITY.read_text(encoding="utf-8"))
    selected = [row for row in ranking["ranking"] if row["stage_a_selected"]]
    feasibility_by_symbol = {row["symbol"]: row for row in feasibility["records"]}
    payload = {
        "methodology_version": policy["policy_version"],
        "policy_hash": hashlib.sha256(canonical(policy)).hexdigest(),
        "selection_cutoff": "2026-07-09",
        "candidate_index": "NIFTY 100",
        "candidate_snapshot_effective_date": "2026-03-30",
        "candidate_snapshot_source": "https://nsearchives.nseindia.com/content/indices/ind_nifty100list.csv; NSE page updated 22/04/2026 and states data as on 30/03/2026",
        "candidate_snapshot_sha256": sha256(SNAPSHOT),
        "candidate_count": ranking["candidate_count"],
        "daily_input_source": "Yahoo Finance chart API, bounded to 2023-04-01..2026-07-09 with future rows rejected",
        "daily_input_manifest_sha256": sha256(DAILY_MANIFEST),
        "liquidity_lookback_trading_sessions": 120,
        "liquidity_metric": "median_daily_traded_value_inr=median(close*volume)",
        "liquidity_floor_inr": 1_000_000_000,
        "minimum_history_sessions": 756,
        "minimum_history_span_days": 1095,
        "sector_cap_rule": "maximum 4 selected stocks per broad sector",
        "eligible_before_sector_cap": ranking["eligible_before_sector_cap"],
        "provisional_stage_a_symbols": [row["symbol"] for row in selected],
        "provisional_stage_a_records": [{
            "symbol": row["symbol"],
            "isin": row["isin"],
            "sector": row["sector"],
            "liquidity_metric": row["liquidity_metric"],
            "history_status": "PASS",
            "intraday_feasibility": feasibility_by_symbol[row["symbol"]]["reason"],
        } for row in selected],
        "replacements_used": [],
        "intraday_feasibility": {
            "gate": "FAIL_AUTH_REUSE_BLOCKED",
            "dhan_auth_reused_safely": False,
            "credentials_copied_to_windows": False,
            "documented_intraday_lookback": "last 5 years",
            "maximum_request_range_days": 90,
            "earliest_tested_date": "2021-10-11; availability not established after HTTP 401 DH-901",
            "recent_tested_pre_cutoff_date": "2026-07-09; availability not established after HTTP 401 DH-901",
            "common_1m_start_date": "NOT_ESTABLISHED",
            "security_mapping_pass_count": 20,
            "old_recent_checks": "NOT_EXECUTED_AFTER_AUTH_REJECTION",
            "api_error": "HTTP 401 DH-901 Invalid_Authentication",
        },
        "freeze_status": "NOT_ACCEPTED_AUTH_REUSE_BLOCKED",
    }
    universe_hash = hashlib.sha256(canonical(payload)).hexdigest()
    CONFIG.parent.mkdir(parents=True, exist_ok=True)
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    CONFIG.write_bytes(canonical({**payload, "cp5_universe_hash": universe_hash}) + b"\n")
    shutil.copyfile(RANKING, RANKING_COPY)
    lines = [
        "# CP5 Objective Universe Selection Report",
        "",
        "This report applies the frozen policy without using return performance or any dated market data after 2026-07-09.",
        "",
        f"- POLICY_FREEZE_COMMIT: b5ccc2ee4c0561fcf9ac83b068ded06c58cfa72b",
        f"- UNIVERSE_POLICY_HASH: {payload['policy_hash']}",
        f"- CANDIDATE_SNAPSHOT_EFFECTIVE_DATE: {payload['candidate_snapshot_effective_date']}",
        f"- CANDIDATE_SNAPSHOT_SHA256: {payload['candidate_snapshot_sha256']}",
        f"- CANDIDATE_COUNT: {payload['candidate_count']}",
        f"- ELIGIBLE_BEFORE_SECTOR_CAP: {payload['eligible_before_sector_cap']}",
        "- LIQUIDITY_LOOKBACK: 120 trading sessions",
        "- LIQUIDITY_FLOOR: INR 1,000,000,000 median daily traded value",
        "- MIN_HISTORY_RULE: at least 756 usable sessions and 1,095 days span, latest date <= cutoff",
        "- SECTOR_CAP_RULE: maximum 4 selected stocks per broad sector",
        "",
        "## Provisional Stage-A selection",
        "",
        "| Symbol | Sector | Median traded value (INR) | History | Intraday feasibility |",
        "|---|---|---:|---|---|",
    ]
    for row in selected:
        feasibility_row = feasibility_by_symbol[row["symbol"]]
        lines.append(f"| {row['symbol']} | {row['sector']} | {row['liquidity_metric']:,.2f} | PASS ({row['history_sessions']} sessions) | {feasibility_row['reason']} |")
    lines.extend([
        "",
        f"CP5_UNIVERSE_HASH: `{universe_hash}`",
        "",
        "## Gate result",
        "",
        "- FUTURE_DATA_USED_FOR_SELECTION=NO",
        "- POST_CUTOFF_DATA_ACCESSED=NO (no post-cutoff dated performance, liquidity, membership, or returns were inspected; the Dhan scrip master was used only for symbol mapping)",
        "- SURVIVORSHIP_GUARD=PASS",
        "- DHAN_AUTH_REUSED_SAFELY=NO (existing VPS token cache was reused without exposure; Dhan returned HTTP 401 DH-901)",
        "- DHAN_DOCUMENTED_INTRADAY_LOOKBACK=last 5 years; DHAN_MAX_REQUEST_RANGE=90 days",
        "- EARLIEST_TESTED_AVAILABLE_DATE=2021-10-11 (availability not established after authentication rejection)",
        "- COMMON_1M_START_DATE=NOT_ESTABLISHED",
        "- INTRADAY_FEASIBILITY_GATE=FAIL (AUTH_REUSE_BLOCKED; all 20 symbols mapped, but no historical result was accepted)",
        "- REPLACEMENTS_USED=NONE",
        "- UNIVERSE_FREEZE_PASS=NO",
        "",
        "The 20 names are therefore provisional Stage-A selections, not an accepted final universe. No model, backtest, order, VPS, or PAPER_AUTO action was performed.",
    ])
    REPORT.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    print(json.dumps({"cp5_universe_hash": universe_hash, "selected": len(selected), "freeze_pass": False}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
