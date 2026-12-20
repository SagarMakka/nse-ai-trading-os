import os

import pytest

if os.name == "nt":
    pytest.skip("POSIX runtime scenario suite", allow_module_level=True)

import json
import signal
import sqlite3
import subprocess
import time
import sys

from nse_v2.status import acquire_owner, owner_present


def counts(engine):
    with sqlite3.connect(engine.config.database) as db:
        return (
            db.execute("SELECT * FROM controls").fetchall(),
            db.execute("SELECT * FROM sessions").fetchall(),
            db.execute("SELECT * FROM events").fetchall(),
        )


def test_fresh_start_and_real_status(engine):
    before, _ = engine.cli("status")
    assert before["process"] == "STOPPED" and before["database"] == "ABSENT"
    assert not engine.config.state_dir.exists()  # Status does not bootstrap runtime files.
    engine.start()
    state = engine.running()
    os.kill(state["pid"], 0)
    assert state["lifecycle"] == "RUNNING"
    assert state["database"] == "READY"
    assert state["provider"] == "FAKE_CONNECTED"
    assert state["subscription"] == ["FAKE"] or state["subscription"] == ("FAKE",)
    assert state["event_count"] > 0
    assert state["trading_enabled"] is False


def test_repeated_start_does_not_modify_healthy_runtime(engine):
    engine.start()
    first = engine.running()
    before = counts(engine)
    second = engine.start("--fake-failures", "100", "--event-retention", "4")
    assert second["pid"] == first["pid"] and second["session"] == first["session"]
    assert second["restart_count"] == 0
    assert counts(engine) == before


def test_eight_simultaneous_starts_have_one_owner(engine):
    commands = [subprocess.Popen(
        engine.command("start"), cwd=engine.config.state_dir.parent,
        env=engine.env, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    ) for _ in range(8)]
    replies = []
    try:
        for command in commands:
            stdout, stderr = command.communicate(timeout=10)
            assert command.returncode == 0, (stdout, stderr)
            replies.append(json.loads(stdout))
        state = engine.running()
        assert {r["pid"] for r in replies} == {state["pid"]}
        assert acquire_owner(engine.config, create=False) is None
        assert len(counts(engine)[1]) == 1
    finally:
        for command in commands:
            if command.poll() is None:
                command.kill()
                command.wait()


def test_start_while_bootstrapping_does_not_duplicate(engine):
    first = engine.start("--connect-delay", "0.8")
    assert first["lifecycle"] == "WAITING"
    second = engine.start()
    assert second["pid"] == first["pid"]
    assert second["session"] == first["session"]
    engine.running()


def test_clean_stop_and_repeated_stop(engine):
    engine.start()
    engine.running()
    result, _ = engine.cli("stop")
    assert result["process"] == "STOPPED" and not result["healthy"]
    assert not engine.config.socket.exists()
    assert counts(engine)[0] == [(1, 0)]
    assert counts(engine)[1][0][-1] == "CLEAN_STOP"
    assert engine.cli("stop")[0]["process"] == "STOPPED"


def test_restart_after_clean_stop_preserves_database(engine):
    engine.start()
    first = engine.running()
    engine.cli("stop")
    engine.start()
    second = engine.running()
    assert second["pid"] != first["pid"]
    assert second["session"] != first["session"]
    assert second["recovered_sessions"] == 0
    assert len(counts(engine)[1]) == 2


def test_sigkill_recovers_db_and_releases_os_ownership(engine):
    engine.start()
    first = engine.running()
    old = counts(engine)
    engine.crash()
    dead, _ = engine.cli("status")
    assert dead["process"] == "STOPPED" and dead["healthy"] is False
    assert dead["session"]["ended_at"] is None  # Persisted ACTIVE does not mean alive.
    assert counts(engine) == old
    engine.start()
    recovered = engine.running()
    assert recovered["pid"] != first["pid"]
    assert recovered["recovered_sessions"] == 1
    assert counts(engine)[1][0][-1] == "CRASH_RECOVERED"
    assert counts(engine)[2][0] == old[2][0]


def test_process_dies_during_bootstrap_then_can_restart(engine):
    engine.start("--connect-delay", "2")
    engine.crash()
    engine.start()
    assert engine.running()["recovered_sessions"] == 1


def test_hung_owner_never_reports_healthy_or_spawns_duplicate(engine):
    engine.start()
    pid = engine.running()["pid"]
    os.kill(pid, signal.SIGSTOP)
    try:
        state, _ = engine.cli("status")
        assert state["process"] == "OWNER_PRESENT_UNRESPONSIVE"
        assert state["healthy"] is False
        engine.start()
        assert len(counts(engine)[1]) == 1
    finally:
        os.kill(pid, signal.SIGCONT)
    assert engine.running()["pid"] == pid


def test_lock_file_contents_and_old_session_cannot_claim_liveness(engine):
    engine.start()
    engine.running()
    engine.cli("stop")
    engine.config.lock.write_text("stale PID 1; RUNNING; heartbeat fresh")
    with sqlite3.connect(engine.config.database) as db:
        db.execute("UPDATE sessions SET ended_at=NULL,end_reason=NULL")
        db.execute("UPDATE controls SET desired_running=1")
    assert engine.cli("status")[0]["process"] == "STOPPED"
    engine.start()
    assert engine.running()["recovered_sessions"] == 1


def test_local_status_screen_is_one_understandable_surface(engine):
    engine.start()
    engine.running()
    command = engine.command("status")
    command.remove("--json")
    result = subprocess.run(command, cwd=engine.config.state_dir.parent, env=engine.env,
                            text=True, capture_output=True, timeout=5)
    assert result.returncode == 0
    assert [line.split()[0] for line in result.stdout.splitlines()] == [
        "PROCESS", "LIFECYCLE", "DATABASE", "PROVIDER", "SESSION_PHASE", "SESSION_STATE", "MODE", "EDGE_GATE", "AUTO_ENTRY", "DATA", "CANDLES_1M", "CANDLES_5M", "SESSION", "LAST_ERROR", "RECOVERY", "UPTIME"
    ]


@pytest.mark.parametrize("fault", ["corrupt", "version", "migration", "schema", "controls"])
def test_invalid_database_fails_clearly_without_owner(engine, fault):
    engine.start()
    engine.running()
    engine.cli("stop")
    if fault == "corrupt":
        engine.config.database.write_bytes(b"This is not a SQLite database")
    else:
        with sqlite3.connect(engine.config.database) as db:
            statements = {
                "version": "UPDATE schema_migrations SET version=99",
                "migration": "UPDATE schema_migrations SET checksum='wrong'",
                "schema": "DROP TABLE events",
                "controls": "DELETE FROM controls",
            }
            db.execute(statements[fault])
    result, code = engine.cli("start", check=False)
    assert code == 1 and result["healthy"] is False and result["error"]
    assert engine.status()["process"] == "STOPPED"
    assert engine.cli("status", check=False)[0]["database"] == "ERROR"


def test_non_socket_endpoint_fails_without_deleting_user_file(engine):
    engine.config.state_dir.mkdir()
    engine.config.socket.write_text("user-owned file")
    result, code = engine.cli("start", check=False)
    assert code == 1 and "NOT_A_SOCKET" in result["error"]
    assert engine.config.socket.read_text() == "user-owned file"
    assert engine.status()["process"] == "STOPPED"


def test_start_recovers_when_previous_owner_dies_before_socket_bootstrap(engine):
    engine.config.state_dir.mkdir()
    # A real temporary OS owner dies before publishing a status socket.
    code = "import fcntl,sys,time; f=open(sys.argv[1],'w'); fcntl.flock(f,2); time.sleep(.4)"
    previous = subprocess.Popen([sys.executable, "-c", code, str(engine.config.lock)], env=engine.env)
    try:
        deadline = time.monotonic() + 2
        while not owner_present(engine.config) and time.monotonic() < deadline:
            time.sleep(0.005)
        assert owner_present(engine.config)
        engine.start()
        assert engine.running()["restart_count"] == 0
    finally:
        previous.wait(timeout=3)
