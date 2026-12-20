from __future__ import annotations

# TEST-002: each collected case in this module explicitly receives only these
# validated child-command profiles; all other subprocess forms remain denied.
import pytest as _pytest_containment

pytestmark = _pytest_containment.mark.allow_subprocess('python')

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CLI = ROOT / "scripts" / "paperclip_runtime_observation_check_once.py"


def _run(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(CLI), *args],
        capture_output=True,
        text=True,
        cwd=ROOT,
        timeout=30,
    )


class TestCLIFixture:
    def test_fixture_returns_zero(self) -> None:
        result = _run("--fixture")
        assert result.returncode == 0

    def test_fixture_shadow_observe_mode(self) -> None:
        result = _run("--fixture", "--mode", "SHADOW_OBSERVE")
        assert result.returncode == 0
        assert "Mode: SHADOW_OBSERVE" in result.stdout
        assert "CP9_SHADOW_RUNTIME_OBSERVATION" in result.stdout

    def test_fixture_disabled_mode(self) -> None:
        result = _run("--fixture", "--mode", "DISABLED")
        assert result.returncode == 0
        assert "Mode: DISABLED" in result.stdout
        assert "Status: DISABLED_NOOP" in result.stdout

    def test_fixture_prints_safety_tags(self) -> None:
        result = _run("--fixture")
        assert "CP9_SHADOW_RUNTIME_OBSERVATION" in result.stdout
        assert "OBSERVATION_ONLY" in result.stdout
        assert "NO_RUNTIME_AUTHORITY" in result.stdout
        assert "NO_REQUIRED_MODE" in result.stdout
        assert "NO_BLOCKING" in result.stdout
        assert "NO_ORDER_EXECUTION" in result.stdout
        assert "NO_EXIT_EXECUTION" in result.stdout
        assert "NO_HALT_EXECUTION" in result.stdout
        assert "NO_DHAN_CALLS" in result.stdout
        assert "NO_PAPERCLIP_DB_MUTATION" in result.stdout
        assert "NO_AUTOMATIC_PROMOTION" in result.stdout
        assert "LEGACY_41_IGNORED_FOR_AUTHORITY" in result.stdout

    def test_fixture_json_output(self) -> None:
        result = _run("--fixture", "--json")
        assert result.returncode == 0
        data = json.loads(result.stdout)
        assert data["version"] == "cp9-v1"
        assert data["mode"] == "SHADOW_OBSERVE"
        assert data["runtime_authority_enabled"] is False
        assert data["production_required_enabled"] is False
        assert data["blocking_enabled"] is False
        assert data["enforcement_enabled"] is False
        assert data["automatic_promotion_enabled"] is False
        assert data["paperclip_can_execute_orders"] is False
        assert data["paperclip_can_execute_exits"] is False
        assert data["paperclip_can_execute_halts"] is False
        assert data["required_mode_enabled"] is False
        assert data["order_execution_changed"] is False
        assert data["exit_execution_changed"] is False
        assert data["halt_execution_changed"] is False

    def test_fixture_json_disabled(self) -> None:
        result = _run("--fixture", "--json", "--mode", "DISABLED")
        data = json.loads(result.stdout)
        assert data["mode"] == "DISABLED"
        assert data["status"] == "DISABLED_NOOP"
        assert data["allowed_to_continue"] is True
        assert data["evaluation_event_available"] is False

    def test_missing_shadow_flag(self) -> None:
        result = _run("--fixture", "--missing-shadow")
        assert result.returncode == 0

    def test_inject_safety_violation(self) -> None:
        result = _run("--fixture", "--inject-safety-violation")
        assert result.returncode == 0
        assert "SAFETY_VIOLATION_OBSERVED" in result.stdout

    def test_inject_safety_violation_json(self) -> None:
        result = _run("--fixture", "--json", "--inject-safety-violation")
        data = json.loads(result.stdout)
        assert data["status"] == "SAFETY_VIOLATION_OBSERVED"
        assert len(data["warnings"]) >= 4

    def test_inject_execution_leak(self) -> None:
        result = _run("--fixture", "--inject-execution-leak")
        assert result.returncode == 0

    def test_inject_execution_leak_json(self) -> None:
        result = _run("--fixture", "--json", "--inject-execution-leak")
        data = json.loads(result.stdout)
        assert data["evaluation_event_available"] is True
        ev = data["evaluation_events"][0]
        assert ev["execution_leak"] is True

    def test_low_sample(self) -> None:
        result = _run("--fixture", "--low-sample")
        assert result.returncode == 0
        assert "insufficient_sample_size" in result.stdout

    def test_low_sample_evaluation_alias(self) -> None:
        result = _run("--fixture", "--low-sample-evaluation")
        assert result.returncode == 0
        assert "Eligible: False" in result.stdout

    def test_json_sanitized(self) -> None:
        result = _run("--fixture", "--json")
        raw = result.stdout
        assert "raw_nonce" not in raw
        assert "capability_nonce" not in raw

    def test_json_governance_present(self) -> None:
        result = _run("--fixture", "--json")
        data = json.loads(result.stdout)
        assert "governance" in data
        gov = data["governance"]
        assert gov["runtime_authority_enabled"] is False
        assert gov["production_required_enabled"] is False
        assert gov["blocking_enabled"] is False
        assert gov["enforcement_enabled"] is False

    def test_fixture_reason_codes(self) -> None:
        result = _run("--fixture")
        assert "Reason codes:" in result.stdout
        assert "Warnings:" in result.stdout
        assert "Blockers:" in result.stdout

    def test_fixture_governance_display(self) -> None:
        result = _run("--fixture")
        assert "Eligible:" in result.stdout
        assert "Confidence score:" in result.stdout


class TestCLIErrors:
    def test_invalid_mode_rejected(self) -> None:
        result = _run("--mode", "REQUIRED")
        assert result.returncode != 0
