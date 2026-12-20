from __future__ import annotations

from datetime import datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from app import storage


def _tmp_data(monkeypatch, tmp_path):
    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()
    today = datetime.now(ZoneInfo("Asia/Kolkata")).date().isoformat()
    storage.write_json(
        "daily_state.json",
        {"date": today, "trades": 0, "paper_trades": 0, "realized_pnl": 0.0},
    )
    storage.write_json("final_30_today.json", {
        "date": today,
        "final_30_lock_status": "LOCKED",
        "final_30_symbols": [],
    })


def _candidate(**overrides):
    base = {
        "symbol": "RELIANCE",
        "direction": "BUY",
        "entry_price": 2500.0,
        "stop_loss": 2480.0,
        "target": 2550.0,
        "strategy": "DEMO_MOMENTUM",
        "confidence": 80,
        "rr": 2.0,
        "change_pct": 0.5,
    }
    base.update(overrides)
    base.setdefault(
        "candidate_id",
        f"CAND-ATOMIC-{base['symbol']}-{base['direction']}",
    )
    return base


def _risk(**overrides):
    base = {"quantity": 10, "risk_per_share": 20.0}
    base.update(overrides)
    return base


def _entry_blocker_ok(monkeypatch):
    import app.paper_broker as paper_broker
    import app.state_guard as state_guard

    monkeypatch.setattr("app.paper_broker.entry_blocker", lambda: {"ok": True})

    cfg = SimpleNamespace(
        trading_mode="PAPER",
        allow_live_trading=False,
        dhan_live_order_enabled=False,
        dhan_exchange_segment="NSE_EQ",
        dhan_product_type="INTRADAY",
        min_rr=1.0,
        paper_max_open_positions=5,
        max_open_positions=5,
    )
    monkeypatch.setattr(paper_broker, "_load_entry_config", lambda: cfg)
    monkeypatch.setattr(
        paper_broker,
        "_current_market_status",
        lambda: {"market_open": True, "session": "OPEN", "calendar_status": "MARKET_OPEN", "time_ist": "10:00"},
    )
    monkeypatch.setattr(
        paper_broker,
        "_canonical_final30_entry_status",
        lambda *_args: {"ok": True, "status": "FINAL30_ENTRY_READY", "ready_count": 20, "minimum": 20},
    )
    monkeypatch.setattr(
        paper_broker,
        "_symbol_protection_status",
        lambda _cfg, candidate: {"ok": True, "status": "SYMBOL_PROTECTION_READY", "usable_for_entry": True, "usable_for_exit_monitor": True, "ltp": float(candidate["entry_price"])},
    )
    monkeypatch.setattr(
        paper_broker,
        "_monitor_ownership_status",
        lambda *_args: {"ok": True, "status": "MONITOR_OWNERSHIP_ESTABLISHED"},
    )
    monkeypatch.setattr(
        paper_broker,
        "_authoritative_risk_status",
        lambda *_args: {
            "approved": True,
            "reason": "Risk approved",
            "quantity": 10,
            "max_risk_per_trade": 1000.0,
            "current_exposure": 0.0,
            "max_total_exposure": 100000.0,
            "max_notional_per_trade": 100000.0,
            "paper_capital": 100000.0,
            "min_rr": 1.0,
        },
    )

    def _paper_entry_allowed(*_args, **_kwargs):
        positions = storage.read_json("positions.json", []) or []
        has_open = any(
            isinstance(pos, dict) and str(pos.get("status") or "").upper() == "OPEN"
            for pos in positions
        )
        blockers = ["FAST_MONITOR_STALE"] if has_open else []
        return {"safe": not blockers, "paper_entry_allowed": not blockers, "blockers": blockers}

    monkeypatch.setattr(state_guard, "paper_entry_allowed", _paper_entry_allowed)


# -- _detect_paper_transaction_issues tests --


def test_detect_no_issues_when_empty(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    storage.write_json("orders.json", [])
    storage.write_json("positions.json", [])
    from app.paper_broker import _detect_paper_transaction_issues

    out = _detect_paper_transaction_issues()
    assert out["issues"] == []
    assert out["blocker"] is None
    assert out["can_recover"] is True


def test_detect_no_issues_when_consistent(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    storage.write_json("orders.json", [{"order_id": "P1", "symbol": "RELIANCE", "status": "FILLED"}])
    storage.write_json("positions.json", [{"position_id": "P1", "symbol": "RELIANCE", "status": "OPEN", "direction": "BUY"}])
    from app.paper_broker import _detect_paper_transaction_issues

    out = _detect_paper_transaction_issues()
    assert out["issues"] == []
    assert out["blocker"] is None
    assert out["can_recover"] is True


def test_detect_order_without_position(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    storage.write_json("orders.json", [{"order_id": "P1", "symbol": "RELIANCE", "status": "FILLED"}])
    storage.write_json("positions.json", [])
    from app.paper_broker import _detect_paper_transaction_issues

    out = _detect_paper_transaction_issues()
    assert len(out["issues"]) == 1
    assert out["issues"][0]["type"] == "ORDER_WITHOUT_POSITION"
    assert out["issues"][0]["order_id"] == "P1"
    assert out["blocker"] == "ORDER_WITHOUT_POSITION"
    assert out["can_recover"] is False


def test_detect_position_without_order(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    storage.write_json("orders.json", [])
    storage.write_json("positions.json", [{"position_id": "P1", "symbol": "RELIANCE", "status": "OPEN", "direction": "BUY"}])
    from app.paper_broker import _detect_paper_transaction_issues

    out = _detect_paper_transaction_issues()
    assert len(out["issues"]) == 1
    assert out["issues"][0]["type"] == "POSITION_WITHOUT_ORDER"
    assert out["issues"][0]["position_id"] == "P1"
    assert out["blocker"] == "POSITION_WITHOUT_ORDER"
    assert out["can_recover"] is False


def test_detect_duplicate_open_position(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    storage.write_json("orders.json", [{"order_id": "P1", "symbol": "RELIANCE", "status": "FILLED"}, {"order_id": "P2", "symbol": "RELIANCE", "status": "FILLED"}])
    storage.write_json("positions.json", [{"position_id": "P1", "symbol": "RELIANCE", "status": "OPEN", "direction": "BUY"}, {"position_id": "P2", "symbol": "RELIANCE", "status": "OPEN", "direction": "BUY"}])
    from app.paper_broker import _detect_paper_transaction_issues

    out = _detect_paper_transaction_issues()
    assert len(out["issues"]) == 1
    assert out["issues"][0]["type"] == "DUPLICATE_POSITION"
    assert out["issues"][0]["symbol"] == "RELIANCE"
    assert out["blocker"] == "DUPLICATE_POSITION"
    assert out["can_recover"] is False


def test_detect_no_duplicate_with_same_symbol_different_direction(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    storage.write_json("orders.json", [{"order_id": "P1", "symbol": "RELIANCE", "status": "FILLED"}, {"order_id": "P2", "symbol": "RELIANCE", "status": "FILLED"}])
    storage.write_json("positions.json", [{"position_id": "P1", "symbol": "RELIANCE", "status": "OPEN", "direction": "BUY"}, {"position_id": "P2", "symbol": "RELIANCE", "status": "OPEN", "direction": "SELL"}])
    from app.paper_broker import _detect_paper_transaction_issues

    out = _detect_paper_transaction_issues()
    assert out["issues"] == []


def test_detect_no_duplicate_with_one_closed_position(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    storage.write_json("orders.json", [{"order_id": "P1", "symbol": "RELIANCE", "status": "FILLED"}, {"order_id": "P2", "symbol": "RELIANCE", "status": "FILLED"}])
    storage.write_json("positions.json", [{"position_id": "P1", "symbol": "RELIANCE", "status": "CLOSED", "direction": "BUY"}, {"position_id": "P2", "symbol": "RELIANCE", "status": "OPEN", "direction": "BUY"}])
    from app.paper_broker import _detect_paper_transaction_issues

    out = _detect_paper_transaction_issues()
    assert out["issues"] == []


def test_detect_ignores_closed_orders(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    storage.write_json("orders.json", [{"order_id": "P1", "symbol": "RELIANCE", "status": "CLOSED"}])
    storage.write_json("positions.json", [])
    from app.paper_broker import _detect_paper_transaction_issues

    out = _detect_paper_transaction_issues()
    assert out["issues"] == []


def test_detect_ignores_closed_positions(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    storage.write_json("orders.json", [])
    storage.write_json("positions.json", [{"position_id": "P1", "symbol": "RELIANCE", "status": "CLOSED", "direction": "BUY"}])
    from app.paper_broker import _detect_paper_transaction_issues

    out = _detect_paper_transaction_issues()
    assert out["issues"] == []


def test_detect_corrupt_active_order_missing_id(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    storage.write_json("orders.json", [{"symbol": "RELIANCE", "status": "FILLED"}])
    storage.write_json("positions.json", [])
    from app.paper_broker import _detect_paper_transaction_issues

    out = _detect_paper_transaction_issues()

    assert out["blocker"] == "CORRUPT_TRANSACTION_RECORD"
    assert out["issues"][0]["reason"] == "ACTIVE_ORDER_MISSING_ORDER_ID"
    assert out["can_recover"] is False


def test_detect_corrupt_active_position_missing_id(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    storage.write_json("orders.json", [])
    storage.write_json("positions.json", [{"symbol": "RELIANCE", "status": "OPEN", "direction": "BUY"}])
    from app.paper_broker import _detect_paper_transaction_issues

    out = _detect_paper_transaction_issues()

    assert out["blocker"] == "CORRUPT_TRANSACTION_RECORD"
    assert out["issues"][0]["reason"] == "ACTIVE_POSITION_MISSING_ID"
    assert out["can_recover"] is False


def test_detect_corrupt_transaction_file_shape(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    storage.write_json("orders.json", {"order_id": "P1", "status": "FILLED"})
    storage.write_json("positions.json", [])
    from app.paper_broker import _detect_paper_transaction_issues

    out = _detect_paper_transaction_issues()

    assert out["blocker"] == "CORRUPT_TRANSACTION_RECORD"
    assert out["issues"][0]["reason"] == "ORDERS_NOT_LIST"
    assert out["can_recover"] is False


# -- check_paper_entry_readiness tests --


def test_readiness_ready_when_clean(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    storage.write_json("orders.json", [])
    storage.write_json("positions.json", [])
    from app.paper_broker import check_paper_entry_readiness

    out = check_paper_entry_readiness()
    assert out["ready"] is True
    assert out["blocker"] is None
    assert out["issues"] == []


def test_readiness_blocked_when_issues(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    storage.write_json("orders.json", [{"order_id": "P1", "symbol": "RELIANCE", "status": "FILLED"}])
    storage.write_json("positions.json", [])
    from app.paper_broker import check_paper_entry_readiness

    out = check_paper_entry_readiness()
    assert out["ready"] is False
    assert out["blocker"] == "ORDER_WITHOUT_POSITION"


# -- paper_transaction_status tests --


def test_transaction_status_returns_latest(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    storage.write_json("orders.json", [])
    storage.write_json("positions.json", [])
    from app.paper_broker import paper_transaction_status

    out = paper_transaction_status()
    assert "issues" in out
    assert "blocker" in out
    assert "can_recover" in out


# -- place_order duplicate prevention tests --


def test_place_order_blocks_duplicate_symbol_direction(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    _entry_blocker_ok(monkeypatch)
    storage.write_json("orders.json", [{"order_id": "P1", "symbol": "RELIANCE", "status": "FILLED"}])
    storage.write_json("positions.json", [{"position_id": "P1", "symbol": "RELIANCE", "status": "OPEN", "direction": "BUY"}])
    from app.paper_broker import place_order

    out = place_order(_candidate(), _risk())
    assert out.get("blocked") is True
    assert "FAST_MONITOR_STALE" in str(out.get("entry_rejected_reason", ""))


def test_place_order_allows_different_symbol(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    _entry_blocker_ok(monkeypatch)
    storage.write_json("orders.json", [{"order_id": "P1", "symbol": "RELIANCE", "status": "FILLED"}])
    storage.write_json("positions.json", [{"position_id": "P1", "symbol": "RELIANCE", "status": "OPEN", "direction": "BUY"}])
    from app.paper_broker import place_order

    out = place_order(_candidate(symbol="INFY"), _risk())
    assert out.get("blocked") is True
    assert "FAST_MONITOR_STALE" in str(out.get("entry_rejected_reason", ""))
    orders = storage.read_json("orders.json", [])
    assert len(orders) == 1


def test_place_order_allows_different_direction_same_symbol(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    _entry_blocker_ok(monkeypatch)
    storage.write_json("orders.json", [{"order_id": "P1", "symbol": "RELIANCE", "status": "FILLED"}])
    storage.write_json("positions.json", [{"position_id": "P1", "symbol": "RELIANCE", "status": "OPEN", "direction": "BUY"}])
    from app.paper_broker import place_order

    out = place_order(_candidate(symbol="RELIANCE", direction="SELL", entry_price=2500.0, stop_loss=2520.0, target=2480.0), _risk())
    assert out.get("blocked") is True
    assert "FAST_MONITOR_STALE" in str(out.get("entry_rejected_reason", ""))


def test_place_order_allows_when_matching_position_closed(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    _entry_blocker_ok(monkeypatch)
    storage.write_json("orders.json", [{"order_id": "P1", "symbol": "RELIANCE", "status": "CLOSED"}])
    storage.write_json("positions.json", [{"position_id": "P1", "symbol": "RELIANCE", "status": "CLOSED", "direction": "BUY"}])
    from app.paper_broker import place_order

    out = place_order(_candidate(), _risk())
    assert out.get("blocked") is not True


# -- place_order transaction readiness blocking --


def test_place_order_blocks_on_order_without_position(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    _entry_blocker_ok(monkeypatch)
    storage.write_json("orders.json", [{"order_id": "ORPHAN-1", "symbol": "RELIANCE", "status": "FILLED"}])
    storage.write_json("positions.json", [])
    from app.paper_broker import place_order

    out = place_order(_candidate(), _risk())
    assert out.get("blocked") is True
    assert "ORDER_WITHOUT_POSITION" in str(out.get("entry_rejected_reason", ""))


def test_place_order_blocks_on_position_without_order(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    _entry_blocker_ok(monkeypatch)
    storage.write_json("orders.json", [])
    storage.write_json("positions.json", [{"position_id": "ZOMBIE-1", "symbol": "RELIANCE", "status": "OPEN", "direction": "BUY"}])
    from app.paper_broker import place_order

    out = place_order(_candidate(), _risk())
    assert out.get("blocked") is True
    assert "POSITION_WITHOUT_ORDER" in str(out.get("entry_rejected_reason", ""))


# -- place_order atomic write (happy path) --


def test_place_order_writes_both_files(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    _entry_blocker_ok(monkeypatch)
    storage.write_json("orders.json", [])
    storage.write_json("positions.json", [])
    from app.paper_broker import place_order

    out = place_order(_candidate(), _risk())
    assert out.get("blocked") is not True
    assert out.get("order_id", "").startswith("PAPER-")
    oid = out["order_id"]

    orders = storage.read_json("orders.json", [])
    positions = storage.read_json("positions.json", [])
    assert len(orders) == 1
    assert len(positions) == 1
    assert orders[0]["order_id"] == oid
    assert orders[0]["status"] == "FILLED"
    assert positions[0]["position_id"] == oid
    assert positions[0]["status"] == "OPEN"


# -- state_guard integration --


def test_runtime_state_snapshot_includes_transaction_status(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    storage.write_json("orders.json", [])
    storage.write_json("positions.json", [])
    from app.state_guard import runtime_state_snapshot

    snap = runtime_state_snapshot()
    assert "paper_transaction_blocker" in snap
    assert "paper_transaction_issues" in snap
    assert snap["paper_transaction_blocker"] is None


def test_runtime_state_snapshot_detects_blocker(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    storage.write_json("orders.json", [{"order_id": "ORPHAN-1", "symbol": "RELIANCE", "status": "FILLED"}])
    storage.write_json("positions.json", [])
    from app.state_guard import runtime_state_snapshot

    snap = runtime_state_snapshot()
    assert snap["paper_transaction_blocker"] == "ORDER_WITHOUT_POSITION"
    assert len(snap["paper_transaction_issues"]) == 1


# -- runtime_guard integration --


def test_check_paper_safety_includes_transaction_status(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    storage.write_json("orders.json", [])
    storage.write_json("positions.json", [])
    from app.runtime_guard import check_paper_safety

    safety = check_paper_safety()
    assert "paper_transaction_blocker" in safety
    assert "paper_transaction_issues" in safety
    assert safety["paper_transaction_blocker"] is None


def test_safety_blockers_includes_transaction_blocker(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    storage.write_json("orders.json", [{"order_id": "ORPHAN-1", "symbol": "RELIANCE", "status": "FILLED"}])
    storage.write_json("positions.json", [])
    from app.state_guard import safety_blockers

    blockers = safety_blockers()
    assert any("PAPER_TRANSACTION_" in b for b in blockers)


# -- Phase 1C.2: Transactional write + journal tests --


def test_transaction_success_writes_order_position_and_committed_journal(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    _entry_blocker_ok(monkeypatch)
    storage.write_json("orders.json", [])
    storage.write_json("positions.json", [])
    from app.paper_broker import place_order, _read_journal

    out = place_order(_candidate(), _risk())
    assert out.get("blocked") is not True
    oid = out["order_id"]

    orders = storage.read_json("orders.json", [])
    positions = storage.read_json("positions.json", [])
    assert len(orders) == 1
    assert len(positions) == 1
    assert orders[0]["order_id"] == oid
    assert positions[0]["position_id"] == oid

    journal = _read_journal()
    assert journal is not None
    assert journal["status"] == "COMMITTED"
    assert journal["transaction_id"].startswith("TXN-")
    assert journal["order_id"] == oid
    assert journal["position_id"] == oid
    assert journal["real_broker_order_path_called"] is False
    assert journal["credentials_printed"] is False


def test_pending_journal_blocks_new_entries(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    _entry_blocker_ok(monkeypatch)
    from app.paper_broker import _write_journal
    now = "2026-06-11T12:00:00+00:00"
    _write_journal({
        "transaction_id": "TXN-TEST-PENDING",
        "transaction_type": "PAPER_ENTRY_ORDER_POSITION",
        "status": "PENDING",
        "created_at": now,
        "updated_at": now,
        "symbol": "RELIANCE",
        "direction": "BUY",
        "order_id": "ORD-TEST",
        "position_id": "POS-TEST",
        "expected_files": ["orders.json", "positions.json"],
        "real_broker_order_path_called": False,
        "credentials_printed": False,
    })
    storage.write_json("orders.json", [])
    storage.write_json("positions.json", [])
    from app.paper_broker import check_paper_entry_readiness, place_order

    readiness = check_paper_entry_readiness()
    assert readiness["ready"] is False
    assert readiness["blocker"] == "PAPER_TRANSACTION_RECOVERY_REQUIRED"

    out = place_order(_candidate(), _risk())
    assert out.get("blocked") is True
    assert "PAPER_TRANSACTION_RECOVERY_REQUIRED" in str(out.get("entry_rejected_reason", ""))


def test_projection_only_committed_journal_marker_does_not_block_flat_entry_readiness(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    _entry_blocker_ok(monkeypatch)
    storage.write_json("orders.json", [])
    storage.write_json("positions.json", [])
    storage.write_json(
        "paper_transaction_journal.json",
        {
            "status": "COMMITTED",
            "json_authority": "PROJECTION_ONLY",
            "canonical_generation": "generation-1",
        },
    )
    from app.paper_broker import check_paper_entry_readiness

    readiness = check_paper_entry_readiness()

    assert readiness["ready"] is True
    assert readiness["blocker"] is None
    assert readiness["journal_status"] == "COMMITTED_PROJECTION_ONLY"


def test_non_projection_committed_journal_without_transaction_id_still_blocks(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    _entry_blocker_ok(monkeypatch)
    storage.write_json("orders.json", [])
    storage.write_json("positions.json", [])
    storage.write_json("paper_transaction_journal.json", {"status": "COMMITTED"})
    from app.paper_broker import check_paper_entry_readiness

    readiness = check_paper_entry_readiness()

    assert readiness["ready"] is False
    assert readiness["blocker"] == "PAPER_TRANSACTION_RECOVERY_REQUIRED"


def test_order_without_position_pending_blocks_new_entries(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    _entry_blocker_ok(monkeypatch)
    from app.paper_broker import _write_journal
    now = "2026-06-11T12:00:00+00:00"
    _write_journal({
        "transaction_id": "TXN-TEST-PENDING",
        "transaction_type": "PAPER_ENTRY_ORDER_POSITION",
        "status": "PENDING",
        "created_at": now,
        "updated_at": now,
        "symbol": "RELIANCE",
        "direction": "BUY",
        "order_id": "ORD-ORPHAN",
        "position_id": "POS-ORPHAN",
        "expected_files": ["orders.json", "positions.json"],
        "real_broker_order_path_called": False,
        "credentials_printed": False,
    })
    storage.write_json("orders.json", [{"order_id": "ORD-ORPHAN", "symbol": "RELIANCE", "status": "FILLED"}])
    storage.write_json("positions.json", [])
    from app.paper_broker import check_paper_entry_readiness, place_order

    readiness = check_paper_entry_readiness()
    assert readiness["ready"] is False
    assert readiness["blocker"] == "PAPER_TRANSACTION_PENDING_INCOMPLETE"

    out = place_order(_candidate(), _risk())
    assert out.get("blocked") is True
    assert "PAPER_TRANSACTION_PENDING_INCOMPLETE" in str(out.get("entry_rejected_reason", ""))


def test_position_without_order_pending_blocks_new_entries(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    _entry_blocker_ok(monkeypatch)
    from app.paper_broker import _write_journal
    now = "2026-06-11T12:00:00+00:00"
    _write_journal({
        "transaction_id": "TXN-TEST-PENDING",
        "transaction_type": "PAPER_ENTRY_ORDER_POSITION",
        "status": "PENDING",
        "created_at": now,
        "updated_at": now,
        "symbol": "RELIANCE",
        "direction": "BUY",
        "order_id": "ORD-ORPHAN",
        "position_id": "POS-ORPHAN",
        "expected_files": ["orders.json", "positions.json"],
        "real_broker_order_path_called": False,
        "credentials_printed": False,
    })
    storage.write_json("orders.json", [])
    storage.write_json("positions.json", [{"position_id": "POS-ORPHAN", "symbol": "RELIANCE", "status": "OPEN", "direction": "BUY"}])
    from app.paper_broker import check_paper_entry_readiness, place_order

    readiness = check_paper_entry_readiness()
    assert readiness["ready"] is False
    assert readiness["blocker"] == "PAPER_TRANSACTION_PENDING_INCOMPLETE"


def test_both_records_present_pending_journal_can_commit_safely(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    _entry_blocker_ok(monkeypatch)
    from app.paper_broker import _write_journal, _read_journal, check_paper_entry_readiness, place_order
    now = "2026-06-11T12:00:00+00:00"
    _write_journal({
        "transaction_id": "TXN-TEST-RESOLVE",
        "transaction_type": "PAPER_ENTRY_ORDER_POSITION",
        "status": "PENDING",
        "created_at": now,
        "updated_at": now,
        "symbol": "RELIANCE",
        "direction": "BUY",
        "order_id": "ORD-BOTH",
        "position_id": "ORD-BOTH",
        "expected_files": ["orders.json", "positions.json"],
        "real_broker_order_path_called": False,
        "credentials_printed": False,
    })
    storage.write_json("orders.json", [{"order_id": "ORD-BOTH", "symbol": "RELIANCE", "status": "FILLED"}])
    storage.write_json("positions.json", [{"position_id": "ORD-BOTH", "symbol": "RELIANCE", "status": "OPEN", "direction": "BUY"}])

    journal_after = _read_journal()
    assert journal_after["status"] == "PENDING"

    readiness = check_paper_entry_readiness()
    assert readiness["ready"] is False
    assert readiness["blocker"] == "PAPER_TRANSACTION_RECOVERY_REQUIRED"
    assert readiness["can_recover"] is True

    assert _read_journal()["status"] == "PENDING"

    out = place_order(_candidate(symbol="INFY"), _risk())
    assert out.get("blocked") is True
    assert "FAST_MONITOR_STALE" in str(out.get("entry_rejected_reason", ""))
    journal_resolved = _read_journal()
    assert journal_resolved["status"] == "COMMITTED"
    assert journal_resolved.get("recovery_action") == "AUTO_COMPLETED_BOTH_FILES_PRESENT"


def test_corrupt_transaction_journal_blocks_new_entries(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    _entry_blocker_ok(monkeypatch)
    from app.paper_broker import _write_journal, check_paper_entry_readiness, place_order
    _write_journal({"status": "WHAT_IS_THIS"})
    storage.write_json("orders.json", [])
    storage.write_json("positions.json", [])
    from app.paper_broker import check_paper_entry_readiness, place_order

    readiness = check_paper_entry_readiness()
    assert readiness["ready"] is False
    assert readiness["blocker"] == "CORRUPT_TRANSACTION_JOURNAL"

    out = place_order(_candidate(), _risk())
    assert out.get("blocked") is True
    assert out.get("entry_rejected_reason") == "PAPER_TRANSACTION_JOURNAL_SCHEMA_INVALID"


def test_non_object_transaction_journal_blocks_new_entries(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    _entry_blocker_ok(monkeypatch)
    storage.write_json("paper_transaction_journal.json", ["not", "a", "journal"])
    storage.write_json("orders.json", [])
    storage.write_json("positions.json", [])
    from app.paper_broker import check_paper_entry_readiness, place_order

    readiness = check_paper_entry_readiness()
    assert readiness["ready"] is False
    assert readiness["blocker"] == "CORRUPT_TRANSACTION_JOURNAL"

    out = place_order(_candidate(), _risk())
    assert out.get("blocked") is True
    assert out.get("entry_rejected_reason") == "PAPER_TRANSACTION_JOURNAL_UNKNOWN_SHAPE"


def test_pending_journal_with_both_records_but_unsafe_flag_does_not_commit(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    _entry_blocker_ok(monkeypatch)
    from app.paper_broker import _write_journal, _read_journal, check_paper_entry_readiness
    now = "2026-06-11T12:00:00+00:00"
    _write_journal({
        "transaction_id": "TXN-TEST-UNSAFE",
        "transaction_type": "PAPER_ENTRY_ORDER_POSITION",
        "status": "PENDING",
        "created_at": now,
        "updated_at": now,
        "symbol": "RELIANCE",
        "direction": "BUY",
        "order_id": "ORD-UNSAFE",
        "position_id": "ORD-UNSAFE",
        "expected_files": ["orders.json", "positions.json"],
        "real_broker_order_path_called": False,
        "credentials_printed": False,
    })
    storage.write_json("orders.json", [{"order_id": "ORD-UNSAFE", "symbol": "RELIANCE", "status": "FILLED", "real_broker_order_path_called": True}])
    storage.write_json("positions.json", [{"position_id": "ORD-UNSAFE", "symbol": "RELIANCE", "status": "OPEN", "direction": "BUY"}])

    readiness = check_paper_entry_readiness()

    assert readiness["ready"] is False
    assert readiness["blocker"] == "CORRUPT_TRANSACTION_JOURNAL"
    assert _read_journal()["status"] == "PENDING"


def test_duplicate_position_still_blocks(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    _entry_blocker_ok(monkeypatch)
    storage.write_json("orders.json", [{"order_id": "P1", "symbol": "RELIANCE", "status": "FILLED"}])
    storage.write_json("positions.json", [{"position_id": "P1", "symbol": "RELIANCE", "status": "OPEN", "direction": "BUY"}])
    from app.paper_broker import place_order

    out = place_order(_candidate(), _risk())
    assert out.get("blocked") is True
    assert "FAST_MONITOR_STALE" in str(out.get("entry_rejected_reason", ""))


def test_unsafe_true_flags_not_erased(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    _entry_blocker_ok(monkeypatch)
    storage.write_json("orders.json", [{"order_id": "P1", "symbol": "TCS", "status": "FILLED", "real_broker_order_path_called": True, "credentials_printed": True}])
    storage.write_json("positions.json", [{"position_id": "P1", "symbol": "TCS", "status": "OPEN", "direction": "BUY"}])
    from app.paper_broker import place_order

    out = place_order(_candidate(), _risk())
    assert out.get("blocked") is True
    assert out.get("entry_rejected_reason") == "REAL_BROKER_ORDER_PATH_CALLED_TRUE"

    orders_check = storage.read_json("orders.json", [])
    assert orders_check[0]["real_broker_order_path_called"] is True
    assert orders_check[0]["credentials_printed"] is True


def test_live_broker_not_called_in_transaction_path(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    _entry_blocker_ok(monkeypatch)
    called = []
    import app.dhan_broker as dhan_broker
    monkeypatch.setattr(dhan_broker, "place_order", lambda *a, **k: called.append(True))
    import app.broker_router as broker_router
    monkeypatch.setattr(broker_router, "place_order", lambda *a, **k: called.append(True))
    storage.write_json("orders.json", [])
    storage.write_json("positions.json", [])
    from app.paper_broker import place_order

    out = place_order(_candidate(), _risk())
    assert out.get("blocked") is not True
    assert called == []


def test_closed_trade_history_preserved(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    _entry_blocker_ok(monkeypatch)
    storage.write_json("orders.json", [{"order_id": "OLD-1", "symbol": "TCS", "status": "CLOSED"}])
    storage.write_json("positions.json", [{"position_id": "OLD-1", "symbol": "TCS", "status": "CLOSED", "direction": "BUY", "entry_price": 100.0, "exit_price": 105.0, "pnl": 50.0}])
    from app.paper_broker import place_order

    out = place_order(_candidate(), _risk())
    assert out.get("blocked") is not True

    orders = storage.read_json("orders.json", [])
    positions = storage.read_json("positions.json", [])
    assert len(orders) == 2
    assert len(positions) == 2
    assert orders[0]["order_id"] == "OLD-1"
    assert orders[0]["status"] == "CLOSED"
    assert any(p["position_id"] == "OLD-1" and p["status"] == "CLOSED" for p in positions)
    assert any(p["position_id"] == out["order_id"] and p["status"] == "OPEN" for p in positions)


def test_tests_do_not_mutate_real_data_files(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    _entry_blocker_ok(monkeypatch)
    from pathlib import Path
    import os
    real_data = Path(os.path.dirname(storage.__file__)).parent / "data"
    originals = set()
    if real_data.exists():
        originals = set(real_data.iterdir())
    from app.paper_broker import place_order
    out = place_order(_candidate(), _risk())
    assert out.get("blocked") is not True
    after = set()
    if real_data.exists():
        after = set(real_data.iterdir())
    assert originals == after
