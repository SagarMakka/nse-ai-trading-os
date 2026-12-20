from __future__ import annotations

import copy
import hashlib
import json
import sqlite3
from pathlib import Path
from typing import Any, Callable

import pytest

from app import storage
from app.canonical_execution_store import (
    ACTIVATION_MARKER_NAME,
    DATABASE_NAME,
    SCHEMA_VERSION,
    CanonicalExecutionStore,
    CanonicalStoreError,
    reconcile_snapshot,
)
from app.execution_state_reconciliation import reconcile_snapshot_root


NEW_MIGRATION_COMMITTED = "NEW_MIGRATION_COMMITTED"
IDEMPOTENT_MIGRATION_REPLAY = "IDEMPOTENT_MIGRATION_REPLAY"


def _closed_trade(
    suffix: str = "1",
    *,
    entry_price: float = 100.0,
    exit_price: float = 105.0,
) -> dict[str, Any]:
    """One complete, internally reconciled legacy close with explicit evidence."""

    order_id = f"ORD-{suffix}"
    position_id = f"POS-{suffix}"
    request_key = f"EXIT:{position_id}:TARGET"
    fill_key = f"CLOSE:{request_key}"
    exit_intent_id = f"EXIT-INTENT:{request_key}"
    pnl = round(exit_price - entry_price, 2)
    pnl_minor = int(round(pnl * 100))
    quote = {
        "evidence_id": f"QUOTE-{suffix}",
        "quote_generation": f"QUOTE-GEN-{suffix}",
        "source": "EXEC_005_FIXTURE",
        "price": exit_price,
        "event_timestamp": "2026-07-10T05:00:00+00:00",
        "received_timestamp": "2026-07-10T05:00:01+00:00",
    }
    order = {
        "order_id": order_id,
        "position_id": position_id,
        "candidate_id": f"CAND-{suffix}",
        "symbol": f"TEST{suffix}",
        "direction": "BUY",
        "quantity": 1,
        "status": "CLOSED",
        "entry_price": entry_price,
        "exit_price": exit_price,
        "exit_fill_price": exit_price,
        "exit_request_id": request_key,
        "exit_fill_idempotency_key": fill_key,
        "entry_idempotency_key": f"ENTRY:{position_id}",
        "pnl": pnl,
        "gross_pnl": pnl,
        "paper_charges": 0.0,
        "net_pnl": pnl,
        "generation": 2,
    }
    position = {
        **order,
        "position_id": position_id,
        "order_id": order_id,
        "exit_reason": "TARGET",
        "opened_at": "2026-07-10T04:00:00+00:00",
        "closed_at": "2026-07-10T05:00:00+00:00",
        "exit_quote": quote,
        "exit_quote_evidence_id": quote["evidence_id"],
    }
    exit_intent = {
        "exit_intent_id": exit_intent_id,
        "position_id": position_id,
        "order_id": order_id,
        "idempotency_key": request_key,
        "status": "FILLED",
        "reason": "TARGET",
        "generation": 1,
        "request_payload": {
            "accepted_exit_quote": quote,
            "source": "POSITION_MONITOR",
        },
    }
    close_result = {
        "position_id": position_id,
        "order_id": order_id,
        "symbol": position["symbol"],
        "direction": "BUY",
        "quantity": 1,
        "entry_price": entry_price,
        "exit_price": exit_price,
        "gross_pnl": pnl,
        "paper_charges": 0.0,
        "net_pnl": pnl,
        "pnl": pnl,
        "exit_reason": "TARGET",
        "exit_quote": quote,
    }
    postings = [
        {
            "posting_id": f"PNL:{exit_intent_id}:{posting_type}",
            "exit_intent_id": exit_intent_id,
            "idempotency_key": f"PNL:{exit_intent_id}:{posting_type}",
            "posting_type": posting_type,
            "amount_minor": amount,
            "payload": close_result,
        }
        for posting_type, amount in (
            ("GROSS_REALIZED", pnl_minor),
            ("PAPER_CHARGES", 0),
            ("NET_REALIZED", pnl_minor),
        )
    ]
    transitions = [
        {
            "event_id": f"TRANSITION:{request_key}",
            "aggregate_type": "POSITION",
            "aggregate_id": position_id,
            "sequence": 1,
            "event": "POSITION_EXIT_PENDING",
            "from_state": "OPEN",
            "to_state": "EXIT_PENDING",
            "idempotency_key": f"TRANSITION:{request_key}",
            "position_id": position_id,
            "order_id": order_id,
            "generation": 1,
            "payload": {"accepted_exit_quote": quote},
        },
        {
            "event_id": f"TRANSITION:CLOSE:{fill_key}",
            "aggregate_type": "POSITION",
            "aggregate_id": position_id,
            "sequence": 2,
            "event": "POSITION_CLOSED",
            "from_state": "EXIT_PENDING",
            "to_state": "CLOSED",
            "idempotency_key": f"TRANSITION:CLOSE:{fill_key}",
            "position_id": position_id,
            "order_id": order_id,
            "generation": 2,
            "payload": close_result,
        },
    ]
    audit = {
        "audit_id": f"AUDIT:{fill_key}",
        "idempotency_key": fill_key,
        "event": "POSITION_CLOSED",
        "event_type": "POSITION_CLOSED",
        "position_id": position_id,
        "order_id": order_id,
        "payload": close_result,
    }
    trade = {
        "event": "POSITION_TRANSITION_OWNER_CLOSED",
        "position_id": position_id,
        "order_id": order_id,
        "idempotency_key": request_key,
        "payload": {**close_result, "idempotency_key": request_key},
    }
    return {
        "order": order,
        "position": position,
        "exit_intent": exit_intent,
        "pnl_postings": postings,
        "transition_events": transitions,
        "audit": audit,
        "trade": trade,
        "exit_commit": {
            "status": "COMPLETE",
            "position_id": position_id,
            "order_id": order_id,
            "exit_price": exit_price,
            "pnl": pnl,
            "gross_pnl": pnl,
            "paper_charges": 0.0,
            "net_pnl": pnl,
            "fill_idempotency_key": fill_key,
            "exit_fill_idempotency_key": fill_key,
            "exit_request_id": request_key,
            "exit_intent_id": exit_intent_id,
            "pnl_posting_keys": [row["idempotency_key"] for row in postings],
            "accepted_exit_quote": quote,
        },
    }


def _snapshot(*trades: dict[str, Any]) -> dict[str, Any]:
    selected = list(trades) or [_closed_trade()]
    realized = round(sum(float(row["position"]["net_pnl"]) for row in selected), 2)
    return {
        "source_generation": "LEGACY-SOURCE-GENERATION-7",
        "orders": [copy.deepcopy(row["order"]) for row in selected],
        "positions": [copy.deepcopy(row["position"]) for row in selected],
        "daily_state": {
            "date": "2026-07-10",
            "trades": len(selected),
            "realized_pnl": realized,
            "gross_realized_pnl": realized,
            "paper_charges_total": 0.0,
            "net_realized_pnl": realized,
            "posted_exit_idempotency_keys": sorted(
                row["position"]["exit_request_id"] for row in selected
            ),
        },
        "exit_intents": [copy.deepcopy(row["exit_intent"]) for row in selected],
        "pnl_postings": [
            copy.deepcopy(posting)
            for row in selected
            for posting in row["pnl_postings"]
        ],
        "transition_events": [
            copy.deepcopy(event)
            for row in selected
            for event in row["transition_events"]
        ],
        "execution_audit_events": [copy.deepcopy(row["audit"]) for row in selected],
        "exit_commit_journal": {
            row["position"]["exit_request_id"]: copy.deepcopy(row["exit_commit"])
            for row in selected
        },
        # Preserve the compatibility journals as source evidence as well.
        "trade_journal": [copy.deepcopy(row["trade"]) for row in selected],
        "audit_log": [copy.deepcopy(row["audit"]) for row in selected],
        "transaction_journal": {"status": "COMMITTED"},
    }


def _empty_snapshot() -> dict[str, Any]:
    return {
        "source_generation": "LEGACY-SOURCE-GENERATION-EMPTY",
        "orders": [],
        "positions": [],
        "daily_state": {
            "date": "2026-07-10",
            "trades": 0,
            "realized_pnl": 0.0,
            "gross_realized_pnl": 0.0,
            "paper_charges_total": 0.0,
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


def _manifest(snapshot: dict[str, Any], manifest_id: str = "EXEC-005-M1") -> dict[str, Any]:
    report = reconcile_snapshot(snapshot)
    snapshot_hash = hashlib.sha256(
        json.dumps(
            snapshot,
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
    ).hexdigest()
    return {
        "manifest_id": manifest_id,
        "source_hashes": copy.deepcopy(report["source_hashes"]),
        "source_generation": snapshot["source_generation"],
        "schema_version": SCHEMA_VERSION,
        "canonical_generation": report["generation"],
        "source_file_hashes": {"isolated/snapshot.json": snapshot_hash},
        "source_manifest_digest": snapshot["source_generation"],
    }


def _store(root: Path) -> CanonicalExecutionStore:
    return CanonicalExecutionStore(root / DATABASE_NAME)


def _rows(store: CanonicalExecutionStore, table: str) -> list[dict[str, Any]]:
    with store.read_only_connection() as conn:
        return [dict(row) for row in conn.execute(f"SELECT * FROM {table} ORDER BY 1")]


def _logical_database_state(store: CanonicalExecutionStore) -> dict[str, Any]:
    tables = (
        "schema_migrations",
        "metadata",
        "migration_manifests",
        "orders",
        "positions",
        "entry_intents",
        "exit_intents",
        "pnl_postings",
        "transition_events",
        "execution_audit_events",
    )
    state = {table: _rows(store, table) for table in tables}
    state["metadata"] = [
        row
        for row in state["metadata"]
        if not str(row["key"]).startswith("migration_conflict_audit:")
    ]
    return state


def _assert_no_economic_rows(store: CanonicalExecutionStore) -> None:
    if not store.path.exists():
        return
    with sqlite3.connect(store.path) as conn:
        tables = {
            str(row[0])
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        for table in (
            "orders",
            "positions",
            "entry_intents",
            "exit_intents",
            "pnl_postings",
            "transition_events",
            "execution_audit_events",
            "migration_manifests",
        ):
            if table in tables:
                assert conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0


def test_read_snapshot_retries_when_listed_sqlite_sidecar_disappears(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """A WAL checkpoint may remove sidecars between manifest and copy."""

    import app.canonical_execution_store as canonical

    store = _store(tmp_path)
    store.initialize()
    wal = store.path.with_name(f"{store.path.name}-wal")
    shm = store.path.with_name(f"{store.path.name}-shm")
    wal.write_bytes(b"transient-wal")
    shm.write_bytes(b"transient-shm")
    real_is_file = Path.is_file
    wal_checks = 0

    def transient_is_file(path: Path) -> bool:
        nonlocal wal_checks
        if path == wal:
            wal_checks += 1
            if wal_checks == 2:
                wal.unlink(missing_ok=True)
                shm.unlink(missing_ok=True)
                return False
        return real_is_file(path)

    monkeypatch.setattr(Path, "is_file", transient_is_file)

    with canonical.stable_sqlite_read_snapshot(store.path) as snapshot:
        assert snapshot.is_file()
        with sqlite3.connect(snapshot) as conn:
            assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"


def _assert_rejected(
    store: CanonicalExecutionStore,
    snapshot: dict[str, Any],
    manifest: dict[str, Any],
    code: str,
) -> None:
    with pytest.raises(CanonicalStoreError, match=f"^{code}$"):
        store.import_snapshot(snapshot, manifest)


def _issue_codes(report: dict[str, Any]) -> set[str]:
    return {str(row.get("code")) for row in report.get("issues", [])}


def _flatten_strings(value: Any) -> list[str]:
    if isinstance(value, dict):
        return [item for nested in value.values() for item in _flatten_strings(nested)]
    if isinstance(value, list):
        return [item for nested in value for item in _flatten_strings(nested)]
    return [str(value)]


def test_complete_closed_history_import_preserves_exact_pnl_relationships(
    tmp_path: Path,
) -> None:
    snapshot = _snapshot()
    store = _store(tmp_path)

    result = store.import_snapshot(snapshot, _manifest(snapshot))
    store.activate(result["manifest_id"], _manifest(snapshot)["source_hashes"])

    assert result["status"] == NEW_MIGRATION_COMMITTED
    assert {row["posting_type"]: row["amount_minor"] for row in _rows(store, "pnl_postings")} == {
        "GROSS_REALIZED": 500,
        "PAPER_CHARGES": 0,
        "NET_REALIZED": 500,
    }
    assert {row["posting_id"] for row in _rows(store, "pnl_postings")} == {
        row["posting_id"] for row in snapshot["pnl_postings"]
    }
    assert _rows(store, "positions")[0]["status"] == "CLOSED"
    assert _rows(store, "orders")[0]["status"] == "CLOSED"
    assert _rows(store, "exit_intents")[0]["status"] == "FILLED"
    assert _rows(store, "exit_intents")[0]["exit_intent_id"] == snapshot[
        "exit_intents"
    ][0]["exit_intent_id"]
    assert {row["to_state"] for row in _rows(store, "transition_events")} >= {
        "EXIT_PENDING",
        "CLOSED",
    }
    assert {
        row["event_id"] for row in snapshot["transition_events"]
    }.issubset({row["event_id"] for row in _rows(store, "transition_events")})
    assert any(
        row["audit_id"] == snapshot["execution_audit_events"][0]["audit_id"]
        and row["event_type"] == "POSITION_CLOSED"
        for row in _rows(store, "execution_audit_events")
    )
    assert not any(
        row["audit_id"].startswith("IMPORTED-AUDIT:")
        for row in _rows(store, "execution_audit_events")
    )
    assert store._projection_snapshot()["daily_state"]["realized_pnl"] == 5.0


def test_self_consistent_history_cannot_contradict_price_quantity_side_arithmetic(
    tmp_path: Path,
) -> None:
    snapshot = _snapshot()
    for row in (snapshot["orders"][0], snapshot["positions"][0]):
        row.update({"pnl": 7.0, "gross_pnl": 7.0, "net_pnl": 7.0})
    for posting in snapshot["pnl_postings"]:
        if posting["posting_type"] in {"GROSS_REALIZED", "NET_REALIZED"}:
            posting["amount_minor"] = 700
        posting["payload"].update(
            {"pnl": 7.0, "gross_pnl": 7.0, "net_pnl": 7.0}
        )
    snapshot["exit_commit_journal"]["EXIT:POS-1:TARGET"].update(
        {"pnl": 7.0, "gross_pnl": 7.0, "net_pnl": 7.0}
    )
    snapshot["transition_events"][1]["payload"].update(
        {"pnl": 7.0, "gross_pnl": 7.0, "net_pnl": 7.0}
    )
    snapshot["execution_audit_events"][0]["payload"].update(
        {"pnl": 7.0, "gross_pnl": 7.0, "net_pnl": 7.0}
    )
    snapshot["audit_log"][0]["payload"].update(
        {"pnl": 7.0, "gross_pnl": 7.0, "net_pnl": 7.0}
    )
    snapshot["trade_journal"][0]["payload"].update(
        {"pnl": 7.0, "gross_pnl": 7.0, "net_pnl": 7.0}
    )
    snapshot["daily_state"].update(
        {
            "realized_pnl": 7.0,
            "gross_realized_pnl": 7.0,
            "net_realized_pnl": 7.0,
        }
    )
    store = _store(tmp_path)

    _assert_rejected(
        store,
        snapshot,
        _manifest(snapshot),
        "PNL_ACCOUNTING_MISMATCH",
    )
    _assert_no_economic_rows(store)


@pytest.mark.parametrize(
    ("side", "gross_minor"),
    [("BUY", 500), ("LONG", 500), ("SELL", -500), ("SHORT", -500)],
)
def test_gross_arithmetic_respects_long_and_short_direction(
    tmp_path: Path,
    side: str,
    gross_minor: int,
) -> None:
    snapshot = _snapshot()
    gross = gross_minor / 100.0
    for row in (snapshot["orders"][0], snapshot["positions"][0]):
        row.update(
            {
                "direction": side,
                "pnl": gross,
                "gross_pnl": gross,
                "net_pnl": gross,
            }
        )
    for posting in snapshot["pnl_postings"]:
        if posting["posting_type"] in {"GROSS_REALIZED", "NET_REALIZED"}:
            posting["amount_minor"] = gross_minor
        posting["payload"].update(
            {
                "direction": side,
                "pnl": gross,
                "gross_pnl": gross,
                "net_pnl": gross,
            }
        )
    snapshot["exit_commit_journal"]["EXIT:POS-1:TARGET"].update(
        {"pnl": gross, "gross_pnl": gross, "net_pnl": gross}
    )
    for payload in (
        snapshot["transition_events"][1]["payload"],
        snapshot["execution_audit_events"][0]["payload"],
        snapshot["audit_log"][0]["payload"],
        snapshot["trade_journal"][0]["payload"],
    ):
        payload.update(
            {
                "direction": side,
                "pnl": gross,
                "gross_pnl": gross,
                "net_pnl": gross,
            }
        )
    snapshot["daily_state"].update(
        {
            "realized_pnl": gross,
            "gross_realized_pnl": gross,
            "net_realized_pnl": gross,
        }
    )
    store = _store(tmp_path)

    result = store.import_snapshot(snapshot, _manifest(snapshot))

    assert result["status"] == NEW_MIGRATION_COMMITTED
    assert {
        row["posting_type"]: row["amount_minor"]
        for row in _rows(store, "pnl_postings")
    }["GROSS_REALIZED"] == gross_minor


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("quantity", 0),
        ("quantity", -1),
        ("entry_price", 0),
        ("exit_fill_price", 0),
        ("direction", "UNKNOWN"),
    ],
    ids=[
        "zero-quantity",
        "negative-quantity",
        "zero-entry-price",
        "zero-exit-price",
        "unknown-side",
    ],
)
def test_gross_arithmetic_requires_positive_economics_and_known_side(
    tmp_path: Path,
    field: str,
    value: Any,
) -> None:
    snapshot = _snapshot()
    snapshot["orders"][0][field] = value
    snapshot["positions"][0][field] = value
    store = _store(tmp_path)

    _assert_rejected(
        store,
        snapshot,
        _manifest(snapshot),
        "PNL_ACCOUNTING_MISMATCH",
    )
    _assert_no_economic_rows(store)


def test_reopen_diagnostics_detect_price_arithmetic_tamper_even_when_totals_match(
    tmp_path: Path,
) -> None:
    snapshot = _snapshot()
    manifest = _manifest(snapshot)
    store = _store(tmp_path)
    imported = store.import_snapshot(snapshot, manifest)
    store.activate(imported["manifest_id"], manifest["source_hashes"])

    with sqlite3.connect(store.path) as conn:
        payload = json.loads(
            conn.execute(
                "SELECT payload_json FROM positions WHERE position_id='POS-1'"
            ).fetchone()[0]
        )
        payload.update({"pnl": 7.0, "gross_pnl": 7.0, "net_pnl": 7.0})
        conn.execute(
            "UPDATE positions SET payload_json=? WHERE position_id='POS-1'",
            (json.dumps(payload, sort_keys=True, separators=(",", ":")),),
        )
        conn.execute(
            "UPDATE pnl_postings SET amount_minor=700 "
            "WHERE posting_type IN ('GROSS_REALIZED','NET_REALIZED')"
        )
        conn.commit()

    with store.read_only_connection() as conn:
        summary = CanonicalExecutionStore._canonical_migration_summary(conn)
    assert "PNL_ACCOUNTING_MISMATCH" in summary["issues"]

    reopened = CanonicalExecutionStore(store.path)
    status = reopened.status()
    assert status["migration_integrity"]["status"] == "CONFLICT"
    assert "PNL_ACCOUNTING_MISMATCH" in status["migration_integrity"]["issues"]
    assert status["ready"] is False


@pytest.mark.parametrize(
    "mutate",
    [
        lambda value: value["orders"][0].update({"entry_price": 99.0}),
        lambda value: value["orders"][0].update({"exit_fill_price": 106.0}),
        lambda value: value["orders"][0].update({"quantity": 2}),
        lambda value: value["orders"][0].update({"direction": "SELL"}),
        lambda value: value["positions"][0]["exit_quote"].update(
            {"price": 106.0}
        ),
        lambda value: value["exit_intents"][0]["request_payload"][
            "accepted_exit_quote"
        ].update({"price": 106.0}),
        lambda value: value["exit_commit_journal"]["EXIT:POS-1:TARGET"].update(
            {"exit_price": 106.0}
        ),
        lambda value: value["exit_commit_journal"]["EXIT:POS-1:TARGET"][
            "accepted_exit_quote"
        ].update({"price": 106.0}),
        lambda value: value["transition_events"][0]["payload"][
            "accepted_exit_quote"
        ].update({"price": 106.0}),
        lambda value: value["transition_events"][1]["payload"].update(
            {"exit_price": 106.0}
        ),
        lambda value: value["transition_events"][1]["payload"][
            "exit_quote"
        ].update({"price": 106.0}),
        lambda value: value["execution_audit_events"][0]["payload"].update(
            {"exit_price": 106.0}
        ),
        lambda value: value["execution_audit_events"][0]["payload"][
            "exit_quote"
        ].update({"price": 106.0}),
        lambda value: value["pnl_postings"][0]["payload"].update(
            {"exit_price": 106.0}
        ),
        lambda value: value["pnl_postings"][0]["payload"]["exit_quote"].update(
            {"price": 106.0}
        ),
        lambda value: value["audit_log"][0]["payload"].update(
            {"exit_price": 106.0}
        ),
        lambda value: value["trade_journal"][0]["payload"].update(
            {"exit_price": 106.0}
        ),
    ],
    ids=[
        "order-entry-price",
        "order-exit-price",
        "order-quantity",
        "order-side",
        "position-accepted-quote-price",
        "intent-accepted-quote-price",
        "exit-commit-price",
        "exit-commit-accepted-quote-price",
        "pending-transition-accepted-quote-price",
        "closed-transition-price",
        "closed-transition-quote-price",
        "execution-audit-price",
        "execution-audit-quote-price",
        "posting-payload-price",
        "posting-payload-quote-price",
        "compatibility-audit-price",
        "compatibility-trade-price",
    ],
)
def test_closed_economic_evidence_must_bind_to_one_price_quantity_and_side(
    tmp_path: Path,
    mutate: Callable[[dict[str, Any]], None],
) -> None:
    snapshot = _snapshot()
    mutate(snapshot)
    store = _store(tmp_path)

    _assert_rejected(
        store,
        snapshot,
        _manifest(snapshot),
        "ECONOMIC_HISTORY_MISMATCH",
    )
    _assert_no_economic_rows(store)


@pytest.mark.parametrize(
    ("mutate", "code"),
    [
        (lambda value: value["pnl_postings"].clear(), "PNL_ACCOUNTING_MISMATCH"),
        (
            lambda value: value["pnl_postings"].append(
                {
                    **copy.deepcopy(value["pnl_postings"][0]),
                    "posting_type": "NET_REALIZED",
                }
            ),
            "PNL_ACCOUNTING_MISMATCH",
        ),
        (
            lambda value: value["transition_events"][1].update(
                {"from_state": "OPEN"}
            ),
            "ECONOMIC_HISTORY_MISMATCH",
        ),
    ],
    ids=["missing-postings", "duplicate-posting-key", "contradictory-transition"],
)
def test_incomplete_or_contradictory_closed_history_blocks_atomically(
    tmp_path: Path,
    mutate: Callable[[dict[str, Any]], None],
    code: str,
) -> None:
    snapshot = _snapshot()
    mutate(snapshot)
    store = _store(tmp_path)

    _assert_rejected(store, snapshot, _manifest(snapshot), code)
    _assert_no_economic_rows(store)


def test_pnl_posting_without_closed_position_blocks_import(tmp_path: Path) -> None:
    snapshot = _empty_snapshot()
    snapshot["pnl_postings"] = copy.deepcopy(_snapshot()["pnl_postings"])
    store = _store(tmp_path)

    _assert_rejected(store, snapshot, _manifest(snapshot), "PNL_ACCOUNTING_MISMATCH")
    _assert_no_economic_rows(store)


@pytest.mark.parametrize(
    ("kind", "code"),
    [
        ("orphan_position", "ORPHAN_POSITION"),
        ("orphan_order", "ORPHAN_ORDER"),
        ("duplicate_position", "DUPLICATE_POSITION_ID"),
        ("duplicate_order", "DUPLICATE_ORDER_ID"),
    ],
)
def test_orphan_and_duplicate_aggregate_identity_blocks_import(
    tmp_path: Path, kind: str, code: str
) -> None:
    snapshot = _snapshot()
    if kind == "orphan_position":
        snapshot["positions"].append(
            {
                "position_id": "POS-ORPHAN",
                "order_id": "ORD-MISSING",
                "status": "CANCELLED",
                "symbol": "ORPHAN",
                "direction": "BUY",
                "quantity": 1,
                "entry_price": 1.0,
                "pnl": 0.0,
            }
        )
    elif kind == "orphan_order":
        snapshot["orders"].append(
            {
                "order_id": "ORD-ORPHAN",
                "position_id": "POS-MISSING",
                "status": "FILLED",
            }
        )
    elif kind == "duplicate_position":
        snapshot["positions"].append(copy.deepcopy(snapshot["positions"][0]))
    else:
        snapshot["orders"].append(copy.deepcopy(snapshot["orders"][0]))
    store = _store(tmp_path)

    _assert_rejected(store, snapshot, _manifest(snapshot), code)
    _assert_no_economic_rows(store)


@pytest.mark.parametrize("snapshot", [_empty_snapshot(), _snapshot()], ids=["empty", "closed-only"])
def test_empty_and_closed_only_snapshots_import_deterministically(
    tmp_path: Path, snapshot: dict[str, Any]
) -> None:
    snapshot = copy.deepcopy(snapshot)
    store = _store(tmp_path)

    first = store.import_snapshot(snapshot, _manifest(snapshot))
    before = _logical_database_state(store)
    replay = store.import_snapshot(snapshot, _manifest(snapshot))

    assert first["status"] == NEW_MIGRATION_COMMITTED
    assert replay["status"] == IDEMPOTENT_MIGRATION_REPLAY
    assert _logical_database_state(store) == before


def test_mixed_closed_and_active_history_never_bootstraps(tmp_path: Path) -> None:
    snapshot = _snapshot()
    snapshot["orders"].append(
        {
            "order_id": "ORD-OPEN",
            "position_id": "POS-OPEN",
            "status": "FILLED",
            "symbol": "OPENFIXTURE",
            "direction": "BUY",
            "quantity": 1,
            "entry_price": 10.0,
        }
    )
    snapshot["positions"].append(
        {
            "position_id": "POS-OPEN",
            "order_id": "ORD-OPEN",
            "status": "OPEN",
            "symbol": "OPENFIXTURE",
            "direction": "BUY",
            "quantity": 1,
            "entry_price": 10.0,
            "generation": 0,
        }
    )
    store = _store(tmp_path)

    with pytest.raises(CanonicalStoreError):
        store.import_snapshot(snapshot, _manifest(snapshot))
    _assert_no_economic_rows(store)


def test_exact_active_migration_retry_is_verified_noop(tmp_path: Path) -> None:
    snapshot = _snapshot()
    manifest = _manifest(snapshot)
    store = _store(tmp_path)
    imported = store.import_snapshot(snapshot, manifest)
    store.activate(imported["manifest_id"], manifest["source_hashes"])
    before = _logical_database_state(store)
    marker_path = tmp_path / ACTIVATION_MARKER_NAME
    marker_before = marker_path.read_bytes()

    replay = CanonicalExecutionStore(store.path).import_snapshot(snapshot, manifest)

    assert replay["status"] == IDEMPOTENT_MIGRATION_REPLAY
    assert _logical_database_state(store) == before
    assert marker_path.read_bytes() == marker_before


def test_exact_activation_retry_is_idempotent_and_preserves_marker(
    tmp_path: Path,
) -> None:
    snapshot = _snapshot()
    manifest = _manifest(snapshot)
    store = _store(tmp_path)
    imported = store.import_snapshot(snapshot, manifest)
    first = store.activate(imported["manifest_id"], manifest["source_hashes"])
    before = _logical_database_state(store)
    marker_path = tmp_path / ACTIVATION_MARKER_NAME
    marker_before = marker_path.read_bytes()

    replay = store.activate(imported["manifest_id"], manifest["source_hashes"])

    assert first["status"] == "ACTIVE"
    assert replay["status"] == IDEMPOTENT_MIGRATION_REPLAY
    assert _logical_database_state(store) == before
    assert marker_path.read_bytes() == marker_before


def test_activation_precommit_fence_failure_preserves_inactive_generation(
    tmp_path: Path,
) -> None:
    snapshot = _snapshot()
    manifest = _manifest(snapshot)
    store = _store(tmp_path)
    imported = store.import_snapshot(snapshot, manifest)
    before = _logical_database_state(store)
    marker_path = tmp_path / ACTIVATION_MARKER_NAME

    with pytest.raises(CanonicalStoreError, match="^SOURCE_HASH_CONFLICT$"):
        store.activate(
            imported["manifest_id"],
            manifest["source_hashes"],
            precommit_fence=lambda: False,
        )

    assert _logical_database_state(store) == before
    assert store.status()["active"] is False
    assert store.status()["migration_manifest"]["status"] == "MIGRATED"
    assert not marker_path.exists()


def test_changed_snapshot_with_same_migration_id_is_rejected(tmp_path: Path) -> None:
    snapshot = _snapshot()
    manifest = _manifest(snapshot)
    store = _store(tmp_path)
    store.import_snapshot(snapshot, manifest)
    before = _logical_database_state(store)
    changed = copy.deepcopy(snapshot)
    changed["execution_audit_events"][0]["payload"]["exit_price"] = 999.0
    changed["audit_log"][0]["payload"]["exit_price"] = 999.0

    _assert_rejected(store, changed, _manifest(changed, manifest["manifest_id"]), "MIGRATION_MANIFEST_CONFLICT")
    assert _logical_database_state(store) == before


def test_active_authority_rejects_disjoint_snapshot_without_mutation(
    tmp_path: Path,
) -> None:
    snapshot = _snapshot()
    manifest = _manifest(snapshot)
    store = _store(tmp_path)
    imported = store.import_snapshot(snapshot, manifest)
    store.activate(imported["manifest_id"], manifest["source_hashes"])
    before = _logical_database_state(store)
    marker_before = (tmp_path / ACTIVATION_MARKER_NAME).read_bytes()
    disjoint = _snapshot(_closed_trade("2", entry_price=200.0, exit_price=207.0))

    _assert_rejected(
        store,
        disjoint,
        _manifest(disjoint, "EXEC-005-M2"),
        "ACTIVE_AUTHORITY_REIMPORT_BLOCKED",
    )
    assert _logical_database_state(store) == before
    assert (tmp_path / ACTIVATION_MARKER_NAME).read_bytes() == marker_before


@pytest.mark.parametrize(
    ("field", "value", "code"),
    [
        ("source_hashes", {"orders": "incorrect"}, "SOURCE_HASH_CONFLICT"),
        ("schema_version", SCHEMA_VERSION + 1, "INVALID_SCHEMA"),
        ("canonical_generation", "wrong-generation", "GENERATION_CONFLICT"),
        ("source_generation", "wrong-source-generation", "GENERATION_CONFLICT"),
    ],
)
def test_manifest_source_schema_and_generation_are_bound(
    tmp_path: Path, field: str, value: Any, code: str
) -> None:
    snapshot = _snapshot()
    manifest = _manifest(snapshot)
    manifest[field] = value
    store = _store(tmp_path)

    _assert_rejected(store, snapshot, manifest, code)
    _assert_no_economic_rows(store)


@pytest.mark.parametrize(
    "mutate",
    [
        lambda value: value.pop("source_file_hashes"),
        lambda value: value.update({"source_file_hashes": {}}),
        lambda value: value.pop("source_manifest_digest"),
        lambda value: value.update({"source_manifest_digest": "wrong-digest"}),
    ],
    ids=[
        "missing-file-hashes",
        "empty-file-hashes",
        "missing-manifest-digest",
        "mismatched-manifest-digest",
    ],
)
def test_physical_source_manifest_binding_is_mandatory(
    tmp_path: Path,
    mutate: Callable[[dict[str, Any]], Any],
) -> None:
    snapshot = _snapshot()
    manifest = _manifest(snapshot)
    mutate(manifest)
    store = _store(tmp_path)

    _assert_rejected(store, snapshot, manifest, "SOURCE_HASH_CONFLICT")
    _assert_no_economic_rows(store)


@pytest.mark.parametrize("fence_result", [False, RuntimeError("source changed")])
def test_source_fence_failure_rolls_back_the_entire_import(
    tmp_path: Path,
    fence_result: bool | Exception,
) -> None:
    snapshot = _snapshot()
    store = _store(tmp_path)

    def fence() -> bool:
        if isinstance(fence_result, Exception):
            raise fence_result
        return fence_result

    with pytest.raises(CanonicalStoreError, match="^SOURCE_HASH_CONFLICT$"):
        store.import_snapshot(snapshot, _manifest(snapshot), source_fence=fence)

    _assert_no_economic_rows(store)


def test_missing_position_identity_is_never_synthesized_from_order_id(
    tmp_path: Path,
) -> None:
    snapshot = _snapshot()
    snapshot["positions"][0].pop("position_id")
    store = _store(tmp_path)

    with pytest.raises(CanonicalStoreError):
        store.import_snapshot(snapshot, _manifest(snapshot))

    _assert_no_economic_rows(store)


@pytest.mark.parametrize(
    "mutate",
    [
        lambda value: value["transition_events"][0].update({"event_id": ""}),
        lambda value: value["transition_events"][0].update(
            {"idempotency_key": ""}
        ),
        lambda value: value["transition_events"][0].update({"sequence": 0}),
        lambda value: value["transition_events"][0].update({"sequence": "1"}),
        lambda value: value["transition_events"][1].update({"sequence": 1}),
        lambda value: value["transition_events"][0].update(
            {"aggregate_type": "ORDER"}
        ),
        lambda value: value["transition_events"][0].update(
            {"aggregate_id": "POS-OTHER"}
        ),
        lambda value: value["transition_events"][0].update({"generation": 2}),
        lambda value: value["transition_events"][1].update({"generation": 1}),
    ],
    ids=[
        "missing-event-id",
        "missing-transition-key",
        "nonpositive-sequence",
        "noninteger-sequence",
        "nonmonotonic-sequence",
        "wrong-aggregate-type",
        "wrong-aggregate-id",
        "wrong-request-generation",
        "wrong-fill-generation",
    ],
)
def test_transition_history_must_be_typed_bound_and_monotonic(
    tmp_path: Path,
    mutate: Callable[[dict[str, Any]], None],
) -> None:
    snapshot = _snapshot()
    mutate(snapshot)
    store = _store(tmp_path)

    _assert_rejected(
        store,
        snapshot,
        _manifest(snapshot),
        "ECONOMIC_HISTORY_MISMATCH",
    )
    _assert_no_economic_rows(store)


def test_force_closed_history_is_rejected_without_invented_normalization(
    tmp_path: Path,
) -> None:
    snapshot = _snapshot()
    snapshot["positions"][0]["status"] = "FORCE_CLOSED"
    snapshot["orders"][0]["status"] = "FORCE_CLOSED"
    snapshot["transition_events"][1]["to_state"] = "FORCE_CLOSED"
    store = _store(tmp_path)

    _assert_rejected(
        store,
        snapshot,
        _manifest(snapshot),
        "ECONOMIC_HISTORY_MISMATCH",
    )
    _assert_no_economic_rows(store)


def test_manifest_binds_counts_totals_hashes_generation_and_result(tmp_path: Path) -> None:
    snapshot = _snapshot()
    manifest = _manifest(snapshot)
    store = _store(tmp_path)
    result = store.import_snapshot(snapshot, manifest)
    row = _rows(store, "migration_manifests")[0]
    report = json.loads(row["report_json"])

    assert report["schema_version"] == SCHEMA_VERSION
    assert report["source_generation"] == snapshot["source_generation"]
    assert report["canonical_generation"] == result["generation"]
    assert report["source_hashes"] == manifest["source_hashes"]
    assert report["source_file_hashes"] == manifest["source_file_hashes"]
    assert report["source_manifest_digest"] == manifest["source_manifest_digest"]
    assert {
        key: report["record_counts"][key]
        for key in ("orders", "positions", "exit_intents", "pnl_postings")
    } == {
        "orders": 1,
        "positions": 1,
        "exit_intents": 1,
        "pnl_postings": 3,
    }
    assert report["accounting_totals"]["net_realized_minor"] == 500
    assert report["import_result"] == NEW_MIGRATION_COMMITTED


def test_changed_physical_source_binding_is_not_an_exact_replay(tmp_path: Path) -> None:
    snapshot = _snapshot()
    manifest = _manifest(snapshot)
    store = _store(tmp_path)
    store.import_snapshot(snapshot, manifest)
    before = _logical_database_state(store)
    changed = copy.deepcopy(manifest)
    changed["source_file_hashes"]["isolated/snapshot.json"] = "0" * 64

    _assert_rejected(
        store,
        snapshot,
        changed,
        "MIGRATION_MANIFEST_CONFLICT",
    )
    assert _logical_database_state(store) == before


@pytest.mark.parametrize(
    ("tamper", "replay_result"),
    [
        (
            lambda conn: conn.execute(
                "UPDATE migration_manifests SET status='CORRUPT'"
            ),
            "MIGRATION_MANIFEST_CONFLICT",
        ),
        (
            lambda conn: conn.execute(
                "UPDATE metadata SET value_json=? WHERE key='activation'",
                (
                    json.dumps(
                        {
                            "status": "ACTIVE",
                            "generation": "wrong-generation",
                            "manifest_id": "EXEC-005-M1",
                        }
                    ),
                ),
            ),
            "ACTIVE_AUTHORITY_REIMPORT_BLOCKED",
        ),
    ],
    ids=["invalid-manifest-status", "activation-status-mismatch"],
)
def test_manifest_status_and_activation_state_must_remain_consistent(
    tmp_path: Path,
    tamper: Callable[[sqlite3.Connection], Any],
    replay_result: str,
) -> None:
    snapshot = _snapshot()
    manifest = _manifest(snapshot)
    store = _store(tmp_path)
    store.import_snapshot(snapshot, manifest)
    with sqlite3.connect(store.path) as conn:
        tamper(conn)
        conn.commit()

    status = store.status()
    assert status["migration_integrity"]["status"] == "CONFLICT"
    assert "MIGRATION_MANIFEST_CONFLICT" in status["migration_integrity"][
        "issues"
    ]
    _assert_rejected(
        store,
        snapshot,
        manifest,
        replay_result,
    )


@pytest.mark.parametrize(
    ("field", "value", "issue"),
    [
        (
            "migration_contract_version",
            "wrong-contract",
            "CANONICAL_MIGRATION_CONTRACT_VERSION_MISMATCH",
        ),
        (
            "binding_fingerprint",
            "wrong-fingerprint",
            "CANONICAL_MIGRATION_BINDING_FINGERPRINT_MISMATCH",
        ),
    ],
)
def test_active_marker_must_bind_the_v2_migration_contract(
    tmp_path: Path,
    field: str,
    value: str,
    issue: str,
) -> None:
    snapshot = _snapshot()
    manifest = _manifest(snapshot)
    store = _store(tmp_path)
    imported = store.import_snapshot(snapshot, manifest)
    store.activate(imported["manifest_id"], manifest["source_hashes"])
    marker_path = tmp_path / ACTIVATION_MARKER_NAME
    marker = json.loads(marker_path.read_text())
    marker[field] = value
    marker_path.write_text(json.dumps(marker, sort_keys=True))

    status = store.status()
    assert issue in status["issues"]
    assert status["ready"] is False


def test_legacy_empty_manifest_remains_valid_with_non_economic_imported_audit(
    tmp_path: Path,
) -> None:
    store = _store(tmp_path)
    store.initialize()
    empty_list_hash = hashlib.sha256(b"[]").hexdigest()
    source_hashes = {
        "orders": empty_list_hash,
        "positions": empty_list_hash,
    }
    legacy_report = {
        "deterministic": True,
        "source_hashes": source_hashes,
        "generation": "legacy-empty-generation",
        "pairs": [],
        "open_positions": 0,
        "pending_exits": 0,
    }
    with store.connection() as conn:
        conn.execute(
            "INSERT INTO migration_manifests VALUES(?,?,?,?,?)",
            (
                "LEGACY-EMPTY",
                json.dumps(source_hashes, sort_keys=True, separators=(",", ":")),
                "legacy-empty-generation",
                "MIGRATED",
                json.dumps(legacy_report, sort_keys=True, separators=(",", ":")),
            ),
        )
        conn.execute(
            "INSERT INTO metadata VALUES('activation',?)",
            (
                json.dumps(
                    {
                        "status": "MIGRATED",
                        "generation": "legacy-empty-generation",
                        "manifest_id": "LEGACY-EMPTY",
                    },
                    sort_keys=True,
                    separators=(",", ":"),
                ),
            ),
        )
        conn.execute(
            "INSERT INTO metadata VALUES('legacy_daily_state','{}')"
        )
        conn.execute(
            "INSERT INTO metadata VALUES('projection_health',?)",
            (
                json.dumps(
                    {
                        "status": "OK",
                        "generation": 1,
                        "source_db_revision": 0,
                        "projection_hashes": {},
                    }
                ),
            ),
        )
        conn.execute(
            "INSERT INTO execution_audit_events VALUES(?,?,?,?)",
            (
                "IMPORTED-AUDIT:0",
                "IMPORTED-AUDIT:0",
                "LEGACY_DIAGNOSTIC",
                "{}",
            ),
        )
        conn.commit()

    store.activate("LEGACY-EMPTY", source_hashes)
    status = store.status()
    assert status["migration_integrity"]["status"] == "LEGACY_EMPTY_VERIFIED"
    assert status["ready"] is True


def test_migration_projection_starts_pending_until_verified_projection(
    tmp_path: Path,
) -> None:
    snapshot = _snapshot()
    manifest = _manifest(snapshot)
    state_root = tmp_path / "state"
    with storage.state_root_context(
        state_root, purpose="EXEC-005 pending projection fixture"
    ):
        store = _store(state_root)
        imported = store.import_snapshot(snapshot, manifest)
        with store.read_only_connection() as conn:
            pending = json.loads(
                conn.execute(
                    "SELECT value_json FROM metadata WHERE key='projection_health'"
                ).fetchone()[0]
            )
        assert pending["status"] == "PENDING_MIGRATION_PROJECTION"

        store.activate(imported["manifest_id"], manifest["source_hashes"])
        assert store.status()["ready"] is False
        store.project_json_compatibility()
        assert store.status()["ready"] is True


def test_failed_multirecord_import_leaves_no_partial_canonical_history(
    tmp_path: Path,
) -> None:
    snapshot = _snapshot(
        _closed_trade("1"),
        _closed_trade("2", entry_price=200.0, exit_price=203.0),
    )
    # Make the second trade collide with the first only at the final accounting
    # relationship, after both aggregates themselves are otherwise valid.
    snapshot["pnl_postings"][-1]["posting_id"] = snapshot["pnl_postings"][0][
        "posting_id"
    ]
    snapshot["pnl_postings"][-1]["idempotency_key"] = snapshot["pnl_postings"][0][
        "idempotency_key"
    ]
    store = _store(tmp_path)

    with pytest.raises(CanonicalStoreError):
        store.import_snapshot(snapshot, _manifest(snapshot))
    _assert_no_economic_rows(store)


def test_migration_evidence_distinguishes_commit_replay_and_conflict(
    tmp_path: Path,
) -> None:
    snapshot = _snapshot()
    manifest = _manifest(snapshot)
    store = _store(tmp_path)
    committed = store.import_snapshot(snapshot, manifest)
    replayed = store.import_snapshot(snapshot, manifest)
    changed = copy.deepcopy(snapshot)
    changed["transition_events"][1]["payload"]["net_pnl"] = 999.0
    with pytest.raises(CanonicalStoreError) as caught:
        store.import_snapshot(changed, _manifest(changed, manifest["manifest_id"]))

    with store.read_only_connection() as conn:
        metadata = [
            json.loads(row[0])
            for row in conn.execute(
                "SELECT value_json FROM metadata WHERE key LIKE 'migration_%audit:%' ORDER BY key"
            )
        ]
        reports = [
            json.loads(row[0])
            for row in conn.execute(
                "SELECT report_json FROM migration_manifests ORDER BY manifest_id"
            )
        ]
    evidence = set(
        _flatten_strings(
            [
                committed,
                replayed,
                getattr(caught.value, "evidence", {}),
                metadata,
                reports,
            ]
        )
    )
    assert NEW_MIGRATION_COMMITTED in evidence
    assert IDEMPOTENT_MIGRATION_REPLAY in evidence
    assert "MIGRATION_MANIFEST_CONFLICT" in evidence
    conflict_evidence = getattr(caught.value, "evidence", {})
    assert conflict_evidence.get("economic_success") is False


def test_migration_conflict_audit_is_durable_sanitized_and_non_economic(
    tmp_path: Path,
) -> None:
    snapshot = _snapshot()
    manifest = _manifest(snapshot)
    manifest.pop("source_file_hashes")
    store = _store(tmp_path)

    for _ in range(2):
        with pytest.raises(CanonicalStoreError, match="^SOURCE_HASH_CONFLICT$"):
            store.import_snapshot(snapshot, manifest)

    _assert_no_economic_rows(store)
    with store.read_only_connection() as conn:
        direct_conflict_rows = conn.execute(
            "SELECT key,value_json FROM metadata "
            "WHERE key GLOB 'migration_conflict_audit:*'"
        ).fetchall()
        direct_diagnostics = CanonicalExecutionStore._migration_conflict_diagnostics(
            conn
        )
    assert len(direct_conflict_rows) == 1
    assert direct_diagnostics == {
        "count": 1,
        "categories": ["SOURCE_HASH_CONFLICT"],
    }
    status = store.status()
    assert status.get("error") is None, status
    assert status["migration_conflicts"] == {
        "count": 1,
        "categories": ["SOURCE_HASH_CONFLICT"],
    }, status
    with store.read_only_connection() as conn:
        rows = conn.execute(
            "SELECT key,value_json FROM metadata "
            "WHERE key GLOB 'migration_conflict_audit:*'"
        ).fetchall()
        revision = conn.execute(
            "SELECT value_json FROM metadata WHERE key='canonical_revision'"
        ).fetchone()
    assert len(rows) == 1
    evidence = json.loads(rows[0]["value_json"])
    assert set(evidence) == {
        "contract_version",
        "result",
        "category",
        "manifest_id",
        "economic_success",
        "conflict_fingerprint",
    }
    assert evidence["economic_success"] is False
    assert evidence["result"] == "SOURCE_HASH_CONFLICT"
    assert evidence["manifest_id"] == manifest["manifest_id"]
    assert snapshot["positions"][0]["symbol"] not in rows[0]["value_json"]
    assert revision is None


@pytest.mark.parametrize(
    ("tamper", "expected"),
    [
        (
            lambda conn: conn.execute(
                "DELETE FROM pnl_postings WHERE posting_type='NET_REALIZED'"
            ),
            "PNL_ACCOUNTING_MISMATCH",
        ),
        (
            lambda conn: conn.execute(
                "UPDATE pnl_postings SET amount_minor=0 WHERE posting_type='NET_REALIZED'"
            ),
            "PNL_ACCOUNTING_MISMATCH",
        ),
        (
            lambda conn: conn.execute(
                "UPDATE migration_manifests SET report_json='{}'"
            ),
            "MIGRATION_MANIFEST_CONFLICT",
        ),
    ],
    ids=["missing-pnl", "changed-pnl", "manifest-tamper"],
)
def test_reconciliation_detects_canonical_accounting_and_manifest_tamper(
    tmp_path: Path,
    tamper: Callable[[sqlite3.Connection], Any],
    expected: str,
) -> None:
    snapshot = _snapshot()
    manifest = _manifest(snapshot)
    with storage.state_root_context(tmp_path, purpose="EXEC-005 reconciliation fixture"):
        store = _store(tmp_path)
        imported = store.import_snapshot(snapshot, manifest)
        store.activate(imported["manifest_id"], manifest["source_hashes"])
        store.project_json_compatibility()
        with sqlite3.connect(store.path) as conn:
            tamper(conn)
            conn.commit()
        report = reconcile_snapshot_root(tmp_path)

    assert expected in _issue_codes(report)
    assert report["ready"] is False


def test_reconciliation_accepts_complete_imported_history(tmp_path: Path) -> None:
    snapshot = _snapshot()
    manifest = _manifest(snapshot)
    with storage.state_root_context(tmp_path, purpose="EXEC-005 reconciled fixture"):
        store = _store(tmp_path)
        imported = store.import_snapshot(snapshot, manifest)
        store.activate(imported["manifest_id"], manifest["source_hashes"])
        store.project_json_compatibility()
        report = reconcile_snapshot_root(tmp_path)

    assert report["primary_verdict"] == "READY_CANONICAL_ACTIVE"
    assert report["ready"] is True
    assert report["issues"] == []
    assert report["pnl"]["calculated_closed_position_net_pnl"] == 5.0


def test_restart_preserves_migration_identity_and_closed_accounting(tmp_path: Path) -> None:
    snapshot = _snapshot()
    manifest = _manifest(snapshot)
    store = _store(tmp_path)
    imported = store.import_snapshot(snapshot, manifest)
    store.activate(imported["manifest_id"], manifest["source_hashes"])

    reopened = CanonicalExecutionStore(store.path)
    replay = reopened.import_snapshot(snapshot, manifest)

    assert replay["status"] == IDEMPOTENT_MIGRATION_REPLAY
    assert reopened.status()["generation"] == imported["generation"]
    assert sum(
        row["amount_minor"]
        for row in _rows(reopened, "pnl_postings")
        if row["posting_type"] == "NET_REALIZED"
    ) == 500
    assert len(_rows(reopened, "migration_manifests")) == 1
