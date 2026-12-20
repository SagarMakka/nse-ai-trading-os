from __future__ import annotations

# TEST-002: each collected case in this module explicitly receives only these
# validated child-command profiles; all other subprocess forms remain denied.
import pytest as _pytest_containment

pytestmark = _pytest_containment.mark.allow_subprocess('python')

import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

CLI_PATH = "scripts/paperclip_paper_execution_rehearsal_check_once.py"


class TestCLIFixture:
    def test_cli_requires_explicit_fixture(self):
        result = subprocess.run(
            [sys.executable, CLI_PATH],
            capture_output=True, text=True, cwd=Path(__file__).resolve().parent.parent,
        )
        assert result.returncode != 0


        assert "--fixture is required" in result.stderr

    def test_cli_fixture_returns_zero(self):
        result = subprocess.run(
            [sys.executable, CLI_PATH, "--fixture"],
            capture_output=True, text=True, cwd=Path(__file__).resolve().parent.parent,
        )
        assert result.returncode == 0, f"stdout: {result.stdout}\nstderr: {result.stderr}"

    def test_cli_fixture_contains_ready_status(self):
        result = subprocess.run(
            [sys.executable, CLI_PATH, "--fixture"],
            capture_output=True, text=True, cwd=Path(__file__).resolve().parent.parent,
        )
        assert "REHEARSAL_READY_FOR_CP18_DISABLED_DESIGN_ONLY" in result.stdout

    def test_cli_json_output(self):
        result = subprocess.run(
            [sys.executable, CLI_PATH, "--fixture", "--json"],
            capture_output=True, text=True, cwd=Path(__file__).resolve().parent.parent,
        )
        assert result.returncode == 0
        assert '"contract_status"' in result.stdout
        assert '"harness_result"' in result.stdout

    def test_cli_json_parsable(self):
        import json
        result = subprocess.run(
            [sys.executable, CLI_PATH, "--fixture", "--json"],
            capture_output=True, text=True, cwd=Path(__file__).resolve().parent.parent,
        )
        parsed = json.loads(result.stdout)
        assert parsed["checkpoint"] == "CP17"
        assert parsed["mode"] == "FIXTURE_ONLY_REHEARSAL"


class TestCLIAdversarial:
    def test_missing_cp15_package_blocks(self):
        result = subprocess.run(
            [sys.executable, CLI_PATH, "--fixture", "--missing-cp15-package"],
            capture_output=True, text=True, cwd=Path(__file__).resolve().parent.parent,
        )
        assert result.returncode != 0
        assert "missing_cp15_package" in result.stdout

    def test_inject_unsafe_cp16_blocks(self):
        result = subprocess.run(
            [sys.executable, CLI_PATH, "--fixture", "--inject-unsafe-cp16"],
            capture_output=True, text=True, cwd=Path(__file__).resolve().parent.parent,
        )
        assert result.returncode != 0
        assert "BLOCKED" in result.stdout

    def test_inject_runtime_authority_blocks(self):
        result = subprocess.run(
            [sys.executable, CLI_PATH, "--fixture", "--inject-runtime-authority"],
            capture_output=True, text=True, cwd=Path(__file__).resolve().parent.parent,
        )
        assert result.returncode != 0

    def test_inject_broker_payload_blocks(self):
        result = subprocess.run(
            [sys.executable, CLI_PATH, "--fixture", "--inject-broker-payload"],
            capture_output=True, text=True, cwd=Path(__file__).resolve().parent.parent,
        )
        assert result.returncode != 0
        assert "BLOCKED" in result.stdout

    def test_inject_order_ticket_blocks(self):
        result = subprocess.run(
            [sys.executable, CLI_PATH, "--fixture", "--inject-order-ticket"],
            capture_output=True, text=True, cwd=Path(__file__).resolve().parent.parent,
        )
        assert result.returncode != 0

    def test_missing_cp16_preview_blocks(self):
        result = subprocess.run(
            [sys.executable, CLI_PATH, "--fixture", "--missing-cp16-preview"],
            capture_output=True, text=True, cwd=Path(__file__).resolve().parent.parent,
        )
        assert result.returncode != 0

    def test_missing_cp15_audit_blocks(self):
        result = subprocess.run(
            [sys.executable, CLI_PATH, "--fixture", "--missing-cp15-audit"],
            capture_output=True, text=True, cwd=Path(__file__).resolve().parent.parent,
        )
        assert result.returncode != 0

    def test_final30_mismatch_blocks(self):
        result = subprocess.run(
            [sys.executable, CLI_PATH, "--fixture", "--final30-mismatch"],
            capture_output=True, text=True, cwd=Path(__file__).resolve().parent.parent,
        )
        assert result.returncode != 0

    def test_session_mismatch_blocks(self):
        result = subprocess.run(
            [sys.executable, CLI_PATH, "--fixture", "--session-mismatch"],
            capture_output=True, text=True, cwd=Path(__file__).resolve().parent.parent,
        )
        assert result.returncode != 0
