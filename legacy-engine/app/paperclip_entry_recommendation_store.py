from __future__ import annotations

import json
import os
import re
import tempfile
from pathlib import Path
from typing import Any

from app.storage import assert_state_write_allowed, resolve_state_path

ENTRY_RECOMMENDATION_DIR_REL = "data/paperclip_entry_recommendation"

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
    "runtime_authority_enabled", "paperclip_paper_execution_enabled",
    "paperclip_order_execution_enabled", "paper_order_execution_enabled",
    "live_order_execution_enabled",
    "production_required_enabled",
    "required_mode_enabled", "blocking_enabled", "enforcement_enabled",
    "automatic_promotion_enabled",
    "runtime_config_mutated", "session_loop_wired",
    "agent_bridge_modified", "broker_path_modified",
    "paperclip_can_execute_orders", "paperclip_can_execute_exits",
    "paperclip_can_execute_halts",
    "order_execution_changed", "exit_execution_changed", "halt_execution_changed",
    "broker_path_reached",
    "order_executed", "exit_executed", "halt_executed",
    "live_trading_enabled",
    "exit_authority_enabled", "halt_authority_enabled",
    "can_execute_order", "can_submit_to_broker",
    "can_mutate_runtime", "can_wire_session_loop",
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


def sanitize_entry_recommendation_artifact(value: Any) -> Any:
    if isinstance(value, dict):
        sanitized = {
            key: sanitize_entry_recommendation_artifact(item)
            for key, item in value.items()
            if not _is_sensitive_key(key)
        }
        for flag in _FORCED_FALSE_FLAGS:
            if flag in sanitized:
                sanitized[flag] = False
        return sanitized
    if isinstance(value, (list, tuple)):
        return [sanitize_entry_recommendation_artifact(item) for item in value]
    if isinstance(value, str) and _is_sensitive(value):
        return "[REDACTED]"
    return value


def _rec_dir(project_root: Path | None = None, *, create: bool = False) -> Path:
    dd = resolve_state_path(ENTRY_RECOMMENDATION_DIR_REL, project_root=project_root)
    if create:
        assert_state_write_allowed(dd)
        dd.mkdir(parents=True, exist_ok=True)
    return dd


def _write_json(dest: Path, data: Any) -> None:
    assert_state_write_allowed(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(dest.parent), suffix=".tmp")
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(sanitize_entry_recommendation_artifact(data), handle, indent=2, sort_keys=True, ensure_ascii=False, default=str)
            handle.flush()
            os.fsync(handle.fileno())
        tmp.replace(dest)
    except BaseException:
        if tmp.exists():
            tmp.unlink()
        raise


def write_entry_recommendation(
    recommendation: Any,
    project_root: Path | None = None,
) -> dict[str, Path]:
    dd = _rec_dir(project_root, create=True)
    rec_dict = recommendation.to_dict() if hasattr(recommendation, "to_dict") else dict(recommendation)
    _write_json(dd / "latest_entry_recommendation.json", rec_dict)
    return {"recommendation": dd / "latest_entry_recommendation.json"}


def write_entry_recommendation_contract(
    contract: Any,
    project_root: Path | None = None,
) -> dict[str, Path]:
    dd = _rec_dir(project_root, create=True)
    con_dict = contract.to_dict() if hasattr(contract, "to_dict") else dict(contract)
    _write_json(dd / "latest_entry_recommendation_contract.json", con_dict)
    return {"contract": dd / "latest_entry_recommendation_contract.json"}


def write_entry_recommendation_package(
    recommendation: Any,
    contract: Any,
    settings: Any,
    project_root: Path | None = None,
) -> dict[str, Path]:
    dd = _rec_dir(project_root, create=True)
    rec_dict = recommendation.to_dict() if hasattr(recommendation, "to_dict") else dict(recommendation)
    con_dict = contract.to_dict() if hasattr(contract, "to_dict") else dict(contract)
    set_dict = settings.to_dict() if hasattr(settings, "to_dict") else dict(settings)
    package = {
        "recommendation": rec_dict,
        "contract": con_dict,
        "settings": set_dict,
    }
    _write_json(dd / "latest_entry_recommendation_package.json", package)
    return {"package": dd / "latest_entry_recommendation_package.json"}


def read_latest_entry_recommendation(
    project_root: Path | None = None,
) -> Any | None:
    dd = _rec_dir(project_root, create=False)
    path = dd / "latest_entry_recommendation.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def read_latest_entry_recommendation_contract(
    project_root: Path | None = None,
) -> Any | None:
    dd = _rec_dir(project_root, create=False)
    path = dd / "latest_entry_recommendation_contract.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def read_latest_entry_recommendation_package(
    project_root: Path | None = None,
) -> Any | None:
    dd = _rec_dir(project_root, create=False)
    path = dd / "latest_entry_recommendation_package.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
