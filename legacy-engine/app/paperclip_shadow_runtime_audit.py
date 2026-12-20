from __future__ import annotations

import json
import os
import re
import tempfile
from pathlib import Path
from typing import Any

from app.paperclip_shadow_runtime_wiring import ShadowRuntimeWiringDecision
from app.storage import assert_state_write_allowed, resolve_state_path

SHADOW_RUNTIME_DIR_REL = "data/paperclip_shadow_runtime"

_SENSITIVE_KEY_PARTS = (
    ".env", "access_token", "api_key", "auth", "capability_nonce",
    "client_id", "credential", "nonce", "password", "private_key",
    "raw_nonce", "secret", "signature", "token",
)

_SENSITIVE_PATTERNS = [
    re.compile(r'(?:\b|_)' + re.escape(p) + r'(?:\b|_)', re.IGNORECASE)
    for p in _SENSITIVE_KEY_PARTS
]


def _is_sensitive(key_or_value: str) -> bool:
    return any(p.search(str(key_or_value)) for p in _SENSITIVE_PATTERNS)


def _sanitize_artifact(value: Any) -> Any:
    if isinstance(value, dict):
        sanitized = {
            key: _sanitize_artifact(item)
            for key, item in value.items()
            if not _is_sensitive(key)
        }
        for flag in (
            "runtime_authority_enabled", "production_required_enabled",
            "paperclip_can_execute_orders", "paperclip_can_execute_exits",
            "paperclip_can_execute_halts", "blocking_enabled",
            "required_mode_enabled",
        ):
            if flag in sanitized:
                sanitized[flag] = False
        return sanitized
    if isinstance(value, (list, tuple)):
        return [_sanitize_artifact(item) for item in value]
    if isinstance(value, str) and _is_sensitive(value):
        return "[REDACTED]"
    return value


def _shadow_dir(project_root: Path | None = None, *, create: bool = False) -> Path:
    shadow = resolve_state_path(SHADOW_RUNTIME_DIR_REL, project_root=project_root)
    if create:
        assert_state_write_allowed(shadow)
        shadow.mkdir(parents=True, exist_ok=True)
    return shadow


def _write_json(dest: Path, data: Any) -> None:
    assert_state_write_allowed(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(dest.parent), suffix=".tmp")
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(_sanitize_artifact(data), handle, indent=2, sort_keys=True, ensure_ascii=False, default=str)
            handle.flush()
            os.fsync(handle.fileno())
        tmp.replace(dest)
    except BaseException:
        if tmp.exists():
            tmp.unlink()
        raise


def write_shadow_runtime_wiring_decision(
    decision: ShadowRuntimeWiringDecision,
    project_root: Path | None = None,
) -> Path:
    shadow = _shadow_dir(project_root, create=True)
    dest = shadow / "latest_shadow_runtime_wiring_decision.json"
    _write_json(dest, decision.to_dict())
    return dest


def write_shadow_runtime_gate_check(
    decision: ShadowRuntimeWiringDecision,
    project_root: Path | None = None,
) -> Path:
    shadow = _shadow_dir(project_root, create=True)
    dest = shadow / "latest_shadow_runtime_gate_check.json"
    _write_json(dest, decision.to_dict())
    return dest


def read_latest_shadow_runtime_wiring_decision(
    project_root: Path | None = None,
) -> Any | None:
    shadow = _shadow_dir(project_root, create=False)
    path = shadow / "latest_shadow_runtime_wiring_decision.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def read_latest_shadow_runtime_gate_check(
    project_root: Path | None = None,
) -> Any | None:
    shadow = _shadow_dir(project_root, create=False)
    path = shadow / "latest_shadow_runtime_gate_check.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
