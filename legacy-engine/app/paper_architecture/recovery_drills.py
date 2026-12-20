from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .common import (
    ArchitectureError,
    CAMPAIGN_ROOT,
    CommandSpec,
    atomic_json,
    iso_utc,
    read_json,
    require_external_path,
    runtime_source_digest,
    sha256_file,
)


@dataclass(frozen=True)
class DrillSpec:
    drill_id: str
    production_safe: bool
    temporary_only: bool
    prerequisites: tuple[str, ...]
    expected_result: str
    cleanup: str
    market_required: bool
    test_nodes: tuple[str, ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "drill_id": self.drill_id,
            "production_safe": self.production_safe,
            "temporary_only": self.temporary_only,
            "prerequisites": list(self.prerequisites),
            "expected_result": self.expected_result,
            "cleanup": self.cleanup,
            "market_required": self.market_required,
            "test_nodes": list(self.test_nodes),
        }


def _spec(
    drill_id: str,
    *,
    production_safe: bool = False,
    temporary_only: bool = True,
    prerequisites: tuple[str, ...] = ("PAPER_ONLY", "FLAT_ECONOMIC_STATE"),
    expected_result: str = "FAIL_CLOSED_AND_RECONCILES",
    cleanup: str = "DELETE_TEMPORARY_ROOT",
    market_required: bool = False,
    test_nodes: tuple[str, ...] = ("tests/test_final_offline_market_replay.py",),
) -> DrillSpec:
    return DrillSpec(drill_id, production_safe, temporary_only, prerequisites, expected_result, cleanup, market_required, test_nodes)


DRILLS: dict[str, DrillSpec] = {
    spec.drill_id: spec
    for spec in (
        _spec("flat_restart", production_safe=True, temporary_only=False, expected_result="FLAT_RESTART_CLEAN", cleanup="CANONICAL_CLEAN_STOP", test_nodes=("tests/test_runtime_lifecycle_coordinator.py",)),
        _spec("duplicate_start", production_safe=True, temporary_only=False, expected_result="DUPLICATE_START_REJECTED", cleanup="NONE", test_nodes=("tests/test_runtime_lifecycle_coordinator.py",)),
        _spec("stale_pid", test_nodes=("tests/test_runtime_lifecycle_coordinator.py",)),
        _spec("pid_reuse", test_nodes=("tests/test_runtime_lifecycle_coordinator.py",)),
        _spec("stale_lifecycle_lease", test_nodes=("tests/test_runtime_lifecycle_coordinator.py",)),
        _spec("stale_monitor_lease", test_nodes=("tests/test_position_transition_owner.py",)),
        _spec("stale_approval_binding", test_nodes=("tests/test_runtime_lifecycle_coordinator.py",)),
        _spec("controller_interruption", test_nodes=("tests/test_final_offline_market_replay.py",)),
        _spec("tmux_pane_immediate_exit", test_nodes=("tests/test_runtime_lifecycle_coordinator.py",)),
        _spec("systemd_child_dies_after_launch", test_nodes=("tests/test_runtime_lifecycle_coordinator.py",)),
        _spec("projection_divergence", test_nodes=("tests/test_execution_state_reconciliation_readiness.py",)),
        _spec("wal_recovery", test_nodes=("tests/test_canonical_activation_recovery.py",)),
        _spec("provider_degradation", test_nodes=("tests/test_provider_fallback_integration.py",)),
        _spec("disk_warning", test_nodes=("tests/test_operational_hardening.py",)),
        _spec("emergency_stop", production_safe=True, temporary_only=False, expected_result="FLAT_EMERGENCY_STOP_CLEAN", cleanup="POST_STOP_RECONCILIATION", test_nodes=("tests/test_runtime_lifecycle_coordinator.py",)),
        _spec("post_session_reconciliation_retry", test_nodes=("tests/test_execution_state_reconciliation_readiness.py",)),
        _spec("backup_restore_temporary", test_nodes=("tests/test_canonical_active_backup.py",)),
        _spec("auth_expiry_block", test_nodes=("tests/test_provider_readiness.py",)),
        _spec("wrong_date_permit", test_nodes=("tests/test_burn_in_controller.py",)),
        _spec("wrong_digest_permit", test_nodes=("tests/test_burn_in_controller.py",)),
        _spec("consumed_permit", test_nodes=("tests/test_burn_in_controller.py",)),
        _spec("cutoff_expiry", test_nodes=("tests/test_burn_in_controller.py",)),
    )
}

REQUIRED_OPERATIONAL_DRILLS = frozenset(
    {
        "flat_restart",
        "duplicate_start",
        "stale_pid",
        "stale_monitor_lease",
        "stale_approval_binding",
        "controller_interruption",
        "emergency_stop",
        "provider_degradation",
        "projection_divergence",
        "post_session_reconciliation_retry",
        "backup_restore_temporary",
    }
)


def drill_plan(drill_id: str) -> dict[str, Any]:
    try:
        spec = DRILLS[drill_id]
    except KeyError as exc:
        raise ArchitectureError(f"UNKNOWN_RECOVERY_DRILL:{drill_id}") from exc
    command = CommandSpec(
        command=("/root/nse-trading-engine/venv/bin/python", "-m", "pytest", "-q", *spec.test_nodes),
        timeout_seconds=900,
        market_required=False,
        mutates_runtime_state=False,
    )
    return {**spec.as_dict(), "test_command": command.as_dict(), "evidence_classification": "TEST_VERIFIED_ONLY"}


def run_test_drill(drill_id: str, *, temporary_root: Path, output_path: Path) -> dict[str, Any]:
    spec = DRILLS.get(drill_id)
    if spec is None:
        raise ArchitectureError(f"UNKNOWN_RECOVERY_DRILL:{drill_id}")
    resolved_temp = temporary_root.resolve()
    if not str(resolved_temp).startswith(("/tmp/", str((CAMPAIGN_ROOT / "restore-drills").resolve()) + "/")):
        raise ArchitectureError("RECOVERY_DRILL_TEMP_ROOT_REQUIRED")
    resolved_temp.mkdir(parents=True, exist_ok=True, mode=0o700)
    command = drill_plan(drill_id)["test_command"]["command"]
    completed = subprocess.run(
        command,
        cwd="/root/nse-trading-engine",
        text=True,
        capture_output=True,
        timeout=900,
        check=False,
    )
    report = {
        "schema_version": 1,
        "drill_id": drill_id,
        "classification": "TEST_VERIFIED_ONLY",
        "returncode": completed.returncode,
        "passed": completed.returncode == 0,
        "expected_result": spec.expected_result,
        "temporary_root": str(resolved_temp),
        "created_at_utc": iso_utc(),
        "production_state_mutated": False,
    }
    atomic_json(output_path, report, root=CAMPAIGN_ROOT)
    return report


def record_operational_drill_evidence(
    drill_id: str,
    evidence: dict[str, Any],
    *,
    output_path: Path,
) -> dict[str, Any]:
    spec = DRILLS.get(drill_id)
    if spec is None:
        raise ArchitectureError(f"UNKNOWN_RECOVERY_DRILL:{drill_id}")
    required = {
        "drill_id": drill_id,
        "result": spec.expected_result,
        "cleanup_complete": True,
        "reconciliation_clean": True,
        "paper_only": True,
        "production_economic_state_unchanged": True,
        "real_broker_order_path_called": False,
        "runtime_source_digest": runtime_source_digest(),
    }
    blockers = [key.upper() for key, value in required.items() if evidence.get(key) != value]
    report = {
        "schema_version": 1,
        "drill_id": drill_id,
        "classification": "OPERATIONALLY_VERIFIED" if not blockers else "NOT_VERIFIED",
        "passed": not blockers,
        "blockers": blockers,
        "created_at_utc": iso_utc(),
        "source_evidence": evidence.get("source_evidence"),
    }
    atomic_json(output_path, report, root=CAMPAIGN_ROOT)
    return report


def _operational_report_evidence_verified(
    row: dict[str, Any],
    *,
    root: Path | None = None,
) -> bool:
    evidence_root = root or CAMPAIGN_ROOT
    drill_id = str(row.get("drill_id") or "")
    spec = DRILLS.get(drill_id)
    reference = row.get("source_evidence")
    if spec is None or not isinstance(reference, dict):
        return False
    if reference.get("classification") != "OPERATIONALLY_VERIFIED":
        return False
    try:
        path = require_external_path(Path(str(reference.get("path") or "")), root=evidence_root)
        expected_digest = str(reference.get("sha256") or "")
        if not path.is_file() or path.is_symlink() or sha256_file(path) != expected_digest:
            return False
        evidence = read_json(path, {}, root=evidence_root)
    except (ArchitectureError, OSError):
        return False
    return bool(
        isinstance(evidence, dict)
        and evidence.get("drill_id") == drill_id
        and evidence.get("result") == spec.expected_result
        and evidence.get("cleanup_complete") is True
        and evidence.get("reconciliation_clean") is True
        and evidence.get("paper_only") is True
        and evidence.get("production_economic_state_unchanged") is True
        and evidence.get("real_broker_order_path_called") is False
        and evidence.get("runtime_source_digest") == runtime_source_digest()
    )


def recovery_architecture_status() -> dict[str, Any]:
    return {
        "drill_count": len(DRILLS),
        "all_drills_declare_safety": all(spec.production_safe or spec.temporary_only for spec in DRILLS.values()),
        "market_independent_test_architecture": all(not spec.market_required for spec in DRILLS.values()),
        "drills": [DRILLS[key].as_dict() for key in sorted(DRILLS)],
    }


def aggregate_operational_recovery(
    reports: list[dict[str, Any]],
    *,
    output_path: Path | None = None,
) -> dict[str, Any]:
    verified_rows = {
        str(row.get("drill_id")): row
        for row in reports
        if isinstance(row, dict)
        and row.get("passed") is True
        and row.get("classification") == "OPERATIONALLY_VERIFIED"
        and _operational_report_evidence_verified(row)
    }
    verified = set(verified_rows)
    missing = sorted(REQUIRED_OPERATIONAL_DRILLS - verified)
    result = {
        "schema_version": 1,
        "classification": "OPERATIONALLY_VERIFIED" if not missing else "NOT_VERIFIED",
        "required_drills_complete": not missing,
        "required_drills": sorted(REQUIRED_OPERATIONAL_DRILLS),
        "verified_drills": sorted(verified & REQUIRED_OPERATIONAL_DRILLS),
        "verified_evidence": {
            drill_id: verified_rows[drill_id].get("source_evidence")
            for drill_id in sorted(verified & REQUIRED_OPERATIONAL_DRILLS)
        },
        "missing_drills": missing,
        "updated_at_utc": iso_utc(),
        "paper_only": True,
    }
    if output_path is not None:
        atomic_json(output_path, result, root=CAMPAIGN_ROOT)
    return result


def validate_operational_recovery_summary(
    payload: Any,
    *,
    root: Path | None = None,
) -> dict[str, Any]:
    blockers: list[str] = []
    if not isinstance(payload, dict):
        return {"ok": False, "blockers": ["RECOVERY_SUMMARY_INVALID"]}
    verified = payload.get("verified_drills")
    evidence = payload.get("verified_evidence")
    if (
        payload.get("required_drills_complete") is not True
        or payload.get("classification") != "OPERATIONALLY_VERIFIED"
        or payload.get("missing_drills") not in ([], ())
        or not isinstance(verified, list)
        or set(verified) != set(REQUIRED_OPERATIONAL_DRILLS)
        or not isinstance(evidence, dict)
    ):
        blockers.append("RECOVERY_SUMMARY_CONTRACT_INCOMPLETE")
    if isinstance(evidence, dict):
        for drill_id in sorted(REQUIRED_OPERATIONAL_DRILLS):
            row = {"drill_id": drill_id, "source_evidence": evidence.get(drill_id)}
            if not _operational_report_evidence_verified(row, root=root):
                blockers.append(f"RECOVERY_EVIDENCE_BINDING_INVALID:{drill_id}")
    return {"ok": not blockers, "blockers": sorted(set(blockers))}
