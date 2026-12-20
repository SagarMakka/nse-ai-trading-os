from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any


@dataclass
class ConfidenceScore:
    evidence_freshness_score: float = 0.0
    evidence_consistency_score: float = 0.0
    source_reliability_score: float = 0.0
    historical_recurrence_score: float = 0.0
    action_safety_score: float = 0.0
    final_confidence_score: float = 0.0


def compute_confidence(
    evidence_freshness: float = 1.0,
    evidence_consistency: float = 1.0,
    source_reliability: float = 1.0,
    historical_recurrence: float = 0.5,
    action_safety: float = 1.0,
) -> ConfidenceScore:
    score = ConfidenceScore(
        evidence_freshness_score=max(0.0, min(1.0, evidence_freshness)),
        evidence_consistency_score=max(0.0, min(1.0, evidence_consistency)),
        source_reliability_score=max(0.0, min(1.0, source_reliability)),
        historical_recurrence_score=max(0.0, min(1.0, historical_recurrence)),
        action_safety_score=max(0.0, min(1.0, action_safety)),
    )
    weights = {
        "freshness": 0.20,
        "consistency": 0.25,
        "reliability": 0.25,
        "recurrence": 0.10,
        "safety": 0.20,
    }
    score.final_confidence_score = (
        score.evidence_freshness_score * weights["freshness"]
        + score.evidence_consistency_score * weights["consistency"]
        + score.source_reliability_score * weights["reliability"]
        + score.historical_recurrence_score * weights["recurrence"]
        + score.action_safety_score * weights["safety"]
    )
    return score


def confidence_from_doctor_facts(facts: list[Any]) -> float:
    if not facts:
        return 0.0
    confidences = [getattr(f, "confidence", 0.5) for f in facts if hasattr(f, "confidence")]
    if not confidences:
        return 0.5
    return sum(confidences) / len(confidences)
