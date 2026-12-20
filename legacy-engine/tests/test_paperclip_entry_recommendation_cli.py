from __future__ import annotations

# TEST-002: each collected case in this module explicitly receives only these
# validated child-command profiles; all other subprocess forms remain denied.
import pytest as _pytest_containment

pytestmark = _pytest_containment.mark.allow_subprocess('python')

import json
import subprocess
import sys
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
CLI = SCRIPTS_DIR / "paperclip_entry_recommendation_check_once.py"


def _run(*args: str) -> subprocess.CompletedProcess:
    cmd = [sys.executable, str(CLI), *args]
    return subprocess.run(cmd, capture_output=True, text=True, timeout=30)


class TestCLIBasic:
    def test_cli_runs_without_pythonpath(self):
        result = _run("--fixture")
        assert result.returncode == 0, f"stdout: {result.stdout}\nstderr: {result.stderr}"
        assert "CP12_PAPER_ENTRY_RECOMMENDATION" in result.stdout

    def test_cli_fixture_json(self):
        result = _run("--fixture", "--json")
        assert result.returncode == 0
        data = json.loads(result.stdout)
        assert data["version"] == "cp12-v1"
        assert "recommendation" in data
        assert "contract" in data
        assert "safety_tags" in data

    def test_cli_disabled_reports_noop(self):
        result = _run("--fixture", "--mode", "DISABLED")
        assert result.returncode == 0
        assert "DISABLED_NOOP" in result.stdout

    def test_cli_recommendation_only_reports_recommendation(self):
        result = _run("--fixture", "--mode", "RECOMMENDATION_ONLY")
        assert result.returncode == 0
        assert "RECOMMENDATION_READY_FOR_PYTHON_VETO" in result.stdout

    def test_cli_missing_cp11_decision(self):
        result = _run("--fixture", "--missing-cp11-decision")
        assert result.returncode == 0
        assert "INSUFFICIENT_PRECONDITIONS" in result.stdout

    def test_cli_missing_cp11_contract(self):
        result = _run("--fixture", "--missing-cp11-contract")
        assert result.returncode == 0
        assert "INSUFFICIENT_PRECONDITIONS" in result.stdout

    def test_cli_missing_cp11_safety_contract(self):
        result = _run("--fixture", "--missing-cp11-safety-contract")
        assert result.returncode == 0
        assert "INSUFFICIENT_PRECONDITIONS" in result.stdout

    def test_cli_cp11_not_approved(self):
        result = _run("--fixture", "--cp11-not-approved")
        assert result.returncode == 0
        assert "BLOCKED_BY_CP11" in result.stdout

    def test_cli_cp11_safety_blocked(self):
        result = _run("--fixture", "--cp11-safety-blocked")
        assert result.returncode == 0
        assert "BLOCKED_BY_CP11" in result.stdout

    def test_cli_missing_final30(self):
        result = _run("--fixture", "--missing-final30")
        assert result.returncode == 0
        assert "BLOCKED_BY_FINAL30" in result.stdout

    def test_cli_symbol_not_final30(self):
        result = _run("--fixture", "--symbol-not-final30")
        assert result.returncode == 0
        assert "BLOCKED_BY_FINAL30" in result.stdout

    def test_cli_missing_fact_packet(self):
        result = _run("--fixture", "--missing-fact-packet")
        assert result.returncode == 0
        assert "BLOCKED_BY_FACT_PACKET" in result.stdout

    def test_cli_fact_hash_mismatch(self):
        result = _run("--fixture", "--fact-hash-mismatch")
        assert result.returncode == 0
        assert "BLOCKED_BY_FACT_PACKET" in result.stdout

    def test_cli_missing_session(self):
        result = _run("--fixture", "--missing-session")
        assert result.returncode == 0
        assert "BLOCKED_BY_FACT_PACKET" in result.stdout

    def test_cli_missing_signed_verdict(self):
        result = _run("--fixture", "--missing-signed-verdict")
        assert result.returncode == 0
        assert "BLOCKED_BY_SIGNED_VERDICT" in result.stdout

    def test_cli_invalid_signed_verdict(self):
        result = _run("--fixture", "--invalid-signed-verdict")
        assert result.returncode == 0
        assert "BLOCKED_BY_SIGNED_VERDICT" in result.stdout

    def test_cli_authority_leak(self):
        result = _run("--fixture", "--inject-authority-leak")
        assert result.returncode == 0
        assert "BLOCKED_BY_SAFETY" in result.stdout or "INSUFFICIENT_PRECONDITIONS" in result.stdout

    def test_cli_order_execution_injection(self):
        result = _run("--fixture", "--inject-order-execution")
        assert result.returncode == 0
        assert "BLOCKED_BY_SAFETY" in result.stdout

    def test_cli_broker_path_injection(self):
        result = _run("--fixture", "--inject-broker-path")
        assert result.returncode == 0
        assert "BLOCKED_BY_SAFETY" in result.stdout

    def test_cli_runtime_config_mutation_injection(self):
        result = _run("--fixture", "--inject-runtime-config-mutation")
        assert result.returncode == 0
        assert "BLOCKED_BY_SAFETY" in result.stdout

    def test_cli_session_wiring_injection(self):
        result = _run("--fixture", "--inject-session-wiring")
        assert result.returncode == 0
        assert "BLOCKED_BY_SAFETY" in result.stdout

    def test_cli_never_calls_dhan(self):
        result = _run("--fixture", "--json")
        assert result.returncode == 0
        data = json.loads(result.stdout)
        assert "NO_DHAN_CALLS" in data["safety_tags"]

    def test_cli_safety_tags_present(self):
        result = _run("--fixture", "--json")
        data = json.loads(result.stdout)
        expected_tags = [
            "NO_RUNTIME_AUTHORITY",
            "NO_ORDER_EXECUTION",
            "NO_PAPER_ORDER_EXECUTION",
            "NO_LIVE_ORDER_EXECUTION",
            "NO_BROKER_CALL",
            "PYTHON_VETO_REQUIRED",
        ]
        for tag in expected_tags:
            assert tag in data["safety_tags"], f"missing tag: {tag}"
