from __future__ import annotations

from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

from app.runtime_integration_control_plane import (
    collect_runtime_integration_report,
    RuntimeIntegrationReport,
    READY, BLOCKED, PARTIAL, NOT_AVAILABLE, UNKNOWN as INTEGRATION_UNKNOWN,
    UNSAFE as INTEGRATION_UNSAFE,
    SESSION_CLOSED_CLEAN as INTEGRATION_SESSION_CLOSED,
    READY_FOR_PAPER_RUNTIME,
    BLOCKED_NEEDS_ACTION,
    NEXT_AUTO_HEALER_STATUS,
    NEXT_FIX_DHAN_AUTH,
    NEXT_RUN_PROVIDER_HYDRATION,
    NEXT_RUN_FINAL30_DISCOVERY,
    NEXT_RUN_FINAL30_HYDRATION_OR_REPLACEMENT,
    NEXT_FIX_PAPER_SAFETY,
    NEXT_HALT_RESUME_BLOCKED,
    NEXT_NO_NEW_ENTRIES_SESSION_CLOSED,
    NEXT_HEAL_FAST_MONITOR,
    NEXT_OPERATOR_REVIEW,
)
from app.runtime_checkpoint import (
    compute_resume_plan,
    CheckpointStage,
    StageStatus,
    ALL_STAGES as CHECKPOINT_ALL_STAGES,
)
from app.runtime_truth_graph import (
    collect_truth_graph,
    GREEN_READY_PAPER_ENTRY_ALLOWED,
    CLOSED_SESSION_NO_NEW_ENTRIES,
    BLOCKED_RUNTIME_CONTRADICTION,
    YELLOW_NO_VALID_SETUP,
)

IST = ZoneInfo("Asia/Kolkata")
SCHEMA_VERSION = "cp-integration-ip3-v1"

STATUS_READY = "READY"
STATUS_ALREADY_DONE = "ALREADY_DONE"
STATUS_NEEDS_RUN = "NEEDS_RUN"
STATUS_BLOCKED = "BLOCKED"
STATUS_SKIPPED = "SKIPPED"
STATUS_STALE = "STALE"
STATUS_UNKNOWN = "UNKNOWN"

FINAL_READY_TO_START = "READY_TO_START_PAPER_RUNTIME"
FINAL_RESUME_AVAILABLE = "RESUME_AVAILABLE"
FINAL_BLOCKED_NEEDS_ACTION = "BLOCKED_NEEDS_ACTION"
FINAL_SESSION_ALREADY_RUNNING = "SESSION_ALREADY_RUNNING"
FINAL_SESSION_CLOSED_CLEAN = "SESSION_CLOSED_CLEAN"
FINAL_UNSAFE = "UNSAFE"
FINAL_UNKNOWN = "UNKNOWN"

STEP_VERIFY_PAPER_SAFETY = "VERIFY_PAPER_SAFETY"
STEP_VERIFY_ENVIRONMENT = "VERIFY_ENVIRONMENT"
STEP_VERIFY_DHAN_AUTH = "VERIFY_DHAN_AUTH"
STEP_VERIFY_PROVIDER = "VERIFY_PROVIDER"
STEP_BUILD_OR_VALIDATE_ADAPTIVE_UNIVERSE = "BUILD_OR_VALIDATE_ADAPTIVE_UNIVERSE"
STEP_LOCK_OR_VALIDATE_FINAL30 = "LOCK_OR_VALIDATE_FINAL30"
STEP_VERIFY_FINAL30_TRADE_DATA = "VERIFY_FINAL30_TRADE_DATA"
STEP_CHECK_PAPER_SESSION = "CHECK_PAPER_SESSION"
STEP_CHECK_FAST_MONITOR = "CHECK_FAST_MONITOR"
STEP_CHECK_AUTO_APPROVAL = "CHECK_AUTO_APPROVAL"
STEP_START_OR_RESUME_PAPER_RUNTIME = "START_OR_RESUME_PAPER_RUNTIME"
STEP_CLOSED_SESSION_CLEAN_EXIT = "CLOSED_SESSION_CLEAN_EXIT"

CHECKPOINT_DATE_MISMATCH = "CHECKPOINT_TRADING_DATE_MISMATCH"

ALL_STARTUP_STEPS = [
    STEP_VERIFY_PAPER_SAFETY,
    STEP_VERIFY_ENVIRONMENT,
    STEP_VERIFY_DHAN_AUTH,
    STEP_VERIFY_PROVIDER,
    STEP_BUILD_OR_VALIDATE_ADAPTIVE_UNIVERSE,
    STEP_LOCK_OR_VALIDATE_FINAL30,
    STEP_VERIFY_FINAL30_TRADE_DATA,
    STEP_CHECK_PAPER_SESSION,
    STEP_CHECK_FAST_MONITOR,
    STEP_CHECK_AUTO_APPROVAL,
    STEP_START_OR_RESUME_PAPER_RUNTIME,
    STEP_CLOSED_SESSION_CLEAN_EXIT,
]

STEP_TO_CHECKPOINT = {
    STEP_VERIFY_PAPER_SAFETY: CheckpointStage.PAPER_SAFETY_DONE,
    STEP_VERIFY_ENVIRONMENT: CheckpointStage.ENVIRONMENT_READY,
    STEP_VERIFY_DHAN_AUTH: CheckpointStage.DHAN_AUTH_DONE,
    STEP_VERIFY_PROVIDER: CheckpointStage.PROVIDER_READY_DONE,
    STEP_BUILD_OR_VALIDATE_ADAPTIVE_UNIVERSE: CheckpointStage.ADAPTIVE_UNIVERSE_READY,
    STEP_LOCK_OR_VALIDATE_FINAL30: CheckpointStage.FINAL30_LOCKED_DONE,
    STEP_VERIFY_FINAL30_TRADE_DATA: CheckpointStage.FINAL30_TRADE_DATA_READY_DONE,
    STEP_CHECK_PAPER_SESSION: CheckpointStage.PAPER_SESSION_READY,
    STEP_CHECK_FAST_MONITOR: CheckpointStage.FAST_MONITOR_READY,
    STEP_CHECK_AUTO_APPROVAL: CheckpointStage.AUTO_APPROVAL_READY,
}


@dataclass
class StartupResumeStep:
    step_name: str = ""
    status: str = STATUS_UNKNOWN
    can_run_now: bool = False
    can_skip: bool = False
    blocker_code: str | None = None
    reason_code: str | None = None
    human_message: str = ""
    evidence: dict[str, Any] = field(default_factory=dict)
    next_safe_action: str = NEXT_AUTO_HEALER_STATUS
    warnings: list[str] = field(default_factory=list)


@dataclass
class StartupResumePlan:
    schema_version: str = SCHEMA_VERSION
    generated_at: str = ""
    trading_date: str = ""
    final_status: str = FINAL_UNKNOWN
    can_start: bool = False
    can_resume: bool = False
    should_not_start_new_session: bool = False
    primary_blocker: str | None = None
    blockers: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    next_safe_action: str = NEXT_AUTO_HEALER_STATUS
    resume_from_step: str | None = None
    completed_steps: list[str] = field(default_factory=list)
    pending_steps: list[str] = field(default_factory=list)
    blocked_steps: list[str] = field(default_factory=list)
    integration_final_status: str = ""
    integration_primary_blocker: str | None = None
    checkpoint_summary: dict[str, Any] = field(default_factory=dict)
    steps: list[StartupResumeStep] = field(default_factory=list)


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _now_iso() -> str:
    return _now_utc().isoformat()


def _today_ist() -> str:
    return _now_utc().astimezone(IST).date().isoformat()


def _safe_str(v: Any, fallback: str = "") -> str:
    if v is None:
        return fallback
    return str(v).strip() or fallback


def _safe_bool(v: Any, fallback: bool = False) -> bool:
    if isinstance(v, bool):
        return v
    if v is None:
        return fallback
    return bool(v)


def _safe_int(v: Any, fallback: int = 0) -> int:
    try:
        return int(v)
    except (TypeError, ValueError, OverflowError):
        return fallback


# ---------------------------------------------------------------------------
# Step builder from integration component + checkpoint
# ---------------------------------------------------------------------------
def startup_step_from_checkpoint_stage(
    step_name: str,
    integration_comp: Any | None = None,
    checkpoint_plan: dict[str, Any] | None = None,
) -> StartupResumeStep:
    cp_stage = STEP_TO_CHECKPOINT.get(step_name)
    cp_status = None
    cp_reason = None
    cp_blockers: list[str] = []

    if checkpoint_plan and cp_stage:
        for detail in checkpoint_plan.get("stages_detail", []):
            if detail.get("stage_name") == cp_stage.value:
                cp_status = detail.get("status")
                cp_reason = detail.get("reason")
                cp_blockers = detail.get("blockers") or []
                break

    comp_status = None
    comp_blocker = None
    comp_allowed = False
    if integration_comp is not None:
        comp_status = getattr(integration_comp, "status", None)
        comp_blocker = getattr(integration_comp, "blocker_code", None)
        comp_allowed = getattr(integration_comp, "allowed", False)

    step = StartupResumeStep(step_name=step_name)

    if cp_status == StageStatus.PASSED.value:
        step.status = STATUS_ALREADY_DONE
        step.can_skip = True
        step.can_run_now = False
        step.reason_code = cp_reason or "checkpoint_passed"
        step.human_message = f"{step_name}: already completed (checkpoint)"
        step.next_safe_action = NEXT_AUTO_HEALER_STATUS
    elif cp_status == StageStatus.SKIPPED.value:
        step.status = STATUS_SKIPPED
        step.can_skip = True
        step.can_run_now = False
        step.reason_code = cp_reason or "checkpoint_skipped"
        step.human_message = f"{step_name}: skipped (checkpoint)"
        step.next_safe_action = NEXT_AUTO_HEALER_STATUS
    elif cp_status == StageStatus.STALE.value:
        step.status = STATUS_STALE
        step.can_run_now = True
        step.can_skip = False
        step.reason_code = "stale_checkpoint"
        step.human_message = f"{step_name}: stale checkpoint, re-run needed"
        step.next_safe_action = f"RUN_{step_name}"
    elif comp_status == BLOCKED:
        step.status = STATUS_BLOCKED
        step.can_run_now = False
        step.can_skip = False
        step.blocker_code = comp_blocker or cp_blockers[0] if cp_blockers else "BLOCKED"
        step.reason_code = comp_blocker or (cp_reason if cp_status == StageStatus.FAILED.value else "component_blocked")
        step.human_message = f"{step_name}: blocked ({comp_blocker or cp_reason or 'unknown'})"
        step.blockers = cp_blockers or [step.blocker_code] if step.blocker_code else []
        step.next_safe_action = _next_action_for_step(step_name)
    elif comp_status == PARTIAL:
        step.status = STATUS_NEEDS_RUN
        step.can_run_now = True
        step.can_skip = False
        step.reason_code = comp_blocker or "partial"
        step.human_message = f"{step_name}: needs attention ({comp_blocker or 'partial'})"
        step.next_safe_action = _next_action_for_step(step_name)
    elif cp_status == StageStatus.FAILED.value:
        step.status = STATUS_BLOCKED
        step.can_run_now = False
        step.can_skip = False
        step.blocker_code = cp_blockers[0] if cp_blockers else "FAILED"
        step.reason_code = cp_reason or "checkpoint_failed"
        step.human_message = f"{step_name}: failed ({cp_reason or 'checkpoint'})"
        step.blockers = cp_blockers
        step.next_safe_action = _next_action_for_step(step_name)
    elif cp_status == StageStatus.IN_PROGRESS.value:
        step.status = STATUS_NEEDS_RUN
        step.can_run_now = True
        step.can_skip = False
        step.reason_code = "in_progress"
        step.human_message = f"{step_name}: in progress"
        step.next_safe_action = _next_action_for_step(step_name)
    elif comp_status == READY and comp_allowed:
        step.status = STATUS_READY
        step.can_run_now = True
        step.can_skip = True
        step.reason_code = "component_ready"
        step.human_message = f"{step_name}: component ready"
        step.next_safe_action = NEXT_AUTO_HEALER_STATUS
    else:
        step.status = STATUS_NEEDS_RUN
        step.can_run_now = True
        step.can_skip = False
        step.reason_code = "not_started"
        step.human_message = f"{step_name}: needs to run"
        step.next_safe_action = _next_action_for_step(step_name)

    return step


def startup_step_from_integration_component(
    step_name: str,
    component: Any | None = None,
) -> StartupResumeStep:
    step = StartupResumeStep(step_name=step_name)

    if component is None:
        step.status = STATUS_UNKNOWN
        step.reason_code = "component_unavailable"
        step.human_message = f"{step_name}: integration component unavailable"
        return step

    comp_status = getattr(component, "status", None)
    comp_allowed = getattr(component, "allowed", False)
    comp_blocker = getattr(component, "blocker_code", None)

    step.evidence = getattr(component, "evidence", {})
    step.warnings = getattr(component, "warnings", [])

    if comp_status == READY and comp_allowed:
        step.status = STATUS_READY
        step.can_run_now = True
        step.can_skip = True
        step.reason_code = "ready"
        step.human_message = f"{step_name}: ready"
        step.next_safe_action = NEXT_AUTO_HEALER_STATUS
    elif comp_status == BLOCKED:
        step.status = STATUS_BLOCKED
        step.can_run_now = False
        step.blocker_code = comp_blocker or "BLOCKED"
        step.reason_code = comp_blocker or "blocked"
        step.human_message = f"{step_name}: {comp_blocker or 'blocked'}"
        step.next_safe_action = _next_action_for_step(step_name)
    elif comp_status == NOT_AVAILABLE:
        step.status = STATUS_SKIPPED
        step.can_skip = True
        step.can_run_now = False
        step.reason_code = "not_available"
        step.human_message = f"{step_name}: not available"
        step.next_safe_action = NEXT_AUTO_HEALER_STATUS
    elif comp_status == PARTIAL:
        step.status = STATUS_NEEDS_RUN
        step.can_run_now = True
        step.reason_code = comp_blocker or "partial"
        step.human_message = f"{step_name}: partial ({comp_blocker or 'attention'})"
        step.next_safe_action = _next_action_for_step(step_name)
    else:
        step.status = STATUS_NEEDS_RUN
        step.can_run_now = True
        step.reason_code = comp_blocker or "needs_run"
        step.human_message = f"{step_name}: needs run"
        step.next_safe_action = _next_action_for_step(step_name)

    return step


def _next_action_for_step(step_name: str) -> str:
    mapping = {
        STEP_VERIFY_PAPER_SAFETY: NEXT_FIX_PAPER_SAFETY,
        STEP_VERIFY_ENVIRONMENT: "CHECK_ENVIRONMENT_SETUP",
        STEP_VERIFY_DHAN_AUTH: NEXT_FIX_DHAN_AUTH,
        STEP_VERIFY_PROVIDER: NEXT_RUN_PROVIDER_HYDRATION,
        STEP_BUILD_OR_VALIDATE_ADAPTIVE_UNIVERSE: "BUILD_ADAPTIVE_UNIVERSE",
        STEP_LOCK_OR_VALIDATE_FINAL30: NEXT_RUN_FINAL30_DISCOVERY,
        STEP_VERIFY_FINAL30_TRADE_DATA: NEXT_RUN_FINAL30_HYDRATION_OR_REPLACEMENT,
        STEP_CHECK_PAPER_SESSION: "CHECK_PAPER_SESSION",
        STEP_CHECK_FAST_MONITOR: NEXT_HEAL_FAST_MONITOR,
        STEP_CHECK_AUTO_APPROVAL: "ENABLE_AUTO_APPROVAL",
        STEP_START_OR_RESUME_PAPER_RUNTIME: "DIAGNOSTIC_READY_TO_START",
        STEP_CLOSED_SESSION_CLEAN_EXIT: NEXT_NO_NEW_ENTRIES_SESSION_CLOSED,
    }
    return mapping.get(step_name, NEXT_AUTO_HEALER_STATUS)


# ---------------------------------------------------------------------------
# Main plan builder
# ---------------------------------------------------------------------------
def build_startup_resume_plan(
    integration_report: RuntimeIntegrationReport | None = None,
    checkpoint_plan: dict[str, Any] | None = None,
    *,
    now: datetime | None = None,
    dry_run: bool = True,
) -> StartupResumePlan:
    _ = dry_run
    now = now or _now_utc()
    generated_at = now.isoformat()
    trading_date = _today_ist()

    if integration_report is None:
        integration_report = collect_runtime_integration_report(dry_run=True)
    if checkpoint_plan is None:
        checkpoint_plan = compute_resume_plan(check_only=True)

    plan = StartupResumePlan(
        schema_version=SCHEMA_VERSION,
        generated_at=generated_at,
        trading_date=trading_date,
        integration_final_status=integration_report.final_status,
        integration_primary_blocker=integration_report.primary_blocker,
        checkpoint_summary={
            "trading_date": checkpoint_plan.get("trading_date"),
            "can_resume": checkpoint_plan.get("can_resume"),
            "failed_stage": checkpoint_plan.get("failed_stage"),
            "next_stage_to_run": checkpoint_plan.get("next_stage_to_run"),
            "completed_stages": checkpoint_plan.get("completed_stages", []),
        },
    )

    integration_components = integration_report.components
    truth_comp = integration_components.get("runtime_truth_graph")
    provider_comp = integration_components.get("provider_data_contract")
    final30_comp = integration_components.get("verified_final30_snapshot")
    lifecycle_comp = integration_components.get("paper_execution_lifecycle")
    checkpoint_comp = integration_components.get("runtime_checkpoint")

    all_blockers: list[str] = list(integration_report.blockers)
    all_warnings: list[str] = list(integration_report.warnings)

    steps: list[StartupResumeStep] = []
    completed_steps: list[str] = []
    pending_steps: list[str] = []
    blocked_steps: list[str] = []

    for step_name in ALL_STARTUP_STEPS:
        step = _evaluate_step(
            step_name,
            integration_components,
            checkpoint_plan,
            integration_report,
        )
        steps.append(step)

        if step.status in (STATUS_READY, STATUS_ALREADY_DONE):
            completed_steps.append(step_name)
        elif step.status == STATUS_BLOCKED:
            blocked_steps.append(step_name)
            if step.blocker_code and step.blocker_code not in all_blockers:
                all_blockers.append(step.blocker_code)
        elif step.status in (STATUS_NEEDS_RUN, STATUS_STALE):
            pending_steps.append(step_name)

        if step.warnings:
            for w in step.warnings:
                if w not in all_warnings:
                    all_warnings.append(w)

    plan.steps = steps
    plan.completed_steps = completed_steps
    plan.pending_steps = pending_steps
    plan.blocked_steps = blocked_steps

    # Determine primary blocker
    primary_blocker = integration_report.primary_blocker
    if not primary_blocker and blocked_steps:
        for step in steps:
            if step.status == STATUS_BLOCKED and step.blocker_code:
                primary_blocker = step.blocker_code
                break
    plan.primary_blocker = primary_blocker

    # Compute resume_from_step: first blocked or pending step
    resume_from = None
    for step in steps:
        if step.status == STATUS_BLOCKED:
            resume_from = step.step_name
            break
    if resume_from is None:
        for step in steps:
            if step.status == STATUS_NEEDS_RUN:
                resume_from = step.step_name
                break
    plan.resume_from_step = resume_from

    checkpoint_date_stale = bool(checkpoint_plan.get("today_changed")) or any(
        str(reason).upper() in {CHECKPOINT_DATE_MISMATCH, "CHECKPOINT_TRADING_DATE_MISMATCH"}
        or "TRADING_DATE" in str(reason).upper()
        for reason in checkpoint_plan.get("cannot_resume_reasons", []) or []
    )
    if checkpoint_date_stale or (
        checkpoint_comp is not None and getattr(checkpoint_comp, "blocker_code", None) == CHECKPOINT_DATE_MISMATCH
    ):
        if CHECKPOINT_DATE_MISMATCH not in all_blockers:
            all_blockers.append(CHECKPOINT_DATE_MISMATCH)
        plan.final_status = FINAL_BLOCKED_NEEDS_ACTION
        plan.can_start = False
        plan.can_resume = False
        plan.should_not_start_new_session = True
        plan.primary_blocker = plan.primary_blocker or CHECKPOINT_DATE_MISMATCH
        plan.next_safe_action = NEXT_HALT_RESUME_BLOCKED
        plan.blockers = all_blockers
        plan.warnings = all_warnings
        return plan

    # Check session closed early
    if integration_report.final_status == INTEGRATION_SESSION_CLOSED:
        plan.final_status = FINAL_SESSION_CLOSED_CLEAN
        plan.can_start = False
        plan.can_resume = False
        plan.should_not_start_new_session = True
        plan.next_safe_action = NEXT_NO_NEW_ENTRIES_SESSION_CLOSED
        plan.blockers = all_blockers
        plan.warnings = all_warnings
        return plan

    # Check unsafe early
    if integration_report.final_status == INTEGRATION_UNSAFE or (
        truth_comp and truth_comp.blocker_code == BLOCKED_RUNTIME_CONTRADICTION
    ):
        plan.final_status = FINAL_UNSAFE
        plan.can_start = False
        plan.can_resume = False
        plan.should_not_start_new_session = True
        plan.next_safe_action = NEXT_FIX_PAPER_SAFETY
        plan.blockers = all_blockers
        plan.warnings = all_warnings
        return plan

    # Determine if session already running
    session_status = None
    if lifecycle_comp:
        lifecycle_evidence = getattr(lifecycle_comp, "evidence", {}) if isinstance(getattr(lifecycle_comp, "evidence", {}), dict) else {}
        lifecycle_summary = lifecycle_evidence.get("paper_execution_lifecycle") if isinstance(lifecycle_evidence.get("paper_execution_lifecycle"), dict) else {}
        open_positions = _safe_int(
            lifecycle_summary.get("open_positions_count")
            if lifecycle_summary.get("open_positions_count") is not None
            else lifecycle_evidence.get("open_positions_count", 0)
        )
        lifecycle_attention = bool(
            lifecycle_summary.get("paper_exit_attention_required")
            or lifecycle_summary.get("should_block_due_to_execution_lifecycle")
            or getattr(lifecycle_comp, "blocker_code", None)
            in {"EXIT_REQUIRED", "MONITOR_STALE", "MISSING_STOP_LOSS", "MISSING_TARGET"}
        )
        if not lifecycle_attention and (
            getattr(lifecycle_comp, "blocker_code", None) == "POSITION_OPEN" or open_positions > 0
        ):
            plan.final_status = FINAL_SESSION_ALREADY_RUNNING
            plan.can_start = False
            plan.can_resume = False
            plan.should_not_start_new_session = True
            plan.next_safe_action = "MONITOR_POSITIONS"
            plan.blockers = all_blockers
            plan.warnings = all_warnings
            plan.blockers.append("SESSION_ALREADY_RUNNING")
            return plan

    # Check open positions -> should_not_start_new_session
    open_positions = getattr(lifecycle_comp, "evidence", {}).get("open_positions_count", 0)
    if _safe_int(open_positions) > 0:
        plan.should_not_start_new_session = True

    # Final status logic
    has_blocked = bool(blocked_steps)
    has_pending = bool(pending_steps)

    if has_blocked:
        plan.final_status = FINAL_BLOCKED_NEEDS_ACTION
        plan.can_start = False
        plan.can_resume = False
        blocked_step = next((s for s in steps if s.status == STATUS_BLOCKED and s.next_safe_action), None)
        plan.next_safe_action = (
            blocked_step.next_safe_action
            if blocked_step is not None
            else integration_report.next_safe_action or NEXT_OPERATOR_REVIEW
        )
    elif has_pending:
        plan.final_status = FINAL_RESUME_AVAILABLE
        plan.can_start = False
        plan.can_resume = bool(
            checkpoint_plan.get("can_resume")
            and integration_report.paper_entry_allowed
            and integration_report.can_resume_existing_session
            and not plan.should_not_start_new_session
        )
        plan.next_safe_action = f"RESUME_AT_{resume_from}" if resume_from else NEXT_AUTO_HEALER_STATUS
    else:
        plan.final_status = FINAL_READY_TO_START
        plan.can_start = bool(
            integration_report.paper_entry_allowed
            and integration_report.can_start_new_session
            and not plan.should_not_start_new_session
        )
        plan.can_resume = bool(
            checkpoint_plan.get("can_resume")
            and integration_report.paper_entry_allowed
            and integration_report.can_resume_existing_session
            and not plan.should_not_start_new_session
        )
        if not plan.can_start:
            plan.final_status = FINAL_BLOCKED_NEEDS_ACTION
            plan.primary_blocker = plan.primary_blocker or "START_GATES_NOT_READY"
            if "START_GATES_NOT_READY" not in all_blockers:
                all_blockers.append("START_GATES_NOT_READY")
            plan.next_safe_action = integration_report.next_safe_action or NEXT_OPERATOR_REVIEW
        else:
            plan.next_safe_action = "DIAGNOSTIC_READY_TO_START"

    plan.blockers = all_blockers
    plan.warnings = all_warnings

    if not plan.primary_blocker and all_blockers:
        plan.primary_blocker = all_blockers[0]

    return plan


def _evaluate_step(
    step_name: str,
    components: dict[str, Any],
    checkpoint_plan: dict[str, Any],
    report: RuntimeIntegrationReport,
) -> StartupResumeStep:
    cp_stage = STEP_TO_CHECKPOINT.get(step_name)
    cp_status = None
    cp_passed = False
    cp_skipped = False
    cp_failed = False
    cp_reason = None
    cp_blockers: list[str] = []

    if checkpoint_plan and cp_stage:
        for detail in checkpoint_plan.get("stages_detail", []):
            if detail.get("stage_name") == cp_stage.value:
                cp_status = detail.get("status")
                cp_passed = cp_status == StageStatus.PASSED.value
                cp_skipped = cp_status == StageStatus.SKIPPED.value
                cp_failed = cp_status == StageStatus.FAILED.value
                cp_reason = detail.get("reason")
                cp_blockers = detail.get("blockers") or []
                break

    if step_name == STEP_CLOSED_SESSION_CLEAN_EXIT:
        if report.final_status == INTEGRATION_SESSION_CLOSED:
            return StartupResumeStep(
                step_name=step_name, status=STATUS_READY,
                can_skip=True, can_run_now=False,
                reason_code="session_closed_clean",
                human_message="Session closed clean, no action needed",
                next_safe_action=NEXT_NO_NEW_ENTRIES_SESSION_CLOSED,
            )
        if cp_passed:
            return StartupResumeStep(
                step_name=step_name, status=STATUS_ALREADY_DONE,
                can_skip=True, can_run_now=False,
                reason_code=cp_reason or "checkpoint_passed",
                human_message="Closed session exit already done",
                next_safe_action=NEXT_NO_NEW_ENTRIES_SESSION_CLOSED,
            )
        return StartupResumeStep(
            step_name=step_name, status=STATUS_SKIPPED,
            can_skip=True, can_run_now=False,
            reason_code="session_not_closed",
            human_message="Session not closed, skip exit step",
            next_safe_action=NEXT_AUTO_HEALER_STATUS,
        )

    if step_name == STEP_VERIFY_PAPER_SAFETY:
        if cp_failed:
            return StartupResumeStep(
                step_name=step_name, status=STATUS_BLOCKED,
                can_run_now=False,
                blocker_code=cp_blockers[0] if cp_blockers else "CHECKPOINT_FAILED",
                reason_code=cp_reason or "checkpoint_failed",
                human_message=f"Paper safety checkpoint failed: {cp_reason or 'unknown'}",
            )
        truth = components.get("runtime_truth_graph")
        safety_ok = truth is not None and truth.status == READY and truth.allowed
        if report.final_status == INTEGRATION_UNSAFE:
            return StartupResumeStep(
                step_name=step_name, status=STATUS_BLOCKED,
                can_run_now=False,
                blocker_code="UNSAFE",
                reason_code="runtime_unsafe",
                human_message="PAPER safety flags UNSAFE",
                next_safe_action=NEXT_FIX_PAPER_SAFETY,
            )
        if cp_passed:
            return StartupResumeStep(
                step_name=step_name, status=STATUS_ALREADY_DONE,
                can_skip=True, can_run_now=False,
                reason_code=cp_reason or "checkpoint_passed",
                human_message="Paper safety verified (checkpoint)",
                next_safe_action=NEXT_AUTO_HEALER_STATUS,
            )
        if safety_ok:
            return StartupResumeStep(
                step_name=step_name, status=STATUS_READY,
                can_skip=True, can_run_now=True,
                reason_code="component_ready",
                human_message="Paper safety: all flags PAPER mode",
                next_safe_action=NEXT_AUTO_HEALER_STATUS,
            )
        blocker = truth.blocker_code if truth else "UNKNOWN"
        return StartupResumeStep(
            step_name=step_name, status=STATUS_BLOCKED,
            can_run_now=False,
            blocker_code=blocker,
            reason_code=blocker,
            human_message=f"Paper safety blocked: {blocker}",
            next_safe_action=NEXT_FIX_PAPER_SAFETY,
        )

    if step_name == STEP_VERIFY_ENVIRONMENT:
        if cp_failed:
            return StartupResumeStep(
                step_name=step_name, status=STATUS_BLOCKED,
                can_run_now=False,
                blocker_code=cp_blockers[0] if cp_blockers else "ENVIRONMENT_CHECK_FAILED",
                reason_code=cp_reason or "checkpoint_failed",
                human_message=f"Environment checkpoint failed: {cp_reason or 'unknown'}",
            )
        if cp_passed:
            return StartupResumeStep(
                step_name=step_name, status=STATUS_ALREADY_DONE,
                can_skip=True, can_run_now=False,
                reason_code=cp_reason or "checkpoint_passed",
                human_message="Environment verified (checkpoint)",
                next_safe_action=NEXT_AUTO_HEALER_STATUS,
            )
        return StartupResumeStep(
            step_name=step_name, status=STATUS_READY,
            can_skip=True, can_run_now=True,
            reason_code="environment_ok",
            human_message="Environment accessible",
            next_safe_action=NEXT_AUTO_HEALER_STATUS,
        )

    if step_name == STEP_VERIFY_DHAN_AUTH:
        if cp_failed:
            return StartupResumeStep(
                step_name=step_name, status=STATUS_BLOCKED,
                can_run_now=False,
                blocker_code=cp_blockers[0] if cp_blockers else "DHAN_AUTH_CHECK_FAILED",
                reason_code=cp_reason or "checkpoint_failed",
                human_message=f"Dhan auth checkpoint failed: {cp_reason or 'unknown'}",
            )
        prov = components.get("provider_data_contract")
        auth_failed = prov is not None and prov.blocker_code == "DHAN_AUTH_FAILED"
        if cp_passed:
            return StartupResumeStep(
                step_name=step_name, status=STATUS_ALREADY_DONE,
                can_skip=True, can_run_now=False,
                reason_code=cp_reason or "checkpoint_passed",
                human_message="Dhan auth verified (checkpoint)",
                next_safe_action=NEXT_AUTO_HEALER_STATUS,
            )
        if auth_failed:
            return StartupResumeStep(
                step_name=step_name, status=STATUS_BLOCKED,
                can_run_now=False,
                blocker_code="DHAN_AUTH_FAILED",
                reason_code="dhan_auth_failed",
                human_message="Dhan authentication failed",
                next_safe_action=NEXT_FIX_DHAN_AUTH,
            )
        return StartupResumeStep(
            step_name=step_name, status=STATUS_READY,
            can_skip=True, can_run_now=True,
            reason_code="auth_ok",
            human_message="Dhan auth OK",
            next_safe_action=NEXT_AUTO_HEALER_STATUS,
        )

    if step_name == STEP_VERIFY_PROVIDER:
        if cp_failed:
            return StartupResumeStep(
                step_name=step_name, status=STATUS_BLOCKED,
                can_run_now=False,
                blocker_code=cp_blockers[0] if cp_blockers else "PROVIDER_CHECK_FAILED",
                reason_code=cp_reason or "checkpoint_failed",
                human_message=f"Provider checkpoint failed: {cp_reason or 'unknown'}",
            )
        prov = components.get("provider_data_contract")
        if cp_passed:
            return StartupResumeStep(
                step_name=step_name, status=STATUS_ALREADY_DONE,
                can_skip=True, can_run_now=False,
                reason_code=cp_reason or "checkpoint_passed",
                human_message="Provider ready (checkpoint)",
                next_safe_action=NEXT_AUTO_HEALER_STATUS,
            )
        if prov is None:
            return StartupResumeStep(
                step_name=step_name, status=STATUS_UNKNOWN,
                reason_code="provider_unavailable",
                human_message="Provider component unavailable",
            )
        if prov.status == READY and prov.allowed:
            return StartupResumeStep(
                step_name=step_name, status=STATUS_READY,
                can_skip=True, can_run_now=True,
                reason_code="provider_ready",
                human_message="Provider is ready",
                next_safe_action=NEXT_AUTO_HEALER_STATUS,
            )
        if prov.blocker_code == "DHAN_AUTH_FAILED":
            return StartupResumeStep(
                step_name=step_name, status=STATUS_BLOCKED,
                can_run_now=False,
                blocker_code="DHAN_AUTH_FAILED",
                reason_code="dhan_auth_failed",
                human_message="Dhan auth failed, cannot verify provider",
                next_safe_action=NEXT_FIX_DHAN_AUTH,
            )
        blocker = prov.blocker_code or "PROVIDER_NOT_READY"
        return StartupResumeStep(
            step_name=step_name, status=STATUS_BLOCKED,
            can_run_now=False,
            blocker_code=blocker,
            reason_code=blocker,
            human_message=f"Provider blocked: {blocker}",
            next_safe_action=NEXT_RUN_PROVIDER_HYDRATION,
        )

    if step_name == STEP_BUILD_OR_VALIDATE_ADAPTIVE_UNIVERSE:
        if cp_failed:
            return StartupResumeStep(
                step_name=step_name, status=STATUS_BLOCKED,
                can_run_now=False,
                blocker_code=cp_blockers[0] if cp_blockers else "UNIVERSE_BUILD_FAILED",
                reason_code=cp_reason or "checkpoint_failed",
                human_message=f"Adaptive universe checkpoint failed: {cp_reason or 'unknown'}",
            )
        if cp_passed:
            return StartupResumeStep(
                step_name=step_name, status=STATUS_ALREADY_DONE,
                can_skip=True, can_run_now=False,
                reason_code=cp_reason or "checkpoint_passed",
                human_message="Adaptive universe ready (checkpoint)",
                next_safe_action=NEXT_AUTO_HEALER_STATUS,
            )
        f30 = components.get("verified_final30_snapshot")
        fallback_comp = components.get("provider_fallback_integration")
        fallback_warnings: list[str] = []
        if fallback_comp and fallback_comp.status == READY and fallback_comp.allowed:
            ev = getattr(fallback_comp, "evidence", {})
            eff_count = ev.get("effective_paper_ready_count", 0)
            ltp_good = ev.get("ltp_derived_good_count", 0)
            fallback_warnings.append(f"ltp_fallback_available:effective={eff_count}/ltp_good={ltp_good}")
        if f30:
            evidence = getattr(f30, "evidence", {})
            count = evidence.get("final30_count", 0)
            if count >= 20 or getattr(f30, "blocker_code", None) in {
                "FINAL30_DATA_INSUFFICIENT",
                "FINAL30_TRADE_DATA_INSUFFICIENT",
            }:
                return StartupResumeStep(
                    step_name=step_name, status=STATUS_READY,
                    can_skip=True, can_run_now=True,
                    reason_code=f"count={count}",
                    human_message=f"Adaptive universe available or Final30 already selected (count={count})",
                    warnings=fallback_warnings,
                    evidence=evidence,
                    next_safe_action=NEXT_AUTO_HEALER_STATUS,
                )
        return StartupResumeStep(
            step_name=step_name, status=STATUS_NEEDS_RUN,
            can_run_now=True,
            reason_code="universe_not_ready",
            human_message="Adaptive universe needs building",
            warnings=fallback_warnings,
            next_safe_action="BUILD_ADAPTIVE_UNIVERSE",
        )

    if step_name == STEP_LOCK_OR_VALIDATE_FINAL30:
        if cp_failed:
            return StartupResumeStep(
                step_name=step_name, status=STATUS_BLOCKED,
                can_run_now=False,
                blocker_code=cp_blockers[0] if cp_blockers else "FINAL30_LOCK_FAILED",
                reason_code=cp_reason or "checkpoint_failed",
                human_message=f"Final30 lock checkpoint failed: {cp_reason or 'unknown'}",
            )
        if cp_passed:
            return StartupResumeStep(
                step_name=step_name, status=STATUS_ALREADY_DONE,
                can_skip=True, can_run_now=False,
                reason_code=cp_reason or "checkpoint_passed",
                human_message="Final30 locked (checkpoint)",
                next_safe_action=NEXT_AUTO_HEALER_STATUS,
            )
        f30 = components.get("verified_final30_snapshot")
        if f30 and f30.blocker_code == "FINAL30_LOCK_MISSING":
            return StartupResumeStep(
                step_name=step_name, status=STATUS_BLOCKED,
                can_run_now=False,
                blocker_code="FINAL30_LOCK_MISSING",
                reason_code="final30_not_locked",
                human_message="Final30 lock is missing",
                next_safe_action=NEXT_RUN_FINAL30_DISCOVERY,
            )
        if f30 and f30.blocker_code in {
            "FINAL30_DATA_INSUFFICIENT",
            "FINAL30_TRADE_DATA_INSUFFICIENT",
        }:
            return StartupResumeStep(
                step_name=step_name, status=STATUS_READY,
                can_skip=True, can_run_now=False,
                reason_code="final30_selected_trade_data_pending",
                human_message="Final30 selected; trade data verification remains",
                next_safe_action=NEXT_AUTO_HEALER_STATUS,
            )
        if f30 and f30.status == READY and f30.allowed:
            return StartupResumeStep(
                step_name=step_name, status=STATUS_READY,
                can_skip=True, can_run_now=True,
                reason_code="final30_ready",
                human_message="Final30 ready",
                next_safe_action=NEXT_AUTO_HEALER_STATUS,
            )
        return StartupResumeStep(
            step_name=step_name, status=STATUS_NEEDS_RUN,
            can_run_now=True,
            reason_code="final30_not_ready",
            human_message="Final30 needs locking or validation",
            next_safe_action=NEXT_RUN_FINAL30_DISCOVERY,
        )

    if step_name == STEP_VERIFY_FINAL30_TRADE_DATA:
        if cp_failed:
            return StartupResumeStep(
                step_name=step_name, status=STATUS_BLOCKED,
                can_run_now=False,
                blocker_code=cp_blockers[0] if cp_blockers else "TRADE_DATA_CHECK_FAILED",
                reason_code=cp_reason or "checkpoint_failed",
                human_message=f"Trade data checkpoint failed: {cp_reason or 'unknown'}",
            )
        if cp_passed:
            return StartupResumeStep(
                step_name=step_name, status=STATUS_ALREADY_DONE,
                can_skip=True, can_run_now=False,
                reason_code=cp_reason or "checkpoint_passed",
                human_message="Final30 trade data ready (checkpoint)",
                next_safe_action=NEXT_AUTO_HEALER_STATUS,
            )
        f30 = components.get("verified_final30_snapshot")
        if f30 and f30.status == READY and f30.allowed:
            return StartupResumeStep(
                step_name=step_name, status=STATUS_READY,
                can_skip=True, can_run_now=True,
                reason_code="trade_data_ready",
                human_message="Final30 trade data verified",
                next_safe_action=NEXT_AUTO_HEALER_STATUS,
            )
        if f30 and f30.status == PARTIAL:
            return StartupResumeStep(
                step_name=step_name, status=STATUS_NEEDS_RUN,
                can_run_now=True,
                blocker_code=f30.blocker_code,
                reason_code=f30.blocker_code or "trade_data_partial",
                human_message=f"Final30 trade data partial: {f30.blocker_code or 'insufficient'}",
                next_safe_action=NEXT_RUN_FINAL30_HYDRATION_OR_REPLACEMENT,
            )
        if f30 and f30.status == BLOCKED:
            return StartupResumeStep(
                step_name=step_name, status=STATUS_BLOCKED,
                can_run_now=False,
                blocker_code=f30.blocker_code or "FINAL30_BLOCKED",
                reason_code=f30.blocker_code or "blocked",
                human_message=f"Final30 blocked: {f30.blocker_code or 'unknown'}",
                next_safe_action=NEXT_RUN_FINAL30_HYDRATION_OR_REPLACEMENT,
            )
        return StartupResumeStep(
            step_name=step_name, status=STATUS_NEEDS_RUN,
            can_run_now=True,
            reason_code="trade_data_not_verified",
            human_message="Final30 trade data not verified",
            next_safe_action=NEXT_RUN_FINAL30_HYDRATION_OR_REPLACEMENT,
        )

    if step_name == STEP_CHECK_PAPER_SESSION:
        if cp_failed:
            return StartupResumeStep(
                step_name=step_name, status=STATUS_BLOCKED,
                can_run_now=False,
                blocker_code=cp_blockers[0] if cp_blockers else "SESSION_CHECK_FAILED",
                reason_code=cp_reason or "checkpoint_failed",
                human_message=f"Paper session checkpoint failed: {cp_reason or 'unknown'}",
            )
        lifecycle = components.get("paper_execution_lifecycle")
        has_positions = False
        if lifecycle:
            ev = getattr(lifecycle, "evidence", {})
            has_positions = _safe_int(ev.get("open_positions_count", 0)) > 0
        if cp_passed:
            return StartupResumeStep(
                step_name=step_name, status=STATUS_ALREADY_DONE,
                can_skip=True, can_run_now=False,
                reason_code=cp_reason or "checkpoint_passed",
                human_message="Paper session checked (checkpoint)",
                next_safe_action=NEXT_AUTO_HEALER_STATUS,
            )
        if report.final_status == INTEGRATION_SESSION_CLOSED:
            return StartupResumeStep(
                step_name=step_name, status=STATUS_SKIPPED,
                can_skip=True, can_run_now=False,
                reason_code="session_closed",
                human_message="Session closed, skip session check",
                next_safe_action=NEXT_NO_NEW_ENTRIES_SESSION_CLOSED,
            )
        if has_positions:
            return StartupResumeStep(
                step_name=step_name, status=STATUS_READY,
                can_skip=True, can_run_now=True,
                reason_code="session_active_with_positions",
                human_message="Session active with open positions",
                next_safe_action="MONITOR_POSITIONS",
            )
        return StartupResumeStep(
            step_name=step_name, status=STATUS_READY,
            can_skip=True, can_run_now=True,
            reason_code="no_session_needed",
            human_message="Paper session can be started",
            next_safe_action="START_PAPER_SESSION",
        )

    if step_name == STEP_CHECK_FAST_MONITOR:
        if cp_failed:
            return StartupResumeStep(
                step_name=step_name, status=STATUS_BLOCKED,
                can_run_now=False,
                blocker_code=cp_blockers[0] if cp_blockers else "FAST_MONITOR_CHECK_FAILED",
                reason_code=cp_reason or "checkpoint_failed",
                human_message=f"Fast monitor checkpoint failed: {cp_reason or 'unknown'}",
            )
        lifecycle = components.get("paper_execution_lifecycle")
        if lifecycle and lifecycle.blocker_code == "MONITOR_STALE":
            return StartupResumeStep(
                step_name=step_name, status=STATUS_BLOCKED,
                can_run_now=False,
                blocker_code="MONITOR_STALE",
                reason_code="fast_monitor_stale",
                human_message="Fast monitor stale with open positions",
                evidence=getattr(lifecycle, "evidence", {}),
                next_safe_action=NEXT_HEAL_FAST_MONITOR,
            )
        lifecycle_evidence = getattr(lifecycle, "evidence", {}) if lifecycle else {}
        if not isinstance(lifecycle_evidence, dict):
            lifecycle_evidence = {}
        lifecycle_summary = lifecycle_evidence.get("paper_execution_lifecycle") if isinstance(lifecycle_evidence.get("paper_execution_lifecycle"), dict) else {}
        lifecycle_open_positions = _safe_int(
            lifecycle_summary.get("open_positions_count")
            if lifecycle_summary.get("open_positions_count") is not None
            else lifecycle_evidence.get("open_positions_count", 0)
        )
        if lifecycle and (lifecycle.blocker_code == "POSITION_OPEN" or lifecycle_open_positions > 0):
            return StartupResumeStep(
                step_name=step_name, status=STATUS_READY,
                can_skip=True, can_run_now=True,
                reason_code="monitor_ok",
                human_message="Fast monitor healthy with positions",
                next_safe_action="MONITOR_POSITIONS",
            )
        return StartupResumeStep(
            step_name=step_name, status=STATUS_READY,
            can_skip=True, can_run_now=True,
            reason_code="no_monitor_needed",
            human_message="Fast monitor not needed (no positions)",
            next_safe_action=NEXT_AUTO_HEALER_STATUS,
        )

    if step_name == STEP_CHECK_AUTO_APPROVAL:
        if cp_failed:
            return StartupResumeStep(
                step_name=step_name, status=STATUS_BLOCKED,
                can_run_now=False,
                blocker_code=cp_blockers[0] if cp_blockers else "AUTO_APPROVAL_CHECK_FAILED",
                reason_code=cp_reason or "checkpoint_failed",
                human_message=f"Auto-approval checkpoint failed: {cp_reason or 'unknown'}",
            )
        if cp_passed:
            return StartupResumeStep(
                step_name=step_name, status=STATUS_ALREADY_DONE,
                can_skip=True, can_run_now=False,
                reason_code=cp_reason or "checkpoint_passed",
                human_message="Auto-approval checked (checkpoint)",
                next_safe_action=NEXT_AUTO_HEALER_STATUS,
            )
        if report.final_status == INTEGRATION_SESSION_CLOSED:
            return StartupResumeStep(
                step_name=step_name, status=STATUS_SKIPPED,
                can_skip=True, can_run_now=False,
                reason_code="session_closed",
                human_message="Session closed, skip auto-approval",
                next_safe_action=NEXT_NO_NEW_ENTRIES_SESSION_CLOSED,
            )
        return StartupResumeStep(
            step_name=step_name, status=STATUS_READY,
            can_skip=True, can_run_now=True,
            reason_code="auto_approval_pending",
            human_message="Auto-approval needs enabling (deferred to start)",
            next_safe_action="ENABLE_AUTO_APPROVAL",
        )

    if step_name == STEP_START_OR_RESUME_PAPER_RUNTIME:
        if report.final_status == INTEGRATION_SESSION_CLOSED:
            return StartupResumeStep(
                step_name=step_name, status=STATUS_SKIPPED,
                can_skip=True, can_run_now=False,
                reason_code="session_closed",
                human_message="Session closed, cannot start runtime",
                next_safe_action=NEXT_NO_NEW_ENTRIES_SESSION_CLOSED,
            )
        has_blocked = any(s.status == STATUS_BLOCKED for s in [])
        has_blocked_global = bool(
            [s for s in ALL_STARTUP_STEPS
             if s != step_name and s != STEP_CLOSED_SESSION_CLEAN_EXIT
             and _any_step_blocked(s, components, checkpoint_plan, report)]
        )
        if has_blocked_global:
            return StartupResumeStep(
                step_name=step_name, status=STATUS_BLOCKED,
                can_run_now=False,
                blocker_code="UPSTREAM_STEPS_BLOCKED",
                reason_code="upstream_blocked",
                human_message="Cannot start runtime: upstream steps blocked",
                next_safe_action=NEXT_OPERATOR_REVIEW,
            )
        all_done = all(
            _any_step_ready_or_done(s, components, checkpoint_plan, report)
            for s in ALL_STARTUP_STEPS
            if s != step_name and s != STEP_CLOSED_SESSION_CLEAN_EXIT
        )
        if all_done:
            return StartupResumeStep(
                step_name=step_name, status=STATUS_READY,
                can_skip=False, can_run_now=True,
                reason_code="all_upstream_done",
                human_message="All upstream steps ready, can start runtime",
                next_safe_action="START_PAPER_RUNTIME",
            )
        return StartupResumeStep(
            step_name=step_name, status=STATUS_NEEDS_RUN,
            can_run_now=False,
            reason_code="upstream_pending",
            human_message="Upstream steps not all complete",
            next_safe_action=NEXT_AUTO_HEALER_STATUS,
        )

    return StartupResumeStep(
        step_name=step_name, status=STATUS_UNKNOWN,
        reason_code="unhandled_step",
        human_message=f"Unknown step: {step_name}",
    )


def _any_step_blocked(
    step_name: str,
    components: dict[str, Any],
    checkpoint_plan: dict[str, Any],
    report: RuntimeIntegrationReport,
) -> bool:
    step = _evaluate_step(step_name, components, checkpoint_plan, report)
    return step.status == STATUS_BLOCKED


def _any_step_ready_or_done(
    step_name: str,
    components: dict[str, Any],
    checkpoint_plan: dict[str, Any],
    report: RuntimeIntegrationReport,
) -> bool:
    step = _evaluate_step(step_name, components, checkpoint_plan, report)
    return step.status in (STATUS_READY, STATUS_ALREADY_DONE, STATUS_SKIPPED)


def compute_resume_from_step(plan: StartupResumePlan) -> str | None:
    return plan.resume_from_step


# ---------------------------------------------------------------------------
# Safe collector
# ---------------------------------------------------------------------------
def safe_collect_startup_resume_plan() -> StartupResumePlan:
    try:
        return build_startup_resume_plan(dry_run=True)
    except Exception:
        return StartupResumePlan(
            schema_version=SCHEMA_VERSION,
            generated_at=_now_iso(),
            trading_date=_today_ist(),
            final_status=FINAL_UNKNOWN,
            can_start=False,
            can_resume=False,
            primary_blocker="STARTUP_RESUME_PLANNER_FAILURE",
            next_safe_action=NEXT_OPERATOR_REVIEW,
            blockers=["STARTUP_RESUME_PLANNER_FAILURE"],
            warnings=["Startup resume planner encountered an error"],
        )


def fallback_startup_resume_plan_dict() -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "final_status": FINAL_UNKNOWN,
        "can_start": False,
        "can_resume": False,
        "should_not_start_new_session": True,
        "primary_blocker": "STARTUP_RESUME_PLANNER_FAILURE",
        "blockers": ["STARTUP_RESUME_PLANNER_FAILURE"],
        "warnings": ["Startup resume planner unavailable"],
        "next_safe_action": NEXT_OPERATOR_REVIEW,
        "resume_from_step": None,
        "steps": [],
    }


# ---------------------------------------------------------------------------
# Serialization
# ---------------------------------------------------------------------------
def startup_resume_plan_to_dict(plan: StartupResumePlan) -> dict[str, Any]:
    from dataclasses import asdict
    d = asdict(plan)
    d["steps"] = [asdict(s) for s in plan.steps]
    return d


def render_startup_resume_human(plan: StartupResumePlan) -> str:
    lines: list[str] = []
    lines.append(f"  SCHEMA:              {plan.schema_version}")
    lines.append(f"  TIMESTAMP:           {plan.generated_at[:19]}")
    lines.append(f"  TRADING DATE:        {plan.trading_date}")
    lines.append(f"  STARTUP_RESUME_STATUS: {plan.final_status}")
    lines.append(f"  CAN_START:           {str(plan.can_start).lower()}")
    lines.append(f"  CAN_RESUME:          {str(plan.can_resume).lower()}")
    lines.append(f"  SHOULD_NOT_START_NEW: {str(plan.should_not_start_new_session).lower()}")
    lines.append(f"  PRIMARY_BLOCKER:     {plan.primary_blocker or 'NONE'}")
    lines.append(f"  RESUME_FROM_STEP:    {plan.resume_from_step or 'NONE'}")
    lines.append(f"  NEXT_SAFE_ACTION:    {plan.next_safe_action}")
    if plan.blockers:
        lines.append(f"  BLOCKERS:            {'; '.join(plan.blockers)}")
    if plan.warnings:
        lines.append(f"  WARNINGS:            {'; '.join(plan.warnings)}")
    lines.append("")
    lines.append(f"  COMPLETED:           {len(plan.completed_steps)} steps")
    lines.append(f"  PENDING:             {len(plan.pending_steps)} steps")
    lines.append(f"  BLOCKED:             {len(plan.blocked_steps)} steps")
    lines.append("")
    lines.append("  STEPS:")
    for step in plan.steps:
        icon = {
            STATUS_READY: "OK",
            STATUS_ALREADY_DONE: "OK",
            STATUS_SKIPPED: "--",
            STATUS_BLOCKED: "XX",
            STATUS_NEEDS_RUN: ">>",
            STATUS_STALE: "!!",
            STATUS_UNKNOWN: "??",
        }.get(step.status, "  ")
        notes = []
        if step.blocker_code:
            notes.append(f"blocker={step.blocker_code}")
        if step.reason_code and step.reason_code != step.blocker_code:
            notes.append(step.reason_code)
        note_str = f" ({'; '.join(notes)})" if notes else ""
        lines.append(f"    [{icon}] {step.step_name:<40s} {step.status:<15s}{note_str}")
    return "\n".join(lines)
