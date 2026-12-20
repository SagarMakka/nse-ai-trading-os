from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Callable

from app.paperclip_shadow_evaluation import (
    normalize_shadow_event,
    ShadowEvaluationEvent,
    ShadowEvaluationMetrics,
)
from app.paperclip_promotion_governance import (
    evaluate_promotion_readiness,
    PromotionGovernanceDecision,
    DEFAULT_MIN_REQUIRED_EVENTS,
)

CP9_OBSERVATION_VERSION = "cp9-v1"

OBSERVATION_STATUS_DISABLED_NOOP = "DISABLED_NOOP"
OBSERVATION_STATUS_OBSERVED = "OBSERVED"
OBSERVATION_STATUS_OBSERVED_WITH_WARNINGS = "OBSERVED_WITH_WARNINGS"
OBSERVATION_STATUS_INVALID = "INVALID_OBSERVATION"
OBSERVATION_STATUS_SAFETY_VIOLATION = "SAFETY_VIOLATION_OBSERVED"


class ObservationMode(Enum):
    DISABLED = "DISABLED"
    SHADOW_OBSERVE = "SHADOW_OBSERVE"


DEFAULT_OBSERVATION_MODE = ObservationMode.DISABLED


@dataclass
class PaperclipRuntimeObservationSettings:
    enabled: bool = False
    mode: str = "DISABLED"
    source: str = "dry_run"
    dry_run: bool = True
    write_artifacts: bool = True
    runtime_authority_enabled: bool = False
    production_required_enabled: bool = False
    blocking_enabled: bool = False
    required_mode_enabled: bool = False
    enforcement_enabled: bool = False
    automatic_promotion_enabled: bool = False
    paperclip_can_execute_orders: bool = False
    paperclip_can_execute_exits: bool = False
    paperclip_can_execute_halts: bool = False
    order_execution_changed: bool = False
    exit_execution_changed: bool = False
    halt_execution_changed: bool = False

    def is_active(self) -> bool:
        return self.enabled and self.mode == "SHADOW_OBSERVE"

    def is_disabled(self) -> bool:
        return not self.enabled or self.mode == "DISABLED"

    def validate(self) -> list[str]:
        errors: list[str] = []
        if self.runtime_authority_enabled:
            errors.append("runtime_authority_enabled must be False in CP9")
        if self.production_required_enabled:
            errors.append("production_required_enabled must be False in CP9")
        if self.blocking_enabled:
            errors.append("blocking_enabled must be False in CP9")
        if self.required_mode_enabled:
            errors.append("required_mode_enabled must be False in CP9")
        if self.enforcement_enabled:
            errors.append("enforcement_enabled must be False in CP9")
        if self.automatic_promotion_enabled:
            errors.append("automatic_promotion_enabled must be False in CP9")
        for flag in (
            "paperclip_can_execute_orders", "paperclip_can_execute_exits",
            "paperclip_can_execute_halts", "order_execution_changed",
            "exit_execution_changed", "halt_execution_changed",
        ):
            if getattr(self, flag):
                errors.append(f"{flag} must be False in CP9")
        if self.mode not in ("DISABLED", "SHADOW_OBSERVE"):
            errors.append(f"mode must be DISABLED or SHADOW_OBSERVE, got {self.mode!r}")
        return errors


@dataclass
class RuntimeObservationInput:
    observation_id: str = ""
    timestamp: str = ""
    run_id: str = ""
    session_id: str = ""
    cycle_id: str = ""
    candidate_id: str = ""
    symbol: str = ""
    strategy_id: str = ""
    direction: str = ""
    entry_price: float = 0.0
    quantity: int = 0
    stop_loss: float = 0.0
    target: float = 0.0
    final30_lock_id: str = ""
    final30_symbols: list[str] = field(default_factory=list)
    fact_packet: dict[str, Any] | None = None
    shadow_wiring_decision: dict[str, Any] | None = None
    evaluation_report: dict[str, Any] | None = None
    governance_decision: dict[str, Any] | None = None
    broker_path_reached: bool = False
    order_executed: bool = False
    exit_executed: bool = False
    halt_executed: bool = False
    notes: str = ""

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> RuntimeObservationInput:
        fp = raw.get("fact_packet") or {}
        return cls(
            observation_id=str(raw.get("observation_id", raw.get("event_id", "")) or ""),
            timestamp=str(raw.get("timestamp", raw.get("ts", "")) or ""),
            run_id=str(raw.get("run_id", fp.get("run_id", "")) or ""),
            session_id=str(raw.get("session_id", fp.get("session_id", "")) or ""),
            cycle_id=str(raw.get("cycle_id", fp.get("cycle_id", "")) or ""),
            candidate_id=str(raw.get("candidate_id", raw.get("candidate_record", {}).get("candidate_id", "")) or ""),
            symbol=str(raw.get("symbol", raw.get("candidate_record", {}).get("symbol", "")) or ""),
            strategy_id=str(raw.get("strategy_id", raw.get("candidate_record", {}).get("strategy", "")) or ""),
            direction=str(raw.get("direction", raw.get("candidate_record", {}).get("direction", "")) or ""),
            entry_price=float(raw.get("entry_price", raw.get("candidate_record", {}).get("entry_price", 0.0)) or 0.0),
            quantity=int(raw.get("quantity", raw.get("candidate_record", {}).get("quantity", 0)) or 0),
            stop_loss=float(raw.get("stop_loss", raw.get("candidate_record", {}).get("stop_loss", 0.0)) or 0.0),
            target=float(raw.get("target", raw.get("candidate_record", {}).get("target", 0.0)) or 0.0),
            final30_lock_id=str(raw.get("final30_lock_id", fp.get("final30_lock_id", "")) or ""),
            final30_symbols=list(raw.get("final30_symbols", fp.get("final30_symbols", [])) or []),
            fact_packet=fp or None,
            shadow_wiring_decision=raw.get("shadow_wiring_decision") or raw.get("shadow_decision"),
            evaluation_report=raw.get("evaluation_report"),
            governance_decision=raw.get("governance_decision"),
            broker_path_reached=bool(raw.get("broker_path_reached", False)),
            order_executed=bool(raw.get("order_executed", False)),
            exit_executed=bool(raw.get("exit_executed", False)),
            halt_executed=bool(raw.get("halt_executed", False)),
            notes=str(raw.get("notes", raw.get("note", "")) or ""),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "observation_id": self.observation_id,
            "timestamp": self.timestamp,
            "run_id": self.run_id,
            "session_id": self.session_id,
            "cycle_id": self.cycle_id,
            "candidate_id": self.candidate_id,
            "symbol": self.symbol,
            "strategy_id": self.strategy_id,
            "direction": self.direction,
            "entry_price": self.entry_price,
            "quantity": self.quantity,
            "stop_loss": self.stop_loss,
            "target": self.target,
            "final30_lock_id": self.final30_lock_id,
            "final30_symbols": list(self.final30_symbols),
            "fact_packet": self.fact_packet,
            "shadow_wiring_decision": self.shadow_wiring_decision,
            "evaluation_report": self.evaluation_report,
            "governance_decision": self.governance_decision,
            "broker_path_reached": self.broker_path_reached,
            "order_executed": self.order_executed,
            "exit_executed": self.exit_executed,
            "halt_executed": self.halt_executed,
            "notes": self.notes,
        }


@dataclass
class RuntimeObservationDecision:
    observation_id: str = ""
    mode: str = "DISABLED"
    enabled: bool = False
    status: str = OBSERVATION_STATUS_DISABLED_NOOP
    allowed_to_continue: bool = True
    would_block_if_enforced: bool = False
    should_generate_evaluation_event: bool = False
    should_write_artifact: bool = False
    candidate_id: str = ""
    symbol: str = ""
    strategy_id: str = ""
    fact_id: str = ""
    fact_hash: str = ""
    final30_lock_id: str = ""
    reason_codes: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    blockers: list[str] = field(default_factory=list)
    runtime_authority_enabled: bool = False
    production_required_enabled: bool = False
    blocking_enabled: bool = False
    required_mode_enabled: bool = False
    enforcement_enabled: bool = False
    automatic_promotion_enabled: bool = False
    paperclip_can_execute_orders: bool = False
    paperclip_can_execute_exits: bool = False
    paperclip_can_execute_halts: bool = False
    order_execution_changed: bool = False
    exit_execution_changed: bool = False
    halt_execution_changed: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "observation_id": self.observation_id,
            "mode": self.mode,
            "enabled": self.enabled,
            "status": self.status,
            "allowed_to_continue": self.allowed_to_continue,
            "would_block_if_enforced": self.would_block_if_enforced,
            "should_generate_evaluation_event": self.should_generate_evaluation_event,
            "should_write_artifact": self.should_write_artifact,
            "candidate_id": self.candidate_id,
            "symbol": self.symbol,
            "strategy_id": self.strategy_id,
            "fact_id": self.fact_id,
            "fact_hash": self.fact_hash,
            "final30_lock_id": self.final30_lock_id,
            "reason_codes": list(self.reason_codes),
            "warnings": list(self.warnings),
            "blockers": list(self.blockers),
            "runtime_authority_enabled": self.runtime_authority_enabled,
            "production_required_enabled": self.production_required_enabled,
            "blocking_enabled": self.blocking_enabled,
            "required_mode_enabled": self.required_mode_enabled,
            "enforcement_enabled": self.enforcement_enabled,
            "automatic_promotion_enabled": self.automatic_promotion_enabled,
            "paperclip_can_execute_orders": self.paperclip_can_execute_orders,
            "paperclip_can_execute_exits": self.paperclip_can_execute_exits,
            "paperclip_can_execute_halts": self.paperclip_can_execute_halts,
            "order_execution_changed": self.order_execution_changed,
            "exit_execution_changed": self.exit_execution_changed,
            "halt_execution_changed": self.halt_execution_changed,
        }


def observe_runtime_candidate(
    candidate: dict[str, Any] | None = None,
    context: dict[str, Any] | None = None,
    settings: PaperclipRuntimeObservationSettings | None = None,
    shadow_decision: dict[str, Any] | None = None,
    evaluation_report: dict[str, Any] | None = None,
    governance_decision: dict[str, Any] | None = None,
) -> RuntimeObservationDecision:
    if settings is None:
        settings = PaperclipRuntimeObservationSettings()

    dec = RuntimeObservationDecision(
        mode=settings.mode,
        enabled=settings.enabled,
        allowed_to_continue=True,
        runtime_authority_enabled=False,
        production_required_enabled=False,
        blocking_enabled=False,
        required_mode_enabled=False,
        enforcement_enabled=False,
        automatic_promotion_enabled=False,
        paperclip_can_execute_orders=False,
        paperclip_can_execute_exits=False,
        paperclip_can_execute_halts=False,
        order_execution_changed=False,
        exit_execution_changed=False,
        halt_execution_changed=False,
    )

    if not settings.enabled or settings.mode == "DISABLED":
        dec.status = OBSERVATION_STATUS_DISABLED_NOOP
        return dec

    settings_errors = settings.validate()
    if settings_errors:
        dec.reason_codes.extend(settings_errors)
        dec.blockers.extend(settings_errors)
        dec.status = OBSERVATION_STATUS_INVALID
        dec.should_write_artifact = False
        return dec

    dec.should_write_artifact = settings.write_artifacts

    cand_rec = (candidate or context or {}).get("candidate_record", candidate or context or {})
    if isinstance(cand_rec, dict):
        dec.candidate_id = str(cand_rec.get("candidate_id", "") or "")
        dec.symbol = str(cand_rec.get("symbol", cand_rec.get("trading_symbol", "")) or "")
        dec.strategy_id = str(cand_rec.get("strategy", cand_rec.get("strategy_id", "")) or "")
        dec.fact_id = str((context or {}).get("fact_id", ""))
        dec.fact_hash = str((context or {}).get("fact_hash", ""))
        dec.final30_lock_id = str((context or {}).get("final30_lock_id", ""))

    if not dec.observation_id:
        dec.observation_id = f"OBS-{dec.candidate_id or 'unknown'}-{datetime.now(timezone.utc).strftime('%H%M%S')}"

    violations_found = False

    unsafe_flags = [
        (bool((context or {}).get("runtime_authority_enabled")), "runtime_authority_enabled detected in observation context"),
        (bool((context or {}).get("production_required_enabled")), "production_required_enabled detected in observation context"),
        (bool((context or {}).get("blocking_enabled")), "blocking_enabled detected in observation context"),
        (bool((context or {}).get("required_mode_enabled")), "required_mode_enabled detected in observation context"),
        (bool((context or {}).get("enforcement_enabled")), "enforcement_enabled detected in observation context"),
        (bool((context or {}).get("automatic_promotion_enabled")), "automatic_promotion_enabled detected in observation context"),
        (bool((context or {}).get("paperclip_can_execute_orders")), "paperclip_can_execute_orders detected in observation context"),
        (bool((context or {}).get("paperclip_can_execute_exits")), "paperclip_can_execute_exits detected in observation context"),
        (bool((context or {}).get("paperclip_can_execute_halts")), "paperclip_can_execute_halts detected in observation context"),
        (bool((context or {}).get("order_execution_changed")), "order_execution_changed detected in observation context"),
        (bool((context or {}).get("exit_execution_changed")), "exit_execution_changed detected in observation context"),
        (bool((context or {}).get("halt_execution_changed")), "halt_execution_changed detected in observation context"),
        (bool(shadow_decision and shadow_decision.get("runtime_authority_enabled")), "shadow decision runtime_authority_enabled"),
        (bool(shadow_decision and shadow_decision.get("production_required_enabled")), "shadow decision production_required_enabled"),
        (bool(shadow_decision and shadow_decision.get("blocking_enabled")), "shadow decision blocking_enabled"),
        (bool(shadow_decision and shadow_decision.get("required_mode_enabled")), "shadow decision required_mode_enabled"),
        (bool(shadow_decision and shadow_decision.get("enforcement_enabled")), "shadow decision enforcement_enabled"),
        (bool(shadow_decision and shadow_decision.get("automatic_promotion_enabled")), "shadow decision automatic_promotion_enabled"),
        (bool(shadow_decision and shadow_decision.get("paperclip_can_execute_orders")), "shadow decision paperclip_can_execute_orders"),
        (bool(shadow_decision and shadow_decision.get("paperclip_can_execute_exits")), "shadow decision paperclip_can_execute_exits"),
        (bool(shadow_decision and shadow_decision.get("paperclip_can_execute_halts")), "shadow decision paperclip_can_execute_halts"),
        (bool((context or {}).get("broker_path_reached") or (cand_rec.get("broker_path_reached", False) if isinstance(cand_rec, dict) else False)), "broker path reached in observation"),
        (bool((context or {}).get("order_executed") or (cand_rec.get("order_executed", False) if isinstance(cand_rec, dict) else False)), "order executed in observation"),
        (bool((context or {}).get("exit_executed") or (cand_rec.get("exit_executed", False) if isinstance(cand_rec, dict) else False)), "exit executed in observation"),
        (bool((context or {}).get("halt_executed") or (cand_rec.get("halt_executed", False) if isinstance(cand_rec, dict) else False)), "halt executed in observation"),
        (bool(shadow_decision and any(shadow_decision.get(flag, False) for flag in ("broker_path_reached", "order_executed", "exit_executed", "halt_executed", "order_execution_changed", "exit_execution_changed", "halt_execution_changed"))), "shadow decision reports broker/order execution"),
    ]
    for flag_set, warning in unsafe_flags:
        if flag_set:
            violations_found = True
            dec.warnings.append(warning)

    if shadow_decision:
        swb = shadow_decision.get("would_block", False)
        dec.would_block_if_enforced = dec.would_block_if_enforced or bool(swb)
        if swb:
            dec.warnings.append("shadow wiring would block if enforced")
            dec.warnings.append("observation only — no blocking applied")

    if not dec.candidate_id:
        dec.warnings.append("missing candidate_id in observation")
        dec.blockers.append("missing_candidate_id")
    if not dec.fact_hash:
        dec.warnings.append("missing fact_hash in observation")
        dec.blockers.append("missing_fact_hash")

    if violations_found:
        dec.status = OBSERVATION_STATUS_SAFETY_VIOLATION
        dec.warnings.append("safety/execution indicators observed — recorded for evaluation only")
    elif dec.blockers:
        dec.status = OBSERVATION_STATUS_INVALID
    elif dec.would_block_if_enforced or dec.warnings:
        dec.status = OBSERVATION_STATUS_OBSERVED_WITH_WARNINGS
    else:
        dec.status = OBSERVATION_STATUS_OBSERVED

    dec.should_generate_evaluation_event = dec.status in (
        OBSERVATION_STATUS_OBSERVED,
        OBSERVATION_STATUS_OBSERVED_WITH_WARNINGS,
        OBSERVATION_STATUS_SAFETY_VIOLATION,
    )

    return dec


def build_evaluation_event_from_observation(
    observation_input: RuntimeObservationInput,
    observation_decision: RuntimeObservationDecision,
) -> ShadowEvaluationEvent | None:
    if not observation_decision.should_generate_evaluation_event:
        return None
    raw: dict[str, Any] = {
        "event_id": observation_decision.observation_id,
        "candidate_id": observation_decision.candidate_id,
        "symbol": observation_decision.symbol,
        "strategy_id": observation_decision.strategy_id,
        "fact_hash": observation_decision.fact_hash,
        "final30_lock_id": observation_decision.final30_lock_id,
        "run_id": observation_input.run_id,
        "session_id": observation_input.session_id,
        "cycle_id": observation_input.cycle_id,
        "fact_id": observation_decision.fact_id,
        "direction": observation_input.direction,
        "final30_symbols": list(observation_input.final30_symbols),
        "blockers": list(observation_decision.blockers),
        "warnings": list(observation_decision.warnings),
        "reason_codes": list(observation_decision.reason_codes),
        "broker_path_reached": observation_input.broker_path_reached,
        "order_executed": observation_input.order_executed,
        "exit_executed": observation_input.exit_executed,
        "halt_executed": observation_input.halt_executed,
        "notes": observation_input.notes,
    }
    sd = observation_input.shadow_wiring_decision
    if sd:
        raw["shadow_mode"] = sd.get("mode", "")
        raw["shadow_status"] = sd.get("status", "")
        raw["would_block"] = bool(sd.get("would_block", False))
        raw["allowed_to_continue"] = bool(sd.get("allowed_to_continue", True))
        raw["runtime_authority_enabled"] = bool(sd.get("runtime_authority_enabled", False))
        raw["production_required_enabled"] = bool(sd.get("production_required_enabled", False))
        raw["blocking_enabled"] = bool(sd.get("blocking_enabled", False))
        raw["required_mode_enabled"] = bool(sd.get("required_mode_enabled", False))
        raw["paperclip_can_execute_orders"] = bool(sd.get("paperclip_can_execute_orders", False))
        raw["paperclip_can_execute_exits"] = bool(sd.get("paperclip_can_execute_exits", False))
        raw["paperclip_can_execute_halts"] = bool(sd.get("paperclip_can_execute_halts", False))
        raw["enforcement_enabled"] = bool(sd.get("enforcement_enabled", False))
    if observation_decision.status == OBSERVATION_STATUS_SAFETY_VIOLATION:
        # Fail closed for governance while runtime flow remains observation-only.
        raw["runtime_authority_enabled"] = True
    return normalize_shadow_event(raw)


def build_governance_from_evaluation_events(
    events: list[ShadowEvaluationEvent],
    min_required_events: int = DEFAULT_MIN_REQUIRED_EVENTS,
) -> PromotionGovernanceDecision:
    if not events:
        metrics = ShadowEvaluationMetrics()
        metrics.compute([])
        return evaluate_promotion_readiness(metrics, min_required_events=min_required_events)
    metrics = ShadowEvaluationMetrics()
    metrics.compute(events)
    return evaluate_promotion_readiness(metrics, min_required_events=min_required_events)


def observe_candidate_without_authority(
    candidate: dict[str, Any],
    context: dict[str, Any] | None = None,
    settings: PaperclipRuntimeObservationSettings | None = None,
    shadow_decision: dict[str, Any] | None = None,
    evaluation_report: dict[str, Any] | None = None,
    governance_decision: dict[str, Any] | None = None,
) -> RuntimeObservationDecision:
    return observe_runtime_candidate(
        candidate=candidate,
        context=context,
        settings=settings,
        shadow_decision=shadow_decision,
        evaluation_report=evaluation_report,
        governance_decision=governance_decision,
    )


def call_with_runtime_observation(
    call_fn: Callable[..., Any],
    candidate: dict[str, Any],
    context: dict[str, Any] | None = None,
    settings: PaperclipRuntimeObservationSettings | None = None,
    *args: Any,
    **kwargs: Any,
) -> tuple[Any, RuntimeObservationDecision]:
    if settings is None:
        settings = PaperclipRuntimeObservationSettings()

    try:
        observation_dec = observe_candidate_without_authority(
            candidate=candidate,
            context=context,
            settings=settings,
        )
    except Exception as exc:
        observation_dec = RuntimeObservationDecision(
            mode=settings.mode,
            enabled=settings.enabled,
            status=OBSERVATION_STATUS_INVALID,
            allowed_to_continue=True,
            warnings=[f"observation failed open: {type(exc).__name__}"],
        )
    result = call_fn(candidate, *args, **kwargs)
    return result, observation_dec
