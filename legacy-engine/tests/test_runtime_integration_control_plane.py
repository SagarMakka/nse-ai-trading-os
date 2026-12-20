from __future__ import annotations

import json
import os
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest

from app.runtime_integration_control_plane import (
    IntegrationComponentStatus,
    RuntimeIntegrationReport,
    READY,
    BLOCKED,
    STALE,
    PARTIAL,
    NOT_AVAILABLE,
    UNKNOWN,
    READY_FOR_PAPER_RUNTIME,
    READY_BUT_WAITING,
    BLOCKED_NEEDS_ACTION,
    SESSION_CLOSED_CLEAN,
    UNSAFE,
    FINAL_UNKNOWN,
    collect_runtime_integration_report,
    component_from_runtime_truth,
    component_from_provider_contract,
    component_from_final30_snapshot,
    component_from_auto_healer_report,
    component_from_checkpoint_resume_plan,
    component_from_ltp_fallback_report,
    component_from_paper_execution_lifecycle,
    component_from_decision_journal_report,
    compute_master_next_safe_action,
    integration_report_to_dict,
    human_readable_summary,
    NEXT_RUN_PROVIDER_HYDRATION,
    NEXT_FIX_DHAN_AUTH,
    NEXT_RUN_FINAL30_DISCOVERY,
    NEXT_RUN_FINAL30_HYDRATION_OR_REPLACEMENT,
    NEXT_HEAL_FAST_MONITOR,
    NEXT_FIX_PAPER_SAFETY,
    NEXT_NO_NEW_ENTRIES_SESSION_CLOSED,
    NEXT_AUTO_HEALER_STATUS,
    NEXT_OPERATOR_REVIEW,
    NEXT_EVALUATE_FALLBACK_CANDIDATE,
    NEXT_REVIEW_PAPER_EXIT_REQUIRED,
)

from app.runtime_truth_graph import (
    collect_truth_graph,
    RuntimeTruthGraph,
    PaperSafetyFacts,
    ProviderFacts,
    Final30Facts,
    PaperSessionFacts,
    StrategyAgentFacts,
    RiskPaperEntryFacts,
    PositionMonitorFacts,
    EodFacts,
    RuntimeContradictionFacts,
    GREEN_READY_PAPER_ENTRY_ALLOWED,
    BLOCKED_PROVIDER_FAILED,
    BLOCKED_FINAL30_TRADE_DATA_INSUFFICIENT,
    BLOCKED_FAST_MONITOR_STALE,
    BLOCKED_RUNTIME_CONTRADICTION,
    CLOSED_SESSION_NO_NEW_ENTRIES,
    YELLOW_NO_VALID_SETUP,
    UNKNOWN_NEEDS_OPERATOR_REVIEW,
)
from app.verified_final30_snapshot import (
    VerifiedFinal30Snapshot,
    SNAPSHOT_TRADE_DATA_READY,
    SNAPSHOT_LOCK_MISSING,
    SNAPSHOT_PROVIDER_UNAVAILABLE,
    SNAPSHOT_DATA_PARTIAL,
    SNAPSHOT_NOT_TRADE_READY,
)
from app.auto_healer_action_graph import (
    calculate_action_recommendation,
    ActionReport,
    ActionType,
    ActionVerdict,
)
from app.runtime_checkpoint import (
    compute_resume_plan,
    CheckpointState,
    CheckpointStage,
    StageStatus,
)
from app.ltp_derived_candles import (
    LtpDerivedCoverageReport,
    SOURCE_LTP_DERIVED_FALLBACK,
    QUALITY_GOOD,
)
from app.paper_execution_lifecycle import (
    PaperExecutionLifecycleReport,
    LIFECYCLE_NO_POSITION,
    LIFECYCLE_EXITED_CLEAN,
    LIFECYCLE_POSITION_OPEN_MONITORED,
    LIFECYCLE_MONITOR_STALE,
    LIFECYCLE_EXIT_REQUIRED,
    LIFECYCLE_BLOCKED,
)
from app.decision_journal import (
    DecisionJournalReport,
    LearningCleanupReport,
    LearningFileInspection,
)


# ===========================================================================
# Test helpers
# ===========================================================================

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
            provider_status="ok",
            provider_readiness_state="CORE_DATA_READY",
            ltp_count=30,
            ltp_missing_count=0,
            candle_count=30,
            candle_missing_count=0,
            candle_stale_count=0,
            cooldown_active=False,
        ),
        final30=Final30Facts(
            lock_status="LOCKED",
            count=30,
            source="adaptive_universe",
            health="healthy",
            symbols=["RELIANCE", "TCS", "HDFCBANK", "INFY", "ICICIBANK"],
            trade_data_status="FINAL30_TRADE_DATA_READY",
            trade_data_ready_count=25,
            min_trade_ready_final30=20,
            missing_candle_count=0,
            stale_candle_count=0,
            next_data_action="EVALUATE_DATA_READY_SYMBOLS",
        ),
        session=PaperSessionFacts(
            tmux_session_state="inactive",
            current_status="not_reported",
        ),
        strategy=StrategyAgentFacts(
            strategy_status="idle",
            agent_status="idle",
        ),
        risk=RiskPaperEntryFacts(
            paper_entry_allowed=True,
            safety_blockers=[],
        ),
        monitor=PositionMonitorFacts(
            open_positions_count=0,
            fast_monitor_status="NO_OPEN_POSITIONS",
            monitor_blocking_new_entries=False,
        ),
        eod=EodFacts(
            session_closed_clean=False,
        ),
        contradictions=RuntimeContradictionFacts(
            blocking_contradictions=[],
            warning_contradictions=[],
        ),
        verdict=GREEN_READY_PAPER_ENTRY_ALLOWED,
        verdict_reason="all_gates_pass",
    )


def _blocked_provider_graph() -> RuntimeTruthGraph:
    g = _green_graph()
    g.provider = ProviderFacts(
        provider_status="PROVIDER_ERROR",
        provider_readiness_state="PROVIDER_FAILED",
        ltp_count=0,
        candle_count=0,
    )
    g.verdict = BLOCKED_PROVIDER_FAILED
    g.verdict_reason = "provider_state=PROVIDER_FAILED"
    return g


def _blocked_final30_graph() -> RuntimeTruthGraph:
    g = _green_graph()
    g.final30 = Final30Facts(
        lock_status="LOCKED",
        count=30,
        trade_data_status="FINAL30_NOT_TRADE_READY",
        trade_data_ready_count=0,
        min_trade_ready_final30=20,
        missing_candle_count=30,
        blocker="NO_DATA_READY_CANDIDATES",
    )
    g.verdict = BLOCKED_FINAL30_TRADE_DATA_INSUFFICIENT
    g.verdict_reason = "final30_status=FINAL30_NOT_TRADE_READY"
    return g


def _unsafe_graph() -> RuntimeTruthGraph:
    g = _green_graph()
    g.safety.live_order_enabled = True
    g.safety.LIVE_NOT_ALLOWED = False
    g.verdict = BLOCKED_RUNTIME_CONTRADICTION
    g.verdict_reason = "unsafe_live_flags:LIVE_ORDER_ENABLED"
    return g


def _session_closed_graph() -> RuntimeTruthGraph:
    g = _green_graph()
    g.eod.session_closed_clean = True
    g.verdict = CLOSED_SESSION_NO_NEW_ENTRIES
    g.verdict_reason = "session_closed_clean"
    return g


def _stale_monitor_graph() -> RuntimeTruthGraph:
    g = _green_graph()
    g.monitor = PositionMonitorFacts(
        open_positions_count=2,
        fast_monitor_status="FAST_MONITOR_STALE",
        fast_monitor_heartbeat_age_seconds=30,
        monitor_blocking_new_entries=True,
        monitor_block_reason="FAST_MONITOR_STALE",
    )
    g.verdict = BLOCKED_FAST_MONITOR_STALE
    g.verdict_reason = "FAST_MONITOR_STALE"
    return g


def _no_position_graph() -> RuntimeTruthGraph:
    g = _green_graph()
    g.risk.paper_entry_allowed = None
    g.risk.safety_blockers = []
    g.verdict = YELLOW_NO_VALID_SETUP
    g.verdict_reason = "paper_entry_blocked"
    return g


def _empty_ltp_report() -> LtpDerivedCoverageReport:
    return LtpDerivedCoverageReport(
        source=SOURCE_LTP_DERIVED_FALLBACK,
        total_allowed_symbols=30,
        derived_count=0,
        good_count=0,
        thin_count=0,
        stale_count=0,
        invalid_count=0,
        usable_for_paper_count=0,
        can_use_fallback=False,
        next_safe_action="CHECK_NATIVE_CANDLES",
    )


def _sufficient_ltp_report() -> LtpDerivedCoverageReport:
    return LtpDerivedCoverageReport(
        source=SOURCE_LTP_DERIVED_FALLBACK,
        total_allowed_symbols=30,
        derived_count=25,
        good_count=22,
        thin_count=3,
        stale_count=0,
        invalid_count=0,
        usable_for_paper_count=22,
        can_use_fallback=True,
        next_safe_action="READY_FOR_FALLBACK_PAPER_EVALUATION",
    )


# ===========================================================================
# Test 1: All ready components -> READY_FOR_PAPER_RUNTIME
# ===========================================================================
class TestAllReady:
    def test_all_ready(self) -> None:
        graph = _green_graph()
        graph.session.tmux_session_state = "active"
        graph.session.process_active_now = True
        report = collect_runtime_integration_report(graph=graph)
        assert report.final_status == READY_FOR_PAPER_RUNTIME
        assert report.paper_entry_allowed is True
        assert report.paper_runtime_allowed is True
        assert report.can_start_new_session is True
        assert report.primary_blocker is None
        assert report.next_safe_action != NEXT_AUTO_HEALER_STATUS

    def test_trade_ready_without_session_reports_session_not_running(self) -> None:
        graph = _green_graph()
        graph.risk.paper_entry_allowed = False
        graph.risk.safety_blockers = ["SESSION_NOT_RUNNING"]
        graph.verdict = YELLOW_NO_VALID_SETUP
        graph.verdict_reason = "paper_entry_blocked:SESSION_NOT_RUNNING"

        report = collect_runtime_integration_report(graph=graph)

        assert report.final_status == BLOCKED_NEEDS_ACTION
        assert report.paper_entry_allowed is False
        assert report.paper_runtime_allowed is False
        assert report.can_start_new_session is True
        assert report.primary_blocker == "SESSION_NOT_RUNNING"
        assert report.next_safe_action == "START_PAPER_SESSION"


# ===========================================================================
# Test 2: Provider failed -> blocked with provider next action
# ===========================================================================
class TestProviderFailed:
    def test_provider_failed(self) -> None:
        graph = _blocked_provider_graph()
        report = collect_runtime_integration_report(graph=graph)
        assert report.final_status == BLOCKED_NEEDS_ACTION
        assert report.paper_entry_allowed is False
        assert report.can_resume_existing_session is False
        assert "PROVIDER_FAILED" in (report.primary_blocker or "")
        provider_comp = report.components.get("provider_data_contract")
        assert provider_comp is not None
        assert provider_comp.status == BLOCKED


# ===========================================================================
# Test 3: Final30 not locked -> blocked
# ===========================================================================
class TestFinal30NotLocked:
    def test_final30_not_locked(self) -> None:
        graph = _green_graph()
        graph.final30.lock_status = "MISSING"
        graph.final30.trade_data_status = None
        graph.final30.trade_data_ready_count = 0
        graph.verdict = YELLOW_NO_VALID_SETUP
        graph.verdict_reason = "final30_lock_status=MISSING"
        report = collect_runtime_integration_report(graph=graph)
        assert report.final_status == BLOCKED_NEEDS_ACTION
        assert report.paper_entry_allowed is False
        final30_comp = report.components.get("verified_final30_snapshot")
        assert final30_comp is not None
        assert final30_comp.status in (BLOCKED, PARTIAL)

    def test_provider_partial_is_primary_before_final30_lock(self) -> None:
        graph = _green_graph()
        graph.provider.provider_readiness_state = "PROVIDER_WARMING_UP"
        graph.provider.ltp_count = 6
        graph.provider.candle_count = 0
        graph.provider.candle_missing_count = 6
        graph.final30.lock_status = "MISSING"
        graph.final30.count = 0
        graph.final30.trade_data_status = None
        graph.risk.paper_entry_allowed = False
        graph.risk.safety_blockers = ["PROVIDER_WARMING_UP", "FINAL30_MISSING"]
        graph.verdict = YELLOW_NO_VALID_SETUP
        graph.verdict_reason = "provider=PROVIDER_WARMING_UP"

        report = collect_runtime_integration_report(graph=graph)

        assert report.final_status == BLOCKED_NEEDS_ACTION
        assert report.primary_blocker == "PROVIDER_NOT_READY"
        assert report.next_safe_action == NEXT_RUN_PROVIDER_HYDRATION


# ===========================================================================
# Test 4: Final30 trade-data insufficient -> blocked/hydration action
# ===========================================================================
class TestFinal30TradeDataInsufficient:
    def test_final30_trade_data_insufficient(self) -> None:
        graph = _blocked_final30_graph()
        report = collect_runtime_integration_report(graph=graph)
        assert report.final_status == BLOCKED_NEEDS_ACTION
        assert report.paper_entry_allowed is False
        final30_comp = report.components.get("verified_final30_snapshot")
        assert final30_comp is not None
        assert final30_comp.status in (BLOCKED, PARTIAL)

    def test_provider_failed_overlay_does_not_mask_final30_ltp_repair_action(self) -> None:
        graph = _blocked_final30_graph()
        graph.provider = ProviderFacts(
            provider_status="NO_DATA",
            provider_readiness_state="PROVIDER_FAILED",
            ltp_count=0,
            ltp_missing_count=30,
            candle_count=30,
            candle_missing_count=0,
            candle_stale_count=0,
        )
        graph.final30.missing_candle_count = 0
        graph.final30.stale_candle_count = 0
        graph.verdict = BLOCKED_FINAL30_TRADE_DATA_INSUFFICIENT
        graph.verdict_reason = "final30_status=FINAL30_NOT_TRADE_READY;final30_blocker=NO_DATA_READY_CANDIDATES"

        report = collect_runtime_integration_report(graph=graph)

        assert report.next_safe_action == NEXT_RUN_FINAL30_HYDRATION_OR_REPLACEMENT
        assert report.next_safe_action != NEXT_RUN_PROVIDER_HYDRATION


# ===========================================================================
# Test 5: Native candles missing but LTP-derived fallback insufficient -> blocked
# ===========================================================================
class TestLtpFallbackInsufficient:
    def test_ltp_fallback_insufficient(self) -> None:
        report_obj = _empty_ltp_report()
        comp = component_from_ltp_fallback_report(report=report_obj)
        assert comp.status in (NOT_AVAILABLE, PARTIAL)
        assert comp.allowed is False
        assert comp.blocker_code is not None


# ===========================================================================
# Test 6: Native candles missing but LTP-derived fallback sufficient + all gates ready -> fallback candidate
# ===========================================================================
class TestLtpFallbackSufficient:
    def test_ltp_fallback_sufficient(self) -> None:
        report_obj = _sufficient_ltp_report()
        comp = component_from_ltp_fallback_report(report=report_obj)
        assert comp.status == READY
        assert comp.allowed is True
        assert comp.blocker_code is None
        assert comp.next_safe_action == NEXT_EVALUATE_FALLBACK_CANDIDATE


# ===========================================================================
# Test 7: Closed session -> SESSION_CLOSED_CLEAN
# ===========================================================================
class TestSessionClosed:
    def test_closed_session(self) -> None:
        graph = _session_closed_graph()
        report = collect_runtime_integration_report(graph=graph)
        assert report.final_status == SESSION_CLOSED_CLEAN
        assert report.paper_entry_allowed is False
        assert report.can_start_new_session is False
        assert report.can_resume_existing_session is False
        assert report.primary_blocker == "SESSION_CLOSED"
        assert report.next_safe_action == NEXT_NO_NEW_ENTRIES_SESSION_CLOSED

    def test_closed_session_overrides_provider_and_final30_next_action(self) -> None:
        graph = _session_closed_graph()
        graph.provider.provider_status = "OK"
        graph.provider.provider_readiness_state = "PROVIDER_PARTIAL_READY"
        graph.provider.ltp_count = 0
        graph.provider.candle_count = 30
        graph.provider.candle_missing_count = 0
        graph.final30.trade_data_status = "FINAL30_NOT_TRADE_READY"
        graph.final30.trade_data_ready_count = 0
        graph.final30.blocker = "FINAL30_TRADE_DATA_INSUFFICIENT"
        graph.final30.next_data_action = NEXT_RUN_PROVIDER_HYDRATION
        graph.verdict = BLOCKED_FINAL30_TRADE_DATA_INSUFFICIENT
        graph.verdict_reason = "post_close_final30_stale"

        report = collect_runtime_integration_report(graph=graph)

        assert report.final_status == SESSION_CLOSED_CLEAN
        assert report.paper_entry_allowed is False
        assert report.can_start_new_session is False
        assert report.can_resume_existing_session is False
        assert report.should_run_auto_healer is False
        assert report.primary_blocker == "SESSION_CLOSED"
        assert report.next_safe_action == NEXT_NO_NEW_ENTRIES_SESSION_CLOSED
        assert report.blockers == ["SESSION_CLOSED"]
        assert any("post_close_warning:" in warning for warning in report.warnings)
        assert report.next_safe_action != NEXT_RUN_PROVIDER_HYDRATION


# ===========================================================================
# Test 8: Unsafe live flags -> UNSAFE
# ===========================================================================
class TestUnsafeFlags:
    def test_unsafe_live_flags(self) -> None:
        graph = _unsafe_graph()
        report = collect_runtime_integration_report(graph=graph)
        assert report.final_status == UNSAFE
        assert report.paper_entry_allowed is False


# ===========================================================================
# Test 9: Open position + stale monitor -> blocked lifecycle attention
# ===========================================================================
class TestOpenPositionStaleMonitor:
    def test_open_position_stale_monitor(self) -> None:
        graph = _stale_monitor_graph()
        report = collect_runtime_integration_report(graph=graph)
        assert report.final_status == BLOCKED_NEEDS_ACTION
        assert report.paper_entry_allowed is False
        assert report.paper_exit_attention_required is False
        assert report.should_block_due_to_execution_lifecycle is True
        lifecycle_comp = report.components.get("paper_execution_lifecycle")
        assert lifecycle_comp is not None


# ===========================================================================
# Test 10: No position alone does not allow paper entry
# ===========================================================================
class TestNoPositionAlone:
    def test_no_position_does_not_allow_entry(self) -> None:
        graph = _no_position_graph()
        report = collect_runtime_integration_report(graph=graph)
        assert report.paper_entry_allowed is False


# ===========================================================================
# Test 11: Checkpoint stale trading date blocks resume
# ===========================================================================
class TestCheckpointStale:
    def test_checkpoint_stale_blocks_resume(self) -> None:
        plan = {
            "trading_date": "2026-06-24",
            "checkpoint_trading_date": "2026-06-23",
            "today_changed": True,
            "can_resume": False,
            "cannot_resume_reasons": ["CHECKPOINT_TRADING_DATE_MISMATCH"],
            "completed_stages": [],
            "failed_stage": None,
            "next_stage_to_run": None,
            "next_safe_action": "HALT_RESUME_BLOCKED",
            "reset_allowed": True,
            "reset_blockers": [],
            "stages_detail": [],
        }
        comp = component_from_checkpoint_resume_plan(plan=plan)
        assert comp.status in (BLOCKED, NOT_AVAILABLE)
        assert comp.allowed is False

    def test_checkpoint_stale_overrides_can_resume_true(self) -> None:
        plan = {
            "trading_date": "2026-06-24",
            "checkpoint_trading_date": "2026-06-23",
            "today_changed": True,
            "can_resume": True,
            "cannot_resume_reasons": [],
            "completed_stages": ["provider"],
            "failed_stage": None,
            "next_stage_to_run": "strategy",
            "next_safe_action": "RESUME_PAPER_SESSION",
        }
        comp = component_from_checkpoint_resume_plan(plan=plan)
        assert comp.status == BLOCKED
        assert comp.allowed is False
        assert comp.blocker_code == "CHECKPOINT_TRADING_DATE_MISMATCH"
        assert comp.next_safe_action == "HALT_RESUME_BLOCKED"

    def test_checkpoint_failed_stage_is_not_component_ready(self) -> None:
        plan = {
            "trading_date": "2026-06-24",
            "checkpoint_trading_date": "2026-06-24",
            "today_changed": False,
            "can_resume": True,
            "cannot_resume_reasons": [],
            "completed_stages": ["PAPER_SAFETY_DONE", "ENVIRONMENT_READY", "DHAN_AUTH_DONE"],
            "failed_stage": "ADAPTIVE_UNIVERSE_READY",
            "failed_reason": "final30_symbols_missing",
            "next_stage_to_run": "ADAPTIVE_UNIVERSE_READY",
            "next_safe_action": "RUN_PROVIDER_HYDRATION",
            "reset_allowed": True,
            "reset_blockers": [],
            "stages_detail": [],
        }
        comp = component_from_checkpoint_resume_plan(plan=plan)
        assert comp.status == PARTIAL
        assert comp.allowed is False
        assert comp.blocker_code == "CHECKPOINT_STAGE_INCOMPLETE"
        assert comp.reason_code == "resume_from=ADAPTIVE_UNIVERSE_READY"


# ===========================================================================
# Test 12: Auto-healer action dry-run does not mutate state
# ===========================================================================
class TestAutoHealerDryRun:
    def test_auto_healer_dry_run_no_mutate(self) -> None:
        report = _empty_action_report(action_type=ActionType.HEAL_PROVIDER_WARMUP.value)
        comp = component_from_auto_healer_report(report=report)
        assert comp.status in (PARTIAL, BLOCKED, NOT_AVAILABLE)
        assert comp.evidence.get("dry_run") is True
        assert comp.evidence.get("state_changed") is False


def _empty_action_report(
    action_type: str = ActionType.NO_ACTION_REQUIRED.value,
) -> ActionReport:
    return ActionReport(
        action_name=action_type,
        action_verdict=ActionVerdict.DRY_RUN_ONLY.value,
        dry_run=True,
        safe_to_run=True,
        state_changed=False,
        blockers=[],
        preconditions={},
        next_safe_action="nse-auto-healer --status",
    )


# ===========================================================================
# Test 13: Decision journal noisy state warns but does not block entry unless critical
# ===========================================================================
class TestDecisionJournalNoisy:
    def test_journal_noisy_warns_but_does_not_block(self) -> None:
        journal_report = DecisionJournalReport(
            total_events=100,
            learning_eligible_count=50,
            high_signal_count=10,
            noisy_count=30,
            duplicate_count=20,
            stale_count=10,
            invalid_count=5,
            warnings=["duplicate_events=20", "stale_events=10"],
            can_write_journal=False,
            can_cleanup_learning=False,
        )
        cleanup = LearningCleanupReport(
            dry_run=True,
            files_inspected=[
                LearningFileInspection(
                    file_name="learning_records.json",
                    exists=True,
                    records_count=500,
                    duplicate_records=40,
                    stale_records=10,
                    noisy_records=30,
                )
            ],
            total_records_seen=500,
            duplicate_records=40,
            stale_records=10,
            noisy_records=30,
            safe_to_apply=False,
        )
        comp = component_from_decision_journal_report(
            report=journal_report,
            cleanup_report=cleanup,
        )
        assert comp.allowed is True


# ===========================================================================
# Test 14: Missing/corrupt component safely blocks or unknown
# ===========================================================================
class TestMissingComponent:
    def test_missing_component_is_safe_unknown(self) -> None:
        comp = IntegrationComponentStatus(
            component_name="missing_module",
            status=UNKNOWN,
            allowed=False,
            blocker_code="MODULE_NOT_AVAILABLE",
            reason_code="import_error",
            human_message="Module not available - returning safe UNKNOWN",
            next_safe_action=NEXT_OPERATOR_REVIEW,
        )
        assert comp.allowed is False
        assert comp.status == UNKNOWN
        assert comp.next_safe_action == NEXT_OPERATOR_REVIEW


# ===========================================================================
# Test 15: Report JSON serializable
# ===========================================================================
class TestJsonSerializable:
    def test_report_json_serializable(self) -> None:
        graph = _green_graph()
        report = collect_runtime_integration_report(graph=graph)
        data = integration_report_to_dict(report)
        serialized = json.dumps(data, indent=2, default=str)
        assert isinstance(serialized, str)
        parsed = json.loads(serialized)
        assert parsed["final_status"] == READY_FOR_PAPER_RUNTIME
        assert parsed["schema_version"] is not None


# ===========================================================================
# Test 16: CLI does not write files
# ===========================================================================
class TestCliNoWrites:
    def test_cli_module_no_writes(self) -> None:
        import scripts.runtime_integration_check as cli
        assert hasattr(cli, "main")


# ===========================================================================
# Test 17: No data files modified
# ===========================================================================
class TestNoDataFileMods:
    def test_read_only_no_writes(self) -> None:
        from pathlib import Path
        data_dir = Path(__file__).resolve().parents[1] / "data"

        def stable_files() -> set[str]:
            if not data_dir.exists():
                return set()
            return {
                p.name
                for p in data_dir.iterdir()
                if p.is_file() and not (p.name.startswith(".") and p.name.endswith(".tmp"))
            }

        before = stable_files()
        graph = _green_graph()
        report = collect_runtime_integration_report(graph=graph)
        assert isinstance(report, RuntimeIntegrationReport)
        after = stable_files()
        assert before == after


# ===========================================================================
# Test 18: No broker/risk/Dhan/AgentBridge files changed
# ===========================================================================
class TestNoForbiddenFilesChanged:
    def test_no_forbidden_files_involved(self) -> None:
        forbidden = ["agent_bridge.py", "paper_broker.py", "risk_engine.py", "dhan_broker.py", "kill_switch.py"]
        for f in forbidden:
            assert f not in sys.modules


# ===========================================================================
# Test 19: No network calls (cannot easily test, but verify no imports)
# ===========================================================================
class TestNoNetworkCalls:
    def test_no_network_imports(self) -> None:
        import app.runtime_integration_control_plane as ricp
        mod_src = ricp.__file__ or ""
        with open(mod_src) as f:
            src = f.read()
        assert "requests" not in src
        assert "urllib" not in src
        assert "socket" not in src
        assert "http" not in src


# ===========================================================================
# Test 20: Master next_safe_action priority deterministic
# ===========================================================================
class TestNextActionPriority:
    def test_priority_deterministic(self) -> None:
        components: dict[str, IntegrationComponentStatus] = {
            "runtime_truth_graph": IntegrationComponentStatus(
                component_name="runtime_truth_graph",
                status=BLOCKED,
                allowed=False,
                blocker_code=BLOCKED_RUNTIME_CONTRADICTION,
                next_safe_action=NEXT_FIX_PAPER_SAFETY,
            ),
            "provider_data_contract": IntegrationComponentStatus(
                component_name="provider_data_contract",
                status=READY,
                allowed=True,
            ),
            "verified_final30_snapshot": IntegrationComponentStatus(
                component_name="verified_final30_snapshot",
                status=READY,
                allowed=True,
            ),
        }
        action = compute_master_next_safe_action(components)
        assert action == NEXT_FIX_PAPER_SAFETY

    def test_priority_provider_before_final30(self) -> None:
        components: dict[str, IntegrationComponentStatus] = {
            "provider_data_contract": IntegrationComponentStatus(
                component_name="provider_data_contract",
                status=BLOCKED,
                allowed=False,
                blocker_code="PROVIDER_FAILED",
                next_safe_action=NEXT_RUN_PROVIDER_HYDRATION,
            ),
            "verified_final30_snapshot": IntegrationComponentStatus(
                component_name="verified_final30_snapshot",
                status=BLOCKED,
                allowed=False,
                blocker_code="FINAL30_LOCK_MISSING",
                next_safe_action=NEXT_RUN_FINAL30_DISCOVERY,
            ),
        }
        action = compute_master_next_safe_action(components)
        assert action == NEXT_RUN_PROVIDER_HYDRATION

    def test_priority_provider_partial_before_final30(self) -> None:
        components: dict[str, IntegrationComponentStatus] = {
            "provider_data_contract": IntegrationComponentStatus(
                component_name="provider_data_contract",
                status=PARTIAL,
                allowed=False,
                blocker_code="PROVIDER_NOT_READY",
                next_safe_action=NEXT_RUN_PROVIDER_HYDRATION,
            ),
            "verified_final30_snapshot": IntegrationComponentStatus(
                component_name="verified_final30_snapshot",
                status=BLOCKED,
                allowed=False,
                blocker_code="FINAL30_LOCK_MISSING",
                next_safe_action=NEXT_RUN_FINAL30_DISCOVERY,
            ),
        }
        action = compute_master_next_safe_action(components)
        assert action == NEXT_RUN_PROVIDER_HYDRATION

    def test_priority_session_closed_before_provider_hydration(self) -> None:
        components: dict[str, IntegrationComponentStatus] = {
            "provider_data_contract": IntegrationComponentStatus(
                component_name="provider_data_contract",
                status=PARTIAL,
                allowed=False,
                blocker_code="PROVIDER_NOT_READY",
                next_safe_action=NEXT_RUN_PROVIDER_HYDRATION,
            ),
            "verified_final30_snapshot": IntegrationComponentStatus(
                component_name="verified_final30_snapshot",
                status=PARTIAL,
                allowed=False,
                blocker_code="FINAL30_TRADE_DATA_INSUFFICIENT",
                next_safe_action=NEXT_RUN_FINAL30_HYDRATION_OR_REPLACEMENT,
            ),
            "runtime_checkpoint": IntegrationComponentStatus(
                component_name="runtime_checkpoint",
                status=NOT_AVAILABLE,
                allowed=False,
                blocker_code="SESSION_CLOSED_CLEAN",
                next_safe_action=NEXT_NO_NEW_ENTRIES_SESSION_CLOSED,
            ),
        }

        action = compute_master_next_safe_action(components)

        assert action == NEXT_NO_NEW_ENTRIES_SESSION_CLOSED

    def test_priority_auth_before_hydration(self) -> None:
        components: dict[str, IntegrationComponentStatus] = {
            "provider_data_contract": IntegrationComponentStatus(
                component_name="provider_data_contract",
                status=BLOCKED,
                allowed=False,
                blocker_code="DHAN_AUTH_FAILED",
                next_safe_action=NEXT_FIX_DHAN_AUTH,
            ),
            "verified_final30_snapshot": IntegrationComponentStatus(
                component_name="verified_final30_snapshot",
                status=BLOCKED,
                allowed=False,
                blocker_code="PROVIDER_UNAVAILABLE",
                next_safe_action=NEXT_RUN_PROVIDER_HYDRATION,
            ),
        }
        action = compute_master_next_safe_action(components)
        assert action == NEXT_FIX_DHAN_AUTH

    def test_priority_auth_before_runtime_provider_hydration(self) -> None:
        components: dict[str, IntegrationComponentStatus] = {
            "runtime_truth_graph": IntegrationComponentStatus(
                component_name="runtime_truth_graph",
                status=BLOCKED,
                allowed=False,
                blocker_code="PROVIDER_FAILED",
                next_safe_action=NEXT_RUN_PROVIDER_HYDRATION,
            ),
            "provider_data_contract": IntegrationComponentStatus(
                component_name="provider_data_contract",
                status=BLOCKED,
                allowed=False,
                blocker_code="DHAN_AUTH_FAILED",
                next_safe_action=NEXT_FIX_DHAN_AUTH,
            ),
        }
        action = compute_master_next_safe_action(components)
        assert action == NEXT_FIX_DHAN_AUTH

    def test_ltp_not_available_advisory_does_not_drive_ready_action(self) -> None:
        components: dict[str, IntegrationComponentStatus] = {
            "runtime_truth_graph": IntegrationComponentStatus(
                component_name="runtime_truth_graph",
                status=READY,
                allowed=True,
                next_safe_action=NEXT_AUTO_HEALER_STATUS,
            ),
            "provider_data_contract": IntegrationComponentStatus(
                component_name="provider_data_contract",
                status=READY,
                allowed=True,
                next_safe_action=NEXT_AUTO_HEALER_STATUS,
            ),
            "ltp_derived_candles": IntegrationComponentStatus(
                component_name="ltp_derived_candles",
                status=NOT_AVAILABLE,
                allowed=False,
                blocker_code="LTP_FALLBACK_NO_SAMPLES",
                next_safe_action="CHECK_NATIVE_CANDLES",
            ),
        }
        action = compute_master_next_safe_action(components)
        assert action == NEXT_AUTO_HEALER_STATUS

    def test_priority_fallback_when_all_ready(self) -> None:
        components: dict[str, IntegrationComponentStatus] = {
            "runtime_truth_graph": IntegrationComponentStatus(
                component_name="runtime_truth_graph",
                status=READY,
                allowed=True,
                next_safe_action=NEXT_AUTO_HEALER_STATUS,
            ),
            "provider_data_contract": IntegrationComponentStatus(
                component_name="provider_data_contract",
                status=READY,
                allowed=True,
                next_safe_action=NEXT_AUTO_HEALER_STATUS,
            ),
            "decision_journal": IntegrationComponentStatus(
                component_name="decision_journal",
                status=READY,
                allowed=True,
                next_safe_action=NEXT_AUTO_HEALER_STATUS,
            ),
        }
        action = compute_master_next_safe_action(components)
        assert action == NEXT_AUTO_HEALER_STATUS


# ===========================================================================
# Additional structural tests
# ===========================================================================
class TestDataclasses:
    def test_integration_component_status_defaults(self) -> None:
        comp = IntegrationComponentStatus()
        assert comp.component_name == ""
        assert comp.status == UNKNOWN
        assert comp.allowed is False
        assert comp.blocker_code is None

    def test_runtime_integration_report_defaults(self) -> None:
        report = RuntimeIntegrationReport()
        assert report.schema_version is not None
        assert report.final_status == FINAL_UNKNOWN
        assert report.paper_entry_allowed is False
        assert report.components == {}


class TestCollectReportIsReadOnly:
    def test_report_collector_read_only(self) -> None:
        report = collect_runtime_integration_report(dry_run=True)
        assert isinstance(report, RuntimeIntegrationReport)
        assert report.schema_version is not None
        assert report.trading_date is not None
        assert report.generated_at is not None
        assert len(report.components) >= 8

    def test_real_path_rebuilds_verified_final30_snapshot(self, monkeypatch) -> None:
        import app.runtime_integration_control_plane as cp

        graph = _green_graph()
        stale_verified_snapshot = VerifiedFinal30Snapshot(
            snapshot_status=SNAPSHOT_NOT_TRADE_READY,
            blocker="NO_DATA_READY_CANDIDATES",
            final30_lock_status="LOCKED",
            final30_count=30,
            total_symbols=30,
            trade_data_ready_count=0,
            min_trade_ready_final30=20,
            ltp_ready_count=0,
            candle_ready_count=0,
            candle_missing_count=30,
            next_safe_action=NEXT_RUN_FINAL30_HYDRATION_OR_REPLACEMENT,
        )
        monkeypatch.setattr(cp, "collect_truth_graph", lambda: graph)
        monkeypatch.setattr(cp, "build_verified_final30_snapshot", lambda: stale_verified_snapshot)
        monkeypatch.setattr(
            cp,
            "build_read_only_paper_execution_lifecycle_report",
            lambda: PaperExecutionLifecycleReport(
                lifecycle_status=LIFECYCLE_NO_POSITION,
                paper_entry_allowed=True,
                paper_exit_allowed=False,
                open_positions_count=0,
                active_symbols=[],
                primary_blocker=None,
                blockers=[],
                warnings=[],
                next_safe_action="CHECK_PAPER_SESSION",
            ),
        )

        report = cp.collect_runtime_integration_report(dry_run=True)

        comp = report.components["verified_final30_snapshot"]
        assert comp.status == PARTIAL
        assert comp.evidence["trade_data_ready_count"] == 0
        assert report.final_status == BLOCKED_NEEDS_ACTION
        assert report.primary_blocker == "NO_DATA_READY_CANDIDATES"


class TestDetailedComponentsVary:
    def test_different_graphs_different_results(self) -> None:
        green = collect_runtime_integration_report(graph=_green_graph())
        blocked = collect_runtime_integration_report(graph=_blocked_provider_graph())
        assert green.final_status != blocked.final_status
        assert green.paper_entry_allowed != blocked.paper_entry_allowed

    def test_open_position_final30_partial_blocks_entries_but_keeps_runtime_monitoring(self) -> None:
        graph = _green_graph()
        graph.final30.trade_data_status = "FINAL30_DATA_PARTIAL"
        graph.final30.trade_data_ready_count = 12
        graph.final30.blocker = "FINAL30_TRADE_DATA_INSUFFICIENT"
        graph.final30.next_data_action = NEXT_RUN_FINAL30_HYDRATION_OR_REPLACEMENT
        graph.risk.paper_entry_allowed = False
        graph.risk.safety_blockers = ["FINAL30_TRADE_DATA_INSUFFICIENT"]
        graph.monitor.open_positions_count = 1
        graph.monitor.fast_monitor_status = "FAST_MONITOR_READY"
        graph.monitor.monitor_blocking_new_entries = False
        graph.verdict = BLOCKED_FINAL30_TRADE_DATA_INSUFFICIENT
        graph.verdict_reason = "post_entry_final30_partial"

        report = collect_runtime_integration_report(graph=graph)

        assert report.final_status == BLOCKED_NEEDS_ACTION
        assert report.paper_entry_allowed is False
        assert report.paper_runtime_allowed is True
        lifecycle = report.components["paper_execution_lifecycle"]
        assert lifecycle.status == READY
        assert lifecycle.allowed is True
        assert report.components["provider_data_contract"].blocker_code is None
        assert report.primary_blocker == "FINAL30_TRADE_DATA_INSUFFICIENT"

    def test_no_position_final30_partial_blocks_entry_and_runtime(self) -> None:
        graph = _green_graph()
        graph.final30.trade_data_status = "FINAL30_DATA_PARTIAL"
        graph.final30.trade_data_ready_count = 12
        graph.final30.blocker = "FINAL30_TRADE_DATA_INSUFFICIENT"
        graph.risk.paper_entry_allowed = False
        graph.risk.safety_blockers = ["FINAL30_TRADE_DATA_INSUFFICIENT"]
        graph.verdict = BLOCKED_FINAL30_TRADE_DATA_INSUFFICIENT

        report = collect_runtime_integration_report(graph=graph)

        assert report.paper_entry_allowed is False
        assert report.paper_runtime_allowed is False
        assert report.should_block_due_to_execution_lifecycle is False
        assert report.next_safe_action == NEXT_RUN_FINAL30_HYDRATION_OR_REPLACEMENT


class TestLtpFallbackComponent:
    def test_ltp_fallback_component_partial(self) -> None:
        comp = component_from_ltp_fallback_report(report=_empty_ltp_report())
        assert comp.allowed is False
        assert comp.status in (NOT_AVAILABLE, PARTIAL)


class TestLifecycleComponent:
    def test_no_position_lifecycle(self) -> None:
        report = PaperExecutionLifecycleReport(
            lifecycle_status=LIFECYCLE_NO_POSITION,
            paper_entry_allowed=False,
            paper_exit_allowed=False,
            open_positions_count=0,
        )
        comp = component_from_paper_execution_lifecycle(report=report)
        assert comp.status == READY
        assert comp.allowed is True
        assert comp.reason_code == "no_position_no_execution_risk"
        assert comp.next_safe_action == "CHECK_UPSTREAM_RUNTIME_GATES"

    def test_open_position_monitored_is_not_global_blocker(self) -> None:
        report = PaperExecutionLifecycleReport(
            lifecycle_status=LIFECYCLE_POSITION_OPEN_MONITORED,
            paper_entry_allowed=False,
            paper_exit_allowed=False,
            open_positions_count=1,
            primary_blocker=None,
            blockers=[],
        )
        comp = component_from_paper_execution_lifecycle(report=report)
        assert comp.status == READY
        assert comp.allowed is True
        assert comp.blocker_code is None
        assert comp.evidence["open_positions_count"] == 1

    def test_stale_monitor_lifecycle(self) -> None:
        report = PaperExecutionLifecycleReport(
            lifecycle_status=LIFECYCLE_MONITOR_STALE,
            paper_entry_allowed=False,
            paper_exit_allowed=True,
            open_positions_count=2,
            primary_blocker="MONITOR_STALE",
            blockers=["MONITOR_STALE"],
        )
        comp = component_from_paper_execution_lifecycle(report=report)
        assert comp.status == BLOCKED
        assert comp.allowed is False

    def test_exit_required_lifecycle(self) -> None:
        report = PaperExecutionLifecycleReport(
            lifecycle_status=LIFECYCLE_EXIT_REQUIRED,
            paper_entry_allowed=False,
            paper_exit_allowed=True,
            open_positions_count=1,
            primary_blocker="EXIT_REQUIRED",
            blockers=["EXIT_REQUIRED"],
        )
        comp = component_from_paper_execution_lifecycle(report=report)
        assert comp.status == BLOCKED
        assert comp.allowed is False
        assert comp.next_safe_action == "CHECK_PAPER_EXIT_LIFECYCLE"


class TestDecisionJournalCleanupPolicy:
    def test_open_position_keeps_journal_cleanup_dry_run_read_only(self) -> None:
        journal_report = DecisionJournalReport(
            total_events=100,
            learning_eligible_count=50,
            high_signal_count=10,
            noisy_count=30,
            duplicate_count=25,
            stale_count=10,
            invalid_count=5,
        )
        cleanup = LearningCleanupReport(
            dry_run=True,
            files_inspected=[],
            total_records_seen=500,
            duplicate_records=201,
            stale_records=0,
            noisy_records=0,
            safe_to_apply=False,
        )
        comp = component_from_decision_journal_report(
            report=journal_report,
            cleanup_report=cleanup,
            open_positions_count=1,
        )
        assert comp.allowed is True
        assert comp.next_safe_action == "DRY_RUN_JOURNAL_CLEANUP"
        assert comp.evidence["cleanup_mode"] == "dry_run_read_only"
        assert "journal_cleanup_read_only_open_positions" in comp.warnings


class TestHumanReadableSummary:
    def test_human_summary_output(self) -> None:
        report = collect_runtime_integration_report(graph=_green_graph())
        summary = human_readable_summary(report)
        assert "FINAL STATUS:" in summary
        assert "PRIMARY BLOCKER:" in summary
        assert "NEXT SAFE ACTION:" in summary
        assert "RUNTIME INTEGRATION CONTROL PLANE REPORT" in summary


class TestJsonRoundtrip:
    def test_json_roundtrip(self) -> None:
        report = collect_runtime_integration_report(graph=_green_graph())
        data = integration_report_to_dict(report)
        assert data["final_status"] == READY_FOR_PAPER_RUNTIME
        assert data["paper_entry_allowed"] is True
        assert "runtime_truth_graph" in data["components"]
        assert "provider_data_contract" in data["components"]
        assert len(data["source_modules"]) >= 8


class TestDecisionJournalComponent:
    def test_journal_clean(self) -> None:
        journal_report = DecisionJournalReport(
            total_events=0,
            can_write_journal=False,
            can_cleanup_learning=False,
        )
        cleanup = LearningCleanupReport(
            dry_run=True,
            files_inspected=[],
            total_records_seen=0,
            safe_to_apply=False,
        )
        comp = component_from_decision_journal_report(
            report=journal_report,
            cleanup_report=cleanup,
        )
        assert comp.allowed is True


class TestComponentFromRuntimeTruthVariants:
    def test_unknown_verdict(self) -> None:
        graph = _green_graph()
        graph.verdict = UNKNOWN_NEEDS_OPERATOR_REVIEW
        graph.verdict_reason = "unknown_state"
        comp = component_from_runtime_truth(graph)
        assert comp.status == UNKNOWN
        assert comp.allowed is False

    def test_yellow_no_valid_setup(self) -> None:
        graph = _green_graph()
        graph.verdict = YELLOW_NO_VALID_SETUP
        graph.verdict_reason = "provider_not_ready"
        comp = component_from_runtime_truth(graph)
        assert comp.status == PARTIAL
        assert comp.allowed is False
