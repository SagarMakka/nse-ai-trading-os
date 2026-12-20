from __future__ import annotations

import os
import subprocess
from contextlib import contextmanager
from threading import Event, Thread
from types import SimpleNamespace

from app import storage


def _tmp_state(monkeypatch, tmp_path):
    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()


def test_starting_lease_blocks_duplicate_start(monkeypatch, tmp_path):
    _tmp_state(monkeypatch, tmp_path)
    import app.runtime_lifecycle_coordinator as coord

    coord.reserve_starting_lease(command="nse-paper-session --interval-seconds 60")
    monkeypatch.setattr(coord, "_start_tmux", lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("tmux should not start")))

    out = coord.start_paper_session(reason="TEST_DUPLICATE")

    assert out["launched"] is False
    assert out["reason"] == "LEASE_STARTING"


def test_active_session_loop_status_blocks_nested_start_as_already_running(monkeypatch, tmp_path):
    _tmp_state(monkeypatch, tmp_path)
    import app.runtime_lifecycle_coordinator as coord

    lease = coord.reserve_starting_lease(command="nse-paper-session --interval-seconds 60")
    identity = coord.process_identity(os.getpid())
    lease.update(
        {
            "status": "PAPER_SESSION_READY",
            "pid": os.getpid(),
            "process_identity": identity["identity"],
            "process_start_time": identity["process_start_time"],
            "executable": identity["executable"],
            "expires_at": coord._iso(coord._now() + coord.timedelta(seconds=60)),
        }
    )
    storage.write_json(coord.RUNTIME_LEASE_FILE, lease)
    monkeypatch.setattr(coord, "_start_tmux", lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("tmux should not start")))

    active = coord.active_runtime_lease()
    out = coord.start_paper_session(reason="WAR_ROOM_SESSION_START")

    assert active["active"] is True
    assert out["launched"] is False
    assert out["status"] == "PAPER_SESSION_ALREADY_RUNNING"
    assert out["reason"] == "PAPER_SESSION_ALREADY_RUNNING"


def test_pid_reuse_invalidates_active_lease_and_blocks_start(monkeypatch, tmp_path):
    _tmp_state(monkeypatch, tmp_path)
    import app.runtime_lifecycle_coordinator as coord

    lease = coord.reserve_starting_lease(command="nse-paper-session")
    lease.update(
        {
            "status": "RUNNING",
            "pid": 12345,
            "process_identity": "old-identity",
            "process_start_time": "100",
        }
    )
    storage.write_json(coord.RUNTIME_LEASE_FILE, lease)
    monkeypatch.setattr(
        coord,
        "process_identity",
        lambda pid: {
            "pid": pid,
            "alive": True,
            "identity": "new-identity",
            "process_start_time": "200",
        },
    )
    monkeypatch.setattr(coord, "_start_tmux", lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("tmux should not start")))

    active = coord.active_runtime_lease()
    blocked = coord.start_paper_session(reason="TEST_PID_REUSE")

    assert active["active"] is False
    assert active["status"] == "LEASE_PROCESS_IDENTITY_INVALID"
    assert blocked["launched"] is False
    assert blocked["reason"] == "LEASE_PROCESS_IDENTITY_INVALID"


def test_approval_without_active_session_is_blocked(monkeypatch, tmp_path):
    _tmp_state(monkeypatch, tmp_path)
    import app.runtime_lifecycle_coordinator as coord

    out = coord.start_auto_approval_for_active_session(reason="TEST")

    assert out["ok"] is False
    assert out["blocked"] is True
    assert out["status"] == "PAPER_AUTO_APPROVAL_NOT_STARTED_NO_ACTIVE_SESSION"


def test_session_start_failure_rolls_back_lease_and_approval(monkeypatch, tmp_path):
    _tmp_state(monkeypatch, tmp_path)
    import app.runtime_lifecycle_coordinator as coord

    monkeypatch.setattr(coord, "_active_or_blocking_processes", lambda: {"blocked": False})
    monkeypatch.setattr(
        coord,
        "_start_tmux",
        lambda *_args, **_kwargs: subprocess.CompletedProcess(["tmux"], 1, "", "boom"),
    )

    out = coord.start_paper_session(reason="TEST_FAILURE")
    lease = storage.read_json(coord.RUNTIME_LEASE_FILE, {})
    approval = storage.read_json(coord.AUTO_APPROVAL_FILE, {})

    assert out["status"] == "PAPER_SESSION_START_FAILED"
    assert out["compensation"] == "APPROVAL_STOPPED_AND_LEASE_RELEASED"
    assert lease["status"] == "STOPPED"
    assert lease["stop_reason"] == "session_start_failed"
    assert approval["enabled"] is False
    assert approval["reason"] == "session_start_failed_rollback"


def test_session_start_without_process_binding_is_not_launched(monkeypatch, tmp_path):
    _tmp_state(monkeypatch, tmp_path)
    import app.runtime_lifecycle_coordinator as coord

    monkeypatch.setattr(coord, "_active_or_blocking_processes", lambda: {"blocked": False})
    monkeypatch.setattr(
        coord,
        "_start_tmux",
        lambda *_args, **_kwargs: subprocess.CompletedProcess(["tmux"], 0, "", ""),
    )
    monkeypatch.setattr(coord, "_tmux_pane_pid", lambda *_args, **_kwargs: None)

    out = coord.start_paper_session(reason="TEST_UNBOUND_START", activate_approval=True)
    lease = storage.read_json(coord.RUNTIME_LEASE_FILE, {})
    approval = storage.read_json(coord.AUTO_APPROVAL_FILE, {})

    assert out["launched"] is False
    assert out["status"] == "PAPER_SESSION_START_UNBOUND"
    assert lease["status"] == "STOPPED"
    assert lease["stop_reason"] == "session_start_unbound"
    assert approval["enabled"] is False
    assert approval["reason"] == "session_start_unbound_rollback"


def test_non_dry_start_enters_lifecycle_admission_lock(monkeypatch, tmp_path):
    _tmp_state(monkeypatch, tmp_path)
    import app.runtime_lifecycle_coordinator as coord

    entered: list[bool] = []

    @contextmanager
    def admission_lock():
        entered.append(True)
        yield

    monkeypatch.setattr(coord, "lifecycle_admission_lock", admission_lock)
    monkeypatch.setattr(
        coord,
        "_active_or_blocking_processes",
        lambda: {"blocked": True, "reason": "TEST_BLOCKER"},
    )

    out = coord.start_paper_session(reason="TEST_ADMISSION_LOCK")

    assert entered == [True]
    assert out["launched"] is False


def test_state_root_write_denial_returns_fail_closed_lifecycle_status(monkeypatch, tmp_path):
    _tmp_state(monkeypatch, tmp_path)
    import app.runtime_lifecycle_coordinator as coord

    @contextmanager
    def denied_lock():
        raise storage.StateRootSafetyError("read-only state context refused write")
        yield

    monkeypatch.setattr(coord, "lifecycle_admission_lock", denied_lock)

    started = coord.start_paper_session(reason="TEST_STATE_ROOT_DENIED")
    stopped = coord.stop_paper_session(reason="TEST_STATE_ROOT_DENIED")

    assert started == {
        "status": "PAPER_SESSION_NOT_STARTED_ADMISSION_LOCK_UNAVAILABLE",
        "requested": True,
        "launched": False,
        "error_type": "StateRootSafetyError",
    }
    assert stopped == {
        "status": "PAPER_SESSION_STOP_BLOCKED_ADMISSION_LOCK_UNAVAILABLE",
        "stop_returncode": None,
        "waited_seconds": 0,
        "kill_tmux_requested": True,
        "error_type": "StateRootSafetyError",
    }


def test_lifecycle_admission_lock_serializes_threads(monkeypatch, tmp_path):
    _tmp_state(monkeypatch, tmp_path)
    import app.runtime_lifecycle_coordinator as coord

    first_acquired = Event()
    second_attempted = Event()
    second_acquired = Event()
    release_first = Event()

    def first() -> None:
        with coord.lifecycle_admission_lock():
            first_acquired.set()
            assert release_first.wait(timeout=2)

    def second() -> None:
        second_attempted.set()
        with coord.lifecycle_admission_lock():
            second_acquired.set()

    first_thread = Thread(target=first)
    second_thread = Thread(target=second)
    first_thread.start()
    assert first_acquired.wait(timeout=2)
    second_thread.start()
    assert second_attempted.wait(timeout=2)
    assert second_acquired.wait(timeout=0.1) is False
    release_first.set()
    first_thread.join(timeout=2)
    second_thread.join(timeout=2)

    assert not first_thread.is_alive()
    assert not second_thread.is_alive()
    assert second_acquired.is_set()


def test_failed_stop_does_not_release_runtime_lease(monkeypatch, tmp_path):
    _tmp_state(monkeypatch, tmp_path)
    import app.runtime_lifecycle_coordinator as coord

    lease = coord.reserve_starting_lease(command="nse-paper-session")
    lease.update({"status": "RUNNING", "generation": 7, "pid": 4242, "process_identity": "old"})
    storage.write_json(coord.RUNTIME_LEASE_FILE, lease)
    monkeypatch.setattr(
        coord.subprocess,
        "run",
        lambda *_args, **_kwargs: subprocess.CompletedProcess(["nse-paper-session", "--stop"], 1, "", "still running"),
    )

    out = coord.stop_paper_session(reason="TEST_STOP_FAIL")
    persisted = storage.read_json(coord.RUNTIME_LEASE_FILE, {})

    assert out["status"] == "PAPER_SESSION_STOP_FAILED"
    assert out["lease_release"]["ok"] is False
    assert persisted["status"] == "SESSION_STOPPING"
    assert persisted["stop_fence"]["active"] is True
    assert persisted["generation"] == 7


def test_lifecycle_active_exposure_counts_exit_pending(monkeypatch, tmp_path):
    _tmp_state(monkeypatch, tmp_path)
    import app.runtime_lifecycle_coordinator as coord

    storage.write_json(
        "positions.json",
        [
            {"position_id": "P1", "status": "EXIT_PENDING", "mode": "PAPER"},
            {"position_id": "P2", "status": "CLOSED", "mode": "PAPER"},
        ],
    )

    assert coord._open_positions_count() == 1


def test_state_file_pid_without_identity_does_not_prove_active(monkeypatch, tmp_path):
    _tmp_state(monkeypatch, tmp_path)
    import app.paper_session_control as control

    storage.write_json("paper_session_state.json", {"status": "PAPER_SESSION_RUNNING", "pid": 999})
    monkeypatch.setattr(control, "pid_alive", lambda pid: True)

    assert control.paper_session_pid_active() is False


def test_start_wrapper_delegates_once(monkeypatch):
    import app.paper_session_control as control

    calls = []

    def fake_start(**kwargs):
        calls.append(kwargs)
        return {"status": "PAPER_SESSION_START_REQUESTED", "launched": True}

    monkeypatch.setattr("app.runtime_lifecycle_coordinator.start_paper_session", fake_start)

    out = control.start_canonical_paper_session_if_safe(reason="TEST")

    assert out["status"] == "PAPER_SESSION_START_REQUESTED"
    assert len(calls) == 1
    assert calls[0]["reason"] == "TEST"


def test_live_console_premarket_wait_does_not_consume_provider_deadline():
    from app.startup_coordinator import RepairAction, StartupDecision, StartupEvidence, StartupState
    from scripts.live_console import LiveConsole, LiveConsoleActions, LiveConsoleOptions, LiveConsoleState

    clock = {"now": 0.0}
    evidences = [
        StartupEvidence(market_open=False, market_phase="PRE_MARKET"),
        StartupEvidence(
            market_open=True,
            market_phase="OPEN",
            provider_readiness_state="PROVIDER_NOT_READY",
        ),
    ]
    decisions = [
        StartupDecision(
            state=StartupState.PRE_MARKET_SAFE,
            repair_action=RepairAction.WAIT_FOR_MARKET_OPEN,
            next_action=RepairAction.WAIT_FOR_MARKET_OPEN.value,
        ),
        StartupDecision(
            state=StartupState.PROVIDER_WARMING_UP,
            repair_action=RepairAction.RUN_PROVIDER_WARMUP,
            next_action=RepairAction.RUN_PROVIDER_WARMUP.value,
        ),
    ]
    repairs = []
    collect_calls = {"count": 0}

    def collect():
        index = min(collect_calls["count"], len(evidences) - 1)
        collect_calls["count"] += 1
        return evidences[index]

    def decide(_evidence):
        return decisions[min(collect_calls["count"] - 1, len(decisions) - 1)]

    def repair(action, _evidence, _dry_run):
        repairs.append(action)
        return {"action": action.value, "status": "OK"}

    console = LiveConsole(
        LiveConsoleOptions(max_warmup_minutes=1),
        LiveConsoleActions(
            collect_evidence=collect,
            decide=decide,
            repair=repair,
            monotonic=lambda: clock["now"],
            sleep=lambda _seconds: None,
        ),
    )

    first = console.step()
    clock["now"] = 3600.0
    second = console.step()

    assert first.snapshot.state == LiveConsoleState.WAIT_FOR_MARKET_OPEN
    assert second.snapshot.state == LiveConsoleState.PROVIDER_WARMUP
    assert second.terminal is False
    assert repairs == [RepairAction.RUN_PROVIDER_WARMUP]


def test_live_console_keyboard_interrupt_returns_130(monkeypatch):
    import scripts.live_console as console_mod

    class RaisingConsole:
        def __init__(self, _options):
            pass

        def run(self):
            raise KeyboardInterrupt

    monkeypatch.setattr(console_mod, "LiveConsole", RaisingConsole)

    assert console_mod.main(["--dry-run-once"]) == 130
