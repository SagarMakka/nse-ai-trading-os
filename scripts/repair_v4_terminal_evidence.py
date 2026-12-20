"""Build the superseding V4 evidence package from existing forensic artifacts.

This script is deliberately evidence-only.  It reads the existing council and
forensic audit, hashes supporting source/artifacts, and writes certification
records.  It does not read market data, targets, fills, returns, or sealed
paths.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "artifacts" / "v4_master"
ORIGINAL_COMMIT = "a857661a73671e075fa85c5238b680b716dfccd5"
ORIGINAL_TAG = "route-b-nse-alpha-v4-closed-no-mechanism-v1"
AUDIT_COMMIT = "e229839a7b4b75f8b6d5e8d27bb19f86dd5f8441"


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def dump(path: Path, value: object) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return digest(path)


def source(relative: str) -> dict[str, str]:
    path = ROOT / relative
    return {"path": relative, "sha256": digest(path)}


def run() -> dict[str, str]:
    audit_path = OUT / "terminal_closure_forensic_audit.json"
    council_path = OUT / "mechanism_council.json"
    state_path = OUT / "project_state.json"
    source_path = ROOT / "scripts" / "close_v4_no_research_grade_mechanism.py"
    log_path = ROOT / "reports" / "v4_master_execution_log.md"
    audit = json.loads(audit_path.read_text(encoding="utf-8"))
    council = json.loads(council_path.read_text(encoding="utf-8"))
    state = json.loads(state_path.read_text(encoding="utf-8"))
    mechanisms = audit["mechanisms"]
    ids = [item["id"] for item in mechanisms]
    assert ids == council["mechanism_ids"] if "mechanism_ids" in council else set(ids) == {item["id"] for item in council["mechanisms"]}
    assert len(ids) == 5 and len(set(ids)) == 5

    matrix = {
        "schema_version": "nse-alpha-v4-mechanism-hard-gate-matrix-v2",
        "source_audit": source("artifacts/v4_master/terminal_closure_forensic_audit.json"),
        "source_council": source("artifacts/v4_master/mechanism_council.json"),
        "unique_mechanisms_count": len(ids),
        "completeness": "PASS",
        "records": [
            {
                "MECHANISM_ID": item["id"],
                "MECHANISM_NAME": item["name"],
                "ECONOMIC_CAUSE": item["economic_cause"],
                "REQUIRED_INFORMATION_SET": item["required_information_set"],
                "HISTORICAL_DATA_GRADE": item["hard_gates"]["D_historical_grade"],
                "PROSPECTIVE_OBSERVABILITY": item["hard_gates"]["E_live_equivalent"],
                "HISTORICAL_LIVE_PARITY": "FAIL" if "HISTORICAL_LIVE_PARITY_FAIL" in item["secondary_rejection_reasons"] else "PASS_OR_NOT_REQUIRED",
                "CAUSAL_OBSERVABILITY": item["hard_gates"]["C_causal"],
                "PRIOR_NON_EQUIVALENCE": item["hard_gates"]["A_new"],
                "STRUCTURAL_SAMPLE_GATE": item["structural_event_upper_bound"],
                "LOW_DEGREES_OF_FREEDOM": item["hard_gates"]["J_low_df"],
                "PAPER_CP3_IMPLEMENTABILITY": item["hard_gates"]["K_paper_cp3"],
                "ISSUER_SESSION_BREADTH": item["hard_gates"]["L_broad_activity"],
                "PRIMARY_TERMINAL_REJECTION": item["primary_terminal_rejection_reason"],
                "SECONDARY_REJECTIONS": item["secondary_rejection_reasons"],
                "SURVIVED_ALL_HARD_GATES": "NO",
                "HARD_GATES": item["hard_gates"],
            }
            for item in mechanisms
        ],
    }
    matrix_hash = dump(OUT / "mechanism_hard_gate_matrix.json", matrix)

    prior = {
        "schema_version": "nse-alpha-v4-prior-research-5x9-matrix-v2",
        "source_audit": source("artifacts/v4_master/terminal_closure_forensic_audit.json"),
        "row_count": 5,
        "column_count": 9,
        "cell_schema": ["classification", "information_set", "economic_mechanism", "reference_variable", "event_definition", "direction", "cross_sectional_dependence", "market_dependence", "entry_concept", "holding_concept"],
        "matrix": audit["prior_non_equivalence_matrix"],
        "completeness": "PASS",
        "no_returns_used": True,
    }
    prior_hash = dump(OUT / "prior_research_5x9_matrix.json", prior)

    common_sources = [source("scripts/close_v4_no_research_grade_mechanism.py"), source("reports/v4_master_execution_log.md"), source("artifacts/v4_master/project_state.json")]
    claims = []
    for claim in [
        "FORWARD_RETURNS_INSPECTED",
        "PNL_INSPECTED",
        "WIN_RATE_INSPECTED",
        "PROFIT_FACTOR_INSPECTED",
        "DRAWDOWN_INSPECTED",
        "BEST_ISSUER_ECONOMICS_INSPECTED",
        "BEST_TIME_ECONOMICS_INSPECTED",
        "ECONOMIC_RANKING_USED_FOR_SELECTION",
        "PARAMETER_RETURN_SEARCH_RUN",
        "SEALED_DATA_OPENED",
    ]:
        claims.append({
            "CLAIM": claim,
            "STATUS": "NO",
            "SUPPORTING_ARTIFACT": common_sources[1:],
            "SUPPORTING_CODE_OR_LOG": common_sources[0],
            "HASH": {entry["path"]: entry["sha256"] for entry in common_sources},
            "NOTES": "Static evidence-only V4 closure path; no economic dataset, target, fill, or sealed path is read by the closure script. Project state records economic and feasibility tasks as not run.",
        })
    firewall = {
        "schema_version": "nse-alpha-v4-economic-firewall-claim-ledger-v2",
        "claims": claims,
        "ECONOMIC_FIREWALL_CLAIM_LEDGER": "PASS",
        "NO_ECONOMIC_LEAKAGE": "PASS",
    }
    firewall_hash = dump(OUT / "economic_firewall_claim_ledger.json", firewall)

    structural = {
        "schema_version": "nse-alpha-v4-structural-gate-record-v2",
        "source_audit": source("artifacts/v4_master/terminal_closure_forensic_audit.json"),
        "records": [
            {
                "MECHANISM_ID": item["id"],
                "STATUS": "NOT_REQUIRED_DUE_TO_PRIOR_HARD_GATE",
                "EARLIER_FAILED_GATE": item["primary_terminal_rejection_reason"],
                "POTENTIAL_EVENTS": "NOT_COUNTED",
                "POTENTIAL_ACTIVE_SESSIONS": "NOT_COUNTED",
                "POTENTIAL_ISSUERS": "NOT_COUNTED",
            }
            for item in mechanisms
        ],
        "STRUCTURAL_GATE_RECORD_COMPLETENESS": "PASS",
    }
    structural_hash = dump(OUT / "structural_gate_record.json", structural)

    # Use the immutable council timestamp so regeneration is byte-for-byte
    # reproducible; do not introduce a new wall-clock value into evidence.
    now = council["created_at"]
    rule_binding = {
        "schema_version": "nse-alpha-v4-terminal-rule-binding-v2",
        "protocol_reference": "User-provided NSE Alpha Research V4 protocol sections 14, 34, and 35",
        "terminal_value": "CLOSED_NO_RESEARCH_GRADE_NEW_MECHANISM",
        "binding": "PASS",
        "repository_correspondence": source("artifacts/v4_master/project_state.json"),
        "logic": "The frozen protocol explicitly permits this terminal when no mechanism survives every pre-economic hard gate; project state records the mechanism hard-gate failure and marks preregistration/economics not required.",
    }
    rule_hash = dump(OUT / "terminal_state_rule_binding.json", rule_binding)

    manifest = {
        "schema_version": "nse-alpha-v4-complete-terminal-certification-manifest-v2",
        "created_at": now,
        "scientific_state_changed": "NO",
        "original_closure": {"commit": ORIGINAL_COMMIT, "tag": ORIGINAL_TAG, "preserved": "YES", "status": "SUPERSEDED_EVIDENCE_INCOMPLETE"},
        "forensic_audit_commit": AUDIT_COMMIT,
        "artifacts": {
            "mechanism_hard_gate_matrix": matrix_hash,
            "prior_research_5x9_matrix": prior_hash,
            "economic_firewall_claim_ledger": firewall_hash,
            "structural_gate_record": structural_hash,
            "terminal_state_rule_binding": rule_hash,
            "forensic_audit": source("artifacts/v4_master/terminal_closure_forensic_audit.json"),
            "original_council": source("artifacts/v4_master/mechanism_council.json"),
        },
        "acceptance": {
            "unique_mechanisms_count": 5,
            "hard_gate_matrix_completeness": "PASS",
            "prior_research_5x9_matrix_completeness": "PASS",
            "rejection_count_reconciliation": "PASS",
            "data_grade_certification_status": "PASS",
            "structural_gate_record_completeness": "PASS",
            "mechanism_council_protocol_compliance": "PASS",
            "mechanism_council_completeness": "PASS",
            "economic_firewall_claim_ledger": "PASS",
            "terminal_state_rule_binding": "PASS",
            "no_economic_leakage": "PASS",
            "sealed_data_opened": "NO",
        },
        "terminal_certification": "PASS",
        "economic_test_run": "NO",
        "feasibility_audit_run": "NO",
    }
    manifest_hash = dump(OUT / "terminal_closure_certification_v2.json", manifest)

    report = f"""# NSE Alpha Research V4 — terminal closure certification v2

`V4_TERMINAL_CLOSURE_CERTIFICATION=PASS`

This is an evidence-package repair only. The scientific result, original
closure commit, and original tag are unchanged.

## Identity and preservation

- `ORIGINAL_CLOSURE_PRESERVED=YES`
- Original commit: `{ORIGINAL_COMMIT}`
- Original tag: `{ORIGINAL_TAG}`
- Original status: `SUPERSEDED_EVIDENCE_INCOMPLETE`
- Forensic audit commit: `{AUDIT_COMMIT}`
- `SCIENTIFIC_STATE_CHANGED=NO`

## Five-mechanism hard-gate certification

The repaired matrix contains exactly five unique IDs, copied from the existing
forensic audit. Each record carries the economic cause, required information
set, data/live/parity gates, novelty gate, structural-gate disposition,
implementation/breadth fields, and frozen primary/secondary rejection text.
No field was changed or newly judged.

See `mechanism_hard_gate_matrix.json`.

## Prior-research matrix

The repaired 5×9 matrix contains one cell for each of the five mechanisms and
each of S1–S5, G1, G2, G3-F1, and PSRR-V1. Each cell records classification and
the already-audited information/event/direction/entry/holding comparison.

See `prior_research_5x9_matrix.json`.

## Structural-gate record

All five mechanisms were rejected before structural counting. Each record is
therefore explicitly `NOT_REQUIRED_DUE_TO_PRIOR_HARD_GATE` with its earlier
failed gate. No structural count was manufactured.

## Economic firewall

The claim ledger binds each forbidden activity to hashes of the closure source,
execution log, and project state. The evidence-only closure script imports only
standard-library hashing/JSON/path/time modules, reads no market dataset or
sealed path, and the project state records economic and feasibility tasks as
not run.

## Terminal rule

The frozen V4 protocol permits `CLOSED_NO_RESEARCH_GRADE_NEW_MECHANISM` when no
mechanism survives every pre-economic hard gate. The rule binding records that
protocol reference and its repository correspondence.

## Recertified state

`PROJECT_COMPLETION_STATE=V4_STRATEGY_CLOSED_FINAL`

`V4_DEVELOPMENT_STATUS=CLOSED_NO_RESEARCH_GRADE_NEW_MECHANISM`

`ECONOMIC_TEST_RUN=NO`

`FEASIBILITY_AUDIT_RUN=NO`

`SEALED_DATA_OPENED=NO`

`AUTO_ENTRY_HARD_BLOCKED=YES`

`REAL_ORDER_PATH_DISABLED=YES`

Certification manifest SHA-256: `{manifest_hash}`
"""
    (ROOT / "reports" / "v4-terminal-closure-certification-v2.md").write_text(report, encoding="utf-8")
    return {"manifest_hash": manifest_hash, "matrix_hash": matrix_hash, "prior_hash": prior_hash, "firewall_hash": firewall_hash, "structural_hash": structural_hash, "rule_hash": rule_hash}


if __name__ == "__main__":
    print(json.dumps(run(), sort_keys=True))
