from __future__ import annotations

import json
import socket
import stat
from pathlib import Path

import pytest

from app import storage
from app.canonical_active_backup import (
    CanonicalBaselineBackupError,
    create_canonical_active_baseline_backup,
)
from app.canonical_execution_store import (
    ACTIVE_CANONICAL_SQLITE,
    DATABASE_NAME,
    SCHEMA_VERSION,
    CanonicalExecutionStore,
    _fingerprint,
    reconcile_snapshot,
)
from app.execution_state_reconciliation import sha256_manifest


ROOT = Path(__file__).resolve().parents[1]


def _empty_snapshot() -> dict:
    return {
        "source_generation": "CANONICAL-BACKUP-FIXTURE",
        "orders": [],
        "positions": [],
        "daily_state": {
            "date": "2026-07-11",
            "realized_pnl": 0.0,
            "net_realized_pnl": 0.0,
            "posted_exit_idempotency_keys": [],
        },
        "exit_intents": [],
        "pnl_postings": [],
        "transition_events": [],
        "execution_audit_events": [],
        "exit_commit_journal": {},
        "trade_journal": [],
        "audit_log": [],
        "transaction_journal": {},
    }


def _manifest(snapshot: dict) -> dict:
    report = reconcile_snapshot(snapshot)
    return {
        "manifest_id": "M1",
        "source_hashes": report["source_hashes"],
        "source_generation": snapshot["source_generation"],
        "source_file_hashes": {"fixture-snapshot.json": _fingerprint(snapshot)},
        "source_manifest_digest": snapshot["source_generation"],
        "schema_version": SCHEMA_VERSION,
        "canonical_generation": report["generation"],
    }


def _active_fixture(monkeypatch: pytest.MonkeyPatch, root: Path) -> CanonicalExecutionStore:
    root.mkdir(parents=True)
    monkeypatch.setattr(storage, "DATA", root)
    snapshot = _empty_snapshot()
    store = CanonicalExecutionStore(root / DATABASE_NAME)
    imported = store.import_snapshot(snapshot, _manifest(snapshot))
    store.activate(imported["manifest_id"], reconcile_snapshot(snapshot)["source_hashes"])
    store.project_json_compatibility()
    return store


@pytest.mark.allow_subprocess("git")
def test_baseline_backup_uses_sqlite_backup_api_and_preserves_source(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    state_root = tmp_path / "state"
    source_store = _active_fixture(monkeypatch, state_root)
    with source_store.connection() as conn:
        conn.execute("PRAGMA wal_autocheckpoint=0")
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            "INSERT INTO execution_audit_events VALUES(?,?,?,?)",
            ("A-WAL", "A-WAL", "BACKUP_FIXTURE", "{}"),
        )
        conn.commit()
        before = sha256_manifest(state_root)
        result = create_canonical_active_baseline_backup(
            state_root=state_root,
            repository_root=ROOT,
            destination_parent=tmp_path / "external-backups",
            timestamp="20260711T200000Z",
        )
        assert sha256_manifest(state_root) == before

    assert result["ok"] is True
    backup_root = Path(result["backup_root"])
    assert stat.S_IMODE(backup_root.stat().st_mode) == 0o700
    assert stat.S_IMODE((backup_root / DATABASE_NAME).stat().st_mode) == 0o600
    assert stat.S_IMODE((backup_root / "repository.bundle").stat().st_mode) == 0o600
    backup_status = CanonicalExecutionStore(backup_root / DATABASE_NAME).status()
    assert backup_status["state"] == ACTIVE_CANONICAL_SQLITE
    assert result["table_counts"]["execution_audit_events"] == 1
    manifest = json.loads((backup_root / "backup_manifest.json").read_text(encoding="utf-8"))
    assert manifest["sqlite_backup_method"] == "sqlite3_backup_api"
    assert manifest["wal_committed_pages_included"] is True
    assert manifest["verification"]["source_unchanged"] is True
    assert not any(".env" in path.name for path in backup_root.rglob("*"))


def test_baseline_backup_refuses_repository_destination(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    state_root = tmp_path / "state"
    _active_fixture(monkeypatch, state_root)
    with pytest.raises(CanonicalBaselineBackupError, match="DESTINATION_MUST_BE_EXTERNAL"):
        create_canonical_active_baseline_backup(
            state_root=state_root,
            repository_root=ROOT,
            destination_parent=ROOT / "backups-forbidden",
            timestamp="20260711T200001Z",
        )


def test_baseline_backup_rejects_symlinked_projection_member(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    state_root = tmp_path / "state"
    _active_fixture(monkeypatch, state_root)
    external = tmp_path / "external-orders.json"
    external.write_text("[]", encoding="utf-8")
    (state_root / "orders.json").unlink()
    (state_root / "orders.json").symlink_to(external)

    with pytest.raises(CanonicalBaselineBackupError, match="CANONICAL_BACKUP_SOURCE_MEMBER_UNSAFE"):
        create_canonical_active_baseline_backup(
            state_root=state_root,
            repository_root=ROOT,
            destination_parent=tmp_path / "external-backups",
            timestamp="20260711T200003Z",
        )


@pytest.mark.allow_subprocess("git")
def test_baseline_backup_and_status_make_no_network_calls(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    state_root = tmp_path / "state"
    _active_fixture(monkeypatch, state_root)

    def deny_socket(*_args, **_kwargs):
        raise AssertionError("network call attempted")

    monkeypatch.setattr(socket, "socket", deny_socket)
    result = create_canonical_active_baseline_backup(
        state_root=state_root,
        repository_root=ROOT,
        destination_parent=tmp_path / "network-free-backups",
        timestamp="20260711T200002Z",
    )
    assert result["ok"] is True
