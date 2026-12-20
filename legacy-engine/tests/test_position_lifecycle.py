from copy import deepcopy
from datetime import datetime, timedelta, timezone

import pytest

from app.position_lifecycle import (
    is_active_status,
    is_terminal_status,
    lifecycle_diagnostics,
    normalize_status,
    position_key,
    safe_float,
    safe_str,
)


def _pos(**kw):
    base = {
        "symbol": "RELIANCE",
        "direction": "BUY",
        "status": "OPEN",
        "entry_price": 100.0,
        "quantity": 10,
        "order_id": "ORD001",
        "opened_at": "2026-06-12T09:15:00+00:00",
    }
    base.update(kw)
    return base


def _order(**kw):
    base = {
        "order_id": "ORD001",
        "symbol": "RELIANCE",
        "direction": "BUY",
        "status": "OPEN",
        "quantity": 10,
    }
    base.update(kw)
    return base


CURRENT_TIME = "2026-06-12T15:30:00+00:00"


# --- utility functions ---

class TestSafeFloat:
    def test_valid(self):
        assert safe_float("3.14") == 3.14
        assert safe_float(42) == 42.0
        assert safe_float(0) == 0.0

    def test_none_empty(self):
        assert safe_float(None) == 0.0
        assert safe_float("") == 0.0

    def test_invalid(self):
        assert safe_float("abc") == 0.0
        assert safe_float({}) == 0.0

    def test_custom_default(self):
        assert safe_float(None, default=-1.0) == -1.0
        assert safe_float("abc", default=5.0) == 5.0


class TestSafeStr:
    def test_valid(self):
        assert safe_str("hello") == "hello"
        assert safe_str(123) == "123"

    def test_none(self):
        assert safe_str(None) == ""

    def test_custom_default(self):
        assert safe_str(None, default="N/A") == "N/A"


class TestNormalizeStatus:
    def test_normalizes(self):
        assert normalize_status("OPEN") == "OPEN"
        assert normalize_status("open") == "OPEN"
        assert normalize_status(" Exit_Pending ") == "EXIT_PENDING"

    def test_none_empty(self):
        assert normalize_status(None) == ""
        assert normalize_status("") == ""


class TestIsActiveStatus:
    def test_active_statuses(self):
        assert is_active_status("OPEN") is True
        assert is_active_status("EXIT_PENDING") is True
        assert is_active_status("PENDING_ENTRY") is True

    def test_non_active(self):
        assert is_active_status("CLOSED") is False
        assert is_active_status("FORCE_CLOSED") is False
        assert is_active_status("REJECTED") is False
        assert is_active_status("") is False
        assert is_active_status(None) is False


class TestIsTerminalStatus:
    def test_terminal_statuses(self):
        assert is_terminal_status("CLOSED") is True
        assert is_terminal_status("FORCE_CLOSED") is True
        assert is_terminal_status("REJECTED") is True
        assert is_terminal_status("CANCELLED") is True
        assert is_terminal_status("STALE_CLEARED") is True

    def test_non_terminal(self):
        assert is_terminal_status("OPEN") is False
        assert is_terminal_status("EXIT_PENDING") is False
        assert is_terminal_status("") is False
        assert is_terminal_status(None) is False


class TestPositionKey:
    def test_symbol_and_direction(self):
        p = _pos(symbol="RELIANCE", direction="BUY")
        assert position_key(p) == "RELIANCE|BUY"

    def test_with_strategy_id(self):
        p = _pos(symbol="RELIANCE", direction="BUY", strategy_id="SMART_001")
        assert position_key(p) == "RELIANCE|BUY|SMART_001"

    def test_with_playbook(self):
        p = _pos(symbol="RELIANCE", direction="BUY", playbook="PB_ALPHA")
        assert position_key(p) == "RELIANCE|BUY|PB_ALPHA"

    def test_with_strategy(self):
        p = _pos(symbol="RELIANCE", direction="BUY", strategy="MOMENTUM")
        assert position_key(p) == "RELIANCE|BUY|MOMENTUM"


# --- lifecycle_diagnostics: empty / healthy ---

class TestLifecycleEmptyInputs:
    def test_empty_inputs_healthy(self):
        result = lifecycle_diagnostics(
            positions=[], orders=[], journal={}, current_time=CURRENT_TIME
        )
        assert result["healthy"] is True
        assert result["status"] == "OK"
        assert result["reasons"] == []
        assert result["summary"]["positions_count"] == 0
        assert result["summary"]["orders_count"] == 0

    def test_none_inputs_healthy(self):
        result = lifecycle_diagnostics(
            positions=None, orders=None, journal=None, current_time=CURRENT_TIME
        )
        assert result["healthy"] is True
        assert result["status"] == "OK"


# --- orphan positions ---

class TestOrphanPosition:
    def test_orphan_position_detected(self):
        positions = [_pos(status="OPEN", order_id="ORD_MISSING")]
        orders = [_order(order_id="ORD001")]
        result = lifecycle_diagnostics(
            positions=positions, orders=orders, current_time=CURRENT_TIME
        )
        assert result["healthy"] is False
        assert result["status"] == "BLOCKING"
        assert len(result["checks"]["orphan_positions"]) == 1
        assert result["checks"]["orphan_positions"][0]["order_id"] == "ORD_MISSING"

    def test_non_orphan_ok(self):
        recent = "2026-06-12T15:25:00+00:00"
        positions = [_pos(status="OPEN", order_id="ORD001", opened_at=recent)]
        orders = [_order(order_id="ORD001")]
        result = lifecycle_diagnostics(
            positions=positions, orders=orders, current_time=CURRENT_TIME
        )
        assert result["healthy"] is True
        assert len(result["checks"]["orphan_positions"]) == 0


# --- orphan orders ---

class TestOrphanOrder:
    def test_orphan_order_detected(self):
        recent = "2026-06-12T15:25:00+00:00"
        positions = [_pos(status="OPEN", order_id="ORD001", opened_at=recent)]
        orders = [
            _order(order_id="ORD001"),
            {"order_id": "ORD_EXTRA", "position_id": "POS_MISSING", "symbol": "RELIANCE"},
        ]
        result = lifecycle_diagnostics(
            positions=positions, orders=orders, current_time=CURRENT_TIME
        )
        assert result["healthy"] is False
        assert result["status"] == "WARNING"
        assert len(result["checks"]["orphan_orders"]) == 1

    def test_order_without_ids_not_flagged(self):
        orders = [{"symbol": "RELIANCE", "status": "OPEN"}]
        result = lifecycle_diagnostics(
            positions=[_pos()], orders=orders, current_time=CURRENT_TIME
        )
        assert len(result["checks"]["orphan_orders"]) == 0


# --- duplicate active positions ---

class TestDuplicateActive:
    def test_duplicate_active_detected(self):
        positions = [
            _pos(symbol="RELIANCE", direction="BUY", order_id="ORD001"),
            _pos(symbol="RELIANCE", direction="BUY", order_id="ORD002"),
        ]
        orders = [_order(order_id="ORD001"), _order(order_id="ORD002")]
        result = lifecycle_diagnostics(
            positions=positions, orders=orders, current_time=CURRENT_TIME
        )
        assert result["healthy"] is False
        assert result["status"] == "BLOCKING"
        assert len(result["checks"]["duplicate_active_positions"]) == 1
        dup = result["checks"]["duplicate_active_positions"][0]
        assert dup["key"] == "RELIANCE|BUY"
        assert dup["count"] == 2

    def test_duplicate_active_with_strategy_distinct(self):
        positions = [
            _pos(symbol="RELIANCE", direction="BUY", strategy="MOMENTUM", order_id="ORD001"),
            _pos(symbol="RELIANCE", direction="BUY", strategy="ALPHA", order_id="ORD002"),
        ]
        orders = [_order(order_id="ORD001"), _order(order_id="ORD002")]
        result = lifecycle_diagnostics(
            positions=positions, orders=orders, current_time=CURRENT_TIME
        )
        assert len(result["checks"]["duplicate_active_positions"]) == 0


# --- duplicate closed positions ---

class TestDuplicateClosed:
    def test_duplicate_closed_detected(self):
        positions = [
            _pos(
                status="CLOSED",
                position_id="POS001",
                order_id="ORD001",
                closed_at="2026-06-12T15:00:00+00:00",
            ),
            _pos(
                status="CLOSED",
                position_id="POS001",
                order_id="ORD001",
                closed_at="2026-06-12T15:05:00+00:00",
            ),
        ]
        orders = [_order(order_id="ORD001")]
        result = lifecycle_diagnostics(
            positions=positions, orders=orders, current_time=CURRENT_TIME
        )
        assert result["status"] == "WARNING"
        assert len(result["checks"]["duplicate_closed_positions"]) == 1
        dup = result["checks"]["duplicate_closed_positions"][0]
        assert dup["count"] == 2
        assert len(dup["unique_close_times"]) == 2

    def test_same_close_time_not_duplicate(self):
        positions = [
            _pos(
                status="CLOSED",
                position_id="POS001",
                order_id="ORD001",
                closed_at="2026-06-12T15:00:00+00:00",
            ),
            _pos(
                status="CLOSED",
                position_id="POS001",
                order_id="ORD001",
                closed_at="2026-06-12T15:00:00+00:00",
            ),
        ]
        orders = [_order(order_id="ORD001")]
        result = lifecycle_diagnostics(
            positions=positions, orders=orders, current_time=CURRENT_TIME
        )
        assert len(result["checks"]["duplicate_closed_positions"]) == 0


# --- stale open positions ---

class TestStaleOpen:
    def test_stale_open_detected(self):
        old_time = "2026-06-11T09:00:00+00:00"
        positions = [_pos(status="OPEN", order_id="ORD001", opened_at=old_time)]
        orders = [_order(order_id="ORD001")]
        result = lifecycle_diagnostics(
            positions=positions,
            orders=orders,
            current_time=CURRENT_TIME,
            stale_open_seconds=3600,
        )
        assert result["healthy"] is False
        assert result["status"] == "BLOCKING"
        assert len(result["checks"]["stale_open_positions"]) == 1
        stale = result["checks"]["stale_open_positions"][0]
        assert stale["order_id"] == "ORD001"
        assert stale["age_seconds"] > 3600

    def test_fresh_open_not_stale(self):
        fresh_time = "2026-06-12T15:25:00+00:00"
        positions = [_pos(status="OPEN", order_id="ORD001", opened_at=fresh_time)]
        orders = [_order(order_id="ORD001")]
        result = lifecycle_diagnostics(
            positions=positions,
            orders=orders,
            current_time=CURRENT_TIME,
            stale_open_seconds=3600,
        )
        assert len(result["checks"]["stale_open_positions"]) == 0


# --- stale exit pending ---

class TestStaleExitPending:
    def test_stale_exit_pending_detected(self):
        old_time = "2026-06-12T10:00:00+00:00"
        positions = [
            _pos(
                status="EXIT_PENDING",
                order_id="ORD001",
                updated_at=old_time,
            )
        ]
        orders = [_order(order_id="ORD001")]
        result = lifecycle_diagnostics(
            positions=positions,
            orders=orders,
            current_time=CURRENT_TIME,
            stale_exit_pending_seconds=1800,
        )
        assert result["status"] == "WARNING"
        assert len(result["checks"]["stale_exit_pending_positions"]) == 1

    def test_fresh_exit_pending_not_stale(self):
        fresh_time = "2026-06-12T15:20:00+00:00"
        positions = [
            _pos(
                status="EXIT_PENDING",
                order_id="ORD001",
                updated_at=fresh_time,
            )
        ]
        orders = [_order(order_id="ORD001")]
        result = lifecycle_diagnostics(
            positions=positions,
            orders=orders,
            current_time=CURRENT_TIME,
            stale_exit_pending_seconds=1800,
        )
        assert len(result["checks"]["stale_exit_pending_positions"]) == 0


# --- pending journal ---

class TestPendingJournal:
    def test_pending_journal_not_committed(self):
        journal = {"entry1": {"order_id": "ORD001", "status": "PENDING"}}
        orders = [_order(order_id="ORD001")]
        result = lifecycle_diagnostics(
            positions=[_pos()],
            orders=orders,
            journal=journal,
            current_time=CURRENT_TIME,
        )
        assert result["healthy"] is False
        assert result["status"] == "BLOCKING"
        assert len(result["checks"]["pending_journal_entries"]) == 1
        assert result["checks"]["pending_journal_entries"][0]["journal_key"] == "entry1"


# --- committed journal missing state ---

class TestCommittedJournalMissing:
    def test_committed_journal_missing_state_detected(self):
        journal = {
            "entry1": {
                "order_id": "ORD_MISSING",
                "position_id": "POS_MISSING",
                "status": "COMMITTED",
            }
        }
        positions = [_pos(order_id="ORD001")]
        orders = [_order(order_id="ORD001")]
        result = lifecycle_diagnostics(
            positions=positions,
            orders=orders,
            journal=journal,
            current_time=CURRENT_TIME,
        )
        assert result["healthy"] is False
        assert result["status"] == "BLOCKING"
        assert len(result["checks"]["journal_inconsistencies"]) >= 1

    def test_committed_journal_matching_state_ok(self):
        journal = {
            "entry1": {
                "order_id": "ORD001",
                "position_id": "ORD001",
                "status": "COMMITTED",
            }
        }
        positions = [_pos(order_id="ORD001")]
        orders = [_order(order_id="ORD001")]
        result = lifecycle_diagnostics(
            positions=positions,
            orders=orders,
            journal=journal,
            current_time=CURRENT_TIME,
        )
        assert len(result["checks"]["journal_inconsistencies"]) == 0


# --- double charges risk ---

class TestDoubleCharges:
    def test_double_charges_risk_detected(self):
        positions = [
            _pos(
                status="CLOSED",
                order_id="ORD001",
                charges_model_version="v1",
                paper_charges=10.0,
                closed_at="2026-06-12T15:00:00+00:00",
            ),
            _pos(
                status="CLOSED",
                order_id="ORD001",
                charges_model_version="v1",
                paper_charges=12.0,
                closed_at="2026-06-12T15:05:00+00:00",
            ),
        ]
        orders = [_order(order_id="ORD001")]
        result = lifecycle_diagnostics(
            positions=positions, orders=orders, current_time=CURRENT_TIME
        )
        assert result["status"] == "WARNING"
        assert len(result["checks"]["charges_double_count_risk"]) == 1
        assert result["checks"]["charges_double_count_risk"][0]["count"] == 2


# --- daily_state_double_update_risk ---

class TestDailyStateDoubleUpdate:
    def test_daily_state_double_update_risk_from_duplicate_close(self):
        positions = [
            _pos(
                status="CLOSED",
                position_id="POS001",
                order_id="ORD001",
                closed_at="2026-06-12T15:00:00+00:00",
            ),
            _pos(
                status="CLOSED",
                position_id="POS001",
                order_id="ORD001",
                closed_at="2026-06-12T15:05:00+00:00",
            ),
        ]
        orders = [_order(order_id="ORD001")]
        result = lifecycle_diagnostics(
            positions=positions, orders=orders, current_time=CURRENT_TIME
        )
        assert result["checks"]["daily_state_double_update_risk"] is True

    def test_daily_state_double_update_risk_from_double_charges(self):
        positions = [
            _pos(
                status="CLOSED",
                order_id="ORD001",
                charges_model_version="v1",
                paper_charges=10.0,
                closed_at="2026-06-12T15:00:00+00:00",
            ),
            _pos(
                status="CLOSED",
                order_id="ORD001",
                charges_model_version="v1",
                paper_charges=12.0,
                closed_at="2026-06-12T15:00:00+00:00",
            ),
        ]
        orders = [_order(order_id="ORD001")]
        result = lifecycle_diagnostics(
            positions=positions, orders=orders, current_time=CURRENT_TIME
        )
        assert result["checks"]["daily_state_double_update_risk"] is True

    def test_no_double_update_risk(self):
        positions = [_pos(status="OPEN", order_id="ORD001")]
        orders = [_order(order_id="ORD001")]
        result = lifecycle_diagnostics(
            positions=positions, orders=orders, current_time=CURRENT_TIME
        )
        assert result["checks"]["daily_state_double_update_risk"] is False


# --- corrupted / malformed inputs ---

class TestCorruptedInputs:
    def test_malformed_positions_do_not_crash(self):
        positions = [None, "bad_string", {}, {"symbol": "RELIANCE"}]
        result = lifecycle_diagnostics(
            positions=positions, orders=[], current_time=CURRENT_TIME
        )
        assert isinstance(result, dict)
        assert "healthy" in result
        assert "checks" in result
        assert "summary" in result
        assert result["summary"]["positions_count"] == 4

    def test_malformed_orders_do_not_crash(self):
        orders = [None, "bad_string", {}]
        result = lifecycle_diagnostics(
            positions=[_pos()], orders=orders, current_time=CURRENT_TIME
        )
        assert isinstance(result, dict)

    def test_malformed_journal_do_not_crash(self):
        journal = {"key1": None, "key2": "bad_string", "key3": {}}
        result = lifecycle_diagnostics(
            positions=[_pos()], orders=[_order()], journal=journal, current_time=CURRENT_TIME
        )
        assert isinstance(result, dict)

    def test_unknown_status_not_crash(self):
        positions = [_pos(status="UNKNOWN_STATUS")]
        result = lifecycle_diagnostics(
            positions=positions, orders=[], current_time=CURRENT_TIME
        )
        assert isinstance(result, dict)
        assert result["summary"]["active_count"] == 0
        assert result["summary"]["terminal_count"] == 0


# --- no mutation ---

class TestNoMutation:
    def test_does_not_mutate_inputs(self):
        positions = [
            _pos(status="OPEN", order_id="ORD001"),
            _pos(status="OPEN", order_id="ORD002"),
        ]
        orders = [_order(order_id="ORD001")]
        orig_positions = deepcopy(positions)
        orig_orders = deepcopy(orders)

        lifecycle_diagnostics(
            positions=positions, orders=orders, current_time=CURRENT_TIME
        )

        assert positions == orig_positions
        assert orders == orig_orders

    def test_does_not_mutate_journal(self):
        journal = {"entry1": {"order_id": "ORD001", "status": "PENDING"}}
        orig_journal = deepcopy(journal)

        lifecycle_diagnostics(
            positions=[_pos()], orders=[_order()], journal=journal, current_time=CURRENT_TIME
        )

        assert journal == orig_journal


# --- position_state_machine_health integration ---

class TestPositionManagerIntegration:
    def test_state_machine_health_includes_lifecycle_diagnostics(self, monkeypatch):
        monkeypatch.setattr(
            "app.position_manager.read_json",
            lambda name, default=None: [
                {"symbol": "RELIANCE", "direction": "BUY", "status": "OPEN", "order_id": "ORD001", "entry_price": 100.0, "quantity": 10, "opened_at": "2026-06-12T09:15:00+00:00"},
            ] if name == "positions.json" else (
                [{"order_id": "ORD001", "symbol": "RELIANCE", "status": "OPEN"}] if name == "orders.json" else {}
            ),
        )

        from app.position_manager import position_state_machine_health
        result = position_state_machine_health()

        assert "lifecycle_diagnostics" in result
        lc = result["lifecycle_diagnostics"]
        assert isinstance(lc, dict)
        assert "healthy" in lc
        assert "checks" in lc
        assert "reasons" in lc

    def test_state_machine_health_includes_lifecycle_with_orphan(self, monkeypatch):
        monkeypatch.setattr(
            "app.position_manager.read_json",
            lambda name, default=None: [
                {"symbol": "RELIANCE", "direction": "BUY", "status": "OPEN", "order_id": "ORD_MISSING", "entry_price": 100.0, "quantity": 10, "opened_at": "2026-06-12T09:15:00+00:00"},
            ] if name == "positions.json" else (
                [{"order_id": "ORD001", "symbol": "RELIANCE", "status": "OPEN"}] if name == "orders.json" else {}
            ),
        )

        from app.position_manager import position_state_machine_health
        result = position_state_machine_health()

        assert "lifecycle_diagnostics" in result
        lc = result["lifecycle_diagnostics"]
        assert len(lc["checks"]["orphan_positions"]) == 1
        assert lc["healthy"] is False

    def test_state_machine_health_lifecycle_handles_read_failure(self, monkeypatch):
        def failing_read(name, default=None):
            raise IOError("read error")
        monkeypatch.setattr("app.position_manager.read_json", failing_read)

        from app.position_manager import position_state_machine_health
        result = position_state_machine_health()

        assert "lifecycle_diagnostics" in result
        lc = result["lifecycle_diagnostics"]
        assert lc.get("error") is True or lc["healthy"] is False


class TestExecutionQualityAuditStaleMatchedOrder:

    def test_execution_quality_audit_does_not_reuse_previous_matched_order(self, monkeypatch):
        from app.position_manager import update_positions

        fixed_now = datetime(2026, 6, 12, 15, 30, 0, tzinfo=timezone.utc)

        pos1 = {
            "symbol": "RELIANCE",
            "direction": "BUY",
            "status": "OPEN",
            "entry_price": 100.0,
            "quantity": 10,
            "order_id": "ORD001",
            "stop_loss": 95.0,
            "target": 110.0,
            "opened_at": "2026-06-12T09:15:00+00:00",
            "max_expected_loss": 50.0,
            "risk_per_share": 5.0,
        }

        pos2 = {
            "symbol": "INFY",
            "direction": "BUY",
            "status": "OPEN",
            "entry_price": 100.0,
            "quantity": 10,
            "order_id": "ORD999",
            "stop_loss": 95.0,
            "target": 110.0,
            "opened_at": "2026-06-12T09:15:00+00:00",
            "max_expected_loss": 50.0,
            "risk_per_share": 5.0,
        }

        orders = [
            {"order_id": "ORD001", "symbol": "RELIANCE", "direction": "BUY", "status": "OPEN", "quantity": 10},
        ]

        snapshot_results = {}

        def mock_snapshot(order=None, position=None, candidate=None, close_context=None):
            sid = (position or {}).get("order_id", "unknown")
            result = {
                "model_version": "EXECUTION_QUALITY_AUDIT_V1",
                "symbol": (position or {}).get("symbol", ""),
                "matched_order_id": (order or {}).get("order_id") if order is not None else None,
                "_src_position_id": sid,
            }
            snapshot_results[sid] = result
            return result

        def mock_read_json(name, default=None):
            if name == "positions.json":
                return [pos1, pos2]
            if name == "orders.json":
                return orders
            if name == "daily_state.json":
                return {"trades": 0, "realized_pnl": 0.0, "gross_realized_pnl": 0.0, "net_realized_pnl": 0.0, "paper_charges_total": 0.0}
            if name == "dhan_ltp_cache.json":
                now = datetime.now(timezone.utc).isoformat()
                return {
                    "timestamp": now,
                    "prices": {"RELIANCE": 95.0, "INFY": 95.0},
                    "price_timestamps": {"RELIANCE": now, "INFY": now},
                }
            if name == "dhan_candle_cache.json":
                return {}
            return default

        def mock_write_json(name, data):
            pass

        def mock_append_json(name, data):
            pass

        def mock_exit_decision(position, latest_ltp, **kw):
            return {
                "exit_reason": "STOP_LOSS",
                "exit_trigger_price": latest_ltp,
                "exit_fill_price": latest_ltp,
                "stop_loss_enforced": True,
                "last_sl_check_at": fixed_now.isoformat(),
                "last_sl_check_source": "LTP",
                "last_sl_check_status": "CHECKED",
                "price_source_fresh": True,
                "ltp_fresh": True,
                "candle_fresh": False,
                "slippage_from_stop": 0.0,
                "stop_loss_gap_amount": 0.0,
                "projected_loss_at_trigger": 50.0,
                "projected_slippage_from_stop": 0.0,
                "slippage_breach": False,
                "emergency_exit_triggered": False,
                "actual_loss": 50.0,
            }

        monkeypatch.setattr("app.position_manager.read_json", mock_read_json)
        monkeypatch.setattr("app.position_manager.write_json", mock_write_json)
        monkeypatch.setattr("app.position_manager.append_json", mock_append_json)
        monkeypatch.setattr("app.position_manager.trade", lambda *a, **kw: None)
        monkeypatch.setattr("app.position_manager.audit", lambda *a, **kw: None)
        monkeypatch.setattr("app.position_manager._exit_decision", mock_exit_decision)
        monkeypatch.setattr("app.position_manager.apply_charges_to_pnl", lambda *a, **kw: {
            "gross_pnl": 50.0, "paper_charges": 2.5, "net_pnl": 47.5,
            "pnl_basis": "NET_AFTER_PAPER_CHARGES",
            "charges_model_version": "v4",
            "charges_breakdown": {"brokerage": 2.5},
        })
        monkeypatch.setattr("app.execution_quality.execution_quality_snapshot", mock_snapshot)

        received = datetime.now(timezone.utc)
        event = received - timedelta(seconds=1)
        exit_quotes = {
            symbol: {
                "symbol": symbol,
                "price": 95.0,
                "evidence_type": "LTP",
                "disagreement_status": "CONSENSUS_OK",
                "source": "OFFLINE_FIXTURE",
                "event_timestamp": event.isoformat(),
                "received_timestamp": received.isoformat(),
                "event_timestamp_source": "OFFLINE_FIXTURE_EVENT_TIME",
                "event_timestamp_ambiguous": False,
                "evidence_id": f"fixture:{symbol}:{event.isoformat()}",
                "freshness": True,
                "use_allowed_for_normal_exit": True,
            }
            for symbol in ("RELIANCE", "INFY")
        }
        result = update_positions(
            prices={"RELIANCE": 95.0, "INFY": 95.0},
            exit_quotes=exit_quotes,
        )

        assert len(result["closed_positions"]) == 2

        pos1_closed = [p for p in result["closed_positions"] if p["order_id"] == "ORD001"][0]
        pos2_closed = [p for p in result["closed_positions"] if p["order_id"] == "ORD999"][0]

        assert "execution_quality_audit" in pos1_closed
        assert "execution_quality_audit" in pos2_closed
        assert "execution_quality_audit_error" not in pos1_closed
        assert "execution_quality_audit_error" not in pos2_closed

        order1 = [o for o in orders if o["order_id"] == "ORD001"][0]
        assert "execution_quality_audit" in order1

        # The matched order (ORD001) must share the same audit object as position 1
        assert order1["execution_quality_audit"] is pos1_closed["execution_quality_audit"]

        # Position 2's audit must be a different object (no cross-contamination)
        assert order1["execution_quality_audit"] is not pos2_closed["execution_quality_audit"]

        # Verify position 2 had no matched order
        assert pos2_closed["execution_quality_audit"]["matched_order_id"] is None

        # Verify order 1's audit identifies position 1 as the source
        assert pos1_closed["execution_quality_audit"]["_src_position_id"] == "ORD001"

        # Verify position 2's audit identifies position 2 as the source
        assert pos2_closed["execution_quality_audit"]["_src_position_id"] == "ORD999"

        # Verify no unrelated order was touched
        assert order1["execution_quality_audit"]["matched_order_id"] == "ORD001"
        assert order1["execution_quality_audit"]["symbol"] == "RELIANCE"

        self._snapshot_results = snapshot_results
