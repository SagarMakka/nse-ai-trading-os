from __future__ import annotations

from enum import StrEnum
from pathlib import Path
from typing import Any

from .common import ArchitectureError, CAMPAIGN_ROOT, PAPER_SAFETY, atomic_json, iso_utc, read_json, runtime_source_digest
from .pilot_evidence import pilot_summary


class PilotState(StrEnum):
    READINESS_REQUIRED = "READINESS_REQUIRED"
    AUTHORIZATION_REQUIRED = "AUTHORIZATION_REQUIRED"
    READY = "READY"
    ACTIVE = "ACTIVE"
    RECONCILING = "RECONCILING"
    SESSION_COUNTED = "SESSION_COUNTED"
    SESSION_NOT_COUNTED = "SESSION_NOT_COUNTED"
    FALLBACK_TO_SUPERVISED = "FALLBACK_TO_SUPERVISED"
    SOURCE_INVALIDATED = "SOURCE_INVALIDATED"
    COMPLETE = "COMPLETE"
    BLOCKED = "BLOCKED"


class PilotController:
    def __init__(self, root: Path = CAMPAIGN_ROOT / "pilot") -> None:
        self.root = root
        self.state_path = root / "state.json"

    def status(self) -> dict[str, Any]:
        return read_json(self.state_path, {"schema_version": 1, "status": PilotState.READINESS_REQUIRED.value}, root=CAMPAIGN_ROOT)

    def transition(self, status: PilotState, **facts: Any) -> dict[str, Any]:
        state = {
            **self.status(),
            "schema_version": 1,
            "status": status.value,
            "runtime_source_digest": runtime_source_digest(),
            "updated_at_utc": iso_utc(),
            **PAPER_SAFETY,
            **facts,
        }
        atomic_json(self.state_path, state, root=CAMPAIGN_ROOT)
        return state

    def prepare(self, *, readiness_verdict: str, authorized: bool, expected_digest: str) -> dict[str, Any]:
        actual = runtime_source_digest()
        if actual != expected_digest:
            return self.transition(PilotState.SOURCE_INVALIDATED, expected_digest=expected_digest, actual_digest=actual)
        if readiness_verdict != "READY_FOR_LIMITED_UNATTENDED_PAPER_PILOT":
            return self.transition(PilotState.READINESS_REQUIRED)
        if not authorized:
            return self.transition(PilotState.AUTHORIZATION_REQUIRED)
        return self.transition(PilotState.READY)

    def execution_plan(self, permit_path: Path) -> list[dict[str, Any]]:
        if self.status().get("status") != PilotState.READY.value:
            raise ArchitectureError("PILOT_NOT_READY")
        try:
            permit_path.resolve().relative_to(CAMPAIGN_ROOT.resolve())
        except ValueError as exc:
            raise ArchitectureError("PILOT_PERMIT_OUTSIDE_CAMPAIGN_ROOT") from exc
        return [
            {
                "command": [
                    "/root/nse-trading-engine/venv/bin/python",
                    "/root/nse-trading-engine/scripts/paper_architecture_cli.py",
                    "pilot-start",
                    "--permit",
                    str(permit_path.resolve()),
                    "--execute",
                ],
                "timeout_seconds": 120,
                "operator_required": True,
                "auth_required": True,
                "market_required": True,
                "mutates_runtime_state": True,
                "canonical_lifecycle_only": True,
            }
        ]

    def classify(self, rows: list[dict[str, Any]], *, expected_digest: str) -> dict[str, Any]:
        summary = pilot_summary(rows, expected_digest=expected_digest)
        state = PilotState.COMPLETE if summary["pilot_complete"] else PilotState.SESSION_NOT_COUNTED
        self.transition(state, pilot_summary=summary)
        return summary

    def fallback(self, reason: str) -> dict[str, Any]:
        return self.transition(PilotState.FALLBACK_TO_SUPERVISED, fallback_reason=reason, permit_reusable=False)
