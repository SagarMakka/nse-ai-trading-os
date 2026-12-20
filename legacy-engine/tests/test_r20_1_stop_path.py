from __future__ import annotations

import os
import subprocess

import pytest

from app import runtime_lifecycle_coordinator as lifecycle
from scripts import paper_session_loop as loop


def _lease():
    return {
        "status": "RUNNING",
        "lifecycle_state": "SESSION_RUNNING",
        "generation": 5,
        "session_id": "PS-R20-1-STOP",
        "pid": 12345,
        "process_identity": "identity",
        "expires_at": "2099-01-01T00:00:00+00:00",
        "stop_fence": {
            "active": True,
            "generation": 6,
            "reason": "paper_operator_stop",
        },
    }


def test_external_stop_request_never_writes_runtime_owned_state(
    monkeypatch,
):
    writes = []

    monkeypatch.setattr(
        loop,
        "write_json",
        lambda name, payload: writes.append((name, payload)),
    )

    monkeypatch.setattr(
        loop,
        "_read_lock",
        lambda: {
            "runtime_generation": 5,
            "runtime_session_id": "PS-R20-1-STOP",
        },
    )

    def forbidden_write_state(**_state):
        raise AssertionError(
            "external stop requester must not mutate runtime-owned state"
        )

    monkeypatch.setattr(loop, "write_state", forbidden_write_state)

    out = loop.request_stop(
        reason="OPERATOR_STOP",
        requested_by="test",
    )

    assert out["status"] == "PAPER_SESSION_STOPPED_OPERATOR"
    assert out["runtime_owner_state_write_deferred"] is True
    assert len(writes) == 1
    assert writes[0][1]["requested"] is True


def test_terminal_owner_can_write_under_active_stop_fence(
    monkeypatch,
):
    captured = {}

    monkeypatch.setattr(
        loop,
        "_heartbeat_runtime_authority",
        lambda **_kwargs: {
            "ok": False,
            "status": "LEASE_STOP_FENCED",
        },
    )

    monkeypatch.setattr(
        lifecycle,
        "validate_runtime_lease_authority",
        lambda **kwargs: {
            "ok": True,
            "status": "LEASE_AUTHORITY_VALID",
            "lease": {
                "generation": kwargs["generation"],
                "session_id": kwargs["session_id"],
                "process_identity": "identity",
                "process_start_time": "ticks",
                "stop_fence": {
                    "active": True,
                    "generation": 6,
                },
            },
        },
    )

    monkeypatch.setattr(
        loop,
        "write_json",
        lambda name, payload: captured.update(
            {"name": name, "payload": payload}
        ),
    )

    out = loop.write_state(
        status="PAPER_SESSION_STOPPED_OPERATOR",
        pid=os.getpid(),
        runtime_generation=5,
        runtime_session_id="PS-R20-1-STOP",
    )

    assert (
        out["runtime_lease_heartbeat"]["status"]
        == "LEASE_TERMINAL_WRITE_ALLOWED_STOP_FENCED"
    )
    assert (
        out["runtime_lease_heartbeat"]["stop_fence"]["active"]
        is True
    )
    assert captured["name"] == loop.STATE_FILE


def test_nonterminal_write_remains_blocked_by_stop_fence(
    monkeypatch,
):
    monkeypatch.setattr(
        loop,
        "_heartbeat_runtime_authority",
        lambda **_kwargs: {
            "ok": False,
            "status": "LEASE_STOP_FENCED",
        },
    )

    with pytest.raises(
        RuntimeError,
        match="RUNTIME_LEASE_AUTHORITY_LOST:LEASE_STOP_FENCED",
    ):
        loop.write_state(
            status="PAPER_SESSION_RUNNING",
            pid=os.getpid(),
            runtime_generation=5,
            runtime_session_id="PS-R20-1-STOP",
        )


def test_stop_does_not_release_while_process_alive(
    monkeypatch,
):
    lease = _lease()
    releases = []

    monkeypatch.setattr(
        lifecycle,
        "active_runtime_lease",
        lambda: {"active": True, "lease": dict(lease)},
    )

    monkeypatch.setattr(
        lifecycle,
        "request_stop_fence",
        lambda **_kwargs: {
            "ok": True,
            "status": "STOP_FENCE_ACTIVE",
        },
    )

    monkeypatch.setattr(
        lifecycle.subprocess,
        "run",
        lambda *args, **kwargs: subprocess.CompletedProcess(
            args[0],
            0,
            "STOP_REQUESTED",
            "",
        ),
    )

    monkeypatch.setattr(
        lifecycle,
        "stop_auto_approval",
        lambda **_kwargs: {"ok": True},
    )

    monkeypatch.setattr(
        lifecycle,
        "_open_positions_count",
        lambda: 0,
    )

    monkeypatch.setattr(
        lifecycle,
        "_lease_process_matches",
        lambda _lease: True,
    )

    monkeypatch.setattr(
        lifecycle,
        "_read_lease",
        lambda: dict(lease),
    )

    monkeypatch.setattr(
        lifecycle,
        "release_runtime_lease",
        lambda **kwargs: releases.append(kwargs)
        or {"ok": True},
    )

    out = lifecycle._stop_paper_session_unlocked(
        reason="paper_operator_stop",
        wait_seconds=0,
        kill_tmux=False,
    )

    assert (
        out["status"]
        == "PAPER_SESSION_STOP_FAILED_PROCESS_STILL_ALIVE"
    )
    assert releases == []


def test_stop_releases_after_process_exit_confirmed(
    monkeypatch,
):
    lease = _lease()
    releases = []

    monkeypatch.setattr(
        lifecycle,
        "active_runtime_lease",
        lambda: {"active": True, "lease": dict(lease)},
    )

    monkeypatch.setattr(
        lifecycle,
        "request_stop_fence",
        lambda **_kwargs: {
            "ok": True,
            "status": "STOP_FENCE_ACTIVE",
        },
    )

    monkeypatch.setattr(
        lifecycle.subprocess,
        "run",
        lambda *args, **kwargs: subprocess.CompletedProcess(
            args[0],
            0,
            "STOP_REQUESTED",
            "",
        ),
    )

    monkeypatch.setattr(
        lifecycle,
        "stop_auto_approval",
        lambda **_kwargs: {"ok": True},
    )

    monkeypatch.setattr(
        lifecycle,
        "_open_positions_count",
        lambda: 0,
    )

    monkeypatch.setattr(
        lifecycle,
        "_lease_process_matches",
        lambda _lease: False,
    )

    monkeypatch.setattr(
        lifecycle,
        "release_runtime_lease",
        lambda **kwargs: releases.append(kwargs)
        or {
            "ok": True,
            "status": "LEASE_RELEASED",
            "lease": {
                **lease,
                "status": "STOPPED",
            },
        },
    )

    out = lifecycle._stop_paper_session_unlocked(
        reason="paper_operator_stop",
        wait_seconds=0,
        kill_tmux=False,
    )

    assert out["status"] == "PAPER_SESSION_STOPPED"
    assert out["process_exit_confirmed"] is True
    assert len(releases) == 1
    assert releases[0]["generation"] == 5
    assert releases[0]["session_id"] == "PS-R20-1-STOP"


def test_release_preserves_active_stop_fence(monkeypatch):
    lease = _lease()
    written = {}

    monkeypatch.setattr(
        lifecycle,
        "_read_lease",
        lambda: dict(lease),
    )

    monkeypatch.setattr(
        lifecycle,
        "_write_lease",
        lambda payload: written.update(payload) or payload,
    )

    out = lifecycle.release_runtime_lease(
        reason="paper_operator_stop",
        generation=5,
        session_id="PS-R20-1-STOP",
    )

    assert out["ok"] is True
    assert out["lease"]["status"] == "STOPPED"
    assert out["lease"]["stop_fence"]["active"] is True
    assert written["stop_fence"]["generation"] == 6
