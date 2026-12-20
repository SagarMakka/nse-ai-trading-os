from __future__ import annotations

import json
import hashlib
import sqlite3
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from app import storage
from app.canonical_execution_store import (
    DATABASE_NAME,
    CanonicalExecutionStore,
)
from scripts import activate_canonical_execution_store as activation_cli
from scripts import migrate_execution_lifecycle as migration_cli


def _write_json(root: Path, name: str, value: Any) -> None:
    root.mkdir(parents=True, exist_ok=True)
    (root / name).write_text(
        json.dumps(value, indent=2, sort_keys=True),
        encoding="utf-8",
    )


def _empty_legacy_state(root: Path) -> None:
    with storage.state_root_context(root, purpose="activation fixture bootstrap"):
        pass
    _write_json(root, "orders.json", [])
    _write_json(root, "positions.json", [])
    _write_json(
        root,
        "daily_state.json",
        {
            "date": "2026-07-14",
            "trades": 0,
            "realized_pnl": 0.0,
            "gross_realized_pnl": 0.0,
            "paper_charges_total": 0.0,
            "net_realized_pnl": 0.0,
            "posted_exit_idempotency_keys": [],
        },
    )
    _write_json(root, "trade_journal.json", [])
    _write_json(root, "audit_log.json", [])
    _write_json(root, "paper_transaction_journal.json", {})


def _isolate_activation(
    monkeypatch: pytest.MonkeyPatch,
    root: Path,
) -> None:
    class _ActivationStorageView:
        PRODUCTION_DATA_ROOT = root

    # Redirect only the maintenance script's target.  The real storage module
    # must retain the genuine production root so its isolation guard can prove
    # that projector writes remain under this test's state_root_context.
    monkeypatch.setattr(activation_cli, "storage", _ActivationStorageView())
    monkeypatch.setattr(activation_cli, "_tmux_active", lambda: False)
    monkeypatch.setattr(activation_cli, "_runtime_processes", lambda: [])
    monkeypatch.setattr(
        activation_cli,
        "_backup",
        lambda _snapshot_root, _source_manifest, *, backup_root: {
            "fixture_only": True,
            "backup_root": str(backup_root),
        },
    )


def test_migration_apply_replay_then_activation_reuses_one_manifest_identity(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    root = tmp_path / "state"
    _empty_legacy_state(root)

    first = migration_cli.run(state_root=root, apply=True)
    replay = migration_cli.run(state_root=root, apply=True)

    assert first["status"] == "NEW_MIGRATION_COMMITTED"
    assert replay["status"] == "IDEMPOTENT_MIGRATION_REPLAY"
    assert replay["result"]["manifest_id"] == first["result"]["manifest_id"]
    _isolate_activation(monkeypatch, root)
    with storage.state_root_context(root, purpose="activation recovery fixture"):
        activated = activation_cli.activate(backup_root=tmp_path / "backups")

    assert activated["status"] == "ACTIVATED", activated
    assert activated["imported"]["status"] == "IDEMPOTENT_MIGRATION_REPLAY"
    assert activated["manifest_id"] == first["result"]["manifest_id"]


def _active_store_without_revision(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> tuple[Path, CanonicalExecutionStore]:
    root = tmp_path / "state"
    _empty_legacy_state(root)
    _isolate_activation(monkeypatch, root)
    with storage.state_root_context(root, purpose="revision-recovery fixture"):
        activated = activation_cli.activate(backup_root=tmp_path / "initial-backup")
    assert activated["status"] == "ACTIVATED", activated
    with sqlite3.connect(root / DATABASE_NAME) as conn:
        conn.execute("DELETE FROM metadata WHERE key='canonical_revision'")
    return root, CanonicalExecutionStore(root / DATABASE_NAME)


def test_explicit_revision_recovery_initializes_bootstrap_revision_with_backup(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    real_backup = activation_cli._backup
    root, store = _active_store_without_revision(monkeypatch, tmp_path)
    monkeypatch.setattr(activation_cli, "_tmux_active", lambda: False)
    monkeypatch.setattr(activation_cli, "_runtime_processes", lambda: [])
    monkeypatch.setattr(activation_cli, "_backup", real_backup)
    def fake_git_bundle(command, **_kwargs):
        Path(command[3]).write_bytes(b"fixture git bundle")
        return SimpleNamespace(returncode=0, stderr="")

    monkeypatch.setattr(activation_cli, "_run", fake_git_bundle)
    monkeypatch.setattr(activation_cli.storage, "PRODUCTION_DATA_ROOT", root, raising=False)
    with store.read_only_connection() as conn:
        assert conn.execute(
            "SELECT 1 FROM metadata WHERE key='canonical_revision'"
        ).fetchone() is None
        before_rows = activation_cli._logical_store_fingerprint(store.path)

    result = activation_cli.repair_missing_revision(backup_root=tmp_path / "backups")

    assert result["status"] == "REVISION_RECOVERED", result
    assert result["revision"] == 1
    assert result["economic_state_preserved"] is True
    assert result["activation_identity_unchanged"] is True
    assert result["manifest_identity_unchanged"] is True
    assert Path(result["backup"]["state_archive"]).is_file()
    assert Path(result["backup"]["git_bundle"]).is_file()
    import tarfile

    with tarfile.open(result["backup"]["state_archive"], "r:gz") as archive:
        assert f"./{DATABASE_NAME}" in archive.getnames() or DATABASE_NAME in archive.getnames()
    assert activation_cli._logical_store_fingerprint(store.path) == before_rows
    assert activation_cli.execution_dependency_identity(root) == {
        "authority": "CANONICAL_SQLITE",
        "generation": store.status()["generation"],
        "manifest_id": store.status()["activation_manifest"],
        "revision": 1,
    }


def test_revision_recovery_is_idempotent_when_revision_exists(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    root, store = _active_store_without_revision(monkeypatch, tmp_path)
    monkeypatch.setattr(activation_cli, "_tmux_active", lambda: False)
    monkeypatch.setattr(activation_cli, "_runtime_processes", lambda: [])
    monkeypatch.setattr(activation_cli.storage, "PRODUCTION_DATA_ROOT", root, raising=False)
    first = store.initialize_missing_revision(
        expected_generation=store.status()["generation"],
        expected_manifest_id=store.status()["activation_manifest"],
        precommit_fence=lambda: True,
    )
    assert first["status"] == "REVISION_INITIALIZED"
    before = activation_cli._logical_store_fingerprint(store.path)
    second = activation_cli.repair_missing_revision(backup_root=tmp_path / "backups")
    assert second["status"] == "ALREADY_PRESENT"
    assert activation_cli._logical_store_fingerprint(store.path) == before


def test_revision_recovery_blocks_activation_marker_mismatch_without_write(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    root, store = _active_store_without_revision(monkeypatch, tmp_path)
    monkeypatch.setattr(activation_cli, "_tmux_active", lambda: False)
    monkeypatch.setattr(activation_cli, "_runtime_processes", lambda: [])
    monkeypatch.setattr(activation_cli.storage, "PRODUCTION_DATA_ROOT", root, raising=False)
    marker_path = root / "execution_lifecycle_activation.json"
    marker = json.loads(marker_path.read_text(encoding="utf-8"))
    marker["generation"] = "foreign-generation"
    marker_path.write_text(json.dumps(marker), encoding="utf-8")
    result = activation_cli.repair_missing_revision(backup_root=tmp_path / "backups")
    assert result["ok"] is False
    assert result["status"] == "ACTIVE_CANONICAL_IDENTITY_UNVERIFIED"
    with sqlite3.connect(store.path) as conn:
        assert conn.execute(
            "SELECT 1 FROM metadata WHERE key='canonical_revision'"
        ).fetchone() is None


def test_revision_recovery_blocks_active_writer_and_corrupt_database(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    root, store = _active_store_without_revision(monkeypatch, tmp_path)
    monkeypatch.setattr(activation_cli, "_tmux_active", lambda: False)
    monkeypatch.setattr(activation_cli, "_runtime_processes", lambda: ["writer-active"])
    monkeypatch.setattr(activation_cli.storage, "PRODUCTION_DATA_ROOT", root, raising=False)
    blocked = activation_cli.repair_missing_revision(backup_root=tmp_path / "backups")
    assert blocked == {"status": "ABORTED_RUNTIME_OR_WRITER_ACTIVE", "ok": False}

    monkeypatch.setattr(activation_cli, "_runtime_processes", lambda: [])
    store.path.write_bytes(b"not a sqlite database")
    corrupt = activation_cli.repair_missing_revision(backup_root=tmp_path / "backups")
    assert corrupt["ok"] is False


def test_store_revision_recovery_blocks_manifest_identity_mismatch(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    root, store = _active_store_without_revision(monkeypatch, tmp_path)
    status = store.status()
    with sqlite3.connect(store.path) as conn:
        conn.execute(
            "UPDATE migration_manifests SET status='MIGRATED' WHERE manifest_id=?",
            (status["activation_manifest"],),
        )
    before = activation_cli._logical_store_fingerprint(store.path)
    result = store.initialize_missing_revision(
        expected_generation=status["generation"],
        expected_manifest_id=status["activation_manifest"],
        precommit_fence=lambda: True,
    )
    assert result["status"] == "CANONICAL_MIGRATION_MANIFEST_MISMATCH"
    assert activation_cli._logical_store_fingerprint(store.path) == before


def test_revision_recovery_cli_has_explicit_confirmed_action(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    called: list[Path] = []
    monkeypatch.setattr(
        activation_cli,
        "repair_missing_revision",
        lambda *, backup_root, report_path=None: called.append(backup_root)
        or {"status": "ALREADY_PRESENT", "ok": True},
    )
    rc = activation_cli.main(
        [
            "--repair-missing-revision",
            "--confirm-maintenance-window",
            "--backup-root",
            str(tmp_path / "backups"),
        ]
    )
    assert rc == 0
    assert called == [tmp_path / "backups"]
    assert '"status": "ALREADY_PRESENT"' in capsys.readouterr().out


def test_activation_detects_projection_content_tamper_despite_stale_ok_health(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    root = tmp_path / "state"
    _empty_legacy_state(root)
    _isolate_activation(monkeypatch, root)

    original_project = CanonicalExecutionStore.project_json_compatibility

    def project_then_tamper(self: CanonicalExecutionStore) -> dict[str, Any]:
        result = original_project(self)
        daily = json.loads((root / "daily_state.json").read_text(encoding="utf-8"))
        daily["tampered_projection_marker"] = True
        _write_json(root, "daily_state.json", daily)
        return result

    monkeypatch.setattr(
        CanonicalExecutionStore,
        "project_json_compatibility",
        project_then_tamper,
    )

    with storage.state_root_context(root, purpose="projection tamper fixture"):
        result = activation_cli.activate(backup_root=tmp_path / "backups")

    assert result["status"] == "ABORTED_CANONICAL_PROJECTION_HASH_MISMATCH", result
    status = CanonicalExecutionStore(root / DATABASE_NAME).status()
    assert status["ready"] is False
    assert "CANONICAL_PROJECTION_DIVERGED" in status["issues"]


def test_activation_rejects_jointly_tampered_projection_health_and_journal(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    root = tmp_path / "state"
    _empty_legacy_state(root)
    _isolate_activation(monkeypatch, root)

    original_project = CanonicalExecutionStore.project_json_compatibility

    def compact_hash(value: Any) -> str:
        return hashlib.sha256(
            json.dumps(
                value,
                sort_keys=True,
                separators=(",", ":"),
                default=str,
            ).encode()
        ).hexdigest()

    def project_then_forge_all_projection_evidence(
        self: CanonicalExecutionStore,
    ) -> dict[str, Any]:
        result = original_project(self)
        daily = json.loads((root / "daily_state.json").read_text(encoding="utf-8"))
        daily["joint_tamper_marker"] = True
        _write_json(root, "daily_state.json", daily)
        forged_hashes = {
            name: compact_hash(
                json.loads((root / filename).read_text(encoding="utf-8"))
            )
            for name, filename in activation_cli._PROJECTION_FILES.items()
        }
        health = self.status()["projection_health"]
        forged_health = {
            **health,
            "status": "OK",
            "projection_hashes": forged_hashes,
        }
        with sqlite3.connect(self.path) as conn:
            conn.execute(
                "UPDATE metadata SET value_json=? WHERE key='projection_health'",
                (
                    json.dumps(
                        forged_health,
                        sort_keys=True,
                        separators=(",", ":"),
                    ),
                ),
            )
        _write_json(
            root,
            "paper_transaction_journal.json",
            {
                "status": "COMMITTED",
                "source_db_revision": health["source_db_revision"],
                "projection_hashes": forged_hashes,
                "json_authority": "PROJECTION_ONLY",
            },
        )
        return result

    monkeypatch.setattr(
        CanonicalExecutionStore,
        "project_json_compatibility",
        project_then_forge_all_projection_evidence,
    )

    with storage.state_root_context(root, purpose="joint projection tamper fixture"):
        result = activation_cli.activate(backup_root=tmp_path / "backups")

    assert result["status"] == "ABORTED_CANONICAL_PROJECTION_HASH_MISMATCH"
    status = CanonicalExecutionStore(root / DATABASE_NAME).status()
    assert status["ready"] is False
    assert "CANONICAL_PROJECTION_DIVERGED" in status["issues"]


def test_active_replay_repairs_parseable_projection_tamper_from_canonical_db(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    root = tmp_path / "state"
    _empty_legacy_state(root)
    _isolate_activation(monkeypatch, root)

    with storage.state_root_context(root, purpose="active projection recovery fixture"):
        first = activation_cli.activate(backup_root=tmp_path / "backups")
        store = CanonicalExecutionStore(root / DATABASE_NAME)
        identity_before = {
            "generation": store.status()["generation"],
            "manifest": store.status()["activation_manifest"],
        }
        daily = json.loads((root / "daily_state.json").read_text(encoding="utf-8"))
        daily["parseable_tamper"] = "must-not-survive"
        _write_json(root, "daily_state.json", daily)

        replay = activation_cli.activate(backup_root=tmp_path / "backups")

    assert first["status"] == "ACTIVATED"
    assert replay["status"] == "IDEMPOTENT_MIGRATION_REPLAY", replay
    assert replay["projected"]["status"] == "PROJECTED"
    repaired = json.loads((root / "daily_state.json").read_text(encoding="utf-8"))
    assert "parseable_tamper" not in repaired
    status = CanonicalExecutionStore(root / DATABASE_NAME).status()
    assert status["ready"] is True
    assert {
        "generation": status["generation"],
        "manifest": status["activation_manifest"],
    } == identity_before


def test_healthy_active_replay_is_projection_noop(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    root = tmp_path / "state"
    _empty_legacy_state(root)
    _isolate_activation(monkeypatch, root)

    with storage.state_root_context(root, purpose="healthy active replay fixture"):
        first = activation_cli.activate(backup_root=tmp_path / "backups")
        before = {
            name: (root / name).read_bytes()
            for name in (*activation_cli._PROJECTION_FILES.values(), "paper_transaction_journal.json")
        }
        original_project = CanonicalExecutionStore.project_json_compatibility
        project_calls: list[Path] = []

        def record_project(self: CanonicalExecutionStore) -> dict[str, Any]:
            project_calls.append(self.path)
            return original_project(self)

        monkeypatch.setattr(
            CanonicalExecutionStore,
            "project_json_compatibility",
            record_project,
        )
        replay = activation_cli.activate(backup_root=tmp_path / "backups")

    assert first["status"] == "ACTIVATED"
    assert replay["status"] == "IDEMPOTENT_MIGRATION_REPLAY", replay
    assert replay["projected"] is None
    assert project_calls == []
    assert {
        name: (root / name).read_bytes()
        for name in before
    } == before


def test_missing_marker_recovery_rejects_hard_issue_without_restoring_marker(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    root = tmp_path / "state"
    _empty_legacy_state(root)
    _isolate_activation(monkeypatch, root)

    with storage.state_root_context(root, purpose="hard-issue marker recovery fixture"):
        first = activation_cli.activate(backup_root=tmp_path / "backups")
        assert first["status"] == "ACTIVATED", first

        store = CanonicalExecutionStore(root / DATABASE_NAME)
        marker_path = root / activation_cli.ACTIVATION_MARKER_NAME
        marker_path.unlink()
        with sqlite3.connect(store.path) as conn:
            conn.execute(
                "INSERT INTO metadata(key,value_json) VALUES(?,?)",
                ("operation_identity:CORRUPT-FIXTURE", "{}"),
            )
            conn.commit()

        before_database = hashlib.sha256(store.path.read_bytes()).hexdigest()
        target = store.status()
        assert "CANONICAL_OPERATION_IDENTITY_CORRUPT" in target["issues"]
        assert not marker_path.exists()

        blocked = activation_cli.activate(backup_root=tmp_path / "backups")

    assert blocked["status"] == "ACTIVE_AUTHORITY_REIMPORT_BLOCKED", blocked
    assert "CANONICAL_OPERATION_IDENTITY_CORRUPT" in blocked["issue_codes"]
    assert not marker_path.exists()
    assert hashlib.sha256(store.path.read_bytes()).hexdigest() == before_database


def test_missing_marker_recovery_restores_verified_active_generation(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    root = tmp_path / "state"
    _empty_legacy_state(root)
    _isolate_activation(monkeypatch, root)

    with storage.state_root_context(root, purpose="valid marker recovery fixture"):
        first = activation_cli.activate(backup_root=tmp_path / "backups")
        assert first["status"] == "ACTIVATED", first

        store = CanonicalExecutionStore(root / DATABASE_NAME)
        before = store.status()
        marker_path = root / activation_cli.ACTIVATION_MARKER_NAME
        marker_path.unlink()

        replay = activation_cli.activate(backup_root=tmp_path / "backups")

    assert replay["status"] == "IDEMPOTENT_MIGRATION_REPLAY", replay
    assert marker_path.is_file()
    after = CanonicalExecutionStore(root / DATABASE_NAME).status()
    assert after["ready"] is True
    assert after["generation"] == before["generation"]
    assert after["activation_manifest"] == before["activation_manifest"]


@pytest.mark.parametrize(
    ("late_state", "expected_status"),
    [
        ("tmux", "ABORTED_TMUX_BECAME_ACTIVE_BEFORE_ACTIVATION"),
        (
            "process",
            "ABORTED_RUNTIME_OR_WRITER_BECAME_ACTIVE_BEFORE_ACTIVATION",
        ),
        ("writer", "SOURCE_HASH_CONFLICT"),
    ],
)
def test_activation_rechecks_late_writer_tmux_and_process_before_commit(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    late_state: str,
    expected_status: str,
) -> None:
    root = tmp_path / "state"
    _empty_legacy_state(root)
    _isolate_activation(monkeypatch, root)
    appeared = {"value": False}

    original_import = CanonicalExecutionStore.import_snapshot

    def import_then_appear(self: CanonicalExecutionStore, *args, **kwargs):
        result = original_import(self, *args, **kwargs)
        appeared["value"] = True
        if late_state == "writer":
            daily = json.loads(
                (root / "daily_state.json").read_text(encoding="utf-8")
            )
            daily["late_writer_marker"] = True
            _write_json(root, "daily_state.json", daily)
        return result

    monkeypatch.setattr(CanonicalExecutionStore, "import_snapshot", import_then_appear)
    if late_state == "tmux":
        monkeypatch.setattr(
            activation_cli,
            "_tmux_active",
            lambda: appeared["value"],
        )
    elif late_state == "process":
        monkeypatch.setattr(
            activation_cli,
            "_runtime_processes",
            lambda: ["fixture late writer"] if appeared["value"] else [],
        )

    activate_calls: list[str] = []

    def forbidden_activate(self, *_args, **_kwargs):
        activate_calls.append(str(self.path))
        raise AssertionError("activation crossed the final offline/source fence")

    monkeypatch.setattr(CanonicalExecutionStore, "activate", forbidden_activate)

    with storage.state_root_context(root, purpose="late activation fence fixture"):
        result = activation_cli.activate(backup_root=tmp_path / "backups")

    assert result["status"] == expected_status
    assert activate_calls == []


def test_tmux_fence_ignores_unrelated_project_and_audit_panes(monkeypatch):
    from scripts import activate_canonical_execution_store as activation_cli
    root = str(activation_cli.ROOT)

    class RuntimeResult:
        returncode = 0
        stdout = (
            f"{root}\tnode\tnode codex\n"
            "/root/nse-trading-engine-r21-8-1-candidate\tnode\tnode audit\n"
            f"{root}\tpython3\tpython3 -m uvicorn app.api_server:app\n"
        )

    monkeypatch.setattr(activation_cli, "_run", lambda _cmd: RuntimeResult())
    assert activation_cli._tmux_active() is True

    class UnrelatedResult:
        returncode = 0
        stdout = (
            f"{root}\tnode\tnode codex\n"
            "/root/nse-trading-engine-r21-8-1-candidate\tnode\tnode audit\n"
            "/root/nse-highmax-predictor\tnode\tnode highmax\n"
        )

    monkeypatch.setattr(activation_cli, "_run", lambda _cmd: UnrelatedResult())
    assert activation_cli._tmux_active() is False
