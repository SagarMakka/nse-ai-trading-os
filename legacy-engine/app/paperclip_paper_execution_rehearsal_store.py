from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any

from app.paperclip_paper_execution_rehearsal_policy import (
    CP17_PAPER_EXECUTION_REHEARSAL_VERSION,
)
from app.storage import assert_state_write_allowed, resolve_state_path

REHEARSAL_DIR_REL = "data/paperclip_paper_execution_rehearsal"

FORCED_FALSE_FLAGS = (
    "runtime_authority_enabled",
    "paperclip_paper_execution_enabled",
    "paperclip_order_execution_enabled",
    "paper_order_execution_enabled",
    "live_order_execution_enabled",
    "production_required_enabled",
    "blocking_enabled",
    "required_mode_enabled",
    "enforcement_enabled",
    "automatic_promotion_enabled",
    "runtime_config_mutated",
    "session_loop_wired",
    "agent_bridge_execution_enabled",
    "agent_bridge_default_behavior_changed",
    "broker_path_modified",
    "broker_path_reached",
    "broker_payload_created",
    "broker_payload_allowed",
    "broker_payload_submittable",
    "order_ticket_created",
    "order_ticket_allowed",
    "order_ticket_submittable",
    "paper_broker_called",
    "broker_called",
    "dhan_called",
    "provider_called",
    "paperclip_can_execute_orders",
    "paperclip_can_execute_exits",
    "paperclip_can_execute_halts",
    "order_executed",
    "exit_executed",
    "halt_executed",
    "order_execution_changed",
    "exit_execution_changed",
    "halt_execution_changed",
    "live_trading_enabled",
    "exit_authority_enabled",
    "halt_authority_enabled",
    "can_submit_to_broker",
    "can_execute_order",
    "broker_payload_schema_present",
    "broker_route_present",
    "broker_method_present",
    "executable_quantity_present",
    "executable_price_present",
    "order_type_present",
    "can_submit_order",
    "can_call_paper_broker",
    "can_call_broker",
    "can_call_dhan",
    "can_call_provider",
    "executable_quantity_created",
    "executable_price_created",
    "order_type_created",
    "runtime_authority",
    "agent_bridge_modified",
    "exit_authority",
    "halt_authority",
)

_SENSITIVE_KEY_PARTS = (
    "raw_nonce",
    "nonce",
    "signature",
    "secret",
    "token",
    "credential",
    "auth",
    "authorization",
    "bearer",
    ".env",
    "dhan",
    "broker",
    "provider",
    "api_key",
)

_FORBIDDEN_STRUCTURE_KEYS = {
    "broker_payload",
    "broker_payload_created",
    "broker_payload_allowed",
    "order_ticket",
    "order_ticket_created",
    "order_ticket_allowed",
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
    "can_execute_order",
    "can_submit_order",
    "can_call_paper_broker",
    "can_call_broker",
    "can_call_dhan",
    "can_call_provider",
    "runtime_authority",
    "entry_authority",
    "exit_authority",
    "halt_authority",
    "blocking",
    "enforcement",
    "required",
    "automatic_promotion",
    "session_loop_wired",
    "agent_bridge_modified",
}


def sanitize_rehearsal_artifact(value: Any) -> Any:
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
                sanitized[key] = sanitize_rehearsal_artifact(item)
        return sanitized
    if isinstance(value, (list, tuple)):
        return [sanitize_rehearsal_artifact(item) for item in value]
    if isinstance(value, str) and _is_sensitive(value):
        return "[REDACTED]"
    return value


def _is_sensitive(value: str) -> bool:
    lowered = value.lower()
    return any(part in lowered for part in _SENSITIVE_KEY_PARTS)


def _rehearsal_dir(
    project_root: Path | None = None, *, create: bool = False
) -> Path:
    dd = resolve_state_path(REHEARSAL_DIR_REL, project_root=project_root)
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
                sanitize_rehearsal_artifact(data),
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


def write_rehearsal_policy(
    data: dict[str, Any], project_root: Path | None = None
) -> Path:
    dd = _rehearsal_dir(project_root, create=True)
    dest = dd / "latest_paper_execution_rehearsal_policy.json"
    _write_json(dest, data)
    return dest


def write_rehearsal_contract(
    data: dict[str, Any], project_root: Path | None = None
) -> Path:
    dd = _rehearsal_dir(project_root, create=True)
    dest = dd / "latest_paper_execution_rehearsal_contract.json"
    _write_json(dest, data)
    return dest


def write_rehearsal_harness(
    data: dict[str, Any], project_root: Path | None = None
) -> Path:
    dd = _rehearsal_dir(project_root, create=True)
    dest = dd / "latest_paper_execution_rehearsal_harness.json"
    _write_json(dest, data)
    return dest


def write_rehearsal_report(
    data: dict[str, Any], project_root: Path | None = None
) -> Path:
    dd = _rehearsal_dir(project_root, create=True)
    dest = dd / "latest_paper_execution_rehearsal_report.json"
    _write_json(dest, data)
    return dest


def write_rehearsal_package(
    policy: dict[str, Any],
    contract: dict[str, Any],
    harness: dict[str, Any],
    report: dict[str, Any],
    project_root: Path | None = None,
) -> Path:
    dd = _rehearsal_dir(project_root, create=True)
    package = {
        "version": CP17_PAPER_EXECUTION_REHEARSAL_VERSION,
        "policy": policy,
        "contract": contract,
        "harness": harness,
        "report": report,
    }
    dest = dd / "latest_paper_execution_rehearsal_package.json"
    _write_json(dest, package)
    return dest


def _read_json_file(path: Path) -> dict[str, Any] | None:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def read_latest_rehearsal_policy(
    project_root: Path | None = None,
) -> dict[str, Any] | None:
    dd = _rehearsal_dir(project_root, create=False)
    return _read_json_file(dd / "latest_paper_execution_rehearsal_policy.json")


def read_latest_rehearsal_contract(
    project_root: Path | None = None,
) -> dict[str, Any] | None:
    dd = _rehearsal_dir(project_root, create=False)
    return _read_json_file(dd / "latest_paper_execution_rehearsal_contract.json")


def read_latest_rehearsal_harness(
    project_root: Path | None = None,
) -> dict[str, Any] | None:
    dd = _rehearsal_dir(project_root, create=False)
    return _read_json_file(dd / "latest_paper_execution_rehearsal_harness.json")


def read_latest_rehearsal_report(
    project_root: Path | None = None,
) -> dict[str, Any] | None:
    dd = _rehearsal_dir(project_root, create=False)
    return _read_json_file(dd / "latest_paper_execution_rehearsal_report.json")


def read_latest_rehearsal_package(
    project_root: Path | None = None,
) -> dict[str, Any] | None:
    dd = _rehearsal_dir(project_root, create=False)
    return _read_json_file(
        dd / "latest_paper_execution_rehearsal_package.json"
    )
