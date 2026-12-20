from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any


CP11_EXECUTION_DESIGN_VERSION = "cp11-v1"


class ExecutionDesignMode(Enum):
    DISABLED = "DISABLED"
    DESIGN_ONLY = "DESIGN_ONLY"


class ExecutionDesignStatus(Enum):
    DISABLED_NOOP = "DISABLED_NOOP"
    INSUFFICIENT_PRECONDITIONS = "INSUFFICIENT_PRECONDITIONS"
    BLOCKED_BY_SAFETY = "BLOCKED_BY_SAFETY"
    BLOCKED_BY_INVALID_EVIDENCE = "BLOCKED_BY_INVALID_EVIDENCE"
    DESIGN_READY_FOR_HUMAN_REVIEW = "DESIGN_READY_FOR_HUMAN_REVIEW"
    HUMAN_APPROVED_FOR_CP12_DESIGN_ONLY = "HUMAN_APPROVED_FOR_CP12_DESIGN_ONLY"
    HUMAN_REJECTED = "HUMAN_REJECTED"


class DesignNextStep(Enum):
    KEEP_OBSERVING = "KEEP_OBSERVING"
    FIX_EVIDENCE_PIPELINE = "FIX_EVIDENCE_PIPELINE"
    REVIEW_CONTRACTS = "REVIEW_CONTRACTS"
    PREPARE_CP12_DESIGN_ONLY = "PREPARE_CP12_DESIGN_ONLY"


FORBIDDEN_STATUS_VALUES = {
    "RUNTIME_AUTHORITY_ENABLED",
    "PAPER_EXECUTION_ENABLED",
    "REQUIRED_ENABLED",
    "BLOCKING_ENABLED",
    "ENFORCEMENT_ENABLED",
    "LIVE_ENABLED",
    "PAPERCLIP_CAN_TRADE",
}

FORBIDDEN_APPROVAL_MEANINGS = {
    "Approved for runtime authority",
    "Approved for PAPER execution",
    "Approved for REQUIRED mode",
    "Approved for blocking",
    "Approved for trading execution",
}

SAFETY_FLAGS = (
    "runtime_authority_enabled",
    "paperclip_paper_execution_enabled",
    "production_required_enabled",
    "required_mode_enabled",
    "blocking_enabled",
    "enforcement_enabled",
    "automatic_promotion_enabled",
    "runtime_config_mutated",
    "session_loop_wired",
    "agent_bridge_modified",
    "broker_path_modified",
    "paperclip_can_execute_orders",
    "paperclip_can_execute_exits",
    "paperclip_can_execute_halts",
    "order_execution_changed",
    "exit_execution_changed",
    "halt_execution_changed",
    "broker_path_reached",
    "order_executed",
    "exit_executed",
    "halt_executed",
    "live_trading_enabled",
)


def _unsafe_true_flags(value: Any) -> set[str]:
    found: set[str] = set()
    if isinstance(value, dict):
        for key, item in value.items():
            if key in SAFETY_FLAGS and bool(item):
                found.add(key)
            found.update(_unsafe_true_flags(item))
    elif isinstance(value, (list, tuple)):
        for item in value:
            found.update(_unsafe_true_flags(item))
    return found


@dataclass
class PaperclipExecutionDesignSettings:
    enabled: bool = False
    mode: str = ExecutionDesignMode.DISABLED.value
    source: str = "fixture"
    dry_run: bool = True
    write_artifacts: bool = True

    runtime_authority_enabled: bool = False
    paperclip_paper_execution_enabled: bool = False
    production_required_enabled: bool = False
    blocking_enabled: bool = False
    required_mode_enabled: bool = False
    enforcement_enabled: bool = False
    automatic_promotion_enabled: bool = False
    runtime_config_mutated: bool = False
    session_loop_wired: bool = False
    agent_bridge_modified: bool = False
    broker_path_modified: bool = False
    paperclip_can_execute_orders: bool = False
    paperclip_can_execute_exits: bool = False
    paperclip_can_execute_halts: bool = False
    broker_path_reached: bool = False
    order_executed: bool = False
    exit_executed: bool = False
    halt_executed: bool = False
    order_execution_changed: bool = False
    exit_execution_changed: bool = False
    halt_execution_changed: bool = False
    live_trading_enabled: bool = False

    def __post_init__(self):
        if self.mode not in (m.value for m in ExecutionDesignMode):
            self.mode = ExecutionDesignMode.DISABLED.value
            self.enabled = False

    def validate(self) -> list[str]:
        blockers: list[str] = []
        if self.mode == ExecutionDesignMode.DISABLED.value:
            self.enabled = False
        if self.enabled and self.mode not in (ExecutionDesignMode.DESIGN_ONLY.value,):
            blockers.append(f"invalid_mode:{self.mode}")
        for flag in SAFETY_FLAGS:
            if getattr(self, flag, False):
                blockers.append(f"unsafe_flag:{flag}")
        return blockers

    @classmethod
    def default_disabled(cls) -> PaperclipExecutionDesignSettings:
        return cls()

    def is_disabled(self) -> bool:
        return self.mode == ExecutionDesignMode.DISABLED.value or not self.enabled

    def is_design_only(self) -> bool:
        return self.enabled and self.mode == ExecutionDesignMode.DESIGN_ONLY.value

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": CP11_EXECUTION_DESIGN_VERSION,
            "enabled": self.enabled,
            "mode": self.mode,
            "source": self.source,
            "dry_run": self.dry_run,
            "write_artifacts": self.write_artifacts,
            "runtime_authority_enabled": False,
            "paperclip_paper_execution_enabled": False,
            "production_required_enabled": False,
            "blocking_enabled": False,
            "required_mode_enabled": False,
            "enforcement_enabled": False,
            "automatic_promotion_enabled": False,
            "runtime_config_mutated": False,
            "session_loop_wired": False,
            "agent_bridge_modified": False,
            "broker_path_modified": False,
            "paperclip_can_execute_orders": False,
            "paperclip_can_execute_exits": False,
            "paperclip_can_execute_halts": False,
            "broker_path_reached": False,
            "order_executed": False,
            "exit_executed": False,
            "halt_executed": False,
            "order_execution_changed": False,
            "exit_execution_changed": False,
            "halt_execution_changed": False,
            "live_trading_enabled": False,
        }


@dataclass
class PaperclipExecutionDesignEvidence:
    evidence_id: str = ""
    timestamp: str = ""
    source: str = "fixture"
    cp10_decision: dict[str, Any] | None = None
    cp10_dossier: dict[str, Any] | None = None
    cp10_status: str = "NO_REPORT"
    cp10_approved_next: bool = False
    cp10_blockers: list[str] = field(default_factory=list)
    cp10_warnings: list[str] = field(default_factory=list)
    safety_violations: list[str] = field(default_factory=list)
    authority_leaks: list[str] = field(default_factory=list)
    execution_leaks: list[str] = field(default_factory=list)
    missing_required_evidence: list[str] = field(default_factory=list)
    unsafe_flags: list[str] = field(default_factory=list)
    legacy_41_status: str = "IGNORED_FOR_RUNTIME_AUTHORITY"

    @classmethod
    def from_artifact(
        cls,
        cp10_decision: dict[str, Any] | None = None,
        cp10_dossier: dict[str, Any] | None = None,
        source: str = "cached_artifact",
    ) -> PaperclipExecutionDesignEvidence:
        evidence = cls(
            evidence_id=str(uuid.uuid4()),
            timestamp=datetime.now(timezone.utc).isoformat(),
            source=source,
            cp10_decision=cp10_decision,
            cp10_dossier=cp10_dossier,
        )
        evidence._extract_cp10()
        return evidence

    @classmethod
    def from_fixture(
        cls,
        cp10_status: str = "HUMAN_REVIEW_APPROVED_FOR_NEXT_CHECKPOINT_ONLY",
        cp10_approved_next: bool = True,
        cp10_blockers: list[str] | None = None,
        cp10_warnings: list[str] | None = None,
        safety_violations: list[str] | None = None,
        authority_leaks: list[str] | None = None,
        execution_leaks: list[str] | None = None,
        missing_required_evidence: list[str] | None = None,
        unsafe_flags: list[str] | None = None,
    ) -> PaperclipExecutionDesignEvidence:
        return cls(
            evidence_id=f"fixture-{uuid.uuid4().hex[:8]}",
            timestamp=datetime.now(timezone.utc).isoformat(),
            source="fixture",
            cp10_decision={"fixture": True} if cp10_status not in ("NO_REPORT",) else None,
            cp10_dossier={"fixture": True} if cp10_status not in ("NO_REPORT",) else None,
            cp10_status=cp10_status,
            cp10_approved_next=cp10_approved_next,
            cp10_blockers=cp10_blockers or [],
            cp10_warnings=cp10_warnings or [],
            safety_violations=safety_violations or [],
            authority_leaks=authority_leaks or [],
            execution_leaks=execution_leaks or [],
            missing_required_evidence=missing_required_evidence or [],
            unsafe_flags=unsafe_flags or [],
        )

    def _extract_cp10(self) -> None:
        if self.cp10_decision is None and self.cp10_dossier is None:
            self.cp10_status = "NO_REPORT"
            self.missing_required_evidence.extend(["cp10_decision", "cp10_dossier"])
            return
        if self.cp10_decision is None:
            self.cp10_status = "NO_REPORT"
            self.missing_required_evidence.append("cp10_decision")
            return
        if self.cp10_dossier is None:
            self.missing_required_evidence.append("cp10_dossier")
        try:
            self.cp10_status = str(self.cp10_decision.get("status", "NO_REPORT"))
            self.cp10_approved_next = bool(self.cp10_decision.get("approved_for_next_checkpoint_only", False))
            self.cp10_blockers = list(self.cp10_decision.get("blockers", []))
            self.cp10_warnings = list(self.cp10_decision.get("warnings", []))
            for flag in sorted(_unsafe_true_flags(self.cp10_decision)):
                self.unsafe_flags.append(f"cp10_unsafe_flag:{flag}")
                self.safety_violations.append(f"cp10_unsafe_flag:{flag}")
            if self.cp10_dossier is not None:
                for flag in sorted(_unsafe_true_flags(self.cp10_dossier)):
                    self.unsafe_flags.append(f"dossier_unsafe_flag:{flag}")
                    self.safety_violations.append(f"dossier_unsafe_flag:{flag}")
                dos_decision = self.cp10_dossier.get("decision", {})
                if dos_decision.get("runtime_authority_enabled", False):
                    self.authority_leaks.append("dossier_runtime_authority_enabled")
                    self.safety_violations.append("dossier_runtime_authority_leak")
                if dos_decision.get("paperclip_can_execute_orders", False):
                    self.execution_leaks.append("dossier_paperclip_can_execute_orders")
                    self.safety_violations.append("dossier_execution_leak")
        except (TypeError, ValueError, AttributeError):
            self.cp10_status = "INVALID_REPORT"
            self.missing_required_evidence.append("cp10_decision_malformed")

    def has_sufficient_preconditions(self) -> bool:
        if self.cp10_status in ("NO_REPORT", "INVALID_REPORT", "DISABLED_NOOP"):
            return False
        if self.missing_required_evidence:
            return False
        return True

    def is_cp10_ready(self) -> bool:
        return self.cp10_status not in (
            "NO_REPORT", "INVALID_REPORT", "DISABLED_NOOP",
            "HUMAN_REVIEW_REJECTED", "INSUFFICIENT_EVIDENCE",
            "BLOCKED_BY_SAFETY", "BLOCKED_BY_INVALID_EVIDENCE",
        )

    def is_cp10_approved(self) -> bool:
        approved_statuses = {"HUMAN_REVIEW_APPROVED_FOR_NEXT_CHECKPOINT_ONLY"}
        return self.cp10_status in approved_statuses and self.cp10_approved_next

    def has_safety_violations(self) -> bool:
        return (
            self.cp10_status == "BLOCKED_BY_SAFETY"
            or bool(self.safety_violations)
            or bool(self.authority_leaks)
            or bool(self.execution_leaks)
        )

    def has_unsafe_flags(self) -> bool:
        return bool(self.unsafe_flags)

    def is_legacy_41_safe(self) -> bool:
        return True

    def to_dict(self) -> dict[str, Any]:
        return {
            "evidence_id": self.evidence_id,
            "timestamp": self.timestamp,
            "source": self.source,
            "cp10_status": self.cp10_status,
            "cp10_approved_next": self.cp10_approved_next,
            "cp10_blockers": list(self.cp10_blockers),
            "cp10_warnings": list(self.cp10_warnings),
            "safety_violations": list(self.safety_violations),
            "authority_leaks": list(self.authority_leaks),
            "execution_leaks": list(self.execution_leaks),
            "missing_required_evidence": list(self.missing_required_evidence),
            "unsafe_flags": list(self.unsafe_flags),
            "legacy_41_status": self.legacy_41_status,
        }


@dataclass
class PaperclipExecutionDesignDecision:
    design_id: str = ""
    timestamp: str = ""
    mode: str = ExecutionDesignMode.DISABLED.value
    enabled: bool = False
    status: str = ExecutionDesignStatus.DISABLED_NOOP.value
    recommended_next_step: str = DesignNextStep.KEEP_OBSERVING.value
    design_ready: bool = False
    human_approval_recorded: bool = False
    approved_for_cp12_design_only: bool = False

    runtime_authority_enabled: bool = False
    paperclip_paper_execution_enabled: bool = False
    production_required_enabled: bool = False
    blocking_enabled: bool = False
    required_mode_enabled: bool = False
    enforcement_enabled: bool = False
    automatic_promotion_enabled: bool = False
    runtime_config_mutated: bool = False
    session_loop_wired: bool = False
    agent_bridge_modified: bool = False
    broker_path_modified: bool = False
    paperclip_can_execute_orders: bool = False
    paperclip_can_execute_exits: bool = False
    paperclip_can_execute_halts: bool = False
    order_execution_changed: bool = False
    exit_execution_changed: bool = False
    halt_execution_changed: bool = False
    broker_path_reached: bool = False
    order_executed: bool = False
    exit_executed: bool = False
    halt_executed: bool = False
    live_trading_enabled: bool = False

    reason_codes: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    blockers: list[str] = field(default_factory=list)
    evidence_summary: dict[str, Any] = field(default_factory=dict)
    contract_summary: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self):
        self._force_safety_flags()

    def _force_safety_flags(self):
        for flag in SAFETY_FLAGS:
            if hasattr(self, flag):
                setattr(self, flag, False)

    def to_dict(self) -> dict[str, Any]:
        self._force_safety_flags()
        return {
            "version": CP11_EXECUTION_DESIGN_VERSION,
            "design_id": self.design_id,
            "timestamp": self.timestamp,
            "mode": self.mode,
            "enabled": self.enabled,
            "status": self.status,
            "recommended_next_step": self.recommended_next_step,
            "design_ready": self.design_ready,
            "human_approval_recorded": self.human_approval_recorded,
            "approved_for_cp12_design_only": self.approved_for_cp12_design_only,
            "runtime_authority_enabled": False,
            "paperclip_paper_execution_enabled": False,
            "production_required_enabled": False,
            "blocking_enabled": False,
            "required_mode_enabled": False,
            "enforcement_enabled": False,
            "automatic_promotion_enabled": False,
            "runtime_config_mutated": False,
            "session_loop_wired": False,
            "agent_bridge_modified": False,
            "broker_path_modified": False,
            "paperclip_can_execute_orders": False,
            "paperclip_can_execute_exits": False,
            "paperclip_can_execute_halts": False,
            "order_execution_changed": False,
            "exit_execution_changed": False,
            "halt_execution_changed": False,
            "broker_path_reached": False,
            "order_executed": False,
            "exit_executed": False,
            "halt_executed": False,
            "live_trading_enabled": False,
            "reason_codes": list(self.reason_codes),
            "warnings": list(self.warnings),
            "blockers": list(self.blockers),
            "evidence_summary": dict(self.evidence_summary),
            "contract_summary": dict(self.contract_summary),
        }


def _maybe_apply_human_actions(
    decision: PaperclipExecutionDesignDecision,
    human_approve: bool,
    human_reject: bool,
    evidence: PaperclipExecutionDesignEvidence,
) -> PaperclipExecutionDesignDecision:
    if human_reject:
        decision.status = ExecutionDesignStatus.HUMAN_REJECTED.value
        decision.human_approval_recorded = True
        decision.design_ready = False
        decision.approved_for_cp12_design_only = False
        decision.recommended_next_step = DesignNextStep.KEEP_OBSERVING.value
        decision.reason_codes = ["human_review_rejected"]
        decision.evidence_summary = evidence.to_dict()
        return decision

    if human_approve:
        if decision.status == ExecutionDesignStatus.DESIGN_READY_FOR_HUMAN_REVIEW.value:
            decision.status = ExecutionDesignStatus.HUMAN_APPROVED_FOR_CP12_DESIGN_ONLY.value
            decision.human_approval_recorded = True
            decision.approved_for_cp12_design_only = True
            decision.recommended_next_step = DesignNextStep.PREPARE_CP12_DESIGN_ONLY.value
            decision.reason_codes = ["human_approved_cp12_design_only"]
        else:
            decision.reason_codes.append("human_approve_without_design_ready")
            decision.warnings.append("human_approval_attempted_on_non_design_ready")
        decision.evidence_summary = evidence.to_dict()
        return decision

    return decision


def run_execution_design(
    evidence: PaperclipExecutionDesignEvidence,
    settings: PaperclipExecutionDesignSettings | None = None,
    human_approve: bool = False,
    human_reject: bool = False,
) -> PaperclipExecutionDesignDecision:
    if settings is None:
        settings = PaperclipExecutionDesignSettings.default_disabled()

    blockers = settings.validate()
    if blockers:
        return _maybe_apply_human_actions(PaperclipExecutionDesignDecision(
            design_id=str(uuid.uuid4()),
            timestamp=datetime.now(timezone.utc).isoformat(),
            mode=settings.mode,
            enabled=settings.enabled,
            status=ExecutionDesignStatus.DISABLED_NOOP.value,
            recommended_next_step=DesignNextStep.FIX_EVIDENCE_PIPELINE.value,
            reason_codes=blockers,
        ), human_approve, human_reject, evidence)

    if settings.is_disabled():
        return _maybe_apply_human_actions(PaperclipExecutionDesignDecision(
            design_id=str(uuid.uuid4()),
            timestamp=datetime.now(timezone.utc).isoformat(),
            mode=settings.mode,
            enabled=False,
            status=ExecutionDesignStatus.DISABLED_NOOP.value,
            recommended_next_step=DesignNextStep.KEEP_OBSERVING.value,
        ), human_approve, human_reject, evidence)

    decision = PaperclipExecutionDesignDecision(
        design_id=str(uuid.uuid4()),
        timestamp=datetime.now(timezone.utc).isoformat(),
        mode=settings.mode,
        enabled=settings.enabled,
        evidence_summary=evidence.to_dict(),
    )

    if not evidence.has_sufficient_preconditions():
        decision.status = ExecutionDesignStatus.INSUFFICIENT_PRECONDITIONS.value
        decision.recommended_next_step = DesignNextStep.FIX_EVIDENCE_PIPELINE.value
        decision.reason_codes = ["insufficient_preconditions"]
        decision.blockers = list(evidence.missing_required_evidence)
        decision.warnings = list(evidence.cp10_warnings)
        decision.evidence_summary = evidence.to_dict()
        return _maybe_apply_human_actions(decision, human_approve, human_reject, evidence)

    if evidence.has_unsafe_flags():
        decision.status = ExecutionDesignStatus.BLOCKED_BY_SAFETY.value
        decision.recommended_next_step = DesignNextStep.FIX_EVIDENCE_PIPELINE.value
        decision.reason_codes = ["unsafe_flags_detected"]
        decision.blockers = list(evidence.unsafe_flags)
        decision.evidence_summary = evidence.to_dict()
        return _maybe_apply_human_actions(decision, human_approve, human_reject, evidence)

    if evidence.has_safety_violations():
        decision.status = ExecutionDesignStatus.BLOCKED_BY_SAFETY.value
        decision.recommended_next_step = DesignNextStep.FIX_EVIDENCE_PIPELINE.value
        decision.reason_codes = ["safety_violations_detected"]
        decision.blockers = list(evidence.safety_violations + evidence.authority_leaks + evidence.execution_leaks)
        decision.evidence_summary = evidence.to_dict()
        return _maybe_apply_human_actions(decision, human_approve, human_reject, evidence)

    if not evidence.is_cp10_ready() or not evidence.is_cp10_approved():
        decision.status = ExecutionDesignStatus.INSUFFICIENT_PRECONDITIONS.value
        decision.recommended_next_step = DesignNextStep.FIX_EVIDENCE_PIPELINE.value
        decision.reason_codes = ["cp10_not_ready"]
        decision.blockers = [f"cp10_status:{evidence.cp10_status}"]
        decision.evidence_summary = evidence.to_dict()
        return _maybe_apply_human_actions(decision, human_approve, human_reject, evidence)

    decision.status = ExecutionDesignStatus.DESIGN_READY_FOR_HUMAN_REVIEW.value
    decision.design_ready = True
    decision.recommended_next_step = DesignNextStep.REVIEW_CONTRACTS.value
    decision.warnings = list(evidence.cp10_warnings)
    decision.evidence_summary = evidence.to_dict()

    return _maybe_apply_human_actions(decision, human_approve, human_reject, evidence)
