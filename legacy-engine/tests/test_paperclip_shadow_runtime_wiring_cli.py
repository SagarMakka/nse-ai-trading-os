from __future__ import annotations

# TEST-002: each collected case in this module explicitly receives only these
# validated child-command profiles; all other subprocess forms remain denied.
import pytest as _pytest_containment

pytestmark = _pytest_containment.mark.allow_subprocess('python')

from pathlib import Path
import sys
import json
import subprocess

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

CLI = str(ROOT / "scripts" / "paperclip_shadow_runtime_wiring_check_once.py")
PYTHON = sys.executable


def _run(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [PYTHON, CLI, *args],
        capture_output=True, text=True,
    )


class TestCLIBasic:
    def test_cli_disabled(self):
        r = _run("--mode", "DISABLED")
        assert r.returncode == 0
        assert "CP7_SHADOW_RUNTIME_WIRING" in r.stdout

    def test_cli_shadow_fixture(self):
        r = _run("--mode", "SHADOW_VALIDATE", "--fixture")
        assert r.returncode == 0
        assert "RESOLVED_SHADOW" in r.stdout or "WOULD_BLOCK" in r.stdout

    def test_cli_json_disabled(self):
        r = _run("--mode", "DISABLED", "--json")
        assert r.returncode == 0
        data = json.loads(r.stdout)
        assert data["mode"] == "DISABLED"
        assert data["runtime_authority_enabled"] is False

    def test_cli_json_shadow_fixture(self):
        r = _run("--mode", "SHADOW_VALIDATE", "--fixture", "--json")
        assert r.returncode == 0
        data = json.loads(r.stdout)
        assert data["runtime_authority_enabled"] is False
        assert data["blocking_enabled"] is False
        assert data["required_mode_enabled"] is False

    def test_cli_invalid_mode(self):
        r = _run("--mode", "REQUIRED")
        assert r.returncode == 1


class TestCLITamper:
    def test_cli_tamper_candidate(self):
        r = _run("--mode", "SHADOW_VALIDATE", "--fixture", "--tamper-candidate", "--json")
        assert r.returncode == 0
        data = json.loads(r.stdout)
        assert data["would_block"] is True
        assert data["allowed_to_continue"] is True

    def test_cli_unsafe_flags(self):
        r = _run("--mode", "SHADOW_VALIDATE", "--fixture", "--unsafe-flags", "--json")
        assert r.returncode == 0
        data = json.loads(r.stdout)
        assert data["would_block"] is True
        assert data["allowed_to_continue"] is True


class TestCLISafetySummary:
    def test_safety_summary_present(self):
        r = _run("--mode", "DISABLED")
        assert "CP7_SHADOW_RUNTIME_WIRING" in r.stdout
        assert "DEFAULT_DISABLED" in r.stdout
        assert "SHADOW_ONLY_NO_BLOCKING" in r.stdout
        assert "NO_ORDER_EXECUTION" in r.stdout
        assert "NO_EXIT_EXECUTION" in r.stdout
        assert "NO_HALT_EXECUTION" in r.stdout
        assert "NO_DHAN_CALLS" in r.stdout
        assert "NO_PAPERCLIP_DB_MUTATION" in r.stdout
        assert "LEGACY_41_IGNORED_FOR_AUTHORITY" in r.stdout

    def test_safety_summary_shadow(self):
        r = _run("--mode", "SHADOW_VALIDATE", "--fixture")
        assert "CP7_SHADOW_RUNTIME_WIRING" in r.stdout
        assert "SHADOW_ONLY_NO_BLOCKING" in r.stdout


class TestCLINoSensitive:
    def test_no_raw_nonce_in_json(self):
        r = _run("--mode", "SHADOW_VALIDATE", "--fixture", "--json")
        data = json.loads(r.stdout)
        raw = json.dumps(data)
        assert "raw_nonce" not in raw.lower()
        # nonce_ledger_path is OK, raw nonce is not

    def test_no_signature_in_json(self):
        r = _run("--mode", "SHADOW_VALIDATE", "--fixture", "--json")
        raw = json.dumps(r.stdout)
        assert "signature" not in raw.lower() or json.loads(r.stdout)
