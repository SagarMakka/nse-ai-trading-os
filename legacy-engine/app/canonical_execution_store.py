"""Canonical transactional PAPER lifecycle store.

The activation marker and database metadata jointly establish authority.  Once
either side claims canonical activation, inspection and mutation paths fail
closed; JSON never becomes an operational fallback.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import tempfile
from contextlib import contextmanager
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Callable, Iterator

from app import storage
from app.daily_accounting import (
    authoritative_daily_state_from_positions,
    summarize_positions_for_day,
    today_ist,
)

DATABASE_NAME = "execution_lifecycle.sqlite"
ACTIVATION_MARKER_NAME = "execution_lifecycle_activation.json"
SCHEMA_VERSION = 1
INITIAL_CANONICAL_REVISION = 1
ACTIVE = "ACTIVE"
MIGRATED = "MIGRATED"
PROJECTION_DIVERGED = "DIVERGED"
PENDING_MIGRATION_PROJECTION = "PENDING_MIGRATION_PROJECTION"

STORE_STATUS_CONTRACT_VERSION = "canonical-execution-store-status.v1"
NO_SQLITE_CONFIGURED = "NO_SQLITE_CONFIGURED"
INACTIVE_SHADOW_SQLITE = "INACTIVE_SHADOW_SQLITE"
ACTIVE_CANONICAL_SQLITE = "ACTIVE_CANONICAL_SQLITE"
CANONICAL_SQLITE_UNAVAILABLE = "CANONICAL_SQLITE_UNAVAILABLE"
CANONICAL_SQLITE_CORRUPT = "CANONICAL_SQLITE_CORRUPT"
CANONICAL_SCHEMA_MISMATCH = "CANONICAL_SCHEMA_MISMATCH"
CANONICAL_GENERATION_MISMATCH = "CANONICAL_GENERATION_MISMATCH"
CANONICAL_ACTIVATION_MARKER_MISMATCH = "CANONICAL_ACTIVATION_MARKER_MISMATCH"
CANONICAL_MIGRATION_MANIFEST_MISMATCH = "CANONICAL_MIGRATION_MANIFEST_MISMATCH"
CANONICAL_PROJECTION_DIVERGENCE = "CANONICAL_PROJECTION_DIVERGENCE"
CANONICAL_OPERATION_IDENTITY_CONFLICT = "CANONICAL_OPERATION_IDENTITY_CONFLICT"

OPERATION_IDENTITY_CONTRACT_VERSION = "canonical-operation-identity.v1"
OPERATION_IDENTITY_PREFIX = "operation_identity:"
OPERATION_CONFLICT_AUDIT_PREFIX = "operation_conflict_audit:"
ENTRY_COMMIT = "ENTRY_COMMIT"
EXIT_INTENT = "EXIT_INTENT"
EXIT_FILL = "EXIT_FILL"
NEW_COMMIT = "NEW_COMMIT"
IDEMPOTENT_REPLAY = "IDEMPOTENT_REPLAY"
IDEMPOTENCY_CONFLICT = "IDEMPOTENCY_CONFLICT"
GENERATION_CONFLICT = "GENERATION_CONFLICT"
INVALID_TRANSITION_RESULT = "INVALID_TRANSITION"

MIGRATION_MANIFEST_CONTRACT_VERSION = "canonical-migration-manifest.v2"
MIGRATION_CONFLICT_AUDIT_CONTRACT_VERSION = "canonical-migration-conflict.v1"
MIGRATION_CONFLICT_AUDIT_PREFIX = "migration_conflict_audit:"
NEW_MIGRATION_COMMITTED = "NEW_MIGRATION_COMMITTED"
IDEMPOTENT_MIGRATION_REPLAY = "IDEMPOTENT_MIGRATION_REPLAY"
ACTIVE_AUTHORITY_REIMPORT_BLOCKED = "ACTIVE_AUTHORITY_REIMPORT_BLOCKED"
SOURCE_HASH_CONFLICT = "SOURCE_HASH_CONFLICT"
MIGRATION_MANIFEST_CONFLICT = "MIGRATION_MANIFEST_CONFLICT"
ECONOMIC_HISTORY_MISMATCH = "ECONOMIC_HISTORY_MISMATCH"
ORPHAN_ORDER = "ORPHAN_ORDER"
ORPHAN_POSITION = "ORPHAN_POSITION"
PNL_ACCOUNTING_MISMATCH = "PNL_ACCOUNTING_MISMATCH"
INVALID_SCHEMA = "INVALID_SCHEMA"
DUPLICATE_ORDER_ID = "DUPLICATE_ORDER_ID"
DUPLICATE_POSITION_ID = "DUPLICATE_POSITION_ID"

_MIGRATION_SNAPSHOT_FIELDS: tuple[str, ...] = (
    "source_generation",
    "orders",
    "positions",
    "daily_state",
    "exit_intents",
    "pnl_postings",
    "transition_events",
    "execution_audit_events",
    "exit_commit_journal",
    "trade_journal",
    "audit_log",
    "transaction_journal",
)

_MIGRATION_CANONICAL_TABLES: tuple[str, ...] = (
    "orders",
    "positions",
    "entry_intents",
    "exit_intents",
    "pnl_postings",
    "transition_events",
    "execution_audit_events",
)


def _json(value: Any) -> str:
    return json.dumps(value if value is not None else {}, sort_keys=True, separators=(",", ":"), default=str)


def _dict(value: str | None) -> dict[str, Any]:
    try:
        parsed = json.loads(value or "{}")
        return parsed if isinstance(parsed, dict) else {}
    except (TypeError, ValueError):
        return {}


def _persisted_json_value(value: Any) -> Any:
    """Return the exact JSON-native value SQLite evidence will retain."""

    return json.loads(_json(value))


def _text(value: Any) -> str:
    return str(value or "").strip()


def _money_minor(value: Any) -> int:
    return int(round(float(value or 0) * 100))


def _money_minor_required(value: Any) -> int | None:
    if value is None or value == "":
        return None
    try:
        return _money_minor(value)
    except (TypeError, ValueError, OverflowError):
        return None


def _historical_gross_pnl_minor(payload: dict[str, Any]) -> int | None:
    """Return model-independent gross P&L from immutable fill economics.

    This deliberately excludes fees and charges: historical accounting must
    preserve the posted charge evidence instead of applying today's model.
    """

    side = _text(payload.get("direction") or payload.get("side")).upper()
    if side not in {"BUY", "LONG", "SELL", "SHORT"}:
        return None
    try:
        quantity = Decimal(str(payload.get("quantity")))
        entry_price = Decimal(str(payload.get("entry_price")))
        raw_exit_price = payload.get("exit_fill_price")
        if raw_exit_price is None or raw_exit_price == "":
            raw_exit_price = payload.get("exit_price")
        exit_price = Decimal(str(raw_exit_price))
    except (InvalidOperation, TypeError, ValueError):
        return None
    if (
        not quantity.is_finite()
        or not entry_price.is_finite()
        or not exit_price.is_finite()
        or quantity <= 0
        or entry_price <= 0
        or exit_price <= 0
    ):
        return None
    price_delta = (
        exit_price - entry_price
        if side in {"BUY", "LONG"}
        else entry_price - exit_price
    )
    try:
        return _money_minor(price_delta * quantity)
    except (OverflowError, ValueError):
        return None


def _canonical_value(value: Any) -> Any:
    """Normalize identity inputs without retaining their raw economic payload."""

    if value is None or isinstance(value, (bool, str)):
        return value
    if isinstance(value, (int, float, Decimal)):
        try:
            number = Decimal(str(value))
            if not number.is_finite():
                return {"number": str(value)}
            rendered = format(number.normalize(), "f")
            return {"number": "0" if rendered == "-0" else rendered}
        except (InvalidOperation, TypeError, ValueError, OverflowError):
            return {"number": str(value)}
    if isinstance(value, dict):
        return {
            str(key): _canonical_value(item)
            for key, item in sorted(value.items(), key=lambda row: str(row[0]))
        }
    if isinstance(value, (list, tuple)):
        return [_canonical_value(item) for item in value]
    if isinstance(value, (set, frozenset)):
        normalized = [_canonical_value(item) for item in value]
        return sorted(normalized, key=lambda item: json.dumps(item, sort_keys=True, default=str))
    return str(value)


def _fingerprint(value: Any) -> str:
    encoded = json.dumps(
        _canonical_value(value),
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    ).encode()
    return hashlib.sha256(encoded).hexdigest()


def _normalized_number(value: Any) -> str:
    if value is None or value == "":
        return ""
    normalized = _canonical_value(value)
    if isinstance(normalized, dict) and set(normalized) == {"number"}:
        return str(normalized["number"])
    return _text(value)


def _evidence_identity(value: Any) -> dict[str, Any]:
    identifiers: set[str] = set()
    evidence_payloads: list[Any] = []

    def walk(item: Any, parent: str = "") -> None:
        if isinstance(item, dict):
            for key, child in item.items():
                name = str(key).strip().lower()
                if (
                    name in {"evidence_id", "quote_generation", "quote_id"}
                    and child is not None
                    and child != ""
                ):
                    identifiers.add(str(child))
                if name in {
                    "accepted_exit_quote",
                    "accepted_exit_evidence",
                    "entry_boundary_evidence",
                    "exit_quote",
                    "quote_evidence",
                }:
                    evidence_payloads.append(child)
                walk(child, name)
        elif isinstance(item, (list, tuple)):
            for child in item:
                walk(child, parent)

    walk(value)
    return {
        "identifiers": sorted(identifiers),
        "fingerprint": _fingerprint(evidence_payloads) if evidence_payloads else None,
    }


def _operation_identity(
    operation_type: str,
    idempotency_key: str,
    *,
    order_id: Any = None,
    position_id: Any = None,
    exit_intent_id: Any = None,
    symbol: Any = None,
    side: Any = None,
    quantity: Any = None,
    generation: int | None = None,
    economic_payload: Any = None,
) -> dict[str, Any]:
    key = _text(idempotency_key)
    if not key:
        raise CanonicalStoreError("CANONICAL_IDEMPOTENCY_KEY_REQUIRED")
    evidence = _evidence_identity(economic_payload)
    identity: dict[str, Any] = {
        "contract_version": OPERATION_IDENTITY_CONTRACT_VERSION,
        "operation_type": _text(operation_type).upper(),
        "idempotency_key": key,
        "order_id": _text(order_id),
        "position_id": _text(position_id),
        "exit_intent_id": _text(exit_intent_id),
        "symbol": _text(symbol).upper(),
        "side": _text(side).upper(),
        "quantity": _normalized_number(quantity),
        "generation": int(generation) if generation is not None else None,
        "economic_payload_fingerprint": _fingerprint(economic_payload),
        "evidence_identity": evidence["identifiers"],
        "evidence_fingerprint": evidence["fingerprint"],
    }
    identity["identity_fingerprint"] = _fingerprint(identity)
    return identity


def _exit_quote_payload(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        return {}
    quote = value.get("exit_quote")
    if isinstance(quote, dict):
        return quote
    quote = value.get("accepted_exit_quote")
    if isinstance(quote, dict):
        return quote
    evidence = value.get("accepted_exit_evidence")
    if isinstance(evidence, dict):
        quote = evidence.get("accepted_exit_quote") or evidence.get("exit_quote")
        if isinstance(quote, dict):
            return quote
    return {}


def _quote_price_minor(quote: dict[str, Any]) -> int | None:
    for field in ("price", "last_price", "ltp", "exit_price", "exit_fill_price"):
        value = quote.get(field)
        if value not in {None, ""}:
            return _money_minor_required(value)
    return None


def _validate_exit_fill_result(
    *,
    result: dict[str, Any],
    position_payload: dict[str, Any],
) -> tuple[int, int, int]:
    if not result:
        raise InvalidTransition("CANONICAL_EXIT_FILL_INCOMPLETE_RESULT")

    exit_price = result.get("exit_fill_price")
    if exit_price in {None, ""}:
        exit_price = result.get("exit_price")
    if exit_price in {None, ""}:
        raise InvalidTransition("CANONICAL_EXIT_FILL_MISSING_PRICE")

    quote = _exit_quote_payload(result)
    evidence_identity = _evidence_identity(result)
    if (
        not quote
        or not (quote.get("evidence_id") or quote.get("quote_generation") or evidence_identity.get("identifiers"))
    ):
        raise InvalidTransition("CANONICAL_EXIT_FILL_MISSING_EVIDENCE")
    quote_price = _quote_price_minor(quote)
    exit_price_minor = _money_minor_required(exit_price)
    if quote_price is None or exit_price_minor is None or quote_price != exit_price_minor:
        raise InvalidTransition("CANONICAL_EXIT_FILL_EVIDENCE_MISMATCH")

    economic_payload = {
        **position_payload,
        **result,
        "exit_fill_price": exit_price,
    }
    expected_gross = _historical_gross_pnl_minor(economic_payload)
    gross = _money_minor_required(result.get("gross_pnl", result.get("pnl")))
    charges = _money_minor_required(result.get("paper_charges"))
    net = _money_minor_required(result.get("net_pnl", result.get("pnl")))
    if expected_gross is None or None in {gross, charges, net}:
        raise InvalidTransition("CANONICAL_EXIT_FILL_PNL_MISSING")
    if gross != expected_gross or gross - charges != net:
        raise InvalidTransition("CANONICAL_EXIT_FILL_PNL_MISMATCH")
    return gross, charges, net


def _identity_without_generation(identity: dict[str, Any]) -> dict[str, Any]:
    comparable = dict(identity)
    comparable.pop("generation", None)
    comparable.pop("identity_fingerprint", None)
    return comparable


def _entry_economic_payload(
    order: dict[str, Any], position: dict[str, Any]
) -> dict[str, Any]:
    position_payload = dict(position)
    position_payload.pop("generation", None)
    return {"order": order, "position": position_payload}


def database_path(root: Path | None = None) -> Path:
    return (root or storage.get_state_root()) / DATABASE_NAME


def activation_marker_path(root: Path | None = None) -> Path:
    return (root or storage.get_state_root()) / ACTIVATION_MARKER_NAME


def execution_dependency_identity(root: Path | None = None) -> dict[str, Any] | None:
    """Return a bounded identity for the active canonical economic state.

    ``canonical_revision`` advances in the same SQLite transaction as every
    canonical entry/exit mutation. This reader does not initialize or modify
    the store and deliberately fails closed when canonical authority is absent
    or inconsistent.
    """
    state_root = Path(root) if root is not None else storage.get_state_root()
    marker_path = activation_marker_path(state_root)
    try:
        if not marker_path.is_file() or marker_path.stat().st_size > 64 * 1024:
            return None
        with marker_path.open("rb") as marker_file:
            marker_payload = marker_file.read(64 * 1024 + 1)
        if len(marker_payload) > 64 * 1024:
            return None
        marker = json.loads(marker_payload)
    except (OSError, ValueError, TypeError):
        return None
    if not isinstance(marker, dict):
        return None
    if marker.get("status") != ACTIVE:
        return None
    database = database_path(state_root)
    if not database.is_file():
        return None
    try:
        uri = read_only_database_uri(database)
        conn = sqlite3.connect(uri, uri=True, timeout=0.15, isolation_level=None)
        try:
            conn.execute("PRAGMA query_only=ON")
            conn.execute("PRAGMA busy_timeout=150")
            rows = conn.execute(
                "SELECT key,value_json FROM metadata WHERE key IN ('activation','canonical_revision')"
            ).fetchall()
        finally:
            conn.close()
        values = {str(key): json.loads(value) for key, value in rows}
        activation = values.get("activation")
        revision = values.get("canonical_revision")
        if not isinstance(activation, dict) or not isinstance(revision, dict):
            return None
        generation = activation.get("generation")
        manifest_id = activation.get("manifest_id")
        revision_value = revision.get("value")
        if (
            activation.get("status") != ACTIVE
            or generation != marker.get("generation")
            or manifest_id != marker.get("manifest_id")
            or type(revision_value) is not int
            or revision_value < 1
        ):
            return None
        return {
            "authority": "CANONICAL_SQLITE",
            "generation": generation,
            "manifest_id": manifest_id,
            "revision": revision_value,
        }
    except (OSError, sqlite3.Error, ValueError, TypeError):
        return None


def read_only_database_uri(path: str | Path) -> str:
    """Build a source-side-effect-free SQLite URI.

    A non-empty WAL must be read with the normal read-only WAL path and needs
    its existing SHM companion.  A checkpointed database can be opened as
    immutable, which prevents SQLite from creating empty sidecar files.
    """

    database = Path(path).resolve()
    wal = database.with_name(f"{database.name}-wal")
    shm = database.with_name(f"{database.name}-shm")
    wal_has_pages = wal.is_file() and wal.stat().st_size > 0
    if wal_has_pages and not shm.is_file():
        raise OSError("CANONICAL_WAL_SHM_REQUIRED_FOR_READ_ONLY_INSPECTION")
    suffix = "?mode=ro" if wal_has_pages else "?mode=ro&immutable=1"
    return f"{database.as_uri()}{suffix}"


def _sqlite_source_manifest(path: Path) -> list[tuple[str, str, int]]:
    rows: list[tuple[str, str, int]] = []
    for candidate in (
        path,
        path.with_name(f"{path.name}-wal"),
        path.with_name(f"{path.name}-shm"),
    ):
        if not candidate.is_file():
            continue
        data = candidate.read_bytes()
        rows.append((candidate.name, hashlib.sha256(data).hexdigest(), len(data)))
    return rows


@contextmanager
def stable_sqlite_read_snapshot(path: str | Path) -> Iterator[Path]:
    """Yield a stable external copy suitable for side-effect-free inspection."""

    source = Path(path).resolve()
    temp_root: Path | None = None
    last_error: OSError | None = None
    try:
        for _attempt in range(3):
            if temp_root is not None:
                shutil.rmtree(temp_root, ignore_errors=True)
            temp_root = Path(tempfile.mkdtemp(prefix="nse-canonical-read-snapshot-"))
            os.chmod(temp_root, 0o700)
            before = _sqlite_source_manifest(source)
            try:
                for name, _digest, _size in before:
                    candidate = source.with_name(name)
                    if not candidate.is_file():
                        raise OSError("CANONICAL_SQLITE_SIDECAR_CHANGED_DURING_READ_SNAPSHOT")
                    destination = temp_root / name
                    shutil.copy2(candidate, destination)
                    os.chmod(destination, 0o600)
            except OSError as exc:
                last_error = OSError(
                    "CANONICAL_SQLITE_SIDECAR_CHANGED_DURING_READ_SNAPSHOT"
                )
                last_error.__cause__ = exc
                continue
            after = _sqlite_source_manifest(source)
            if before != after:
                last_error = OSError("CANONICAL_SQLITE_CHANGED_DURING_READ_SNAPSHOT")
                continue
            snapshot = temp_root / source.name
            if not snapshot.is_file():
                raise OSError("CANONICAL_SQLITE_SNAPSHOT_MISSING")
            yield snapshot
            return
        raise last_error or OSError("CANONICAL_SQLITE_CHANGED_DURING_READ_SNAPSHOT")
    finally:
        if temp_root is not None:
            shutil.rmtree(temp_root, ignore_errors=True)


def _read_activation_marker(root: Path | None = None) -> dict[str, Any]:
    path = activation_marker_path(root)
    if not path.exists():
        return {}
    try:
        parsed = json.loads(path.read_text(encoding="utf-8"))
        return parsed if isinstance(parsed, dict) else {}
    except Exception:
        return {"status": "CORRUPT_MARKER"}


def _write_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_text(json.dumps(payload, indent=2, sort_keys=True, default=str), encoding="utf-8")
    tmp.replace(path)


def canonical_activation_required(root: Path | None = None) -> bool:
    marker = _read_activation_marker(root)
    return marker.get("status") == ACTIVE


def legacy_execution_writes_blocked() -> bool:
    """True after canonical activation, including fail-closed DB loss/corruption."""
    root = storage.get_state_root()
    state = CanonicalExecutionStore(database_path(root)).status()
    return bool(state.get("canonical_claimed") or canonical_activation_required(root))


def canonical_store_for_mutation() -> CanonicalExecutionStore | None:
    """Return the ready canonical authority, or fail closed if it is claimed."""
    store = CanonicalExecutionStore(database_path())
    state = store.status()
    if state.get("active") and state.get("ready"):
        return store
    if state.get("canonical_claimed") or canonical_activation_required():
        raise CanonicalStoreError(str(state.get("status") or "CANONICAL_STORE_NOT_READY"))
    return None


def canonical_operational_snapshot() -> dict[str, Any] | None:
    """Read active economic state without depending on JSON projections.

    Operational protection may read a healthy canonical database while its
    compatibility projection is pending or divergent.  Once canonical
    authority is claimed, an unavailable database remains fail-closed.
    """
    store = CanonicalExecutionStore(database_path())
    state = store.status(run_integrity_check=False)
    if not state.get("canonical_claimed") and not canonical_activation_required():
        return None
    if state.get("status") not in {
        ACTIVE_CANONICAL_SQLITE,
        CANONICAL_PROJECTION_DIVERGENCE,
    }:
        raise CanonicalStoreError(str(state.get("status") or "CANONICAL_STORE_NOT_ACTIVE"))
    return store.operational_economic_snapshot()


def canonical_operational_execution_snapshot() -> dict[str, Any] | None:
    """Read all canonical economic rows without depending on JSON projection health."""
    store = CanonicalExecutionStore(database_path())
    state = store.status(run_integrity_check=False)
    if not state.get("canonical_claimed") and not canonical_activation_required():
        return None
    if state.get("status") not in {
        ACTIVE_CANONICAL_SQLITE,
        CANONICAL_PROJECTION_DIVERGENCE,
    }:
        raise CanonicalStoreError(str(state.get("status") or "CANONICAL_STORE_NOT_ACTIVE"))
    return store.operational_execution_snapshot()


class CanonicalStoreError(RuntimeError):
    pass


class StaleGeneration(CanonicalStoreError):
    operation_result = GENERATION_CONFLICT


class InvalidTransition(CanonicalStoreError):
    operation_result = INVALID_TRANSITION_RESULT


class OperationIdentityConflict(CanonicalStoreError):
    def __init__(self, operation_result: str, evidence: dict[str, Any]) -> None:
        super().__init__(operation_result)
        self.operation_result = operation_result
        self.evidence = evidence


class MigrationConflict(CanonicalStoreError):
    """A fail-closed, non-economic migration outcome with sanitized evidence."""

    def __init__(
        self,
        result: str,
        *,
        manifest_id: str | None = None,
        category: str | None = None,
    ) -> None:
        super().__init__(result)
        self.operation_result = result
        self.evidence = {
            "result": result,
            "category": category or result,
            "manifest_id": _text(manifest_id) or None,
            "economic_success": False,
        }


class PostCommitInjectedFailure(CanonicalStoreError):
    pass


class CanonicalExecutionStore:
    def __init__(
        self,
        path: str | Path,
        *,
        timeout_seconds: float = 5.0,
    ) -> None:
        self.path = Path(path)
        self.timeout_seconds = max(0.1, float(timeout_seconds))

    @contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.path), timeout=self.timeout_seconds, isolation_level=None)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=FULL")
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute(f"PRAGMA busy_timeout={int(self.timeout_seconds * 1000)}")
            yield conn
        finally:
            conn.close()

    @contextmanager
    def read_only_connection(self) -> Iterator[sqlite3.Connection]:
        """Open an existing database without initialization or writable pragmas."""

        with stable_sqlite_read_snapshot(self.path) as snapshot:
            uri = read_only_database_uri(snapshot)
            conn = sqlite3.connect(
                uri,
                uri=True,
                timeout=self.timeout_seconds,
                isolation_level=None,
            )
            conn.row_factory = sqlite3.Row
            try:
                conn.execute("PRAGMA query_only=ON")
                conn.execute(f"PRAGMA busy_timeout={int(self.timeout_seconds * 1000)}")
                yield conn
            finally:
                conn.close()

    def initialize(self) -> None:
        with self.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                conn.execute("CREATE TABLE IF NOT EXISTS schema_migrations(version INTEGER PRIMARY KEY, checksum TEXT NOT NULL, applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)")
                version = int(conn.execute("SELECT COALESCE(MAX(version),0) FROM schema_migrations").fetchone()[0])
                if version > SCHEMA_VERSION:
                    raise CanonicalStoreError("CANONICAL_SCHEMA_INCOMPATIBLE")
                if version == 0:
                    self._schema_v1(conn)
                    conn.execute("INSERT INTO schema_migrations(version, checksum) VALUES(1, 'canonical-lifecycle-v1')")
                conn.commit()
            except Exception:
                conn.rollback()
                raise

    @staticmethod
    def _schema_v1(conn: sqlite3.Connection) -> None:
        statements = [
            "CREATE TABLE metadata(key TEXT PRIMARY KEY, value_json TEXT NOT NULL)",
            """
            CREATE TABLE migration_manifests(
                manifest_id TEXT PRIMARY KEY, source_hashes_json TEXT NOT NULL,
                generation TEXT NOT NULL UNIQUE, status TEXT NOT NULL, report_json TEXT NOT NULL)
            """,
            """
            CREATE TABLE orders(order_id TEXT PRIMARY KEY, position_id TEXT NOT NULL UNIQUE,
                candidate_id TEXT, status TEXT NOT NULL, payload_json TEXT NOT NULL)
            """,
            """
            CREATE TABLE positions(position_id TEXT PRIMARY KEY, order_id TEXT NOT NULL UNIQUE REFERENCES orders(order_id),
                status TEXT NOT NULL, generation INTEGER NOT NULL, payload_json TEXT NOT NULL)
            """,
            """
            CREATE TABLE entry_intents(entry_intent_id TEXT PRIMARY KEY, idempotency_key TEXT NOT NULL UNIQUE,
                order_id TEXT NOT NULL UNIQUE REFERENCES orders(order_id), payload_json TEXT NOT NULL)
            """,
            """
            CREATE TABLE exit_intents(exit_intent_id TEXT PRIMARY KEY, position_id TEXT NOT NULL REFERENCES positions(position_id),
                idempotency_key TEXT NOT NULL UNIQUE, status TEXT NOT NULL, reason TEXT NOT NULL, payload_json TEXT NOT NULL)
            """,
            """
            CREATE TABLE pnl_postings(posting_id TEXT PRIMARY KEY, exit_intent_id TEXT NOT NULL REFERENCES exit_intents(exit_intent_id),
                idempotency_key TEXT NOT NULL UNIQUE, posting_type TEXT NOT NULL, amount_minor INTEGER NOT NULL, payload_json TEXT NOT NULL)
            """,
            """
            CREATE TABLE transition_events(event_id TEXT PRIMARY KEY, aggregate_type TEXT NOT NULL, aggregate_id TEXT NOT NULL,
                sequence INTEGER NOT NULL, from_state TEXT, to_state TEXT NOT NULL, idempotency_key TEXT NOT NULL UNIQUE, payload_json TEXT NOT NULL,
                UNIQUE(aggregate_type, aggregate_id, sequence))
            """,
            """
            CREATE TABLE execution_audit_events(audit_id TEXT PRIMARY KEY, idempotency_key TEXT NOT NULL UNIQUE,
                event_type TEXT NOT NULL, payload_json TEXT NOT NULL)
            """,
            "CREATE INDEX idx_positions_status ON positions(status)",
            "CREATE INDEX idx_exit_position ON exit_intents(position_id, status)",
        ]
        for statement in statements:
            conn.execute(statement)

    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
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
    def _canonical_table_records(
        conn: sqlite3.Connection,
        record_ids: dict[str, list[str]] | None = None,
    ) -> dict[str, list[dict[str, Any]]]:
        queries = {
            "orders": (
                "order_id",
                "SELECT order_id,position_id,candidate_id,status,payload_json FROM orders ORDER BY order_id",
            ),
            "positions": (
                "position_id",
                "SELECT position_id,order_id,status,generation,payload_json FROM positions ORDER BY position_id",
            ),
            "entry_intents": (
                "entry_intent_id",
                "SELECT entry_intent_id,idempotency_key,order_id,payload_json FROM entry_intents ORDER BY entry_intent_id",
            ),
            "exit_intents": (
                "exit_intent_id",
                "SELECT exit_intent_id,position_id,idempotency_key,status,reason,payload_json FROM exit_intents ORDER BY exit_intent_id",
            ),
            "pnl_postings": (
                "posting_id",
                "SELECT posting_id,exit_intent_id,idempotency_key,posting_type,amount_minor,payload_json FROM pnl_postings ORDER BY posting_id",
            ),
            "transition_events": (
                "event_id",
                "SELECT event_id,aggregate_type,aggregate_id,sequence,from_state,to_state,idempotency_key,payload_json FROM transition_events ORDER BY event_id",
            ),
            "execution_audit_events": (
                "audit_id",
                "SELECT audit_id,idempotency_key,event_type,payload_json FROM execution_audit_events ORDER BY audit_id",
            ),
        }
        out: dict[str, list[dict[str, Any]]] = {}
        for table, (identifier, query) in queries.items():
            allowed = None
            if isinstance(record_ids, dict) and table in record_ids:
                allowed = {_text(value) for value in record_ids.get(table, [])}
            records: list[dict[str, Any]] = []
            for row in conn.execute(query):
                if allowed is not None and _text(row[identifier]) not in allowed:
                    continue
                record = dict(row)
                record["payload"] = _dict(record.pop("payload_json", None))
                records.append(record)
            out[table] = records
        return out

    @classmethod
    def _canonical_migration_summary(
        cls,
        conn: sqlite3.Connection,
        record_ids: dict[str, list[str]] | None = None,
    ) -> dict[str, Any]:
        records = cls._canonical_table_records(conn, record_ids)
        issues: list[str] = []
        orders = {row["order_id"]: row for row in records["orders"]}
        positions = {row["position_id"]: row for row in records["positions"]}
        intents = {row["exit_intent_id"]: row for row in records["exit_intents"]}
        postings_by_intent: dict[str, list[dict[str, Any]]] = {}
        for posting in records["pnl_postings"]:
            postings_by_intent.setdefault(posting["exit_intent_id"], []).append(posting)

        for order in orders.values():
            position = positions.get(order["position_id"])
            if not position or position["order_id"] != order["order_id"]:
                issues.append(MIGRATION_MANIFEST_CONFLICT)
        for position in positions.values():
            order = orders.get(position["order_id"])
            if not order or order["position_id"] != position["position_id"]:
                issues.append(MIGRATION_MANIFEST_CONFLICT)
            if _text(position["status"]).upper() not in {
                "CLOSED",
                "CANCELLED",
                "STALE_CLEARED",
            }:
                issues.append(ECONOMIC_HISTORY_MISMATCH)
            if _text(position["status"]).upper() == "CLOSED":
                linked = [
                    intent
                    for intent in intents.values()
                    if intent["position_id"] == position["position_id"]
                    and _text(intent["status"]).upper() == "FILLED"
                ]
                if len(linked) != 1:
                    issues.append(ECONOMIC_HISTORY_MISMATCH)
                    continue
                typed = {
                    _text(row["posting_type"]).upper(): int(row["amount_minor"])
                    for row in postings_by_intent.get(linked[0]["exit_intent_id"], [])
                }
                expected = {
                    "GROSS_REALIZED": _money_minor(
                        position["payload"].get("gross_pnl", position["payload"].get("pnl"))
                    ),
                    "PAPER_CHARGES": _money_minor(position["payload"].get("paper_charges")),
                    "NET_REALIZED": _money_minor(
                        position["payload"].get("net_pnl", position["payload"].get("pnl"))
                    ),
                }
                if typed != expected:
                    issues.append(PNL_ACCOUNTING_MISMATCH)
                arithmetic_gross = _historical_gross_pnl_minor(
                    position["payload"]
                )
                if (
                    arithmetic_gross is None
                    or expected["GROSS_REALIZED"] != arithmetic_gross
                ):
                    issues.append(PNL_ACCOUNTING_MISMATCH)

        totals = {"GROSS_REALIZED": 0, "PAPER_CHARGES": 0, "NET_REALIZED": 0}
        for posting in records["pnl_postings"]:
            posting_type = _text(posting["posting_type"]).upper()
            if posting_type in totals:
                totals[posting_type] += int(posting["amount_minor"])
            if posting["exit_intent_id"] not in intents:
                issues.append(PNL_ACCOUNTING_MISMATCH)
        ids = {
            table: [
                _text(
                    row[
                        {
                            "orders": "order_id",
                            "positions": "position_id",
                            "entry_intents": "entry_intent_id",
                            "exit_intents": "exit_intent_id",
                            "pnl_postings": "posting_id",
                            "transition_events": "event_id",
                            "execution_audit_events": "audit_id",
                        }[table]
                    ]
                )
                for row in rows
            ]
            for table, rows in records.items()
        }
        return {
            "record_counts": {table: len(rows) for table, rows in records.items()},
            "record_ids": ids,
            "table_fingerprints": {
                table: _fingerprint(rows) for table, rows in records.items()
            },
            "accounting_totals": {
                "gross_realized_minor": totals["GROSS_REALIZED"],
                "paper_charges_minor": totals["PAPER_CHARGES"],
                "net_realized_minor": totals["NET_REALIZED"],
            },
            "issues": list(dict.fromkeys(issues)),
        }

    @classmethod
    def _migration_manifest_diagnostics(
        cls,
        conn: sqlite3.Connection,
        manifest_id: str | None,
    ) -> dict[str, Any]:
        if not manifest_id:
            return {
                "status": "UNAVAILABLE",
                "issues": [MIGRATION_MANIFEST_CONFLICT],
            }
        row = conn.execute(
            "SELECT manifest_id,source_hashes_json,generation,status,report_json "
            "FROM migration_manifests WHERE manifest_id=?",
            (manifest_id,),
        ).fetchone()
        if not row:
            return {
                "status": "CONFLICT",
                "manifest_id": manifest_id,
                "issues": [MIGRATION_MANIFEST_CONFLICT],
            }
        report = _dict(row["report_json"])
        source_hashes = _dict(row["source_hashes_json"])
        manifest_status = _text(row["status"]).upper()
        activation = _dict(
            (
                conn.execute(
                    "SELECT value_json FROM metadata WHERE key='activation'"
                ).fetchone()
                or ["{}"]
            )[0]
        )
        status_issues: list[str] = []
        if manifest_status not in {MIGRATED, ACTIVE}:
            status_issues.append(MIGRATION_MANIFEST_CONFLICT)
        if activation != {
            "status": manifest_status,
            "generation": row["generation"],
            "manifest_id": row["manifest_id"],
        }:
            status_issues.append(MIGRATION_MANIFEST_CONFLICT)
        if report.get("contract_version") != MIGRATION_MANIFEST_CONTRACT_VERSION:
            empty_list_hash = hashlib.sha256(_json([]).encode()).hexdigest()
            legacy_daily = _dict(
                (
                    conn.execute(
                        "SELECT value_json FROM metadata WHERE key='legacy_daily_state'"
                    ).fetchone()
                    or ["{}"]
                )[0]
            )
            legacy_empty_source = bool(
                report.get("deterministic") is True
                and report.get("source_hashes") == source_hashes
                and report.get("generation") == row["generation"]
                and source_hashes.get("orders") == empty_list_hash
                and source_hashes.get("positions") == empty_list_hash
                and report.get("pairs") in (None, [])
                and int(report.get("open_positions") or 0) == 0
                and int(report.get("pending_exits") or 0) == 0
                and _money_minor(
                    legacy_daily.get(
                        "net_realized_pnl", legacy_daily.get("realized_pnl", 0)
                    )
                )
                == 0
            )
            if legacy_empty_source and not status_issues:
                return {
                    "status": "LEGACY_EMPTY_VERIFIED",
                    "manifest_id": row["manifest_id"],
                    "issues": [],
                    "record_counts": {
                        table: int(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
                        for table in _MIGRATION_CANONICAL_TABLES
                    },
                }
            return {
                "status": "CONFLICT",
                "manifest_id": row["manifest_id"],
                "issues": list(
                    dict.fromkeys(status_issues or [MIGRATION_MANIFEST_CONFLICT])
                ),
            }

        issues: list[str] = list(status_issues)
        unsigned = dict(report)
        stored_fingerprint = unsigned.pop("binding_fingerprint", None)
        if stored_fingerprint != _fingerprint(unsigned):
            issues.append(MIGRATION_MANIFEST_CONFLICT)
        if (
            report.get("manifest_id") != row["manifest_id"]
            or report.get("schema_version") != SCHEMA_VERSION
            or report.get("canonical_generation") != row["generation"]
            or report.get("source_hashes") != source_hashes
            or report.get("import_result") != NEW_MIGRATION_COMMITTED
        ):
            issues.append(MIGRATION_MANIFEST_CONFLICT)
        source_file_hashes = report.get("source_file_hashes")
        source_manifest_digest = _text(report.get("source_manifest_digest"))
        if (
            not isinstance(source_file_hashes, dict)
            or not source_file_hashes
            or any(
                not _text(path) or not _text(digest)
                for path, digest in source_file_hashes.items()
            )
            or not source_manifest_digest
            or source_manifest_digest != _text(report.get("source_generation"))
        ):
            issues.append(SOURCE_HASH_CONFLICT)
        record_ids = report.get("record_ids")
        if not isinstance(record_ids, dict):
            issues.append(MIGRATION_MANIFEST_CONFLICT)
            record_ids = {}
        actual = cls._canonical_migration_summary(conn, record_ids)
        for key in ("record_counts", "table_fingerprints", "accounting_totals"):
            if report.get(key) != actual.get(key):
                issues.append(
                    PNL_ACCOUNTING_MISMATCH
                    if key == "accounting_totals"
                    else MIGRATION_MANIFEST_CONFLICT
                )
        issues.extend(actual.get("issues") or [])
        legacy_daily = _dict(
            (
                conn.execute(
                    "SELECT value_json FROM metadata WHERE key='legacy_daily_state'"
                ).fetchone()
                or ["{}"]
            )[0]
        )
        if (
            report.get("source_record_fingerprints", {}).get("daily_state")
            != _fingerprint(legacy_daily)
        ):
            issues.append(PNL_ACCOUNTING_MISMATCH)
        issues = list(dict.fromkeys(issues))
        return {
            "status": "OK" if not issues else "CONFLICT",
            "manifest_id": row["manifest_id"],
            "manifest_status": manifest_status,
            "contract_version": report.get("contract_version"),
            "binding_fingerprint": stored_fingerprint,
            "record_counts": actual.get("record_counts"),
            "accounting_totals": actual.get("accounting_totals"),
            "issues": issues,
        }

    @staticmethod
    def _migration_conflict_diagnostics(
        conn: sqlite3.Connection,
    ) -> dict[str, Any]:
        categories: set[str] = set()
        count = 0
        for row in conn.execute(
            "SELECT key,value_json FROM metadata "
            "WHERE key GLOB 'migration_conflict_audit:*' ORDER BY key",
        ):
            evidence = _dict(row["value_json"])
            if (
                evidence.get("contract_version")
                != MIGRATION_CONFLICT_AUDIT_CONTRACT_VERSION
                or evidence.get("economic_success") is not False
            ):
                categories.add(MIGRATION_MANIFEST_CONFLICT)
            else:
                categories.add(
                    _text(evidence.get("category"))
                    or MIGRATION_MANIFEST_CONFLICT
                )
            count += 1
        return {
            "count": count,
            "categories": sorted(categories),
        }

    def _persist_migration_conflict_audit(
        self,
        conflict: MigrationConflict,
    ) -> None:
        evidence = {
            "contract_version": MIGRATION_CONFLICT_AUDIT_CONTRACT_VERSION,
            "result": _text(conflict.operation_result),
            "category": _text(conflict.evidence.get("category"))
            or _text(conflict.operation_result),
            "manifest_id": _text(conflict.evidence.get("manifest_id")) or None,
            "economic_success": False,
        }
        fingerprint = _fingerprint(evidence)
        evidence["conflict_fingerprint"] = fingerprint
        with self._tx() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO metadata(key,value_json) VALUES(?,?)",
                (f"{MIGRATION_CONFLICT_AUDIT_PREFIX}{fingerprint}", _json(evidence)),
            )
        conflict.evidence = dict(evidence)

    @staticmethod
    def _fault(fault: Callable[[str], None] | None, step: str) -> None:
        if fault:
            fault(step)

    @staticmethod
    def _sequence(conn: sqlite3.Connection, aggregate: str, identifier: str) -> int:
        return int(conn.execute("SELECT COALESCE(MAX(sequence),0)+1 FROM transition_events WHERE aggregate_type=? AND aggregate_id=?", (aggregate, identifier)).fetchone()[0])

    @staticmethod
    def _revision(conn: sqlite3.Connection) -> int:
        row = conn.execute("SELECT value_json FROM metadata WHERE key='canonical_revision'").fetchone()
        if row is None:
            return 0  # An unimported store has not acquired its bootstrap revision.
        value = _dict(row[0]).get("value")
        if type(value) is not int or value < INITIAL_CANONICAL_REVISION:
            raise CanonicalStoreError("CANONICAL_REVISION_INVALID")
        return value

    @classmethod
    def _advance_revision(cls, conn: sqlite3.Connection) -> int:
        revision = cls._revision(conn) + 1
        conn.execute(
            "INSERT OR REPLACE INTO metadata VALUES('canonical_revision',?)",
            (_json({"value": revision}),),
        )
        current = _dict(
            (conn.execute("SELECT value_json FROM metadata WHERE key='projection_health'").fetchone() or ["{}"])[0]
        )
        conn.execute(
            "INSERT OR REPLACE INTO metadata VALUES('projection_health',?)",
            (
                _json(
                    {
                        "status": "PENDING",
                        "generation": int(current.get("generation", 0)),
                        "source_db_revision": current.get("source_db_revision"),
                        "pending_source_db_revision": revision,
                    }
                ),
            ),
        )
        return revision

    def _event(self, conn: sqlite3.Connection, aggregate: str, identifier: str, before: str | None, after: str, key: str, payload: dict[str, Any]) -> None:
        seq = self._sequence(conn, aggregate, identifier)
        conn.execute("INSERT INTO transition_events VALUES(?,?,?,?,?,?,?,?)", (f"TRANSITION:{aggregate}:{identifier}:{seq}", aggregate, identifier, seq, before, after, key, _json(payload)))

    @staticmethod
    def _operation_identity_slot(idempotency_key: str) -> str:
        return f"{OPERATION_IDENTITY_PREFIX}{hashlib.sha256(idempotency_key.encode()).hexdigest()}"

    @staticmethod
    def _operation_key_owners(
        conn: sqlite3.Connection, identity: dict[str, Any]
    ) -> list[str]:
        idempotency_key = _text(identity.get("idempotency_key"))
        operation_type = _text(identity.get("operation_type")).upper()
        owners: set[str] = set()
        if conn.execute(
            "SELECT 1 FROM entry_intents WHERE idempotency_key=?", (idempotency_key,)
        ).fetchone():
            owners.add(ENTRY_COMMIT)
        if conn.execute(
            "SELECT 1 FROM exit_intents WHERE idempotency_key=?", (idempotency_key,)
        ).fetchone():
            owners.add(EXIT_INTENT)
        for row in conn.execute(
            "SELECT event_type FROM execution_audit_events WHERE idempotency_key=?",
            (idempotency_key,),
        ):
            event_type = _text(row["event_type"]).upper()
            if event_type == "POSITION_OPENED":
                owners.add(ENTRY_COMMIT)
            elif event_type == "POSITION_CLOSED":
                owners.add(EXIT_FILL)
            else:
                owners.add(f"AUDIT_EVENT:{event_type or 'UNKNOWN'}")
        derived_transition_keys = {idempotency_key}
        if operation_type == EXIT_INTENT:
            derived_transition_keys.add(f"TRANSITION:{idempotency_key}")
        elif operation_type == EXIT_FILL:
            derived_transition_keys.add(f"TRANSITION:CLOSE:{idempotency_key}")
        for transition_key in sorted(derived_transition_keys):
            if conn.execute(
                "SELECT 1 FROM transition_events WHERE idempotency_key=?",
                (transition_key,),
            ).fetchone():
                owners.add(f"TRANSITION_EVENT:{transition_key}")
        derived_ids: list[tuple[str, str]] = []
        if operation_type == ENTRY_COMMIT:
            derived_ids.extend(
                [
                    ("entry_intents", f"ENTRY:{idempotency_key}"),
                    ("execution_audit_events", f"AUDIT:{idempotency_key}"),
                ]
            )
        elif operation_type == EXIT_INTENT:
            derived_ids.append(("exit_intents", f"EXIT:{idempotency_key}"))
        elif operation_type == EXIT_FILL:
            derived_ids.append(
                ("execution_audit_events", f"AUDIT:{idempotency_key}")
            )
        primary_queries = {
            "entry_intents": "SELECT 1 FROM entry_intents WHERE entry_intent_id=?",
            "exit_intents": "SELECT 1 FROM exit_intents WHERE exit_intent_id=?",
            "execution_audit_events": (
                "SELECT 1 FROM execution_audit_events WHERE audit_id=?"
            ),
        }
        for table, identifier in derived_ids:
            if conn.execute(
                primary_queries[table], (identifier,)
            ).fetchone():
                owners.add(f"RESERVED_IDENTIFIER:{table}:{identifier}")
        return sorted(owners)

    @staticmethod
    def _safe_identity_summary(identity: dict[str, Any] | None) -> dict[str, Any]:
        if not isinstance(identity, dict):
            return {}
        return {
            key: identity.get(key)
            for key in (
                "operation_type",
                "idempotency_key",
                "order_id",
                "position_id",
                "exit_intent_id",
                "symbol",
                "side",
                "quantity",
                "generation",
                "economic_payload_fingerprint",
                "evidence_identity",
                "evidence_fingerprint",
                "identity_fingerprint",
            )
        }

    @classmethod
    def _record_operation_conflict(
        cls,
        conn: sqlite3.Connection,
        *,
        operation_result: str,
        incoming: dict[str, Any],
        stored: dict[str, Any] | None,
        historical_owners: list[str] | None = None,
    ) -> dict[str, Any]:
        stored_identity = stored.get("identity") if isinstance(stored, dict) else None
        conflict_digest = _fingerprint(
            {
                "operation_result": operation_result,
                "incoming": incoming.get("identity_fingerprint"),
                "stored": (
                    stored_identity.get("identity_fingerprint")
                    if isinstance(stored_identity, dict)
                    else None
                ),
                "historical_owners": historical_owners or [],
            }
        )
        evidence = {
            "contract_version": OPERATION_IDENTITY_CONTRACT_VERSION,
            "record_type": "OPERATION_CONFLICT_AUDIT",
            "status": "REJECTED",
            "operation_result": operation_result,
            "economic_success": False,
            "conflicting_key": incoming["idempotency_key"],
            "stored_identity": cls._safe_identity_summary(stored_identity),
            "incoming_identity": cls._safe_identity_summary(incoming),
            "historical_owners": historical_owners or [],
            "conflict_fingerprint": conflict_digest,
        }
        cls._persist_operation_conflict_evidence(conn, evidence)
        return evidence

    @staticmethod
    def _persist_operation_conflict_evidence(
        conn: sqlite3.Connection, evidence: dict[str, Any]
    ) -> None:
        conflict_digest = _text(evidence.get("conflict_fingerprint"))
        if not conflict_digest:
            raise CanonicalStoreError("CANONICAL_OPERATION_CONFLICT_EVIDENCE_INVALID")
        conn.execute(
            "INSERT OR IGNORE INTO metadata(key,value_json) VALUES(?,?)",
            (f"{OPERATION_CONFLICT_AUDIT_PREFIX}{conflict_digest}", _json(evidence)),
        )

    @classmethod
    def _committed_operation_binding_error(
        cls,
        conn: sqlite3.Connection,
        record: dict[str, Any],
    ) -> str | None:
        try:
            return cls._committed_operation_binding_error_unchecked(conn, record)
        except Exception:
            return "BINDING_VALIDATION_ERROR"

    @classmethod
    def _committed_operation_binding_error_unchecked(
        cls,
        conn: sqlite3.Connection,
        record: dict[str, Any],
    ) -> str | None:
        """Validate a committed registry record against immutable canonical evidence."""

        identity = record.get("identity") if isinstance(record, dict) else None
        result = record.get("result") if isinstance(record, dict) else None
        if not isinstance(identity, dict) or not isinstance(result, dict):
            return "RECORD_SHAPE_INVALID"
        if record.get("contract_version") != OPERATION_IDENTITY_CONTRACT_VERSION:
            return "RECORD_CONTRACT_INVALID"
        if record.get("state") != "COMMITTED":
            return "RECORD_NOT_COMMITTED"
        if record.get("result_fingerprint") != _fingerprint(result):
            return "RESULT_FINGERPRINT_MISMATCH"
        if result.get("operation_result") != NEW_COMMIT:
            return "RESULT_CLASSIFICATION_INVALID"

        operation_type = _text(identity.get("operation_type")).upper()
        key = _text(identity.get("idempotency_key"))
        if not operation_type or not key:
            return "IDENTITY_KEY_INVALID"

        if operation_type == ENTRY_COMMIT:
            entry = conn.execute(
                "SELECT entry_intent_id,order_id,payload_json FROM entry_intents "
                "WHERE idempotency_key=?",
                (key,),
            ).fetchone()
            if not entry:
                return "ENTRY_INTENT_MISSING"
            order = conn.execute(
                "SELECT position_id FROM orders WHERE order_id=?", (entry["order_id"],)
            ).fetchone()
            position_id = _text(identity.get("position_id"))
            position = conn.execute(
                "SELECT order_id FROM positions WHERE position_id=?", (position_id,)
            ).fetchone()
            if (
                not order
                or not position
                or _text(identity.get("order_id")) != _text(entry["order_id"])
                or _text(order["position_id"]) != position_id
                or _text(position["order_id"]) != _text(entry["order_id"])
                or _text(result.get("order_id")) != _text(entry["order_id"])
                or _text(result.get("position_id")) != position_id
                or result.get("status") not in {"OPEN", MIGRATED}
            ):
                return "ENTRY_AGGREGATE_BINDING_MISMATCH"
            entry_payload = _dict(entry["payload_json"])
            original_order = entry_payload.get("order")
            original_position = entry_payload.get("position")
            if not isinstance(original_order, dict) or not isinstance(original_position, dict):
                return "ENTRY_ECONOMIC_EVIDENCE_MISSING"
            reconstructed = _operation_identity(
                ENTRY_COMMIT,
                key,
                order_id=entry["order_id"],
                position_id=position_id,
                symbol=original_position.get("symbol") or original_order.get("symbol"),
                side=(
                    original_position.get("direction")
                    or original_position.get("side")
                    or original_order.get("direction")
                    or original_order.get("side")
                ),
                quantity=original_position.get(
                    "quantity", original_order.get("quantity")
                ),
                generation=int(original_position.get("generation") or 0),
                economic_payload=_entry_economic_payload(
                    original_order, original_position
                ),
            )
            if reconstructed != identity:
                return "ENTRY_IDENTITY_EVIDENCE_MISMATCH"
            if result.get("status") == "OPEN":
                audit = conn.execute(
                    "SELECT 1 FROM execution_audit_events "
                    "WHERE idempotency_key=? AND event_type='POSITION_OPENED'",
                    (key,),
                ).fetchone()
                if not audit:
                    return "ENTRY_AUDIT_MISSING"
            return None

        if operation_type == EXIT_INTENT:
            intent = conn.execute(
                "SELECT exit_intent_id,position_id,status,reason,payload_json "
                "FROM exit_intents WHERE idempotency_key=?",
                (key,),
            ).fetchone()
            if not intent:
                return "EXIT_INTENT_MISSING"
            position = conn.execute(
                "SELECT order_id,generation,payload_json FROM positions "
                "WHERE position_id=?",
                (intent["position_id"],),
            ).fetchone()
            if not position:
                return "EXIT_INTENT_POSITION_MISSING"
            stored_payload = _dict(intent["payload_json"])
            request_payload = stored_payload.get("request_payload")
            if not isinstance(request_payload, dict):
                return "EXIT_INTENT_EVIDENCE_MISSING"
            position_payload = _dict(position["payload_json"])
            reconstructed = _operation_identity(
                EXIT_INTENT,
                key,
                order_id=position["order_id"],
                position_id=intent["position_id"],
                exit_intent_id=intent["exit_intent_id"],
                symbol=position_payload.get("symbol"),
                side=position_payload.get("direction") or position_payload.get("side"),
                quantity=position_payload.get("quantity"),
                generation=identity.get("generation"),
                economic_payload={
                    "reason": _text(intent["reason"]).upper(),
                    "payload": request_payload,
                },
            )
            if reconstructed != identity:
                return "EXIT_INTENT_IDENTITY_EVIDENCE_MISMATCH"
            if (
                _text(result.get("exit_intent_id")) != _text(intent["exit_intent_id"])
                or _text(result.get("position_id")) != _text(intent["position_id"])
                or result.get("status") != "EXIT_PENDING"
                or int(result.get("generation", -1))
                != int(identity.get("generation", -2)) + 1
                or int(position["generation"]) < int(result.get("generation", -1))
            ):
                return "EXIT_INTENT_RESULT_BINDING_MISMATCH"
            transition = conn.execute(
                "SELECT aggregate_id,from_state,to_state FROM transition_events "
                "WHERE idempotency_key=?",
                (f"TRANSITION:{key}",),
            ).fetchone()
            if (
                not transition
                or _text(transition["aggregate_id"]) != _text(intent["position_id"])
                or transition["from_state"] != "OPEN"
                or transition["to_state"] != "EXIT_PENDING"
            ):
                return "EXIT_INTENT_TRANSITION_MISMATCH"
            return None

        if operation_type == EXIT_FILL:
            audit = conn.execute(
                "SELECT audit_id,payload_json FROM execution_audit_events "
                "WHERE idempotency_key=? AND event_type='POSITION_CLOSED'",
                (key,),
            ).fetchone()
            exit_intent_id = _text(identity.get("exit_intent_id"))
            intent = conn.execute(
                "SELECT position_id,status,reason,payload_json FROM exit_intents "
                "WHERE exit_intent_id=?",
                (exit_intent_id,),
            ).fetchone()
            position_id = _text(identity.get("position_id"))
            position = conn.execute(
                "SELECT order_id,status,generation,payload_json FROM positions "
                "WHERE position_id=?",
                (position_id,),
            ).fetchone()
            order = (
                conn.execute(
                    "SELECT status FROM orders WHERE order_id=?",
                    (position["order_id"],),
                ).fetchone()
                if position
                else None
            )
            if (
                not audit
                or not intent
                or not position
                or not order
                or _text(intent["position_id"]) != position_id
                or _text(position["order_id"]) != _text(identity.get("order_id"))
                or intent["status"] != "FILLED"
                or position["status"] != "CLOSED"
                or order["status"] != "CLOSED"
            ):
                return "EXIT_FILL_AGGREGATE_BINDING_MISMATCH"
            audit_result = _dict(audit["payload_json"])
            position_payload = _dict(position["payload_json"])
            reconstructed = _operation_identity(
                EXIT_FILL,
                key,
                order_id=position["order_id"],
                position_id=position_id,
                exit_intent_id=exit_intent_id,
                symbol=position_payload.get("symbol"),
                side=position_payload.get("direction") or position_payload.get("side"),
                quantity=position_payload.get("quantity"),
                generation=identity.get("generation"),
                economic_payload={"result": audit_result},
            )
            if reconstructed != identity:
                return "EXIT_FILL_IDENTITY_EVIDENCE_MISMATCH"
            try:
                expected_gross, expected_charges, expected_net = _validate_exit_fill_result(
                    result=audit_result,
                    position_payload=position_payload,
                )
            except InvalidTransition as exc:
                return f"EXIT_FILL_SEMANTIC_INVALID:{exc}"
            if (
                _text(result.get("audit_id")) != _text(audit["audit_id"])
                or _text(result.get("position_id")) != position_id
                or result.get("status") != "CLOSED"
                or int(result.get("net_pnl_minor", 0)) != expected_net
                or int(position["generation"])
                != int(identity.get("generation", -1)) + 1
            ):
                return "EXIT_FILL_RESULT_BINDING_MISMATCH"
            expected_postings = {
                "GROSS_REALIZED": expected_gross,
                "PAPER_CHARGES": expected_charges,
                "NET_REALIZED": expected_net,
            }
            postings = conn.execute(
                "SELECT posting_type,amount_minor FROM pnl_postings "
                "WHERE exit_intent_id=?",
                (exit_intent_id,),
            ).fetchall()
            if (
                len(postings) != len(expected_postings)
                or {row["posting_type"]: int(row["amount_minor"]) for row in postings}
                != expected_postings
            ):
                return "EXIT_FILL_PNL_BINDING_MISMATCH"
            transition = conn.execute(
                "SELECT aggregate_id,from_state,to_state,payload_json "
                "FROM transition_events WHERE idempotency_key=?",
                (f"TRANSITION:CLOSE:{key}",),
            ).fetchone()
            if (
                not transition
                or _text(transition["aggregate_id"]) != position_id
                or transition["from_state"] != "EXIT_PENDING"
                or transition["to_state"] != "CLOSED"
                or _text(_dict(transition["payload_json"]).get("exit_intent_id"))
                != exit_intent_id
            ):
                return "EXIT_FILL_TRANSITION_MISMATCH"
            return None

        return "OPERATION_TYPE_INVALID"

    @classmethod
    def _claim_operation_identity(
        cls,
        conn: sqlite3.Connection,
        identity: dict[str, Any],
    ) -> dict[str, Any]:
        slot = cls._operation_identity_slot(identity["idempotency_key"])
        row = conn.execute(
            "SELECT value_json FROM metadata WHERE key=?", (slot,)
        ).fetchone()
        if row:
            try:
                stored = json.loads(row["value_json"])
            except (TypeError, ValueError):
                stored = {}
            stored_identity = stored.get("identity") if isinstance(stored, dict) else None
            if (
                isinstance(stored_identity, dict)
                and stored.get("state") == "COMMITTED"
                and stored_identity.get("identity_fingerprint")
                == identity.get("identity_fingerprint")
            ):
                binding_error = cls._committed_operation_binding_error(conn, stored)
                if binding_error:
                    raise CanonicalStoreError(
                        f"CANONICAL_OPERATION_BINDING_CONFLICT:{binding_error}"
                    )
                result = stored.get("result")
                if not isinstance(result, dict):
                    raise CanonicalStoreError("CANONICAL_OPERATION_REPLAY_RESULT_MISSING")
                return {
                    "classification": IDEMPOTENT_REPLAY,
                    "result": result,
                    "stored_record": stored,
                }
            operation_result = IDEMPOTENCY_CONFLICT
            if (
                isinstance(stored_identity, dict)
                and stored_identity.get("generation") != identity.get("generation")
                and _identity_without_generation(stored_identity)
                == _identity_without_generation(identity)
            ):
                operation_result = GENERATION_CONFLICT
            evidence = cls._record_operation_conflict(
                conn,
                operation_result=operation_result,
                incoming=identity,
                stored=stored if isinstance(stored, dict) else None,
            )
            return {
                "classification": operation_result,
                "conflict_evidence": evidence,
            }

        historical_owners = cls._operation_key_owners(
            conn, identity
        )
        if historical_owners:
            evidence = cls._record_operation_conflict(
                conn,
                operation_result=IDEMPOTENCY_CONFLICT,
                incoming=identity,
                stored=None,
                historical_owners=historical_owners,
            )
            return {
                "classification": IDEMPOTENCY_CONFLICT,
                "conflict_evidence": evidence,
            }

        conn.execute(
            "INSERT INTO metadata(key,value_json) VALUES(?,?)",
            (
                slot,
                _json(
                    {
                        "contract_version": OPERATION_IDENTITY_CONTRACT_VERSION,
                        "state": "CLAIMED",
                        "identity": identity,
                        "result": None,
                    }
                ),
            ),
        )
        return {"classification": NEW_COMMIT}

    @classmethod
    def _complete_operation_identity(
        cls,
        conn: sqlite3.Connection,
        identity: dict[str, Any],
        result: dict[str, Any],
    ) -> None:
        slot = cls._operation_identity_slot(identity["idempotency_key"])
        changed = conn.execute(
            "UPDATE metadata SET value_json=? WHERE key=?",
            (
                _json(
                    {
                        "contract_version": OPERATION_IDENTITY_CONTRACT_VERSION,
                        "state": "COMMITTED",
                        "identity": identity,
                        "result": result,
                        "result_fingerprint": _fingerprint(result),
                    }
                ),
                slot,
            ),
        ).rowcount
        if changed != 1:
            raise CanonicalStoreError("CANONICAL_OPERATION_IDENTITY_CLAIM_MISSING")

    @classmethod
    def _operation_identity_diagnostics(
        cls,
        conn: sqlite3.Connection,
        tables: set[str],
    ) -> dict[str, Any]:
        if "metadata" not in tables:
            return {
                "contract_version": OPERATION_IDENTITY_CONTRACT_VERSION,
                "status": "UNAVAILABLE",
                "registered_operation_count": 0,
                "rejected_conflict_count": 0,
                "conflicting_keys": [],
                "corrupt_registry_keys": [],
                "binding_conflict_keys": [],
                "unbound_historical_keys": [],
            }

        registry: dict[str, dict[str, Any]] = {}
        corrupt: set[str] = set()
        binding_conflicts: set[str] = set()
        binding_tables = {
            "orders",
            "positions",
            "entry_intents",
            "exit_intents",
            "pnl_postings",
            "transition_events",
            "execution_audit_events",
        }
        for row in conn.execute(
            "SELECT key,value_json FROM metadata WHERE key GLOB ? ORDER BY key",
            (f"{OPERATION_IDENTITY_PREFIX}*",),
        ):
            try:
                record = json.loads(row["value_json"])
            except (TypeError, ValueError):
                corrupt.add(row["key"])
                continue
            identity = record.get("identity") if isinstance(record, dict) else None
            if not isinstance(identity, dict):
                corrupt.add(row["key"])
                continue
            key = _text(identity.get("idempotency_key"))
            fingerprint = identity.get("identity_fingerprint")
            unsigned = dict(identity)
            unsigned.pop("identity_fingerprint", None)
            if (
                not key
                or row["key"] != cls._operation_identity_slot(key)
                or fingerprint != _fingerprint(unsigned)
                or record.get("state") != "COMMITTED"
            ):
                corrupt.add(key or row["key"])
                continue
            registry[key] = record
            if binding_tables.issubset(tables) and cls._committed_operation_binding_error(
                conn, record
            ):
                binding_conflicts.add(key)

        owners: dict[str, set[str]] = {}
        if "entry_intents" in tables:
            for row in conn.execute("SELECT idempotency_key FROM entry_intents"):
                owners.setdefault(_text(row[0]), set()).add(ENTRY_COMMIT)
        if "exit_intents" in tables:
            for row in conn.execute("SELECT idempotency_key FROM exit_intents"):
                owners.setdefault(_text(row[0]), set()).add(EXIT_INTENT)
        if "execution_audit_events" in tables:
            for row in conn.execute(
                "SELECT audit_id,idempotency_key,event_type "
                "FROM execution_audit_events "
                "WHERE audit_id GLOB 'AUDIT:*' "
                "AND event_type IN ('POSITION_OPENED','POSITION_CLOSED')"
            ):
                key = _text(row["idempotency_key"])
                if _text(row["audit_id"]) != f"AUDIT:{key}":
                    continue
                event_type = _text(row["event_type"]).upper()
                if event_type == "POSITION_OPENED":
                    owner = ENTRY_COMMIT
                elif event_type == "POSITION_CLOSED":
                    owner = EXIT_FILL
                else:
                    continue
                owners.setdefault(key, set()).add(owner)

        conflicting: set[str] = set()
        unbound: set[str] = set()
        for key, owner_types in owners.items():
            if not key:
                continue
            record = registry.get(key)
            if len(owner_types) > 1:
                conflicting.add(key)
            if record is None:
                unbound.add(key)
                continue
            identity = record.get("identity") or {}
            if _text(identity.get("operation_type")).upper() not in owner_types:
                conflicting.add(key)
        for key in registry:
            if key not in owners:
                corrupt.add(key)

        rejected_conflicts = int(
            conn.execute(
                "SELECT COUNT(*) FROM metadata WHERE key GLOB ?",
                (f"{OPERATION_CONFLICT_AUDIT_PREFIX}*",),
            ).fetchone()[0]
        )
        return {
            "contract_version": OPERATION_IDENTITY_CONTRACT_VERSION,
            "status": (
                "CONFLICT"
                if conflicting or corrupt or binding_conflicts or unbound
                else "OK"
            ),
            "registered_operation_count": len(registry),
            "rejected_conflict_count": rejected_conflicts,
            "conflicting_keys": sorted(conflicting),
            "corrupt_registry_keys": sorted(corrupt),
            "binding_conflict_keys": sorted(binding_conflicts),
            "unbound_historical_keys": sorted(unbound),
        }

    def status(self, *, run_integrity_check: bool = True) -> dict[str, Any]:
        """Return the canonical authority contract using read-only SQLite access.

        This method must be safe for API/status/readiness callers.  It never
        creates a database, runs schema migration, changes journal mode, or
        writes metadata.
        """

        marker_path = activation_marker_path(self.path.parent)
        marker = _read_activation_marker(self.path.parent)
        marker_present = marker_path.is_file()
        marker_active = marker.get("status") == ACTIVE
        marker_corrupt = marker.get("status") == "CORRUPT_MARKER"
        base: dict[str, Any] = {
            "contract_version": STORE_STATUS_CONTRACT_VERSION,
            "database": self.path.name,
            "database_present": self.path.is_file(),
            "marker": marker,
            "marker_present": marker_present,
            "marker_status": marker.get("status") if marker_present else "MISSING",
            "supported_schema_version": SCHEMA_VERSION,
            "active": False,
            "ready": False,
            "projection_healthy": False,
            "activation_required": marker_active,
            "canonical_claimed": marker_active,
            "authority": "NONE",
            "sqlite_authority": "NONE",
            "legacy_writes_blocked": marker_active,
            "silent_json_fallback": False if marker_active else None,
            "migration_conflicts": {"count": 0, "categories": []},
            "issues": [],
        }
        if not self.path.is_file():
            if marker_active or marker_corrupt:
                base.update(
                    {
                        "status": CANONICAL_SQLITE_UNAVAILABLE,
                        "state": CANONICAL_SQLITE_UNAVAILABLE,
                        "authority": "SQLITE_FAIL_CLOSED",
                        "sqlite_authority": "CANONICAL_FAIL_CLOSED",
                        "canonical_claimed": True,
                        "legacy_writes_blocked": True,
                        "silent_json_fallback": False,
                        "issues": [
                            "CANONICAL_ACTIVE_DATABASE_MISSING"
                            if marker_active
                            else "CANONICAL_ACTIVATION_MARKER_CORRUPT"
                        ],
                    }
                )
                return base
            base.update({"status": NO_SQLITE_CONFIGURED, "state": NO_SQLITE_CONFIGURED})
            return base

        try:
            with self.read_only_connection() as conn:
                integrity = (
                    str(conn.execute("PRAGMA integrity_check").fetchone()[0])
                    if run_integrity_check
                    else "NOT_RUN"
                )
                tables = {
                    str(row[0])
                    for row in conn.execute(
                        "SELECT name FROM sqlite_master WHERE type='table'"
                    ).fetchall()
                }
                base["integrity_check"] = integrity
                base["tables"] = sorted(tables)
                required_tables = {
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
                }
                missing_tables = sorted(required_tables - tables)
                base["missing_tables"] = missing_tables
                operation_identity = self._operation_identity_diagnostics(conn, tables)
                base["operation_identity"] = operation_identity
                if "metadata" in tables:
                    base["migration_conflicts"] = (
                        self._migration_conflict_diagnostics(conn)
                    )

                schema_version: int | None = None
                if "schema_migrations" in tables:
                    schema_version = int(
                        conn.execute(
                            "SELECT COALESCE(MAX(version),0) FROM schema_migrations"
                        ).fetchone()[0]
                    )
                base["schema_version"] = schema_version

                metadata_errors: list[str] = []

                def metadata_object(key: str) -> dict[str, Any]:
                    if "metadata" not in tables:
                        return {}
                    row = conn.execute(
                        "SELECT value_json FROM metadata WHERE key=?", (key,)
                    ).fetchone()
                    if not row:
                        return {}
                    try:
                        parsed = json.loads(row[0])
                    except Exception:
                        metadata_errors.append(f"CANONICAL_METADATA_CORRUPT:{key}")
                        return {}
                    if not isinstance(parsed, dict):
                        metadata_errors.append(f"CANONICAL_METADATA_INVALID:{key}")
                        return {}
                    return parsed

                activation = metadata_object("activation")
                projection = metadata_object("projection_health")
                base["activation"] = activation
                base["projection_health"] = projection
                base["generation"] = activation.get("generation")
                base["activation_manifest"] = activation.get("manifest_id")
                db_active = activation.get("status") == ACTIVE
                canonical_claimed = bool(marker_active or db_active or marker_corrupt)
                base["canonical_claimed"] = canonical_claimed
                base["legacy_writes_blocked"] = canonical_claimed
                base["silent_json_fallback"] = False if canonical_claimed else None

                manifest: dict[str, Any] = {}
                if activation.get("manifest_id") and "migration_manifests" in tables:
                    row = conn.execute(
                        "SELECT manifest_id,source_hashes_json,generation,status,report_json "
                        "FROM migration_manifests WHERE manifest_id=?",
                        (activation.get("manifest_id"),),
                    ).fetchone()
                    if row:
                        try:
                            source_hashes = json.loads(row["source_hashes_json"])
                        except Exception:
                            source_hashes = None
                            metadata_errors.append("CANONICAL_MIGRATION_SOURCE_HASHES_CORRUPT")
                        manifest = {
                            "manifest_id": row["manifest_id"],
                            "generation": row["generation"],
                            "status": row["status"],
                            "source_hashes": source_hashes,
                            "contract_version": _dict(row["report_json"]).get(
                                "contract_version"
                            ),
                            "binding_fingerprint": _dict(row["report_json"]).get(
                                "binding_fingerprint"
                            ),
                        }
                base["migration_manifest"] = manifest
                migration_integrity = self._migration_manifest_diagnostics(
                    conn, _text(activation.get("manifest_id")) or None
                )
                base["migration_integrity"] = migration_integrity

                issues: list[str] = list(metadata_errors)
                if integrity != "ok" and run_integrity_check:
                    issues.append("CANONICAL_SQLITE_INTEGRITY_CHECK_FAILED")
                if missing_tables or schema_version != SCHEMA_VERSION:
                    issues.append("CANONICAL_SQLITE_SCHEMA_MISMATCH")
                if operation_identity.get("conflicting_keys"):
                    issues.append(CANONICAL_OPERATION_IDENTITY_CONFLICT)
                if operation_identity.get("binding_conflict_keys"):
                    issues.append(CANONICAL_OPERATION_IDENTITY_CONFLICT)
                if operation_identity.get("unbound_historical_keys"):
                    issues.append(CANONICAL_OPERATION_IDENTITY_CONFLICT)
                if operation_identity.get("corrupt_registry_keys"):
                    issues.append("CANONICAL_OPERATION_IDENTITY_CORRUPT")
                if canonical_claimed:
                    issues.extend(migration_integrity.get("issues") or [])
                if marker_corrupt:
                    issues.append("CANONICAL_ACTIVATION_MARKER_CORRUPT")
                if marker_active != db_active:
                    issues.append("CANONICAL_ACTIVATION_MARKER_DB_STATUS_MISMATCH")
                if canonical_claimed:
                    if marker.get("database") not in {None, "", self.path.name}:
                        issues.append("CANONICAL_ACTIVATION_MARKER_DATABASE_MISMATCH")
                    if marker.get("schema_version") not in {None, SCHEMA_VERSION}:
                        issues.append("CANONICAL_ACTIVATION_MARKER_SCHEMA_MISMATCH")
                    if marker.get("generation") != activation.get("generation"):
                        issues.append("CANONICAL_ACTIVATION_GENERATION_MISMATCH")
                    if marker.get("manifest_id") != activation.get("manifest_id"):
                        issues.append("CANONICAL_ACTIVATION_MANIFEST_MISMATCH")
                    if not manifest:
                        issues.append("CANONICAL_MIGRATION_MANIFEST_MISSING")
                    else:
                        if manifest.get("status") != ACTIVE:
                            issues.append("CANONICAL_MIGRATION_MANIFEST_NOT_ACTIVE")
                        if manifest.get("generation") != activation.get("generation"):
                            issues.append("CANONICAL_MIGRATION_GENERATION_MISMATCH")
                        if marker.get("source_hashes") != manifest.get("source_hashes"):
                            issues.append("CANONICAL_MIGRATION_SOURCE_HASH_MISMATCH")
                        if (
                            manifest.get("contract_version")
                            == MIGRATION_MANIFEST_CONTRACT_VERSION
                        ):
                            if (
                                marker.get("migration_contract_version")
                                != MIGRATION_MANIFEST_CONTRACT_VERSION
                            ):
                                issues.append(
                                    "CANONICAL_MIGRATION_CONTRACT_VERSION_MISMATCH"
                                )
                            if (
                                marker.get("binding_fingerprint")
                                != manifest.get("binding_fingerprint")
                            ):
                                issues.append(
                                    "CANONICAL_MIGRATION_BINDING_FINGERPRINT_MISMATCH"
                                )
                    if projection.get("status") != "OK":
                        issues.append(
                            "CANONICAL_PROJECTION_DIVERGED"
                            if projection.get("status") == PROJECTION_DIVERGED
                            else "CANONICAL_PROJECTION_HEALTH_UNKNOWN"
                        )
                    if marker.get("json_authority") != "PROJECTION_ONLY":
                        issues.append("CANONICAL_JSON_AUTHORITY_MISMATCH")
                    if marker.get("no_json_fallback") is not True:
                        issues.append("CANONICAL_JSON_FALLBACK_POLICY_MISMATCH")
                    if marker.get("paper_only") is not True:
                        issues.append("CANONICAL_PAPER_ONLY_MARKER_MISMATCH")

                issues = list(dict.fromkeys(issues))
                base["issues"] = issues
                base["projection_healthy"] = projection.get("status") == "OK"
                if not canonical_claimed:
                    state = INACTIVE_SHADOW_SQLITE
                    authority = "SHADOW"
                    sqlite_authority = "SHADOW"
                elif not issues:
                    state = ACTIVE_CANONICAL_SQLITE
                    authority = "SQLITE"
                    sqlite_authority = "CANONICAL"
                elif any("INTEGRITY" in code or "METADATA_CORRUPT" in code for code in issues):
                    state = CANONICAL_SQLITE_CORRUPT
                    authority = "SQLITE_FAIL_CLOSED"
                    sqlite_authority = "CANONICAL_FAIL_CLOSED"
                elif any("SCHEMA" in code for code in issues):
                    state = CANONICAL_SCHEMA_MISMATCH
                    authority = "SQLITE_FAIL_CLOSED"
                    sqlite_authority = "CANONICAL_FAIL_CLOSED"
                elif any("OPERATION_IDENTITY" in code for code in issues):
                    state = CANONICAL_OPERATION_IDENTITY_CONFLICT
                    authority = "SQLITE_FAIL_CLOSED"
                    sqlite_authority = "CANONICAL_FAIL_CLOSED"
                elif any("PROJECTION" in code for code in issues):
                    state = CANONICAL_PROJECTION_DIVERGENCE
                    authority = "SQLITE_FAIL_CLOSED"
                    sqlite_authority = "CANONICAL_FAIL_CLOSED"
                elif any(
                    code in {
                        "CANONICAL_ACTIVATION_MARKER_CORRUPT",
                        "CANONICAL_ACTIVATION_MARKER_DB_STATUS_MISMATCH",
                        "CANONICAL_ACTIVATION_MARKER_DATABASE_MISMATCH",
                        "CANONICAL_JSON_AUTHORITY_MISMATCH",
                        "CANONICAL_JSON_FALLBACK_POLICY_MISMATCH",
                        "CANONICAL_PAPER_ONLY_MARKER_MISMATCH",
                    }
                    for code in issues
                ):
                    state = CANONICAL_ACTIVATION_MARKER_MISMATCH
                    authority = "SQLITE_FAIL_CLOSED"
                    sqlite_authority = "CANONICAL_FAIL_CLOSED"
                elif any("GENERATION" in code for code in issues):
                    state = CANONICAL_GENERATION_MISMATCH
                    authority = "SQLITE_FAIL_CLOSED"
                    sqlite_authority = "CANONICAL_FAIL_CLOSED"
                elif any("MIGRATION" in code for code in issues):
                    state = CANONICAL_MIGRATION_MANIFEST_MISMATCH
                    authority = "SQLITE_FAIL_CLOSED"
                    sqlite_authority = "CANONICAL_FAIL_CLOSED"
                elif any(
                    code in {PNL_ACCOUNTING_MISMATCH, ECONOMIC_HISTORY_MISMATCH}
                    for code in issues
                ):
                    state = CANONICAL_MIGRATION_MANIFEST_MISMATCH
                    authority = "SQLITE_FAIL_CLOSED"
                    sqlite_authority = "CANONICAL_FAIL_CLOSED"
                else:
                    state = CANONICAL_ACTIVATION_MARKER_MISMATCH
                    authority = "SQLITE_FAIL_CLOSED"
                    sqlite_authority = "CANONICAL_FAIL_CLOSED"
                ready = state == ACTIVE_CANONICAL_SQLITE
                base.update(
                    {
                        "status": state,
                        "state": state,
                        "authority": authority,
                        "sqlite_authority": sqlite_authority,
                        "active": ready,
                        "ready": ready,
                    }
                )
                return base
        except sqlite3.DatabaseError as exc:
            base.update(
                {
                    "status": CANONICAL_SQLITE_CORRUPT,
                    "state": CANONICAL_SQLITE_CORRUPT,
                    "authority": "SQLITE_FAIL_CLOSED" if marker_active else "SHADOW",
                    "sqlite_authority": "CANONICAL_FAIL_CLOSED" if marker_active else "SHADOW",
                    "canonical_claimed": bool(marker_active),
                    "legacy_writes_blocked": bool(marker_active),
                    "silent_json_fallback": False if marker_active else None,
                    "error": type(exc).__name__,
                    "issues": ["CANONICAL_SQLITE_READ_ONLY_INSPECTION_FAILED"],
                }
            )
            return base
        except OSError as exc:
            base.update(
                {
                    "status": CANONICAL_SQLITE_UNAVAILABLE,
                    "state": CANONICAL_SQLITE_UNAVAILABLE,
                    "authority": "SQLITE_FAIL_CLOSED" if marker_active else "SHADOW",
                    "sqlite_authority": "CANONICAL_FAIL_CLOSED" if marker_active else "SHADOW",
                    "canonical_claimed": bool(marker_active),
                    "legacy_writes_blocked": bool(marker_active),
                    "silent_json_fallback": False if marker_active else None,
                    "error": type(exc).__name__,
                    "issues": ["CANONICAL_SQLITE_UNAVAILABLE"],
                }
            )
            return base

    def require_ready(self) -> None:
        state = self.status()
        if not state.get("active"):
            raise CanonicalStoreError("CANONICAL_STORE_NOT_ACTIVE")
        if not state.get("projection_healthy"):
            raise CanonicalStoreError("CANONICAL_PROJECTION_DIVERGED")

    def require_active(self) -> None:
        state = self.status()
        activation = state.get("activation") if isinstance(state.get("activation"), dict) else {}
        if activation.get("status") != ACTIVE:
            raise CanonicalStoreError("CANONICAL_STORE_NOT_ACTIVE")
        if state.get("status") not in {
            ACTIVE_CANONICAL_SQLITE,
            CANONICAL_PROJECTION_DIVERGENCE,
        }:
            raise CanonicalStoreError(
                str(state.get("status") or "CANONICAL_STORE_NOT_ACTIVE")
            )

    def execution_snapshot(self) -> dict[str, list[dict[str, Any]]]:
        """Read canonical order/position payloads with typed lifecycle fields."""
        self.require_ready()
        return self._execution_snapshot_unchecked()

    def operational_execution_snapshot(self) -> dict[str, Any]:
        """Read canonical orders and positions while projection is pending/divergent."""
        self.require_active()
        state = self.status(run_integrity_check=False)
        payload = self._execution_snapshot_unchecked()
        with self.connection() as conn:
            revision = self._revision(conn)
        return {
            "authority": "CANONICAL_SQLITE",
            "source_db_revision": revision,
            "projection_healthy": bool(state.get("projection_healthy")),
            "projection_status": state.get("status"),
            **payload,
        }

    def _execution_snapshot_unchecked(self) -> dict[str, list[dict[str, Any]]]:
        with self.connection() as conn:
            orders = [
                {**_dict(row["payload_json"]), "order_id": row["order_id"], "status": row["status"]}
                for row in conn.execute("SELECT order_id,status,payload_json FROM orders ORDER BY order_id")
            ]
            positions = [
                {
                    **_dict(row["payload_json"]),
                    "position_id": row["position_id"],
                    "order_id": row["order_id"],
                    "status": row["status"],
                    "_canonical_generation": int(row["generation"]),
                }
                for row in conn.execute(
                    "SELECT position_id,order_id,status,generation,payload_json FROM positions ORDER BY position_id"
                )
            ]
        return {"orders": orders, "positions": positions}

    def operational_economic_snapshot(self) -> dict[str, Any]:
        """Return canonical active positions even if JSON projection diverged."""
        self.require_active()
        state = self.status(run_integrity_check=False)
        with self.connection() as conn:
            revision = self._revision(conn)
            positions = [
                {
                    **_dict(row["payload_json"]),
                    "position_id": row["position_id"],
                    "order_id": row["order_id"],
                    "status": row["status"],
                    "_canonical_generation": int(row["generation"]),
                }
                for row in conn.execute(
                    "SELECT position_id,order_id,status,generation,payload_json "
                    "FROM positions WHERE status IN ('OPEN','EXIT_PENDING') ORDER BY position_id"
                )
            ]
        return {
            "authority": "CANONICAL_SQLITE",
            "source_db_revision": revision,
            "projection_healthy": bool(state.get("projection_healthy")),
            "projection_status": state.get("status"),
            "positions": positions,
            "active_positions_count": len(positions),
        }

    def import_snapshot(
        self,
        snapshot: dict[str, Any],
        manifest: dict[str, Any],
        *,
        source_fence: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        try:
            return self._import_snapshot_transactional(
                snapshot,
                manifest,
                source_fence=source_fence,
            )
        except MigrationConflict as conflict:
            try:
                self._persist_migration_conflict_audit(conflict)
            except (OSError, sqlite3.Error, CanonicalStoreError):
                conflict.evidence = {
                    **conflict.evidence,
                    "audit_persisted": False,
                    "economic_success": False,
                }
            raise

    def _import_snapshot_transactional(
        self,
        snapshot: dict[str, Any],
        manifest: dict[str, Any],
        *,
        source_fence: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        report = reconcile_snapshot(snapshot)
        manifest_id = _text(manifest.get("manifest_id"))

        def reject(code: str, *, category: str | None = None) -> MigrationConflict:
            return MigrationConflict(
                code,
                manifest_id=manifest_id,
                category=category,
            )

        def verify_source_fence() -> None:
            if source_fence is None:
                return
            try:
                source_unchanged = source_fence()
            except Exception as exc:
                raise reject(SOURCE_HASH_CONFLICT) from exc
            if source_unchanged is not True:
                raise reject(SOURCE_HASH_CONFLICT)

        if not manifest_id:
            raise reject(MIGRATION_MANIFEST_CONFLICT)
        if manifest.get("schema_version") != SCHEMA_VERSION:
            raise reject(INVALID_SCHEMA)
        source_hashes = manifest.get("source_hashes")
        if not isinstance(source_hashes, dict) or source_hashes != report["source_hashes"]:
            raise reject(SOURCE_HASH_CONFLICT)
        if _text(manifest.get("source_generation")) != _text(
            report["source"].get("source_generation")
        ):
            raise reject(GENERATION_CONFLICT)
        if _text(manifest.get("canonical_generation")) != report["generation"]:
            raise reject(GENERATION_CONFLICT)
        raw_source_file_hashes = manifest.get("source_file_hashes")
        raw_source_manifest_digest = manifest.get("source_manifest_digest")
        if not isinstance(raw_source_file_hashes, dict):
            raise reject(SOURCE_HASH_CONFLICT)
        source_file_hashes = {
            _text(path): _text(digest)
            for path, digest in sorted(
                raw_source_file_hashes.items(), key=lambda row: str(row[0])
            )
        }
        source_manifest_digest = _text(raw_source_manifest_digest)
        if (
            not source_file_hashes
            or any(not path or not digest for path, digest in source_file_hashes.items())
            or not source_manifest_digest
            or source_manifest_digest != _text(manifest.get("source_generation"))
        ):
            raise reject(SOURCE_HASH_CONFLICT)

        marker = _read_activation_marker(self.path.parent)
        with self._tx() as conn:
            activation = _dict(
                (
                    conn.execute(
                        "SELECT value_json FROM metadata WHERE key='activation'"
                    ).fetchone()
                    or ["{}"]
                )[0]
            )
            existing = conn.execute(
                "SELECT manifest_id,source_hashes_json,generation,status,report_json "
                "FROM migration_manifests WHERE manifest_id=? OR generation=? "
                "ORDER BY manifest_id",
                (manifest_id, report["generation"]),
            ).fetchall()
            if existing:
                exact = len(existing) == 1 and existing[0]["manifest_id"] == manifest_id
                stored_report = _dict(existing[0]["report_json"]) if exact else {}
                exact = bool(
                    exact
                    and _dict(existing[0]["source_hashes_json"]) == source_hashes
                    and existing[0]["generation"] == report["generation"]
                    and stored_report.get("source_generation")
                    == _text(manifest.get("source_generation"))
                    and stored_report.get("source_hashes") == source_hashes
                    and stored_report.get("canonical_generation") == report["generation"]
                    and stored_report.get("source_file_hashes", {})
                    == source_file_hashes
                    and stored_report.get("source_manifest_digest", "")
                    == source_manifest_digest
                    and stored_report.get("source_record_fingerprints")
                    == {
                        key: _fingerprint(report["source"].get(key))
                        for key in _MIGRATION_SNAPSHOT_FIELDS
                    }
                )
                diagnostics = self._migration_manifest_diagnostics(conn, manifest_id)
                if exact and diagnostics.get("status") == "OK":
                    expected_activation = {
                        "status": existing[0]["status"],
                        "generation": report["generation"],
                        "manifest_id": manifest_id,
                    }
                    if activation != expected_activation:
                        raise reject(
                            ACTIVE_AUTHORITY_REIMPORT_BLOCKED
                            if existing[0]["status"] == ACTIVE
                            else MIGRATION_MANIFEST_CONFLICT
                        )
                    if existing[0]["status"] == ACTIVE:
                        expected_marker = {
                            "status": ACTIVE,
                            "manifest_id": manifest_id,
                            "generation": report["generation"],
                            "source_hashes": source_hashes,
                            "database": self.path.name,
                            "schema_version": SCHEMA_VERSION,
                            "paper_only": True,
                            "json_authority": "PROJECTION_ONLY",
                            "no_json_fallback": True,
                            "migration_contract_version": MIGRATION_MANIFEST_CONTRACT_VERSION,
                            "binding_fingerprint": stored_report.get(
                                "binding_fingerprint"
                            ),
                        }
                        if marker != expected_marker:
                            raise reject(ACTIVE_AUTHORITY_REIMPORT_BLOCKED)
                    elif marker:
                        raise reject(MIGRATION_MANIFEST_CONFLICT)
                    verify_source_fence()
                    return {
                        "status": IDEMPOTENT_MIGRATION_REPLAY,
                        "manifest_id": manifest_id,
                        "generation": report["generation"],
                        "binding_fingerprint": diagnostics.get("binding_fingerprint"),
                    }
                if activation.get("status") == ACTIVE or marker.get("status") == ACTIVE:
                    raise reject(ACTIVE_AUTHORITY_REIMPORT_BLOCKED)
                raise reject(MIGRATION_MANIFEST_CONFLICT)

            economic_rows = sum(
                int(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
                for table in _MIGRATION_CANONICAL_TABLES
            )
            manifest_rows = int(
                conn.execute("SELECT COUNT(*) FROM migration_manifests").fetchone()[0]
            )
            if activation.get("status") == ACTIVE or marker.get("status") == ACTIVE:
                raise reject(ACTIVE_AUTHORITY_REIMPORT_BLOCKED)
            if economic_rows or manifest_rows or activation:
                raise reject(MIGRATION_MANIFEST_CONFLICT)
            if not report["migration_safe"]:
                raise reject(
                    report.get("rejection_code") or MIGRATION_MANIFEST_CONFLICT
                )

            identities: list[tuple[dict[str, Any], dict[str, Any]]] = []
            entry_material: list[
                tuple[
                    dict[str, Any],
                    dict[str, Any],
                    str,
                    str,
                    str,
                    str,
                    dict[str, Any],
                ]
            ] = []
            for order, position in report["pairs"]:
                order = _persisted_json_value(order)
                position = _persisted_json_value(position)
                oid = _text(order.get("order_id"))
                pid = _text(position.get("position_id"))
                imported_key = _text(
                    position.get("entry_idempotency_key")
                    or order.get("entry_idempotency_key")
                )
                entry_intent_id = _text(
                    position.get("entry_intent_id") or order.get("entry_intent_id")
                ) or f"ENTRY-INTENT:{imported_key}"
                imported_identity = _operation_identity(
                    ENTRY_COMMIT,
                    imported_key,
                    order_id=oid,
                    position_id=pid,
                    symbol=position.get("symbol") or order.get("symbol"),
                    side=(
                        position.get("direction")
                        or position.get("side")
                        or order.get("direction")
                        or order.get("side")
                    ),
                    quantity=position.get("quantity", order.get("quantity")),
                    generation=int(position.get("generation") or 0),
                    economic_payload=_entry_economic_payload(order, position),
                )
                claim = self._claim_operation_identity(conn, imported_identity)
                if claim["classification"] != NEW_COMMIT:
                    raise reject(MIGRATION_MANIFEST_CONFLICT)
                entry_result = {
                    "status": MIGRATED,
                    "operation_result": NEW_COMMIT,
                    "order_id": oid,
                    "position_id": pid,
                }
                identities.append((imported_identity, entry_result))
                entry_material.append(
                    (
                        order,
                        position,
                        oid,
                        pid,
                        imported_key,
                        entry_intent_id,
                        imported_identity,
                    )
                )

            close_material: list[dict[str, Any]] = []
            for close in report["closed_history"]:
                position = _persisted_json_value(close["position"])
                order = _persisted_json_value(close["order"])
                intent = _persisted_json_value(close["exit_intent"])
                request_payload = _persisted_json_value(intent.get("request_payload") or {})
                request_key = _text(close["request_key"])
                fill_key = _text(close["fill_key"])
                intent_id = _text(intent.get("exit_intent_id"))
                pid = _text(position.get("position_id"))
                oid = _text(position.get("order_id"))
                try:
                    request_generation = int(intent.get("generation")) - 1
                    fill_generation = int(position.get("generation")) - 1
                except (TypeError, ValueError, OverflowError) as exc:
                    raise reject(ECONOMIC_HISTORY_MISMATCH) from exc
                if request_generation < 0 or fill_generation < 0:
                    raise reject(ECONOMIC_HISTORY_MISMATCH)
                request_identity = _operation_identity(
                    EXIT_INTENT,
                    request_key,
                    order_id=oid,
                    position_id=pid,
                    exit_intent_id=intent_id,
                    symbol=position.get("symbol") or order.get("symbol"),
                    side=position.get("direction") or position.get("side"),
                    quantity=position.get("quantity"),
                    generation=request_generation,
                    economic_payload={
                        "reason": _text(intent.get("reason")).upper(),
                        "payload": request_payload,
                    },
                )
                audit = _persisted_json_value(close["execution_audit"])
                raw_audit_payload = (
                    audit.get("payload") if isinstance(audit.get("payload"), dict) else {}
                )
                audit_payload = _persisted_json_value(
                    {
                        **raw_audit_payload,
                        "event": _text(audit.get("event") or audit.get("event_type"))
                        or "POSITION_CLOSED",
                        "position_id": pid,
                        "order_id": oid,
                    }
                )
                fill_identity = _operation_identity(
                    EXIT_FILL,
                    fill_key,
                    order_id=oid,
                    position_id=pid,
                    exit_intent_id=intent_id,
                    symbol=position.get("symbol") or order.get("symbol"),
                    side=position.get("direction") or position.get("side"),
                    quantity=position.get("quantity"),
                    generation=fill_generation,
                    economic_payload={"result": audit_payload},
                )
                for identity in (request_identity, fill_identity):
                    claim = self._claim_operation_identity(conn, identity)
                    if claim["classification"] != NEW_COMMIT:
                        raise reject(MIGRATION_MANIFEST_CONFLICT)
                request_result = {
                    "status": "EXIT_PENDING",
                    "operation_result": NEW_COMMIT,
                    "exit_intent_id": intent_id,
                    "position_id": pid,
                    "generation": request_generation + 1,
                }
                fill_result = {
                    "status": "CLOSED",
                    "operation_result": NEW_COMMIT,
                    "audit_id": _text(audit.get("audit_id")),
                    "position_id": pid,
                    "net_pnl_minor": _money_minor(
                        audit_payload.get("net_pnl", audit_payload.get("pnl"))
                    ),
                }
                identities.extend(
                    [(request_identity, request_result), (fill_identity, fill_result)]
                )
                close_material.append(
                    {
                        **close,
                        "position": position,
                        "order": order,
                        "intent": intent,
                        "request_payload": request_payload,
                        "audit": audit,
                        "audit_payload": audit_payload,
                        "request_identity": request_identity,
                        "fill_identity": fill_identity,
                    }
                )

            conn.execute(
                "INSERT OR REPLACE INTO metadata VALUES('legacy_daily_state',?)",
                (_json(report["source"].get("daily_state") or {}),),
            )
            for (
                order,
                position,
                oid,
                pid,
                imported_key,
                entry_intent_id,
                _identity,
            ) in entry_material:
                conn.execute("INSERT INTO orders VALUES(?,?,?,?,?)", (oid, pid, _text(order.get("candidate_id")), _text(order.get("status")) or "FILLED", _json(order)))
                conn.execute("INSERT INTO positions VALUES(?,?,?,?,?)", (pid, oid, _text(position.get("status")) or "OPEN", int(position.get("generation") or 0), _json(position)))
                conn.execute(
                    "INSERT INTO entry_intents VALUES(?,?,?,?)",
                    (
                        entry_intent_id,
                        imported_key,
                        oid,
                        _json(
                            {
                                "source": "migration",
                                "order": order,
                                "position": position,
                            }
                        ),
                    ),
                )

            for close in close_material:
                intent = close["intent"]
                position = close["position"]
                pid = _text(position.get("position_id"))
                oid = _text(position.get("order_id"))
                intent_id = _text(intent.get("exit_intent_id"))
                conn.execute(
                    "INSERT INTO exit_intents VALUES(?,?,?,?,?,?)",
                    (
                        intent_id,
                        pid,
                        _text(intent.get("idempotency_key")),
                        "FILLED",
                        _text(intent.get("reason")),
                        _json(
                            {
                                "source": "migration",
                                "manifest_id": manifest_id,
                                "request_payload": close["request_payload"],
                                "source_record": intent,
                            }
                        ),
                    ),
                )
                for posting in close["pnl_postings"]:
                    posting = _persisted_json_value(posting)
                    conn.execute(
                        "INSERT INTO pnl_postings VALUES(?,?,?,?,?,?)",
                        (
                            _text(posting.get("posting_id")),
                            _text(posting.get("exit_intent_id")),
                            _text(posting.get("idempotency_key")),
                            _text(posting.get("posting_type")).upper(),
                            int(posting.get("amount_minor")),
                            _json(posting.get("payload") if isinstance(posting.get("payload"), dict) else {}),
                        ),
                    )
                for transition in (
                    close["pending_transition"],
                    close["closed_transition"],
                ):
                    transition = _persisted_json_value(transition)
                    payload = transition.get("payload") if isinstance(transition.get("payload"), dict) else {}
                    payload = {
                        **payload,
                        "event": _text(transition.get("event")),
                        "position_id": pid,
                        "order_id": oid,
                        "idempotency_key": _text(transition.get("idempotency_key")),
                        "generation": transition.get("generation"),
                    }
                    if _text(transition.get("to_state")).upper() == "CLOSED":
                        payload["exit_intent_id"] = intent_id
                    conn.execute(
                        "INSERT INTO transition_events VALUES(?,?,?,?,?,?,?,?)",
                        (
                            _text(transition.get("event_id")),
                            _text(transition.get("aggregate_type")) or "POSITION",
                            _text(transition.get("aggregate_id")) or pid,
                            int(transition.get("sequence")),
                            _text(transition.get("from_state")) or None,
                            _text(transition.get("to_state")),
                            _text(transition.get("idempotency_key")),
                            _json(payload),
                        ),
                    )
                audit = close["audit"]
                conn.execute(
                    "INSERT INTO execution_audit_events VALUES(?,?,?,?)",
                    (
                        _text(audit.get("audit_id")),
                        _text(audit.get("idempotency_key")),
                        _text(audit.get("event_type") or audit.get("event")),
                        _json(close["audit_payload"]),
                    ),
                )

            for identity, result in identities:
                self._complete_operation_identity(conn, identity, result)

            for idx, row in enumerate(report["trade_journal"]):
                event_name = _text(row.get("event")) or "IMPORTED_TRADE_EVENT"
                conn.execute(
                    "INSERT INTO transition_events VALUES(?,?,?,?,?,?,?,?)",
                    (
                        f"IMPORTED-TRADE:{idx}",
                        "TRADE_JOURNAL",
                        str(idx),
                        1,
                        None,
                        event_name,
                        f"IMPORTED-TRADE:{idx}",
                        _json(row),
                    ),
                )
            for idx, row in enumerate(report["audit_log"]):
                event_name = _text(row.get("event")) or "IMPORTED_AUDIT_EVENT"
                source_audit_id = _text(row.get("audit_id"))
                source_key = _text(row.get("idempotency_key"))
                if (
                    source_audit_id
                    and conn.execute(
                        "SELECT 1 FROM execution_audit_events WHERE audit_id=?",
                        (source_audit_id,),
                    ).fetchone()
                ) or (
                    source_key
                    and conn.execute(
                        "SELECT 1 FROM execution_audit_events "
                        "WHERE idempotency_key=? AND event_type=?",
                        (source_key, event_name),
                    ).fetchone()
                ):
                    continue
                conn.execute(
                    "INSERT INTO execution_audit_events VALUES(?,?,?,?)",
                    (
                        f"IMPORTED-AUDIT:{idx}",
                        f"IMPORTED-AUDIT:{idx}",
                        event_name,
                        _json(row),
                    ),
                )
            actual = self._canonical_migration_summary(conn)
            if actual.get("issues"):
                raise reject(actual["issues"][0])
            verify_source_fence()
            stored_report: dict[str, Any] = {
                "contract_version": MIGRATION_MANIFEST_CONTRACT_VERSION,
                "manifest_id": manifest_id,
                "schema_version": SCHEMA_VERSION,
                "source_generation": _text(manifest.get("source_generation")),
                "canonical_generation": report["generation"],
                "source_hashes": source_hashes,
                "source_file_hashes": source_file_hashes,
                "source_manifest_digest": source_manifest_digest,
                "source_record_fingerprints": {
                    key: _fingerprint(report["source"].get(key))
                    for key in _MIGRATION_SNAPSHOT_FIELDS
                },
                "record_counts": actual["record_counts"],
                "record_ids": actual["record_ids"],
                "table_fingerprints": actual["table_fingerprints"],
                "accounting_totals": actual["accounting_totals"],
                "import_result": NEW_MIGRATION_COMMITTED,
                "result_vocabulary": {
                    "exact_replay": IDEMPOTENT_MIGRATION_REPLAY,
                    "manifest_conflict": MIGRATION_MANIFEST_CONFLICT,
                    "active_reimport": ACTIVE_AUTHORITY_REIMPORT_BLOCKED,
                },
                "economic_success": False,
            }
            stored_report["binding_fingerprint"] = _fingerprint(stored_report)
            conn.execute(
                "INSERT INTO migration_manifests VALUES(?,?,?,?,?)",
                (
                    manifest_id,
                    _json(source_hashes),
                    report["generation"],
                    MIGRATED,
                    _json(stored_report),
                ),
            )
            contract_audit = {
                "record_type": "MIGRATION_RESULT_CONTRACT",
                "manifest_id": manifest_id,
                "binding_fingerprint": stored_report["binding_fingerprint"],
                "economic_success": False,
                "committed_result": NEW_MIGRATION_COMMITTED,
                "exact_replay_result": IDEMPOTENT_MIGRATION_REPLAY,
                "conflict_result": MIGRATION_MANIFEST_CONFLICT,
                "active_conflict_result": ACTIVE_AUTHORITY_REIMPORT_BLOCKED,
            }
            conn.execute(
                "INSERT INTO metadata(key,value_json) VALUES(?,?)",
                (
                    f"migration_contract_audit:{stored_report['binding_fingerprint']}",
                    _json(contract_audit),
                ),
            )
            conn.execute("INSERT OR REPLACE INTO metadata VALUES('activation',?)", (_json({"status": MIGRATED, "generation": report["generation"], "manifest_id": manifest_id}),))
            conn.execute(
                "INSERT OR REPLACE INTO metadata VALUES('canonical_revision',?)",
                (_json({"value": INITIAL_CANONICAL_REVISION}),),
            )
            conn.execute(
                "INSERT OR REPLACE INTO metadata VALUES('projection_health',?)",
                (
                    _json(
                        {
                            "status": PENDING_MIGRATION_PROJECTION,
                            "generation": 0,
                            "source_db_revision": 1,
                            "projection_hashes": {},
                        }
                    ),
                ),
            )
        return {
            "status": NEW_MIGRATION_COMMITTED,
            "manifest_id": manifest_id,
            "generation": report["generation"],
            "binding_fingerprint": stored_report["binding_fingerprint"],
        }

    def activate(
        self,
        manifest_id: str,
        source_hashes: dict[str, str],
        *,
        precommit_fence: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        """Activate only a verified imported generation; no JSON fallback exists."""
        manifest_id = _text(manifest_id)
        replay = False
        existing_marker = _read_activation_marker(self.path.parent)
        with self._tx() as conn:
            row = conn.execute(
                "SELECT generation,source_hashes_json,status,report_json "
                "FROM migration_manifests WHERE manifest_id=?",
                (manifest_id,),
            ).fetchone()
            if not row:
                raise CanonicalStoreError("CANONICAL_MIGRATION_MANIFEST_MISSING")
            if _dict(row["source_hashes_json"]) != source_hashes:
                raise CanonicalStoreError("CANONICAL_MIGRATION_SOURCE_HASH_MISMATCH")
            diagnostics = self._migration_manifest_diagnostics(conn, manifest_id)
            if diagnostics.get("status") not in {"OK", "LEGACY_EMPTY_VERIFIED"}:
                raise CanonicalStoreError(
                    (diagnostics.get("issues") or [MIGRATION_MANIFEST_CONFLICT])[0]
                )
            report = _dict(row["report_json"])
            expected_marker = {
                "status": ACTIVE,
                "manifest_id": manifest_id,
                "generation": row["generation"],
                "source_hashes": source_hashes,
                "database": self.path.name,
                "schema_version": SCHEMA_VERSION,
                "paper_only": True,
                "json_authority": "PROJECTION_ONLY",
                "no_json_fallback": True,
            }
            if report.get("contract_version") == MIGRATION_MANIFEST_CONTRACT_VERSION:
                expected_marker["migration_contract_version"] = (
                    MIGRATION_MANIFEST_CONTRACT_VERSION
                )
                expected_marker["binding_fingerprint"] = report.get(
                    "binding_fingerprint"
                )
            # Validate an existing marker before mutating SQLite.  A stale or
            # foreign marker must not turn a failed activation into a partial
            # generation change.
            if existing_marker and existing_marker != expected_marker:
                raise CanonicalStoreError(MIGRATION_MANIFEST_CONFLICT)

            # Recheck the caller-owned maintenance/source fence while the
            # canonical write transaction is held.  The callback must return
            # literal True; exceptions and ambiguous values fail closed before
            # either the manifest or activation metadata can change.
            if precommit_fence is not None:
                try:
                    fence_held = precommit_fence()
                except Exception as exc:
                    raise CanonicalStoreError(SOURCE_HASH_CONFLICT) from exc
                if fence_held is not True:
                    raise CanonicalStoreError(SOURCE_HASH_CONFLICT)

            if row["status"] == ACTIVE:
                activation = _dict(
                    (
                        conn.execute(
                            "SELECT value_json FROM metadata WHERE key='activation'"
                        ).fetchone()
                        or ["{}"]
                    )[0]
                )
                if activation != {
                    "status": ACTIVE,
                    "generation": row["generation"],
                    "manifest_id": manifest_id,
                }:
                    raise CanonicalStoreError(MIGRATION_MANIFEST_CONFLICT)
                replay = True
            elif row["status"] == MIGRATED:
                conn.execute(
                    "UPDATE migration_manifests SET status=? WHERE manifest_id=?",
                    (ACTIVE, manifest_id),
                )
                conn.execute(
                    "INSERT OR REPLACE INTO metadata VALUES('activation',?)",
                    (
                        _json(
                            {
                                "status": ACTIVE,
                                "generation": row["generation"],
                                "manifest_id": manifest_id,
                            }
                        ),
                    ),
                )
            else:
                raise CanonicalStoreError(MIGRATION_MANIFEST_CONFLICT)
        marker = expected_marker
        marker_path = activation_marker_path(self.path.parent)
        if replay:
            # Recover only the narrowly verified crash window where SQLite is
            # already ACTIVE and the bound marker was not written.  A present
            # mismatched marker was rejected before the SQLite transaction.
            if not existing_marker:
                _write_json_atomic(marker_path, marker)
            return {
                "status": IDEMPOTENT_MIGRATION_REPLAY,
                "manifest_id": manifest_id,
                "generation": row["generation"],
                "marker": marker,
            }
        if marker_path.exists():
            existing_marker = _read_activation_marker(self.path.parent)
            if existing_marker != marker:
                raise CanonicalStoreError(MIGRATION_MANIFEST_CONFLICT)
        else:
            _write_json_atomic(marker_path, marker)
        return {
            "status": ACTIVE,
            "manifest_id": manifest_id,
            "generation": row["generation"],
            "marker": marker,
        }

    def initialize_missing_revision(
        self,
        *,
        expected_generation: str,
        expected_manifest_id: str,
        precommit_fence: Callable[[], bool],
    ) -> dict[str, Any]:
        """Initialize only the missing bootstrap revision of a verified active store.

        This explicit maintenance operation never initializes schema and never
        changes economic rows. Its sole write is the same revision-1 metadata
        bootstrap used by ``import_snapshot``.
        """
        if not self.path.is_file():
            return {"status": "CANONICAL_DATABASE_MISSING", "ok": False}
        marker = _read_activation_marker(self.path.parent)
        if (
            marker.get("status") != ACTIVE
            or marker.get("generation") != expected_generation
            or marker.get("manifest_id") != expected_manifest_id
            or marker.get("database") != self.path.name
        ):
            return {"status": "CANONICAL_ACTIVATION_IDENTITY_MISMATCH", "ok": False}

        uri = self.path.resolve().as_uri() + "?mode=rw"
        try:
            conn = sqlite3.connect(
                uri, uri=True, timeout=self.timeout_seconds, isolation_level=None
            )
            conn.row_factory = sqlite3.Row
            conn.execute(f"PRAGMA busy_timeout={int(self.timeout_seconds * 1000)}")
            conn.execute("BEGIN IMMEDIATE")
            try:
                integrity = str(conn.execute("PRAGMA integrity_check").fetchone()[0])
                if integrity != "ok":
                    conn.rollback()
                    return {"status": "CANONICAL_SQLITE_INTEGRITY_FAILED", "ok": False}
                tables = {
                    str(row[0])
                    for row in conn.execute(
                        "SELECT name FROM sqlite_master WHERE type='table'"
                    ).fetchall()
                }
                required = {"metadata", "migration_manifests", "schema_migrations"}
                if not required.issubset(tables):
                    conn.rollback()
                    return {"status": "CANONICAL_SCHEMA_INCOMPATIBLE", "ok": False}
                schema_version = int(
                    conn.execute(
                        "SELECT COALESCE(MAX(version),0) FROM schema_migrations"
                    ).fetchone()[0]
                )
                if schema_version != SCHEMA_VERSION:
                    conn.rollback()
                    return {"status": "CANONICAL_SCHEMA_INCOMPATIBLE", "ok": False}

                activation_row = conn.execute(
                    "SELECT value_json FROM metadata WHERE key='activation'"
                ).fetchone()
                activation = _dict(activation_row[0] if activation_row else None)
                if activation != {
                    "status": ACTIVE,
                    "generation": expected_generation,
                    "manifest_id": expected_manifest_id,
                }:
                    conn.rollback()
                    return {"status": "CANONICAL_ACTIVATION_IDENTITY_MISMATCH", "ok": False}

                manifest_row = conn.execute(
                    "SELECT generation,source_hashes_json,status FROM migration_manifests WHERE manifest_id=?",
                    (expected_manifest_id,),
                ).fetchone()
                if not manifest_row:
                    conn.rollback()
                    return {"status": "CANONICAL_MIGRATION_MANIFEST_MISMATCH", "ok": False}
                try:
                    source_hashes = json.loads(manifest_row["source_hashes_json"])
                except (TypeError, ValueError):
                    conn.rollback()
                    return {"status": "CANONICAL_MIGRATION_MANIFEST_MISMATCH", "ok": False}
                manifest_diagnostics = self._migration_manifest_diagnostics(
                    conn, expected_manifest_id
                )
                if (
                    manifest_row["generation"] != expected_generation
                    or manifest_row["status"] != ACTIVE
                    or source_hashes != marker.get("source_hashes")
                    or manifest_diagnostics.get("status")
                    not in {"OK", "LEGACY_EMPTY_VERIFIED"}
                ):
                    conn.rollback()
                    return {"status": "CANONICAL_MIGRATION_MANIFEST_MISMATCH", "ok": False}

                revision_row = conn.execute(
                    "SELECT value_json FROM metadata WHERE key='canonical_revision'"
                ).fetchone()
                if revision_row:
                    revision = _dict(revision_row[0]).get("value")
                    conn.rollback()
                    if type(revision) is int and revision >= INITIAL_CANONICAL_REVISION:
                        return {
                            "status": "ALREADY_PRESENT",
                            "ok": True,
                            "revision": revision,
                            "integrity_check": integrity,
                        }
                    return {"status": "CANONICAL_REVISION_INVALID", "ok": False}

                try:
                    fence_ok = precommit_fence() is True
                except Exception:
                    fence_ok = False
                if not fence_ok:
                    conn.rollback()
                    return {"status": "MAINTENANCE_FENCE_LOST", "ok": False}

                conn.execute(
                    "INSERT INTO metadata(key,value_json) VALUES('canonical_revision',?)",
                    (_json({"value": INITIAL_CANONICAL_REVISION}),),
                )
                conn.commit()
                return {
                    "status": "REVISION_INITIALIZED",
                    "ok": True,
                    "revision": INITIAL_CANONICAL_REVISION,
                    "integrity_check": integrity,
                }
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()
        except (OSError, sqlite3.Error, CanonicalStoreError) as exc:
            return {
                "status": "CANONICAL_REVISION_RECOVERY_BLOCKED",
                "ok": False,
                "error_type": type(exc).__name__,
            }

    def request_exit(self, position_id: str, reason: str, *, expected_generation: int, idempotency_key: str, payload: dict[str, Any] | None = None, fault: Callable[[str], None] | None = None) -> dict[str, Any]:
        position_id = _text(position_id)
        reason = _text(reason)
        idempotency_key = _text(idempotency_key)
        payload = _persisted_json_value(payload or {})
        conflict: dict[str, Any] | None = None
        committed: dict[str, Any] | None = None
        exit_id = f"EXIT:{idempotency_key}"
        with self._tx() as conn:
            pos = conn.execute(
                "SELECT order_id,status,generation,payload_json FROM positions "
                "WHERE position_id=?",
                (position_id,),
            ).fetchone()
            pos_payload = _dict(pos["payload_json"]) if pos else {}
            identity = _operation_identity(
                EXIT_INTENT,
                idempotency_key,
                order_id=pos["order_id"] if pos else None,
                position_id=position_id,
                exit_intent_id=exit_id,
                symbol=pos_payload.get("symbol"),
                side=pos_payload.get("direction") or pos_payload.get("side"),
                quantity=pos_payload.get("quantity"),
                generation=expected_generation,
                economic_payload={
                    "reason": _text(reason).upper(),
                    "payload": payload,
                },
            )
            claim = self._claim_operation_identity(conn, identity)
            classification = claim["classification"]
            if classification in {IDEMPOTENCY_CONFLICT, GENERATION_CONFLICT}:
                conflict = claim
            elif classification == IDEMPOTENT_REPLAY:
                existing = conn.execute(
                    "SELECT exit_intent_id,status FROM exit_intents "
                    "WHERE idempotency_key=?",
                    (idempotency_key,),
                ).fetchone()
                if not existing:
                    raise CanonicalStoreError("CANONICAL_OPERATION_REPLAY_TARGET_MISSING")
                return {
                    "status": "IDEMPOTENT",
                    "operation_result": IDEMPOTENT_REPLAY,
                    "exit_intent_id": existing["exit_intent_id"],
                    "exit_status": existing["status"],
                    "position_id": identity["position_id"],
                }
            else:
                if not pos or pos["status"] != "OPEN":
                    raise InvalidTransition("POSITION_NOT_OPEN")
                if int(pos["generation"]) != int(expected_generation):
                    raise StaleGeneration("STALE_POSITION_GENERATION")
                conn.execute(
                    "INSERT INTO exit_intents VALUES(?,?,?,?,?,?)",
                    (
                        exit_id,
                        position_id,
                        idempotency_key,
                        "EXIT_PENDING",
                        reason,
                        _json({"request_payload": payload}),
                    ),
                )
                self._fault(fault, "exit_intent_insert")
                pending_payload = {
                    **pos_payload,
                    "status": "EXIT_PENDING",
                    "generation": expected_generation + 1,
                    "exit_reason": reason,
                    "exit_request_id": idempotency_key,
                }
                changed = conn.execute(
                    "UPDATE positions SET status='EXIT_PENDING', generation=generation+1, payload_json=? WHERE position_id=? AND generation=?",
                    (_json(pending_payload), position_id, expected_generation),
                ).rowcount
                if changed != 1:
                    raise StaleGeneration("STALE_POSITION_GENERATION")
                self._fault(fault, "position_exit_pending")
                self._event(conn, "POSITION", position_id, "OPEN", "EXIT_PENDING", f"TRANSITION:{idempotency_key}", {"exit_intent_id": exit_id, "reason": reason})
                self._fault(fault, "transition_event")
                self._advance_revision(conn)
                committed = {
                    "status": "EXIT_PENDING",
                    "operation_result": NEW_COMMIT,
                    "exit_intent_id": exit_id,
                    "position_id": position_id,
                    "generation": expected_generation + 1,
                }
                self._complete_operation_identity(conn, identity, committed)
        if conflict:
            raise OperationIdentityConflict(
                conflict["classification"], conflict["conflict_evidence"]
            )
        return committed or {"status": "UNKNOWN"}

    def commit_entry(self, order: dict[str, Any], position: dict[str, Any], *, idempotency_key: str) -> dict[str, Any]:
        """Atomically record an approved PAPER entry in canonical storage."""
        # A committed entry must remain replayable after a crash before JSON
        # projection.  New economic writes still require healthy projection.
        self.require_active()
        order = _persisted_json_value(order)
        position = _persisted_json_value(position)
        oid = _text(order.get("order_id"))
        pid = _text(position.get("position_id") or oid)
        idempotency_key = _text(idempotency_key)
        if not oid or not pid or not _text(position.get("symbol")):
            raise CanonicalStoreError("CANONICAL_ENTRY_INVALID_PAYLOAD")
        try:
            entry_generation = int(position.get("generation") or 0)
        except (TypeError, ValueError, OverflowError) as exc:
            raise InvalidTransition("CANONICAL_ENTRY_GENERATION_INVALID") from exc
        order_symbol = _text(order.get("symbol")).upper()
        position_symbol = _text(position.get("symbol")).upper()
        order_side = _text(order.get("direction") or order.get("side")).upper()
        position_side = _text(
            position.get("direction") or position.get("side")
        ).upper()
        order_quantity = _normalized_number(order.get("quantity"))
        position_quantity = _normalized_number(position.get("quantity"))
        order_price = _normalized_number(order.get("entry_price"))
        position_price = _normalized_number(position.get("entry_price"))
        if (
            (_text(position.get("order_id")) not in {"", oid})
            or (order_symbol and position_symbol and order_symbol != position_symbol)
            or (order_side and position_side and order_side != position_side)
            or (
                order_quantity
                and position_quantity
                and order_quantity != position_quantity
            )
            or (order_price and position_price and order_price != position_price)
        ):
            raise InvalidTransition("CANONICAL_ENTRY_ENTITY_MISMATCH")
        identity = _operation_identity(
            ENTRY_COMMIT,
            idempotency_key,
            order_id=oid,
            position_id=pid,
            symbol=position.get("symbol") or order.get("symbol"),
            side=(
                position.get("direction")
                or position.get("side")
                or order.get("direction")
                or order.get("side")
            ),
            quantity=position.get("quantity", order.get("quantity")),
            generation=entry_generation,
            economic_payload=_entry_economic_payload(order, position),
        )
        conflict: dict[str, Any] | None = None
        committed: dict[str, Any] | None = None
        with self._tx() as conn:
            claim = self._claim_operation_identity(conn, identity)
            classification = claim["classification"]
            if classification in {IDEMPOTENCY_CONFLICT, GENERATION_CONFLICT}:
                conflict = claim
            elif classification == IDEMPOTENT_REPLAY:
                previous = claim["result"]
                return {
                    "status": "IDEMPOTENT",
                    "operation_result": IDEMPOTENT_REPLAY,
                    "order_id": previous["order_id"],
                    "position_id": previous["position_id"],
                }
            else:
                if entry_generation != 0:
                    raise InvalidTransition("CANONICAL_ENTRY_GENERATION_INVALID")
                projection = _dict(
                    (
                        conn.execute(
                            "SELECT value_json FROM metadata "
                            "WHERE key='projection_health'"
                        ).fetchone()
                        or ["{}"]
                    )[0]
                )
                if projection.get("status") != "OK":
                    raise CanonicalStoreError("CANONICAL_PROJECTION_DIVERGED")
                if conn.execute("SELECT 1 FROM orders WHERE order_id=?", (oid,)).fetchone():
                    raise CanonicalStoreError("CANONICAL_ENTRY_DUPLICATE_ORDER")
                conn.execute("INSERT INTO orders VALUES(?,?,?,?,?)", (oid, pid, _text(order.get("candidate_id")), "FILLED", _json(order)))
                conn.execute("INSERT INTO positions VALUES(?,?,?,?,?)", (pid, oid, "OPEN", 0, _json({**position, "position_id": pid, "status": "OPEN", "generation": 0})))
                conn.execute("INSERT INTO entry_intents VALUES(?,?,?,?)", (f"ENTRY:{idempotency_key}", idempotency_key, oid, _json({"order": order, "position": position})))
                self._event(conn, "POSITION", pid, None, "OPEN", idempotency_key, {"order_id": oid, "entry_intent_id": f"ENTRY:{idempotency_key}"})
                conn.execute("INSERT INTO execution_audit_events VALUES(?,?,?,?)", (f"AUDIT:{idempotency_key}", idempotency_key, "POSITION_OPENED", _json(position)))
                self._advance_revision(conn)
                committed = {
                    "status": "OPEN",
                    "operation_result": NEW_COMMIT,
                    "order_id": oid,
                    "position_id": pid,
                }
                self._complete_operation_identity(conn, identity, committed)
        if conflict:
            raise OperationIdentityConflict(
                conflict["classification"], conflict["conflict_evidence"]
            )
        return committed or {"status": "UNKNOWN"}

    def commit_exit(self, exit_intent_id: str, *, expected_generation: int, result: dict[str, Any], idempotency_key: str, fault: Callable[[str], None] | None = None) -> dict[str, Any]:
        exit_intent_id = _text(exit_intent_id)
        idempotency_key = _text(idempotency_key)
        result = _persisted_json_value(result)
        committed: dict[str, Any] | None = None
        conflict: dict[str, Any] | None = None
        with self._tx() as conn:
            intent = conn.execute(
                "SELECT position_id,status,reason,payload_json FROM exit_intents "
                "WHERE exit_intent_id=?",
                (exit_intent_id,),
            ).fetchone()
            pos = (
                conn.execute(
                    "SELECT order_id,status,generation,payload_json FROM positions "
                    "WHERE position_id=?",
                    (intent["position_id"],),
                ).fetchone()
                if intent
                else None
            )
            pos_payload = _dict(pos["payload_json"]) if pos else {}
            result_entity_mismatch = False
            if pos:
                result_position = _text(result.get("position_id"))
                result_order = _text(result.get("order_id"))
                result_intent = _text(result.get("exit_intent_id"))
                result_symbol = _text(result.get("symbol")).upper()
                result_side = _text(
                    result.get("direction") or result.get("side")
                ).upper()
                result_quantity = _normalized_number(result.get("quantity"))
                canonical_symbol = _text(pos_payload.get("symbol")).upper()
                canonical_side = _text(
                    pos_payload.get("direction") or pos_payload.get("side")
                ).upper()
                canonical_quantity = _normalized_number(pos_payload.get("quantity"))
                result_entity_mismatch = bool(
                    (result_position and result_position != _text(intent["position_id"]))
                    or (result_order and result_order != _text(pos["order_id"]))
                    or (result_intent and result_intent != exit_intent_id)
                    or (
                        result_symbol
                        and canonical_symbol
                        and result_symbol != canonical_symbol
                    )
                    or (result_side and canonical_side and result_side != canonical_side)
                    or (
                        result_quantity
                        and canonical_quantity
                        and result_quantity != canonical_quantity
                    )
                )
            identity = _operation_identity(
                EXIT_FILL,
                idempotency_key,
                order_id=pos["order_id"] if pos else None,
                position_id=intent["position_id"] if intent else None,
                exit_intent_id=exit_intent_id,
                symbol=pos_payload.get("symbol"),
                side=pos_payload.get("direction") or pos_payload.get("side"),
                quantity=pos_payload.get("quantity"),
                generation=expected_generation,
                economic_payload={"result": result},
            )
            claim = self._claim_operation_identity(conn, identity)
            classification = claim["classification"]
            if classification in {IDEMPOTENCY_CONFLICT, GENERATION_CONFLICT}:
                conflict = claim
            elif classification == IDEMPOTENT_REPLAY:
                existing = conn.execute(
                    "SELECT audit_id FROM execution_audit_events "
                    "WHERE idempotency_key=? AND event_type='POSITION_CLOSED'",
                    (idempotency_key,),
                ).fetchone()
                if not existing:
                    raise CanonicalStoreError("CANONICAL_OPERATION_REPLAY_TARGET_MISSING")
                previous = claim["result"]
                return {
                    "status": "IDEMPOTENT",
                    "operation_result": IDEMPOTENT_REPLAY,
                    "audit_id": existing["audit_id"],
                    "position_id": previous["position_id"],
                    "net_pnl_minor": previous["net_pnl_minor"],
                }
            else:
                if result_entity_mismatch:
                    raise InvalidTransition("CANONICAL_EXIT_FILL_ENTITY_MISMATCH")
                if not intent or intent["status"] != "EXIT_PENDING":
                    raise InvalidTransition("EXIT_INTENT_NOT_PENDING")
                if not pos or pos["status"] != "EXIT_PENDING":
                    raise InvalidTransition("POSITION_NOT_EXIT_PENDING")
                if int(pos["generation"]) != int(expected_generation):
                    raise StaleGeneration("STALE_POSITION_GENERATION")
                gross, charges, net = _validate_exit_fill_result(
                    result=result,
                    position_payload=pos_payload,
                )
                for typ, amount in (("GROSS_REALIZED", gross), ("PAPER_CHARGES", charges), ("NET_REALIZED", net)):
                    conn.execute("INSERT INTO pnl_postings VALUES(?,?,?,?,?,?)", (f"PNL:{exit_intent_id}:{typ}", exit_intent_id, f"PNL:{exit_intent_id}:{typ}", typ, amount, _json(result)))
                    self._fault(fault, f"pnl_{typ.lower()}")
                order = conn.execute("SELECT payload_json FROM orders WHERE order_id=?", (pos["order_id"],)).fetchone()
                if not order:
                    raise InvalidTransition("ORDER_NOT_FOUND")
                closed_position = {
                    **pos_payload,
                    **result,
                    "status": "CLOSED",
                    "generation": expected_generation + 1,
                }
                conn.execute("UPDATE positions SET status='CLOSED',generation=generation+1,payload_json=? WHERE position_id=? AND generation=?", (_json(closed_position), intent["position_id"], expected_generation))
                self._fault(fault, "position_close")
                closed_order = {
                    **_dict(order["payload_json"]),
                    **result,
                    "order_id": pos["order_id"],
                    "status": "CLOSED",
                }
                conn.execute("UPDATE orders SET status='CLOSED',payload_json=? WHERE order_id=?", (_json(closed_order), pos["order_id"]))
                self._fault(fault, "order_close")
                intent_payload = _dict(intent["payload_json"])
                if not isinstance(intent_payload.get("request_payload"), dict):
                    intent_payload = {"request_payload": intent_payload}
                intent_payload["fill_result"] = result
                conn.execute(
                    "UPDATE exit_intents SET status='FILLED',payload_json=? "
                    "WHERE exit_intent_id=?",
                    (_json(intent_payload), exit_intent_id),
                )
                self._event(conn, "POSITION", intent["position_id"], "EXIT_PENDING", "CLOSED", f"TRANSITION:CLOSE:{idempotency_key}", {"exit_intent_id": exit_intent_id})
                self._fault(fault, "transition_close")
                conn.execute("INSERT INTO execution_audit_events VALUES(?,?,?,?)", (f"AUDIT:{idempotency_key}", idempotency_key, "POSITION_CLOSED", _json(result)))
                self._fault(fault, "audit_insert")
                self._fault(fault, "before_commit")
                self._advance_revision(conn)
                committed = {
                    "status": "CLOSED",
                    "operation_result": NEW_COMMIT,
                    "audit_id": f"AUDIT:{idempotency_key}",
                    "position_id": intent["position_id"],
                    "net_pnl_minor": net,
                }
                self._complete_operation_identity(conn, identity, committed)
        if conflict:
            raise OperationIdentityConflict(
                conflict["classification"], conflict["conflict_evidence"]
            )
        self._fault(fault, "after_commit")
        return committed or {"status": "UNKNOWN"}

    def _projection_snapshot(self) -> dict[str, Any]:
        """Read every compatibility artifact from one SQLite snapshot revision."""
        self.require_active()
        with self.connection() as conn:
            conn.execute("BEGIN")
            revision = self._revision(conn)
            envelope = {
                "projection_schema_version": "canonical-execution-json-projection.v2",
                "source_db_revision": revision,
                "json_authority": "PROJECTION_ONLY",
                "paper_only": True,
                "live_order_enabled": False,
                "allow_live_trading": False,
                "real_broker_order_path_called": False,
                "credentials_printed": False,
            }
            orders = [
                {
                    **_dict(row["payload_json"]),
                    "order_id": row["order_id"],
                    "status": row["status"],
                    **envelope,
                }
                for row in conn.execute(
                    "SELECT order_id,status,payload_json FROM orders ORDER BY order_id"
                )
            ]
            positions = [
                {
                    **_dict(row["payload_json"]),
                    "position_id": row["position_id"],
                    "order_id": row["order_id"],
                    "status": row["status"],
                    "generation": int(row["generation"]),
                    **envelope,
                }
                for row in conn.execute(
                    "SELECT position_id,order_id,status,generation,payload_json FROM positions ORDER BY position_id"
                )
            ]
            transitions = [
                {
                    **_dict(row["payload_json"]),
                    "event_id": row["event_id"],
                    "aggregate_type": row["aggregate_type"],
                    "aggregate_id": row["aggregate_id"],
                    "sequence": int(row["sequence"]),
                    "from_state": row["from_state"],
                    "to_state": row["to_state"],
                    "idempotency_key": row["idempotency_key"],
                    **envelope,
                }
                for row in conn.execute(
                    "SELECT event_id,aggregate_type,aggregate_id,sequence,from_state,to_state,idempotency_key,payload_json "
                    "FROM transition_events ORDER BY aggregate_type,aggregate_id,sequence"
                )
            ]
            audits = [
                {
                    **_dict(row["payload_json"]),
                    "audit_id": row["audit_id"],
                    "idempotency_key": row["idempotency_key"],
                    "event_type": row["event_type"],
                    **envelope,
                }
                for row in conn.execute(
                    "SELECT audit_id,idempotency_key,event_type,payload_json FROM execution_audit_events ORDER BY audit_id"
                )
            ]
            daily = _dict(
                (conn.execute("SELECT value_json FROM metadata WHERE key='legacy_daily_state'").fetchone() or ["{}"])[0]
            )
            conn.rollback()
        accounting_date = _text(daily.get("date")) or today_ist()
        daily = authoritative_daily_state_from_positions(daily, positions, accounting_date)
        daily.update({**envelope})
        artifacts = {
            "orders": orders,
            "positions": positions,
            "daily_state": daily,
            "trade_journal": transitions,
            "audit_log": audits,
        }
        hashes = {
            name: hashlib.sha256(_json(value).encode()).hexdigest()
            for name, value in artifacts.items()
        }
        return {**artifacts, "source_db_revision": revision, "projection_hashes": hashes}

    def project(self, writer: Callable[[dict[str, Any]], None]) -> dict[str, Any]:
        snapshot = self._projection_snapshot()
        try:
            writer(snapshot)
        except Exception as exc:
            with self._tx() as conn:
                conn.execute(
                    "INSERT OR REPLACE INTO metadata VALUES('projection_health',?)",
                    (
                        _json(
                            {
                                "status": PROJECTION_DIVERGED,
                                "error": type(exc).__name__,
                                "source_db_revision": snapshot["source_db_revision"],
                            }
                        ),
                    ),
                )
            raise CanonicalStoreError("CANONICAL_PROJECTION_DIVERGED") from exc

        raced = False
        with self._tx() as conn:
            current = _dict(
                (conn.execute("SELECT value_json FROM metadata WHERE key='projection_health'").fetchone() or ["{}"])[0]
            )
            actual_revision = self._revision(conn)
            if actual_revision != snapshot["source_db_revision"]:
                raced = True
                health = {
                    "status": PROJECTION_DIVERGED,
                    "error": "CANONICAL_REVISION_CHANGED_DURING_PROJECTION",
                    "source_db_revision": snapshot["source_db_revision"],
                    "actual_db_revision": actual_revision,
                }
            else:
                health = {
                    "status": "OK",
                    "generation": int(current.get("generation", 0)) + 1,
                    "source_db_revision": snapshot["source_db_revision"],
                    "projection_hashes": snapshot["projection_hashes"],
                }
            conn.execute(
                "INSERT OR REPLACE INTO metadata VALUES('projection_health',?)",
                (_json(health),),
            )
        if raced:
            raise CanonicalStoreError("CANONICAL_PROJECTION_DIVERGED")
        return {
            "status": "PROJECTED",
            "source_db_revision": snapshot["source_db_revision"],
            "projection_hashes": snapshot["projection_hashes"],
        }

    def project_json_compatibility(self) -> dict[str, Any]:
        """Write legacy JSON only after canonical commit and activation."""
        def write(snapshot: dict[str, Any]) -> None:
            with storage.canonical_projection_write_context():
                storage.write_json("orders.json", snapshot["orders"])
                storage.write_json("positions.json", snapshot["positions"])
                storage.write_json("daily_state.json", snapshot["daily_state"])
                storage.write_json("trade_journal.json", snapshot["trade_journal"])
                storage.write_json("audit_log.json", snapshot["audit_log"])
                storage.write_json(
                    "paper_transaction_journal.json",
                    {
                        "status": "COMMITTED",
                        "source_db_revision": snapshot["source_db_revision"],
                        "projection_hashes": snapshot["projection_hashes"],
                        "json_authority": "PROJECTION_ONLY",
                    },
                )
            written = {
                "orders": storage.read_json("orders.json", []),
                "positions": storage.read_json("positions.json", []),
                "daily_state": storage.read_json("daily_state.json", {}),
                "trade_journal": storage.read_json("trade_journal.json", []),
                "audit_log": storage.read_json("audit_log.json", []),
            }
            written_hashes = {
                name: hashlib.sha256(_json(value).encode()).hexdigest()
                for name, value in written.items()
            }
            if written_hashes != snapshot["projection_hashes"]:
                raise CanonicalStoreError("CANONICAL_PROJECTION_VERIFY_FAILED")
        return self.project(write)


def reconcile_snapshot(snapshot: dict[str, Any]) -> dict[str, Any]:
    """Build a deterministic, fail-closed legacy migration plan.

    This is intentionally a pure function.  It never reads the production state
    root and never guesses missing economic history.  The returned ``plan`` is
    consumed only by :meth:`CanonicalExecutionStore.import_snapshot`.
    """

    source = _persisted_json_value(snapshot if isinstance(snapshot, dict) else {})
    hashes = {
        key: hashlib.sha256(_json(source.get(key, None)).encode()).hexdigest()
        for key in _MIGRATION_SNAPSHOT_FIELDS
    }
    generation = hashlib.sha256(_json(hashes).encode()).hexdigest()[:24]
    issue_codes: list[str] = []

    def add(code: str) -> None:
        if code not in issue_codes:
            issue_codes.append(code)

    def rows(key: str, *, missing_is_empty: bool = False) -> list[dict[str, Any]]:
        value = source.get(key)
        if value is None and missing_is_empty:
            return []
        if not isinstance(value, list):
            add(MIGRATION_MANIFEST_CONFLICT)
            return []
        if any(not isinstance(item, dict) for item in value):
            add(MIGRATION_MANIFEST_CONFLICT)
        return [item for item in value if isinstance(item, dict)]

    def duplicates(values: list[str]) -> list[str]:
        return sorted({value for value in values if value and values.count(value) > 1})

    def minor(value: Any) -> int | None:
        if value is None or value == "":
            return None
        try:
            return _money_minor(value)
        except (TypeError, ValueError, OverflowError):
            return None

    def economic_decimal(value: Any) -> Decimal | None:
        if value is None or value == "":
            return None
        try:
            result = Decimal(str(value))
        except (InvalidOperation, TypeError, ValueError):
            return None
        return result if result.is_finite() else None

    def economic_field(record: dict[str, Any], field: str) -> str | Decimal | None:
        if field == "symbol":
            return _text(record.get("symbol")).upper() or None
        if field == "direction":
            return _text(record.get("direction") or record.get("side")).upper() or None
        if field == "exit_price":
            value = record.get("exit_fill_price")
            if value is None or value == "":
                value = record.get("exit_price")
            return economic_decimal(value)
        return economic_decimal(record.get(field))

    def economics_match(
        authoritative: dict[str, Any],
        evidence: dict[str, Any],
        fields: tuple[str, ...],
    ) -> bool:
        if not isinstance(evidence, dict):
            return False
        return all(
            economic_field(authoritative, field) is not None
            and economic_field(authoritative, field) == economic_field(evidence, field)
            for field in fields
        )

    def exit_prices_are_consistent(record: dict[str, Any]) -> bool:
        observed = [
            economic_decimal(record.get(field))
            for field in ("exit_fill_price", "exit_price")
            if record.get(field) is not None and record.get(field) != ""
        ]
        return bool(observed) and all(
            value is not None and value == observed[0] for value in observed
        )

    def quote_matches_exit(
        position: dict[str, Any],
        container: dict[str, Any],
        field: str,
    ) -> bool:
        quote = container.get(field) if isinstance(container, dict) else None
        return bool(
            isinstance(quote, dict)
            and economic_field(position, "exit_price") is not None
            and economic_decimal(quote.get("price"))
            == economic_field(position, "exit_price")
        )

    orders = rows("orders")
    positions = rows("positions")
    empty_economic_source = not orders and not positions
    exit_intents = rows("exit_intents", missing_is_empty=empty_economic_source)
    pnl_postings = rows("pnl_postings", missing_is_empty=empty_economic_source)
    transitions = rows("transition_events", missing_is_empty=empty_economic_source)
    execution_audits = rows(
        "execution_audit_events", missing_is_empty=empty_economic_source
    )
    trade_journal = rows("trade_journal", missing_is_empty=True)
    audit_log = rows("audit_log", missing_is_empty=True)
    daily = source.get("daily_state")
    if not isinstance(daily, dict):
        daily = {}
        add(MIGRATION_MANIFEST_CONFLICT)
    exit_commit_journal = source.get("exit_commit_journal")
    if exit_commit_journal is None and empty_economic_source:
        exit_commit_journal = {}
    elif not isinstance(exit_commit_journal, dict):
        exit_commit_journal = {}
        add(MIGRATION_MANIFEST_CONFLICT)

    order_ids = [_text(row.get("order_id")) for row in orders]
    position_ids = [_text(row.get("position_id")) for row in positions]
    duplicate_orders = duplicates(order_ids)
    duplicate_positions = duplicates(position_ids)
    if duplicate_orders:
        add(DUPLICATE_ORDER_ID)
    if duplicate_positions:
        add(DUPLICATE_POSITION_ID)
    if any(not value for value in order_ids + position_ids):
        add(MIGRATION_MANIFEST_CONFLICT)

    orders_by_id = {
        _text(row.get("order_id")): row
        for row in orders
        if _text(row.get("order_id"))
    }
    positions_by_id = {
        _text(row.get("position_id")): row
        for row in positions
        if _text(row.get("position_id"))
    }
    positions_by_order: dict[str, list[dict[str, Any]]] = {}
    for position in positions:
        positions_by_order.setdefault(_text(position.get("order_id")), []).append(position)

    orphan_orders: list[str] = []
    orphan_positions: list[str] = []
    pairs: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for order in orders:
        oid = _text(order.get("order_id"))
        linked = positions_by_order.get(oid, [])
        if len(linked) != 1:
            orphan_orders.append(oid or "MISSING_ORDER_ID")
            continue
        position = linked[0]
        pid = _text(position.get("position_id"))
        if not pid or _text(order.get("position_id")) != pid:
            add(ECONOMIC_HISTORY_MISMATCH)
        pairs.append((order, position))
    for position in positions:
        pid = _text(position.get("position_id"))
        oid = _text(position.get("order_id"))
        if not oid or oid not in orders_by_id:
            orphan_positions.append(pid or "MISSING_POSITION_ID")
    if orphan_orders:
        add(ORPHAN_ORDER)
    if orphan_positions:
        add(ORPHAN_POSITION)

    entry_keys: list[str] = []
    for order, position in pairs:
        if not economics_match(
            position,
            order,
            ("symbol", "direction", "quantity", "entry_price", "exit_price"),
        ) or not all(
            exit_prices_are_consistent(record) for record in (order, position)
        ):
            add(ECONOMIC_HISTORY_MISMATCH)
        order_entry_key = _text(order.get("entry_idempotency_key"))
        position_entry_key = _text(position.get("entry_idempotency_key"))
        if (
            not order_entry_key
            or not position_entry_key
            or order_entry_key != position_entry_key
        ):
            add(ECONOMIC_HISTORY_MISMATCH)
        else:
            entry_keys.append(order_entry_key)
    if duplicates(entry_keys):
        add(ECONOMIC_HISTORY_MISMATCH)

    open_positions = sum(_text(row.get("status")).upper() == "OPEN" for row in positions)
    pending_exits = sum(_text(row.get("status")).upper() == "EXIT_PENDING" for row in positions)
    unresolved_positions = [
        _text(row.get("order_id") or row.get("position_id"))
        for row in positions
        if _text(row.get("status")).upper() in {"OPEN", "EXIT_PENDING"}
        and not (
            _text(row.get("symbol"))
            and _text(row.get("direction") or row.get("side"))
        )
    ]
    if any(
        _text(row.get("status")).upper() in {"OPEN", "EXIT_PENDING", "PENDING_ENTRY"}
        for row in positions
    ):
        add(ECONOMIC_HISTORY_MISMATCH)
    force_closed_history = any(
        _text(row.get("status")).upper() == "FORCE_CLOSED" for row in positions
    )
    if force_closed_history:
        add(ECONOMIC_HISTORY_MISMATCH)

    intent_ids = [_text(row.get("exit_intent_id")) for row in exit_intents]
    intent_keys = [_text(row.get("idempotency_key")) for row in exit_intents]
    posting_ids = [_text(row.get("posting_id")) for row in pnl_postings]
    posting_keys = [_text(row.get("idempotency_key")) for row in pnl_postings]
    transition_ids = [_text(row.get("event_id")) for row in transitions]
    transition_keys = [_text(row.get("idempotency_key")) for row in transitions]
    audit_ids = [_text(row.get("audit_id")) for row in execution_audits]
    audit_keys = [_text(row.get("idempotency_key")) for row in execution_audits]
    if (
        duplicates(intent_ids)
        or duplicates(intent_keys)
        or any(not value for value in intent_ids + intent_keys)
    ):
        add(ECONOMIC_HISTORY_MISMATCH)
    if duplicates(posting_ids) or duplicates(posting_keys) or any(
        not value for value in posting_ids + posting_keys
    ):
        add(PNL_ACCOUNTING_MISMATCH)
    if (
        duplicates(transition_ids)
        or duplicates(transition_keys)
        or any(not value for value in transition_ids + transition_keys)
    ):
        add(ECONOMIC_HISTORY_MISMATCH)
    if (
        duplicates(audit_ids)
        or duplicates(audit_keys)
        or any(not value for value in audit_ids + audit_keys)
    ):
        add(ECONOMIC_HISTORY_MISMATCH)

    transition_sequences: dict[tuple[str, str], set[int]] = {}
    for transition in transitions:
        aggregate_type = _text(transition.get("aggregate_type")).upper()
        aggregate_id = _text(transition.get("aggregate_id"))
        sequence_value = transition.get("sequence")
        generation_value = transition.get("generation")
        if (
            not isinstance(sequence_value, int)
            or isinstance(sequence_value, bool)
            or not isinstance(generation_value, int)
            or isinstance(generation_value, bool)
        ):
            add(ECONOMIC_HISTORY_MISMATCH)
            continue
        sequence = sequence_value
        transition_generation = generation_value
        if (
            aggregate_type != "POSITION"
            or not aggregate_id
            or aggregate_id not in positions_by_id
            or sequence <= 0
            or transition_generation <= 0
        ):
            add(ECONOMIC_HISTORY_MISMATCH)
        sequence_key = (aggregate_type, aggregate_id)
        seen_sequences = transition_sequences.setdefault(sequence_key, set())
        if sequence in seen_sequences:
            add(ECONOMIC_HISTORY_MISMATCH)
        seen_sequences.add(sequence)

    intents_by_position: dict[str, list[dict[str, Any]]] = {}
    for row in exit_intents:
        intents_by_position.setdefault(_text(row.get("position_id")), []).append(row)
    postings_by_intent: dict[str, list[dict[str, Any]]] = {}
    for row in pnl_postings:
        postings_by_intent.setdefault(_text(row.get("exit_intent_id")), []).append(row)
    transitions_by_position: dict[str, list[dict[str, Any]]] = {}
    for row in transitions:
        transitions_by_position.setdefault(
            _text(row.get("aggregate_id") or row.get("position_id")), []
        ).append(row)
    audits_by_position: dict[str, list[dict[str, Any]]] = {}
    for row in execution_audits:
        payload = row.get("payload") if isinstance(row.get("payload"), dict) else {}
        audits_by_position.setdefault(
            _text(row.get("position_id") or payload.get("position_id")), []
        ).append(row)

    posted_raw = daily.get("posted_exit_idempotency_keys")
    if not isinstance(posted_raw, list):
        posted_raw = []
        if positions:
            add(PNL_ACCOUNTING_MISMATCH)
    posted_keys = [_text(value) for value in posted_raw]
    if duplicates(posted_keys) or any(not value for value in posted_keys):
        add(PNL_ACCOUNTING_MISMATCH)

    closed_history: list[dict[str, Any]] = []
    consumed_intents: set[str] = set()
    consumed_postings: set[str] = set()
    consumed_transitions: set[str] = set()
    consumed_audits: set[str] = set()
    gross_total = charges_total = net_total = 0
    closed_positions = [
        row
        for row in positions
        if _text(row.get("status")).upper() == "CLOSED"
    ]
    for position in closed_positions:
        pid = _text(position.get("position_id"))
        oid = _text(position.get("order_id"))
        order = orders_by_id.get(oid)
        request_key = _text(position.get("exit_request_id"))
        required_position = (
            _text(position.get("symbol"))
            and _text(position.get("direction") or position.get("side"))
            and position.get("quantity") not in {None, ""}
            and position.get("entry_price") not in {None, ""}
            and (position.get("exit_fill_price") not in {None, ""} or position.get("exit_price") not in {None, ""})
            and request_key
        )
        if not order or not required_position or _text(order.get("status")).upper() not in {"CLOSED", "EXITED", "COMPLETE"}:
            add(ECONOMIC_HISTORY_MISMATCH)
        if not quote_matches_exit(position, position, "exit_quote"):
            add(ECONOMIC_HISTORY_MISMATCH)

        matching_intents = intents_by_position.get(pid, [])
        if len(matching_intents) != 1:
            add(ECONOMIC_HISTORY_MISMATCH)
            continue
        intent = matching_intents[0]
        intent_id = _text(intent.get("exit_intent_id"))
        consumed_intents.add(intent_id)
        if (
            not intent_id
            or _text(intent.get("order_id")) not in {"", oid}
            or _text(intent.get("idempotency_key")) != request_key
            or _text(intent.get("status")).upper() != "FILLED"
            or not isinstance(intent.get("request_payload"), dict)
        ):
            add(ECONOMIC_HISTORY_MISMATCH)
        intent_request = (
            intent.get("request_payload")
            if isinstance(intent.get("request_payload"), dict)
            else {}
        )
        if not quote_matches_exit(
            position, intent_request, "accepted_exit_quote"
        ):
            add(ECONOMIC_HISTORY_MISMATCH)
        intent_generation_value = intent.get("generation")
        position_generation_value = position.get("generation")
        if (
            not isinstance(intent_generation_value, int)
            or isinstance(intent_generation_value, bool)
            or not isinstance(position_generation_value, int)
            or isinstance(position_generation_value, bool)
        ):
            intent_generation = 0
            position_generation = 0
            add(ECONOMIC_HISTORY_MISMATCH)
        else:
            intent_generation = intent_generation_value
            position_generation = position_generation_value
        if intent_generation <= 0 or position_generation <= intent_generation:
            add(ECONOMIC_HISTORY_MISMATCH)

        related_postings = postings_by_intent.get(intent_id, [])
        by_type: dict[str, dict[str, Any]] = {}
        for posting in related_postings:
            posting_type = _text(posting.get("posting_type")).upper()
            if posting_type in by_type:
                add(PNL_ACCOUNTING_MISMATCH)
            by_type[posting_type] = posting
            consumed_postings.add(_text(posting.get("posting_id")))
            posting_payload = (
                posting.get("payload")
                if isinstance(posting.get("payload"), dict)
                else {}
            )
            if not economics_match(
                position,
                posting_payload,
                ("symbol", "direction", "quantity", "entry_price", "exit_price"),
            ) or not quote_matches_exit(position, posting_payload, "exit_quote"):
                add(ECONOMIC_HISTORY_MISMATCH)
        if set(by_type) != {"GROSS_REALIZED", "PAPER_CHARGES", "NET_REALIZED"}:
            add(PNL_ACCOUNTING_MISMATCH)

        expected_gross = minor(position.get("gross_pnl", position.get("pnl")))
        expected_charges = minor(position.get("paper_charges"))
        expected_net = minor(position.get("net_pnl", position.get("pnl")))
        arithmetic_gross = _historical_gross_pnl_minor(position)
        if arithmetic_gross is None or expected_gross != arithmetic_gross:
            add(PNL_ACCOUNTING_MISMATCH)
        if None in {expected_gross, expected_charges, expected_net}:
            add(PNL_ACCOUNTING_MISMATCH)
            expected_gross = expected_gross or 0
            expected_charges = expected_charges or 0
            expected_net = expected_net or 0
        actual_amounts: dict[str, int] = {}
        for posting_type, posting in by_type.items():
            try:
                actual_amounts[posting_type] = int(posting.get("amount_minor"))
            except (TypeError, ValueError, OverflowError):
                add(PNL_ACCOUNTING_MISMATCH)
        if actual_amounts != {
            "GROSS_REALIZED": expected_gross,
            "PAPER_CHARGES": expected_charges,
            "NET_REALIZED": expected_net,
        }:
            add(PNL_ACCOUNTING_MISMATCH)
        if expected_gross - expected_charges != expected_net:
            add(PNL_ACCOUNTING_MISMATCH)

        commit = exit_commit_journal.get(request_key)
        if not isinstance(commit, dict) or _text(commit.get("status")).upper() != "COMPLETE":
            add(ECONOMIC_HISTORY_MISMATCH)
            commit = {}
        fill_key = _text(commit.get("fill_idempotency_key"))
        if (
            _text(commit.get("position_id")) not in {"", pid}
            or _text(commit.get("order_id")) not in {"", oid}
            or not economics_match(position, commit, ("exit_price",))
            or not quote_matches_exit(position, commit, "accepted_exit_quote")
            or minor(commit.get("gross_pnl", commit.get("pnl"))) != expected_gross
            or minor(commit.get("paper_charges")) != expected_charges
            or minor(commit.get("net_pnl", commit.get("pnl"))) != expected_net
            or not fill_key
        ):
            add(ECONOMIC_HISTORY_MISMATCH)

        position_transitions = transitions_by_position.get(pid, [])
        pending = next(
            (
                row
                for row in position_transitions
                if _text(row.get("from_state")).upper() == "OPEN"
                and _text(row.get("to_state")).upper() == "EXIT_PENDING"
                and _text(row.get("idempotency_key")) == f"TRANSITION:{request_key}"
                and _text(row.get("aggregate_type")).upper() == "POSITION"
                and _text(row.get("aggregate_id")) == pid
                and row.get("generation") == intent_generation
            ),
            None,
        )
        closed = next(
            (
                row
                for row in position_transitions
                if _text(row.get("from_state")).upper() == "EXIT_PENDING"
                and _text(row.get("to_state")).upper() == "CLOSED"
                and _text(row.get("idempotency_key")) == f"TRANSITION:CLOSE:{fill_key}"
                and _text(row.get("aggregate_type")).upper() == "POSITION"
                and _text(row.get("aggregate_id")) == pid
                and row.get("generation") == position_generation
            ),
            None,
        )
        if not pending or not closed:
            add(ECONOMIC_HISTORY_MISMATCH)
        else:
            pending_payload = (
                pending.get("payload")
                if isinstance(pending.get("payload"), dict)
                else {}
            )
            closed_payload = (
                closed.get("payload")
                if isinstance(closed.get("payload"), dict)
                else {}
            )
            if not quote_matches_exit(
                position, pending_payload, "accepted_exit_quote"
            ):
                add(ECONOMIC_HISTORY_MISMATCH)
            if not economics_match(
                position,
                closed_payload,
                ("symbol", "direction", "quantity", "entry_price", "exit_price"),
            ) or not quote_matches_exit(position, closed_payload, "exit_quote"):
                add(ECONOMIC_HISTORY_MISMATCH)
            try:
                if int(pending.get("sequence")) >= int(closed.get("sequence")):
                    add(ECONOMIC_HISTORY_MISMATCH)
            except (TypeError, ValueError, OverflowError):
                add(ECONOMIC_HISTORY_MISMATCH)
            consumed_transitions.update({_text(pending.get("event_id")), _text(closed.get("event_id"))})

        matching_audits = [
            row
            for row in audits_by_position.get(pid, [])
            if _text(row.get("event_type") or row.get("event")).upper() == "POSITION_CLOSED"
            and _text(row.get("idempotency_key")) == fill_key
        ]
        if len(matching_audits) != 1:
            add(ECONOMIC_HISTORY_MISMATCH)
            audit = {}
        else:
            audit = matching_audits[0]
            consumed_audits.add(_text(audit.get("audit_id")))
            audit_payload = audit.get("payload") if isinstance(audit.get("payload"), dict) else {}
            if (
                _text(audit.get("order_id") or audit_payload.get("order_id")) not in {"", oid}
                or not economics_match(
                    position,
                    audit_payload,
                    ("symbol", "direction", "quantity", "entry_price", "exit_price"),
                )
                or not quote_matches_exit(position, audit_payload, "exit_quote")
                or minor(audit_payload.get("gross_pnl", audit_payload.get("pnl"))) != expected_gross
                or minor(audit_payload.get("paper_charges")) != expected_charges
                or minor(audit_payload.get("net_pnl", audit_payload.get("pnl"))) != expected_net
            ):
                add(ECONOMIC_HISTORY_MISMATCH)

        for journal_row in (*trade_journal, *audit_log):
            journal_payload = (
                journal_row.get("payload")
                if isinstance(journal_row.get("payload"), dict)
                else {}
            )
            journal_position_id = _text(
                journal_row.get("position_id") or journal_payload.get("position_id")
            )
            if journal_position_id != pid or "exit_price" not in journal_payload:
                continue
            if not economics_match(
                position,
                journal_payload,
                ("symbol", "direction", "quantity", "entry_price", "exit_price"),
            ) or (
                "exit_quote" in journal_payload
                and not quote_matches_exit(position, journal_payload, "exit_quote")
            ):
                add(ECONOMIC_HISTORY_MISMATCH)

        if posted_keys.count(request_key) != 1:
            add(PNL_ACCOUNTING_MISMATCH)
        gross_total += expected_gross
        charges_total += expected_charges
        net_total += expected_net
        closed_history.append(
            {
                "order": order,
                "position": position,
                "exit_intent": intent,
                "pnl_postings": related_postings,
                "pending_transition": pending,
                "closed_transition": closed,
                "execution_audit": audit,
                "exit_commit": commit,
                "request_key": request_key,
                "fill_key": fill_key,
            }
        )

    if set(intent_ids) != consumed_intents:
        add(ECONOMIC_HISTORY_MISMATCH)
    if set(posting_ids) != consumed_postings:
        add(PNL_ACCOUNTING_MISMATCH)
    if set(transition_ids) != consumed_transitions:
        add(ECONOMIC_HISTORY_MISMATCH)
    if set(audit_ids) != consumed_audits:
        add(ECONOMIC_HISTORY_MISMATCH)
    if set(posted_keys) != {row["request_key"] for row in closed_history}:
        add(PNL_ACCOUNTING_MISMATCH)

    daily_date = _text(daily.get("date"))
    if daily_date:
        daily_summary = summarize_positions_for_day(closed_positions, daily_date)
        expected_daily = {
            "gross_realized_pnl": _money_minor(daily_summary["gross_realized_pnl"]),
            "paper_charges_total": _money_minor(daily_summary["paper_charges_total"]),
            "net_realized_pnl": _money_minor(daily_summary["net_realized_pnl"]),
            "realized_pnl": _money_minor(daily_summary["realized_pnl"]),
        }
        expected_daily_trades = daily_summary["closed_today"]
    else:
        expected_daily = {
            "gross_realized_pnl": gross_total,
            "paper_charges_total": charges_total,
            "net_realized_pnl": net_total,
            "realized_pnl": net_total,
        }
        expected_daily_trades = len(closed_positions)
    for field, expected in expected_daily.items():
        observed = minor(daily.get(field))
        if observed is None:
            if closed_positions:
                add(PNL_ACCOUNTING_MISMATCH)
        elif observed != expected:
            add(PNL_ACCOUNTING_MISMATCH)
    if daily.get("trades") is not None:
        try:
            if int(daily.get("trades")) != expected_daily_trades:
                add(PNL_ACCOUNTING_MISMATCH)
        except (TypeError, ValueError, OverflowError):
            add(PNL_ACCOUNTING_MISMATCH)

    required_explicit = {"source_generation"}
    if not empty_economic_source:
        required_explicit.update(
            {
                "exit_intents",
                "pnl_postings",
                "transition_events",
                "execution_audit_events",
                "exit_commit_journal",
            }
        )
    if not required_explicit.issubset(source):
        add(MIGRATION_MANIFEST_CONFLICT)

    rejection_priority = (
        DUPLICATE_POSITION_ID,
        DUPLICATE_ORDER_ID,
        ORPHAN_POSITION,
        ORPHAN_ORDER,
        PNL_ACCOUNTING_MISMATCH,
        ECONOMIC_HISTORY_MISMATCH,
        MIGRATION_MANIFEST_CONFLICT,
    )
    rejection_code = (
        ECONOMIC_HISTORY_MISMATCH
        if force_closed_history
        else next((code for code in rejection_priority if code in issue_codes), None)
    )
    pnl_mismatch = PNL_ACCOUNTING_MISMATCH in issue_codes
    return {
        "deterministic": not issue_codes,
        "migration_safe": not issue_codes and not open_positions and not pending_exits,
        "issues": [{"code": code} for code in issue_codes],
        "issue_codes": issue_codes,
        "rejection_code": rejection_code,
        "open_positions": open_positions,
        "pending_exits": pending_exits,
        "order_position_mismatches": [*orphan_orders, *orphan_positions],
        "duplicate_identifiers": {
            "orders": duplicate_orders,
            "positions": duplicate_positions,
        },
        "unresolved_positions": unresolved_positions,
        "pnl_mismatch": pnl_mismatch,
        "source_hashes": hashes,
        "generation": generation,
        "pairs": pairs,
        "closed_history": closed_history,
        "record_counts": {
            "orders": len(orders),
            "positions": len(positions),
            "exit_intents": len(exit_intents),
            "pnl_postings": len(pnl_postings),
            "transition_events": len(transitions),
            "execution_audit_events": len(execution_audits),
        },
        "accounting_totals": {
            "gross_realized_minor": gross_total,
            "paper_charges_minor": charges_total,
            "net_realized_minor": net_total,
        },
        "source": source,
        "trade_journal": trade_journal,
        "audit_log": audit_log,
    }
