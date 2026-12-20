"""Production-shaped, offline maintenance boundary regressions."""
import sqlite3
import subprocess
import json
import pytest
from pathlib import Path

from app.canonical_execution_store import DATABASE_NAME
from scripts import activate_canonical_execution_store as cli
from tests.test_canonical_activation_recovery import _active_store_without_revision


@pytest.mark.parametrize('value', [True, False, '1', 1.0, None, -1, 0])
def test_execution_identity_rejects_noncanonical_revision(monkeypatch, tmp_path, value):
    from app.canonical_execution_store import execution_dependency_identity
    root, store = _active_store_without_revision(monkeypatch, tmp_path)
    with store.connection() as conn:
        conn.execute('INSERT INTO metadata VALUES (?, ?)', ('canonical_revision', json.dumps({'value': value})))
    assert execution_dependency_identity(root) is None


@pytest.mark.parametrize('value', [True, '1', 1.0, None, -1])
def test_revision_increment_rejects_corrupt_metadata(monkeypatch, tmp_path, value):
    from app.canonical_execution_store import CanonicalStoreError
    root, store = _active_store_without_revision(monkeypatch, tmp_path)
    with store.connection() as conn:
        conn.execute('INSERT INTO metadata VALUES (?, ?)', ('canonical_revision', json.dumps({'value': value})))
        with pytest.raises(CanonicalStoreError, match='REVISION'):
            store._revision(conn)


def test_maintenance_ignores_only_self_and_ancestors_not_other_maintenance(monkeypatch):
    own = cli.os.getpid()
    other = own + 100000
    def run(command):
        output = f'{own} 42\n42 1\n{other} 1' if command[-1] == 'pid=,ppid=' else (
            f'{own} python scripts/activate_canonical_execution_store.py\n'
            f'42 bash -c python scripts/activate_canonical_execution_store.py\n'
            f'{other} python {cli.ROOT}/scripts/activate_canonical_execution_store.py')
        return subprocess.CompletedProcess(command, 0, output, '')
    monkeypatch.setattr(cli, '_run', run)
    assert len(cli._runtime_processes()) == 1


def test_maintenance_does_not_hide_writer_when_arguments_mention_codex(monkeypatch):
    other = cli.os.getpid() + 100000
    def run(command):
        output = '' if command[-1] == 'pid=,ppid=' else f'{other} python {cli.ROOT}/scripts/paper_session_loop.py --log /tmp/codex.log'
        return subprocess.CompletedProcess(command, 0, output, '')
    monkeypatch.setattr(cli, '_run', run)
    assert len(cli._runtime_processes()) == 1


def test_maintenance_ignores_proven_unrelated_supervisor(monkeypatch):
    other = cli.os.getpid() + 100000
    monkeypatch.setattr(cli, '_run', lambda command: subprocess.CompletedProcess(
        command, 0, '' if command[-1] == 'pid=,ppid=' else f'{other} python supervisor.py', ''))
    original_resolve = Path.resolve
    def resolve(path, *args, **kwargs):
        if str(path) == f'/proc/{other}/cwd':
            return Path('/srv/unrelated-repository')
        return original_resolve(path, *args, **kwargs)
    monkeypatch.setattr(Path, 'resolve', resolve)
    assert cli._runtime_processes() == []


def test_cold_wal_legacy_revision_recovery(monkeypatch, tmp_path):
    root, store = _active_store_without_revision(monkeypatch, tmp_path)
    # A sqlite context manager commits, but does not close the connection.
    # Explicitly close all fixture writers, as on a quiescent production host.
    import gc
    gc.collect()
    conn = sqlite3.connect(store.path)
    assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    conn.close()
    assert not (root / f"{DATABASE_NAME}-wal").exists()
    before = cli._logical_store_fingerprint(store.path)
    result = cli.repair_missing_revision(backup_root=tmp_path / "backup")
    assert result["status"] == "REVISION_RECOVERED", result
    assert result["revision"] == 1
    assert cli._logical_store_fingerprint(store.path) == before


def test_revision_recovery_detects_wal_commit_after_backup(monkeypatch, tmp_path):
    root, store = _active_store_without_revision(monkeypatch, tmp_path)
    original_backup = cli._backup
    writer = sqlite3.connect(store.path)
    def changed_backup(*args, **kwargs):
        result = original_backup(*args, **kwargs)
        writer.execute("INSERT INTO metadata VALUES (?, ?)", ("other_writer", '{"changed":true}'))
        writer.commit()
        return result
    monkeypatch.setattr(cli, "_backup", changed_backup)
    try:
        result = cli.repair_missing_revision(backup_root=tmp_path / "backup")
        assert result["ok"] is False, result
        assert writer.execute("SELECT 1 FROM metadata WHERE key='canonical_revision'").fetchone() is None
    finally:
        writer.close()
