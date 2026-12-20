#!/usr/bin/env python3
"""Dry-run-first JSON reconciliation/import for the canonical lifecycle store."""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.canonical_execution_store import (
    ACTIVE_AUTHORITY_REIMPORT_BLOCKED,
    IDEMPOTENT_MIGRATION_REPLAY,
    NEW_MIGRATION_COMMITTED,
    SCHEMA_VERSION,
    CanonicalExecutionStore,
    CanonicalStoreError,
    database_path,
    reconcile_snapshot,
)
from app.execution_state_reconciliation import (
    READY,
    create_secure_snapshot,
    manifest_digest,
    reconcile_snapshot_root,
    sha256_manifest,
)
from app.storage import PRODUCTION_DATA_ROOT, read_json


MIGRATION_SOURCE_FILES: tuple[str, ...] = (
    "orders.json",
    "positions.json",
    "daily_state.json",
    "trade_journal.json",
    "audit_log.json",
    "paper_transaction_journal.json",
    "paper_exit_intents.json",
    "paper_position_transition_events.json",
    "paper_exit_commit_journal.json",
    "paper_pnl_postings.json",
    "position_monitor_owner.json",
    "paper_runtime_lifecycle_lease.json",
    "paper_session_state.json",
    "war_room_paper_auto_approval.json",
)


def migration_manifest_id(canonical_generation: str) -> str:
    """Return the one manifest identity shared by migrate and activate tools."""

    generation = str(canonical_generation or "").strip()
    if not generation:
        raise ValueError("MISSING_CANONICAL_MIGRATION_GENERATION")
    return f"MIGRATION:{generation}"


def _read(root: Path, name: str, default: Any) -> Any:
    path = root / name
    if not path.is_file():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def _execution_close_audits(rows: Any) -> list[dict[str, Any]]:
    """Select only explicit typed close evidence from the general audit log.

    The complete audit log is preserved independently.  Treating every audit
    row as canonical close evidence would either reject unrelated history or,
    worse, invent an execution relationship that the source never recorded.
    """

    if not isinstance(rows, list):
        return []
    selected: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        payload = row.get("payload") if isinstance(row.get("payload"), dict) else {}
        event_type = str(
            row.get("event_type")
            or row.get("event")
            or payload.get("event_type")
            or payload.get("event")
            or ""
        ).strip().upper()
        if (
            event_type == "POSITION_CLOSED"
            and str(row.get("audit_id") or "").strip()
            and str(row.get("idempotency_key") or "").strip()
        ):
            selected.append(row)
    return selected


def _snapshot_from_root(root: Path) -> dict[str, Any]:
    audit = _read(root, "audit_log.json", [])
    return {
        "orders": _read(root, "orders.json", []),
        "positions": _read(root, "positions.json", []),
        "daily_state": _read(root, "daily_state.json", {}),
        "trade_journal": _read(root, "trade_journal.json", []),
        "audit_log": audit,
        "transaction_journal": _read(root, "paper_transaction_journal.json", {}),
        "exit_intents": _read(root, "paper_exit_intents.json", []),
        "transition_events": _read(
            root, "paper_position_transition_events.json", []
        ),
        "execution_audit_events": _execution_close_audits(audit),
        "exit_commit_journal": _read(root, "paper_exit_commit_journal.json", {}),
        "pnl_postings": _read(root, "paper_pnl_postings.json", []),
    }


def _report_summary(report: dict[str, Any]) -> dict[str, Any]:
    """Expose migration diagnostics without returning raw economic records."""

    keys = (
        "deterministic",
        "migration_safe",
        "open_positions",
        "pending_exits",
        "order_position_mismatches",
        "duplicate_identifiers",
        "unresolved_positions",
        "pnl_mismatch",
        "issue_codes",
        "source_hashes",
        "generation",
        "record_counts",
        "accounting_totals",
    )
    return {key: report.get(key) for key in keys if key in report}


def snapshot() -> dict:
    """Compatibility helper for callers already inside a state-root context."""

    audit = read_json("audit_log.json", []) or []
    return {
        "orders": read_json("orders.json", []) or [],
        "positions": read_json("positions.json", []) or [],
        "daily_state": read_json("daily_state.json", {}) or {},
        "trade_journal": read_json("trade_journal.json", []) or [],
        "audit_log": audit,
        "transaction_journal": read_json("paper_transaction_journal.json", {}) or {},
        "exit_intents": read_json("paper_exit_intents.json", []) or [],
        "transition_events": read_json("paper_position_transition_events.json", []) or [],
        "execution_audit_events": _execution_close_audits(audit),
        "exit_commit_journal": read_json("paper_exit_commit_journal.json", {}) or {},
        "pnl_postings": read_json("paper_pnl_postings.json", []) or [],
    }


def run(*, state_root: Path, apply: bool) -> dict:
    state_root = Path(state_root).resolve(strict=False)
    if apply and state_root == PRODUCTION_DATA_ROOT.resolve():
        return {"status": "REFUSED_PRODUCTION_APPLY_REQUIRES_MAINTENANCE_AUTHORIZATION"}
    store = CanonicalExecutionStore(database_path(state_root))
    target = store.status()
    if target.get("canonical_claimed"):
        return {
            "status": ACTIVE_AUTHORITY_REIMPORT_BLOCKED,
            "ok": False,
            "target_state": target.get("state"),
        }
    with tempfile.TemporaryDirectory(prefix="nse-execution-migration-snapshot-") as temp:
        secure = create_secure_snapshot(
            state_root,
            Path(temp),
            files=MIGRATION_SOURCE_FILES,
        )
        if not secure.get("ok"):
            return {"status": "REFUSED_SOURCE_SNAPSHOT_UNSTABLE", "snapshot": secure}
        source_manifest = secure.get("source_manifest") or []
        source_generation = manifest_digest(source_manifest)
        stable_snapshot = _snapshot_from_root(Path(secure["snapshot_root"]))
        stable_snapshot["source_generation"] = source_generation
        report = reconcile_snapshot(stable_snapshot)
        full_report = reconcile_snapshot_root(
            Path(secure["snapshot_root"]), source_manifest=source_manifest
        )
        base = {
            **_report_summary(report),
            "source_generation": source_generation,
            "source_manifest_digest": source_generation,
            "source_file_hashes": {
                str(row["path"]): str(row["sha256"]) for row in source_manifest
            },
        }
        if not apply:
            return {"status": "DRY_RUN", **base}
        if (
            not report.get("deterministic")
            or full_report.get("primary_verdict") != READY
            or full_report.get("issues")
        ):
            return {
                "status": "REFUSED_RECONCILIATION_REQUIRED",
                "reconciliation_verdict": full_report.get("primary_verdict"),
                "issue_codes": [
                    str(row.get("code")) for row in full_report.get("issues", [])
                ],
                **base,
            }

        if sha256_manifest(state_root, MIGRATION_SOURCE_FILES) != source_manifest:
            return {"status": "SOURCE_HASH_CONFLICT", **base}

        manifest = {
            "manifest_id": migration_manifest_id(report["generation"]),
            "source_hashes": report["source_hashes"],
            "source_generation": source_generation,
            "source_file_hashes": base["source_file_hashes"],
            "source_manifest_digest": source_generation,
            "schema_version": SCHEMA_VERSION,
            "canonical_generation": report["generation"],
        }
        try:
            result = store.import_snapshot(
                stable_snapshot,
                manifest,
                source_fence=lambda: sha256_manifest(
                    state_root, MIGRATION_SOURCE_FILES
                )
                == source_manifest,
            )
        except CanonicalStoreError as exc:
            return {"status": str(exc), "ok": False, **base}

        if sha256_manifest(state_root, MIGRATION_SOURCE_FILES) != source_manifest:
            return {"status": "SOURCE_HASH_CONFLICT", "ok": False, **base}

        verified = store.status()
        migration_integrity = verified.get("migration_integrity") or {}
        if migration_integrity.get("status") not in {"OK", "LEGACY_EMPTY_VERIFIED"}:
            return {
                "status": "REFUSED_CANONICAL_MIGRATION_VERIFICATION_FAILED",
                "migration_integrity": migration_integrity,
                **base,
            }
        return {
            "status": result["status"],
            "ok": True,
            "result": result,
            "target_state_before": target.get("state"),
            "migration_integrity": migration_integrity,
            **base,
        }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--state-root", required=True, type=Path)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args(argv)
    out = run(state_root=args.state_root, apply=args.apply)
    print(json.dumps(out, indent=2, default=str))
    return (
        0
        if out["status"]
        in {"DRY_RUN", NEW_MIGRATION_COMMITTED, IDEMPOTENT_MIGRATION_REPLAY}
        else 2
    )


if __name__ == "__main__":
    raise SystemExit(main())
