from __future__ import annotations

import fcntl
import json
import os
import re
import threading
import warnings
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app import storage


PROVIDER_TELEMETRY_FILE = "provider_operational_telemetry.jsonl"
PROVIDER_TELEMETRY_ROTATED_FILE = f"{PROVIDER_TELEMETRY_FILE}.1"
PROVIDER_TELEMETRY_LOCK_FILE = "provider_operational_telemetry.lock"
PROVIDER_TELEMETRY_MAX_BYTES = 512 * 1024
PROVIDER_TELEMETRY_MAX_LINE_BYTES = 64 * 1024
PROVIDER_TELEMETRY_CATEGORY = "PROVIDER_OPERATIONAL_NON_ECONOMIC"

_MAX_DEPTH = 6
_MAX_ITEMS = 100
_MAX_STRING_LENGTH = 500
_REDACTED = "***REDACTED***"
_OMITTED = "<OMITTED_NON_TELEMETRY_PAYLOAD>"
_URL_REDACTED = "<URL_REDACTED>"
_SECRET_KEY_FRAGMENTS = (
    "token",
    "secret",
    "password",
    "authorization",
    "credential",
    "cookie",
    "clientid",
    "apikey",
    "authheader",
)
_BULK_PAYLOAD_KEYS = {
    "body",
    "candles",
    "data",
    "headers",
    "payload",
    "prices",
    "quotes",
    "raw",
    "response",
    "responsebody",
}
_URL_PATTERN = re.compile(r"https?://[^\s\"']+", re.IGNORECASE)
_BEARER_PATTERN = re.compile(r"\bBearer\s+[^\s,;]+", re.IGNORECASE)
_INLINE_SECRET_PATTERN = re.compile(
    r"\b(authorization|access[-_]?token|api[-_]?key|api[-_]?secret|"
    r"client[-_]?id|password|cookie)\b\s*[:=]\s*[^\s,;]+",
    re.IGNORECASE,
)

_runtime_lock = threading.Lock()
_write_failure_count = 0
_last_warning: str | None = None


class ProviderTelemetryWarning(RuntimeWarning):
    """A sanitized warning that provider telemetry could not be persisted."""


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _normalized_key(value: Any) -> str:
    return re.sub(r"[^a-z0-9]", "", str(value).lower())


def _secret_key(key: Any) -> bool:
    normalized = _normalized_key(key)
    return any(fragment in normalized for fragment in _SECRET_KEY_FRAGMENTS)


def _bulk_payload_key(key: Any) -> bool:
    return _normalized_key(key) in _BULK_PAYLOAD_KEYS


def _sanitize_text(value: str) -> str:
    text = value[: max(_MAX_STRING_LENGTH * 4, _MAX_STRING_LENGTH)]
    text = _URL_PATTERN.sub(_URL_REDACTED, text)
    text = _BEARER_PATTERN.sub(f"Bearer {_REDACTED}", text)
    text = _INLINE_SECRET_PATTERN.sub(
        lambda match: f"{match.group(1)}={_REDACTED}",
        text,
    )
    return text[:_MAX_STRING_LENGTH]


def sanitize_provider_telemetry(value: Any, *, _depth: int = 0) -> Any:
    """Return bounded telemetry metadata with secrets and bulk payloads removed."""

    if _depth >= _MAX_DEPTH:
        return "<MAX_DEPTH_REACHED>"
    if isinstance(value, dict):
        clean: dict[str, Any] = {}
        for index, (key, item) in enumerate(value.items()):
            if index >= _MAX_ITEMS:
                clean["telemetry_fields_truncated"] = True
                break
            key_text = str(key)[:120]
            if _secret_key(key_text):
                present = item is not None and item != "" and item is not False
                clean[key_text] = _REDACTED if present else item
            elif _bulk_payload_key(key_text):
                clean[key_text] = _OMITTED
            else:
                clean[key_text] = sanitize_provider_telemetry(
                    item,
                    _depth=_depth + 1,
                )
        return clean
    if isinstance(value, (list, tuple, set)):
        rows = list(value)
        clean_rows = [
            sanitize_provider_telemetry(item, _depth=_depth + 1)
            for item in rows[:_MAX_ITEMS]
        ]
        if len(rows) > _MAX_ITEMS:
            clean_rows.append("<ITEMS_TRUNCATED>")
        return clean_rows
    if isinstance(value, str):
        return _sanitize_text(value)
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return _sanitize_text(str(value))


def _event_name(event: Any) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_.:-]", "_", str(event or "UNKNOWN"))
    return cleaned[:120] or "UNKNOWN"


def _encoded_line(row: dict[str, Any]) -> bytes:
    encoded = (json.dumps(row, sort_keys=True, separators=(",", ":"), default=str) + "\n").encode(
        "utf-8"
    )
    max_line = max(1024, int(PROVIDER_TELEMETRY_MAX_LINE_BYTES))
    if len(encoded) <= max_line:
        return encoded
    compact = {
        "timestamp_utc": row.get("timestamp_utc"),
        "category": PROVIDER_TELEMETRY_CATEGORY,
        "event": row.get("event"),
        "payload": {"telemetry_payload_omitted": "MAX_LINE_BYTES_EXCEEDED"},
    }
    return (json.dumps(compact, sort_keys=True, separators=(",", ":")) + "\n").encode(
        "utf-8"
    )


def _fsync_directory(path: Path) -> None:
    try:
        directory_fd = os.open(path, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
    except OSError:
        return
    try:
        os.fsync(directory_fd)
    finally:
        os.close(directory_fd)


def _write_all(fd: int, payload: bytes) -> None:
    offset = 0
    while offset < len(payload):
        written = os.write(fd, payload[offset:])
        if written <= 0:
            raise OSError("provider telemetry append made no progress")
        offset += written


def _append_provider_telemetry(row: dict[str, Any]) -> None:
    root = storage.get_state_root()
    telemetry_path = root / PROVIDER_TELEMETRY_FILE
    rotated_path = root / PROVIDER_TELEMETRY_ROTATED_FILE
    lock_directory = root / ".locks"
    lock_path = lock_directory / PROVIDER_TELEMETRY_LOCK_FILE
    for path in (root, telemetry_path, rotated_path, lock_directory, lock_path):
        storage.assert_state_write_allowed(path)

    root.mkdir(parents=True, exist_ok=True)
    lock_directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(lock_directory, 0o700)
    line = _encoded_line(row)
    max_bytes = max(len(line), int(PROVIDER_TELEMETRY_MAX_BYTES))

    lock_fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        os.fchmod(lock_fd, 0o600)
        fcntl.flock(lock_fd, fcntl.LOCK_EX)
        current_size = telemetry_path.stat().st_size if telemetry_path.exists() else 0
        if current_size and current_size + len(line) > max_bytes:
            if rotated_path.exists():
                rotated_path.unlink()
            os.replace(telemetry_path, rotated_path)
            os.chmod(rotated_path, 0o600)
            _fsync_directory(root)

        telemetry_fd = os.open(
            telemetry_path,
            os.O_CREAT | os.O_APPEND | os.O_WRONLY,
            0o600,
        )
        try:
            os.fchmod(telemetry_fd, 0o600)
            _write_all(telemetry_fd, line)
            os.fsync(telemetry_fd)
        finally:
            os.close(telemetry_fd)
        _fsync_directory(root)
    finally:
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_UN)
        finally:
            os.close(lock_fd)


def record_provider_event(event: Any, payload: Any) -> dict[str, Any]:
    """Persist non-economic provider telemetry without affecting provider success."""

    global _last_warning, _write_failure_count
    row = {
        "timestamp_utc": _utc_now(),
        "category": PROVIDER_TELEMETRY_CATEGORY,
        "event": _event_name(event),
        "payload": sanitize_provider_telemetry(payload),
    }
    try:
        _append_provider_telemetry(row)
    except Exception as exc:
        warning = f"PROVIDER_TELEMETRY_WRITE_FAILED:{type(exc).__name__}"
        with _runtime_lock:
            _write_failure_count += 1
            _last_warning = warning
            failure_count = _write_failure_count
        warnings.warn(warning, ProviderTelemetryWarning, stacklevel=2)
        return {
            "status": "PROVIDER_TELEMETRY_WRITE_FAILED",
            "warning": warning,
            "write_failure_count": failure_count,
        }
    with _runtime_lock:
        failure_count = _write_failure_count
    return {
        "status": "PROVIDER_TELEMETRY_RECORDED",
        "warning": None,
        "write_failure_count": failure_count,
    }


def provider_telemetry_health() -> dict[str, Any]:
    with _runtime_lock:
        return {
            "status": (
                "PROVIDER_TELEMETRY_DEGRADED"
                if _write_failure_count
                else "PROVIDER_TELEMETRY_OK"
            ),
            "write_failure_count": _write_failure_count,
            "last_warning": _last_warning,
            "economic_authority": False,
            "sink": PROVIDER_TELEMETRY_FILE,
        }


def reset_provider_telemetry_runtime_state() -> None:
    global _last_warning, _write_failure_count
    with _runtime_lock:
        _write_failure_count = 0
        _last_warning = None
