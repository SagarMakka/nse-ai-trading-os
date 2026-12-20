"""Fail-closed market-data freshness classification."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum


class FreshnessState(StrEnum):
    CURRENT = "CURRENT"
    STALE = "STALE"
    MISSING = "MISSING"
    FUTURE_TIMESTAMP = "FUTURE_TIMESTAMP"
    OUT_OF_SESSION = "OUT_OF_SESSION"


def classify_freshness(
    timestamp: datetime | None,
    now: datetime,
    max_age_seconds: float,
    *,
    session_valid: bool = True,
) -> FreshnessState:
    if timestamp is None:
        return FreshnessState.MISSING
    if timestamp > now:
        return FreshnessState.FUTURE_TIMESTAMP
    if not session_valid:
        return FreshnessState.OUT_OF_SESSION
    age = (now - timestamp).total_seconds()
    return FreshnessState.CURRENT if 0 <= age <= max_age_seconds else FreshnessState.STALE


__all__ = ["FreshnessState", "classify_freshness"]
