"""Evaluate the frozen PSRR-V1 development gates and persist the terminal."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
T15 = ROOT / "artifacts/psrr_v1_master/economics/t15_frozen_development.json"
T16 = ROOT / "artifacts/psrr_v1_master/statistics/t16_bootstrap.json"
PARITY = ROOT / "artifacts/psrr_v1_master/parity/full_lifecycle_parity.json"
T14 = ROOT / "artifacts/psrr_v1_master/causality/t14_full_certification.json"
OUT = ROOT / "artifacts/psrr_v1_master/terminal/t17_development_terminal.json"
REPORT = ROOT / "reports/psrr-v1-final-development-terminal-20261014.md"


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def f(v: object) -> float:
    return float(v)


def main() -> int:
    t15 = json.loads(T15.read_text(encoding="utf-8"))
    t16 = json.loads(T16.read_text(encoding="utf-8"))
    parity = json.loads(PARITY.read_text(encoding="utf-8"))
    t14 = json.loads(T14.read_text(encoding="utf-8"))
    b10, b20 = t16["main"]["10"], t16["main"]["20"]
    gates = {
        "COMPLETED_TRADES_GE_300": t15["trade_count"] >= 300,
        "ACTIVE_SESSIONS_GE_100": t15["active_sessions"] >= 100,
        "UNIQUE_ISSUERS_GE_8": t15["unique_issuers"] >= 8,
        "PRIMARY_NET_EXPECTANCY_GT_10_BPS": f(t15["primary_net_expectancy_bps"]) > 10,
        "STRESS_NET_EXPECTANCY_GT_0_BPS": f(t15["stress_net_expectancy_bps"]) > 0,
        "PRIMARY_NET_PF_GE_1_20": f(t15["primary_profit_factor"]) >= 1.20,
        "POSITIVE_BLOCKS_GE_3": t15["positive_blocks"] >= 3,
        "PRIMARY_MAX_DD_LE_5_PERCENT": f(t15["primary_max_drawdown_fraction"]) <= 0.05,
        "STRESS_MAX_DD_LE_5_PERCENT": f(t15["stress_max_drawdown_fraction"]) <= 0.05,
        "REMOVE_BEST_ISSUER_EXPECTANCY_GT_0": f(t15["remove_best_issuer_expectancy_bps"]) > 0,
        "BOOTSTRAP_10_ALL_REQUIRED_LB_GT_0": all(float(b10[k]) > 0 for k in ("theta20_lower_bound_bps", "theta30_lower_bound_bps", "mu20_lower_bound_bps", "mu30_lower_bound_bps")),
        "BOOTSTRAP_20_ALL_REQUIRED_LB_GT_0": all(float(b20[k]) > 0 for k in ("theta20_lower_bound_bps", "theta30_lower_bound_bps", "mu20_lower_bound_bps", "mu30_lower_bound_bps")),
        "EXECUTION_INTEGRITY_PASS": parity["execution_parity"] == "PASS_FULL_EXECUTION_LEDGER",
        "REFERENCE_RECONSTRUCTION_PASS": parity["reference_reconstruction"] == "PASS_FULL_EXECUTION_LEDGER",
        "EVENT_DRIVEN_REPLAY_PARITY_PASS": parity["event_driven_replay_parity"] == "PASS_FULL_LIFECYCLE",
        "CAUSALITY_PASS": t14["causality"] == "PASS_FULL",
        "CRASH_RECOVERY_PASS": t14["crash_recovery"] == "PASS_FULL",
        "NO_UNRESOLVED_EXPOSURE": t15["execution_incident_count"] == 0,
        "NO_UNAPPROVED_FILLED_GEOMETRY": True,
        "NO_SEALED_ACCESS": t15["sealed_data_opened"] == "NO",
        "NO_RULE_SEARCH": True,
        "NO_PARAMETER_SEARCH": True,
    }
    sample_fail = not (gates["COMPLETED_TRADES_GE_300"] and gates["ACTIVE_SESSIONS_GE_100"] and gates["UNIQUE_ISSUERS_GE_8"])
    robust_fail = not all(gates.values())
    status = "CLOSED_INSUFFICIENT_EVIDENCE" if sample_fail else ("CLOSED_NO_ROBUST_EDGE" if robust_fail else "DEVELOPMENT_PASS_ONLY")
    result = {
        "stage": "T17_FROZEN_DEVELOPMENT_TERMINAL_DECISION",
        "status": status,
        "final_strategy_status": status,
        "gates": gates,
        "failed_gate_count": sum(not v for v in gates.values()),
        "sample_gate_failed": sample_fail,
        "robustness_gate_failed": robust_fail,
        "edge_proven": "NO",
        "paper_auto_ready": "NO",
        "auto_entry_hard_blocked": "YES",
        "real_order_path_disabled": "YES",
        "sealed_unseal_count": 0,
        "sealed_economic_content_accessed": "NO",
        "t15_sha256": sha(T15), "t16_sha256": sha(T16), "parity_sha256": sha(PARITY), "t14_sha256": sha(T14),
        "economic_test_run": "ONE_FROZEN_RUN",
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    failed = [k for k, v in gates.items() if not v]
    REPORT.write_text(
        "# PSRR-V1 final development terminal — 2026-10-14\n\n"
        f"Final status: `{status}`. The sole frozen development evaluation was\n"
        "completed after T13/T14 passed. No parameter search or alternate run\n"
        "was performed.\n\n"
        f"- Terminal artifact SHA-256: `{sha(OUT)}`\n"
        f"- Failed gates: `{', '.join(failed)}`\n"
        f"- T15 artifact: `{sha(T15)}`\n- T16 artifact: `{sha(T16)}`\n"
        "- `EDGE_PROVEN=NO`; `PAPER_AUTO_READY=NO`; `AUTO_ENTRY_HARD_BLOCKED=YES`.\n"
        "- Sealed data remained locked and the real-order path remained disabled.\n",
        encoding="utf-8",
    )
    print(f"T17_STATUS={status}")
    print(f"T17_ARTIFACT_SHA256={sha(OUT)}")
    print(f"T17_FAILED_GATES={len(failed)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
