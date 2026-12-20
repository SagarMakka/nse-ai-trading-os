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
        [sys.executable, "-m", "scripts.paperclip_shadow_once", *args],
        capture_output=True, text=True, timeout=30,
        cwd=str(ROOT),
    )


def test_cli_fixture_mode_runs():
    result = _run("--fixture")
    assert result.returncode == 0
    assert "CP2" in result.stdout
    assert "SHADOW_ONLY" in result.stdout or "SHADOW" in result.stdout


def test_cli_fixture_json_output():
    result = _run("--fixture", "--json")
    assert result.returncode == 0
    payload = json.loads(result.stdout)
    assert payload["status"] == "CP2_SHADOW_ONLY_READY"
    assert payload["mode"] == "SHADOW_ONLY"


def test_cli_json_has_required_fields():
    result = _run("--fixture", "--json")
    payload = json.loads(result.stdout)
    assert "fact_packet" in payload
    assert "shadow_council" in payload
    assert "shadow_verdict" in payload
    assert "legacy_41_handling" in payload
    assert "safety" in payload


def test_cli_json_verdict_is_shadow_only():
    result = _run("--fixture", "--json")
    payload = json.loads(result.stdout)
    sv = payload["shadow_verdict"]
    assert sv["shadow_only"] is True
    assert sv["action_effect"] == "NONE"


def test_cli_json_council_has_14_agents():
    result = _run("--fixture", "--json")
    payload = json.loads(result.stdout)
    assert payload["shadow_council"]["total_agents"] == 14
    assert len(payload["shadow_council"]["agent_names"]) == 14


def test_cli_json_legacy_handling():
    result = _run("--fixture", "--json")
    payload = json.loads(result.stdout)
    legacy = payload["legacy_41_handling"]
    assert legacy["status"] == "IGNORED_FOR_RUNTIME_AUTHORITY"
    assert "41" in legacy["note"] or "legacy" in legacy["note"].lower()


def test_cli_json_safety_flags():
    result = _run("--fixture", "--json")
    payload = json.loads(result.stdout)
    safety = payload["safety"]
    assert safety["cp2_shadow_only"] is True
    assert safety["no_order_path_change"] is True
    assert safety["no_db_mutation"] is True
    assert safety["legacy_41_agents_ignored"] is True
    assert safety["no_dhan_calls"] is True


def test_cli_output_contains_safety_statement():
    result = _run("--fixture")
    assert "NO_ORDER_PATH_CHANGE" in result.stdout
    assert "NO_DB_MUTATION" in result.stdout
    assert "LEGACY_41_AGENTS_IGNORED_FOR_AUTHORITY" in result.stdout
    assert "No Dhan calls" in result.stdout
    assert "No .env was read" in result.stdout
    assert "No runtime session" in result.stdout


def test_cli_output_contains_legacy_note():
    result = _run("--fixture")
    assert "IGNORED_FOR_RUNTIME_AUTHORITY" in result.stdout


def test_cli_output_shows_vote_summary():
    result = _run("--fixture")
    assert "SHADOW COUNCIL" in result.stdout or "Shadow Council" in result.stdout or "shadow council" in result.stdout.lower()


def test_cli_default_uses_fixture():
    result = _run()
    assert result.returncode == 0


def test_cli_runs_without_pythonpath():
    result = subprocess.run(
        [sys.executable, "-m", "scripts.paperclip_shadow_once", "--fixture"],
        capture_output=True, text=True, timeout=30,
        cwd=str(ROOT),
    )
    assert result.returncode == 0
    assert "CP2" in result.stdout


def test_shadow_store_read_does_not_create_directory(tmp_path):
    from app.paperclip_shadow_store import latest_fact_packet

    assert latest_fact_packet(tmp_path) is None
    assert not (tmp_path / "data" / "paperclip_shadow").exists()
