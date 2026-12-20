import json

# TEST-002: each collected case in this module explicitly receives only these
# validated child-command profiles; all other subprocess forms remain denied.
import pytest as _pytest_containment

pytestmark = _pytest_containment.mark.allow_subprocess('python')
import subprocess
import sys
from pathlib import Path


SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "paperclip_execution_design_check_once.py"


def _run(*args: str) -> subprocess.CompletedProcess:
    cmd = [sys.executable, str(SCRIPT), *args]
    return subprocess.run(cmd, capture_output=True, text=True, timeout=30)


class TestCLIBasics:
    def test_cli_runs_without_pythonpath(self):
        env = {k: v for k, v in __import__("os").environ.items() if "PYTHONPATH" not in k.upper()}
        result = subprocess.run(
            [sys.executable, str(SCRIPT), "--fixture"],
            capture_output=True, text=True, timeout=30,
            env=env,
        )
        assert result.returncode == 0, f"stdout: {result.stdout}\nstderr: {result.stderr}"

    def test_cli_fixture_works(self):
        result = _run("--fixture")
        assert result.returncode == 0
        assert "CP11" in result.stdout
        assert "DESIGN_READY_FOR_HUMAN_REVIEW" in result.stdout or "DESIGN" in result.stdout

    def test_cli_json_valid(self):
        result = _run("--fixture", "--json")
        assert result.returncode == 0
        data = json.loads(result.stdout)
        assert "version" in data
        assert "decision" in data
        assert "authority_contract" in data
        assert "safety_contract" in data
        assert "safety_tags" in data
        safety_flags = (
            "runtime_authority_enabled", "paperclip_paper_execution_enabled",
            "production_required_enabled", "blocking_enabled",
            "required_mode_enabled", "enforcement_enabled",
            "automatic_promotion_enabled", "runtime_config_mutated",
            "session_loop_wired", "agent_bridge_modified", "broker_path_modified",
            "paperclip_can_execute_orders", "paperclip_can_execute_exits",
            "paperclip_can_execute_halts", "broker_path_reached", "order_executed",
            "exit_executed", "halt_executed", "order_execution_changed",
            "exit_execution_changed", "halt_execution_changed", "live_trading_enabled",
        )
        for artifact_name in ("decision", "authority_contract", "safety_contract"):
            for flag in safety_flags:
                assert data[artifact_name][flag] is False

    def test_cli_json_has_all_tags(self):
        result = _run("--fixture", "--json")
        data = json.loads(result.stdout)
        tags = data["safety_tags"]
        expected_tags = [
            "CP11_PAPER_EXECUTION_DESIGN_GATE",
            "DESIGN_ONLY",
            "NO_RUNTIME_AUTHORITY",
            "NO_PAPER_EXECUTION_ENABLED",
            "NO_REQUIRED_MODE",
            "NO_BLOCKING",
            "NO_ENFORCEMENT",
            "NO_AUTOMATIC_PROMOTION",
            "NO_RUNTIME_CONFIG_MUTATION",
            "NO_SESSION_LOOP_WIRING",
            "NO_AGENT_BRIDGE_CHANGE",
            "NO_BROKER_PATH_CHANGE",
            "NO_ORDER_EXECUTION",
            "NO_EXIT_EXECUTION",
            "NO_HALT_EXECUTION",
            "NO_DHAN_CALLS",
            "NO_PAPERCLIP_DB_MUTATION",
            "LEGACY_41_IGNORED_FOR_AUTHORITY",
        ]
        for tag in expected_tags:
            assert tag in tags, f"Missing tag: {tag}"


class TestCLIModes:
    def test_disabled_reports_noop(self):
        result = _run("--fixture", "--mode", "DISABLED")
        assert result.returncode == 0
        assert "DISABLED_NOOP" in result.stdout

    def test_design_only_reports_design_only(self):
        result = _run("--fixture", "--mode", "DESIGN_ONLY")
        assert result.returncode == 0
        assert "DESIGN" in result.stdout.upper()


class TestCLIEvidenceScenarios:
    def test_missing_cp10_decision(self):
        result = _run("--fixture", "--missing-cp10-decision")
        assert result.returncode == 0
        assert "INSUFFICIENT_PRECONDITIONS" in result.stdout

    def test_missing_cp10_dossier(self):
        result = _run("--fixture", "--missing-cp10-dossier")
        assert result.returncode == 0
        assert "INSUFFICIENT_PRECONDITIONS" in result.stdout

    def test_cp10_not_ready(self):
        result = _run("--fixture", "--cp10-not-ready")
        assert result.returncode == 0
        assert "INSUFFICIENT_PRECONDITIONS" in result.stdout

    def test_cp10_safety_blocked(self):
        result = _run("--fixture", "--cp10-safety-blocked")
        assert result.returncode == 0
        assert "BLOCKED_BY_SAFETY" in result.stdout

    def test_inject_authority_leak(self):
        result = _run("--fixture", "--inject-authority-leak")
        assert result.returncode == 0
        assert "BLOCKED_BY_SAFETY" in result.stdout

    def test_inject_runtime_config_mutation(self):
        result = _run("--fixture", "--inject-runtime-config-mutation")
        assert result.returncode == 0
        assert "BLOCKED_BY_SAFETY" in result.stdout

    def test_inject_session_wiring(self):
        result = _run("--fixture", "--inject-session-wiring")
        assert result.returncode == 0
        assert "BLOCKED_BY_SAFETY" in result.stdout


class TestCLIHumanApproval:
    def test_human_approve(self):
        result = _run("--fixture", "--fixture-human-approve")
        assert result.returncode == 0
        assert "APPROVED_FOR_CP12_DESIGN_ONLY" in result.stdout

    def test_human_reject(self):
        result = _run("--fixture", "--fixture-human-reject")
        assert result.returncode == 0
        assert "HUMAN_REJECTED" in result.stdout


class TestCLIJsonScenarios:
    def test_json_disabled(self):
        result = _run("--fixture", "--json", "--mode", "DISABLED")
        data = json.loads(result.stdout)
        assert data["decision"]["status"] == "DISABLED_NOOP"
        assert data["decision"]["runtime_authority_enabled"] is False
        assert data["decision"]["paperclip_paper_execution_enabled"] is False

    def test_json_design_ready(self):
        result = _run("--fixture", "--json")
        data = json.loads(result.stdout)
        assert data["decision"]["design_ready"] is True
        assert data["decision"]["status"] == "DESIGN_READY_FOR_HUMAN_REVIEW"
        assert data["decision"]["runtime_authority_enabled"] is False
        assert data["decision"]["paperclip_paper_execution_enabled"] is False

    def test_json_human_approve(self):
        result = _run("--fixture", "--json", "--fixture-human-approve")
        data = json.loads(result.stdout)
        assert data["decision"]["status"] == "HUMAN_APPROVED_FOR_CP12_DESIGN_ONLY"
        assert data["decision"]["approved_for_cp12_design_only"] is True
        assert data["decision"]["runtime_authority_enabled"] is False
        assert data["decision"]["paperclip_paper_execution_enabled"] is False

    def test_json_human_reject(self):
        result = _run("--fixture", "--json", "--fixture-human-reject")
        data = json.loads(result.stdout)
        assert data["decision"]["status"] == "HUMAN_REJECTED"
        assert data["decision"]["approved_for_cp12_design_only"] is False
        assert data["decision"]["runtime_authority_enabled"] is False

    def test_json_safety_tags_all_present(self):
        result = _run("--fixture", "--json")
        data = json.loads(result.stdout)
        assert "AUTHORITY_CONTRACT_ONLY" in data["safety_tags"]
        assert "SAFETY_CONTRACT_ONLY" in data["safety_tags"]
