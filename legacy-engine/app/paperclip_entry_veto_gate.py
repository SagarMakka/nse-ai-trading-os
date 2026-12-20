from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any

from app.paperclip_entry_veto_validator import validate_cp12_evidence


CP13_ENTRY_VETO_VERSION = "cp13-v1"


class EntryVetoMode(Enum):
    DISABLED = "DISABLED"
    VETO_ONLY = "VETO_ONLY"


class EntryVetoStatus(Enum):
    DISABLED_NOOP = "DISABLED_NOOP"
    INSUFFICIENT_PRECONDITIONS = "INSUFFICIENT_PRECONDITIONS"
    BLOCKED_BY_CP12 = "BLOCKED_BY_CP12"
    BLOCKED_BY_INVALID_EVIDENCE = "BLOCKED_BY_INVALID_EVIDENCE"
    BLOCKED_BY_SAFETY = "BLOCKED_BY_SAFETY"
    BLOCKED_BY_FINAL30 = "BLOCKED_BY_FINAL30"
    BLOCKED_BY_FACT_PACKET = "BLOCKED_BY_FACT_PACKET"
    BLOCKED_BY_SIGNED_VERDICT = "BLOCKED_BY_SIGNED_VERDICT"
    ACCEPTED_FOR_CP14_DRY_RUN_ENVELOPE_ONLY = "ACCEPTED_FOR_CP14_DRY_RUN_ENVELOPE_ONLY"
    REJECTED_BY_PYTHON_VETO = "REJECTED_BY_PYTHON_VETO"


class VetoNextStep(Enum):
    KEEP_OBSERVING = "KEEP_OBSERVING"
    FIX_EVIDENCE = "FIX_EVIDENCE"
    CP14_DRY_RUN_ENVELOPE_ELIGIBLE = "CP14_DRY_RUN_ENVELOPE_ELIGIBLE"


DANGEROUS_FLAGS = (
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
    "agent_bridge_modified",
    "broker_path_modified",
    "broker_path_reached",
    "broker_payload_created",
    "order_ticket_created",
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
    "can_execute_order",
    "can_submit_to_broker",
    "can_mutate_runtime",
    "can_wire_session_loop",
)


def _unsafe_true_flags(value: Any) -> set[str]:
    found: set[str] = set()
    if isinstance(value, dict):
        for key, item in value.items():
            if key in DANGEROUS_FLAGS and bool(item):
                found.add(key)
            found.update(_unsafe_true_flags(item))
    elif isinstance(value, (list, tuple)):
        for item in value:
            found.update(_unsafe_true_flags(item))
    return found


@dataclass
class PaperclipEntryVetoSettings:
    enabled: bool = False
    mode: str = EntryVetoMode.DISABLED.value
    source: str = "fixture"
    dry_run: bool = True
    write_artifacts: bool = True

    require_cp12_recommendation: bool = True
    require_cp12_contract: bool = True
    require_cp12_package: bool = True
    require_final30_binding: bool = True
    require_fact_packet_binding: bool = True
    require_session_binding: bool = True
    require_signed_verdict_binding: bool = True

    runtime_authority_enabled: bool = False
    paperclip_paper_execution_enabled: bool = False
    paperclip_order_execution_enabled: bool = False
    paper_order_execution_enabled: bool = False
    live_order_execution_enabled: bool = False
    production_required_enabled: bool = False
    blocking_enabled: bool = False
    required_mode_enabled: bool = False
    enforcement_enabled: bool = False
    automatic_promotion_enabled: bool = False
    runtime_config_mutated: bool = False
    session_loop_wired: bool = False
    agent_bridge_modified: bool = False
    broker_path_modified: bool = False
    broker_path_reached: bool = False
    broker_payload_created: bool = False
    order_ticket_created: bool = False
    paperclip_can_execute_orders: bool = False
    paperclip_can_execute_exits: bool = False
    paperclip_can_execute_halts: bool = False
    order_executed: bool = False
    exit_executed: bool = False
    halt_executed: bool = False
    order_execution_changed: bool = False
    exit_execution_changed: bool = False
    halt_execution_changed: bool = False
    live_trading_enabled: bool = False
    exit_authority_enabled: bool = False
    halt_authority_enabled: bool = False
    can_execute_order: bool = False
    can_submit_to_broker: bool = False
    can_mutate_runtime: bool = False
    can_wire_session_loop: bool = False

    def __post_init__(self):
        if self.mode not in (m.value for m in EntryVetoMode):
            self.mode = EntryVetoMode.DISABLED.value
            self.enabled = False

    def validate(self) -> list[str]:
        blockers: list[str] = []
        if self.mode == EntryVetoMode.DISABLED.value:
            self.enabled = False
        if self.enabled and self.mode not in (EntryVetoMode.VETO_ONLY.value,):
            blockers.append(f"invalid_mode:{self.mode}")
        for flag in DANGEROUS_FLAGS:
            if getattr(self, flag, False):
                blockers.append(f"unsafe_flag:{flag}")
        return blockers

    @classmethod
    def default_disabled(cls) -> PaperclipEntryVetoSettings:
        return cls()

    def is_disabled(self) -> bool:
        return self.mode == EntryVetoMode.DISABLED.value or not self.enabled

    def is_veto_only(self) -> bool:
        return self.enabled and self.mode == EntryVetoMode.VETO_ONLY.value

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": CP13_ENTRY_VETO_VERSION,
            "enabled": self.enabled,
            "mode": self.mode,
            "source": self.source,
            "dry_run": self.dry_run,
            "write_artifacts": self.write_artifacts,
            "require_cp12_recommendation": self.require_cp12_recommendation,
            "require_cp12_contract": self.require_cp12_contract,
            "require_cp12_package": self.require_cp12_package,
            "require_final30_binding": self.require_final30_binding,
            "require_fact_packet_binding": self.require_fact_packet_binding,
            "require_session_binding": self.require_session_binding,
            "require_signed_verdict_binding": self.require_signed_verdict_binding,
            "python_entry_veto_enabled": self.is_veto_only(),
            "runtime_authority_enabled": False,
            "paperclip_paper_execution_enabled": False,
            "paperclip_order_execution_enabled": False,
            "paper_order_execution_enabled": False,
            "live_order_execution_enabled": False,
            "production_required_enabled": False,
            "blocking_enabled": False,
            "required_mode_enabled": False,
            "enforcement_enabled": False,
            "automatic_promotion_enabled": False,
            "runtime_config_mutated": False,
            "session_loop_wired": False,
            "agent_bridge_modified": False,
            "broker_path_modified": False,
            "broker_path_reached": False,
            "broker_payload_created": False,
            "order_ticket_created": False,
            "paperclip_can_execute_orders": False,
            "paperclip_can_execute_exits": False,
            "paperclip_can_execute_halts": False,
            "order_executed": False,
            "exit_executed": False,
            "halt_executed": False,
            "order_execution_changed": False,
            "exit_execution_changed": False,
            "halt_execution_changed": False,
            "live_trading_enabled": False,
            "exit_authority_enabled": False,
            "halt_authority_enabled": False,
            "can_execute_order": False,
            "can_submit_to_broker": False,
            "can_mutate_runtime": False,
            "can_wire_session_loop": False,
        }


@dataclass
class PaperclipEntryVetoEvidence:
    evidence_id: str = ""
    timestamp: str = ""
    source: str = "fixture"

    cp12_recommendation: dict[str, Any] | None = None
    cp12_contract: dict[str, Any] | None = None
    cp12_package: dict[str, Any] | None = None
    cp12_status: str = "NO_REPORT"
    cp12_recommendation_ready: bool = False
    cp12_unsafe_flags: list[str] = field(default_factory=list)
    cp12_blockers: list[str] = field(default_factory=list)

    final30_symbols: list[str] = field(default_factory=list)
    target_symbol: str = ""
    final30_hash: str = ""
    fact_packet_hash: str = ""
    session_id: str = ""
    trade_date: str = ""
    signed_verdict_id: str = ""
    signed_verdict_hash: str = ""
    verdict_validated: bool = False

    missing_required_evidence: list[str] = field(default_factory=list)
    unsafe_flags: list[str] = field(default_factory=list)
    dangerous_flags: list[str] = field(default_factory=list)
    legacy_41_status: str = "IGNORED_FOR_RUNTIME_AUTHORITY"

    @classmethod
    def from_fixture(
        cls,
        cp12_status: str = "RECOMMENDATION_READY_FOR_PYTHON_VETO",
        cp12_recommendation_ready: bool = True,
        final30_symbols: list[str] | None = None,
        target_symbol: str = "RELIANCE",
        final30_hash: str | None = None,
        fact_packet_hash: str | None = None,
        session_id: str | None = None,
        trade_date: str | None = None,
        signed_verdict_id: str | None = None,
        signed_verdict_hash: str | None = None,
        verdict_validated: bool = True,
        cp12_recommendation: dict[str, Any] | None = None,
        cp12_contract: dict[str, Any] | None = None,
        cp12_package: dict[str, Any] | None = None,
        missing_required_evidence: list[str] | None = None,
        unsafe_flags: list[str] | None = None,
        dangerous_flags: list[str] | None = None,
    ) -> PaperclipEntryVetoEvidence:
        default_symbols = ["RELIANCE", "TCS", "HDFCBANK"]
        default_hash = "abc123def456"
        default_session = "session-test-001"
        default_date = "2026-06-21"
        default_verdict_id = "verdict-test-001"
        default_verdict_hash = "verdict-hash-001"
        if cp12_recommendation is None:
            cp12_recommendation = {
                "recommendation_id": "fixture-cp12-rec-001",
                "status": cp12_status,
                "python_veto_required": True,
                "can_execute_order": False,
                "can_submit_to_broker": False,
                "can_mutate_runtime": False,
                "can_wire_session_loop": False,
                "symbol": target_symbol,
                "side": "BUY",
                "final30_hash": default_hash,
                "fact_packet_hash": default_hash,
                "session_id": default_session,
                "signed_verdict_id": default_verdict_id,
                "signed_verdict_hash": default_verdict_hash,
            } if cp12_status not in ("NO_REPORT",) else None
        if cp12_contract is None:
            cp12_contract = {
                "contract_id": "fixture-cp12-contract-001",
                "scope": "PAPER_ENTRY_RECOMMENDATION_ONLY",
            } if cp12_status not in ("NO_REPORT",) else None
        if cp12_package is None:
            cp12_package = {
                "recommendation": cp12_recommendation,
                "contract": cp12_contract,
            } if cp12_status not in ("NO_REPORT",) else None
        return cls(
            evidence_id=f"fixture-{uuid.uuid4().hex[:8]}",
            timestamp=datetime.now(timezone.utc).isoformat(),
            source="fixture",
            cp12_recommendation=cp12_recommendation,
            cp12_contract=cp12_contract,
            cp12_package=cp12_package,
            cp12_status=cp12_status,
            cp12_recommendation_ready=cp12_recommendation_ready,
            final30_symbols=final30_symbols if final30_symbols is not None else list(default_symbols),
            target_symbol=target_symbol,
            final30_hash=final30_hash if final30_hash is not None else default_hash,
            fact_packet_hash=fact_packet_hash if fact_packet_hash is not None else default_hash,
            session_id=session_id if session_id is not None else default_session,
            trade_date=trade_date if trade_date is not None else default_date,
            signed_verdict_id=signed_verdict_id if signed_verdict_id is not None else default_verdict_id,
            signed_verdict_hash=signed_verdict_hash if signed_verdict_hash is not None else default_verdict_hash,
            verdict_validated=verdict_validated,
            missing_required_evidence=missing_required_evidence or [],
            unsafe_flags=unsafe_flags or [],
            dangerous_flags=dangerous_flags or [],
        )

    @property
    def has_cp12_evidence(self) -> bool:
        return (
            self.cp12_status == "RECOMMENDATION_READY_FOR_PYTHON_VETO"
            and self.cp12_recommendation_ready
            and self.cp12_recommendation is not None
            and self.cp12_contract is not None
            and self.cp12_package is not None
        )

    def has_sufficient_preconditions(self) -> bool:
        if self.cp12_status in ("NO_REPORT", "INVALID_REPORT", "DISABLED_NOOP"):
            return False
        if self.missing_required_evidence:
            return False
        return True

    def has_cp12_rejection(self) -> bool:
        return self.cp12_status in (
            "RECOMMENDATION_REJECTED", "INSUFFICIENT_PRECONDITIONS",
            "BLOCKED_BY_SAFETY", "BLOCKED_BY_INVALID_EVIDENCE",
            "BLOCKED_BY_CP11",
        )

    def has_cp12_unsafe_flags(self) -> bool:
        return bool(self.unsafe_flags) or bool(self.dangerous_flags) or bool(self.cp12_unsafe_flags)

    def has_valid_final30(self) -> tuple[bool, str]:
        if not self.final30_symbols:
            return False, "empty_final30"
        if not self.target_symbol:
            return False, "no_target_symbol"
        if self.target_symbol not in self.final30_symbols:
            return False, "symbol_not_in_final30"
        if not self.final30_hash:
            return False, "missing_final30_hash"
        return True, ""

    def has_valid_fact_packet(self) -> tuple[bool, str]:
        if not self.fact_packet_hash:
            return False, "missing_fact_packet_hash"
        if not self.session_id:
            return False, "missing_session_id"
        if self.fact_packet_hash != self.final30_hash:
            return False, "fact_packet_hash_mismatch"
        return True, ""

    def has_valid_signed_verdict(self) -> tuple[bool, str]:
        if not self.signed_verdict_id:
            return False, "missing_signed_verdict_id"
        if not self.signed_verdict_hash:
            return False, "missing_signed_verdict_hash"
        if not self.verdict_validated:
            return False, "signed_verdict_not_validated"
        return True, ""

    def is_legacy_41_safe(self) -> bool:
        return True

    def to_dict(self) -> dict[str, Any]:
        return {
            "evidence_id": self.evidence_id,
            "timestamp": self.timestamp,
            "source": self.source,
            "cp12_status": self.cp12_status,
            "cp12_recommendation_ready": self.cp12_recommendation_ready,
            "cp12_unsafe_flags": list(self.cp12_unsafe_flags),
            "cp12_blockers": list(self.cp12_blockers),
            "missing_required_evidence": list(self.missing_required_evidence),
            "unsafe_flags": list(self.unsafe_flags),
            "dangerous_flags": list(self.dangerous_flags),
            "final30_symbols": list(self.final30_symbols),
            "target_symbol": self.target_symbol,
            "final30_hash": self.final30_hash,
            "fact_packet_hash": self.fact_packet_hash,
            "session_id": self.session_id,
            "trade_date": self.trade_date,
            "signed_verdict_id": self.signed_verdict_id,
            "signed_verdict_hash": self.signed_verdict_hash,
            "verdict_validated": self.verdict_validated,
            "legacy_41_status": self.legacy_41_status,
        }


@dataclass
class PaperclipEntryVeto:
    veto_id: str = ""
    generated_at: str = ""
    mode: str = EntryVetoMode.DISABLED.value
    status: str = EntryVetoStatus.DISABLED_NOOP.value

    symbol: str = ""
    side: str = "NONE"
    timeframe: str = "5m"
    market: str = "NSE_EQUITY"
    product_scope: str = "INTRADAY_PAPER_ONLY"

    final30_hash: str = ""
    final30_symbols_hash: str = ""
    fact_packet_hash: str = ""
    session_id: str = ""
    trade_date: str = ""
    signed_verdict_id: str = ""
    signed_verdict_hash: str = ""

    cp12_recommendation_id: str = ""
    cp12_contract_id: str = ""

    veto_reason: str = ""
    rejection_reason: str = ""

    python_veto_artifact_only: bool = True
    can_execute_order: bool = False
    can_submit_to_broker: bool = False
    can_mutate_runtime: bool = False
    can_wire_session_loop: bool = False

    dangerous_flags: list[str] = field(default_factory=list)
    blockers: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    evidence_summary: dict[str, Any] = field(default_factory=dict)

    recommended_next_step: str = VetoNextStep.KEEP_OBSERVING.value

    runtime_authority_enabled: bool = False
    paperclip_paper_execution_enabled: bool = False
    paperclip_order_execution_enabled: bool = False
    paper_order_execution_enabled: bool = False
    live_order_execution_enabled: bool = False
    production_required_enabled: bool = False
    blocking_enabled: bool = False
    required_mode_enabled: bool = False
    enforcement_enabled: bool = False
    automatic_promotion_enabled: bool = False
    runtime_config_mutated: bool = False
    session_loop_wired: bool = False
    agent_bridge_modified: bool = False
    broker_path_modified: bool = False
    broker_path_reached: bool = False
    broker_payload_created: bool = False
    order_ticket_created: bool = False
    paperclip_can_execute_orders: bool = False
    paperclip_can_execute_exits: bool = False
    paperclip_can_execute_halts: bool = False
    order_executed: bool = False
    exit_executed: bool = False
    halt_executed: bool = False
    order_execution_changed: bool = False
    exit_execution_changed: bool = False
    halt_execution_changed: bool = False
    live_trading_enabled: bool = False
    exit_authority_enabled: bool = False
    halt_authority_enabled: bool = False

    def __post_init__(self):
        self._force_safety_flags()

    def _force_safety_flags(self):
        self.python_veto_artifact_only = True
        for flag in DANGEROUS_FLAGS:
            if hasattr(self, flag):
                setattr(self, flag, False)

    def to_dict(self) -> dict[str, Any]:
        self._force_safety_flags()
        return {
            "version": CP13_ENTRY_VETO_VERSION,
            "veto_id": self.veto_id,
            "generated_at": self.generated_at,
            "mode": self.mode,
            "status": self.status,
            "symbol": self.symbol,
            "side": self.side,
            "timeframe": self.timeframe,
            "market": self.market,
            "product_scope": self.product_scope,
            "final30_hash": self.final30_hash,
            "final30_symbols_hash": self.final30_symbols_hash,
            "fact_packet_hash": self.fact_packet_hash,
            "session_id": self.session_id,
            "trade_date": self.trade_date,
            "signed_verdict_id": self.signed_verdict_id,
            "signed_verdict_hash": self.signed_verdict_hash,
            "cp12_recommendation_id": self.cp12_recommendation_id,
            "cp12_contract_id": self.cp12_contract_id,
            "veto_reason": self.veto_reason,
            "rejection_reason": self.rejection_reason,
            "python_veto_artifact_only": True,
            "can_execute_order": False,
            "can_submit_to_broker": False,
            "can_mutate_runtime": False,
            "can_wire_session_loop": False,
            "python_entry_veto_enabled": (
                self.mode == EntryVetoMode.VETO_ONLY.value
            ),
            "runtime_authority_enabled": False,
            "paperclip_paper_execution_enabled": False,
            "paperclip_order_execution_enabled": False,
            "paper_order_execution_enabled": False,
            "live_order_execution_enabled": False,
            "production_required_enabled": False,
            "blocking_enabled": False,
            "required_mode_enabled": False,
            "enforcement_enabled": False,
            "automatic_promotion_enabled": False,
            "runtime_config_mutated": False,
            "session_loop_wired": False,
            "agent_bridge_modified": False,
            "broker_path_modified": False,
            "broker_path_reached": False,
            "broker_payload_created": False,
            "order_ticket_created": False,
            "paperclip_can_execute_orders": False,
            "paperclip_can_execute_exits": False,
            "paperclip_can_execute_halts": False,
            "order_executed": False,
            "exit_executed": False,
            "halt_executed": False,
            "order_execution_changed": False,
            "exit_execution_changed": False,
            "halt_execution_changed": False,
            "live_trading_enabled": False,
            "exit_authority_enabled": False,
            "halt_authority_enabled": False,
            "dangerous_flags": list(self.dangerous_flags),
            "blockers": list(self.blockers),
            "warnings": list(self.warnings),
            "evidence_summary": dict(self.evidence_summary),
            "recommended_next_step": self.recommended_next_step,
        }


def run_entry_veto(
    evidence: PaperclipEntryVetoEvidence,
    settings: PaperclipEntryVetoSettings | None = None,
    force_reject: bool = False,
) -> PaperclipEntryVeto:
    if settings is None:
        settings = PaperclipEntryVetoSettings.default_disabled()

    blockers = settings.validate()
    if blockers:
        return PaperclipEntryVeto(
            veto_id=str(uuid.uuid4()),
            generated_at=datetime.now(timezone.utc).isoformat(),
            mode=settings.mode,
            status=EntryVetoStatus.DISABLED_NOOP.value,
            recommended_next_step=VetoNextStep.FIX_EVIDENCE.value,
            blockers=blockers,
        )

    if settings.is_disabled():
        return PaperclipEntryVeto(
            veto_id=str(uuid.uuid4()),
            generated_at=datetime.now(timezone.utc).isoformat(),
            mode=settings.mode,
            status=EntryVetoStatus.DISABLED_NOOP.value,
            recommended_next_step=VetoNextStep.KEEP_OBSERVING.value,
        )

    veto = PaperclipEntryVeto(
        veto_id=str(uuid.uuid4()),
        generated_at=datetime.now(timezone.utc).isoformat(),
        mode=settings.mode,
        evidence_summary=evidence.to_dict(),
    )

    if not evidence.has_sufficient_preconditions():
        veto.status = EntryVetoStatus.INSUFFICIENT_PRECONDITIONS.value
        veto.recommended_next_step = VetoNextStep.FIX_EVIDENCE.value
        veto.blockers = list(evidence.missing_required_evidence)
        return veto

    if evidence.cp12_recommendation is None:
        veto.status = EntryVetoStatus.INSUFFICIENT_PRECONDITIONS.value
        veto.recommended_next_step = VetoNextStep.FIX_EVIDENCE.value
        veto.blockers = ["missing_cp12_recommendation"]
        return veto

    if evidence.cp12_contract is None:
        veto.status = EntryVetoStatus.INSUFFICIENT_PRECONDITIONS.value
        veto.recommended_next_step = VetoNextStep.FIX_EVIDENCE.value
        veto.blockers = ["missing_cp12_contract"]
        return veto

    if evidence.cp12_package is None:
        veto.status = EntryVetoStatus.INSUFFICIENT_PRECONDITIONS.value
        veto.recommended_next_step = VetoNextStep.FIX_EVIDENCE.value
        veto.blockers = ["missing_cp12_package"]
        return veto

    if not all(isinstance(value, dict) for value in (
        evidence.cp12_recommendation,
        evidence.cp12_contract,
        evidence.cp12_package,
    )):
        veto.status = EntryVetoStatus.BLOCKED_BY_INVALID_EVIDENCE.value
        veto.recommended_next_step = VetoNextStep.FIX_EVIDENCE.value
        veto.blockers = ["malformed_cp12_evidence"]
        return veto

    raw_unsafe_flags = sorted(_unsafe_true_flags({
        "recommendation": evidence.cp12_recommendation,
        "contract": evidence.cp12_contract,
        "package": evidence.cp12_package,
    }))
    if raw_unsafe_flags:
        veto.status = EntryVetoStatus.BLOCKED_BY_SAFETY.value
        veto.recommended_next_step = VetoNextStep.FIX_EVIDENCE.value
        veto.blockers = [f"cp12_unsafe_flag:{flag}" for flag in raw_unsafe_flags]
        return veto

    cp12_validation = validate_cp12_evidence(
        evidence.cp12_recommendation,
        evidence.cp12_contract,
        evidence.cp12_package,
    )
    if cp12_validation["unsafe_flags"]:
        veto.status = EntryVetoStatus.BLOCKED_BY_SAFETY.value
        veto.recommended_next_step = VetoNextStep.FIX_EVIDENCE.value
        veto.blockers = list(cp12_validation["unsafe_flags"])
        return veto

    if evidence.has_cp12_unsafe_flags():
        veto.status = EntryVetoStatus.BLOCKED_BY_SAFETY.value
        veto.recommended_next_step = VetoNextStep.FIX_EVIDENCE.value
        veto.blockers = list(evidence.unsafe_flags + evidence.dangerous_flags + evidence.cp12_unsafe_flags)
        return veto

    if not cp12_validation["valid"]:
        veto.status = EntryVetoStatus.BLOCKED_BY_CP12.value
        veto.recommended_next_step = VetoNextStep.FIX_EVIDENCE.value
        veto.blockers = list(cp12_validation["blockers"] or ["cp12_validation_failed"])
        return veto

    if evidence.has_cp12_rejection():
        veto.status = EntryVetoStatus.BLOCKED_BY_CP12.value
        veto.recommended_next_step = VetoNextStep.FIX_EVIDENCE.value
        veto.blockers = [f"cp12_status:{evidence.cp12_status}"]
        return veto

    if not evidence.has_cp12_evidence:
        veto.status = EntryVetoStatus.BLOCKED_BY_CP12.value
        veto.recommended_next_step = VetoNextStep.FIX_EVIDENCE.value
        veto.blockers = ["cp12_not_ready_for_python_veto"]
        return veto

    f30_valid, f30_reason = evidence.has_valid_final30()
    if not f30_valid:
        veto.status = EntryVetoStatus.BLOCKED_BY_FINAL30.value
        veto.recommended_next_step = VetoNextStep.FIX_EVIDENCE.value
        veto.blockers = [f"final30:{f30_reason}"]
        return veto

    fp_valid, fp_reason = evidence.has_valid_fact_packet()
    if not fp_valid:
        veto.status = EntryVetoStatus.BLOCKED_BY_FACT_PACKET.value
        veto.recommended_next_step = VetoNextStep.FIX_EVIDENCE.value
        veto.blockers = [f"fact_packet:{fp_reason}"]
        return veto

    sv_valid, sv_reason = evidence.has_valid_signed_verdict()
    if not sv_valid:
        veto.status = EntryVetoStatus.BLOCKED_BY_SIGNED_VERDICT.value
        veto.recommended_next_step = VetoNextStep.FIX_EVIDENCE.value
        veto.blockers = [f"signed_verdict:{sv_reason}"]
        return veto

    recommendation = evidence.cp12_recommendation
    binding_checks = {
        "symbol": evidence.target_symbol,
        "final30_hash": evidence.final30_hash,
        "fact_packet_hash": evidence.fact_packet_hash,
        "session_id": evidence.session_id,
        "signed_verdict_id": evidence.signed_verdict_id,
        "signed_verdict_hash": evidence.signed_verdict_hash,
    }
    binding_blockers = [
        f"cp12_{field_name}_mismatch"
        for field_name, expected in binding_checks.items()
        if recommendation.get(field_name) != expected
    ]
    if evidence.cp12_package.get("recommendation") != recommendation:
        binding_blockers.append("cp12_package_recommendation_mismatch")
    if evidence.cp12_package.get("contract") != evidence.cp12_contract:
        binding_blockers.append("cp12_package_contract_mismatch")
    if binding_blockers:
        veto.status = EntryVetoStatus.BLOCKED_BY_INVALID_EVIDENCE.value
        veto.recommended_next_step = VetoNextStep.FIX_EVIDENCE.value
        veto.blockers = binding_blockers
        return veto

    if force_reject:
        veto.status = EntryVetoStatus.REJECTED_BY_PYTHON_VETO.value
        veto.recommended_next_step = VetoNextStep.KEEP_OBSERVING.value
        veto.rejection_reason = "Force rejected by Python veto (simulated human or automated rejection)"
        veto.veto_reason = "Python veto rejected entry recommendation"
        veto.blockers = ["python_veto_force_reject"]
        veto.symbol = evidence.target_symbol
        veto.side = "NONE"
        veto.final30_hash = evidence.final30_hash
        veto.final30_symbols_hash = evidence.final30_hash
        veto.fact_packet_hash = evidence.fact_packet_hash
        veto.session_id = evidence.session_id
        veto.trade_date = evidence.trade_date
        veto.signed_verdict_id = evidence.signed_verdict_id
        veto.signed_verdict_hash = evidence.signed_verdict_hash
        veto.cp12_recommendation_id = str(evidence.cp12_recommendation.get("recommendation_id", ""))
        veto.cp12_contract_id = str(evidence.cp12_contract.get("contract_id", ""))
        return veto

    veto.status = EntryVetoStatus.ACCEPTED_FOR_CP14_DRY_RUN_ENVELOPE_ONLY.value
    veto.recommended_next_step = VetoNextStep.CP14_DRY_RUN_ENVELOPE_ELIGIBLE.value
    veto.symbol = evidence.target_symbol
    veto.side = "BUY"
    veto.final30_hash = evidence.final30_hash
    veto.final30_symbols_hash = evidence.final30_hash
    veto.fact_packet_hash = evidence.fact_packet_hash
    veto.session_id = evidence.session_id
    veto.trade_date = evidence.trade_date
    veto.signed_verdict_id = evidence.signed_verdict_id
    veto.signed_verdict_hash = evidence.signed_verdict_hash
    veto.cp12_recommendation_id = str(evidence.cp12_recommendation.get("recommendation_id", ""))
    veto.cp12_contract_id = str(evidence.cp12_contract.get("contract_id", ""))
    veto.python_veto_artifact_only = True
    veto.veto_reason = "Python veto accepted - eligible for CP14 dry-run envelope only"
    veto.rejection_reason = ""

    return veto
