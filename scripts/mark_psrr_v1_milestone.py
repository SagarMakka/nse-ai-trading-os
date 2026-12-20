"""Advance the durable local project state after the validated T13/T14 milestone."""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STATE = ROOT / "project_completion_state.json"


def main() -> int:
    state = json.loads(STATE.read_text(encoding="utf-8"))
    tasks = state.setdefault("tasks", {})
    accepted = {
        "T04A": ["artifacts/psrr_v1_master/ingestion_ready/t04a_tick_authority.json"],
        "T04B": ["artifacts/psrr_v1_master/ingestion_ready/t04b_corporate_actions.json"],
        "T04C": ["artifacts/psrr_v1_master/ingestion_ready/t04c_identity_authority.json"],
        "T09": ["artifacts/psrr_v1_master/preregistration/manifest.json"],
        "T10": ["artifacts/psrr_v1_master/feasibility/outcome_blind_structural_feasibility.json"],
        "T11": ["artifacts/psrr_v1_master/canonical/candidate_ledger.json"],
        "T12": ["artifacts/psrr_v1_master/oracle/independent_candidate_oracle.json"],
        "T13": ["artifacts/psrr_v1_master/parity/full_lifecycle_parity.json"],
        "T14": ["artifacts/psrr_v1_master/causality/t14_full_certification.json"],
    }
    for task_id, artifacts in accepted.items():
        tasks.setdefault(task_id, {})
        tasks[task_id].update({"status": "PASS", "artifacts": artifacts, "blocker_class": None})
    tasks.setdefault("T15", {}).update({
        "status": "READY", "artifacts": [], "blocker_class": None,
        "notes": ["Exactly one frozen development economic run is released after T13/T14 gates."],
    })
    for task_id in ("T16", "T17", "T18"):
        tasks.setdefault(task_id, {}).update({"status": "PENDING", "artifacts": []})
    tasks.setdefault("T19", {}).update({"status": "WAITING_TIME", "blocker_class": "E", "notes": ["Prospective-only Dhan observation; never a development dependency."]})
    state.update({
        "updated_at": datetime.now().astimezone().isoformat(),
        "project_completion_state": "IN_PROGRESS_DEVELOPMENT_ECONOMICS",
        "current_phase": "DEVELOPMENT_ECONOMICS",
        "final_strategy_status": "NOT_YET_EVALUATED",
        "development_critical_path_blockers": ["T15_ONE_FROZEN_DEVELOPMENT_ECONOMIC_RUN", "T16_BOOTSTRAP_STATISTICAL_CERTIFICATION", "T17_FROZEN_GATE_DECISION"],
        "development_depends_on_dhan_capture": "NO",
        "scientific_safety": {
            "economic_test_run": "NO",
            "feasibility_audit_run": "YES_OUTCOME_BLIND_STRUCTURAL",
            "sealed_data_opened": "NO",
            "sealed_unseal_count": 0,
            "real_order_path_disabled": "YES",
            "auto_entry_hard_blocked": "YES",
        },
    })
    STATE.write_text(json.dumps(state, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print("T13_T14_DURABLE_STATE=PASS")
    print(f"T15_STATUS={tasks['T15']['status']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
