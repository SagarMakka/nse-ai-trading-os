from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from app.execution_store import DATABASE_NAME, ExecutionStore, SCHEMA_VERSION, shadow_record_entry


def _entry() -> tuple[dict, dict]:
    order = {
        "order_id": "ORD-1",
        "candidate_id": "CAND-1",
        "symbol": "INFY",
        "strategy": "TEST",
        "status": "FILLED",
        "mode": "PAPER",
        "created_at": "2026-07-11T09:15:00+00:00",
    }
    position = {
        "position_id": "ORD-1",
        "order_id": "ORD-1",
        "candidate_id": "CAND-1",
        "symbol": "INFY",
        "strategy": "TEST",
        "status": "OPEN",
        "mode": "PAPER",
    }
    return order, position


def test_schema_creation_and_versioned_migration(tmp_path: Path) -> None:
    store = ExecutionStore(tmp_path / "execution.sqlite")

    assert store.initialize() == SCHEMA_VERSION
    with store.connection() as conn:
        assert conn.execute("SELECT version FROM schema_migrations").fetchone()["version"] == 1
        assert conn.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"


def test_duplicate_entry_idempotency(tmp_path: Path) -> None:
    store = ExecutionStore(tmp_path / "execution.sqlite")
    order, position = _entry()

    assert store.record_entry(order, position, transaction_id="TXN-1")["status"] == "COMMITTED"
    assert store.record_entry(order, position, transaction_id="TXN-1")["status"] == "IDEMPOTENT"
    assert len(store.projection()["orders"]) == 1


@pytest.mark.parametrize("step", ["candidate_insert", "entry_intent_insert", "order_insert", "position_insert", "transition_insert"])
def test_transaction_rollback_for_every_entry_step(tmp_path: Path, step: str) -> None:
    store = ExecutionStore(tmp_path / f"{step}.sqlite")
    order, position = _entry()

    def inject(name: str) -> None:
        if name == step:
            raise RuntimeError("injected")

    with pytest.raises(RuntimeError, match="injected"):
        store.record_entry(order, position, fault_injector=inject)

    assert store.projection()["orders"] == []
    assert store.projection()["positions"] == []


def test_exit_intent_is_append_only_and_idempotent(tmp_path: Path) -> None:
    store = ExecutionStore(tmp_path / "execution.sqlite")
    order, position = _entry()
    store.record_entry(order, position)

    first = store.record_exit_intent("ORD-1", "STOP_LOSS")
    second = store.record_exit_intent("ORD-1", "STOP_LOSS")

    assert first["status"] == "EXIT_PENDING"
    assert second["status"] == "IDEMPOTENT"
    with store.connection() as conn:
        assert conn.execute("SELECT status FROM positions WHERE position_id='ORD-1'").fetchone()["status"] == "EXIT_PENDING"
        assert conn.execute("SELECT COUNT(*) AS count FROM transition_events WHERE aggregate_id='ORD-1'").fetchone()["count"] == 2


@pytest.mark.parametrize("step", ["exit_intent_insert", "position_exit_pending", "exit_transition_insert"])
def test_exit_intent_rollback_for_every_step(tmp_path: Path, step: str) -> None:
    store = ExecutionStore(tmp_path / f"{step}.sqlite")
    order, position = _entry()
    store.record_entry(order, position)

    def inject(name: str) -> None:
        if name == step:
            raise RuntimeError("injected exit failure")

    with pytest.raises(RuntimeError, match="injected exit failure"):
        store.record_exit_intent("ORD-1", "STOP_LOSS", fault_injector=inject)

    with store.connection() as conn:
        assert conn.execute("SELECT status FROM positions WHERE position_id='ORD-1'").fetchone()["status"] == "OPEN"
        assert conn.execute("SELECT COUNT(*) AS count FROM exit_intents").fetchone()["count"] == 0


def test_concurrent_writers_converge_on_one_idempotent_entry(tmp_path: Path) -> None:
    store = ExecutionStore(tmp_path / "execution.sqlite", timeout_seconds=2)
    store.initialize()
    order, position = _entry()

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda _: store.record_entry(order, position), range(4)))

    assert sum(row["status"] == "COMMITTED" for row in results) == 1
    assert sum(row["status"] == "IDEMPOTENT" for row in results) == 3


def test_replay_is_deterministic_and_projection_matches_json(tmp_path: Path) -> None:
    order, position = _entry()
    snapshot = {"orders": [order], "positions": [position], "daily_state": {"date": "2026-07-11", "trades": 0, "realized_pnl": 0}}
    first = ExecutionStore(tmp_path / "first.sqlite")
    second = ExecutionStore(tmp_path / "second.sqlite")

    assert first.replay_json_snapshot(snapshot)["entries"] == 1
    second.replay_json_snapshot(snapshot)

    assert first.projection() == second.projection()
    assert first.projection_comparison_report(snapshot)["status"] == "MATCH"


def test_projection_report_detects_divergence(tmp_path: Path) -> None:
    store = ExecutionStore(tmp_path / "execution.sqlite")
    order, position = _entry()
    snapshot = {"orders": [order], "positions": [position], "daily_state": {}}
    store.replay_json_snapshot(snapshot)
    snapshot["positions"][0]["status"] = "CLOSED"

    report = store.projection_comparison_report(snapshot)

    assert report["status"] == "DIVERGED"
    assert report["differences"] == ["positions"]


def test_shadow_disabled_by_default_does_not_create_database(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.delenv("NSE_EXECUTION_STORE_SHADOW_ENABLED", raising=False)
    import app.storage as storage

    monkeypatch.setattr(storage, "DATA", tmp_path)
    order, position = _entry()

    result = shadow_record_entry(order, position, "TXN-1")

    assert result["status"] == "DISABLED"
    assert not (tmp_path / DATABASE_NAME).exists()


def test_shadow_enabled_writes_only_to_temporary_state_root(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("NSE_EXECUTION_STORE_SHADOW_ENABLED", "true")
    import app.storage as storage

    monkeypatch.setattr(storage, "DATA", tmp_path)
    order, position = _entry()

    result = shadow_record_entry(order, position, "TXN-1")

    assert result["status"] == "COMMITTED"
    assert (tmp_path / DATABASE_NAME).exists()
