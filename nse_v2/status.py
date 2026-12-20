import fcntl
import json
import os
import socket
import struct

from .config import Config
from .db import inspect_database


def acquire_owner(config: Config, *, create: bool) -> int | None:
    """Return an exclusively locked FD, or None while an OS owner exists.

    Closing the final inherited descriptor releases ownership, even after SIGKILL.
    The lock file's contents are never read and it is never unlinked.
    """
    flags = os.O_RDWR | os.O_NOFOLLOW | (os.O_CREAT if create else 0)
    fd = os.open(config.lock, flags, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return fd
    except BlockingIOError:
        os.close(fd)
        return None
    except BaseException:
        os.close(fd)
        raise


def owner_present(config: Config) -> bool:
    try:
        fd = acquire_owner(config, create=False)
    except FileNotFoundError:
        return False
    if fd is None:
        return True
    os.close(fd)
    return False


def request(config: Config, action: str, **fields) -> dict:
    """Query current-process reality over the local socket, not a persisted PID."""
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.settimeout(0.5)
        client.connect(str(config.socket))
        pid, uid, _ = struct.unpack("3i", client.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
        if uid != os.getuid() and os.geteuid() != 0:
            raise OSError("STATUS_PEER_USER_MISMATCH")
        client.sendall(json.dumps({"action": action, **fields}).encode() + b"\n")
        data = bytearray()
        while b"\n" not in data:
            chunk = client.recv(4096)
            if not chunk:
                raise OSError("STATUS_OWNER_CLOSED_CONNECTION")
            data.extend(chunk)
            if len(data) > 8192:
                raise OSError("STATUS_RESPONSE_TOO_LARGE")
        result = json.loads(data.split(b"\n", 1)[0])
        if result.get("pid") != pid:
            raise OSError("STATUS_PROCESS_IDENTITY_MISMATCH")
        return result


def current_status(config: Config) -> dict:
    if owner_present(config):
        try:
            result = request(config, "status")
            if owner_present(config):
                return result
        except (OSError, ValueError) as exc:
            if owner_present(config):
                return {
                    "process": "OWNER_PRESENT_UNRESPONSIVE", "pid": None,
                    "lifecycle": "DEGRADED", "healthy": False, "database": "UNKNOWN",
                    "provider": "UNKNOWN", "session": None, "last_error": str(exc)[:512],
                    "recovery": "Owner holds OS lock; no duplicate will be started", "uptime": None,
                }
    database = inspect_database(config.database)
    return {
        "process": "STOPPED", "pid": None, "lifecycle": "STOPPED", "healthy": False,
        "database": database["state"], "database_version": database["version"],
        "provider": "OFFLINE", "session": database["session"],
        "last_error": database.get("error"), "recovery": "Run nse start", "uptime": None,
    }


def render(status: dict) -> str:
    values = {
        "PROCESS": f"{status['process']}" + (f" (PID {status['pid']})" if status.get("pid") else ""),
        "LIFECYCLE": status["lifecycle"],
        "DATABASE": status["database"],
        "PROVIDER": status["provider"],
        "SESSION_PHASE": status.get("calendar", "-"),
        "SESSION_STATE": status.get("session_state", status.get("calendar", "-")),
        "MODE": status.get("mode", "OBSERVE"),
        "EDGE_GATE": status.get("alpha_release_gate", {}).get("reason", "UNKNOWN"),
        "AUTO_ENTRY": status.get("auto_entry", "BLOCKED"),
        "DATA": (f"{status.get('data', {}).get('fresh', 0)}/{status.get('data', {}).get('total', 0)} FRESH "
                 f"PAPER={status.get('paper', {}).get('positions', 0)}OPEN"),
        "CANDLES_1M": status.get("candles_1m", 0),
        "CANDLES_5M": status.get("candles_5m", 0),
        "SESSION": status.get("session") or "none",
        "LAST_ERROR": status.get("last_error") or "none",
        "RECOVERY": (f"{status['recovery']} PROTECTION={status.get('paper', {}).get('protection', 'UNKNOWN')} "
                     f"INTELLIGENCE={status.get('intelligence', {}).get('state', 'UNKNOWN')} "
                     f"AI_MODE={status.get('intelligence', {}).get('mode', 'UNKNOWN')}"),
        "UPTIME": "-" if status.get("uptime") is None else f"{status['uptime']:.1f}s",
    }
    return "\n".join(f"{key:12} {value}" for key, value in values.items())
