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
        [sys.executable, "-m", "scripts.paperclip_validate_shadow_verdict_once", *args],
        capture_output=True, text=True, timeout=30,
        cwd=str(ROOT),
    )


def test_cli_fixture_runs():
    result = _run("--fixture")
    assert result.returncode == 0
    assert "CP3" in result.stdout


def test_cli_fixture_json_output():
    result = _run("--fixture", "--json")
    assert result.returncode == 0
    payload = json.loads(result.stdout)
    assert payload["status"] == "CP3_SIGNED_SHADOW_VERDICT_PROTOCOL_READY"
    assert payload["mode"] == "SHADOW_VALIDATION_ONLY"


def test_cli_json_has_required_sections():
    result = _run("--fixture", "--json")
    payload = json.loads(result.stdout)
    assert "signed_verdict" in payload
    assert "validation_result" in payload
    assert "safety" in payload


def test_cli_json_validation_accepted():
    result = _run("--fixture", "--json")
    payload = json.loads(result.stdout)
    assert payload["validation_result"]["valid"] is True
    assert payload["validation_result"]["status"] == "ACCEPTED_SHADOW"


def test_cli_fixture_consume_runs():
    result = _run("--fixture", "--consume")
    assert result.returncode == 0


def test_cli_json_consume():
    result = _run("--fixture", "--consume", "--json")
    assert result.returncode == 0
    payload = json.loads(result.stdout)
    assert payload["validation_result"]["valid"] is True


def test_cli_json_signed_verdict_fields():
    result = _run("--fixture", "--json")
    payload = json.loads(result.stdout)
    sv = payload["signed_verdict"]
    assert sv["shadow_only"] is True
    assert sv["action_effect"] == "NONE"
    assert sv["action_scope"] == ["SHADOW_ONLY"]


def test_cli_output_contains_safety_statement():
    result = _run("--fixture")
    assert "NO_ORDER_PATH_CHANGE" in result.stdout
    assert "NO_EXIT_PATH_CHANGE" in result.stdout
    assert "NO_HALT_PATH_CHANGE" in result.stdout
    assert "LEGACY_41_AGENTS_IGNORED_FOR_AUTHORITY" in result.stdout
    assert "No Dhan calls" in result.stdout
    assert "No .env was read" in result.stdout


def test_cli_output_contains_cp3_header():
    result = _run("--fixture")
    assert "CP3_SIGNED_SHADOW_VERDICT_PROTOCOL" in result.stdout
    assert "SHADOW_ONLY" in result.stdout
    assert "ACTION_EFFECT_NONE" in result.stdout


def test_cli_runs_without_pythonpath():
    result = subprocess.run(
        [sys.executable, "-m", "scripts.paperclip_validate_shadow_verdict_once", "--fixture"],
        capture_output=True, text=True, timeout=30,
        cwd=str(ROOT),
    )
    assert result.returncode == 0
    assert "CP3" in result.stdout


def test_cli_json_signature_key_id():
    result = _run("--fixture", "--json")
    payload = json.loads(result.stdout)
    sv = payload["signed_verdict"]
    assert "fixture" in sv["signature_key_id"].lower()
