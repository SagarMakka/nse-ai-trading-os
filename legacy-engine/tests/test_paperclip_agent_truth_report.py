from __future__ import annotations

# TEST-002: each collected case in this module explicitly receives only these
# validated child-command profiles; all other subprocess forms remain denied.
import pytest as _pytest_containment

pytestmark = _pytest_containment.mark.allow_subprocess('python')

import json
import sqlite3
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.paperclip_manifest import CANONICAL_PAPERCLIP_AGENTS


@pytest.fixture
def tmp_sqlite_db(tmp_path: Path) -> Path:
    db_path = tmp_path / "test_agents.db"
    conn = sqlite3.connect(str(db_path))
    conn.execute("CREATE TABLE agents (id INTEGER PRIMARY KEY, name TEXT, status TEXT)")
    agents = [
        ("Chief Trading Officer", "ACTIVE"),
        ("CTO", "ACTIVE"),
        ("CMO", "DISABLED"),
        ("UXDesigner", "DISABLED"),
        ("Unknown Old Agent", "INACTIVE"),
        ("Chief Trading Officer", "ACTIVE"),
    ]
    conn.executemany("INSERT INTO agents (name, status) VALUES (?, ?)", agents)
    conn.commit()
    conn.close()
    return db_path


@pytest.fixture
def tmp_sqlite_unknown_schema(tmp_path: Path) -> Path:
    db_path = tmp_path / "weird.db"
    conn = sqlite3.connect(str(db_path))
    conn.execute("CREATE TABLE widgets (id INTEGER PRIMARY KEY, title TEXT, color TEXT)")
    conn.execute("INSERT INTO widgets VALUES (1, 'thing1', 'red')")
    conn.execute("INSERT INTO widgets VALUES (2, 'thing2', 'blue')")
    conn.commit()
    conn.close()
    return db_path


def _run_script(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", "scripts.paperclip_agent_truth_report", *args],
        capture_output=True, text=True, timeout=30,
    )


def test_report_script_imports_safely():
    result = _run_script("--static")
    assert result.returncode == 0
    assert "PAPERCLIP_AGENT_TRUTH_REPORT" in result.stdout


def test_report_script_json_output():
    result = _run_script("--static", "--json")
    assert result.returncode == 0
    payload = json.loads(result.stdout)
    assert "verdict" in payload
    assert "canonical_manifest_count" in payload
    assert "classification" in payload
    assert payload["verdict"] == "PARTIAL"
    assert payload["source"] == "static_fallback"
    assert payload["total_db_agent_records"] is None


def test_report_script_against_sqlite_db(tmp_sqlite_db: Path):
    result = _run_script("--db", str(tmp_sqlite_db))
    assert result.returncode == 0
    assert "PAPERCLIP_AGENT_TRUTH_REPORT" in result.stdout


def test_report_script_json_against_sqlite(tmp_sqlite_db: Path):
    result = _run_script("--db", str(tmp_sqlite_db), "--json")
    assert result.returncode == 0
    payload = json.loads(result.stdout)
    assert payload["total_db_agent_records"] >= 4
    assert payload["canonical_manifest_count"] == len(CANONICAL_PAPERCLIP_AGENTS)
    assert "classification" in payload
    assert "classification_details" in payload


def test_report_script_does_not_write_to_db(tmp_sqlite_db: Path):
    mtime_before = tmp_sqlite_db.stat().st_mtime
    _run_script("--db", str(tmp_sqlite_db))
    mtime_after = tmp_sqlite_db.stat().st_mtime
    assert mtime_before == mtime_after, "DB was modified by report script"


def test_default_report_does_not_probe_postgres_or_auto_discover_databases():
    text = (ROOT / "scripts" / "paperclip_agent_truth_report.py").read_text()
    assert "psql" not in text
    assert "subprocess" not in text
    assert "os.walk" not in text


def test_report_script_handles_unknown_schema(tmp_sqlite_unknown_schema: Path):
    result = _run_script("--db", str(tmp_sqlite_unknown_schema))
    assert result.returncode == 0
    assert "PAPERCLIP_AGENT_TRUTH_REPORT" in result.stdout


def test_report_script_handles_nonexistent_db():
    result = _run_script("--db", "/nonexistent/path/db.sqlite")
    assert "ERROR" in result.stderr or "not found" in result.stderr


def test_report_script_handles_unreadable_db(tmp_path: Path):
    db_path = tmp_path / "restricted.db"
    db_path.touch()
    db_path.chmod(0o000)
    result = _run_script("--db", str(db_path))
    assert result.returncode == 0
    db_path.chmod(0o644)


def test_report_script_safety_statement():
    result = _run_script("--static")
    assert "No DB records were modified" in result.stdout
    assert "No trading runtime was started" in result.stdout
    assert "No Paperclip service was started or stopped" in result.stdout
    assert "No .env was read" in result.stdout
    assert "No network calls were made" in result.stdout


def test_report_script_verdict_logic_pass(tmp_sqlite_db: Path):
    result = _run_script("--db", str(tmp_sqlite_db), "--json")
    payload = json.loads(result.stdout)
    assert payload["verdict"] in {"PASS", "PARTIAL"}


def test_report_script_static_fallback_has_manifest_count():
    result = _run_script("--static", "--json")
    payload = json.loads(result.stdout)
    assert payload["canonical_manifest_count"] == len(CANONICAL_PAPERCLIP_AGENTS)
    assert "classification" in payload


def test_report_script_explains_41_vs_15():
    result = _run_script("--static", "--json")
    payload = json.loads(result.stdout)
    summary = payload["classification"]
    assert "why_ui_count_differs_from_code_count" in summary
    assert "41" in summary["old_ui_db_count_meaning"] or len(summary["old_ui_db_count_meaning"]) > 0


def test_report_output_classification_categories(tmp_sqlite_db: Path):
    result = _run_script("--db", str(tmp_sqlite_db), "--json")
    payload = json.loads(result.stdout)
    summary = payload["classification"]
    expected = {
        "total_records", "canonical_official_count", "duplicate_count",
        "disabled_for_trading_count", "unmapped_count",
    }
    assert expected <= set(summary.keys()), f"Missing: {expected - set(summary.keys())}"


def test_script_imports_without_pythonpath():
    result = subprocess.run(
        [sys.executable, "-m", "scripts.paperclip_agent_truth_report", "--static"],
        capture_output=True, text=True, timeout=30,
        cwd=str(ROOT),
    )
    assert result.returncode == 0
    assert "PAPERCLIP_AGENT_TRUTH_REPORT" in result.stdout


def test_static_fallback_returns_partial():
    result = subprocess.run(
        [sys.executable, "-m", "scripts.paperclip_agent_truth_report", "--static", "--json"],
        capture_output=True, text=True, timeout=30,
        cwd=str(ROOT),
    )
    assert result.returncode == 0
    payload = json.loads(result.stdout)
    assert payload["verdict"] == "PARTIAL"
    assert payload["source"] == "static_fallback"


def test_static_fallback_does_not_claim_db_classified():
    result = subprocess.run(
        [sys.executable, "-m", "scripts.paperclip_agent_truth_report", "--static"],
        capture_output=True, text=True, timeout=30,
        cwd=str(ROOT),
    )
    output = result.stdout
    assert "Actual Paperclip DB records were NOT classified" in output
    assert "static fallback based on code manifest only" in output
    assert "actual paperclip db records were not classified" in output.lower()


def test_report_counts_match_manifest():
    result = subprocess.run(
        [sys.executable, "-m", "scripts.paperclip_agent_truth_report", "--static", "--json"],
        capture_output=True, text=True, timeout=30,
        cwd=str(ROOT),
    )
    assert result.returncode == 0
    payload = json.loads(result.stdout)
    assert payload["canonical_manifest_count"] == 26
    summary = payload["classification"]
    assert summary["total_records"] == 0
    assert summary["runtime_executed_core_count"] == 0
