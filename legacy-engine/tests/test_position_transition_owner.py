from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from threading import Thread

import pytest


def _setup(monkeypatch, tmp_path):
    from app import storage

    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()
    storage.write_json("positions.json", [])
    storage.write_json("orders.json", [])
    storage.write_json("daily_state.json", {"date": datetime.now(timezone.utc).date().isoformat(), "trades": 0, "realized_pnl": 0})
    storage.write_json("trade_journal.json", [])
    storage.write_json("audit_log.json", [])
    return storage


def _open_position(order_id: str = "O1", symbol: str = "INFY") -> dict:
    return {
        "position_id": f"P-{order_id}",
        "order_id": order_id,
        "symbol": symbol,
        "status": "OPEN",
        "mode": "PAPER",
        "direction": "BUY",
        "entry_price": 100.0,
        "stop_loss": 98.0,
        "target": 105.0,
        "quantity": 2,
        "generation": 0,
        "opened_at": datetime.now(timezone.utc).isoformat(),
        "real_broker_order_path_called": False,
        "credentials_printed": False,
    }


def _open_order(order_id: str = "O1", symbol: str = "INFY") -> dict:
    return {
        "order_id": order_id,
        "symbol": symbol,
        "status": "OPEN",
        "mode": "PAPER",
        "generation": 0,
        "real_broker_order_path_called": False,
        "credentials_printed": False,
    }


def _exit_quote(symbol: str = "INFY", price: float = 97.5) -> dict:
    now = datetime.now(timezone.utc)
    return {
        "symbol": symbol,
        "price": price,
        "source": "OFFLINE_TRANSITION_FIXTURE",
        "evidence_type": "LTP",
        "event_timestamp": now.isoformat(),
        "received_timestamp": now.isoformat(),
        "event_timestamp_source": "OFFLINE_FIXTURE_EVENT_TIME",
        "event_timestamp_ambiguous": False,
        "evidence_id": f"transition:{symbol}:{now.isoformat()}:{price}",
        "freshness": True,
        "disagreement_status": "CONSENSUS_OK",
        "use_allowed_for_normal_exit": True,
    }


def test_two_simultaneous_stop_exits_have_one_idempotent_reservation(monkeypatch, tmp_path):
    storage = _setup(monkeypatch, tmp_path)
    storage.write_json("positions.json", [_open_position()])
    storage.write_json("orders.json", [_open_order()])

    from app.position_transition_owner import reserve_exit_pending

    results: list[dict] = []

    def reserve() -> None:
        results.append(
            reserve_exit_pending(
                order_id="O1",
                reason="STOP_LOSS",
                idempotency_key="O1:STOP_LOSS",
                writer="test-stop",
                exit_quote_evidence=_exit_quote(),
            )
        )

    threads = [Thread(target=reserve), Thread(target=reserve)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert len(results) == 2
    assert sum(result["status"] == "EXIT_PENDING" for result in results) == 1
    assert sum(result["status"] == "IDEMPOTENT_EXIT_PENDING" for result in results) == 1
    stored = storage.read_json("positions.json", [])[0]
    assert stored["status"] == "EXIT_PENDING"
    assert stored["exit_request_id"] == "O1:STOP_LOSS"
    assert stored["generation"] == 1


def test_repeated_exit_command_closes_once_and_prevents_duplicate_pnl(monkeypatch, tmp_path):
    storage = _setup(monkeypatch, tmp_path)
    storage.write_json("positions.json", [_open_position()])
    storage.write_json("orders.json", [_open_order()])

    from app.position_transition_owner import commit_exit_fill, reserve_exit_pending

    pending = reserve_exit_pending(
        order_id="O1",
        reason="STOP_LOSS",
        idempotency_key="O1:STOP_LOSS",
        exit_quote_evidence=_exit_quote(),
    )
    first = commit_exit_fill(idempotency_key=pending["idempotency_key"], exit_price=97.5, reason="STOP_LOSS")
    second = commit_exit_fill(idempotency_key=pending["idempotency_key"], exit_price=97.5, reason="STOP_LOSS")

    assert first["status"] == "CLOSED"
    assert second["status"] == "IDEMPOTENT_CLOSED"
    assert storage.read_json("daily_state.json", {})["trades"] == 1


def test_crash_after_exit_pending_recovers_by_committing_same_intent(monkeypatch, tmp_path):
    storage = _setup(monkeypatch, tmp_path)
    storage.write_json("positions.json", [_open_position()])
    storage.write_json("orders.json", [_open_order()])

    from app.position_transition_owner import commit_exit_fill, reserve_exit_pending

    pending = reserve_exit_pending(
        order_id="O1",
        reason="TARGET",
        idempotency_key="O1:TARGET",
        exit_quote_evidence=_exit_quote(price=105.5),
    )
    assert storage.read_json("positions.json", [])[0]["status"] == "EXIT_PENDING"

    committed = commit_exit_fill(idempotency_key=pending["idempotency_key"], exit_price=105.5, reason="TARGET")

    assert committed["status"] == "CLOSED"
    assert storage.read_json("positions.json", [])[0]["status"] == "CLOSED"


def test_crash_before_pnl_leaves_exit_pending_for_retry(monkeypatch, tmp_path):
    storage = _setup(monkeypatch, tmp_path)
    storage.write_json("positions.json", [_open_position()])
    storage.write_json("orders.json", [_open_order()])

    from app.position_transition_owner import commit_exit_fill, reserve_exit_pending

    pending = reserve_exit_pending(
        order_id="O1",
        reason="STOP_LOSS",
        idempotency_key="O1:STOP_LOSS",
        exit_quote_evidence=_exit_quote(),
    )

    def fail(step: str) -> None:
        if step == "after_pnl_before_mutation":
            raise RuntimeError("boom")

    with pytest.raises(RuntimeError):
        commit_exit_fill(idempotency_key=pending["idempotency_key"], exit_price=97.5, fault_injection=fail)
    assert storage.read_json("positions.json", [])[0]["status"] == "EXIT_PENDING"
    assert storage.read_json("daily_state.json", {})["trades"] == 0

    retry = commit_exit_fill(idempotency_key=pending["idempotency_key"], exit_price=97.5)
    assert retry["status"] == "CLOSED"
    assert storage.read_json("daily_state.json", {})["trades"] == 1


@pytest.mark.parametrize(
    "step",
    [
        "before_exit_commit_journal",
        "after_exit_commit_journal",
        "before_position_update",
        "after_position_update",
        "before_order_update",
        "after_order_update",
        "before_pnl_posting",
        "after_pnl_posting",
        "before_audit_event",
        "after_audit_event",
        "before_final_close_acknowledgement",
        "after_final_close_acknowledgement",
    ],
)
def test_exit_fill_replay_repairs_partial_json_commit_without_duplicate_pnl(monkeypatch, tmp_path, step):
    storage = _setup(monkeypatch, tmp_path)
    storage.write_json("positions.json", [_open_position()])
    storage.write_json("orders.json", [_open_order()])

    from app.position_transition_owner import commit_exit_fill, reserve_exit_pending

    pending = reserve_exit_pending(
        order_id="O1",
        reason="STOP_LOSS",
        idempotency_key="O1:STOP_LOSS",
        exit_quote_evidence=_exit_quote(),
    )

    def fail(current: str) -> None:
        if current == step:
            raise RuntimeError(step)

    with pytest.raises(RuntimeError):
        commit_exit_fill(
            idempotency_key=pending["idempotency_key"],
            exit_price=97.5,
            reason="STOP_LOSS",
            fault_injection=fail,
        )

    replay = commit_exit_fill(idempotency_key=pending["idempotency_key"], exit_price=97.5, reason="STOP_LOSS")
    positions = storage.read_json("positions.json", [])
    orders = storage.read_json("orders.json", [])
    daily = storage.read_json("daily_state.json", {})
    audit = storage.read_json("audit_log.json", [])
    trades = storage.read_json("trade_journal.json", [])

    assert replay["status"] in {"CLOSED", "IDEMPOTENT_CLOSED"}
    assert positions[0]["status"] == "CLOSED"
    assert orders[0]["status"] == "CLOSED"
    assert daily["trades"] == 1
    assert daily["posted_exit_idempotency_keys"] == ["O1:STOP_LOSS"]
    assert sum(1 for row in audit if (row.get("payload") or {}).get("idempotency_key") == "O1:STOP_LOSS") == 1
    assert sum(1 for row in trades if (row.get("payload") or {}).get("idempotency_key") == "O1:STOP_LOSS") == 1


def test_after_success_repeated_exit_is_idempotent(monkeypatch, tmp_path):
    storage = _setup(monkeypatch, tmp_path)
    storage.write_json("positions.json", [_open_position()])
    storage.write_json("orders.json", [_open_order()])

    from app.position_transition_owner import commit_exit_fill, reserve_exit_pending

    pending = reserve_exit_pending(
        order_id="O1",
        reason="TARGET",
        idempotency_key="O1:TARGET",
        exit_quote_evidence=_exit_quote(price=105.0),
    )
    assert commit_exit_fill(idempotency_key=pending["idempotency_key"], exit_price=105.0, reason="TARGET")["status"] == "CLOSED"
    assert commit_exit_fill(idempotency_key=pending["idempotency_key"], exit_price=105.0, reason="TARGET")["status"] == "IDEMPOTENT_CLOSED"
    assert storage.read_json("daily_state.json", {})["trades"] == 1


def test_stale_generation_rejected(monkeypatch, tmp_path):
    storage = _setup(monkeypatch, tmp_path)
    position = _open_position()
    position["generation"] = 3
    storage.write_json("positions.json", [position])
    storage.write_json("orders.json", [_open_order()])

    from app.position_transition_owner import reserve_exit_pending

    result = reserve_exit_pending(
        order_id="O1",
        reason="STOP_LOSS",
        expected_generation=2,
        exit_quote_evidence=_exit_quote(),
    )

    assert result["ok"] is False
    assert result["status"] == "POSITION_GENERATION_STALE"
    assert storage.read_json("positions.json", [])[0]["status"] == "OPEN"


def test_monitor_vs_eod_uses_same_transition_lock(monkeypatch, tmp_path):
    storage = _setup(monkeypatch, tmp_path)
    now = datetime.now(timezone.utc)
    today = now.date().isoformat()
    pos = _open_position(order_id="EOD")
    pos["opened_at"] = (now - timedelta(hours=1)).isoformat()
    storage.write_json("positions.json", [pos])
    storage.write_json("orders.json", [_open_order(order_id="EOD")])
    storage.write_json("dhan_ltp_cache.json", {"timestamp": datetime.now(timezone.utc).isoformat(), "prices": {"INFY": 97.5}})

    from app.position_manager import force_close_open_paper_positions, update_positions

    def quote(price: float) -> dict:
        timestamp = now.isoformat()
        return {
            "symbol": "INFY",
            "price": price,
            "source": "OFFLINE_CONCURRENCY_FIXTURE",
            "event_timestamp": timestamp,
            "received_timestamp": timestamp,
            "event_timestamp_source": "OFFLINE_FIXTURE_EVENT_TIME",
            "event_timestamp_ambiguous": False,
            "evidence_id": f"concurrency:INFY:{price}:{timestamp}",
            "evidence_type": "LTP",
            "freshness": True,
            "disagreement_status": "CONSENSUS_OK",
            "use_allowed_for_normal_exit": True,
        }

    results: list[dict] = []

    threads = [
        Thread(
            target=lambda: results.append(
                update_positions({"INFY": 97.5}, exit_quotes={"INFY": quote(97.5)})
            )
        ),
        Thread(
            target=lambda: results.append(
                force_close_open_paper_positions(
                    target_date=today,
                    exit_quotes={"INFY": quote(97.4)},
                )
            )
        ),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    stored = storage.read_json("positions.json", [])[0]
    assert stored["status"] == "CLOSED"
    assert storage.read_json("daily_state.json", {})["trades"] in {0, 1}
    assert len([row for row in storage.read_json("positions.json", []) if row.get("status") == "CLOSED"]) == 1


def test_session_shutdown_with_open_position_is_blocked(monkeypatch, tmp_path):
    storage = _setup(monkeypatch, tmp_path)
    storage.write_json("positions.json", [_open_position()])

    from app.position_transition_owner import session_shutdown_guard

    result = session_shutdown_guard()

    assert result["ok"] is False
    assert result["status"] == "SESSION_SHUTDOWN_BLOCKED_OPEN_OR_PENDING_POSITIONS"


def test_monitor_handoff_failure_blocks_owner_exit(monkeypatch, tmp_path):
    storage = _setup(monkeypatch, tmp_path)
    storage.write_json("positions.json", [_open_position()])

    from app.position_transition_owner import acquire_monitor_lease, release_monitor_owner_if_safe

    lease = acquire_monitor_lease(owner_id="owner-a", pid=111, symbols=["INFY"])
    result = release_monitor_owner_if_safe(owner_id="owner-a", pid=111, generation=lease["generation"])

    assert result["ok"] is False
    assert result["status"] == "MONITOR_HANDOFF_REQUIRED_BEFORE_OWNER_EXIT"


def test_monitor_lease_acquire_renew_expire_and_compete(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)

    from app.position_transition_owner import acquire_monitor_lease, heartbeat_monitor_lease, monitor_owner_status

    lease = acquire_monitor_lease(owner_id="owner-a", pid=os.getpid(), symbols=["INFY"], ttl_seconds=30)
    assert lease["ok"] is True
    renewed = heartbeat_monitor_lease(owner_id="owner-a", pid=os.getpid(), generation=lease["generation"], symbols=["INFY"])
    assert renewed["ok"] is True
    assert monitor_owner_status(required_symbols=["INFY"])["ok"] is True
    assert monitor_owner_status(required_symbols=["RELIANCE"])["status"] == "MONITOR_OWNER_SYMBOL_COVERAGE_INCOMPLETE"
    assert acquire_monitor_lease(owner_id="owner-b", pid=os.getpid(), symbols=["INFY"])["status"] == "MONITOR_OWNER_ALREADY_ACTIVE"


def test_monitor_lease_expired_allows_new_owner(monkeypatch, tmp_path):
    storage = _setup(monkeypatch, tmp_path)

    from app.position_transition_owner import MONITOR_OWNER_FILE, acquire_monitor_lease, monitor_owner_status

    old = acquire_monitor_lease(owner_id="owner-a", pid=os.getpid(), symbols=["INFY"], ttl_seconds=1)
    old["expires_at"] = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
    storage.write_json(MONITOR_OWNER_FILE, old)

    assert monitor_owner_status(required_symbols=["INFY"])["status"] == "MONITOR_OWNER_EXPIRED"
    assert acquire_monitor_lease(owner_id="owner-b", pid=os.getpid(), symbols=["INFY"])["ok"] is True


def test_monitor_lease_stale_generation_and_pid_reuse(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)

    import app.position_transition_owner as owner

    lease = owner.acquire_monitor_lease(owner_id="owner-a", pid=os.getpid(), symbols=["INFY"])
    assert owner.heartbeat_monitor_lease(owner_id="owner-a", pid=os.getpid(), generation=lease["generation"] + 1, symbols=["INFY"])["status"] == "MONITOR_OWNER_GENERATION_STALE"
    monkeypatch.setattr(owner, "_process_start_identity", lambda _pid: "reused")
    assert owner.monitor_owner_status(required_symbols=["INFY"])["status"] == "MONITOR_OWNER_PID_REUSED"


def test_monitor_owner_process_missing_is_invalid(monkeypatch, tmp_path):
    storage = _setup(monkeypatch, tmp_path)

    from app.position_transition_owner import MONITOR_OWNER_FILE, monitor_owner_status

    storage.write_json(
        MONITOR_OWNER_FILE,
        {
            "status": "ACTIVE",
            "owner_id": "missing",
            "pid": 99999999,
            "generation": 1,
            "expires_at": (datetime.now(timezone.utc) + timedelta(seconds=30)).isoformat(),
            "symbol_coverage": ["INFY"],
        },
    )

    assert monitor_owner_status(required_symbols=["INFY"])["status"] == "MONITOR_OWNER_PROCESS_MISSING"


def test_unknown_monitor_owner_blocks_market_open_entries(monkeypatch, tmp_path):
    storage = _setup(monkeypatch, tmp_path)
    storage.write_json("positions.json", [_open_position()])
    now = datetime.now(timezone.utc).isoformat()
    storage.write_json(
        "position_monitor_heartbeat.json",
        {
            "timestamp": now,
            "monitor_active": True,
            "loop_interval_seconds": 0.5,
            "last_check_at": now,
            "last_checked_positions_count": 1,
            "open_positions_count": 1,
            "status": "FAST_MONITOR_READY",
            "open_position_symbols_monitored": ["INFY"],
        },
    )

    from app.position_monitor import fast_monitor_health

    health = fast_monitor_health(market_open=True)

    assert health["monitor_blocking_new_entries"] is True
    assert health["monitor_block_reason"] == "MONITOR_OWNER_UNKNOWN"


def test_fake_heartbeat_without_valid_owner_is_insufficient(monkeypatch, tmp_path):
    storage = _setup(monkeypatch, tmp_path)
    now = datetime.now(timezone.utc).isoformat()
    storage.write_json("positions.json", [])
    storage.write_json(
        "position_monitor_heartbeat.json",
        {
            "timestamp": now,
            "monitor_active": True,
            "loop_interval_seconds": 0.5,
            "last_check_at": now,
            "status": "FAST_MONITOR_READY",
        },
    )

    from app.position_monitor import fast_monitor_health

    health = fast_monitor_health(market_open=True)

    assert health["monitor_blocking_new_entries"] is True
    assert health["monitor_block_reason"] == "MONITOR_OWNER_UNKNOWN"


def test_acknowledged_monitor_handoff_allows_owner_exit(monkeypatch, tmp_path):
    storage = _setup(monkeypatch, tmp_path)
    storage.write_json("positions.json", [_open_position()])

    from app.position_transition_owner import (
        acknowledge_monitor_handoff,
        acquire_monitor_lease,
        release_monitor_owner_if_safe,
        request_monitor_handoff,
    )

    lease = acquire_monitor_lease(owner_id="owner-a", pid=111, symbols=["INFY"])
    assert request_monitor_handoff(owner_id="owner-a", pid=111, generation=lease["generation"])["ok"] is True
    assert acknowledge_monitor_handoff(next_owner_id="owner-b")["ok"] is True
    released = release_monitor_owner_if_safe(owner_id="owner-a", pid=111, generation=lease["generation"])

    assert released["ok"] is True


def test_reboot_recovery_fixture_resolves_persisted_exit_pending(monkeypatch, tmp_path):
    storage = _setup(monkeypatch, tmp_path)
    pos = _open_position()
    pos.update({"status": "EXIT_PENDING", "exit_pending": True, "exit_request_id": "O1:STOP_LOSS", "generation": 1})
    order = _open_order()
    order.update({"status": "EXIT_PENDING", "exit_request_id": "O1:STOP_LOSS"})
    storage.write_json("positions.json", [pos])
    storage.write_json("orders.json", [order])

    from app.position_transition_owner import commit_exit_fill

    result = commit_exit_fill(idempotency_key="O1:STOP_LOSS", exit_price=97.5, reason="STOP_LOSS")

    assert result["status"] == "CLOSED"
    assert storage.read_json("positions.json", [])[0]["status"] == "CLOSED"


def test_session_shutdown_with_exit_pending_is_blocked(monkeypatch, tmp_path):
    storage = _setup(monkeypatch, tmp_path)
    pos = _open_position()
    pos["status"] = "EXIT_PENDING"
    storage.write_json("positions.json", [pos])

    from app.position_transition_owner import session_shutdown_guard

    assert session_shutdown_guard()["status"] == "SESSION_SHUTDOWN_BLOCKED_OPEN_OR_PENDING_POSITIONS"


def test_no_position_shutdown_allowed(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)

    from app.position_transition_owner import session_shutdown_guard

    assert session_shutdown_guard()["status"] == "SESSION_SHUTDOWN_ALLOWED"


def test_stale_clear_routes_through_transition_owner_lock(monkeypatch, tmp_path):
    storage = _setup(monkeypatch, tmp_path)
    yesterday = (datetime.now(timezone.utc) - timedelta(days=1)).date().isoformat()
    tomorrow = (datetime.now(timezone.utc) + timedelta(days=1)).date().isoformat()
    pos = _open_position(order_id="STALE")
    pos["opened_at"] = f"{yesterday}T09:30:00+00:00"
    storage.write_json("positions.json", [pos])
    storage.write_json("orders.json", [_open_order(order_id="STALE")])

    import scripts.paper_clear_stale as clear_stale

    monkeypatch.setattr(
        clear_stale,
        "load_config",
        lambda: type("Cfg", (), {"trading_mode": "PAPER", "dhan_live_order_enabled": False, "allow_live_trading": False})(),
    )
    result = clear_stale.clear_stale_paper_position(symbol="INFY", reason="TEST", target_date=tomorrow)

    assert result["status"] == "STALE_POSITION_CLEARED"
    assert storage.read_json("positions.json", [])[0]["transition_owner"] == "paper_clear_stale.clear_stale_paper_position"


def test_daily_start_stale_reset_routes_through_transition_owner_lock(monkeypatch, tmp_path):
    storage = _setup(monkeypatch, tmp_path)
    yesterday = (datetime.now(timezone.utc) - timedelta(days=1)).date().isoformat()
    pos = _open_position(order_id="DAILY-STALE")
    pos["opened_at"] = f"{yesterday}T09:30:00+00:00"
    storage.write_json("positions.json", [pos])
    storage.write_json("stale_paper_position_archive.json", [])

    import scripts.daily_start as daily_start

    result = daily_start.reset_stale_paper_positions()

    assert result["closed_stale_paper_positions"]
    assert storage.read_json("positions.json", [])[0]["transition_owner"] == "daily_start.reset_stale_paper_positions"


def test_war_room_closed_order_sync_is_projection_only(monkeypatch, tmp_path):
    storage = _setup(monkeypatch, tmp_path)
    orders = [_open_order(order_id="WR")]
    positions = [_open_position(order_id="WR") | {"status": "CLOSED", "exit_price": 101.0, "exit_reason": "TEST"}]
    storage.write_json("orders.json", orders)

    from app.war_room_os import _sync_closed_orders

    synced = _sync_closed_orders(orders, positions)

    assert synced[0]["status"] == "CLOSED"
    assert storage.read_json("orders.json", [])[0]["status"] == "OPEN"


def test_startup_bootstrap_lease_and_heartbeat_prevent_entry_deadlock(monkeypatch, tmp_path):
    storage = _setup(monkeypatch, tmp_path)
    import scripts.paper_session_loop as loop

    monkeypatch.setattr(loop, "ROOT", tmp_path)
    monkeypatch.setattr(loop.Path, "cwd", lambda: tmp_path)
    monkeypatch.setattr(loop, "LOCK_FILE", tmp_path / "paper_session.lock")
    monkeypatch.setattr(loop, "STOP_FILE", tmp_path / "paper_session_stop.json")
    monkeypatch.setattr(loop, "HEARTBEAT_FILE", tmp_path / "paper_session_cycles.jsonl")
    monkeypatch.setattr(loop, "start_background_monitor", lambda *args, **kwargs: None)
    monkeypatch.setattr(loop, "stop_background_monitor", lambda *args, **kwargs: None)
    monkeypatch.setattr(loop, "session_start", lambda: {"session_start_status": "OK", "active": True})
    monkeypatch.setattr(loop, "session_stop", lambda: {"session_stop_status": "OK"})
    monkeypatch.setattr(loop, "load_config", lambda: type("Cfg", (), {"trading_mode": "PAPER", "allow_live_trading": False, "dhan_live_order_enabled": False, "dhan_exchange_segment": "NSE_EQ"})())
    monkeypatch.setattr(loop, "calendar_status", lambda _segment="NSE_EQ": {"market_session_status": "MARKET_OPEN"})
    monkeypatch.setattr(loop, "should_skip_provider", lambda _cal: False)
    monkeypatch.setattr(loop, "critical_state_blocker", lambda: {"blocked": False})
    monkeypatch.setattr(loop, "cycle_run", lambda: {"final_decision": "NO_TRADE", "candidate_id": None})
    monkeypatch.setattr(loop, "time", type("Time", (), {"sleep": staticmethod(lambda _seconds: None), "time": staticmethod(lambda: 1), "monotonic": staticmethod(lambda: 1)})())

    args = type("Args", (), {"paper": True, "interval_seconds": 1, "cycles": 0, "dry_run": False, "stop": False})()

    acquired, _lock = loop.acquire_lock(dry_run=False)
    assert acquired is True
    loop.release_lock()
    # Exercise only the bootstrap primitives used by the session loop so the test
    # stays deterministic and does not start runtime/provider work.
    from app.position_monitor import fast_monitor_health, write_heartbeat
    from app.position_transition_owner import acquire_monitor_lease, current_monitor_owner_id, heartbeat_monitor_lease

    lease = acquire_monitor_lease(owner_id=current_monitor_owner_id(), pid=os.getpid(), symbols=[])
    heartbeat = heartbeat_monitor_lease(owner_id=current_monitor_owner_id(), pid=os.getpid(), generation=lease["generation"], symbols=[])
    write_heartbeat(
        monitor_active=True,
        loop_interval_seconds=0.5,
        open_positions_count=0,
        status="NO_OPEN_POSITIONS",
        extra={"monitor_owner_ok": True, "monitor_owner_status": heartbeat["status"]},
    )

    health = fast_monitor_health(market_open=True)
    assert health["monitor_blocking_new_entries"] is False
