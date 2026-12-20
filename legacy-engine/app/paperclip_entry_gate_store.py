from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any

from app.storage import assert_state_write_allowed, resolve_state_path

ENTRY_GATE_DIR_REL = "data/paperclip_entry_gate"

_GATE_ARTIFACT_NAMES = {
    "gate_check": "latest_entry_gate_check.json",
    "gate_decision": "latest_entry_gate_decision.json",
}

_SENSITIVE_KEY_PARTS = (
    ".env", "access_token", "api_key", "auth", "capability_nonce",
    "client_id", "credential", "password", "private_key", "raw_nonce",
    "secret", "signature", "token",
)


def _sanitize_artifact(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            key: _sanitize_artifact(item)
            for key, item in value.items()
            if not any(part in str(key).lower() for part in _SENSITIVE_KEY_PARTS)
        }
    if isinstance(value, (list, tuple)):
        return [_sanitize_artifact(item) for item in value]
    return value


def _gate_dir(project_root: Path | None = None, *, create: bool = False) -> Path:
    gate = resolve_state_path(ENTRY_GATE_DIR_REL, project_root=project_root)
    if create:
        assert_state_write_allowed(gate)
        gate.mkdir(parents=True, exist_ok=True)
    return gate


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


def write_gate_artifact(
    artifact_type: str,
    data: Any,
    project_root: Path | None = None,
) -> Path:
    gate = _gate_dir(project_root, create=True)
    filename = _GATE_ARTIFACT_NAMES.get(artifact_type)
    if filename is None:
        raise ValueError(f"Unknown gate artifact type: {artifact_type}. Valid: {list(_GATE_ARTIFACT_NAMES)}")
    dest = gate / filename
    _write_json(dest, data)
    return dest


def read_gate_artifact(
    artifact_type: str,
    project_root: Path | None = None,
) -> Any | None:
    gate = _gate_dir(project_root, create=False)
    filename = _GATE_ARTIFACT_NAMES.get(artifact_type)
    if filename is None:
        raise ValueError(f"Unknown gate artifact type: {artifact_type}")
    path = gate / filename
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def write_gate_check(data: dict[str, Any], project_root: Path | None = None) -> Path:
    return write_gate_artifact("gate_check", data, project_root)


def write_gate_decision(data: dict[str, Any], project_root: Path | None = None) -> Path:
    return write_gate_artifact("gate_decision", data, project_root)


def read_latest_gate_check(project_root: Path | None = None) -> Any | None:
    return read_gate_artifact("gate_check", project_root)


def read_latest_gate_decision(project_root: Path | None = None) -> Any | None:
    return read_gate_artifact("gate_decision", project_root)
