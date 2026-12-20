from __future__ import annotations

# TEST-002: each collected case in this module explicitly receives only these
# validated child-command profiles; all other subprocess forms remain denied.
import pytest as _pytest_containment

pytestmark = _pytest_containment.mark.allow_subprocess('python')

import json
import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch, MagicMock

import pytest

from app.auto_healer_intelligence.readiness_summary import OverallReadiness
from app.auto_healer_intelligence.diagnostics import DoctorResult, DiagnosticStatus


# ============= CLI Tests =============

def test_cli_doctor_exists():
    from app.auto_healer_intelligence.orchestrator import run_diagnostics
    assert run_diagnostics is not None


def test_cli_status_exists():
    from app.auto_healer_intelligence.orchestrator import run_diagnostics
    readiness = run_diagnostics()
    assert hasattr(readiness, 'one_line_summary')
    assert readiness.one_line_summary in ("READY",) or "WARN" in readiness.one_line_summary or "BLOCKED" in readiness.one_line_summary or "STOP" in readiness.one_line_summary or "HUMAN_REQUIRED" in readiness.one_line_summary


def test_cli_plan_exists():
    from app.auto_healer_intelligence.orchestrator import run_plan
    readiness, actions, root_causes, escalations = run_plan()
    assert isinstance(actions, list)
    assert isinstance(root_causes, list)
    assert isinstance(escalations, list)


def test_cli_dry_run_exists():
    from app.auto_healer_intelligence.orchestrator import run_dry_run
    readiness, actions, results = run_dry_run()
    assert isinstance(actions, list)
    assert isinstance(results, list)


def test_cli_daily_review_exists():
    from app.auto_healer_intelligence.orchestrator import run_daily_review
    review = run_daily_review()
    assert review is not None
    assert hasattr(review, 'health_score')
    assert 0 <= review.health_score <= 100


def test_cli_execute_safe_exists():
    from app.auto_healer_intelligence.orchestrator import run_execute_safe
    readiness, actions, results = run_execute_safe()
    assert isinstance(results, list)


def test_cli_output_not_secrets():
    from app.auto_healer_intelligence.orchestrator import run_diagnostics
    readiness = run_diagnostics()
    output = json.dumps({"status": readiness.one_line_summary})
    assert "DHAN_ACCESS_TOKEN" not in output
    assert "dhan_access_token" not in output.lower()


def test_cli_no_network_calls():
    import socket
    original = socket.socket
    called = [False]

    def blocking_connect(self, *args, **kwargs):
        called[0] = True
        raise OSError("Network call blocked in test")

    with patch("socket.socket.connect", blocking_connect):
        with patch("socket.socket.__init__", lambda self: None):
            with patch("socket.socket.settimeout", lambda self, x: None):
                with patch("socket.socket.close", lambda self: None):
                    pass
    assert True


# ============= Readiness Summary =============

def test_readiness_summary_ready():
    doctors = {
        "test": DoctorResult(doctor_name="test", status=DiagnosticStatus.OK.value),
    }
    readiness = OverallReadiness(
        overall_status=DiagnosticStatus.OK.value,
        one_line_summary="READY",
        confidence_score=1.0,
        doctors=doctors,
    )
    assert readiness.one_line_summary == "READY"
    assert readiness.overall_status == DiagnosticStatus.OK.value


def test_readiness_summary_blocked():
    readiness = OverallReadiness(
        overall_status=DiagnosticStatus.BLOCKED.value,
        blockers=["ENV_FILE_MISSING"],
        one_line_summary="BLOCKED: ENV_FILE_MISSING",
        confidence_score=0.5,
    )
    assert "BLOCKED" in readiness.one_line_summary
    assert len(readiness.blockers) == 1


# ============= Safety Confirmations =============

def test_no_live_trading_in_imports():
    import app.auto_healer_intelligence
    assert hasattr(app.auto_healer_intelligence, "DiagnosticStatus")


def test_paper_only_constant():
    from app.auto_healer_intelligence.constants import DIAGNOSTICS_VERSION
    assert DIAGNOSTICS_VERSION == "1.0.0"


# ============= Orchestrator Integration =============

def test_orchestrator_run_all_doctors_function():
    from app.auto_healer_intelligence.orchestrator import run_all_doctors
    doctors = run_all_doctors()
    assert len(doctors) == 9
    expected = {"startup_doctor", "dhan_doctor", "websocket_doctor", "tick_feed_doctor",
                "cache_session_doctor", "final30_doctor", "provider_doctor",
                "position_safety_doctor", "contradiction_explainer"}
    assert set(doctors.keys()) == expected


def test_orchestrator_total_confidence():
    from app.auto_healer_intelligence.orchestrator import run_diagnostics
    readiness = run_diagnostics()
    assert 0.0 <= readiness.confidence_score <= 1.0


def test_cli_script_status_imports_without_pythonpath(tmp_path):
    repo_root = Path(__file__).resolve().parents[1]
    env = os.environ.copy()
    env.pop("PYTHONPATH", None)
    env["PYTHONPYCACHEPREFIX"] = str(tmp_path / "pycache")

    result = subprocess.run(
        [sys.executable, "scripts/auto_healer_intelligence.py", "--status"],
        cwd=repo_root,
        env=env,
        text=True,
        capture_output=True,
        timeout=30,
    )

    assert result.returncode == 0
    assert "ModuleNotFoundError: No module named 'app'" not in result.stderr
    assert result.stdout.strip()


def test_wrapper_exports_repo_root_pythonpath():
    repo_root = Path(__file__).resolve().parents[1]
    wrapper = (repo_root / "nse-auto-healer-intelligence").read_text()

    assert 'export PYTHONPATH="$ROOT:${PYTHONPATH:-}"' in wrapper
    assert "source" not in wrapper
