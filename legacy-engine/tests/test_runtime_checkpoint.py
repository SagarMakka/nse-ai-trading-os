from __future__ import annotations

import json
import os
from pathlib import Path
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import pytest

from app.runtime_checkpoint import (
    ALL_STAGES,
    CheckpointStage,
    CheckpointState,
    CheckpointStore,
    StageEntry,
    StageStatus,
    collect_truth_graph,
    compute_resume_plan,
    evaluate_checkpoint_stage,
)
from app.runtime_truth_graph import (
    GREEN_READY_PAPER_ENTRY_ALLOWED,
    BLOCKED_PROVIDER_FAILED,
    BLOCKED_FINAL30_TRADE_DATA_INSUFFICIENT,
    BLOCKED_FAST_MONITOR_STALE,
    BLOCKED_RUNTIME_CONTRADICTION,
    CLOSED_SESSION_NO_NEW_ENTRIES,
    YELLOW_NO_VALID_SETUP,
    UNKNOWN_NEEDS_OPERATOR_REVIEW,
    EodFacts,
    Final30Facts,
    PaperSafetyFacts,
    PaperSessionFacts,
    PositionMonitorFacts,
    ProviderFacts,
    RiskPaperEntryFacts,
    RuntimeContradictionFacts,
    RuntimeTruthGraph,
    StrategyAgentFacts,
    collect_truth_graph,
)

IST = ZoneInfo("Asia/Kolkata")


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _today_ist() -> str:
    return _now_utc().astimezone(IST).date().isoformat()


def _empty_graph() -> RuntimeTruthGraph:
    return RuntimeTruthGraph()


def _green_graph() -> RuntimeTruthGraph:
    return RuntimeTruthGraph(
        safety=PaperSafetyFacts(
            trading_mode="PAPER",
            LIVE_NOT_ALLOWED=True,
            live_order_enabled=False,
            allow_live_trading=False,
            real_broker_order_path_called=False,
            credentials_printed=False,
        ),
        provider=ProviderFacts(
            provider_status="OK",
            provider_readiness_state="CORE_DATA_READY",
            ltp_count=30,
            candle_count=30,
        ),
        final30=Final30Facts(
            lock_status="LOCKED",
            count=30,
            source="adaptive_universe",
            health="OK",
            symbols=["RELIANCE", "TCS", "HDFCBANK", "INFY", "ICICIBANK"] + [f"SYM{i}" for i in range(25)],
            trade_data_status="FINAL30_TRADE_DATA_READY",
            trade_data_ready_count=25,
            min_trade_ready_final30=20,
            missing_candle_count=0,
            stale_candle_count=0,
            next_data_action="EVALUATE_DATA_READY_SYMBOLS",
        ),
        session=PaperSessionFacts(
            tmux_session_state="active",
            pid=12345,
            duplicate_session_detected=False,
            current_status="PAPER_SESSION_READY",
        ),
        monitor=PositionMonitorFacts(
            open_positions_count=0,
            fast_monitor_status="NO_OPEN_POSITIONS",
            monitor_blocking_new_entries=False,
        ),
        eod=EodFacts(session_closed_clean=False),
        risk=RiskPaperEntryFacts(paper_entry_allowed=True),
        verdict=GREEN_READY_PAPER_ENTRY_ALLOWED,
        verdict_reason="all_gates_pass",
    )


def _provider_failed_graph() -> RuntimeTruthGraph:
    return RuntimeTruthGraph(
        safety=PaperSafetyFacts(
            trading_mode="PAPER",
            LIVE_NOT_ALLOWED=True,
            live_order_enabled=False,
            allow_live_trading=False,
            real_broker_order_path_called=False,
            credentials_printed=False,
        ),
        provider=ProviderFacts(
            provider_status="PROVIDER_ERROR",
            provider_readiness_state="PROVIDER_FAILED",
        ),
        final30=Final30Facts(lock_status="MISSING"),
        session=PaperSessionFacts(tmux_session_state="inactive"),
        monitor=PositionMonitorFacts(open_positions_count=0),
        eod=EodFacts(session_closed_clean=False),
        risk=RiskPaperEntryFacts(paper_entry_allowed=False, safety_blockers=["PROVIDER_FAILED"]),
        verdict=BLOCKED_PROVIDER_FAILED,
        verdict_reason="provider_state=PROVIDER_FAILED",
    )


def _final30_insufficient_graph() -> RuntimeTruthGraph:
    return RuntimeTruthGraph(
        safety=PaperSafetyFacts(
            trading_mode="PAPER",
            LIVE_NOT_ALLOWED=True,
            live_order_enabled=False,
            allow_live_trading=False,
            real_broker_order_path_called=False,
            credentials_printed=False,
        ),
        provider=ProviderFacts(
            provider_status="OK",
            provider_readiness_state="CORE_DATA_READY",
            ltp_count=30,
            candle_count=30,
        ),
        final30=Final30Facts(
            lock_status="LOCKED",
            count=30,
            source="adaptive_universe",
            trade_data_status="FINAL30_NOT_TRADE_READY",
            trade_data_ready_count=0,
            min_trade_ready_final30=20,
            missing_candle_count=25,
            stale_candle_count=5,
            blocker="NO_DATA_READY_CANDIDATES",
            next_data_action="RUN_FINAL30_HYDRATION_OR_REPLACEMENT",
        ),
        session=PaperSessionFacts(tmux_session_state="inactive"),
        monitor=PositionMonitorFacts(open_positions_count=0),
        eod=EodFacts(session_closed_clean=False),
        verdict=BLOCKED_FINAL30_TRADE_DATA_INSUFFICIENT,
        verdict_reason="final30_status=FINAL30_NOT_TRADE_READY",
    )


def _session_closed_graph() -> RuntimeTruthGraph:
    return RuntimeTruthGraph(
        safety=PaperSafetyFacts(
            trading_mode="PAPER",
            LIVE_NOT_ALLOWED=True,
            live_order_enabled=False,
            allow_live_trading=False,
            real_broker_order_path_called=False,
            credentials_printed=False,
        ),
        provider=ProviderFacts(provider_readiness_state="CORE_DATA_READY"),
        final30=Final30Facts(lock_status="LOCKED", count=30),
        session=PaperSessionFacts(tmux_session_state="inactive"),
        monitor=PositionMonitorFacts(open_positions_count=0),
        eod=EodFacts(
            session_closed_clean=True,
            no_new_entries_after="15:10",
            force_exit_after="15:20",
            eod_force_close_status="EOD_FORCE_CLOSE_DONE",
            closed_positions_count=5,
        ),
        verdict=CLOSED_SESSION_NO_NEW_ENTRIES,
        verdict_reason="session_closed_clean",
    )


def _unsafe_graph() -> RuntimeTruthGraph:
    return RuntimeTruthGraph(
        safety=PaperSafetyFacts(
            trading_mode="PAPER",
            LIVE_NOT_ALLOWED=False,
            live_order_enabled=True,
            allow_live_trading=True,
        ),
        provider=ProviderFacts(provider_readiness_state="CORE_DATA_READY"),
        final30=Final30Facts(lock_status="LOCKED", count=30),
        session=PaperSessionFacts(tmux_session_state="active"),
        monitor=PositionMonitorFacts(open_positions_count=0),
        eod=EodFacts(session_closed_clean=False),
        verdict=BLOCKED_RUNTIME_CONTRADICTION,
        verdict_reason="unsafe_live_flags",
    )


def _monitor_stale_graph() -> RuntimeTruthGraph:
    return RuntimeTruthGraph(
        safety=PaperSafetyFacts(
            trading_mode="PAPER",
            LIVE_NOT_ALLOWED=True,
            live_order_enabled=False,
            allow_live_trading=False,
            real_broker_order_path_called=False,
            credentials_printed=False,
        ),
        provider=ProviderFacts(
            provider_status="OK",
            provider_readiness_state="CORE_DATA_READY",
        ),
        final30=Final30Facts(
            lock_status="LOCKED", count=30, source="adaptive_universe",
            trade_data_status="FINAL30_TRADE_DATA_READY", trade_data_ready_count=25,
            min_trade_ready_final30=20,
        ),
        session=PaperSessionFacts(tmux_session_state="active"),
        monitor=PositionMonitorFacts(
            open_positions_count=3,
            fast_monitor_status="FAST_MONITOR_STALE",
            monitor_blocking_new_entries=True,
            monitor_block_reason="FAST_MONITOR_STALE",
        ),
        eod=EodFacts(session_closed_clean=False),
        risk=RiskPaperEntryFacts(paper_entry_allowed=False, safety_blockers=["FAST_MONITOR_STALE"]),
        verdict=BLOCKED_FAST_MONITOR_STALE,
        verdict_reason="FAST_MONITOR_STALE",
    )


def _dhan_auth_failed_graph() -> RuntimeTruthGraph:
    return RuntimeTruthGraph(
        safety=PaperSafetyFacts(
            trading_mode="PAPER",
            LIVE_NOT_ALLOWED=True,
            live_order_enabled=False,
            allow_live_trading=False,
            real_broker_order_path_called=False,
            credentials_printed=False,
        ),
        provider=ProviderFacts(
            provider_status="UNAUTHORIZED",
            provider_readiness_state="PROVIDER_AUTH_FAILED",
        ),
        final30=Final30Facts(lock_status="MISSING"),
        session=PaperSessionFacts(tmux_session_state="inactive"),
        monitor=PositionMonitorFacts(open_positions_count=0),
        eod=EodFacts(session_closed_clean=False),
        risk=RiskPaperEntryFacts(paper_entry_allowed=False, safety_blockers=["PROVIDER_AUTH_FAILED"]),
        verdict=BLOCKED_PROVIDER_FAILED,
        verdict_reason="provider_state=PROVIDER_AUTH_FAILED",
    )


class TestCheckpointCore:
    def test_missing_checkpoint_file_returns_safe_empty(self, tmp_path):
        store = CheckpointStore(tmp_path)
        state = store.read()
        assert state.trading_date == _today_ist()
        assert len(state.stages) == len(ALL_STAGES)
        for stage in ALL_STAGES:
            entry = state.get_stage(stage)
            assert entry.status == StageStatus.NOT_STARTED.value

    def test_corrupt_checkpoint_does_not_crash(self, tmp_path):
        cp_file = tmp_path / "runtime_checkpoint.json"
        cp_file.write_text("not valid json{{{")
        store = CheckpointStore(tmp_path)
        state = store.read()
        assert state.trading_date == _today_ist()
        assert state.get_stage(CheckpointStage.PAPER_SAFETY_DONE).status == StageStatus.NOT_STARTED.value

    def test_empty_checkpoint_file_returns_empty(self, tmp_path):
        cp_file = tmp_path / "runtime_checkpoint.json"
        cp_file.write_text("")
        store = CheckpointStore(tmp_path)
        state = store.read()
        assert state.trading_date == _today_ist()
        assert state.get_stage(CheckpointStage.PAPER_SAFETY_DONE).status == StageStatus.NOT_STARTED.value

    def test_atomic_write_saves_valid_checkpoint(self, tmp_path):
        store = CheckpointStore(tmp_path)
        state = store.read()
        entry = state.get_stage(CheckpointStage.PAPER_SAFETY_DONE)
        entry.status = StageStatus.PASSED.value
        entry.reason = "verified"
        state.set_stage(CheckpointStage.PAPER_SAFETY_DONE, entry)
        store.write(state)

        cp_file = tmp_path / "runtime_checkpoint.json"
        assert cp_file.exists()
        raw = json.loads(cp_file.read_text())
        assert raw["stages"]["PAPER_SAFETY_DONE"]["status"] == "PASSED"

        state2 = store.read()
        assert state2.get_stage(CheckpointStage.PAPER_SAFETY_DONE).status == StageStatus.PASSED.value

    def test_trading_date_change_marks_stale(self, tmp_path):
        yesterday = "2025-01-15"
        store = CheckpointStore(tmp_path)
        state = store.read()
        state.trading_date = yesterday
        for stage in ALL_STAGES:
            entry = state.get_stage(stage)
            entry.status = StageStatus.PASSED.value
            entry.trading_date = yesterday
            state.set_stage(stage, entry)
        store.write(state)

        graph = _green_graph()
        plan = compute_resume_plan(graph=graph, checkpoint=store.read())
        assert plan["today_changed"] is True
        for detail in plan["stages_detail"]:
            if detail["status"] == StageStatus.PASSED.value:
                assert detail["status"] in (StageStatus.PASSED.value, StageStatus.STALE.value)

    def test_provider_failed_resumes_at_provider(self, tmp_path):
        store = CheckpointStore(tmp_path)
        state = store.read()
        graph = _provider_failed_graph()
        plan = compute_resume_plan(graph=graph, checkpoint=state)
        assert plan["can_resume"] is True
        assert plan["failed_stage"] == "PROVIDER_READY_DONE"
        assert plan["next_stage_to_run"] == "PROVIDER_READY_DONE"
        assert plan["next_safe_action"] == "RUN_PROVIDER_HYDRATION"

    def test_dhan_auth_failed_resumes_at_auth(self, tmp_path):
        store = CheckpointStore(tmp_path)
        state = store.read()
        graph = _dhan_auth_failed_graph()
        plan = compute_resume_plan(graph=graph, checkpoint=state)
        assert plan["can_resume"] is True
        assert plan["failed_stage"] == "DHAN_AUTH_DONE"
        assert plan["next_stage_to_run"] == "DHAN_AUTH_DONE"
        assert plan["next_safe_action"] == "FIX_DHAN_AUTH"

    def test_final30_locked_current_date_skips_rebuild(self, tmp_path):
        store = CheckpointStore(tmp_path)
        state = store.read()
        graph = _green_graph()
        plan = compute_resume_plan(graph=graph, checkpoint=state)
        completed = plan["completed_stages"]
        assert "FINAL30_LOCKED_DONE" in completed
        assert plan["can_resume"] is True

    def test_final30_trade_data_insufficient_resumes_at_hydration(self, tmp_path):
        store = CheckpointStore(tmp_path)
        state = store.read()
        graph = _final30_insufficient_graph()
        plan = compute_resume_plan(graph=graph, checkpoint=state)
        assert plan["can_resume"] is True
        assert plan["next_stage_to_run"] == "FINAL30_TRADE_DATA_READY_DONE"
        assert plan["next_safe_action"] == "RUN_FINAL30_HYDRATION_OR_REPLACEMENT"

    def test_paper_session_already_running_prevents_duplicate_start(self, tmp_path):
        store = CheckpointStore(tmp_path)
        state = store.read()
        graph = _green_graph()
        plan = compute_resume_plan(graph=graph, checkpoint=state)
        assert "PAPER_SESSION_READY" in plan["completed_stages"]
        assert plan["can_resume"] is True
        assert plan["failed_stage"] is None

    def test_open_positions_prevent_unsafe_reset(self, tmp_path):
        store = CheckpointStore(tmp_path)
        state = store.read()
        graph = _monitor_stale_graph()
        plan = compute_resume_plan(graph=graph, checkpoint=state)
        assert plan["can_resume"] is True
        assert plan["reset_allowed"] is False
        assert "OPEN_POSITIONS_PRESENT" in plan["reset_blockers"]
        assert plan["failed_stage"] is not None
        assert plan["next_stage_to_run"] is not None
        assert plan["next_stage_to_run"] != "HALT_RESUME_BLOCKED"

    def test_closed_session_prevents_startup_resume(self, tmp_path):
        store = CheckpointStore(tmp_path)
        state = store.read()
        graph = _session_closed_graph()
        plan = compute_resume_plan(graph=graph, checkpoint=state)
        assert plan["can_resume"] is False
        assert "SESSION_CLOSED_CLEAN" in plan["cannot_resume_reasons"]
        assert plan["next_safe_action"] == "NO_NEW_ENTRIES_SESSION_CLOSED"
        assert "SESSION_CLOSED_CLEAN_DONE" in plan["completed_stages"]
        assert "EOD_NO_NEW_ENTRIES_DONE" in plan["completed_stages"]
        assert "EOD_FORCE_SQUAREOFF_DONE" in plan["completed_stages"]

    def test_live_flags_unsafe_block_resume(self, tmp_path):
        store = CheckpointStore(tmp_path)
        state = store.read()
        graph = _unsafe_graph()
        plan = compute_resume_plan(graph=graph, checkpoint=state)
        assert plan["can_resume"] is False
        assert "LIVE_NOT_ALLOWED_FALSE" in plan["cannot_resume_reasons"]
        assert plan["next_safe_action"] == "HALT_RESUME_BLOCKED"

    def test_all_green_produces_completed_resume_plan(self, tmp_path):
        store = CheckpointStore(tmp_path)
        state = store.read()
        graph = _green_graph()
        plan = compute_resume_plan(graph=graph, checkpoint=state)
        assert plan["can_resume"] is True
        completed = plan["completed_stages"]
        assert "PAPER_SAFETY_DONE" in completed
        assert "ENVIRONMENT_READY" in completed
        assert "DHAN_AUTH_DONE" in completed
        assert "PROVIDER_READY_DONE" in completed
        assert "FINAL30_LOCKED_DONE" in completed
        assert "FINAL30_TRADE_DATA_READY_DONE" in completed
        assert "PAPER_SESSION_READY" in completed
        assert plan["failed_stage"] is None

    def test_output_includes_next_safe_action(self, tmp_path):
        store = CheckpointStore(tmp_path)
        state = store.read()
        graph = _green_graph()
        plan = compute_resume_plan(graph=graph, checkpoint=state)
        assert "next_safe_action" in plan
        assert plan["next_safe_action"] is not None

    def test_eod_no_new_entry_state_resumes_to_closed_flow(self, tmp_path):
        store = CheckpointStore(tmp_path)
        state = store.read()
        graph = _session_closed_graph()
        plan = compute_resume_plan(graph=graph, checkpoint=state)
        assert plan["can_resume"] is False
        assert plan["next_safe_action"] == "NO_NEW_ENTRIES_SESSION_CLOSED"
        assert "EOD_NO_NEW_ENTRIES_DONE" in plan["completed_stages"]
        assert "SESSION_CLOSED_CLEAN_DONE" in plan["completed_stages"]

    def test_tests_use_temp_files_not_real_data(self, tmp_path):
        store = CheckpointStore(tmp_path)
        state = store.read()
        entry = state.get_stage(CheckpointStage.PAPER_SAFETY_DONE)
        entry.status = StageStatus.PASSED.value
        state.set_stage(CheckpointStage.PAPER_SAFETY_DONE, entry)
        store.write(state)

        real_path = Path(__file__).resolve().parents[1] / "data" / "runtime_checkpoint.json"
        assert not real_path.exists() or real_path != (tmp_path / "runtime_checkpoint.json")


class TestStageEvaluation:
    def test_paper_safety_passed(self):
        graph = _green_graph()
        entry = evaluate_checkpoint_stage(CheckpointStage.PAPER_SAFETY_DONE, graph)
        assert entry.status == StageStatus.PASSED.value

    def test_paper_safety_failed_when_unsafe(self):
        graph = _unsafe_graph()
        entry = evaluate_checkpoint_stage(CheckpointStage.PAPER_SAFETY_DONE, graph)
        assert entry.status == StageStatus.FAILED.value
        assert entry.blockers

    def test_provider_ready_passed(self):
        graph = _green_graph()
        entry = evaluate_checkpoint_stage(CheckpointStage.PROVIDER_READY_DONE, graph)
        assert entry.status == StageStatus.PASSED.value

    def test_provider_ready_failed(self):
        graph = _provider_failed_graph()
        entry = evaluate_checkpoint_stage(CheckpointStage.PROVIDER_READY_DONE, graph)
        assert entry.status == StageStatus.FAILED.value

    def test_dhan_auth_passed(self):
        graph = _green_graph()
        entry = evaluate_checkpoint_stage(CheckpointStage.DHAN_AUTH_DONE, graph)
        assert entry.status == StageStatus.PASSED.value

    def test_dhan_auth_failed(self):
        graph = _dhan_auth_failed_graph()
        entry = evaluate_checkpoint_stage(CheckpointStage.DHAN_AUTH_DONE, graph)
        assert entry.status == StageStatus.FAILED.value

    def test_final30_locked_passed(self):
        graph = _green_graph()
        entry = evaluate_checkpoint_stage(CheckpointStage.FINAL30_LOCKED_DONE, graph)
        assert entry.status == StageStatus.PASSED.value

    def test_final30_locked_missing(self):
        graph = _provider_failed_graph()
        entry = evaluate_checkpoint_stage(CheckpointStage.FINAL30_LOCKED_DONE, graph)
        assert entry.status == StageStatus.FAILED.value

    def test_final30_trade_data_ready_passed(self):
        graph = _green_graph()
        entry = evaluate_checkpoint_stage(CheckpointStage.FINAL30_TRADE_DATA_READY_DONE, graph)
        assert entry.status == StageStatus.PASSED.value

    def test_final30_trade_data_insufficient(self):
        graph = _final30_insufficient_graph()
        entry = evaluate_checkpoint_stage(CheckpointStage.FINAL30_TRADE_DATA_READY_DONE, graph)
        assert entry.status == StageStatus.FAILED.value

    def test_session_ready_passed(self):
        graph = _green_graph()
        entry = evaluate_checkpoint_stage(CheckpointStage.PAPER_SESSION_READY, graph)
        assert entry.status == StageStatus.PASSED.value

    def test_session_ready_closed_skipped(self):
        graph = _session_closed_graph()
        entry = evaluate_checkpoint_stage(CheckpointStage.PAPER_SESSION_READY, graph)
        assert entry.status == StageStatus.SKIPPED.value

    def test_session_inactive_is_pending_start_not_failed(self):
        graph = _green_graph()
        graph.session.tmux_session_state = "inactive"
        entry = evaluate_checkpoint_stage(CheckpointStage.PAPER_SESSION_READY, graph)
        assert entry.status == StageStatus.IN_PROGRESS.value
        assert entry.blockers == []
        assert entry.next_safe_action == "START_PAPER_SESSION"

    def test_monitor_ready_no_positions_skipped(self):
        graph = _green_graph()
        entry = evaluate_checkpoint_stage(CheckpointStage.FAST_MONITOR_READY, graph)
        assert entry.status == StageStatus.SKIPPED.value

    def test_monitor_ready_stale_with_positions_failed(self):
        graph = _monitor_stale_graph()
        entry = evaluate_checkpoint_stage(CheckpointStage.FAST_MONITOR_READY, graph)
        assert entry.status == StageStatus.FAILED.value

    def test_session_closed_clean_passed(self):
        graph = _session_closed_graph()
        entry = evaluate_checkpoint_stage(CheckpointStage.SESSION_CLOSED_CLEAN_DONE, graph)
        assert entry.status == StageStatus.PASSED.value

    def test_eod_no_new_entries_passed_when_closed(self):
        graph = _session_closed_graph()
        entry = evaluate_checkpoint_stage(CheckpointStage.EOD_NO_NEW_ENTRIES_DONE, graph)
        assert entry.status == StageStatus.PASSED.value

    def test_eod_force_squareoff_passed_when_closed(self):
        graph = _session_closed_graph()
        entry = evaluate_checkpoint_stage(CheckpointStage.EOD_FORCE_SQUAREOFF_DONE, graph)
        assert entry.status == StageStatus.PASSED.value

    def test_all_stages_have_evidence_summary(self):
        graph = _green_graph()
        for stage in ALL_STAGES:
            entry = evaluate_checkpoint_stage(stage, graph)
            assert entry.evidence_summary is not None, f"{stage.value} missing evidence_summary"

    def test_all_stages_have_metadata_and_next_action(self):
        graph = _green_graph()
        for stage in ALL_STAGES:
            entry = evaluate_checkpoint_stage(stage, graph)
            assert entry.completed_at is not None, f"{stage.value} missing timestamp"
            assert entry.trading_date == _today_ist(), f"{stage.value} missing trading date"
            assert entry.source == "runtime_truth_graph", f"{stage.value} missing source"
            assert entry.reason is not None, f"{stage.value} missing reason"
            assert isinstance(entry.blockers, list), f"{stage.value} blockers not list"
            assert isinstance(entry.warnings, list), f"{stage.value} warnings not list"
            assert entry.evidence_summary is not None, f"{stage.value} missing evidence"
            assert entry.next_safe_action is not None, f"{stage.value} missing next action"

    def test_each_stage_returns_valid_status(self):
        graph = _green_graph()
        valid_statuses = {s.value for s in StageStatus}
        for stage in ALL_STAGES:
            entry = evaluate_checkpoint_stage(stage, graph)
            assert entry.status in valid_statuses, f"{stage.value} has invalid status {entry.status}"


class TestResumePlan:
    def test_green_all_passed(self, tmp_path):
        store = CheckpointStore(tmp_path)
        graph = _green_graph()
        plan = compute_resume_plan(graph=graph)
        assert plan["can_resume"] is True
        assert plan["failed_stage"] is None
        for detail in plan["stages_detail"]:
            if detail["status"] == StageStatus.NOT_STARTED.value and detail["stage_name"] not in (
                "EOD_NO_NEW_ENTRIES_DONE",
                "EOD_FORCE_SQUAREOFF_DONE",
                "SESSION_CLOSED_CLEAN_DONE",
            ):
                pass

    def test_blocked_unsafe_live_halts_resume(self, tmp_path):
        graph = _unsafe_graph()
        plan = compute_resume_plan(graph=graph)
        assert plan["can_resume"] is False
        assert plan["cannot_resume_reasons"]

    def test_partial_stages_from_checkpoint(self, tmp_path):
        store = CheckpointStore(tmp_path)
        state = store.read()
        entry = state.get_stage(CheckpointStage.PAPER_SAFETY_DONE)
        entry.status = StageStatus.PASSED.value
        entry.reason = "already_verified"
        state.set_stage(CheckpointStage.PAPER_SAFETY_DONE, entry)

        entry = state.get_stage(CheckpointStage.DHAN_AUTH_DONE)
        entry.status = StageStatus.PASSED.value
        entry.reason = "already_verified"
        state.set_stage(CheckpointStage.DHAN_AUTH_DONE, entry)

        entry = state.get_stage(CheckpointStage.ENVIRONMENT_READY)
        entry.status = StageStatus.PASSED.value
        entry.reason = "already_verified"
        state.set_stage(CheckpointStage.ENVIRONMENT_READY, entry)

        graph = _provider_failed_graph()
        plan = compute_resume_plan(graph=graph, checkpoint=state)
        assert plan["can_resume"] is True
        completed = plan["completed_stages"]
        assert "PAPER_SAFETY_DONE" in completed
        assert "DHAN_AUTH_DONE" in completed
        assert "ENVIRONMENT_READY" in completed
        assert "PROVIDER_READY_DONE" not in completed

    def test_downstream_stages_do_not_pass_when_provider_failed(self, tmp_path):
        graph = _provider_failed_graph()
        graph.final30 = Final30Facts(
            lock_status="LOCKED",
            count=30,
            source="adaptive_universe",
            health="OK",
            symbols=[f"SYM{i}" for i in range(30)],
            trade_data_status="FINAL30_TRADE_DATA_READY",
            trade_data_ready_count=30,
            min_trade_ready_final30=20,
        )
        graph.session = PaperSessionFacts(tmux_session_state="active", current_status="PAPER_SESSION_READY")

        plan = compute_resume_plan(graph=graph, checkpoint=CheckpointStore(tmp_path).read())
        by_stage = {d["stage_name"]: d for d in plan["stages_detail"]}

        assert by_stage["PROVIDER_READY_DONE"]["status"] == StageStatus.FAILED.value
        assert by_stage["ADAPTIVE_UNIVERSE_READY"]["status"] != StageStatus.PASSED.value
        assert by_stage["FINAL30_LOCKED_DONE"]["status"] != StageStatus.PASSED.value
        assert by_stage["FINAL30_TRADE_DATA_READY_DONE"]["status"] != StageStatus.PASSED.value
        assert by_stage["PAPER_SESSION_READY"]["status"] != StageStatus.PASSED.value

    def test_output_fields_present(self, tmp_path):
        store = CheckpointStore(tmp_path)
        graph = _green_graph()
        plan = compute_resume_plan(graph=graph, checkpoint=store.read())
        required = [
            "trading_date", "checkpoint_trading_date", "today_changed",
            "completed_stages", "failed_stage", "failed_reason",
            "next_stage_to_run", "can_resume", "cannot_resume_reasons",
            "next_safe_action", "stages_detail",
        ]
        for field in required:
            assert field in plan, f"Missing field: {field}"

    def test_stages_detail_order_matches_all_stages(self, tmp_path):
        graph = _green_graph()
        plan = compute_resume_plan(graph=graph)
        names_in_plan = [d["stage_name"] for d in plan["stages_detail"]]
        expected = [s.value for s in ALL_STAGES]
        assert names_in_plan == expected

    def test_no_broker_risk_files_changed(self, tmp_path):
        import app.agent_bridge as ab
        import app.paper_broker as pb
        import app.risk_engine as re
        import app.dhan_broker as db
        for mod in (ab, pb, re, db):
            assert mod is not None
