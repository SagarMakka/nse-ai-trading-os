from __future__ import annotations

import os
import ast
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

import pytest


def _containment():
    import nse_test_containment

    return nse_test_containment


def _fake_repository(tmp_path: Path) -> Path:
    repository = tmp_path / "repository"
    for name in ("data", "logs", "reports"):
        (repository / name).mkdir(parents=True)
    return repository


def test_unapproved_subprocess_launch_is_denied() -> None:
    containment = _containment()

    with pytest.raises(containment.TestContainmentError, match="not allowlisted"):
        subprocess.run(
            [sys.executable, "-c", "print('must-not-run')"],
            check=False,
            capture_output=True,
            text=True,
        )


def test_direct_socket_access_is_denied_without_network(
    tmp_path: Path,
) -> None:
    containment = _containment()
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        with tempfile.TemporaryDirectory(prefix="nse-sock-") as short_root:
            with pytest.raises(containment.TestContainmentError, match="network"):
                sock.connect(str(Path(short_root) / "absent.sock"))
    finally:
        sock.close()


@pytest.mark.parametrize("provider", ["dhan", "zerodha"])
def test_provider_transport_resolution_is_denied_without_dns(provider: str) -> None:
    containment = _containment()

    with pytest.raises(
        containment.TestContainmentError,
        match=rf"network.*{provider}|network",
    ):
        socket.getaddrinfo(
            "127.0.0.1",
            443,
            type=socket.SOCK_STREAM,
            flags=socket.AI_NUMERICHOST | socket.AI_NUMERICSERV,
        )


def test_direct_canonical_sqlite_access_is_denied_in_fake_repository(
    tmp_path: Path,
) -> None:
    containment = _containment()
    repository = _fake_repository(tmp_path)
    database = repository / "data" / "execution_lifecycle.sqlite"
    sqlite3.connect(database).close()

    with containment.temporary_protected_repository(repository):
        with pytest.raises(containment.TestContainmentError, match="SQLite"):
            sqlite3.connect(database)

        uri = f"file:{database}?mode=ro&immutable=1"
        with pytest.raises(containment.TestContainmentError, match="SQLite"):
            sqlite3.connect(uri, uri=True)


def test_inherited_production_descriptor_is_rejected(
    tmp_path: Path,
) -> None:
    containment = _containment()
    repository = _fake_repository(tmp_path)
    log_path = repository / "logs" / "paper_session.log"
    descriptor = os.open(log_path, os.O_WRONLY | os.O_CREAT, 0o600)
    os.set_inheritable(descriptor, True)
    try:
        with containment.temporary_protected_repository(repository):
            with containment.allow_test_subprocess("python"):
                with pytest.raises(
                    containment.TestContainmentError,
                    match="descriptor|pass_fds",
                ):
                    subprocess.run(
                        [sys.executable, "-c", "import os; os.write(3, b'x')"],
                        pass_fds=(descriptor,),
                        check=False,
                    )
    finally:
        os.close(descriptor)


def test_surviving_child_is_terminated_and_reported() -> None:
    containment = _containment()
    with containment.allow_test_subprocess("python"):
        child = subprocess.Popen(
            [
                sys.executable,
                "-c",
                "import signal,sys; print('ready', flush=True); signal.pause()",
            ],
            stdout=subprocess.PIPE,
            text=True,
        )
    assert child.stdout is not None
    assert child.stdout.readline().strip() == "ready"

    survivors = containment.cleanup_current_test_children()

    assert child.poll() is not None
    assert any(str(child.pid) in survivor for survivor in survivors)


def test_surviving_background_thread_is_detected_and_can_be_cleaned() -> None:
    containment = _containment()
    baseline = containment.snapshot_threads()
    release = threading.Event()
    thread = threading.Thread(
        target=release.wait,
        name="test-002-deliberate-survivor",
        daemon=True,
    )
    thread.start()
    try:
        survivors = containment.find_surviving_threads(baseline, join_timeout=0)
        assert any(item.name == thread.name for item in survivors)
    finally:
        release.set()
        thread.join(timeout=1)
    assert not thread.is_alive()


def test_production_log_write_is_denied_in_fake_repository(
    tmp_path: Path,
) -> None:
    containment = _containment()
    repository = _fake_repository(tmp_path)

    with containment.temporary_protected_repository(repository):
        with pytest.raises(containment.TestContainmentError, match="production-state"):
            (repository / "logs" / "position_monitor.log").write_text(
                "must-not-write",
                encoding="utf-8",
            )


def test_explicitly_allowlisted_temporary_python_subprocess(
    tmp_path: Path,
) -> None:
    containment = _containment()
    output = tmp_path / "child.txt"

    with containment.allow_test_subprocess("python"):
        result = subprocess.run(
            [
                sys.executable,
                "-c",
                "from pathlib import Path; import os; "
                "Path(os.environ['NSE_STATE_ROOT'], 'child.txt').write_text('safe')",
            ],
            check=False,
            capture_output=True,
            text=True,
        )

    assert result.returncode == 0, result.stderr
    isolated_output = Path(os.environ["NSE_STATE_ROOT"]) / output.name
    assert isolated_output.read_text(encoding="utf-8") == "safe"


def test_explicitly_allowlisted_temporary_sqlite(tmp_path: Path) -> None:
    database = tmp_path / "temporary.sqlite"

    with sqlite3.connect(database) as connection:
        connection.execute("CREATE TABLE proof (value TEXT NOT NULL)")
        connection.execute("INSERT INTO proof VALUES ('safe')")

    with sqlite3.connect(database) as connection:
        assert connection.execute("SELECT value FROM proof").fetchone() == ("safe",)


def test_subprocess_allowlist_context_restores_default_deny() -> None:
    containment = _containment()
    with containment.allow_test_subprocess("python"):
        result = subprocess.run(
            [sys.executable, "-c", "print('safe')"],
            check=False,
            capture_output=True,
            text=True,
        )
    assert result.stdout.strip() == "safe"

    with pytest.raises(containment.TestContainmentError, match="not allowlisted"):
        subprocess.run(
            [sys.executable, "-c", "print('must-not-run')"],
            check=False,
        )


def test_direct_original_popen_and_os_process_bypasses_are_denied() -> None:
    containment = _containment()
    root_conftest = sys.modules["conftest"]

    with pytest.raises(containment.TestContainmentError, match="not allowlisted"):
        root_conftest._ORIGINAL_POPEN(  # noqa: SLF001 - deliberate bypass probe
            [sys.executable, "-c", "print('must-not-run')"]
        )
    with pytest.raises(containment.TestContainmentError, match="OS process"):
        os.system("true")


def test_containment_is_installed_for_collection_and_child_python() -> None:
    conftest_source = (Path(__file__).parent / "conftest.py").read_text(
        encoding="utf-8"
    )
    bootstrap_source = (
        Path(__file__).parent / "pytest_bootstrap" / "sitecustomize.py"
    ).read_text(encoding="utf-8")

    assert "install_test_containment" in conftest_source
    assert "install_test_containment" in bootstrap_source
    assert "NSE_TEST_MODE" in bootstrap_source
    assert "NSE_ALLOW_NETWORK" not in conftest_source
    assert "NSE_ALLOW_SUBPROCESS" not in conftest_source


def test_every_existing_subprocess_test_module_has_an_explicit_profile() -> None:
    test_root = Path(__file__).parent
    excluded = {
        test_root / "conftest.py",
        Path(__file__),
    }
    missing: list[str] = []
    for path in sorted(test_root.rglob("*.py")):
        if path in excluded or "pytest_bootstrap" in path.parts:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        uses_subprocess = any(
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id == "subprocess"
            and node.func.attr
            in {"Popen", "call", "check_call", "check_output", "run"}
            for node in ast.walk(tree)
        )
        if uses_subprocess and "pytestmark = _pytest_containment.mark.allow_subprocess(" not in path.read_text(
            encoding="utf-8"
        ):
            missing.append(path.relative_to(test_root).as_posix())
    assert missing == []


def test_source_contains_non_optional_audit_and_lifecycle_boundaries() -> None:
    source = (
        Path(__file__).parent
        / "pytest_bootstrap"
        / "nse_test_containment.py"
    ).read_text(encoding="utf-8")

    for required in (
        '"socket.connect"',
        '"socket.getaddrinfo"',
        '"subprocess.Popen"',
        '"sqlite3.connect"',
        '"os.fork"',
        '"os.posix_spawn"',
        '"os.system"',
        'kwargs.get("pass_fds")',
        'kwargs.get("close_fds") is False',
        "cleanup_current_test_children",
        "cleanup_new_child_processes",
        "find_surviving_threads",
        "protected_file_descriptors",
    ):
        assert required in source



@pytest.mark.allow_subprocess("python")
def test_custom_child_env_preserves_deterministic_bytecode_isolation(tmp_path) -> None:
    """A minimal custom env must not drop Python startup cache controls."""
    import json
    import subprocess
    import sys
    from pathlib import Path

    bootstrap_dir = Path(__file__).parent / "pytest_bootstrap"
    bootstrap_cache = bootstrap_dir / "__pycache__"

    def _sitecustomize_bytecode() -> list[str]:
        if not bootstrap_cache.exists():
            return []
        return sorted(
            path.name
            for path in bootstrap_cache.glob("sitecustomize*.pyc")
            if path.is_file()
        )

    # Other pytest-bootstrap modules may legitimately have pytest assertion-
    # rewriting bytecode before sessionstart. The actual regression is the
    # child interpreter creating sitecustomize.pyc in the source tree.
    sitecustomize_before = _sitecustomize_bytecode()
    assert sitecustomize_before == []

    # Deliberately omit all deterministic/cache variables. The central
    # subprocess wrapper must restore them before Python interpreter startup.
    child_env = {
        "HOME": str(tmp_path),
    }

    code = (
        "import json, os, sys; "
        "print(json.dumps({"
        "'dont_write_env': os.getenv('PYTHONDONTWRITEBYTECODE'), "
        "'pycache_prefix_env': os.getenv('PYTHONPYCACHEPREFIX'), "
        "'dont_write_runtime': sys.dont_write_bytecode, "
        "'pycache_prefix_runtime': sys.pycache_prefix"
        "}))"
    )

    result = subprocess.run(
        [sys.executable, "-c", code],
        env=child_env,
        capture_output=True,
        text=True,
        check=True,
    )

    payload = json.loads(result.stdout.strip().splitlines()[-1])
    root_conftest = sys.modules["conftest"]
    expected_prefix = root_conftest._PYTEST_BOOTSTRAP_ENV["PYTHONPYCACHEPREFIX"]

    assert payload["dont_write_env"] == "1"
    assert payload["pycache_prefix_env"] == expected_prefix
    assert payload["dont_write_runtime"] is True
    assert payload["pycache_prefix_runtime"] == expected_prefix

    # Most important regression assertion: importing bootstrap sitecustomize
    # in the child must not create source-tree bytecode.
    assert _sitecustomize_bytecode() == sitecustomize_before
