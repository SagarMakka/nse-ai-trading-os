from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from app.auto_healer_intelligence.diagnostics import DiagnosticStatus, DoctorResult
from app.auto_healer_intelligence.action_planner import PlanAction
from app.auto_healer_intelligence.utils import utc_now


@dataclass
class EscalationDecision:
    action_id: str
    reason: str
    evidence: dict[str, Any] | None = None
    recommended_command: str = ""
    severity: str = "P1"
    timestamp: str = ""


ESCALATION_REASONS: dict[str, dict[str, Any]] = {
    "DHAN_TOKEN_EXPIRED": {
        "reason": "Dhan access token has expired. Manual renewal required from Dhan web console.",
        "recommended_command": "nse-dhan-budget-status  # verify, then update .env with new token",
        "severity": "P1",
    },
    "DHAN_TOKEN_MISSING": {
        "reason": "DHAN_ACCESS_TOKEN is not set in .env file. Authentication is completely blocked.",
        "recommended_command": "nano .env  # add DHAN_ACCESS_TOKEN=your_token",
        "severity": "P1",
    },
    "DHAN_TOKEN_EXPIRING_SOON": {
        "reason": "Dhan token is expiring soon. Schedule renewal to avoid disruption during trading.",
        "recommended_command": "nse-dhan-budget-status  # check expiry, renew before expiry",
        "severity": "P2",
    },
    "ENV_FILE_MISSING": {
        "reason": ".env file is missing. All Dhan-dependent operations are blocked.",
        "recommended_command": "python setup_engine.py  # generate .env template, then configure",
        "severity": "P1",
    },
    "LIVE_FLAGS_ENABLED": {
        "reason": "Live trading flags are enabled in .env. This violates paper-only policy.",
        "recommended_command": "Set ALLOW_LIVE_TRADING=false and DHAN_LIVE_ORDER_ENABLED=false in .env",
        "severity": "P0",
    },
    "KILL_SWITCH_HALTED": {
        "reason": "Kill switch is HALTED. All trading operations are blocked until resolved.",
        "recommended_command": "nse-kill-switch --status  # investigate, then nse-kill-switch --reset if safe",
        "severity": "P0",
    },
    "STATE_CORRUPTION": {
        "reason": "Critical state files are corrupted. Operations cannot continue safely.",
        "recommended_command": "nse-paper-clear-stale --force  # check backups first",
        "severity": "P1",
    },
    "LOW_CONFIDENCE": {
        "reason": "Diagnostic confidence is below threshold. Cannot determine safe action automatically.",
        "recommended_command": "nse-auto-healer --status  # check current status manually",
        "severity": "P2",
    },
    "OPEN_POSITIONS_EXIST": {
        "reason": "Open positions exist and the planned action may affect them. Manual oversight required.",
        "recommended_command": "nse-paper-status  # check positions, then evaluate manually",
        "severity": "P2",
    },
    "UNKNOWN_ROOT_CAUSE": {
        "reason": "Root cause is unknown but severity is P1 or higher. Manual investigation required.",
        "recommended_command": "nse-auto-healer --once --report-only  # generate detailed report",
        "severity": "P1",
    },
}


def should_escalate(doctors: dict[str, DoctorResult], actions: list[PlanAction]) -> list[EscalationDecision]:
    escalations: list[EscalationDecision] = []
    now = utc_now()

    for result in doctors.values():
        if result.status in (DiagnosticStatus.STOP.value, DiagnosticStatus.HUMAN_REQUIRED.value, DiagnosticStatus.BLOCKED.value):
            for fact in (result.facts or []):
                if fact.human_required or fact.status in (DiagnosticStatus.STOP.value,):
                    reason_template = ESCALATION_REASONS.get(fact.fact_id, {
                        "reason": f"Condition {fact.fact_id} requires human attention",
                        "recommended_command": "",
                        "severity": fact.severity,
                    })
                    escalations.append(EscalationDecision(
                        action_id=fact.fact_id,
                        reason=reason_template["reason"],
                        evidence={"fact_id": fact.fact_id, "category": fact.category, "message": fact.message},
                        recommended_command=reason_template["recommended_command"],
                        severity=reason_template.get("severity", fact.severity),
                        timestamp=now.isoformat(),
                    ))

    for action in actions:
        if action.mode == "HUMAN_REQUIRED":
            reason_template = ESCALATION_REASONS.get(action.action_id, {
                "reason": f"Action {action.title} requires human intervention",
                "recommended_command": "",
                "severity": "P1",
            })
            if action.action_id not in [e.action_id for e in escalations]:
                escalations.append(EscalationDecision(
                    action_id=action.action_id,
                    reason=reason_template["reason"],
                    evidence={"plan_item": action.title, "mode": action.mode},
                    recommended_command=reason_template["recommended_command"],
                    severity=reason_template.get("severity", "P1"),
                    timestamp=now.isoformat(),
                ))

        if action.forbidden_if_kill_switch_halted:
            for e in escalations:
                if e.action_id == "KILL_SWITCH_HALTED" and action.action_id not in [x.action_id for x in escalations]:
                    escalations.append(EscalationDecision(
                        action_id=action.action_id,
                        reason=f"Cannot execute {action.title} while kill switch is halted",
                        evidence={"action": action.action_id},
                        recommended_command="Resolve kill switch halt first",
                        severity="P0",
                        timestamp=now.isoformat(),
                    ))

    return escalations
