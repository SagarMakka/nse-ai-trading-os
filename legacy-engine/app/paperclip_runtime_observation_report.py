from __future__ import annotations

from dataclasses import asdict, dataclass, field, is_dataclass
from typing import Any

from app.paperclip_shadow_evaluation import (
    ShadowEvaluationEvent,
    ShadowEvaluationMetrics,
)
from app.paperclip_promotion_governance import (
    evaluate_promotion_readiness,
    PromotionGovernanceDecision,
    DEFAULT_MIN_REQUIRED_EVENTS,
)


@dataclass
class RuntimeObservationReport:
    observation_decision: Any = None
    evaluation_events: list[Any] = field(default_factory=list)
    evaluation_metrics: Any = None
    governance_decision: Any = None
    generated_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "observation_decision": self.observation_decision.to_dict() if hasattr(self.observation_decision, "to_dict") else dict(self.observation_decision or {}),
            "evaluation_event_count": len(self.evaluation_events),
            "evaluation_metrics": (
                self.evaluation_metrics.to_dict()
                if hasattr(self.evaluation_metrics, "to_dict")
                else asdict(self.evaluation_metrics)
                if is_dataclass(self.evaluation_metrics)
                else {}
            ),
            "governance_decision": self.governance_decision.to_dict() if hasattr(self.governance_decision, "to_dict") else dict(self.governance_decision or {}),
            "generated_at": self.generated_at,
        }


def build_runtime_observation_report(
    observation_decision: Any,
    evaluation_events: list[Any] | None = None,
    min_required_events: int = DEFAULT_MIN_REQUIRED_EVENTS,
) -> RuntimeObservationReport:
    from datetime import datetime, timezone

    events = list(evaluation_events) if evaluation_events else []

    if events:
        metrics = ShadowEvaluationMetrics()
        metrics.compute(events)
        governance = evaluate_promotion_readiness(metrics, min_required_events=min_required_events)
    else:
        metrics = ShadowEvaluationMetrics()
        metrics.compute([])
        governance = evaluate_promotion_readiness(metrics, min_required_events=min_required_events)

    return RuntimeObservationReport(
        observation_decision=observation_decision,
        evaluation_events=events,
        evaluation_metrics=metrics,
        governance_decision=governance,
        generated_at=datetime.now(timezone.utc).isoformat(),
    )
