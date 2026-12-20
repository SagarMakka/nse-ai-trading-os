from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from app.paperclip_human_review_gate import (
    HumanReviewDecision,
    HumanReviewEvidence,
    HumanReviewMode,
    HumanReviewStatus,
    RecommendedNextStep,
    SAFETY_FLAGS,
    CP10_HUMAN_REVIEW_VERSION,
)

NON_AUTHORITY_STATEMENT = (
    "This dossier is advisory only. "
    "This dossier does not enable runtime authority. "
    "This dossier does not enable REQUIRED mode. "
    "This dossier does not enable blocking. "
    "This dossier does not enable enforcement. "
    "This dossier does not mutate runtime config. "
    "This dossier does not permit Paperclip to execute orders, exits, or halts."
)


@dataclass
class PaperclipPromotionDossier:
    dossier_id: str = ""
    generated_at: str = ""
    cp_chain_summary: dict[str, Any] = field(default_factory=dict)
    evidence_summary: dict[str, Any] = field(default_factory=dict)
    safety_summary: dict[str, Any] = field(default_factory=dict)
    readiness_summary: dict[str, Any] = field(default_factory=dict)
    decision: dict[str, Any] = field(default_factory=dict)
    blockers: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    required_human_review_items: list[str] = field(default_factory=list)
    explicit_non_authority_statement: str = NON_AUTHORITY_STATEMENT
    next_checkpoint_guardrails: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": CP10_HUMAN_REVIEW_VERSION,
            "dossier_id": self.dossier_id,
            "generated_at": self.generated_at,
            "cp_chain_summary": dict(self.cp_chain_summary),
            "evidence_summary": dict(self.evidence_summary),
            "safety_summary": dict(self.safety_summary),
            "readiness_summary": dict(self.readiness_summary),
            "decision": dict(self.decision),
            "blockers": list(self.blockers),
            "warnings": list(self.warnings),
            "required_human_review_items": list(self.required_human_review_items),
            "explicit_non_authority_statement": self.explicit_non_authority_statement,
            "next_checkpoint_guardrails": list(self.next_checkpoint_guardrails),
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
        }


def build_promotion_dossier(
    evidence: HumanReviewEvidence,
    decision: HumanReviewDecision,
) -> PaperclipPromotionDossier:
    cp_chain = {
        "cp1": "agent_truth_checkpoint",
        "cp2": "shadow_council",
        "cp3": "signed_verdict_protocol",
        "cp4": "entry_gate_foundation",
        "cp5": "agent_bridge_gate_hook",
        "cp6": "runtime_gate_policy",
        "cp7": "shadow_runtime_wiring",
        "cp8": "shadow_evaluation_governance",
        "cp9": "runtime_observation",
        "cp10": "human_review_promotion_gate",
    }

    evidence_summary = {
        "evidence_id": evidence.evidence_id,
        "source": evidence.source,
        "cp8_status": evidence.cp8_status,
        "cp9_status": evidence.cp9_status,
        "cp8_sample_size": evidence.cp8_sample_size,
        "cp9_observation_count": evidence.cp9_observation_count,
        "cp8_governance_status": evidence.cp8_governance_status,
        "cp9_governance_status": evidence.cp9_governance_status,
        "final30_evidence_present": evidence.final30_evidence_present,
        "fact_packet_evidence_present": evidence.fact_packet_evidence_present,
        "candidate_binding_evidence_present": evidence.candidate_binding_evidence_present,
    }

    safety_summary = {
        "safety_violations": list(evidence.safety_violations),
        "authority_leaks": list(evidence.authority_leaks),
        "execution_leaks": list(evidence.execution_leaks),
        "missing_required_evidence": list(evidence.missing_required_evidence),
        "legacy_41_status": evidence.legacy_41_status,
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
    }

    readiness_summary = {
        "review_ready": decision.review_ready,
        "human_approval_recorded": decision.human_approval_recorded,
        "approved_for_next_checkpoint_only": decision.approved_for_next_checkpoint_only,
        "status": decision.status,
        "recommended_next_step": decision.recommended_next_step,
    }

    guardrails = [
        "CP11 design must not enable runtime authority without separate human review.",
        "CP11 design must not enable REQUIRED mode without separate approval.",
        "CP11 design must not enable blocking without separate approval.",
        "CP11 design must not enable enforcement without separate approval.",
        "CP11 design must not wire active session loop without separate review.",
        "CP11 design must preserve PAPER mode invariants.",
        "CP11 design must not call Dhan or provider APIs directly.",
        "CP11 design must not mutate broker/risk/position-manager code.",
    ]

    blockers = list(evidence.cp8_blockers + evidence.cp9_blockers + evidence.safety_violations + evidence.authority_leaks + evidence.execution_leaks)
    warnings = list(evidence.cp8_warnings + evidence.cp9_warnings)

    if decision.status == HumanReviewStatus.HUMAN_REVIEW_APPROVED_FOR_NEXT_CHECKPOINT_ONLY.value:
        required_items = [
            "Review CP11 design proposal against safety boundaries.",
            "Ensure no runtime authority is introduced in CP11.",
            "Ensure no REQUIRED mode is introduced in CP11.",
            "Ensure no blocking/enforcement is introduced in CP11.",
            "File human review approval artifact for audit trail.",
        ]
    elif decision.status == HumanReviewStatus.REVIEW_READY.value:
        required_items = [
            "Human operator must review CP8+CP9 evidence.",
            "Approve or reject Paperclip promotion for CP11 design only.",
            "Do not approve runtime authority, REQUIRED mode, blocking, or enforcement.",
        ]
    else:
        required_items = [
            f"Resolve current status: {decision.status}",
            "Address blockers before requesting human review.",
        ]

    return PaperclipPromotionDossier(
        dossier_id=f"dossier-{uuid.uuid4().hex[:12]}",
        generated_at=datetime.now(timezone.utc).isoformat(),
        cp_chain_summary=cp_chain,
        evidence_summary=evidence_summary,
        safety_summary=safety_summary,
        readiness_summary=readiness_summary,
        decision=decision.to_dict(),
        blockers=blockers,
        warnings=warnings,
        required_human_review_items=required_items,
        next_checkpoint_guardrails=guardrails,
    )
