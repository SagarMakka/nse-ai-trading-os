from __future__ import annotations

import json
import os
import re
import tempfile
from pathlib import Path
from typing import Any

from app.storage import assert_state_write_allowed, resolve_state_path

HUMAN_REVIEW_DIR_REL = "data/paperclip_human_review"

_SENSITIVE_KEY_PARTS = (
    ".env", "access_token", "api_key", "auth", "capability_nonce",
    "authorization", "bearer", "client_id", "credential", "nonce", "password", "private_key",
    "raw_nonce", "secret", "signature", "token",
)

_SENSITIVE_PATTERNS = [
    re.compile(r'(?:\b|_)' + re.escape(p) + r'(?:\b|_)', re.IGNORECASE)
    for p in _SENSITIVE_KEY_PARTS
]

_FORCED_FALSE_FLAGS = (
    "runtime_authority_enabled", "production_required_enabled",
    "required_mode_enabled", "blocking_enabled", "enforcement_enabled",
    "automatic_promotion_enabled",
    "runtime_config_mutated", "session_loop_wired",
    "paperclip_can_execute_orders", "paperclip_can_execute_exits",
    "paperclip_can_execute_halts",
    "order_execution_changed", "exit_execution_changed", "halt_execution_changed",
    "broker_path_reached",
    "order_executed", "exit_executed", "halt_executed",
)


def _is_sensitive(key_or_value: str) -> bool:
    value = str(key_or_value)
    return ".env" in value.lower() or any(p.search(value) for p in _SENSITIVE_PATTERNS)


def _is_sensitive_key(key: str) -> bool:
    normalized = str(key).lower()
    if ".env" in normalized or "authorization" in normalized or "authentication" in normalized or "bearer" in normalized:
        return True
    return any(
        part in normalized
        for part in _SENSITIVE_KEY_PARTS
        if part not in {".env", "auth", "authorization", "bearer"}
    ) or normalized == "auth" or normalized.startswith("auth_") or normalized.endswith("_auth")


def sanitize_human_review_artifact(value: Any) -> Any:
    if isinstance(value, dict):
        sanitized = {
            key: sanitize_human_review_artifact(item)
            for key, item in value.items()
            if not _is_sensitive_key(key)
        }
        for flag in _FORCED_FALSE_FLAGS:
            if flag in sanitized:
                sanitized[flag] = False
        return sanitized
    if isinstance(value, (list, tuple)):
        return [sanitize_human_review_artifact(item) for item in value]
    if isinstance(value, str) and _is_sensitive(value):
        return "[REDACTED]"
    return value


def _review_dir(project_root: Path | None = None, *, create: bool = False) -> Path:
    rd = resolve_state_path(HUMAN_REVIEW_DIR_REL, project_root=project_root)
    if create:
        assert_state_write_allowed(rd)
        rd.mkdir(parents=True, exist_ok=True)
    return rd


def _write_json(dest: Path, data: Any) -> None:
    assert_state_write_allowed(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(dest.parent), suffix=".tmp")
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(sanitize_human_review_artifact(data), handle, indent=2, sort_keys=True, ensure_ascii=False, default=str)
            handle.flush()
            os.fsync(handle.fileno())
        tmp.replace(dest)
    except BaseException:
        if tmp.exists():
            tmp.unlink()
        raise


def write_human_review_decision(
    decision: Any,
    project_root: Path | None = None,
) -> dict[str, Path]:
    rd = _review_dir(project_root, create=True)
    dec_dict = decision.to_dict() if hasattr(decision, "to_dict") else dict(decision)
    _write_json(rd / "latest_human_review_decision.json", dec_dict)
    return {"decision": rd / "latest_human_review_decision.json"}


def write_promotion_dossier(
    dossier: Any,
    project_root: Path | None = None,
) -> dict[str, Path]:
    rd = _review_dir(project_root, create=True)
    dos_dict = dossier.to_dict() if hasattr(dossier, "to_dict") else dict(dossier)
    _write_json(rd / "latest_promotion_dossier.json", dos_dict)
    return {"dossier": rd / "latest_promotion_dossier.json"}


def write_human_review_evidence(
    evidence: Any,
    project_root: Path | None = None,
) -> dict[str, Path]:
    rd = _review_dir(project_root, create=True)
    ev_dict = evidence.to_dict() if hasattr(evidence, "to_dict") else dict(evidence)
    _write_json(rd / "latest_human_review_evidence.json", ev_dict)
    return {"evidence": rd / "latest_human_review_evidence.json"}


def read_latest_human_review_decision(
    project_root: Path | None = None,
) -> Any | None:
    rd = _review_dir(project_root, create=False)
    path = rd / "latest_human_review_decision.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def read_latest_promotion_dossier(
    project_root: Path | None = None,
) -> Any | None:
    rd = _review_dir(project_root, create=False)
    path = rd / "latest_promotion_dossier.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def read_latest_human_review_evidence(
    project_root: Path | None = None,
) -> Any | None:
    rd = _review_dir(project_root, create=False)
    path = rd / "latest_human_review_evidence.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
