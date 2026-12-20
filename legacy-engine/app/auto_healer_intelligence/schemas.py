from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from app.auto_healer_intelligence.constants import PACKAGE_NAME

SANITIZED_REPLACEMENT = "***SANITIZED***"

def sanitize_secret(value: str | None) -> str | None:
    if value is None:
        return None
    if len(value) < 8:
        return SANITIZED_REPLACEMENT
    return value[:2] + "****" + value[-2:]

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
