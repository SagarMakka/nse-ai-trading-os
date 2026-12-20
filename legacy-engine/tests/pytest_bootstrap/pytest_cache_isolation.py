"""Early pytest plugin routing cache state outside the production repository."""

from __future__ import annotations

import json
import locale
import os
import shutil
import stat
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

import pytest


CACHE_PARENT = Path(tempfile.gettempdir()) / "nse-pytest-cache"
BYTECODE_CACHE_ROOT = Path(tempfile.gettempdir()) / "nse-pytest-bytecode"
MAX_RETAINED_RUNS = 20
DETERMINISTIC_HASH_SEED = "0"
DETERMINISTIC_TIMEZONE = "UTC"
DETERMINISTIC_LANGUAGE = "C"
_ACTIVE_RUN_ROOT: Path | None = None


def _deterministic_locale() -> str:
    for candidate in ("C.UTF-8", "C"):
        try:
            locale.setlocale(locale.LC_ALL, candidate)
        except locale.Error:
            continue
        return candidate
    return "C"


def apply_deterministic_process_environment() -> dict[str, str]:
    """Apply the process-wide pytest determinism contract."""
    selected_locale = _deterministic_locale()
    BYTECODE_CACHE_ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
    BYTECODE_CACHE_ROOT.chmod(0o700)
    os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
    os.environ["PYTHONPYCACHEPREFIX"] = str(BYTECODE_CACHE_ROOT)
    os.environ["PYTHONHASHSEED"] = DETERMINISTIC_HASH_SEED
    os.environ["TZ"] = DETERMINISTIC_TIMEZONE
    os.environ["LC_ALL"] = selected_locale
    os.environ["LANG"] = selected_locale
    os.environ["LANGUAGE"] = DETERMINISTIC_LANGUAGE
    sys.dont_write_bytecode = True
    sys.pycache_prefix = str(BYTECODE_CACHE_ROOT)
    if hasattr(time, "tzset"):
        time.tzset()
    return {
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONPYCACHEPREFIX": str(BYTECODE_CACHE_ROOT),
        "PYTHONHASHSEED": DETERMINISTIC_HASH_SEED,
        "TZ": DETERMINISTIC_TIMEZONE,
        "LC_ALL": selected_locale,
        "LANG": selected_locale,
        "LANGUAGE": DETERMINISTIC_LANGUAGE,
    }


def ensure_hash_seed_or_reexec(args: list[str]) -> None:
    """Re-exec pytest once when the interpreter was not started deterministically."""
    if os.environ.get("PYTHONHASHSEED") == DETERMINISTIC_HASH_SEED:
        return
    if os.environ.get("NSE_PYTEST_HASHSEED_REEXECED") == "true":
        raise RuntimeError(
            "pytest hash seed is not deterministic after one controlled re-exec"
        )
    environment = dict(os.environ)
    environment.update(apply_deterministic_process_environment())
    environment["NSE_PYTEST_HASHSEED_REEXECED"] = "true"
    os.execvpe(
        sys.executable,
        [sys.executable, "-m", "pytest", *args],
        environment,
    )


apply_deterministic_process_environment()


def _private_directory(path: Path) -> Path:
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.chmod(0o700)
    return path


def _validated_cache_value(name: str, value: Any) -> Any:
    if name == "lastfailed" and isinstance(value, dict):
        if all(isinstance(key, str) and isinstance(flag, bool) for key, flag in value.items()):
            return value
    if name == "nodeids" and isinstance(value, list):
        if all(isinstance(nodeid, str) for nodeid in value):
            return value
    raise ValueError(f"unsupported pytest cache value: {name}")


def seed_debug_cache(previous: Path, destination: Path) -> None:
    """Copy only pytest node IDs/failure IDs; never copy arbitrary cached state."""
    destination_values = destination / "v" / "cache"
    copied = False
    for name in ("lastfailed", "nodeids"):
        source = previous / "v" / "cache" / name
        if not source.is_file():
            continue
        try:
            value = _validated_cache_value(
                name,
                json.loads(source.read_text(encoding="utf-8")),
            )
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            continue
        _private_directory(destination_values)
        target = destination_values / name
        target.write_text(json.dumps(value, indent=2), encoding="utf-8")
        target.chmod(0o600)
        copied = True
    if copied:
        destination.chmod(0o700)


def _latest_cache(*, excluding: Path) -> Path | None:
    candidates = sorted(
        (
            path
            for path in CACHE_PARENT.glob("run-*")
            if path.is_dir() and path != excluding and (path / "cache").is_dir()
        ),
        key=lambda path: path.stat().st_mtime_ns,
        reverse=True,
    )
    return candidates[0] / "cache" if candidates else None


def _debug_order_requested(args: list[str]) -> bool:
    return any(
        argument in {"--lf", "--last-failed", "--ff", "--failed-first"}
        for argument in args
    )


def _prune_old_runs(*, active: Path) -> None:
    runs = sorted(
        (
            path
            for path in CACHE_PARENT.glob("run-*")
            if path.is_dir() and path != active
        ),
        key=lambda path: path.stat().st_mtime_ns,
        reverse=True,
    )
    for stale in runs[MAX_RETAINED_RUNS - 1 :]:
        try:
            if stale.resolve().parent == CACHE_PARENT.resolve():
                shutil.rmtree(stale)
        except OSError:
            continue


@pytest.hookimpl
def pytest_load_initial_conftests(
    early_config: pytest.Config,
    parser: pytest.Parser,
    args: list[str],
) -> None:
    """Choose the cache root before pytest's cache provider is configured."""
    del parser
    global _ACTIVE_RUN_ROOT
    ensure_hash_seed_or_reexec(args)
    apply_deterministic_process_environment()
    _private_directory(CACHE_PARENT)
    run_root = Path(
        tempfile.mkdtemp(prefix=f"run-{os.getpid()}-", dir=CACHE_PARENT)
    ).resolve()
    run_root.chmod(0o700)
    cache_root = run_root / "cache"
    _private_directory(cache_root)

    if _debug_order_requested(args):
        previous = _latest_cache(excluding=run_root)
        if previous is not None:
            seed_debug_cache(previous, cache_root)

    early_config.inicfg["cache_dir"] = str(cache_root)
    early_config._inicache.pop("cache_dir", None)  # noqa: SLF001
    os.environ["NSE_PYTEST_CACHE_DIR"] = str(cache_root)
    _ACTIVE_RUN_ROOT = run_root
    _prune_old_runs(active=run_root)


def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
    del session
    if _ACTIVE_RUN_ROOT is None:
        return
    metadata = _ACTIVE_RUN_ROOT / "run-result.json"
    metadata.write_text(
        json.dumps(
            {
                "exit_code": int(exitstatus),
                "contains_secret_values": False,
                "retention": f"latest {MAX_RETAINED_RUNS} runs",
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    metadata.chmod(stat.S_IRUSR | stat.S_IWUSR)
