from __future__ import annotations

import json
import locale
import os
import sys
import threading
import types
from datetime import datetime, timezone
from pathlib import Path

import pytest

from app import instruments, storage, strategy_intelligence, universe
from app import offline_acceptance as offline


FIXED_NOW = datetime(2026, 7, 13, 4, 0, tzinfo=timezone.utc)


@pytest.mark.parametrize("exceptional_exit", [False, True])
def test_offline_context_restores_exact_master_paths_and_dedup_cache(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    exceptional_exit: bool,
) -> None:
    sentinel_instruments = tmp_path / "sentinel-instruments.csv"
    sentinel_universe = tmp_path / "sentinel-universe.csv"
    previous_cache = dict(strategy_intelligence._SAME_CANDLE_SEEN)
    monkeypatch.setattr(instruments, "MASTER_PATH", sentinel_instruments)
    monkeypatch.setattr(universe, "MASTER_PATH", sentinel_universe)
    strategy_intelligence._SAME_CANDLE_SEEN.clear()
    strategy_intelligence._SAME_CANDLE_SEEN.update(
        {"existing-key": "existing-value"}
    )

    class ExpectedProbeError(RuntimeError):
        pass

    try:
        if exceptional_exit:
            with pytest.raises(ExpectedProbeError):
                with offline.isolated_offline_environment() as root:
                    offline.install_offline_fixtures(root, offline.offline_cfg())
                    offline._patch_runtime(offline.offline_cfg())
                    raise ExpectedProbeError("exercise exception teardown")
        else:
            with offline.isolated_offline_environment() as root:
                offline.install_offline_fixtures(root, offline.offline_cfg())
                offline._patch_runtime(offline.offline_cfg())

        assert instruments.MASTER_PATH == sentinel_instruments
        assert universe.MASTER_PATH == sentinel_universe
        assert strategy_intelligence._SAME_CANDLE_SEEN == {
            "existing-key": "existing-value"
        }
    finally:
        strategy_intelligence._SAME_CANDLE_SEEN.clear()
        strategy_intelligence._SAME_CANDLE_SEEN.update(previous_cache)


def test_pytest_process_environment_is_timezone_locale_hash_and_bytecode_controlled() -> None:
    assert os.environ["TZ"] == "UTC"
    assert os.environ["PYTHONHASHSEED"] == "0"
    assert os.environ["PYTHONDONTWRITEBYTECODE"] == "1"
    assert "nse-pytest-bytecode" in os.environ["PYTHONPYCACHEPREFIX"]
    assert sys.pycache_prefix == os.environ["PYTHONPYCACHEPREFIX"]
    assert sys.dont_write_bytecode is True
    assert locale.setlocale(locale.LC_ALL) in {"C", "C.UTF-8"}


def test_deterministic_pid_process_and_host_fixtures_are_stable(
    deterministic_pid: int,
    deterministic_process_identity: dict[str, object],
    deterministic_host_facts: dict[str, str],
) -> None:
    assert deterministic_pid == 424242
    assert deterministic_process_identity == {
        "pid": 424242,
        "parent_pid": 424241,
        "process_start_token": "pytest-deterministic-process",
    }
    assert deterministic_host_facts == {
        "hostname": "nse-pytest-host",
        "platform_node": "nse-pytest-host",
        "user": "nse-pytest-user",
    }


def test_source_cache_manifest_detects_bytecode_or_cache_residue(tmp_path: Path) -> None:
    import conftest

    source_root = tmp_path / "source"
    cache_dir = source_root / "pkg" / "__pycache__"
    source_root.mkdir()
    before = conftest._source_cache_manifest((source_root,))

    cache_dir.mkdir(parents=True)
    (cache_dir / "module.cpython-312.pyc").write_bytes(b"bytecode")
    after = conftest._source_cache_manifest((source_root,))

    assert before == {}
    assert "pkg/__pycache__" in after
    assert "pkg/__pycache__/module.cpython-312.pyc" in after


def test_pytest_hash_seed_contract_reexecs_once_when_seed_is_uncontrolled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from tests.pytest_bootstrap import pytest_cache_isolation

    captured: dict[str, object] = {}

    def fake_execvpe(executable: str, argv: list[str], env: dict[str, str]) -> None:
        captured["executable"] = executable
        captured["argv"] = argv
        captured["env"] = env
        raise SystemExit(99)

    monkeypatch.delenv("PYTHONHASHSEED", raising=False)
    monkeypatch.delenv("NSE_PYTEST_HASHSEED_REEXECED", raising=False)
    monkeypatch.setattr(pytest_cache_isolation.os, "execvpe", fake_execvpe)

    with pytest.raises(SystemExit) as exc:
        pytest_cache_isolation.ensure_hash_seed_or_reexec(["tests/example.py", "-q"])

    assert exc.value.code == 99
    assert captured["executable"] == sys.executable
    assert captured["argv"] == [sys.executable, "-m", "pytest", "tests/example.py", "-q"]
    env = captured["env"]
    assert isinstance(env, dict)
    assert env["PYTHONHASHSEED"] == "0"
    assert env["NSE_PYTEST_HASHSEED_REEXECED"] == "true"


def test_offline_fixture_is_repeatable_with_one_injected_utc_clock(
    tmp_path: Path,
) -> None:
    import app.final30_mutation_service as final30_mutation_service
    import app.final30_truth as final30_truth

    cfg = offline.offline_cfg()
    roots = (tmp_path / "first", tmp_path / "second")
    snapshots: list[dict[str, object]] = []
    truth_clock = final30_truth._now_utc
    mutation_clock = final30_mutation_service._now

    for root in roots:
        with offline.isolated_offline_environment():
            offline.install_offline_fixtures(root, cfg, now=FIXED_NOW)
            snapshots.append(
                {
                    name: json.loads((root / name).read_text(encoding="utf-8"))
                    for name in (
                        "daily_state.json",
                        "dhan_candle_cache.json",
                        "dhan_ltp_cache.json",
                        "final_30_today.json",
                        "market_snapshots.json",
                        "mode_state.json",
                    )
                }
            )

    assert snapshots[0] == snapshots[1]
    assert final30_truth._now_utc is truth_clock
    assert final30_mutation_service._now is mutation_clock


@pytest.mark.parametrize("module_was_present", [False, True])
def test_websocket_test_fixture_restores_prior_module_identity(
    module_was_present: bool,
) -> None:
    from app import position_monitor as pm
    import tests.test_open_position_ws_runtime_wiring as ws_tests

    missing = object()
    previous_module = sys.modules.get("websocket", missing)
    previous_bridge = pm._DHAN_WS_BRIDGE
    sentinel_module = types.ModuleType("websocket-test003-sentinel")
    if module_was_present:
        sys.modules["websocket"] = sentinel_module
    else:
        sys.modules.pop("websocket", None)
    fixture = ws_tests._stop_test_dhan_ws_reader.__wrapped__()
    try:
        next(fixture)
        sys.modules.pop("websocket", None)
        ws_tests._install_websocket_mock()
        assert "websocket" in sys.modules
        with pytest.raises(StopIteration):
            next(fixture)
        if module_was_present:
            assert sys.modules["websocket"] is sentinel_module
        else:
            assert "websocket" not in sys.modules
        assert pm._DHAN_WS_BRIDGE is previous_bridge
    finally:
        try:
            fixture.close()
        finally:
            pm._DHAN_WS_BRIDGE._stop_runtime()
            pm._DHAN_WS_BRIDGE = previous_bridge
            if previous_module is missing:
                sys.modules.pop("websocket", None)
            else:
                sys.modules["websocket"] = previous_module


def test_bridge_reset_stops_and_joins_only_the_owned_reader() -> None:
    from app import position_monitor as pm

    class ProbeBridge:
        def __init__(self) -> None:
            self.release = threading.Event()
            self.started = threading.Event()
            self.stop_called = False
            self.thread = threading.Thread(
                target=self._run,
                name="test003-owned-reset-reader",
                daemon=False,
            )
            self.thread.start()
            assert self.started.wait(timeout=1)

        def _run(self) -> None:
            self.started.set()
            self.release.wait()

        def _stop_runtime(self) -> None:
            self.stop_called = True
            self.release.set()
            self.thread.join(timeout=1)

    previous_bridge = pm._DHAN_WS_BRIDGE
    probe = ProbeBridge()
    unrelated_release = threading.Event()
    unrelated_started = threading.Event()

    def run_unrelated() -> None:
        unrelated_started.set()
        unrelated_release.wait()

    unrelated = threading.Thread(
        target=run_unrelated,
        name="test003-unrelated-reader",
        daemon=False,
    )
    unrelated.start()
    assert unrelated_started.wait(timeout=1)
    try:
        pm._DHAN_WS_BRIDGE = probe
        pm._reset_dhan_ws_bridge()

        assert probe.stop_called is True
        assert probe.thread.is_alive() is False
        assert pm._DHAN_WS_BRIDGE is not probe
        assert unrelated.is_alive() is True
    finally:
        probe.release.set()
        probe.thread.join(timeout=1)
        unrelated_release.set()
        unrelated.join(timeout=1)
        pm._DHAN_WS_BRIDGE._stop_runtime()
        pm._DHAN_WS_BRIDGE = previous_bridge


def test_bridge_reset_joins_reader_that_unblocks_only_when_client_closes() -> None:
    from app import position_monitor as pm
    from app.dhan_live_tick_adapter import DhanFeedCredentials, DhanLiveTickAdapter

    class BlockingWebSocket:
        def __init__(self) -> None:
            self.closed = threading.Event()
            self.recv_started = threading.Event()

        def send(self, _payload) -> None:
            return None

        def recv(self):
            self.recv_started.set()
            self.closed.wait()
            return None

        def close(self) -> None:
            self.closed.set()

    client = BlockingWebSocket()
    adapter = DhanLiveTickAdapter(
        enabled=True,
        websocket_factory=lambda _url: client,
        credential_provider=lambda: DhanFeedCredentials(
            client_id="test-client",
            access_token="test-token",
        ),
    )
    assert adapter.connect()["status"] == "CONNECTED"
    adapter.start_reader()
    reader = adapter._reader_thread
    assert reader is not None
    assert client.recv_started.wait(timeout=1)

    previous_bridge = pm._DHAN_WS_BRIDGE
    bridge = pm._DhanWsRuntimeBridge()
    bridge._adapter = adapter
    bridge._connected = True
    try:
        pm._DHAN_WS_BRIDGE = bridge
        pm._reset_dhan_ws_bridge()

        assert client.closed.is_set()
        assert reader.is_alive() is False
        assert pm._DHAN_WS_BRIDGE is not bridge
    finally:
        client.closed.set()
        reader.join(timeout=1)
        pm._DHAN_WS_BRIDGE._stop_runtime()
        pm._DHAN_WS_BRIDGE = previous_bridge
