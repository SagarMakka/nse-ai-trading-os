from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path

import pytest

from app.canonical_execution_store import (
    CANONICAL_OPERATION_IDENTITY_CONFLICT,
    DATABASE_NAME,
    SCHEMA_VERSION,
    CanonicalExecutionStore,
    CanonicalStoreError,
    InvalidTransition,
    reconcile_snapshot,
)


def _empty_snapshot() -> dict:
    return {
        "source_generation": "EXEC-006-EMPTY-FIXTURE",
        "orders": [],
        "positions": [],
        "daily_state": {
            "realized_pnl": 0.0,
            "net_realized_pnl": 0.0,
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


def _manifest(snapshot: dict, manifest_id: str = "M1") -> dict:
    report = reconcile_snapshot(snapshot)
    return {
        "manifest_id": manifest_id,
        "source_hashes": report["source_hashes"],
        "source_generation": snapshot["source_generation"],
        "source_file_hashes": {"fixture-snapshot.json": _fingerprint(snapshot)},
        "source_manifest_digest": snapshot["source_generation"],
        "schema_version": SCHEMA_VERSION,
        "canonical_generation": report["generation"],
    }


def _fingerprint(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()
    ).hexdigest()


def _active_store(root: Path) -> CanonicalExecutionStore:
    seed = _empty_snapshot()
    store = CanonicalExecutionStore(root / DATABASE_NAME)
    store.import_snapshot(seed, _manifest(seed))
    store.activate("M1", reconcile_snapshot(seed)["source_hashes"])
    store.project(lambda _payload: None)
    store.commit_entry(
        {
            "order_id": "O1",
            "candidate_id": "C1",
            "status": "FILLED",
            "symbol": "ALPHA",
            "direction": "BUY",
            "quantity": 1,
            "entry_price": 100.0,
        },
        {
            "position_id": "P1",
            "order_id": "O1",
            "status": "OPEN",
            "symbol": "ALPHA",
            "direction": "BUY",
            "quantity": 1,
            "entry_price": 100.0,
            "pnl": 0.0,
        },
        idempotency_key="ENTRY:P1",
    )
    store.project(lambda _payload: None)
    return store


def _valid_fill(
    *,
    price: float = 105.0,
    evidence_id: str = "QUOTE-1",
    exit_intent_id: str = "EXIT:REQUEST:P1",
) -> dict:
    pnl = price - 100.0
    return {
        "position_id": "P1",
        "order_id": "O1",
        "exit_intent_id": exit_intent_id,
        "symbol": "ALPHA",
        "direction": "BUY",
        "quantity": 1,
        "entry_price": 100.0,
        "exit_price": price,
        "exit_fill_price": price,
        "gross_pnl": pnl,
        "paper_charges": 0.0,
        "net_pnl": pnl,
        "pnl": pnl,
        "exit_quote": {
            "evidence_id": evidence_id,
            "quote_generation": evidence_id,
            "source": "fixture",
            "price": price,
            "event_timestamp": "2026-07-14T09:15:00+00:00",
        },
    }


def _pending_exit(store: CanonicalExecutionStore) -> dict:
    return store.request_exit(
        "P1",
        "TARGET",
        expected_generation=0,
        idempotency_key="REQUEST:P1",
        payload={"accepted_exit_quote": _valid_fill()["exit_quote"]},
    )


def _assert_pending_without_economic_close(store: CanonicalExecutionStore) -> None:
    with store.connection() as conn:
        assert conn.execute(
            "SELECT status FROM positions WHERE position_id='P1'"
        ).fetchone()[0] == "EXIT_PENDING"
        assert conn.execute("SELECT COUNT(*) FROM pnl_postings").fetchone()[0] == 0
        assert conn.execute(
            "SELECT COUNT(*) FROM execution_audit_events "
            "WHERE event_type='POSITION_CLOSED'"
        ).fetchone()[0] == 0


@pytest.mark.parametrize(
    ("result", "message"),
    [
        ({}, "CANONICAL_EXIT_FILL_INCOMPLETE_RESULT"),
        (_valid_fill(price=105.0) | {"exit_price": None, "exit_fill_price": None}, "CANONICAL_EXIT_FILL_MISSING_PRICE"),
        (_valid_fill(price=105.0) | {"exit_quote": {}}, "CANONICAL_EXIT_FILL_MISSING_EVIDENCE"),
        (_valid_fill(price=105.0) | {"gross_pnl": 0.0, "net_pnl": 0.0, "pnl": 0.0}, "CANONICAL_EXIT_FILL_PNL_MISMATCH"),
        (_valid_fill(price=105.0) | {"exit_quote": {"evidence_id": "BAD", "price": 104.0}}, "CANONICAL_EXIT_FILL_EVIDENCE_MISMATCH"),
    ],
    ids=[
        "empty-result",
        "missing-price",
        "missing-evidence",
        "zero-pnl-default",
        "quote-price-mismatch",
    ],
)
def test_incomplete_close_result_cannot_commit_or_default_zero_pnl(
    tmp_path: Path, result: dict, message: str
) -> None:
    store = _active_store(tmp_path)
    pending = _pending_exit(store)

    with pytest.raises(InvalidTransition, match=message):
        store.commit_exit(
            pending["exit_intent_id"],
            expected_generation=1,
            result=result,
            idempotency_key="FILL:P1",
        )

    _assert_pending_without_economic_close(store)


def test_valid_close_retry_is_idempotent_and_invalid_retry_fails_closed(
    tmp_path: Path,
) -> None:
    store = _active_store(tmp_path)
    pending = _pending_exit(store)
    fill = _valid_fill(exit_intent_id=pending["exit_intent_id"])

    first = store.commit_exit(
        pending["exit_intent_id"],
        expected_generation=1,
        result=fill,
        idempotency_key="FILL:P1",
    )
    replay = store.commit_exit(
        pending["exit_intent_id"],
        expected_generation=1,
        result=dict(reversed(list(fill.items()))),
        idempotency_key="FILL:P1",
    )

    assert first["status"] == "CLOSED"
    assert replay["status"] == "IDEMPOTENT"
    with pytest.raises(CanonicalStoreError, match="IDEMPOTENCY_CONFLICT"):
        store.commit_exit(
            pending["exit_intent_id"],
            expected_generation=1,
            result=_valid_fill(price=106.0, evidence_id="QUOTE-2", exit_intent_id=pending["exit_intent_id"]),
            idempotency_key="FILL:P1",
        )
    with store.connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM pnl_postings").fetchone()[0] == 3


def test_rejected_close_survives_restart_with_exit_pending_recoverable(
    tmp_path: Path,
) -> None:
    store = _active_store(tmp_path)
    pending = _pending_exit(store)

    with pytest.raises(InvalidTransition, match="CANONICAL_EXIT_FILL_INCOMPLETE_RESULT"):
        store.commit_exit(
            pending["exit_intent_id"],
            expected_generation=1,
            result={},
            idempotency_key="FILL:P1",
        )

    reopened = CanonicalExecutionStore(store.path)
    recovered = reopened.commit_exit(
        pending["exit_intent_id"],
        expected_generation=1,
        result=_valid_fill(exit_intent_id=pending["exit_intent_id"]),
        idempotency_key="FILL:P1:RECOVERED",
    )

    assert recovered["status"] == "CLOSED"
    with reopened.connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM pnl_postings").fetchone()[0] == 3


def test_canonical_status_detects_tampered_incomplete_close_history(
    tmp_path: Path,
) -> None:
    store = _active_store(tmp_path)
    pending = _pending_exit(store)
    store.commit_exit(
        pending["exit_intent_id"],
        expected_generation=1,
        result=_valid_fill(exit_intent_id=pending["exit_intent_id"]),
        idempotency_key="FILL:P1",
    )

    with store.connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("DELETE FROM pnl_postings")
        conn.execute(
            "UPDATE execution_audit_events SET payload_json=? "
            "WHERE idempotency_key='FILL:P1'",
            (json.dumps({}, sort_keys=True),),
        )
        conn.commit()

    status = store.status()

    assert CANONICAL_OPERATION_IDENTITY_CONFLICT in status["issues"]
    assert "FILL:P1" in status["operation_identity"]["binding_conflict_keys"]
    assert status["ready"] is False


def test_schema_bootstrap_can_restart_after_mid_schema_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = CanonicalExecutionStore(tmp_path / DATABASE_NAME)
    original = CanonicalExecutionStore._schema_v1

    def fail_after_one_table(conn: sqlite3.Connection) -> None:
        conn.execute("CREATE TABLE metadata(key TEXT PRIMARY KEY, value_json TEXT NOT NULL)")
        raise RuntimeError("schema fault")

    monkeypatch.setattr(CanonicalExecutionStore, "_schema_v1", staticmethod(fail_after_one_table))
    with pytest.raises(RuntimeError):
        store.initialize()

    monkeypatch.setattr(CanonicalExecutionStore, "_schema_v1", staticmethod(original))
    store.initialize()

    status = store.status()
    assert status["state"] != CANONICAL_OPERATION_IDENTITY_CONFLICT
    assert status["schema_version"] == SCHEMA_VERSION
    assert not status["missing_tables"]
