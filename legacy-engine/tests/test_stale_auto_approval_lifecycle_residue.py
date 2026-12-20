from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app import storage
from app.runtime_lifecycle_coordinator import (
    RUNTIME_LEASE_FILE,
    neutralize_stale_auto_approval_residue,
    process_identity,
)

NOW = datetime(2026, 7, 11, 6, 0, tzinfo=timezone.utc)


def _seed(monkeypatch, tmp_path: Path, *, lease: dict | None = None, approval: dict | None = None) -> None:
    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.write_json("orders.json", [])
    storage.write_json("positions.json", [])
    storage.write_json("daily_state.json", {"date": "2026-07-11", "realized_pnl": 0.0})
    storage.write_json("audit_log.json", [])
    storage.write_json(
        "war_room_paper_auto_approval.json",
        approval
        or {
            "enabled": True,
            "status": "RUNNING",
            "date": "2026-07-11",
            "reason": "fixture_running_without_session",
            "session_id": "OLD-SESSION",
            "session_generation": 3,
            "neutralization_audit": [{"event": "historical"}],
        },
    )
    if lease is not None:
        storage.write_json(RUNTIME_LEASE_FILE, lease)


def _active_lease(*, generation: int = 3, session_id: str = "OLD-SESSION", expires_delta: int = 120) -> dict:
    identity = process_identity(os.getpid())
    return {
        "status": "RUNNING",
        "session_id": session_id,
        "generation": generation,
        "pid": os.getpid(),
        "process_identity": identity["identity"],
        "process_start_time": identity["process_start_time"],
        "heartbeat_at": NOW.isoformat(),
        "expires_at": (NOW + timedelta(seconds=expires_delta)).isoformat(),
        "paper_only": True,
    }


def test_stale_running_approval_with_no_runtime_lease_is_neutralized(monkeypatch, tmp_path):
    _seed(monkeypatch, tmp_path, lease=None)

    out = neutralize_stale_auto_approval_residue(now=NOW)

    assert out["ok"] is True
    assert out["changed"] is True
    assert out["binding_status"] == "APPROVAL_STALE_NO_RUNTIME_LEASE"
    auto = storage.read_json("war_room_paper_auto_approval.json", {})
    assert auto["enabled"] is False
    assert auto["status"] == "NEUTRALIZED_STALE_SESSION"
    assert auto["historical_evidence_preserved"] is True
    assert auto["recovery_audit"][-1]["binding_status"] == "APPROVAL_STALE_NO_RUNTIME_LEASE"
    assert storage.read_json("audit_log.json", [])[-1]["event"] == "STALE_AUTO_APPROVAL_RESIDUE_NEUTRALIZED"


def test_valid_active_approval_is_not_neutralized(monkeypatch, tmp_path):
    _seed(monkeypatch, tmp_path, lease=_active_lease())
    before = storage.read_json("war_room_paper_auto_approval.json", {})

    out = neutralize_stale_auto_approval_residue(now=NOW)

    assert out["ok"] is False
    assert out["status"] == "VALID_ACTIVE_APPROVAL_NOT_NEUTRALIZED"
    assert storage.read_json("war_room_paper_auto_approval.json", {}) == before
    assert storage.read_json("audit_log.json", []) == []


def test_pid_reuse_identity_mismatch_is_neutralized(monkeypatch, tmp_path):
    lease = _active_lease()
    lease["process_identity"] = "different-process-identity"
    _seed(monkeypatch, tmp_path, lease=lease)

    out = neutralize_stale_auto_approval_residue(now=NOW)

    assert out["ok"] is True
    assert out["binding_status"] == "APPROVAL_STALE_PID_IDENTITY_MISMATCH"
    assert storage.read_json("war_room_paper_auto_approval.json", {})["enabled"] is False


def test_generation_mismatch_is_neutralized(monkeypatch, tmp_path):
    _seed(monkeypatch, tmp_path, lease=_active_lease(generation=4))

    out = neutralize_stale_auto_approval_residue(now=NOW)

    assert out["ok"] is True
    assert out["binding_status"] == "APPROVAL_STALE_SESSION_GENERATION_MISMATCH"


def test_stale_heartbeat_is_neutralized(monkeypatch, tmp_path):
    _seed(monkeypatch, tmp_path, lease=_active_lease(expires_delta=-1))

    out = neutralize_stale_auto_approval_residue(now=NOW)

    assert out["ok"] is True
    assert out["binding_status"] == "APPROVAL_STALE_LEASE_HEARTBEAT_EXPIRED"


def test_repeated_cleanup_is_idempotent(monkeypatch, tmp_path):
    _seed(monkeypatch, tmp_path, lease=None)
    first = neutralize_stale_auto_approval_residue(now=NOW)
    second = neutralize_stale_auto_approval_residue(now=NOW)

    assert first["changed"] is True
    assert second["ok"] is True
    assert second["changed"] is False
    assert second["status"] == "STALE_AUTO_APPROVAL_ALREADY_INACTIVE"
    assert len(storage.read_json("audit_log.json", [])) == 1


def test_economic_state_is_not_changed(monkeypatch, tmp_path):
    _seed(monkeypatch, tmp_path, lease=None)
    before = {
        name: storage.read_json(name, None)
        for name in ("orders.json", "positions.json", "daily_state.json")
    }

    neutralize_stale_auto_approval_residue(now=NOW)

    after = {
        name: storage.read_json(name, None)
        for name in ("orders.json", "positions.json", "daily_state.json")
    }
    assert after == before


def test_open_position_blocks_neutralization(monkeypatch, tmp_path):
    _seed(monkeypatch, tmp_path, lease=None)
    storage.write_json("positions.json", [{"position_id": "P1", "status": "OPEN", "mode": "PAPER"}])
    before = storage.read_json("war_room_paper_auto_approval.json", {})

    out = neutralize_stale_auto_approval_residue(now=NOW)

    assert out["ok"] is False
    assert out["status"] == "STALE_APPROVAL_NEUTRALIZATION_BLOCKED_ECONOMIC_STATE"
    assert storage.read_json("war_room_paper_auto_approval.json", {}) == before
