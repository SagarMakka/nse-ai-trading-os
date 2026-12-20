from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any

from app.paperclip_agent_bridge_gate import (
    PaperclipBridgeGateConfig,
    check_bridge_gate,
)
from app.paperclip_entry_gate import GateMode
from app.paperclip_fact_packet import compute_fact_hash

CP6_POLICY_VERSION = "cp6-v1"
CP6_STATUS_POLICY_READY = "POLICY_READY"
CP6_STATUS_DEFAULT_DISABLED = "DEFAULT_DISABLED"
CP6_STATUS_RESOLVED_SHADOW = "RESOLVED_SHADOW"
CP6_STATUS_RESOLVED_TEST_REQUIRED = "RESOLVED_TEST_REQUIRED"
CP6_STATUS_BLOCKED = "BLOCKED"


class RuntimeGatePolicyMode(Enum):
    DISABLED = "DISABLED"
    SHADOW_VALIDATE = "SHADOW_VALIDATE"
    REQUIRED_TEST_ONLY = "REQUIRED_TEST_ONLY"


DEFAULT_RUNTIME_POLICY_MODE = RuntimeGatePolicyMode.DISABLED

REQUIRED_FLAGS_PAPER_ONLY = frozenset({
    "LIVE_NOT_ALLOWED",
    "live_order_enabled",
    "allow_live_trading",
    "real_broker_order_path_called",
    "credentials_printed",
})

SAFETY_BOOLEAN_FLAGS = {
    "live_order_enabled": False,
    "allow_live_trading": False,
    "real_broker_order_path_called": False,
    "credentials_printed": False,
}


@dataclass
class RuntimeGatePolicyDecision:
    mode: str = "DISABLED"
    effective_bridge_gate_mode: str = "DISABLED"
    should_supply_gate_config: bool = False
    gate_config: PaperclipBridgeGateConfig | None = None
    allowed_to_wire: bool = True
    status: str = CP6_STATUS_DEFAULT_DISABLED
    reason_codes: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    blockers: list[str] = field(default_factory=list)
    runtime_authority_enabled: bool = False
    production_required_enabled: bool = False
    paperclip_can_execute_orders: bool = False
    paperclip_can_execute_exits: bool = False
    paperclip_can_execute_halts: bool = False
    dry_run: bool = True
    fixture_mode: bool = False
    test_authorized_required: bool = False
    candidate_id: str = ""
    symbol: str = ""
    fact_id: str = ""
    fact_hash: str = ""
    final30_lock_id: str = ""
    nonce_ledger_path: str = ""
    audit_written: bool = False
    artifact_path: str = ""
    policy_version: str = CP6_POLICY_VERSION
    gate_validation_status: str = "NOT_RUN"
    gate_validation_allowed: bool = False
    nonce_consumed: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "policy_version": self.policy_version,
            "mode": self.mode,
            "effective_bridge_gate_mode": self.effective_bridge_gate_mode,
            "should_supply_gate_config": self.should_supply_gate_config,
            "allowed_to_wire": self.allowed_to_wire,
            "status": self.status,
            "reason_codes": list(self.reason_codes),
            "warnings": list(self.warnings),
            "blockers": list(self.blockers),
            "runtime_authority_enabled": self.runtime_authority_enabled,
            "production_required_enabled": self.production_required_enabled,
            "paperclip_can_execute_orders": self.paperclip_can_execute_orders,
            "paperclip_can_execute_exits": self.paperclip_can_execute_exits,
            "paperclip_can_execute_halts": self.paperclip_can_execute_halts,
            "dry_run": self.dry_run,
            "fixture_mode": self.fixture_mode,
            "test_authorized_required": self.test_authorized_required,
            "candidate_id": self.candidate_id,
            "symbol": self.symbol,
            "fact_id": self.fact_id,
            "fact_hash": self.fact_hash,
            "final30_lock_id": self.final30_lock_id,
            "nonce_ledger_path": self.nonce_ledger_path,
            "audit_written": self.audit_written,
            "artifact_path": self.artifact_path,
            "gate_validation_status": self.gate_validation_status,
            "gate_validation_allowed": self.gate_validation_allowed,
            "nonce_consumed": self.nonce_consumed,
        }

    @classmethod
    def disabled_default(cls) -> RuntimeGatePolicyDecision:
        return cls(
            mode="DISABLED",
            effective_bridge_gate_mode="DISABLED",
            should_supply_gate_config=False,
            allowed_to_wire=True,
            status=CP6_STATUS_DEFAULT_DISABLED,
        )


def _check_safety_flags(
    runtime_safety: dict[str, Any] | None,
    reason_codes: list[str],
    blockers: list[str],
    warnings: list[str],
) -> bool:
    if runtime_safety is None:
        reason_codes.append("runtime_safety context is None")
        blockers.append("missing_runtime_safety")
        return False
    mode = str(runtime_safety.get("trading_mode", "")).upper()
    if mode != "PAPER":
        reason_codes.append(f"trading_mode is {mode!r}, must be PAPER")
        blockers.append("trading_mode_not_paper")
        return False
    live_not_allowed = runtime_safety.get("LIVE_NOT_ALLOWED")
    if live_not_allowed is not True:
        reason_codes.append(f"LIVE_NOT_ALLOWED is {live_not_allowed!r}, must be True")
        blockers.append("live_not_allowed_false")
        return False
    for flag, expected in SAFETY_BOOLEAN_FLAGS.items():
        actual = runtime_safety.get(flag)
        if actual is not expected:
            reason_codes.append(f"{flag} is {actual!r}, must be {expected}")
            blockers.append(f"unsafe_{flag}")
            return False
    return True


def _verify_fact_hash(fact_packet: dict[str, Any] | None) -> str:
    if not isinstance(fact_packet, dict):
        return ""
    try:
        return compute_fact_hash(fact_packet) or ""
    except Exception:
        return ""


def _extract_context_ids(context: dict[str, Any] | None) -> dict[str, str]:
    if not isinstance(context, dict):
        return {}
    cand = context.get("candidate_record", {}) or {}
    return {
        "run_id": str(context.get("run_id", "") or ""),
        "session_id": str(context.get("session_id", "") or ""),
        "cycle_id": str(context.get("cycle_id", "") or ""),
        "fact_id": str(context.get("fact_id", "") or ""),
        "fact_hash": str(context.get("fact_hash", "") or ""),
        "final30_lock_id": str(context.get("final30_lock_id", "") or ""),
        "candidate_id": str(context.get("candidate_id", "") or cand.get("candidate_id", "") or ""),
        "symbol": str(context.get("symbol", "") or cand.get("symbol", "") or ""),
        "strategy_id": str(context.get("strategy_id", "") or str(context.get("strategy", "") or "") or cand.get("strategy", "") or cand.get("strategy_id", "") or ""),
        "direction": str(context.get("direction", "") or cand.get("direction", "") or ""),
    }


def _extract_safety(context: dict[str, Any] | None) -> dict[str, Any]:
    if not isinstance(context, dict):
        return {}
    return {
        "trading_mode": context.get("trading_mode"),
        "LIVE_NOT_ALLOWED": context.get("LIVE_NOT_ALLOWED"),
        "live_order_enabled": context.get("live_order_enabled"),
        "allow_live_trading": context.get("allow_live_trading"),
        "real_broker_order_path_called": context.get("real_broker_order_path_called"),
        "credentials_printed": context.get("credentials_printed"),
    }


def resolve_runtime_gate_policy(
    policy_mode: RuntimeGatePolicyMode,
    context: dict[str, Any] | None = None,
    *,
    fixture_mode: bool = False,
    test_authorized_required: bool = False,
    dry_run: bool = True,
    custom_gate_kwargs: dict[str, Any] | None = None,
) -> RuntimeGatePolicyDecision:
    if policy_mode == RuntimeGatePolicyMode.DISABLED:
        return RuntimeGatePolicyDecision.disabled_default()

    if not isinstance(context, dict):
        return RuntimeGatePolicyDecision(
            mode=policy_mode.value,
            effective_bridge_gate_mode="DISABLED",
            should_supply_gate_config=False,
            allowed_to_wire=policy_mode == RuntimeGatePolicyMode.SHADOW_VALIDATE,
            status=CP6_STATUS_BLOCKED,
            reason_codes=["no context provided"],
            blockers=["missing_context"],
        )

    dec = RuntimeGatePolicyDecision(
        mode=policy_mode.value,
        dry_run=dry_run,
        fixture_mode=fixture_mode,
        test_authorized_required=test_authorized_required,
    )

    cand = context.get("candidate_record", {})
    ids = _extract_context_ids(context)
    dec.candidate_id = ids.get("candidate_id", "")
    dec.symbol = ids.get("symbol", "")
    dec.fact_id = ids.get("fact_id", "")
    dec.fact_hash = ids.get("fact_hash", "")
    dec.final30_lock_id = ids.get("final30_lock_id", "")

    verdict_envelope: dict[str, Any] | None = context.get("verdict_envelope")
    fact_packet: dict[str, Any] | None = context.get("fact_packet")
    final30_symbols: list[str] | None = context.get("final30_symbols")

    if policy_mode in (RuntimeGatePolicyMode.SHADOW_VALIDATE, RuntimeGatePolicyMode.REQUIRED_TEST_ONLY):
        _check_non_disabled_completeness(dec, context, verdict_envelope, fact_packet, final30_symbols)
        if dec.blockers:
            dec.effective_bridge_gate_mode = "DISABLED" if policy_mode == RuntimeGatePolicyMode.REQUIRED_TEST_ONLY else policy_mode.value
            dec.should_supply_gate_config = False
            dec.allowed_to_wire = policy_mode == RuntimeGatePolicyMode.SHADOW_VALIDATE
            dec.status = CP6_STATUS_BLOCKED
            return dec

    if policy_mode == RuntimeGatePolicyMode.REQUIRED_TEST_ONLY:
        dec.effective_bridge_gate_mode = "REQUIRED"
        if fixture_mode is not True or test_authorized_required is not True or dry_run is not True:
            dec.reason_codes.append("REQUIRED_TEST_ONLY requires fixture_mode, explicit test authorization, and dry_run")
            dec.blockers.append("required_test_only_not_authorized")
            dec.should_supply_gate_config = False
            dec.allowed_to_wire = False
            dec.status = CP6_STATUS_BLOCKED
            return dec

        fact_hash_recomputed = _verify_fact_hash(fact_packet)
        if not fact_hash_recomputed or fact_hash_recomputed != dec.fact_hash:
            dec.reason_codes.append("fact_hash missing/unverifiable or does not match context")
            dec.blockers.append("fact_hash_mismatch")
            dec.should_supply_gate_config = False
            dec.allowed_to_wire = False
            dec.status = CP6_STATUS_BLOCKED
            return dec

        live_safety = _check_safety_flags(
            _extract_safety(context),
            dec.reason_codes, dec.blockers, dec.warnings,
        )
        if not live_safety:
            dec.effective_bridge_gate_mode = "DISABLED"
            dec.should_supply_gate_config = False
            dec.allowed_to_wire = False
            dec.status = CP6_STATUS_BLOCKED
            return dec

        runtime_safety = _extract_safety(context)

        gate_kwargs = dict(custom_gate_kwargs or {})
        ledger_path = gate_kwargs.pop("ledger_path", context.get("nonce_ledger_path"))

        bridge_candidate = _build_bridge_candidate_for_context(
            cand, fact_packet or {}, runtime_safety,
            gate_kwargs.pop("execution_quantity", None),
        )

        try:
            dec.gate_config = PaperclipBridgeGateConfig(
                mode=GateMode.REQUIRED,
                verdict_envelope=verdict_envelope,
                fact_packet=fact_packet,
                final30_symbols=final30_symbols,
                ledger_path=Path(ledger_path) if ledger_path else None,
            )
            gate_result = check_bridge_gate(
                bridge_candidate,
                dec.gate_config,
                execution_quantity=bridge_candidate.get("quantity"),
                runtime_safety=runtime_safety,
            )
        except Exception:
            dec.reason_codes.append("test-required gate validation raised an exception")
            dec.blockers.append("gate_validation_exception")
            dec.gate_config = None
            dec.should_supply_gate_config = False
            dec.allowed_to_wire = False
            dec.status = CP6_STATUS_BLOCKED
            return dec
        dec.gate_validation_status = gate_result.gate_status
        dec.gate_validation_allowed = gate_result.allowed
        dec.nonce_consumed = gate_result.nonce_consumed
        if not gate_result.should_continue:
            dec.reason_codes.extend(gate_result.reason_codes)
            dec.blockers.extend(gate_result.blockers)
            dec.gate_config = None
            dec.should_supply_gate_config = False
            dec.allowed_to_wire = False
            dec.status = CP6_STATUS_BLOCKED
            return dec
        dec.should_supply_gate_config = True
        dec.allowed_to_wire = True
        dec.status = CP6_STATUS_RESOLVED_TEST_REQUIRED

    else:
        live_safety = _check_safety_flags(
            _extract_safety(context),
            dec.reason_codes, dec.blockers, dec.warnings,
        )
        if not live_safety:
            dec.effective_bridge_gate_mode = "DISABLED"
            dec.should_supply_gate_config = False
            dec.allowed_to_wire = True
            dec.status = CP6_STATUS_BLOCKED
            return dec

        runtime_safety = _extract_safety(context)

        gate_kwargs = dict(custom_gate_kwargs or {})
        ledger_path = gate_kwargs.pop("ledger_path", context.get("nonce_ledger_path"))

        bridge_candidate = _build_bridge_candidate_for_context(
            cand, fact_packet or {}, runtime_safety,
            gate_kwargs.pop("execution_quantity", None),
        )
        try:
            dec.gate_config = PaperclipBridgeGateConfig(
                mode=GateMode.SHADOW_VALIDATE,
                verdict_envelope=verdict_envelope,
                fact_packet=fact_packet,
                final30_symbols=final30_symbols,
                ledger_path=Path(ledger_path) if ledger_path else None,
            )
            gate_result = check_bridge_gate(
                bridge_candidate,
                dec.gate_config,
                execution_quantity=bridge_candidate.get("quantity"),
                runtime_safety=runtime_safety,
            )
        except Exception:
            dec.gate_config = None
            dec.should_supply_gate_config = False
            dec.allowed_to_wire = True
            dec.status = CP6_STATUS_BLOCKED
            dec.reason_codes.append("shadow gate validation raised an exception")
            dec.blockers.append("gate_validation_exception")
            return dec
        dec.gate_validation_status = gate_result.gate_status
        dec.gate_validation_allowed = gate_result.allowed
        dec.nonce_consumed = gate_result.nonce_consumed
        if not gate_result.allowed:
            dec.reason_codes.extend(gate_result.reason_codes)
            dec.blockers.extend(gate_result.blockers)
            dec.warnings.append("SHADOW_VALIDATE would block; runtime wiring remains non-blocking")
        dec.should_supply_gate_config = True
        dec.allowed_to_wire = True
        dec.effective_bridge_gate_mode = "SHADOW_VALIDATE"
        dec.status = CP6_STATUS_RESOLVED_SHADOW

    dec.runtime_authority_enabled = False
    dec.production_required_enabled = False
    if dec.gate_config is not None:
        dec.nonce_ledger_path = str(dec.gate_config.ledger_path) if dec.gate_config.ledger_path else ""
    return dec


def _check_non_disabled_completeness(
    dec: RuntimeGatePolicyDecision,
    context: dict[str, Any],
    verdict_envelope: dict[str, Any] | None,
    fact_packet: dict[str, Any] | None,
    final30_symbols: list[str] | None,
) -> None:
    if verdict_envelope is None:
        dec.reason_codes.append("no verdict envelope in context")
        dec.blockers.append("missing_verdict_envelope")
    elif not isinstance(verdict_envelope, dict):
        dec.reason_codes.append("verdict envelope is not a dict")
        dec.blockers.append("invalid_verdict_envelope_type")
    elif not verdict_envelope:
        dec.reason_codes.append("verdict envelope is empty")
        dec.blockers.append("missing_verdict_envelope")

    if fact_packet is None:
        dec.reason_codes.append("no fact packet in context")
        dec.blockers.append("missing_fact_packet")
    elif not isinstance(fact_packet, dict):
        dec.reason_codes.append("fact packet is not a dict")
        dec.blockers.append("invalid_fact_packet_type")
    elif not fact_packet:
        dec.reason_codes.append("fact packet is empty")
        dec.blockers.append("missing_fact_packet")

    if final30_symbols is None:
        dec.reason_codes.append("no final30_symbols in context")
        dec.blockers.append("missing_final30_symbols")
    elif not isinstance(final30_symbols, list):
        dec.reason_codes.append("final30_symbols is not a list")
        dec.blockers.append("invalid_final30_symbols_type")
    elif not final30_symbols:
        dec.reason_codes.append("final30_symbols is empty")
        dec.blockers.append("missing_final30_symbols")

    candidate = context.get("candidate_record")
    if not isinstance(candidate, dict) or not candidate:
        dec.reason_codes.append("candidate_record is missing or invalid")
        dec.blockers.append("missing_candidate")
    else:
        for field in (
            "candidate_id", "symbol", "direction", "quantity",
            "stop_loss", "target",
        ):
            if candidate.get(field) in (None, ""):
                dec.reason_codes.append(f"candidate_record missing {field}")
                dec.blockers.append(f"missing_candidate_{field}")
        if not (candidate.get("strategy") or candidate.get("strategy_id")):
            dec.reason_codes.append("candidate_record missing strategy")
            dec.blockers.append("missing_candidate_strategy")
        if candidate.get("entry_price") in (None, "") and candidate.get("entry_price_reference") in (None, ""):
            dec.reason_codes.append("candidate_record missing entry price")
            dec.blockers.append("missing_candidate_entry_price")

    for field in ("run_id", "session_id", "cycle_id", "fact_id", "fact_hash", "final30_lock_id"):
        if context.get(field) in (None, ""):
            dec.reason_codes.append(f"context missing {field}")
            dec.blockers.append(f"missing_{field}")

    _check_candidate_binding_errors(dec, context, verdict_envelope)
    _check_fact_binding_errors(dec, context, fact_packet)
    _check_final30_binding_errors(dec, context, fact_packet, final30_symbols, verdict_envelope)


def _check_candidate_binding_errors(
    dec: RuntimeGatePolicyDecision,
    context: dict[str, Any],
    verdict_envelope: dict[str, Any] | None,
) -> None:
    if verdict_envelope is None or not isinstance(verdict_envelope, dict):
        return
    cand = context.get("candidate_record", {})
    if not isinstance(cand, dict):
        return
    candidate_id = str(cand.get("candidate_id", "") or "")
    verdict_cid = str(verdict_envelope.get("candidate_id", "") or "")
    if candidate_id and verdict_cid and candidate_id != verdict_cid:
        dec.reason_codes.append(f"candidate_id mismatch: context={candidate_id}, verdict={verdict_cid}")
        dec.blockers.append("candidate_id_mismatch")

    symbol = str(cand.get("symbol", "") or "")
    verdict_symbol = str(verdict_envelope.get("symbol", "") or "")
    if symbol and verdict_symbol and symbol != verdict_symbol:
        dec.reason_codes.append(f"symbol mismatch: context={symbol}, verdict={verdict_symbol}")
        dec.blockers.append("symbol_mismatch")

    strategy = str(cand.get("strategy", "") or cand.get("strategy_id", "") or "")
    verdict_strategy = str(verdict_envelope.get("strategy_id", "") or "")
    if strategy and verdict_strategy and strategy != verdict_strategy:
        dec.reason_codes.append(f"strategy_id mismatch: context={strategy}, verdict={verdict_strategy}")
        dec.blockers.append("strategy_id_mismatch")

    direction = str(cand.get("direction", "") or "").upper()
    verdict_direction = str(verdict_envelope.get("direction", "") or "").upper()
    if direction and verdict_direction and direction != verdict_direction:
        dec.reason_codes.append(f"direction mismatch: context={direction}, verdict={verdict_direction}")
        dec.blockers.append("direction_mismatch")


def _check_fact_binding_errors(
    dec: RuntimeGatePolicyDecision,
    context: dict[str, Any],
    fact_packet: dict[str, Any] | None,
) -> None:
    if fact_packet is None or not isinstance(fact_packet, dict):
        return
    fp_fact_id = str(fact_packet.get("fact_id", "") or "")
    ctx_fact_id = str(context.get("fact_id", "") or "")
    if ctx_fact_id and fp_fact_id and ctx_fact_id != fp_fact_id:
        dec.reason_codes.append(f"fact_id mismatch: context={ctx_fact_id}, fact_packet={fp_fact_id}")
        dec.blockers.append("fact_id_mismatch")

    fp_fact_hash = str(fact_packet.get("fact_hash", "") or "")
    ctx_fact_hash = str(context.get("fact_hash", "") or "")
    if ctx_fact_hash and fp_fact_hash and ctx_fact_hash != fp_fact_hash:
        dec.reason_codes.append(f"fact_hash mismatch: context={ctx_fact_hash}, fact_packet={fp_fact_hash}")
        dec.blockers.append("fact_hash_mismatch")

    recomputed = _verify_fact_hash(fact_packet)
    if not recomputed or not fp_fact_hash or recomputed != fp_fact_hash:
        dec.reason_codes.append("fact_packet fact_hash is missing, unverifiable, or invalid")
        dec.blockers.append("fact_packet_hash_invalid")

    for scope_field in ("run_id", "session_id", "cycle_id"):
        fp_val = str(fact_packet.get(scope_field, "") or "")
        ctx_val = str(context.get(scope_field, "") or "")
        if ctx_val and fp_val and ctx_val != fp_val:
            dec.reason_codes.append(f"{scope_field} mismatch")
            dec.blockers.append(f"{scope_field}_mismatch")

    fp_f30_lock = str(fact_packet.get("final30_lock_id", "") or "")
    ctx_f30_lock = str(context.get("final30_lock_id", "") or "")
    if ctx_f30_lock and fp_f30_lock and ctx_f30_lock != fp_f30_lock:
        dec.reason_codes.append("final30_lock_id mismatch between context and fact_packet")
        dec.blockers.append("final30_lock_id_mismatch")


def _check_final30_binding_errors(
    dec: RuntimeGatePolicyDecision,
    context: dict[str, Any],
    fact_packet: dict[str, Any] | None,
    final30_symbols: list[str] | None,
    verdict_envelope: dict[str, Any] | None,
) -> None:
    if not isinstance(final30_symbols, list):
        return
    packet_f30 = fact_packet.get("final30_symbols") if isinstance(fact_packet, dict) else None
    if isinstance(packet_f30, list) and packet_f30 != final30_symbols:
        dec.reason_codes.append("final30_symbols mismatch between context and passed list")
        dec.blockers.append("final30_symbols_mismatch")

    candidate = context.get("candidate_record")
    symbol = str(candidate.get("symbol", "") or "") if isinstance(candidate, dict) else ""
    if symbol and symbol not in final30_symbols:
        dec.reason_codes.append(f"candidate symbol {symbol} is not in Final30: {final30_symbols}")
        dec.blockers.append("symbol_not_in_final30")


def _build_bridge_candidate_for_context(
    candidate_record: dict[str, Any],
    fact_packet: dict[str, Any],
    runtime_safety: dict[str, Any],
    execution_quantity: Any | None = None,
) -> dict[str, Any]:
    raw_direction = str(candidate_record.get("direction", "") or candidate_record.get("side", ""))
    direction = "BUY" if raw_direction.upper() in ("BUY", "BUY_LONG", "LONG") else "SELL" if raw_direction.upper() in ("SELL", "SELL_SHORT", "SHORT") else raw_direction
    return {
        "candidate_id": candidate_record.get("candidate_id"),
        "symbol": candidate_record.get("symbol"),
        "strategy": candidate_record.get("strategy") or candidate_record.get("strategy_id"),
        "direction": direction,
        "entry_price": candidate_record.get("entry_price") or candidate_record.get("entry_price_reference"),
        "quantity": execution_quantity if execution_quantity is not None else candidate_record.get("quantity"),
        "stop_loss": candidate_record.get("stop_loss"),
        "target": candidate_record.get("target"),
        "run_id": fact_packet.get("run_id"),
        "session_id": fact_packet.get("session_id"),
        "cycle_id": fact_packet.get("cycle_id"),
        "fact_id": fact_packet.get("fact_id"),
        "fact_hash": fact_packet.get("fact_hash"),
        "final30_lock_id": fact_packet.get("final30_lock_id"),
        "trading_mode": runtime_safety.get("trading_mode"),
        "LIVE_NOT_ALLOWED": runtime_safety.get("LIVE_NOT_ALLOWED"),
        "live_order_enabled": runtime_safety.get("live_order_enabled"),
        "allow_live_trading": runtime_safety.get("allow_live_trading"),
        "real_broker_order_path_called": runtime_safety.get("real_broker_order_path_called"),
        "credentials_printed": runtime_safety.get("credentials_printed"),
    }
