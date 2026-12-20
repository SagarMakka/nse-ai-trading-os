import fcntl
import json
import os
import shutil
import stat
import tempfile
import time
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

ROOT = Path(__file__).resolve().parent.parent
PRODUCTION_DATA_ROOT = (ROOT / "data").resolve()
STATE_ROOT_ENV = "NSE_STATE_ROOT"
TEST_MODE_ENV = "NSE_TEST_MODE"
ISOLATION_REQUIRED_ENV = "NSE_STATE_ISOLATION_REQUIRED"
STATE_READ_ONLY_ENV = "NSE_STATE_READ_ONLY"
ISOLATION_MARKER = ".nse-isolated-state"
_STATE_ROOT_OVERRIDE: ContextVar[Path | None] = ContextVar(
    "nse_state_root_override",
    default=None,
)
_STATE_READ_ONLY: ContextVar[bool] = ContextVar(
    "nse_state_read_only",
    default=False,
)
_CANONICAL_PROJECTION_WRITE: ContextVar[bool] = ContextVar(
    "nse_canonical_projection_write",
    default=False,
)

CANONICAL_EXECUTION_PROJECTION_FILES = {
    "orders.json",
    "positions.json",
    "daily_state.json",
    "paper_transaction_journal.json",
    "trade_journal.json",
    "audit_log.json",
}
CANONICAL_EXECUTION_ACTIVATION_MARKER = "execution_lifecycle_activation.json"


class StateRootSafetyError(RuntimeError):
    """Raised when an isolated process could reach repository runtime state."""


class StateReadLockTimeout(TimeoutError):
    """Raised when a passive state read cannot acquire its lock promptly."""


READ_ONLY_JSON_MAX_BYTES = 8 * 1024 * 1024


def _enabled(name: str) -> bool:
    return str(os.getenv(name, "")).strip().lower() in {"1", "true", "yes", "on"}


def _resolved(path: str | os.PathLike[str] | Path) -> Path:
    return Path(path).expanduser().resolve(strict=False)


def _within(path: Path, parent: Path) -> bool:
    try:
        path.relative_to(parent)
        return True
    except ValueError:
        return False


def validate_isolated_state_root(
    path: str | os.PathLike[str] | Path,
    purpose: str = "isolated state",
) -> Path:
    """Validate a dedicated test/simulation root without touching its contents."""
    if path is None or not str(path).strip():
        raise StateRootSafetyError(f"{purpose}: an explicit external state root is required")
    resolved = _resolved(path)
    _validate_external_location(resolved, purpose)
    if resolved.exists():
        if not resolved.is_dir():
            raise StateRootSafetyError(f"{purpose}: state root is not a directory: {resolved}")
        marker = resolved / ISOLATION_MARKER
        try:
            non_marker_entries = [entry for entry in resolved.iterdir() if entry != marker]
        except OSError as exc:
            raise StateRootSafetyError(
                f"{purpose}: state root cannot be inspected safely: {resolved}"
            ) from exc
        if non_marker_entries and not marker.is_file():
            raise StateRootSafetyError(
                f"{purpose}: existing nonempty state root is not marked as isolated: {resolved}"
            )
    return resolved


def _validate_external_location(resolved: Path, purpose: str) -> Path:
    repository_root = ROOT.resolve()
    unsafe_shared_roots = {
        Path(resolved.anchor).resolve(),
        Path(tempfile.gettempdir()).resolve(),
    }
    if (
        resolved in unsafe_shared_roots
        or _within(resolved, repository_root)
        or _within(repository_root, resolved)
    ):
        raise StateRootSafetyError(
            f"{purpose}: state root must be a dedicated directory outside repository "
            f"{repository_root}, not a repository path, ancestor, or shared system root"
        )
    return resolved


def _mark_isolated_state_root(root: Path, purpose: str) -> Path:
    root = validate_isolated_state_root(root, purpose=purpose)
    root.mkdir(parents=True, exist_ok=True)
    marker = root / ISOLATION_MARKER
    if not marker.exists():
        marker.write_text("isolated NSE test/simulation state\n", encoding="utf-8")
    return root


def mark_test_state_root(path: str | os.PathLike[str] | Path) -> Path:
    """Mark a pre-populated external test fixture root for child inheritance."""
    if not _enabled(TEST_MODE_ENV):
        raise StateRootSafetyError("mark_test_state_root is available only in NSE_TEST_MODE")
    root = _validate_external_location(_resolved(path), purpose="pytest child state")
    root.mkdir(parents=True, exist_ok=True)
    marker = root / ISOLATION_MARKER
    if not marker.exists():
        marker.write_text("isolated NSE test/simulation state\n", encoding="utf-8")
    return root


def _initial_state_root() -> Path:
    configured = os.getenv(STATE_ROOT_ENV, "").strip()
    if _enabled(TEST_MODE_ENV) or _enabled(ISOLATION_REQUIRED_ENV):
        if not configured:
            raise StateRootSafetyError(
                f"isolated mode requires an explicit {STATE_ROOT_ENV} outside the repository"
            )
        return _mark_isolated_state_root(
            _resolved(configured),
            purpose="isolated process",
        )
    # NSE_STATE_ROOT is an isolation contract, not a second production truth.
    return PRODUCTION_DATA_ROOT


DATA = _initial_state_root()


def get_state_root() -> Path:
    """Return the active state directory, honoring test-time DATA monkeypatches."""
    override = _STATE_ROOT_OVERRIDE.get()
    isolated = (
        override is not None
        or _enabled(TEST_MODE_ENV)
        or _enabled(ISOLATION_REQUIRED_ENV)
    )
    if override is None and isolated and not os.getenv(STATE_ROOT_ENV, "").strip():
        raise StateRootSafetyError(
            f"isolated mode requires an explicit {STATE_ROOT_ENV} outside the repository"
        )
    root = _resolved(override if override is not None else DATA)
    if isolated:
        configured = os.getenv(STATE_ROOT_ENV, "").strip()
        if override is not None or (configured and root == _resolved(configured)):
            return validate_isolated_state_root(root, purpose="isolated process")
        # Backward-compatible per-test DATA monkeypatches may already contain
        # fixtures; they still must be outside every repository path/ancestor.
        return _validate_external_location(root, purpose="isolated process")
    return root


def assert_state_write_allowed(path: str | os.PathLike[str] | Path) -> Path:
    """Fail closed before an isolated process writes repository production data."""
    resolved = _resolved(path)
    if state_is_read_only():
        raise StateRootSafetyError(
            f"read-only state context refused write: {resolved}"
        )
    if (
        resolved.name in CANONICAL_EXECUTION_PROJECTION_FILES
        and canonical_execution_projection_only()
        and not _CANONICAL_PROJECTION_WRITE.get()
    ):
        raise StateRootSafetyError(
            f"canonical execution projection is read-only outside projector: {resolved.name}"
        )
    override = _STATE_ROOT_OVERRIDE.get()
    isolated = (
        override is not None
        or _enabled(TEST_MODE_ENV)
        or _enabled(ISOLATION_REQUIRED_ENV)
    )
    if isolated:
        if override is None and not os.getenv(STATE_ROOT_ENV, "").strip():
            raise StateRootSafetyError(
                f"isolated mode requires an explicit {STATE_ROOT_ENV} outside the repository"
            )
        if _within(resolved, PRODUCTION_DATA_ROOT):
            raise StateRootSafetyError(
                f"isolated state write refused under production data root: {resolved}"
            )
    return resolved


def canonical_execution_projection_only() -> bool:
    """Return True when either activation record makes canonical JSON read-only."""

    root = get_state_root()
    marker = root / CANONICAL_EXECUTION_ACTIVATION_MARKER
    if marker.is_file():
        try:
            payload = json.loads(marker.read_text(encoding="utf-8"))
        except Exception:
            return True
        if isinstance(payload, dict) and payload.get("status") == "ACTIVE":
            return True

    # Import lazily to keep storage as the dependency root. Status inspection is
    # read-only and independently observes the SQLite-side activation claim when
    # the filesystem marker has been removed or replaced.
    try:
        from app.canonical_execution_store import ACTIVE, CanonicalExecutionStore, database_path

        state = CanonicalExecutionStore(database_path(root)).status(run_integrity_check=False)
        activation = state.get("activation") if isinstance(state.get("activation"), dict) else {}
        return activation.get("status") == ACTIVE
    except Exception:
        return False


@contextmanager
def canonical_projection_write_context() -> Iterator[None]:
    """Authorize only the canonical post-commit compatibility projector."""

    token = _CANONICAL_PROJECTION_WRITE.set(True)
    try:
        yield
    finally:
        _CANONICAL_PROJECTION_WRITE.reset(token)


def _safe_relative_state_path(value: str | os.PathLike[str] | Path) -> Path:
    relative = Path(value)
    if relative.is_absolute() or any(part in {"", ".", ".."} for part in relative.parts):
        raise StateRootSafetyError(f"state path must be relative and traversal-free: {value!s}")
    return relative


def resolve_state_path(
    relative_path: str | os.PathLike[str] | Path,
    *,
    project_root: str | os.PathLike[str] | Path | None = None,
) -> Path:
    """Resolve a legacy ``data/...`` path through the active state root by default."""
    relative = _safe_relative_state_path(relative_path)
    if project_root is not None:
        return Path(project_root) / relative
    parts = (
        relative.parts[1:]
        if relative.parts and relative.parts[0] == "data"
        else relative.parts
    )
    return get_state_root().joinpath(*parts)


@contextmanager
def state_root_context(
    path: str | os.PathLike[str] | Path,
    purpose: str = "isolated state",
) -> Iterator[Path]:
    """Temporarily route storage-backed writes to an explicit external root."""
    root = _mark_isolated_state_root(_resolved(path), purpose=purpose)
    token = _STATE_ROOT_OVERRIDE.set(root)
    try:
        yield root
    finally:
        _STATE_ROOT_OVERRIDE.reset(token)


@contextmanager
def read_only_state_context() -> Iterator[Path]:
    """Make storage reads passive and fail closed on every storage write."""
    token = _STATE_READ_ONLY.set(True)
    previous = os.environ.get(STATE_READ_ONLY_ENV)
    os.environ[STATE_READ_ONLY_ENV] = "true"
    try:
        yield get_state_root()
    finally:
        if previous is None:
            os.environ.pop(STATE_READ_ONLY_ENV, None)
        else:
            os.environ[STATE_READ_ONLY_ENV] = previous
        _STATE_READ_ONLY.reset(token)


def state_is_read_only() -> bool:
    return _STATE_READ_ONLY.get() or _enabled(STATE_READ_ONLY_ENV)


HEALTH_FILE = "state_file_health.json"
CRITICAL_STATE_FILES = {
    "orders.json",
    "positions.json",
    "daily_state.json",
    "paper_session_state.json",
    "final_30_today.json",
    "final_30_candidates.json",
}

DEFAULTS = {
    "positions.json": [],
    "orders.json": [],
    "trade_journal.json": [],
    "audit_log.json": [],
    "market_snapshots.json": [],
    "dhan_market_snapshot.json": {},
    "dhan_candle_cache.json": {},
    "daily_state.json": {"date": None, "trades": 0, "realized_pnl": 0, "halted": False},
    "mode_state.json": {"TRADING_MODE": "PAPER"},
    "kill_switch.json": {"halted": False, "reason": ""},
    "agent_bridge_candidates.json": [],
    "agent_bridge_audit.json": [],
    "learning_records.json": [],
    "learning_strategy_scorecard.json": {"as_of": None, "strategies": []},
    "learning_regime_scorecard.json": {"as_of": None, "regimes": []},
    "learning_agent_scorecard.json": {"as_of": None, "agents": []},
    "learning_rejected_review.json": {"as_of": None, "hindsight_only": True, "rows": []},
    "learning_recommendations.json": {"as_of": None, "weights": []},
    "learning_runs.json": [],
    "learning_applied_changes.json": [],
    "dhan_provider_state.json": {},
    "paperclip_issue_runner.json": {"status": "CODEX_MANUAL_RESOLUTION", "reason": "Manual Codex target-host resolution accepted", "last_error_type": None},
}

def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _safe_name(name: str) -> str:
    return str(name).replace("/", "__").replace("\\", "__")


def _path(name: str) -> Path:
    return get_state_root() / _safe_relative_state_path(name)


def _backup_dir() -> Path:
    return get_state_root() / "backups"


def _lock_dir() -> Path:
    return get_state_root() / ".locks"


def _backup_path(name: str) -> Path:
    return _backup_dir() / f"{_safe_name(name)}.bak"


def _lock_path(name: str) -> Path:
    return _lock_dir() / f"{_safe_name(name)}.lock"


def _direct_write_health(health: dict) -> None:
    root = get_state_root()
    assert_state_write_allowed(root / HEALTH_FILE)
    try:
        root.mkdir(parents=True, exist_ok=True)
        tmp = root / f".{HEALTH_FILE}.tmp"
        tmp.write_text(json.dumps(health, indent=2, default=str))
        os.replace(tmp, root / HEALTH_FILE)
    except Exception:
        pass


def _read_health() -> dict:
    try:
        value = json.loads((get_state_root() / HEALTH_FILE).read_text())
        return value if isinstance(value, dict) else {}
    except Exception:
        return {}


def _mark_health(name: str, status: str, reason: str | None = None) -> None:
    if name == HEALTH_FILE:
        return
    health = _read_health()
    files = health.get("files") if isinstance(health.get("files"), dict) else {}
    row = {
        "status": status,
        "reason": reason,
        "updated_at": _utc_now(),
    }
    files[name] = row
    health["files"] = files
    if any(
        key in CRITICAL_STATE_FILES and isinstance(value, dict) and str(value.get("status")) == "CORRUPT_BLOCK_TRADING"
        for key, value in files.items()
    ):
        health["state_file_health"] = "CORRUPT_BLOCK_TRADING"
    elif any(isinstance(value, dict) and str(value.get("status")) == "CORRUPT_RECOVERED" for value in files.values()):
        health["state_file_health"] = "CORRUPT_RECOVERED"
    else:
        health["state_file_health"] = "OK"
    health["updated_at"] = _utc_now()
    _direct_write_health(health)


def _json_valid(path: Path) -> bool:
    try:
        json.loads(path.read_text())
        return True
    except Exception:
        return False


def ensure():
    root = get_state_root()
    assert_state_write_allowed(root)
    root.mkdir(parents=True, exist_ok=True)
    _backup_dir().mkdir(parents=True, exist_ok=True)
    _lock_dir().mkdir(parents=True, exist_ok=True)
    projection_only = canonical_execution_projection_only()
    for name, value in DEFAULTS.items():
        if (
            projection_only
            and name in CANONICAL_EXECUTION_PROJECTION_FILES
            and not _CANONICAL_PROJECTION_WRITE.get()
        ):
            continue
        path = root / name
        if not path.exists():
            _atomic_write_unlocked(path, value)
            _atomic_write_unlocked(_backup_path(name), value)

def read_json(name, default):
    if state_is_read_only():
        path = _path(name)
        lock_path = _lock_path(name)
        lock_handle = None
        try:
            # Atomic state writers replace the JSON file. If a lock file exists,
            # honor it with a bounded shared lock; never create directories or
            # lock files from a readiness read.
            if lock_path.is_file():
                lock_handle = lock_path.open("rb")
                deadline = time.monotonic() + 0.10
                while True:
                    try:
                        fcntl.flock(lock_handle.fileno(), fcntl.LOCK_SH | fcntl.LOCK_NB)
                        break
                    except BlockingIOError as exc:
                        if time.monotonic() >= deadline:
                            raise StateReadLockTimeout(f"STATE_READ_LOCK_TIMEOUT:{name}") from exc
                        time.sleep(0.005)
            descriptor = os.open(path, os.O_RDONLY | os.O_NONBLOCK | getattr(os, "O_NOFOLLOW", 0))
            with os.fdopen(descriptor, "rb") as state_file:
                info = os.fstat(state_file.fileno())
                if not stat.S_ISREG(info.st_mode) or info.st_size > READ_ONLY_JSON_MAX_BYTES:
                    return default
                raw = state_file.read(READ_ONLY_JSON_MAX_BYTES + 1)
            if len(raw) > READ_ONLY_JSON_MAX_BYTES:
                return default
            return json.loads(raw)
        except StateReadLockTimeout:
            raise
        except (OSError, ValueError, TypeError):
            return default
        finally:
            if lock_handle is not None:
                try:
                    fcntl.flock(lock_handle.fileno(), fcntl.LOCK_UN)
                finally:
                    lock_handle.close()
    ensure()
    path = _path(name)
    lock_path = _lock_path(name)
    try:
        with lock_path.open("a+") as lock:
            fcntl.flock(lock.fileno(), fcntl.LOCK_SH)
            try:
                return json.loads(path.read_text())
            except FileNotFoundError:
                _mark_health(name, "MISSING_DEFAULT_USED", "file missing")
                return default
            except Exception as exc:
                backup = _backup_path(name)
                if name in CRITICAL_STATE_FILES:
                    _mark_health(name, "CORRUPT_BLOCK_TRADING", str(exc)[:160])
                    return default
                if backup.exists():
                    try:
                        recovered = json.loads(backup.read_text())
                        _atomic_write_unlocked(path, recovered)
                        _mark_health(name, "CORRUPT_RECOVERED", str(exc)[:160])
                        return recovered
                    except Exception:
                        pass
                _mark_health(name, "CORRUPT_DEFAULT_USED", str(exc)[:160])
                return default
            finally:
                fcntl.flock(lock.fileno(), fcntl.LOCK_UN)
    except Exception as exc:
        _mark_health(name, "READ_FAILED", str(exc)[:160])
        return default


def _atomic_write_unlocked(path: Path, data):
    assert_state_write_allowed(path)
    payload = json.dumps(data, indent=2, default=str)
    json.loads(payload)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
        try:
            dir_fd = os.open(str(path.parent), os.O_DIRECTORY)
            try:
                os.fsync(dir_fd)
            finally:
                os.close(dir_fd)
        except Exception:
            pass
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except Exception:
                pass


def write_json(name, data):
    ensure()
    path = _path(name)
    lock_path = _lock_path(name)
    with lock_path.open("a+") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        try:
            if path.exists() and _json_valid(path):
                _atomic_write_unlocked(_backup_path(name), json.loads(path.read_text()))
            _atomic_write_unlocked(path, data)
            _mark_health(name, "OK")
        finally:
            fcntl.flock(lock.fileno(), fcntl.LOCK_UN)

def append_json(name, item):
    ensure()
    path = _path(name)
    lock_path = _lock_path(name)
    with lock_path.open("a+") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        try:
            try:
                data = json.loads(path.read_text())
            except FileNotFoundError:
                data = []
            except Exception as exc:
                status = "CORRUPT_BLOCK_TRADING" if name in CRITICAL_STATE_FILES else "CORRUPT_DEFAULT_USED"
                _mark_health(name, status, str(exc)[:160])
                if name in CRITICAL_STATE_FILES:
                    raise ValueError(f"critical state is corrupt: {name}") from exc
                quarantine = path.with_name(f"{path.name}.corrupt.{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%f')}")
                assert_state_write_allowed(path)
                assert_state_write_allowed(quarantine)
                os.replace(path, quarantine)
                data = []
            if not isinstance(data, list):
                raise ValueError(f"append target is not a list: {name}")
            if path.exists() and _json_valid(path):
                _atomic_write_unlocked(_backup_path(name), data)
            data.append(item)
            _atomic_write_unlocked(path, data)
            _mark_health(name, "OK")
        finally:
            fcntl.flock(lock.fileno(), fcntl.LOCK_UN)


def state_file_health() -> dict:
    disk = disk_space_status()
    if state_is_read_only():
        health = _read_health()
        files = health.get("files") if isinstance(health.get("files"), dict) else {}
        corrupt = [
            name
            for name in CRITICAL_STATE_FILES
            if _path(name).exists() and not _json_valid(_path(name))
        ]
        passive_files = dict(files)
        for name in corrupt:
            passive_files[name] = {
                "status": "CORRUPT_BLOCK_TRADING",
                "reason": "invalid JSON observed in read-only state context",
            }
        return {
            "state_file_health": (
                "CORRUPT_BLOCK_TRADING"
                if corrupt
                else health.get("state_file_health") or "OK"
            ),
            "files": passive_files,
            "critical_files": sorted(CRITICAL_STATE_FILES),
            "updated_at": health.get("updated_at"),
            "disk_space": disk,
        }
    ensure()
    health = _read_health()
    files = health.get("files") if isinstance(health.get("files"), dict) else {}
    for name in CRITICAL_STATE_FILES:
        path = _path(name)
        if path.exists() and not _json_valid(path):
            _mark_health(name, "CORRUPT_BLOCK_TRADING", "invalid JSON on health check")
            health = _read_health()
            files = health.get("files") if isinstance(health.get("files"), dict) else {}
        elif not path.exists() and isinstance(files.get(name), dict) and files[name].get("status") == "CORRUPT_BLOCK_TRADING":
            _mark_health(name, "MISSING_DEFAULT_USED", "file missing")
            health = _read_health()
            files = health.get("files") if isinstance(health.get("files"), dict) else {}
    status = health.get("state_file_health") or "OK"
    return {
        "state_file_health": status,
        "files": files,
        "critical_files": sorted(CRITICAL_STATE_FILES),
        "updated_at": health.get("updated_at"),
        "disk_space": disk,
    }


def disk_space_status(
    *,
    warning_free_bytes: int = 1_000_000_000,
    critical_free_bytes: int = 250_000_000,
) -> dict:
    try:
        usage = shutil.disk_usage(get_state_root())
    except Exception as exc:
        return {
            "status": "DISK_SPACE_UNKNOWN",
            "warning": True,
            "reason": str(exc)[:160],
        }
    if usage.free < critical_free_bytes:
        status = "DISK_SPACE_CRITICAL"
    elif usage.free < warning_free_bytes:
        status = "DISK_SPACE_WARNING"
    else:
        status = "DISK_SPACE_OK"
    return {
        "status": status,
        "free_bytes": usage.free,
        "total_bytes": usage.total,
        "used_bytes": usage.used,
        "warning_free_bytes": warning_free_bytes,
        "critical_free_bytes": critical_free_bytes,
        "warning": status != "DISK_SPACE_OK",
    }


def critical_state_blocker() -> dict:
    health = state_file_health()
    blockers = [
        name
        for name, row in (health.get("files") or {}).items()
        if name in CRITICAL_STATE_FILES
        and isinstance(row, dict)
        and row.get("status") == "CORRUPT_BLOCK_TRADING"
        and _path(name).exists()
        and not _json_valid(_path(name))
    ]
    return {
        "blocked": bool(blockers),
        "reason": "STATE_FILE_CORRUPT_BLOCK_TRADING" if blockers else None,
        "files": blockers,
        "state_file_health": health.get("state_file_health"),
    }
