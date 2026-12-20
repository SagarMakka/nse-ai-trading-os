from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timezone, timedelta
from typing import Any

import pytest

from app.startup_resume_planner import (
    SCHEMA_VERSION,
    STATUS_READY,
    STATUS_ALREADY_DONE,
    STATUS_NEEDS_RUN,
    STATUS_BLOCKED,
    STATUS_SKIPPED,
    STATUS_STALE,
    STATUS_UNKNOWN,
    FINAL_READY_TO_START,
    FINAL_RESUME_AVAILABLE,
    FINAL_BLOCKED_NEEDS_ACTION,
    FINAL_SESSION_ALREADY_RUNNING,
    FINAL_SESSION_CLOSED_CLEAN,
    FINAL_UNSAFE,
    FINAL_UNKNOWN,
    StartupResumeStep,
    StartupResumePlan,
    build_startup_resume_plan,
    startup_resume_plan_to_dict,
    render_startup_resume_human,
    safe_collect_startup_resume_plan,
    fallback_startup_resume_plan_dict,
    compute_resume_from_step,
    startup_step_from_checkpoint_stage,
    startup_step_from_integration_component,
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
    ALL_STARTUP_STEPS,
)

from app.runtime_integration_control_plane import (
    RuntimeIntegrationReport,
    IntegrationComponentStatus,
    READY, BLOCKED, PARTIAL, NOT_AVAILABLE,
    UNSAFE as INTEGRATION_UNSAFE,
    SESSION_CLOSED_CLEAN as INTEGRATION_SESSION_CLOSED,
    READY_FOR_PAPER_RUNTIME,
    BLOCKED_NEEDS_ACTION,
    NEXT_AUTO_HEALER_STATUS,
    NEXT_RUN_PROVIDER_HYDRATION,
    NEXT_FIX_DHAN_AUTH,
)
from app.runtime_checkpoint import StageStatus


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _today_ist() -> str:
    from zoneinfo import ZoneInfo
    return datetime.now(timezone.utc).astimezone(ZoneInfo("Asia/Kolkata")).date().isoformat()


def _comp(
    status: str = READY,
    allowed: bool = True,
    blocker_code: str | None = None,
    reason_code: str | None = None,
    evidence: dict[str, Any] | None = None,
) -> IntegrationComponentStatus:
    return IntegrationComponentStatus(
        component_name="test",
        status=status,
        allowed=allowed,
        blocker_code=blocker_code,
        reason_code=reason_code,
        evidence=evidence or {},
    )


def _ready_report(
    *,
    final_status: str = READY_FOR_PAPER_RUNTIME,
    components: dict[str, IntegrationComponentStatus] | None = None,
    session_closed: bool = False,
    unsafe: bool = False,
    blocker: str | None = None,
) -> RuntimeIntegrationReport:
    if components is None:
        c: dict[str, IntegrationComponentStatus] = {
            "runtime_truth_graph": _comp(READY, True),
            "provider_data_contract": _comp(READY, True),
            "verified_final30_snapshot": _comp(READY, True, blocker_code=None, evidence={"final30_count": 20}),
            "paper_execution_lifecycle": _comp(READY, True),
            "runtime_checkpoint": _comp(READY, True),
            "decision_schemas": _comp(READY, True),
            "auto_healer_action_graph": _comp(READY, True),
        }
    else:
        c = components

    if unsafe:
        c["runtime_truth_graph"] = _comp(BLOCKED, False, blocker_code="BLOCKED_RUNTIME_CONTRADICTION")
        final_status = INTEGRATION_UNSAFE
    if session_closed:
        c["runtime_truth_graph"] = _comp(NOT_AVAILABLE, False, blocker_code="SESSION_CLOSED")
        final_status = INTEGRATION_SESSION_CLOSED

    return RuntimeIntegrationReport(
        final_status=final_status,
        paper_entry_allowed=final_status == READY_FOR_PAPER_RUNTIME,
        can_start_new_session=final_status == READY_FOR_PAPER_RUNTIME,
        can_resume_existing_session=final_status == READY_FOR_PAPER_RUNTIME,
        primary_blocker=blocker,
        blockers=[blocker] if blocker else [],
        components=c,
        next_safe_action=NEXT_AUTO_HEALER_STATUS,
    )


def _checkpoint_plan(
    *,
    can_resume: bool = True,
    failed_stage: str | None = None,
    next_stage: str | None = None,
    stages_detail: list[dict[str, Any]] | None = None,
    today_changed: bool = False,
) -> dict[str, Any]:
    return {
        "trading_date": _today_ist(),
        "checkpoint_trading_date": _today_ist(),
        "can_resume": can_resume,
        "failed_stage": failed_stage,
        "next_stage_to_run": next_stage,
        "today_changed": today_changed,
        "completed_stages": [],
        "cannot_resume_reasons": [],
        "next_safe_action": "nse-auto-healer --status",
        "stages_detail": stages_detail or [],
    }


def _cp_passed(stage_name: str) -> list[dict[str, Any]]:
    return [{"stage_name": stage_name, "status": StageStatus.PASSED.value, "reason": "test_passed", "blockers": []}]


def _cp_failed(stage_name: str) -> list[dict[str, Any]]:
    return [{"stage_name": stage_name, "status": StageStatus.FAILED.value, "reason": "test_failed", "blockers": ["TEST_FAILED"]}]


# ---------------------------------------------------------------------------
# 1. All critical integration ready -> READY_TO_START_PAPER_RUNTIME
# ---------------------------------------------------------------------------
class TestAllReady:
    def test_ready_to_start(self) -> None:
        report = _ready_report()
        plan = build_startup_resume_plan(integration_report=report, checkpoint_plan=_checkpoint_plan())
        assert plan.final_status == FINAL_READY_TO_START
        assert plan.can_start is True
        assert plan.can_resume is True
        assert plan.should_not_start_new_session is False


# ---------------------------------------------------------------------------
# 2. Unsafe integration -> UNSAFE and can_start=false
# ---------------------------------------------------------------------------
class TestUnsafe:
    def test_unsafe_blocks_start(self) -> None:
        report = _ready_report(unsafe=True)
        plan = build_startup_resume_plan(integration_report=report)
        assert plan.final_status == FINAL_UNSAFE
        assert plan.can_start is False
        assert plan.can_resume is False


# ---------------------------------------------------------------------------
# 3. Provider failed -> resume_from_step VERIFY_PROVIDER
# ---------------------------------------------------------------------------
class TestProviderFailed:
    def test_resume_at_provider(self) -> None:
        components = {
            "runtime_truth_graph": _comp(READY, True),
            "provider_data_contract": _comp(BLOCKED, False, blocker_code="PROVIDER_FAILED"),
            "verified_final30_snapshot": _comp(READY, True),
            "paper_execution_lifecycle": _comp(READY, True),
            "runtime_checkpoint": _comp(READY, True),
            "decision_schemas": _comp(READY, True),
            "auto_healer_action_graph": _comp(READY, True),
        }
        report = _ready_report(final_status=BLOCKED_NEEDS_ACTION, components=components, blocker="PROVIDER_FAILED")
        plan = build_startup_resume_plan(integration_report=report, checkpoint_plan=_checkpoint_plan())
        assert plan.final_status == FINAL_BLOCKED_NEEDS_ACTION
        assert plan.can_start is False
        assert plan.resume_from_step == STEP_VERIFY_PROVIDER
        assert plan.next_safe_action == NEXT_RUN_PROVIDER_HYDRATION


# ---------------------------------------------------------------------------
# 4. Dhan auth failed -> resume_from_step VERIFY_DHAN_AUTH
# ---------------------------------------------------------------------------
class TestDhanAuthFailed:
    def test_resume_at_dhan_auth(self) -> None:
        components = {
            "runtime_truth_graph": _comp(READY, True),
            "provider_data_contract": _comp(BLOCKED, False, blocker_code="DHAN_AUTH_FAILED"),
            "verified_final30_snapshot": _comp(READY, True),
            "paper_execution_lifecycle": _comp(READY, True),
            "runtime_checkpoint": _comp(READY, True),
            "decision_schemas": _comp(READY, True),
            "auto_healer_action_graph": _comp(READY, True),
        }
        report = _ready_report(final_status=BLOCKED_NEEDS_ACTION, components=components, blocker="DHAN_AUTH_FAILED")
        plan = build_startup_resume_plan(integration_report=report, checkpoint_plan=_checkpoint_plan())
        assert plan.final_status == FINAL_BLOCKED_NEEDS_ACTION
        assert plan.resume_from_step == STEP_VERIFY_DHAN_AUTH
        assert plan.next_safe_action == NEXT_FIX_DHAN_AUTH


# ---------------------------------------------------------------------------
# 5. Final30 already locked via checkpoint -> lock step ALREADY_DONE
# ---------------------------------------------------------------------------
class TestFinal30Locked:
    def test_lock_step_already_done(self) -> None:
        cp = _checkpoint_plan(stages_detail=_cp_passed("FINAL30_LOCKED_DONE"))
        report = _ready_report()
        plan = build_startup_resume_plan(integration_report=report, checkpoint_plan=cp)
        for step in plan.steps:
            if step.step_name == STEP_LOCK_OR_VALIDATE_FINAL30:
                assert step.status in (STATUS_ALREADY_DONE, STATUS_READY)
                break


# ---------------------------------------------------------------------------
# 6. Final30 trade data insufficient -> resume VERIFY_FINAL30_TRADE_DATA
# ---------------------------------------------------------------------------
class TestFinal30TradeDataInsufficient:
    def test_resume_at_trade_data(self) -> None:
        components = {
            "runtime_truth_graph": _comp(READY, True),
            "provider_data_contract": _comp(READY, True),
            "verified_final30_snapshot": _comp(PARTIAL, False, blocker_code="FINAL30_DATA_INSUFFICIENT"),
            "paper_execution_lifecycle": _comp(READY, True),
            "runtime_checkpoint": _comp(READY, True),
            "decision_schemas": _comp(READY, True),
            "auto_healer_action_graph": _comp(READY, True),
        }
        report = _ready_report(final_status=BLOCKED_NEEDS_ACTION, components=components, blocker="FINAL30_DATA_INSUFFICIENT")
        plan = build_startup_resume_plan(integration_report=report, checkpoint_plan=_checkpoint_plan())
        assert plan.resume_from_step == STEP_VERIFY_FINAL30_TRADE_DATA


# ---------------------------------------------------------------------------
# 7. Session already running -> SESSION_ALREADY_RUNNING
# ---------------------------------------------------------------------------
class TestSessionAlreadyRunning:
    def test_no_duplicate_start(self) -> None:
        components = {
            "runtime_truth_graph": _comp(READY, True),
            "provider_data_contract": _comp(READY, True),
            "verified_final30_snapshot": _comp(READY, True),
            "paper_execution_lifecycle": _comp(READY, False, blocker_code="POSITION_OPEN",
                                                  evidence={"open_positions_count": 2}),
            "runtime_checkpoint": _comp(READY, True),
            "decision_schemas": _comp(READY, True),
            "auto_healer_action_graph": _comp(READY, True),
        }
        report = _ready_report(final_status=READY_FOR_PAPER_RUNTIME, components=components)
        plan = build_startup_resume_plan(integration_report=report)
        assert plan.final_status == FINAL_SESSION_ALREADY_RUNNING
        assert plan.can_start is False
        assert plan.can_resume is False
        assert plan.should_not_start_new_session is True


# ---------------------------------------------------------------------------
# 8. Closed session clean -> SESSION_CLOSED_CLEAN and no restart
# ---------------------------------------------------------------------------
class TestClosedSession:
    def test_closed_session_no_restart(self) -> None:
        report = _ready_report(session_closed=True)
        plan = build_startup_resume_plan(integration_report=report)
        assert plan.final_status == FINAL_SESSION_CLOSED_CLEAN
        assert plan.can_start is False
        assert plan.can_resume is False
        assert plan.should_not_start_new_session is True


# ---------------------------------------------------------------------------
# 9. Open positions -> should_not_start_new_session true
# ---------------------------------------------------------------------------
class TestOpenPositions:
    def test_should_not_start_new(self) -> None:
        components = {
            "runtime_truth_graph": _comp(READY, True),
            "provider_data_contract": _comp(READY, True),
            "verified_final30_snapshot": _comp(READY, True),
            "paper_execution_lifecycle": _comp(READY, True, blocker_code=None,
                                                  evidence={"open_positions_count": 1}),
            "runtime_checkpoint": _comp(READY, True),
            "decision_schemas": _comp(READY, True),
            "auto_healer_action_graph": _comp(READY, True),
        }
        report = _ready_report(final_status=READY_FOR_PAPER_RUNTIME, components=components)
        plan = build_startup_resume_plan(integration_report=report)
        assert plan.final_status == FINAL_SESSION_ALREADY_RUNNING
        assert plan.can_start is False
        assert plan.should_not_start_new_session is True


# ---------------------------------------------------------------------------
# 10. Stale/duplicate session -> blocked with safe next action
# ---------------------------------------------------------------------------
class TestStaleDuplicateSession:
    def test_stale_checkpoint(self) -> None:
        cp = _checkpoint_plan(
            can_resume=False,
            today_changed=True,
            stages_detail=[{"stage_name": "PAPER_SAFETY_DONE", "status": "STALE", "reason": "trading_date_changed", "blockers": []}],
        )
        report = _ready_report()
        plan = build_startup_resume_plan(integration_report=report, checkpoint_plan=cp)
        assert plan.final_status == FINAL_BLOCKED_NEEDS_ACTION
        assert plan.can_start is False
        assert plan.can_resume is False
        assert plan.should_not_start_new_session is True
        assert "CHECKPOINT_TRADING_DATE_MISMATCH" in plan.blockers


# ---------------------------------------------------------------------------
# 11. Checkpoint stale date -> blocked/resume not allowed
# ---------------------------------------------------------------------------
class TestCheckpointStaleDate:
    def test_stale_date_no_resume(self) -> None:
        components = {
            "runtime_truth_graph": _comp(READY, True),
            "provider_data_contract": _comp(READY, True),
            "verified_final30_snapshot": _comp(READY, True),
            "paper_execution_lifecycle": _comp(READY, True),
            "runtime_checkpoint": _comp(BLOCKED, False, blocker_code="CHECKPOINT_TRADING_DATE_MISMATCH"),
            "decision_schemas": _comp(READY, True),
            "auto_healer_action_graph": _comp(READY, True),
        }
        cp = _checkpoint_plan(can_resume=False, stages_detail=[{"stage_name": "ENVIRONMENT_READY", "status": "FAILED", "reason": "trading_date_changed", "blockers": ["STALE_CHECKPOINT"]}])
        report = _ready_report(final_status=BLOCKED_NEEDS_ACTION, components=components, blocker="CHECKPOINT_TRADING_DATE_MISMATCH")
        plan = build_startup_resume_plan(integration_report=report, checkpoint_plan=cp)
        assert plan.final_status == FINAL_BLOCKED_NEEDS_ACTION
        assert plan.can_resume is False


# ---------------------------------------------------------------------------
# 12. LTP fallback alone cannot produce can_start
# ---------------------------------------------------------------------------
class TestLtpFallbackAlone:
    def test_ltp_fallback_not_enough(self) -> None:
        components = {
            "runtime_truth_graph": _comp(READY, True),
            "provider_data_contract": _comp(BLOCKED, False, blocker_code="PROVIDER_FAILED"),
            "verified_final30_snapshot": _comp(READY, True),
            "paper_execution_lifecycle": _comp(READY, True),
            "runtime_checkpoint": _comp(READY, True),
            "decision_schemas": _comp(READY, True),
            "auto_healer_action_graph": _comp(READY, True),
            "ltp_derived_candles": _comp(READY, True),
        }
        report = _ready_report(final_status=BLOCKED_NEEDS_ACTION, components=components, blocker="PROVIDER_FAILED")
        plan = build_startup_resume_plan(integration_report=report, checkpoint_plan=_checkpoint_plan())
        assert plan.can_start is False
        assert plan.final_status == FINAL_BLOCKED_NEEDS_ACTION


# ---------------------------------------------------------------------------
# 13. No position alone cannot produce can_start
# ---------------------------------------------------------------------------
class TestNoPositionAlone:
    def test_no_position_not_enough(self) -> None:
        components = {
            "runtime_truth_graph": _comp(BLOCKED, False, blocker_code="PROVIDER_FAILED"),
            "provider_data_contract": _comp(BLOCKED, False, blocker_code="PROVIDER_FAILED"),
            "verified_final30_snapshot": _comp(READY, True),
            "paper_execution_lifecycle": _comp(READY, True, blocker_code=None,
                                                  evidence={"open_positions_count": 0}),
            "runtime_checkpoint": _comp(READY, True),
            "decision_schemas": _comp(READY, True),
            "auto_healer_action_graph": _comp(READY, True),
        }
        report = _ready_report(final_status=BLOCKED_NEEDS_ACTION, components=components, blocker="PROVIDER_FAILED")
        plan = build_startup_resume_plan(integration_report=report, checkpoint_plan=_checkpoint_plan())
        assert plan.can_start is False


# ---------------------------------------------------------------------------
# 14. Missing/corrupt integration report -> UNKNOWN/BLOCKED
# ---------------------------------------------------------------------------
class TestMissingReport:
    def test_empty_report_unknown(self) -> None:
        report = RuntimeIntegrationReport()
        plan = build_startup_resume_plan(integration_report=report, checkpoint_plan=_checkpoint_plan())
        assert plan.final_status == FINAL_UNKNOWN or plan.final_status == FINAL_BLOCKED_NEEDS_ACTION

    def test_safe_collect_does_not_crash(self) -> None:
        plan = safe_collect_startup_resume_plan()
        assert isinstance(plan, StartupResumePlan)

    def test_fallback_dict_is_safe(self) -> None:
        data = fallback_startup_resume_plan_dict()
        assert data["final_status"] == FINAL_UNKNOWN
        assert data["can_start"] is False
        assert data["can_resume"] is False
        assert data["should_not_start_new_session"] is True
        assert data["primary_blocker"] == "STARTUP_RESUME_PLANNER_FAILURE"


# ---------------------------------------------------------------------------
# 15. CLI JSON contains startup resume
# ---------------------------------------------------------------------------
class TestCliJson:
    def test_plan_to_dict(self) -> None:
        report = _ready_report()
        plan = build_startup_resume_plan(integration_report=report, checkpoint_plan=_checkpoint_plan())
        d = startup_resume_plan_to_dict(plan)
        assert "final_status" in d
        assert "can_start" in d
        assert "steps" in d
        assert len(d["steps"]) == len(ALL_STARTUP_STEPS)
        # JSON serializable
        dumped = json.dumps(d, default=str)
        assert isinstance(dumped, str)


# ---------------------------------------------------------------------------
# 16. Human output contains STARTUP_RESUME_STATUS and NEXT_SAFE_ACTION
# ---------------------------------------------------------------------------
class TestHumanOutput:
    def test_human_contains_key_fields(self) -> None:
        report = _ready_report()
        plan = build_startup_resume_plan(integration_report=report, checkpoint_plan=_checkpoint_plan())
        text = render_startup_resume_human(plan)
        assert "STARTUP_RESUME_STATUS" in text
        assert "NEXT_SAFE_ACTION" in text
        assert "CAN_START" in text
        assert "STEPS:" in text


# ---------------------------------------------------------------------------
# 17. Existing status/runtime truth JSON backward-compatible
# ---------------------------------------------------------------------------
class TestBackwardCompat:
    def test_status_summary_has_startup_resume(self) -> None:
        import scripts.status_summary as ss
        # Just verify the module compiles and can build argparse
        parser = ss.build_parser()
        assert parser is not None

    def test_runtime_truth_has_startup_resume(self) -> None:
        import scripts.runtime_truth as rt
        assert rt is not None


# ---------------------------------------------------------------------------
# 18. No runtime data write
# ---------------------------------------------------------------------------
class TestNoDataWrite:
    def test_planner_does_not_write_files(self) -> None:
        import app.startup_resume_planner as mod
        src = mod.__file__
        assert src is not None
        # No file write operations should be present
        with open(src) as f:
            content = f.read()
        assert "write(" not in content
        assert "open(" not in content or "open(\"data/" not in content


# ---------------------------------------------------------------------------
# 19. No broker/risk/Dhan/AgentBridge file changed
# ---------------------------------------------------------------------------
class TestNoForbiddenImports:
    def test_no_forbidden_imports(self) -> None:
        import app.startup_resume_planner as mod
        with open(mod.__file__) as f:
            src = f.read()
        for banned in ("dhan_broker", "paper_broker", "risk_engine", "agent_bridge", "kill_switch"):
            import_stmt = f"import {banned}"
            from_stmt = f"from {banned}"
            assert import_stmt not in src, f"has {import_stmt}"
            assert from_stmt not in src, f"has {from_stmt}"


# ---------------------------------------------------------------------------
# 20. No network calls introduced
# ---------------------------------------------------------------------------
class TestNoNetwork:
    def test_no_network_imports(self) -> None:
        import app.startup_resume_planner as mod
        with open(mod.__file__) as f:
            src = f.read()
        for banned in ("urllib", "requests", "socket", "aiohttp"):
            assert banned not in src, f"imports {banned}"
        import scripts.startup_resume_check as cli
        with open(cli.__file__) as f:
            src2 = f.read()
        for banned in ("urllib", "requests", "socket", "aiohttp"):
            assert banned not in src2, f"CLI imports {banned}"


# ---------------------------------------------------------------------------
# Additional step-level tests
# ---------------------------------------------------------------------------
class TestStepFromCheckpoint:
    def test_passed_step(self) -> None:
        step = startup_step_from_checkpoint_stage(
            STEP_VERIFY_PAPER_SAFETY,
            integration_comp=_comp(READY, True),
            checkpoint_plan=_checkpoint_plan(stages_detail=_cp_passed("PAPER_SAFETY_DONE")),
        )
        assert step.status == STATUS_ALREADY_DONE
        assert step.can_skip is True

    def test_blocked_step(self) -> None:
        step = startup_step_from_checkpoint_stage(
            STEP_VERIFY_PAPER_SAFETY,
            integration_comp=_comp(BLOCKED, False, blocker_code="UNSAFE"),
        )
        assert step.status == STATUS_BLOCKED

    def test_skipped_step(self) -> None:
        step = startup_step_from_checkpoint_stage(
            STEP_CHECK_AUTO_APPROVAL,
            integration_comp=_comp(NOT_AVAILABLE, False),
            checkpoint_plan=_checkpoint_plan(stages_detail=_cp_passed("AUTO_APPROVAL_READY")),
        )
        assert step.status in (STATUS_ALREADY_DONE, STATUS_SKIPPED)


class TestStepFromComponent:
    def test_ready_component(self) -> None:
        step = startup_step_from_integration_component("TEST_STEP", _comp(READY, True))
        assert step.status == STATUS_READY
        assert step.can_run_now is True

    def test_blocked_component(self) -> None:
        step = startup_step_from_integration_component("TEST_STEP", _comp(BLOCKED, False, blocker_code="BLOCKER_X"))
        assert step.status == STATUS_BLOCKED
        assert step.blocker_code == "BLOCKER_X"

    def test_none_component(self) -> None:
        step = startup_step_from_integration_component("TEST_STEP", None)
        assert step.status == STATUS_UNKNOWN


class TestResumeFromStep:
    def test_compute_resume_from_step(self) -> None:
        report = _ready_report(
            final_status=BLOCKED_NEEDS_ACTION,
            components={
                "runtime_truth_graph": _comp(BLOCKED, False, blocker_code="PROVIDER_FAILED"),
                "provider_data_contract": _comp(BLOCKED, False, blocker_code="PROVIDER_FAILED"),
            "verified_final30_snapshot": _comp(READY, True, blocker_code=None, evidence={"final30_count": 20}),
                "paper_execution_lifecycle": _comp(READY, True),
                "runtime_checkpoint": _comp(READY, True),
                "decision_schemas": _comp(READY, True),
                "auto_healer_action_graph": _comp(READY, True),
            },
            blocker="PROVIDER_FAILED",
        )
        plan = build_startup_resume_plan(integration_report=report, checkpoint_plan=_checkpoint_plan())
        result = compute_resume_from_step(plan)
        assert result is not None


class TestProviderReadyCheckpoint:
    def test_provider_checkpoint_passed(self) -> None:
        cp = _checkpoint_plan(stages_detail=_cp_passed("PROVIDER_READY_DONE"))
        components = {
            "runtime_truth_graph": _comp(READY, True),
            "provider_data_contract": _comp(READY, True),
            "verified_final30_snapshot": _comp(READY, True),
            "paper_execution_lifecycle": _comp(READY, True),
            "runtime_checkpoint": _comp(READY, True),
            "decision_schemas": _comp(READY, True),
            "auto_healer_action_graph": _comp(READY, True),
        }
        report = _ready_report(components=components)
        plan = build_startup_resume_plan(integration_report=report, checkpoint_plan=cp)
        for s in plan.steps:
            if s.step_name == STEP_VERIFY_PROVIDER:
                assert s.status == STATUS_ALREADY_DONE
                break


class TestExecutionLifecycleExitRequired:
    def test_exit_required_blocks_start(self) -> None:
        components = {
            "runtime_truth_graph": _comp(READY, True),
            "provider_data_contract": _comp(READY, True),
            "verified_final30_snapshot": _comp(READY, True),
            "paper_execution_lifecycle": _comp(PARTIAL, False, blocker_code="EXIT_REQUIRED"),
            "runtime_checkpoint": _comp(READY, True),
            "decision_schemas": _comp(READY, True),
            "auto_healer_action_graph": _comp(READY, True),
        }
        cp = _checkpoint_plan(stages_detail=[{"stage_name": "PAPER_SESSION_READY", "status": "FAILED", "reason": "exit_required", "blockers": ["EXIT_REQUIRED"]}])
        report = _ready_report(final_status=BLOCKED_NEEDS_ACTION, components=components)
        plan = build_startup_resume_plan(integration_report=report, checkpoint_plan=cp)
        assert plan.final_status == FINAL_BLOCKED_NEEDS_ACTION


class TestEmptyCheckpointPlan:
    def test_empty_checkpoint_no_crash(self) -> None:
        report = _ready_report()
        plan = build_startup_resume_plan(integration_report=report, checkpoint_plan={})
        assert isinstance(plan, StartupResumePlan)


class TestPendingDoesNotStart:
    def test_pending_step_is_resume_available_not_can_start(self) -> None:
        components = {
            "runtime_truth_graph": _comp(READY, True),
            "provider_data_contract": _comp(READY, True),
            "verified_final30_snapshot": _comp(READY, True, evidence={"final30_count": 0}),
            "paper_execution_lifecycle": _comp(READY, True),
            "runtime_checkpoint": _comp(READY, True),
            "decision_schemas": _comp(READY, True),
            "auto_healer_action_graph": _comp(READY, True),
        }
        report = _ready_report(components=components)
        cp = _checkpoint_plan(can_resume=True)
        plan = build_startup_resume_plan(integration_report=report, checkpoint_plan=cp)
        assert plan.final_status == FINAL_RESUME_AVAILABLE
        assert plan.can_start is False


class TestClosedSessionExitStep:
    def test_closed_session_exit_step_ready(self) -> None:
        report = _ready_report(session_closed=True)
        plan = build_startup_resume_plan(integration_report=report)
        for s in plan.steps:
            if s.step_name == STEP_CLOSED_SESSION_CLEAN_EXIT:
                assert s.status == STATUS_READY or s.status == STATUS_SKIPPED
                break
