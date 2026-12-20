from __future__ import annotations

import json
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

import app.api_server as api


@pytest.fixture(autouse=True)
def _owned_api_executor_lifecycle(_mandatory_process_containment):
    """Direct route tests own one explicit application executor lifecycle."""
    api._shutdown_api_task_executor()
    try:
        yield
    finally:
        api._shutdown_api_task_executor()


def _assert_executor_quiescent() -> None:
    snapshot = api._api_task_executor_snapshot()
    assert snapshot["active_pool"] is False
    assert snapshot["retired_pool_count"] == 0
    assert snapshot["tracked_future_count"] == 0
    assert snapshot["running_future_count"] == 0
    assert snapshot["worker_threads"] == []


def test_dhan_diagnostic_route_leaves_no_executor_worker(monkeypatch) -> None:
    calls = {"provider": 0}

    def fake_refresh(*_args, **_kwargs):
        calls["provider"] += 1
        return {"status": "DRY_RUN_REFRESH"}

    monkeypatch.setattr(api, "load_config", lambda: type("Cfg", (), {"symbols": ["INFY"]})())
    monkeypatch.setattr(api, "dhan_ltp_forced_refresh_diagnostic", fake_refresh)

    response = api.paperclip_agent_brain_dhan_ltp_diagnostic_refresh(
        api.DataWarmupBody(force=True, dry_run=True)
    )
    api._shutdown_api_task_executor()

    assert json.loads(response.body)["status"] == "DRY_RUN_REFRESH"
    assert calls == {"provider": 1}
    _assert_executor_quiescent()


def test_timeout_future_remains_tracked_until_deterministic_cleanup() -> None:
    started = threading.Event()
    release = threading.Event()

    def blocked_task() -> dict[str, str]:
        started.set()
        release.wait()
        return {"status": "RELEASED"}

    try:
        result = api._run_bounded_api_task(
            "tracked-timeout",
            blocked_task,
            timeout_seconds=0.01,
            circuit_seconds=1,
        )
        assert started.is_set()
        snapshot = api._api_task_executor_snapshot()
        assert result["status"] == "API_TASK_TIMEOUT"
        assert snapshot["tracked_future_count"] == 1
        assert snapshot["running_future_count"] == 1
        assert snapshot["retired_pool_count"] == 1
    finally:
        release.set()

    api._shutdown_api_task_executor()
    _assert_executor_quiescent()


def test_executor_shutdown_reset_is_idempotent_and_recreatable() -> None:
    assert api._run_bounded_api_task(
        "first-generation",
        lambda: {"status": "FIRST"},
        timeout_seconds=0.2,
    ) == {"status": "FIRST"}

    api._shutdown_api_task_executor()
    api._shutdown_api_task_executor()
    _assert_executor_quiescent()

    assert api._run_bounded_api_task(
        "second-generation",
        lambda: {"status": "SECOND"},
        timeout_seconds=0.2,
    ) == {"status": "SECOND"}
    api._shutdown_api_task_executor()
    _assert_executor_quiescent()


def test_api_cleanup_does_not_affect_unrelated_executor() -> None:
    release = threading.Event()
    started = threading.Event()

    def unrelated_task() -> str:
        started.set()
        release.wait()
        return "UNRELATED_OK"

    with ThreadPoolExecutor(
        max_workers=1,
        thread_name_prefix="test-unrelated-executor",
    ) as unrelated:
        future = unrelated.submit(unrelated_task)
        assert started.wait(timeout=1)
        assert api._run_bounded_api_task(
            "owned-task",
            lambda: {"status": "OWNED_OK"},
            timeout_seconds=0.2,
        ) == {"status": "OWNED_OK"}

        api._shutdown_api_task_executor()

        assert future.done() is False
        release.set()
        assert future.result(timeout=1) == "UNRELATED_OK"

    _assert_executor_quiescent()


def test_bounded_timeout_circuit_recovers_without_worker_leak() -> None:
    started = threading.Event()
    release = threading.Event()

    def blocked_task() -> None:
        started.set()
        release.wait()

    try:
        timed_out = api._run_bounded_api_task(
            "circuit-regression",
            blocked_task,
            timeout_seconds=0.01,
            circuit_seconds=1,
        )
        assert started.is_set()
        circuit = api._run_bounded_api_task(
            "circuit-regression",
            lambda: {"status": "MUST_NOT_RUN"},
            timeout_seconds=0.2,
        )
        assert timed_out["status"] == "API_TASK_TIMEOUT"
        assert circuit["status"] == "API_CIRCUIT_OPEN"
    finally:
        release.set()

    api._clear_api_task_circuit("circuit-regression")
    assert api._run_bounded_api_task(
        "circuit-regression",
        lambda: {"status": "RECOVERED"},
        timeout_seconds=0.2,
    ) == {"status": "RECOVERED"}
    api._shutdown_api_task_executor()
    _assert_executor_quiescent()
