from __future__ import annotations

# TEST-002: each collected case in this module explicitly receives only these
# validated child-command profiles; all other subprocess forms remain denied.
import pytest as _pytest_containment

pytestmark = _pytest_containment.mark.allow_subprocess('git', 'python')

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from app import storage
from app.canonical_active_backup import create_canonical_active_baseline_backup
from app.canonical_execution_store import (
    SCHEMA_VERSION,
    CanonicalExecutionStore,
    DATABASE_NAME,
    _fingerprint,
    reconcile_snapshot,
)
from scripts.restore_canonical_active_baseline import RestoreError, restore_to_temporary_root


ROOT = Path(__file__).resolve().parents[1]


def _active_fixture(root: Path) -> None:
    snapshot = {
        "source_generation": "CANONICAL-RESTORE-FIXTURE",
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
    with storage.state_root_context(root, purpose="canonical restore fixture"):
        for name, value in (("orders.json", []), ("positions.json", []), ("daily_state.json", snapshot["daily_state"]), ("trade_journal.json", []), ("audit_log.json", [])):
            storage.write_json(name, value)
        store = CanonicalExecutionStore(root / DATABASE_NAME)
        report = reconcile_snapshot(snapshot)
        manifest = {
            "manifest_id": "RESTORE-M1",
            "source_hashes": report["source_hashes"],
            "source_generation": snapshot["source_generation"],
            "source_file_hashes": {"fixture-snapshot.json": _fingerprint(snapshot)},
            "source_manifest_digest": snapshot["source_generation"],
            "schema_version": SCHEMA_VERSION,
            "canonical_generation": report["generation"],
        }
        imported = store.import_snapshot(snapshot, manifest)
        store.activate(imported["manifest_id"], reconcile_snapshot(snapshot)["source_hashes"])
        store.project_json_compatibility()


def test_verified_baseline_restores_only_to_empty_external_temporary_root(tmp_path: Path) -> None:
    source = tmp_path / "source"
    _active_fixture(source)
    backup = create_canonical_active_baseline_backup(state_root=source, repository_root=ROOT, destination_parent=tmp_path / "backups", timestamp="fixture")
    destination = tmp_path / "restored"
    preview = restore_to_temporary_root(backup_root=Path(backup["backup_root"]), destination_root=destination)
    assert preview["status"] == "DRY_RUN"
    restored = restore_to_temporary_root(backup_root=Path(backup["backup_root"]), destination_root=destination, apply=True)
    assert restored["status"] == "RESTORED_TEMPORARY_CANONICAL_BASELINE"
    assert CanonicalExecutionStore(destination / DATABASE_NAME).status()["ready"] is True


    assert not (destination / ".env").exists()


def test_restore_rejects_changed_member_and_nonempty_destination(tmp_path: Path) -> None:
    source = tmp_path / "source"
    _active_fixture(source)
    backup = create_canonical_active_baseline_backup(state_root=source, repository_root=ROOT, destination_parent=tmp_path / "backups", timestamp="fixture")
    backup_root = Path(backup["backup_root"])
    (backup_root / DATABASE_NAME).write_bytes(b"tampered")
    with pytest.raises(RestoreError, match="BACKUP_MEMBER_HASH_MISMATCH"):
        restore_to_temporary_root(backup_root=backup_root, destination_root=tmp_path / "restored")
    manifest = json.loads((backup_root / "backup_manifest.json").read_text())
    assert manifest["paper_only"] is True

    clean_backup = create_canonical_active_baseline_backup(
        state_root=source,
        repository_root=ROOT,
        destination_parent=tmp_path / "clean-backups",
        timestamp="fixture",
    )
    nonempty_destination = tmp_path / "nonempty-destination"
    nonempty_destination.mkdir()
    (nonempty_destination / "preserve.txt").write_text("do not overwrite", encoding="utf-8")
    with pytest.raises(RestoreError, match="DESTINATION_ROOT_MUST_BE_EMPTY"):
        restore_to_temporary_root(
            backup_root=Path(clean_backup["backup_root"]),
            destination_root=nonempty_destination,
            apply=True,
        )
    assert (nonempty_destination / "preserve.txt").read_text(encoding="utf-8") == "do not overwrite"


def test_restore_rejects_tampered_repository_bundle(tmp_path: Path) -> None:
    source = tmp_path / "source"
    _active_fixture(source)
    backup = create_canonical_active_baseline_backup(
        state_root=source,
        repository_root=ROOT,
        destination_parent=tmp_path / "backups",
        timestamp="fixture",
    )
    backup_root = Path(backup["backup_root"])
    (backup_root / "repository.bundle").write_bytes(b"tampered bundle")

    with pytest.raises(RestoreError, match="BACKUP_MEMBER_HASH_MISMATCH"):
        restore_to_temporary_root(backup_root=backup_root, destination_root=tmp_path / "restored")


@pytest.mark.parametrize("working_directory", ["repository", "outside"])
def test_restore_cli_bootstraps_repository_import_path(tmp_path: Path, working_directory: str) -> None:
    source = tmp_path / "source"
    _active_fixture(source)
    backup = create_canonical_active_baseline_backup(
        state_root=source,
        repository_root=ROOT,
        destination_parent=tmp_path / "backups",
        timestamp="fixture",
    )
    destination = tmp_path / f"restored-{working_directory}"
    cwd = ROOT if working_directory == "repository" else tmp_path
    environment = {key: value for key, value in os.environ.items() if key != "PYTHONPATH"}
    completed = subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts" / "restore_canonical_active_baseline.py"),
            "--backup-root",
            str(backup["backup_root"]),
            "--destination-root",
            str(destination),
            "--apply",
        ],
        cwd=cwd,
        env=environment,
        capture_output=True,
        check=False,
        text=True,
    )
    assert completed.returncode == 0, completed.stderr
    result = json.loads(completed.stdout)
    assert result["status"] == "RESTORED_TEMPORARY_CANONICAL_BASELINE"
    assert CanonicalExecutionStore(destination / DATABASE_NAME).status()["ready"] is True
