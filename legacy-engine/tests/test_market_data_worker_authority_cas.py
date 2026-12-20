"""Concurrency regressions for the canonical market-data worker lease."""

from __future__ import annotations

import os
import threading
from datetime import datetime, timezone

from app.canonical_market_data_plane import CanonicalMarketDataStore
from scripts.nse_market_data_plane import MarketDataWorkerAuthority


NOW = datetime(2026, 9, 16, 4, 0, tzinfo=timezone.utc)


def _authority(tmp_path):
    store = CanonicalMarketDataStore(tmp_path / "plane.sqlite")
    authority = MarketDataWorkerAuthority(store, ttl_seconds=60)
    identity = {
        "alive": True,
        "identity": "test-process-identity",
        "pid": os.getpid(),
        "process_start_time": "test-start",
        "executable": "python",
        "command": "pytest authority cas",
    }
    authority._identity = lambda pid=None: dict(identity)  # type: ignore[method-assign]
    assert authority.claim(command="pytest authority cas", now=NOW)["ok"]
    return authority, store


def test_same_owner_concurrent_heartbeat_cannot_self_evict(tmp_path, monkeypatch):
    """Two same-owner callers reading one revision must both renew successfully.

    The synchronization deliberately forces the pre-fix implementation to use
    one stale revision.  The corrected implementation serializes the
    read/compare/update transaction on the shared authority object.
    """

    authority, store = _authority(tmp_path)
    original_validate = authority.validate
    rendezvous = threading.Barrier(2, timeout=5)
    results: list[dict] = []
    result_lock = threading.Lock()

    def synchronized_validate(*, now=None, generation=None, pid=None):
        result = original_validate(now=now, generation=generation, pid=pid)
        # Baseline R21.8.7 has no shared heartbeat lock.  Force both callers to
        # retain the same CAS snapshot there; the fixed implementation already
        # holds its lock while validating and must not rendezvous here.
        if not hasattr(authority, "_heartbeat_lock"):
            rendezvous.wait()
        return result

    monkeypatch.setattr(authority, "validate", synchronized_validate)

    def call():
        result = authority.heartbeat(now=NOW)
        with result_lock:
            results.append(result)

    threads = [threading.Thread(target=call) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=5)
    assert all(not thread.is_alive() for thread in threads)
    assert len(results) == 2
    assert all(result["ok"] for result in results), results
    assert all(result["status"] == "MARKET_DATA_WORKER_HEARTBEAT_OK" for result in results)


def test_foreign_owner_takeover_remains_fail_closed(tmp_path):
    authority, store = _authority(tmp_path)
    with store.connect() as conn:
        conn.execute(
            "UPDATE market_data_worker_authority SET generation=generation+1,pid=?,process_identity=? WHERE authority_key=1",
            (os.getpid() + 100000, "foreign-process"),
        )
    result = authority.heartbeat(now=NOW)
    assert result["ok"] is False
    assert result["status"] in {
        "MARKET_DATA_WORKER_GENERATION_MISMATCH",
        "MARKET_DATA_WORKER_PID_MISMATCH",
        "MARKET_DATA_WORKER_PROCESS_IDENTITY_INVALID",
    }


def test_duplicate_start_rejection_remains_intact(tmp_path):
    authority, store = _authority(tmp_path)
    second = MarketDataWorkerAuthority(store, ttl_seconds=60)
    identity = {
        "alive": True,
        "identity": "test-process-identity",
        "pid": os.getpid(),
        "process_start_time": "test-start",
        "executable": "python",
        "command": "pytest authority cas",
    }
    second._identity = lambda pid=None: dict(identity)  # type: ignore[method-assign]
    result = second.claim(command="pytest duplicate", now=NOW)
    assert result["ok"] is False
    assert result["status"] == "MARKET_DATA_WORKER_AUTHORITY_ALREADY_CLAIMED"
