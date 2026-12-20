from __future__ import annotations

import ast
import fcntl
import json
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from app import storage


ROOT = Path(__file__).resolve().parents[1]


def _cfg(**overrides):
    values = {
        "trading_mode": "PAPER",
        "allow_live_trading": False,
        "dhan_live_order_enabled": False,
        "dhan_exchange_segment": "NSE_EQ",
        "dhan_product_type": "INTRADAY",
        "paper_max_open_positions": 5,
        "max_open_positions": 5,
        "paper_max_trades_per_day": 10,
        "max_trades_per_day": 10,
        "max_risk_per_trade": 500.0,
        "max_daily_loss": 1500.0,
        "min_confidence": 60,
        "min_rr": 1.0,
        "paper_capital": 100000.0,
        "max_total_exposure": 100000.0,
        "max_notional_per_trade": 25000.0,
        "provider_intelligence_enabled": False,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def _candidate(candidate_id="CAND-BOUNDARY-1", symbol="RELIANCE", **overrides):
    value = {
        "candidate_id": candidate_id,
        "symbol": symbol,
        "direction": "BUY",
        "strategy": "BOUNDARY_TEST",
        "entry_price": 100.0,
        "stop_loss": 99.0,
        "target": 102.0,
        "confidence": 80,
        "rr": 2.0,
    }
    value.update(overrides)
    return value


def _risk(quantity=2):
    return {
        "approved": True,
        "reason": "Risk approved",
        "quantity": quantity,
        "risk_per_share": 1.0,
        "max_loss": float(quantity),
        "max_risk_per_trade": 500.0,
        "current_exposure": 0.0,
        "max_total_exposure": 100000.0,
        "max_notional_per_trade": 25000.0,
        "paper_capital": 100000.0,
        "min_rr": 1.0,
    }


def _open_market():
    return {
        "market_open": True,
        "session": "OPEN",
        "calendar_status": "MARKET_OPEN",
        "market_session_status": "MARKET_OPEN",
        "time_ist": "10:15",
    }


def _initialize_state(monkeypatch, tmp_path):
    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()
    today = datetime.now(ZoneInfo("Asia/Kolkata")).date().isoformat()
    storage.write_json(
        "daily_state.json",
        {"date": today, "trades": 0, "paper_trades": 0, "realized_pnl": 0.0},
    )
    storage.write_json("orders.json", [])
    storage.write_json("positions.json", [])


def _install_valid_boundary(monkeypatch, tmp_path, *, quantity=2, cfg=None):
    import app.paper_broker as broker
    import app.state_guard as state_guard

    _initialize_state(monkeypatch, tmp_path)
    config = cfg or _cfg()
    monkeypatch.setattr(broker, "_load_entry_config", lambda: config)
    monkeypatch.setattr(broker, "_current_market_status", _open_market)
    monkeypatch.setattr(
        broker,
        "_canonical_final30_entry_status",
        lambda _cfg, _symbol: {
            "ok": True,
            "status": "FINAL30_ENTRY_READY",
            "trading_date": datetime.now(ZoneInfo("Asia/Kolkata")).date().isoformat(),
            "ready_count": 20,
            "minimum": 20,
            "source": "TEST_CANONICAL_TRUTH",
        },
    )
    monkeypatch.setattr(
        broker,
        "_symbol_protection_status",
        lambda _cfg, _candidate: {
            "ok": True,
            "status": "SYMBOL_PROTECTION_READY",
            "selected_ltp_source": "test_cache",
            "selected_candle_source": "test_cache",
            "usable_for_entry": True,
            "usable_for_exit_monitor": True,
            "ltp": float(_candidate["entry_price"]),
            "quote_timestamp": datetime.now().astimezone().isoformat(),
        },
    )
    monkeypatch.setattr(
        broker,
        "_monitor_ownership_status",
        lambda _cfg, _market: {
            "ok": True,
            "status": "MONITOR_OWNERSHIP_ESTABLISHED",
            "heartbeat_age_seconds": 0,
        },
    )
    monkeypatch.setattr(
        broker,
        "_authoritative_risk_status",
        lambda _candidate, _market, _cfg: _risk(quantity),
    )
    monkeypatch.setattr(
        state_guard,
        "paper_entry_allowed",
        lambda **_kwargs: {"safe": True, "paper_entry_allowed": True, "blockers": []},
    )
    return broker


def test_active_canonical_store_routes_valid_entry(monkeypatch, tmp_path):
    from app.canonical_execution_store import (
        SCHEMA_VERSION,
        CanonicalExecutionStore,
        _fingerprint,
        reconcile_snapshot,
    )

    broker = _install_valid_boundary(monkeypatch, tmp_path)
    snapshot = {
        "source_generation": "PAPER-BROKER-ENTRY-FIXTURE",
        "orders": [],
        "positions": [],
        "daily_state": {
            "realized_pnl": 0,
            "net_realized_pnl": 0,
            "posted_exit_idempotency_keys": [],
        },
        "exit_intents": [],
        "pnl_postings": [],
        "transition_events": [],
        "execution_audit_events": [],
        "exit_commit_journal": {},
        "trade_journal": [],
        "audit_log": [],
        "transaction_journal": {},
    }
    store = CanonicalExecutionStore(tmp_path / "execution_lifecycle.sqlite")
    report = reconcile_snapshot(snapshot)
    store.import_snapshot(
        snapshot,
        {
            "manifest_id": "M1",
            "source_hashes": report["source_hashes"],
            "source_generation": snapshot["source_generation"],
            "source_file_hashes": {
                "fixture-snapshot.json": _fingerprint(snapshot)
            },
            "source_manifest_digest": snapshot["source_generation"],
            "schema_version": SCHEMA_VERSION,
            "canonical_generation": report["generation"],
        },
    )
    store.activate("M1", reconcile_snapshot(snapshot)["source_hashes"])
    store.project(lambda _payload: None)

    result = broker.place_order(_candidate("CANONICAL-ENTRY-1"), _risk())

    assert result.get("blocked") is not True
    assert result["status"] == "FILLED"
    with store.connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM positions WHERE status='OPEN'").fetchone()[0] == 1


def test_direct_broker_cannot_trust_caller_risk_or_safety_booleans(monkeypatch, tmp_path):
    broker = _install_valid_boundary(monkeypatch, tmp_path, quantity=2)
    caller_risk = {
        "approved": True,
        "quantity": 999999,
        "market_open": True,
        "kill_switch_clear": True,
        "final30_ready": True,
        "monitor_ready": True,
    }

    out = broker.place_order(_candidate(), caller_risk)

    assert out.get("blocked") is not True
    assert out["quantity"] == 2
    assert out["quantity_source"] == "RISK_ENGINE"
    assert out["candidate_id"] == "CAND-BOUNDARY-1"


def test_missing_final30_blocks_direct_broker(monkeypatch, tmp_path):
    broker = _install_valid_boundary(monkeypatch, tmp_path)
    monkeypatch.setattr(
        broker,
        "_canonical_final30_entry_status",
        lambda *_args: {"ok": False, "status": "FINAL30_NOT_LOCKED"},
    )

    out = broker.place_order(_candidate(), _risk(999))

    assert out["blocked"] is True
    assert out["entry_rejected_reason"] == "FINAL30_NOT_LOCKED"
    assert storage.read_json("orders.json", []) == []


def test_corrupt_kill_switch_blocks_before_storage_recovery(monkeypatch, tmp_path):
    broker = _install_valid_boundary(monkeypatch, tmp_path)
    (tmp_path / "kill_switch.json").write_text("{not-json")

    out = broker.place_order(_candidate(), _risk())

    assert out["blocked"] is True
    assert out["entry_rejected_reason"] == "KILL_SWITCH_STATE_CORRUPT"
    assert json.loads((tmp_path / "orders.json").read_text()) == []


def test_missing_kill_switch_blocks_before_default_creation(monkeypatch, tmp_path):
    broker = _install_valid_boundary(monkeypatch, tmp_path)
    (tmp_path / "kill_switch.json").unlink()

    out = broker.place_order(_candidate(), _risk())

    assert out["blocked"] is True
    assert out["entry_rejected_reason"] == "KILL_SWITCH_STATE_MISSING"
    assert json.loads((tmp_path / "orders.json").read_text()) == []


def test_ambiguous_kill_switch_blocks(monkeypatch, tmp_path):
    broker = _install_valid_boundary(monkeypatch, tmp_path)
    (tmp_path / "kill_switch.json").write_text(json.dumps({"halted": "false"}))

    out = broker.place_order(_candidate(), _risk())

    assert out["blocked"] is True
    assert out["entry_rejected_reason"] == "KILL_SWITCH_STATE_UNKNOWN"


def test_market_closed_blocks_even_when_caller_claims_open(monkeypatch, tmp_path):
    broker = _install_valid_boundary(monkeypatch, tmp_path)
    monkeypatch.setattr(
        broker,
        "_current_market_status",
        lambda: {
            "market_open": False,
            "session": "CLOSED",
            "calendar_status": "OUTSIDE_SESSION",
        },
    )

    out = broker.place_order(_candidate(), {**_risk(), "market_open": True})

    assert out["blocked"] is True
    assert out["entry_rejected_reason"] == "MARKET_SESSION_CLOSED"


def test_live_mode_state_blocks_before_config_or_caller_claims(monkeypatch, tmp_path):
    broker = _install_valid_boundary(monkeypatch, tmp_path)
    storage.write_json("mode_state.json", {"TRADING_MODE": "LIVE"})

    out = broker.place_order(_candidate(), {**_risk(), "trading_mode": "PAPER"})

    assert out["blocked"] is True
    assert out["entry_rejected_reason"] == "PAPER_MODE_REQUIRED"


def test_live_config_flag_blocks_inside_boundary(monkeypatch, tmp_path):
    broker = _install_valid_boundary(
        monkeypatch,
        tmp_path,
        cfg=_cfg(allow_live_trading=True),
    )

    out = broker.place_order(_candidate(), _risk())

    assert out["blocked"] is True
    assert out["entry_rejected_reason"] == "LIVE_NOT_ALLOWED_FALSE"


def test_lowest_live_hard_disable_must_be_verifiable(monkeypatch, tmp_path):
    broker = _install_valid_boundary(monkeypatch, tmp_path)
    import app.dhan_broker as dhan_broker

    monkeypatch.setattr(dhan_broker, "LIVE_ORDER_EXECUTION_STATUS", "UNKNOWN")

    out = broker.place_order(_candidate(), _risk())

    assert out["blocked"] is True
    assert out["entry_rejected_reason"] == "LIVE_EXECUTION_HARD_DISABLE_UNVERIFIED"


def test_symbol_outside_canonical_lock_blocks(monkeypatch, tmp_path):
    broker = _install_valid_boundary(monkeypatch, tmp_path)
    monkeypatch.setattr(
        broker,
        "_canonical_final30_entry_status",
        lambda *_args: {"ok": False, "status": "SYMBOL_OUTSIDE_CANONICAL_FINAL30"},
    )

    out = broker.place_order(_candidate(symbol="OUTSIDE"), _risk())

    assert out["blocked"] is True
    assert out["entry_rejected_reason"] == "SYMBOL_OUTSIDE_CANONICAL_FINAL30"


def test_unprotectable_symbol_blocks(monkeypatch, tmp_path):
    broker = _install_valid_boundary(monkeypatch, tmp_path)
    monkeypatch.setattr(
        broker,
        "_symbol_protection_status",
        lambda *_args: {
            "ok": False,
            "status": "EXIT_MONITOR_QUOTE_NOT_FRESH",
            "blockers": ["EXIT_MONITOR_QUOTE_NOT_FRESH"],
        },
    )

    out = broker.place_order(_candidate(), _risk())

    assert out["blocked"] is True
    assert out["entry_rejected_reason"] == "EXIT_MONITOR_QUOTE_NOT_FRESH"


def test_fresh_quote_must_match_candidate_entry_price(monkeypatch, tmp_path):
    broker = _install_valid_boundary(monkeypatch, tmp_path)
    monkeypatch.setattr(
        broker,
        "_symbol_protection_status",
        lambda *_args: {
            "ok": True,
            "status": "SYMBOL_PROTECTION_READY",
            "usable_for_entry": True,
            "usable_for_exit_monitor": True,
            "ltp": 200.0,
        },
    )

    out = broker.place_order(_candidate(entry_price=100.0), _risk())

    assert out["blocked"] is True
    assert out["entry_rejected_reason"] == "ENTRY_PRICE_QUOTE_DIVERGENCE"


def test_monitor_owner_is_mandatory(monkeypatch, tmp_path):
    broker = _install_valid_boundary(monkeypatch, tmp_path)
    monkeypatch.setattr(
        broker,
        "_monitor_ownership_status",
        lambda *_args: {"ok": False, "status": "MONITOR_OWNERSHIP_UNESTABLISHED"},
    )

    out = broker.place_order(_candidate(), _risk())

    assert out["blocked"] is True
    assert out["entry_rejected_reason"] == "MONITOR_OWNERSHIP_UNESTABLISHED"


def test_candidate_id_is_durable_and_duplicate_retry_is_blocked(monkeypatch, tmp_path):
    broker = _install_valid_boundary(monkeypatch, tmp_path)
    candidate = _candidate()

    first = broker.place_order(candidate, _risk())
    second = broker.place_order(candidate, _risk())

    assert first.get("blocked") is not True
    assert second["blocked"] is True
    assert second["entry_rejected_reason"] == "DUPLICATE_CANDIDATE_ID"
    orders = storage.read_json("orders.json", [])
    assert len(orders) == 1
    assert orders[0]["candidate_id"] == candidate["candidate_id"]
    assert storage.read_json("paper_transaction_journal.json", {})["candidate_id"] == candidate["candidate_id"]


def test_missing_candidate_id_fails_closed(monkeypatch, tmp_path):
    broker = _install_valid_boundary(monkeypatch, tmp_path)
    candidate = _candidate()
    candidate.pop("candidate_id")

    out = broker.place_order(candidate, _risk())

    assert out["blocked"] is True
    assert out["entry_rejected_reason"] == "CANDIDATE_ID_MISSING"


def test_missing_strategy_fails_closed_with_precise_status(monkeypatch, tmp_path):
    broker = _install_valid_boundary(monkeypatch, tmp_path)
    candidate = _candidate()
    candidate.pop("strategy")

    out = broker.place_order(candidate, _risk())

    assert out["blocked"] is True
    assert out["entry_rejected_reason"] == "STRATEGY_MISSING"


def test_partial_daily_state_cannot_reset_limits(monkeypatch, tmp_path):
    broker = _install_valid_boundary(monkeypatch, tmp_path)
    today = datetime.now(ZoneInfo("Asia/Kolkata")).date().isoformat()
    storage.write_json("daily_state.json", {"date": today})

    out = broker.place_order(_candidate(), _risk())

    assert out["blocked"] is True
    assert out["entry_rejected_reason"] == "DAILY_STATE_TRADE_COUNT_UNKNOWN"


def test_falsy_non_list_order_state_cannot_be_coerced_to_empty(monkeypatch, tmp_path):
    broker = _install_valid_boundary(monkeypatch, tmp_path)
    storage.write_json("orders.json", {})

    out = broker.place_order(_candidate(), _risk())

    assert out["blocked"] is True
    assert out["entry_rejected_reason"] == "ORDERS_JSON_UNKNOWN_SHAPE"


def test_empty_transaction_journal_is_corrupt_not_missing(monkeypatch, tmp_path):
    broker = _install_valid_boundary(monkeypatch, tmp_path)
    storage.write_json("paper_transaction_journal.json", {})

    out = broker.place_order(_candidate(), _risk())

    assert out["blocked"] is True
    assert out["entry_rejected_reason"] == "PAPER_TRANSACTION_JOURNAL_UNKNOWN_SHAPE"


def test_commit_point_rechecks_market_and_writes_nothing_if_it_changes(monkeypatch, tmp_path):
    broker = _install_valid_boundary(monkeypatch, tmp_path)
    calls = {"count": 0}

    def market_changes():
        calls["count"] += 1
        if calls["count"] == 1:
            return _open_market()
        return {
            "market_open": False,
            "session": "CLOSED",
            "calendar_status": "OUTSIDE_SESSION",
        }

    monkeypatch.setattr(broker, "_current_market_status", market_changes)

    out = broker.place_order(_candidate(), _risk())

    assert calls["count"] == 2
    assert out["blocked"] is True
    assert out["entry_rejected_reason"] == "MARKET_SESSION_CLOSED"
    assert storage.read_json("orders.json", []) == []
    assert storage.read_json("positions.json", []) == []
    assert not (tmp_path / "paper_transaction_journal.json").exists()


def test_entry_lock_contention_reserves_capacity(monkeypatch, tmp_path):
    broker = _install_valid_boundary(monkeypatch, tmp_path)
    lock_path = storage.get_state_root() / ".locks" / "paper-entry-transaction.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)

    with lock_path.open("a+") as held:
        fcntl.flock(held.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        out = broker.place_order(_candidate("CAND-CONTENDED"), _risk())
        fcntl.flock(held.fileno(), fcntl.LOCK_UN)

    assert out["blocked"] is True
    assert out["entry_rejected_reason"] == "CONCURRENT_ENTRY_CAPACITY_RESERVATION"
    assert storage.read_json("orders.json", []) == []


def test_capacity_is_recomputed_inside_entry_lock(monkeypatch, tmp_path):
    broker = _install_valid_boundary(monkeypatch, tmp_path, cfg=_cfg(paper_max_open_positions=1))
    monkeypatch.setattr(broker, "entry_blocker", lambda: {"ok": True})
    storage.write_json(
        "orders.json",
        [{"order_id": "EXISTING", "symbol": "INFY", "status": "FILLED"}],
    )
    storage.write_json(
        "positions.json",
        [
            {
                "position_id": "EXISTING",
                "order_id": "EXISTING",
                "symbol": "INFY",
                "direction": "BUY",
                "status": "OPEN",
                "mode": "PAPER",
                "quantity": 1,
                "entry_price": 100.0,
                "stop_loss": 99.0,
                "target": 102.0,
            }
        ],
    )

    out = broker.place_order(_candidate("CAND-CAPACITY"), _risk())

    assert out["blocked"] is True
    assert out["entry_rejected_reason"] == "MAX_OPEN_POSITIONS_REACHED"
    assert len(storage.read_json("orders.json", [])) == 1


def test_authoritative_risk_rejection_blocks_even_if_caller_approved(monkeypatch, tmp_path):
    broker = _install_valid_boundary(monkeypatch, tmp_path)
    monkeypatch.setattr(
        broker,
        "_authoritative_risk_status",
        lambda *_args: {"approved": False, "reason": "Max daily loss breached"},
    )

    out = broker.place_order(_candidate(), {"approved": True, "quantity": 999})

    assert out["blocked"] is True
    assert out["entry_rejected_reason"] == "AUTHORITATIVE_RISK_REJECTED:Max daily loss breached"


def test_configured_min_rr_is_enforced_after_simulated_fill(monkeypatch, tmp_path):
    broker = _install_valid_boundary(monkeypatch, tmp_path, cfg=_cfg(min_rr=2.0))

    out = broker.place_order(
        _candidate(rr=2.1, spread_pct=5.0),
        _risk(),
    )

    assert out["blocked"] is True
    assert out["entry_rejected_reason"] == "POST_FILL_MIN_RR_BREACH"
    assert storage.read_json("orders.json", []) == []


def test_committed_journal_with_missing_records_blocks(monkeypatch, tmp_path):
    broker = _install_valid_boundary(monkeypatch, tmp_path)
    storage.write_json(
        "paper_transaction_journal.json",
        {
            "status": "COMMITTED",
            "transaction_id": "TXN-MISSING",
            "order_id": "ORDER-MISSING",
            "position_id": "POSITION-MISSING",
            "symbol": "RELIANCE",
            "direction": "BUY",
        },
    )

    out = broker.place_order(_candidate(), _risk())

    assert out["blocked"] is True
    assert "PAPER_TRANSACTION_RECOVERY_REQUIRED" in out["entry_rejected_reason"]


def test_private_transaction_helpers_refuse_without_entry_lock(monkeypatch, tmp_path):
    broker = _install_valid_boundary(monkeypatch, tmp_path)

    locked = broker._place_order_locked(_candidate(), _risk())
    transactional = broker._write_paper_transactional({}, {}, [], [], _candidate(), _risk())

    assert locked["entry_rejected_reason"] == "ENTRY_LOCK_NOT_HELD"
    assert transactional["entry_rejected_reason"] == "ENTRY_LOCK_NOT_HELD"


def test_lock_open_failure_returns_precise_fail_closed_status(monkeypatch, tmp_path):
    broker = _install_valid_boundary(monkeypatch, tmp_path)
    original_open = Path.open

    def guarded_open(path, *args, **kwargs):
        if path.name == "paper-entry-transaction.lock":
            raise OSError("lock unavailable")
        return original_open(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", guarded_open)

    out = broker.place_order(_candidate(), _risk())

    assert out["blocked"] is True
    assert out["entry_rejected_reason"] == "ENTRY_LOCK_UNAVAILABLE:OSError"


def test_normal_valid_paper_entry_records_all_boundary_invariants(monkeypatch, tmp_path):
    broker = _install_valid_boundary(monkeypatch, tmp_path, quantity=3)

    out = broker.place_order(_candidate("CAND-NORMAL"), _risk(1000))

    assert out.get("blocked") is not True
    assert out["mode"] == "PAPER"
    assert out["quantity"] == 3
    assert out["entry_boundary_status"] == "PAPER_ENTRY_BOUNDARY_PASS"
    assert out["entry_boundary_evidence"]["kill_switch_status"] == "KILL_SWITCH_READY"
    assert out["entry_boundary_evidence"]["final30_status"] == "FINAL30_ENTRY_READY"
    assert out["entry_boundary_evidence"]["monitor_ownership_status"] == "MONITOR_OWNERSHIP_ESTABLISHED"
    assert out["real_broker_order_path_called"] is False
    assert out["credentials_printed"] is False


def test_post_commit_audit_failure_does_not_make_order_ambiguous(monkeypatch, tmp_path):
    broker = _install_valid_boundary(monkeypatch, tmp_path)
    monkeypatch.setattr(
        broker,
        "trade",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(OSError("audit unavailable")),
    )

    out = broker.place_order(_candidate("CAND-AUDIT-FAIL"), _risk())

    assert out.get("blocked") is not True
    assert out["post_commit_audit_status"] == "FAILED_NON_BLOCKING"
    assert len(storage.read_json("orders.json", [])) == 1


def test_broker_router_paper_path_cannot_bypass_boundary(monkeypatch, tmp_path):
    broker = _install_valid_boundary(monkeypatch, tmp_path)
    import app.broker_router as router

    monkeypatch.setattr(router, "paper_order", broker.place_order)
    monkeypatch.setattr(
        broker,
        "_current_market_status",
        lambda: {
            "market_open": False,
            "session": "CLOSED",
            "calendar_status": "OUTSIDE_SESSION",
        },
    )

    out = router.place_order(_candidate(), _risk(), _cfg())

    assert out["blocked"] is True
    assert out["entry_rejected_reason"] == "MARKET_SESSION_CLOSED"


def test_agent_bridge_propagates_candidate_id_to_broker(monkeypatch, tmp_path):
    _initialize_state(monkeypatch, tmp_path)
    import app.agent_bridge as bridge

    cfg = _cfg(dhan_product_type="INTRADAY", agent_bridge_pending_expiry_seconds=60)
    created = bridge.create_candidate(_candidate(), _risk(), cfg)
    captured = {}

    def paper_order(candidate, risk):
        captured["candidate"] = candidate
        captured["risk"] = risk
        return {"order_id": "PAPER-CAPTURED", "mode": "PAPER", "status": "FILLED"}

    monkeypatch.setattr(bridge, "paper_order", paper_order)
    out = bridge.approve_candidate_and_execute(
        created["candidate_id"],
        "CTO",
        "approved",
        cfg,
        _open_market(),
        lambda *_args: _risk(),
    )

    assert out["ok"] is True
    assert captured["candidate"]["candidate_id"] == created["candidate_id"]


def test_agent_bridge_reconciles_duplicate_candidate_to_durable_order(monkeypatch, tmp_path):
    _initialize_state(monkeypatch, tmp_path)
    import app.agent_bridge as bridge
    import app.paper_broker as broker

    cfg = _cfg(agent_bridge_pending_expiry_seconds=60)
    created = bridge.create_candidate(_candidate("CAND-BRIDGE-REPLAY"), _risk(), cfg)
    storage.write_json(
        "orders.json",
        [
            {
                "order_id": "PAPER-DURABLE",
                "transaction_id": "TXN-DURABLE",
                "candidate_id": created["candidate_id"],
                "mode": "PAPER",
                "status": "FILLED",
                "symbol": "RELIANCE",
                "direction": "BUY",
                "real_broker_order_path_called": False,
                "credentials_printed": False,
            }
        ],
    )
    storage.write_json(
        "positions.json",
        [
            {
                "position_id": "PAPER-DURABLE",
                "order_id": "PAPER-DURABLE",
                "transaction_id": "TXN-DURABLE",
                "candidate_id": created["candidate_id"],
                "mode": "PAPER",
                "status": "OPEN",
                "symbol": "RELIANCE",
                "direction": "BUY",
                "real_broker_order_path_called": False,
                "credentials_printed": False,
            }
        ],
    )
    storage.write_json(
        broker.JOURNAL_FILE,
        {
            "transaction_id": "TXN-DURABLE",
            "candidate_id": created["candidate_id"],
            "order_id": "PAPER-DURABLE",
            "position_id": "PAPER-DURABLE",
            "status": "COMMITTED",
            "symbol": "RELIANCE",
            "direction": "BUY",
            "real_broker_order_path_called": False,
            "credentials_printed": False,
        },
    )
    monkeypatch.setattr(
        bridge,
        "paper_order",
        lambda *_args: {
            "blocked": True,
            "entry_rejected_reason": "DUPLICATE_CANDIDATE_ID",
        },
    )

    out = bridge.approve_candidate_and_execute(
        created["candidate_id"],
        "CTO",
        "retry",
        cfg,
        _open_market(),
        lambda *_args: _risk(),
    )

    assert out["ok"] is True
    assert out["idempotent_replay"] is True
    assert out["candidate"]["status"] == "EXECUTED"
    assert out["candidate"]["linked_order_id"] == "PAPER-DURABLE"


def test_agent_bridge_does_not_reconcile_orphaned_duplicate_order(monkeypatch, tmp_path):
    _initialize_state(monkeypatch, tmp_path)
    import app.agent_bridge as bridge

    cfg = _cfg(agent_bridge_pending_expiry_seconds=60)
    created = bridge.create_candidate(_candidate("CAND-BRIDGE-ORPHAN"), _risk(), cfg)
    storage.write_json(
        "orders.json",
        [
            {
                "order_id": "PAPER-ORPHAN",
                "transaction_id": "TXN-ORPHAN",
                "candidate_id": created["candidate_id"],
                "mode": "PAPER",
                "status": "FILLED",
                "symbol": "RELIANCE",
                "direction": "BUY",
                "real_broker_order_path_called": False,
                "credentials_printed": False,
            }
        ],
    )
    monkeypatch.setattr(
        bridge,
        "paper_order",
        lambda *_args: {
            "blocked": True,
            "entry_rejected_reason": "DUPLICATE_CANDIDATE_ID",
        },
    )

    out = bridge.approve_candidate_and_execute(
        created["candidate_id"],
        "CTO",
        "retry",
        cfg,
        _open_market(),
        lambda *_args: _risk(),
    )

    assert out["ok"] is False
    assert out["blocked"] is True
    assert out["reason"] == "DUPLICATE_CANDIDATE_ID"
    assert out["candidate"]["status"] == "REJECTED"


def test_monitor_ownership_accepts_active_multi_position_session(monkeypatch, tmp_path):
    _initialize_state(monkeypatch, tmp_path)
    import app.paper_broker as broker
    import app.paper_runtime_lifecycle as lifecycle
    import app.position_monitor as monitor

    storage.write_json(
        "positions.json",
        [{"position_id": "P1", "symbol": "INFY", "status": "OPEN"}],
    )
    monkeypatch.setattr(
        monitor,
        "fast_monitor_health",
        lambda **_kwargs: {
            "fast_monitor_alive": True,
            "fast_monitor_heartbeat_age_seconds": 0,
            "stale_threshold_seconds": 2,
            "monitor_blocking_new_entries": False,
            "open_positions_count": 1,
            "last_checked_positions_count": 1,
            "open_position_symbols_monitored": ["INFY"],
        },
    )
    monkeypatch.setattr(
        lifecycle,
        "canonical_paper_runtime_lifecycle",
        lambda **_kwargs: {
            "can_allow_entry": False,
            "lifecycle_status": "MONITORING_POSITION",
            "paper_session_process_active": True,
            "paper_session_tmux_active": False,
            "open_positions_count": 1,
            "pending_orders_count": 0,
            "blockers": [],
        },
    )

    out = broker._monitor_ownership_status(_cfg(), _open_market())

    assert out["ok"] is True
    assert out["status"] == "MONITOR_OWNERSHIP_ESTABLISHED"


def test_monitor_ownership_allows_retry_from_paper_order_ready_state(monkeypatch, tmp_path):
    _initialize_state(monkeypatch, tmp_path)
    import app.paper_broker as broker
    import app.paper_runtime_lifecycle as lifecycle
    import app.position_monitor as monitor

    monkeypatch.setattr(
        monitor,
        "fast_monitor_health",
        lambda **_kwargs: {
            "fast_monitor_alive": True,
            "fast_monitor_heartbeat_age_seconds": 0,
            "stale_threshold_seconds": 2,
            "monitor_blocking_new_entries": False,
            "open_positions_count": 0,
        },
    )
    monkeypatch.setattr(
        lifecycle,
        "canonical_paper_runtime_lifecycle",
        lambda **_kwargs: {
            "can_allow_entry": False,
            "lifecycle_status": "ORDER_PLACED",
            "paper_session_process_active": True,
            "paper_session_tmux_active": False,
            "open_positions_count": 0,
            "pending_orders_count": 0,
            "blockers": [],
        },
    )

    out = broker._monitor_ownership_status(_cfg(), _open_market())

    assert out["ok"] is True


def test_api_approval_reaches_same_broker_boundary(monkeypatch, tmp_path):
    broker = _install_valid_boundary(monkeypatch, tmp_path)
    import app.agent_bridge as bridge
    import app.api_server as api

    cfg = _cfg(dhan_product_type="INTRADAY", agent_bridge_pending_expiry_seconds=60)
    created = bridge.create_candidate(_candidate("CAND-API-BOUNDARY"), _risk(), cfg)
    monkeypatch.setattr(bridge, "paper_order", broker.place_order)
    monkeypatch.setattr(api, "load_config", lambda: cfg)
    monkeypatch.setattr(api, "market_status", _open_market)
    monkeypatch.setattr(api, "validate", lambda *_args: _risk())
    monkeypatch.setattr(
        broker,
        "_current_market_status",
        lambda: {
            "market_open": False,
            "session": "CLOSED",
            "calendar_status": "OUTSIDE_SESSION",
        },
    )
    api.paperclip_war_room_final_decision(
        api.FinalDecisionBody(
            session_id="S1",
            candidate_id=created["candidate_id"],
            decision="APPROVE",
            candidate_created_by="Strategy Arbiter Agent",
            candidate_approved_by="Risk Sovereign Agent",
            creator_role="strategy-arbiter",
            approver_role="risk",
        )
    )

    out = api.paperclip_agent_bridge_approve(
        created["candidate_id"],
        api.DecisionBody(approval_agent="Risk Sovereign Agent", reason="test"),
    )

    assert out["blocked"] is True
    assert out["order"]["entry_rejected_reason"] == "MARKET_SESSION_CLOSED"
    assert storage.read_json("orders.json", []) == []


def test_api_approval_requires_stored_final_decision(monkeypatch, tmp_path):
    _initialize_state(monkeypatch, tmp_path)
    import app.agent_bridge as bridge
    import app.api_server as api

    cfg = _cfg(dhan_product_type="INTRADAY", agent_bridge_pending_expiry_seconds=60)
    created = bridge.create_candidate(_candidate("CAND-API-GOVERNANCE"), _risk(), cfg)
    paper_calls = []
    monkeypatch.setattr(bridge, "paper_order", lambda *_args: paper_calls.append(True) or {"order_id": "SHOULD-NOT-RUN"})
    monkeypatch.setattr(api, "load_config", lambda: cfg)
    monkeypatch.setattr(api, "market_status", _open_market)
    monkeypatch.setattr(api, "validate", lambda *_args: _risk())

    out = api.paperclip_agent_bridge_approve(
        created["candidate_id"],
        api.DecisionBody(approval_agent="CTO", reason="no stored final decision"),
    )

    assert out["ok"] is False
    assert out["blocked"] is True
    assert out["reason"] == "GOVERNANCE_FINAL_DECISION_MISSING"
    assert paper_calls == []


def test_release_gate_keeps_full_boundary_at_durable_write():
    source = (ROOT / "app" / "paper_broker.py").read_text()
    tree = ast.parse(source)
    function = next(
        node
        for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "_write_paper_transactional"
    )
    calls = [
        node.func.id
        for node in ast.walk(function)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
    ]

    assert "_sovereign_entry_decision" in calls
    assert "_create_txn_record" in calls
    assert source.index("commit_decision = _sovereign_entry_decision", source.index("def _write_paper_transactional")) < source.index(
        "_create_txn_record(txn_id", source.index("def _write_paper_transactional")
    )
    assert "state_root = storage.get_state_root()" in source
    assert '"candidate_id": decision.candidate_id' in source
