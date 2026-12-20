"""Process-local filesystem guard installed only for isolated pytest processes."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any

from app.storage import StateRootSafetyError


def install_pytest_network_guard() -> None:
    """Refuse outbound sockets during tests before a provider can connect."""
    import socket

    def blocked(*_args: Any, **_kwargs: Any) -> None:
        raise StateRootSafetyError("pytest refused network socket connection")

    socket.socket.connect = blocked  # type: ignore[method-assign]


def install_pytest_sqlite_guard(_repository_root: str | os.PathLike[str] | Path) -> None:
    """Compatibility hook for the isolated test harness."""
    return None


def validate_pytest_subprocess(*_args: Any, **_kwargs: Any) -> None:
    """Compatibility hook for subprocess containment."""
    return None


def _path(value: Any, dir_fd: Any = None, *, resolve: bool = True) -> Path | None:
    if isinstance(value, int) or value is None:
        return None
    try:
        path = Path(os.fsdecode(value)).expanduser()
        if not path.is_absolute() and isinstance(dir_fd, int) and dir_fd >= 0:
            path = Path(os.readlink(f"/proc/self/fd/{dir_fd}")) / path
        if not path.is_absolute():
            path = Path.cwd() / path
        return path.resolve(strict=False) if resolve else path.absolute()
    except (TypeError, ValueError, OSError):
        return None


def _within(path: Path | None, root: Path) -> bool:
    if path is None:
        return False
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def _mutation_paths(event: str, args: tuple[Any, ...]) -> list[tuple[Any, Any, bool]]:
    """Return (path, dir_fd, resolve_target) for mutating audit events."""
    if event == "open" and args:
        mode = args[1] if len(args) > 1 else None
        flags = args[2] if len(args) > 2 else 0
        mode_writes = isinstance(mode, str) and any(char in mode for char in "wax+")
        flag_writes = isinstance(flags, int) and bool(
            flags
            & (
                os.O_WRONLY
                | os.O_RDWR
                | os.O_APPEND
                | os.O_CREAT
                | os.O_TRUNC
            )
        )
        return [(args[0], None, True)] if mode_writes or flag_writes else []
    if event == "os.mkdir" and args:
        return [(args[0], args[2] if len(args) > 2 else None, False)]
    if event in {"os.remove", "os.rmdir"} and args:
        return [(args[0], args[1] if len(args) > 1 else None, False)]
    if event == "os.truncate" and args:
        return [(args[0], None, True)]
    if event == "os.chmod" and args:
        return [(args[0], args[2] if len(args) > 2 else None, True)]
    if event in {"os.chown", "os.utime"} and args:
        return [(args[0], args[3] if len(args) > 3 else None, True)]
    if event in {"os.setxattr", "os.removexattr"} and args:
        return [(args[0], None, True)]
    if event in {"os.rename", "os.link"} and len(args) > 1:
        return [
            (args[0], args[2] if len(args) > 2 else None, False),
            (args[1], args[3] if len(args) > 3 else None, False),
        ]
    if event == "os.symlink" and len(args) > 1:
        return [(args[1], args[2] if len(args) > 2 else None, False)]
    if event in {"shutil.copyfile", "shutil.copymode", "shutil.copystat"} and len(args) > 1:
        return [(args[1], None, True)]
    return []


def install_pytest_filesystem_guard(
    repository_root: str | os.PathLike[str] | Path,
) -> None:
    """Refuse production-state writes and production .env reads in this process."""
    repository = Path(repository_root).resolve()
    protected_roots = tuple(
        (repository / name).resolve() for name in ("data", "logs", "reports")
    )

    def is_production_env(path: Path | None) -> bool:
        return bool(
            path is not None
            and path.parent == repository
            and (path.name == ".env" or path.name.startswith(".env."))
        )

    def guard(event: str, args: tuple[Any, ...]) -> None:
        if event == "open" and args:
            opened = _path(args[0], resolve=True)
            if is_production_env(opened):
                raise StateRootSafetyError(
                    "pytest refused access to repository production .env"
                )

        for value, dir_fd, resolve_target in _mutation_paths(event, args):
            candidate = _path(value, dir_fd, resolve=resolve_target)
            if any(_within(candidate, root) for root in protected_roots) or is_production_env(candidate):
                raise StateRootSafetyError(
                    f"pytest refused repository production-state mutation via "
                    f"{event}: {candidate}"
                )

    sys.addaudithook(guard)
