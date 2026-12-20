import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from nse_v2.config import Config
ROOT = Path(__file__).resolve().parents[1]


def _is_windows():
    return os.name == "nt"


class Engine:
    def __init__(self, state_dir):
        self.config = Config(state_dir)
        self.env = {"PATH": os.defpath, "PYTHONPATH": str(ROOT), "PYTHONDONTWRITEBYTECODE": "1"}
        self.pids = set()

    def command(self, action, *options):
        return [sys.executable, "-m", "nse_v2.cli", action,
                "--state-dir", str(self.config.state_dir), "--json", *map(str, options)]

    def cli(self, action, *options, check=True):
        result = subprocess.run(
            self.command(action, *options), cwd=ROOT, env=self.env,
            text=True, capture_output=True, timeout=10,
        )
        payload = json.loads(result.stdout)
        if payload.get("pid"):
            self.pids.add(payload["pid"])
        if check:
            assert result.returncode == 0, (result.stdout, result.stderr)
        return payload, result.returncode

    def status(self):
        from nse_v2.status import current_status

        status = current_status(self.config)
        if status.get("pid"):
            self.pids.add(status["pid"])
        return status

    def wait(self, predicate, timeout=5):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            state = self.status()
            if predicate(state):
                return state
            time.sleep(0.02)
        raise AssertionError(f"State did not converge: {self.status()}")

    def start(self, *options):
        return self.cli("start", *options)[0]

    def running(self):
        return self.wait(lambda s: s["healthy"])

    def inject(self, fault, **options):
        from nse_v2.status import request

        result = request(self.config, "inject", fault=fault, **options)
        assert "request_error" not in result, result
        return result

    def crash(self):
        pid = self.status()["pid"]
        assert pid in self.pids and pid != os.getpid()
        os.kill(pid, signal.SIGKILL)
        self.wait(lambda s: s["process"] == "STOPPED")
        return pid

    def cleanup(self):
        from nse_v2.status import owner_present

        if owner_present(self.config):
            try:
                self.cli("stop")
            except Exception:
                state = self.status()
                if state.get("pid") in self.pids:
                    os.kill(state["pid"], signal.SIGKILL)
                    self.wait(lambda s: s["process"] == "STOPPED")


@pytest.fixture
def engine(tmp_path):
    instance = Engine(tmp_path / "state")
    try:
        yield instance
    finally:
        instance.cleanup()


def pytest_collection_modifyitems(config, items):
    """Keep POSIX runtime scenarios out of the Windows research suite."""
    if not _is_windows():
        return
    skip = pytest.mark.skip(reason="POSIX runtime semantics are not executed on Windows")
    posix_runtime_files = {
        "test_foundation.py",
        "test_intelligence.py",
        "test_paper.py",
    }
    for item in items:
        path = str(item.path).replace("\\", "/")
        if (
            "/tests/scenarios/" in path
            or Path(path).name in posix_runtime_files
            or "engine" in item.fixturenames
        ):
            item.add_marker(pytest.mark.posix_runtime)
            item.add_marker(skip)
        else:
            item.add_marker(pytest.mark.platform_neutral)
