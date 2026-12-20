import json

# TEST-002: each collected case in this module explicitly receives only these
# validated child-command profiles; all other subprocess forms remain denied.
import pytest as _pytest_containment

pytestmark = _pytest_containment.mark.allow_subprocess('python')
import subprocess
import sys
from pathlib import Path


SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "paperclip_human_review_check_once.py"


def _run(*args):
    result = subprocess.run(
        [sys.executable, str(SCRIPT)] + list(args),
        capture_output=True, text=True, timeout=30,
        cwd=Path(__file__).resolve().parent.parent,
    )
    return result


def test_cli_runs_without_pythonpath():
    result = _run("--fixture")
    assert result.returncode == 0


def test_cli_fixture_works():
    result = _run("--fixture")
    assert result.returncode == 0
    output = result.stdout
    assert "CP10_HUMAN_REVIEW_PROMOTION_GATE" in output


def test_cli_fixture_json_valid():
    result = _run("--fixture", "--json")
    assert result.returncode == 0
    payload = json.loads(result.stdout)
    assert "decision" in payload
    assert "dossier" in payload
    assert "safety_tags" in payload


def test_cli_disabled_reports_noop():
    result = _run("--fixture", "--mode", "DISABLED")
    assert result.returncode == 0
    assert "DISABLED_NOOP" in result.stdout or "DISABLED" in result.stdout


def test_cli_review_only_reports_review_only():
    result = _run("--fixture", "--mode", "REVIEW_ONLY")
    assert result.returncode == 0
    assert "REVIEW_READY" in result.stdout


def test_cli_missing_cp8_insufficient():
    result = _run("--fixture", "--missing-cp8")
    assert result.returncode == 0
    assert "INSUFFICIENT_EVIDENCE" in result.stdout


def test_cli_missing_cp9_insufficient():
    result = _run("--fixture", "--missing-cp9")
    assert result.returncode == 0
    assert "INSUFFICIENT_EVIDENCE" in result.stdout


def test_cli_cp8_not_eligible():
    result = _run("--fixture", "--cp8-not-eligible")
    assert result.returncode == 0
    assert "BLOCKED_BY_SAFETY" in result.stdout


def test_cli_cp9_safety_violation():
    result = _run("--fixture", "--cp9-safety-violation")
    assert result.returncode == 0
    assert "BLOCKED_BY_SAFETY" in result.stdout


def test_cli_cp9_execution_leak():
    result = _run("--fixture", "--cp9-execution-leak")
    assert result.returncode == 0
    assert "BLOCKED_BY_SAFETY" in result.stdout


def test_cli_low_sample():
    result = _run("--fixture", "--low-sample")
    assert result.returncode == 0
    assert "INSUFFICIENT_EVIDENCE" in result.stdout


def test_cli_fixture_human_approve():
    result = _run("--fixture", "--fixture-human-approve")
    assert result.returncode == 0
    assert "APPROVED_FOR_NEXT_CHECKPOINT_ONLY" in result.stdout
    # should say approved for next checkpoint only, not runtime authority enabled
    output = result.stdout.upper()
    assert "RUNTIME_AUTHORITY_ENABLED" not in output
    assert "RUNTIME_AUTHORITY" in output  # from safety tag LEGACY_41_IGNORED_FOR_RUNTIME_AUTHORITY


def test_cli_fixture_human_reject():
    result = _run("--fixture", "--fixture-human-reject")
    assert result.returncode == 0
    assert "REJECTED" in result.stdout


def test_cli_safety_tags_present():
    result = _run("--fixture")
    assert result.returncode == 0
    for tag in [
        "NO_RUNTIME_AUTHORITY", "NO_REQUIRED_MODE", "NO_BLOCKING",
        "NO_ENFORCEMENT", "NO_AUTOMATIC_PROMOTION",
        "NO_RUNTIME_CONFIG_MUTATION", "NO_SESSION_LOOP_WIRING",
        "NO_ORDER_EXECUTION", "NO_EXIT_EXECUTION", "NO_HALT_EXECUTION",
        "NO_DHAN_CALLS", "NO_PAPERCLIP_DB_MUTATION",
        "LEGACY_41_IGNORED_FOR_AUTHORITY",
    ]:
        assert tag in result.stdout, f"Missing tag: {tag}"


def test_cli_json_safety_tags():
    result = _run("--fixture", "--json")
    payload = json.loads(result.stdout)
    tags = payload["safety_tags"]
    assert "NO_RUNTIME_AUTHORITY" in tags
    assert "NO_REQUIRED_MODE" in tags
    assert "NO_DHAN_CALLS" in tags

    for flag in (
        "runtime_authority_enabled", "production_required_enabled",
        "blocking_enabled", "required_mode_enabled", "enforcement_enabled",
        "automatic_promotion_enabled", "runtime_config_mutated",
        "session_loop_wired", "paperclip_can_execute_orders",
        "paperclip_can_execute_exits", "paperclip_can_execute_halts",
        "broker_path_reached", "order_executed", "exit_executed",
        "halt_executed", "order_execution_changed",
        "exit_execution_changed", "halt_execution_changed",
    ):
        assert payload["decision"][flag] is False
