"""Bounded, provider-blocked lifecycle smoke for active canonical SQLite.

This module intentionally does not import market-data, strategy, candidate,
approval-start, broker, or order modules.  It proves only that the canonical
runtime ownership primitives can start and stop cleanly while the engine is
flat.  It is not a market-session launcher.
"""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
from typing import Any, Callable

from app import storage
from app.canonical_execution_store import ACTIVE_CANONICAL_SQLITE, CanonicalExecutionStore, database_path
from app.execution_state_reconciliation import create_secure_snapshot, reconcile_snapshot_root, sanitized_summary, write_report
from app.position_transition_owner import acquire_monitor_lease, release_monitor_owner_if_safe
from app.runtime_lifecycle_coordinator import (
    bind_lease_to_process,
    block_auto_approval,
    blocking_runtime_lease,
    heartbeat_runtime_lease,
    release_runtime_lease,
    reserve_starting_lease,
)

SMOKE_COMMAND_ID = "canonical-active-startup-smoke.v1"
ECONOMIC_FILES = (
    "orders.json",
    "positions.json",
    "daily_state.json",
    "trade_journal.json",
    "paper_transaction_journal.json",
)


class CanonicalActiveStartupSmokeError(RuntimeError):
    """A bounded startup smoke gate was not met."""


def _digest(path: Path) -> str | None:
    if not path.is_file():
        return None
    return hashlib.sha256(path.read_bytes()).hexdigest()


def economic_manifest(root: Path) -> dict[str, str | None]:
    """Hash the economic compatibility projections without writing state."""

    return {name: _digest(root / name) for name in ECONOMIC_FILES}


def _canonical_ready(root: Path) -> dict[str, Any]:
    status = CanonicalExecutionStore(database_path(root)).status(run_integrity_check=True)
    if (
        status.get("state") != ACTIVE_CANONICAL_SQLITE
        or not status.get("ready")
        or not status.get("projection_healthy")
        or status.get("silent_json_fallback") is not False
        or status.get("sqlite_authority") != "CANONICAL"
    ):
        raise CanonicalActiveStartupSmokeError(
            f"CANONICAL_ACTIVE_STARTUP_SMOKE_READINESS_BLOCKED:{status.get('state') or status.get('status')}"
        )
    return status


def _post_smoke_reconciliation(root: Path, report_path: Path) -> dict[str, Any]:
    snapshot = create_secure_snapshot(root)
    if not snapshot.get("ok"):
        raise CanonicalActiveStartupSmokeError(
            f"CANONICAL_ACTIVE_STARTUP_SMOKE_SNAPSHOT_FAILED:{snapshot.get('status')}"
        )
    with storage.read_only_state_context():
        report = reconcile_snapshot_root(
            Path(snapshot["snapshot_root"]),
            source_manifest=snapshot.get("source_manifest") or [],
            runtime_process_active=False,
        )
    write_report(report_path, report)
    summary = sanitized_summary(report)
    if not report.get("ready") or summary.get("issue_codes"):
        raise CanonicalActiveStartupSmokeError("CANONICAL_ACTIVE_STARTUP_SMOKE_RECONCILIATION_BLOCKED")
    return summary


def run(
    *,
    report_path: Path,
    state_root: Path | None = None,
    pid: int | None = None,
    heartbeat: Callable[..., dict[str, Any]] = heartbeat_runtime_lease,
) -> dict[str, Any]:
    """Run one synchronous startup/stop lifecycle proof.

    The caller must impose an outer process timeout.  This function has no
    network, provider, candidate, approval-start, or order path and returns
    only after it releases both lifecycle and monitor ownership.
    """

    root = (state_root or storage.get_state_root()).resolve()
    report_path = Path(report_path).resolve()
    if report_path.is_relative_to(Path(__file__).resolve().parents[1]):
        raise CanonicalActiveStartupSmokeError("CANONICAL_ACTIVE_STARTUP_SMOKE_REPORT_MUST_BE_EXTERNAL")
    if pid is None:
        pid = os.getpid()
    blocking = blocking_runtime_lease()
    if blocking.get("blocked"):
        raise CanonicalActiveStartupSmokeError(
            f"CANONICAL_ACTIVE_STARTUP_SMOKE_DUPLICATE_BLOCKED:{blocking.get('status')}"
        )

    before = economic_manifest(root)
    canonical = _canonical_ready(root)
    lease = reserve_starting_lease(command=SMOKE_COMMAND_ID, owner=SMOKE_COMMAND_ID)
    generation = int(lease["generation"])
    session_id = str(lease["session_id"])
    bound = bind_lease_to_process(
        pid=pid,
        generation=generation,
        session_id=session_id,
        command=SMOKE_COMMAND_ID,
    )
    if not bound.get("ok"):
        release_runtime_lease(reason="canonical_active_startup_smoke_bind_failed", generation=generation)
        raise CanonicalActiveStartupSmokeError(
            f"CANONICAL_ACTIVE_STARTUP_SMOKE_PROCESS_BIND_FAILED:{bound.get('status')}"
        )

    monitor_owner_id = f"{SMOKE_COMMAND_ID}:{session_id}"
    monitor: dict[str, Any] | None = None
    release: dict[str, Any] | None = None
    try:
        approval = block_auto_approval(
            reason="CANONICAL_ACTIVE_STARTUP_SMOKE_APPROVAL_BLOCKED",
            blockers=["SMOKE_MODE_NO_CANDIDATE_OR_ORDER_PATH"],
        )
        monitor = acquire_monitor_lease(
            owner_id=monitor_owner_id,
            pid=pid,
            symbols=[],
            ttl_seconds=30,
        )
        if not monitor.get("ok"):
            raise CanonicalActiveStartupSmokeError(
                f"CANONICAL_ACTIVE_STARTUP_SMOKE_MONITOR_BLOCKED:{monitor.get('status')}"
            )
        beat = heartbeat(pid=pid, generation=generation, status="RUNNING")
        if not beat.get("ok"):
            raise CanonicalActiveStartupSmokeError(
                f"CANONICAL_ACTIVE_STARTUP_SMOKE_HEARTBEAT_FAILED:{beat.get('status')}"
            )
    finally:
        if monitor and monitor.get("ok"):
            release = release_monitor_owner_if_safe(
                owner_id=monitor_owner_id,
                pid=pid,
                generation=int(monitor["generation"]),
            )
        block_auto_approval(reason="CANONICAL_ACTIVE_STARTUP_SMOKE_STOPPED")
        lease_release = release_runtime_lease(
            reason="canonical_active_startup_smoke_complete",
            generation=generation,
        )

    if not release or not release.get("ok"):
        raise CanonicalActiveStartupSmokeError(
            f"CANONICAL_ACTIVE_STARTUP_SMOKE_MONITOR_RELEASE_BLOCKED:{(release or {}).get('status')}"
        )
    if not lease_release.get("ok"):
        raise CanonicalActiveStartupSmokeError(
            f"CANONICAL_ACTIVE_STARTUP_SMOKE_LEASE_RELEASE_BLOCKED:{lease_release.get('status')}"
        )
    after = economic_manifest(root)
    if after != before:
        raise CanonicalActiveStartupSmokeError("CANONICAL_ACTIVE_STARTUP_SMOKE_ECONOMIC_STATE_CHANGED")
    reconciliation = _post_smoke_reconciliation(root, report_path)
    return {
        "status": "CANONICAL_ACTIVE_STARTUP_SMOKE_PASSED",
        "paper_only": True,
        "provider_network_access": "BLOCKED_BY_MODULE_CONTRACT",
        "candidate_approval": "BLOCKED",
        "order_creation": "BLOCKED",
        "canonical_sqlite": {
            "state": canonical.get("state"),
            "generation": canonical.get("generation"),
            "projection_health": (canonical.get("projection_health") or {}).get("status"),
        },
        "lifecycle": {
            "generation": generation,
            "session_id": session_id,
            "pid": pid,
            "process_identity": (bound.get("lease") or {}).get("process_identity"),
            "release_status": lease_release.get("status"),
        },
        "monitor": {"generation": monitor.get("generation"), "release_status": release.get("status")},
        "economic_projection_hashes_unchanged": True,
        "reconciliation": reconciliation,
    }
