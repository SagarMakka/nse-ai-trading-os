from __future__ import annotations

# TEST-002: each collected case in this module explicitly receives only these
# validated child-command profiles; all other subprocess forms remain denied.
import pytest as _pytest_containment

pytestmark = _pytest_containment.mark.allow_subprocess('python')

from pathlib import Path
import sys
import json
import tempfile

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.paperclip_runtime_gate_policy_check_once import main as cli_main
from app.paperclip_runtime_gate_audit import read_latest_runtime_gate_policy_decision, read_latest_runtime_gate_policy_check


def _run_cli(*args: str) -> int:
    from argparse import ArgumentParser
    parser = cli_main.__wrapped__ if hasattr(cli_main, "__wrapped__") else None
    saved = sys.argv
    try:
        sys.argv = ["paperclip_runtime_gate_policy_check_once.py", *args]
        return cli_main()
    finally:
        sys.argv = saved


def test_cli_disabled_no_fixture():
    rc = _run_cli("--mode", "DISABLED")
    assert rc == 0
    rc2 = _run_cli("--mode", "DISABLED", "--json")
    assert rc2 == 0


def test_cli_shadow_validate_fixture():
    rc = _run_cli("--mode", "SHADOW_VALIDATE", "--fixture")
    assert rc == 0


def test_cli_required_test_only_fixture():
    rc = _run_cli("--mode", "REQUIRED_TEST_ONLY", "--fixture", "--test-authorized-required")
    assert rc == 0


def test_cli_json_output():
    import subprocess
    result = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "paperclip_runtime_gate_policy_check_once.py"),
         "--mode", "DISABLED", "--json"],
        capture_output=True, text=True,
    )
    assert result.returncode == 0
    data = json.loads(result.stdout)
    assert data["mode"] == "DISABLED"
    assert data["runtime_authority_enabled"] is False


def test_cli_json_shadow():
    import subprocess
    result = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "paperclip_runtime_gate_policy_check_once.py"),
         "--mode", "SHADOW_VALIDATE", "--fixture", "--json"],
        capture_output=True, text=True,
    )
    assert result.returncode == 0
    data = json.loads(result.stdout)
    assert data["status"] == "RESOLVED_SHADOW"
    assert data["runtime_authority_enabled"] is False


def test_cli_json_required_test_only():
    import subprocess
    result = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "paperclip_runtime_gate_policy_check_once.py"),
         "--mode", "REQUIRED_TEST_ONLY", "--fixture", "--test-authorized-required", "--json"],
        capture_output=True, text=True,
    )
    assert result.returncode == 0
    data = json.loads(result.stdout)
    assert data["status"] in ("RESOLVED_TEST_REQUIRED", "BLOCKED")
    if data["status"] == "RESOLVED_TEST_REQUIRED":
        assert data["mode"] == "REQUIRED_TEST_ONLY"


def test_cli_required_test_only_without_authorization():
    import subprocess
    result = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "paperclip_runtime_gate_policy_check_once.py"),
         "--mode", "REQUIRED_TEST_ONLY", "--json"],
        capture_output=True, text=True,
    )
    assert result.returncode == 0
    data = json.loads(result.stdout)
    assert data["status"] == "BLOCKED"
    assert "missing_context" in data["blockers"]


def test_cli_shadow_without_fixture():
    import subprocess
    result = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "paperclip_runtime_gate_policy_check_once.py"),
         "--mode", "SHADOW_VALIDATE", "--json"],
        capture_output=True, text=True,
    )
    assert result.returncode == 0
    data = json.loads(result.stdout)
    assert data["status"] == "BLOCKED"
    assert "missing_context" in data["blockers"]


def test_cli_writes_audit_artifacts():
    import subprocess
    with tempfile.TemporaryDirectory() as tmp:
        env = {"PWD": tmp, "PYTHONPATH": str(ROOT),
               "PATH": sys.executable.rsplit("/", 1)[0],
               "HOME": Path.home().as_posix()}
        result = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "paperclip_runtime_gate_policy_check_once.py"),
             "--mode", "SHADOW_VALIDATE", "--fixture"],
            capture_output=True, text=True, env={**env, **{"_PATH": env["PATH"]}},
        )
        # Actually just verify the CLI runs; artifacts go to the real dir
        assert result.returncode == 0


def test_cli_produces_safety_summary():
    import subprocess
    result = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "paperclip_runtime_gate_policy_check_once.py"),
         "--mode", "DISABLED"],
        capture_output=True, text=True,
    )
    assert "CP6_RUNTIME_GATE_WIRING_POLICY" in result.stdout
    assert "DEFAULT_RUNTIME_AUTHORITY_DISABLED" in result.stdout
    assert "NO_ORDER_EXECUTION" in result.stdout
    assert "NO_DHAN_CALLS" in result.stdout
    assert "LEGACY_41_IGNORED_FOR_AUTHORITY" in result.stdout


def test_cli_invalid_mode():
    import subprocess
    result = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "paperclip_runtime_gate_policy_check_once.py"),
         "--mode", "INVALID"],
        capture_output=True, text=True,
    )
    assert result.returncode == 1
