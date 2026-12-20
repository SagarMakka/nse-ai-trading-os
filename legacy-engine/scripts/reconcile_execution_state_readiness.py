#!/usr/bin/env python3
"""Read-only reconciliation for pre-activation or canonical-active PAPER state.

This command has no apply mode. It snapshots JSON/SQLite execution evidence into
an external temporary directory, reconciles the snapshot, writes a machine
readable report outside data/**, and prints a sanitized summary.  An active
canonical store is reported as READY_CANONICAL_ACTIVE, never as a shadow store.
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import storage  # noqa: E402
from app.canonical_execution_store import execution_dependency_identity  # noqa: E402
from app.execution_state_reconciliation import (  # noqa: E402
    create_secure_snapshot,
    reconcile_snapshot_root,
    sanitized_summary,
    write_report,
)


def _outside_repository(path: Path) -> bool:
    resolved = path.resolve(strict=False)
    repo = ROOT.resolve()
    try:
        resolved.relative_to(repo)
        return False
    except ValueError:
        return True


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Read-only execution-state activation-readiness reconciliation.")
    parser.add_argument("--state-root", type=Path, default=storage.PRODUCTION_DATA_ROOT)
    parser.add_argument("--snapshot-root", type=Path, default=None)
    parser.add_argument("--report-path", type=Path, default=None)
    parser.add_argument(
        "--runtime-process-active",
        action="store_true",
        help="Mark the report blocked because an external process check detected an active writer.",
    )
    args = parser.parse_args(argv)

    snapshot = create_secure_snapshot(args.state_root, args.snapshot_root)
    report_root = Path(tempfile.mkdtemp(prefix="nse-execution-reconcile-report-", dir=tempfile.gettempdir()))
    report_root.chmod(0o700)
    report_path = args.report_path or (report_root / "readiness_report.json")
    if not _outside_repository(report_path):
        parser.error("--report-path must be outside the repository")

    if not snapshot.get("ok"):
        report = {
            "report_schema_version": "execution-state-reconciliation.v1",
            "primary_verdict": "BLOCKED_UNRESOLVED_GENERATION_OR_PROVENANCE",
            "ready": False,
            "snapshot": snapshot,
            "issues": [
                {
                    "code": snapshot.get("status", "SNAPSHOT_FAILED"),
                    "category": "snapshot",
                    "severity": "BLOCKER",
                    "evidence": {"source_root": snapshot.get("source_root"), "snapshot_root": snapshot.get("snapshot_root")},
                    "dynamically_proven": True,
                    "operator_decision_required": "Repeat reconciliation after state files are stable.",
                    "auto_correctable_future_task": False,
                    "human_economic_reconciliation_required": False,
                }
            ],
            "migration_apply_performed": False,
            "canonical_activation_performed": False,
        }
        write_report(report_path, report)
        summary = sanitized_summary(report)
        summary["raw_report_path"] = str(report_path)
        print(json.dumps(summary, indent=2, sort_keys=True))
        return 2

    with storage.read_only_state_context():
        report = reconcile_snapshot_root(
            Path(snapshot["snapshot_root"]),
            source_manifest=snapshot.get("source_manifest") or [],
            runtime_process_active=args.runtime_process_active,
        )
    dependency_identity = execution_dependency_identity(Path(snapshot["snapshot_root"]))
    report["execution_dependency_identity"] = dependency_identity
    if dependency_identity is None:
        report["ready"] = False
        report["primary_verdict"] = "BLOCKED_EXECUTION_DEPENDENCY_IDENTITY_UNAVAILABLE"
        report.setdefault("issues", []).append(
            {
                "code": "EXECUTION_DEPENDENCY_IDENTITY_UNAVAILABLE",
                "category": "execution_store",
                "severity": "BLOCKER",
                "evidence": {},
                "operator_decision_required": "Restore active canonical execution identity and reconcile again.",
                "auto_correctable_future_task": False,
                "human_economic_reconciliation_required": True,
            }
        )
    report["snapshot"] = {
        "status": snapshot.get("status"),
        "source_root": snapshot.get("source_root"),
        "snapshot_root": snapshot.get("snapshot_root"),
        "source_manifest_digest": snapshot.get("source_manifest_digest"),
    }
    write_report(report_path, report)
    summary = sanitized_summary(report)
    summary["raw_report_path"] = str(report_path)
    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0 if report.get("ready") else 2


if __name__ == "__main__":
    raise SystemExit(main())
