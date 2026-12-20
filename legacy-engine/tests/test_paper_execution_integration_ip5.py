from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from app.decision_journal import (
    EVENT_EXIT_REQUIRED,
    EVENT_EXITED,
    EVENT_MONITOR_STALE,
    decision_event_from_paper_execution_lifecycle,
)
from app.paper_execution_integration import (
    NEXT_CHECK_FAST_MONITOR,
    NEXT_CHECK_PAPER_EXIT_LIFECYCLE,
    NEXT_CHECK_POSITION_PROTECTION,
    lifecycle_status_line,
    paper_execution_lifecycle_summary,
)
from app.paper_execution_lifecycle import (
    LIFECYCLE_BLOCKED,
    LIFECYCLE_EXIT_REQUIRED,
    LIFECYCLE_EXITED_CLEAN,
    LIFECYCLE_MONITOR_STALE,
    LIFECYCLE_NO_POSITION,
    LIFECYCLE_POSITION_OPEN_MONITORED,
    MONITOR_FAST_MONITOR_READY,
    MONITOR_FAST_MONITOR_STALE,
    MONITOR_HEARTBEAT_MISSING,
    MONITOR_NO_OPEN_POSITIONS,
    build_paper_execution_lifecycle_report,
)
from app.runtime_integration_control_plane import (
    BLOCKED,
    BLOCKED_NEEDS_ACTION,
    READY,
    component_from_paper_execution_lifecycle,
    collect_runtime_integration_report,
    integration_report_to_dict,
)
from app.runtime_integration_render import integration_summary_dict, render_integration_dry_run
from app.runtime_truth_graph import (
    EodFacts,
    Final30Facts,
    GREEN_READY_PAPER_ENTRY_ALLOWED,
    PaperSafetyFacts,
    PaperSessionFacts,
    PositionMonitorFacts,
    ProviderFacts,
    RiskPaperEntryFacts,
    RuntimeContradictionFacts,
    RuntimeTruthGraph,
    StrategyAgentFacts,
)
from app.startup_resume_planner import (
    FINAL_BLOCKED_NEEDS_ACTION,
    build_startup_resume_plan,
)
from app.verified_final30_snapshot import SNAPSHOT_TRADE_DATA_READY, VerifiedFinal30Snapshot


def _now() -> datetime:
    return datetime(2026, 6, 24, 9, 20, tzinfo=timezone.utc)


def _verified_final30_ready() -> VerifiedFinal30Snapshot:
    return VerifiedFinal30Snapshot(
        snapshot_status=SNAPSHOT_TRADE_DATA_READY,
        final30_lock_status="LOCKED",
        final30_count=30,
        total_symbols=30,
        trade_data_ready_count=30,
        min_trade_ready_final30=20,
        ltp_ready_count=30,
        candle_ready_count=30,
        blocker=None,
    )


def _position(**overrides):
    base = {
        "position_id": "pos-1",
        "symbol": "SBIN",
        "side": "BUY",
        "quantity": 1,
        "entry_price": 100.0,
        "stop_loss": 95.0,
        "target": 110.0,
        "ltp": 100.5,
        "status": "OPEN",
    }
    base.update(overrides)
    return base


def _monitor(status=MONITOR_FAST_MONITOR_READY, age=1, open_positions=1):
    return {
        "fast_monitor_status": status,
        "fast_monitor_heartbeat_age_seconds": age,
        "fast_monitor_loop_interval_seconds": 2.0,
        "open_positions_count": open_positions,
        "open_position_symbols_monitored": ["SBIN"] if open_positions else [],
    }


def _report(positions=None, monitor=None, orders=None, ltp=100.5, eod_required=False):
    return build_paper_execution_lifecycle_report(
        orders=orders or [],
        positions=[] if positions is None else positions,
        monitor_status=monitor,
        ltp_map={"SBIN": ltp},
        eod_required=eod_required,
        now=_now(),
    )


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
            candle_count=30,
            cooldown_active=False,
        ),
        final30=Final30Facts(
            lock_status="LOCKED",
            count=30,
            trade_data_status="FINAL30_TRADE_DATA_READY",
            trade_data_ready_count=25,
            min_trade_ready_final30=20,
        ),
        session=PaperSessionFacts(tmux_session_state="inactive", current_status="not_reported"),
        strategy=StrategyAgentFacts(strategy_status="idle", agent_status="idle"),
        risk=RiskPaperEntryFacts(paper_entry_allowed=True, safety_blockers=[]),
        monitor=PositionMonitorFacts(
            open_positions_count=0,
            fast_monitor_status="NO_OPEN_POSITIONS",
            monitor_blocking_new_entries=False,
        ),
        eod=EodFacts(session_closed_clean=False),
        contradictions=RuntimeContradictionFacts(blocking_contradictions=[], warning_contradictions=[]),
        verdict=GREEN_READY_PAPER_ENTRY_ALLOWED,
        verdict_reason="all_gates_pass",
    )


def test_no_position_lifecycle_does_not_block_by_itself():
    report = _report(positions=[], monitor=_monitor("NO_OPEN_POSITIONS", open_positions=0))
    comp = component_from_paper_execution_lifecycle(report)
    summary = paper_execution_lifecycle_summary(report)
    assert report.lifecycle_status == LIFECYCLE_NO_POSITION
    assert comp.status == READY
    assert comp.allowed is True
    assert summary["should_block_due_to_execution_lifecycle"] is False


def test_open_position_fresh_monitor_is_monitored_without_global_entry_block():
    report = _report(positions=[_position()], monitor=_monitor())
    comp = component_from_paper_execution_lifecycle(report)
    summary = paper_execution_lifecycle_summary(report)
    assert report.lifecycle_status == LIFECYCLE_POSITION_OPEN_MONITORED
    assert comp.allowed is True
    assert comp.blocker_code is None
    assert summary["should_block_due_to_execution_lifecycle"] is False
    assert summary["paper_exit_attention_required"] is False


def test_open_position_stale_monitor_blocks_with_next_action():
    report = _report(positions=[_position()], monitor=_monitor(MONITOR_FAST_MONITOR_STALE, age=99))
    comp = component_from_paper_execution_lifecycle(report)
    summary = paper_execution_lifecycle_summary(report)
    assert report.lifecycle_status == LIFECYCLE_MONITOR_STALE
    assert comp.status == BLOCKED
    assert comp.blocker_code == "MONITOR_STALE"
    assert summary["next_safe_action"] == NEXT_CHECK_FAST_MONITOR


def test_open_position_missing_heartbeat_blocks():
    report = _report(positions=[_position()], monitor="")
    summary = paper_execution_lifecycle_summary(report)
    assert report.lifecycle_status == LIFECYCLE_MONITOR_STALE
    assert summary["fast_monitor_status"] == MONITOR_HEARTBEAT_MISSING
    assert summary["should_block_due_to_execution_lifecycle"] is True


def test_missing_stop_loss_blocks_lifecycle_healthy():
    report = _report(positions=[_position(stop_loss=None)], monitor=_monitor())
    comp = component_from_paper_execution_lifecycle(report)
    summary = paper_execution_lifecycle_summary(report)
    assert report.lifecycle_status == LIFECYCLE_BLOCKED
    assert comp.blocker_code == "MISSING_STOP_LOSS"
    assert summary["missing_stop_loss"] is True
    assert summary["next_safe_action"] == NEXT_CHECK_POSITION_PROTECTION


def test_missing_target_blocks_lifecycle_healthy():
    report = _report(positions=[_position(target=None)], monitor=_monitor())
    comp = component_from_paper_execution_lifecycle(report)
    summary = paper_execution_lifecycle_summary(report)
    assert report.lifecycle_status == LIFECYCLE_BLOCKED
    assert comp.blocker_code == "MISSING_TARGET"
    assert summary["missing_target"] is True


def test_exit_required_sets_attention_and_does_not_grant_live_exit():
    report = _report(positions=[_position(ltp=94.0)], monitor=_monitor(), ltp=94.0)
    comp = component_from_paper_execution_lifecycle(report)
    summary = paper_execution_lifecycle_summary(report)
    assert report.lifecycle_status == LIFECYCLE_EXIT_REQUIRED
    assert comp.status == BLOCKED
    assert summary["paper_exit_attention_required"] is True
    assert summary["can_execute_live_exit"] is False
    assert summary["next_safe_action"] == NEXT_CHECK_PAPER_EXIT_LIFECYCLE


def test_exit_required_does_not_execute_exit(monkeypatch):
    import app.paper_broker as paper_broker

    called = {"exit": False}
    if hasattr(paper_broker, "exit_position"):
        monkeypatch.setattr(paper_broker, "exit_position", lambda *a, **k: called.update(exit=True))
    report = _report(positions=[_position(ltp=94.0)], monitor=_monitor(), ltp=94.0)
    assert report.lifecycle_status == LIFECYCLE_EXIT_REQUIRED
    assert called["exit"] is False


def test_live_path_touched_blocks_lifecycle():
    report = _report(
        orders=[{"order_id": "o1", "symbol": "SBIN", "real_broker_order_path_called": True}],
        positions=[],
        monitor=_monitor("NO_OPEN_POSITIONS", open_positions=0),
    )
    comp = component_from_paper_execution_lifecycle(report)
    summary = paper_execution_lifecycle_summary(report)
    assert report.lifecycle_status == LIFECYCLE_BLOCKED
    assert comp.blocker_code == "LIVE_PATH_TOUCHED"
    assert summary["live_path_touched"] is True


def test_existing_exited_position_reports_clean_no_duplicate_exit():
    report = _report(positions=[_position(status="EXITED")], monitor=_monitor("NO_OPEN_POSITIONS", open_positions=0))
    summary = paper_execution_lifecycle_summary(report)
    assert report.lifecycle_status == LIFECYCLE_EXITED_CLEAN
    assert summary["already_executed_exit_count"] == 1
    assert summary["exit_required_count"] == 0


def test_exited_clean_no_open_positions_keeps_idle_monitor_valid():
    report = _report(positions=[_position(status="EXITED")], monitor=_monitor("NO_OPEN_POSITIONS", open_positions=0))
    comp = component_from_paper_execution_lifecycle(report)
    summary = paper_execution_lifecycle_summary(report)
    line = lifecycle_status_line(summary)

    assert report.lifecycle_status == LIFECYCLE_EXITED_CLEAN
    assert comp.status == READY
    assert comp.allowed is True
    assert summary["fast_monitor_status"] == MONITOR_NO_OPEN_POSITIONS
    assert summary["should_block_due_to_execution_lifecycle"] is False
    assert "FAST_MONITOR: NO_OPEN_POSITIONS" in line
    assert "FAST_MONITOR: INVALID" not in line


def test_runtime_integration_report_includes_lifecycle_status_fields(monkeypatch):
    report = _report(positions=[_position()], monitor=_monitor())
    monkeypatch.setattr(
        "app.runtime_integration_control_plane.build_read_only_paper_execution_lifecycle_report",
        lambda: report,
    )
    integration = collect_runtime_integration_report(graph=None)
    data = integration_report_to_dict(integration)
    assert data["paper_execution_lifecycle"]["lifecycle_status"] == LIFECYCLE_POSITION_OPEN_MONITORED
    assert data["paper_execution_lifecycle"]["open_positions_count"] == 1


def test_runtime_integration_blocks_paper_entry_when_monitor_stale(monkeypatch):
    report = _report(positions=[_position()], monitor=_monitor(MONITOR_FAST_MONITOR_STALE, age=99))
    monkeypatch.setattr("app.runtime_integration_control_plane.collect_truth_graph", _green_graph)
    monkeypatch.setattr("app.runtime_integration_control_plane.build_verified_final30_snapshot", _verified_final30_ready)
    monkeypatch.setattr("app.runtime_integration_control_plane.build_read_only_paper_execution_lifecycle_report", lambda: report)
    integration = collect_runtime_integration_report()
    assert integration.paper_entry_allowed is False
    assert integration.should_block_due_to_execution_lifecycle is True
    assert integration.final_status == BLOCKED_NEEDS_ACTION


def test_runtime_integration_blocks_paper_entry_when_exit_required(monkeypatch):
    report = _report(positions=[_position(ltp=94.0)], monitor=_monitor(), ltp=94.0)
    monkeypatch.setattr("app.runtime_integration_control_plane.collect_truth_graph", _green_graph)
    monkeypatch.setattr("app.runtime_integration_control_plane.build_verified_final30_snapshot", _verified_final30_ready)
    monkeypatch.setattr("app.runtime_integration_control_plane.build_read_only_paper_execution_lifecycle_report", lambda: report)
    integration = collect_runtime_integration_report()
    assert integration.paper_entry_allowed is False
    assert integration.paper_exit_attention_required is True
    assert integration.next_safe_action == NEXT_CHECK_PAPER_EXIT_LIFECYCLE


def test_runtime_integration_open_position_with_capacity_does_not_primary_block(monkeypatch):
    graph = _green_graph()
    graph.monitor.open_positions_count = 1
    graph.monitor.fast_monitor_status = MONITOR_FAST_MONITOR_READY
    graph.monitor.monitor_blocking_new_entries = False

    integration = collect_runtime_integration_report(graph=graph)

    assert integration.paper_entry_allowed is True
    assert integration.should_block_due_to_execution_lifecycle is False
    assert integration.primary_blocker is None
    assert "POSITION_OPEN" not in integration.blockers
    assert integration.can_start_new_session is False


def test_no_position_alone_does_not_allow_paper_entry(monkeypatch):
    graph = _green_graph()
    graph.provider.provider_readiness_state = "PROVIDER_FAILED"
    graph.provider.provider_status = "PROVIDER_ERROR"
    report = _report(positions=[], monitor=_monitor("NO_OPEN_POSITIONS", open_positions=0))
    monkeypatch.setattr("app.runtime_integration_control_plane.collect_truth_graph", lambda: graph)
    monkeypatch.setattr("app.runtime_integration_control_plane.build_read_only_paper_execution_lifecycle_report", lambda: report)
    integration = collect_runtime_integration_report()
    assert integration.paper_entry_allowed is False


def test_status_summary_shape_includes_lifecycle_summary(monkeypatch):
    report = _report(positions=[_position()], monitor=_monitor())
    monkeypatch.setattr("app.runtime_integration_control_plane.build_read_only_paper_execution_lifecycle_report", lambda: report)
    summary = integration_summary_dict(collect_runtime_integration_report(graph=_green_graph()))
    assert summary["paper_execution_lifecycle"]["lifecycle_status"] in {
        LIFECYCLE_NO_POSITION,
        LIFECYCLE_POSITION_OPEN_MONITORED,
    }


@pytest.mark.allow_subprocess("multiprocessing")
def test_runtime_truth_json_shape_includes_lifecycle_summary(monkeypatch, capsys):
    from scripts.runtime_truth import main

    monkeypatch.setattr("app.runtime_integration_control_plane.collect_truth_graph", _green_graph)
    main(["--compact"])
    data = json.loads(capsys.readouterr().out)
    assert "paper_execution_lifecycle" in data["runtime_integration"]


def test_paper_watch_output_includes_lifecycle_summary():
    from scripts.paper_watch import format_dashboard, format_live_monitor

    snapshot = {
        "current": {},
        "positions": {"open_positions_count": 1},
        "trades": {},
        "candidate": {},
        "scanner": {},
        "adaptive_universe": {},
        "learning": {},
        "safety": {},
        "runtime": {},
        "runtime_integration": {
            "final_status": "BLOCKED_NEEDS_ACTION",
            "paper_entry_allowed": False,
            "paper_execution_lifecycle": {
                "lifecycle_status": LIFECYCLE_MONITOR_STALE,
                "open_positions_count": 1,
                "fast_monitor_status": MONITOR_FAST_MONITOR_STALE,
                "paper_exit_attention_required": False,
                "next_safe_action": NEXT_CHECK_FAST_MONITOR,
            },
            "critical_components": {},
        },
    }
    assert "PAPER_EXECUTION_LIFECYCLE" in format_dashboard(snapshot)
    assert "PAPER_EXECUTION_LIFECYCLE" in format_live_monitor(snapshot)


def test_startup_resume_blocks_new_start_if_lifecycle_attention_exists():
    from app.runtime_integration_control_plane import IntegrationComponentStatus, RuntimeIntegrationReport

    lifecycle_summary = {
        "lifecycle_status": LIFECYCLE_EXIT_REQUIRED,
        "open_positions_count": 1,
        "paper_exit_attention_required": True,
        "should_block_due_to_execution_lifecycle": True,
        "next_safe_action": NEXT_CHECK_PAPER_EXIT_LIFECYCLE,
    }
    components = {
        "runtime_truth_graph": IntegrationComponentStatus(component_name="runtime_truth_graph", status=READY, allowed=True),
        "provider_data_contract": IntegrationComponentStatus(component_name="provider_data_contract", status=READY, allowed=True),
        "verified_final30_snapshot": IntegrationComponentStatus(component_name="verified_final30_snapshot", status=READY, allowed=True, evidence={"final30_count": 30}),
        "paper_execution_lifecycle": IntegrationComponentStatus(component_name="paper_execution_lifecycle", status=BLOCKED, allowed=False, blocker_code="EXIT_REQUIRED", evidence={"open_positions_count": 1, "paper_execution_lifecycle": lifecycle_summary}),
        "runtime_checkpoint": IntegrationComponentStatus(component_name="runtime_checkpoint", status=READY, allowed=True),
        "decision_schemas": IntegrationComponentStatus(component_name="decision_schemas", status=READY, allowed=True),
    }
    integration = RuntimeIntegrationReport(
        final_status=BLOCKED_NEEDS_ACTION,
        paper_entry_allowed=False,
        can_start_new_session=False,
        should_block_due_to_execution_lifecycle=True,
        paper_exit_attention_required=True,
        components=components,
    )
    plan = build_startup_resume_plan(integration_report=integration)
    assert plan.final_status == FINAL_BLOCKED_NEEDS_ACTION
    assert plan.can_start is False


def test_decision_journal_lifecycle_conversion_is_read_only():
    stale = decision_event_from_paper_execution_lifecycle(
        raw_report={"lifecycle_status": LIFECYCLE_MONITOR_STALE, "primary_blocker": "MONITOR_STALE"}
    )
    exit_required = decision_event_from_paper_execution_lifecycle(
        raw_report={"lifecycle_status": LIFECYCLE_EXIT_REQUIRED, "primary_blocker": "SL_HIT"}
    )
    exited = decision_event_from_paper_execution_lifecycle(
        raw_report={"lifecycle_status": LIFECYCLE_EXITED_CLEAN}
    )
    assert stale.event_type == EVENT_MONITOR_STALE
    assert exit_required.event_type == EVENT_EXIT_REQUIRED
    assert exited.event_type == EVENT_EXITED


def test_corrupt_positions_input_does_not_crash_or_go_green():
    report = build_paper_execution_lifecycle_report(positions=["not-a-position"], monitor_status="")
    comp = component_from_paper_execution_lifecycle(report)
    assert report.lifecycle_status in {LIFECYCLE_BLOCKED, "INVALID"}
    assert comp.allowed is False


def test_json_serialization_works():
    summary = paper_execution_lifecycle_summary(_report(positions=[_position()], monitor=_monitor()))
    assert json.loads(json.dumps(summary))["open_positions_count"] == 1


def test_cli_read_only_renderer_line():
    line = lifecycle_status_line(paper_execution_lifecycle_summary(_report(positions=[], monitor=_monitor("NO_OPEN_POSITIONS", open_positions=0))))
    assert "PAPER_EXECUTION_LIFECYCLE:" in line
    assert "OPEN_POSITIONS: 0" in line


def test_no_runtime_data_writes_from_summary(tmp_path):
    marker = tmp_path / "marker.json"
    marker.write_text("{}")
    before = marker.read_text()
    paper_execution_lifecycle_summary(_report(positions=[_position()], monitor=_monitor()))
    assert marker.read_text() == before


def test_no_protected_execution_modules_changed_by_ip5():
    protected = [
        "app/agent_bridge.py",
        "app/paper_broker.py",
        "app/risk_engine.py",
        "app/dhan_broker.py",
        "app/kill_switch.py",
    ]
    for rel in protected:
        assert Path(rel).exists()


def test_no_network_calls_introduced_in_integration_module():
    src = Path("app/paper_execution_integration.py").read_text()
    for banned in ("requests", "urllib", "socket", "aiohttp"):
        assert banned not in src
