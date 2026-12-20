from __future__ import annotations

import os
import subprocess
from datetime import datetime, timedelta, timezone

from app import storage


def _tmp_state(monkeypatch, tmp_path):
    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()


def _running_lease(coord, *, generation: int = 1, session_id: str = "PS-CURRENT"):
    identity = coord.process_identity(os.getpid())
    lease = {
        "status": "SESSION_RUNNING",
        "lifecycle_state": "SESSION_RUNNING",
        "generation": generation,
        "session_id": session_id,
        "pid": os.getpid(),
        "process_identity": identity["identity"],
        "process_start_time": identity["process_start_time"],
        "heartbeat_at": coord._iso(),
        "expires_at": coord._iso(coord._now() + timedelta(seconds=120)),
        "stop_fence": {"active": False, "generation": 0},
        "cycle": 3,
        "cycle_phase": "COMPLETED",
        "cycle_completed_at": coord._iso(),
        "paper_only": True,
    }
    storage.write_json(coord.RUNTIME_LEASE_FILE, lease)
    return lease


def test_stop_fence_blocks_implicit_supervisor_restart(monkeypatch, tmp_path):
    _tmp_state(monkeypatch, tmp_path)
    import app.runtime_lifecycle_coordinator as coord

    _running_lease(coord)
    fenced = coord.request_stop_fence(reason="OPERATOR_RECYCLE", requested_by="operator")
    monkeypatch.setattr(
        coord,
        "_start_tmux",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("tmux must not start")),
    )

    out = coord.start_paper_session(
        reason="SUPERVISOR_RETRY",
        requested_by="market_open_supervisor",
        supervisor_generation=1,
    )

    assert fenced["stop_fence"]["active"] is True
    assert out["launched"] is False
    assert out["status"] == "PAPER_SESSION_NOT_STARTED_STOP_FENCED"


def test_explicit_start_clears_stop_fence_and_repeated_start_is_idempotent(monkeypatch, tmp_path):
    _tmp_state(monkeypatch, tmp_path)
    import app.runtime_lifecycle_coordinator as coord

    coord.request_stop_fence(reason="OPERATOR_STOP", requested_by="operator")
    original_blockers = coord._active_or_blocking_processes
    blocker_calls = {"count": 0}

    def blockers():
        blocker_calls["count"] += 1
        if blocker_calls["count"] == 1:
            return {"blocked": False}
        return original_blockers()

    monkeypatch.setattr(coord, "_active_or_blocking_processes", blockers)
    monkeypatch.setattr(
        coord,
        "_start_tmux",
        lambda *_args, **_kwargs: subprocess.CompletedProcess(["tmux"], 0, "", ""),
    )
    monkeypatch.setattr(coord, "_tmux_pane_pid", lambda *_args, **_kwargs: os.getpid())

    first = coord.start_paper_session(
        reason="EXPLICIT_START",
        explicit_start=True,
        requested_by="paper_operator",
    )
    second = coord.start_paper_session(
        reason="REPEATED_START",
        explicit_start=True,
        requested_by="paper_operator",
    )

    assert first["launched"] is True
    assert coord.stop_fence_status()["active"] is False
    assert second["launched"] is False
    assert second["status"] == "PAPER_SESSION_ALREADY_RUNNING"


def test_active_supervisor_claim_cannot_be_overwritten_or_start_without_caller_identity(monkeypatch, tmp_path):
    _tmp_state(monkeypatch, tmp_path)
    import app.runtime_lifecycle_coordinator as coord

    first = coord.claim_supervisor_authority(pid=os.getpid())
    second = coord.claim_supervisor_authority(pid=os.getpid())
    monkeypatch.setattr(coord, "_active_or_blocking_processes", lambda: {"blocked": False})
    monkeypatch.setattr(
        coord,
        "_start_tmux",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("stale supervisor must not start")),
    )

    out = coord.start_paper_session(
        reason="STALE_SUPERVISOR",
        requested_by="market_open_supervisor",
        supervisor_generation=int(first["lease"]["generation"]),
    )

    # R21 changes the prior generation-replacement behavior: the second
    # claimant cannot overwrite a healthy owner, and a generation alone is not
    # sufficient to request a runtime start.
    assert second["ok"] is False
    assert second["status"] == "SUPERVISOR_AUTHORITY_ALREADY_CLAIMED"
    assert out["launched"] is False
    assert out["status"] == "PAPER_SESSION_NOT_STARTED_SUPERVISOR_CALLER_IDENTITY_REQUIRED"


def test_old_session_identity_cannot_heartbeat_new_generation(monkeypatch, tmp_path):
    _tmp_state(monkeypatch, tmp_path)
    import app.runtime_lifecycle_coordinator as coord

    _running_lease(coord, generation=12, session_id="PS-NEW")

    old_generation = coord.heartbeat_runtime_lease(
        pid=os.getpid(),
        generation=11,
        session_id="PS-OLD",
        status="SESSION_RUNNING",
    )
    wrong_session = coord.heartbeat_runtime_lease(
        pid=os.getpid(),
        generation=12,
        session_id="PS-OLD",
        status="SESSION_RUNNING",
    )

    assert old_generation["ok"] is False
    assert old_generation["status"] == "LEASE_GENERATION_MISMATCH"
    assert wrong_session["ok"] is False
    assert wrong_session["status"] == "LEASE_SESSION_MISMATCH"


def test_tmux_launcher_handoff_binds_exact_python_loop_without_new_generation(monkeypatch, tmp_path):
    _tmp_state(monkeypatch, tmp_path)
    import app.runtime_lifecycle_coordinator as coord

    lease = coord.reserve_starting_lease(command="nse-paper-session --interval-seconds 60")
    launcher = coord.bind_lease_to_process(
        pid=os.getpid(),
        generation=int(lease["generation"]),
        session_id=str(lease["session_id"]),
        bound_role="tmux_pane_launcher",
    )
    assert launcher["ok"] is True

    claimed = coord.claim_runtime_lease_for_current_process(
        command="nse-paper-session --interval-seconds 60"
    )

    assert claimed["ok"] is True
    assert claimed["lease"]["generation"] == lease["generation"]
    assert claimed["lease"]["session_id"] == lease["session_id"]
    assert claimed["lease"]["bound_role"] == "paper_session_loop"


def test_start_intent_is_date_scoped_and_idempotent(monkeypatch, tmp_path):
    _tmp_state(monkeypatch, tmp_path)
    import app.runtime_lifecycle_coordinator as coord

    first = coord.authorize_start_intent(reason="NSE_START", requested_by="daily_start")
    second = coord.authorize_start_intent(reason="NSE_START", requested_by="daily_start")

    assert first["status"] == "START_INTENT_AUTHORIZED"
    assert second["status"] == "START_INTENT_ALREADY_AUTHORIZED"
    assert second["start_intent_generation"] == first["start_intent_generation"]


def test_runtime_truth_detects_same_session_stalled_process(monkeypatch):
    import app.runtime_truth_graph as rtg

    now = datetime(2026, 8, 6, 5, 0, tzinfo=timezone.utc)
    old = now - timedelta(seconds=240)
    state = {
        "date": "2026-08-06",
        "status": "PAPER_SESSION_NO_VALID_SETUP",
        "pid": os.getpid(),
        "cycle": 7,
        "runtime_session_id": "PS-SAME",
        "runtime_generation": 8,
        "updated_at": old.isoformat(),
    }
    monkeypatch.setattr(rtg, "_read_json_read_only", lambda name, default=None: state if name == "paper_session_state.json" else default)
    monkeypatch.setattr(rtg, "_now_utc", lambda: now)
    monkeypatch.setattr(
        "app.runtime_lifecycle_coordinator.active_runtime_lease",
        lambda: {
            "active": True,
            "status": "LEASE_ACTIVE",
            "lease": {
                "session_id": "PS-SAME",
                "generation": 8,
                "pid": os.getpid(),
                "heartbeat_at": now.isoformat(),
                "cycle": 7,
                "cycle_phase": "STARTED",
                "cycle_started_at": old.isoformat(),
            },
        },
    )
    monkeypatch.setattr("app.runtime_lifecycle_coordinator.stop_fence_status", lambda: {"active": False})

    facts = rtg._collect_session_facts()

    assert facts.process_active_now is True
    assert facts.stalled_process_alive is True
    assert facts.authority_status == "STALLED_PROCESS_ALIVE"
    assert facts.tmux_session_state == "stalled"


def test_cycle_reset_in_new_session_is_replaced_state_not_stall(monkeypatch):
    import app.runtime_truth_graph as rtg

    now = datetime(2026, 8, 6, 5, 0, tzinfo=timezone.utc)
    state = {
        "date": "2026-08-06",
        "status": "PAPER_SESSION_RUNNING",
        "pid": 111,
        "cycle": 10,
        "runtime_session_id": "PS-OLD",
        "runtime_generation": 4,
        "updated_at": now.isoformat(),
    }
    monkeypatch.setattr(rtg, "_read_json_read_only", lambda name, default=None: state if name == "paper_session_state.json" else default)
    monkeypatch.setattr(rtg, "_now_utc", lambda: now)
    monkeypatch.setattr(
        "app.runtime_lifecycle_coordinator.active_runtime_lease",
        lambda: {
            "active": True,
            "status": "LEASE_ACTIVE",
            "lease": {
                "session_id": "PS-NEW",
                "generation": 5,
                "pid": os.getpid(),
                "heartbeat_at": now.isoformat(),
                "cycle": 1,
                "cycle_phase": "COMPLETED",
                "cycle_completed_at": now.isoformat(),
            },
        },
    )
    monkeypatch.setattr("app.runtime_lifecycle_coordinator.stop_fence_status", lambda: {"active": False})

    facts = rtg._collect_session_facts()

    assert facts.session_replaced is True
    assert facts.stalled_process_alive is False
    assert facts.authority_status == "SESSION_REPLACED_STALE_STATE"
    assert facts.tmux_session_state == "inactive"


def test_process_absent_state_file_never_classified_running(monkeypatch):
    import app.runtime_truth_graph as rtg

    now = datetime(2026, 8, 6, 5, 0, tzinfo=timezone.utc)
    state = {
        "date": "2026-08-06",
        "status": "PAPER_SESSION_RUNNING",
        "pid": 999999,
        "cycle": 3,
        "runtime_session_id": "PS-DEAD",
        "runtime_generation": 2,
        "updated_at": now.isoformat(),
    }
    monkeypatch.setattr(rtg, "_read_json_read_only", lambda name, default=None: state if name == "paper_session_state.json" else default)
    monkeypatch.setattr(rtg, "_now_utc", lambda: now)
    monkeypatch.setattr(
        "app.runtime_lifecycle_coordinator.active_runtime_lease",
        lambda: {"active": False, "status": "LEASE_PROCESS_IDENTITY_INVALID", "lease": {}},
    )
    monkeypatch.setattr("app.runtime_lifecycle_coordinator.stop_fence_status", lambda: {"active": False})

    facts = rtg._collect_session_facts()

    assert facts.process_active_now is False
    assert facts.tmux_session_state == "inactive"
    assert facts.authority_status == "PROCESS_ABSENT_STALE_STATE"
