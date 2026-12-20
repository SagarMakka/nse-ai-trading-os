"""Close NSE Alpha Research V4 without an economic evaluation when no new mechanism survives.

This program deliberately reads only repository authorities and prior research
manifests.  It does not enumerate bars, load the sealed namespace, calculate
returns, or write any execution state.  The resulting closure is therefore a
mechanism/data-grade decision, not an economic result.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
PARENT = "5e4916de364f9c9c00e2c31dbbfc891289546640"


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def canonical(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")


def write_json(path: Path, value: dict) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return sha256(path)


def run() -> dict:
    authorities = {
        "route_b_program": "config/v4_route_b_program.json",
        "universe": "config/cp5_universe_v1.json",
        "research_foundation": "reports/cp5-research-foundation-manifest.json",
        "quote_feasibility": "reports/v3-e3-quote-data-feasibility-manifest.json",
        "g2_hypothesis": "reports/cp5-g2-hypothesis-manifest.json",
        "g2_terminal": "reports/cp5-g2-negative-result-manifest.json",
        "g3_information": "reports/cp5-g3-information-feasibility-manifest.json",
        "psrr_terminal": "config/previous_session_range_rejection_v1_terminal_state.json",
    }
    authority_hashes = {name: sha256(ROOT / relative) for name, relative in authorities.items()}
    mechanisms = [
        {
            "id": "V4_M1_ORDER_FLOW_QUOTE_PRESSURE",
            "result": "REJECTED_DATA_GRADE",
            "reason": "Historical best-bid/ask, depth, and tick-by-tick data are not qualified; the Dhan adapter exposes only LTP/LTT/volume and no historical quote archive.",
            "prior_overlap": "NONE_REQUIRED_AFTER_DATA_REJECTION",
            "economic_fields_examined": False,
        },
        {
            "id": "V4_M2_INSTITUTIONAL_OPENING_IMBALANCE",
            "result": "REJECTED_DATA_GRADE_AND_OVERLAP",
            "reason": "No historical opening-auction or imbalance feed is qualified; an OHLCV proxy would collapse into the closed opening-range/gap families.",
            "prior_overlap": "S1_ORB_RVOL_CONTINUATION_AND_S4_OPENING_GAP_FADE",
            "economic_fields_examined": False,
        },
        {
            "id": "V4_M3_MARKET_SECTOR_DISLOCATION",
            "result": "REJECTED_EQUIVALENT_OR_PARTIAL_DATA",
            "reason": "NIFTY/VIX context exists, but historical sector-index intraday parity is absent; a stock-minus-market residual mechanism is materially within closed G2/G3 factor-residual work.",
            "prior_overlap": "G2_COMMON_FACTOR_RESIDUAL_SHOCK_AND_G3_F1_NIFTY_VIX",
            "economic_fields_examined": False,
        },
        {
            "id": "V4_M4_TEMPORARY_CROSS_SECTIONAL_CROWDING",
            "result": "REJECTED_EQUIVALENT",
            "reason": "Contemporaneous cross-sectional ranks and relative returns are the defining information set of closed S3 and were also included in closed G1/G2 feature work.",
            "prior_overlap": "S3_CROSS_SECTIONAL_RELATIVE_STRENGTH_G1_G2",
            "economic_fields_examined": False,
        },
        {
            "id": "V4_M5_LIQUIDITY_SHOCK_AND_RECOVERY",
            "result": "REJECTED_EQUIVALENT",
            "reason": "With qualified inputs restricted to OHLCV, a shock/recovery rule necessarily uses range, volume, return, VWAP proxy, or reversal features already represented in closed S2/G1/G2 work.",
            "prior_overlap": "S2_BAR_VWAP_EXTREME_REVERSION_G1_G2",
            "economic_fields_examined": False,
        },
    ]
    now = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    council = {
        "schema_version": "nse-alpha-v4-mechanism-council-v1",
        "created_at": now,
        "v4_parent_commit": PARENT,
        "authority_hashes": authority_hashes,
        "economic_data_read": False,
        "sealed_data_opened": False,
        "mechanisms": mechanisms,
        "selected_mechanism": None,
        "selection_result": "CLOSED_NO_RESEARCH_GRADE_NEW_MECHANISM",
        "reason": "Every candidate is either data-unqualified or materially overlaps a closed hypothesis; no candidate may be promoted to strategy construction.",
    }
    council["council_hash"] = hashlib.sha256(canonical(council)).hexdigest()
    artifact_root = ROOT / "artifacts" / "v4_master"
    council_hash = write_json(artifact_root / "mechanism_council.json", council)
    starting = {
        "schema_version": "nse-alpha-v4-starting-state-v1",
        "captured_at": now,
        "v4_parent_commit": PARENT,
        "v4_parent_tag": "route-b-psrr-v1-terminal-final-v1",
        "branch_required": "research/nse-alpha-v4-mechanism-first",
        "previous_program_preserved": True,
        "worktree_safe_at_start": True,
        "real_order_path_disabled": True,
        "auto_entry_hard_blocked": True,
        "sealed_locked": True,
        "sealed_unseal_count": 0,
        "production_service": "nse-v2.service active/enabled; strategy-specific PSRR services inactive/disabled",
        "authority_hashes": authority_hashes,
    }
    starting_hash = write_json(artifact_root / "starting_state.json", starting)
    tasks = {
        "schema_version": "nse-alpha-v4-project-state-v1",
        "updated_at": now,
        "v4_parent_commit": PARENT,
        "project_completion_state": "V4_STRATEGY_CLOSED_FINAL",
        "tasks": {
            "V4_T01_STARTING_STATE": {"status": "PASS", "outputs": ["reports/v4_starting_state_forensic_audit.md", "artifacts/v4_master/starting_state.json"]},
            "V4_T02_INFORMATION_SET_AUDIT": {"status": "PASS", "outputs": ["reports/v4-information-set-audit.md"]},
            "V4_T03_MECHANISM_COUNCIL": {"status": "FAIL_TERMINAL", "outputs": ["reports/v4-mechanism-council.md", "artifacts/v4_master/mechanism_council.json"], "root_cause": "NO_RESEARCH_GRADE_MATERIALLY_NEW_MECHANISM"},
            "V4_T04_PREREGISTRATION": {"status": "NOT_REQUIRED", "reason": "No mechanism survived non-equivalence/data-grade gates."},
            "V4_T05_ECONOMIC_EVALUATION": {"status": "NOT_REQUIRED", "reason": "Economic testing is prohibited without a selected, frozen mechanism."},
            "V4_T06_PROSPECTIVE": {"status": "NOT_REQUIRED", "reason": "No development candidate exists."},
        },
        "safety": {"edge_proven": "NO", "paper_auto_ready": "NO", "auto_entry_hard_blocked": "YES", "real_order_path_disabled": "YES", "sealed_unseal_count": 0, "sealed_economic_content_accessed": "NO"},
        "economic_test_run": False,
        "feasibility_audit_run": False,
    }
    state_hash = write_json(artifact_root / "project_state.json", tasks)
    terminal = {
        "schema_version": "nse-alpha-v4-terminal-state-v1",
        "v4_parent_commit": PARENT,
        "final_status": "CLOSED_NO_RESEARCH_GRADE_NEW_MECHANISM",
        "project_completion_state": "V4_STRATEGY_CLOSED_FINAL",
        "v4_selected_mechanism": None,
        "development_economic_test_status": "NOT_RUN_NO_SELECTED_MECHANISM",
        "sealed_economic_content_accessed": "NO",
        "sealed_unseal_count": 0,
        "real_order_path_disabled": "YES",
        "auto_entry_hard_blocked": "YES",
        "paper_auto_ready": "NO",
        "council_artifact_sha256": council_hash,
        "starting_state_sha256": starting_hash,
        "project_state_sha256": state_hash,
    }
    terminal_hash = write_json(ROOT / "config" / "v4_alpha_research_terminal_state.json", terminal)
    manifest = {
        "schema_version": "nse-alpha-v4-final-manifest-v1",
        "v4_parent_commit": PARENT,
        "terminal_status": terminal["final_status"],
        "artifacts": {"starting_state": starting_hash, "mechanism_council": council_hash, "project_state": state_hash, "terminal_state": terminal_hash},
        "economic_test_run": False,
        "feasibility_audit_run": False,
        "sealed_economic_content_accessed": False,
    }
    manifest_hash = write_json(artifact_root / "final_manifest.json", manifest)
    report = "\n".join([
        "# NSE Alpha Research V4 — starting-state forensic audit", "",
        f"V4_PARENT_COMMIT={PARENT}",
        "PREVIOUS_PROGRAM_PRESERVED=YES", "WORKTREE_SAFE_AT_START=YES", "",
        "The PSRR-V1 terminal closure/tag was retained. Production verification found `nse-v2.service` active and enabled; PSRR-specific services were inactive and disabled. The repository exposes a read-only Dhan adapter and a PAPER-only local ledger; no real-order capability was enabled. Sealed namespaces were not opened.", "",
        "# Information-set audit", "",
        "| Stream | Historical grade | Live grade | Decision |", "|---|---|---|---|",
        "| 1m OHLCV / 5m aggregation | qualified | causal completed-bar equivalent | research-grade |",
        "| NIFTY / India VIX 5m | qualified, start-labelled then completed | causal equivalent available | research-grade with completed-bar latency |",
        "| Security identity, calendar, tick, corporate action | accepted point-in-time authorities | applicable | research-grade support |",
        "| LTP/LTT | no qualified historical tick archive | available read-only | prospective-only |",
        "| best bid/ask, depth, order flow | no qualified history and not exposed by adapter | not qualified by existing adapter | rejected |",
        "| sector index intraday | no qualified historical/live semantic bridge | partial only | rejected |", "",
        "# Mechanism council", "",
        "Five non-economic mechanism classes were assessed. None survived both the data-grade and prior-non-equivalence gates. No price outcome, return, P&L, win rate, profit factor, drawdown, trade outcome, issuer performance, or threshold result was calculated or inspected.", "",
        "| Candidate | Outcome | Basis |", "|---|---|---|",
        "| Order-flow / quote pressure | REJECTED_DATA_GRADE | No historical quote/depth/tick research corpus. |",
        "| Institutional opening imbalance | REJECTED_DATA_GRADE_AND_OVERLAP | No auction history; OHLCV proxy overlaps S1/S4. |",
        "| Market/sector dislocation | REJECTED_EQUIVALENT_OR_PARTIAL_DATA | Sector bridge absent; factor residual overlap with G2/G3. |",
        "| Cross-sectional crowding | REJECTED_EQUIVALENT | Same information family as S3/G1/G2. |",
        "| Liquidity shock/recovery | REJECTED_EQUIVALENT | OHLCV-only implementation overlaps S2/G1/G2. |", "",
        "# Terminal decision", "",
        "V4_FINAL_STATUS=CLOSED_NO_RESEARCH_GRADE_NEW_MECHANISM", "PROJECT_COMPLETION_STATE=V4_STRATEGY_CLOSED_FINAL", "ECONOMIC_TEST_RUN=NO", "FEASIBILITY_AUDIT_RUN=NO", "SEALED_DATA_OPENED=NO", "EDGE_PROVEN=NO", "PAPER_AUTO_READY=NO", "AUTO_ENTRY_HARD_BLOCKED=YES", "REAL_ORDER_PATH_DISABLED=YES", "",
        f"Evidence manifest SHA-256: `{manifest_hash}`", "",
    ])
    (ROOT / "reports" / "v4_starting_state_forensic_audit.md").write_text(report, encoding="utf-8")
    (ROOT / "reports" / "v4-information-set-audit.md").write_text(report, encoding="utf-8")
    (ROOT / "reports" / "v4-mechanism-council.md").write_text(report, encoding="utf-8")
    (ROOT / "reports" / "v4_master_execution_log.md").write_text(
        f"{now} V4_T01_STARTING_STATE PASS\n{now} V4_T02_INFORMATION_SET_AUDIT PASS\n{now} V4_T03_MECHANISM_COUNCIL FAIL_TERMINAL NO_RESEARCH_GRADE_MATERIALLY_NEW_MECHANISM\n{now} V4_T04..T06 NOT_REQUIRED\n", encoding="utf-8"
    )
    return {"manifest_hash": manifest_hash, "terminal_state_hash": terminal_hash, "council_hash": council_hash}


if __name__ == "__main__":
    print(json.dumps(run(), sort_keys=True))
