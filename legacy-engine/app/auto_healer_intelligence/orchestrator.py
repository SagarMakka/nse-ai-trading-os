from __future__ import annotations

from typing import Any

from app.auto_healer_intelligence.diagnostics import DoctorResult
from app.auto_healer_intelligence.startup_doctor import diagnose_startup
from app.auto_healer_intelligence.dhan_doctor import diagnose_dhan
from app.auto_healer_intelligence.websocket_doctor import diagnose_websocket
from app.auto_healer_intelligence.tick_feed_doctor import diagnose_tick_feed
from app.auto_healer_intelligence.cache_session_doctor import diagnose_cache_session
from app.auto_healer_intelligence.final30_doctor import diagnose_final30
from app.auto_healer_intelligence.provider_doctor import diagnose_provider
from app.auto_healer_intelligence.position_safety_doctor import diagnose_position_safety
from app.auto_healer_intelligence.contradiction_explainer import diagnose_contradictions
from app.auto_healer_intelligence.readiness_summary import OverallReadiness, build_readiness
from app.auto_healer_intelligence.root_cause_ranker import rank_root_causes, RootCauseCandidate
from app.auto_healer_intelligence.action_planner import build_plan, PlanAction
from app.auto_healer_intelligence.escalation import should_escalate, EscalationDecision
from app.auto_healer_intelligence.safe_executor import SafeExecutor, ExecutorResult
from app.auto_healer_intelligence.recovery_journal import write_journal_entry
from app.auto_healer_intelligence.daily_review import generate_daily_review, write_daily_review, DailyReview
from app.auto_healer_intelligence.utils import write_safe_json
from app.auto_healer_intelligence.constants import DOCTOR_LATEST_PATH, PLAN_LATEST_PATH, REPORTS_ROOT


def run_all_doctors() -> dict[str, DoctorResult]:
    return {
        "startup_doctor": diagnose_startup(),
        "dhan_doctor": diagnose_dhan(),
        "websocket_doctor": diagnose_websocket(),
        "tick_feed_doctor": diagnose_tick_feed(),
        "cache_session_doctor": diagnose_cache_session(),
        "final30_doctor": diagnose_final30(),
        "provider_doctor": diagnose_provider(),
        "position_safety_doctor": diagnose_position_safety(),
        "contradiction_explainer": diagnose_contradictions(),
    }


def run_diagnostics(*, write_report: bool = False) -> OverallReadiness:
    doctors = run_all_doctors()
    readiness = build_readiness(doctors)
    if write_report:
        write_safe_json(DOCTOR_LATEST_PATH, {
            "overall_status": readiness.overall_status,
            "blockers": readiness.blockers,
            "warnings": readiness.warnings,
            "confidence_score": readiness.confidence_score,
            "one_line_summary": readiness.one_line_summary,
            "recommended_next_action": readiness.recommended_next_action,
            "diagnostics_version": readiness.diagnostics_version,
            "timestamp": readiness.timestamp,
            "doctors": {k: _doctor_result_to_dict(v) for k, v in doctors.items()},
        })
    return readiness


def run_plan(
    readiness: OverallReadiness | None = None,
    *,
    write_report: bool = False,
) -> tuple[OverallReadiness, list[PlanAction], list[RootCauseCandidate], list[EscalationDecision]]:
    if readiness is None:
        readiness = run_diagnostics(write_report=write_report)
    root_causes = rank_root_causes(readiness.doctors)
    actions = build_plan(readiness.doctors)
    escalations = should_escalate(readiness.doctors, actions)

    if write_report:
        write_safe_json(PLAN_LATEST_PATH, {
            "overall_status": readiness.overall_status,
            "timestamp": readiness.timestamp,
            "root_causes": [_rc_to_dict(rc) for rc in root_causes],
            "actions": [_action_to_dict(a) for a in actions],
            "escalations": [_esc_to_dict(e) for e in escalations],
        })

    return readiness, actions, root_causes, escalations


def run_dry_run(*, write_report: bool = False) -> tuple[OverallReadiness, list[PlanAction], list[ExecutorResult]]:
    readiness, actions, root_causes, escalations = run_plan(write_report=False)
    executor = SafeExecutor()
    results = []
    for action in actions:
        result = executor._evaluate_and_execute(action, dry_run=True)
        results.append(result)
    if write_report:
        write_journal_entry(
            overall_status=readiness.overall_status,
            diagnostics_summary=readiness.one_line_summary,
            plan_summary=f"{len(actions)} action(s) planned",
            executed_actions=[],
            skipped_actions=[r for r in results if r.status == "SKIPPED"],
            refused_actions=[r for r in results if r.status == "REFUSED"],
            approval_required_actions=[r for r in results if r.status == "REFUSED" and "approval" in r.reason.lower()],
            human_required_actions=[r for r in results if r.status == "REFUSED" and "human" in r.reason.lower()],
            confidence_score=readiness.confidence_score,
            result="DRY_RUN_COMPLETE",
            mode="dry_run",
        )
    return readiness, actions, results


def run_daily_review() -> DailyReview:
    doctors = run_all_doctors()
    review = generate_daily_review(doctors)
    write_daily_review(review)
    return review


def run_execute_safe() -> tuple[OverallReadiness, list[PlanAction], list[ExecutorResult]]:
    readiness, actions, root_causes, escalations = run_plan(write_report=True)
    executor = SafeExecutor()
    results = executor.execute_plan(actions)
    write_journal_entry(
        overall_status=readiness.overall_status,
        diagnostics_summary=readiness.one_line_summary,
        plan_summary=f"{len(actions)} action(s) planned, {len(results)} result(s)",
        executed_actions=[r for r in results if r.status == "EXECUTED"],
        skipped_actions=[r for r in results if r.status == "SKIPPED"],
        refused_actions=[r for r in results if r.status == "REFUSED"],
        approval_required_actions=[r for r in results if r.status == "REFUSED" and "approval" in r.reason.lower()],
        human_required_actions=[r for r in results if r.status == "REFUSED" and "human" in r.reason.lower()],
        confidence_score=readiness.confidence_score,
        result="EXECUTE_SAFE_COMPLETE",
        mode="execute_safe",
    )
    return readiness, actions, results


def _doctor_result_to_dict(result: DoctorResult) -> dict[str, Any]:
    return {
        "doctor_name": result.doctor_name,
        "status": result.status,
        "blockers": result.blockers,
        "warnings": result.warnings,
        "confidence": round(result.confidence, 3),
        "evidence_summary": result.evidence_summary[:200],
        "human_required": result.human_required,
        "recommended_next_action": result.recommended_next_action,
        "fact_count": len(result.facts),
        "facts": [
            {
                "fact_id": f.fact_id,
                "category": f.category,
                "status": f.status,
                "severity": f.severity,
                "message": f.message[:300],
                "evidence": f.evidence,
                "confidence": f.confidence,
                "human_required": f.human_required,
            }
            for f in result.facts
        ],
    }


def _rc_to_dict(rc: RootCauseCandidate) -> dict[str, Any]:
    return {
        "root_cause_id": rc.root_cause_id,
        "category": rc.category.value,
        "severity": rc.severity,
        "confidence": round(rc.confidence, 3),
        "symptoms": rc.symptoms[:5],
        "trading_impact": rc.trading_impact,
        "safe_healability": rc.safe_healability,
        "human_required": rc.human_required,
        "recommended_action": rc.recommended_action,
    }


def _action_to_dict(action: PlanAction) -> dict[str, Any]:
    return {
        "action_id": action.action_id,
        "title": action.title,
        "category": action.category,
        "mode": action.mode,
        "reason": action.reason[:200],
        "confidence_score": round(action.confidence_score, 3),
        "requires_manual_approval": action.requires_manual_approval,
        "safe_to_execute_now": action.safe_to_execute_now,
        "status": action.status,
    }


def _esc_to_dict(esc: EscalationDecision) -> dict[str, Any]:
    return {
        "action_id": esc.action_id,
        "reason": esc.reason[:200],
        "recommended_command": esc.recommended_command,
        "severity": esc.severity,
        "timestamp": esc.timestamp,
    }
