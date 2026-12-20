from __future__ import annotations

from enum import Enum


class Severity(str, Enum):
    INFO = "INFO"
    MINOR = "MINOR"
    MAJOR = "MAJOR"
    CRITICAL = "CRITICAL"
    SAFETY_CRITICAL = "SAFETY_CRITICAL"


class HealingMode(str, Enum):
    OBSERVE_ONLY = "OBSERVE_ONLY"
    SAFE_AUTONOMOUS = "SAFE_AUTONOMOUS"
    OPERATOR_APPROVAL_REQUIRED = "OPERATOR_APPROVAL_REQUIRED"
    BLOCK_AND_ESCALATE = "BLOCK_AND_ESCALATE"


def parse_mode(value: str | HealingMode | None) -> HealingMode:
    if isinstance(value, HealingMode):
        return value
    raw = str(value or HealingMode.SAFE_AUTONOMOUS.value).replace("-", "_").upper()
    return HealingMode(raw)
