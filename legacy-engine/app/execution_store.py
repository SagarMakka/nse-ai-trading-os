"""Opt-in SQLite shadow store for paper execution state.

Phase 1 deliberately has no production reader.  JSON remains canonical and
callers must explicitly enable shadow writes with
``NSE_EXECUTION_STORE_SHADOW_ENABLED=true``.
"""
from __future__ import annotations

import json
import os
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterator

from app import storage


SCHEMA_VERSION = 1
SHADOW_ENV = "NSE_EXECUTION_STORE_SHADOW_ENABLED"
DATABASE_NAME = "execution_store_shadow.sqlite"
FaultInjector = Callable[[str], None]


def _enabled(value: Any) -> bool:
    return str(value or "").strip().lower() in {"1", "true", "yes", "on"}


def shadow_enabled() -> bool:
    """Shadow mode is disabled unless explicitly enabled."""
    return _enabled(os.getenv(SHADOW_ENV))


def _json(value: Any) -> str:
    return json.dumps(value if value is not None else {}, sort_keys=True, separators=(",", ":"), default=str)


def _row_json(value: Any) -> dict[str, Any]:
    try:
        parsed = json.loads(value or "{}")
        return parsed if isinstance(parsed, dict) else {}
    except (TypeError, ValueError):
        return {}


def _text(value: Any) -> str:
    return str(value or "").strip()


def _id(value: Any, prefix: str) -> str:
    return _text(value) or prefix


@dataclass(frozen=True)
class ShadowWriteResult:
    enabled: bool
    status: str
    transaction_id: str | None = None
    error: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "status": self.status,
            "transaction_id": self.transaction_id,
            "error": self.error,
        }


class ExecutionStore:
    """Bounded-connection SQLite store with append-only transition events."""

    def __init__(self, path: str | os.PathLike[str] | Path, *, timeout_seconds: float = 5.0) -> None:
        self.path = Path(path)
        self.timeout_seconds = max(0.1, float(timeout_seconds))

    @contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.path), timeout=self.timeout_seconds, isolation_level=None)
        try:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=FULL")
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute(f"PRAGMA busy_timeout={int(self.timeout_seconds * 1000)}")
            yield conn
        finally:
            conn.close()

    def initialize(self) -> int:
        with self.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                conn.execute("CREATE TABLE IF NOT EXISTS schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, checksum TEXT NOT NULL)")
                current = conn.execute("SELECT COALESCE(MAX(version), 0) AS version FROM schema_migrations").fetchone()["version"]
                if current > SCHEMA_VERSION:
                    raise RuntimeError("EXECUTION_STORE_SCHEMA_TOO_NEW")
                if current < 1:
                    self._apply_v1(conn)
                    conn.execute("INSERT INTO schema_migrations(version, checksum) VALUES (?, ?)", (1, "execution-store-v1"))
                conn.commit()
            except Exception:
                conn.rollback()
                raise
        return SCHEMA_VERSION

    @staticmethod
    def _apply_v1(conn: sqlite3.Connection) -> None:
        conn.executescript(
            """
            CREATE TABLE execution_sessions (
                session_id TEXT PRIMARY KEY,
                trading_date TEXT NOT NULL DEFAULT '',
                mode TEXT NOT NULL CHECK(mode = 'PAPER'),
                state TEXT NOT NULL DEFAULT 'SHADOW',
                generation INTEGER NOT NULL DEFAULT 0,
                metadata_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL DEFAULT '',
                updated_at TEXT NOT NULL DEFAULT ''
            );
            CREATE TABLE candidates (
                candidate_id TEXT PRIMARY KEY,
                session_id TEXT NOT NULL REFERENCES execution_sessions(session_id),
                status TEXT NOT NULL DEFAULT 'EXECUTED',
                payload_json TEXT NOT NULL DEFAULT '{}'
            );
            CREATE TABLE entry_intents (
                entry_intent_id TEXT PRIMARY KEY,
                candidate_id TEXT NOT NULL REFERENCES candidates(candidate_id),
                idempotency_key TEXT NOT NULL UNIQUE,
                status TEXT NOT NULL,
                transaction_id TEXT,
                payload_json TEXT NOT NULL DEFAULT '{}'
            );
            CREATE TABLE orders (
                order_id TEXT PRIMARY KEY,
                entry_intent_id TEXT NOT NULL UNIQUE REFERENCES entry_intents(entry_intent_id),
                candidate_id TEXT NOT NULL REFERENCES candidates(candidate_id),
                position_id TEXT NOT NULL UNIQUE,
                status TEXT NOT NULL,
                payload_json TEXT NOT NULL DEFAULT '{}'
            );
            CREATE TABLE positions (
                position_id TEXT PRIMARY KEY,
                order_id TEXT NOT NULL UNIQUE REFERENCES orders(order_id),
                candidate_id TEXT NOT NULL REFERENCES candidates(candidate_id),
                status TEXT NOT NULL,
                generation INTEGER NOT NULL DEFAULT 0,
                payload_json TEXT NOT NULL DEFAULT '{}'
            );
            CREATE TABLE transition_events (
                event_id TEXT PRIMARY KEY,
                aggregate_type TEXT NOT NULL,
                aggregate_id TEXT NOT NULL,
                sequence INTEGER NOT NULL,
                from_state TEXT,
                to_state TEXT NOT NULL,
                idempotency_key TEXT NOT NULL UNIQUE,
                payload_json TEXT NOT NULL DEFAULT '{}',
                UNIQUE(aggregate_type, aggregate_id, sequence)
            );
            CREATE TABLE exit_intents (
                exit_intent_id TEXT PRIMARY KEY,
                position_id TEXT NOT NULL REFERENCES positions(position_id),
                idempotency_key TEXT NOT NULL UNIQUE,
                status TEXT NOT NULL,
                reason TEXT NOT NULL DEFAULT '',
                payload_json TEXT NOT NULL DEFAULT '{}'
            );
            CREATE TABLE pnl_postings (
                posting_id TEXT PRIMARY KEY,
                position_id TEXT NOT NULL REFERENCES positions(position_id),
                exit_intent_id TEXT REFERENCES exit_intents(exit_intent_id),
                idempotency_key TEXT NOT NULL UNIQUE,
                posting_type TEXT NOT NULL,
                amount_minor INTEGER NOT NULL,
                payload_json TEXT NOT NULL DEFAULT '{}'
            );
            CREATE TABLE audit_events (
                audit_event_id TEXT PRIMARY KEY,
                idempotency_key TEXT NOT NULL UNIQUE,
                event_type TEXT NOT NULL,
                payload_json TEXT NOT NULL DEFAULT '{}'
            );
            CREATE TABLE store_metadata (
                key TEXT PRIMARY KEY,
                value_json TEXT NOT NULL
            );
            CREATE INDEX idx_positions_status ON positions(status);
            CREATE INDEX idx_exit_intents_position ON exit_intents(position_id, status);
            CREATE INDEX idx_transition_aggregate ON transition_events(aggregate_type, aggregate_id, sequence);
            """
        )

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        self.initialize()
        with self.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                yield conn
                conn.commit()
            except Exception:
                conn.rollback()
                raise

    @staticmethod
    def _fault(injector: FaultInjector | None, step: str) -> None:
        if injector is not None:
            injector(step)

    @staticmethod
    def _next_sequence(conn: sqlite3.Connection, aggregate_type: str, aggregate_id: str) -> int:
        row = conn.execute(
            "SELECT COALESCE(MAX(sequence), 0) + 1 AS next_sequence FROM transition_events WHERE aggregate_type=? AND aggregate_id=?",
            (aggregate_type, aggregate_id),
        ).fetchone()
        return int(row["next_sequence"])

    def record_entry(
        self,
        order: dict[str, Any],
        position: dict[str, Any],
        *,
        transaction_id: str | None = None,
        idempotency_key: str | None = None,
        fault_injector: FaultInjector | None = None,
    ) -> dict[str, Any]:
        candidate_id = _id(order.get("candidate_id") or position.get("candidate_id"), "LEGACY-CANDIDATE:" + _id(order.get("order_id"), "UNKNOWN"))
        order_id = _id(order.get("order_id"), "ORDER:UNKNOWN")
        position_id = _id(position.get("position_id") or position.get("order_id"), order_id)
        session_id = _id(order.get("session_id") or position.get("session_id"), "SHADOW-UNSCOPED")
        key = idempotency_key or f"ENTRY:{candidate_id}"
        intent_id = f"ENTRY-INTENT:{candidate_id}"
        with self._transaction() as conn:
            existing = conn.execute("SELECT entry_intent_id, transaction_id FROM entry_intents WHERE idempotency_key=?", (key,)).fetchone()
            if existing:
                return {"status": "IDEMPOTENT", "entry_intent_id": existing["entry_intent_id"], "transaction_id": existing["transaction_id"]}
            conn.execute("INSERT OR IGNORE INTO execution_sessions(session_id, trading_date, mode, created_at, updated_at) VALUES (?, ?, 'PAPER', ?, ?)", (session_id, _text(order.get("trading_date")), _text(order.get("created_at")), _text(order.get("created_at"))))
            conn.execute("INSERT INTO candidates(candidate_id, session_id, payload_json) VALUES (?, ?, ?)", (candidate_id, session_id, _json({"candidate_id": candidate_id, "symbol": order.get("symbol"), "strategy": order.get("strategy")})))
            self._fault(fault_injector, "candidate_insert")
            conn.execute("INSERT INTO entry_intents(entry_intent_id, candidate_id, idempotency_key, status, transaction_id, payload_json) VALUES (?, ?, ?, 'COMMITTED', ?, ?)", (intent_id, candidate_id, key, transaction_id, _json({"order_id": order_id})))
            self._fault(fault_injector, "entry_intent_insert")
            conn.execute("INSERT INTO orders(order_id, entry_intent_id, candidate_id, position_id, status, payload_json) VALUES (?, ?, ?, ?, ?, ?)", (order_id, intent_id, candidate_id, position_id, _text(order.get("status")) or "FILLED", _json(order)))
            self._fault(fault_injector, "order_insert")
            conn.execute("INSERT INTO positions(position_id, order_id, candidate_id, status, payload_json) VALUES (?, ?, ?, ?, ?)", (position_id, order_id, candidate_id, _text(position.get("status")) or "OPEN", _json(position)))
            self._fault(fault_injector, "position_insert")
            sequence = self._next_sequence(conn, "POSITION", position_id)
            conn.execute("INSERT INTO transition_events(event_id, aggregate_type, aggregate_id, sequence, from_state, to_state, idempotency_key, payload_json) VALUES (?, 'POSITION', ?, ?, NULL, ?, ?, ?)", (f"TRANSITION:{position_id}:{sequence}", position_id, sequence, _text(position.get("status")) or "OPEN", f"TRANSITION:POSITION:{position_id}:{sequence}", _json({"source": "json_shadow_entry"})))
            self._fault(fault_injector, "transition_insert")
            return {"status": "COMMITTED", "entry_intent_id": intent_id, "transaction_id": transaction_id}

    def record_exit_intent(
        self,
        position_id: str,
        reason: str,
        payload: dict[str, Any] | None = None,
        *,
        idempotency_key: str | None = None,
        fault_injector: FaultInjector | None = None,
    ) -> dict[str, Any]:
        key = idempotency_key or f"EXIT:{position_id}:{_text(reason).upper()}"
        exit_id = f"EXIT-INTENT:{key}"
        with self._transaction() as conn:
            existing = conn.execute("SELECT exit_intent_id FROM exit_intents WHERE idempotency_key=?", (key,)).fetchone()
            if existing:
                return {"status": "IDEMPOTENT", "exit_intent_id": existing["exit_intent_id"]}
            position = conn.execute("SELECT status, generation FROM positions WHERE position_id=?", (position_id,)).fetchone()
            if position is None:
                raise KeyError("POSITION_NOT_FOUND")
            if position["status"] != "OPEN":
                raise RuntimeError("POSITION_NOT_OPEN")
            conn.execute("INSERT INTO exit_intents(exit_intent_id, position_id, idempotency_key, status, reason, payload_json) VALUES (?, ?, ?, 'EXIT_PENDING', ?, ?)", (exit_id, position_id, key, reason, _json(payload)))
            self._fault(fault_injector, "exit_intent_insert")
            conn.execute("UPDATE positions SET status='EXIT_PENDING', generation=generation+1 WHERE position_id=? AND generation=?", (position_id, position["generation"]))
            self._fault(fault_injector, "position_exit_pending")
            sequence = self._next_sequence(conn, "POSITION", position_id)
            conn.execute("INSERT INTO transition_events(event_id, aggregate_type, aggregate_id, sequence, from_state, to_state, idempotency_key, payload_json) VALUES (?, 'POSITION', ?, ?, 'OPEN', 'EXIT_PENDING', ?, ?)", (f"TRANSITION:{position_id}:{sequence}", position_id, sequence, f"TRANSITION:POSITION:{position_id}:{sequence}", _json({"exit_intent_id": exit_id, "reason": reason})))
            self._fault(fault_injector, "exit_transition_insert")
            return {"status": "EXIT_PENDING", "exit_intent_id": exit_id}

    def replay_json_snapshot(self, snapshot: dict[str, Any], *, reset: bool = True) -> dict[str, Any]:
        """Deterministically replay fixture JSON; never reads repository data."""
        self.initialize()
        orders = snapshot.get("orders") if isinstance(snapshot.get("orders"), list) else []
        positions = snapshot.get("positions") if isinstance(snapshot.get("positions"), list) else []
        by_order = {str(row.get("order_id") or ""): row for row in positions if isinstance(row, dict)}
        if reset:
            with self._transaction() as conn:
                for table in ("pnl_postings", "exit_intents", "transition_events", "positions", "orders", "entry_intents", "candidates", "execution_sessions", "audit_events", "store_metadata"):
                    conn.execute(f"DELETE FROM {table}")
        replayed = 0
        for order in sorted((row for row in orders if isinstance(row, dict)), key=lambda row: str(row.get("order_id") or "")):
            position = by_order.get(str(order.get("order_id") or ""))
            if position is None:
                continue
            self.record_entry(order, position, transaction_id=_text(order.get("transaction_id")) or None)
            replayed += 1
        with self._transaction() as conn:
            conn.execute("INSERT OR REPLACE INTO store_metadata(key, value_json) VALUES ('daily_state', ?)", (_json(snapshot.get("daily_state") if isinstance(snapshot.get("daily_state"), dict) else {}),))
        return {"status": "REPLAYED", "entries": replayed, "schema_version": SCHEMA_VERSION}

    def projection(self) -> dict[str, Any]:
        self.initialize()
        with self.connection() as conn:
            orders = [_row_json(row["payload_json"]) for row in conn.execute("SELECT payload_json FROM orders ORDER BY order_id")]
            positions = [_row_json(row["payload_json"]) for row in conn.execute("SELECT payload_json FROM positions ORDER BY position_id")]
            row = conn.execute("SELECT value_json FROM store_metadata WHERE key='daily_state'").fetchone()
            return {"orders": orders, "positions": positions, "daily_state": _row_json(row["value_json"]) if row else {}}

    def projection_comparison_report(self, snapshot: dict[str, Any]) -> dict[str, Any]:
        actual = self.projection()
        expected = {
            "orders": sorted([row for row in snapshot.get("orders", []) if isinstance(row, dict)], key=lambda row: str(row.get("order_id") or "")),
            "positions": sorted([row for row in snapshot.get("positions", []) if isinstance(row, dict)], key=lambda row: str(row.get("position_id") or row.get("order_id") or "")),
            "daily_state": snapshot.get("daily_state") if isinstance(snapshot.get("daily_state"), dict) else {},
        }
        differences = [name for name in expected if expected[name] != actual[name]]
        return {"status": "MATCH" if not differences else "DIVERGED", "differences": differences, "expected": expected, "actual": actual}


def shadow_store_path() -> Path:
    return storage.get_state_root() / DATABASE_NAME


def shadow_record_entry(order: dict[str, Any], position: dict[str, Any], transaction_id: str | None = None) -> dict[str, Any]:
    """Best-effort post-commit mirror. It never changes canonical JSON outcome."""
    if not shadow_enabled():
        return ShadowWriteResult(False, "DISABLED").as_dict()
    try:
        path = shadow_store_path()
        storage.assert_state_write_allowed(path)
        result = ExecutionStore(path).record_entry(order, position, transaction_id=transaction_id)
        return ShadowWriteResult(True, result["status"], transaction_id=result.get("transaction_id")).as_dict()
    except Exception as exc:
        return ShadowWriteResult(True, "FAILED_NON_BLOCKING", transaction_id=transaction_id, error=type(exc).__name__).as_dict()
