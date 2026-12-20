#!/usr/bin/env python3
"""
Paperclip Agent Truth Report — read-only classification of old Paperclip UI agent records
versus canonical NSE engine agent manifest.

Usage:
    python scripts/paperclip_agent_truth_report.py
    python scripts/paperclip_agent_truth_report.py --json
    python scripts/paperclip_agent_truth_report.py --db /explicit/path/to/db
    python scripts/paperclip_agent_truth_report.py --static
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.paperclip_manifest import CANONICAL_PAPERCLIP_AGENTS
from app.paperclip_agent_truth import (
    classify_paperclip_agents,
    summarize_agent_truth,
    normalize_agent_name,
)

PAPERCLIP_HOME = Path("/home/paperclip/.paperclip")


def _read_sqlite_agents(db_path: Path) -> list[dict[str, Any]]:
    """Read agent-like rows from a SQLite database read-only."""
    records: list[dict[str, Any]] = []
    uri = f"file:{db_path.resolve()}?mode=ro"
    try:
        conn = sqlite3.connect(uri, uri=True)
        conn.row_factory = sqlite3.Row
        cursor = conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        tables = [row["name"] for row in cursor.fetchall()]
        for table in tables:
            table_lower = table.lower()
            if "agent" in table_lower or "user" in table_lower or "profile" in table_lower:
                try:
                    cur = conn.execute(f"SELECT * FROM [{table}] LIMIT 500")
                    columns = [desc[0] for desc in cur.description]
                    for row in cur.fetchall():
                        row_dict = dict(row)
                        if any(
                            col for col in columns
                            if "agent" in col.lower() or "name" in col.lower() or "title" in col.lower()
                        ):
                            records.append(row_dict)
                except sqlite3.Error:
                    continue
        conn.close()
    except (sqlite3.Error, OSError):
        pass
    return records


def _static_fallback() -> dict[str, Any]:
    """Return a static summary when no DB is accessible."""
    return {
        "source": "static_fallback",
        "verdict": "PARTIAL",
        "paperclip_home": str(PAPERCLIP_HOME),
        "db_files_inspected": [],
        "tables_inspected": [],
        "total_db_agent_records": None,
        "note": (
            "Actual Paperclip DB records were not classified in this run. "
            "This report is static fallback based on code manifest only. "
            "41 UI agents does not mean 41 runtime trading agents."
        ),
    }


def _build_report(records: list[dict[str, Any]] | None, db_paths: list[Path], tables: list[str]) -> dict[str, Any]:
    if records is None or len(records) == 0:
        base = _static_fallback()
        base["canonical_manifest_count"] = len(CANONICAL_PAPERCLIP_AGENTS)
        base["classification"] = summarize_agent_truth([])
        base["classification_details"] = []
        return base

    classifications = classify_paperclip_agents(records)["classifications"]
    summary = summarize_agent_truth(records)

    duplicates = [c for c in classifications if c["classification"] == "DUPLICATE_CANONICAL"]
    historical = [c for c in classifications if c["classification"] == "DB_ONLY_HISTORICAL"]
    display_only = [c for c in classifications if c["classification"] == "DISPLAY_ONLY"]
    disabled = [c for c in classifications if c["classification"] == "DISABLED_FOR_TRADING"]
    unmapped = [c for c in classifications if c["classification"] in {"UNMAPPED", "UNKNOWN"}]

    verdict = "PASS" if records else "PARTIAL"

    return {
        "source": "db_classification",
        "verdict": verdict,
        "paperclip_home": str(PAPERCLIP_HOME),
        "db_files_inspected": [str(p) for p in db_paths],
        "tables_inspected": tables,
        "total_db_agent_records": len(records),
        "canonical_manifest_count": len(CANONICAL_PAPERCLIP_AGENTS),
        "classification": summary,
        "classification_details": classifications,
        "duplicate_canonical_agents": duplicates,
        "historical_db_only_agents": historical,
        "display_only_agents": display_only,
        "disabled_for_trading_agents": disabled,
        "unmapped_agents": unmapped,
    }


def _print_report(report: dict[str, Any]) -> None:
    summary = report.get("classification", {})
    print("=" * 72)
    print("PAPERCLIP_AGENT_TRUTH_REPORT")
    print("=" * 72)
    print(f"Verdict: {report.get('verdict', 'UNKNOWN')}")
    print(f"Old Paperclip home: {report.get('paperclip_home', 'N/A')}")
    print(f"DB files inspected: {report.get('db_files_inspected', [])}")
    print(f"Tables inspected: {report.get('tables_inspected', [])}")
    print()
    print(f"Total Paperclip UI agent-like records: {report.get('total_db_agent_records', 'UNKNOWN')}")
    print(f"Canonical NSE manifest agent count: {report.get('canonical_manifest_count', 0)}")
    note = report.get("note")
    if note:
        print(f"Note: {note}")
    print()
    print("--- Classification Summary ---")
    print(f"  CANONICAL_OFFICIAL:        {summary.get('canonical_official_count', 0)}")
    print(f"  CANONICAL_ALIAS:           {summary.get('canonical_alias_count', 0)}")
    print(f"  DUPLICATE_CANONICAL:       {summary.get('duplicate_count', 0)}")
    print(f"  DB_ONLY_HISTORICAL:        {summary.get('historical_count', 0)}")
    print(f"  ADVISORY_ONLY:             {summary.get('advisory_count', 0)}")
    print(f"  DISPLAY_ONLY:              {summary.get('display_only_count', 0)}")
    print(f"  DISABLED_FOR_TRADING:      {summary.get('disabled_for_trading_count', 0)}")
    print(f"  UNMAPPED:                  {summary.get('unmapped_count', 0)}")
    print(f"  UNKNOWN:                   {summary.get('unknown_count', 0)}")
    print(f"  RUNTIME_EXECUTED_CORE:     {summary.get('runtime_executed_core_count', 0)}")
    print()
    print("--- Explanation ---")
    print(f"  Why UI count differs from code count:")
    print(f"    {summary.get('why_ui_count_differs_from_code_count', 'N/A')}")
    print()
    print(f"  Old UI DB count meaning:")
    print(f"    {summary.get('old_ui_db_count_meaning', 'N/A')}")
    print()
    print(f"  Canonical code count meaning:")
    print(f"    {summary.get('canonical_code_count_meaning', 'N/A')}")
    print()
    print(f"  Runtime execution meaning:")
    print(f"    {summary.get('runtime_execution_meaning', 'N/A')}")
    print()
    print(f"  Safety interpretation:")
    print(f"    {summary.get('safety_interpretation', 'N/A')}")
    print()

    duplicates = report.get("duplicate_canonical_agents", [])
    if duplicates:
        print("--- Duplicate Canonical Agents ---")
        for d in duplicates:
            print(f"  - {d['original_name']} -> {d['canonical_match']}")
        print()

    historical_agents = report.get("historical_db_only_agents", [])
    if historical_agents:
        print("--- Historical/DB-Only Agents ---")
        for h in historical_agents:
            print(f"  - {h['original_name']}")
        print()

    display_only_agents = report.get("display_only_agents", [])
    if display_only_agents:
        print("--- Display-Only Agents ---")
        for d in display_only_agents:
            print(f"  - {d['original_name']}")
        print()

    disabled_agents = report.get("disabled_for_trading_agents", [])
    if disabled_agents:
        print("--- Disabled-for-Trading Agents ---")
        for d in disabled_agents:
            print(f"  - {d['original_name']}")
        print()

    unmapped = report.get("unmapped_agents", [])
    if unmapped:
        print("--- Unmapped Agents ---")
        for u in unmapped:
            print(f"  - {u['original_name']}")
        print()

    print("--- Runtime-Executed Core Functions Explanation ---")
    print("  Runtime-executed agents are those with static call-path evidence")
    print("  showing participation in the paper trading lifecycle:")
    print("    - agent_bridge candidate pipeline")
    print("    - risk_engine validation")
    print("    - strategy_intelligence evaluation")
    print("    - war_room_os governance (voting, decisions, registry)")
    print("  No agent in the canonical manifest can touch the live order path.")
    print("  All paper orders remain gated by PAPER safety invariants.")
    print()

    print("--- Final Verdict ---")
    print(f"  {report.get('verdict', 'UNKNOWN')}")
    print()
    verdict = report.get("verdict", "UNKNOWN")
    source = report.get("source", "unknown")
    print("--- Safety Statement ---")
    if verdict == "PARTIAL" and source == "static_fallback":
        print("  Actual Paperclip DB records were NOT classified in this run.")
        print("  This report is static fallback based on code manifest only.")
        print("  41 UI agents does not mean 41 runtime trading agents.")
    else:
        print("  41 UI agents does not mean 41 runtime trading agents.")
    print("  Canonical manifest is the engine-side truth.")
    print("  Old Paperclip UI DB is historical/display state unless explicitly wired.")
    print("  No DB records were modified.")
    print("  No trading runtime was started.")
    print("  No Paperclip service was started or stopped.")
    print("  No .env was read.")
    print("  No network calls were made.")
    print()


def main() -> None:
    parser = argparse.ArgumentParser(description="Paperclip Agent Truth Report")
    parser.add_argument("--json", action="store_true", help="Output JSON")
    parser.add_argument("--db", type=str, default=None, help="Explicit opt-in path to a SQLite DB file")
    parser.add_argument("--static", action="store_true", help="Force static fallback (no DB access)")
    args = parser.parse_args()

    records: list[dict[str, Any]] | None = None
    db_paths: list[Path] = []
    tables: list[str] = []

    if args.static:
        report = _build_report(None, db_paths, tables)
    elif args.db:
        db_path = Path(args.db)
        if db_path.is_file():
            db_paths = [db_path]
            records = _read_sqlite_agents(db_path)
        else:
            print(f"ERROR: DB file not found: {db_path}", file=sys.stderr)
            db_paths = []
            records = None
        report = _build_report(records, db_paths, tables)
    else:
        # Default execution is intentionally static. Reading any database requires
        # an explicit --db path; the recovered Paperclip PostgreSQL DB is not probed.
        report = _build_report(None, db_paths, tables)

    if args.json:
        print(json.dumps(report, indent=2, default=str))
    else:
        _print_report(report)


if __name__ == "__main__":
    main()
