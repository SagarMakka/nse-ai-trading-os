"""Consistent, secret-free baseline backup for active canonical PAPER state."""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import subprocess
import stat
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.canonical_execution_store import (
    ACTIVE_CANONICAL_SQLITE,
    ACTIVATION_MARKER_NAME,
    DATABASE_NAME,
    CanonicalExecutionStore,
    read_only_database_uri,
    stable_sqlite_read_snapshot,
)
from app.execution_state_reconciliation import RELEVANT_STATE_FILES, sha256_manifest


PROJECTION_AND_METADATA_FILES: tuple[str, ...] = tuple(
    name
    for name in RELEVANT_STATE_FILES
    if name not in {DATABASE_NAME, f"{DATABASE_NAME}-wal", f"{DATABASE_NAME}-shm"}
)


class CanonicalBaselineBackupError(RuntimeError):
    pass


def _within(path: Path, parent: Path) -> bool:
    try:
        path.relative_to(parent)
        return True
    except ValueError:
        return False


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _write_json_secure(path: Path, payload: dict[str, Any] | list[Any]) -> None:
    encoded = json.dumps(payload, indent=2, sort_keys=True, default=str).encode("utf-8")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(encoded)
            handle.flush()
            os.fsync(handle.fileno())
    except Exception:
        try:
            path.unlink()
        except OSError:
            pass
        raise


def _copy_secure(source: Path, destination: Path) -> None:
    _assert_regular_source_file(source)
    with source.open("rb") as src:
        fd = os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(fd, "wb") as dst:
                while True:
                    chunk = src.read(1024 * 1024)
                    if not chunk:
                        break
                    dst.write(chunk)
                dst.flush()
                os.fsync(dst.fileno())
        except Exception:
            try:
                destination.unlink()
            except OSError:
                pass
            raise


def _sqlite_backup(source: Path, destination: Path) -> None:
    """Use SQLite's online backup API so committed WAL pages are included."""

    _assert_regular_source_file(source)
    with stable_sqlite_read_snapshot(source) as snapshot:
        source_uri = read_only_database_uri(snapshot)
        with sqlite3.connect(source_uri, uri=True, isolation_level=None) as src:
            src.execute("PRAGMA query_only=ON")
            with sqlite3.connect(destination) as dst:
                src.backup(dst)
                dst.commit()
    os.chmod(destination, 0o600)
    with destination.open("rb") as handle:
        os.fsync(handle.fileno())


def _table_counts(path: Path) -> dict[str, int]:
    tables = (
        "orders",
        "positions",
        "entry_intents",
        "exit_intents",
        "pnl_postings",
        "transition_events",
        "execution_audit_events",
        "migration_manifests",
    )
    with CanonicalExecutionStore(path).read_only_connection() as conn:
        return {
            table: int(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
            for table in tables
        }


def _assert_regular_source_file(source: Path) -> None:
    try:
        mode = source.lstat().st_mode
    except OSError as exc:
        raise CanonicalBaselineBackupError("CANONICAL_BACKUP_SOURCE_MEMBER_UNSAFE") from exc
    if not stat.S_ISREG(mode) or source.is_symlink():
        raise CanonicalBaselineBackupError("CANONICAL_BACKUP_SOURCE_MEMBER_UNSAFE")


def _git_bundle(repository_root: Path, destination: Path) -> None:
    proc = subprocess.run(
        ["git", "bundle", "create", str(destination), "HEAD"],
        cwd=repository_root,
        text=True,
        capture_output=True,
        timeout=120,
    )
    if proc.returncode != 0:
        raise CanonicalBaselineBackupError(
            f"CANONICAL_BASELINE_GIT_BUNDLE_FAILED:{proc.returncode}"
        )
    os.chmod(destination, 0o600)
    verify = subprocess.run(
        ["git", "bundle", "verify", str(destination)],
        cwd=repository_root,
        text=True,
        capture_output=True,
        timeout=120,
    )
    if verify.returncode != 0:
        raise CanonicalBaselineBackupError(
            f"CANONICAL_BASELINE_GIT_BUNDLE_VERIFY_FAILED:{verify.returncode}"
        )


def create_canonical_active_baseline_backup(
    *,
    state_root: Path,
    repository_root: Path,
    destination_parent: Path,
    timestamp: str | None = None,
) -> dict[str, Any]:
    """Create and verify a new canonical-active baseline directory.

    The source state is only read.  Source manifests before and after the
    operation must match exactly or the backup is marked invalid by raising.
    """

    state_root = Path(state_root).resolve(strict=True)
    repository_root = Path(repository_root).resolve(strict=True)
    destination_parent = Path(destination_parent).resolve(strict=False)
    stamp = timestamp or datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup_root = destination_parent / f"canonical-active-baseline-{stamp}"
    if _within(backup_root, repository_root) or _within(backup_root, state_root):
        raise CanonicalBaselineBackupError("CANONICAL_BACKUP_DESTINATION_MUST_BE_EXTERNAL")
    destination_parent.mkdir(parents=True, exist_ok=True)
    os.chmod(destination_parent, 0o700)
    backup_root.mkdir(mode=0o700, exist_ok=False)

    source_store = CanonicalExecutionStore(state_root / DATABASE_NAME)
    source_status = source_store.status()
    if source_status.get("state") != ACTIVE_CANONICAL_SQLITE or not source_status.get("ready"):
        raise CanonicalBaselineBackupError("CANONICAL_SOURCE_NOT_READY")

    _assert_regular_source_file(state_root / DATABASE_NAME)
    copied_files: list[str] = []
    for name in PROJECTION_AND_METADATA_FILES:
        source = state_root / name
        if not source.exists() and not source.is_symlink():
            continue
        _assert_regular_source_file(source)
        copied_files.append(name)

    before = sha256_manifest(state_root)
    bundle_path = backup_root / "repository.bundle"
    database_backup_path = backup_root / DATABASE_NAME
    _git_bundle(repository_root, bundle_path)
    _sqlite_backup(state_root / DATABASE_NAME, database_backup_path)

    for name in PROJECTION_AND_METADATA_FILES:
        if name in copied_files:
            _copy_secure(state_root / name, backup_root / name)

    after = sha256_manifest(state_root)
    if before != after:
        raise CanonicalBaselineBackupError("CANONICAL_SOURCE_CHANGED_DURING_BACKUP")

    backup_store = CanonicalExecutionStore(database_backup_path)
    backup_status = backup_store.status()
    source_counts = _table_counts(state_root / DATABASE_NAME)
    backup_counts = _table_counts(database_backup_path)
    if backup_status.get("state") != ACTIVE_CANONICAL_SQLITE:
        raise CanonicalBaselineBackupError("CANONICAL_BACKUP_STATUS_MISMATCH")
    if source_counts != backup_counts:
        raise CanonicalBaselineBackupError("CANONICAL_BACKUP_COUNT_MISMATCH")
    if backup_status.get("integrity_check") != "ok":
        raise CanonicalBaselineBackupError("CANONICAL_BACKUP_INTEGRITY_FAILED")

    source_manifest_path = backup_root / "source_state_manifest.json"
    _write_json_secure(source_manifest_path, before)
    manifest = {
        "manifest_schema_version": "canonical-active-baseline-backup.v1",
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "paper_only": True,
        "source_database": DATABASE_NAME,
        "sqlite_backup_method": "sqlite3_backup_api",
        "wal_committed_pages_included": True,
        "source_state": {
            "state": source_status.get("state"),
            "schema_version": source_status.get("schema_version"),
            "generation": source_status.get("generation"),
            "activation_manifest": source_status.get("activation_manifest"),
            "projection_health": source_status.get("projection_health"),
            "sqlite_authority": source_status.get("sqlite_authority"),
            "silent_json_fallback": source_status.get("silent_json_fallback"),
        },
        "source_table_counts": source_counts,
        "backup_table_counts": backup_counts,
        "copied_projection_and_metadata_files": sorted(copied_files),
        "files": {
            "repository.bundle": _sha256(bundle_path),
            DATABASE_NAME: _sha256(database_backup_path),
            "source_state_manifest.json": _sha256(source_manifest_path),
            **{
                name: _sha256(backup_root / name)
                for name in copied_files
            },
        },
        "verification": {
            "git_bundle": "OK",
            "sqlite_integrity_check": backup_status.get("integrity_check"),
            "source_unchanged": True,
            "table_counts_match": True,
            "backup_status": backup_status.get("state"),
        },
        "excluded": [
            ".env",
            "credentials",
            "tokens",
            "browser-auth state",
            "provider caches",
        ],
    }
    manifest_path = backup_root / "backup_manifest.json"
    _write_json_secure(manifest_path, manifest)
    directory_fd = os.open(backup_root, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(directory_fd)
    finally:
        os.close(directory_fd)
    return {
        "ok": True,
        "status": "CANONICAL_ACTIVE_BASELINE_BACKUP_VERIFIED",
        "backup_root": str(backup_root),
        "manifest_path": str(manifest_path),
        "generation": source_status.get("generation"),
        "schema_version": source_status.get("schema_version"),
        "activation_manifest": source_status.get("activation_manifest"),
        "projection_health": source_status.get("projection_health"),
        "table_counts": backup_counts,
        "git_bundle_sha256": manifest["files"]["repository.bundle"],
        "sqlite_backup_sha256": manifest["files"][DATABASE_NAME],
    }
