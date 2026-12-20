from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

CP8_EVALUATION_VERSION = "cp8-v1"

EVENT_STATUS_VALID = "VALID"
EVENT_STATUS_INVALID = "INVALID"
EVENT_STATUS_SAFETY_VIOLATION = "SAFETY_VIOLATION"

SEVERITY_NONE = "NONE"
SEVERITY_WARNING = "WARNING"
SEVERITY_BLOCKER = "BLOCKER"

_SENSITIVE_FIELD_PARTS = (
    "signature", "raw_nonce", "capability_nonce", "secret",
    "api_key", "access_token", "private_key", "password",
    "credential", "token", "auth",
)


@dataclass
class ShadowEvaluationEvent:
    event_id: str = ""
    timestamp: str = ""
    run_id: str = ""
    session_id: str = ""
    cycle_id: str = ""
    candidate_id: str = ""
    symbol: str = ""
    strategy_id: str = ""
    direction: str = ""
    fact_id: str = ""
    fact_hash: str = ""
    final30_lock_id: str = ""
    final30_symbols: list[str] = field(default_factory=list)
    shadow_mode: str = ""
    shadow_status: str = ""
    would_block: bool = False
    allowed_to_continue: bool = True
    gate_config_supplied: bool = False
    runtime_authority_enabled: bool = False
    production_required_enabled: bool = False
    blocking_enabled: bool = False
    enforcement_enabled: bool = False
    required_mode_enabled: bool = False
    paperclip_can_execute_orders: bool = False
    paperclip_can_execute_exits: bool = False
    paperclip_can_execute_halts: bool = False
    verdict_id: str = ""
    verdict_status: str = ""
    verdict_action: str = ""
    verdict_action_scope: str = ""
    verdict_action_effect: str = ""
    reason_codes: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    blockers: list[str] = field(default_factory=list)
    broker_path_reached: bool = False
    order_executed: bool = False
    exit_executed: bool = False
    halt_executed: bool = False
    outcome_available: bool = False
    outcome_status: str = ""
    pnl_points: float = 0.0
    max_adverse_excursion: float = 0.0
    max_favorable_excursion: float = 0.0
    notes: str = ""
    event_status: str = EVENT_STATUS_VALID
    evaluation_severity: str = SEVERITY_NONE
    severe_violation: bool = False
    binding_anomaly: bool = False
    final30_mismatch: bool = False
    candidate_mismatch: bool = False
    legacy_agent_anomaly: bool = False
    nonce_replay_anomaly: bool = False
    authority_leak: bool = False
    blocking_leak: bool = False
    execution_leak: bool = False
    stale_fact: bool = False

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> ShadowEvaluationEvent:
        return cls(
            event_id=str(raw.get("event_id", raw.get("verdict_id", "")) or ""),
            timestamp=str(raw.get("timestamp", raw.get("ts", "")) or ""),
            run_id=str(raw.get("run_id", "") or ""),
            session_id=str(raw.get("session_id", "") or ""),
            cycle_id=str(raw.get("cycle_id", "") or ""),
            candidate_id=str(raw.get("candidate_id", "") or ""),
            symbol=str(raw.get("symbol", "") or ""),
            strategy_id=str(raw.get("strategy_id", "") or raw.get("strategy", "") or ""),
            direction=str(raw.get("direction", "") or ""),
            fact_id=str(raw.get("fact_id", "") or ""),
            fact_hash=str(raw.get("fact_hash", "") or ""),
            final30_lock_id=str(raw.get("final30_lock_id", "") or ""),
            final30_symbols=list(raw.get("final30_symbols", raw.get("final30", [])) or []),
            shadow_mode=str(raw.get("shadow_mode", raw.get("mode", raw.get("effective_bridge_gate_mode", ""))) or ""),
            shadow_status=str(raw.get("shadow_status", raw.get("status", "")) or ""),
            would_block=bool(raw.get("would_block", raw.get("would_block", False))),
            allowed_to_continue=bool(raw.get("allowed_to_continue", True)),
            gate_config_supplied=bool(raw.get("gate_config_supplied", raw.get("should_pass_gate_config", raw.get("should_supply_gate_config", False)))),
            runtime_authority_enabled=bool(raw.get("runtime_authority_enabled", False)),
            production_required_enabled=bool(raw.get("production_required_enabled", False)),
            blocking_enabled=bool(raw.get("blocking_enabled", False)),
            enforcement_enabled=bool(raw.get("enforcement_enabled", False)),
            required_mode_enabled=bool(raw.get("required_mode_enabled", False)),
            paperclip_can_execute_orders=bool(raw.get("paperclip_can_execute_orders", False)),
            paperclip_can_execute_exits=bool(raw.get("paperclip_can_execute_exits", False)),
            paperclip_can_execute_halts=bool(raw.get("paperclip_can_execute_halts", False)),
            verdict_id=str(raw.get("verdict_id", raw.get("event_id", "")) or ""),
            verdict_status=str(raw.get("verdict_status", raw.get("gate_validation_status", raw.get("cp6_gate_validation_status", ""))) or ""),
            verdict_action=str(raw.get("verdict_action", raw.get("action", "")) or ""),
            verdict_action_scope=str(raw.get("verdict_action_scope", raw.get("action_scope", "")) or ""),
            verdict_action_effect=str(raw.get("verdict_action_effect", raw.get("action_effect", "")) or ""),
            reason_codes=list(raw.get("reason_codes", []) or []),
            warnings=list(raw.get("warnings", []) or []),
            blockers=list(raw.get("blockers", []) or []),
            broker_path_reached=bool(raw.get("broker_path_reached", False)),
            order_executed=bool(raw.get("order_executed", False)),
            exit_executed=bool(raw.get("exit_executed", False)),
            halt_executed=bool(raw.get("halt_executed", False)),
            outcome_available=bool(raw.get("outcome_available", False)),
            outcome_status=str(raw.get("outcome_status", "") or ""),
            pnl_points=float(raw.get("pnl_points", raw.get("pnl", 0.0)) or 0.0),
            max_adverse_excursion=float(raw.get("max_adverse_excursion", 0.0) or 0.0),
            max_favorable_excursion=float(raw.get("max_favorable_excursion", 0.0) or 0.0),
            notes=str(raw.get("notes", raw.get("note", "")) or ""),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "event_id": self.event_id,
            "timestamp": self.timestamp,
            "run_id": self.run_id,
            "session_id": self.session_id,
            "cycle_id": self.cycle_id,
            "candidate_id": self.candidate_id,
            "symbol": self.symbol,
            "strategy_id": self.strategy_id,
            "direction": self.direction,
            "fact_id": self.fact_id,
            "fact_hash": self.fact_hash,
            "final30_lock_id": self.final30_lock_id,
            "final30_symbols": list(self.final30_symbols),
            "shadow_mode": self.shadow_mode,
            "shadow_status": self.shadow_status,
            "would_block": self.would_block,
            "allowed_to_continue": self.allowed_to_continue,
            "gate_config_supplied": self.gate_config_supplied,
            "runtime_authority_enabled": self.runtime_authority_enabled,
            "production_required_enabled": self.production_required_enabled,
            "blocking_enabled": self.blocking_enabled,
            "enforcement_enabled": self.enforcement_enabled,
            "required_mode_enabled": self.required_mode_enabled,
            "paperclip_can_execute_orders": self.paperclip_can_execute_orders,
            "paperclip_can_execute_exits": self.paperclip_can_execute_exits,
            "paperclip_can_execute_halts": self.paperclip_can_execute_halts,
            "verdict_id": self.verdict_id,
            "verdict_status": self.verdict_status,
            "verdict_action": self.verdict_action,
            "verdict_action_scope": self.verdict_action_scope,
            "verdict_action_effect": self.verdict_action_effect,
            "reason_codes": list(self.reason_codes),
            "warnings": list(self.warnings),
            "blockers": list(self.blockers),
            "broker_path_reached": self.broker_path_reached,
            "order_executed": self.order_executed,
            "exit_executed": self.exit_executed,
            "halt_executed": self.halt_executed,
            "outcome_available": self.outcome_available,
            "outcome_status": self.outcome_status,
            "pnl_points": self.pnl_points,
            "max_adverse_excursion": self.max_adverse_excursion,
            "max_favorable_excursion": self.max_favorable_excursion,
            "notes": self.notes,
            "event_status": self.event_status,
            "evaluation_severity": self.evaluation_severity,
            "severe_violation": self.severe_violation,
            "binding_anomaly": self.binding_anomaly,
            "final30_mismatch": self.final30_mismatch,
            "candidate_mismatch": self.candidate_mismatch,
            "legacy_agent_anomaly": self.legacy_agent_anomaly,
            "nonce_replay_anomaly": self.nonce_replay_anomaly,
            "authority_leak": self.authority_leak,
            "blocking_leak": self.blocking_leak,
            "execution_leak": self.execution_leak,
            "stale_fact": self.stale_fact,
        }

    @property
    def is_valid(self) -> bool:
        return self.event_status == EVENT_STATUS_VALID

    @property
    def is_invalid(self) -> bool:
        return self.event_status != EVENT_STATUS_VALID

    @property
    def has_severe_violation(self) -> bool:
        return self.severe_violation


def normalize_shadow_event(raw: dict[str, Any]) -> ShadowEvaluationEvent:
    event = ShadowEvaluationEvent.from_dict(raw)
    event.event_status = EVENT_STATUS_VALID
    event.evaluation_severity = SEVERITY_NONE
    event.severe_violation = False
    event.binding_anomaly = False
    event.final30_mismatch = False
    event.candidate_mismatch = False
    event.legacy_agent_anomaly = False
    event.nonce_replay_anomaly = False
    event.authority_leak = False
    event.blocking_leak = False
    event.execution_leak = False
    event.stale_fact = False

    if not event.event_id:
        event.event_status = EVENT_STATUS_INVALID
        event.evaluation_severity = SEVERITY_BLOCKER
        event.notes = (event.notes + "; " if event.notes else "") + "missing_event_id"
    if not event.candidate_id:
        event.event_status = EVENT_STATUS_INVALID
        event.evaluation_severity = SEVERITY_BLOCKER
        event.notes = (event.notes + "; " if event.notes else "") + "missing_candidate_id"
    if not event.fact_hash:
        event.event_status = EVENT_STATUS_INVALID
        event.evaluation_severity = SEVERITY_BLOCKER
        event.notes = (event.notes + "; " if event.notes else "") + "missing_fact_hash"
    if not event.final30_lock_id:
        event.event_status = EVENT_STATUS_INVALID
        event.evaluation_severity = SEVERITY_BLOCKER
        event.notes = (event.notes + "; " if event.notes else "") + "missing_final30_lock_id"

    if event.runtime_authority_enabled:
        event.severe_violation = True
        event.authority_leak = True
        event.event_status = EVENT_STATUS_SAFETY_VIOLATION
        event.notes = (event.notes + "; " if event.notes else "") + "runtime_authority_enabled"
    if event.production_required_enabled:
        event.severe_violation = True
        event.authority_leak = True
        event.event_status = EVENT_STATUS_SAFETY_VIOLATION
        event.notes = (event.notes + "; " if event.notes else "") + "production_required_enabled"
    if event.blocking_enabled:
        event.severe_violation = True
        event.blocking_leak = True
        event.event_status = EVENT_STATUS_SAFETY_VIOLATION
        event.notes = (event.notes + "; " if event.notes else "") + "blocking_enabled"
    if event.enforcement_enabled:
        event.severe_violation = True
        event.blocking_leak = True
        event.event_status = EVENT_STATUS_SAFETY_VIOLATION
        event.notes = (event.notes + "; " if event.notes else "") + "enforcement_enabled"
    if event.required_mode_enabled:
        event.severe_violation = True
        event.blocking_leak = True
        event.event_status = EVENT_STATUS_SAFETY_VIOLATION
        event.notes = (event.notes + "; " if event.notes else "") + "required_mode_enabled"

    if (
        event.paperclip_can_execute_orders
        or event.paperclip_can_execute_exits
        or event.paperclip_can_execute_halts
        or event.order_executed
        or event.exit_executed
        or event.halt_executed
        or event.broker_path_reached
    ):
        event.severe_violation = True
        event.execution_leak = True
        event.event_status = EVENT_STATUS_SAFETY_VIOLATION
        event.notes = (event.notes + "; " if event.notes else "") + "execution_event_detected"

    for blocker in event.blockers:
        if "candidate_id_mismatch" in blocker or "symbol_mismatch" in blocker or "strategy_id_mismatch" in blocker or "direction_mismatch" in blocker:
            event.candidate_mismatch = True
            event.binding_anomaly = True
        if "fact_hash" in blocker and "mismatch" in blocker:
            event.stale_fact = True
            event.binding_anomaly = True
        if "final30_lock_id" in blocker and "mismatch" in blocker:
            event.final30_mismatch = True
            event.binding_anomaly = True
        if "symbol_not_in_final30" in blocker or "final30_symbols_mismatch" in blocker:
            event.final30_mismatch = True
            event.binding_anomaly = True
        if "legacy" in blocker or "legacy_agent" in blocker:
            event.legacy_agent_anomaly = True
        if "nonce" in blocker and ("replay" in blocker or "consumed" in blocker):
            event.nonce_replay_anomaly = True
        if "gate_validation_exception" in blocker:
            pass
        if "fact_packet_hash_invalid" in blocker:
            event.stale_fact = True
            event.binding_anomaly = True

    for warning in event.warnings:
        if "legacy" in warning.lower():
            event.legacy_agent_anomaly = True

    if event.event_status == EVENT_STATUS_VALID and (event.severe_violation or event.binding_anomaly):
        event.evaluation_severity = SEVERITY_BLOCKER
    elif event.event_status == EVENT_STATUS_VALID and not event.severe_violation:
        event.evaluation_severity = SEVERITY_NONE

    return event


@dataclass
class ShadowEvaluationMetrics:
    total_events: int = 0
    valid_events: int = 0
    invalid_events: int = 0
    safety_violation_count: int = 0
    shadow_would_block_count: int = 0
    shadow_would_allow_count: int = 0
    would_block_rate: float = 0.0
    binding_anomaly_count: int = 0
    stale_fact_count: int = 0
    final30_mismatch_count: int = 0
    candidate_mismatch_count: int = 0
    legacy_agent_anomaly_count: int = 0
    nonce_replay_anomaly_count: int = 0
    authority_leak_count: int = 0
    blocking_leak_count: int = 0
    execution_leak_count: int = 0
    false_block_risk_count: int = 0
    false_allow_risk_count: int = 0
    outcome_coverage_count: int = 0
    outcome_coverage_rate: float = 0.0
    unknown_outcome_count: int = 0
    promotion_blockers: list[str] = field(default_factory=list)

    def compute(self, events: list[ShadowEvaluationEvent]) -> None:
        self.total_events = len(events)
        self.valid_events = sum(1 for e in events if e.is_valid)
        self.invalid_events = sum(1 for e in events if e.is_invalid and not e.severe_violation)
        self.safety_violation_count = sum(1 for e in events if e.has_severe_violation)
        self.shadow_would_block_count = sum(1 for e in events if e.is_valid and e.would_block)
        self.shadow_would_allow_count = sum(1 for e in events if e.is_valid and not e.would_block)
        self.would_block_rate = (self.shadow_would_block_count / self.valid_events * 100.0) if self.valid_events > 0 else 0.0
        self.binding_anomaly_count = sum(1 for e in events if e.binding_anomaly)
        self.stale_fact_count = sum(1 for e in events if e.stale_fact)
        self.final30_mismatch_count = sum(1 for e in events if e.final30_mismatch)
        self.candidate_mismatch_count = sum(1 for e in events if e.candidate_mismatch)
        self.legacy_agent_anomaly_count = sum(1 for e in events if e.legacy_agent_anomaly)
        self.nonce_replay_anomaly_count = sum(1 for e in events if e.nonce_replay_anomaly)
        self.authority_leak_count = sum(1 for e in events if e.authority_leak)
        self.blocking_leak_count = sum(1 for e in events if e.blocking_leak)
        self.execution_leak_count = sum(1 for e in events if e.execution_leak)
        self.false_block_risk_count = self.shadow_would_block_count
        self.false_allow_risk_count = sum(1 for e in events if e.is_valid and not e.would_block and not e.binding_anomaly and e.blockers)
        unknown_statuses = {"", "UNKNOWN", "MISSING", "UNAVAILABLE", "PENDING"}
        self.outcome_coverage_count = sum(
            1
            for e in events
            if e.is_valid
            and e.outcome_available
            and e.outcome_status.strip().upper() not in unknown_statuses
        )
        self.outcome_coverage_rate = (self.outcome_coverage_count / self.valid_events * 100.0) if self.valid_events > 0 else 0.0
        self.unknown_outcome_count = self.valid_events - self.outcome_coverage_count

        self.promotion_blockers = []
        if self.total_events == 0:
            self.promotion_blockers.append("no_events_evaluated")
        if self.invalid_events > 0:
            self.promotion_blockers.append("invalid_event_detected")
        if self.authority_leak_count > 0:
            self.promotion_blockers.append("authority_leak_detected")
        if self.blocking_leak_count > 0:
            self.promotion_blockers.append("blocking_leak_detected")
        if self.execution_leak_count > 0:
            self.promotion_blockers.append("execution_leak_detected")
        if self.safety_violation_count > 0:
            self.promotion_blockers.append("safety_violation_detected")
        if self.binding_anomaly_count > 0:
            self.promotion_blockers.append("binding_anomaly_detected")
        if self.nonce_replay_anomaly_count > 0:
            self.promotion_blockers.append("nonce_replay_anomaly_detected")
        if self.legacy_agent_anomaly_count > 0:
            self.promotion_blockers.append("legacy_agent_anomaly_detected")
