from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any


class DiagnosticStatus(str, Enum):
    OK = "OK"
    WARN = "WARN"
    BLOCKED = "BLOCKED"
    HUMAN_REQUIRED = "HUMAN_REQUIRED"
    STOP = "STOP"
    UNKNOWN = "UNKNOWN"


class DiagnosticSeverity(str, Enum):
    INFO = "INFO"
    P3 = "P3"
    P2 = "P2"
    P1 = "P1"
    P0 = "P0"


@dataclass
class DiagnosticFact:
    fact_id: str
    category: str
    status: str
    severity: str
    message: str
    evidence: dict[str, Any] | None = None
    source: str = ""
    confidence: float = 0.0
    human_required: bool = False
    safe_to_ignore: bool = False
    recommended_next_action: str = ""
    secret_safe: bool = True
    timestamp: str = ""


@dataclass
class DoctorResult:
    doctor_name: str
    status: str
    blockers: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    facts: list[DiagnosticFact] = field(default_factory=list)
    confidence: float = 0.0
    evidence_summary: str = ""
    human_required: bool = False
    recommended_next_action: str = ""
