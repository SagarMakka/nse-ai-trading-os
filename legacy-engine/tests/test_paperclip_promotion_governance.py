from __future__ import annotations

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.paperclip_shadow_evaluation import ShadowEvaluationMetrics
from app.paperclip_promotion_governance import (
    evaluate_promotion_readiness,
    PromotionGovernanceDecision,
    GOV_STATUS_NOT_ELIGIBLE,
    GOV_STATUS_SHADOW_OBSERVATION,
    GOV_STATUS_READY_FOR_HUMAN_REVIEW,
    GOV_STATUS_READY_FOR_NEXT_CHECKPOINT,
    CP8_GOVERNANCE_VERSION,
)


def _make_metrics(
    total: int = 100,
    authority_leak: int = 0,
    blocking_leak: int = 0,
    execution_leak: int = 0,
    binding_anomaly: int = 0,
    would_block_rate: float = 0.0,
    unknown_outcome: int = 0,
    outcome_coverage_rate: float = 80.0,
    false_allow_risk: int = 0,
) -> ShadowEvaluationMetrics:
    m = ShadowEvaluationMetrics()
    m.total_events = total
    m.valid_events = total
    m.authority_leak_count = authority_leak
    m.blocking_leak_count = blocking_leak
    m.execution_leak_count = execution_leak
    m.binding_anomaly_count = binding_anomaly
    m.shadow_would_block_count = int(total * would_block_rate / 100)
    m.shadow_would_allow_count = total - m.shadow_would_block_count
    m.would_block_rate = would_block_rate
    m.outcome_coverage_count = int(total * outcome_coverage_rate / 100)
    m.outcome_coverage_rate = outcome_coverage_rate
    m.unknown_outcome_count = unknown_outcome
    m.false_allow_risk_count = false_allow_risk
    m.safety_violation_count = authority_leak + blocking_leak + execution_leak
    m.promotion_blockers = []
    if authority_leak > 0:
        m.promotion_blockers.append("authority_leak_detected")
    if blocking_leak > 0:
        m.promotion_blockers.append("blocking_leak_detected")
    if execution_leak > 0:
        m.promotion_blockers.append("execution_leak_detected")
    if binding_anomaly > 0:
        m.promotion_blockers.append("binding_anomaly_detected")
    if m.safety_violation_count > 0:
        m.promotion_blockers.append("safety_violation_detected")
    return m


class TestPromotionGovernance:
    def test_not_eligible_due_to_authority_leak(self) -> None:
        metrics = _make_metrics(total=100, authority_leak=1)
        dec = evaluate_promotion_readiness(metrics)
        assert not dec.eligible
        assert dec.status == GOV_STATUS_NOT_ELIGIBLE

    def test_not_eligible_due_to_blocking_leak(self) -> None:
        metrics = _make_metrics(total=100, blocking_leak=1)
        dec = evaluate_promotion_readiness(metrics)
        assert not dec.eligible

    def test_not_eligible_due_to_binding_anomaly(self) -> None:
        metrics = _make_metrics(total=100, binding_anomaly=1)
        dec = evaluate_promotion_readiness(metrics)
        assert not dec.eligible

    def test_not_eligible_due_to_insufficient_events(self) -> None:
        metrics = _make_metrics(total=10)
        dec = evaluate_promotion_readiness(metrics, min_required_events=50)
        assert not dec.eligible
        assert dec.status == GOV_STATUS_SHADOW_OBSERVATION
        assert any("insufficient_sample" in b for b in dec.blockers)
        assert "continue_shadow_observation" in dec.required_next_actions

    def test_zero_events(self) -> None:
        metrics = _make_metrics(total=0)
        dec = evaluate_promotion_readiness(metrics, min_required_events=50)
        assert not dec.eligible
        assert dec.status == GOV_STATUS_NOT_ELIGIBLE
        assert "collect_shadow_events_first" in dec.required_next_actions

    def test_few_events_shadow_observation(self) -> None:
        metrics = _make_metrics(total=30)
        dec = evaluate_promotion_readiness(metrics, min_required_events=50)
        assert not dec.eligible
        assert dec.status == GOV_STATUS_SHADOW_OBSERVATION
        assert "continue_shadow_observation" in dec.required_next_actions

    def test_ready_for_human_review_high_confidence(self) -> None:
        metrics = _make_metrics(total=300, outcome_coverage_rate=90.0)
        dec = evaluate_promotion_readiness(metrics, min_required_events=50)
        assert dec.eligible
        assert dec.status == GOV_STATUS_READY_FOR_HUMAN_REVIEW
        assert dec.confidence_score >= 80.0
        assert "present_to_human_reviewer_for_next_checkpoint_design" in dec.required_next_actions

    def test_ready_for_human_review_moderate_confidence(self) -> None:
        metrics = _make_metrics(total=60, outcome_coverage_rate=55.0)
        dec = evaluate_promotion_readiness(metrics, min_required_events=50)
        assert dec.eligible
        assert dec.status == GOV_STATUS_READY_FOR_HUMAN_REVIEW
        assert 50.0 <= dec.confidence_score < 80.0
        assert "present_to_human_reviewer_for_evaluation" in dec.required_next_actions

    def test_low_confidence_shadow_observation(self) -> None:
        metrics = _make_metrics(
            total=60, outcome_coverage_rate=10.0, would_block_rate=20.0
        )
        dec = evaluate_promotion_readiness(metrics, min_required_events=50)
        assert not dec.eligible
        assert dec.status == GOV_STATUS_SHADOW_OBSERVATION
        assert "continue_shadow_observation" in dec.required_next_actions

    def test_false_allow_risk_penalty(self) -> None:
        metrics = _make_metrics(total=200, outcome_coverage_rate=80.0, false_allow_risk=5)
        dec = evaluate_promotion_readiness(metrics, min_required_events=50)
        assert dec.confidence_score < 80.0

    def test_high_would_block_rate_penalty(self) -> None:
        metrics = _make_metrics(total=200, outcome_coverage_rate=80.0, would_block_rate=40.0)
        dec = evaluate_promotion_readiness(metrics, min_required_events=50)
        assert dec.confidence_score < 80.0

    def test_unknown_outcome_penalty(self) -> None:
        metrics = _make_metrics(total=200, outcome_coverage_rate=25.0, unknown_outcome=150)
        dec = evaluate_promotion_readiness(metrics, min_required_events=50)
        assert dec.confidence_score < 80.0

    def test_confidence_score_bounds(self) -> None:
        metrics = _make_metrics(total=5, outcome_coverage_rate=10.0)
        dec = evaluate_promotion_readiness(metrics, min_required_events=50)
        assert 0.0 <= dec.confidence_score <= 100.0

    def test_blockers_drive_required_actions(self) -> None:
        metrics = _make_metrics(total=100, authority_leak=1, blocking_leak=1)
        dec = evaluate_promotion_readiness(metrics)
        assert "investigate_and_fix_authority_leaks" in dec.required_next_actions
        assert "investigate_and_fix_blocking_leaks" in dec.required_next_actions

    def test_safety_flags_default_false(self) -> None:
        metrics = _make_metrics(total=200, outcome_coverage_rate=90.0)
        dec = evaluate_promotion_readiness(metrics, min_required_events=50)
        assert not dec.runtime_authority_enabled
        assert not dec.production_required_enabled
        assert not dec.blocking_enabled
        assert not dec.enforcement_enabled

    def test_to_dict(self) -> None:
        dec = PromotionGovernanceDecision(
            eligible=True,
            status=GOV_STATUS_READY_FOR_HUMAN_REVIEW,
            confidence_score=85.0,
            observed_events=200,
            blockers=["test_blocker"],
            required_next_actions=["test_action"],
        )
        d = dec.to_dict()
        assert d["eligible"] is True
        assert d["status"] == GOV_STATUS_READY_FOR_HUMAN_REVIEW
        assert d["confidence_score"] == 85.0
