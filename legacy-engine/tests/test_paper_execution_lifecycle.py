from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

import pytest

from app.paper_execution_lifecycle import (
    CP9_VERSION,
    LIFECYCLE_NO_POSITION,
    LIFECYCLE_POSITION_OPEN_MONITORED,
    LIFECYCLE_MONITOR_STALE,
    LIFECYCLE_EXIT_REQUIRED,
    LIFECYCLE_EXITED_CLEAN,
    LIFECYCLE_BLOCKED,
    LIFECYCLE_INVALID,
    POSITION_OPEN,
    POSITION_EXITED,
    POSITION_NO_POSITION,
    POSITION_INVALID,
    MONITOR_FAST_MONITOR_READY,
    MONITOR_FAST_MONITOR_STALE,
    MONITOR_NO_OPEN_POSITIONS,
    MONITOR_HEARTBEAT_MISSING,
    EXIT_SL_HIT,
    EXIT_TARGET_HIT,
    EXIT_EXIT_ALREADY_DONE,
    EXIT_EXIT_BLOCKED,
    EXIT_NO_EXIT_NEEDED,
    EXIT_EOD_EXIT_REQUIRED,
    PaperOrderLifecycle,
    PaperPositionLifecycle,
    FastMonitorLifecycle,
    PaperExitLifecycle,
    PaperExecutionLifecycleReport,
    build_order_lifecycle,
    build_position_lifecycle,
    build_fast_monitor_lifecycle,
    evaluate_exit_lifecycle,
    build_paper_execution_lifecycle_report,
    decision_from_paper_execution_lifecycle,
    lifecycle_report_to_dict,
    _compute_exit_idempotency_key,
)

_NOW = datetime(2026, 6, 24, 10, 30, 0, tzinfo=timezone.utc)
_TODAY = "2026-06-24"

BUY_ORDER = {"symbol": "RELIANCE", "quantity": 50, "entry_price": 2500.0, "side": "BUY",
             "order_id": "PAPER-001", "status": "FILLED", "source": "test"}
BUY_POSITION = {"symbol": "RELIANCE", "quantity": 50, "entry_price": 2500.0, "side": "BUY",
                "stop_loss": 2450.0, "target": 2600.0, "status": "OPEN",
                "position_id": "POS-001", "opened_at": "2026-06-24T10:00:00+00:00"}
MONITOR_FRESH = {"fast_monitor_status": "FAST_MONITOR_READY", "fast_monitor_heartbeat_age_seconds": 1,
                 "open_positions_count": 1, "open_position_symbols_monitored": ["RELIANCE"]}
MONITOR_STALE = {"fast_monitor_status": "FAST_MONITOR_STALE", "fast_monitor_heartbeat_age_seconds": 10,
                 "open_positions_count": 1, "open_position_symbols_monitored": ["RELIANCE"]}


# ===================================================================
# 1. No orders/positions returns NO_POSITION
# ===================================================================
class TestNoPosition:
    def test_no_orders_no_positions(self):
        report = build_paper_execution_lifecycle_report(
            orders=[], positions=[], monitor_status={"open_positions_count": 0},
            now=_NOW,
        )
        assert report.lifecycle_status == LIFECYCLE_NO_POSITION
        assert report.paper_entry_allowed is False
        assert report.paper_exit_allowed is False
        assert report.open_positions_count == 0
        assert report.primary_blocker == "UPSTREAM_RUNTIME_GATES_REQUIRED"


# ===================================================================
# 2. Valid paper order builds PaperOrderLifecycle
# ===================================================================
class TestOrderLifecycle:
    def test_valid_order_builds(self):
        ol = build_order_lifecycle(BUY_ORDER)
        assert ol.order_id == "PAPER-001"
        assert ol.symbol == "RELIANCE"
        assert ol.side == "BUY"
        assert ol.quantity == 50
        assert ol.entry_price == 2500.0
        assert ol.broker_mode == "PAPER"
        assert ol.live_path_touched is False
        assert ol.order_status == "FILLED"

    def test_order_without_id_warns(self):
        ol = build_order_lifecycle({"symbol": "TCS", "quantity": 10})
        assert "missing_order_id" in ol.warnings


# ===================================================================
# 3. Live path touched makes report blocked/unsafe
# ===================================================================
class TestLivePathBlocked:
    def test_live_path_touched_blocks(self):
        order = {**BUY_ORDER, "real_broker_order_path_called": True}
        report = build_paper_execution_lifecycle_report(
            orders=[order], positions=[], now=_NOW,
        )
        assert report.lifecycle_status == LIFECYCLE_BLOCKED
        assert report.paper_entry_allowed is False
        assert report.paper_exit_allowed is False
        assert "LIVE_PATH_TOUCHED" in report.blockers


# ===================================================================
# 4. Open position with SL/target returns POSITION_OPEN_MONITORED when monitor fresh
# ===================================================================
class TestPositionOpenMonitored:
    def test_open_position_monitored(self):
        report = build_paper_execution_lifecycle_report(
            orders=[BUY_ORDER],
            positions=[BUY_POSITION],
            monitor_status=MONITOR_FRESH,
            now=_NOW,
        )
        assert report.lifecycle_status == LIFECYCLE_POSITION_OPEN_MONITORED
        assert report.paper_entry_allowed is False
        assert report.open_positions_count == 1

    def test_position_lifecycle_builds_open(self):
        pl = build_position_lifecycle(BUY_POSITION, ltp=2520.0)
        assert pl.position_status == POSITION_OPEN
        assert pl.sl_target_attached is True
        assert pl.stop_loss == 2450.0
        assert pl.target == 2600.0
        assert pl.current_ltp == 2520.0


# ===================================================================
# 5. Open position missing SL blocks or warns
# ===================================================================
class TestMissingSL:
    def test_missing_sl_warns(self):
        pos = {**BUY_POSITION, "stop_loss": None}
        pl = build_position_lifecycle(pos, ltp=2520.0)
        assert "missing_stop_loss" in pl.warnings
        assert "MISSING_STOP_LOSS" in pl.blockers
        assert pl.sl_target_attached is True  # target still present

    def test_missing_both_sl_target_warns(self):
        pos = {**BUY_POSITION, "stop_loss": None, "target": None}
        pl = build_position_lifecycle(pos, ltp=2520.0)
        assert "missing_stop_loss" in pl.warnings
        assert "missing_target" in pl.warnings
        assert "MISSING_STOP_LOSS" in pl.blockers
        assert "MISSING_TARGET" in pl.blockers
        assert pl.sl_target_attached is False

    def test_missing_sl_blocks_report(self):
        pos = {**BUY_POSITION, "stop_loss": None}
        report = build_paper_execution_lifecycle_report(
            orders=[BUY_ORDER],
            positions=[pos],
            monitor_status=MONITOR_FRESH,
            now=_NOW,
            ltp_map={"RELIANCE": 2520.0},
        )
        assert report.lifecycle_status == LIFECYCLE_BLOCKED
        assert report.paper_entry_allowed is False
        assert report.primary_blocker == "MISSING_STOP_LOSS"


# ===================================================================
# 6. Open position missing target blocks or warns
# ===================================================================
class TestMissingTarget:
    def test_missing_target_warns(self):
        pos = {**BUY_POSITION, "target": None}
        pl = build_position_lifecycle(pos, ltp=2520.0)
        assert "missing_target" in pl.warnings
        assert "MISSING_TARGET" in pl.blockers


# ===================================================================
# 7. Stale fast monitor heartbeat returns MONITOR_STALE
# ===================================================================
class TestMonitorStale:
    def test_stale_monitor_returns_stale(self):
        report = build_paper_execution_lifecycle_report(
            orders=[BUY_ORDER],
            positions=[BUY_POSITION],
            monitor_status=MONITOR_STALE,
            now=_NOW,
        )
        assert report.lifecycle_status == LIFECYCLE_MONITOR_STALE
        assert report.paper_entry_allowed is False
        assert report.paper_exit_allowed is False

    def test_fast_monitor_lifecycle_stale(self):
        ml = build_fast_monitor_lifecycle(MONITOR_STALE, now=_NOW)
        assert ml.monitor_status == MONITOR_FAST_MONITOR_STALE
        assert ml.heartbeat_age_seconds == 10

    def test_fast_monitor_lifecycle_fresh(self):
        ml = build_fast_monitor_lifecycle(MONITOR_FRESH, now=_NOW)
        assert ml.monitor_status == MONITOR_FAST_MONITOR_READY


# ===================================================================
# 8. No open positions returns monitor NO_OPEN_POSITIONS
# ===================================================================
class TestMonitorNoOpen:
    def test_no_open_positions_monitor(self):
        ml = build_fast_monitor_lifecycle(
            {"open_positions_count": 0, "fast_monitor_status": "NO_OPEN_POSITIONS"},
            now=_NOW,
        )
        assert ml.monitor_status == MONITOR_NO_OPEN_POSITIONS
        assert ml.blockers == []
        assert not any(str(blocker).startswith("unknown_monitor_status") for blocker in ml.blockers)

    def test_monitor_from_empty_positions(self):
        ml = build_fast_monitor_lifecycle("", positions=[], now=_NOW)
        assert ml.monitor_status == MONITOR_NO_OPEN_POSITIONS


# ===================================================================
# 9. LTP below/equal SL returns exit required SL_HIT
# ===================================================================
class TestExitSLHit:
    def test_ltp_below_sl_returns_sl_hit(self):
        pos = build_position_lifecycle(BUY_POSITION, ltp=2440.0)
        exit_lc = evaluate_exit_lifecycle(pos, ltp=2440.0, now=_NOW)
        assert exit_lc.exit_status == "SL_HIT"
        assert exit_lc.can_execute_paper_exit is True
        assert exit_lc.can_execute_live_exit is False

    def test_ltp_equal_sl_returns_sl_hit(self):
        pos = build_position_lifecycle(BUY_POSITION, ltp=2450.0)
        exit_lc = evaluate_exit_lifecycle(pos, ltp=2450.0, now=_NOW)
        assert exit_lc.exit_status == "SL_HIT"
        assert exit_lc.can_execute_paper_exit is True

    def test_sell_side_sl_hit(self):
        sell_pos = {**BUY_POSITION, "side": "SELL", "entry_price": 2500.0, "stop_loss": 2550.0}
        pos = build_position_lifecycle(sell_pos, ltp=2560.0)
        exit_lc = evaluate_exit_lifecycle(pos, ltp=2560.0, now=_NOW)
        assert exit_lc.exit_status == "SL_HIT"
        assert exit_lc.can_execute_paper_exit is True


# ===================================================================
# 10. LTP above/equal target returns exit required TARGET_HIT
# ===================================================================
class TestExitTargetHit:
    def test_ltp_above_target_returns_target_hit(self):
        pos = build_position_lifecycle(BUY_POSITION, ltp=2610.0)
        exit_lc = evaluate_exit_lifecycle(pos, ltp=2610.0, now=_NOW)
        assert exit_lc.exit_status == "TARGET_HIT"
        assert exit_lc.can_execute_paper_exit is True

    def test_ltp_equal_target_returns_target_hit(self):
        pos = build_position_lifecycle(BUY_POSITION, ltp=2600.0)
        exit_lc = evaluate_exit_lifecycle(pos, ltp=2600.0, now=_NOW)
        assert exit_lc.exit_status == "TARGET_HIT"

    def test_sell_side_target_hit(self):
        sell_pos = {**BUY_POSITION, "side": "SELL", "entry_price": 2500.0, "target": 2400.0}
        pos = build_position_lifecycle(sell_pos, ltp=2390.0)
        exit_lc = evaluate_exit_lifecycle(pos, ltp=2390.0, now=_NOW)
        assert exit_lc.exit_status == "TARGET_HIT"


# ===================================================================
# 11. Exit already in journal/order state returns EXIT_ALREADY_DONE
# ===================================================================
class TestExitAlreadyDone:
    def test_exited_position_returns_already_done(self):
        exited_pos = {**BUY_POSITION, "status": "EXITED"}
        pos = build_position_lifecycle(exited_pos)
        exit_lc = evaluate_exit_lifecycle(pos, now=_NOW)
        assert exit_lc.exit_status == EXIT_EXIT_ALREADY_DONE
        assert exit_lc.already_executed is True
        assert exit_lc.can_execute_paper_exit is False

    def test_exit_key_in_existing_keys_returns_already_done(self):
        pos = build_position_lifecycle(BUY_POSITION, ltp=2440.0)
        key = _compute_exit_idempotency_key(
            symbol="RELIANCE", position_id="POS-001",
            exit_reason="evaluate_exit_lifecycle",
            trading_date=_TODAY, side="BUY", quantity=50,
        )
        exit_lc = evaluate_exit_lifecycle(
            pos, ltp=2440.0, now=_NOW, existing_exit_keys={key},
        )
        assert exit_lc.exit_status == EXIT_EXIT_ALREADY_DONE
        assert exit_lc.already_executed is True

    def test_exit_reason_key_in_existing_keys_returns_already_done(self):
        pos = build_position_lifecycle(BUY_POSITION, ltp=2440.0)
        key = _compute_exit_idempotency_key(
            symbol="RELIANCE", position_id="POS-001",
            exit_reason="SL_HIT",
            trading_date=_TODAY, side="BUY", quantity=50,
        )
        exit_lc = evaluate_exit_lifecycle(
            pos, ltp=2440.0, now=_NOW, existing_exit_keys={key},
        )
        assert exit_lc.exit_status == EXIT_EXIT_ALREADY_DONE
        assert exit_lc.already_executed is True
        assert exit_lc.can_execute_paper_exit is False


# ===================================================================
# 12. Duplicate exit idempotency key is deterministic
# ===================================================================
class TestIdempotency:
    def test_idempotency_key_deterministic(self):
        k1 = _compute_exit_idempotency_key(
            symbol="RELIANCE", position_id="POS-001",
            exit_reason="SL_HIT", trading_date=_TODAY,
            side="BUY", quantity=50,
        )
        k2 = _compute_exit_idempotency_key(
            symbol="RELIANCE", position_id="POS-001",
            exit_reason="SL_HIT", trading_date=_TODAY,
            side="BUY", quantity=50,
        )
        assert k1 == k2
        assert len(k1) == 32

    def test_idempotency_key_uses_supplied_now_date(self):
        future = datetime(2027, 1, 2, 10, 30, 0, tzinfo=timezone.utc)
        pos = build_position_lifecycle(BUY_POSITION, ltp=2440.0)
        expected = _compute_exit_idempotency_key(
            symbol="RELIANCE", position_id="POS-001",
            exit_reason="SL_HIT",
            trading_date="2027-01-02", side="BUY", quantity=50,
        )
        exit_lc = evaluate_exit_lifecycle(pos, ltp=2440.0, now=future)
        assert exit_lc.idempotency_key == expected

    def test_different_reason_different_key(self):
        k1 = _compute_exit_idempotency_key(symbol="RELIANCE", exit_reason="SL_HIT", trading_date=_TODAY)
        k2 = _compute_exit_idempotency_key(symbol="RELIANCE", exit_reason="TARGET_HIT", trading_date=_TODAY)
        assert k1 != k2


# ===================================================================
# 13. EOD state requires paper exit but not live exit
# ===================================================================
class TestEODExit:
    def test_eod_required_returns_eod_exit_required(self):
        pos = build_position_lifecycle(BUY_POSITION, ltp=2520.0)
        exit_lc = evaluate_exit_lifecycle(pos, ltp=2520.0, now=_NOW, eod_required=True)
        assert exit_lc.exit_status == EXIT_EOD_EXIT_REQUIRED
        assert exit_lc.can_execute_paper_exit is True
        assert exit_lc.can_execute_live_exit is False

    def test_eod_no_exit_needed_without_eod_flag(self):
        pos = build_position_lifecycle(BUY_POSITION, ltp=2520.0)
        exit_lc = evaluate_exit_lifecycle(pos, ltp=2520.0, now=_NOW, eod_required=False)
        assert exit_lc.exit_status == EXIT_NO_EXIT_NEEDED
        assert exit_lc.can_execute_paper_exit is False


# ===================================================================
# 14. Corrupt order input does not crash
# ===================================================================
class TestCorruptInput:
    def test_corrupt_order_no_crash(self):
        ol = build_order_lifecycle(None)
        assert ol.order_id == ""
        assert ol.live_path_touched is False

    def test_corrupt_order_empty_dict(self):
        ol = build_order_lifecycle({})
        assert ol.order_status == "PENDING"

    def test_corrupt_order_non_dict(self):
        ol = build_order_lifecycle("corrupt")
        assert ol.order_id == ""


# ===================================================================
# 15. Corrupt position input does not crash
# ===================================================================
class TestCorruptPosition:
    def test_corrupt_position_no_crash(self):
        pl = build_position_lifecycle(None)
        assert pl.position_status == POSITION_NO_POSITION

    def test_corrupt_position_empty_dict(self):
        pl = build_position_lifecycle({})
        assert pl.position_status == POSITION_NO_POSITION

    def test_corrupt_position_non_dict(self):
        pl = build_position_lifecycle(123)
        assert pl.position_status == POSITION_INVALID
        assert pl.valid is False
        assert "CORRUPT_POSITION_INPUT" in pl.blockers

    def test_corrupt_position_report_invalid(self):
        report = build_paper_execution_lifecycle_report(
            positions=[123],
            monitor_status=MONITOR_FRESH,
            now=_NOW,
        )
        assert report.lifecycle_status == LIFECYCLE_INVALID
        assert report.paper_entry_allowed is False


# ===================================================================
# 16. Missing LTP does not fake exit
# ===================================================================
class TestMissingLTP:
    def test_no_ltp_blocks_exit(self):
        pos = build_position_lifecycle(BUY_POSITION, ltp=None)
        exit_lc = evaluate_exit_lifecycle(pos, ltp=None, now=_NOW)
        assert exit_lc.exit_status == EXIT_EXIT_BLOCKED
        assert "no_ltp_for_exit_evaluation" in exit_lc.blockers
        assert exit_lc.can_execute_paper_exit is False

    def test_report_without_ltp_map_does_not_crash(self):
        report = build_paper_execution_lifecycle_report(
            orders=[BUY_ORDER],
            positions=[BUY_POSITION],
            monitor_status=MONITOR_FRESH,
            now=_NOW,
            ltp_map={},
        )
        assert report.lifecycle_status is not None


# ===================================================================
# 17. Report is JSON serializable
# ===================================================================
class TestJSONSerialization:
    def test_report_json_serializable(self):
        report = build_paper_execution_lifecycle_report(now=_NOW)
        d = lifecycle_report_to_dict(report)
        raw = json.dumps(d, default=str)
        assert raw
        assert d["schema_version"] == CP9_VERSION

    def test_report_with_positions_serializable(self):
        report = build_paper_execution_lifecycle_report(
            orders=[BUY_ORDER],
            positions=[BUY_POSITION],
            monitor_status=MONITOR_FRESH,
            now=_NOW,
        )
        d = lifecycle_report_to_dict(report)
        raw = json.dumps(d, default=str)
        assert raw

    def test_decision_serializable(self):
        report = build_paper_execution_lifecycle_report(now=_NOW)
        d = decision_from_paper_execution_lifecycle(report)
        raw = json.dumps(d, default=str)
        assert raw


# ===================================================================
# 18. Decision schema integration blocks if monitor stale
# ===================================================================
class TestDecisionIntegration:
    def test_monitor_stale_blocks_decision(self):
        report = build_paper_execution_lifecycle_report(
            orders=[BUY_ORDER],
            positions=[BUY_POSITION],
            monitor_status=MONITOR_STALE,
            now=_NOW,
        )
        d = decision_from_paper_execution_lifecycle(report)
        assert d["allowed"] is False
        assert d["status"] == "BLOCKED"

    def test_no_position_does_not_allow_decision_without_upstream_gates(self):
        report = build_paper_execution_lifecycle_report(now=_NOW)
        d = decision_from_paper_execution_lifecycle(report)
        assert d["allowed"] is False
        assert d["status"] == "UNKNOWN"
        assert d["blocker_code"] == "UPSTREAM_RUNTIME_GATES_REQUIRED"

    def test_open_position_monitored_is_not_global_blocker_decision(self):
        report = build_paper_execution_lifecycle_report(
            orders=[BUY_ORDER],
            positions=[BUY_POSITION],
            monitor_status=MONITOR_FRESH,
            now=_NOW,
            ltp_map={"RELIANCE": 2520.0},
        )
        d = decision_from_paper_execution_lifecycle(report)
        assert report.lifecycle_status == LIFECYCLE_POSITION_OPEN_MONITORED
        assert d["allowed"] is False
        assert d["status"] == "UNKNOWN"
        assert d["blocker_code"] is None
        assert d["paper_entry_allowed"] is False

    def test_exit_required_blocks_decision(self):
        pos = build_position_lifecycle(BUY_POSITION, ltp=2440.0)
        exit_lc = evaluate_exit_lifecycle(pos, ltp=2440.0, now=_NOW)
        report = build_paper_execution_lifecycle_report(
            orders=[BUY_ORDER],
            positions=[BUY_POSITION],
            monitor_status=MONITOR_FRESH,
            now=_NOW,
            ltp_map={"RELIANCE": 2440.0},
        )
        d = decision_from_paper_execution_lifecycle(report)
        assert d["allowed"] is False
        assert d["status"] == "BLOCKED"


# ===================================================================
# 19. No broker/risk/Dhan/AgentBridge files changed
# ===================================================================
class TestImportSafety:
    def test_no_forbidden_imports(self):
        import app.paper_execution_lifecycle as pel
        bad = {"agent_bridge", "paper_broker", "risk_engine", "dhan_broker", "kill_switch"}
        for mod_name in bad:
            assert mod_name not in pel.__dict__, f"CP9 should not import {mod_name}"


# ===================================================================
# 20. Module never writes runtime data
# ===================================================================
class TestNoDataWrites:
    def test_no_files_written(self, tmp_path):
        import os
        before = set(os.listdir(tmp_path))
        report = build_paper_execution_lifecycle_report(now=_NOW)
        d = lifecycle_report_to_dict(report)
        _ = json.dumps(d, default=str)
        after = set(os.listdir(tmp_path))
        assert before == after


# ===================================================================
# 21. Module never imports Dhan broker/paper broker for execution
# ===================================================================
class TestNoExecutionImports:
    def test_no_dhan_or_paper_broker_import(self):
        import app.paper_execution_lifecycle as pel
        mod_names = dir(pel)
        assert "paper_broker" not in mod_names
        assert "dhan_broker" not in mod_names


# ===================================================================
# 22. can_execute_live_exit always false
# ===================================================================
class TestLiveExitGuarantee:
    def test_live_exit_always_false(self):
        pos = build_position_lifecycle(BUY_POSITION, ltp=2440.0)
        exit_lc = evaluate_exit_lifecycle(pos, ltp=2440.0, now=_NOW)
        assert exit_lc.can_execute_live_exit is False

    def test_live_exit_false_on_all_exit_paths(self):
        scenarios = [
            {"ltp": 2440.0, "reason": "SL_HIT"},
            {"ltp": 2610.0, "reason": "TARGET_HIT"},
            {"ltp": None, "reason": "BLOCKED"},
        ]
        for s in scenarios:
            pos = build_position_lifecycle(BUY_POSITION, ltp=s["ltp"])
            exit_lc = evaluate_exit_lifecycle(pos, ltp=s["ltp"], now=_NOW, eod_required=True)
            assert exit_lc.can_execute_live_exit is False

    def test_lifecycle_report_guarantee(self):
        report = build_paper_execution_lifecycle_report(
            orders=[BUY_ORDER],
            positions=[BUY_POSITION],
            monitor_status=MONITOR_FRESH,
            now=_NOW,
        )
        assert report.paper_exit_allowed is False
        assert report.paper_entry_allowed is False


# ===================================================================
# 23. Monitor heartbeat missing returns HEARTBEAT_MISSING
# ===================================================================
class TestMonitorHeartbeatMissing:
    def test_heartbeat_missing(self):
        ml = build_fast_monitor_lifecycle(None, positions=[BUY_POSITION], now=_NOW)
        assert ml.monitor_status == MONITOR_HEARTBEAT_MISSING
        assert "heartbeat_data_missing" in ml.blockers

    def test_heartbeat_missing_from_empty_dict(self):
        ml = build_fast_monitor_lifecycle({}, positions=[BUY_POSITION], now=_NOW)
        assert ml.monitor_status in (MONITOR_HEARTBEAT_MISSING, MONITOR_FAST_MONITOR_STALE)


# ===================================================================
# 24. No exit needed when LTP within SL/target
# ===================================================================
class TestNoExitNeeded:
    def test_ltp_within_range_no_exit(self):
        pos = build_position_lifecycle(BUY_POSITION, ltp=2520.0)
        exit_lc = evaluate_exit_lifecycle(pos, ltp=2520.0, now=_NOW)
        assert exit_lc.exit_status == EXIT_NO_EXIT_NEEDED
        assert exit_lc.can_execute_paper_exit is False

    def test_no_exit_when_no_sl_target(self):
        no_sl_pos = {**BUY_POSITION, "stop_loss": None, "target": None}
        pos = build_position_lifecycle(no_sl_pos, ltp=2520.0)
        exit_lc = evaluate_exit_lifecycle(pos, ltp=2520.0, now=_NOW)
        assert exit_lc.exit_status == EXIT_NO_EXIT_NEEDED
        assert "no_stop_loss_defined" in exit_lc.warnings
        assert "no_target_defined" in exit_lc.warnings


# ===================================================================
# 25. Exit lifecycle builds from dict directly
# ===================================================================
class TestExitFromDict:
    def test_exit_from_dict(self):
        exit_lc = evaluate_exit_lifecycle(BUY_POSITION, ltp=2440.0, now=_NOW)
        assert exit_lc.exit_status == "SL_HIT"
        assert exit_lc.can_execute_paper_exit is True

    def test_exit_from_none(self):
        exit_lc = evaluate_exit_lifecycle(None, now=_NOW)
        assert exit_lc.exit_status == EXIT_NO_EXIT_NEEDED


# ===================================================================
# 26. Clear lifecycle: exited position → report EXITED_CLEAN
# ===================================================================
class TestExitedClean:
    def test_exited_clean_report(self):
        exited_pos = [{**BUY_POSITION, "status": "EXITED"}]
        report = build_paper_execution_lifecycle_report(
            orders=[BUY_ORDER],
            positions=exited_pos,
            monitor_status={"open_positions_count": 0},
            now=_NOW,
        )
        assert report.lifecycle_status == LIFECYCLE_EXITED_CLEAN
        assert report.lifecycle_status != LIFECYCLE_INVALID
        assert report.monitor_lifecycle.monitor_status == MONITOR_NO_OPEN_POSITIONS
        assert not any(str(blocker).startswith("unknown_monitor_status") for blocker in report.blockers)
        assert report.paper_entry_allowed is False
        assert report.primary_blocker == "UPSTREAM_RUNTIME_GATES_REQUIRED"
