from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any

from app.paperclip_entry_recommendation_validator import validate_cp11_evidence


CP12_ENTRY_RECOMMENDATION_VERSION = "cp12-v1"


class EntryRecommendationMode(Enum):
    DISABLED = "DISABLED"
    RECOMMENDATION_ONLY = "RECOMMENDATION_ONLY"


class EntryRecommendationStatus(Enum):
    DISABLED_NOOP = "DISABLED_NOOP"
    INSUFFICIENT_PRECONDITIONS = "INSUFFICIENT_PRECONDITIONS"
    BLOCKED_BY_CP11 = "BLOCKED_BY_CP11"
    BLOCKED_BY_INVALID_EVIDENCE = "BLOCKED_BY_INVALID_EVIDENCE"
    BLOCKED_BY_SAFETY = "BLOCKED_BY_SAFETY"
    BLOCKED_BY_FINAL30 = "BLOCKED_BY_FINAL30"
    BLOCKED_BY_FACT_PACKET = "BLOCKED_BY_FACT_PACKET"
    BLOCKED_BY_SIGNED_VERDICT = "BLOCKED_BY_SIGNED_VERDICT"
    RECOMMENDATION_READY_FOR_PYTHON_VETO = "RECOMMENDATION_READY_FOR_PYTHON_VETO"
    RECOMMENDATION_REJECTED = "RECOMMENDATION_REJECTED"


class RecommendationNextStep(Enum):
    KEEP_OBSERVING = "KEEP_OBSERVING"
    FIX_EVIDENCE = "FIX_EVIDENCE"
    REQUEST_PYTHON_VETO_REVIEW = "REQUEST_PYTHON_VETO_REVIEW"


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
class PaperclipEntryRecommendationSettings:
    enabled: bool = False
    mode: str = EntryRecommendationMode.DISABLED.value
    source: str = "fixture"
    dry_run: bool = True
    write_artifacts: bool = True

    require_cp11_approval: bool = True
    require_final30_binding: bool = True
    require_fact_packet_binding: bool = True
    require_session_binding: bool = True
    require_signed_verdict_binding: bool = True
    require_python_veto_marker: bool = True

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
        if self.mode not in (m.value for m in EntryRecommendationMode):
            self.mode = EntryRecommendationMode.DISABLED.value
            self.enabled = False

    def validate(self) -> list[str]:
        blockers: list[str] = []
        if self.mode == EntryRecommendationMode.DISABLED.value:
            self.enabled = False
        if self.enabled and self.mode not in (EntryRecommendationMode.RECOMMENDATION_ONLY.value,):
            blockers.append(f"invalid_mode:{self.mode}")
        if not self.require_python_veto_marker:
            blockers.append("python_veto_required")
        for flag in DANGEROUS_FLAGS:
            if getattr(self, flag, False):
                blockers.append(f"unsafe_flag:{flag}")
        return blockers

    @classmethod
    def default_disabled(cls) -> PaperclipEntryRecommendationSettings:
        return cls()

    def is_disabled(self) -> bool:
        return self.mode == EntryRecommendationMode.DISABLED.value or not self.enabled

    def is_recommendation_only(self) -> bool:
        return self.enabled and self.mode == EntryRecommendationMode.RECOMMENDATION_ONLY.value

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": CP12_ENTRY_RECOMMENDATION_VERSION,
            "enabled": self.enabled,
            "mode": self.mode,
            "source": self.source,
            "dry_run": self.dry_run,
            "write_artifacts": self.write_artifacts,
            "require_cp11_approval": self.require_cp11_approval,
            "require_final30_binding": self.require_final30_binding,
            "require_fact_packet_binding": self.require_fact_packet_binding,
            "require_session_binding": self.require_session_binding,
            "require_signed_verdict_binding": self.require_signed_verdict_binding,
            "require_python_veto_marker": self.require_python_veto_marker,
            "paperclip_entry_recommendation_enabled": self.is_recommendation_only(),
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
class PaperclipEntryRecommendationEvidence:
    evidence_id: str = ""
    timestamp: str = ""
    source: str = "fixture"

    cp11_decision: dict[str, Any] | None = None
    cp11_contract: dict[str, Any] | None = None
    cp11_safety_contract: dict[str, Any] | None = None
    cp11_status: str = "NO_REPORT"
    cp11_approved: bool = False
    cp11_unsafe_flags: list[str] = field(default_factory=list)
    cp11_blockers: list[str] = field(default_factory=list)
    cp11_warnings: list[str] = field(default_factory=list)

    final30_symbols: list[str] = field(default_factory=list)
    target_symbol: str = ""
    final30_hash: str = ""
    fact_packet_hash: str = ""
    session_id: str = ""
    trade_date: str = ""
    signed_verdict_id: str = ""
    signed_verdict_hash: str = ""
    verdict_validated: bool = False
    paperclip_votes_summary: dict[str, int] = field(default_factory=dict)

    missing_required_evidence: list[str] = field(default_factory=list)
    unsafe_flags: list[str] = field(default_factory=list)
    dangerous_flags: list[str] = field(default_factory=list)
    legacy_41_status: str = "IGNORED_FOR_RUNTIME_AUTHORITY"

    @classmethod
    def from_fixture(
        cls,
        cp11_status: str = "HUMAN_APPROVED_FOR_CP12_DESIGN_ONLY",
        cp11_approved: bool = True,
        final30_symbols: list[str] | None = None,
        target_symbol: str = "RELIANCE",
        final30_hash: str | None = None,
        fact_packet_hash: str | None = None,
        session_id: str | None = None,
        trade_date: str | None = None,
        signed_verdict_id: str | None = None,
        signed_verdict_hash: str | None = None,
        verdict_validated: bool = True,
        paperclip_votes_summary: dict[str, int] | None = None,
        missing_required_evidence: list[str] | None = None,
        unsafe_flags: list[str] | None = None,
        dangerous_flags: list[str] | None = None,
    ) -> PaperclipEntryRecommendationEvidence:
        default_symbols = ["RELIANCE", "TCS", "HDFCBANK"]
        default_hash = "abc123def456"
        default_session = "session-test-001"
        default_date = "2026-06-21"
        default_verdict_id = "verdict-test-001"
        default_verdict_hash = "verdict-hash-001"
        return cls(
            evidence_id=f"fixture-{uuid.uuid4().hex[:8]}",
            timestamp=datetime.now(timezone.utc).isoformat(),
            source="fixture",
            cp11_decision={
                "fixture": True,
                "status": cp11_status,
                "approved_for_cp12_design_only": cp11_approved,
                "design_id": "fixture-cp11-design",
            } if cp11_status not in ("NO_REPORT",) else None,
            cp11_contract={"fixture": True, "contract_id": "fixture-cp11-contract"} if cp11_status not in ("NO_REPORT",) else None,
            cp11_safety_contract={"fixture": True, "contract_id": "fixture-cp11-safety-contract"} if cp11_status not in ("NO_REPORT",) else None,
            cp11_status=cp11_status,
            cp11_approved=cp11_approved,
            final30_symbols=final30_symbols if final30_symbols is not None else list(default_symbols),
            target_symbol=target_symbol,
            final30_hash=final30_hash if final30_hash is not None else default_hash,
            fact_packet_hash=fact_packet_hash if fact_packet_hash is not None else default_hash,
            session_id=session_id if session_id is not None else default_session,
            trade_date=trade_date if trade_date is not None else default_date,
            signed_verdict_id=signed_verdict_id if signed_verdict_id is not None else default_verdict_id,
            signed_verdict_hash=signed_verdict_hash if signed_verdict_hash is not None else default_verdict_hash,
            verdict_validated=verdict_validated,
            paperclip_votes_summary=paperclip_votes_summary or {"ENTER": 5, "ABSTAIN": 2},
            missing_required_evidence=missing_required_evidence or [],
            unsafe_flags=unsafe_flags or [],
            dangerous_flags=dangerous_flags or [],
        )

    @property
    def has_cp11_approval(self) -> bool:
        return (
            self.cp11_status == "HUMAN_APPROVED_FOR_CP12_DESIGN_ONLY"
            and self.cp11_approved
            and not self.cp11_unsafe_flags
            and not self.cp11_blockers
        )

    def has_sufficient_preconditions(self) -> bool:
        if self.cp11_status in ("NO_REPORT", "INVALID_REPORT", "DISABLED_NOOP"):
            return False
        if self.missing_required_evidence:
            return False
        return True

    def has_cp11_rejection(self) -> bool:
        return self.cp11_status in (
            "HUMAN_REVIEW_REJECTED", "INSUFFICIENT_EVIDENCE",
            "BLOCKED_BY_SAFETY", "BLOCKED_BY_INVALID_EVIDENCE",
        )

    def has_cp11_unsafe_flags(self) -> bool:
        return bool(self.unsafe_flags) or bool(self.dangerous_flags)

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
            "cp11_status": self.cp11_status,
            "cp11_approved": self.cp11_approved,
            "cp11_unsafe_flags": list(self.cp11_unsafe_flags),
            "cp11_blockers": list(self.cp11_blockers),
            "cp11_warnings": list(self.cp11_warnings),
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
            "paperclip_votes_summary": dict(self.paperclip_votes_summary),
            "legacy_41_status": self.legacy_41_status,
        }


@dataclass
class PaperclipEntryRecommendation:
    recommendation_id: str = ""
    generated_at: str = ""
    mode: str = EntryRecommendationMode.DISABLED.value
    status: str = EntryRecommendationStatus.DISABLED_NOOP.value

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

    cp11_design_id: str = ""
    cp11_contract_id: str = ""
    cp11_safety_contract_id: str = ""

    recommendation_reason: str = ""
    confidence_score: float = 0.0
    risk_notes: str = ""

    python_veto_required: bool = True
    can_execute_order: bool = False
    can_submit_to_broker: bool = False
    can_mutate_runtime: bool = False
    can_wire_session_loop: bool = False

    dangerous_flags: list[str] = field(default_factory=list)
    blockers: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    evidence_summary: dict[str, Any] = field(default_factory=dict)

    recommended_next_step: str = RecommendationNextStep.KEEP_OBSERVING.value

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
        self.python_veto_required = True
        for flag in DANGEROUS_FLAGS:
            if hasattr(self, flag):
                setattr(self, flag, False)

    def to_dict(self) -> dict[str, Any]:
        self._force_safety_flags()
        return {
            "version": CP12_ENTRY_RECOMMENDATION_VERSION,
            "recommendation_id": self.recommendation_id,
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
            "cp11_design_id": self.cp11_design_id,
            "cp11_contract_id": self.cp11_contract_id,
            "cp11_safety_contract_id": self.cp11_safety_contract_id,
            "recommendation_reason": self.recommendation_reason,
            "confidence_score": self.confidence_score,
            "risk_notes": self.risk_notes,
            "python_veto_required": True,
            "can_execute_order": False,
            "can_submit_to_broker": False,
            "can_mutate_runtime": False,
            "can_wire_session_loop": False,
            "paperclip_entry_recommendation_enabled": (
                self.mode == EntryRecommendationMode.RECOMMENDATION_ONLY.value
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


def run_entry_recommendation(
    evidence: PaperclipEntryRecommendationEvidence,
    settings: PaperclipEntryRecommendationSettings | None = None,
    human_approve: bool = False,
    human_reject: bool = False,
) -> PaperclipEntryRecommendation:
    if settings is None:
        settings = PaperclipEntryRecommendationSettings.default_disabled()

    blockers = settings.validate()
    if blockers:
        return PaperclipEntryRecommendation(
            recommendation_id=str(uuid.uuid4()),
            generated_at=datetime.now(timezone.utc).isoformat(),
            mode=settings.mode,
            status=EntryRecommendationStatus.DISABLED_NOOP.value,
            recommended_next_step=RecommendationNextStep.FIX_EVIDENCE.value,
            blockers=blockers,
        )

    if settings.is_disabled():
        return PaperclipEntryRecommendation(
            recommendation_id=str(uuid.uuid4()),
            generated_at=datetime.now(timezone.utc).isoformat(),
            mode=settings.mode,
            status=EntryRecommendationStatus.DISABLED_NOOP.value,
            recommended_next_step=RecommendationNextStep.KEEP_OBSERVING.value,
        )

    rec = PaperclipEntryRecommendation(
        recommendation_id=str(uuid.uuid4()),
        generated_at=datetime.now(timezone.utc).isoformat(),
        mode=settings.mode,
        evidence_summary=evidence.to_dict(),
    )

    if not evidence.has_sufficient_preconditions():
        rec.status = EntryRecommendationStatus.INSUFFICIENT_PRECONDITIONS.value
        rec.recommended_next_step = RecommendationNextStep.FIX_EVIDENCE.value
        rec.blockers = list(evidence.missing_required_evidence)
        return _maybe_apply_human_actions(rec, human_approve, human_reject, evidence)

    if evidence.cp11_contract is None:
        rec.status = EntryRecommendationStatus.INSUFFICIENT_PRECONDITIONS.value
        rec.recommended_next_step = RecommendationNextStep.FIX_EVIDENCE.value
        rec.blockers = ["missing_cp11_contract"]
        return _maybe_apply_human_actions(rec, human_approve, human_reject, evidence)

    if evidence.cp11_safety_contract is None:
        rec.status = EntryRecommendationStatus.INSUFFICIENT_PRECONDITIONS.value
        rec.recommended_next_step = RecommendationNextStep.FIX_EVIDENCE.value
        rec.blockers = ["missing_cp11_safety_contract"]
        return _maybe_apply_human_actions(rec, human_approve, human_reject, evidence)

    if not all(isinstance(value, dict) for value in (
        evidence.cp11_decision,
        evidence.cp11_contract,
        evidence.cp11_safety_contract,
    )):
        rec.status = EntryRecommendationStatus.BLOCKED_BY_INVALID_EVIDENCE.value
        rec.recommended_next_step = RecommendationNextStep.FIX_EVIDENCE.value
        rec.blockers = ["malformed_cp11_evidence"]
        return _maybe_apply_human_actions(rec, human_approve, human_reject, evidence)

    raw_unsafe_flags = sorted(_unsafe_true_flags({
        "decision": evidence.cp11_decision,
        "contract": evidence.cp11_contract,
        "safety_contract": evidence.cp11_safety_contract,
    }))
    if raw_unsafe_flags:
        rec.status = EntryRecommendationStatus.BLOCKED_BY_SAFETY.value
        rec.recommended_next_step = RecommendationNextStep.FIX_EVIDENCE.value
        rec.blockers = [f"cp11_unsafe_flag:{flag}" for flag in raw_unsafe_flags]
        return _maybe_apply_human_actions(rec, human_approve, human_reject, evidence)

    cp11_validation = validate_cp11_evidence(
        evidence.cp11_decision,
        evidence.cp11_contract,
        evidence.cp11_safety_contract,
    )
    if cp11_validation["unsafe_flags"]:
        rec.status = EntryRecommendationStatus.BLOCKED_BY_SAFETY.value
        rec.recommended_next_step = RecommendationNextStep.FIX_EVIDENCE.value
        rec.blockers = list(cp11_validation["unsafe_flags"])
        return _maybe_apply_human_actions(rec, human_approve, human_reject, evidence)

    if evidence.has_cp11_unsafe_flags():
        rec.status = EntryRecommendationStatus.BLOCKED_BY_SAFETY.value
        rec.recommended_next_step = RecommendationNextStep.FIX_EVIDENCE.value
        rec.blockers = list(evidence.unsafe_flags + evidence.dangerous_flags)
        return _maybe_apply_human_actions(rec, human_approve, human_reject, evidence)

    if evidence.has_cp11_rejection():
        rec.status = EntryRecommendationStatus.BLOCKED_BY_CP11.value
        rec.recommended_next_step = RecommendationNextStep.FIX_EVIDENCE.value
        rec.blockers = [f"cp11_status:{evidence.cp11_status}"]
        return _maybe_apply_human_actions(rec, human_approve, human_reject, evidence)

    if not evidence.has_cp11_approval:
        rec.status = EntryRecommendationStatus.BLOCKED_BY_CP11.value
        rec.recommended_next_step = RecommendationNextStep.FIX_EVIDENCE.value
        rec.blockers = ["cp11_not_approved_for_cp12"]
        return _maybe_apply_human_actions(rec, human_approve, human_reject, evidence)

    if not cp11_validation["valid"]:
        rec.status = EntryRecommendationStatus.BLOCKED_BY_CP11.value
        rec.recommended_next_step = RecommendationNextStep.FIX_EVIDENCE.value
        rec.blockers = list(cp11_validation["blockers"] or ["cp11_validation_failed"])
        return _maybe_apply_human_actions(rec, human_approve, human_reject, evidence)

    if not evidence.cp11_decision:
        rec.status = EntryRecommendationStatus.INSUFFICIENT_PRECONDITIONS.value
        rec.recommended_next_step = RecommendationNextStep.FIX_EVIDENCE.value
        rec.blockers = ["missing_cp11_decision"]
        return _maybe_apply_human_actions(rec, human_approve, human_reject, evidence)

    f30_valid, f30_reason = evidence.has_valid_final30()
    if not f30_valid:
        rec.status = EntryRecommendationStatus.BLOCKED_BY_FINAL30.value
        rec.recommended_next_step = RecommendationNextStep.FIX_EVIDENCE.value
        rec.blockers = [f"final30:{f30_reason}"]
        return _maybe_apply_human_actions(rec, human_approve, human_reject, evidence)

    fp_valid, fp_reason = evidence.has_valid_fact_packet()
    if not fp_valid:
        rec.status = EntryRecommendationStatus.BLOCKED_BY_FACT_PACKET.value
        rec.recommended_next_step = RecommendationNextStep.FIX_EVIDENCE.value
        rec.blockers = [f"fact_packet:{fp_reason}"]
        return _maybe_apply_human_actions(rec, human_approve, human_reject, evidence)

    sv_valid, sv_reason = evidence.has_valid_signed_verdict()
    if not sv_valid:
        rec.status = EntryRecommendationStatus.BLOCKED_BY_SIGNED_VERDICT.value
        rec.recommended_next_step = RecommendationNextStep.FIX_EVIDENCE.value
        rec.blockers = [f"signed_verdict:{sv_reason}"]
        return _maybe_apply_human_actions(rec, human_approve, human_reject, evidence)

    rec.status = EntryRecommendationStatus.RECOMMENDATION_READY_FOR_PYTHON_VETO.value
    rec.recommended_next_step = RecommendationNextStep.REQUEST_PYTHON_VETO_REVIEW.value
    rec.symbol = evidence.target_symbol
    rec.side = "BUY"
    rec.final30_hash = evidence.final30_hash
    rec.final30_symbols_hash = evidence.final30_hash
    rec.fact_packet_hash = evidence.fact_packet_hash
    rec.session_id = evidence.session_id
    rec.trade_date = evidence.trade_date
    rec.signed_verdict_id = evidence.signed_verdict_id
    rec.signed_verdict_hash = evidence.signed_verdict_hash
    rec.cp11_design_id = str(evidence.cp11_decision.get("design_id", ""))
    rec.cp11_contract_id = str(evidence.cp11_contract.get("contract_id", ""))
    rec.cp11_safety_contract_id = str(evidence.cp11_safety_contract.get("contract_id", ""))
    rec.python_veto_required = True
    rec.recommendation_reason = "Entry recommendation ready for Python veto review"
    rec.confidence_score = 0.7
    rec.risk_notes = "Advisory metadata only. No execution authority."

    return _maybe_apply_human_actions(rec, human_approve, human_reject, evidence)


def _maybe_apply_human_actions(
    rec: PaperclipEntryRecommendation,
    human_approve: bool,
    human_reject: bool,
    evidence: PaperclipEntryRecommendationEvidence,
) -> PaperclipEntryRecommendation:
    if human_reject:
        rec.status = EntryRecommendationStatus.RECOMMENDATION_REJECTED.value
        rec.recommended_next_step = RecommendationNextStep.KEEP_OBSERVING.value
        rec.blockers = ["human_review_rejected"]
        rec.evidence_summary = evidence.to_dict()
        return rec

    if human_approve:
        if rec.status == EntryRecommendationStatus.RECOMMENDATION_READY_FOR_PYTHON_VETO.value:
            rec.recommended_next_step = RecommendationNextStep.REQUEST_PYTHON_VETO_REVIEW.value
            rec.warnings.append("human_approval_recorded_python_veto_still_required")
        else:
            rec.warnings.append("human_approve_without_recommendation_ready")
        rec.evidence_summary = evidence.to_dict()
        return rec

    return rec
