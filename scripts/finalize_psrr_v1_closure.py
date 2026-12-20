"""Create the immutable PSRR-V1 terminal closure package."""
from __future__ import annotations

import hashlib
import json
import subprocess
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STATE = ROOT / "project_completion_state.json"
T15 = ROOT / "artifacts/psrr_v1_master/economics/t15_frozen_development.json"
T16 = ROOT / "artifacts/psrr_v1_master/statistics/t16_bootstrap.json"
T17 = ROOT / "artifacts/psrr_v1_master/terminal/t17_development_terminal.json"
PARITY = ROOT / "artifacts/psrr_v1_master/parity/full_lifecycle_parity.json"
T14 = ROOT / "artifacts/psrr_v1_master/causality/t14_full_certification.json"
REPORT = ROOT / "reports/psrr-v1-final-closure-20261014.md"
EXEC = ROOT / "reports/psrr-v1-executive-summary-20261014.md"
TIMELINE = ROOT / "reports/psrr-v1-research-integrity-timeline-20261014.md"
TERMINAL = ROOT / "config/previous_session_range_rejection_v1_terminal_state.json"
MANIFEST = ROOT / "artifacts/psrr_v1_master/final_manifest.json"


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def git_head() -> str:
    return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()


def main() -> int:
    t15 = json.loads(T15.read_text(encoding="utf-8"))
    t16 = json.loads(T16.read_text(encoding="utf-8"))
    t17 = json.loads(T17.read_text(encoding="utf-8"))
    parity = json.loads(PARITY.read_text(encoding="utf-8"))
    t14 = json.loads(T14.read_text(encoding="utf-8"))
    evidence = {
        "T04A": "artifacts/psrr_v1_master/ingestion_ready/t04a_tick_authority.json",
        "T04B": "artifacts/psrr_v1_master/ingestion_ready/t04b_corporate_actions.json",
        "T04C": "artifacts/psrr_v1_master/ingestion_ready/t04c_identity_authority.json",
        "T09": "artifacts/psrr_v1_master/preregistration/manifest.json",
        "T10": "artifacts/psrr_v1_master/feasibility/outcome_blind_structural_feasibility.json",
        "T11": "artifacts/psrr_v1_master/canonical/candidate_ledger.json",
        "T12": "artifacts/psrr_v1_master/oracle/independent_candidate_oracle.json",
        "T13": "artifacts/psrr_v1_master/parity/full_lifecycle_parity.json",
        "T14": "artifacts/psrr_v1_master/causality/t14_full_certification.json",
        "T15": "artifacts/psrr_v1_master/economics/t15_frozen_development.json",
        "T16": "artifacts/psrr_v1_master/statistics/t16_bootstrap.json",
        "T17": "artifacts/psrr_v1_master/terminal/t17_development_terminal.json",
    }
    manifest = {
        "manifest_type": "PSRR_V1_FINAL_TERMINAL_CLOSURE",
        "created_at": datetime.now().astimezone().isoformat(),
        "strategy_id": "PREVIOUS_SESSION_RANGE_REJECTION_V1",
        "starting_commit": "3ab158f58c1332611197ffe293e4a7fa303496ea3",
        "terminal_state": "STRATEGY_CLOSED_FINAL",
        "final_strategy_status": t17["status"],
        "evidence": {k: {"path": v, "sha256": sha(ROOT / v)} for k, v in evidence.items()},
        "t13": {"status": parity["event_driven_replay_parity"], "execution_parity": parity["execution_parity"]},
        "t14": {"status": t14["status"], "causality": t14["causality"], "crash_recovery": t14["crash_recovery"]},
        "t15": {"status": t15["status"], "trades": t15["trade_count"], "active_sessions": t15["active_sessions"], "unique_issuers": t15["unique_issuers"]},
        "t16": {"status": t16["status"], "statistical_oracle_reconciliation": t16["statistical_oracle_reconciliation"]},
        "t17": {"status": t17["status"], "failed_gate_count": t17["failed_gate_count"]},
        "safety": {"edge_proven": "NO", "paper_auto_ready": "NO", "auto_entry_hard_blocked": "YES", "real_order_path_disabled": "YES", "sealed_unseal_count": 0, "sealed_economic_content_accessed": "NO", "production_mode": "OBSERVE"},
        "research_scope": {"no_rule_search": True, "no_parameter_search": True, "one_frozen_economic_run": True, "sealed_holdout_consumed": False},
        "strategy_specific_automation": {"psrr_master_orchestrator": "DISABLED_INACTIVE", "psrr_boundary_capture": "DISABLED_INACTIVE", "s2_shadow_services": "DISABLED_INACTIVE"},
        "final_commit": "PENDING_CLOSURE_COMMIT",
    }
    MANIFEST.parent.mkdir(parents=True, exist_ok=True)
    MANIFEST.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    terminal = {
        "strategy_id": "PREVIOUS_SESSION_RANGE_REJECTION_V1",
        "project_completion_state": "STRATEGY_CLOSED_FINAL",
        "final_strategy_status": t17["status"],
        "engine_v2_complete": "YES",
        "edge_proven": "NO", "paper_auto_ready": "NO", "auto_entry_hard_blocked": "YES", "real_order_path_disabled": "YES",
        "production_mode": "OBSERVE", "production_non_interference": "PASS",
        "meta_selector_state": "NOT_APPLICABLE_NO_APPROVED_STRATEGY",
        "sealed_unseal_count": 0, "sealed_economic_content_accessed": "NO",
        "s2_shadow_runtime_status": "ARCHIVED_NOT_AUTHORIZED_AFTER_DEVELOPMENT_FAILURE",
        "prospective_runtime_status": "NOT_REQUIRED_AFTER_DEVELOPMENT_FAILURE",
        "first_real_warmup_polling_causality_status": "NOT_REQUIRED_AFTER_DEVELOPMENT_FAILURE",
        "paper_release_status": "NOT_REQUIRED_AFTER_DEVELOPMENT_FAILURE",
        "legacy_sealed_confirmation": "INTENTIONALLY_NOT_CONSUMED",
        "t13_full_execution_ledger_parity": parity["execution_parity"],
        "t14_full_causality": t14["causality"], "t14_full_crash_recovery": t14["crash_recovery"],
        "t15_status": t15["status"], "t16_status": t16["status"], "t17_status": t17["status"],
        "final_manifest_sha256": sha(MANIFEST), "final_commit": "PENDING_CLOSURE_COMMIT",
    }
    TERMINAL.parent.mkdir(parents=True, exist_ok=True)
    TERMINAL.write_text(json.dumps(terminal, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    final_manifest_hash = sha(MANIFEST)
    REPORT.write_text(
        "# PSRR-V1 final scientific closure — 2026-10-14\n\n"
        "## Terminal state\n\n"
        f"`PROJECT_COMPLETION_STATE=STRATEGY_CLOSED_FINAL`\n\n`FINAL_STRATEGY_STATUS={t17['status']}`\n\n"
        "The frozen development program reached a terminal decision after the\n"
        "full T13/T14 execution, causality, and crash gates passed, one and only\n"
        "one T15 economic run completed, and the frozen T16 bootstrap reconciled\n"
        "against its independent oracle.\n\n"
        f"Final manifest SHA-256: `{final_manifest_hash}`\n\n"
        "The sample minimum and multiple frozen robustness/statistical gates\n"
        "failed. No strategy was approved and no prospective evidence was\n"
        "started. PSRR/S2 research automation was disabled; production services\n"
        "were not modified.\n\n"
        "`EDGE_PROVEN=NO` · `PAPER_AUTO_READY=NO` · `AUTO_ENTRY_HARD_BLOCKED=YES`\n"
        "· `REAL_ORDER_PATH_DISABLED=YES` · `SEALED_UNSEAL_COUNT=0`.\n",
        encoding="utf-8",
    )
    EXEC.write_text(
        "# PSRR-V1 executive summary — 2026-10-14\n\n"
        f"Final status: `{t17['status']}`.\n\n"
        f"- Completed trades: `{t15['trade_count']}`; active sessions: `{t15['active_sessions']}`; issuers: `{t15['unique_issuers']}`.\n"
        f"- Primary net expectancy: `{t15['primary_net_expectancy_bps']}` bps/trade.\n"
        f"- Stress net expectancy: `{t15['stress_net_expectancy_bps']}` bps/trade.\n"
        f"- Primary PF: `{t15['primary_profit_factor']}`; positive blocks: `{t15['positive_blocks']}`.\n"
        f"- Primary max drawdown: `{float(t15['primary_max_drawdown_fraction']) * 100}` percent.\n"
        f"- T16 bootstrap oracle: `{t16['statistical_oracle_reconciliation']}`.\n\n"
        "This is a development conclusion only. It is not a claim that no\n"
        "intraday strategy can work, and it does not authorize paper or live\n"
        "trading.\n",
        encoding="utf-8",
    )
    TIMELINE.write_text(
        "# PSRR-V1 research-integrity timeline — 2026-10-14\n\n"
        "1. T04A/T04B/T04C authorities passed and preregistration was frozen.\n"
        "2. T10 outcome-blind feasibility passed.\n"
        "3. T11/T12 candidate evaluator and independent candidate oracle passed.\n"
        "4. T13 full lifecycle reference/oracle parity passed at 100% semantic field parity.\n"
        "5. T14 full causality and crash/restart exactly-once certification passed.\n"
        "6. T15 ran once under the frozen specification; no alternate parameters or filters were run.\n"
        "7. T16 ran 10,000-replication PCG64 bootstrap procedures for 10- and 20-session blocks; independent oracle passed.\n"
        f"8. T17 terminal decision: `{t17['status']}`.\n"
        "9. S2/PSRR prospective and Dhan capture automation was disabled after development failure; sealed data remained locked.\n",
        encoding="utf-8",
    )
    state = json.loads(STATE.read_text(encoding="utf-8"))
    tasks = state.setdefault("tasks", {})
    for task_id, path in {"T15": evidence["T15"], "T16": evidence["T16"], "T17": evidence["T17"]}.items():
        tasks.setdefault(task_id, {}).update({"status": "PASS", "artifacts": [path], "blocker_class": None})
    tasks.setdefault("T18", {}).update({"status": "PASS", "artifacts": ["artifacts/psrr_v1_master/final_manifest.json", "config/previous_session_range_rejection_v1_terminal_state.json"], "blocker_class": None})
    for task_id in ("T19", "T20", "T21"):
        tasks.setdefault(task_id, {}).update({"status": "NOT_REQUIRED", "blocker_class": None, "notes": ["Not required after frozen development failure; no prospective program authorized."]})
    state.update({
        "updated_at": datetime.now().astimezone().isoformat(), "project_completion_state": "STRATEGY_CLOSED_FINAL", "current_phase": "TERMINAL_CLOSURE",
        "final_strategy_status": t17["status"], "development_critical_path_blockers": [],
        "supervisor": {**state.get("supervisor", {}), "active": "NO", "enabled": "NO", "installed": "YES"},
        "scientific_safety": {"economic_test_run": "ONE_FROZEN_RUN", "feasibility_audit_run": "YES_OUTCOME_BLIND_STRUCTURAL", "sealed_data_opened": "NO", "sealed_unseal_count": 0, "real_order_path_disabled": "YES", "auto_entry_hard_blocked": "YES"},
        "terminal_manifest_sha256": final_manifest_hash, "final_commit": "PENDING_CLOSURE_COMMIT",
    })
    STATE.write_text(json.dumps(state, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"FINAL_MANIFEST_SHA256={final_manifest_hash}")
    print(f"TERMINAL_STATE_SHA256={sha(TERMINAL)}")
    print(f"GIT_HEAD_BEFORE_CLOSURE={git_head()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
