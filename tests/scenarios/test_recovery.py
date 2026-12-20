import time


def test_fake_provider_disconnect_reconnects_and_resubscribes(engine):
    engine.start("--test-controls")
    first = engine.running()
    engine.inject("disconnect")
    recovered = engine.wait(lambda s: s["healthy"] and s["restart_count"] >= 1)
    assert recovered["pid"] == first["pid"]
    assert recovered["subscription"] == ["FAKE"]
    assert recovered["recovery"] == "RECOVERED"
    assert recovered["failure_class"] == "TEMPORARY_PROVIDER"


def test_forced_temporary_failure_recovers_with_backoff(engine):
    engine.start("--test-controls")
    first = engine.running()
    engine.inject("failure", attempts=2)
    recovered = engine.wait(lambda s: s["healthy"] and s["restart_count"] >= 3)
    assert recovered["pid"] == first["pid"]
    assert recovered["recovery"] == "RECOVERED"


def test_initial_connection_failure_recovers(engine):
    engine.start("--fake-failures", "2")
    assert engine.running()["restart_count"] == 2


def test_supervised_task_exception_restarts_internal_task_only(engine):
    engine.start("--test-controls")
    first = engine.running()
    engine.inject("task")
    state = engine.wait(lambda s: s["healthy"] and s["restart_count"] == 1)
    assert state["pid"] == first["pid"]
    assert state["failure_class"] == "TASK_ERROR"
    assert "CONTROLLED_TASK_FAILURE" in state["last_error"]


def test_retry_exhaustion_pauses_then_explicit_fake_recovery_resumes(engine):
    engine.start("--test-controls", "--retry-limit", "2")
    first = engine.running()
    engine.inject("failure", attempts=100)
    exhausted = engine.wait(lambda s: s["recovery"].startswith("EXHAUSTED"))
    assert exhausted["lifecycle"] == "DEGRADED" and not exhausted["healthy"]
    time.sleep(0.35)
    assert engine.status()["restart_count"] == exhausted["restart_count"] == 2
    engine.start()  # Repeated start must not reset an exhausted owner's policy.
    assert engine.status()["restart_count"] == 2
    engine.inject("recover")
    recovered = engine.running()
    assert recovered["pid"] == first["pid"]
    assert recovered["recovery"] == "RECOVERED"


def test_stop_remains_available_during_backoff_or_exhaustion(engine):
    engine.start("--fake-failures", "100", "--retry-limit", "1")
    engine.wait(lambda s: s["recovery"].startswith("EXHAUSTED"))
    assert engine.cli("stop")[0]["process"] == "STOPPED"


def test_test_fault_controls_are_disabled_normally(engine):
    from nse_v2.status import request

    engine.start()
    first = engine.running()
    result = request(engine.config, "inject", fault="task")
    assert result["request_error"] == "UNSUPPORTED_ACTION"
    assert engine.status()["pid"] == first["pid"]
