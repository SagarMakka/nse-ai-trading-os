from __future__ import annotations

import faulthandler
import hashlib
import locale
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import datetime as _datetime_module
from datetime import datetime as _RealDateTime, timezone as _datetime_timezone
from pathlib import Path
from typing import Any, Iterator
from zoneinfo import ZoneInfo

import pytest


REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
PRODUCTION_DATA_ROOT = (REPOSITORY_ROOT / "data").resolve()
PRODUCTION_RUNTIME_ROOTS = tuple(
    (REPOSITORY_ROOT / name).resolve() for name in ("data", "logs", "reports")
)
_RUNTIME_ENV_PREFIXES = (
    "ACTIVE_POSITION_",
    "AUTO_HEALER_",
    "AUTO_HEAL_",
    "DATA_WARMUP_",
    "DHAN_",
    "NSE_",
    "PAPER_",
    "PAPERCLIP_",
    "TRADE_READY_",
    "ZERODHA_",
)
_RUNTIME_ENV_EXACT_NAMES = frozenset(
    {
        "ACCESS_TOKEN",
        "ALLOW_LIVE_TRADING",
        "CANDLE_INTERVAL",
        "CODESPACES",
        "DATA_PROVIDER",
        "EMAIL_REPORT_ENABLED",
        "EMAIL_TO",
        "ENGINE_INTERVAL_SECONDS",
        "EOD_FORCE_CLOSE_PAPER_POSITIONS",
        "GITPOD_WORKSPACE_ID",
        "LIVE_APPROVAL_CODE",
        "LIVE_NOT_ALLOWED",
        "MARKET_DATA_DISAGREEMENT_BPS",
        "MARKET_DATA_ROUTER_MAX_SYMBOLS",
        "MARKET_OPEN_ACTIVE_REFRESH_MAX_SYMBOLS",
        "MAX_DAILY_LOSS",
        "MAX_OPEN_POSITIONS",
        "MAX_RISK_PER_TRADE",
        "MAX_TRADES_PER_DAY",
        "MIN_CONFIDENCE",
        "MIN_CORE_CANDLE_READY_SYMBOLS",
        "MIN_CORE_ELIGIBLE_SYMBOLS",
        "MIN_RR",
        "MIN_TRADE_READY_CANDLE_COUNT",
        "MIN_TRADE_READY_FINAL30",
        "MONITOR_LTP_HARD_STALE_SECONDS",
        "REMOTE_CONTAINERS",
        "SMTP_APP_PASSWORD",
        "SMTP_HOST",
        "SMTP_PORT",
        "SMTP_USER",
        "SSH_CONNECTION",
        "SSH_TTY",
        "SYMBOLS",
        "TERM_PROGRAM",
        "TRADING_MODE",
        "VSCODE_CWD",
        "VSCODE_GIT_ASKPASS_NODE",
        "VSCODE_INJECTION",
        "VSCODE_IPC_HOOK_CLI",
        "VSCODE_PROXY_URI",
    }
)
_SAFE_RUNTIME_ENV = {
    "ACTIVE_POSITION_DHAN_WS_ENABLED": "false",
    "ACTIVE_POSITION_REST_FALLBACK_ENABLED": "false",
    "ACTIVE_POSITION_TICK_FEED_ENABLED": "false",
    "ALLOW_LIVE_TRADING": "false",
    "AUTO_HEALER_SAFE_EXECUTION_ENABLED": "false",
    "DATA_PROVIDER": "DEMO",
    "DHAN_LIVE_ORDER_ENABLED": "false",
    "DHAN_LIVE_TICK_FEED_ENABLED": "false",
    "EMAIL_REPORT_ENABLED": "false",
    "LIVE_NOT_ALLOWED": "true",
    "NSE_API_DOCS_ENABLED": "false",
    "NSE_EXECUTION_STORE_SHADOW_ENABLED": "false",
    "PAPER_AUTO_APPROVAL": "false",
    "TRADING_MODE": "PAPER",
    "ZERODHA_MARKET_DATA_ENABLED": "false",
    "ZERODHA_USE_REST_BACKUP": "false",
    "ZERODHA_USE_WEBSOCKET": "false",
}


def _managed_runtime_environment(name: str) -> bool:
    return name in _RUNTIME_ENV_EXACT_NAMES or name.startswith(
        _RUNTIME_ENV_PREFIXES
    )


def _replace_managed_runtime_environment(values: dict[str, str]) -> None:
    for name in tuple(os.environ):
        if _managed_runtime_environment(name):
            os.environ.pop(name, None)
    os.environ.update(values)


def _reroute_loaded_test_state_paths(source_root: Path, target_root: Path) -> None:
    """Keep collection-time test globals aligned with the current case root."""
    for module_name, module in tuple(sys.modules.items()):
        if not module_name.startswith(("app", "scripts", "tests")):
            continue
        namespace = getattr(module, "__dict__", None)
        if not isinstance(namespace, dict):
            continue
        for name, value in tuple(namespace.items()):
            if not isinstance(value, Path):
                continue
            try:
                relative = value.resolve(strict=False).relative_to(source_root)
            except (OSError, ValueError):
                continue
            namespace[name] = target_root / relative


_ORIGINAL_MANAGED_RUNTIME_ENV = {
    name: value
    for name, value in os.environ.items()
    if _managed_runtime_environment(name)
}
_ORIGINAL_DETERMINISTIC_ENV = {
    name: os.environ.get(name)
    for name in (
        "PYTHONDONTWRITEBYTECODE",
        "PYTHONPYCACHEPREFIX",
        "PYTHONHASHSEED",
        "TZ",
        "LC_ALL",
        "LANG",
        "LANGUAGE",
    )
}
_ORIGINAL_LOCALE = locale.setlocale(locale.LC_ALL)
_ORIGINAL_PYCACHE_PREFIX = sys.pycache_prefix


def _deterministic_locale() -> str:
    for candidate in ("C.UTF-8", "C"):
        try:
            locale.setlocale(locale.LC_ALL, candidate)
        except locale.Error:
            continue
        return candidate
    return "C"


def _apply_deterministic_process_environment() -> dict[str, str]:
    selected_locale = _deterministic_locale()
    bytecode_cache_root = Path(tempfile.gettempdir()) / "nse-pytest-bytecode"
    bytecode_cache_root.mkdir(mode=0o700, parents=True, exist_ok=True)
    bytecode_cache_root.chmod(0o700)
    os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
    os.environ["PYTHONPYCACHEPREFIX"] = str(bytecode_cache_root)
    os.environ["PYTHONHASHSEED"] = "0"
    os.environ["TZ"] = "UTC"
    os.environ["LC_ALL"] = selected_locale
    os.environ["LANG"] = selected_locale
    os.environ["LANGUAGE"] = "C"
    sys.dont_write_bytecode = True
    sys.pycache_prefix = str(bytecode_cache_root)
    if hasattr(time, "tzset"):
        time.tzset()
    return {
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONPYCACHEPREFIX": str(bytecode_cache_root),
        "PYTHONHASHSEED": "0",
        "TZ": "UTC",
        "LC_ALL": selected_locale,
        "LANG": selected_locale,
        "LANGUAGE": "C",
    }


_PYTEST_STATE_ROOT = Path(tempfile.mkdtemp(prefix="nse-pytest-state-")).resolve()
_PYTEST_BOOTSTRAP = (Path(__file__).resolve().parent / "pytest_bootstrap").resolve()
_env_fd, _env_name = tempfile.mkstemp(prefix="nse-pytest-empty-env-")
os.close(_env_fd)
_PYTEST_ENV_FILE = Path(_env_name).resolve()
_PYTEST_BOOTSTRAP_ENV = {
    **_SAFE_RUNTIME_ENV,
    **_apply_deterministic_process_environment(),
    "NSE_REPOSITORY_ROOT": str(REPOSITORY_ROOT),
    "NSE_STATE_ISOLATION_REQUIRED": "true",
    "NSE_STATE_ROOT": str(_PYTEST_STATE_ROOT),
    "NSE_TEST_ENV_FILE": str(_PYTEST_ENV_FILE),
    "NSE_TEST_MODE": "true",
}
if os.environ.get("NSE_PYTEST_CACHE_DIR"):
    _PYTEST_BOOTSTRAP_ENV["NSE_PYTEST_CACHE_DIR"] = os.environ[
        "NSE_PYTEST_CACHE_DIR"
    ]
_replace_managed_runtime_environment(_PYTEST_BOOTSTRAP_ENV)
if REPOSITORY_ROOT.resolve() in (_PYTEST_STATE_ROOT, *_PYTEST_STATE_ROOT.parents):
    raise RuntimeError("pytest state root must be external to the repository")
if str(REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(REPOSITORY_ROOT))
if str(_PYTEST_BOOTSTRAP) not in sys.path:
    sys.path.insert(0, str(_PYTEST_BOOTSTRAP))

# This runs while the root conftest is imported, before test-module collection.
# Child Python processes inherit the same isolated, PAPER-safe state contract.

from app.pytest_isolation_guard import install_pytest_filesystem_guard  # noqa: E402
from nse_test_containment import (  # noqa: E402
    cleanup_new_child_processes,
    cleanup_current_test_children,
    enter_test,
    find_surviving_threads,
    install_test_containment,
    leave_test,
    permit_validated_subprocess_audit,
    protected_file_descriptors,
    register_test_child,
    snapshot_threads,
    snapshot_child_processes,
    validate_test_subprocess,
)

PYTEST_HANG_GUARD_SECONDS = 300

_timer: threading.Timer | None = None
_production_runtime_digest_before: str | None = None
_source_cache_manifest_before: dict[str, str] | None = None


install_pytest_filesystem_guard(REPOSITORY_ROOT)
install_test_containment(REPOSITORY_ROOT)


_ORIGINAL_POPEN = subprocess.Popen


def _isolated_popen(*args: Any, **kwargs: Any):
    """Validate, isolate, register, and contain every allowed child command."""
    from app import storage

    active_root = storage.get_state_root()
    storage.mark_test_state_root(active_root)
    child_env = dict(os.environ if kwargs.get("env") is None else kwargs["env"])

    # Every child Python process must receive the deterministic environment
    # before interpreter startup, even when a test supplies a minimal custom
    # env=. sitecustomize.py is too late to prevent bytecode generation for
    # its own import if these variables are missing at process creation.
    for name in (
        "PYTHONDONTWRITEBYTECODE",
        "PYTHONPYCACHEPREFIX",
        "PYTHONHASHSEED",
        "TZ",
        "LC_ALL",
        "LANG",
        "LANGUAGE",
    ):
        child_env[name] = _PYTEST_BOOTSTRAP_ENV[name]

    child_env["NSE_TEST_MODE"] = "true"
    child_env["NSE_STATE_ROOT"] = str(active_root)
    child_env["NSE_STATE_ISOLATION_REQUIRED"] = "true"
    if storage.state_is_read_only():
        child_env["NSE_STATE_READ_ONLY"] = "true"
    child_env["NSE_REPOSITORY_ROOT"] = str(REPOSITORY_ROOT)
    child_env["NSE_TEST_ENV_FILE"] = str(_PYTEST_ENV_FILE)
    python_path = child_env.get("PYTHONPATH", "")
    prefix = os.pathsep.join((str(_PYTEST_BOOTSTRAP), str(REPOSITORY_ROOT)))
    child_env["PYTHONPATH"] = prefix + (os.pathsep + python_path if python_path else "")

    command = args[0] if args else kwargs.get("args")
    validate_test_subprocess(command, kwargs, REPOSITORY_ROOT)
    if isinstance(command, (list, tuple)) and command:
        updated = list(command)
        if Path(str(updated[0])).name == "env":
            for index, value in enumerate(updated[1:], start=1):
                if str(value).startswith("PYTHONPATH="):
                    original = str(value).split("=", 1)[1]
                    updated[index] = "PYTHONPATH=" + prefix + (
                        os.pathsep + original if original else ""
                    )
                    break
        if args:
            args = (updated, *args[1:])
        else:
            kwargs["args"] = updated
    kwargs["env"] = child_env
    kwargs["close_fds"] = True
    kwargs["start_new_session"] = True
    with permit_validated_subprocess_audit():
        child = _ORIGINAL_POPEN(*args, **kwargs)
    register_test_child(child)
    return child


subprocess.Popen = _isolated_popen


def _tree_digest(root: Path) -> str:
    digest = hashlib.sha256()
    if not root.exists():
        digest.update(b"MISSING")
        return digest.hexdigest()
    root_metadata = root.lstat()
    digest.update(
        f"ROOT:{root_metadata.st_mode}:{root_metadata.st_uid}:{root_metadata.st_gid}:{root_metadata.st_mtime_ns}\0".encode()
    )
    for path in sorted(
        root.rglob("*"),
        key=lambda item: item.relative_to(root).as_posix(),
    ):
        relative = path.relative_to(root).as_posix().encode("utf-8")
        if path.is_symlink():
            digest.update(b"L\0" + relative + b"\0" + os.readlink(path).encode("utf-8"))
        elif path.is_dir():
            digest.update(b"D\0" + relative + b"\0")
        elif path.is_file():
            digest.update(b"F\0" + relative + b"\0")
            with path.open("rb") as handle:
                while chunk := handle.read(1024 * 1024):
                    digest.update(chunk)
        metadata = path.lstat()
        digest.update(
            f"\0{metadata.st_mode}:{metadata.st_uid}:{metadata.st_gid}:{metadata.st_mtime_ns}".encode()
        )
    return digest.hexdigest()


def _source_cache_manifest(roots: tuple[Path, ...]) -> dict[str, str]:
    manifest: dict[str, str] = {}
    cache_dir_names = {".pytest_cache", ".mypy_cache", ".ruff_cache"}
    for root in roots:
        if not root.exists():
            continue
        for path in root.rglob("*"):
            if not (
                path.name == "__pycache__"
                or path.suffix in {".pyc", ".pyo"}
                or path.name in cache_dir_names
                or any(part in cache_dir_names for part in path.parts)
            ):
                continue
            try:
                relative = path.resolve(strict=False).relative_to(REPOSITORY_ROOT)
            except (OSError, ValueError):
                try:
                    relative = path.resolve(strict=False).relative_to(root)
                except (OSError, ValueError):
                    relative = path
            if path.is_dir():
                manifest[relative.as_posix()] = "DIR"
            elif path.is_file():
                stat_result = path.stat()
                manifest[relative.as_posix()] = (
                    f"FILE:{stat_result.st_size}:{stat_result.st_mtime_ns}"
                )
            elif path.is_symlink():
                manifest[relative.as_posix()] = f"LINK:{os.readlink(path)}"
    return dict(sorted(manifest.items()))


def _production_data_digest() -> str:
    return _tree_digest(PRODUCTION_DATA_ROOT)


def _production_runtime_digest() -> str:
    digest = hashlib.sha256()
    for root in PRODUCTION_RUNTIME_ROOTS:
        digest.update(root.name.encode("utf-8") + b"\0")
        digest.update(_tree_digest(root).encode("ascii") + b"\0")
    return digest.hexdigest()


def _restore_original_deterministic_environment() -> None:
    for name, value in _ORIGINAL_DETERMINISTIC_ENV.items():
        if value is None:
            os.environ.pop(name, None)
        else:
            os.environ[name] = value
    try:
        locale.setlocale(locale.LC_ALL, _ORIGINAL_LOCALE)
    except locale.Error:
        pass
    if hasattr(time, "tzset"):
        time.tzset()
    sys.pycache_prefix = _ORIGINAL_PYCACHE_PREFIX


@pytest.fixture
def production_data_hash():
    """Return a callable for before/after repository-data immutability assertions."""
    return _production_data_digest


_SESSION_CLOCK_TEST_FILES = {
    "test_final30_trade_data_readiness.py",
    "test_intraday_equity_filter.py",
    "test_live_market_readiness.py",
    "test_nse61_data_warmup.py",
    "test_nse65_paper_scan.py",
    "test_nse66_offline_acceptance.py",
    "test_paper_session_loop_nse69.py",
    "test_paper_watch.py",
    "test_phase2b1_cache_signal_freshness.py",
    "test_phase2b2_same_candle_dedup.py",
    "test_phase2c_volatility_sl_target.py",
    "test_phase2e_execution_quality.py",
    "test_phase4_current_day_pulse.py",
    "test_strategy_intelligence.py",
    "test_universe_discovery.py",
    "test_universe_scanner.py",
    "test_verified_final30_snapshot.py",
    "test_final_offline_market_replay.py",
    "test_nse66_offline_acceptance.py",
}


@pytest.fixture(autouse=True)
def _deterministic_regular_session_clock(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Keep wall-clock-derived market fixtures inside a deterministic NSE session.

    These suites build fresh events relative to ``datetime.now``. Freezing the
    clock at 10:00 IST keeps that test data within the session when pytest runs
    after market close. Explicit boundary and rollover tests are not included.
    """
    if Path(str(request.node.fspath)).name not in _SESSION_CLOCK_TEST_FILES:
        return

    ist = ZoneInfo("Asia/Kolkata")
    session_now = _RealDateTime.now(ist).replace(
        hour=10, minute=0, second=0, microsecond=0
    )

    class SessionDateTime(_RealDateTime):
        @classmethod
        def now(cls, tz=None):
            return session_now.astimezone(tz) if tz is not None else session_now.replace(tzinfo=None)

        @classmethod
        def utcnow(cls):
            return session_now.astimezone(_datetime_timezone.utc).replace(tzinfo=None)

    monkeypatch.setattr(_datetime_module, "datetime", SessionDateTime)
    module = request.module
    if getattr(module, "datetime", None) is _RealDateTime:
        monkeypatch.setattr(module, "datetime", SessionDateTime, raising=False)
    for name, loaded in tuple(sys.modules.items()):
        if name.startswith(("app.", "scripts.")) and getattr(loaded, "datetime", None) is _RealDateTime:
            monkeypatch.setattr(loaded, "datetime", SessionDateTime, raising=False)


@pytest.fixture
def deterministic_pid() -> int:
    return 424242


@pytest.fixture
def deterministic_process_identity(deterministic_pid: int) -> dict[str, Any]:
    return {
        "pid": deterministic_pid,
        "parent_pid": deterministic_pid - 1,
        "process_start_token": "pytest-deterministic-process",
    }


@pytest.fixture
def deterministic_host_facts() -> dict[str, str]:
    return {
        "hostname": "nse-pytest-host",
        "platform_node": "nse-pytest-host",
        "user": "nse-pytest-user",
    }


@pytest.fixture(autouse=True)
def _mandatory_deterministic_process_environment() -> Iterator[None]:
    _apply_deterministic_process_environment()
    try:
        yield
    finally:
        _apply_deterministic_process_environment()


@pytest.fixture(autouse=True)
def _mandatory_isolated_state_root() -> Iterator[Path]:
    from app import storage

    state_root = Path(tempfile.mkdtemp(prefix="nse-pytest-case-")).resolve()
    test_environment = {
        **_PYTEST_BOOTSTRAP_ENV,
        "NSE_STATE_ROOT": str(state_root),
    }
    _replace_managed_runtime_environment(test_environment)
    storage.mark_test_state_root(state_root)
    previous_data = storage.DATA
    storage.DATA = state_root
    _reroute_loaded_test_state_paths(_PYTEST_STATE_ROOT, state_root)
    try:
        yield state_root
    finally:
        _reroute_loaded_test_state_paths(state_root, _PYTEST_STATE_ROOT)
        storage.DATA = previous_data
        _replace_managed_runtime_environment(_PYTEST_BOOTSTRAP_ENV)
        if state_root.exists():
            shutil.rmtree(state_root)


@pytest.fixture(autouse=True)
def _mandatory_process_containment(
    request: pytest.FixtureRequest,
    _mandatory_isolated_state_root: Path,
) -> Iterator[None]:
    """Enforce per-test child, thread, descriptor, and allowlist lifecycle."""
    marker = request.node.get_closest_marker("allow_subprocess")
    profiles = tuple(str(value) for value in marker.args) if marker else ()
    tokens = enter_test(request.node.nodeid, profiles)
    thread_baseline = snapshot_threads()
    process_baseline = snapshot_child_processes()
    setup_descriptors = protected_file_descriptors()
    if setup_descriptors:
        leave_test(tokens)
        pytest.fail(
            "TEST CONTAINMENT: protected file descriptor present at setup: "
            + ", ".join(setup_descriptors),
            pytrace=False,
        )
    errors: list[str] = []
    try:
        yield
    finally:
        child_survivors = cleanup_current_test_children()
        if child_survivors:
            errors.append(
                "surviving child process(es) terminated: " + ", ".join(child_survivors)
            )
        unregistered_children = cleanup_new_child_processes(process_baseline)
        if unregistered_children:
            errors.append(
                "surviving unregistered OS child process(es) terminated: "
                + ", ".join(unregistered_children)
            )
        thread_survivors = find_surviving_threads(thread_baseline)
        if thread_survivors:
            errors.append(
                "surviving background thread(s): "
                + ", ".join(
                    f"{thread.name}(daemon={thread.daemon})"
                    for thread in thread_survivors
                )
            )
        descriptor_survivors = protected_file_descriptors()
        if descriptor_survivors:
            errors.append(
                "protected file descriptor(s) left open: "
                + ", ".join(descriptor_survivors)
            )
        leave_test(tokens)
        if errors:
            pytest.fail("TEST CONTAINMENT: " + "; ".join(errors), pytrace=False)


@pytest.fixture(autouse=True)
def _mandatory_application_resource_cleanup(
    _mandatory_process_containment: None,
) -> Iterator[None]:
    """Provide lifespan-equivalent cleanup for direct application route tests."""
    try:
        yield
    finally:
        api_server = sys.modules.get("app.api_server")
        cleanup = getattr(api_server, "_shutdown_api_task_executor", None)
        if callable(cleanup):
            cleanup()


@pytest.fixture(autouse=True)
def _mandatory_runtime_command_stubs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Keep existing status/readiness tests from launching host command helpers."""

    def completed(command: Any, *_args: Any, **_kwargs: Any) -> subprocess.CompletedProcess[str]:
        values = list(command) if isinstance(command, (list, tuple)) else [str(command)]
        return subprocess.CompletedProcess(
            values,
            1,
            "",
            "TEST_CONTAINMENT_HOST_COMMAND_DENIED",
        )

    def result_dict(command: Any, *_args: Any, **_kwargs: Any) -> dict[str, Any]:
        values = list(command) if isinstance(command, (list, tuple)) else [str(command)]
        return {
            "cmd": " ".join(str(value) for value in values[:3]),
            "returncode": 1,
            "stdout": "",
            "stderr": "TEST_CONTAINMENT_HOST_COMMAND_DENIED",
            "elapsed_ms": 0,
        }

    completed_helpers = (
        ("app.paper_session_control", "run_cmd"),
        ("app.runtime_guard", "run_cmd"),
        ("scripts.morning_startup", "_run"),
        ("scripts.paper_operator", "_run"),
        ("scripts.paper_watch", "_run"),
    )
    dictionary_helpers = (
        ("app.autofix_engine", "_run"),
        ("scripts.daily_start", "_run"),
        ("scripts.morning_proof", "_run"),
        ("scripts.morning_start_now", "_run"),
        ("scripts.operator_doctor", "_run"),
        ("scripts.paper_status", "_run"),
    )
    for module_name, attribute in completed_helpers:
        module = sys.modules.get(module_name)
        if module is not None and hasattr(module, attribute):
            monkeypatch.setattr(module, attribute, completed)
    for module_name, attribute in dictionary_helpers:
        module = sys.modules.get(module_name)
        if module is not None and hasattr(module, attribute):
            monkeypatch.setattr(module, attribute, result_dict)


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line(
        "markers",
        "allow_subprocess(profile, ...): explicitly allow validated test child profiles",
    )


def pytest_sessionstart(session: pytest.Session) -> None:
    global _production_runtime_digest_before, _source_cache_manifest_before
    _production_runtime_digest_before = _production_runtime_digest()
    _source_cache_manifest_before = _source_cache_manifest(
        (REPOSITORY_ROOT / "app", REPOSITORY_ROOT / "scripts", REPOSITORY_ROOT / "tests")
    )


def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
    after = _production_runtime_digest()
    if _production_runtime_digest_before != after:
        reporter = session.config.pluginmanager.get_plugin("terminalreporter")
        if reporter is not None:
            reporter.write_sep(
                "=",
                "PYTEST BLOCKER: repository data/, logs/, or reports/ changed during the test session",
                red=True,
            )
        session.exitstatus = int(pytest.ExitCode.TESTS_FAILED)
    source_cache_after = _source_cache_manifest(
        (REPOSITORY_ROOT / "app", REPOSITORY_ROOT / "scripts", REPOSITORY_ROOT / "tests")
    )
    if _source_cache_manifest_before != source_cache_after:
        reporter = session.config.pluginmanager.get_plugin("terminalreporter")
        if reporter is not None:
            before = _source_cache_manifest_before or {}
            before_keys = set(before)
            after_keys = set(source_cache_after)
            changed = sorted(
                key
                for key in before_keys & after_keys
                if before.get(key) != source_cache_after.get(key)
            )
            reporter.write_sep(
                "=",
                "PYTEST BLOCKER: source-tree bytecode/cache artifacts changed during the test session; "
                f"added={sorted(after_keys - before_keys)[:20]} "
                f"removed={sorted(before_keys - after_keys)[:20]} "
                f"changed={changed[:20]}",
                red=True,
            )
        session.exitstatus = int(pytest.ExitCode.TESTS_FAILED)


def pytest_unconfigure(config: pytest.Config) -> None:
    subprocess.Popen = _ORIGINAL_POPEN
    shutil.rmtree(_PYTEST_STATE_ROOT, ignore_errors=True)
    _PYTEST_ENV_FILE.unlink(missing_ok=True)
    _replace_managed_runtime_environment(_ORIGINAL_MANAGED_RUNTIME_ENV)
    _restore_original_deterministic_environment()


def _timeout(nodeid: str) -> None:
    sys.stderr.write(f"\nPYTEST_HANG_GUARD_TIMEOUT nodeid={nodeid}\n")
    sys.stderr.flush()
    faulthandler.dump_traceback(file=sys.stderr, all_threads=True)
    os._exit(124)


def _start_timer(nodeid: str) -> None:
    global _timer
    _timer = threading.Timer(PYTEST_HANG_GUARD_SECONDS, _timeout, args=(nodeid,))
    _timer.daemon = True
    _timer.start()


def _cancel_timer() -> None:
    global _timer
    if _timer is not None:
        _timer.cancel()
        _timer = None


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_protocol(item: Any, nextitem: Any) -> Any:
    _start_timer(item.nodeid)
    try:
        yield
    finally:
        _cancel_timer()
