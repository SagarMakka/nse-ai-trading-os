from __future__ import annotations

import hashlib
import json
import os
import tempfile
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.paperclip_order_dry_run_bridge_policy import (
    CP15_AGENT_BRIDGE_DRY_RUN_HOOK_VERSION,
    DANGEROUS_FLAGS,
    OrderDryRunBridgeMode,
    OrderDryRunBridgeStatus,
    PaperclipOrderDryRunBridgePolicy,
)
from app.storage import assert_state_write_allowed, resolve_state_path
from app.paperclip_order_dry_run_bridge_context import (
    PaperclipOrderDryRunBridgeContext,
    build_bridge_context,
    _hash_dict,
    _find_dangerous,
    _find_forbidden_structures,
)

BRIDGE_DIR_REL = "data/paperclip_order_dry_run_bridge"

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
)

_SENSITIVE_KEY_PARTS = (
    ".env", "access_token", "api_key", "auth", "authorization",
    "bearer", "client_id", "credential", "nonce", "password",
    "private_key", "raw_nonce", "secret", "signature", "token",
    "dhan_access_token", "dhan_client_id",
)

_FORBIDDEN_STRUCTURE_KEYS = {
    "broker_payload", "order_ticket", "order_type", "executable_quantity",
    "executable_price", "paper_broker", "submit", "route", "broker_route",
    "broker_method",
}


@dataclass
class PaperclipOrderDryRunBridgeAudit:
    audit_id: str = ""
    generated_at: str = ""
    policy_hash: str = ""
    bridge_context_hash: str = ""
    cp14_envelope_hash: str = ""
    outcome: str = OrderDryRunBridgeStatus.DISABLED_NOOP.value
    agent_bridge_default_behavior_changed: bool = False
    audit_only: bool = True
    allowed_to_continue: bool = True
    no_execution: bool = True
    no_broker_payload: bool = True
    no_order_ticket: bool = True
    no_paper_broker_call: bool = True
    no_runtime_mutation: bool = True
    no_session_wiring: bool = True
    dangerous_flags: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": CP15_AGENT_BRIDGE_DRY_RUN_HOOK_VERSION,
            "audit_id": self.audit_id,
            "generated_at": self.generated_at,
            "policy_hash": self.policy_hash,
            "bridge_context_hash": self.bridge_context_hash,
            "cp14_envelope_hash": self.cp14_envelope_hash,
            "outcome": self.outcome,
            "agent_bridge_default_behavior_changed": False,
            "audit_only": True,
            "allowed_to_continue": True,
            "no_execution": True,
            "no_broker_payload": True,
            "no_order_ticket": True,
            "no_paper_broker_call": True,
            "no_runtime_mutation": True,
            "no_session_wiring": True,
        }


def build_bridge_audit(
    policy: PaperclipOrderDryRunBridgePolicy,
    context: PaperclipOrderDryRunBridgeContext,
    envelope: dict[str, Any] | None = None,
) -> PaperclipOrderDryRunBridgeAudit:
    policy_hash = _hash_dict(policy.to_dict())
    ctx_hash = _hash_dict(context.to_dict())
    env_hash = _hash_dict(envelope) if envelope else ""
    outcome = context.status

    return PaperclipOrderDryRunBridgeAudit(
        audit_id=f"cp15-audit-{uuid.uuid4().hex[:12]}",
        generated_at=datetime.now(timezone.utc).isoformat(),
        policy_hash=policy_hash,
        bridge_context_hash=ctx_hash,
        cp14_envelope_hash=env_hash,
        outcome=outcome,
        dangerous_flags=list(context.dangerous_flags),
    )


def run_bridge_hook(
    policy: PaperclipOrderDryRunBridgePolicy | None = None,
    envelope: dict[str, Any] | None = None,
    contract: dict[str, Any] | None = None,
    package: dict[str, Any] | None = None,
    project_root: Path | None = None,
) -> dict[str, Any]:
    if policy is None:
        policy = PaperclipOrderDryRunBridgePolicy.default_disabled()

    blockers = policy.validate()
    if blockers:
        policy = PaperclipOrderDryRunBridgePolicy.default_disabled()

    if policy.is_disabled():
        ctx = build_bridge_context(policy, envelope)
    elif contract is None or package is None:
        ctx = build_bridge_context(policy, None)
        ctx.blocker_codes = [
            name for name, value in (
                ("missing_cp14_contract", contract),
                ("missing_cp14_package", package),
            ) if value is None
        ]
    elif not isinstance(contract, dict) or not isinstance(package, dict):
        ctx = build_bridge_context(policy, "malformed")
        ctx.blocker_codes = ["malformed_cp14_contract_or_package"]
    elif (
        contract.get("scope") != "PAPER_ORDER_DRY_RUN_ENVELOPE_ONLY"
        or package.get("envelope") != envelope
        or package.get("contract") != contract
    ):
        ctx = build_bridge_context(policy, "malformed")
        ctx.blocker_codes = ["cp14_contract_or_package_binding_mismatch"]
    elif (
        (unsafe_artifact_flags := _find_dangerous({"contract": contract, "package": package}))
        | (unsafe_artifact_structures := _find_forbidden_structures({"contract": contract, "package": package}))
    ):
        ctx = build_bridge_context(policy, {**(envelope or {}), "runtime_authority_enabled": True})
        ctx.blocker_codes = [f"unsafe_flag:{flag}" for flag in sorted(unsafe_artifact_flags)]
        ctx.blocker_codes.extend(
            f"forbidden_structure:{key}" for key in sorted(unsafe_artifact_structures)
        )
    else:
        ctx = build_bridge_context(policy, envelope)
    envelope_for_audit = envelope if not policy.is_disabled() else None
    audit = build_bridge_audit(policy, ctx, envelope_for_audit)

    if policy.write_artifacts:
        _write_bridge_artifacts(ctx, audit, project_root=project_root)

    return {
        "policy": policy.to_dict(),
        "context": ctx.to_dict(),
        "audit": audit.to_dict(),
    }


def _bridge_dir(project_root: Path | None = None, *, create: bool = False) -> Path:
    dd = resolve_state_path(BRIDGE_DIR_REL, project_root=project_root)
    if create:
        assert_state_write_allowed(dd)
        dd.mkdir(parents=True, exist_ok=True)
    return dd


def _is_sensitive(value: str) -> bool:
    lowered = value.lower()
    return any(part in lowered for part in _SENSITIVE_KEY_PARTS)


def sanitize_bridge_artifact(value: Any) -> Any:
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
                sanitized[key] = sanitize_bridge_artifact(item)
        return sanitized
    if isinstance(value, (list, tuple)):
        return [sanitize_bridge_artifact(item) for item in value]
    if isinstance(value, str) and _is_sensitive(value):
        return "[REDACTED]"
    return value


def _write_json(dest: Path, data: Any) -> None:
    assert_state_write_allowed(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(dest.parent), suffix=".tmp")
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(sanitize_bridge_artifact(data), handle, indent=2, sort_keys=True, ensure_ascii=False, default=str)
            handle.flush()
            os.fsync(handle.fileno())
        tmp.replace(dest)
    except BaseException:
        if tmp.exists():
            tmp.unlink()
        raise


def _write_bridge_artifacts(
    ctx: PaperclipOrderDryRunBridgeContext,
    audit: PaperclipOrderDryRunBridgeAudit,
    project_root: Path | None = None,
) -> dict[str, Path]:
    dd = _bridge_dir(project_root, create=True)
    ctx_dict = ctx.to_dict()
    audit_dict = audit.to_dict()
    package = {
        "version": CP15_AGENT_BRIDGE_DRY_RUN_HOOK_VERSION,
        "context": ctx_dict,
        "audit": audit_dict,
    }
    _write_json(dd / "latest_order_dry_run_bridge_context.json", ctx_dict)
    _write_json(dd / "latest_order_dry_run_bridge_audit.json", audit_dict)
    _write_json(dd / "latest_order_dry_run_bridge_package.json", package)
    return {
        "context": dd / "latest_order_dry_run_bridge_context.json",
        "audit": dd / "latest_order_dry_run_bridge_audit.json",
        "package": dd / "latest_order_dry_run_bridge_package.json",
    }


def read_latest_bridge_context(project_root: Path | None = None) -> dict[str, Any] | None:
    dd = _bridge_dir(project_root, create=False)
    path = dd / "latest_order_dry_run_bridge_context.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def read_latest_bridge_audit(project_root: Path | None = None) -> dict[str, Any] | None:
    dd = _bridge_dir(project_root, create=False)
    path = dd / "latest_order_dry_run_bridge_audit.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def read_latest_bridge_package(project_root: Path | None = None) -> dict[str, Any] | None:
    dd = _bridge_dir(project_root, create=False)
    path = dd / "latest_order_dry_run_bridge_package.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
