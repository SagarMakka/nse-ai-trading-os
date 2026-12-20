from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.paperclip_shadow_evaluation import ShadowEvaluationMetrics

CP8_GOVERNANCE_VERSION = "cp8-gov-v1"

GOV_STATUS_NOT_ELIGIBLE = "NOT_ELIGIBLE"
GOV_STATUS_SHADOW_OBSERVATION = "SHADOW_OBSERVATION_CONTINUE"
GOV_STATUS_READY_FOR_HUMAN_REVIEW = "READY_FOR_HUMAN_REVIEW"
GOV_STATUS_READY_FOR_NEXT_CHECKPOINT = "READY_FOR_NEXT_CHECKPOINT_REVIEW"

DEFAULT_MIN_REQUIRED_EVENTS = 50


@dataclass
class PromotionGovernanceDecision:
    eligible: bool = False
    status: str = GOV_STATUS_NOT_ELIGIBLE
    confidence_score: float = 0.0
    min_required_events: int = DEFAULT_MIN_REQUIRED_EVENTS
    observed_events: int = 0
    blockers: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    required_next_actions: list[str] = field(default_factory=list)
    runtime_authority_enabled: bool = False
    production_required_enabled: bool = False
    blocking_enabled: bool = False
    enforcement_enabled: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "eligible": self.eligible,
            "status": self.status,
            "confidence_score": self.confidence_score,
            "min_required_events": self.min_required_events,
            "observed_events": self.observed_events,
            "blockers": list(self.blockers),
            "warnings": list(self.warnings),
            "required_next_actions": list(self.required_next_actions),
            "runtime_authority_enabled": self.runtime_authority_enabled,
            "production_required_enabled": self.production_required_enabled,
            "blocking_enabled": self.blocking_enabled,
            "enforcement_enabled": self.enforcement_enabled,
        }


def evaluate_promotion_readiness(
    metrics: ShadowEvaluationMetrics,
    min_required_events: int = DEFAULT_MIN_REQUIRED_EVENTS,
) -> PromotionGovernanceDecision:
    dec = PromotionGovernanceDecision(
        min_required_events=min_required_events,
        observed_events=metrics.total_events,
        runtime_authority_enabled=False,
        production_required_enabled=False,
        blocking_enabled=False,
        enforcement_enabled=False,
    )

    dec.blockers = list(metrics.promotion_blockers)
    if metrics.total_events < min_required_events:
        dec.blockers.append(f"insufficient_sample_size: {metrics.total_events} < {min_required_events}")

    if dec.blockers:
        dec.eligible = False
        if metrics.total_events == 0:
            dec.status = GOV_STATUS_NOT_ELIGIBLE
            dec.required_next_actions.append("collect_shadow_events_first")
        elif metrics.total_events < min_required_events and not any(
            b for b in dec.blockers if b not in ("no_events_evaluated",) and not b.startswith("insufficient_sample")
        ):
            dec.status = GOV_STATUS_SHADOW_OBSERVATION
            dec.required_next_actions.append("continue_shadow_observation")
        else:
            dec.status = GOV_STATUS_NOT_ELIGIBLE
            dec.required_next_actions.append("resolve_blockers_before_next_evaluation")
            if metrics.authority_leak_count > 0:
                dec.required_next_actions.append("investigate_and_fix_authority_leaks")
            if metrics.blocking_leak_count > 0:
                dec.required_next_actions.append("investigate_and_fix_blocking_leaks")
            if metrics.execution_leak_count > 0:
                dec.required_next_actions.append("investigate_and_fix_execution_leaks")
            if metrics.binding_anomaly_count > 0:
                dec.required_next_actions.append("investigate_and_fix_binding_anomalies")
        return dec

    # No blockers — compute confidence
    score = 100.0

    # Deduct for sample below a higher confidence threshold
    if metrics.total_events < 200:
        score -= (200 - metrics.total_events) * 0.2
    score = max(score, 0.0)

    # Deduct for would-block rate (high rate indicates fragility)
    if metrics.would_block_rate > 10.0:
        score -= (metrics.would_block_rate - 10.0) * 1.0

    # Deduct for unknown outcomes
    if metrics.unknown_outcome_count > 0:
        unknown_ratio = metrics.unknown_outcome_count / max(metrics.total_events, 1)
        score -= unknown_ratio * 40.0

    # Deduct for low outcome coverage
    if metrics.outcome_coverage_rate < 50.0:
        score -= (50.0 - metrics.outcome_coverage_rate) * 0.5

    # Deduct for false allow risk
    if metrics.false_allow_risk_count > 0:
        score -= metrics.false_allow_risk_count * 5.0

    score = max(min(score, 100.0), 0.0)
    dec.confidence_score = round(score, 1)

    if score >= 80.0:
        dec.eligible = True
        dec.status = GOV_STATUS_READY_FOR_HUMAN_REVIEW
        dec.required_next_actions.append("present_to_human_reviewer_for_next_checkpoint_design")
        dec.warnings.append("READY_FOR_NEXT_CHECKPOINT_REVIEW does NOT mean REQUIRED or enforcement is approved")
    elif score >= 50.0:
        dec.eligible = True
        dec.status = GOV_STATUS_READY_FOR_HUMAN_REVIEW
        dec.required_next_actions.append("present_to_human_reviewer_for_evaluation")
        dec.warnings.append("moderate confidence — human review required before next checkpoint design")
    else:
        dec.eligible = False
        dec.status = GOV_STATUS_SHADOW_OBSERVATION
        dec.required_next_actions.append("continue_shadow_observation")
        dec.warnings.append("low confidence — more shadow events needed before promotion consideration")

    return dec
