from __future__ import annotations

import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from app.auto_healer_v2.action_registry import ACTION_CLASSES, build_action
from app.auto_healer_v2.audit_reporter import AuditReporter
from app.auto_healer_v2.config import HealerConfig
from app.auto_healer_v2.issue_classifier import IssueClassifier
from app.auto_healer_v2.recovery_policy import RecoveryPolicy
from app.auto_healer_v2.root_cause_engine import RootCauseEngine
from app.auto_healer_v2.schemas import ActionResult, HealContext, HealCycleReport, VerificationResult
from app.auto_healer_v2.severity import HealingMode, Severity, parse_mode


class AutoHealerOrchestrator:
    def __init__(self, config: HealerConfig | None = None):
        self.config = config or HealerConfig.load()
        self.classifier = IssueClassifier(self.config)
        self.root_causes = RootCauseEngine()
        self.policy = RecoveryPolicy()

    def run_heal_cycle(
        self,
        mode: HealingMode | str | None = None,
        *,
        telemetry: dict[str, Any] | None = None,
        state_files: dict[str, Path] | None = None,
        dry_run: bool = False,
        plan_only: bool = False,
        write_report: bool = True,
    ) -> HealCycleReport:
        resolved_mode = parse_mode(mode or self.config.auto_heal_mode)
        run_id = f"RUN-{datetime.now().strftime('%Y%m%d')}-{uuid.uuid4().hex[:8]}"
        trading_date = (telemetry or {}).get("trading_date") or datetime.now().date().isoformat()
        safety = (telemetry or {}).get("safety") if isinstance((telemetry or {}).get("safety"), dict) else {}
        paper_safe = str(safety.get("trading_mode", "PAPER")).upper() == "PAPER" and not bool(safety.get("live_order_enabled")) and not bool(safety.get("allow_live_trading"))
        issues = self.classifier.classify(telemetry or {}, blockers=(telemetry or {}).get("current_blockers"))
        clusters = self.root_causes.cluster(issues)
        context = HealContext(
            config=self.config,
            current_issues=issues,
            root_cause_clusters=clusters,
            completed_actions=set(),
            action_attempt_counts={},
            state_files=state_files or {},
            is_dry_run=dry_run,
            is_plan_only=plan_only,
            market_state=(telemetry or {}).get("market_state") or "UNKNOWN",
            trading_date=trading_date,
            run_id=run_id,
        )
        planned: list[str] = []
        executed: list[ActionResult] = []
        skipped: list[dict[str, str]] = []
        verifications: list[VerificationResult] = []
        escalations = []
        limitations: list[str] = []

        for cluster in clusters[:3]:
            for action_id in cluster.action_sequence:
                if action_id not in ACTION_CLASSES:
                    skipped.append({"action_id": action_id, "reason": "unknown action"})
                    continue
                planned.append(action_id)
                if context.action_attempt_counts.get(action_id, 0) >= self.config.max_retry_attempts:
                    action = build_action(action_id, self.config.max_action_timeout_seconds)
                    esc = action.escalate(context, "max retries exceeded")
                    escalations.append(esc)
                    executed.append(ActionResult(action_id, "ESCALATED", esc.reason, datetime.now(), 0.0, None, esc.approval_command))
                    continue
                decision = self.policy.is_allowed(action_id, context, resolved_mode)
                if not decision.allowed:
                    status = "AWAITING_APPROVAL" if decision.mode == HealingMode.OPERATOR_APPROVAL_REQUIRED else ("SKIPPED_REPAIR_ONLY" if "repair-only" in decision.reason else "SKIPPED_POLICY_DENIED")
                    executed.append(ActionResult(action_id, status, decision.reason, datetime.now(), 0.0, None, decision.approval_command))
                    skipped.append({"action_id": action_id, "reason": decision.reason})
                    if decision.approval_command:
                        limitations.append(decision.approval_command)
                    continue
                if plan_only:
                    executed.append(ActionResult(action_id, "SKIPPED_PLAN_ONLY", "plan-only mode", datetime.now(), 0.0, None))
                    continue
                action = build_action(action_id, self.config.max_action_timeout_seconds)
                forbidden, reason = action.forbidden_conditions_present(context)
                if forbidden:
                    esc = action.escalate(context, reason)
                    escalations.append(esc)
                    executed.append(ActionResult(action_id, "ESCALATED", reason, datetime.now(), 0.0, None, esc.approval_command))
                    continue
                met, reason = action.preconditions_met(context)
                if not met:
                    executed.append(ActionResult(action_id, "SKIPPED_PRECONDITION_FAILED", reason, datetime.now(), 0.0, None))
                    skipped.append({"action_id": action_id, "reason": reason})
                    continue
                context.action_attempt_counts[action_id] = context.action_attempt_counts.get(action_id, 0) + 1
                outcome = action.execute(context)
                executed.append(outcome)
                if outcome.verification_result:
                    verifications.append(outcome.verification_result)
                if outcome.status == "SUCCESS":
                    context.completed_actions.add(action_id)
                elif outcome.status == "FAILURE":
                    action.rollback(context)
                    escalations.append(action.escalate(context, outcome.message))

        summary: dict[str, int] = {}
        for issue in issues:
            summary[issue.severity.value] = summary.get(issue.severity.value, 0) + 1
        report = HealCycleReport(
            run_id=run_id,
            timestamp=datetime.now(),
            mode=resolved_mode,
            market_state=context.market_state,
            trading_date=trading_date,
            paper_safety_confirmed=paper_safe,
            live_order_enabled=False,
            allow_live_trading=False,
            issues_detected=issues,
            severity_summary=summary,
            root_cause_clusters=clusters,
            actions_planned=planned,
            actions_executed=executed,
            actions_skipped=skipped,
            verifications=verifications,
            escalations=escalations,
            false_positive_filter_count=sum(1 for issue in issues if issue.issue_type.value == "RISK_FALSE_POSITIVE_SL_BREACH"),
            next_safe_command="nse-auto-healer --status" if escalations else None,
            limitations=limitations,
        )
        return AuditReporter(self.config.reports_root).write(report) if write_report else report


def run_heal_cycle(config: HealerConfig, mode: HealingMode) -> HealCycleReport:
    return AutoHealerOrchestrator(config).run_heal_cycle(mode)
