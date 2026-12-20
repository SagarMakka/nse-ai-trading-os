"""Deny-by-default process, transport, and production-state pytest boundary.

This module is deliberately test-only.  The root pytest process imports it before
test collection and child Python interpreters import it from ``sitecustomize``.
"""

from __future__ import annotations

import contextlib
import contextvars
import os
import select
import signal
import socket
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any, Iterable, Iterator, Sequence
from urllib.parse import unquote, urlsplit


class TestContainmentError(PermissionError):
    """Raised before a test can cross a containment boundary."""


_PROTECTED_REPOSITORIES: set[Path] = set()
_AUDIT_INSTALLED = False
_ALLOWED_SUBPROCESS_PROFILES: contextvars.ContextVar[frozenset[str]] = (
    contextvars.ContextVar("nse_allowed_subprocess_profiles", default=frozenset())
)
_SUBPROCESS_AUDIT_DEPTH: contextvars.ContextVar[int] = contextvars.ContextVar(
    "nse_subprocess_audit_depth", default=0
)
_CURRENT_TEST: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "nse_containment_test", default=None
)
_CURRENT_CHILDREN: contextvars.ContextVar[list[subprocess.Popen[Any]] | None] = (
    contextvars.ContextVar("nse_containment_children", default=None)
)

_NETWORK_AUDIT_EVENTS = frozenset(
    {
        "socket.bind",
        "socket.connect",
        "socket.getaddrinfo",
        "socket.gethostbyaddr",
        "socket.gethostbyname",
        "socket.gethostbyname_ex",
        "socket.getnameinfo",
        "socket.sendto",
    }
)
_DIRECT_PROCESS_AUDIT_EVENTS = frozenset(
    {
        "os.fork",
        "os.forkpty",
        "os.posix_spawn",
        "os.spawn",
        "os.system",
    }
)
_KNOWN_PROFILES = frozenset({"bash-syntax", "git", "multiprocessing", "python"})
_SAFE_GIT_COMMANDS = frozenset({"branch", "bundle", "diff", "log"})
_SAFE_PYTHON_MODULES = frozenset({"compileall"})
_PROHIBITED_SCRIPT_NAMES = frozenset(
    {
        "api_server.py",
        "daily_start.py",
        "nse_start.py",
        "paper_session_loop.py",
        "position_monitor_loop.py",
        "run_api.py",
    }
)


def _path(
    value: Any,
    *,
    cwd: Path | None = None,
    dir_fd: Any = None,
) -> Path | None:
    if isinstance(value, int) or value is None:
        return None
    try:
        candidate = Path(os.fsdecode(value)).expanduser()
        if not candidate.is_absolute() and isinstance(dir_fd, int) and dir_fd >= 0:
            candidate = Path(os.readlink(f"/proc/self/fd/{dir_fd}")) / candidate
        if not candidate.is_absolute():
            candidate = (cwd or Path.cwd()) / candidate
        return candidate.resolve(strict=False)
    except (OSError, TypeError, ValueError):
        return None


def _within(path: Path | None, root: Path) -> bool:
    if path is None:
        return False
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def _is_env_file(path: Path | None, repository: Path) -> bool:
    return bool(
        path is not None
        and path.parent == repository
        and (path.name == ".env" or path.name.startswith(".env."))
    )


def _protected_path(path: Path | None) -> bool:
    for repository in tuple(_PROTECTED_REPOSITORIES):
        if _is_env_file(path, repository):
            return True
        if any(
            _within(path, (repository / name).resolve())
            for name in ("data", "logs", "reports")
        ):
            return True
    return False


def _sqlite_path(value: Any) -> Path | None:
    if isinstance(value, str) and value.startswith("file:"):
        parsed = urlsplit(value)
        if parsed.netloc not in {"", "localhost"}:
            raise TestContainmentError(
                "pytest refused non-local SQLite file URI"
            )
        return _path(unquote(parsed.path))
    return _path(value)


def _open_writes(args: tuple[Any, ...]) -> bool:
    mode = args[1] if len(args) > 1 else None
    flags = args[2] if len(args) > 2 else 0
    return bool(
        (isinstance(mode, str) and any(character in mode for character in "wax+"))
        or (
            isinstance(flags, int)
            and flags
            & (
                os.O_WRONLY
                | os.O_RDWR
                | os.O_APPEND
                | os.O_CREAT
                | os.O_TRUNC
            )
        )
    )


def _mutated_paths(event: str, args: tuple[Any, ...]) -> tuple[Path | None, ...]:
    if event == "open" and args and _open_writes(args):
        return (_path(args[0]),)
    if event == "os.mkdir" and args:
        return (_path(args[0], dir_fd=args[2] if len(args) > 2 else None),)
    if event in {"os.remove", "os.rmdir"} and args:
        return (_path(args[0], dir_fd=args[1] if len(args) > 1 else None),)
    if event == "os.chmod" and args:
        return (_path(args[0], dir_fd=args[2] if len(args) > 2 else None),)
    if event in {"os.chown", "os.utime"} and args:
        return (_path(args[0], dir_fd=args[3] if len(args) > 3 else None),)
    if event in {"os.removexattr", "os.setxattr", "os.truncate"} and args:
        return (_path(args[0]),)
    if event in {"os.link", "os.rename"} and len(args) > 1:
        return (
            _path(args[0], dir_fd=args[2] if len(args) > 2 else None),
            _path(args[1], dir_fd=args[3] if len(args) > 3 else None),
        )
    if event == "os.symlink" and len(args) > 1:
        return (_path(args[1], dir_fd=args[2] if len(args) > 2 else None),)
    if event in {"shutil.copyfile", "shutil.copymode", "shutil.copystat"} and len(args) > 1:
        return (_path(args[1]),)
    return ()


def _audit_guard(event: str, args: tuple[Any, ...]) -> None:
    if event in _NETWORK_AUDIT_EVENTS:
        raise TestContainmentError(
            f"pytest network/provider transport denied by default: {event}"
        )
    if event == "subprocess.Popen" and _SUBPROCESS_AUDIT_DEPTH.get() <= 0:
        raise TestContainmentError(
            "pytest subprocess launch is not allowlisted for this test"
        )
    if event in _DIRECT_PROCESS_AUDIT_EVENTS:
        if event == "os.fork" and "multiprocessing" in _ALLOWED_SUBPROCESS_PROFILES.get():
            return
        raise TestContainmentError(
            f"pytest direct OS process launch denied by default: {event}"
        )
    if event == "sqlite3.connect" and args:
        database = _sqlite_path(args[0])
        if _protected_path(database):
            raise TestContainmentError(
                f"pytest refused production canonical SQLite access: {database}"
            )
    if event == "open" and args:
        opened = _path(args[0])
        if any(_is_env_file(opened, repository) for repository in _PROTECTED_REPOSITORIES):
            raise TestContainmentError(
                "pytest refused access to repository production .env"
            )
    for candidate in _mutated_paths(event, args):
        if _protected_path(candidate):
            raise TestContainmentError(
                f"pytest refused production-state mutation via {event}: {candidate}"
            )


def install_test_containment(repository_root: str | os.PathLike[str] | Path) -> None:
    """Install the irreversible process audit hook and add a protected repository."""
    global _AUDIT_INSTALLED
    repository = Path(repository_root).resolve()
    _PROTECTED_REPOSITORIES.add(repository)
    if not _AUDIT_INSTALLED:
        sys.addaudithook(_audit_guard)
        os.register_at_fork(after_in_child=_reset_after_fork_child)
        _AUDIT_INSTALLED = True


def _reset_after_fork_child() -> None:
    """A permitted multiprocessing child never inherits further launch authority."""
    _ALLOWED_SUBPROCESS_PROFILES.set(frozenset())
    _SUBPROCESS_AUDIT_DEPTH.set(0)
    _CURRENT_TEST.set(None)
    _CURRENT_CHILDREN.set(None)


@contextlib.contextmanager
def temporary_protected_repository(
    repository_root: str | os.PathLike[str] | Path,
) -> Iterator[None]:
    """Exercise production-root rules against an isolated disposable repository."""
    repository = Path(repository_root).resolve()
    already_installed = repository in _PROTECTED_REPOSITORIES
    install_test_containment(repository)
    try:
        yield
    finally:
        if not already_installed:
            _PROTECTED_REPOSITORIES.discard(repository)


def _command_values(command: Any) -> list[str]:
    if isinstance(command, (str, bytes, os.PathLike)):
        raise TestContainmentError(
            "pytest subprocess command must be an argument sequence; shell strings are denied"
        )
    if not isinstance(command, Sequence) or not command:
        raise TestContainmentError("pytest subprocess command is empty or unsupported")
    return [os.fsdecode(value) for value in command]


def _unwrap_env_command(values: list[str]) -> list[str]:
    if Path(values[0]).name != "env":
        return values
    index = 1
    while index < len(values) and "=" in values[index]:
        name, _separator, _value = values[index].partition("=")
        if name != "PYTHONPATH":
            raise TestContainmentError(
                f"pytest env subprocess assignment is not allowlisted: {name}"
            )
        index += 1
    if index >= len(values):
        raise TestContainmentError("pytest env subprocess has no executable")
    return values[index:]


def _is_python_executable(executable: str) -> bool:
    try:
        return Path(executable).resolve() == Path(sys.executable).resolve()
    except OSError:
        return False


def _validate_python(values: list[str], repository: Path, cwd: Path) -> None:
    values = _unwrap_env_command(values)
    if not _is_python_executable(values[0]):
        raise TestContainmentError(
            f"pytest Python subprocess executable is not allowlisted: {values[0]}"
        )
    arguments = values[1:]
    if not arguments:
        raise TestContainmentError("interactive Python subprocesses are denied")
    if arguments[0] == "-c":
        if len(arguments) < 2:
            raise TestContainmentError("empty Python -c subprocess is denied")
        return
    if arguments[0] == "-m":
        if len(arguments) < 2:
            raise TestContainmentError("empty Python -m subprocess is denied")
        module = arguments[1]
        if module not in _SAFE_PYTHON_MODULES and not module.startswith("scripts."):
            raise TestContainmentError(
                f"pytest Python module is not allowlisted: {module}"
            )
        return
    script = _path(arguments[0], cwd=cwd)
    scripts_root = (repository / "scripts").resolve()
    if not _within(script, scripts_root):
        raise TestContainmentError(
            f"pytest Python script is outside the test CLI root: {script}"
        )
    if script is not None and script.name in _PROHIBITED_SCRIPT_NAMES:
        raise TestContainmentError(
            f"pytest runtime/session/API/monitor launcher is prohibited: {script.name}"
        )


def _validate_git(values: list[str], repository: Path, cwd: Path) -> None:
    if Path(values[0]).name != "git" or len(values) < 2:
        raise TestContainmentError("pytest git subprocess is malformed")
    if values[1] not in _SAFE_GIT_COMMANDS:
        raise TestContainmentError(
            f"pytest mutating or unreviewed git subprocess is denied: {values[1]}"
        )
    if values[1:] == ["branch", "--show-current"]:
        return
    if values[1:] == ["log", "-1", "--oneline"]:
        return
    if values[1] == "bundle":
        if len(values) not in {4, 5} or values[2] not in {"create", "verify"}:
            raise TestContainmentError("pytest git bundle command is not allowlisted")
        destination = _path(values[3], cwd=cwd)
        if destination is None or _within(destination, repository) or destination.suffix != ".bundle":
            raise TestContainmentError(
                f"pytest git bundle target must be an external temporary .bundle: {destination}"
            )
        if values[2] == "create" and (len(values) != 5 or values[4] != "HEAD"):
            raise TestContainmentError("pytest git bundle create permits only HEAD")
        if values[2] == "verify" and len(values) != 4:
            raise TestContainmentError("pytest git bundle verify arguments are not allowlisted")
        return
    if values[1] != "diff":
        raise TestContainmentError("pytest git command arguments are not allowlisted")
    if any(value in {"--ext-diff", "--no-index", "--textconv"} for value in values):
        raise TestContainmentError("pytest unsafe git diff option is denied")
    environment_targets = {
        value for value in values if value == ".env" or value.startswith(".env.")
    }
    if environment_targets and not {"--cached", "--name-only"}.issubset(values):
        raise TestContainmentError(
            "pytest permits .env names only in cached name-only safety checks"
        )


def _validate_bash_syntax(values: list[str], repository: Path, cwd: Path) -> None:
    if Path(values[0]).name != "bash" or len(values) != 3 or values[1] != "-n":
        raise TestContainmentError("only exact 'bash -n SCRIPT' checks are allowlisted")
    script = _path(values[2], cwd=cwd)
    if not _within(script, (repository / "scripts").resolve()):
        raise TestContainmentError(
            f"pytest bash syntax target is outside scripts/: {script}"
        )


def validate_test_subprocess(
    command: Any,
    kwargs: dict[str, Any],
    repository_root: str | os.PathLike[str] | Path,
) -> None:
    """Validate one explicitly scoped child command before any OS launch."""
    profiles = _ALLOWED_SUBPROCESS_PROFILES.get()
    if not profiles:
        raise TestContainmentError(
            "pytest subprocess launch is not allowlisted for this test"
        )
    if kwargs.get("shell"):
        raise TestContainmentError("pytest shell subprocesses are denied")
    if kwargs.get("close_fds") is False:
        raise TestContainmentError("pytest subprocess close_fds=False is denied")
    if kwargs.get("pass_fds"):
        raise TestContainmentError("pytest subprocess pass_fds/inherited descriptor is denied")

    repository = Path(repository_root).resolve()
    cwd = _path(kwargs.get("cwd") or Path.cwd()) or Path.cwd()
    values = _command_values(command)
    executable = Path(_unwrap_env_command(values)[0]).name
    matched = False
    if "python" in profiles and (
        executable == Path(sys.executable).name or _is_python_executable(_unwrap_env_command(values)[0])
    ):
        _validate_python(values, repository, cwd)
        matched = True
    if "git" in profiles and executable == "git":
        _validate_git(values, repository, cwd)
        matched = True
    if "bash-syntax" in profiles and executable == "bash":
        _validate_bash_syntax(values, repository, cwd)
        matched = True
    if not matched:
        raise TestContainmentError(
            f"pytest subprocess executable/profile is not allowlisted: {executable}"
        )


@contextlib.contextmanager
def allow_test_subprocess(*profiles: str) -> Iterator[None]:
    """Narrowly allow validated profiles for the current test and context only."""
    unknown = set(profiles) - _KNOWN_PROFILES
    if unknown:
        raise TestContainmentError(
            f"unknown pytest subprocess profile(s): {sorted(unknown)}"
        )
    if _CURRENT_TEST.get() is None:
        raise TestContainmentError(
            "pytest subprocess allowlisting requires an active test case"
        )
    token = _ALLOWED_SUBPROCESS_PROFILES.set(
        _ALLOWED_SUBPROCESS_PROFILES.get().union(profiles)
    )
    try:
        yield
    finally:
        _ALLOWED_SUBPROCESS_PROFILES.reset(token)


@contextlib.contextmanager
def permit_validated_subprocess_audit() -> Iterator[None]:
    token = _SUBPROCESS_AUDIT_DEPTH.set(_SUBPROCESS_AUDIT_DEPTH.get() + 1)
    try:
        yield
    finally:
        _SUBPROCESS_AUDIT_DEPTH.reset(token)


def enter_test(
    nodeid: str,
    profiles: Iterable[str] = (),
) -> tuple[contextvars.Token[Any], contextvars.Token[Any], contextvars.Token[Any]]:
    requested = frozenset(profiles)
    unknown = requested - _KNOWN_PROFILES
    if unknown:
        raise TestContainmentError(
            f"unknown pytest subprocess marker profile(s): {sorted(unknown)}"
        )
    return (
        _CURRENT_TEST.set(nodeid),
        _ALLOWED_SUBPROCESS_PROFILES.set(requested),
        _CURRENT_CHILDREN.set([]),
    )


def leave_test(
    tokens: tuple[
        contextvars.Token[Any], contextvars.Token[Any], contextvars.Token[Any]
    ],
) -> None:
    test_token, profiles_token, children_token = tokens
    _CURRENT_CHILDREN.reset(children_token)
    _ALLOWED_SUBPROCESS_PROFILES.reset(profiles_token)
    _CURRENT_TEST.reset(test_token)


def register_test_child(child: subprocess.Popen[Any]) -> None:
    children = _CURRENT_CHILDREN.get()
    if children is None:
        try:
            child.terminate()
        finally:
            raise TestContainmentError(
                "pytest child was launched outside an active test lifecycle"
            )
    children.append(child)


def _stop_process_group(child: subprocess.Popen[Any]) -> None:
    try:
        os.killpg(child.pid, signal.SIGTERM)
    except (ProcessLookupError, PermissionError):
        child.terminate()
    try:
        child.wait(timeout=0.5)
        return
    except subprocess.TimeoutExpired:
        pass
    try:
        os.killpg(child.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        child.kill()
    child.wait(timeout=0.5)


def cleanup_current_test_children() -> list[str]:
    """Reap every registered child and report those alive at teardown entry."""
    children = _CURRENT_CHILDREN.get()
    if children is None:
        return []
    survivors: list[str] = []
    while children:
        child = children.pop()
        if child.poll() is None:
            survivors.append(f"pid={child.pid}")
            _stop_process_group(child)
        else:
            child.wait()
    return survivors


def snapshot_threads() -> frozenset[threading.Thread]:
    return frozenset(threading.enumerate())


def find_surviving_threads(
    baseline: Iterable[threading.Thread],
    *,
    join_timeout: float = 0.05,
) -> list[threading.Thread]:
    baseline_set = set(baseline)
    current = threading.current_thread()
    survivors = [
        thread
        for thread in threading.enumerate()
        if thread not in baseline_set and thread is not current and thread.is_alive()
    ]
    if join_timeout > 0:
        for thread in survivors:
            thread.join(timeout=join_timeout)
        survivors = [thread for thread in survivors if thread.is_alive()]
    return survivors


def protected_file_descriptors() -> list[str]:
    """Return open descriptors targeting protected state without reading contents."""
    descriptor_root = Path("/proc/self/fd")
    if not descriptor_root.is_dir():
        return []
    protected: list[str] = []
    for descriptor in descriptor_root.iterdir():
        try:
            target_text = os.readlink(descriptor)
            if target_text.endswith(" (deleted)"):
                target_text = target_text[: -len(" (deleted)")]
            target = _path(target_text)
        except OSError:
            continue
        if _protected_path(target):
            protected.append(f"fd={descriptor.name}:{target}")
    return sorted(protected)


def snapshot_child_processes() -> frozenset[int]:
    """Snapshot direct OS children without reading their arguments or environment."""
    parent_pid = os.getpid()
    children: set[int] = set()
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            stat = (entry / "stat").read_text(encoding="utf-8")
            fields = stat[stat.rfind(")") + 2 :].split()
            process_parent = int(fields[1])
        except (IndexError, OSError, ValueError):
            continue
        if process_parent == parent_pid:
            children.add(int(entry.name))
    return frozenset(children)


def _reap_pid(pid: int) -> None:
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    descriptor: int | None = None
    try:
        if hasattr(os, "pidfd_open"):
            descriptor = os.pidfd_open(pid)
            select.select([descriptor], [], [], 0.5)
        try:
            waited, _status = os.waitpid(pid, os.WNOHANG)
        except ChildProcessError:
            return
        if waited == pid:
            return
        os.kill(pid, signal.SIGKILL)
        os.waitpid(pid, 0)
    except (ChildProcessError, ProcessLookupError):
        return
    finally:
        if descriptor is not None:
            os.close(descriptor)


def cleanup_new_child_processes(baseline: Iterable[int]) -> list[str]:
    baseline_set = set(baseline)
    survivors = sorted(snapshot_child_processes() - baseline_set)
    for pid in survivors:
        _reap_pid(pid)
    return [f"pid={pid}" for pid in survivors]
