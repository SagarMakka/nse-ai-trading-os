from __future__ import annotations

# TEST-002: each collected case in this module explicitly receives only these
# validated child-command profiles; all other subprocess forms remain denied.
import pytest as _pytest_containment

pytestmark = _pytest_containment.mark.allow_subprocess('python')

import hashlib
import json
import socket
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from app.canonical_execution_store import (
    ACTIVATION_MARKER_NAME,
    ACTIVE,
    DATABASE_NAME,
    SCHEMA_VERSION,
    CanonicalExecutionStore,
    _fingerprint,
    reconcile_snapshot,
)
from app.execution_state_reconciliation import (
    BLOCKED_ACTIVE_POSITION,
    BLOCKED_ECONOMIC,
    BLOCKED_PROVENANCE,
    BLOCKED_SCHEMA,
    BLOCKED_STORAGE,
    READY,
    READY_CANONICAL_ACTIVE,
    create_secure_snapshot,
    reconcile_snapshot_root,
)


ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "scripts" / "reconcile_execution_state_readiness.py"


def _write_json(root: Path, name: str, value) -> None:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, sort_keys=True), encoding="utf-8")


def _base_state(root: Path) -> None:
    _write_json(root, "orders.json", [])
    _write_json(root, "positions.json", [])
    _write_json(root, "daily_state.json", {"date": "2026-07-10", "realized_pnl": 0.0, "net_realized_pnl": 0.0})
    _write_json(root, "trade_journal.json", [])
    _write_json(root, "audit_log.json", [])


def _closed_state(root: Path) -> None:
    _base_state(root)
    entry_key = "ENTRY:POS-1"
    request_key = "EXIT:POS-1:TARGET"
    fill_key = "FILL:POS-1:TARGET"
    intent_id = "EXIT-INTENT:POS-1:TARGET"
    quote = {
        "evidence_id": "QUOTE-1",
        "quote_generation": "QUOTE-GEN-1",
        "source": "RECONCILIATION_FIXTURE",
        "price": 110.0,
        "event_timestamp": "2026-07-10T05:00:00+00:00",
        "received_timestamp": "2026-07-10T05:00:01+00:00",
    }
    order = {
        "order_id": "ORD-1",
        "position_id": "POS-1",
        "symbol": "INFY",
        "direction": "BUY",
        "quantity": 1,
        "status": "CLOSED",
        "entry_price": 100.0,
        "exit_price": 110.0,
        "entry_idempotency_key": entry_key,
    }
    position = {
        "position_id": "POS-1",
        "order_id": "ORD-1",
        "symbol": "INFY",
        "direction": "BUY",
        "quantity": 1,
        "status": "CLOSED",
        "entry_price": 100.0,
        "exit_price": 110.0,
        "exit_fill_price": 110.0,
        "pnl": 9.89,
        "gross_pnl": 10.0,
        "paper_charges": 0.11,
        "net_pnl": 9.89,
        "generation": 2,
        "entry_idempotency_key": entry_key,
        "exit_request_id": request_key,
        "exit_reason": "TARGET",
        "opened_at": "2026-07-10T04:00:00+00:00",
        "closed_at": "2026-07-10T05:00:00+00:00",
        "exit_quote": quote,
    }
    exit_intent = {
        "exit_intent_id": intent_id,
        "position_id": "POS-1",
        "order_id": "ORD-1",
        "idempotency_key": request_key,
        "status": "FILLED",
        "reason": "TARGET",
        "generation": 1,
        "request_payload": {"accepted_exit_quote": quote},
    }
    close_payload = {
        "position_id": "POS-1",
        "order_id": "ORD-1",
        "symbol": "INFY",
        "direction": "BUY",
        "quantity": 1,
        "entry_price": 100.0,
        "gross_pnl": 10.0,
        "paper_charges": 0.11,
        "net_pnl": 9.89,
        "pnl": 9.89,
        "exit_price": 110.0,
        "exit_quote": quote,
        "accepted_exit_quote": quote,
    }
    transitions = [
        {
            "event_id": f"TRANSITION:{request_key}",
            "event": "POSITION_EXIT_PENDING",
            "aggregate_type": "POSITION",
            "aggregate_id": "POS-1",
            "sequence": 1,
            "from_state": "OPEN",
            "to_state": "EXIT_PENDING",
            "position_id": "POS-1",
            "order_id": "ORD-1",
            "idempotency_key": f"TRANSITION:{request_key}",
            "generation": 1,
            "payload": {"accepted_exit_quote": quote},
        },
        {
            "event_id": f"TRANSITION:CLOSE:{fill_key}",
            "event": "POSITION_CLOSED",
            "aggregate_type": "POSITION",
            "aggregate_id": "POS-1",
            "sequence": 2,
            "from_state": "EXIT_PENDING",
            "to_state": "CLOSED",
            "position_id": "POS-1",
            "order_id": "ORD-1",
            "idempotency_key": f"TRANSITION:CLOSE:{fill_key}",
            "generation": 2,
            "payload": close_payload,
        },
    ]
    postings = [
        {
            "posting_id": f"PNL:{kind}:{fill_key}",
            "exit_intent_id": intent_id,
            "idempotency_key": f"PNL:{kind}:{fill_key}",
            "posting_type": kind,
            "amount_minor": amount,
            "payload": close_payload,
        }
        for kind, amount in (
            ("GROSS_REALIZED", 1000),
            ("PAPER_CHARGES", 11),
            ("NET_REALIZED", 989),
        )
    ]
    typed_audit = {
        "audit_id": f"AUDIT:{fill_key}",
        "idempotency_key": fill_key,
        "event": "POSITION_CLOSED",
        "event_type": "POSITION_CLOSED",
        "position_id": "POS-1",
        "order_id": "ORD-1",
        "payload": close_payload,
    }
    journal = {
        "event": "POSITION_TRANSITION_OWNER_CLOSED",
        "payload": {
            "position_id": "POS-1",
            "order_id": "ORD-1",
            "idempotency_key": request_key,
        },
    }
    _write_json(root, "orders.json", [order])
    _write_json(root, "positions.json", [position])
    _write_json(
        root,
        "daily_state.json",
        {
            "date": "2026-07-10",
            "realized_pnl": 9.89,
            "gross_realized_pnl": 10.0,
            "paper_charges_total": 0.11,
            "net_realized_pnl": 9.89,
            "trades": 1,
            "posted_exit_idempotency_keys": [request_key],
        },
    )
    _write_json(root, "paper_exit_intents.json", [exit_intent])
    _write_json(root, "paper_pnl_postings.json", postings)
    _write_json(root, "paper_position_transition_events.json", transitions)
    _write_json(
        root,
        "paper_exit_commit_journal.json",
        {
            request_key: {
                "status": "COMPLETE",
                "position_id": "POS-1",
                "order_id": "ORD-1",
                "fill_idempotency_key": fill_key,
                "exit_price": 110.0,
                "gross_pnl": 10.0,
                "paper_charges": 0.11,
                "net_pnl": 9.89,
                "pnl": 9.89,
                "accepted_exit_quote": quote,
            }
        },
    )
    _write_json(root, "trade_journal.json", [journal])
    _write_json(root, "audit_log.json", [journal, typed_audit])


def _report(root: Path) -> dict:
    return reconcile_snapshot_root(root)


def _codes(report: dict) -> set[str]:
    return {row["code"] for row in report.get("issues", [])}


def _hash_tree(root: Path) -> str:
    h = hashlib.sha256()
    for path in sorted(root.rglob("*")):
        if path.is_file():
            h.update(path.relative_to(root).as_posix().encode())
            h.update(path.read_bytes())
    return h.hexdigest()


def test_fully_reconciled_empty_state_is_ready(tmp_path: Path) -> None:
    _base_state(tmp_path)
    report = _report(tmp_path)
    assert report["primary_verdict"] == READY
    assert report["position_counts"]["OPEN"] == 0
    assert report["position_counts"]["EXIT_PENDING"] == 0


def test_fully_reconciled_closed_position_history_is_ready(tmp_path: Path) -> None:
    _closed_state(tmp_path)
    report = _report(tmp_path)
    assert report["primary_verdict"] == READY
    assert report["pnl"]["result"] == "MATCH"
    assert report["transition_idempotency"]["result"] == "MATCH"


@pytest.mark.parametrize(
    ("status", "code"),
    [
        ("OPEN", "OPEN_POSITION_BLOCKS_ACTIVATION"),
        ("EXIT_PENDING", "EXIT_PENDING_POSITION_BLOCKS_ACTIVATION"),
    ],
)
def test_open_or_exit_pending_position_blocks_activation(tmp_path: Path, status: str, code: str) -> None:
    _closed_state(tmp_path)
    positions = json.loads((tmp_path / "positions.json").read_text())
    positions[0]["status"] = status
    if status == "EXIT_PENDING":
        positions[0]["exit_request_id"] = "EXIT:POS-1:TARGET"
        _write_json(tmp_path, "paper_exit_intents.json", [{"idempotency_key": "EXIT:POS-1:TARGET"}])
    _write_json(tmp_path, "positions.json", positions)
    report = _report(tmp_path)
    assert report["primary_verdict"] == BLOCKED_ACTIVE_POSITION
    assert code in _codes(report)


@pytest.mark.parametrize(
    ("mutator", "expected_code"),
    [
        (lambda root: _write_json(root, "orders.json", [{"order_id": "ORD-X", "status": "FILLED"}]), "ORPHAN_ORDER"),
        (lambda root: _write_json(root, "positions.json", [{"position_id": "POS-X", "order_id": "ORD-X", "status": "CLOSED", "entry_price": 1, "exit_price": 2, "quantity": 1, "pnl": 1}]), "ORPHAN_POSITION"),
        (lambda root: _mutate_position(root, {"status": "CLOSED"}, order_patch={"status": "FILLED"}), "CLOSED_POSITION_WITHOUT_ORDER_CLOSURE"),
        (lambda root: _write_json(root, "daily_state.json", {"date": "2026-07-10", "realized_pnl": 1.0, "net_realized_pnl": 1.0}), "DAILY_PNL_MISMATCH"),
        (
            lambda root: _mutate_position(root, {"pnl": None, "net_pnl": None}),
            "CLOSED_POSITION_WITHOUT_PNL",
        ),
        (lambda root: _duplicate_closed_position_key(root), "DUPLICATE_PNL_IDEMPOTENCY_KEY"),
        (lambda root: _write_json(root, "paper_exit_intents.json", [{"idempotency_key": "K"}, {"idempotency_key": "K"}]), "DUPLICATE_EXIT_IDEMPOTENCY_KEY"),
        (lambda root: _write_json(root, "paper_exit_intents.json", [{"idempotency_key": "K", "position_id": "A"}, {"idempotency_key": "K", "position_id": "B"}]), "CONFLICTING_IDEMPOTENCY_KEY_REUSE"),
        (lambda root: _write_json(root, "paper_position_transition_events.json", [{"event": "POSITION_CLOSED", "position_id": "MISSING", "order_id": "MISSING"}]), "STATE_CHANGE_WITHOUT_TRANSITION_EVENT"),
        (lambda root: _write_json(root, "paper_position_transition_events.json", [{"event": "POSITION_CLOSED", "from_state": "OPEN", "to_state": "CLOSED", "position_id": "POS-1", "order_id": "ORD-1", "idempotency_key": "EXIT:POS-1:TARGET"}]), "INVALID_TRANSITION"),
        (lambda root: _mutate_position(root, {"closed_at": "2026-07-10T03:00:00+00:00"}), "EXIT_BEFORE_ENTRY"),
        (lambda root: _mutate_position(root, {"closed_at": "2999-01-01T00:00:00+00:00"}), "FUTURE_TIMESTAMP"),
        (lambda root: _write_json(root, "daily_state.json", {"date": "2026-07-11", "realized_pnl": 10.0, "net_realized_pnl": 10.0}), "PNL_DATE_BUCKET_MISMATCH"),
        (lambda root: _mutate_position(root, {"exit_quote": {"fetched_timestamp": "2026-07-10T05:00:02+00:00"}}), "FETCH_TIME_SUBSTITUTED_FOR_EVENT_TIME"),
    ],
)
def test_economic_blockers_are_reported(tmp_path: Path, mutator, expected_code: str) -> None:
    _closed_state(tmp_path)
    mutator(tmp_path)
    report = _report(tmp_path)
    assert report["primary_verdict"] in {BLOCKED_ECONOMIC, BLOCKED_PROVENANCE}
    assert expected_code in _codes(report)


def _mutate_position(root: Path, patch: dict, *, order_patch: dict | None = None) -> None:
    positions = json.loads((root / "positions.json").read_text())
    positions[0].update(patch)
    _write_json(root, "positions.json", positions)
    if order_patch:
        orders = json.loads((root / "orders.json").read_text())
        orders[0].update(order_patch)
        _write_json(root, "orders.json", orders)


def _duplicate_closed_position_key(root: Path) -> None:
    positions = json.loads((root / "positions.json").read_text())
    clone = dict(positions[0], position_id="POS-2", order_id="ORD-2")
    positions.append(clone)
    orders = json.loads((root / "orders.json").read_text())
    orders.append(dict(orders[0], order_id="ORD-2", position_id="POS-2"))
    _write_json(root, "positions.json", positions)
    _write_json(root, "orders.json", orders)


def test_corrupt_json_and_missing_mandatory_state_block(tmp_path: Path) -> None:
    _base_state(tmp_path)
    (tmp_path / "orders.json").write_text("{", encoding="utf-8")
    (tmp_path / "positions.json").unlink()
    report = _report(tmp_path)
    assert report["primary_verdict"] == BLOCKED_STORAGE
    assert {"CORRUPT_ORDERS_JSON", "MISSING_POSITIONS_JSON"}.issubset(_codes(report))


def test_source_file_change_during_snapshot_is_detected(tmp_path: Path) -> None:
    _base_state(tmp_path)

    def mutate() -> None:
        _write_json(tmp_path, "orders.json", [{"order_id": "LATE"}])

    snapshot = create_secure_snapshot(tmp_path, tmp_path.parent / "snapshot", after_copy_hook=mutate)
    assert snapshot["ok"] is False
    assert snapshot["status"] == "SOURCE_CHANGED_DURING_SNAPSHOT"


def test_repeated_reconciliation_is_deterministic_and_inputs_unchanged(tmp_path: Path) -> None:
    _closed_state(tmp_path)
    before = _hash_tree(tmp_path)
    first = _report(tmp_path)
    second = _report(tmp_path)
    assert first == second
    assert _hash_tree(tmp_path) == before


def test_shadow_sqlite_is_non_authoritative(tmp_path: Path) -> None:
    _base_state(tmp_path)
    conn = sqlite3.connect(tmp_path / DATABASE_NAME)
    conn.execute("CREATE TABLE schema_migrations(version INTEGER PRIMARY KEY)")
    conn.execute("INSERT INTO schema_migrations(version) VALUES(1)")
    conn.commit()
    conn.close()
    report = _report(tmp_path)
    assert report["primary_verdict"] == READY
    store = report["execution_store"]
    assert store["sqlite_authority"] == "SHADOW"
    assert store["canonical_sqlite"]["database_present"] is True
    assert store["canonical_sqlite"]["active"] is False


def test_incompatible_sqlite_schema_blocks_reuse(tmp_path: Path) -> None:
    _base_state(tmp_path)
    conn = sqlite3.connect(tmp_path / DATABASE_NAME)
    conn.execute("CREATE TABLE schema_migrations(version INTEGER PRIMARY KEY)")
    conn.execute("INSERT INTO schema_migrations(version) VALUES(999)")
    conn.commit()
    conn.close()
    report = _report(tmp_path)
    assert report["primary_verdict"] == BLOCKED_SCHEMA
    assert "SQLITE_SCHEMA_VERSION_INCOMPATIBLE" in _codes(report)


def test_active_canonical_sqlite_has_explicit_authority_contract(monkeypatch, tmp_path: Path) -> None:
    from app import storage

    monkeypatch.setattr(storage, "DATA", tmp_path)
    _base_state(tmp_path)
    snapshot = {
        "source_generation": "RECONCILIATION-ACTIVE-FIXTURE",
        "orders": [],
        "positions": [],
        "daily_state": {
            "date": "2026-07-10",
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
    store = CanonicalExecutionStore(tmp_path / DATABASE_NAME)
    source_report = reconcile_snapshot(snapshot)
    imported = store.import_snapshot(
        snapshot,
        {
            "manifest_id": "M1",
            "source_hashes": source_report["source_hashes"],
            "source_generation": snapshot["source_generation"],
            "source_file_hashes": {
                "fixture-snapshot.json": _fingerprint(snapshot)
            },
            "source_manifest_digest": snapshot["source_generation"],
            "schema_version": SCHEMA_VERSION,
            "canonical_generation": source_report["generation"],
        },
    )
    store.activate(imported["manifest_id"], reconcile_snapshot(snapshot)["source_hashes"])
    store.project_json_compatibility()

    report = _report(tmp_path)

    assert report["primary_verdict"] == READY_CANONICAL_ACTIVE
    assert report["ready"] is True
    assert "inactive_shadow_sqlite" not in report
    diagnostic = report["execution_store"]
    assert diagnostic["sqlite_authority"] == "CANONICAL"
    assert diagnostic["canonical_sqlite"]["state"] == "ACTIVE_CANONICAL_SQLITE"
    assert diagnostic["canonical_sqlite"]["legacy_writes_blocked"] is True
    assert diagnostic["canonical_sqlite"]["silent_json_fallback"] is False


def test_active_marker_missing_database_blocks_no_fallback(tmp_path: Path) -> None:
    _base_state(tmp_path)
    _write_json(tmp_path, ACTIVATION_MARKER_NAME, {"status": ACTIVE, "no_json_fallback": True})
    report = _report(tmp_path)
    assert report["primary_verdict"] == BLOCKED_SCHEMA
    assert "CANONICAL_ACTIVE_DATABASE_MISSING" in _codes(report)


def test_stale_session_and_monitor_residue_blocks_provenance(tmp_path: Path) -> None:
    _base_state(tmp_path)
    _write_json(tmp_path, "position_monitor_owner.json", {"status": "ACTIVE", "pid": 99999999, "owner_id": "old", "generation": 7})
    _write_json(tmp_path, "paper_session_state.json", {"status": "RUNNING", "session_id": "S1", "generation": 7})
    report = _report(tmp_path)
    assert report["primary_verdict"] == BLOCKED_PROVENANCE
    assert {"STALE_OR_ACTIVE_MONITOR_LEASE_RESIDUE", "STALE_ACTIVE_SESSION_RESIDUE"}.issubset(_codes(report))


def test_cli_rejects_apply_and_does_not_activate(tmp_path: Path) -> None:
    _base_state(tmp_path)
    result = subprocess.run(
        [sys.executable, str(CLI), "--state-root", str(tmp_path), "--apply"],
        cwd=ROOT,
        text=True,
        capture_output=True,
    )
    assert result.returncode != 0
    assert "unrecognized arguments: --apply" in result.stderr
    assert not (tmp_path / DATABASE_NAME).exists()


def test_cli_report_is_sanitized_and_no_network_calls(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _base_state(tmp_path)
    _write_json(tmp_path, "audit_log.json", [{"payload": {"token": "SECRET_TOKEN_SHOULD_NOT_APPEAR"}}])
    from scripts.reconcile_execution_state_readiness import main

    def deny_socket(*args, **kwargs):  # pragma: no cover - must never be called
        raise AssertionError("network attempted")

    monkeypatch.setattr(socket, "socket", deny_socket)
    from io import StringIO
    import contextlib

    stdout = StringIO()
    with contextlib.redirect_stdout(stdout):
        rc = main(["--state-root", str(tmp_path)])
    output = stdout.getvalue()
    # The fixture intentionally has no active canonical execution store, so it
    # still proves output sanitization/no-network while the new reconciliation
    # dependency contract correctly returns a blocked exit status.
    assert rc == 2
    assert "SECRET_TOKEN_SHOULD_NOT_APPEAR" not in output
    summary = json.loads(output)
    assert summary["canonical_activation_performed"] is False
    assert summary["migration_apply_performed"] is False
    assert "EXECUTION_DEPENDENCY_IDENTITY_UNAVAILABLE" in summary["issue_codes"]


def test_runtime_active_flag_blocks(tmp_path: Path) -> None:
    _base_state(tmp_path)
    report = reconcile_snapshot_root(tmp_path, runtime_process_active=True)
    assert report["primary_verdict"] == "BLOCKED_RUNTIME_OR_WRITER_ACTIVE"
    assert "RUNTIME_OR_WRITER_PROCESS_ACTIVE" in _codes(report)
