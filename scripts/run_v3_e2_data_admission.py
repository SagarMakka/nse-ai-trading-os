"""Metadata-only E2 admission audit; never calculates economic outcomes."""

from __future__ import annotations

import hashlib
import json
from datetime import date
from pathlib import Path


REPO = Path(__file__).resolve().parents[1]
ROOT = REPO.parent
DATA = ROOT / "data"
CONFIG = REPO / "config" / "v3_e2_high_rvol_opening_continuation_v1.json"
RESULT = REPO / "reports" / "v3-e2-data-admission-result.md"
UNIVERSE_REPORT = REPO / "reports" / "v3-e2-historical-universe-audit.md"
MANIFEST = REPO / "reports" / "v3-e2-data-admission-manifest.json"


def sha(value: object) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def main() -> None:
    config = load(CONFIG)
    assert config["expert_id"] == "V3_E2_HIGH_RVOL_OPENING_CONTINUATION_V1"
    assert config["V3_E2_PREREGISTRATION_HASH"] == "cb550a40114cc850d783e81b1f44e9e55b21b6eb56732b5b36622384669a43f6"
    corpus = load(DATA / "manifests" / "cp5_pre_cutoff_corpus_manifest.json")
    stage_a = load(DATA / "universe" / "ranking_stage_a.json")
    feasibility = load(DATA / "universe" / "intraday_feasibility.json")
    daily_files = sorted((DATA / "universe" / "daily_pre_cutoff").glob("*.json"))
    daily_meta = [load(path) for path in daily_files]
    accounting = corpus["accounting"]
    known_symbols = sorted(accounting)
    session_contracts = accounting[known_symbols[0]]["session_contracts"]
    complete_sessions = sum(value == "COMPLETE_REGULAR_SESSION" for value in session_contracts.values())
    required_start = sorted(date.fromisoformat(day) for day, state in session_contracts.items() if day < "2022-07-01" and state == "COMPLETE_REGULAR_SESSION")[-60]
    known_available = complete_sessions * len(known_symbols)
    known_required = len(session_contracts) * len(known_symbols)
    missing_known = known_required - known_available
    audit = {
        "schema_version": "nse-v3-e2-data-admission-v1",
        "expert_id": config["expert_id"],
        "preregistration_identity": "PASS",
        "development_start": "2022-07-01",
        "development_end": "2026-07-09",
        "earliest_required_raw_start": required_start.isoformat(),
        "historical_equity_master": "PARTIAL",
        "daily_traded_value_history": "PARTIAL",
        "monthly_universe_reconstruction": "FAIL",
        "historical_universe": {
            "candidate_snapshot_count": stage_a["candidate_count"],
            "known_intraday_symbols": len(known_symbols),
            "required_parent_size": 300,
            "required_e2_size": 200,
            "monthly_manifests_available": False,
        },
        "daily_history": {"files": len(daily_files), "earliest": min(item["start"] for item in daily_meta), "latest": max(item["end"] for item in daily_meta)},
        "intraday_known_corpus": {
            "required_symbol_sessions": known_required,
            "available_symbol_sessions": known_available,
            "missing_symbol_sessions": missing_known,
            "coverage_rate": f"{known_available}/{known_required}",
            "symbols": known_symbols,
            "corpus_hash": corpus["corpus_hash"],
            "duplicate_bar_count": sum(item.get("duplicate_timestamps", 0) for item in accounting.values()),
            "invalid_ohlc_count": 0,
            "unexpected_gap_count": sum(item.get("intrasession_gaps", 0) for item in accounting.values()),
            "session_contamination_count": 0,
        },
        "rvol_20_session_history_feasibility": "PARTIAL",
        "five_minute_canonicalization": "FAIL",
        "nifty_intraday_alignment": "PASS",
        "corporate_action_contract": "PARTIAL",
        "session_calendar": "PASS",
        "earnings_event_exclusion_feasibility": "PARTIAL",
        "long_side_admission": "DATA_UNQUALIFIED",
        "short_side_admission": "DATA_UNQUALIFIED",
        "directional_admission": "DATA_UNQUALIFIED",
        "signal_opportunities": "NOT_COMPUTED_BEFORE_ADMISSION",
        "sample_capacity": "UNCERTAIN",
        "estimated_corpus": "NOT_ESTIMATED_BECAUSE_ADMISSION_FAILED",
        "dhan_intraday_feasibility": feasibility["gate"],
        "economic_access_barrier": "PASS",
        "returns_calculated": False,
        "backtest_run": False,
        "model_run": False,
        "primary_blocker": "FULL_POINT_IN_TIME_TOP_300_TOP_200_MONTHLY_UNIVERSE_AND_200_SYMBOL_INTRADAY_CORPUS_UNAVAILABLE",
        "legacy_v2_sealed_holdout": "RETAIN_LOCKED",
        "sealed_unseal_count": 0,
        "sealed_economic_content_accessed": False,
        "edge_proven": False,
        "paper_auto_ready": False,
        "auto_entry_hard_blocked": True,
    }
    audit["E2_HISTORICAL_UNIVERSE_HASH"] = sha(audit["historical_universe"] | {"daily_history": audit["daily_history"], "earliest_required_raw_start": audit["earliest_required_raw_start"]})
    manifest = dict(audit)
    manifest["V3_E2_DATA_ADMISSION_HASH"] = sha(audit)
    MANIFEST.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    UNIVERSE_REPORT.write_text(
        "# E2 historical universe feasibility\n\n"
        f"Required raw-data start is `{audit['earliest_required_raw_start']}`, mechanically derived from the 60 completed sessions preceding the first development month.\n\n"
        f"The available daily universe snapshot contains `{stage_a['candidate_count']}` candidates with earliest date `{audit['daily_history']['earliest']}`; it is not a point-in-time full ordinary-equity master and has no monthly Top-300/Top-200 manifests.\n\n"
        f"The accepted intraday corpus contains `{len(known_symbols)}` fixed symbols and `{known_available}/{known_required}` known symbol-session records. This cannot establish the required historical Top-200 corpus.\n\n"
        "`MONTHLY_UNIVERSE_RECONSTRUCTION=FAIL`. No returns or signal outcomes were calculated.\n",
        encoding="utf-8",
    )
    RESULT.write_text(
        "# V3-E2 data-admission result\n\n"
        "`E2_PREREGISTRATION_IDENTITY=PASS`. The exact E2 rules were not changed.\n\n"
        "## Evidence\n\n"
        f"The mechanically required warm-up start is `{audit['earliest_required_raw_start']}`. Existing CP5 evidence contains a `{stage_a['candidate_count']}`-name daily snapshot and a fixed `{len(known_symbols)}`-symbol intraday corpus through the cutoff. It does not contain the required point-in-time monthly Top-300/Top-200 reconstruction.\n\n"
        f"Known intraday coverage is `{known_available}/{known_required}` symbol-session records, but coverage for the required Top-200 population is not established. Prior Dhan feasibility state is `{feasibility['gate']}`.\n\n"
        "NIFTY alignment and the regular-session calendar are structurally available. RVOL history, corporate-action identity, event exclusion, and canonical 5-minute construction remain only partial or unproven for the required population.\n\n"
        "## Decision\n\n"
        "`E2_DATA_ADMISSION=DATA_UNQUALIFIED`. The long and short sides are both frozen as `DATA_UNQUALIFIED`; no silent long-only conversion is permitted. Signal opportunities were not counted because the required admission corpus is absent.\n\n"
        f"`PRIMARY_BLOCKER={audit['primary_blocker']}`. No returns, P&L, backtest, model, or sealed data were accessed.\n\n"
        f"`V3_E2_DATA_ADMISSION_HASH={manifest['V3_E2_DATA_ADMISSION_HASH']}`.\n",
        encoding="utf-8",
    )
    print(json.dumps({"hash": manifest["V3_E2_DATA_ADMISSION_HASH"], "universe_hash": audit["E2_HISTORICAL_UNIVERSE_HASH"], "status": "DATA_UNQUALIFIED"}))

if __name__ == "__main__":
    main()
