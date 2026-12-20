from __future__ import annotations

from enum import StrEnum
from pathlib import Path
from typing import Any

from .common import CAMPAIGN_ROOT, PAPER_SAFETY, atomic_json, iso_utc, read_json, runtime_source_digest


class CompletionPhase(StrEnum):
    VALIDATION_IN_PROGRESS = "VALIDATION_IN_PROGRESS"
    AUTH_REQUIRED = "AUTH_REQUIRED"
    SUPERVISED_BURN_IN = "SUPERVISED_BURN_IN"
    RECOVERY_DRILLS = "RECOVERY_DRILLS"
    READINESS_AUDIT = "READINESS_AUDIT"
    LIMITED_UNATTENDED_PILOT = "LIMITED_UNATTENDED_PILOT"
    FINAL_CERTIFICATION = "FINAL_CERTIFICATION"
    PROJECT_COMPLETE = "PROJECT_COMPLETE"
    BLOCKED = "BLOCKED"


def derive_completion_phase(facts: dict[str, Any]) -> dict[str, Any]:
    blockers = facts.get("blockers") if isinstance(facts.get("blockers"), list) else []
    if blockers:
        return {"phase": CompletionPhase.BLOCKED.value, "reason": str(blockers[0])}
    if facts.get("architecture_complete") is not True or facts.get("full_validation_complete") is not True:
        return {"phase": CompletionPhase.VALIDATION_IN_PROGRESS.value, "reason": "OFFLINE_VALIDATION_PENDING"}
    if facts.get("source_frozen") is not True:
        return {"phase": CompletionPhase.BLOCKED.value, "reason": "SOURCE_FREEZE_REQUIRED"}
    if facts.get("auth_prepared") is not True:
        return {"phase": CompletionPhase.AUTH_REQUIRED.value, "reason": "PRIVATE_PROVIDER_AUTH_REQUIRED"}
    if facts.get("supervised_evidence_complete") is not True:
        return {"phase": CompletionPhase.SUPERVISED_BURN_IN.value, "reason": "FIVE_SUPERVISED_SESSIONS_REQUIRED"}
    if facts.get("recovery_operational_complete") is not True:
        return {"phase": CompletionPhase.RECOVERY_DRILLS.value, "reason": "OPERATIONAL_RECOVERY_EVIDENCE_REQUIRED"}
    if facts.get("readiness_verdict") != "READY_FOR_LIMITED_UNATTENDED_PAPER_PILOT":
        return {"phase": CompletionPhase.READINESS_AUDIT.value, "reason": "READINESS_PILOT_VERDICT_REQUIRED"}
    if facts.get("pilot_evidence_complete") is not True:
        return {"phase": CompletionPhase.LIMITED_UNATTENDED_PILOT.value, "reason": "THREE_PILOT_SESSIONS_REQUIRED"}
    if facts.get("final_verdict") != "PROJECT_COMPLETE_PAPER_ONLY":
        return {"phase": CompletionPhase.FINAL_CERTIFICATION.value, "reason": "FINAL_CERTIFICATION_PENDING"}
    return {"phase": CompletionPhase.PROJECT_COMPLETE.value, "reason": "PROJECT_COMPLETE_PAPER_ONLY"}


class CompletionCoordinator:
    def __init__(self, root: Path = CAMPAIGN_ROOT / "completiond") -> None:
        self.root = root
        self.state_path = root / "architecture-state.json"

    def status(self) -> dict[str, Any]:
        return read_json(
            self.state_path,
            {"schema_version": 1, "status": CompletionPhase.VALIDATION_IN_PROGRESS.value},
            root=CAMPAIGN_ROOT,
        )

    def tick(self, facts: dict[str, Any]) -> dict[str, Any]:
        decision = derive_completion_phase(facts)
        state = {
            "schema_version": 1,
            "status": decision["phase"],
            "reason": decision["reason"],
            "runtime_source_digest": runtime_source_digest(),
            "updated_at_utc": iso_utc(),
            "market_action_performed": False,
            "evidence_facts": facts,
            **PAPER_SAFETY,
        }
        atomic_json(self.state_path, state, root=CAMPAIGN_ROOT)
        return state
