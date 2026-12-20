from pathlib import Path

# TEST-002: each collected case in this module explicitly receives only these
# validated child-command profiles; all other subprocess forms remain denied.
import pytest as _pytest_containment

pytestmark = _pytest_containment.mark.allow_subprocess('bash-syntax')
import subprocess


ROOT = Path(__file__).resolve().parent.parent
START = ROOT / "scripts" / "start_old_paperclip_ui.sh"
STATUS = ROOT / "scripts" / "paperclip_old_status.sh"


def test_old_paperclip_shell_scripts_parse():
    for script in (START, STATUS):
        result = subprocess.run(["bash", "-n", str(script)], capture_output=True, text=True)
        assert result.returncode == 0, result.stderr


def test_start_script_is_locked_to_verified_home_and_refuses_migrations():
    text = START.read_text()
    assert "OLD_HOME=/home/paperclip/.paperclip" in text
    assert "WRONG_HOME=/tmp/paperclip-dashboard-ui" in text
    assert "HEARTBEAT_SCHEDULER_ENABLED=false" in text
    assert "PAPERCLIP_MIGRATION_PROMPT=never" in text
    assert "PAPERCLIP_MIGRATION_AUTO_APPLY=false" in text
    assert "PAPERCLIP_DB_BACKUP_ENABLED=false" in text
    assert 'tar -czf "$backup"' in text
    assert 'mv "$WRONG_HOME" "$quarantine"' in text
    assert "rm -" not in text
    assert "nse-start" not in text
    assert "Dhan" not in text


def test_start_script_verifies_expected_issue_routes_and_avoids_duplicates():
    text = START.read_text()
    assert "/NSE/issues" in text
    assert "/NSE/issues/NSE-53" in text
    assert "ALREADY_RUNNING_NO_DUPLICATE" in text
    assert "systemd-run" in text
    assert '--uid="$PAPERCLIP_USER"' in text


def test_cli_wrapper_installer_has_required_commands_and_does_not_touch_start():
    installer = (ROOT / "scripts" / "install_cli_wrappers.sh").read_text()
    for command in ("start-paperclip", "paperclip-old-start", "paperclip-old-status"):
        assert f"/usr/local/bin/{command}" in installer
    assert "/usr/local/bin/start\n" not in installer


def test_documentation_names_correct_and_wrong_homes():
    text = (ROOT / "docs" / "OLD_PAPERCLIP_UI_STARTUP.md").read_text()
    assert "/home/paperclip/.paperclip" in text
    assert "/tmp/paperclip-dashboard-ui" in text
    assert "start-paperclip" in text
    assert "paperclip-old-status" in text
    assert "start paperclip" in text
    assert "intentionally not installed" in text
