from __future__ import annotations

import os
import hashlib
import json
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from threading import Barrier, Thread

import pytest
import pytest as _pytest_containment

from app import storage

pytestmark = _pytest_containment.mark.allow_subprocess("python")


def _tmp_state(monkeypatch, tmp_path):
    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()


def _running_lease(coord, *, expired: bool = False, trading_date: str | None = None):
    identity = coord.process_identity(os.getpid())
    lease = {
        "status": "SESSION_RUNNING",
        "lifecycle_state": "SESSION_RUNNING",
        "generation": 7,
        "session_id": "PS-R21",
        "pid": os.getpid(),
        "process_identity": identity["identity"],
        "process_start_time": identity["process_start_time"],
        "trading_date": trading_date or coord._today_ist(),
        "expires_at": coord._iso(coord._now() + timedelta(seconds=-1 if expired else 60)),
        "stop_fence": {"active": False, "generation": 0},
    }
    storage.write_json(coord.RUNTIME_LEASE_FILE, lease)
    return lease


def _empty_execution_snapshot() -> dict:
    return {
        "source_generation": "R21-AUTHORITY-CLOSURE-EMPTY",
        "orders": [],
        "positions": [],
        "daily_state": {
            "date": "2026-08-04",
            "trades": 0,
            "realized_pnl": 0.0,
            "net_realized_pnl": 0.0,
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


def _execution_manifest(snapshot: dict, manifest_id: str = "R21-AUTHORITY-M1") -> dict:
    from app.canonical_execution_store import reconcile_snapshot

    report = reconcile_snapshot(snapshot)
    fixture_hash = hashlib.sha256(
        json.dumps(snapshot, sort_keys=True, separators=(",", ":"), default=str).encode()
    ).hexdigest()
    return {
        "manifest_id": manifest_id,
        "source_hashes": report["source_hashes"],
        "source_generation": snapshot["source_generation"],
        "schema_version": 1,
        "canonical_generation": report["generation"],
        "source_file_hashes": {"r21-authority-fixture.json": fixture_hash},
        "source_manifest_digest": snapshot["source_generation"],
    }


def _active_execution_store(tmp_path):
    from app.canonical_execution_store import CanonicalExecutionStore, database_path

    store = CanonicalExecutionStore(database_path(tmp_path))
    snapshot = _empty_execution_snapshot()
    manifest = _execution_manifest(snapshot)
    store.import_snapshot(snapshot, manifest)
    store.activate(manifest["manifest_id"], manifest["source_hashes"])
    store.project_json_compatibility()
    return store


def _entry_payload(symbol: str = "INFY", *, order_id: str = "R21-O1") -> tuple[dict, dict]:
    position_id = f"POS-{order_id}"
    order = {
        "mode": "PAPER",
        "order_id": order_id,
        "position_id": position_id,
        "candidate_id": f"CAND-{order_id}",
        "status": "FILLED",
        "symbol": symbol,
        "direction": "BUY",
        "quantity": 1,
        "entry_price": 100.0,
        "created_at": "2026-08-04T09:20:00+05:30",
    }
    position = {
        "mode": "PAPER",
        "position_id": position_id,
        "order_id": order_id,
        "status": "OPEN",
        "symbol": symbol,
        "direction": "BUY",
        "quantity": 1,
        "entry_price": 100.0,
        "opened_at": "2026-08-04T09:20:00+05:30",
    }
    return order, position


def _commit_open_position(store, symbol: str = "INFY", *, order_id: str = "R21-O1"):
    order, position = _entry_payload(symbol, order_id=order_id)
    store.commit_entry(order, position, idempotency_key=f"ENTRY:{order_id}")
    return position


def _md_event(symbol: str = "INFY"):
    from app.canonical_market_data_plane import NormalizedProviderEvent, PROVIDER_DHAN

    ts = datetime(2026, 8, 4, 4, 0, tzinfo=timezone.utc)
    return NormalizedProviderEvent(
        canonical_symbol=symbol,
        exchange="NSE",
        series="EQ",
        provider=PROVIDER_DHAN,
        provider_instrument_id=f"DHAN:{symbol}",
        feed_session_id="r21-test-feed",
        connection_id="r21-test-conn",
        exchange_timestamp=ts,
        provider_timestamp=ts,
        local_receive_timestamp=ts,
        monotonic_receive_marker=1.0,
        last_price=100.0,
        cumulative_volume=100,
        sequence=1,
    )


def _md_candle(symbol: str = "INFY"):
    from app.canonical_market_data_plane import CANDLE_COMPLETE

    ts = datetime(2026, 8, 4, 4, 0, tzinfo=timezone.utc)
    return {
        "symbol": symbol,
        "bucket_start": ts.isoformat(),
        "open": 100,
        "high": 101,
        "low": 99,
        "close": 100,
        "volume": 100,
        "tick_count": 1,
        "provider_provenance": ["DHAN"],
        "first_event_timestamp": ts.isoformat(),
        "last_event_timestamp": ts.isoformat(),
        "completion_state": CANDLE_COMPLETE,
        "data_quality_state": CANDLE_COMPLETE,
    }


def test_expired_runtime_cannot_self_revive(monkeypatch, tmp_path):
    _tmp_state(monkeypatch, tmp_path)
    import app.runtime_lifecycle_coordinator as coord

    before = _running_lease(coord, expired=True)
    result = coord.heartbeat_runtime_lease(
        pid=os.getpid(), generation=7, session_id="PS-R21", status="SESSION_RUNNING"
    )

    assert result["status"] == "LEASE_EXPIRED"
    assert storage.read_json(coord.RUNTIME_LEASE_FILE, {})["expires_at"] == before["expires_at"]


def test_runtime_release_waits_for_exact_owner_process_exit(monkeypatch, tmp_path):
    _tmp_state(monkeypatch, tmp_path)
    import app.runtime_lifecycle_coordinator as coord

    lease = coord.reserve_starting_lease(command="r21-test-child", owner="r21-test")
    child_code = """
import os, sys
from app import storage
import app.runtime_lifecycle_coordinator as coord

generation = int(os.environ["NSE_R21_RUNTIME_GENERATION"])
session_id = os.environ["NSE_R21_RUNTIME_SESSION_ID"]
bound = coord.bind_lease_to_process(
    pid=os.getpid(),
    generation=generation,
    session_id=session_id,
    command="r21-test-child",
    bound_role="r21_subprocess_owner",
)
print("BOUND:" + bound["status"], flush=True)
for raw in sys.stdin:
    command = raw.strip()
    if command == "terminal":
        check = coord.validate_runtime_lease_authority(
            pid=os.getpid(),
            generation=generation,
            session_id=session_id,
            allow_stop_fence=True,
        )
        if not check.get("ok"):
            print("TERMINAL_REJECTED:" + check["status"], flush=True)
            continue
        storage.write_json(
            coord.PAPER_SESSION_STATE_FILE,
            {
                "status": "SESSION_TERMINAL_WRITTEN",
                "session_id": session_id,
                "generation": generation,
                "pid": os.getpid(),
                "paper_only": True,
            },
        )
        print("TERMINAL_WRITTEN", flush=True)
    elif command == "exit":
        print("EXITING", flush=True)
        break
"""
    env = dict(os.environ)
    env["NSE_R21_RUNTIME_GENERATION"] = str(lease["generation"])
    env["NSE_R21_RUNTIME_SESSION_ID"] = str(lease["session_id"])
    proc = subprocess.Popen(
        [sys.executable, "-c", child_code],
        cwd=str(tmp_path),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=env,
    )
    try:
        assert proc.stdout is not None
        assert proc.stdin is not None
        assert proc.stdout.readline().strip() == "BOUND:LEASE_BOUND"

        fenced = coord.request_stop_fence(reason="R21_TERMINATE", requested_by="test")
        proc.stdin.write("terminal\n")
        proc.stdin.flush()
        assert proc.stdout.readline().strip() == "TERMINAL_WRITTEN"

        terminal_state = storage.read_json(coord.PAPER_SESSION_STATE_FILE, {})
        release_alive = coord.release_runtime_lease(
            reason="SESSION_CLOSED_CLEAN",
            generation=lease["generation"],
            session_id=lease["session_id"],
        )
        blocking = coord.blocking_runtime_lease()
        persisted = storage.read_json(coord.RUNTIME_LEASE_FILE, {})

        assert terminal_state["status"] == "SESSION_TERMINAL_WRITTEN"
        assert release_alive["status"] == "LEASE_RELEASE_REQUIRES_OWNER_ABSENCE"
        assert blocking["blocked"] is True
        assert persisted["status"] == "SESSION_STOPPING"
        assert persisted["pid"] == proc.pid
        assert persisted["stop_fence"] == fenced["stop_fence"]

        proc.stdin.write("exit\n")
        proc.stdin.flush()
        assert proc.stdout.readline().strip() == "EXITING"
        assert proc.wait(timeout=5) == 0

        released = coord.release_runtime_lease(
            reason="SESSION_CLOSED_CLEAN",
            generation=lease["generation"],
            session_id=lease["session_id"],
        )

        assert released["status"] == "LEASE_RELEASED"
        assert released["lease"]["status"] == "STOPPED"
        assert released["lease"]["lifecycle_state"] == "SESSION_CLOSED_CLEAN"
        assert released["lease"]["stop_fence"]["active"] is True
    finally:
        if proc.poll() is None:
            proc.stdin.write("exit\n") if proc.stdin else None
            proc.stdin.flush() if proc.stdin else None
            proc.wait(timeout=5)


def test_stop_fence_is_not_lost_by_following_heartbeat(monkeypatch, tmp_path):
    _tmp_state(monkeypatch, tmp_path)
    import app.runtime_lifecycle_coordinator as coord

    _running_lease(coord)
    fenced = coord.request_stop_fence(reason="R21_TEST", requested_by="operator")
    heartbeat = coord.heartbeat_runtime_lease(
        pid=os.getpid(), generation=7, session_id="PS-R21", status="SESSION_RUNNING"
    )

    persisted = storage.read_json(coord.RUNTIME_LEASE_FILE, {})
    assert heartbeat["status"] == "LEASE_STOP_FENCED"
    assert persisted["stop_fence"] == fenced["stop_fence"]


def test_econ_open_db_position_visible_when_json_missing(monkeypatch, tmp_path):
    _tmp_state(monkeypatch, tmp_path)
    import app.position_monitor as monitor

    store = _active_execution_store(tmp_path)
    _commit_open_position(store, "INFY", order_id="R21-OPEN-MISSING-JSON")
    (tmp_path / "positions.json").unlink(missing_ok=True)

    rows = monitor.open_paper_positions()

    assert [row["symbol"] for row in rows] == ["INFY"]
    assert rows[0]["status"] == "OPEN"


def test_econ_open_db_position_visible_when_json_zero(monkeypatch, tmp_path):
    _tmp_state(monkeypatch, tmp_path)
    import app.position_monitor as monitor

    store = _active_execution_store(tmp_path)
    _commit_open_position(store, "TCS", order_id="R21-OPEN-JSON-ZERO")
    with storage.canonical_projection_write_context():
        storage.write_json("positions.json", [])

    rows = monitor.open_paper_positions()

    assert [row["symbol"] for row in rows] == ["TCS"]


def test_econ_projection_pending_keeps_open_visible_and_blocks_new_entry(monkeypatch, tmp_path):
    _tmp_state(monkeypatch, tmp_path)
    from app.canonical_execution_store import CanonicalStoreError, canonical_operational_snapshot

    store = _active_execution_store(tmp_path)
    _commit_open_position(store, "WIPRO", order_id="R21-PENDING-1")

    snapshot = canonical_operational_snapshot()
    assert snapshot is not None
    assert snapshot["projection_healthy"] is False
    assert [row["symbol"] for row in snapshot["positions"]] == ["WIPRO"]

    order, position = _entry_payload("HCLTECH", order_id="R21-PENDING-2")
    with pytest.raises(CanonicalStoreError, match="CANONICAL_PROJECTION_DIVERGED"):
        store.commit_entry(order, position, idempotency_key="ENTRY:R21-PENDING-2")


def test_econ_exit_pending_visible_to_monitor_shutdown_and_eod(monkeypatch, tmp_path):
    _tmp_state(monkeypatch, tmp_path)
    import app.position_monitor as monitor
    import scripts.eod_paper_reconcile as eod
    from app.position_transition_owner import session_shutdown_guard

    store = _active_execution_store(tmp_path)
    position = _commit_open_position(store, "SBIN", order_id="R21-EXIT-PENDING")
    store.project_json_compatibility()
    store.request_exit(
        position["position_id"],
        "STOP_LOSS",
        expected_generation=0,
        idempotency_key="EXIT:R21-EXIT-PENDING",
    )
    with storage.canonical_projection_write_context():
        storage.write_json("positions.json", [])

    monitor_rows = monitor.open_paper_positions()
    shutdown = session_shutdown_guard()
    reconciliation = eod.reconcile()

    assert [(row["symbol"], row["status"]) for row in monitor_rows] == [("SBIN", "EXIT_PENDING")]
    assert shutdown["ok"] is False
    assert reconciliation["open_positions_count"] == 1
    assert reconciliation["final_verdict"] == "MANUAL_REVIEW_OPEN_POSITIONS"


def test_econ_stale_json_open_cannot_fabricate_db_exposure(monkeypatch, tmp_path):
    _tmp_state(monkeypatch, tmp_path)
    import app.position_monitor as monitor
    import scripts.eod_paper_reconcile as eod
    from app.position_transition_owner import session_shutdown_guard

    _active_execution_store(tmp_path)
    stale = {
        "mode": "PAPER",
        "status": "OPEN",
        "symbol": "STALEJSON",
        "order_id": "STALE-JSON-O1",
    }
    with storage.canonical_projection_write_context():
        storage.write_json("positions.json", [stale])

    assert monitor.open_paper_positions() == []
    assert session_shutdown_guard()["ok"] is True
    assert eod.reconcile()["open_positions_count"] == 0


def test_econ_projection_write_exception_does_not_hide_committed_open(monkeypatch, tmp_path):
    _tmp_state(monkeypatch, tmp_path)
    from app.canonical_execution_store import CanonicalStoreError, canonical_operational_snapshot

    store = _active_execution_store(tmp_path)
    _commit_open_position(store, "AXISBANK", order_id="R21-PROJECT-FAIL")

    def fail(_snapshot):
        raise OSError("projection write failed")

    with pytest.raises(CanonicalStoreError, match="CANONICAL_PROJECTION_DIVERGED"):
        store.project(fail)

    snapshot = canonical_operational_snapshot()
    assert snapshot is not None
    assert snapshot["projection_healthy"] is False
    assert [(row["symbol"], row["status"]) for row in snapshot["positions"]] == [("AXISBANK", "OPEN")]


def test_econ_reprojection_recovers_without_duplicate_transition(monkeypatch, tmp_path):
    _tmp_state(monkeypatch, tmp_path)

    store = _active_execution_store(tmp_path)
    position = _commit_open_position(store, "ICICIBANK", order_id="R21-REPROJECT")
    with pytest.raises(Exception):
        store.project(lambda _snapshot: (_ for _ in ()).throw(OSError("projection")))

    recovered = store.project_json_compatibility()
    positions = storage.read_json("positions.json", [])
    transitions = storage.read_json("trade_journal.json", [])

    assert recovered["status"] == "PROJECTED"
    assert [(row["symbol"], row["status"]) for row in positions] == [("ICICIBANK", "OPEN")]
    assert [
        row for row in transitions
        if row.get("aggregate_type") == "POSITION" and row.get("aggregate_id") == position["position_id"]
    ] == [
        row for row in transitions
        if row.get("to_state") == "OPEN" and row.get("aggregate_id") == position["position_id"]
    ]


def test_active_supervisor_claim_is_unique(monkeypatch, tmp_path):
    _tmp_state(monkeypatch, tmp_path)
    import app.runtime_lifecycle_coordinator as coord

    first = coord.claim_supervisor_authority(pid=os.getpid())
    second = coord.claim_supervisor_authority(pid=os.getpid())

    assert first["ok"] is True
    assert second["status"] == "SUPERVISOR_AUTHORITY_ALREADY_CLAIMED"


def test_partial_final30_is_diagnostic_only(monkeypatch, tmp_path):
    _tmp_state(monkeypatch, tmp_path)
    import app.adaptive_universe as universe
    import app.final30_guard as guard

    rows = [
        {"symbol": f"R21{i}", "fresh_ltp": True, "fresh_candle": True, "current_day_validated": True}
        for i in range(29)
    ]
    payload = universe.create_progressive_lock(rows, paper=True, persist=False)
    snapshot = guard.validate_final30_contract(payload, trading_date=payload["date"])

    assert payload["final_30_lock_status"] == "BLOCK_NEW_ORDERS"
    assert payload["can_trade_partial_universe"] is False
    assert snapshot["ok"] is False


def test_market_data_worker_claim_is_atomic_and_stale_generation_is_fenced(monkeypatch, tmp_path):
    _tmp_state(monkeypatch, tmp_path)
    from app.canonical_market_data_plane import CanonicalMarketDataStore, MarketDataWorkerAuthority

    store = CanonicalMarketDataStore(tmp_path / "canonical.sqlite")
    first = MarketDataWorkerAuthority(store, ttl_seconds=60)
    second = MarketDataWorkerAuthority(store, ttl_seconds=60)
    claim = first.claim()
    duplicate = second.claim()

    assert claim["ok"] is True
    assert duplicate["status"] == "MARKET_DATA_WORKER_AUTHORITY_ALREADY_CLAIMED"

    # A newer generation replaces the recorded identity only after the old
    # owner has been proven absent; the old worker's heartbeat then cannot
    # renew or resume canonical writes.
    with store.connect() as conn:
        conn.execute(
            "UPDATE market_data_worker_authority SET generation=generation+1, process_identity='stale-owner'"
        )
    assert first.heartbeat()["status"] in {
        "MARKET_DATA_WORKER_GENERATION_MISMATCH",
        "MARKET_DATA_WORKER_PROCESS_IDENTITY_INVALID",
    }


def test_market_data_stale_worker_cannot_commit_canonical_writes(monkeypatch, tmp_path):
    _tmp_state(monkeypatch, tmp_path)
    from app.canonical_market_data_plane import CanonicalMarketDataStore, MarketDataWorkerAuthority

    store = CanonicalMarketDataStore(tmp_path / "canonical.sqlite")
    authority = MarketDataWorkerAuthority(store, ttl_seconds=60)
    assert authority.claim()["ok"] is True
    store.set_write_guard(lambda: authority.validate())

    with store.connect() as conn:
        conn.execute(
            "UPDATE market_data_worker_authority SET generation=generation+1, process_identity='stale-owner'"
        )

    event = _md_event("INFY")
    candle = _md_candle("INFY")
    lease_event = {
        "scope": "SYMBOL",
        "symbol": "INFY",
        "old_provider": "DHAN",
        "new_provider": "ZERODHA",
        "reason": "R21_TEST",
        "decision_timestamp": candle["bucket_start"],
        "effective_timestamp": candle["bucket_start"],
        "candle_boundary_status": "BOUNDARY_OK",
        "lease_generation": 1,
    }
    health = {
        "provider": "DHAN",
        "health_state": "HEALTHY",
        "reason": "R21_TEST",
        "observed_at": candle["bucket_start"],
    }

    with pytest.raises(RuntimeError, match="MARKET_DATA_WORKER_AUTHORITY_LOST"):
        store.append_raw_events([event])
    with pytest.raises(RuntimeError, match="MARKET_DATA_WORKER_AUTHORITY_LOST"):
        store.record_lease(lease_event)
    with pytest.raises(RuntimeError, match="MARKET_DATA_WORKER_AUTHORITY_LOST"):
        store.upsert_candle("candles_1m", candle)
    with pytest.raises(RuntimeError, match="MARKET_DATA_WORKER_AUTHORITY_LOST"):
        store.record_health(health)
    with pytest.raises(RuntimeError, match="MARKET_DATA_WORKER_AUTHORITY_LOST"):
        store.append_market_data_batch(
            raw_events=[event],
            canonical_events=[(event, 1, False)],
            lease_events=[lease_event],
            candles_1m=[candle],
            candles_5m=[],
        )


def test_market_data_dual_claim_has_exactly_one_winner(monkeypatch, tmp_path):
    _tmp_state(monkeypatch, tmp_path)
    from app.canonical_market_data_plane import CanonicalMarketDataStore, MarketDataWorkerAuthority

    store = CanonicalMarketDataStore(tmp_path / "canonical.sqlite")
    store.initialize()
    barrier = Barrier(2)
    results: list[dict] = []

    def claim() -> None:
        barrier.wait()
        results.append(MarketDataWorkerAuthority(store).claim())

    threads = [Thread(target=claim), Thread(target=claim)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=5)

    assert len(results) == 2
    assert sum(bool(result.get("ok")) for result in results) == 1
    assert {result.get("status") for result in results} == {
        "MARKET_DATA_WORKER_AUTHORITY_CLAIMED",
        "MARKET_DATA_WORKER_AUTHORITY_ALREADY_CLAIMED",
    }


def test_market_data_dual_start_reservation_has_exactly_one_winner(monkeypatch, tmp_path):
    _tmp_state(monkeypatch, tmp_path)
    from app.canonical_market_data_plane import CanonicalMarketDataStore, MarketDataWorkerAuthority

    store = CanonicalMarketDataStore(tmp_path / "canonical.sqlite")
    store.initialize()
    barrier = Barrier(2)
    results: list[dict] = []

    def reserve() -> None:
        barrier.wait()
        results.append(MarketDataWorkerAuthority(store).reserve_start(command="r21-md-worker"))

    threads = [Thread(target=reserve), Thread(target=reserve)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=5)

    assert len(results) == 2
    assert sum(bool(result.get("ok")) for result in results) == 1
    assert {result.get("status") for result in results} == {
        "MARKET_DATA_WORKER_START_RESERVED",
        "MARKET_DATA_WORKER_AUTHORITY_ALREADY_CLAIMED",
    }


def test_market_data_direct_run_must_adopt_start_authority(monkeypatch, tmp_path):
    _tmp_state(monkeypatch, tmp_path)
    from app.canonical_market_data_plane import CanonicalMarketDataStore, MarketDataWorkerAuthority

    store = CanonicalMarketDataStore(tmp_path / "canonical.sqlite")
    launcher = MarketDataWorkerAuthority(store)
    reservation = launcher.reserve_start(command="r21-md-worker")
    direct = MarketDataWorkerAuthority(store).claim(command="r21-md-worker")
    adopted = MarketDataWorkerAuthority(store).claim(
        command="r21-md-worker",
        start_token=reservation["start_token"],
    )

    assert reservation["status"] == "MARKET_DATA_WORKER_START_RESERVED"
    assert direct["status"] in {
        "MARKET_DATA_WORKER_START_IN_PROGRESS",
        "MARKET_DATA_WORKER_AUTHORITY_ALREADY_CLAIMED",
    }
    assert adopted["status"] == "MARKET_DATA_WORKER_AUTHORITY_CLAIMED"


def test_market_data_stop_records_intent_without_false_release(monkeypatch, tmp_path):
    _tmp_state(monkeypatch, tmp_path)
    from app.canonical_market_data_plane import CanonicalMarketDataStore, MarketDataWorkerAuthority

    store = CanonicalMarketDataStore(tmp_path / "canonical.sqlite")
    authority = MarketDataWorkerAuthority(store)
    assert authority.claim()["ok"] is True
    stopped = authority.request_stop(reason="R21_TEST")

    assert stopped["status"] == "MARKET_DATA_WORKER_STOP_INTENT_RECORDED"
    assert authority.release_after_owner_absent()["status"] == "MARKET_DATA_WORKER_RELEASE_REQUIRES_OWNER_ABSENCE"


def test_supervisor_start_requires_exact_caller_pid(monkeypatch, tmp_path):
    _tmp_state(monkeypatch, tmp_path)
    import app.runtime_lifecycle_coordinator as coord

    claim = coord.claim_supervisor_authority(pid=os.getpid())
    monkeypatch.setattr(coord, "_active_or_blocking_processes", lambda: {"blocked": False})
    monkeypatch.setattr(coord, "_start_tmux", lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("must not launch")))
    result = coord.start_paper_session(
        requested_by="market_open_supervisor",
        supervisor_generation=claim["lease"]["generation"],
        supervisor_pid=os.getpid() + 1,
    )

    assert result["status"] == "PAPER_SESSION_NOT_STARTED_STALE_SUPERVISOR"
    assert result["supervisor_authority"]["status"] == "SUPERVISOR_PID_MISMATCH"


def test_supervisor_same_generation_reused_pid_identity_is_rejected(monkeypatch, tmp_path):
    _tmp_state(monkeypatch, tmp_path)
    import app.runtime_lifecycle_coordinator as coord

    claim = coord.claim_supervisor_authority(pid=os.getpid())
    generation = claim["lease"]["generation"]
    lease = storage.read_json(coord.SUPERVISOR_LEASE_FILE, {})
    lease["process_identity"] = "different-process-start-identity"
    storage.write_json(coord.SUPERVISOR_LEASE_FILE, lease)
    monkeypatch.setattr(coord, "_active_or_blocking_processes", lambda: {"blocked": False})
    monkeypatch.setattr(coord, "_start_tmux", lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("must not launch")))

    heartbeat = coord.heartbeat_supervisor_authority(generation=generation, pid=os.getpid())
    release = coord.release_supervisor_authority(generation=generation, pid=os.getpid())
    start = coord.start_paper_session(
        requested_by="market_open_supervisor",
        supervisor_generation=generation,
        supervisor_pid=os.getpid(),
    )

    assert heartbeat["status"] == "SUPERVISOR_PROCESS_IDENTITY_INVALID"
    assert release["status"] == "SUPERVISOR_PROCESS_IDENTITY_INVALID"
    assert start["status"] == "PAPER_SESSION_NOT_STARTED_STALE_SUPERVISOR"
    assert start["supervisor_authority"]["status"] == "SUPERVISOR_PROCESS_IDENTITY_INVALID"
    assert storage.read_json(coord.SUPERVISOR_LEASE_FILE, {})["status"] == "ACTIVE"


def test_supervisor_dual_claim_has_exactly_one_winner(monkeypatch, tmp_path):
    _tmp_state(monkeypatch, tmp_path)
    import app.runtime_lifecycle_coordinator as coord

    barrier = Barrier(2)
    results: list[dict] = []

    def claim() -> None:
        barrier.wait()
        results.append(coord.claim_supervisor_authority(pid=os.getpid()))

    threads = [Thread(target=claim), Thread(target=claim)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=5)

    assert len(results) == 2
    assert sum(bool(result.get("ok")) for result in results) == 1
    assert {result.get("status") for result in results} == {
        "SUPERVISOR_AUTHORITY_CLAIMED",
        "SUPERVISOR_AUTHORITY_ALREADY_CLAIMED",
    }
