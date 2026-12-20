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
CLI = ROOT / "scripts" / "paperclip_shadow_evaluation_check_once.py"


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

    def test_fixture_prints_safety_tags(self) -> None:
        result = _run("--fixture")
        assert "CP8_SHADOW_EVALUATION_GOVERNANCE" in result.stdout
        assert "EVALUATION_ONLY" in result.stdout
        assert "NO_RUNTIME_AUTHORITY" in result.stdout
        assert "NO_ORDER_EXECUTION" in result.stdout
        assert "NO_EXIT_EXECUTION" in result.stdout
        assert "NO_HALT_EXECUTION" in result.stdout
        assert "NO_DHAN_CALLS" in result.stdout
        assert "NO_PAPERCLIP_DB_MUTATION" in result.stdout
        assert "NO_AUTOMATIC_PROMOTION" in result.stdout
        assert "LEGACY_41_IGNORED_FOR_AUTHORITY" in result.stdout

    def test_fixture_default_event_count(self) -> None:
        result = _run("--fixture")
        assert "Total events evaluated: 60" in result.stdout

    def test_fixture_custom_event_count(self) -> None:
        result = _run("--fixture", "--events", "10")
        assert "Total events evaluated: 10" in result.stdout

    def test_fixture_json_output(self) -> None:
        result = _run("--fixture", "--json")
        assert result.returncode == 0
        data = json.loads(result.stdout)
        assert data["version"] == "cp8-v1"
        assert data["event_count"] == 60
        assert data["runtime_authority_enabled"] is False
        assert data["production_required_enabled"] is False
        assert data["blocking_enabled"] is False
        assert data["enforcement_enabled"] is False

    def test_fixture_json_contains_governance(self) -> None:
        result = _run("--fixture", "--json")
        data = json.loads(result.stdout)
        assert "governance" in data
        gov = data["governance"]
        assert "eligible" in gov
        assert "status" in gov
        assert gov["runtime_authority_enabled"] is False

    def test_authority_leak_injection(self) -> None:
        result = _run("--fixture", "--inject-authority-leak")
        assert result.returncode == 0
        assert "Authority leaks: 3" in result.stdout
        assert "authority_leak_detected" in result.stdout

    def test_authority_leak_json(self) -> None:
        result = _run("--fixture", "--json", "--inject-authority-leak")
        data = json.loads(result.stdout)
        assert data["metrics_summary"]["authority_leak_count"] == 3
        assert data["metrics_summary"]["promotion_blockers"] is not None
        assert data["runtime_authority_enabled"] is False

    def test_blocking_leak_injection(self) -> None:
        result = _run("--fixture", "--inject-blocking-leak")
        assert result.returncode == 0
        assert "Blocking leaks: 3" in result.stdout
        assert "blocking_leak_detected" in result.stdout

    def test_blocking_leak_json(self) -> None:
        result = _run("--fixture", "--json", "--inject-blocking-leak")
        data = json.loads(result.stdout)
        assert data["metrics_summary"]["blocking_leak_count"] == 3
        assert "blocking_leak_detected" in data["metrics_summary"]["promotion_blockers"]

    def test_binding_anomaly_injection(self) -> None:
        result = _run("--fixture", "--inject-binding-anomaly")
        assert result.returncode == 0
        assert "Binding anomalies:" in result.stdout

    def test_binding_anomaly_json(self) -> None:
        result = _run("--fixture", "--json", "--inject-binding-anomaly")
        data = json.loads(result.stdout)
        assert data["metrics_summary"]["binding_anomaly_count"] > 0

    def test_low_sample_defaults_to_5_events(self) -> None:
        result = _run("--fixture", "--low-sample")
        assert result.returncode == 0
        assert "Total events evaluated: 5" in result.stdout

    def test_low_sample_not_eligible(self) -> None:
        result = _run("--fixture", "--low-sample")
        assert "Eligible: False" in result.stdout
        assert "Status: NOT_ELIGIBLE" in result.stdout or "Status: SHADOW_OBSERVATION_CONTINUE" in result.stdout
        assert "insufficient_sample" in result.stdout

    def test_authority_leak_forces_not_eligible(self) -> None:
        result = _run("--fixture", "--inject-authority-leak")
        assert "Eligible: False" in result.stdout
        assert "NOT_ELIGIBLE" in result.stdout

    def test_blocking_leak_forces_not_eligible(self) -> None:
        result = _run("--fixture", "--inject-blocking-leak")
        assert "Eligible: False" in result.stdout
        assert "NOT_ELIGIBLE" in result.stdout

    def test_json_sanitized(self) -> None:
        result = _run("--fixture", "--json")
        assert result.returncode == 0
        raw = result.stdout
        assert "raw_nonce" not in raw
        assert "capability_nonce" not in raw
        assert "signature" not in raw or "\"signature\": \"[REDACTED]\"" in raw


class TestCLIStderr:
    def test_no_args_produces_no_output(self) -> None:
        result = _run()
        assert result.returncode != 0


        assert "No events to evaluate" in result.stderr or "usage" in result.stderr or result.returncode == 1

    def test_nonexistent_input(self) -> None:
        result = _run("--input-json", "/nonexistent/path.json")
        assert result.returncode != 0
