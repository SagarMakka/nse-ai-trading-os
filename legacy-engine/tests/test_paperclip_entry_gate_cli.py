from __future__ import annotations

# TEST-002: each collected case in this module explicitly receives only these
# validated child-command profiles; all other subprocess forms remain denied.
import pytest as _pytest_containment

pytestmark = _pytest_containment.mark.allow_subprocess('python')

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _run(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", "scripts.paperclip_entry_gate_check_once", *args],
        capture_output=True, text=True, timeout=30,
        cwd=str(ROOT),
    )


def test_cli_fixture_mode_runs():
    result = _run("--fixture")
    assert result.returncode == 0
    assert "CP4" in result.stdout
    assert "ENTRY_GATE_FOUNDATION" in result.stdout


def test_cli_fixture_json_output():
    result = _run("--fixture", "--json")
    assert result.returncode == 0
    payload = json.loads(result.stdout)
    assert payload["status"] == "CP4_ENTRY_GATE_FOUNDATION_READY"


def test_cli_json_has_required_fields():
    result = _run("--fixture", "--json")
    payload = json.loads(result.stdout)
    assert "entry_gate_decision" in payload
    assert "signed_verdict" in payload
    assert "candidate" in payload
    assert "safety" in payload


def test_cli_fixture_disabled_mode():
    result = _run("--fixture")
    assert "DISABLED_ALLOWED" in result.stdout or "allowed: True" in result.stdout


def test_cli_fixture_shadow_validate_mode():
    result = _run("--fixture", "--mode", "SHADOW_VALIDATE")
    assert result.returncode == 0
    assert "SHADOW" in result.stdout


def test_cli_fixture_required_mode():
    result = _run("--fixture", "--mode", "REQUIRED")
    assert result.returncode == 0
    assert "REQUIRED" in result.stdout


def test_cli_json_disabled_mode():
    result = _run("--fixture", "--json")
    payload = json.loads(result.stdout)
    egd = payload["entry_gate_decision"]
    assert egd["mode"] == "DISABLED"
    assert egd["allowed"] is True
    assert egd["consumed_nonce"] is False


def test_cli_json_required_mode_allowed():
    result = _run("--fixture", "--mode", "REQUIRED", "--json")
    payload = json.loads(result.stdout)
    egd = payload["entry_gate_decision"]
    assert egd["status"] == "REQUIRED_ALLOWED"


def test_cli_safety_flags():
    result = _run("--fixture", "--json")
    payload = json.loads(result.stdout)
    safety = payload["safety"]
    assert safety["cp4_entry_gate_foundation_ready"] is True
    assert safety["no_order_execution"] is True
    assert safety["no_exit_execution"] is True
    assert safety["no_halt_execution"] is True
    assert safety["paper_only"] is True
    assert safety["legacy_41_ignored_for_authority"] is True
    assert safety["no_dhan_calls"] is True


def test_cli_output_contains_safety_statement():
    result = _run("--fixture")
    assert "CP4_ENTRY_GATE_FOUNDATION" in result.stdout
    assert "NO_ORDER_EXECUTION" in result.stdout
    assert "NO_EXIT_EXECUTION" in result.stdout
    assert "NO_HALT_EXECUTION" in result.stdout
    assert "PAPER_ONLY" in result.stdout
    assert "LEGACY_41_IGNORED_FOR_AUTHORITY" in result.stdout
    assert "No Dhan calls" in result.stdout
    assert "No .env was read" in result.stdout


def test_cli_output_contains_legacy_note():
    result = _run("--fixture")
    assert "IGNORED_FOR_RUNTIME_AUTHORITY" in result.stdout


def test_cli_runs_without_pythonpath():
    result = subprocess.run(
        [sys.executable, "-m", "scripts.paperclip_entry_gate_check_once", "--fixture"],
        capture_output=True, text=True, timeout=30,
        cwd=str(ROOT),
    )
    assert result.returncode == 0
    assert "CP4" in result.stdout


def test_cli_json_signed_verdict_fields():
    result = _run("--fixture", "--json")
    payload = json.loads(result.stdout)
    sv = payload["signed_verdict"]
    assert sv["action_scope"] == ["PAPER_ENTRY_GATE"]
    assert sv["action_effect"] in ("ALLOW_PAPER_ENTRY", "BLOCK_PAPER_ENTRY", "NONE")
