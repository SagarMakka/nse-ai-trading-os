from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.paperclip_entry_gate import (
    GateMode,
    DEFAULT_GATE_MODE,
    check_entry_gate,
    GateDecision,
)
from app.paperclip_signature import PaperclipSignatureVerifier
from app.paperclip_nonce_ledger import NonceLedger


@dataclass
class PaperclipBridgeGateConfig:
    mode: GateMode = DEFAULT_GATE_MODE
    verdict_envelope: dict[str, Any] | None = None
    fact_packet: dict[str, Any] | None = None
    final30_symbols: list[str] | None = None
    consume_required_nonce: bool = True
    ledger_path: Path | None = None

    def is_active(self) -> bool:
        return self.mode != GateMode.DISABLED

    def has_verdict(self) -> bool:
        return isinstance(self.verdict_envelope, dict) and bool(self.verdict_envelope)


@dataclass
class PaperclipBridgeGateResult:
    should_continue: bool = True
    gate_mode: str = "DISABLED"
    gate_status: str = ""
    allowed: bool = True
    reason_codes: list[str] = field(default_factory=list)
    blockers: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    verdict_id: str = ""
    candidate_id: str = ""
    symbol: str = ""
    nonce_consumed: bool = False
    action_effect: str = ""
    runtime_authority_enabled: bool = False

    @classmethod
    def disabled_result(cls) -> PaperclipBridgeGateResult:
        return cls(
            should_continue=True,
            gate_mode="DISABLED",
            gate_status="DISABLED_ALLOWED",
            allowed=True,
        )

    @classmethod
    def from_gate_decision(cls, decision: GateDecision) -> PaperclipBridgeGateResult:
        return cls(
            should_continue=decision.allowed,
            gate_mode=decision.mode,
            gate_status=decision.status,
            allowed=decision.allowed,
            reason_codes=list(decision.reason_codes),
            blockers=list(decision.blockers),
            warnings=list(decision.warnings),
            verdict_id=decision.verdict_id,
            candidate_id=decision.candidate_id,
            symbol=decision.symbol,
            nonce_consumed=decision.consumed_nonce,
            action_effect=decision.action_effect,
        )


def _candidate_to_bridge_format(
    item: dict[str, Any],
    fact_packet: dict[str, Any],
    runtime_safety: dict[str, Any],
    execution_quantity: Any | None = None,
) -> dict[str, Any]:
    raw_direction = str(item.get("direction", "") or item.get("side", ""))
    direction = "BUY" if raw_direction.upper() in ("BUY", "BUY_LONG", "LONG") else "SELL" if raw_direction.upper() in ("SELL", "SELL_SHORT", "SHORT") else raw_direction

    return {
        "candidate_id": item.get("candidate_id"),
        "symbol": item.get("symbol"),
        "strategy_id": item.get("strategy"),
        "direction": direction,
        "entry_price_reference": item.get("entry_price"),
        "quantity": execution_quantity if execution_quantity is not None else item.get("quantity"),
        "stop_loss": item.get("stop_loss"),
        "target": item.get("target"),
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


def check_bridge_gate(
    candidate: dict[str, Any],
    gate_config: PaperclipBridgeGateConfig,
    verifier: PaperclipSignatureVerifier | None = None,
    *,
    execution_quantity: Any | None = None,
    runtime_safety: dict[str, Any] | None = None,
) -> PaperclipBridgeGateResult:
    if not gate_config.is_active():
        return PaperclipBridgeGateResult.disabled_result()

    if gate_config.mode in (GateMode.SHADOW_VALIDATE, GateMode.REQUIRED):
        if not gate_config.has_verdict():
            result = PaperclipBridgeGateResult(
                should_continue=gate_config.mode == GateMode.SHADOW_VALIDATE,
                gate_mode=gate_config.mode.value,
                gate_status="REQUIRED_BLOCKED" if gate_config.mode == GateMode.REQUIRED else "",
                allowed=False,
                reason_codes=["no verdict envelope provided"],
                blockers=["missing_verdict_envelope"],
            )
            if gate_config.mode == GateMode.SHADOW_VALIDATE:
                result.gate_status = "SHADOW_WOULD_BLOCK"
                result.should_continue = True
            return result

        if not isinstance(gate_config.fact_packet, dict):
            result = PaperclipBridgeGateResult(
                should_continue=gate_config.mode == GateMode.SHADOW_VALIDATE,
                gate_mode=gate_config.mode.value,
                allowed=False,
                reason_codes=["no fact packet provided for gate validation"],
                blockers=["missing_fact_packet"],
            )
            if gate_config.mode == GateMode.SHADOW_VALIDATE:
                result.gate_status = "SHADOW_WOULD_BLOCK"
                result.should_continue = True
            return result

    if gate_config.mode == GateMode.REQUIRED and gate_config.consume_required_nonce is not True:
        return PaperclipBridgeGateResult(
            should_continue=False,
            gate_mode=GateMode.REQUIRED.value,
            gate_status="REQUIRED_BLOCKED",
            allowed=False,
            reason_codes=["REQUIRED mode must consume its accepted nonce"],
            blockers=["required_nonce_consumption_disabled"],
        )

    envelope = gate_config.verdict_envelope or {}
    safety = runtime_safety if isinstance(runtime_safety, dict) else {}
    bridge_candidate = _candidate_to_bridge_format(
        candidate,
        gate_config.fact_packet or {},
        safety,
        execution_quantity,
    )

    ledger: NonceLedger | None = None
    if gate_config.ledger_path is not None:
        ledger = NonceLedger(ledger_path=gate_config.ledger_path)

    final30 = gate_config.final30_symbols if isinstance(gate_config.final30_symbols, list) else []

    try:
        decision = check_entry_gate(
            envelope=gate_config.verdict_envelope,
            fact_packet=gate_config.fact_packet,
            candidate=bridge_candidate,
            final30_symbols=final30,
            mode=gate_config.mode,
            verifier=verifier,
            ledger=ledger,
        )
    except Exception:
        return PaperclipBridgeGateResult(
            should_continue=gate_config.mode == GateMode.SHADOW_VALIDATE,
            gate_mode=gate_config.mode.value,
            gate_status="SHADOW_WOULD_BLOCK" if gate_config.mode == GateMode.SHADOW_VALIDATE else "REQUIRED_BLOCKED",
            allowed=False,
            reason_codes=["entry gate validation raised an exception"],
            blockers=["gate_validation_exception"],
        )

    result = PaperclipBridgeGateResult.from_gate_decision(decision)

    if gate_config.mode == GateMode.SHADOW_VALIDATE:
        result.should_continue = True

    return result
