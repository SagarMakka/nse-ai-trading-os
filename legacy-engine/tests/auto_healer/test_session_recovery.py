from app.auto_healer_v2.io import write_state
from app.auto_healer_v2.recovery_orchestrator import AutoHealerOrchestrator
from app.auto_healer_v2.session_recovery import HealCanonicalSessionMissing, HealSessionCycleStuck
from app.auto_healer_v2.severity import HealingMode


def test_no_session_start_in_repair_only_mode(context_factory, tmp_path, healer_config_safe):
    healer_config_safe.operator_mode = "repair-only"
    path = tmp_path / "session.json"
    write_state(path, {"canonical_session_active": False, "market_open_trading_intended": True})
    assert HealCanonicalSessionMissing(5).preconditions_met(context_factory(config=healer_config_safe, state_files={"session": path}))[0] is False


def test_proposes_approval_command_in_repair_only_mode(healer_config_safe):
    healer_config_safe.operator_mode = "repair-only"
    report = AutoHealerOrchestrator(healer_config_safe).run_heal_cycle(
        HealingMode.SAFE_AUTONOMOUS,
            telemetry={"current_blockers": ["CANONICAL_PAPER_SESSION_INACTIVE"], "market_open_trading_intended": True, "safety": {"trading_mode": "PAPER", "live_order_enabled": False, "allow_live_trading": False}},
        plan_only=False,
    )
    assert any(row.status == "AWAITING_APPROVAL" for row in report.actions_executed)
    assert any((row.approval_command or "").startswith("nse-auto-healer --approve-action") for row in report.actions_executed)


def test_stuck_cycle_with_open_positions_and_no_fast_monitor_is_blocked(context_factory, tmp_path):
    path = tmp_path / "session.json"
    write_state(path, {"cycle_heartbeat_age": 120, "acceptable_heartbeat_threshold": 60, "open_position_count": 1, "fast_monitor_alive": False})
    assert HealSessionCycleStuck(5).preconditions_met(context_factory(state_files={"session": path}))[0] is False
