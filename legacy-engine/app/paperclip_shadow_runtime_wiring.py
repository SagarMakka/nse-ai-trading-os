from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Callable

from app.paperclip_agent_bridge_gate import (
    PaperclipBridgeGateConfig,
    PaperclipBridgeGateResult,
    check_bridge_gate,
)
from app.paperclip_entry_gate import GateMode
from app.paperclip_fact_packet import compute_fact_hash
from app.paperclip_runtime_gate_policy import (
    RuntimeGatePolicyMode,
    resolve_runtime_gate_policy,
    _extract_safety,
    _check_safety_flags,
)

CP7_POLICY_VERSION = "cp7-v1"
CP7_STATUS_SHADOW_WIRING_READY = "SHADOW_WIRING_READY"
CP7_STATUS_DEFAULT_DISABLED = "DEFAULT_DISABLED"
CP7_STATUS_RESOLVED_SHADOW = "RESOLVED_SHADOW"
CP7_STATUS_WOULD_BLOCK = "WOULD_BLOCK"
CP7_STATUS_EXCEPTION = "EXCEPTION"


class ShadowRuntimeMode(Enum):
    DISABLED = "DISABLED"
    SHADOW_VALIDATE = "SHADOW_VALIDATE"


DEFAULT_SHADOW_RUNTIME_MODE = ShadowRuntimeMode.DISABLED


@dataclass
class PaperclipShadowRuntimeSettings:
    enabled: bool = False
    mode: str = "DISABLED"
    source: str = "dry_run"
    dry_run: bool = True
    runtime_authority_enabled: bool = False
    production_required_enabled: bool = False
    allow_required: bool = False
    allow_blocking: bool = False

    def is_active(self) -> bool:
        return self.enabled and self.mode == "SHADOW_VALIDATE"

    def is_disabled(self) -> bool:
        return not self.enabled or self.mode == "DISABLED"

    def validate(self) -> list[str]:
        errors: list[str] = []
        if self.runtime_authority_enabled:
            errors.append("runtime_authority_enabled must be False in CP7")
        if self.production_required_enabled:
            errors.append("production_required_enabled must be False in CP7")
        if self.allow_required:
            errors.append("allow_required must be False in CP7")
        if self.allow_blocking:
            errors.append("allow_blocking must be False in CP7")
        if self.mode not in ("DISABLED", "SHADOW_VALIDATE"):
            errors.append(f"mode must be DISABLED or SHADOW_VALIDATE, got {self.mode!r}")
        return errors


@dataclass
class ShadowRuntimeWiringDecision:
    enabled: bool = False
    mode: str = "DISABLED"
    should_pass_gate_config: bool = False
    gate_config: PaperclipBridgeGateConfig | None = None
    allowed_to_continue: bool = True
    would_block: bool = False
    status: str = CP7_STATUS_DEFAULT_DISABLED
    reason_codes: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    blockers: list[str] = field(default_factory=list)
    runtime_authority_enabled: bool = False
    production_required_enabled: bool = False
    paperclip_can_execute_orders: bool = False
    paperclip_can_execute_exits: bool = False
    paperclip_can_execute_halts: bool = False
    blocking_enabled: bool = False
    required_mode_enabled: bool = False
    candidate_id: str = ""
    symbol: str = ""
    fact_id: str = ""
    fact_hash: str = ""
    final30_lock_id: str = ""
    cp6_policy_version: str = ""
    cp6_gate_validation_status: str = ""
    audit_written: bool = False
    artifact_path: str = ""
    timestamp: str = ""
    policy_version: str = CP7_POLICY_VERSION

    def to_dict(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "mode": self.mode,
            "should_pass_gate_config": self.should_pass_gate_config,
            "allowed_to_continue": self.allowed_to_continue,
            "would_block": self.would_block,
            "status": self.status,
            "reason_codes": list(self.reason_codes),
            "warnings": list(self.warnings),
            "blockers": list(self.blockers),
            "runtime_authority_enabled": self.runtime_authority_enabled,
            "production_required_enabled": self.production_required_enabled,
            "paperclip_can_execute_orders": self.paperclip_can_execute_orders,
            "paperclip_can_execute_exits": self.paperclip_can_execute_exits,
            "paperclip_can_execute_halts": self.paperclip_can_execute_halts,
            "blocking_enabled": self.blocking_enabled,
            "required_mode_enabled": self.required_mode_enabled,
            "candidate_id": self.candidate_id,
            "symbol": self.symbol,
            "fact_id": self.fact_id,
            "fact_hash": self.fact_hash,
            "final30_lock_id": self.final30_lock_id,
            "cp6_policy_version": self.cp6_policy_version,
            "cp6_gate_validation_status": self.cp6_gate_validation_status,
            "audit_written": self.audit_written,
            "artifact_path": self.artifact_path,
            "timestamp": self.timestamp,
            "policy_version": self.policy_version,
        }

    @classmethod
    def disabled_default(cls) -> ShadowRuntimeWiringDecision:
        return cls(
            enabled=False,
            mode="DISABLED",
            should_pass_gate_config=False,
            allowed_to_continue=True,
            status=CP7_STATUS_DEFAULT_DISABLED,
        )


def build_shadow_runtime_context(
    *,
    run_id: str = "",
    session_id: str = "",
    cycle_id: str = "",
    trading_mode: str | None = None,
    live_not_allowed: bool | None = None,
    live_order_enabled: bool | None = None,
    allow_live_trading: bool | None = None,
    real_broker_order_path_called: bool | None = None,
    credentials_printed: bool | None = None,
    final30_lock_id: str = "",
    final30_symbols: list[str] | None = None,
    fact_packet: dict[str, Any] | None = None,
    candidate_record: dict[str, Any] | None = None,
    verdict_envelope: dict[str, Any] | None = None,
    nonce_ledger_path: str = "",
    source: str = "dry_run",
    dry_run: bool = True,
) -> dict[str, Any]:
    return {
        "run_id": run_id,
        "session_id": session_id,
        "cycle_id": cycle_id,
        "trading_mode": trading_mode,
        "LIVE_NOT_ALLOWED": live_not_allowed,
        "live_order_enabled": live_order_enabled,
        "allow_live_trading": allow_live_trading,
        "real_broker_order_path_called": real_broker_order_path_called,
        "credentials_printed": credentials_printed,
        "final30_lock_id": final30_lock_id,
        "final30_symbols": final30_symbols or [],
        "fact_packet": fact_packet,
        "candidate_record": candidate_record or {},
        "verdict_envelope": verdict_envelope,
        "nonce_ledger_path": nonce_ledger_path,
        "source": source,
        "dry_run": dry_run,
    }


def _extract_cp6_policy_decision_fields(cp6_dec: Any) -> dict[str, Any]:
    if cp6_dec is None:
        return {}
    if hasattr(cp6_dec, "to_dict"):
        raw = cp6_dec.to_dict()
    elif isinstance(cp6_dec, dict):
        raw = cp6_dec
    else:
        return {}
    return {
        "gate_validation_status": str(raw.get("gate_validation_status", "") or raw.get("gate_status", "") or ""),
        "policy_version": str(raw.get("policy_version", "") or ""),
    }


def _safe_resolve_cp6_policy(
    policy_mode: RuntimeGatePolicyMode,
    context: dict[str, Any] | None,
) -> Any:
    try:
        return resolve_runtime_gate_policy(
            policy_mode,
            context=context,
            fixture_mode=False,
            test_authorized_required=False,
            dry_run=True,
        )
    except Exception:
        return None


def resolve_shadow_runtime_gate_config(
    settings: PaperclipShadowRuntimeSettings | None = None,
    context: dict[str, Any] | None = None,
) -> ShadowRuntimeWiringDecision:
    if settings is None:
        settings = PaperclipShadowRuntimeSettings()

    dec = ShadowRuntimeWiringDecision(
        enabled=settings.enabled,
        mode=settings.mode,
        runtime_authority_enabled=False,
        production_required_enabled=False,
        paperclip_can_execute_orders=False,
        paperclip_can_execute_exits=False,
        paperclip_can_execute_halts=False,
        blocking_enabled=False,
        required_mode_enabled=False,
        timestamp=datetime.now(timezone.utc).isoformat(),
    )

    settings_errors = settings.validate()
    if settings_errors:
        dec.reason_codes.extend(settings_errors)
        dec.blockers.extend(settings_errors)
        dec.status = CP7_STATUS_EXCEPTION
        return dec

    if settings.allow_required:
        dec.reason_codes.append("allow_required is True but ignored in CP7 - REQUIRED unavailable")
        dec.blockers.append("allow_required_not_available_in_cp7")

    if settings.allow_blocking:
        dec.reason_codes.append("allow_blocking is True but ignored in CP7 - blocking unavailable")
        dec.blockers.append("allow_blocking_not_available_in_cp7")

    if not settings.enabled or settings.mode == "DISABLED":
        dec.status = CP7_STATUS_DEFAULT_DISABLED
        return dec

    if not isinstance(context, dict):
        dec.reason_codes.append("no context provided for SHADOW_VALIDATE resolution")
        dec.blockers.append("missing_context")
        dec.would_block = True
        dec.allowed_to_continue = True
        dec.status = CP7_STATUS_WOULD_BLOCK
        return dec

    safety = _extract_safety(context)
    safety_reasons: list[str] = []
    safety_blockers: list[str] = []
    safety_warnings: list[str] = []
    safety_ok = _check_safety_flags(safety, safety_reasons, safety_blockers, safety_warnings)
    if not safety_ok:
        dec.reason_codes.extend(safety_reasons)
        dec.blockers.extend(safety_blockers)
        dec.warnings.extend(safety_warnings)
        dec.warnings.append("SHADOW_VALIDATE: unsafe live flags detected, would-block if REQUIRED")
        dec.would_block = True
        dec.allowed_to_continue = True
        dec.status = CP7_STATUS_WOULD_BLOCK

    cp6_dec = _safe_resolve_cp6_policy(RuntimeGatePolicyMode.SHADOW_VALIDATE, context)
    cp6_fields = _extract_cp6_policy_decision_fields(cp6_dec)
    dec.cp6_policy_version = cp6_fields.get("policy_version", "")
    dec.cp6_gate_validation_status = cp6_fields.get("gate_validation_status", "")

    if cp6_dec is not None and hasattr(cp6_dec, "candidate_id"):
        dec.candidate_id = cp6_dec.candidate_id
        dec.symbol = cp6_dec.symbol
        dec.fact_id = cp6_dec.fact_id
        dec.fact_hash = cp6_dec.fact_hash
        dec.final30_lock_id = cp6_dec.final30_lock_id

    if cp6_dec is None:
        dec.reason_codes.append("CP6 policy resolver returned None or raised exception")
        dec.blockers.append("cp6_policy_resolution_failed")
        dec.would_block = True
        dec.allowed_to_continue = True
        dec.status = CP7_STATUS_WOULD_BLOCK
        return dec

    if cp6_dec.blockers:
        dec.reason_codes.extend(cp6_dec.reason_codes)
        dec.blockers.extend(cp6_dec.blockers)
        dec.warnings.extend(cp6_dec.warnings)
        dec.warnings.append("SHADOW_VALIDATE: CP6 policy reported blockers, would-block if REQUIRED")
        dec.would_block = True

    if cp6_dec.should_supply_gate_config and cp6_dec.gate_config is not None:
        dec.should_pass_gate_config = True
        dec.gate_config = PaperclipBridgeGateConfig(
            mode=GateMode.SHADOW_VALIDATE,
            verdict_envelope=cp6_dec.gate_config.verdict_envelope,
            fact_packet=cp6_dec.gate_config.fact_packet,
            final30_symbols=cp6_dec.gate_config.final30_symbols,
            consume_required_nonce=False,
            ledger_path=cp6_dec.gate_config.ledger_path,
        )
    else:
        dec.should_pass_gate_config = False
        dec.gate_config = None

    if not cp6_dec.allowed_to_wire:
        dec.reason_codes.append("CP6 policy disallows wiring")
        dec.blockers.append("cp6_policy_disallows_wiring")
        dec.would_block = True

    if not dec.would_block and dec.should_pass_gate_config:
        dec.status = CP7_STATUS_RESOLVED_SHADOW
    elif dec.would_block:
        dec.status = CP7_STATUS_WOULD_BLOCK
    else:
        dec.status = CP7_STATUS_WOULD_BLOCK

    dec.allowed_to_continue = True
    return dec


def call_agent_bridge_with_optional_shadow_gate(
    approve_fn: Callable[..., Any],
    candidate: dict[str, Any],
    settings: PaperclipShadowRuntimeSettings | None = None,
    context: dict[str, Any] | None = None,
    *args: Any,
    **kwargs: Any,
) -> tuple[Any, ShadowRuntimeWiringDecision]:
    if settings is None:
        settings = PaperclipShadowRuntimeSettings()

    try:
        wiring_dec = resolve_shadow_runtime_gate_config(settings, context)
    except Exception:
        # Shadow observation must never suppress the pre-existing approval call.
        wiring_dec = ShadowRuntimeWiringDecision(
            enabled=settings.enabled,
            mode=settings.mode,
            allowed_to_continue=True,
            would_block=True,
            status=CP7_STATUS_EXCEPTION,
            reason_codes=["shadow_runtime_resolution_failed"],
            blockers=["shadow_runtime_resolution_failed"],
            warnings=["SHADOW_VALIDATE resolver failed; continuing without gate_config"],
            timestamp=datetime.now(timezone.utc).isoformat(),
        )

    if not wiring_dec.enabled or wiring_dec.mode == "DISABLED" or not wiring_dec.should_pass_gate_config:
        result = approve_fn(candidate, *args, **kwargs)
        return result, wiring_dec

    if wiring_dec.gate_config is not None:
        kwargs_with_gate = dict(kwargs)
        kwargs_with_gate["gate_config"] = wiring_dec.gate_config
        result = approve_fn(candidate, *args, **kwargs_with_gate)
    else:
        result = approve_fn(candidate, *args, **kwargs)

    return result, wiring_dec
