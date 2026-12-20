from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any

from app.paperclip_paper_execution_adapter_policy import (
    CP16_PAPER_EXECUTION_ADAPTER_VERSION,
    DANGEROUS_FLAGS,
)
from app.storage import assert_state_write_allowed, resolve_state_path

ADAPTER_DIR_REL = "data/paperclip_paper_execution_adapter"

FORCED_FALSE_FLAGS = DANGEROUS_FLAGS

_SENSITIVE_KEY_PARTS = (
    ".env",
    "access_token",
    "api_key",
    "auth",
    "authorization",
    "bearer",
    "client_id",
    "credential",
    "nonce",
    "password",
    "private_key",
    "raw_nonce",
    "secret",
    "signature",
    "token",
    "dhan_access_token",
    "dhan_client_id",
)

_FORBIDDEN_STRUCTURE_KEYS = {
    "broker_payload",
    "order_ticket",
    "order_type",
    "executable_quantity",
    "executable_price",
    "paper_broker",
    "submit",
    "route",
    "broker_route",
    "broker_method",
    "place_order",
    "execute_order",
    "send_order",
    "market_order",
    "limit_order",
    "stop_loss_order",
}


def sanitize_adapter_artifact(value: Any) -> Any:
    if isinstance(value, dict):
        sanitized = {}
        for key, item in value.items():
            normalized = str(key).lower()
            if normalized in FORCED_FALSE_FLAGS:
                sanitized[key] = False
            elif _is_sensitive(key):
                continue
            elif (
                normalized in _FORBIDDEN_STRUCTURE_KEYS
                or normalized.startswith("paper_broker_")
                or normalized.startswith("submit_")
                or normalized.endswith("_submit")
            ):
                continue
            else:
                sanitized[key] = sanitize_adapter_artifact(item)
        return sanitized
    if isinstance(value, (list, tuple)):
        return [sanitize_adapter_artifact(item) for item in value]
    if isinstance(value, str) and _is_sensitive(value):
        return "[REDACTED]"
    return value


def _is_sensitive(value: str) -> bool:
    lowered = value.lower()
    return any(part in lowered for part in _SENSITIVE_KEY_PARTS)


def _adapter_dir(
    project_root: Path | None = None, *, create: bool = False
) -> Path:
    dd = resolve_state_path(ADAPTER_DIR_REL, project_root=project_root)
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
            json.dump(
                sanitize_adapter_artifact(data),
                handle,
                indent=2,
                sort_keys=True,
                ensure_ascii=False,
                default=str,
            )
            handle.flush()
            os.fsync(handle.fileno())
        tmp.replace(dest)
    except BaseException:
        if tmp.exists():
            tmp.unlink()
        raise


def write_adapter_policy(
    data: dict[str, Any], project_root: Path | None = None
) -> Path:
    dd = _adapter_dir(project_root, create=True)
    dest = dd / "latest_paper_execution_adapter_policy.json"
    _write_json(dest, data)
    return dest


def write_adapter_contract(
    data: dict[str, Any], project_root: Path | None = None
) -> Path:
    dd = _adapter_dir(project_root, create=True)
    dest = dd / "latest_paper_execution_adapter_contract.json"
    _write_json(dest, data)
    return dest


def write_null_adapter(
    data: dict[str, Any], project_root: Path | None = None
) -> Path:
    dd = _adapter_dir(project_root, create=True)
    dest = dd / "latest_paper_execution_null_adapter.json"
    _write_json(dest, data)
    return dest


def write_readiness_preview(
    data: dict[str, Any], project_root: Path | None = None
) -> Path:
    dd = _adapter_dir(project_root, create=True)
    dest = dd / "latest_paper_execution_readiness_preview.json"
    _write_json(dest, data)
    return dest


def write_adapter_package(
    policy: dict[str, Any],
    contract: dict[str, Any],
    null_adapter: dict[str, Any],
    preview: dict[str, Any],
    project_root: Path | None = None,
) -> Path:
    dd = _adapter_dir(project_root, create=True)
    package = {
        "version": CP16_PAPER_EXECUTION_ADAPTER_VERSION,
        "policy": policy,
        "contract": contract,
        "null_adapter": null_adapter,
        "preview": preview,
    }
    dest = dd / "latest_paper_execution_adapter_package.json"
    _write_json(dest, package)
    return dest


def _read_json_file(path: Path) -> dict[str, Any] | None:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def read_latest_adapter_policy(
    project_root: Path | None = None,
) -> dict[str, Any] | None:
    dd = _adapter_dir(project_root, create=False)
    return _read_json_file(dd / "latest_paper_execution_adapter_policy.json")


def read_latest_adapter_contract(
    project_root: Path | None = None,
) -> dict[str, Any] | None:
    dd = _adapter_dir(project_root, create=False)
    return _read_json_file(dd / "latest_paper_execution_adapter_contract.json")


def read_latest_null_adapter(
    project_root: Path | None = None,
) -> dict[str, Any] | None:
    dd = _adapter_dir(project_root, create=False)
    return _read_json_file(dd / "latest_paper_execution_null_adapter.json")


def read_latest_readiness_preview(
    project_root: Path | None = None,
) -> dict[str, Any] | None:
    dd = _adapter_dir(project_root, create=False)
    return _read_json_file(
        dd / "latest_paper_execution_readiness_preview.json"
    )


def read_latest_adapter_package(
    project_root: Path | None = None,
) -> dict[str, Any] | None:
    dd = _adapter_dir(project_root, create=False)
    return _read_json_file(
        dd / "latest_paper_execution_adapter_package.json"
    )
