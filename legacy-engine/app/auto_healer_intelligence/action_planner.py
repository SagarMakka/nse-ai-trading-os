from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal

from app.auto_healer_intelligence.diagnostics import DiagnosticStatus, DiagnosticFact, DoctorResult
from app.auto_healer_intelligence.root_cause_ranker import RootCauseCandidate, rank_root_causes
from app.auto_healer_intelligence.confidence import compute_confidence, confidence_from_doctor_facts
from app.auto_healer_intelligence.constants import MIN_CONFIDENCE_TO_EXECUTE_DEFAULT
from app.auto_healer_intelligence.utils import utc_now


@dataclass
class PlanAction:
    action_id: str
    title: str
    category: str
    mode: str
    reason: str
    evidence: dict[str, Any] | None = None
    preconditions: list[str] = field(default_factory=list)
    postconditions: list[str] = field(default_factory=list)
    rollback_possible: bool = False
    rollback_plan: str = ""
    confidence_score: float = 0.0
    risk_if_do_nothing: str = ""
    risk_if_execute: str = ""
    expected_effect: str = ""
    safe_to_execute_now: bool = False
    requires_market_closed: bool = False
    requires_no_open_position: bool = False
    requires_manual_approval: bool = True
    forbidden_if_live_flags_unsafe: bool = True
    forbidden_if_kill_switch_halted: bool = True
    forbidden_if_open_position: bool = False
    maximum_attempts: int = 1
    cool_down_seconds: int = 0
    status: str = "PLANNED"


ACTION_PLANNER_RULES: dict[str, dict[str, Any]] = {
    "DHAN_TOKEN_EXPIRED": {
        "title": "Renew Dhan access token",
        "category": "DHAN_AUTH",
        "mode": "HUMAN_REQUIRED",
        "requires_manual_approval": True,
        "risk_if_do_nothing": "Cannot authenticate with Dhan - no market data or order placement",
        "risk_if_execute": "Cannot auto-renew - token must be obtained from Dhan web console",
        "expected_effect": "Token renewed, Dhan auth restored",
        "forbidden_if_live_flags_unsafe": False,
        "forbidden_if_kill_switch_halted": False,
    },
    "DHAN_TOKEN_MISSING": {
        "title": "Set DHAN_ACCESS_TOKEN in .env",
        "category": "DHAN_AUTH",
        "mode": "HUMAN_REQUIRED",
        "requires_manual_approval": True,
        "risk_if_do_nothing": "Cannot authenticate with Dhan - all Dhan operations blocked",
        "risk_if_execute": "Cannot auto-set - must be manually added to .env",
        "expected_effect": "Dhan authentication enabled",
        "forbidden_if_live_flags_unsafe": False,
        "forbidden_if_kill_switch_halted": False,
    },
    "DHAN_TOKEN_EXPIRING_SOON": {
        "title": "Schedule Dhan token renewal",
        "category": "DHAN_AUTH",
        "mode": "HUMAN_REQUIRED",
        "requires_manual_approval": True,
        "risk_if_do_nothing": "Token may expire during trading session",
        "risk_if_execute": "Cannot auto-renew",
        "expected_effect": "Token renewed before expiry",
        "forbidden_if_live_flags_unsafe": False,
        "forbidden_if_kill_switch_halted": False,
    },
    "KILL_SWITCH_HALTED": {
        "title": "Investigate and resolve kill switch halt",
        "category": "PAPER_SAFETY",
        "mode": "STOP",
        "requires_manual_approval": True,
        "risk_if_do_nothing": "All trading operations blocked",
        "risk_if_execute": "Must investigate root cause before resetting",
        "expected_effect": "Kill switch reset, operations resume",
        "forbidden_if_live_flags_unsafe": True,
        "forbidden_if_kill_switch_halted": True,
    },
    "LIVE_FLAGS_UNSAFE": {
        "title": "Disable live trading flags",
        "category": "PAPER_SAFETY",
        "mode": "STOP",
        "requires_manual_approval": True,
        "risk_if_do_nothing": "Live trading may be possible - safety violation",
        "risk_if_execute": "Must manually update .env",
        "expected_effect": "Live flags disabled, paper-only mode confirmed",
        "forbidden_if_live_flags_unsafe": True,
        "forbidden_if_kill_switch_halted": False,
    },
    "WEBSOCKET_CLIENT_MISSING_WHEN_ENABLED": {
        "title": "Install websocket-client package",
        "category": "WEBSOCKET",
        "mode": "HUMAN_REQUIRED",
        "requires_manual_approval": True,
        "risk_if_do_nothing": "WebSocket feed not available, using REST/LTP cache fallback",
        "risk_if_execute": "pip install websocket-client (requires pip access)",
        "expected_effect": "WebSocket dependency available",
        "forbidden_if_live_flags_unsafe": False,
        "forbidden_if_kill_switch_halted": False,
    },
    "FINAL30_NOT_LOCKED": {
        "title": "Lock Final30 universe",
        "category": "FINAL30",
        "mode": "PLAN_ONLY",
        "requires_manual_approval": True,
        "risk_if_do_nothing": "Cannot enter positions without locked universe",
        "risk_if_execute": "Running nse-final-30 will build and lock the universe",
        "expected_effect": "Final30 locked, paper entry enabled",
        "forbidden_if_live_flags_unsafe": True,
        "forbidden_if_kill_switch_halted": True,
    },
    "FINAL30_STALE_LOCK_DATE": {
        "title": "Re-lock Final30 for current trading day",
        "category": "FINAL30",
        "mode": "APPROVAL_REQUIRED",
        "requires_manual_approval": True,
        "risk_if_do_nothing": "Using stale universe from previous day",
        "risk_if_execute": "Running nse-final-30 will rebuild for today",
        "expected_effect": "Final30 locked with current day symbols",
        "forbidden_if_live_flags_unsafe": True,
        "forbidden_if_kill_switch_halted": True,
    },
    "PAPER_AUTO_APPROVAL_ENABLEMENT": {
        "title": "Enable paper auto-approval",
        "category": "PAPER_SAFETY",
        "mode": "APPROVAL_REQUIRED",
        "requires_manual_approval": True,
        "risk_if_do_nothing": "Manual approval required for each paper order",
        "risk_if_execute": "Paper orders placed automatically per strategy signals",
        "expected_effect": "Automated paper order placement",
        "forbidden_if_live_flags_unsafe": True,
        "forbidden_if_kill_switch_halted": True,
    },
    "PROVIDER_STATE_AUTH_FAILED": {
        "title": "Resolve provider authentication failure",
        "category": "PROVIDER",
        "mode": "HUMAN_REQUIRED",
        "requires_manual_approval": True,
        "risk_if_do_nothing": "No market data available",
        "risk_if_execute": "Check Dhan credentials and provider connectivity",
        "expected_effect": "Provider auth restored",
        "forbidden_if_live_flags_unsafe": False,
        "forbidden_if_kill_switch_halted": False,
    },
    "PROVIDER_STATE_WARMING": {
        "title": "Wait for provider warmup",
        "category": "PROVIDER",
        "mode": "OBSERVE_ONLY",
        "requires_manual_approval": False,
        "risk_if_do_nothing": "Provider may complete warmup automatically",
        "risk_if_execute": "N/A - observation only",
        "expected_effect": "Provider reaches ready state",
        "forbidden_if_live_flags_unsafe": False,
        "forbidden_if_kill_switch_halted": False,
    },
    "PROVIDER_COOLDOWN_ACTIVE": {
        "title": "Wait for provider cooldown",
        "category": "PROVIDER",
        "mode": "OBSERVE_ONLY",
        "requires_manual_approval": False,
        "risk_if_do_nothing": "Cooldown will expire automatically",
        "risk_if_execute": "N/A - observation only",
        "expected_effect": "Provider resumes after cooldown",
        "forbidden_if_live_flags_unsafe": False,
        "forbidden_if_kill_switch_halted": False,
    },
    "PROVIDER_NO_FRESH_DATA": {
        "title": "Investigate provider data quality",
        "category": "PROVIDER",
        "mode": "PLAN_ONLY",
        "requires_manual_approval": False,
        "risk_if_do_nothing": "SL/TP may use stale data",
        "risk_if_execute": "Check Dhan market data pipeline",
        "expected_effect": "Provider delivers fresh data",
        "forbidden_if_live_flags_unsafe": False,
        "forbidden_if_kill_switch_halted": False,
    },
    "TICK_CACHE_STALE_WITH_OPEN_POSITIONS": {
        "title": "Refresh tick cache for open positions",
        "category": "TICK_FEED",
        "mode": "PLAN_ONLY",
        "requires_manual_approval": False,
        "risk_if_do_nothing": "SL/TP may trigger incorrectly based on stale data",
        "risk_if_execute": "Restart tick feed to refresh cache",
        "expected_effect": "Fresh tick data for SL/TP monitoring",
        "forbidden_if_live_flags_unsafe": False,
        "forbidden_if_kill_switch_halted": True,
    },
    "SESSION_STATE_STALE_DATE": {
        "title": "Clear stale session state",
        "category": "SESSION",
        "mode": "APPROVAL_REQUIRED",
        "requires_manual_approval": True,
        "risk_if_do_nothing": "Session state from previous day may cause conflicts",
        "risk_if_execute": "Running nse-paper-clear-stale clears old state",
        "expected_effect": "Session state reset for current day",
        "forbidden_if_live_flags_unsafe": True,
        "forbidden_if_kill_switch_halted": True,
    },
    "CACHE_CRITICAL_STATE_BLOCKED": {
        "title": "Repair corrupted state files",
        "category": "STATE_CORRUPTION",
        "mode": "HUMAN_REQUIRED",
        "requires_manual_approval": True,
        "risk_if_do_nothing": "Cannot proceed with corrupted state",
        "risk_if_execute": "Restore from backup or repair state files",
        "expected_effect": "State files healthy",
        "forbidden_if_live_flags_unsafe": True,
        "forbidden_if_kill_switch_halted": True,
    },
    "POS_STALE_PREVIOUS_DAY": {
        "title": "Close stale previous-day positions",
        "category": "POSITION",
        "mode": "APPROVAL_REQUIRED",
        "requires_manual_approval": True,
        "risk_if_do_nothing": "Stale positions may prevent new entries",
        "risk_if_execute": "Run nse-paper-eod-squareoff to close stale positions",
        "expected_effect": "All positions squared off",
        "forbidden_if_live_flags_unsafe": True,
        "forbidden_if_kill_switch_halted": True,
    },
    "CONTRADICTION_LIVE_FLAGS_UNSAFE_BUT_PAPER_READY": {
        "title": "Fix contradictory live flags state",
        "category": "CONTRADICTION",
        "mode": "STOP",
        "requires_manual_approval": True,
        "risk_if_do_nothing": "Critical safety violation - contradictory state",
        "risk_if_execute": "Update .env to correct live flags",
        "expected_effect": "Safety flags consistent",
        "forbidden_if_live_flags_unsafe": True,
        "forbidden_if_kill_switch_halted": True,
    },
}


def build_plan(doctors: dict[str, DoctorResult]) -> list[PlanAction]:
    root_causes = rank_root_causes(doctors)
    actions: list[PlanAction] = []
    seen_action_ids: set[str] = set()

    for rc in root_causes:
        for fact in rc.evidence:
            rule_key = fact.fact_id
            rule = ACTION_PLANNER_RULES.get(rule_key)
            if rule is None:
                alt_key = _find_alternative_rule(rc.category.value, rc.severity)
                if alt_key:
                    rule = ACTION_PLANNER_RULES.get(alt_key)
            if rule is None:
                continue

            action_id = rule_key
            if action_id in seen_action_ids:
                continue
            seen_action_ids.add(action_id)

            total_conf = (rc.confidence + fact.confidence) / 2 if hasattr(fact, 'confidence') else rc.confidence
            if total_conf < MIN_CONFIDENCE_TO_EXECUTE_DEFAULT * 0.5:
                actions.append(PlanAction(
                    action_id=action_id,
                    title=rule["title"],
                    category=rule["category"],
                    mode="OBSERVE_ONLY",
                    reason=f"Confidence too low ({total_conf:.2f}) for action",
                    confidence_score=total_conf,
                    requires_manual_approval=True,
                    status="LOW_CONFIDENCE",
                ))
                continue

            actions.append(PlanAction(
                action_id=action_id,
                title=rule["title"],
                category=rule["category"],
                mode=rule.get("mode", "PLAN_ONLY"),
                reason=f"{fact.message[:200] if hasattr(fact, 'message') else rc.recommended_action}",
                evidence={"fact_id": rule_key, "severity": rc.severity, "confidence": total_conf},
                confidence_score=total_conf,
                risk_if_do_nothing=rule.get("risk_if_do_nothing", ""),
                risk_if_execute=rule.get("risk_if_execute", ""),
                expected_effect=rule.get("expected_effect", ""),
                safe_to_execute_now=rule.get("mode") in ("SAFE_AUTO_ELIGIBLE", "OBSERVE_ONLY") and total_conf >= MIN_CONFIDENCE_TO_EXECUTE_DEFAULT,
                requires_market_closed=rule.get("requires_market_closed", False),
                requires_no_open_position=rule.get("requires_no_open_position", False),
                requires_manual_approval=rule.get("requires_manual_approval", True),
                forbidden_if_live_flags_unsafe=rule.get("forbidden_if_live_flags_unsafe", True),
                forbidden_if_kill_switch_halted=rule.get("forbidden_if_kill_switch_halted", True),
                status="PLANNED",
            ))

    if not actions:
        actions.append(PlanAction(
            action_id="NO_ACTION_REQUIRED",
            title="No action required",
            category="REPORTING",
            mode="OBSERVE_ONLY",
            reason="All systems appear healthy",
            confidence_score=1.0,
            requires_manual_approval=False,
            status="COMPLETE",
        ))

    return actions


def _find_alternative_rule(category: str, severity: str) -> str | None:
    mapping = {
        ("PROVIDER", "P1"): "PROVIDER_STATE_AUTH_FAILED",
        ("PROVIDER", "P2"): "PROVIDER_NO_FRESH_DATA",
        ("FINAL30", "P1"): "FINAL30_NOT_LOCKED",
        ("SESSION", "P1"): "SESSION_STATE_STALE_DATE",
        ("CONTRADICTION", "P0"): "CONTRADICTION_LIVE_FLAGS_UNSAFE_BUT_PAPER_READY",
    }
    return mapping.get((category, severity))
