from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from unittest.mock import patch, MagicMock, mock_open

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import storage
import app.autofix_engine as autofix_engine
from app.autofix_engine import (
    PlaybookResult,
    fix_pythonpath,
    check_venv,
    check_dependency,
    check_tmux_installed,
    check_disk_space,
    check_inodes,
    clear_stale_provider_cooldown,
    clear_stale_session_lock,
    stop_stale_duplicate_session,
    check_and_fix_data_dirs,
    rebuild_corrupt_json,
    check_timezone,
    clear_stale_agent_bridge_blocked,
    run_playbook,
    run_all_playbooks,
    summary,
    ALL_PLAYBOOKS,
    _read_json,
    _write_json,
    _audit_write,
    archive_stale_war_room_preopen_state,
    neutralize_paper_auto_approval_stopped,
    clear_stale_auth_failure,
)


@pytest.fixture(autouse=True)
def _isolated_autofix_state(monkeypatch, tmp_path):
    """Keep every autofix read/write and project-root repair inside tmp_path."""
    state_root = tmp_path / "state"
    project_root = tmp_path / "project"
    venv_python = project_root / "venv" / "bin" / "python"
    venv_python.parent.mkdir(parents=True)
    venv_python.touch()
    monkeypatch.setattr(autofix_engine, "ROOT", project_root)
    monkeypatch.setenv("PYTHONPATH", os.environ.get("PYTHONPATH", ""))
    original_sys_path = list(sys.path)

    with storage.state_root_context(state_root, purpose="autofix test"):
        try:
            yield {"state_root": state_root, "project_root": project_root}
        finally:
            sys.path[:] = original_sys_path


class TestPlaybookResult:
    def test_default_status(self):
        r = PlaybookResult("TEST")
        assert r.playbook_id == "TEST"
        assert r.status == "SKIPPED"

    def test_to_dict(self):
        r = PlaybookResult("TEST", "OK", "all good", {"key": "val"})
        d = r.to_dict()
        assert d["playbook_id"] == "TEST"
        assert d["status"] == "OK"
        assert d["message"] == "all good"
        assert d["details"] == {"key": "val"}
        assert "timestamp" in d


class TestFixPythonpath:
    def test_fix_pythonpath(self):
        result = fix_pythonpath()
        assert result.status in ("OK", "REPAIRED")
        assert str(autofix_engine.ROOT) in os.environ.get("PYTHONPATH", "")


class TestCheckVenv:
    def test_check_venv_exists(self):
        result = check_venv()
        assert result.status == "OK"

    def test_check_venv_missing(self):
        venv_python = ROOT / "venv/bin/python"
        with patch.object(Path, "exists") as mock_exists:
            mock_exists.return_value = False
            result = check_venv()
            assert result.status == "REPAIR_NEEDED"


class TestCheckDependency:
    def test_check_importable(self):
        result = check_dependency("json")
        assert result.status == "OK"

    def test_check_not_importable(self):
        result = check_dependency("nonexistent_module_xyz")
        assert result.status == "REPAIR_NEEDED"


class TestCheckTmux:
    def test_check_tmux(self):
        result = check_tmux_installed()
        assert result.status in ("OK", "REPAIR_NEEDED")


class TestCheckDisk:
    def test_check_disk_ok(self):
        result = check_disk_space(min_gb=0.001)
        assert result.status == "OK"


class TestCheckInodes:
    def test_check_inodes(self):
        result = check_inodes()
        assert result.status in ("OK", "FAILED", "BLOCKER")


class TestClearStaleCooldown:
    def test_no_cooldown(self):
        with patch("app.autofix_engine._read_json") as mock_read:
            mock_read.return_value = {}
            result = clear_stale_provider_cooldown()
            assert result.status == "OK"

    def test_expired_cooldown_cleared(self):
        from datetime import datetime, timezone, timedelta
        past = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
        with patch("app.autofix_engine._read_json") as mock_read, \
             patch("app.autofix_engine._write_json") as mock_write:
            mock_read.return_value = {"cooldown_active": True, "cooldown_until": past}
            result = clear_stale_provider_cooldown()
            assert result.status == "REPAIRED"
            assert mock_write.call_count >= 1

    def test_active_cooldown_preserved(self):
        from datetime import datetime, timezone, timedelta
        future = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
        with patch("app.autofix_engine._read_json") as mock_read, \
             patch("app.autofix_engine._write_json") as mock_write:
            mock_read.return_value = {"cooldown_active": True, "cooldown_until": future}
            result = clear_stale_provider_cooldown()
            assert result.status == "OK"


class TestClearStaleLock:
    def test_no_lock_file(self):
        with patch("pathlib.Path.exists") as mock_exists:
            mock_exists.return_value = False
            result = clear_stale_session_lock()
            assert result.status == "OK"

    def test_stale_lock_removed(self):
        with patch("pathlib.Path.exists") as mock_exists, \
             patch("pathlib.Path.read_text", return_value='{"pid": 999999}'), \
             patch("builtins.open", mock_open()) as mock_file, \
             patch("pathlib.Path.unlink") as mock_unlink, \
             patch("fcntl.flock") as mock_flock, \
             patch("app.autofix_engine.os.kill", side_effect=ProcessLookupError), \
             patch("app.autofix_engine._read_json", return_value=[]):
            mock_exists.side_effect = [True, True]
            mock_flock.return_value = None
            result = clear_stale_session_lock()
            assert result.status == "REPAIRED"

    def test_active_pid_lock_not_removed_or_truncated(self, monkeypatch, tmp_path):
        import os

        data = storage.get_state_root()
        data.mkdir(parents=True, exist_ok=True)
        lock = data / "paper_session.lock"
        original = '{"pid": %d}' % os.getpid()
        lock.write_text(original)
        monkeypatch.setattr(autofix_engine, "_read_json", lambda name: [])

        result = autofix_engine.clear_stale_session_lock()

        assert result.status == "OK"
        assert lock.read_text() == original


class TestStopStaleDuplicate:
    def test_no_sessions(self):
        with patch("app.autofix_engine._run") as mock_run, \
             patch("app.autofix_engine._read_json") as mock_read:
            mock_run.return_value = {"returncode": 1, "stdout": "", "stderr": ""}
            mock_read.return_value = []
            result = stop_stale_duplicate_session()
            assert result.status == "OK"

    def test_single_session_ok(self):
        with patch("app.autofix_engine._run") as mock_run, \
             patch("app.autofix_engine._read_json") as mock_read:
            mock_run.return_value = {"returncode": 0, "stdout": "nse-paper-session: 1 windows\n", "stderr": ""}
            mock_read.return_value = []
            result = stop_stale_duplicate_session()
            assert result.status == "OK"


class TestCheckDataDirs:
    def test_all_exist(self):
        with patch("pathlib.Path.exists") as mock_exists:
            mock_exists.return_value = True
            result = check_and_fix_data_dirs()
            assert result.status == "OK"

    def test_missing_dirs_created(self):
        with patch("pathlib.Path.exists") as mock_exists, \
             patch("pathlib.Path.mkdir") as mock_mkdir:
            mock_exists.return_value = False
            result = check_and_fix_data_dirs()
            assert result.status == "REPAIRED"


class TestRebuildCorruptJSON:
    def test_valid_json(self):
        with patch("pathlib.Path.exists") as mock_exists, \
             patch("pathlib.Path.read_text") as mock_read:
            mock_exists.return_value = True
            mock_read.return_value = '{"key": "value"}'
            result = rebuild_corrupt_json("test.json")
            assert result.status == "OK"

    def test_corrupt_with_backup(self):
        with patch("pathlib.Path.exists") as mock_exists, \
             patch("pathlib.Path.read_text") as mock_read, \
             patch("pathlib.Path.write_text") as mock_write, \
             patch("pathlib.Path.with_suffix") as mock_suffix:
            mock_exists.return_value = True
            mock_read.side_effect = [
                json.JSONDecodeError("corrupt", "", 0),
                '{"backup": "data"}',
            ]
            mock_suffix.return_value.exists.return_value = True
            result = rebuild_corrupt_json("test.json")
            assert result.status in ("REPAIRED", "OK")

    def test_corrupt_no_backup_critical(self):
        with patch("pathlib.Path.exists") as mock_exists, \
             patch("pathlib.Path.read_text") as mock_read, \
             patch("pathlib.Path.with_suffix") as mock_suffix:
            mock_exists.return_value = True
            mock_read.side_effect = [
                json.JSONDecodeError("corrupt", "", 0),
            ]
            mock_suffix.return_value.exists.return_value = False
            result = rebuild_corrupt_json("positions.json")
            assert result.status == "BLOCKER"


class TestCheckTimezone:
    def test_check_timezone(self):
        result = check_timezone()
        assert result.status in ("OK", "WARNING")


class TestRunPlaybook:
    def test_run_known_playbook(self):
        result = run_playbook("CHECK_VENV")
        assert result.playbook_id == "CHECK_VENV"
        assert result.status in ("OK", "REPAIRED", "REPAIR_NEEDED")

    def test_run_unknown_playbook(self):
        result = run_playbook("UNKNOWN_PLAYBOOK")
        assert result.status == "UNKNOWN"

    def test_dry_run(self):
        result = run_playbook("FIX_PYTHONPATH")
        assert result.status == "DRY_RUN_WOULD_REPAIR"
        assert "DRY RUN" in result.message

    @pytest.mark.parametrize(
        "playbook_id",
        sorted(autofix_engine.DRY_RUN_MUTATING_PLAYBOOKS),
    )
    def test_dry_run_does_not_execute_mutating_playbook(self, monkeypatch, playbook_id):
        def forbidden():
            raise AssertionError(f"dry-run executed mutating playbook {playbook_id}")

        monkeypatch.setitem(autofix_engine.ALL_PLAYBOOKS, playbook_id, forbidden)
        result = run_playbook(playbook_id, dry_run=True)

        assert result.status == "DRY_RUN_WOULD_REPAIR"


class TestRunAllPlaybooks:
    def test_explicit_apply_runs_only_against_isolated_state(self, _isolated_autofix_state):
        results = run_all_playbooks(dry_run=False, playbook_ids=["CHECK_DATA_DIRS"])

        assert len(results) == 1
        assert isinstance(results[0], PlaybookResult)
        assert results[0].status == "REPAIRED"
        assert storage.get_state_root() == _isolated_autofix_state["state_root"]
        assert storage.get_state_root().is_dir()
        assert (_isolated_autofix_state["project_root"] / "logs").is_dir()
        assert (_isolated_autofix_state["project_root"] / "reports").is_dir()

    def test_dry_run_all(self):
        results = run_all_playbooks(dry_run=True)
        assert len(results) > 0
        assert not any(r.status == "FAILED" for r in results)

    def test_default_run_all_does_not_create_state(self, _isolated_autofix_state):
        state_root = _isolated_autofix_state["state_root"]
        before = sorted(path.relative_to(state_root) for path in state_root.rglob("*"))

        results = run_all_playbooks()

        assert len(results) > 0
        after = sorted(path.relative_to(state_root) for path in state_root.rglob("*"))
        assert after == before
        assert all(
            result.status == "DRY_RUN_WOULD_REPAIR"
            for result in results
            if result.playbook_id in autofix_engine.DRY_RUN_MUTATING_PLAYBOOKS
        )

    def test_specific_playbooks(self):
        results = run_all_playbooks(playbook_ids=["CHECK_VENV", "CHECK_TMUX", "CHECK_DISK"])
        assert len(results) == 3
        assert results[0].playbook_id == "CHECK_VENV"

    def test_summary_ok(self):
        results = run_all_playbooks(dry_run=True)
        s = summary(results)
        assert "OK" in s
        assert "BLOCKER" in s
        assert "FAILED" in s
        assert sum(s.values()) == len(results)

    def test_all_playbooks_defined(self):
        assert "CHECK_VENV" in ALL_PLAYBOOKS
        assert "CHECK_TMUX" in ALL_PLAYBOOKS
        assert "CHECK_DISK" in ALL_PLAYBOOKS
        assert "FIX_PYTHONPATH" in ALL_PLAYBOOKS
        assert "CLEAR_STALE_COOLDOWN" in ALL_PLAYBOOKS
        assert "ARCHIVE_PREV_DAY" in ALL_PLAYBOOKS
        assert "STOP_STALE_DUPLICATE" in ALL_PLAYBOOKS
        assert "CLEAR_AGENT_BRIDGE" in ALL_PLAYBOOKS
        assert "NEUTRALIZE_AUTO_APPROVAL" in ALL_PLAYBOOKS


class TestNoSecrets:
    def test_no_secrets_in_playbook_results(self):
        results = run_all_playbooks(dry_run=True)
        for r in results:
            d = r.to_dict()
            text = json.dumps(d)
            assert "DHAN_ACCESS_TOKEN" not in text
            assert "DHAN_CLIENT_ID" not in text

    def test_no_secrets_in_writes(self):
        write_calls = []

        def track_write(path, data):
            write_calls.append((path, data))

        with patch("app.autofix_engine._write_json") as mock_write:
            mock_write.side_effect = track_write
            fix_pythonpath()
            for path, data in write_calls:
                text = json.dumps(data) if isinstance(data, (dict, list)) else str(data)
                assert "DHAN_ACCESS_TOKEN" not in text
                assert "DHAN_CLIENT_ID" not in text


class TestAuditWrite:
    def test_audit_write(self):
        with patch("app.autofix_engine._read_json") as mock_read, \
             patch("app.autofix_engine._write_json") as mock_write:
            mock_read.return_value = []
            _audit_write("TEST_ACTION", "test detail")
            mock_write.assert_called_once()
            args, _ = mock_write.call_args
            assert args[0] == "auto_healer_audit.json"
            audit_list = args[1]
            assert len(audit_list) == 1
            assert audit_list[0]["action"] == "TEST_ACTION"


class TestPreviousDayArchive:
    def test_archive_preserves_active_positions(self):
        with patch("app.autofix_engine._read_json") as mock_read, \
             patch("app.autofix_engine.shutil.copy2") as mock_copy, \
             patch("pathlib.Path.mkdir") as mock_mkdir:
            mock_read.return_value = [{"symbol": "RELIANCE", "status": "OPEN", "mode": "PAPER"}]
            from app.autofix_engine import archive_previous_day_runtime
            result = archive_previous_day_runtime()
            assert result.status in ("OK", "REPAIRED")


class TestClearAgentBridgeListShape:
    def test_list_shape_no_exception(self):
        with patch("app.autofix_engine._read_json") as mock_read, \
             patch("app.autofix_engine._write_json") as mock_write:
            mock_read.return_value = [{"status": "BLOCKED"}, {"status": "RUNNING"}]
            result = clear_stale_agent_bridge_blocked()
            assert result.status != "FAILED"
            assert result.status in ("OK", "REPAIRED", "DRY_RUN_WOULD_REPAIR")

    def test_list_shape_repairs_blocked(self):
        with patch("app.autofix_engine._read_json") as mock_read, \
             patch("app.autofix_engine._write_json") as mock_write:
            mock_read.return_value = [{"status": "BLOCKED"}, {"status": "ERROR"}]
            result = clear_stale_agent_bridge_blocked()
            assert result.status == "REPAIRED"
            assert mock_write.called

    def test_dict_shape_still_works(self):
        with patch("app.autofix_engine._read_json") as mock_read, \
             patch("app.autofix_engine._write_json") as mock_write:
            mock_read.return_value = {"agents": [{"status": "BLOCKED"}]}
            result = clear_stale_agent_bridge_blocked()
            assert result.status == "REPAIRED"
            assert mock_write.called

    def test_none_shape_ok(self):
        with patch("app.autofix_engine._read_json") as mock_read:
            mock_read.return_value = None
            result = clear_stale_agent_bridge_blocked()
            assert result.status == "OK"

    def test_list_shape_dry_run_all_playbooks_zero_failed(self):
        with patch("app.autofix_engine._read_json") as mock_read:
            def side_effect(path):
                if path == "war_room_agent_registry.json":
                    return [{"status": "BLOCKED"}, {"status": "RUNNING"}]
                return {}
            mock_read.side_effect = side_effect
            results = run_all_playbooks(dry_run=True)
            failed = [r for r in results if r.status == "FAILED"]
            assert len(failed) == 0, f"Expected 0 failed, got {len(failed)}: {[r.message for r in failed]}"


class TestMorningAutofixCliSafety:
    def test_no_flags_defaults_to_dry_run(self, monkeypatch, capsys):
        from scripts import morning_autofix

        run = MagicMock(return_value=[])
        monkeypatch.setattr(morning_autofix, "run_all_playbooks", run)

        assert morning_autofix.main(["--json"]) == 0

        run.assert_called_once_with(dry_run=True, playbook_ids=None)
        output = json.loads(capsys.readouterr().out)
        assert output["dry_run"] is True
        assert output["applied"] is False

    def test_apply_is_explicit_and_uses_isolated_state(self, capsys, _isolated_autofix_state):
        from scripts import morning_autofix

        assert morning_autofix.main([
            "--apply",
            "--playbook",
            "CHECK_DATA_DIRS",
            "--json",
        ]) == 0

        output = json.loads(capsys.readouterr().out)
        assert output["dry_run"] is False
        assert output["applied"] is True
        assert storage.get_state_root() == _isolated_autofix_state["state_root"]
        assert storage.get_state_root().is_dir()
        assert (_isolated_autofix_state["project_root"] / "logs").is_dir()
        assert (_isolated_autofix_state["project_root"] / "reports").is_dir()

    def test_dry_run_and_apply_are_mutually_exclusive(self, monkeypatch):
        from scripts import morning_autofix

        run = MagicMock(return_value=[])
        monkeypatch.setattr(morning_autofix, "run_all_playbooks", run)

        with pytest.raises(SystemExit) as exc:
            morning_autofix.main(["--dry-run", "--apply"])

        assert exc.value.code == 2
        run.assert_not_called()


class TestMalformedRuntimeShapes:
    @pytest.mark.parametrize("payload", [[], None, "bad-shape", {"unexpected": {"nested": True}}])
    def test_war_room_archive_handles_unexpected_json_shapes(self, payload):
        with patch("app.autofix_engine._read_json", return_value=payload), \
             patch("app.autofix_engine._write_json") as mock_write:
            result = archive_stale_war_room_preopen_state()
        assert result.status != "FAILED"
        mock_write.assert_not_called()

    @pytest.mark.parametrize("payload", [[], None, "bad-shape", {"status": "RUNNING"}])
    def test_auto_approval_neutralize_handles_unexpected_json_shapes(self, payload):
        with patch("app.autofix_engine._read_json", return_value=payload), \
             patch("app.autofix_engine._write_json") as mock_write:
            result = neutralize_paper_auto_approval_stopped()
        assert result.status != "FAILED"
        mock_write.assert_not_called()

    @pytest.mark.parametrize("payload", [[], None, "bad-shape", {"provider_readiness_state": "OK"}])
    def test_clear_stale_auth_handles_unexpected_json_shapes(self, payload):
        with patch("app.autofix_engine._read_json", return_value=payload):
            result = clear_stale_auth_failure()
        assert result.status != "FAILED"


class TestMorningCleanHelp:
    def test_no_flags_defaults_to_dry_run(self, monkeypatch):
        from scripts import morning_clean

        cleanup = MagicMock(return_value={"status": "DRY_RUN"})
        monkeypatch.setattr(morning_clean, "phase2_previous_day_cleanup", cleanup)

        assert morning_clean.main([]) == 0

        cleanup.assert_called_once_with(dry_run=True)

    def test_apply_is_explicit(self, monkeypatch):
        from scripts import morning_clean

        cleanup = MagicMock(return_value={"status": "APPLIED"})
        monkeypatch.setattr(morning_clean, "phase2_previous_day_cleanup", cleanup)

        assert morning_clean.main(["--apply"]) == 0

        cleanup.assert_called_once_with(dry_run=False)

    def test_dry_run_and_apply_are_mutually_exclusive(self, monkeypatch):
        from scripts import morning_clean

        cleanup = MagicMock(return_value={})
        monkeypatch.setattr(morning_clean, "phase2_previous_day_cleanup", cleanup)

        with pytest.raises(SystemExit) as exc:
            morning_clean.main(["--dry-run", "--apply"])

        assert exc.value.code == 2
        cleanup.assert_not_called()

    def test_help_is_side_effect_free(self):
        import io
        from scripts.morning_clean import main
        with patch("sys.stdout", new_callable=io.StringIO) as mock_stdout, \
             patch("scripts.morning_start_now.phase2_previous_day_cleanup") as mock_cleanup, \
             pytest.raises(SystemExit) as exc:
            main(["--help"])
        assert exc.value.code == 0
        assert "usage:" in mock_stdout.getvalue().lower()
        assert "morning" in mock_stdout.getvalue().lower()
        mock_cleanup.assert_not_called()

    def test_help_contains_expected_flags(self):
        import io
        from scripts.morning_clean import main
        with patch("sys.stdout", new_callable=io.StringIO) as mock_stdout, \
             pytest.raises(SystemExit) as exc:
            main(["--help"])
        output = mock_stdout.getvalue()
        assert "--dry-run" in output
        assert "--apply" in output
