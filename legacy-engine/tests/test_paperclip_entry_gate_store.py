from __future__ import annotations

import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.paperclip_entry_gate_store import (
    write_gate_check,
    write_gate_decision,
    read_latest_gate_check,
    read_latest_gate_decision,
    write_gate_artifact,
    read_gate_artifact,
)


def test_write_and_read_gate_check(tmp_path):
    data = {"fact_id": "f1", "fact_hash": "fh1"}
    path = write_gate_check(data, project_root=tmp_path)
    assert path.exists()
    assert "latest_entry_gate_check.json" in str(path)
    result = read_latest_gate_check(project_root=tmp_path)
    assert result["fact_id"] == "f1"


def test_write_and_read_gate_decision(tmp_path):
    data = {"allowed": True, "mode": "DISABLED"}
    path = write_gate_decision(data, project_root=tmp_path)
    assert path.exists()
    assert "latest_entry_gate_decision.json" in str(path)
    result = read_latest_gate_decision(project_root=tmp_path)
    assert result["allowed"] is True


def test_write_gate_artifact_invalid_type(tmp_path):
    try:
        write_gate_artifact("invalid_type", {}, project_root=tmp_path)
        assert False, "Expected ValueError"
    except ValueError:
        pass


def test_read_gate_artifact_nonexistent(tmp_path):
    result = read_gate_artifact("gate_check", project_root=tmp_path)
    assert result is None


def test_read_gate_decision_nonexistent(tmp_path):
    result = read_latest_gate_decision(project_root=tmp_path)
    assert result is None


def test_read_gate_artifact_invalid_type(tmp_path):
    try:
        read_gate_artifact("invalid_type", project_root=tmp_path)
        assert False, "Expected ValueError"
    except ValueError:
        pass


def test_gate_check_overwrites_previous(tmp_path):
    write_gate_check({"version": 1}, project_root=tmp_path)
    write_gate_check({"version": 2}, project_root=tmp_path)
    result = read_latest_gate_check(project_root=tmp_path)
    assert result["version"] == 2


def test_gate_decision_overwrites_previous(tmp_path):
    write_gate_decision({"allowed": False}, project_root=tmp_path)
    write_gate_decision({"allowed": True}, project_root=tmp_path)
    result = read_latest_gate_decision(project_root=tmp_path)
    assert result["allowed"] is True


def test_gate_dir_created_automatically(tmp_path):
    gate_dir = tmp_path / "data" / "paperclip_entry_gate"
    assert not gate_dir.exists()
    write_gate_check({"test": True}, project_root=tmp_path)
    assert gate_dir.exists()


def test_store_removes_raw_nonce_and_secret_fields(tmp_path):
    write_gate_decision({
        "allowed": True,
        "capability_nonce": "raw-nonce",
        "raw_nonce": "raw-nonce-2",
        "Authorization": "Bearer secret",
        "nested": {"api_key": "secret-key", "nonce_hash": "safe-hash"},
    }, project_root=tmp_path)
    stored = read_latest_gate_decision(project_root=tmp_path)
    serialized = json.dumps(stored)
    assert "raw-nonce" not in serialized
    assert "Bearer secret" not in serialized
    assert "secret-key" not in serialized
    assert stored["nested"]["nonce_hash"] == "safe-hash"
