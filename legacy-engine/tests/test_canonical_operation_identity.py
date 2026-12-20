from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from pathlib import Path
from threading import Barrier

import pytest

from app.canonical_execution_store import (
    ACTIVE_AUTHORITY_REIMPORT_BLOCKED,
    ACTIVE_CANONICAL_SQLITE,
    CANONICAL_OPERATION_IDENTITY_CONFLICT,
    SCHEMA_VERSION,
    CanonicalExecutionStore,
    CanonicalStoreError,
    InvalidTransition,
    _fingerprint,
    canonical_store_for_mutation,
    reconcile_snapshot,
)


NEW_COMMIT = "NEW_COMMIT"
IDEMPOTENT_REPLAY = "IDEMPOTENT_REPLAY"
IDEMPOTENCY_CONFLICT = "IDEMPOTENCY_CONFLICT"
GENERATION_CONFLICT = "GENERATION_CONFLICT"


def _snapshot() -> dict:
    orders = [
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
            "order_id": "O2",
            "candidate_id": "C2",
            "status": "FILLED",
            "symbol": "BETA",
            "direction": "SELL",
            "quantity": 2,
            "entry_price": 200.0,
        },
    ]
    positions = [
        {
            **row,
            "position_id": f"P{index}",
            "order_id": f"O{index}",
            "status": "OPEN",
            "pnl": 0,
        }
        for index, row in enumerate(orders, 1)
    ]
    return {
        "source_generation": "EXEC-004-OPEN-FIXTURE",
        "orders": orders,
        "positions": positions,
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


def _empty_snapshot(*, audit_log: list[dict] | None = None) -> dict:
    audits = list(audit_log or [])
    return {
        "source_generation": f"EXEC-004-EMPTY:{_fingerprint(audits)}",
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
        "audit_log": audits,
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


def _active_store(
    root: Path, *, imported_audit_log: list[dict] | None = None
) -> CanonicalExecutionStore:
    seed = _empty_snapshot(audit_log=imported_audit_log)
    store = CanonicalExecutionStore(root / "execution_lifecycle.sqlite")
    store.import_snapshot(seed, _manifest(seed))
    store.activate("M1", reconcile_snapshot(seed)["source_hashes"])
    store.project(lambda _payload: None)
    for index, (order, position) in enumerate(
        zip(_snapshot()["orders"], _snapshot()["positions"]), 1
    ):
        store.commit_entry(
            order,
            position,
            idempotency_key=f"ENTRY-FIXTURE:P{index}",
        )
        store.project(lambda _payload: None)
    return store


def _entry_payload(
    suffix: str = "3",
    *,
    symbol: str = "GAMMA",
    direction: str = "BUY",
    quantity: int = 3,
    entry_price: float = 300.0,
) -> tuple[dict, dict]:
    order = {
        "order_id": f"O{suffix}",
        "candidate_id": f"C{suffix}",
        "status": "FILLED",
        "symbol": symbol,
        "direction": direction,
        "quantity": quantity,
        "entry_price": entry_price,
    }
    return order, {**order, "position_id": f"P{suffix}", "status": "OPEN"}


def _quote(evidence_id: str, price: float) -> dict:
    return {
        "source": "POSITION_MONITOR",
        "accepted_exit_quote": {
            "evidence_id": evidence_id,
            "quote_generation": evidence_id,
            "source": "fixture",
            "price": price,
            "event_timestamp": "2026-07-13T09:00:00+00:00",
        },
    }


def _fill(position: str, *, price: float, evidence_id: str) -> dict:
    if position == "P1":
        symbol, direction, quantity, pnl = "ALPHA", "BUY", 1, price - 100.0
    else:
        symbol, direction, quantity, pnl = "BETA", "SELL", 2, (200.0 - price) * 2
    return {
        "position_id": position,
        "symbol": symbol,
        "direction": direction,
        "quantity": quantity,
        "exit_price": price,
        "gross_pnl": pnl,
        "paper_charges": 0.0,
        "net_pnl": pnl,
        "exit_quote": _quote(evidence_id, price)["accepted_exit_quote"],
    }


def _assert_conflict(code: str, call) -> CanonicalStoreError:
    with pytest.raises(CanonicalStoreError) as caught:
        call()
    assert str(caught.value) == code
    assert getattr(caught.value, "operation_result", None) == code
    return caught.value


@pytest.mark.parametrize(
    ("order", "position"),
    [
        _entry_payload("4", symbol="DELTA"),
        _entry_payload("5", direction="SELL"),
        _entry_payload("6", quantity=99),
        _entry_payload("7", entry_price=301.0),
    ],
    ids=["symbol-and-entity", "side-and-entity", "quantity-and-entity", "economics-and-entity"],
)
def test_conflicting_entry_key_reuse_is_rejected_without_aliasing(
    tmp_path: Path, order: dict, position: dict
) -> None:
    store = _active_store(tmp_path)
    original_order, original_position = _entry_payload()
    first = store.commit_entry(
        original_order, original_position, idempotency_key="ENTRY-COLLIDE"
    )

    _assert_conflict(
        IDEMPOTENCY_CONFLICT,
        lambda: store.commit_entry(order, position, idempotency_key="ENTRY-COLLIDE"),
    )

    assert first["operation_result"] == NEW_COMMIT
    with store.connection() as conn:
        stored = conn.execute(
            "SELECT order_id,payload_json FROM entry_intents "
            "WHERE idempotency_key='ENTRY-COLLIDE'"
        ).fetchone()
        assert stored["order_id"] == "O3"
        assert json.loads(stored["payload_json"])["order"]["symbol"] == "GAMMA"
        assert conn.execute(
            "SELECT COUNT(*) FROM orders WHERE order_id=?", (order["order_id"],)
        ).fetchone()[0] == 0


@pytest.mark.parametrize(
    ("field", "changed"),
    [
        ("symbol", "DELTA"),
        ("direction", "SELL"),
        ("quantity", 99),
        ("entry_price", 301.0),
    ],
)
def test_same_entry_entity_rejects_one_changed_economic_field(
    tmp_path: Path, field: str, changed: object
) -> None:
    store = _active_store(tmp_path)
    order, position = _entry_payload()
    store.commit_entry(order, position, idempotency_key="ENTRY-SAME-ENTITY")
    changed_order = {**order, field: changed}
    changed_position = {**position, field: changed}

    caught = _assert_conflict(
        IDEMPOTENCY_CONFLICT,
        lambda: store.commit_entry(
            changed_order,
            changed_position,
            idempotency_key="ENTRY-SAME-ENTITY",
        ),
    )

    assert caught.evidence["incoming_identity"]["order_id"] == "O3"
    assert caught.evidence["incoming_identity"]["position_id"] == "P3"
    assert (
        caught.evidence["incoming_identity"]["economic_payload_fingerprint"]
        != caught.evidence["stored_identity"]["economic_payload_fingerprint"]
    )


@pytest.mark.parametrize(
    ("first_value", "second_value", "field"),
    [
        (1.0, 1.0000000000000002, "entry_price"),
        (9007199254740992, 9007199254740993, "quantity"),
    ],
)
def test_close_numeric_values_never_alias_the_same_operation(
    tmp_path: Path, first_value: object, second_value: object, field: str
) -> None:
    store = _active_store(tmp_path)
    order, position = _entry_payload()
    order[field] = first_value
    position[field] = first_value
    store.commit_entry(order, position, idempotency_key="ENTRY-NUMERIC")
    changed_order = {**order, field: second_value}
    changed_position = {**position, field: second_value}

    _assert_conflict(
        IDEMPOTENCY_CONFLICT,
        lambda: store.commit_entry(
            changed_order,
            changed_position,
            idempotency_key="ENTRY-NUMERIC",
        ),
    )


def test_idempotency_key_has_one_canonical_whitespace_form(tmp_path: Path) -> None:
    store = _active_store(tmp_path)
    order, position = _entry_payload()
    store.commit_entry(order, position, idempotency_key="  ENTRY-CANONICAL  ")

    replay = store.commit_entry(order, position, idempotency_key="ENTRY-CANONICAL")

    assert replay["operation_result"] == IDEMPOTENT_REPLAY
    with store.connection() as conn:
        assert conn.execute(
            "SELECT idempotency_key FROM entry_intents WHERE order_id='O3'"
        ).fetchone()[0] == "ENTRY-CANONICAL"


def test_exact_duplicate_entry_is_an_idempotent_replay(tmp_path: Path) -> None:
    store = _active_store(tmp_path)
    order, position = _entry_payload()
    first = store.commit_entry(order, position, idempotency_key="ENTRY-EXACT")
    duplicate = store.commit_entry(
        dict(reversed(list(order.items()))),
        dict(reversed(list(position.items()))),
        idempotency_key="ENTRY-EXACT",
    )

    assert first["operation_result"] == NEW_COMMIT
    assert duplicate == {
        "status": "IDEMPOTENT",
        "operation_result": IDEMPOTENT_REPLAY,
        "order_id": "O3",
        "position_id": "P3",
    }


@pytest.mark.parametrize(
    ("position_id", "reason", "generation", "payload", "code"),
    [
        ("P2", "STOP_LOSS", 0, _quote("QUOTE-A", 99.0), IDEMPOTENCY_CONFLICT),
        ("P1", "TARGET", 0, _quote("QUOTE-A", 99.0), IDEMPOTENCY_CONFLICT),
        ("P1", "STOP_LOSS", 0, _quote("QUOTE-B", 98.0), IDEMPOTENCY_CONFLICT),
        ("P1", "STOP_LOSS", 9, _quote("QUOTE-A", 99.0), GENERATION_CONFLICT),
    ],
    ids=["position-aggregate", "reason", "accepted-quote-evidence", "generation"],
)
def test_conflicting_exit_intent_key_reuse_is_rejected(
    tmp_path: Path,
    position_id: str,
    reason: str,
    generation: int,
    payload: dict,
    code: str,
) -> None:
    store = _active_store(tmp_path)
    first = store.request_exit(
        "P1",
        "STOP_LOSS",
        expected_generation=0,
        idempotency_key="REQUEST-COLLIDE",
        payload=_quote("QUOTE-A", 99.0),
    )

    _assert_conflict(
        code,
        lambda: store.request_exit(
            position_id,
            reason,
            expected_generation=generation,
            idempotency_key="REQUEST-COLLIDE",
            payload=payload,
        ),
    )

    assert first["operation_result"] == NEW_COMMIT
    with store.connection() as conn:
        assert tuple(conn.execute(
            "SELECT position_id,reason FROM exit_intents "
            "WHERE idempotency_key='REQUEST-COLLIDE'"
        ).fetchone()) == ("P1", "STOP_LOSS")
        statuses = dict(
            conn.execute("SELECT position_id,status FROM positions ORDER BY position_id")
        )
        assert statuses == {"P1": "EXIT_PENDING", "P2": "OPEN"}


def test_exact_duplicate_exit_reservation_is_an_idempotent_replay(tmp_path: Path) -> None:
    store = _active_store(tmp_path)
    first = store.request_exit(
        "P1",
        "STOP_LOSS",
        expected_generation=0,
        idempotency_key="REQUEST-EXACT",
        payload=_quote("QUOTE-A", 99.0),
    )
    duplicate = store.request_exit(
        "P1",
        "STOP_LOSS",
        expected_generation=0,
        idempotency_key="REQUEST-EXACT",
        payload=dict(reversed(list(_quote("QUOTE-A", 99.0).items()))),
    )

    assert first["operation_result"] == NEW_COMMIT
    assert duplicate["operation_result"] == IDEMPOTENT_REPLAY
    assert duplicate["exit_intent_id"] == first["exit_intent_id"]


def test_conflicting_exit_fill_is_rejected_without_state_or_pnl_alias(
    tmp_path: Path,
) -> None:
    store = _active_store(tmp_path)
    p1 = store.request_exit(
        "P1", "STOP_LOSS", expected_generation=0, idempotency_key="P1-REQUEST"
    )
    p2 = store.request_exit(
        "P2", "TARGET", expected_generation=0, idempotency_key="P2-REQUEST"
    )
    p1_fill = _fill("P1", price=99.0, evidence_id="QUOTE-A")
    p2_fill = _fill("P2", price=204.0, evidence_id="QUOTE-B")
    first = store.commit_exit(
        p1["exit_intent_id"],
        expected_generation=1,
        result=p1_fill,
        idempotency_key="FILL-COLLIDE",
    )

    _assert_conflict(
        IDEMPOTENCY_CONFLICT,
        lambda: store.commit_exit(
            p2["exit_intent_id"],
            expected_generation=1,
            result=p2_fill,
            idempotency_key="FILL-COLLIDE",
        ),
    )

    assert first["operation_result"] == NEW_COMMIT
    with store.connection() as conn:
        positions = {
            row["position_id"]: (row["status"], row["generation"])
            for row in conn.execute(
                "SELECT position_id,status,generation FROM positions ORDER BY position_id"
            )
        }
        assert positions == {"P1": ("CLOSED", 2), "P2": ("EXIT_PENDING", 1)}
        assert conn.execute("SELECT COUNT(*) FROM pnl_postings").fetchone()[0] == 3
        assert conn.execute(
            "SELECT COUNT(*) FROM execution_audit_events "
            "WHERE event_type='POSITION_CLOSED'"
        ).fetchone()[0] == 1

    recovered = store.commit_exit(
        p2["exit_intent_id"],
        expected_generation=1,
        result=p2_fill,
        idempotency_key="P2-FILL-REAL",
    )
    assert recovered["status"] == "CLOSED"
    assert recovered["operation_result"] == NEW_COMMIT


def test_exact_duplicate_exit_fill_is_idempotent_and_does_not_duplicate_pnl(
    tmp_path: Path,
) -> None:
    store = _active_store(tmp_path)
    pending = store.request_exit(
        "P1", "TARGET", expected_generation=0, idempotency_key="P1-REQUEST"
    )
    result = _fill("P1", price=102.0, evidence_id="QUOTE-A")
    first = store.commit_exit(
        pending["exit_intent_id"],
        expected_generation=1,
        result=result,
        idempotency_key="FILL-EXACT",
    )
    duplicate = store.commit_exit(
        pending["exit_intent_id"],
        expected_generation=1,
        result=dict(reversed(list(result.items()))),
        idempotency_key="FILL-EXACT",
    )

    assert first["operation_result"] == NEW_COMMIT
    assert duplicate["operation_result"] == IDEMPOTENT_REPLAY
    with store.connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM pnl_postings").fetchone()[0] == 3


@pytest.mark.parametrize(
    ("generation", "changed_result", "code"),
    [
        (1, _fill("P1", price=103.0, evidence_id="QUOTE-B"), IDEMPOTENCY_CONFLICT),
        (7, _fill("P1", price=102.0, evidence_id="QUOTE-A"), GENERATION_CONFLICT),
    ],
    ids=["economic-and-evidence-payload", "generation"],
)
def test_same_exit_fill_key_rejects_changed_payload_or_generation(
    tmp_path: Path,
    generation: int,
    changed_result: dict,
    code: str,
) -> None:
    store = _active_store(tmp_path)
    pending = store.request_exit(
        "P1", "TARGET", expected_generation=0, idempotency_key="P1-REQUEST"
    )
    store.commit_exit(
        pending["exit_intent_id"],
        expected_generation=1,
        result=_fill("P1", price=102.0, evidence_id="QUOTE-A"),
        idempotency_key="FILL-PAYLOAD",
    )

    _assert_conflict(
        code,
        lambda: store.commit_exit(
            pending["exit_intent_id"],
            expected_generation=generation,
            result=changed_result,
            idempotency_key="FILL-PAYLOAD",
        ),
    )
    with store.connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM pnl_postings").fetchone()[0] == 3


@pytest.mark.parametrize("second_operation", ["exit-intent", "exit-fill"])
def test_entry_exit_operation_namespaces_cannot_alias(
    tmp_path: Path, second_operation: str
) -> None:
    store = _active_store(tmp_path)
    order, position = _entry_payload()
    store.commit_entry(order, position, idempotency_key="SHARED-KEY")

    if second_operation == "exit-intent":
        call = lambda: store.request_exit(
            "P1", "TARGET", expected_generation=0, idempotency_key="SHARED-KEY"
        )
    else:
        pending = store.request_exit(
            "P1", "TARGET", expected_generation=0, idempotency_key="OTHER-KEY"
        )
        call = lambda: store.commit_exit(
            pending["exit_intent_id"],
            expected_generation=1,
            result=_fill("P1", price=102.0, evidence_id="QUOTE-A"),
            idempotency_key="SHARED-KEY",
        )

    _assert_conflict(IDEMPOTENCY_CONFLICT, call)


def test_conflict_and_identity_survive_database_reopen(tmp_path: Path) -> None:
    store = _active_store(tmp_path)
    first = store.request_exit(
        "P1", "STOP_LOSS", expected_generation=0, idempotency_key="RESTART-KEY"
    )
    reopened = CanonicalExecutionStore(store.path)

    _assert_conflict(
        IDEMPOTENCY_CONFLICT,
        lambda: reopened.request_exit(
            "P2", "TARGET", expected_generation=0, idempotency_key="RESTART-KEY"
        ),
    )
    replay = reopened.request_exit(
        "P1", "STOP_LOSS", expected_generation=0, idempotency_key="RESTART-KEY"
    )
    assert replay["operation_result"] == IDEMPOTENT_REPLAY
    assert replay["exit_intent_id"] == first["exit_intent_id"]


def test_concurrent_conflicting_reservations_have_one_commit_and_one_rejection(
    tmp_path: Path,
) -> None:
    store = _active_store(tmp_path)
    barrier = Barrier(2)

    def submit(position_id: str, reason: str) -> tuple[str, str]:
        barrier.wait()
        try:
            result = store.request_exit(
                position_id,
                reason,
                expected_generation=0,
                idempotency_key="CONCURRENT-COLLIDE",
                payload={"position_id": position_id},
            )
            return result["operation_result"], position_id
        except CanonicalStoreError as exc:
            return str(exc), position_id

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(
            pool.map(
                lambda args: submit(*args),
                [("P1", "STOP_LOSS"), ("P2", "TARGET")],
            )
        )

    assert sorted(code for code, _position in outcomes) == [
        IDEMPOTENCY_CONFLICT,
        NEW_COMMIT,
    ]
    winner = next(position for code, position in outcomes if code == NEW_COMMIT)
    loser = next(position for code, position in outcomes if code == IDEMPOTENCY_CONFLICT)
    with store.connection() as conn:
        statuses = dict(
            conn.execute("SELECT position_id,status FROM positions ORDER BY position_id")
        )
    assert statuses[winner] == "EXIT_PENDING"
    assert statuses[loser] == "OPEN"


def test_conflict_audit_is_durable_sanitized_and_non_economic(tmp_path: Path) -> None:
    store = _active_store(tmp_path)
    store.request_exit(
        "P1", "STOP_LOSS", expected_generation=0, idempotency_key="AUDITED-CONFLICT"
    )
    with store.connection() as conn:
        economic_audits_before = conn.execute(
            "SELECT COUNT(*) FROM execution_audit_events "
            "WHERE event_type IN ('POSITION_OPENED','POSITION_CLOSED')"
        ).fetchone()[0]
    _assert_conflict(
        IDEMPOTENCY_CONFLICT,
        lambda: store.request_exit(
            "P2", "TARGET", expected_generation=0, idempotency_key="AUDITED-CONFLICT"
        ),
    )

    reopened = CanonicalExecutionStore(store.path)
    status = reopened.status()
    identity = status["operation_identity"]
    assert identity["rejected_conflict_count"] == 1
    with reopened.connection() as conn:
        rows = conn.execute(
            "SELECT value_json FROM metadata "
            "WHERE key LIKE 'operation_conflict_audit:%'"
        ).fetchall()
        assert len(rows) == 1
        audit = json.loads(rows[0][0])
        assert audit["conflicting_key"] == "AUDITED-CONFLICT"
        assert audit["operation_result"] == IDEMPOTENCY_CONFLICT
        assert audit["economic_success"] is False
        assert "payload" not in audit
        assert conn.execute(
            "SELECT COUNT(*) FROM execution_audit_events "
            "WHERE event_type IN ('POSITION_OPENED','POSITION_CLOSED')"
        ).fetchone()[0] == economic_audits_before


def test_reconciliation_diagnostics_fail_closed_on_historical_cross_type_collision(
    tmp_path: Path,
) -> None:
    from app import storage
    from app.execution_state_reconciliation import reconcile_snapshot_root

    with storage.state_root_context(tmp_path, purpose="EXEC-004 reconciliation fixture"):
        store = _active_store(tmp_path)
        store.project_json_compatibility()
        with store.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                "INSERT INTO exit_intents VALUES(?,?,?,?,?,?)",
                (
                    "EXIT:HISTORICAL-COLLISION",
                    "P1",
                    "ENTRY-FIXTURE:P1",
                    "EXIT_PENDING",
                    "TARGET",
                    "{}",
                ),
            )
            conn.commit()

        report = reconcile_snapshot_root(tmp_path)

    status = store.status()
    assert "CANONICAL_OPERATION_IDENTITY_CONFLICT" in status["issues"]
    assert status["operation_identity"]["conflicting_keys"] == ["ENTRY-FIXTURE:P1"]
    assert "CANONICAL_OPERATION_IDENTITY_CONFLICT" in {
        row["code"] for row in report["issues"]
    }


def test_operation_identity_uses_existing_schema_v1_metadata(tmp_path: Path) -> None:
    store = _active_store(tmp_path)
    pending = store.request_exit(
        "P1", "TARGET", expected_generation=0, idempotency_key="SCHEMA-V1-KEY"
    )
    assert pending["operation_result"] == NEW_COMMIT
    assert SCHEMA_VERSION == 1
    with store.connection() as conn:
        assert conn.execute(
            "SELECT MAX(version) FROM schema_migrations"
        ).fetchone()[0] == 1
        assert conn.execute(
            "SELECT COUNT(*) FROM metadata WHERE key LIKE 'operation_identity:%'"
        ).fetchone()[0] >= 3


def test_pre_registry_schema_v1_operation_rows_fail_readiness_closed(
    tmp_path: Path,
) -> None:
    store = _active_store(tmp_path)
    store.project_json_compatibility()
    with store.connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("DELETE FROM metadata WHERE key LIKE 'operation_identity:%'")
        conn.commit()

    status = store.status()

    assert status["operation_identity"]["unbound_historical_keys"]
    assert CANONICAL_OPERATION_IDENTITY_CONFLICT in status["issues"]
    assert status["status"] == CANONICAL_OPERATION_IDENTITY_CONFLICT
    assert status["ready"] is False


def test_registry_result_mismatch_fails_readiness_and_replay_closed(
    tmp_path: Path,
) -> None:
    store = _active_store(tmp_path)
    order, position = _entry_payload()
    store.commit_entry(order, position, idempotency_key="ENTRY-TAMPERED-RESULT")
    store.project_json_compatibility()
    with store.connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT key,value_json FROM metadata WHERE key LIKE 'operation_identity:%'"
        ).fetchall()
        target = next(
            item
            for item in row
            if json.loads(item["value_json"])["identity"]["idempotency_key"]
            == "ENTRY-TAMPERED-RESULT"
        )
        record = json.loads(target["value_json"])
        record["result"]["order_id"] = "O2"
        conn.execute(
            "UPDATE metadata SET value_json=? WHERE key=?",
            (json.dumps(record, sort_keys=True), target["key"]),
        )
        conn.commit()

    status = store.status()

    assert "ENTRY-TAMPERED-RESULT" in status["operation_identity"]["binding_conflict_keys"]
    assert CANONICAL_OPERATION_IDENTITY_CONFLICT in status["issues"]
    with pytest.raises(
        CanonicalStoreError, match=CANONICAL_OPERATION_IDENTITY_CONFLICT
    ):
        store.commit_entry(order, position, idempotency_key="ENTRY-TAMPERED-RESULT")


def test_registry_entity_mismatch_with_valid_self_fingerprint_fails_closed(
    tmp_path: Path,
) -> None:
    store = _active_store(tmp_path)
    order, position = _entry_payload()
    store.commit_entry(order, position, idempotency_key="ENTRY-TAMPERED-ENTITY")
    store.project_json_compatibility()
    with store.connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        rows = conn.execute(
            "SELECT key,value_json FROM metadata WHERE key LIKE 'operation_identity:%'"
        ).fetchall()
        target = next(
            item
            for item in rows
            if json.loads(item["value_json"])["identity"]["idempotency_key"]
            == "ENTRY-TAMPERED-ENTITY"
        )
        record = json.loads(target["value_json"])
        record["identity"]["position_id"] = "P2"
        unsigned = dict(record["identity"])
        unsigned.pop("identity_fingerprint")
        record["identity"]["identity_fingerprint"] = _fingerprint(unsigned)
        record["result"]["position_id"] = "P2"
        record["result_fingerprint"] = _fingerprint(record["result"])
        conn.execute(
            "UPDATE metadata SET value_json=? WHERE key=?",
            (json.dumps(record, sort_keys=True), target["key"]),
        )
        conn.commit()

    status = store.status()

    assert "ENTRY-TAMPERED-ENTITY" in status["operation_identity"]["binding_conflict_keys"]
    assert status["ready"] is False


def test_projection_pending_store_allows_exact_replay_but_blocks_new_entry(
    tmp_path: Path,
) -> None:
    from app import storage

    with storage.state_root_context(tmp_path, purpose="EXEC-004 replay-only fixture"):
        store = _active_store(tmp_path)
        order, position = _entry_payload()
        store.commit_entry(order, position, idempotency_key="ENTRY-PENDING-REPLAY")

        with pytest.raises(CanonicalStoreError, match="CANONICAL_PROJECTION_DIVERGENCE"):
            canonical_store_for_mutation()
        replay_store = CanonicalExecutionStore(store.path)
        replay = replay_store.commit_entry(
            order, position, idempotency_key="ENTRY-PENDING-REPLAY"
        )
        assert replay["operation_result"] == IDEMPOTENT_REPLAY

        with replay_store.connection() as conn:
            before_revision = conn.execute(
                "SELECT value_json FROM metadata WHERE key='canonical_revision'"
            ).fetchone()[0]
            before_orders = conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
            before_conflicts = conn.execute(
                "SELECT COUNT(*) FROM metadata "
                "WHERE key LIKE 'operation_conflict_audit:%'"
            ).fetchone()[0]
        changed_order = {**order, "entry_price": 301.0}
        changed_position = {**position, "entry_price": 301.0}
        _assert_conflict(
            IDEMPOTENCY_CONFLICT,
            lambda: replay_store.commit_entry(
                changed_order,
                changed_position,
                idempotency_key="ENTRY-PENDING-REPLAY",
            ),
        )
        with replay_store.connection() as conn:
            assert conn.execute(
                "SELECT value_json FROM metadata WHERE key='canonical_revision'"
            ).fetchone()[0] == before_revision
            assert conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == before_orders
            assert conn.execute(
                "SELECT COUNT(*) FROM metadata "
                "WHERE key LIKE 'operation_conflict_audit:%'"
            ).fetchone()[0] == before_conflicts + 1

        new_order, new_position = _entry_payload("4")
        with pytest.raises(
            CanonicalStoreError, match="CANONICAL_PROJECTION_DIVERGED"
        ):
            replay_store.commit_entry(
                new_order, new_position, idempotency_key="ENTRY-PENDING-NEW"
            )

    assert store.status()["status"] != ACTIVE_CANONICAL_SQLITE


def test_entry_requires_matching_aggregate_fields_and_initial_generation(
    tmp_path: Path,
) -> None:
    store = _active_store(tmp_path)
    order, position = _entry_payload()
    mismatched = {**position, "symbol": "OTHER"}
    with pytest.raises(InvalidTransition, match="CANONICAL_ENTRY_ENTITY_MISMATCH"):
        store.commit_entry(order, mismatched, idempotency_key="ENTRY-MISMATCH")
    with pytest.raises(InvalidTransition, match="CANONICAL_ENTRY_GENERATION_INVALID"):
        store.commit_entry(
            order,
            {**position, "generation": 5},
            idempotency_key="ENTRY-GENERATION",
        )


def test_reused_entry_key_with_changed_generation_is_a_generation_conflict(
    tmp_path: Path,
) -> None:
    store = _active_store(tmp_path)
    order, position = _entry_payload()
    store.commit_entry(order, position, idempotency_key="ENTRY-GENERATION-CONFLICT")

    caught = _assert_conflict(
        GENERATION_CONFLICT,
        lambda: store.commit_entry(
            order,
            {**position, "generation": 5},
            idempotency_key="ENTRY-GENERATION-CONFLICT",
        ),
    )

    assert caught.evidence["stored_identity"]["generation"] == 0
    assert caught.evidence["incoming_identity"]["generation"] == 5


def test_exit_fill_rejects_result_claiming_a_different_aggregate(
    tmp_path: Path,
) -> None:
    store = _active_store(tmp_path)
    pending = store.request_exit(
        "P1", "TARGET", expected_generation=0, idempotency_key="P1-REQUEST-MISMATCH"
    )
    mismatched = _fill("P2", price=204.0, evidence_id="QUOTE-B")

    with pytest.raises(InvalidTransition, match="CANONICAL_EXIT_FILL_ENTITY_MISMATCH"):
        store.commit_exit(
            pending["exit_intent_id"],
            expected_generation=1,
            result=mismatched,
            idempotency_key="FILL-MISMATCH",
        )

    with store.connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM pnl_postings").fetchone()[0] == 0
        assert conn.execute(
            "SELECT status FROM positions WHERE position_id='P1'"
        ).fetchone()[0] == "EXIT_PENDING"


def test_exit_fill_rejects_result_claiming_a_different_exit_intent(
    tmp_path: Path,
) -> None:
    store = _active_store(tmp_path)
    pending = store.request_exit(
        "P1", "TARGET", expected_generation=0, idempotency_key="P1-REQUEST-INTENT"
    )
    result = {
        **_fill("P1", price=102.0, evidence_id="QUOTE-INTENT"),
        "exit_intent_id": "EXIT:OTHER",
    }

    with pytest.raises(InvalidTransition, match="CANONICAL_EXIT_FILL_ENTITY_MISMATCH"):
        store.commit_exit(
            pending["exit_intent_id"],
            expected_generation=1,
            result=result,
            idempotency_key="FILL-INTENT-MISMATCH",
        )


def test_projection_pending_reopened_store_replays_completed_exit_operations(
    tmp_path: Path,
) -> None:
    from app import storage

    result = _fill("P1", price=102.0, evidence_id="QUOTE-REPLAY")
    with storage.state_root_context(tmp_path, purpose="EXEC-004 exit replay fixture"):
        store = _active_store(tmp_path)
        pending = store.request_exit(
            "P1",
            "TARGET",
            expected_generation=0,
            idempotency_key="REQUEST-PENDING-REPLAY",
        )
        store.commit_exit(
            pending["exit_intent_id"],
            expected_generation=1,
            result=result,
            idempotency_key="FILL-PENDING-REPLAY",
        )

        replay_store = CanonicalExecutionStore(store.path)
        request_replay = replay_store.request_exit(
            "P1",
            "TARGET",
            expected_generation=0,
            idempotency_key="REQUEST-PENDING-REPLAY",
        )
        fill_replay = replay_store.commit_exit(
            pending["exit_intent_id"],
            expected_generation=1,
            result=result,
            idempotency_key="FILL-PENDING-REPLAY",
        )

    assert request_replay["operation_result"] == IDEMPOTENT_REPLAY
    assert fill_replay["operation_result"] == IDEMPOTENT_REPLAY


def test_true_projection_divergence_never_gets_replay_capability(
    tmp_path: Path,
) -> None:
    from app import storage

    with storage.state_root_context(tmp_path, purpose="EXEC-004 divergence fixture"):
        store = _active_store(tmp_path)
        with pytest.raises(CanonicalStoreError, match="CANONICAL_PROJECTION_DIVERGED"):
            store.project(
                lambda _snapshot: (_ for _ in ()).throw(RuntimeError("fixture"))
            )
        with pytest.raises(CanonicalStoreError, match="CANONICAL_PROJECTION_DIVERGENCE"):
            canonical_store_for_mutation()


def test_active_migration_identity_conflict_is_blocked_before_operation_claims(
    tmp_path: Path,
) -> None:
    store = _active_store(tmp_path)
    changed = _snapshot()
    changed["orders"][0]["symbol"] = "CONFLICTING"
    changed["positions"][0]["symbol"] = "CONFLICTING"

    with pytest.raises(
        CanonicalStoreError, match=f"^{ACTIVE_AUTHORITY_REIMPORT_BLOCKED}$"
    ):
        store.import_snapshot(changed, _manifest(changed, "M2"))

    with store.connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM migration_manifests").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 2
        assert conn.execute(
            "SELECT COUNT(*) FROM metadata "
            "WHERE key LIKE 'operation_conflict_audit:%'"
        ).fetchone()[0] == 0


def test_changed_active_migration_reimport_is_rejected_without_operation_mutation(
    tmp_path: Path,
) -> None:
    store = _active_store(tmp_path)
    expanded = _snapshot()
    order, position = _entry_payload()
    expanded["orders"].append(order)
    expanded["positions"].append(position)

    with pytest.raises(
        CanonicalStoreError, match=f"^{ACTIVE_AUTHORITY_REIMPORT_BLOCKED}$"
    ):
        store.import_snapshot(expanded, _manifest(expanded, "M2"))

    with store.connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM migration_manifests").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 2
        assert conn.execute(
            "SELECT COUNT(*) FROM metadata "
            "WHERE key LIKE 'operation_conflict_audit:%'"
        ).fetchone()[0] == 0


def test_imported_legacy_audits_are_reserved_but_not_operation_owners(
    tmp_path: Path,
) -> None:
    audits = [
        {"event": "POSITION_OPENED", "legacy": True},
        {"event": "POSITION_CLOSED", "legacy": True},
    ]
    store = _active_store(tmp_path, imported_audit_log=audits)

    status = store.status()
    assert status["operation_identity"]["unbound_historical_keys"] == []
    assert status["status"] == ACTIVE_CANONICAL_SQLITE
    _assert_conflict(
        IDEMPOTENCY_CONFLICT,
        lambda: store.request_exit(
            "P1",
            "TARGET",
            expected_generation=0,
            idempotency_key="IMPORTED-AUDIT:0",
        ),
    )


def test_reserved_transition_key_collision_is_a_typed_durable_conflict(
    tmp_path: Path,
) -> None:
    store = _active_store(tmp_path)
    with store.connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            "INSERT INTO transition_events VALUES(?,?,?,?,?,?,?,?)",
            (
                "IMPORTED-TRADE:0",
                "TRADE_JOURNAL",
                "0",
                1,
                None,
                "IMPORTED",
                "IMPORTED-TRADE:0",
                "{}",
            ),
        )
        conn.commit()
    order, position = _entry_payload()

    caught = _assert_conflict(
        IDEMPOTENCY_CONFLICT,
        lambda: store.commit_entry(
            order, position, idempotency_key="IMPORTED-TRADE:0"
        ),
    )

    assert "TRANSITION_EVENT:IMPORTED-TRADE:0" in caught.evidence[
        "historical_owners"
    ]
    with store.connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 2
        assert conn.execute(
            "SELECT COUNT(*) FROM metadata "
            "WHERE key LIKE 'operation_conflict_audit:%'"
        ).fetchone()[0] == 1


def test_decimal_payload_identity_matches_persisted_json_evidence(
    tmp_path: Path,
) -> None:
    store = _active_store(tmp_path)
    order, position = _entry_payload()
    order = {**order, "quantity": Decimal("3.25"), "entry_price": Decimal("300.10")}
    position = {
        **position,
        "quantity": Decimal("3.25"),
        "entry_price": Decimal("300.10"),
    }

    store.commit_entry(order, position, idempotency_key="ENTRY-DECIMAL")
    replay = store.commit_entry(order, position, idempotency_key="ENTRY-DECIMAL")
    status = store.status()

    assert replay["operation_result"] == IDEMPOTENT_REPLAY
    assert status["operation_identity"]["binding_conflict_keys"] == []


def test_monitor_and_eod_keep_default_projection_pending_fail_closed(
    tmp_path: Path,
) -> None:
    from app import position_manager, storage

    with storage.state_root_context(tmp_path, purpose="EXEC-004 routed pending fixture"):
        store = _active_store(tmp_path)
        order, position = _entry_payload()
        store.commit_entry(order, position, idempotency_key="ENTRY-ROUTED-PENDING")

        monitor = position_manager._update_positions_locked({})
        eod = position_manager._force_close_open_paper_positions_locked(prices={})

    assert monitor["blocked"] is True
    assert monitor["status"] == "CANONICAL_STORE_STATUS_UNKNOWN"
    assert eod == {
        "ok": False,
        "status": "CANONICAL_STORE_STATUS_UNKNOWN",
        "closed_positions": [],
    }


def test_missing_revision_recovery_bootstraps_then_later_mutation_advances(
    tmp_path: Path,
) -> None:
    import sqlite3

    from app.canonical_execution_store import execution_dependency_identity
    from scripts.activate_canonical_execution_store import _logical_store_fingerprint

    store = _active_store(tmp_path)
    status = store.status()
    economic_state_before = _logical_store_fingerprint(store.path)
    with sqlite3.connect(store.path) as conn:
        conn.execute("DELETE FROM metadata WHERE key='canonical_revision'")

    recovered = store.initialize_missing_revision(
        expected_generation=status["generation"],
        expected_manifest_id=status["activation_manifest"],
        precommit_fence=lambda: True,
    )
    assert recovered["status"] == "REVISION_INITIALIZED"
    assert recovered["revision"] == 1
    assert _logical_store_fingerprint(store.path) == economic_state_before
    identity = execution_dependency_identity(tmp_path)
    assert identity is not None and identity["revision"] == 1

    order, position = _entry_payload("REVISION-RECOVERY")
    result = store.commit_entry(
        order,
        position,
        idempotency_key="ENTRY:REVISION-RECOVERY",
    )
    assert result["operation_result"] == NEW_COMMIT
    updated = execution_dependency_identity(tmp_path)
    assert updated is not None and updated["revision"] == 2


def test_reconciliation_reports_registry_to_row_binding_conflict(
    tmp_path: Path,
) -> None:
    from app import storage
    from app.execution_state_reconciliation import reconcile_snapshot_root

    with storage.state_root_context(tmp_path, purpose="EXEC-004 binding fixture"):
        store = _active_store(tmp_path)
        order, position = _entry_payload()
        store.commit_entry(order, position, idempotency_key="ENTRY-RECONCILE-TAMPER")
        store.project_json_compatibility()
        with store.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            rows = conn.execute(
                "SELECT key,value_json FROM metadata "
                "WHERE key LIKE 'operation_identity:%'"
            ).fetchall()
            target = next(
                item
                for item in rows
                if json.loads(item["value_json"])["identity"]["idempotency_key"]
                == "ENTRY-RECONCILE-TAMPER"
            )
            record = json.loads(target["value_json"])
            record["result"]["position_id"] = "P2"
            record["result_fingerprint"] = _fingerprint(record["result"])
            conn.execute(
                "UPDATE metadata SET value_json=? WHERE key=?",
                (json.dumps(record, sort_keys=True), target["key"]),
            )
            conn.commit()
        report = reconcile_snapshot_root(tmp_path)

    assert CANONICAL_OPERATION_IDENTITY_CONFLICT in {
        row["code"] for row in report["issues"]
    }
