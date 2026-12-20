from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Any


class Phase6State(StrEnum):
    AUTH_REQUIRED = "AUTH_REQUIRED"
    WAITING_FOR_SUPERVISION = "WAITING_FOR_SUPERVISION"
    WAITING_FOR_VALID_DATE = "WAITING_FOR_VALID_DATE"
    PREOPEN_VALIDATION = "PREOPEN_VALIDATION"
    WAITING_FOR_MARKET_OPEN = "WAITING_FOR_MARKET_OPEN"
    PROVIDER_WARMUP = "PROVIDER_WARMUP"
    PROVIDER_NOT_READY = "PROVIDER_NOT_READY"
    FINAL30_VALIDATION = "FINAL30_VALIDATION"
    READY_TO_START = "READY_TO_START"
    STARTING = "STARTING"
    ACTIVE = "ACTIVE"
    STOPPING = "STOPPING"
    RECONCILING = "RECONCILING"
    SESSION_COUNTED = "SESSION_COUNTED"
    SESSION_NOT_COUNTED = "SESSION_NOT_COUNTED"
    SOURCE_INVALIDATED = "SOURCE_INVALIDATED"
    BLOCKED = "BLOCKED"


REQUIRED_START_FACTS = (
    "source_digest_ok",
    "paper_only_ok",
    "calendar_valid",
    "current_date_ok",
    "market_open",
    "before_cutoff",
    "deadline_future",
    "auth_prepared",
    "supervision_ready",
    "canonical_ready",
    "reconciliation_clean",
    "provider_ready",
    "final30_ready",
    "monitor_admission_available",
    "no_conflicting_process",
    "permit_unconsumed",
)


def evaluate_start_gate(facts: dict[str, Any]) -> dict[str, Any]:
    blockers = [key.upper() for key in REQUIRED_START_FACTS if facts.get(key) is not True]
    if facts.get("source_digest_ok") is not True:
        state = Phase6State.SOURCE_INVALIDATED
    elif facts.get("auth_prepared") is not True:
        state = Phase6State.AUTH_REQUIRED
    elif facts.get("supervision_ready") is not True:
        state = Phase6State.WAITING_FOR_SUPERVISION
    elif facts.get("calendar_valid") is not True or facts.get("current_date_ok") is not True:
        state = Phase6State.WAITING_FOR_VALID_DATE
    elif facts.get("market_open") is not True:
        state = Phase6State.WAITING_FOR_MARKET_OPEN
    elif facts.get("before_cutoff") is not True:
        state = Phase6State.BLOCKED
    elif facts.get("provider_ready") is not True:
        state = Phase6State.PROVIDER_NOT_READY
    elif facts.get("final30_ready") is not True:
        state = Phase6State.FINAL30_VALIDATION
    elif blockers:
        state = Phase6State.BLOCKED
    else:
        state = Phase6State.READY_TO_START
    return {"ready": not blockers, "state": state.value, "blockers": blockers}
