#!/usr/bin/env python3
"""Maintenance-window activation for canonical SQLite execution authority.

This command is intentionally offline-only. It does not start runtime, sessions,
providers, monitors, APIs, tmux, or trading.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shlex
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import storage  # noqa: E402
from app.canonical_execution_store import (  # noqa: E402
    ACTIVE,
    ACTIVATION_MARKER_NAME,
    DATABASE_NAME,
    INITIAL_CANONICAL_REVISION,
    SCHEMA_VERSION,
    CanonicalExecutionStore,
    activation_marker_path,
    database_path,
    execution_dependency_identity,
    read_only_database_uri,
    reconcile_snapshot,
)
from app.execution_state_reconciliation import (  # noqa: E402
    READY,
    READY_CANONICAL_ACTIVE,
    RELEVANT_STATE_FILES,
    create_secure_snapshot,
    manifest_digest,
    reconcile_snapshot_root,
    sanitized_summary,
    sha256_manifest,
    write_report,
)
from scripts.migrate_execution_lifecycle import (  # noqa: E402
    MIGRATION_SOURCE_FILES,
    _execution_close_audits,
    migration_manifest_id,
)

RUNTIME_PATTERNS = (
    "nse-",
    "paper_session",
    "position_monitor",
    "api_server",
    "uvicorn",
    "dhan",
    "zerodha",
    "pytest",
    "auto-approval",
    "auto_approval",
    "supervisor",
    "market_open",
    "daily_start",
    "morning_start",
    "live_console",
    "provider",
    "execution.py",
    "completiond",
    "activate_canonical_execution_store.py",
)


def _stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _run(cmd: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, cwd=ROOT, text=True, capture_output=True, timeout=30)


def _runtime_processes() -> list[str]:
    proc = _run(["ps", "-eo", "pid=,command="])
    if proc.returncode != 0:
        return [f"PROCESS_SEARCH_FAILED:{proc.returncode}"]
    own = os.getpid()
    ancestry_proc = _run(["ps", "-eo", "pid=,ppid="])
    ancestors: set[int] = {own}
    if ancestry_proc.returncode == 0:
        parent_by_pid: dict[int, int] = {}
        for row in ancestry_proc.stdout.splitlines():
            fields = row.split()
            if len(fields) != 2:
                continue
            try:
                parent_by_pid[int(fields[0])] = int(fields[1])
            except ValueError:
                continue
        current = own
        while current in parent_by_pid and parent_by_pid[current] not in ancestors:
            current = parent_by_pid[current]
            ancestors.add(current)
    rows: list[str] = []
    for line in proc.stdout.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        parts = stripped.split(None, 1)
        try:
            pid = int(parts[0])
        except Exception:
            continue
        command = parts[1] if len(parts) > 1 else ""
        if pid in ancestors:
            continue
        try:
            executable = Path(shlex.split(command)[0]).name
        except (ValueError, IndexError):
            executable = ""
        if executable in {"codex", "code-server", "node"}:
            continue
        if any(pattern in command for pattern in RUNTIME_PATTERNS):
            # Generic names (uvicorn/supervisor/pytest) are not ownership proof.
            # Absolute NSE paths and the process working directory establish it.
            try:
                working_directory = (Path("/proc") / str(pid) / "cwd").resolve(strict=True)
            except OSError:
                working_directory = None
            scoped = str(ROOT) in command or (
                working_directory is not None
                and (working_directory == ROOT or ROOT in working_directory.parents)
            )
            if not scoped and working_directory is not None:
                continue
            # If a matching process cannot be inspected, retain the conservative
            # blocker instead of interpreting a permissions failure as quiescence.
            rows.append(stripped[:240])
    return rows


def _tmux_active() -> bool:
    """Return whether a tmux pane is an NSE runtime owner.

    Unrelated audit, editor, and other project sessions may coexist with
    maintenance. Resident workers remain covered by ``_runtime_processes``;
    this query catches runtime commands owned by a tmux pane.
    """
    proc = _run(
        [
            "tmux",
            "list-panes",
            "-a",
            "-F",
            "#{pane_current_path}\t#{pane_current_command}\t#{pane_start_command}",
        ]
    )
    if proc.returncode != 0:
        return False
    runtime_markers = (
        "uvicorn",
        "market_open",
        "nse_market_data_plane",
        "paper_session",
        "position_monitor",
        "completiond",
        "execution.py watch",
        "NSE2_",
    )
    for row in proc.stdout.splitlines():
        path, _, command = row.partition("\t")
        current, _, start = command.partition("\t")
        if not path or not (path == str(ROOT) or path.startswith(f"{ROOT}/")):
            continue
        if any(marker in f"{current}\t{start}" for marker in runtime_markers):
            return True
    return False


def _load_snapshot(root: Path) -> dict[str, Any]:
    def read(name: str, default: Any) -> Any:
        path = root / name
        if not path.exists():
            return default
        return json.loads(path.read_text(encoding="utf-8"))

    audit = read("audit_log.json", [])
    return {
        "orders": read("orders.json", []),
        "positions": read("positions.json", []),
        "daily_state": read("daily_state.json", {}),
        "trade_journal": read("trade_journal.json", []),
        "audit_log": audit,
        "transaction_journal": read("paper_transaction_journal.json", {}),
        "exit_intents": read("paper_exit_intents.json", []),
        "transition_events": read("paper_position_transition_events.json", []),
        "execution_audit_events": _execution_close_audits(audit),
        "exit_commit_journal": read("paper_exit_commit_journal.json", {}),
        "pnl_postings": read("paper_pnl_postings.json", []),
    }


def _hash_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


_PROJECTION_FILES: dict[str, str] = {
    "orders": "orders.json",
    "positions": "positions.json",
    "daily_state": "daily_state.json",
    "trade_journal": "trade_journal.json",
    "audit_log": "audit_log.json",
}

_ACTIVATION_FENCE_FILES: tuple[str, ...] = (
    *MIGRATION_SOURCE_FILES,
    ACTIVATION_MARKER_NAME,
)

_PROJECTION_RECOVERY_ISSUES = frozenset(
    {
        "CANONICAL_PROJECTION_DIVERGED",
        "CANONICAL_PROJECTION_HEALTH_UNKNOWN",
    }
)

_MISSING_MARKER_RECOVERY_ISSUES = frozenset(
    {
        "CANONICAL_ACTIVATION_MARKER_DB_STATUS_MISMATCH",
        "CANONICAL_ACTIVATION_GENERATION_MISMATCH",
        "CANONICAL_ACTIVATION_MANIFEST_MISMATCH",
        "CANONICAL_MIGRATION_SOURCE_HASH_MISMATCH",
        "CANONICAL_MIGRATION_CONTRACT_VERSION_MISMATCH",
        "CANONICAL_MIGRATION_BINDING_FINGERPRINT_MISMATCH",
        "CANONICAL_JSON_AUTHORITY_MISMATCH",
        "CANONICAL_JSON_FALLBACK_POLICY_MISMATCH",
        "CANONICAL_PAPER_ONLY_MARKER_MISMATCH",
    }
)


def _projection_hash_verification(
    root: Path,
    store: CanonicalExecutionStore,
    status: dict[str, Any],
) -> dict[str, Any]:
    """Bind JSON, journal, and stored health to a fresh canonical DB snapshot."""

    try:
        canonical = store._projection_snapshot()
    except Exception as exc:
        return {
            "ok": False,
            "mismatched_files": sorted(_PROJECTION_FILES.values()),
            "issue_codes": ["CANONICAL_PROJECTION_SNAPSHOT_UNAVAILABLE"],
            "reason": type(exc).__name__,
        }

    expected = canonical.get("projection_hashes")
    expected_revision = canonical.get("source_db_revision")
    health = status.get("projection_health") or {}
    issue_codes: list[str] = []
    if not isinstance(expected, dict) or set(expected) != set(_PROJECTION_FILES):
        issue_codes.append("CANONICAL_PROJECTION_EXPECTATION_INVALID")
        expected = {}
    if health.get("status") != "OK":
        issue_codes.append("CANONICAL_PROJECTION_HEALTH_NOT_OK")
    if health.get("source_db_revision") != expected_revision:
        issue_codes.append("CANONICAL_PROJECTION_HEALTH_REVISION_MISMATCH")
    if health.get("projection_hashes") != expected:
        issue_codes.append("CANONICAL_PROJECTION_HEALTH_HASH_MISMATCH")

    mismatched: list[str] = []
    for name, filename in _PROJECTION_FILES.items():
        path = root / filename
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            mismatched.append(filename)
            continue
        digest = hashlib.sha256(
            json.dumps(
                value,
                sort_keys=True,
                separators=(",", ":"),
                default=str,
            ).encode()
        ).hexdigest()
        if expected.get(name) != digest:
            mismatched.append(filename)

    journal_path = root / "paper_transaction_journal.json"
    try:
        journal = json.loads(journal_path.read_text(encoding="utf-8"))
    except Exception:
        journal = None
        mismatched.append(journal_path.name)
    if not isinstance(journal, dict):
        issue_codes.append("CANONICAL_PROJECTION_JOURNAL_INVALID")
    else:
        if journal.get("status") != "COMMITTED":
            issue_codes.append("CANONICAL_PROJECTION_JOURNAL_NOT_COMMITTED")
        if journal.get("source_db_revision") != expected_revision:
            issue_codes.append("CANONICAL_PROJECTION_JOURNAL_REVISION_MISMATCH")
        if journal.get("projection_hashes") != expected:
            issue_codes.append("CANONICAL_PROJECTION_JOURNAL_HASH_MISMATCH")
        if journal.get("json_authority") != "PROJECTION_ONLY":
            issue_codes.append("CANONICAL_PROJECTION_JOURNAL_AUTHORITY_MISMATCH")

    issue_codes = list(dict.fromkeys(issue_codes))
    return {
        "ok": not mismatched and not issue_codes,
        "mismatched_files": sorted(set(mismatched)),
        "issue_codes": issue_codes,
        "reason": (
            None
            if not mismatched and not issue_codes
            else "CANONICAL_PROJECTION_BINDING_MISMATCH"
        ),
    }


def _maintenance_fence(
    root: Path,
    expected_manifest: list[dict[str, Any]],
    files: tuple[str, ...],
) -> bool:
    """Return literal True only while offline state and source bytes are stable."""

    try:
        return (
            not _tmux_active()
            and not _runtime_processes()
            and sha256_manifest(root, files) == expected_manifest
        )
    except Exception:
        return False


def _mark_projection_fail_closed(store: CanonicalExecutionStore) -> None:
    """Persist DIVERGED through the canonical projection lifecycle contract."""

    def reject_projection(_snapshot: dict[str, Any]) -> None:
        raise RuntimeError("CANONICAL_PROJECTION_HASH_MISMATCH")

    try:
        store.project(reject_projection)
    except Exception:
        # project() owns the durable DIVERGED transition before re-raising.
        pass


def _backup(
    snapshot_root: Path,
    source_manifest: list[dict[str, Any]],
    *,
    backup_root: Path,
) -> dict[str, Any]:
    """Archive only the immutable, hash-verified maintenance snapshot."""

    backup_root.mkdir(parents=True, exist_ok=True)
    backup_root.chmod(0o700)
    stamp = _stamp()
    bundle = backup_root / f"execution-activation-{stamp}.bundle"
    state_archive = backup_root / f"execution-state-{stamp}.tar.gz"

    bundle_proc = _run(["git", "bundle", "create", str(bundle), "HEAD"])
    if bundle_proc.returncode != 0:
        raise RuntimeError(f"GIT_BUNDLE_FAILED:{bundle_proc.stderr[:160]}")
    bundle.chmod(0o600)

    relevant = tuple(
        str(row["path"]) for row in source_manifest if row.get("path")
    )
    if sha256_manifest(snapshot_root, relevant) != source_manifest:
        raise RuntimeError("BACKUP_SNAPSHOT_MANIFEST_MISMATCH")
    with tarfile.open(state_archive, "w:gz") as tar:
        for rel in relevant:
            path = snapshot_root / rel
            if path.exists() and path.is_file():
                tar.add(path, arcname=rel)
    state_archive.chmod(0o600)
    if not bundle.is_file() or not state_archive.is_file():
        raise RuntimeError("BACKUP_FILE_MISSING")
    if bundle.stat().st_size <= 0 or state_archive.stat().st_size <= 0:
        raise RuntimeError("BACKUP_FILE_EMPTY")
    return {
        "git_bundle": str(bundle),
        "git_bundle_sha256": _hash_file(bundle),
        "state_archive": str(state_archive),
        "state_archive_sha256": _hash_file(state_archive),
    }


def _logical_store_fingerprint(path: Path) -> str:
    """Hash all canonical tables except the one recovery metadata row."""
    digest = hashlib.sha256()
    # A read-only WAL connection may update SHM read marks. Inspect a stable
    # private copy so fingerprinting cannot invalidate the backup manifest.
    with CanonicalExecutionStore(path, timeout_seconds=0.25).read_only_connection() as conn:
        tables = [
            str(row[0])
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
            ).fetchall()
        ]
        for table in tables:
            quoted = '"' + table.replace('"', '""') + '"'
            columns = [str(row[1]) for row in conn.execute(f"PRAGMA table_info({quoted})")]
            if table == "metadata":
                rows = conn.execute(
                    f"SELECT * FROM {quoted} WHERE key!='canonical_revision' ORDER BY key"
                ).fetchall()
            else:
                order = ",".join('"' + column.replace('"', '""') + '"' for column in columns)
                rows = conn.execute(f"SELECT * FROM {quoted} ORDER BY {order}").fetchall()
            digest.update(table.encode("utf-8") + b"\0")
            digest.update(json.dumps(columns, separators=(",", ":")).encode("utf-8") + b"\0")
            for row in rows:
                digest.update(
                    json.dumps(tuple(row), sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
                    + b"\n"
                )
    return digest.hexdigest()


def repair_missing_revision(
    *, backup_root: Path, report_path: Path | None = None
) -> dict[str, Any]:
    """Explicitly recover the bootstrap revision of a verified active store."""
    root = Path(storage.PRODUCTION_DATA_ROOT)
    if _tmux_active():
        return {"status": "ABORTED_TMUX_ACTIVE", "ok": False}
    processes = _runtime_processes()
    if processes:
        return {"status": "ABORTED_RUNTIME_OR_WRITER_ACTIVE", "ok": False}

    db_path = database_path(root)
    store = CanonicalExecutionStore(db_path)
    target = store.status()
    activation = target.get("activation") or {}
    manifest = target.get("migration_manifest") or {}
    marker = target.get("marker") or {}
    integrity = target.get("migration_integrity") or {}
    if (
        not target.get("ready")
        or target.get("integrity_check") != "ok"
        or target.get("issues")
        or activation.get("status") != ACTIVE
        or manifest.get("status") != ACTIVE
        or integrity.get("status") not in {"OK", "LEGACY_EMPTY_VERIFIED"}
        or marker.get("status") != ACTIVE
        or marker.get("generation") != activation.get("generation")
        or marker.get("manifest_id") != activation.get("manifest_id")
        or marker.get("database") != DATABASE_NAME
        or marker.get("schema_version") != SCHEMA_VERSION
    ):
        return {"status": "ACTIVE_CANONICAL_IDENTITY_UNVERIFIED", "ok": False}

    with store.read_only_connection() as conn:
        revision_row = conn.execute(
            "SELECT value_json FROM metadata WHERE key='canonical_revision'"
        ).fetchone()
    if revision_row:
        try:
            value = json.loads(revision_row[0]).get("value")
        except (AttributeError, TypeError, ValueError):
            return {"status": "CANONICAL_REVISION_INVALID", "ok": False}
        if type(value) is int and value >= INITIAL_CANONICAL_REVISION:
            return {
                "status": "ALREADY_PRESENT",
                "ok": True,
                "revision": value,
                "activation_identity": activation,
                "manifest_id": activation.get("manifest_id"),
                "integrity_check": "ok",
            }
        return {"status": "CANONICAL_REVISION_INVALID", "ok": False}

    snapshot = create_secure_snapshot(root)
    if not snapshot.get("ok"):
        return {"status": "ABORTED_SNAPSHOT_UNSTABLE", "ok": False}
    snapshot_root = Path(snapshot["snapshot_root"])
    snapshot_store = CanonicalExecutionStore(snapshot_root / DATABASE_NAME)
    snapshot_status = snapshot_store.status()
    if (
        not snapshot_status.get("ready")
        or snapshot_status.get("integrity_check") != "ok"
        or (snapshot_status.get("activation") or {}) != activation
        or (snapshot_status.get("marker") or {}) != marker
    ):
        return {"status": "ABORTED_SNAPSHOT_IDENTITY_MISMATCH", "ok": False}
    with snapshot_store.read_only_connection() as conn:
        snapshot_revision = conn.execute(
            "SELECT value_json FROM metadata WHERE key='canonical_revision'"
        ).fetchone()
    if snapshot_revision:
        return {"status": "CANONICAL_REVISION_CHANGED_DURING_SNAPSHOT", "ok": False}

    try:
        before_fingerprint = _logical_store_fingerprint(snapshot_root / DATABASE_NAME)
        if _logical_store_fingerprint(db_path) != before_fingerprint:
            return {"status": "SOURCE_HASH_CONFLICT", "ok": False}
    except (OSError, sqlite3.Error, ValueError):
        return {"status": "ABORTED_CANONICAL_READ_FAILED", "ok": False}
    backup = _backup(
        snapshot_root,
        snapshot.get("snapshot_manifest") or [],
        backup_root=backup_root,
    )
    # BEGIN IMMEDIATE on a cold WAL database creates WAL/SHM files. SHM also
    # changes as readers attach: byte equality of these coordination files is
    # not an economic-state fence. Keep every other file fenced, and compare
    # committed logical DB state to the backup while the recovery transaction
    # holds SQLite's writer lock. This also catches commits living only in WAL.
    sidecars = {f"{DATABASE_NAME}-wal", f"{DATABASE_NAME}-shm"}
    fence_files = tuple(name for name in RELEVANT_STATE_FILES if name not in sidecars)
    expected_manifest = [
        row for row in snapshot.get("source_manifest") or []
        if row["path"] not in sidecars
    ]

    def fence() -> bool:
        return (
            _maintenance_fence(root, expected_manifest, fence_files)
            and _logical_store_fingerprint(db_path) == before_fingerprint
        )

    result = store.initialize_missing_revision(
        expected_generation=str(activation.get("generation") or ""),
        expected_manifest_id=str(activation.get("manifest_id") or ""),
        precommit_fence=fence,
    )
    if not result.get("ok") or result.get("status") != "REVISION_INITIALIZED":
        return {
            "status": result.get("status", "CANONICAL_REVISION_RECOVERY_BLOCKED"),
            "ok": False,
            "backup": backup,
        }

    after = store.status()
    current_identity = execution_dependency_identity(root)
    try:
        after_fingerprint = _logical_store_fingerprint(db_path)
    except (OSError, sqlite3.Error, ValueError):
        after_fingerprint = None
    unchanged = before_fingerprint == after_fingerprint
    identity_unchanged = (
        (after.get("activation") or {}) == activation
        and (after.get("marker") or {}) == marker
        and (after.get("migration_manifest") or {}).get("manifest_id")
        == activation.get("manifest_id")
    )
    out = {
        "status": "REVISION_RECOVERED" if unchanged and identity_unchanged and current_identity else "CANONICAL_REVISION_RECOVERY_VERIFICATION_FAILED",
        "ok": bool(unchanged and identity_unchanged and current_identity),
        "backup": backup,
        "revision": current_identity.get("revision") if current_identity else None,
        "activation_identity_unchanged": identity_unchanged,
        "manifest_identity_unchanged": identity_unchanged,
        "economic_state_preserved": unchanged,
        "integrity_check": after.get("integrity_check"),
    }
    if report_path is not None:
        write_report(report_path, out)
    return out


def _recover_or_replay_active(
    store: CanonicalExecutionStore,
    target: dict[str, Any],
    *,
    backup_root: Path,
    report_path: Path | None,
) -> dict[str, Any]:
    """Finish only a manifest-bound ACTIVE generation; never re-import JSON."""

    manifest = target.get("migration_manifest") or {}
    integrity = target.get("migration_integrity") or {}
    activation = target.get("activation") or {}
    if (
        activation.get("status") != ACTIVE
        or manifest.get("status") != ACTIVE
        or integrity.get("status") not in {"OK", "LEGACY_EMPTY_VERIFIED"}
        or not manifest.get("manifest_id")
        or not isinstance(manifest.get("source_hashes"), dict)
    ):
        return {
            "status": "ACTIVE_AUTHORITY_REIMPORT_BLOCKED",
            "ok": False,
            "target_state": target.get("state"),
            "issue_codes": target.get("issues") or [],
        }

    recoverable_target_issues = set(_PROJECTION_RECOVERY_ISSUES)
    if not target.get("marker_present"):
        recoverable_target_issues.update(_MISSING_MARKER_RECOVERY_ISSUES)
    hard_target_issues = [
        str(code)
        for code in target.get("issues", [])
        if str(code) not in recoverable_target_issues
    ]
    if hard_target_issues:
        return {
            "status": "ACTIVE_AUTHORITY_REIMPORT_BLOCKED",
            "ok": False,
            "target_state": target.get("state"),
            "issue_codes": hard_target_issues,
        }

    replay_source_manifest = sha256_manifest(
        storage.PRODUCTION_DATA_ROOT,
        _ACTIVATION_FENCE_FILES,
    )
    if _tmux_active():
        return {"status": "ABORTED_TMUX_ACTIVE", "ok": False}
    processes = _runtime_processes()
    if processes:
        return {
            "status": "ABORTED_RUNTIME_OR_WRITER_ACTIVE",
            "ok": False,
            "processes": processes,
        }
    if (
        sha256_manifest(
            storage.PRODUCTION_DATA_ROOT,
            _ACTIVATION_FENCE_FILES,
        )
        != replay_source_manifest
    ):
        return {"status": "SOURCE_HASH_CONFLICT", "ok": False}

    try:
        replay = store.activate(
            str(manifest["manifest_id"]),
            dict(manifest["source_hashes"]),
            precommit_fence=lambda: _maintenance_fence(
                storage.PRODUCTION_DATA_ROOT,
                replay_source_manifest,
                _ACTIVATION_FENCE_FILES,
            ),
        )
    except Exception as exc:
        return {
            "status": (
                "SOURCE_HASH_CONFLICT"
                if str(exc) == "SOURCE_HASH_CONFLICT"
                else "ACTIVE_AUTHORITY_REIMPORT_BLOCKED"
            ),
            "ok": False,
            "target_state": target.get("state"),
            "error_type": type(exc).__name__,
            "reason": str(exc),
            "cause_type": (
                type(exc.__cause__).__name__ if exc.__cause__ is not None else None
            ),
            "cause": str(exc.__cause__) if exc.__cause__ is not None else None,
        }

    status = store.status()
    projection_verification = _projection_hash_verification(
        storage.PRODUCTION_DATA_ROOT,
        store,
        status,
    )
    projected: dict[str, Any] | None = None
    backup: dict[str, Any] | None = None
    if not status.get("ready") or not projection_verification["ok"]:
        hard_issues = [
            code
            for code in status.get("issues", [])
            if code not in _PROJECTION_RECOVERY_ISSUES
        ]
        if hard_issues:
            return {
                "status": "ACTIVE_AUTHORITY_REIMPORT_BLOCKED",
                "ok": False,
                "target_state": status.get("state"),
                "issue_codes": hard_issues,
            }
        recovery_snapshot = create_secure_snapshot(storage.PRODUCTION_DATA_ROOT)
        if not recovery_snapshot.get("ok"):
            return {
                "status": "CANONICAL_ACTIVE_RECOVERY_REQUIRED",
                "ok": False,
                "reason": "RECOVERY_SNAPSHOT_UNSTABLE",
            }
        recovery_root = Path(recovery_snapshot["snapshot_root"])
        recovery_manifest = recovery_snapshot.get("source_manifest") or []
        try:
            backup = _backup(
                recovery_root, recovery_manifest, backup_root=backup_root
            )
            if _tmux_active():
                return {
                    "status": "ABORTED_TMUX_BECAME_ACTIVE_BEFORE_PROJECTION",
                    "ok": False,
                    "backup": backup,
                }
            processes = _runtime_processes()
            if processes:
                return {
                    "status": (
                        "ABORTED_RUNTIME_OR_WRITER_BECAME_ACTIVE_BEFORE_PROJECTION"
                    ),
                    "ok": False,
                    "backup": backup,
                    "processes": processes,
                }
            if (
                sha256_manifest(
                    storage.PRODUCTION_DATA_ROOT,
                    RELEVANT_STATE_FILES,
                )
                != recovery_manifest
            ):
                return {
                    "status": "SOURCE_HASH_CONFLICT",
                    "ok": False,
                    "backup": backup,
                }
            projected = store.project_json_compatibility()
            status = store.status()
        except Exception as exc:
            return {
                "status": "CANONICAL_ACTIVE_RECOVERY_REQUIRED",
                "ok": False,
                "backup": backup,
                "error_type": type(exc).__name__,
                "reason": str(exc),
            }
        projection_verification = _projection_hash_verification(
            storage.PRODUCTION_DATA_ROOT,
            store,
            status,
        )
        if not projection_verification["ok"]:
            _mark_projection_fail_closed(store)
            return {
                "status": "CANONICAL_ACTIVE_RECOVERY_REQUIRED",
                "ok": False,
                "backup": backup,
                "reason": "CANONICAL_PROJECTION_HASH_MISMATCH",
                "mismatched_files": projection_verification["mismatched_files"],
            }

    post_snapshot = create_secure_snapshot(storage.PRODUCTION_DATA_ROOT)
    if not post_snapshot.get("ok"):
        return {
            "status": "CANONICAL_ACTIVE_RECOVERY_REQUIRED",
            "ok": False,
            "backup": backup,
            "reason": "POST_REPLAY_SNAPSHOT_UNSTABLE",
        }
    post_report = reconcile_snapshot_root(
        Path(post_snapshot["snapshot_root"]),
        source_manifest=post_snapshot.get("source_manifest") or [],
    )
    snapshot_store = CanonicalExecutionStore(
        Path(post_snapshot["snapshot_root"]) / DATABASE_NAME
    )
    snapshot_status = snapshot_store.status()
    snapshot_projection = _projection_hash_verification(
        Path(post_snapshot["snapshot_root"]),
        snapshot_store,
        snapshot_status,
    )
    if (
        post_report.get("primary_verdict") != READY_CANONICAL_ACTIVE
        or post_report.get("issues")
        or not snapshot_status.get("ready")
        or snapshot_status.get("issues")
        or not snapshot_projection["ok"]
    ):
        if not snapshot_projection["ok"]:
            _mark_projection_fail_closed(store)
        return {
            "status": "CANONICAL_ACTIVE_RECOVERY_REQUIRED",
            "ok": False,
            "backup": backup,
            "post_reconciliation": sanitized_summary(post_report),
            "store_status": status,
            "mismatched_files": snapshot_projection["mismatched_files"],
        }
    out = {
        "status": "IDEMPOTENT_MIGRATION_REPLAY",
        "ok": True,
        "backup": backup,
        "post_reconciliation": sanitized_summary(post_report),
        "activated": replay,
        "projected": projected,
        "store_status": status,
        "migration_apply_performed": False,
        "canonical_activation_performed": False,
    }
    if report_path is not None:
        write_report(report_path, out)
    return out


def activate(*, backup_root: Path, report_path: Path | None = None) -> dict[str, Any]:
    if _tmux_active():
        return {"status": "ABORTED_TMUX_ACTIVE", "ok": False}
    processes = _runtime_processes()
    if processes:
        return {"status": "ABORTED_RUNTIME_OR_WRITER_ACTIVE", "ok": False, "processes": processes}

    db_path = database_path(storage.PRODUCTION_DATA_ROOT)
    marker_path = activation_marker_path(storage.PRODUCTION_DATA_ROOT)
    store = CanonicalExecutionStore(db_path)
    target = store.status()
    if (target.get("activation") or {}).get("status") == ACTIVE:
        return _recover_or_replay_active(
            store,
            target,
            backup_root=backup_root,
            report_path=report_path,
        )
    existing_migrated = bool(
        db_path.exists()
        and not marker_path.exists()
        and (target.get("activation") or {}).get("status") == "MIGRATED"
        and (target.get("migration_manifest") or {}).get("status") == "MIGRATED"
        and (target.get("migration_integrity") or {}).get("status")
        in {"OK", "LEGACY_EMPTY_VERIFIED"}
    )
    if (
        marker_path.exists()
        or target.get("canonical_claimed")
        or (db_path.exists() and not existing_migrated)
    ):
        return {
            "status": "ACTIVE_AUTHORITY_REIMPORT_BLOCKED"
            if target.get("canonical_claimed")
            else "ABORTED_CANONICAL_STORE_ALREADY_PRESENT",
            "ok": False,
            "database": str(db_path),
            "marker": str(marker_path),
            "target_state": target.get("state"),
        }

    snapshot = create_secure_snapshot(storage.PRODUCTION_DATA_ROOT)
    if not snapshot.get("ok"):
        return {"status": "ABORTED_SNAPSHOT_UNSTABLE", "ok": False, "snapshot": snapshot}
    snapshot_root = Path(snapshot["snapshot_root"])
    source_manifest = sha256_manifest(snapshot_root, MIGRATION_SOURCE_FILES)
    source_generation = manifest_digest(source_manifest)
    report = reconcile_snapshot_root(snapshot_root, source_manifest=source_manifest)
    if report.get("primary_verdict") != READY or report.get("issues"):
        return {"status": "ABORTED_RECONCILIATION_NOT_READY", "ok": False, "summary": sanitized_summary(report)}
    counts = report.get("position_counts") or {}
    if int(counts.get("OPEN") or 0) or int(counts.get("EXIT_PENDING") or 0):
        return {"status": "ABORTED_OPEN_OR_EXIT_PENDING_POSITION", "ok": False, "position_counts": counts}

    backup = _backup(snapshot_root, source_manifest, backup_root=backup_root)

    source_snapshot = _load_snapshot(snapshot_root)
    source_snapshot["source_generation"] = source_generation
    import_report = reconcile_snapshot(source_snapshot)
    if not import_report.get("deterministic"):
        return {
            "status": "ABORTED_IMPORT_RECONCILIATION_REQUIRED",
            "ok": False,
            "issue_codes": import_report.get("issue_codes") or [],
            "backup": backup,
        }
    if import_report.get("open_positions") or import_report.get("pending_exits"):
        return {
            "status": "ABORTED_IMPORT_ACTIVE_POSITION",
            "ok": False,
            "open_positions": import_report.get("open_positions"),
            "pending_exits": import_report.get("pending_exits"),
            "backup": backup,
        }

    if sha256_manifest(storage.PRODUCTION_DATA_ROOT, MIGRATION_SOURCE_FILES) != source_manifest:
        return {"status": "SOURCE_HASH_CONFLICT", "ok": False, "backup": backup}

    manifest_id = migration_manifest_id(import_report["generation"])
    source_file_hashes = {
        str(row["path"]): str(row["sha256"]) for row in source_manifest
    }
    import_manifest = {
        "manifest_id": manifest_id,
        "source_hashes": import_report["source_hashes"],
        "source_generation": source_generation,
        "source_file_hashes": source_file_hashes,
        "source_manifest_digest": source_generation,
        "schema_version": SCHEMA_VERSION,
        "canonical_generation": import_report["generation"],
    }
    try:
        imported = store.import_snapshot(
            source_snapshot,
            import_manifest,
            source_fence=lambda: sha256_manifest(
                storage.PRODUCTION_DATA_ROOT, MIGRATION_SOURCE_FILES
            )
            == source_manifest,
        )
    except Exception as exc:
        return {
            "status": str(exc),
            "ok": False,
            "backup": backup,
            "error_type": type(exc).__name__,
        }
    imported_status = store.status()
    imported_integrity = imported_status.get("migration_integrity") or {}
    if imported_integrity.get("status") not in {"OK", "LEGACY_EMPTY_VERIFIED"}:
        return {
            "status": "ABORTED_CANONICAL_MIGRATION_VERIFICATION_FAILED",
            "ok": False,
            "backup": backup,
            "migration_integrity": imported_integrity,
        }
    if sha256_manifest(storage.PRODUCTION_DATA_ROOT, MIGRATION_SOURCE_FILES) != source_manifest:
        return {"status": "SOURCE_HASH_CONFLICT", "ok": False, "backup": backup}

    if marker_path.exists():
        return {
            "status": "ACTIVE_AUTHORITY_REIMPORT_BLOCKED",
            "ok": False,
            "backup": backup,
            "reason": "ACTIVATION_MARKER_APPEARED_BEFORE_ACTIVATION",
        }
    activation_fence_manifest = sha256_manifest(
        storage.PRODUCTION_DATA_ROOT,
        _ACTIVATION_FENCE_FILES,
    )
    if _tmux_active():
        return {
            "status": "ABORTED_TMUX_BECAME_ACTIVE_BEFORE_ACTIVATION",
            "ok": False,
            "backup": backup,
        }
    processes = _runtime_processes()
    if processes:
        return {
            "status": "ABORTED_RUNTIME_OR_WRITER_BECAME_ACTIVE_BEFORE_ACTIVATION",
            "ok": False,
            "backup": backup,
            "processes": processes,
        }
    if sha256_manifest(storage.PRODUCTION_DATA_ROOT, MIGRATION_SOURCE_FILES) != source_manifest:
        return {"status": "SOURCE_HASH_CONFLICT", "ok": False, "backup": backup}

    try:
        activated = store.activate(
            imported["manifest_id"],
            import_report["source_hashes"],
            precommit_fence=lambda: _maintenance_fence(
                storage.PRODUCTION_DATA_ROOT,
                activation_fence_manifest,
                _ACTIVATION_FENCE_FILES,
            ),
        )
        status = store.status()
        migration_integrity = status.get("migration_integrity") or {}
        pre_projection_issues = [
            code
            for code in status.get("issues", [])
            if code
            not in {
                "CANONICAL_PROJECTION_DIVERGED",
                "CANONICAL_PROJECTION_HEALTH_UNKNOWN",
            }
        ]
        if (
            pre_projection_issues
            or migration_integrity.get("status")
            not in {"OK", "LEGACY_EMPTY_VERIFIED"}
        ):
            return {
                "status": "CANONICAL_ACTIVE_RECOVERY_REQUIRED",
                "ok": False,
                "backup": backup,
                "store_status": status,
            }
        projected = store.project_json_compatibility()
        status = store.status()
    except Exception as exc:
        return {
            "status": (
                "SOURCE_HASH_CONFLICT"
                if str(exc) == "SOURCE_HASH_CONFLICT"
                else (
                    "CANONICAL_ACTIVE_RECOVERY_REQUIRED"
                    if (store.status().get("activation") or {}).get("status")
                    == ACTIVE
                    else "ABORTED_CANONICAL_ACTIVATION_FAILED"
                )
            ),
            "ok": False,
            "backup": backup,
            "error_type": type(exc).__name__,
            "reason": str(exc),
            "cause_type": (
                type(exc.__cause__).__name__ if exc.__cause__ is not None else None
            ),
            "cause": str(exc.__cause__) if exc.__cause__ is not None else None,
        }

    projection_verification = _projection_hash_verification(
        storage.PRODUCTION_DATA_ROOT,
        store,
        status,
    )
    if not projection_verification["ok"]:
        _mark_projection_fail_closed(store)
        return {
            "status": "ABORTED_CANONICAL_PROJECTION_HASH_MISMATCH",
            "ok": False,
            "backup": backup,
            "mismatched_files": projection_verification["mismatched_files"],
        }

    post_snapshot = create_secure_snapshot(storage.PRODUCTION_DATA_ROOT)
    if not post_snapshot.get("ok"):
        return {
            "status": "CANONICAL_ACTIVE_RECOVERY_REQUIRED",
            "ok": False,
            "backup": backup,
            "reason": "POST_ACTIVATION_SNAPSHOT_UNSTABLE",
        }
    post_snapshot_root = Path(post_snapshot["snapshot_root"])
    post_report = reconcile_snapshot_root(post_snapshot_root, source_manifest=post_snapshot.get("source_manifest") or [])
    post_snapshot_store = CanonicalExecutionStore(
        post_snapshot_root / DATABASE_NAME
    )
    post_snapshot_status = post_snapshot_store.status()
    post_projection_verification = _projection_hash_verification(
        post_snapshot_root,
        post_snapshot_store,
        post_snapshot_status,
    )
    if (
        post_report.get("primary_verdict") != READY_CANONICAL_ACTIVE
        or post_report.get("issues")
        or not post_snapshot_status.get("ready")
        or post_snapshot_status.get("issues")
        or not post_projection_verification["ok"]
    ):
        if not post_projection_verification["ok"]:
            _mark_projection_fail_closed(store)
        return {
            "status": "CANONICAL_ACTIVE_RECOVERY_REQUIRED",
            "ok": False,
            "backup": backup,
            "post_reconciliation": sanitized_summary(post_report),
            "store_status": status,
            "mismatched_files": post_projection_verification["mismatched_files"],
        }

    out = {
        "status": "ACTIVATED",
        "ok": True,
        "backup": backup,
        "pre_reconciliation": sanitized_summary(report),
        "post_reconciliation": sanitized_summary(post_report),
        "snapshot_root": str(snapshot_root),
        "source_manifest_digest": source_generation,
        "source_file_hashes": source_file_hashes,
        "canonical_generation": imported.get("generation"),
        "manifest_id": imported["manifest_id"],
        "imported": imported,
        "activated": activated,
        "projected": projected,
        "store_status": status,
        "schema_version": SCHEMA_VERSION,
        "database": str(db_path),
        "activation_marker": str(marker_path),
        "migration_apply_performed": True,
        "canonical_activation_performed": True,
    }
    if report_path is not None:
        write_report(report_path, out)
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Activate canonical SQLite execution authority during an offline maintenance window.")
    parser.add_argument("--backup-root", type=Path, default=Path(tempfile.gettempdir()) / "nse-execution-activation-backups")
    parser.add_argument("--report-path", type=Path, default=None)
    parser.add_argument(
        "--repair-missing-revision",
        action="store_true",
        help="Initialize only a missing canonical execution revision after verified backup and maintenance checks.",
    )
    parser.add_argument("--confirm-maintenance-window", action="store_true", required=True)
    args = parser.parse_args(argv)
    if args.repair_missing_revision:
        out = repair_missing_revision(
            backup_root=args.backup_root,
            report_path=args.report_path,
        )
    else:
        out = activate(backup_root=args.backup_root, report_path=args.report_path)
    print(json.dumps({k: v for k, v in out.items() if k not in {"pre_reconciliation", "post_reconciliation"}}, indent=2, sort_keys=True, default=str))
    return 0 if out.get("ok") else 2


if __name__ == "__main__":
    raise SystemExit(main())
