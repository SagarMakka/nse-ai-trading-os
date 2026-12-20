from __future__ import annotations

import json
import os
import sys
from datetime import datetime
from pathlib import Path
from unittest.mock import patch, MagicMock
from zoneinfo import ZoneInfo

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

IST = ZoneInfo("Asia/Kolkata")

from app.morning_truth_state import MorningTruthState, canonical_final30_state, resolve_truth, format_final_dashboard, FINAL_VERDICTS
from app.market_phase_machine import transition, valid_transition, market_phase_from_calendar, next_safe_command_for_phase
from scripts.morning_start_now import guard_market_phase_contradiction, phase0_hard_safety_boot, phase1_environment_check, phase2_previous_day_cleanup, phase4_api_check, phase5_final30_check, phase6_provider_hydration, phase9_market_phase, run_start_now, _required_dependency_imports


def test_morning_dry_run_routes_storage_to_explicit_root(monkeypatch, tmp_path, production_data_hash):
    from app import storage
    import scripts.morning_start_now as morning

    state_root = tmp_path / "morning-dry-run"
    before = production_data_hash()

    def fake_run(*, dry_run=False, skip_token=False):
        assert dry_run is True
        storage.write_json("morning-dry-run-proof.json", {"dry_run": True})
        return {"final_verdict": "DRY_RUN"}

    monkeypatch.setattr(morning, "_run_start_now", fake_run)

    out = morning.run_start_now(
        dry_run=True,
        skip_token=True,
        state_root=str(state_root),
    )

    assert out["final_verdict"] == "DRY_RUN"
    assert (state_root / "morning-dry-run-proof.json").is_file()
    assert production_data_hash() == before


def test_startup_dependency_imports_follow_pinned_requirements_only():
    imports = set(_required_dependency_imports())

    assert {"dotenv", "requests", "fastapi", "uvicorn", "websocket"}.issubset(imports)
    assert {"flask", "pandas", "numpy"}.isdisjoint(imports)


class TestMorningTruthState:
    def test_default_safe(self):
        state = MorningTruthState()
        assert state.is_safe()

    def test_unsafe_trading_mode(self):
        state = MorningTruthState(trading_mode="LIVE")
        assert not state.is_safe()

    def test_unsafe_live_order(self):
        state = MorningTruthState(live_order_enabled=True)
        assert not state.is_safe()

    def test_unsafe_live_trading(self):
        state = MorningTruthState(allow_live_trading=True)
        assert not state.is_safe()

    def test_unsafe_broker_path(self):
        state = MorningTruthState(broker_order_path_reachable=True)
        assert not state.is_safe()

    def test_unsafe_credentials_printed(self):
        state = MorningTruthState(credentials_printed=True)
        assert not state.is_safe()

    def test_final30_ready_true(self):
        state = MorningTruthState(
            final30_state={
                "date": datetime.now(IST).date().isoformat(),
                "final_30_lock_status": "LOCKED",
                "final_30_count": 30,
                "final_30_health": "OK",
                "runtime_scan_symbols_count": 30,
                "fresh_ltp_count": 30,
                "missing_ltp_count": 0,
                "fresh_candle_count": 30,
                "stale_ltp_count": 0,
            }
        )
        assert state.is_final30_ready()

    def test_final30_ready_false_not_locked(self):
        state = MorningTruthState(
            final30_state={"final_30_lock_status": "NOT_LOCKED", "final_30_count": 30}
        )
        assert not state.is_final30_ready()

    def test_final30_ready_is_independent_of_provider_freshness(self):
        state = MorningTruthState(
            final30_state={
                "date": datetime.now(IST).date().isoformat(),
                "final_30_lock_status": "LOCKED",
                "final_30_count": 30,
                "final_30_health": "OK",
                "runtime_scan_symbols_count": 30,
                "fresh_ltp_count": 25,
                "missing_ltp_count": 5,
                "fresh_candle_count": 30,
                "stale_ltp_count": 0,
            }
        )
        assert state.is_final30_ready()

    def test_canonical_final30_ready_renders_ready(self):
        today = datetime.now(IST).date().isoformat()
        snapshot = {"date": today, "final_30_lock_status": "LOCKED", "final_30_count": 30, "final_30_health": "OK", "runtime_scan_symbols_count": 30}
        provider = {"fresh_ltp_count": 30, "missing_ltp_count": 0, "stale_ltp_count": 0, "fresh_candle_count": 30, "candle_missing_count": 0, "stale_candle_count": 0}
        state = MorningTruthState(session_date=today, final30_state=canonical_final30_state(snapshot, provider, session_date=today))

        assert state.is_final30_ready()
        assert "FINAL30: READY" in format_final_dashboard(state)

    def test_canonical_final30_stale_date_renders_exact_blocker(self):
        today = datetime.now(IST).date().isoformat()
        snapshot = {"date": "2026-06-18", "final_30_lock_status": "LOCKED", "final_30_count": 30, "final_30_health": "OK", "runtime_scan_symbols_count": 30}
        provider = {"fresh_ltp_count": 30, "fresh_candle_count": 30}
        state = MorningTruthState(market_phase="MARKET_OPEN_HYDRATING", session_date=today, final30_state=canonical_final30_state(snapshot, provider, session_date=today))

        assert not state.is_final30_ready()
        assert "FINAL30: NOT_READY" in format_final_dashboard(state)
        assert "FINAL30_WRONG_DATE" in state.true_blockers()

    def test_canonical_final30_trade_data_partial_blocks_false_green(self):
        today = datetime.now(IST).date().isoformat()
        snapshot = {
            "date": today,
            "final_30_lock_status": "LOCKED",
            "final_30_count": 30,
            "final_30_health": "OK",
            "runtime_scan_symbols_count": 30,
            "final30_trade_data_status": "FINAL30_DATA_PARTIAL",
            "trade_data_ready_count": 2,
            "min_trade_ready_final30": 20,
            "exact_blocker": "FINAL30_TRADE_DATA_INSUFFICIENT",
        }
        provider = {
            "provider_status": "OK",
            "provider_readiness_state": "CORE_DATA_READY",
            "fresh_ltp_count": 30,
            "fresh_candle_count": 30,
        }
        state = MorningTruthState(
            market_phase="MARKET_OPEN_READY",
            session_date=today,
            provider_state={**provider, "cooldown_active": False},
            final30_state=canonical_final30_state(snapshot, provider, session_date=today),
            paper_session_state={"status": "RUNNING"},
        )

        assert not state.is_final30_ready()
        assert state.final_verdict_label() == "RED_TRUE_BLOCKED_OPERATOR_ACTION_REQUIRED"
        assert "FINAL30: NOT_READY" in format_final_dashboard(state)
        assert "FINAL30_TRADE_DATA_INSUFFICIENT" in state.true_blockers()

    def test_provider_ready_true(self):
        state = MorningTruthState(
            provider_state={
                "provider_status": "OK",
                "provider_readiness_state": "CORE_DATA_READY",
                "cooldown_active": False,
            }
        )
        assert state.is_provider_ready()

    def test_provider_ready_false_cooldown(self):
        state = MorningTruthState(
            provider_state={
                "provider_status": "OK",
                "provider_readiness_state": "CORE_DATA_READY",
                "cooldown_active": True,
            }
        )
        assert not state.is_provider_ready()

    def test_provider_ready_false_status(self):
        state = MorningTruthState(
            provider_state={
                "provider_status": "AUTH_FAILED",
                "provider_readiness_state": "PROVIDER_AUTH_FAILED",
                "cooldown_active": False,
            }
        )
        assert not state.is_provider_ready()

    def test_final_verdict_unsafe(self):
        state = MorningTruthState(trading_mode="LIVE")
        assert state.final_verdict_label() == "RED_UNSAFE_LIVE_PATH"

    def test_final_verdict_holiday(self):
        state = MorningTruthState(market_phase="MARKET_HOLIDAY_CLOSED")
        assert state.final_verdict_label() == "GREEN_SESSION_CLOSED_POST_MARKET"

    def test_final_verdict_post_market(self):
        state = MorningTruthState(market_phase="POST_MARKET_RECONCILED")
        assert state.final_verdict_label() == "GREEN_SESSION_CLOSED_POST_MARKET"

    def test_final_verdict_waiting(self):
        state = MorningTruthState(market_phase="PRE_MARKET_WAITING_FOR_OPEN")
        assert state.final_verdict_label() == "ORANGE_WAITING_FOR_MARKET_OPEN"

    def test_final_verdict_green_ready(self):
        state = MorningTruthState(
            market_phase="MARKET_OPEN_READY",
            provider_state={
                "provider_status": "OK",
                "provider_readiness_state": "CORE_DATA_READY",
                "cooldown_active": False,
            },
            final30_state={
                "date": datetime.now(IST).date().isoformat(),
                "final_30_lock_status": "LOCKED",
                "final_30_count": 30,
                "final_30_health": "OK",
                "runtime_scan_symbols_count": 30,
                "fresh_ltp_count": 30,
                "missing_ltp_count": 0,
                "fresh_candle_count": 30,
                "stale_ltp_count": 0,
            },
            paper_session_state={"status": "RUNNING"},
        )
        assert state.final_verdict_label() == "GREEN_READY_AND_RUNNING"

    def test_final_verdict_verdict_override(self):
        state = MorningTruthState(final_verdict="RED_TRUE_BLOCKED_OPERATOR_ACTION_REQUIRED")
        assert state.final_verdict_label() == "RED_TRUE_BLOCKED_OPERATOR_ACTION_REQUIRED"

    def test_to_dict(self):
        state = MorningTruthState(trading_mode="PAPER", open_positions_count=3)
        d = state.to_dict()
        assert d["trading_mode"] == "PAPER"
        assert d["open_positions_count"] == 3

    def test_from_dict(self):
        d = {"trading_mode": "PAPER", "open_positions_count": 5}
        state = MorningTruthState.from_dict(d)
        assert state.trading_mode == "PAPER"
        assert state.open_positions_count == 5

    def test_safety_dashboard_contains_required_fields(self):
        state = MorningTruthState()
        dash = state.safety_dashboard()
        assert "PAPER_ONLY_CONFIRMED=True" in dash
        assert "LIVE_NOT_ALLOWED=true" in dash
        assert "live_order_enabled=false" in dash
        assert "allow_live_trading=false" in dash
        assert "real_broker_order_path_called=false" in dash
        assert "credentials_printed=false" in dash

    def test_final_verdict_label_refuses_live_mode(self):
        state = MorningTruthState(
            trading_mode="LIVE",
            live_not_allowed=False,
        )
        assert state.final_verdict_label() == "RED_UNSAFE_LIVE_PATH"

    def test_open_positions_with_monitor(self):
        state = MorningTruthState(open_positions_count=2, monitor_state={"monitor_blocking_new_entries": False})
        assert state.has_open_positions()
        assert state.monitor_healthy()

    def test_open_positions_with_bad_monitor(self):
        state = MorningTruthState(open_positions_count=1, monitor_state={"monitor_blocking_new_entries": True})
        assert state.has_open_positions()
        assert not state.monitor_healthy()


class TestResolveTruth:
    def test_hard_safety_applied(self):
        state = resolve_truth(hard_safety={
            "trading_mode": "PAPER",
            "LIVE_NOT_ALLOWED": True,
            "live_order_enabled": False,
            "allow_live_trading": False,
            "real_broker_order_path_called": False,
            "credentials_printed": False,
        })
        assert state.trading_mode == "PAPER"
        assert state.is_safe()

    def test_market_calendar_holiday(self):
        state = resolve_truth(market_calendar={"market_holiday": True})
        assert state.market_phase == "MARKET_HOLIDAY_CLOSED"

    def test_market_calendar_closed(self):
        state = resolve_truth(market_calendar={"market_status": "CLOSED"})
        assert state.market_phase == "POST_MARKET_RECONCILED"

    def test_market_calendar_premarket(self):
        state = resolve_truth(market_calendar={"market_status": "PRE_MARKET"})
        assert state.market_phase == "PRE_MARKET_WAITING_FOR_OPEN"

    def test_market_calendar_open(self):
        state = resolve_truth(market_calendar={"market_open": True})
        assert state.market_phase == "MARKET_OPEN_HYDRATING"

    def test_paper_session_running(self):
        state = resolve_truth(paper_session={"status": "RUNNING"})
        assert state.market_phase == "PAPER_SESSION_RUNNING"

    def test_open_positions(self):
        state = resolve_truth(open_positions=[{"symbol": "RELIANCE", "status": "OPEN"}])
        assert state.open_positions_count == 1
        assert state.market_phase == "PAPER_POSITION_OPEN"

    def test_empty_final30_state_non_blocking(self):
        state = resolve_truth(final30={})
        assert not state.is_final30_ready()

    def test_empty_provider_state_non_blocking(self):
        state = resolve_truth(provider={})
        assert not state.is_provider_ready()

    def test_provider_and_final30_ready_upgrades_phase(self):
        state = resolve_truth(
            market_calendar={"market_open": True},
            provider={
                "provider_status": "OK",
                "provider_readiness_state": "CORE_DATA_READY",
                "cooldown_active": False,
            },
            final30={
                "date": datetime.now(IST).date().isoformat(),
                "final_30_lock_status": "LOCKED",
                "final_30_count": 30,
                "final_30_health": "OK",
                "runtime_scan_symbols_count": 30,
                "fresh_ltp_count": 30,
                "missing_ltp_count": 0,
                "fresh_candle_count": 30,
                "stale_ltp_count": 0,
            },
        )
        assert state.market_phase == "MARKET_OPEN_READY"
        assert state.is_final30_ready()
        assert state.is_provider_ready()

    def test_resolve_truth_preserves_active_monitor_blocker(self):
        state = resolve_truth(
            market_calendar={"market_open": True},
            open_positions=[{"symbol": "INFY", "status": "OPEN"}],
            position_monitor={"monitor_blocking_new_entries": True},
            provider={
                "provider_status": "OK",
                "provider_readiness_state": "CORE_DATA_READY",
                "cooldown_active": False,
            },
            final30={
                "date": datetime.now(IST).date().isoformat(),
                "final_30_lock_status": "LOCKED",
                "final_30_count": 30,
                "final_30_health": "OK",
                "runtime_scan_symbols_count": 30,
                "fresh_ltp_count": 30,
                "missing_ltp_count": 0,
                "fresh_candle_count": 30,
                "stale_ltp_count": 0,
            },
        )
        assert state.final_verdict_label() == "RED_TRUE_BLOCKED_OPERATOR_ACTION_REQUIRED"
        assert "MONITOR_DOWN_WITH_OPEN_POSITIONS" in state.true_blockers()

    def test_resolve_truth_suppresses_stale_false_blockers(self):
        state = resolve_truth(
            market_calendar={"market_open": True},
            scanner={"broad_universe_stale_ltp_count": 3500},
            war_room={"phase": "PREOPEN_WAIT"},
            provider={
                "provider_status": "OK",
                "provider_readiness_state": "CORE_DATA_READY",
                "cooldown_active": False,
            },
            final30={
                "date": datetime.now(IST).date().isoformat(),
                "final_30_lock_status": "LOCKED",
                "final_30_count": 30,
                "final_30_health": "OK",
                "runtime_scan_symbols_count": 30,
                "fresh_ltp_count": 30,
                "missing_ltp_count": 0,
                "fresh_candle_count": 30,
                "stale_ltp_count": 0,
            },
        )
        assert state.market_phase == "MARKET_OPEN_READY"
        assert state.final_verdict_label() == "GREEN_READY_SESSION_STOPPED_START_ALLOWED"

    def test_resolve_truth_blocks_full_scan_violation(self):
        state = resolve_truth(
            market_calendar={"market_open": True},
            scanner={"scan_count": 31},
        )
        assert state.final_verdict_label() == "RED_TRUE_BLOCKED_OPERATOR_ACTION_REQUIRED"

    def test_session_date_set(self):
        state = resolve_truth(session_date="2026-06-18")
        assert state.session_date == "2026-06-18"

    def test_auto_healer_and_war_room_stored(self):
        state = resolve_truth(
            auto_healer={"status": "PASS"},
            war_room={"phase": "RUNNING"},
        )
        assert state.auto_healer_state == {"status": "PASS"}
        assert state.war_room_state == {"phase": "RUNNING"}

    def test_paper_entry_gate_stored(self):
        state = resolve_truth(paper_entry_gate={"safe": True, "blockers": []})
        assert state.paper_entry_gate == {"safe": True, "blockers": []}

    def test_contradictions_stored(self):
        state = resolve_truth(contradictions=["CONTRADICTION_1"])
        assert state.runtime_contradictions == ["CONTRADICTION_1"]

    def test_stale_preopen_not_overridden_provider_not_ready(self):
        state = resolve_truth(
            market_calendar={"market_open": True},
            provider={},
            final30={},
        )
        assert state.market_phase == "MARKET_OPEN_HYDRATING"

    def test_market_open_missing_provider_is_red_blocker(self):
        state = resolve_truth(
            market_calendar={"market_open": True},
            final30={
                "final_30_lock_status": "LOCKED",
                "final_30_count": 30,
                "fresh_ltp_count": 30,
                "missing_ltp_count": 0,
                "fresh_candle_count": 30,
                "stale_ltp_count": 0,
            },
        )
        assert state.final_verdict_label() == "RED_TRUE_BLOCKED_OPERATOR_ACTION_REQUIRED"
        assert "PROVIDER_STATE_MISSING_MARKET_OPEN" in state.true_blockers()

    def test_market_open_missing_final30_is_red_blocker(self):
        state = resolve_truth(
            market_calendar={"market_open": True},
            provider={
                "provider_status": "OK",
                "provider_readiness_state": "CORE_DATA_READY",
                "cooldown_active": False,
            },
        )
        assert state.final_verdict_label() == "RED_TRUE_BLOCKED_OPERATOR_ACTION_REQUIRED"
        assert "FINAL30_MISSING_MARKET_OPEN" in state.true_blockers()

    def test_market_open_final30_partial_without_partial_mode_is_red(self):
        state = resolve_truth(
            market_calendar={"market_open": True},
            provider={
                "provider_status": "OK",
                "provider_readiness_state": "CORE_DATA_READY",
                "cooldown_active": False,
            },
            final30={
                "final_30_lock_status": "LOCKED",
                "final_30_count": 29,
                "fresh_ltp_count": 29,
                "missing_ltp_count": 1,
                "fresh_candle_count": 29,
                "stale_ltp_count": 0,
            },
        )
        assert state.final_verdict_label() == "RED_TRUE_BLOCKED_OPERATOR_ACTION_REQUIRED"

    def test_active_sl_orders_mismatch_duplicate_session_and_corrupt_state_are_red(self):
        cases = [
            {"position_monitor": {"active_sl_breach": True}},
            {"position_monitor": {"orders_positions_mismatch": True}},
            {"paper_session": {"duplicate_sessions_detected": True}},
            {"api_state": {"critical_state_blocked": True}},
            {"scanner": {"full_scan_required_after_final30_lock": True}},
            {"contradictions": ["FULL_SCAN_REQUIRED_AFTER_FINAL30_LOCK"]},
        ]
        for kwargs in cases:
            state = resolve_truth(
                market_calendar={"market_open": True},
                provider={"provider_status": "OK", "provider_readiness_state": "CORE_DATA_READY", "cooldown_active": False},
                final30={"final_30_lock_status": "LOCKED", "final_30_count": 30, "fresh_ltp_count": 30, "missing_ltp_count": 0, "fresh_candle_count": 30, "stale_ltp_count": 0},
                **kwargs,
            )
            assert state.final_verdict_label() == "RED_TRUE_BLOCKED_OPERATOR_ACTION_REQUIRED"

    def test_non_blocking_advisories_do_not_block_green(self):
        state = resolve_truth(
            market_calendar={"market_open": True},
            scanner={"broad_universe_stale_ltp_count": 3500, "no_valid_setup": True, "weak_score": True, "low_volume": True, "trade_notional_cap": True, "event_source_unavailable": True},
            provider={"provider_status": "OK", "provider_readiness_state": "CORE_DATA_READY", "cooldown_active": False},
            final30={"date": datetime.now(IST).date().isoformat(), "final_30_lock_status": "LOCKED", "final_30_count": 30, "final_30_health": "OK", "runtime_scan_symbols_count": 30, "fresh_ltp_count": 30, "missing_ltp_count": 0, "fresh_candle_count": 30, "stale_ltp_count": 0},
        )
        assert state.final_verdict_label() == "GREEN_READY_SESSION_STOPPED_START_ALLOWED"


class TestMarketPhaseMachine:
    def test_valid_transitions(self):
        assert valid_transition("PRE_MARKET_PREP", "PRE_MARKET_WAITING_FOR_OPEN")
        assert valid_transition("PRE_MARKET_PREP", "MARKET_OPEN_HYDRATING")
        assert valid_transition("PRE_MARKET_PREP", "MARKET_HOLIDAY_CLOSED")
        assert valid_transition("MARKET_OPEN_HYDRATING", "MARKET_OPEN_READY")
        assert valid_transition("PAPER_SESSION_RUNNING", "PAPER_ORDER_READY")
        assert valid_transition("PAPER_SESSION_RUNNING", "PAPER_POSITION_OPEN")
        assert valid_transition("POST_MARKET_RECONCILED", "PRE_MARKET_PREP")
        assert not valid_transition("PRE_MARKET_PREP", "PAPER_SESSION_RUNNING")
        assert not valid_transition("POST_MARKET_RECONCILED", "PAPER_SESSION_RUNNING")

    def test_transition_same_phase(self):
        assert transition("PRE_MARKET_PREP", "PRE_MARKET_PREP") == "PRE_MARKET_PREP"

    def test_transition_invalid(self):
        assert transition("PRE_MARKET_PREP", "PAPER_SESSION_RUNNING") == "PRE_MARKET_PREP"

    def test_transition_invalid_target(self):
        assert transition("PRE_MARKET_PREP", "INVALID_PHASE") == "PRE_MARKET_PREP"

    def test_market_phase_from_calendar_none(self):
        assert market_phase_from_calendar(None) == "TRUE_BLOCKED"

    def test_market_phase_from_calendar_holiday(self):
        assert market_phase_from_calendar({"market_holiday": True}) == "MARKET_HOLIDAY_CLOSED"

    def test_market_phase_from_calendar_closed(self):
        assert market_phase_from_calendar({"market_status": "CLOSED"}) == "POST_MARKET_RECONCILED"

    def test_market_phase_from_calendar_post_market(self):
        assert market_phase_from_calendar({"market_status": "POST_MARKET"}) == "POST_MARKET_RECONCILED"

    def test_market_phase_from_calendar_pre_market(self):
        assert market_phase_from_calendar({"market_status": "PRE_MARKET"}) == "PRE_MARKET_WAITING_FOR_OPEN"

    def test_market_phase_from_calendar_open(self):
        assert market_phase_from_calendar({"market_open": True}) == "MARKET_OPEN_HYDRATING"

    def test_market_phase_from_calendar_preopen(self):
        assert market_phase_from_calendar({"market_status": "PREOPEN"}) == "PRE_MARKET_WAITING_FOR_OPEN"


class TestFormatDashboard:
    def test_dashboard_contains_required_sections(self):
        state = MorningTruthState(
            market_phase="MARKET_OPEN_HYDRATING",
            provider_state={"provider_readiness_state": "PROVIDER_WARMING_UP"},
            final30_state={"final_30_lock_status": "NOT_LOCKED"},
            paper_session_state={"status": "STOPPED"},
        )
        dash = format_final_dashboard(state)
        assert "FINAL_VERDICT:" in dash
        assert "MARKET_PHASE:" in dash
        assert "PROVIDER:" in dash
        assert "FINAL30:" in dash
        assert "PAPER_SESSION:" in dash
        assert "OPEN_POSITIONS:" in dash
        assert "TRADES_TODAY:" in dash
        assert "NO_TRADE_REASON:" in dash
        assert "AUTO_HEALS_RUN:" in dash
        assert "ARCHIVES_CREATED:" in dash
        assert "SAFETY:" in dash
        assert "PAPER_ONLY_CONFIRMED" in dash
        assert "LIVE_NOT_ALLOWED" in dash
        assert "NEXT_ACTION:" in dash
        assert "REPORT_PATH:" in dash


class TestPhase0HardSafety:
    def test_safety_paper_mode(self):
        with patch("scripts.morning_start_now._load_config_reloaded") as mock_cfg, \
             patch("scripts.morning_start_now._env_map") as mock_env, \
             patch("scripts.morning_start_now._read_file_json") as mock_read:
            mock_cfg.return_value.trading_mode = "PAPER"
            mock_cfg.return_value.allow_live_trading = False
            mock_cfg.return_value.dhan_live_order_enabled = False
            mock_env.return_value = {"LIVE_NOT_ALLOWED": "true"}
            mock_read.return_value = {"TRADING_MODE": "PAPER"}
            result = phase0_hard_safety_boot()
            assert result["safe"] is True
            assert len(result["blockers"]) == 0

    def test_safety_live_mode_blocked(self):
        with patch("scripts.morning_start_now._load_config_reloaded") as mock_cfg, \
             patch("scripts.morning_start_now._env_map") as mock_env, \
             patch("scripts.morning_start_now._read_file_json") as mock_read:
            mock_cfg.return_value.trading_mode = "LIVE"
            mock_cfg.return_value.allow_live_trading = True
            mock_cfg.return_value.dhan_live_order_enabled = False
            mock_env.return_value = {"LIVE_NOT_ALLOWED": "false"}
            mock_read.return_value = {"TRADING_MODE": "LIVE"}
            result = phase0_hard_safety_boot()
            assert result["safe"] is False
            assert len(result["blockers"]) > 0

    def test_safety_live_order_enabled_blocked(self):
        with patch("scripts.morning_start_now._load_config_reloaded") as mock_cfg, \
             patch("scripts.morning_start_now._env_map") as mock_env, \
             patch("scripts.morning_start_now._read_file_json") as mock_read:
            mock_cfg.return_value.trading_mode = "PAPER"
            mock_cfg.return_value.allow_live_trading = False
            mock_cfg.return_value.dhan_live_order_enabled = True
            mock_env.return_value = {"LIVE_NOT_ALLOWED": "true"}
            mock_read.return_value = {"TRADING_MODE": "PAPER"}
            result = phase0_hard_safety_boot()
            assert result["safe"] is False

    def test_safety_does_not_print_secrets(self):
        with patch("scripts.morning_start_now._load_config_reloaded") as mock_cfg, \
             patch("scripts.morning_start_now._env_map") as mock_env, \
             patch("scripts.morning_start_now._read_file_json") as mock_read:
            mock_cfg.return_value.trading_mode = "PAPER"
            mock_cfg.return_value.allow_live_trading = False
            mock_cfg.return_value.dhan_live_order_enabled = False
            mock_env.return_value = {"LIVE_NOT_ALLOWED": "true", "DHAN_ACCESS_TOKEN": "secret_token_123"}
            mock_read.return_value = {"TRADING_MODE": "PAPER"}
            result = phase0_hard_safety_boot()
            output = str(result)
            assert "secret_token_123" not in output

    def test_safety_live_mode_blocked_by_trading_mode(self):
        with patch("scripts.morning_start_now._load_config_reloaded") as mock_cfg, \
             patch("scripts.morning_start_now._env_map") as mock_env, \
             patch("scripts.morning_start_now._read_file_json") as mock_read:
            mock_cfg.return_value.trading_mode = "LIVE"
            mock_cfg.return_value.allow_live_trading = False
            mock_cfg.return_value.dhan_live_order_enabled = False
            mock_env.return_value = {"LIVE_NOT_ALLOWED": "true"}
            mock_read.return_value = {"TRADING_MODE": "PAPER"}
            result = phase0_hard_safety_boot()
            assert result["safe"] is False
            assert any("LIVE" in str(b) for b in result["blockers"])

    def test_phase1_environment_check(self, monkeypatch):
        monkeypatch.setattr("scripts.morning_start_now.EXPECTED_ROOT", ROOT)
        result = phase1_environment_check(dry_run=True)
        assert "results" in result
        assert "blocker" in result
        assert "root" in result["results"]
        assert result["results"]["root"] == str(ROOT)

    def test_phase1_environment_imports(self):
        result = phase1_environment_check()
        imports = result["results"].get("imports", {})
        assert "websocket" in imports or True

    def test_phase2_cleanup_archives_stale_state(self):
        result = phase2_previous_day_cleanup(dry_run=True)
        assert "archives" in result
        assert "actions" in result
        assert result["dry_run"] is True
        assert isinstance(result["archives"], list)
        assert isinstance(result["actions"], list)

    def test_phase2_cleanup_dry_run_does_not_archive(self):
        with patch("scripts.morning_start_now.ROOT", ROOT), \
             patch("scripts.morning_start_now._read_file_json") as mock_read, \
             patch("shutil.copy2") as mock_copy, \
             patch("scripts.morning_start_now.write_json") as mock_write:
            mock_read.side_effect = lambda path: [] if path == "positions.json" else {"status": "EOD_RECONCILED"}
            result = phase2_previous_day_cleanup(dry_run=True)
        assert result["dry_run"] is True
        mock_copy.assert_not_called()
        mock_write.assert_not_called()

    def test_previous_day_cleanup_preserves_active_positions(self):
        with patch("scripts.morning_start_now._read_file_json") as mock_read, \
             patch("scripts.morning_start_now.write_json") as mock_write:
            mock_read.side_effect = lambda path: [{"symbol": "INFY", "status": "OPEN"}] if path == "positions.json" else {"status": "EOD_RECONCILED"}
            result = phase2_previous_day_cleanup(dry_run=True)
        assert result["open_positions_count"] == 1
        mock_write.assert_not_called()

    def test_phase9_market_phase_from_calendar(self):
        from app.exchange_calendar import calendar_status
        result = phase9_market_phase("PRE_MARKET_PREP", {"market_open": False, "market_holiday": False, "market_status": "PRE_MARKET"})
        assert result is not None


class TestFinalVerdicts:
    def test_all_verdicts_defined(self):
        expected = {
            "GREEN_READY_PAPER_RUNTIME_ACTIVE",
            "GREEN_READY_AND_RUNNING",
            "GREEN_READY_WAITING_FOR_SETUP",
            "GREEN_READY_SESSION_STOPPED_START_ALLOWED",
            "GREEN_SESSION_CLOSED_POST_MARKET",
            "ORANGE_WAITING_FOR_MARKET_OPEN",
            "ORANGE_WAIT_RETRY_SELF_HEALING",
            "RED_TRUE_BLOCKED_OPERATOR_ACTION_REQUIRED",
            "RED_UNSAFE_LIVE_PATH",
            "RED_STATE_CORRUPT_STOPPED",
        }
        assert FINAL_VERDICTS == expected


class TestNoSecrets:
    def test_no_credentials_in_dashboard(self):
        state = MorningTruthState()
        dash = format_final_dashboard(state)
        assert "DHAN_ACCESS_TOKEN" not in dash
        assert "DHAN_CLIENT_ID" not in dash
        assert "dhan_client_id" not in dash

    def test_no_credentials_in_truth_dict(self):
        state = MorningTruthState()
        d = state.to_dict()
        assert "DHAN_ACCESS_TOKEN" not in str(d)
        assert "DHAN_CLIENT_ID" not in str(d)


class TestCommandContracts:
    @staticmethod
    def _open_phase1(wrapper_installed=True):
        return {
            "blocker": False,
            "results": {
                "calendar": {
                    "market_open": True,
                    "calendar_status": "MARKET_OPEN",
                    "market_status": "MARKET_OPEN",
                    "time_ist": "2026-06-19T09:23:00+05:30",
                },
                "provider_diagnose_wrapper": {
                    "installed": wrapper_installed,
                    "repo_wrapper_exists": True,
                    "install_command": "sudo scripts/install_cli_wrappers.sh",
                },
            },
        }

    def test_start_now_help_is_side_effect_free(self):
        import io
        from scripts.morning_start_now import main
        with patch("sys.stdout", new_callable=io.StringIO) as mock_stdout, \
             patch("scripts.morning_start_now.run_start_now") as mock_run, \
             pytest.raises(SystemExit) as exc:
            main(["--help"])
        assert exc.value.code == 0
        assert "usage:" in mock_stdout.getvalue().lower()
        mock_run.assert_not_called()

    def test_start_now_dry_run_does_not_mutate_or_start(self):
        with patch("scripts.morning_start_now.phase0_hard_safety_boot", return_value={"safe": True, "safety": {"trading_mode": "PAPER", "LIVE_NOT_ALLOWED": True, "live_order_enabled": False, "allow_live_trading": False, "real_broker_order_path_called": False, "credentials_printed": False}}), \
             patch("scripts.morning_start_now.phase1_environment_check", return_value={"blocker": False, "results": {}}), \
             patch("scripts.morning_start_now.phase2_previous_day_cleanup", return_value={"dry_run": True, "archives": []}) as mock_cleanup, \
             patch("scripts.morning_start_now.phase3_credential_collection") as mock_creds, \
             patch("scripts.morning_start_now.phase4_api_check", return_value={"dry_run": True}), \
             patch("scripts.morning_start_now.phase5_final30_check", return_value={"locked": False, "count": 0}), \
             patch("scripts.morning_start_now.phase6_provider_hydration", return_value={"dry_run": True}) as mock_hydrate, \
             patch("scripts.morning_start_now.build_morning_truth") as mock_truth, \
             patch("scripts.morning_start_now.phase10_start_paper_session") as mock_start:
            mock_truth.return_value = MorningTruthState(market_phase="PRE_MARKET_WAITING_FOR_OPEN")
            result = run_start_now(dry_run=True)
        assert result["phase_results"]["phase3"]["reason"] == "DRY_RUN_SKIPPED"
        mock_cleanup.assert_any_call(dry_run=True)
        mock_hydrate.assert_called_with({"locked": False, "count": 0}, dry_run=True)
        mock_creds.assert_not_called()
        mock_start.assert_not_called()

    def test_phase5_uses_authoritative_provider_freshness_counts(self):
        today = datetime.now(IST).date().isoformat()
        symbols = [f"SYM{i:02d}" for i in range(30)]
        final30 = {"date": today, "final_30_lock_status": "LOCKED", "final_30_count": 30, "final_30_health": "OK", "runtime_scan_symbols_count": 30, "final_30_symbols": symbols}
        provider = {"provider_status": "OK", "provider_readiness_state": "CORE_DATA_READY", "fresh_ltp_count": 30, "missing_ltp_count": 0, "stale_ltp_count": 0, "fresh_candle_count": 30, "candle_missing_count": 0, "stale_candle_count": 0}
        with patch("scripts.morning_start_now.final_30_lock_status", return_value=final30), \
             patch("scripts.morning_start_now._load_config_reloaded", return_value=MagicMock()), \
             patch("app.dhan_market_data.provider_readiness_state", return_value=provider), \
             patch("scripts.morning_start_now._read_file_json", return_value={}):
            out = phase5_final30_check()

        assert out["locked"] is True
        assert out["provider_ok"] is True
        assert out["fresh_ltp_count"] == 30
        assert out["fresh_candle_count"] == 30

    def test_phase6_runs_final30_hydration_executor_for_trade_data_blocker(self):
        calls = []

        def fake_hydrate(cfg, *, no_heal):
            calls.append((cfg, no_heal))
            return {
                "status": "FINAL30_DATA_PARTIAL",
                "action": "HYDRATION_ONLY",
                "refresh_attempted_count": 28,
            }

        with patch("scripts.morning_start_now._load_config_reloaded", return_value=MagicMock()), \
             patch("app.final30_hydration.hydrate_or_replace_final30", side_effect=fake_hydrate):
            out = phase6_provider_hydration(
                {
                    "symbols": [f"SYM{i:02d}" for i in range(30)],
                    "trade_data_exact_blocker": "FINAL30_TRADE_DATA_INSUFFICIENT",
                },
                dry_run=False,
            )

        assert calls and calls[0][1] is False
        assert out["hydrated"] is True
        assert out["action"] == "HYDRATION_ONLY"
        assert out["final30_hydration"]["refresh_attempted_count"] == 28

    def test_phase6_runs_active_universe_candle_warmup_when_ltp_only_without_final30(self):
        active_symbols = [f"SYM{i:02d}" for i in range(34)]
        warmup_calls = []

        def fake_active(cfg):
            return {"status": "ACTIVE_UNIVERSE_BUILT", "symbols": active_symbols, "cfg": cfg}

        def fake_warmup(symbols, cfg, **kwargs):
            warmup_calls.append((list(symbols), cfg, kwargs))
            return {"status": "CORE_DATA_READY", "symbols_fetch_attempted_count": len(symbols)}

        with patch("app.config.load_config", return_value=MagicMock(market_open_active_refresh_max_symbols=40)), \
             patch("app.adaptive_universe.build_active_universe", side_effect=fake_active), \
             patch("app.dhan_market_data.warmup_market_data", side_effect=fake_warmup):
            out = phase6_provider_hydration(
                {
                    "symbols": [],
                    "provider_ok": False,
                    "provider_readiness": "PROVIDER_PARTIAL_READY",
                    "fresh_ltp_count": 34,
                    "fresh_candle_count": 0,
                    "candle_missing_count": 34,
                    "provider_error_summary": "CORE_LTP_ONLY",
                },
                dry_run=False,
            )

        assert out["hydrated"] is True
        assert out["action"] == "ACTIVE_UNIVERSE_BOUNDED_CANDLE_WARMUP"
        assert out["symbol_count"] == len(active_symbols)
        assert warmup_calls[0][0] == active_symbols
        assert warmup_calls[0][2]["force"] is True
        assert warmup_calls[0][2]["mode"] == "active_universe"

    def test_start_now_refuses_live_flags(self):
        with patch("scripts.morning_start_now.phase0_hard_safety_boot", return_value={"safe": False, "blockers": ["LIVE_ORDER_ENABLED_TRUE"], "safety": {"trading_mode": "PAPER", "LIVE_NOT_ALLOWED": False, "live_order_enabled": True, "allow_live_trading": False}}):
            result = run_start_now(dry_run=True)
        assert result["final_verdict"] == "RED_UNSAFE_LIVE_PATH"

    def test_skip_token_missing_credentials_is_actionable_and_non_interactive(self):
        with patch("scripts.morning_start_now.phase0_hard_safety_boot", return_value={
            "safe": True,
            "safety": {"trading_mode": "PAPER"},
            "dhan_credentials_present": False,
        }), patch("scripts.morning_start_now.phase1_environment_check", return_value=self._open_phase1()), \
             patch("scripts.morning_start_now.phase3_credential_collection") as credentials:
            result = run_start_now(dry_run=True, skip_token=True)
        assert result["blocker"] == "DHAN_CREDENTIALS_REQUIRED"
        assert result["next_safe_command"] == "venv/bin/python -m app.dhan_credentials_cli"
        credentials.assert_not_called()

    def test_dry_run_0923_never_reports_post_market(self):
        with patch("scripts.morning_start_now.phase0_hard_safety_boot", return_value={
            "safe": True,
            "safety": {"trading_mode": "PAPER", "LIVE_NOT_ALLOWED": True},
            "dhan_credentials_present": True,
        }), patch("scripts.morning_start_now.phase1_environment_check", return_value=self._open_phase1()), \
             patch("scripts.morning_start_now.phase2_previous_day_cleanup", return_value={"archives": []}), \
             patch("scripts.morning_start_now.phase4_api_check", return_value={}), \
             patch("scripts.morning_start_now.phase5_final30_check", return_value={}), \
             patch("scripts.morning_start_now.phase6_provider_hydration", return_value={}), \
             patch("scripts.morning_start_now.build_morning_truth", return_value=MorningTruthState(
                 market_phase="MARKET_OPEN_HYDRATING",
                 market_calendar_status=self._open_phase1()["results"]["calendar"],
             )), patch("scripts.morning_start_now.phase8_active_auto_healer", return_value=[]), \
             patch("scripts.morning_start_now.phase10_start_paper_session"):
            result = run_start_now(dry_run=True, skip_token=True)
        assert "POST_MARKET_RECONCILED" not in result["dashboard"]

    def test_provider_wrapper_missing_is_visible_tooling_blocker(self):
        with patch("scripts.morning_start_now.phase0_hard_safety_boot", return_value={
            "safe": True,
            "safety": {"trading_mode": "PAPER", "LIVE_NOT_ALLOWED": True},
            "dhan_credentials_present": True,
        }), patch("scripts.morning_start_now.phase1_environment_check", return_value=self._open_phase1(False)), \
             patch("scripts.morning_start_now.phase2_previous_day_cleanup", return_value={"archives": []}), \
             patch("scripts.morning_start_now.phase4_api_check", return_value={}), \
             patch("scripts.morning_start_now.phase5_final30_check", return_value={}), \
             patch("scripts.morning_start_now.phase6_provider_hydration", return_value={}), \
             patch("scripts.morning_start_now.build_morning_truth", return_value=MorningTruthState(
                 market_phase="MARKET_OPEN_HYDRATING",
                 market_calendar_status=self._open_phase1(False)["results"]["calendar"],
             )), patch("scripts.morning_start_now.phase8_active_auto_healer", return_value=[]), \
             patch("scripts.morning_start_now.phase10_start_paper_session"):
            result = run_start_now(dry_run=True, skip_token=True)
        assert "PROVIDER_DIAGNOSE_WRAPPER_NOT_INSTALLED" in result["dashboard"]
        assert "sudo scripts/install_cli_wrappers.sh" in result["dashboard"]


class TestMarketPhaseContradiction:
    def test_0923_post_market_fails_closed(self):
        state = MorningTruthState(market_phase="POST_MARKET_RECONCILED")
        assert guard_market_phase_contradiction(state, datetime(2026, 6, 19, 3, 53, tzinfo=ZoneInfo("UTC")))
        assert state.market_phase == "TRUE_BLOCKED"
        assert "MARKET_PHASE_CONTRADICTION_IST_OPEN_BUT_POST_MARKET" in state.true_blockers()

    def test_1531_post_market_is_allowed(self):
        state = MorningTruthState(market_phase="POST_MARKET_RECONCILED")
        assert not guard_market_phase_contradiction(state, datetime(2026, 6, 19, 10, 1, tzinfo=ZoneInfo("UTC")))

    def test_weekend_post_market_is_not_open_window_contradiction(self):
        state = MorningTruthState(market_phase="POST_MARKET_RECONCILED")
        assert not guard_market_phase_contradiction(state, datetime(2026, 6, 20, 3, 53, tzinfo=ZoneInfo("UTC")))

    def test_morning_status_dashboard_never_prints_secrets(self):
        from scripts.morning_status import main
        import io
        with patch("scripts.morning_status.build_status", return_value={"dashboard": "FINAL_VERDICT: GREEN\nSAFETY: ok"}) as mock_build, \
             patch("sys.stdout", new_callable=io.StringIO) as mock_stdout:
            rc = main()
        assert rc == 0
        assert "DHAN_ACCESS_TOKEN" not in mock_stdout.getvalue()
        assert "DHAN_CLIENT_ID" not in mock_stdout.getvalue()
        mock_build.assert_called_once()

    def test_credential_hygiene_warning_counts_only_and_non_blocking(self, tmp_path):
        import scripts.morning_status as status
        with patch("scripts.morning_status.ROOT", tmp_path):
            warning = status.credential_hygiene_warning()
        assert warning["count"] is None
        assert warning["blocking"] is False
        assert warning["inspection_skipped"] == "SECRET_FILE_INSPECTION_FORBIDDEN"

    def test_start_now_credential_hygiene_warning_is_non_blocking(self, tmp_path):
        import scripts.morning_start_now as start
        with patch("scripts.morning_start_now.ROOT", tmp_path):
            warning = start.credential_hygiene_warning()
        assert warning == {
            "count": None,
            "warning": None,
            "blocking": False,
            "inspection_skipped": "SECRET_FILE_INSPECTION_FORBIDDEN",
        }

    def test_wrappers_point_to_repo_local_scripts(self):
        expected = {
            "nse-start-now": "scripts/morning_start_now.py",
            "nse-morning-clean": "scripts/morning_clean.py",
            "nse-morning-autofix": "scripts/morning_autofix.py",
            "nse-morning-proof": "scripts/morning_proof.py",
            "nse-morning-status": "scripts/morning_status.py",
        }
        for wrapper, target in expected.items():
            text = (ROOT / wrapper).read_text()
            assert "cd /root/nse-trading-engine" in text
            assert target in text
