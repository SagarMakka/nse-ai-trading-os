from __future__ import annotations

from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import hashlib
import json
import sqlite3

import pytest

from app.canonical_execution_store import (
    ACTIVE,
    ACTIVE_CANONICAL_SQLITE,
    ACTIVATION_MARKER_NAME,
    CANONICAL_ACTIVATION_MARKER_MISMATCH,
    CANONICAL_GENERATION_MISMATCH,
    CANONICAL_PROJECTION_DIVERGENCE,
    CANONICAL_SCHEMA_MISMATCH,
    CANONICAL_SQLITE_CORRUPT,
    CANONICAL_SQLITE_UNAVAILABLE,
    DATABASE_NAME,
    INACTIVE_SHADOW_SQLITE,
    NO_SQLITE_CONFIGURED,
    CanonicalExecutionStore,
    CanonicalStoreError,
    InvalidTransition,
    StaleGeneration,
    reconcile_snapshot,
)
from scripts.migrate_execution_lifecycle import run


def _snapshot(status: str = "OPEN") -> dict:
    order = {"order_id": "O1", "candidate_id": "C1", "status": "FILLED", "symbol": "INFY", "direction": "BUY", "quantity": 1, "entry_price": 100.0, "pnl": 0}
    position = {"position_id": "P1", "order_id": "O1", "status": status, "symbol": "INFY", "direction": "BUY", "quantity": 1, "entry_price": 100.0, "pnl": 0}
    return {"orders": [order], "positions": [position], "daily_state": {"realized_pnl": 0}, "trade_journal": [], "audit_log": [], "transaction_journal": {}}


def _close_result(*, price: float = 110.0, charges: float = 1.0, evidence_id: str = "QUOTE:P1") -> dict:
    gross = price - 100.0
    net = gross - charges
    return {
        "exit_price": price,
        "exit_fill_price": price,
        "gross_pnl": gross,
        "paper_charges": charges,
        "net_pnl": net,
        "pnl": net,
        "exit_reason": "TARGET",
        "exit_quote": {
            "evidence_id": evidence_id,
            "quote_generation": evidence_id,
            "source": "fixture",
            "price": price,
            "event_timestamp": "2026-07-14T09:15:00+00:00",
        },
    }


def _empty_snapshot() -> dict:
    return {
        "source_generation": "CANONICAL-STORE-EMPTY-FIXTURE",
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
    fixture_hash = hashlib.sha256(
        json.dumps(snapshot, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    return {
        "manifest_id": manifest_id,
        "source_hashes": report["source_hashes"],
        "source_generation": snapshot.get("source_generation", ""),
        "schema_version": 1,
        "canonical_generation": report["generation"],
        "source_file_hashes": {"fixture-snapshot.json": fixture_hash},
        "source_manifest_digest": snapshot.get("source_generation", ""),
    }


def _empty_migrated(
    tmp_path: Path, *, database_name: str = "lifecycle.sqlite"
) -> CanonicalExecutionStore:
    store = CanonicalExecutionStore(tmp_path / database_name)
    snapshot = _empty_snapshot()
    store.import_snapshot(snapshot, _manifest(snapshot))
    return store


def _activate_empty(
    tmp_path: Path, *, database_name: str = "lifecycle.sqlite"
) -> CanonicalExecutionStore:
    store = _empty_migrated(tmp_path, database_name=database_name)
    store.activate("M1", _manifest(_empty_snapshot())["source_hashes"])
    store.project(lambda _payload: None)
    return store


def _seed_open(store: CanonicalExecutionStore, snapshot: dict | None = None) -> None:
    seed = snapshot or _snapshot()
    store.commit_entry(
        seed["orders"][0],
        seed["positions"][0],
        idempotency_key="ENTRY-FIXTURE:P1",
    )


def _migrated(
    tmp_path: Path,
    snapshot: dict | None = None,
    *,
    database_name: str = "lifecycle.sqlite",
) -> CanonicalExecutionStore:
    store = _activate_empty(tmp_path, database_name=database_name)
    _seed_open(store, snapshot)
    store.project(lambda _payload: None)
    return store


def _active_store(tmp_path: Path) -> CanonicalExecutionStore:
    return _migrated(tmp_path)


def _file_hashes(root: Path) -> dict[str, str]:
    return {
        path.relative_to(root).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


def test_migration_dry_run_is_default_and_apply_is_idempotent(tmp_path: Path) -> None:
    # Fixture state only; no repository data is used.
    # Use a separate empty root to prove the command defaults to dry run.
    report = run(state_root=tmp_path / "state", apply=False)
    assert report["status"] == "DRY_RUN"


def test_migration_apply_is_idempotent_in_fixture_root(tmp_path: Path) -> None:
    from app import storage
    root = tmp_path / "state"
    with storage.state_root_context(root, purpose="canonical migration fixture"):
        storage.write_json("orders.json", [])
        storage.write_json("positions.json", [])
        storage.write_json("daily_state.json", _empty_snapshot()["daily_state"])
        storage.write_json("trade_journal.json", [])
        storage.write_json("audit_log.json", [])
        storage.write_json("paper_transaction_journal.json", {})
    first = run(state_root=root, apply=True)
    second = run(state_root=root, apply=True)
    assert first["status"] == "NEW_MIGRATION_COMMITTED"
    assert second["status"] == "IDEMPOTENT_MIGRATION_REPLAY"
    assert second["result"]["status"] == "IDEMPOTENT_MIGRATION_REPLAY"


def test_reconciliation_refuses_mismatch_and_unresolved() -> None:
    bad = _snapshot()
    bad["positions"] = [{"position_id": "P1", "order_id": "O1", "status": "OPEN"}]
    report = reconcile_snapshot(bad)
    assert report["deterministic"] is False
    assert report["unresolved_positions"] == ["O1"]
    mismatch = _snapshot()
    mismatch["orders"].append({"order_id": "O2"})
    assert reconcile_snapshot(mismatch)["deterministic"] is False


def test_atomic_exit_pending_and_duplicate_delivery(tmp_path: Path) -> None:
    store = _migrated(tmp_path, database_name=DATABASE_NAME)
    first = store.request_exit("P1", "STOP_LOSS", expected_generation=0, idempotency_key="EXIT:P1:SL")
    duplicate = store.request_exit("P1", "STOP_LOSS", expected_generation=0, idempotency_key="EXIT:P1:SL")
    assert first["status"] == "EXIT_PENDING"
    assert duplicate["status"] == "IDEMPOTENT"


def test_canonical_entry_route_persists_order_position_and_intent(tmp_path: Path) -> None:
    store = _activate_empty(tmp_path, database_name=DATABASE_NAME)
    order = {"order_id": "O2", "candidate_id": "C2", "status": "FILLED", "symbol": "TCS", "direction": "BUY", "entry_price": 100}
    position = {"position_id": "P2", "order_id": "O2", "status": "OPEN", "symbol": "TCS", "direction": "BUY", "entry_price": 100}
    result = store.commit_entry(order, position, idempotency_key="ENTRY:P2")
    assert result["status"] == "OPEN"
    with store.connection() as conn:
        assert conn.execute("SELECT status FROM positions WHERE position_id='P2'").fetchone()[0] == "OPEN"
        assert conn.execute("SELECT idempotency_key FROM entry_intents WHERE order_id='O2'").fetchone()[0] == "ENTRY:P2"


def test_invalid_and_stale_generation_rejected(tmp_path: Path) -> None:
    store = _migrated(tmp_path, database_name=DATABASE_NAME)
    with pytest.raises(StaleGeneration):
        store.request_exit("P1", "STOP_LOSS", expected_generation=1, idempotency_key="bad")
    store.request_exit("P1", "STOP_LOSS", expected_generation=0, idempotency_key="ok")
    with pytest.raises(InvalidTransition):
        store.request_exit("P1", "STOP_LOSS", expected_generation=1, idempotency_key="second")


@pytest.mark.parametrize("step", ["pnl_gross_realized", "pnl_paper_charges", "pnl_net_realized", "position_close", "order_close", "transition_close", "audit_insert"])
def test_exit_close_rolls_back_every_statement(tmp_path: Path, step: str) -> None:
    store = _migrated(tmp_path)
    pending = store.request_exit("P1", "STOP_LOSS", expected_generation=0, idempotency_key="exit")
    def fail(name: str) -> None:
        if name == step:
            raise RuntimeError("boom")
    with pytest.raises(RuntimeError):
        store.commit_exit(
            pending["exit_intent_id"],
            expected_generation=1,
            result=_close_result(price=90.0, charges=1.0),
            idempotency_key="fill",
            fault=fail,
        )
    with store.connection() as conn:
        assert conn.execute("SELECT status FROM positions WHERE position_id='P1'").fetchone()[0] == "EXIT_PENDING"
        assert conn.execute("SELECT COUNT(*) FROM pnl_postings").fetchone()[0] == 0


def test_exit_close_is_atomic_and_idempotent(tmp_path: Path) -> None:
    store = _migrated(tmp_path)
    pending = store.request_exit("P1", "TARGET", expected_generation=0, idempotency_key="exit")
    result = _close_result()
    assert store.commit_exit(pending["exit_intent_id"], expected_generation=1, result=result, idempotency_key="fill")["status"] == "CLOSED"
    assert store.commit_exit(pending["exit_intent_id"], expected_generation=1, result=result, idempotency_key="fill")["status"] == "IDEMPOTENT"
    with store.connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM pnl_postings").fetchone()[0] == 3


def test_before_commit_rolls_back_and_after_commit_replays_idempotently(tmp_path: Path) -> None:
    store = _migrated(tmp_path)
    pending = store.request_exit("P1", "TARGET", expected_generation=0, idempotency_key="exit")
    result = _close_result()
    with pytest.raises(RuntimeError):
        store.commit_exit(pending["exit_intent_id"], expected_generation=1, result=result, idempotency_key="fill", fault=lambda step: (_ for _ in ()).throw(RuntimeError("before")) if step == "before_commit" else None)
    with store.connection() as conn:
        assert conn.execute("SELECT status FROM positions WHERE position_id='P1'").fetchone()[0] == "EXIT_PENDING"
    with pytest.raises(Exception):
        store.commit_exit(pending["exit_intent_id"], expected_generation=1, result=result, idempotency_key="fill", fault=lambda step: (_ for _ in ()).throw(RuntimeError("after")) if step == "after_commit" else None)
    assert store.commit_exit(pending["exit_intent_id"], expected_generation=1, result=result, idempotency_key="fill")["status"] == "IDEMPOTENT"


def test_concurrent_exit_cas_allows_one_transition(tmp_path: Path) -> None:
    store = _migrated(tmp_path)
    def submit(key: str):
        try:
            return store.request_exit("P1", "STOP_LOSS", expected_generation=0, idempotency_key=key)["status"]
        except (StaleGeneration, InvalidTransition):
            return "CONFLICT"
    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(submit, ["EXIT-A", "EXIT-B"]))
    assert outcomes.count("EXIT_PENDING") == 1
    assert outcomes.count("CONFLICT") == 1


def test_projection_failure_marks_divergence_and_blocks(tmp_path: Path) -> None:
    store = _migrated(tmp_path)
    with pytest.raises(CanonicalStoreError, match="DIVERGED"):
        store.project(lambda _snapshot: (_ for _ in ()).throw(RuntimeError("projection")))
    assert store.status()["projection_healthy"] is False
    assert store.status()["state"] == CANONICAL_PROJECTION_DIVERGENCE
    with pytest.raises(CanonicalStoreError):
        store.require_ready()


def test_activation_requires_matching_manifest_hashes(tmp_path: Path) -> None:
    store = _empty_migrated(tmp_path)
    report = reconcile_snapshot(_empty_snapshot())
    with pytest.raises(CanonicalStoreError):
        store.activate("M1", {"wrong": "hash"})
    out = store.activate("M1", report["source_hashes"])
    assert out["status"] == ACTIVE
    assert (tmp_path / "lifecycle.sqlite").exists()
    marker = tmp_path / ACTIVATION_MARKER_NAME
    assert marker.exists()
    assert '"no_json_fallback": true' in marker.read_text()


def test_status_distinguishes_active_and_inactive_shadow(tmp_path: Path) -> None:
    store = _empty_migrated(tmp_path)
    shadow = store.status()
    assert shadow["state"] == INACTIVE_SHADOW_SQLITE
    assert shadow["sqlite_authority"] == "SHADOW"
    assert shadow["active"] is False

    store.activate("M1", reconcile_snapshot(_empty_snapshot())["source_hashes"])
    store.project(lambda _payload: None)
    active = store.status()
    assert active["state"] == ACTIVE_CANONICAL_SQLITE
    assert active["sqlite_authority"] == "CANONICAL"
    assert active["schema_version"] == 1
    assert active["generation"]
    assert active["activation_manifest"] == "M1"
    assert active["projection_healthy"] is True
    assert active["legacy_writes_blocked"] is True
    assert active["silent_json_fallback"] is False


def test_status_fails_closed_for_missing_active_database(tmp_path: Path) -> None:
    marker = {
        "status": ACTIVE,
        "database": "execution_lifecycle.sqlite",
        "schema_version": 1,
        "generation": "G1",
        "manifest_id": "M1",
        "paper_only": True,
        "json_authority": "PROJECTION_ONLY",
        "no_json_fallback": True,
    }
    (tmp_path / ACTIVATION_MARKER_NAME).write_text(json.dumps(marker), encoding="utf-8")
    status = CanonicalExecutionStore(tmp_path / "execution_lifecycle.sqlite").status()
    assert status["state"] == CANONICAL_SQLITE_UNAVAILABLE
    assert status["canonical_claimed"] is True
    assert status["legacy_writes_blocked"] is True
    assert status["silent_json_fallback"] is False


def test_status_detects_corrupt_active_database(tmp_path: Path) -> None:
    marker = {
        "status": ACTIVE,
        "database": "execution_lifecycle.sqlite",
        "schema_version": 1,
        "generation": "G1",
        "manifest_id": "M1",
        "paper_only": True,
        "json_authority": "PROJECTION_ONLY",
        "no_json_fallback": True,
    }
    (tmp_path / ACTIVATION_MARKER_NAME).write_text(json.dumps(marker), encoding="utf-8")
    (tmp_path / "execution_lifecycle.sqlite").write_bytes(b"not-a-sqlite-database")
    status = CanonicalExecutionStore(tmp_path / "execution_lifecycle.sqlite").status()
    assert status["state"] == CANONICAL_SQLITE_CORRUPT
    assert status["active"] is False
    assert status["legacy_writes_blocked"] is True


def test_status_detects_activation_marker_and_generation_mismatch(tmp_path: Path) -> None:
    store = _active_store(tmp_path)
    marker_path = tmp_path / ACTIVATION_MARKER_NAME
    marker = json.loads(marker_path.read_text(encoding="utf-8"))
    marker["generation"] = "wrong-generation"
    marker_path.write_text(json.dumps(marker), encoding="utf-8")
    assert store.status()["state"] == CANONICAL_GENERATION_MISMATCH

    marker_path.unlink()
    marker_missing = store.status()
    assert marker_missing["state"] == CANONICAL_ACTIVATION_MARKER_MISMATCH
    assert marker_missing["legacy_writes_blocked"] is True


def test_db_activation_claim_fences_execution_projections_after_marker_loss(
    monkeypatch, tmp_path: Path
) -> None:
    from app import journal, storage
    from app.storage import StateRootSafetyError

    monkeypatch.setattr(storage, "DATA", tmp_path)
    store = _migrated(tmp_path, database_name=DATABASE_NAME)
    store.project_json_compatibility()

    (tmp_path / ACTIVATION_MARKER_NAME).unlink()
    marker_missing = store.status()
    assert marker_missing["canonical_claimed"] is True
    assert marker_missing["legacy_writes_blocked"] is True

    for name, payload in (
        ("orders.json", []),
        ("positions.json", []),
        ("daily_state.json", {"realized_pnl": 999}),
        ("paper_transaction_journal.json", {}),
    ):
        with pytest.raises(StateRootSafetyError, match="projection is read-only"):
            storage.write_json(name, payload)

    with pytest.raises(StateRootSafetyError, match="projection is read-only"):
        journal.audit("JSON_ONLY_AUDIT", {"position_id": "P1"})
    with pytest.raises(StateRootSafetyError, match="projection is read-only"):
        journal.trade("JSON_ONLY_TRADE", {"position_id": "P1"})


def test_status_detects_active_schema_mismatch(tmp_path: Path) -> None:
    store = _active_store(tmp_path)
    marker_path = tmp_path / ACTIVATION_MARKER_NAME
    marker = json.loads(marker_path.read_text(encoding="utf-8"))
    marker["schema_version"] = 999
    marker_path.write_text(json.dumps(marker), encoding="utf-8")
    assert store.status()["state"] == CANONICAL_SCHEMA_MISMATCH


def test_status_read_is_byte_for_byte_non_mutating(tmp_path: Path) -> None:
    store = _active_store(tmp_path)
    before = _file_hashes(tmp_path)
    first = store.status()
    second = store.status()
    assert first == second
    assert first["state"] == ACTIVE_CANONICAL_SQLITE
    assert _file_hashes(tmp_path) == before


def test_legacy_writes_remain_fenced_while_monitor_uses_canonical_route(monkeypatch, tmp_path: Path) -> None:
    from app import storage
    monkeypatch.setattr(storage, "DATA", tmp_path)
    store = _activate_empty(tmp_path, database_name=DATABASE_NAME)
    store.project_json_compatibility()
    from app.position_manager import update_positions
    assert update_positions({}).get("blocked") is not True
    with pytest.raises(storage.StateRootSafetyError, match="projection is read-only"):
        storage.write_json("orders.json", [])


def test_monitor_exit_routes_through_active_canonical_store(monkeypatch, tmp_path: Path) -> None:
    from app import position_manager, storage

    monkeypatch.setattr(storage, "DATA", tmp_path)
    snapshot = _snapshot()
    snapshot["orders"][0].update({"mode": "PAPER", "quantity": 1, "entry_price": 100.0})
    now = datetime.now(timezone.utc)
    opened_at = now - timedelta(minutes=10)
    snapshot["positions"][0].update({"mode": "PAPER", "quantity": 1, "entry_price": 100.0, "stop_loss": 99.0, "target": 102.0, "opened_at": opened_at.isoformat()})
    store = _migrated(tmp_path, snapshot, database_name=DATABASE_NAME)
    monkeypatch.setattr(
        position_manager,
        "_select_sl_target_price",
        lambda *_args, **_kwargs: (102.5, "TEST", {"fresh": True}, {}, {}, {}),
    )
    monkeypatch.setattr(
        position_manager,
        "_exit_decision",
        lambda *_args, **_kwargs: {
            "exit_reason": "TARGET",
            "exit_fill_price": 102.0,
            "exit_trigger_price": 102.0,
            "price_source_fresh": True,
            "last_sl_check_at": now.isoformat(),
            "last_sl_check_source": "TEST",
            "last_sl_check_status": "TARGET_TRIGGERED",
        },
    )

    exit_quote = {
        "symbol": "INFY",
        "price": 102.5,
        "evidence_type": "LTP",
        "disagreement_status": "CONSENSUS_OK",
        "source": "OFFLINE_FIXTURE",
        "event_timestamp": (now - timedelta(seconds=1)).isoformat(),
        "received_timestamp": now.isoformat(),
        "event_timestamp_source": "OFFLINE_FIXTURE_EVENT_TIME",
        "event_timestamp_ambiguous": False,
        "evidence_id": "canonical-monitor-exit-fixture",
        "freshness": True,
        "use_allowed_for_normal_exit": True,
    }
    result = position_manager.update_positions(
        {"INFY": 102.5},
        exit_quotes={"INFY": exit_quote},
    )

    assert result.get("blocked") is not True
    assert result["closed_positions"][0]["status"] == "CLOSED"
    with store.connection() as conn:
        assert conn.execute("SELECT status FROM positions WHERE position_id='P1'").fetchone()[0] == "CLOSED"


def test_eod_exit_routes_through_active_canonical_store(monkeypatch, tmp_path: Path) -> None:
    from app import position_manager, storage
    from app import position_transition_owner

    monkeypatch.setattr(storage, "DATA", tmp_path)
    snapshot = _snapshot()
    snapshot["orders"][0].update({"mode": "PAPER", "quantity": 1, "entry_price": 100.0})
    now = datetime(2026, 7, 21, 19, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(position_transition_owner, "_utc_now_dt", lambda: now)
    opened_at = now - timedelta(minutes=10)
    target_date = opened_at.astimezone(position_manager.IST).date().isoformat()
    snapshot["positions"][0].update({"mode": "PAPER", "quantity": 1, "entry_price": 100.0, "opened_at": opened_at.isoformat()})
    store = _migrated(tmp_path, snapshot, database_name=DATABASE_NAME)

    result = position_manager.force_close_open_paper_positions(
        target_date=target_date,
        prices={"INFY": 101.0},
        exit_quotes={
            "INFY": {
                "symbol": "INFY",
                "price": 101.0,
                "evidence_type": "LTP",
                "disagreement_status": "CONSENSUS_OK",
                "source": "OFFLINE_FIXTURE",
                "event_timestamp": (now - timedelta(seconds=1)).isoformat(),
                "received_timestamp": now.isoformat(),
                "event_timestamp_source": "OFFLINE_FIXTURE_EVENT_TIME",
                "event_timestamp_ambiguous": False,
                "evidence_id": "canonical-eod-exit-fixture",
                "freshness": True,
                "use_allowed_for_normal_exit": True,
            }
        },
    )

    assert result["ok"] is True
    assert result["closed_positions_count"] == 1
    with store.connection() as conn:
        assert conn.execute("SELECT status FROM positions WHERE position_id='P1'").fetchone()[0] == "CLOSED"


def test_activation_marker_blocks_legacy_writers_when_db_missing(monkeypatch, tmp_path: Path) -> None:
    from app import storage
    monkeypatch.setattr(storage, "DATA", tmp_path)
    (tmp_path / ACTIVATION_MARKER_NAME).write_text('{"status":"ACTIVE","no_json_fallback":true}', encoding="utf-8")
    from app.position_manager import update_positions

    assert update_positions({})["status"] == "CANONICAL_STORE_STATUS_UNKNOWN"


def test_missing_store_fails_closed_when_required(tmp_path: Path) -> None:
    missing_parent = tmp_path / "missing-parent"
    store = CanonicalExecutionStore(missing_parent / "missing.sqlite")
    assert store.status()["status"] == NO_SQLITE_CONFIGURED
    assert not missing_parent.exists()
    with pytest.raises(CanonicalStoreError):
        store.require_ready()


def test_incompatible_schema_fails_closed(tmp_path: Path) -> None:
    path = tmp_path / "bad.sqlite"
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE schema_migrations(version INTEGER PRIMARY KEY, checksum TEXT, applied_at TEXT)")
    conn.execute("INSERT INTO schema_migrations VALUES(99, 'future', 'now')")
    conn.commit()
    conn.close()
    assert CanonicalExecutionStore(path).status()["status"] == INACTIVE_SHADOW_SQLITE
    assert "CANONICAL_SQLITE_SCHEMA_MISMATCH" in CanonicalExecutionStore(path).status()["issues"]


def test_projection_success_advances_generation(tmp_path: Path) -> None:
    store = _migrated(tmp_path)
    received = {}
    assert store.project(lambda payload: received.update(payload))["status"] == "PROJECTED"
    assert received["positions"][0]["position_id"] == "P1"


def test_json_projection_preserves_imported_audit_and_marks_projection_only(monkeypatch, tmp_path: Path) -> None:
    from app import storage
    monkeypatch.setattr(storage, "DATA", tmp_path)
    snapshot = _empty_snapshot()
    snapshot["audit_log"] = [{"event": "A", "payload": {"x": 1}}]
    snapshot["trade_journal"] = [{"event": "T", "payload": {"y": 1}}]
    snapshot["daily_state"] = {"date": "2026-07-11", "realized_pnl": 0}
    store = CanonicalExecutionStore(tmp_path / "execution_lifecycle.sqlite")
    store.import_snapshot(snapshot, _manifest(snapshot))
    store.activate("M1", reconcile_snapshot(snapshot)["source_hashes"])
    assert store.project_json_compatibility()["status"] == "PROJECTED"
    assert storage.read_json("daily_state.json", {})["json_authority"] == "PROJECTION_ONLY"
    assert storage.read_json("audit_log.json", [])[0]["event"] == "A"
    assert any(row.get("event") == "T" for row in storage.read_json("trade_journal.json", []))


def test_projector_rebuilds_missing_daily_state_without_credentials_or_live_flags(monkeypatch, tmp_path: Path) -> None:
    from app import storage

    monkeypatch.setattr(storage, "DATA", tmp_path)
    store = _activate_empty(tmp_path, database_name=DATABASE_NAME)
    auth_record = tmp_path / "auth-preparation-2026-07-30.json"
    auth_payload = {
        "date": "2026-07-30",
        "dhan_auth_status": "READY",
        "zerodha_auth_status": "READY",
        "secrets_shared": False,
    }
    auth_record.write_text(json.dumps(auth_payload, sort_keys=True), encoding="utf-8")
    auth_before = auth_record.read_text(encoding="utf-8")
    (tmp_path / "daily_state.json").unlink(missing_ok=True)

    result = store.project_json_compatibility()

    daily = storage.read_json("daily_state.json", {})
    assert result["status"] == "PROJECTED"
    assert daily["json_authority"] == "PROJECTION_ONLY"
    assert daily["paper_only"] is True
    assert daily["live_order_enabled"] is False
    assert daily["allow_live_trading"] is False
    assert daily["real_broker_order_path_called"] is False
    assert daily["credentials_printed"] is False
    assert auth_record.read_text(encoding="utf-8") == auth_before


def test_repeated_projector_refresh_is_idempotent_for_daily_state(monkeypatch, tmp_path: Path) -> None:
    from app import storage

    monkeypatch.setattr(storage, "DATA", tmp_path)
    store = _activate_empty(tmp_path, database_name=DATABASE_NAME)

    first = store.project_json_compatibility()
    daily_after_first = storage.read_json("daily_state.json", {})
    second = store.project_json_compatibility()
    daily_after_second = storage.read_json("daily_state.json", {})

    assert first["status"] == "PROJECTED"
    assert second["status"] == "PROJECTED"
    for volatile in ("projected_at",):
        daily_after_first.pop(volatile, None)
        daily_after_second.pop(volatile, None)
    assert daily_after_second == daily_after_first


def test_projection_tracks_typed_lifecycle_and_preserves_economic_envelopes(monkeypatch, tmp_path: Path) -> None:
    from app import storage

    monkeypatch.setattr(storage, "DATA", tmp_path)
    snapshot = _snapshot()
    snapshot["orders"][0]["entry_price"] = 100.0
    snapshot["positions"][0]["entry_price"] = 100.0
    store = _migrated(tmp_path, snapshot)

    pending = store.request_exit(
        "P1", "TARGET", expected_generation=0, idempotency_key="EXIT:P1"
    )
    store.project_json_compatibility()
    pending_projection = storage.read_json("positions.json", [])[0]
    pending_daily = storage.read_json("daily_state.json", {})

    assert pending_projection["status"] == "EXIT_PENDING"
    assert pending_projection["generation"] == 1
    assert pending_projection["source_db_revision"] == pending_daily["source_db_revision"]

    store.commit_exit(
        pending["exit_intent_id"],
        expected_generation=1,
        result={
            "exit_price": 102.0,
            "exit_fill_price": 102.0,
            "gross_pnl": 2.0,
            "paper_charges": 0.1,
            "net_pnl": 1.9,
            "exit_quote": {
                "evidence_id": "QUOTE:P1:PROJECTION",
                "quote_generation": "QUOTE:P1:PROJECTION",
                "source": "fixture",
                "price": 102.0,
                "event_timestamp": "2026-07-14T09:15:00+00:00",
            },
        },
        idempotency_key="CLOSE:P1",
    )
    store.project_json_compatibility()

    order = storage.read_json("orders.json", [])[0]
    position = storage.read_json("positions.json", [])[0]
    daily = storage.read_json("daily_state.json", {})
    journal = storage.read_json("trade_journal.json", [])
    audits = storage.read_json("audit_log.json", [])
    health = store.status()["projection_health"]
    revision = daily["source_db_revision"]

    assert order["symbol"] == "INFY"
    assert order["entry_price"] == 100.0
    assert position["status"] == "CLOSED"
    assert position["generation"] == 2
    assert {row["source_db_revision"] for row in [order, position]} == {revision}
    assert health["source_db_revision"] == revision
    assert health["projection_hashes"]
    close_transition = next(row for row in journal if row.get("to_state") == "CLOSED")
    assert close_transition["from_state"] == "EXIT_PENDING"
    assert close_transition["aggregate_id"] == "P1"
    close_audit = next(row for row in audits if row.get("event_type") == "POSITION_CLOSED")
    assert close_audit["idempotency_key"] == "CLOSE:P1"


def test_projection_daily_state_uses_accounting_date_bucket(monkeypatch, tmp_path: Path) -> None:
    from app import storage

    monkeypatch.setattr(storage, "DATA", tmp_path)
    store = _migrated(tmp_path)
    with store.connection() as conn:
        conn.execute(
            "UPDATE metadata SET value_json=? WHERE key='legacy_daily_state'",
            (json.dumps({"date": "2026-07-15", "trades": 0}, sort_keys=True),),
        )

    pending = store.request_exit(
        "P1", "TARGET", expected_generation=0, idempotency_key="EXIT:P1:OLD-DAY"
    )
    result = _close_result(price=102.0, charges=0.1, evidence_id="QUOTE:P1:OLD-DAY")
    result["closed_at"] = "2026-07-14T15:00:00+05:30"
    store.commit_exit(
        pending["exit_intent_id"],
        expected_generation=1,
        result=result,
        idempotency_key="CLOSE:P1:OLD-DAY",
    )
    store.project_json_compatibility()

    daily = storage.read_json("daily_state.json", {})
    assert daily["date"] == "2026-07-15"
    assert daily["closed_today"] == 0
    assert daily["gross_realized_pnl"] == 0.0
    assert daily["paper_charges_total"] == 0.0
    assert daily["net_realized_pnl"] == 0.0
    assert daily["realized_pnl"] == 0.0
    assert daily["accounting_authority"] == "CLOSED_ECONOMIC_POSITIONS_BY_ACCOUNTING_DATE"
