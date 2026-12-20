from __future__ import annotations

import hashlib
import fcntl
import os
import stat
import subprocess
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator
from uuid import uuid4

from app import storage

RUNTIME_LEASE_FILE = "paper_runtime_lifecycle_lease.json"
SUPERVISOR_LEASE_FILE = "market_open_supervisor_lifecycle_lease.json"
AUTO_APPROVAL_FILE = "war_room_paper_auto_approval.json"
PAPER_SESSION_STATE_FILE = "paper_session_state.json"
AUDIT_LOG_FILE = "audit_log.json"
LIFECYCLE_ADMISSION_LOCK_FILE = "runtime-lifecycle-admission.lock"
_MUTATION_LOCAL = threading.local()

LEASE_TTL_SECONDS = 180
SUPERVISOR_LEASE_TTL_SECONDS = 180
CANONICAL_SESSION_NAME = "nse-paper-session"
CANONICAL_SESSION_COMMAND = (
    "cd /root/nse-trading-engine && "
    "nse-paper-session --interval-seconds 60 >> logs/paper_session.log 2>&1"
)

ACTIVE_SESSION_LEASE_STATUSES = {
    "RUNNING",
    "PAPER_SESSION_READY",
    "PAPER_SESSION_RUNNING",
    "PAPER_SESSION_NO_VALID_SETUP",
    "PAPER_SESSION_ORDER_PLACED",
    "PAPER_SESSION_MONITORING_POSITION",
    "PAPER_ORDER_READY",
    "PAPER_READY_WAITING_FOR_SIGNAL",
    "NO_VALID_SETUP_BUT_SYSTEM_READY",
    "NO_STRATEGY_SETUP",
    "NO_TRADE",
    "SYSTEM_READY_NO_TRADE",
}
ACTIVE_LEASE_STATUSES = {"STARTING"} | ACTIVE_SESSION_LEASE_STATUSES
ACTIVE_LEASE_STATUSES |= {"SESSION_STARTING", "SESSION_RUNNING", "SESSION_ENTRY_BLOCKED", "SESSION_STOPPING"}
ACTIVE_APPROVAL_STATUSES = {"RUNNING", "ACTIVE", "STARTED", "ENABLED"}
ACTIVE_POSITION_STATUSES = {"OPEN", "EXIT_PENDING", "PENDING_ENTRY"}

CANONICAL_LIFECYCLE_STATES = {
    "PREMARKET_ARMED",
    "MARKET_OPEN_HYDRATING",
    "FINAL30_READY",
    "SESSION_STARTING",
    "SESSION_RUNNING",
    "SESSION_ENTRY_BLOCKED",
    "SESSION_STOPPING",
    "SESSION_STOPPED",
    "SESSION_CLOSED_CLEAN",
}


class RuntimeLifecycleAdmissionError(RuntimeError):
    pass


@contextmanager
def lifecycle_admission_lock() -> Iterator[None]:
    """Serialize start/stop admission through process binding or compensation."""

    # A public lifecycle operation can call another lifecycle mutation (for
    # example start -> explicit intent).  Keep the file lock process-wide while
    # making that composition re-entrant in the owning thread.
    depth = int(getattr(_MUTATION_LOCAL, "depth", 0) or 0)
    if depth:
        _MUTATION_LOCAL.depth = depth + 1
        try:
            yield
        finally:
            _MUTATION_LOCAL.depth = depth
        return
    root = storage.get_state_root()
    lock_dir = root / ".locks"
    lock_path = lock_dir / LIFECYCLE_ADMISSION_LOCK_FILE
    for path in (lock_dir, lock_path):
        storage.assert_state_write_allowed(path)
    if lock_dir.is_symlink() or lock_path.is_symlink():
        raise RuntimeLifecycleAdmissionError("lifecycle admission lock unavailable")
    lock_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(lock_dir, 0o700)
    flags = os.O_CREAT | os.O_RDWR
    if hasattr(os, "O_CLOEXEC"):
        flags |= os.O_CLOEXEC
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    try:
        fd = os.open(lock_path, flags, 0o600)
    except OSError as exc:
        raise RuntimeLifecycleAdmissionError(
            "lifecycle admission lock unavailable"
        ) from exc
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise RuntimeLifecycleAdmissionError(
                "lifecycle admission lock unavailable"
            )
        os.fchmod(fd, 0o600)
        fcntl.flock(fd, fcntl.LOCK_EX)
        _MUTATION_LOCAL.depth = 1
        yield
    finally:
        try:
            _MUTATION_LOCAL.depth = 0
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime | None = None) -> str:
    return (dt or _now()).isoformat()


def _today_ist() -> str:
    from zoneinfo import ZoneInfo

    return _now().astimezone(ZoneInfo("Asia/Kolkata")).date().isoformat()


def _as_int(value: Any, default: int = 0) -> int:
    try:
        if value in {None, ""}:
            return default
        return int(value)
    except Exception:
        return default


def _safe_hash(value: Any) -> str:
    raw = repr(value).encode("utf-8", errors="replace")
    return hashlib.sha256(raw).hexdigest()[:16]


def _read_lease() -> dict[str, Any]:
    raw = storage.read_json(RUNTIME_LEASE_FILE, {}) or {}
    return raw if isinstance(raw, dict) else {}


def _write_lease(payload: dict[str, Any]) -> dict[str, Any]:
    storage.write_json(RUNTIME_LEASE_FILE, payload)
    return payload


def _read_supervisor_lease() -> dict[str, Any]:
    raw = storage.read_json(SUPERVISOR_LEASE_FILE, {}) or {}
    return raw if isinstance(raw, dict) else {}


def _write_supervisor_lease(payload: dict[str, Any]) -> dict[str, Any]:
    storage.write_json(SUPERVISOR_LEASE_FILE, payload)
    return payload


def stop_fence_status() -> dict[str, Any]:
    lease = _read_lease()
    fence = lease.get("stop_fence") if isinstance(lease.get("stop_fence"), dict) else {}
    return {
        "active": bool(fence.get("active")),
        "generation": _as_int(fence.get("generation")),
        "reason": fence.get("reason"),
        "requested_by": fence.get("requested_by"),
        "requested_at": fence.get("requested_at"),
        "cleared_at": fence.get("cleared_at"),
        "lease_generation": _as_int(lease.get("generation")),
        "session_id": lease.get("session_id"),
    }


def request_stop_fence(
    *,
    reason: str = "manual_stop",
    requested_by: str = "operator",
) -> dict[str, Any]:
    """Fence all implicit restarts before a running process is asked to stop."""

    with lifecycle_admission_lock():
        lease = _read_lease()
        previous = lease.get("stop_fence") if isinstance(lease.get("stop_fence"), dict) else {}
        generation = max(_as_int(previous.get("generation")), _as_int(lease.get("generation"))) + 1
        fence = {
            "active": True,
            "generation": generation,
            "reason": reason,
            "requested_by": requested_by,
            "requested_at": _iso(),
            "cleared_at": None,
        }
        lease["stop_fence"] = fence
        lease["lifecycle_state"] = "SESSION_STOPPING"
        if str(lease.get("status") or "").upper() in ACTIVE_LEASE_STATUSES:
            lease["status"] = "SESSION_STOPPING"
        _write_lease(lease)
        return {"ok": True, "status": "STOP_FENCE_ACTIVE", "stop_fence": fence, "lease": lease}


def authorize_start_intent(
    *,
    reason: str = "explicit_operator_start",
    requested_by: str = "operator",
) -> dict[str, Any]:
    """Create a new explicit start intent and clear an older stop fence.

    Only operator-facing startup paths should call this. Background supervisors
    must never clear a stop fence by themselves.
    """

    with lifecycle_admission_lock():
        lease = _read_lease()
        previous_fence = lease.get("stop_fence") if isinstance(lease.get("stop_fence"), dict) else {}
        previous_intent = lease.get("start_intent") if isinstance(lease.get("start_intent"), dict) else {}
        today = _today_ist()
        if (
            not previous_fence.get("active")
            and str(previous_intent.get("trading_date") or "") == today
            and str(previous_intent.get("requested_by") or "") == requested_by
        ):
            return {
                "ok": True,
                "status": "START_INTENT_ALREADY_AUTHORIZED",
                "start_intent_generation": _as_int(previous_intent.get("generation")),
                "stop_fence_cleared": False,
                "lease": lease,
            }
        intent_generation = _as_int(lease.get("start_intent_generation")) + 1
        lease["start_intent_generation"] = intent_generation
        lease["start_intent"] = {
            "generation": intent_generation,
            "reason": reason,
            "requested_by": requested_by,
            "requested_at": _iso(),
            "trading_date": today,
        }
        lease["stop_fence"] = {
            **previous_fence,
            "active": False,
            "cleared_at": _iso(),
            "cleared_by": requested_by,
            "clear_reason": reason,
        }
        _write_lease(lease)
        return {
            "ok": True,
            "status": "START_INTENT_AUTHORIZED",
            "start_intent_generation": intent_generation,
            "stop_fence_cleared": bool(previous_fence.get("active")),
            "lease": lease,
        }


def _parse_ts(raw: Any) -> datetime | None:
    try:
        ts = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        return ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)
    except Exception:
        return None


def process_identity(pid: int | None) -> dict[str, Any]:
    pid = _as_int(pid)
    if pid <= 0:
        return {"pid": pid, "alive": False, "identity": None}
    proc_root = Path("/proc") / str(pid)
    try:
        stat_parts = (proc_root / "stat").read_text(errors="replace").split()
        start_ticks = stat_parts[21] if len(stat_parts) > 21 else ""
    except Exception:
        start_ticks = ""
    try:
        executable = os.readlink(proc_root / "exe")
    except Exception:
        executable = ""
    try:
        cmdline = (proc_root / "cmdline").read_bytes().replace(b"\x00", b" ").decode("utf-8", "replace").strip()
    except Exception:
        cmdline = ""
    alive = bool(start_ticks or executable or cmdline)
    identity = _safe_hash({"pid": pid, "start_ticks": start_ticks, "exe": executable, "cmd": cmdline}) if alive else None
    return {
        "pid": pid,
        "alive": alive,
        "process_start_time": start_ticks,
        "executable": executable,
        "command": cmdline,
        "identity": identity,
    }


def claim_supervisor_authority(
    *,
    pid: int | None = None,
    owner: str = "market_open_supervisor",
) -> dict[str, Any]:
    pid = _as_int(pid or os.getpid())
    identity = process_identity(pid)
    if not identity.get("alive") or not identity.get("identity"):
        return {"ok": False, "status": "SUPERVISOR_PROCESS_IDENTITY_UNAVAILABLE"}
    with lifecycle_admission_lock():
        current = _read_supervisor_lease()
        if (
            str(current.get("status") or "").upper() == "ACTIVE"
            and not _lease_expired(current)
            and _lease_process_matches(current)
        ):
            return {"ok": False, "status": "SUPERVISOR_AUTHORITY_ALREADY_CLAIMED", "lease": current}
        generation = _as_int(current.get("generation")) + 1
        lease = {
            "status": "ACTIVE",
            "owner": owner,
            "generation": generation,
            "pid": pid,
            "process_identity": identity.get("identity"),
            "process_start_time": identity.get("process_start_time"),
            "executable": identity.get("executable"),
            "command_identity": _safe_hash(identity.get("command")),
            "lease_revision": _as_int(current.get("lease_revision")) + 1,
            "trading_date": _today_ist(),
            "started_at": _iso(),
            "heartbeat_at": _iso(),
            "expires_at": _iso(_now() + timedelta(seconds=SUPERVISOR_LEASE_TTL_SECONDS)),
            "paper_only": True,
        }
        _write_supervisor_lease(lease)
        return {"ok": True, "status": "SUPERVISOR_AUTHORITY_CLAIMED", "lease": lease}


def validate_supervisor_authority(
    *,
    generation: int,
    pid: int | None = None,
) -> dict[str, Any]:
    lease = _read_supervisor_lease()
    if str(lease.get("status") or "").upper() != "ACTIVE":
        return {"ok": False, "status": "SUPERVISOR_LEASE_NOT_ACTIVE", "lease": lease}
    if _as_int(lease.get("generation")) != _as_int(generation):
        return {"ok": False, "status": "SUPERVISOR_GENERATION_MISMATCH", "lease": lease}
    if pid is not None and _as_int(lease.get("pid")) != _as_int(pid):
        return {"ok": False, "status": "SUPERVISOR_PID_MISMATCH", "lease": lease}
    if _lease_expired(lease):
        return {"ok": False, "status": "SUPERVISOR_LEASE_EXPIRED", "lease": lease}
    if not _lease_process_matches(lease):
        return {"ok": False, "status": "SUPERVISOR_PROCESS_IDENTITY_INVALID", "lease": lease}
    return {"ok": True, "status": "SUPERVISOR_AUTHORITY_VALID", "lease": lease}


def heartbeat_supervisor_authority(*, generation: int, pid: int | None = None) -> dict[str, Any]:
    with lifecycle_admission_lock():
        check = validate_supervisor_authority(generation=generation, pid=pid or os.getpid())
        if not check.get("ok"):
            return check
        lease = dict(check["lease"])
        lease["heartbeat_at"] = _iso()
        lease["expires_at"] = _iso(_now() + timedelta(seconds=SUPERVISOR_LEASE_TTL_SECONDS))
        lease["lease_revision"] = _as_int(lease.get("lease_revision")) + 1
        _write_supervisor_lease(lease)
        return {"ok": True, "status": "SUPERVISOR_HEARTBEAT_OK", "lease": lease}


def release_supervisor_authority(*, generation: int, reason: str = "supervisor_exit", pid: int | None = None) -> dict[str, Any]:
    with lifecycle_admission_lock():
        check = validate_supervisor_authority(generation=generation, pid=pid or os.getpid())
        if not check.get("ok"):
            return check
        lease = dict(check["lease"])
        lease.update({"status": "STOPPED", "stopped_at": _iso(), "stop_reason": reason, "expires_at": _iso(), "lease_revision": _as_int(lease.get("lease_revision")) + 1})
        _write_supervisor_lease(lease)
        return {"ok": True, "status": "SUPERVISOR_AUTHORITY_RELEASED", "lease": lease}


def _lease_expired(lease: dict[str, Any], *, now: datetime | None = None) -> bool:
    expires_at = _parse_ts(lease.get("expires_at"))
    return not expires_at or (now or _now()) >= expires_at


def _lease_process_matches(lease: dict[str, Any]) -> bool:
    pid = _as_int(lease.get("pid"))
    if pid <= 0:
        return False
    current = process_identity(pid)
    return bool(
        current.get("alive")
        and current.get("identity")
        and current.get("identity") == lease.get("process_identity")
    )


def active_runtime_lease(*, now: datetime | None = None) -> dict[str, Any]:
    lease = _read_lease()
    if str(lease.get("status") or "").upper() not in ACTIVE_LEASE_STATUSES:
        return {"active": False, "status": "NO_ACTIVE_LEASE", "lease": lease}
    if _lease_expired(lease, now=now):
        return {"active": False, "status": "LEASE_EXPIRED", "lease": lease}
    if not _lease_process_matches(lease):
        return {"active": False, "status": "LEASE_PROCESS_IDENTITY_INVALID", "lease": lease}
    return {"active": True, "status": "LEASE_ACTIVE", "lease": lease}


def blocking_runtime_lease(*, now: datetime | None = None) -> dict[str, Any]:
    """Return a non-expired lease that must block duplicate starts.

    A RUNNING lease is active only when the exact process identity still
    matches. A STARTING lease has no process identity yet, but it is still a
    live reservation until expiry; starting a second session during that window
    is unsafe.
    """
    lease = _read_lease()
    status = str(lease.get("status") or "").upper()
    if status not in ACTIVE_LEASE_STATUSES:
        return {"blocked": False, "status": "NO_BLOCKING_LEASE", "lease": lease}
    if _lease_expired(lease, now=now):
        return {"blocked": False, "status": "LEASE_EXPIRED", "lease": lease}
    if status == "STARTING":
        return {"blocked": True, "status": "LEASE_STARTING", "lease": lease}
    active = active_runtime_lease(now=now)
    if active.get("active"):
        return {"blocked": True, "status": "LEASE_ACTIVE", "lease": lease}
    return {"blocked": True, "status": active.get("status") or "LEASE_UNVERIFIED", "lease": lease}


def _active_or_blocking_processes() -> dict[str, Any]:
    lease_block = blocking_runtime_lease()
    if lease_block.get("blocked"):
        reason = lease_block.get("status") or "RUNTIME_LEASE_BLOCKS_START"
        if reason == "LEASE_ACTIVE":
            reason = "PAPER_SESSION_ALREADY_RUNNING"
        return {
            "blocked": True,
            "reason": reason,
            "runtime_lease": lease_block.get("lease"),
        }
    try:
        from app.paper_session_control import duplicate_session_blocker, legacy_paper_sessions

        duplicate = duplicate_session_blocker()
        legacy = legacy_paper_sessions()
    except Exception as exc:
        return {"blocked": True, "reason": "PROCESS_DISCOVERY_FAILED", "error": str(exc)[:160]}
    if duplicate.get("duplicate_session_blocked"):
        return {"blocked": True, "reason": duplicate.get("reason") or "DUPLICATE_PAPER_SESSION", **duplicate}
    if legacy:
        return {"blocked": True, "reason": "LEGACY_PAPER_SESSION_PRESENT", "legacy_sessions": legacy}
    active = active_runtime_lease()
    if active.get("active"):
        return {"blocked": True, "reason": "PAPER_SESSION_ALREADY_RUNNING", **active}
    return {"blocked": False, "duplicate_session_blocked": False, "legacy_sessions": legacy}


def _tmux_pane_pid(session_name: str = CANONICAL_SESSION_NAME) -> int | None:
    try:
        proc = subprocess.run(
            ["tmux", "list-panes", "-t", session_name, "-F", "#{pane_pid}"],
            cwd=Path(__file__).resolve().parents[1],
            text=True,
            capture_output=True,
            timeout=5,
        )
    except Exception:
        return None
    if proc.returncode != 0:
        return None
    for raw in proc.stdout.splitlines():
        pid = _as_int(raw)
        if pid > 0:
            return pid
    return None


def reserve_starting_lease(*, command: str = CANONICAL_SESSION_COMMAND, owner: str = "runtime_lifecycle_coordinator") -> dict[str, Any]:
    with lifecycle_admission_lock():
        current = _read_lease()
        generation = _as_int(current.get("generation")) + 1
        session_id = f"PS-{uuid4().hex[:12].upper()}"
        stop_fence = current.get("stop_fence") if isinstance(current.get("stop_fence"), dict) else {"active": False}
        lease = {
        "status": "STARTING",
        "lifecycle_state": "SESSION_STARTING",
        "owner": owner,
        "session_id": session_id,
        "generation": generation,
        "pid": None,
        "process_identity": None,
        "executable": None,
        "command_identity": _safe_hash(command),
        "command": command,
        "heartbeat_at": _iso(),
        "started_at": _iso(),
        "expires_at": _iso(_now() + timedelta(seconds=LEASE_TTL_SECONDS)),
        "paper_only": True,
        "trading_date": _today_ist(),
        "lease_revision": _as_int(current.get("lease_revision")) + 1,
        "start_intent_generation": _as_int(current.get("start_intent_generation")),
        "start_intent": current.get("start_intent") if isinstance(current.get("start_intent"), dict) else {},
        "stop_fence": stop_fence,
        "cycle": 0,
        "cycle_phase": "SESSION_STARTING",
        "cycle_started_at": None,
        "cycle_completed_at": None,
        }
        return _write_lease(lease)


def bind_lease_to_process(
    *,
    pid: int,
    generation: int,
    session_id: str | None = None,
    command: str | None = None,
    bound_role: str = "paper_session_loop",
) -> dict[str, Any]:
    with lifecycle_admission_lock():
        lease = _read_lease()
        if _as_int(lease.get("generation")) != _as_int(generation):
            return {"ok": False, "status": "LEASE_GENERATION_MISMATCH", "lease": lease}
        if session_id and lease.get("session_id") != session_id:
            return {"ok": False, "status": "LEASE_SESSION_MISMATCH", "lease": lease}
        if _lease_expired(lease):
            return {"ok": False, "status": "LEASE_EXPIRED", "lease": lease}
        identity = process_identity(pid)
        if not identity.get("alive") or not identity.get("identity"):
            return {"ok": False, "status": "PROCESS_IDENTITY_UNAVAILABLE", "process": identity}
        lease.update(
        {
            "status": "RUNNING",
            "pid": int(pid),
            "process_identity": identity.get("identity"),
            "process_start_time": identity.get("process_start_time"),
            "executable": identity.get("executable"),
            "command": command or lease.get("command") or identity.get("command"),
            "command_identity": _safe_hash(command or lease.get("command") or identity.get("command")),
            "bound_role": bound_role,
            "heartbeat_at": _iso(),
            "expires_at": _iso(_now() + timedelta(seconds=LEASE_TTL_SECONDS)),
        }
        )
        lease["lease_revision"] = _as_int(lease.get("lease_revision")) + 1
        _write_lease(lease)
        return {"ok": True, "status": "LEASE_BOUND", "lease": lease}


def claim_runtime_lease_for_current_process(*, command: str = CANONICAL_SESSION_COMMAND) -> dict[str, Any]:
    lease = _read_lease()
    fence = stop_fence_status()
    if fence.get("active"):
        return {"ok": False, "status": "LEASE_STOP_FENCED", "stop_fence": fence, "lease": lease}
    status = str(lease.get("status") or "").upper()
    launcher_handoff = bool(
        status == "RUNNING"
        and str(lease.get("bound_role") or "") == "tmux_pane_launcher"
        and not _lease_expired(lease)
    )
    if (status != "STARTING" and not launcher_handoff) or _lease_expired(lease):
        # Direct loop execution is permitted only in isolated test/simulation
        # roots. Production must be admitted by the canonical coordinator.
        if storage.get_state_root().resolve() == storage.PRODUCTION_DATA_ROOT:
            return {"ok": False, "status": "LEASE_START_RESERVATION_REQUIRED", "lease": lease}
        lease = reserve_starting_lease(command=command, owner="paper_session_loop_test_fixture")
    return bind_lease_to_process(
        pid=os.getpid(),
        generation=_as_int(lease.get("generation")),
        session_id=str(lease.get("session_id") or ""),
        command=command,
        bound_role="paper_session_loop",
    )


def heartbeat_runtime_lease(
    *,
    pid: int,
    generation: int,
    session_id: str | None = None,
    status: str = "RUNNING",
    cycle: int | None = None,
    cycle_phase: str | None = None,
    cycle_completed: bool = False,
) -> dict[str, Any]:
    with lifecycle_admission_lock():
        lease = _read_lease()
        fence = lease.get("stop_fence") if isinstance(lease.get("stop_fence"), dict) else {}
        if fence.get("active"):
            return {"ok": False, "status": "LEASE_STOP_FENCED", "stop_fence": fence, "lease": lease}
        if str(lease.get("status") or "").upper() not in ACTIVE_LEASE_STATUSES:
            return {"ok": False, "status": "LEASE_NOT_ACTIVE", "lease": lease}
        if _lease_expired(lease):
            return {"ok": False, "status": "LEASE_EXPIRED", "lease": lease}
        if str(lease.get("trading_date") or _today_ist()) != _today_ist():
            return {"ok": False, "status": "LEASE_TRADING_DATE_MISMATCH", "lease": lease}
        if _as_int(lease.get("generation")) != _as_int(generation):
            return {"ok": False, "status": "LEASE_GENERATION_MISMATCH", "lease": lease}
        if session_id is not None and str(lease.get("session_id") or "") != str(session_id):
            return {"ok": False, "status": "LEASE_SESSION_MISMATCH", "lease": lease}
        if _as_int(lease.get("pid")) != _as_int(pid):
            return {"ok": False, "status": "LEASE_PID_MISMATCH", "lease": lease}
        if not _lease_process_matches(lease):
            return {"ok": False, "status": "LEASE_PROCESS_IDENTITY_INVALID", "lease": lease}
        lease.update(
        {
            "status": status,
            "lifecycle_state": (
                "SESSION_ENTRY_BLOCKED"
                if str(status or "").upper() in {"PAPER_SESSION_NO_VALID_SETUP", "NO_TRADE", "PAPER_READY_WAITING_FOR_SIGNAL"}
                else "SESSION_RUNNING"
            ),
            "heartbeat_at": _iso(),
            "expires_at": _iso(_now() + timedelta(seconds=LEASE_TTL_SECONDS)),
        }
        )
        if cycle is not None:
            lease["cycle"] = _as_int(cycle)
        if cycle_phase:
            lease["cycle_phase"] = str(cycle_phase)
        if cycle is not None and cycle_phase == "STARTED":
            lease["cycle_started_at"] = _iso()
        if cycle_completed or cycle_phase == "COMPLETED":
            lease["cycle_completed_at"] = _iso()
        lease["lease_revision"] = _as_int(lease.get("lease_revision")) + 1
        _write_lease(lease)
        return {"ok": True, "status": "LEASE_HEARTBEAT_OK", "lease": lease}


def validate_runtime_lease_authority(
    *,
    pid: int,
    generation: int,
    session_id: str,
    allow_stop_fence: bool = False,
) -> dict[str, Any]:
    lease = _read_lease()
    fence = lease.get("stop_fence") if isinstance(lease.get("stop_fence"), dict) else {}
    if fence.get("active") and not allow_stop_fence:
        return {"ok": False, "status": "LEASE_STOP_FENCED", "stop_fence": fence, "lease": lease}
    if _as_int(lease.get("generation")) != _as_int(generation):
        return {"ok": False, "status": "LEASE_GENERATION_MISMATCH", "lease": lease}
    if str(lease.get("session_id") or "") != str(session_id or ""):
        return {"ok": False, "status": "LEASE_SESSION_MISMATCH", "lease": lease}
    if _as_int(lease.get("pid")) != _as_int(pid):
        return {"ok": False, "status": "LEASE_PID_MISMATCH", "lease": lease}
    if _lease_expired(lease):
        return {"ok": False, "status": "LEASE_EXPIRED", "lease": lease}
    if not _lease_process_matches(lease):
        return {"ok": False, "status": "LEASE_PROCESS_IDENTITY_INVALID", "lease": lease}
    return {"ok": True, "status": "LEASE_AUTHORITY_VALID", "lease": lease}


def release_runtime_lease(
    *,
    reason: str = "session_stopped",
    generation: int | None = None,
    session_id: str | None = None,
) -> dict[str, Any]:
    with lifecycle_admission_lock():
        lease = _read_lease()
        if generation is not None and _as_int(lease.get("generation")) != _as_int(generation):
            return {"ok": False, "status": "LEASE_GENERATION_MISMATCH", "lease": lease}
        if session_id is not None and str(lease.get("session_id") or "") != str(session_id):
            return {"ok": False, "status": "LEASE_SESSION_MISMATCH", "lease": lease}
        if _as_int(lease.get("pid")) > 0 and _lease_process_matches(lease):
            return {"ok": False, "status": "LEASE_RELEASE_REQUIRES_OWNER_ABSENCE", "lease": lease}
        lifecycle_state = "SESSION_CLOSED_CLEAN" if str(reason).upper() in {"SESSION_CLOSED_CLEAN", "MARKET_CLOSED", "EOD_RECONCILED"} else "SESSION_STOPPED"
        lease.update(
        {
            "status": "STOPPED",
            "lifecycle_state": lifecycle_state,
            "stopped_at": _iso(),
            "stop_reason": reason,
            "expires_at": _iso(),
        }
        )
        lease["lease_revision"] = _as_int(lease.get("lease_revision")) + 1
        _write_lease(lease)
        return {"ok": True, "status": "LEASE_RELEASED", "lease": lease}


def _write_approval_state(
    *,
    enabled: bool,
    status: str,
    reason: str,
    session_generation: int | None = None,
    session_id: str | None = None,
    today: str | None = None,
) -> dict[str, Any]:
    raw = storage.read_json(AUTO_APPROVAL_FILE, {}) or {}
    if not isinstance(raw, dict):
        raw = {}
    state = {
        **raw,
        "enabled": bool(enabled),
        "status": status,
        "date": str(today or _today_ist()),
        "reason": reason,
        "updated_at": _iso(),
        "paper_only": True,
        "live_order_enabled": False,
        "allow_live_trading": False,
        "real_broker_order_path_called": False,
        "credentials_printed": False,
        "session_generation": session_generation,
        "session_id": session_id,
    }
    if enabled:
        state["started_at"] = _iso()
    else:
        state["stopped_at"] = _iso()
    storage.write_json(AUTO_APPROVAL_FILE, state)
    return state


def _read_auto_approval() -> dict[str, Any]:
    raw = storage.read_json(AUTO_APPROVAL_FILE, {}) or {}
    return raw if isinstance(raw, dict) else {}


def _approval_claims_active(auto: dict[str, Any]) -> bool:
    return bool(auto.get("enabled") is True or str(auto.get("status") or "").upper() in ACTIVE_APPROVAL_STATUSES)


def _approval_binding_status(*, now: datetime | None = None) -> dict[str, Any]:
    """Classify whether the approval state is bound to the current runtime lease.

    State-file claims alone are never authority. A valid active approval must
    match an active runtime lease by session id, generation, PID identity, and
    heartbeat/expiry.
    """

    auto = _read_auto_approval()
    if not _approval_claims_active(auto):
        return {"valid": False, "status": "APPROVAL_NOT_ACTIVE", "auto": auto}

    lease = _read_lease()
    if not lease:
        return {"valid": False, "status": "APPROVAL_STALE_NO_RUNTIME_LEASE", "auto": auto, "lease": lease}

    lease_status = str(lease.get("status") or "").upper()
    if lease_status not in ACTIVE_LEASE_STATUSES:
        return {"valid": False, "status": "APPROVAL_STALE_LEASE_NOT_ACTIVE", "auto": auto, "lease": lease}
    if _lease_expired(lease, now=now):
        return {"valid": False, "status": "APPROVAL_STALE_LEASE_HEARTBEAT_EXPIRED", "auto": auto, "lease": lease}
    if not _lease_process_matches(lease):
        return {"valid": False, "status": "APPROVAL_STALE_PID_IDENTITY_MISMATCH", "auto": auto, "lease": lease}

    auto_generation = auto.get("session_generation")
    auto_session_id = auto.get("session_id")
    lease_generation = lease.get("generation")
    lease_session_id = lease.get("session_id")
    if auto_generation in {None, ""} or auto_session_id in {None, ""}:
        return {"valid": False, "status": "APPROVAL_STALE_MISSING_SESSION_BINDING", "auto": auto, "lease": lease}
    if _as_int(auto_generation, -1) != _as_int(lease_generation, -2):
        return {
            "valid": False,
            "status": "APPROVAL_STALE_SESSION_GENERATION_MISMATCH",
            "auto": auto,
            "lease": lease,
        }
    if str(auto_session_id) != str(lease_session_id):
        return {
            "valid": False,
            "status": "APPROVAL_STALE_SESSION_ID_MISMATCH",
            "auto": auto,
            "lease": lease,
        }
    return {"valid": True, "status": "APPROVAL_VALID_ACTIVE_RUNTIME_BOUND", "auto": auto, "lease": lease}


def _economic_state_safe_for_approval_neutralization() -> dict[str, Any]:
    positions = storage.read_json("positions.json", []) or []
    orders = storage.read_json("orders.json", []) or []
    if not isinstance(positions, list):
        return {"ok": False, "status": "POSITIONS_STATE_INVALID"}
    if not isinstance(orders, list):
        return {"ok": False, "status": "ORDERS_STATE_INVALID"}
    active_positions = [
        row
        for row in positions
        if isinstance(row, dict)
        and str(row.get("mode") or "PAPER").upper() == "PAPER"
        and str(row.get("status") or "").upper() in ACTIVE_POSITION_STATUSES
    ]
    pending_exit_orders = [
        row
        for row in orders
        if isinstance(row, dict)
        and str(row.get("status") or "").upper() in {"EXIT_PENDING", "PENDING_EXIT"}
    ]
    if active_positions or pending_exit_orders:
        return {
            "ok": False,
            "status": "ECONOMIC_STATE_ACTIVE",
            "active_positions_count": len(active_positions),
            "pending_exit_orders_count": len(pending_exit_orders),
        }
    return {
        "ok": True,
        "status": "ECONOMIC_STATE_FLAT",
        "active_positions_count": 0,
        "pending_exit_orders_count": 0,
    }


def neutralize_stale_auto_approval_residue(
    *,
    reason: str = "STALE_AUTO_APPROVAL_RUNTIME_RESIDUE",
    now: datetime | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Coordinator-owned approval cleanup for stale RUNNING approval residue.

    This is intentionally narrower than a session stop. It refuses valid active
    approval, preserves prior approval fields, appends recovery evidence, and
    does not touch orders, positions, P&L, Final30, strategies, or execution
    history.
    """

    now = now or _now()
    binding = _approval_binding_status(now=now)
    auto = binding.get("auto") if isinstance(binding.get("auto"), dict) else _read_auto_approval()
    if not _approval_claims_active(auto):
        return {
            "ok": True,
            "status": "STALE_AUTO_APPROVAL_ALREADY_INACTIVE",
            "changed": False,
            "paper_auto_approval": auto,
            "binding_status": binding.get("status"),
        }
    if binding.get("valid"):
        return {
            "ok": False,
            "status": "VALID_ACTIVE_APPROVAL_NOT_NEUTRALIZED",
            "changed": False,
            "binding_status": binding.get("status"),
            "session_id": auto.get("session_id"),
            "session_generation": auto.get("session_generation"),
        }
    economic = _economic_state_safe_for_approval_neutralization()
    if not economic.get("ok"):
        return {
            **economic,
            "ok": False,
            "status": "STALE_APPROVAL_NEUTRALIZATION_BLOCKED_ECONOMIC_STATE",
            "changed": False,
            "binding_status": binding.get("status"),
        }

    previous_status = auto.get("status")
    previous_enabled = bool(auto.get("enabled"))
    recovery_event = {
        "event": "STALE_AUTO_APPROVAL_RESIDUE_NEUTRALIZED",
        "time": _iso(now),
        "reason": reason,
        "previous_status": previous_status,
        "previous_enabled": previous_enabled,
        "binding_status": binding.get("status"),
        "session_id": auto.get("session_id"),
        "session_generation": auto.get("session_generation"),
        "lease_status": (binding.get("lease") or {}).get("status") if isinstance(binding.get("lease"), dict) else None,
        "lease_generation": (binding.get("lease") or {}).get("generation") if isinstance(binding.get("lease"), dict) else None,
        "active_positions_count": economic.get("active_positions_count", 0),
        "pending_exit_orders_count": economic.get("pending_exit_orders_count", 0),
        "paper_only": True,
        "real_broker_order_path_called": False,
        "credentials_printed": False,
    }
    if dry_run:
        return {
            "ok": True,
            "status": "DRY_RUN_STALE_AUTO_APPROVAL_WOULD_BE_NEUTRALIZED",
            "changed": False,
            "binding_status": binding.get("status"),
            "recovery_event": recovery_event,
        }

    recovery_audit = list(auto.get("recovery_audit") or [])
    recovery_audit.append(recovery_event)
    state = _write_approval_state(
        enabled=False,
        status="NEUTRALIZED_STALE_SESSION",
        reason=reason,
        today=str(auto.get("date") or _today_ist()),
        session_generation=None,
        session_id=None,
    )
    state.update(
        {
            "paper_auto_approval": "NEUTRALIZED_STALE_SESSION",
            "paper_auto_approval_status": "NEUTRALIZED_STALE_SESSION",
            "paper_auto_approval_policy": "STOPPED_SESSION_INACTIVE",
            "neutralized_at": _iso(now),
            "neutralization_reason": reason,
            "previous_auto_status": previous_status,
            "previous_auto_enabled": previous_enabled,
            "stale_binding_status": binding.get("status"),
            "recovery_audit": recovery_audit,
            "historical_evidence_preserved": True,
        }
    )
    storage.write_json(AUTO_APPROVAL_FILE, state)
    storage.append_json(AUDIT_LOG_FILE, {"time": _iso(now), "event": recovery_event["event"], "payload": recovery_event})
    return {
        "ok": True,
        "status": "STALE_AUTO_APPROVAL_RESIDUE_NEUTRALIZED",
        "changed": True,
        "paper_auto_approval": state,
        "binding_status": binding.get("status"),
        "recovery_event": recovery_event,
    }


def write_auto_approval_state(
    *,
    enabled: bool,
    status: str,
    reason: str,
    today: str | None = None,
    extra: dict[str, Any] | None = None,
    allow_fixture_without_session: bool = False,
) -> dict[str, Any]:
    if enabled and str(status or "").upper() in {"RUNNING", "ACTIVE", "STARTED", "ENABLED"}:
        active = active_runtime_lease()
        if not active.get("active") and not allow_fixture_without_session:
            return {
                "ok": False,
                "blocked": True,
                "status": "PAPER_AUTO_APPROVAL_NOT_STARTED_NO_ACTIVE_SESSION",
                "reason": active.get("status"),
            }
        generation = (active.get("lease") or {}).get("generation") if active.get("active") else None
        session_id = (active.get("lease") or {}).get("session_id") if active.get("active") else None
    else:
        generation = None
        session_id = None
    state = _write_approval_state(
        enabled=enabled,
        status=status,
        reason=reason,
        today=today,
        session_generation=_as_int(generation) if generation is not None else None,
        session_id=str(session_id) if session_id else None,
    )
    if extra:
        state.update(extra)
        storage.write_json(AUTO_APPROVAL_FILE, state)
    return {"ok": True, "status": "PAPER_AUTO_APPROVAL_STATE_WRITTEN", "paper_auto_approval": state}


def start_auto_approval_for_active_session(
    *,
    dry_run: bool = False,
    reason: str = "session_start",
    today: str | None = None,
) -> dict[str, Any]:
    active = active_runtime_lease()
    if not active.get("active"):
        return {
            "ok": False,
            "status": "PAPER_AUTO_APPROVAL_NOT_STARTED_NO_ACTIVE_SESSION",
            "reason": active.get("status"),
            "blocked": True,
        }
    lease = active["lease"]
    if dry_run:
        return {
            "ok": True,
            "dry_run": True,
            "status": "PAPER_AUTO_APPROVAL_DRY_RUN_PASS",
            "session_generation": lease.get("generation"),
            "session_id": lease.get("session_id"),
        }
    state = _write_approval_state(
        enabled=True,
        status="RUNNING",
        reason=reason,
        session_generation=_as_int(lease.get("generation")),
        session_id=str(lease.get("session_id") or ""),
        today=today,
    )
    return {"ok": True, "status": "PAPER_AUTO_APPROVAL_ACTIVE_FOR_TODAY", "paper_auto_approval": state}


def block_auto_approval(*, reason: str, blockers: list[str] | None = None, today: str | None = None) -> dict[str, Any]:
    state = _write_approval_state(enabled=False, status="STOPPED", reason=reason, today=today)
    if blockers:
        state["blockers"] = list(blockers)
        storage.write_json(AUTO_APPROVAL_FILE, state)
    return {
        "ok": True,
        "status": "PAPER_AUTO_APPROVAL_BLOCKED",
        "enabled": False,
        "policy": "BLOCKED_UNTIL_GATES_PASS",
        "reason": reason,
        "blockers": list(blockers or []),
        "paper_auto_approval": state,
    }


def stop_auto_approval(*, reason: str = "manual_stop", today: str | None = None) -> dict[str, Any]:
    state = _write_approval_state(enabled=False, status="STOPPED", reason=reason, today=today)
    return {"ok": True, "status": "PAPER_AUTO_APPROVAL_STOPPED", "paper_auto_approval": state}


def _start_tmux(command: str, session_name: str) -> subprocess.CompletedProcess[str]:
    try:
        from app.paper_session_control import start_tmux_session

        return start_tmux_session(session_name, command, timeout=10)
    except Exception as exc:
        return subprocess.CompletedProcess(["tmux"], 1, "", str(exc))


def _market_data_plane_permit_gate() -> dict[str, Any]:
    """Final authoritative plane check immediately before permit consumption."""
    from app.canonical_market_data_plane import load_active_plane_status

    status = load_active_plane_status()
    blockers: list[str] = []
    if status.get("active") is not True:
        blockers.append("MARKET_DATA_PLANE_NOT_ACTIVE")
    if status.get("heartbeat_fresh") is not True:
        blockers.append("MARKET_DATA_PLANE_HEARTBEAT_NOT_FRESH")
    if status.get("market_data_plane_state") not in {
        "MARKET_DATA_READY",
        "MARKET_DATA_PLANE_RUNNING",
        "DEGRADED",
    }:
        blockers.append("MARKET_DATA_PLANE_STATE_NOT_READY")
    owner = status.get("owner_process")
    if not isinstance(owner, dict) or owner.get("alive") is not True or owner.get("command_matches_market_data_worker") is not True:
        blockers.append("MARKET_DATA_PLANE_OWNER_INVALID")
    return {"ok": not blockers, "blockers": blockers, "status": status}


def _start_paper_session_unlocked(
    *,
    reason: str = "START_SESSION",
    command: str = CANONICAL_SESSION_COMMAND,
    session_name: str = CANONICAL_SESSION_NAME,
    dry_run: bool = False,
    activate_approval: bool = False,
    burn_in_permit: dict[str, Any] | None = None,
    explicit_start: bool = False,
    requested_by: str = "runtime_lifecycle_coordinator",
    supervisor_generation: int | None = None,
    supervisor_pid: int | None = None,
) -> dict[str, Any]:
    fence = stop_fence_status()
    if fence.get("active"):
        if explicit_start:
            if dry_run:
                return {
                    "status": "DRY_RUN_WOULD_CLEAR_STOP_FENCE_AND_START",
                    "requested": True,
                    "launched": False,
                    "stop_fence": fence,
                }
            authorize_start_intent(reason=reason, requested_by=requested_by)
        else:
            return {
                "status": "PAPER_SESSION_NOT_STARTED_STOP_FENCED",
                "requested": True,
                "launched": False,
                "restart_reason": reason,
                "stop_fence": fence,
            }
    if requested_by == "market_open_supervisor":
        if supervisor_generation is None or supervisor_pid is None:
            return {
                "status": "PAPER_SESSION_NOT_STARTED_SUPERVISOR_CALLER_IDENTITY_REQUIRED",
                "requested": True,
                "launched": False,
            }
        supervisor = validate_supervisor_authority(
            generation=supervisor_generation,
            pid=supervisor_pid,
        )
        if not supervisor.get("ok"):
            return {
                "status": "PAPER_SESSION_NOT_STARTED_STALE_SUPERVISOR",
                "requested": True,
                "launched": False,
                "supervisor_authority": supervisor,
            }
    permit_result = None
    if burn_in_permit is not None:
        from app.burn_in_controller import validate_burn_in_start_permit

        permit_result = validate_burn_in_start_permit(burn_in_permit, consume=False)
        if not permit_result.get("ok"):
            return {
                "status": "PAPER_SESSION_NOT_STARTED_BURN_IN_PERMIT_REJECTED",
                "requested": True,
                "launched": False,
                "burn_in_permit": permit_result,
            }
    blockers = _active_or_blocking_processes()
    if blockers.get("blocked"):
        return {
            "status": (
                "PAPER_SESSION_ALREADY_RUNNING"
                if blockers.get("reason") == "PAPER_SESSION_ALREADY_RUNNING"
                else "PAPER_SESSION_NOT_STARTED_DUPLICATE_OR_LEGACY_PROCESS"
            ),
            "requested": True,
            "launched": False,
            "restart_reason": reason,
            **blockers,
        }
    if dry_run:
        return {
            "status": "DRY_RUN_WOULD_START_PAPER_SESSION",
            "requested": True,
            "launched": False,
            "burn_in_permit": permit_result,
        }
    if burn_in_permit is not None:
        plane_gate = _market_data_plane_permit_gate()
        if not plane_gate["ok"]:
            return {
                "status": "PAPER_SESSION_NOT_STARTED_MARKET_DATA_PLANE_GATE_BLOCKED",
                "requested": True,
                "launched": False,
                "market_data_plane_gate": plane_gate,
                "burn_in_permit": permit_result,
            }
        permit_result = validate_burn_in_start_permit(burn_in_permit, consume=True)
        if not permit_result.get("ok"):
            return {
                "status": "PAPER_SESSION_NOT_STARTED_BURN_IN_PERMIT_REJECTED",
                "requested": True,
                "launched": False,
                "burn_in_permit": permit_result,
            }
    lease = reserve_starting_lease(command=command, owner=requested_by)
    proc = _start_tmux(command, session_name)
    if proc.returncode != 0:
        release_runtime_lease(reason="session_start_failed", generation=_as_int(lease.get("generation")))
        stop_auto_approval(reason="session_start_failed_rollback")
        return {
            "status": "PAPER_SESSION_START_FAILED",
            "requested": True,
            "launched": False,
            "returncode": proc.returncode,
            "stderr": (proc.stderr or "").strip()[:300],
            "compensation": "APPROVAL_STOPPED_AND_LEASE_RELEASED",
            "burn_in_permit": permit_result,
        }
    pane_pid = _tmux_pane_pid(session_name)
    bound = None
    if pane_pid:
        bound = bind_lease_to_process(
            pid=pane_pid,
            generation=_as_int(lease.get("generation")),
            session_id=str(lease.get("session_id") or ""),
            bound_role="tmux_pane_launcher",
        )
    if not (bound and bound.get("ok")):
        release_runtime_lease(reason="session_start_unbound", generation=_as_int(lease.get("generation")))
        stop_auto_approval(reason="session_start_unbound_rollback")
        return {
            "status": "PAPER_SESSION_START_UNBOUND",
            "requested": True,
            "launched": False,
            "returncode": proc.returncode,
            "tmux_session": session_name,
            "restart_reason": reason,
            "lease": lease,
            "lease_bound": False,
            "bind_status": bound.get("status") if isinstance(bound, dict) else "PANE_PID_UNAVAILABLE",
            "compensation": "APPROVAL_STOPPED_AND_LEASE_RELEASED",
            "burn_in_permit": permit_result,
        }
    approval = (
        start_auto_approval_for_active_session(reason="session_start")
        if activate_approval
        else {"ok": False, "status": "PAPER_AUTO_APPROVAL_WAITING_FOR_ACTIVE_SESSION"}
    )
    return {
        "status": "PAPER_SESSION_START_REQUESTED",
        "requested": True,
        "launched": True,
        "canonical_session_restarted": True,
        "tmux_session": session_name,
        "restart_reason": reason,
        "returncode": proc.returncode,
        "lease": bound.get("lease") if isinstance(bound, dict) and bound.get("ok") else lease,
        "lease_bound": bool(bound and bound.get("ok")),
        "paper_auto_approval": approval,
        "burn_in_permit": permit_result,
    }


def start_paper_session(
    *,
    reason: str = "START_SESSION",
    command: str = CANONICAL_SESSION_COMMAND,
    session_name: str = CANONICAL_SESSION_NAME,
    dry_run: bool = False,
    activate_approval: bool = False,
    burn_in_permit: dict[str, Any] | None = None,
    explicit_start: bool = False,
    requested_by: str = "runtime_lifecycle_coordinator",
    supervisor_generation: int | None = None,
    supervisor_pid: int | None = None,
) -> dict[str, Any]:
    if dry_run:
        return _start_paper_session_unlocked(
            reason=reason,
            command=command,
            session_name=session_name,
            dry_run=True,
            activate_approval=activate_approval,
            burn_in_permit=burn_in_permit,
            explicit_start=explicit_start,
            requested_by=requested_by,
            supervisor_generation=supervisor_generation,
            supervisor_pid=supervisor_pid,
        )
    try:
        with lifecycle_admission_lock():
            return _start_paper_session_unlocked(
                reason=reason,
                command=command,
                session_name=session_name,
                dry_run=False,
                activate_approval=activate_approval,
                burn_in_permit=burn_in_permit,
                explicit_start=explicit_start,
                requested_by=requested_by,
                supervisor_generation=supervisor_generation,
                supervisor_pid=supervisor_pid,
            )
    except (RuntimeLifecycleAdmissionError, storage.StateRootSafetyError, OSError) as exc:
        return {
            "status": "PAPER_SESSION_NOT_STARTED_ADMISSION_LOCK_UNAVAILABLE",
            "requested": True,
            "launched": False,
            "error_type": type(exc).__name__,
        }


def _stop_paper_session_unlocked(
    *,
    reason: str = "manual_stop",
    wait_seconds: int = 75,
    kill_tmux: bool = True,
) -> dict[str, Any]:
    active = active_runtime_lease()
    lease = active.get("lease") if isinstance(active.get("lease"), dict) else _read_lease()

    # Fence all implicit restart paths BEFORE asking the runtime to stop.
    fenced = request_stop_fence(
        reason=reason,
        requested_by="runtime_lifecycle_coordinator",
    )

    stop_started = time.monotonic()

    try:
        proc = subprocess.run(
            ["nse-paper-session", "--stop"],
            cwd=Path(__file__).resolve().parents[1],
            text=True,
            capture_output=True,
            timeout=15,
        )
    except Exception as exc:
        proc = subprocess.CompletedProcess(
            ["nse-paper-session", "--stop"],
            1,
            "",
            str(exc),
        )

    approval = stop_auto_approval(reason=reason)

    # Never release the lease when the stop request itself failed.
    if proc.returncode != 0:
        return {
            "status": "PAPER_SESSION_STOP_FAILED",
            "stop_returncode": proc.returncode,
            "stop_stdout": (proc.stdout or "").strip()[:1000],
            "stop_stderr": (proc.stderr or "").strip()[:400],
            "waited_seconds": round(
                max(0.0, time.monotonic() - stop_started), 3
            ),
            "kill_tmux_requested": bool(kill_tmux),
            "open_positions_count": _open_positions_count(),
            "paper_auto_approval_cleanup": approval,
            "stop_fence": fenced,
            "lease_release": {
                "ok": False,
                "status": "LEASE_NOT_RELEASED_STOP_FAILED",
                "lease": _read_lease(),
            },
        }

    # Give the exact leased process a bounded graceful-exit window.
    wait_budget = max(0, int(wait_seconds))
    wait_deadline = time.monotonic() + wait_budget

    while (
        _lease_process_matches(lease)
        and time.monotonic() < wait_deadline
    ):
        time.sleep(0.25)

    tmux_kill = None

    # Only after the graceful window may tmux be used as containment.
    if _lease_process_matches(lease) and kill_tmux:
        try:
            kill_proc = subprocess.run(
                [
                    "tmux",
                    "kill-session",
                    "-t",
                    CANONICAL_SESSION_NAME,
                ],
                cwd=Path(__file__).resolve().parents[1],
                text=True,
                capture_output=True,
                timeout=10,
            )
            tmux_kill = {
                "returncode": kill_proc.returncode,
                "stdout": (kill_proc.stdout or "").strip()[:400],
                "stderr": (kill_proc.stderr or "").strip()[:400],
            }
        except Exception as exc:
            tmux_kill = {
                "returncode": 1,
                "stdout": "",
                "stderr": str(exc)[:400],
            }

        kill_deadline = time.monotonic() + 5.0

        while (
            _lease_process_matches(lease)
            and time.monotonic() < kill_deadline
        ):
            time.sleep(0.1)

    # Critical invariant:
    # do NOT declare stopped / release ownership while the exact
    # leased process still exists.
    if _lease_process_matches(lease):
        return {
            "status": "PAPER_SESSION_STOP_FAILED_PROCESS_STILL_ALIVE",
            "stop_returncode": proc.returncode,
            "stop_stdout": (proc.stdout or "").strip()[:1000],
            "stop_stderr": (proc.stderr or "").strip()[:400],
            "waited_seconds": round(
                max(0.0, time.monotonic() - stop_started), 3
            ),
            "kill_tmux_requested": bool(kill_tmux),
            "tmux_kill": tmux_kill,
            "open_positions_count": _open_positions_count(),
            "paper_auto_approval_cleanup": approval,
            "stop_fence": fenced,
            "lease_release": {
                "ok": False,
                "status": "LEASE_NOT_RELEASED_PROCESS_STILL_ALIVE",
                "lease": _read_lease(),
            },
        }

    # Process exit is now proven. Only now may lifecycle ownership
    # transition to STOPPED.
    released = release_runtime_lease(
        reason=reason,
        generation=_as_int(lease.get("generation")) or None,
        session_id=str(lease.get("session_id") or "") or None,
    )

    return {
        "status": (
            "PAPER_SESSION_STOPPED"
            if released.get("ok")
            else "PAPER_SESSION_STOPPED_LEASE_RELEASE_FAILED"
        ),
        "stop_returncode": proc.returncode,
        "stop_stdout": (proc.stdout or "").strip()[:1000],
        "stop_stderr": (proc.stderr or "").strip()[:400],
        "waited_seconds": round(
            max(0.0, time.monotonic() - stop_started), 3
        ),
        "kill_tmux_requested": bool(kill_tmux),
        "tmux_kill": tmux_kill,
        "process_exit_confirmed": True,
        "open_positions_count": _open_positions_count(),
        "paper_auto_approval_cleanup": approval,
        "stop_fence": fenced,
        "lease_release": released,
    }


def stop_paper_session(
    *,
    reason: str = "manual_stop",
    wait_seconds: int = 75,
    kill_tmux: bool = True,
) -> dict[str, Any]:
    try:
        with lifecycle_admission_lock():
            return _stop_paper_session_unlocked(
                reason=reason,
                wait_seconds=wait_seconds,
                kill_tmux=kill_tmux,
            )
    except (RuntimeLifecycleAdmissionError, storage.StateRootSafetyError, OSError) as exc:
        return {
            "status": "PAPER_SESSION_STOP_BLOCKED_ADMISSION_LOCK_UNAVAILABLE",
            "stop_returncode": None,
            "waited_seconds": 0,
            "kill_tmux_requested": bool(kill_tmux),
            "error_type": type(exc).__name__,
        }


def _open_positions_count() -> int:
    try:
        from app.canonical_execution_store import canonical_operational_snapshot

        snapshot = canonical_operational_snapshot()
        if snapshot is not None:
            return int(snapshot.get("active_positions_count") or 0)
    except Exception:
        # Stops must remain conservative when canonical economic authority is
        # claimed but cannot be read.
        return 1
    positions = storage.read_json("positions.json", []) or []
    if not isinstance(positions, list):
        return 0
    return len(
        [
            row
            for row in positions
            if isinstance(row, dict)
            and str(row.get("status") or "").upper() in ACTIVE_POSITION_STATUSES
            and str(row.get("mode") or "PAPER").upper() == "PAPER"
        ]
    )


def lifecycle_status() -> dict[str, Any]:
    active = active_runtime_lease()
    approval = storage.read_json(AUTO_APPROVAL_FILE, {}) or {}
    return {
        "runtime_lifecycle_coordinator": "canonical",
        "active": bool(active.get("active")),
        "lease_status": active.get("status"),
        "lease": active.get("lease"),
        "paper_auto_approval": approval if isinstance(approval, dict) else {},
        "state_file_is_authority": False,
    }
