from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any


CP10_HUMAN_REVIEW_VERSION = "cp10-v1"


class HumanReviewMode(Enum):
    DISABLED = "DISABLED"
    REVIEW_ONLY = "REVIEW_ONLY"


class HumanReviewStatus(Enum):
    DISABLED_NOOP = "DISABLED_NOOP"
    INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE"
    BLOCKED_BY_SAFETY = "BLOCKED_BY_SAFETY"
    BLOCKED_BY_INVALID_EVIDENCE = "BLOCKED_BY_INVALID_EVIDENCE"
    REVIEW_READY = "REVIEW_READY"
    HUMAN_REVIEW_REJECTED = "HUMAN_REVIEW_REJECTED"
    HUMAN_REVIEW_APPROVED_FOR_NEXT_CHECKPOINT_ONLY = "HUMAN_REVIEW_APPROVED_FOR_NEXT_CHECKPOINT_ONLY"


class RecommendedNextStep(Enum):
    KEEP_OBSERVING = "KEEP_OBSERVING"
    FIX_EVIDENCE_PIPELINE = "FIX_EVIDENCE_PIPELINE"
    HUMAN_REVIEW_REQUIRED = "HUMAN_REVIEW_REQUIRED"
    PREPARE_CP11_DESIGN_ONLY = "PREPARE_CP11_DESIGN_ONLY"


FORBIDDEN_STATUS_VALUES = {
    "PROMOTED_TO_RUNTIME_AUTHORITY",
    "REQUIRED_ENABLED",
    "BLOCKING_ENABLED",
    "ENFORCEMENT_ENABLED",
    "LIVE_ENABLED",
    "PAPERCLIP_CAN_TRADE",
}

FORBIDDEN_APPROVAL_MEANINGS = {
    "Approved for runtime authority",
    "Approved for REQUIRED mode",
    "Approved for blocking",
    "Approved for trading execution",
}

SAFETY_FLAGS = (
    "runtime_authority_enabled",
    "production_required_enabled",
    "required_mode_enabled",
    "blocking_enabled",
    "enforcement_enabled",
    "automatic_promotion_enabled",
    "runtime_config_mutated",
    "session_loop_wired",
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
class PaperclipHumanReviewSettings:
    enabled: bool = False
    mode: str = HumanReviewMode.DISABLED.value
    source: str = "fixture"
    dry_run: bool = True
    write_artifacts: bool = True

    runtime_authority_enabled: bool = False
    production_required_enabled: bool = False
    blocking_enabled: bool = False
    required_mode_enabled: bool = False
    enforcement_enabled: bool = False
    automatic_promotion_enabled: bool = False
    runtime_config_mutated: bool = False
    session_loop_wired: bool = False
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

    def __post_init__(self):
        if self.mode not in (m.value for m in HumanReviewMode):
            self.mode = HumanReviewMode.DISABLED.value
            self.enabled = False

    def validate(self) -> list[str]:
        blockers: list[str] = []
        if self.mode == HumanReviewMode.DISABLED.value:
            self.enabled = False
        if self.enabled and self.mode not in (HumanReviewMode.REVIEW_ONLY.value,):
            blockers.append(f"invalid_mode:{self.mode}")
        for flag in SAFETY_FLAGS:
            if getattr(self, flag, False):
                blockers.append(f"unsafe_flag:{flag}")
        return blockers

    @classmethod
    def default_disabled(cls) -> PaperclipHumanReviewSettings:
        return cls()

    def is_disabled(self) -> bool:
        return self.mode == HumanReviewMode.DISABLED.value or not self.enabled

    def is_review_only(self) -> bool:
        return self.enabled and self.mode == HumanReviewMode.REVIEW_ONLY.value

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": CP10_HUMAN_REVIEW_VERSION,
            "enabled": self.enabled,
            "mode": self.mode,
            "source": self.source,
            "dry_run": self.dry_run,
            "write_artifacts": self.write_artifacts,
            "runtime_authority_enabled": False,
            "production_required_enabled": False,
            "blocking_enabled": False,
            "required_mode_enabled": False,
            "enforcement_enabled": False,
            "automatic_promotion_enabled": False,
            "runtime_config_mutated": False,
            "session_loop_wired": False,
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
        }


@dataclass
class HumanReviewEvidence:
    evidence_id: str = ""
    timestamp: str = ""
    source: str = "fixture"
    cp8_report: dict[str, Any] | None = None
    cp9_report: dict[str, Any] | None = None
    cp8_status: str = "NO_REPORT"
    cp9_status: str = "NO_REPORT"
    cp8_sample_size: int = 0
    cp9_observation_count: int = 0
    cp8_governance_status: str = "NO_REPORT"
    cp9_governance_status: str = "NO_REPORT"
    cp8_blockers: list[str] = field(default_factory=list)
    cp9_blockers: list[str] = field(default_factory=list)
    cp8_warnings: list[str] = field(default_factory=list)
    cp9_warnings: list[str] = field(default_factory=list)
    safety_violations: list[str] = field(default_factory=list)
    authority_leaks: list[str] = field(default_factory=list)
    execution_leaks: list[str] = field(default_factory=list)
    missing_required_evidence: list[str] = field(default_factory=list)
    legacy_41_status: str = "IGNORED_FOR_RUNTIME_AUTHORITY"
    final30_evidence_present: bool = False
    fact_packet_evidence_present: bool = False
    candidate_binding_evidence_present: bool = False

    @classmethod
    def from_artifact(cls, cp8_report: dict[str, Any] | None = None,
                      cp9_report: dict[str, Any] | None = None,
                      source: str = "cached_artifact") -> HumanReviewEvidence:
        evidence = cls(
            evidence_id=str(uuid.uuid4()),
            timestamp=datetime.now(timezone.utc).isoformat(),
            source=source,
            cp8_report=cp8_report,
            cp9_report=cp9_report,
        )
        evidence._extract_cp8()
        evidence._extract_cp9()
        return evidence

    @classmethod
    def from_fixture(cls, cp8_status: str = "REVIEW_READY",
                     cp9_status: str = "OBSERVATION_READY",
                     cp8_sample_size: int = 50,
                     cp9_observation_count: int = 30,
                     cp8_governance_status: str = "READY_FOR_HUMAN_REVIEW",
                     cp9_governance_status: str = "ELIGIBLE",
                     cp8_blockers: list[str] | None = None,
                     cp9_blockers: list[str] | None = None,
                     cp8_warnings: list[str] | None = None,
                     cp9_warnings: list[str] | None = None,
                     safety_violations: list[str] | None = None,
                     authority_leaks: list[str] | None = None,
                     execution_leaks: list[str] | None = None,
                     missing_required_evidence: list[str] | None = None,
                     final30_evidence_present: bool = True,
                     fact_packet_evidence_present: bool = True,
                     candidate_binding_evidence_present: bool = True,
                     ) -> HumanReviewEvidence:
        return cls(
            evidence_id=f"fixture-{uuid.uuid4().hex[:8]}",
            timestamp=datetime.now(timezone.utc).isoformat(),
            source="fixture",
            cp8_report={"fixture": True} if cp8_status not in ("NO_REPORT",) else None,
            cp9_report={"fixture": True} if cp9_status not in ("NO_REPORT",) else None,
            cp8_status=cp8_status,
            cp9_status=cp9_status,
            cp8_sample_size=cp8_sample_size,
            cp9_observation_count=cp9_observation_count,
            cp8_governance_status=cp8_governance_status,
            cp9_governance_status=cp9_governance_status,
            cp8_blockers=cp8_blockers or [],
            cp9_blockers=cp9_blockers or [],
            cp8_warnings=cp8_warnings or [],
            cp9_warnings=cp9_warnings or [],
            safety_violations=safety_violations or [],
            authority_leaks=authority_leaks or [],
            execution_leaks=execution_leaks or [],
            missing_required_evidence=missing_required_evidence or [],
            final30_evidence_present=final30_evidence_present,
            fact_packet_evidence_present=fact_packet_evidence_present,
            candidate_binding_evidence_present=candidate_binding_evidence_present,
        )

    def _extract_cp8(self) -> None:
        if self.cp8_report is None:
            self.cp8_status = "NO_REPORT"
            self.missing_required_evidence.append("cp8_report")
            return
        try:
            summary = self.cp8_report.get("summary", {})
            governance = self.cp8_report.get("governance_decision", {})
            self.cp8_status = self.cp8_report.get("cp8_status", summary.get("status", "NO_REPORT"))
            if isinstance(self.cp8_status, dict):
                self.cp8_status = self.cp8_status.get("value", self.cp8_status.get("status", "NO_REPORT"))
            self.cp8_sample_size = summary.get("event_count", 0)
            self.cp8_governance_status = str(governance.get("status", "NO_REPORT"))
            self.cp8_blockers = list(summary.get("promotion_blockers", governance.get("blockers", [])))
            self.cp8_warnings = list(summary.get("warnings", governance.get("warnings", [])))
            if summary.get("authority_leak_count", 0) > 0:
                self.authority_leaks.append(f"cp8_authority_leaks:{summary.get('authority_leak_count', 0)}")
                self.safety_violations.append("cp8_authority_leak_detected")
            if summary.get("execution_leak_count", 0) > 0:
                self.execution_leaks.append(f"cp8_execution_leaks:{summary.get('execution_leak_count', 0)}")
                self.safety_violations.append("cp8_execution_leak_detected")
            if summary.get("safety_violation_count", 0) > 0:
                self.safety_violations.append(f"cp8_safety_violations:{summary.get('safety_violation_count', 0)}")
            if summary.get("binding_anomaly_count", 0) > 0:
                self.safety_violations.append(f"cp8_binding_anomalies:{summary.get('binding_anomaly_count', 0)}")
            for flag in sorted(_unsafe_true_flags(self.cp8_report)):
                self.safety_violations.append(f"cp8_unsafe_flag:{flag}")
            self.fact_packet_evidence_present = True
            self.candidate_binding_evidence_present = summary.get("binding_anomaly_count", 0) == 0
        except (TypeError, ValueError, AttributeError):
            self.cp8_status = "INVALID_REPORT"
            self.missing_required_evidence.append("cp8_report_malformed")

    def _extract_cp9(self) -> None:
        if self.cp9_report is None:
            self.cp9_status = "NO_REPORT"
            self.missing_required_evidence.append("cp9_report")
            return
        try:
            self.cp9_status = str(self.cp9_report.get("status", self.cp9_report.get("observation_status", "NO_REPORT")))
            self.cp9_observation_count = self.cp9_report.get("evaluation_event_count", 0)
            self.cp9_governance_status = str(self.cp9_report.get("governance_status", "NO_REPORT"))
            self.cp9_blockers = list(self.cp9_report.get("blockers", self.cp9_report.get("observation_blockers", [])))
            self.cp9_warnings = list(self.cp9_report.get("warnings", self.cp9_report.get("observation_warnings", [])))
            if "SAFETY_VIOLATION" in self.cp9_status.upper():
                self.safety_violations.append("cp9_safety_violation_observed")
            if self.cp9_report.get("would_block_if_enforced", False):
                self.safety_violations.append("cp9_would_block_if_enforced")
            for flag in sorted(_unsafe_true_flags(self.cp9_report)):
                self.safety_violations.append(f"cp9_unsafe_flag:{flag}")
            self.final30_evidence_present = True
        except (TypeError, ValueError, AttributeError):
            self.cp9_status = "INVALID_REPORT"
            self.missing_required_evidence.append("cp9_report_malformed")

    def has_sufficient_evidence(self) -> bool:
        if self.cp8_status in ("NO_REPORT", "INVALID_REPORT"):
            return False
        if self.cp9_status in ("NO_REPORT", "INVALID_REPORT"):
            return False
        if self.cp8_sample_size == 0 and self.cp9_observation_count == 0:
            if self.cp8_status == "NO_REPORT" or self.cp9_status == "NO_REPORT":
                return False
        return True

    def has_safety_violations(self) -> bool:
        return len(self.safety_violations) > 0 or len(self.authority_leaks) > 0 or len(self.execution_leaks) > 0

    def is_cp8_eligible(self) -> bool:
        gs = self.cp8_governance_status.upper().strip()
        if "NOT_ELIGIBLE" in gs or "NO_REPORT" in gs or "INVALID" in gs:
            return False
        eligible_keywords = {"READY_FOR_HUMAN_REVIEW", "ELIGIBLE", "READY_FOR_NEXT_CHECKPOINT"}
        for ek in eligible_keywords:
            if ek in gs:
                return True
        return False

    def is_cp9_clean(self) -> bool:
        if len(self.safety_violations) > 0:
            return False
        if "SAFETY_VIOLATION" in self.cp9_status.upper():
            return False
        return True

    def has_low_sample(self) -> bool:
        return self.cp8_sample_size < 10

    def is_legacy_41_safe(self) -> bool:
        return True

    def to_dict(self) -> dict[str, Any]:
        return {
            "evidence_id": self.evidence_id,
            "timestamp": self.timestamp,
            "source": self.source,
            "cp8_status": self.cp8_status,
            "cp9_status": self.cp9_status,
            "cp8_sample_size": self.cp8_sample_size,
            "cp9_observation_count": self.cp9_observation_count,
            "cp8_governance_status": self.cp8_governance_status,
            "cp9_governance_status": self.cp9_governance_status,
            "cp8_blockers": list(self.cp8_blockers),
            "cp9_blockers": list(self.cp9_blockers),
            "cp8_warnings": list(self.cp8_warnings),
            "cp9_warnings": list(self.cp9_warnings),
            "safety_violations": list(self.safety_violations),
            "authority_leaks": list(self.authority_leaks),
            "execution_leaks": list(self.execution_leaks),
            "missing_required_evidence": list(self.missing_required_evidence),
            "legacy_41_status": self.legacy_41_status,
            "final30_evidence_present": self.final30_evidence_present,
            "fact_packet_evidence_present": self.fact_packet_evidence_present,
            "candidate_binding_evidence_present": self.candidate_binding_evidence_present,
        }


@dataclass
class HumanReviewDecision:
    review_id: str = ""
    timestamp: str = ""
    mode: str = HumanReviewMode.DISABLED.value
    enabled: bool = False
    status: str = HumanReviewStatus.DISABLED_NOOP.value
    recommended_next_step: str = RecommendedNextStep.KEEP_OBSERVING.value
    review_ready: bool = False
    human_approval_recorded: bool = False
    approved_for_next_checkpoint_only: bool = False

    runtime_authority_enabled: bool = False
    production_required_enabled: bool = False
    blocking_enabled: bool = False
    required_mode_enabled: bool = False
    enforcement_enabled: bool = False
    automatic_promotion_enabled: bool = False
    runtime_config_mutated: bool = False
    session_loop_wired: bool = False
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

    reason_codes: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    blockers: list[str] = field(default_factory=list)
    evidence_summary: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self):
        self._force_safety_flags()

    def _force_safety_flags(self):
        for flag in SAFETY_FLAGS:
            if hasattr(self, flag):
                setattr(self, flag, False)

    def to_dict(self) -> dict[str, Any]:
        self._force_safety_flags()
        return {
            "version": CP10_HUMAN_REVIEW_VERSION,
            "review_id": self.review_id,
            "timestamp": self.timestamp,
            "mode": self.mode,
            "enabled": self.enabled,
            "status": self.status,
            "recommended_next_step": self.recommended_next_step,
            "review_ready": self.review_ready,
            "human_approval_recorded": self.human_approval_recorded,
            "approved_for_next_checkpoint_only": self.approved_for_next_checkpoint_only,
            "runtime_authority_enabled": False,
            "production_required_enabled": False,
            "blocking_enabled": False,
            "required_mode_enabled": False,
            "enforcement_enabled": False,
            "automatic_promotion_enabled": False,
            "runtime_config_mutated": False,
            "session_loop_wired": False,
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
            "reason_codes": list(self.reason_codes),
            "warnings": list(self.warnings),
            "blockers": list(self.blockers),
            "evidence_summary": dict(self.evidence_summary),
        }


def _maybe_apply_human_actions(
    decision: HumanReviewDecision,
    human_approve: bool,
    human_reject: bool,
    evidence: HumanReviewEvidence,
) -> HumanReviewDecision:
    if human_reject:
        decision.status = HumanReviewStatus.HUMAN_REVIEW_REJECTED.value
        decision.human_approval_recorded = True
        decision.review_ready = False
        decision.approved_for_next_checkpoint_only = False
        decision.recommended_next_step = RecommendedNextStep.KEEP_OBSERVING.value
        decision.reason_codes = ["human_review_rejected"]
        decision.evidence_summary = evidence.to_dict()
        return decision

    if human_approve:
        if decision.status == HumanReviewStatus.REVIEW_READY.value:
            decision.status = HumanReviewStatus.HUMAN_REVIEW_APPROVED_FOR_NEXT_CHECKPOINT_ONLY.value
            decision.human_approval_recorded = True
            decision.approved_for_next_checkpoint_only = True
            decision.recommended_next_step = RecommendedNextStep.PREPARE_CP11_DESIGN_ONLY.value
            decision.reason_codes = ["human_approved_next_checkpoint_only"]
        else:
            decision.reason_codes.append("human_approve_without_review_ready")
            decision.warnings.append("human_approval_attempted_on_non_review_ready")
        decision.evidence_summary = evidence.to_dict()
        return decision

    return decision


def run_human_review(
    evidence: HumanReviewEvidence,
    settings: PaperclipHumanReviewSettings | None = None,
    human_approve: bool = False,
    human_reject: bool = False,
) -> HumanReviewDecision:
    if settings is None:
        settings = PaperclipHumanReviewSettings.default_disabled()

    blockers = settings.validate()
    if blockers:
        return _maybe_apply_human_actions(HumanReviewDecision(
            review_id=str(uuid.uuid4()),
            timestamp=datetime.now(timezone.utc).isoformat(),
            mode=settings.mode,
            enabled=settings.enabled,
            status=HumanReviewStatus.DISABLED_NOOP.value,
            recommended_next_step=RecommendedNextStep.FIX_EVIDENCE_PIPELINE.value,
            reason_codes=blockers,
        ), human_approve, human_reject, evidence)

    if settings.is_disabled():
        return _maybe_apply_human_actions(HumanReviewDecision(
            review_id=str(uuid.uuid4()),
            timestamp=datetime.now(timezone.utc).isoformat(),
            mode=settings.mode,
            enabled=False,
            status=HumanReviewStatus.DISABLED_NOOP.value,
            recommended_next_step=RecommendedNextStep.KEEP_OBSERVING.value,
        ), human_approve, human_reject, evidence)

    decision = HumanReviewDecision(
        review_id=str(uuid.uuid4()),
        timestamp=datetime.now(timezone.utc).isoformat(),
        mode=settings.mode,
        enabled=settings.enabled,
        evidence_summary=evidence.to_dict(),
    )

    if not evidence.has_sufficient_evidence():
        decision.status = HumanReviewStatus.INSUFFICIENT_EVIDENCE.value
        decision.recommended_next_step = RecommendedNextStep.FIX_EVIDENCE_PIPELINE.value
        decision.reason_codes = ["insufficient_evidence"]
        decision.blockers = list(evidence.missing_required_evidence)
        decision.warnings = list(evidence.cp8_warnings + evidence.cp9_warnings)
        decision.evidence_summary = evidence.to_dict()
        return _maybe_apply_human_actions(decision, human_approve, human_reject, evidence)

    cp8_report_raw = evidence.cp8_report
    if cp8_report_raw is not None and not isinstance(cp8_report_raw, dict):
        decision.status = HumanReviewStatus.BLOCKED_BY_INVALID_EVIDENCE.value
        decision.recommended_next_step = RecommendedNextStep.FIX_EVIDENCE_PIPELINE.value
        decision.reason_codes = ["malformed_cp8_report"]
        decision.evidence_summary = evidence.to_dict()
        return _maybe_apply_human_actions(decision, human_approve, human_reject, evidence)

    cp9_report_raw = evidence.cp9_report
    if cp9_report_raw is not None and not isinstance(cp9_report_raw, dict):
        decision.status = HumanReviewStatus.BLOCKED_BY_INVALID_EVIDENCE.value
        decision.recommended_next_step = RecommendedNextStep.FIX_EVIDENCE_PIPELINE.value
        decision.reason_codes = ["malformed_cp9_report"]
        decision.evidence_summary = evidence.to_dict()
        return _maybe_apply_human_actions(decision, human_approve, human_reject, evidence)

    if not evidence.is_cp8_eligible():
        decision.status = HumanReviewStatus.BLOCKED_BY_SAFETY.value
        decision.recommended_next_step = RecommendedNextStep.FIX_EVIDENCE_PIPELINE.value
        decision.reason_codes = ["cp8_not_eligible"]
        decision.blockers = list(evidence.cp8_blockers)
        decision.warnings = list(evidence.cp8_warnings + evidence.cp9_warnings)
        decision.evidence_summary = evidence.to_dict()
        return _maybe_apply_human_actions(decision, human_approve, human_reject, evidence)

    if not evidence.is_cp9_clean():
        decision.status = HumanReviewStatus.BLOCKED_BY_SAFETY.value
        decision.recommended_next_step = RecommendedNextStep.FIX_EVIDENCE_PIPELINE.value
        decision.reason_codes = ["cp9_safety_violation"]
        decision.blockers = list(evidence.safety_violations + evidence.cp9_blockers)
        decision.warnings = list(evidence.cp9_warnings)
        decision.evidence_summary = evidence.to_dict()
        return _maybe_apply_human_actions(decision, human_approve, human_reject, evidence)

    if evidence.has_safety_violations():
        decision.status = HumanReviewStatus.BLOCKED_BY_SAFETY.value
        decision.recommended_next_step = RecommendedNextStep.FIX_EVIDENCE_PIPELINE.value
        decision.reason_codes = ["safety_violations_detected"]
        decision.blockers = list(evidence.safety_violations + evidence.authority_leaks + evidence.execution_leaks)
        decision.evidence_summary = evidence.to_dict()
        return _maybe_apply_human_actions(decision, human_approve, human_reject, evidence)

    if evidence.has_low_sample():
        decision.status = HumanReviewStatus.INSUFFICIENT_EVIDENCE.value
        decision.recommended_next_step = RecommendedNextStep.KEEP_OBSERVING.value
        decision.reason_codes = ["low_sample_size"]
        decision.warnings = [f"cp8_sample_size:{evidence.cp8_sample_size}"]
        decision.evidence_summary = evidence.to_dict()
        return _maybe_apply_human_actions(decision, human_approve, human_reject, evidence)

    decision.status = HumanReviewStatus.REVIEW_READY.value
    decision.review_ready = True
    decision.recommended_next_step = RecommendedNextStep.HUMAN_REVIEW_REQUIRED.value
    decision.warnings = list(evidence.cp8_warnings + evidence.cp9_warnings)
    decision.evidence_summary = evidence.to_dict()

    return _maybe_apply_human_actions(decision, human_approve, human_reject, evidence)
