from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

from app.canonical_execution_store import (
    ACTIVATION_MARKER_NAME,
    ACTIVE_CANONICAL_SQLITE,
    CANONICAL_PROJECTION_DIVERGENCE,
    CANONICAL_SQLITE_CORRUPT,
    CANONICAL_SQLITE_UNAVAILABLE,
    DATABASE_NAME,
    ECONOMIC_HISTORY_MISMATCH,
    INACTIVE_SHADOW_SQLITE,
    MIGRATION_MANIFEST_CONFLICT,
    NO_SQLITE_CONFIGURED,
    ORPHAN_ORDER,
    ORPHAN_POSITION,
    PNL_ACCOUNTING_MISMATCH,
    SCHEMA_VERSION,
    SOURCE_HASH_CONFLICT,
    CanonicalExecutionStore,
    reconcile_snapshot,
)
from app.pnl_charges import apply_charges_to_pnl


MANDATORY_JSON_FILES: tuple[str, ...] = (
    "orders.json",
    "positions.json",
    "daily_state.json",
    "trade_journal.json",
    "audit_log.json",
)

OPTIONAL_JSON_FILES: tuple[str, ...] = (
    "paper_transaction_journal.json",
    "paper_exit_intents.json",
    "paper_position_transition_events.json",
    "paper_exit_commit_journal.json",
    "paper_pnl_postings.json",
    "position_monitor_owner.json",
    "paper_runtime_lifecycle_lease.json",
    "paper_session_state.json",
    "war_room_paper_auto_approval.json",
    ACTIVATION_MARKER_NAME,
)

SQLITE_FILES: tuple[str, ...] = (
    DATABASE_NAME,
    f"{DATABASE_NAME}-wal",
    f"{DATABASE_NAME}-shm",
)

RELEVANT_STATE_FILES: tuple[str, ...] = MANDATORY_JSON_FILES + OPTIONAL_JSON_FILES + SQLITE_FILES

ACTIVE_POSITION_STATUSES = {"OPEN", "EXIT_PENDING", "PENDING_ENTRY", "UNKNOWN"}
TERMINAL_POSITION_STATUSES = {"CLOSED", "FORCE_CLOSED", "CANCELLED", "STALE_CLEARED"}

READY = "READY_FOR_SEPARATE_MAINTENANCE_WINDOW_ACTIVATION"
READY_CANONICAL_ACTIVE = "READY_CANONICAL_ACTIVE"
BLOCKED_RUNTIME = "BLOCKED_RUNTIME_OR_WRITER_ACTIVE"
BLOCKED_ACTIVE_POSITION = "BLOCKED_OPEN_OR_EXIT_PENDING_POSITION"
BLOCKED_ECONOMIC = "BLOCKED_ECONOMIC_STATE_MISMATCH"
BLOCKED_STORAGE = "BLOCKED_CORRUPT_OR_MISSING_CRITICAL_STATE"
BLOCKED_SCHEMA = "BLOCKED_SCHEMA_OR_MIGRATION_INCOMPATIBILITY"
BLOCKED_PROVENANCE = "BLOCKED_UNRESOLVED_GENERATION_OR_PROVENANCE"
BLOCKED_TOOLING = "BLOCKED_RECONCILIATION_TOOLING_GAP"
INCONCLUSIVE = "INCONCLUSIVE"


@dataclass(frozen=True)
class StateFileFingerprint:
    path: str
    sha256: str
    size: int
    mtime_ns: int

    def as_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "sha256": self.sha256,
            "size": self.size,
            "mtime_ns": self.mtime_ns,
        }


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _json_hash(value: Any) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
    ).hexdigest()


def _text(value: Any) -> str:
    return str(value or "").strip()


def _status(value: Any) -> str:
    return _text(value).upper()


def _money(value: Any) -> float | None:
    if value in {None, ""}:
        return None
    try:
        return round(float(value), 2)
    except Exception:
        return None


def _position_id(position: dict[str, Any]) -> str:
    return _text(position.get("position_id") or position.get("order_id"))


def _event_payload(row: Any) -> dict[str, Any]:
    if not isinstance(row, dict):
        return {}
    payload = row.get("payload")
    if isinstance(payload, dict):
        return {**row, **payload}
    return row


def _explicit_execution_close_audits(rows: list[Any]) -> list[dict[str, Any]]:
    """Keep general audit history separate from typed close-operation evidence."""

    selected: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        payload = row.get("payload") if isinstance(row.get("payload"), dict) else {}
        event_type = _status(
            row.get("event_type")
            or row.get("event")
            or payload.get("event_type")
            or payload.get("event")
        )
        if (
            event_type == "POSITION_CLOSED"
            and _text(row.get("audit_id"))
            and _text(row.get("idempotency_key"))
        ):
            selected.append(row)
    return selected


def _parse_dt(value: Any) -> datetime | None:
    text = _text(value)
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except Exception:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def issue(
    code: str,
    category: str,
    severity: str,
    evidence: dict[str, Any],
    *,
    operator_decision_required: str,
    auto_correctable_future_task: bool = False,
    human_economic_reconciliation_required: bool = False,
    dynamically_proven: bool = True,
) -> dict[str, Any]:
    return {
        "code": code,
        "category": category,
        "severity": severity,
        "evidence": evidence,
        "dynamically_proven": dynamically_proven,
        "operator_decision_required": operator_decision_required,
        "auto_correctable_future_task": auto_correctable_future_task,
        "human_economic_reconciliation_required": human_economic_reconciliation_required,
    }


def sha256_manifest(root: Path, files: tuple[str, ...] = RELEVANT_STATE_FILES) -> list[dict[str, Any]]:
    rows: list[StateFileFingerprint] = []
    for name in sorted(files):
        path = root / name
        if not path.exists() or not path.is_file():
            continue
        data = path.read_bytes()
        stat = path.stat()
        rows.append(
            StateFileFingerprint(
                path=name,
                sha256=_sha256_bytes(data),
                size=stat.st_size,
                mtime_ns=stat.st_mtime_ns,
            )
        )
    return [row.as_dict() for row in rows]


def manifest_digest(manifest: list[dict[str, Any]]) -> str:
    return _json_hash(manifest)


def create_secure_snapshot(
    source_root: Path,
    snapshot_root: Path | None = None,
    *,
    files: tuple[str, ...] = RELEVANT_STATE_FILES,
    after_copy_hook: Callable[[], None] | None = None,
) -> dict[str, Any]:
    source_root = Path(source_root).resolve(strict=False)
    snapshot_root = Path(snapshot_root) if snapshot_root is not None else Path(
        tempfile.mkdtemp(prefix="nse-execution-state-snapshot-", dir=tempfile.gettempdir())
    )
    snapshot_root = snapshot_root.resolve(strict=False)
    snapshot_root.mkdir(parents=True, exist_ok=True)
    os.chmod(snapshot_root, 0o700)

    before = sha256_manifest(source_root, files)
    for entry in before:
        src = source_root / entry["path"]
        dst = snapshot_root / entry["path"]
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        os.chmod(dst, 0o600)
    if after_copy_hook:
        after_copy_hook()
    after = sha256_manifest(source_root, files)
    if before != after:
        return {
            "ok": False,
            "status": "SOURCE_CHANGED_DURING_SNAPSHOT",
            "source_root": str(source_root),
            "snapshot_root": str(snapshot_root),
            "before": before,
            "after": after,
        }
    copied = sha256_manifest(snapshot_root, files)
    if [{k: row[k] for k in ("path", "sha256", "size")} for row in before] != [
        {k: row[k] for k in ("path", "sha256", "size")} for row in copied
    ]:
        return {
            "ok": False,
            "status": "SNAPSHOT_COPY_HASH_MISMATCH",
            "source_root": str(source_root),
            "snapshot_root": str(snapshot_root),
            "before": before,
            "snapshot": copied,
        }
    return {
        "ok": True,
        "status": "SNAPSHOT_STABLE",
        "source_root": str(source_root),
        "snapshot_root": str(snapshot_root),
        "source_manifest": before,
        "snapshot_manifest": copied,
        "source_manifest_digest": manifest_digest(before),
    }


def _load_json_file(root: Path, name: str, expected: type | tuple[type, ...] | None) -> tuple[Any, dict[str, Any] | None]:
    path = root / name
    if not path.exists():
        return None, issue(
            f"MISSING_{name.upper().replace('.', '_')}",
            "storage",
            "BLOCKER" if name in MANDATORY_JSON_FILES else "WARNING",
            {"file": name},
            operator_decision_required="Restore or explicitly declare the state file absent before activation.",
            auto_correctable_future_task=name not in MANDATORY_JSON_FILES,
        )
    try:
        parsed = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        return None, issue(
            f"CORRUPT_{name.upper().replace('.', '_')}",
            "storage",
            "BLOCKER",
            {"file": name, "error_type": type(exc).__name__},
            operator_decision_required="Repair from verified backup or reconcile manually before activation.",
            human_economic_reconciliation_required=name in MANDATORY_JSON_FILES,
        )
    if expected is not None and not isinstance(parsed, expected):
        return parsed, issue(
            f"INVALID_SHAPE_{name.upper().replace('.', '_')}",
            "storage",
            "BLOCKER" if name in MANDATORY_JSON_FILES else "WARNING",
            {"file": name, "expected": getattr(expected, "__name__", str(expected)), "actual": type(parsed).__name__},
            operator_decision_required="Normalize the file shape through a reviewed migration or operator reconciliation.",
            human_economic_reconciliation_required=name in MANDATORY_JSON_FILES,
        )
    return parsed, None


def _load_snapshot(root: Path) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    expectations: dict[str, type | tuple[type, ...] | None] = {
        "orders.json": list,
        "positions.json": list,
        "daily_state.json": dict,
        "trade_journal.json": list,
        "audit_log.json": list,
        "paper_transaction_journal.json": dict,
        "paper_exit_intents.json": list,
        "paper_position_transition_events.json": list,
        "paper_exit_commit_journal.json": dict,
        "paper_pnl_postings.json": list,
        "position_monitor_owner.json": dict,
        "paper_runtime_lifecycle_lease.json": dict,
        "paper_session_state.json": dict,
        "war_room_paper_auto_approval.json": dict,
        ACTIVATION_MARKER_NAME: dict,
    }
    loaded: dict[str, Any] = {}
    issues: list[dict[str, Any]] = []
    for name, expected in expectations.items():
        parsed, err = _load_json_file(root, name, expected)
        key = name.removesuffix(".json")
        if parsed is not None:
            loaded[key] = parsed
        elif name in MANDATORY_JSON_FILES:
            loaded[key] = [] if expected is list else {}
        if err and (name in MANDATORY_JSON_FILES or (root / name).exists()):
            issues.append(err)
    return loaded, issues


def _is_closed_order_status(value: Any) -> bool:
    return _status(value) in {"CLOSED", "FORCE_CLOSED", "EXITED", "COMPLETE"}


def _is_entry_order_status(value: Any) -> bool:
    return _status(value) in {"FILLED", "CLOSED", "EXIT_PENDING", "OPEN", "PENDING_ENTRY"}


def _has_matching_event(rows: list[Any], *, position_id: str, order_id: str, idempotency_key: str, events: set[str]) -> bool:
    for row in rows:
        payload = _event_payload(row)
        if _status(payload.get("event")) not in events:
            continue
        keys = {
            _text(payload.get("position_id")),
            _text(payload.get("order_id")),
            _text(payload.get("idempotency_key")),
        }
        if position_id in keys or order_id in keys or (idempotency_key and idempotency_key in keys):
            return True
    return False


def _recalculate_position_pnl(position: dict[str, Any]) -> dict[str, Any]:
    direction = _status(position.get("direction"))
    qty = int(float(position.get("quantity") or 1))
    entry = float(position.get("entry_price") or 0)
    exit_price = float(position.get("exit_fill_price") or position.get("exit_price") or 0)
    gross = round((exit_price - entry) * qty, 2) if direction == "BUY" else round((entry - exit_price) * qty, 2)
    if position.get("charges_model_version") or position.get("paper_charges") not in {None, ""} or position.get("net_pnl") not in {None, ""}:
        charged = apply_charges_to_pnl(gross, entry, exit_price, qty, direction)
        return {"gross_pnl": charged["gross_pnl"], "paper_charges": charged["paper_charges"], "net_pnl": charged["net_pnl"]}
    return {"gross_pnl": gross, "paper_charges": 0.0, "net_pnl": gross}


def _duplicate_values(values: list[str]) -> list[str]:
    return sorted({value for value in values if value and values.count(value) > 1})


def _canonical_issue_category(code: str) -> str:
    """Map canonical status issues onto reconciliation result categories.

    CanonicalExecutionStore.status() intentionally returns stable issue codes
    rather than reconciliation-specific issue objects.  Keep migration/history
    failures out of the generic schema bucket so callers can distinguish an
    intact SQLite file with invalid economic provenance from a DDL problem.
    """

    normalized = str(code or "").upper()
    if "OPERATION_IDENTITY" in normalized:
        return "transition"
    if "PROJECTION" in normalized:
        return "json_projection"
    if "ORPHAN_ORDER" in normalized or "ORPHAN_POSITION" in normalized:
        return "order_position"
    if "ORDER_POSITION" in normalized:
        return "order_position"
    if any(token in normalized for token in ("PNL", "ACCOUNTING", "POSTING")):
        return "pnl"
    if "AUDIT" in normalized:
        return "audit_journal"
    if "ECONOMIC_HISTORY" in normalized:
        return "transition"
    if "TRANSITION" in normalized or "EXIT_INTENT" in normalized:
        return "transition"
    if any(
        token in normalized
        for token in (
            "MIGRATION",
            "MANIFEST",
            "SOURCE_HASH",
            "ACTIVATION",
            "GENERATION",
            "CLOSED_HISTORY",
        )
    ):
        return "migration_manifest"
    return "schema"


def _is_canonical_migration_issue(code: str) -> bool:
    normalized = str(code or "").upper()
    if normalized in {
        MIGRATION_MANIFEST_CONFLICT,
        ECONOMIC_HISTORY_MISMATCH,
        ORPHAN_ORDER,
        ORPHAN_POSITION,
        PNL_ACCOUNTING_MISMATCH,
        SOURCE_HASH_CONFLICT,
    }:
        return True
    return normalized.startswith("CANONICAL_") and any(
        token in normalized
        for token in (
            "MIGRATION",
            "MANIFEST",
            "SOURCE_HASH",
            "ACTIVATION",
            "GENERATION",
            "CLOSED_HISTORY",
            "ORPHAN_ORDER",
            "ORPHAN_POSITION",
            "PNL",
            "ACCOUNTING",
            "POSTING",
        )
    )


def _canonical_migration_diagnostics(status: dict[str, Any]) -> dict[str, Any]:
    diagnostics: dict[str, Any] = {}
    for key in ("migration_integrity", "migration_accounting"):
        value = status.get(key)
        if isinstance(value, dict):
            diagnostics[key] = value
    return diagnostics


def _canonical_migration_diagnostics_clean(status: dict[str, Any]) -> bool:
    """True only when SQLite explicitly proves imported-history integrity."""

    diagnostics = _canonical_migration_diagnostics(status)
    if not diagnostics:
        return False
    accepted = {"OK", "MATCH", "READY", "VALID", "COMPLETE", "CONSISTENT"}
    for diagnostic in diagnostics.values():
        codes = diagnostic.get("issue_codes", diagnostic.get("issues", []))
        if isinstance(codes, list) and codes:
            return False
        if diagnostic.get("ready") is False:
            return False
        state = _status(diagnostic.get("status") or diagnostic.get("result"))
        if not (
            diagnostic.get("ready") is True
            or state in accepted
            or state.endswith("_OK")
            or state.endswith("_MATCH")
            or state.endswith("_VERIFIED")
        ):
            return False
    return True


def _sanitized_migration_diagnostics(value: Any) -> dict[str, Any]:
    """Return counts/statuses only; never echo imported economic payloads."""

    if not isinstance(value, dict):
        return {}
    safe: dict[str, Any] = {}
    scalar_keys = {
        "contract_version",
        "status",
        "result",
        "ready",
        "schema_version",
        "source_generation",
        "canonical_generation",
        "source_manifest_digest",
        "manifest_id",
        "migration_id",
    }
    count_keys = {
        "counts",
        "record_counts",
        "expected_counts",
        "actual_counts",
        "imported_record_counts",
    }
    for key, item in value.items():
        if key in scalar_keys and isinstance(item, (str, int, float, bool, type(None))):
            safe[key] = item
        elif key in count_keys and isinstance(item, dict):
            safe[key] = {
                str(name): count
                for name, count in item.items()
                if isinstance(count, (int, float)) and not isinstance(count, bool)
            }
        elif key in {"issues", "issue_codes"} and isinstance(item, list):
            safe["issue_codes"] = [str(code) for code in item if isinstance(code, str)]
        elif key in {"migration_integrity", "migration_accounting"} and isinstance(item, dict):
            safe[key] = _sanitized_migration_diagnostics(item)
    return safe


def _sqlite_status(root: Path) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    status = CanonicalExecutionStore(root / DATABASE_NAME).status()
    state = status.get("state")
    issues: list[dict[str, Any]] = []

    # A dormant shadow remains diagnostic.  A future schema or failed
    # integrity check still blocks re-use, but missing v1 tables in an old
    # shadow do not invalidate otherwise coherent JSON migration input.
    if state == INACTIVE_SHADOW_SQLITE:
        if int(status.get("schema_version") or 0) > SCHEMA_VERSION:
            issues.append(issue(
                "SQLITE_SCHEMA_VERSION_INCOMPATIBLE",
                "schema",
                "BLOCKER",
                {
                    "sqlite_schema_version": status.get("schema_version"),
                    "supported_schema_version": SCHEMA_VERSION,
                },
                operator_decision_required="Archive/quarantine this shadow database or upgrade code before reuse.",
            ))
        if status.get("integrity_check") not in {None, "ok", "NOT_RUN"}:
            issues.append(issue(
                "SQLITE_INTEGRITY_CHECK_FAILED",
                "schema",
                "BLOCKER",
                {"integrity_check": status.get("integrity_check")},
                operator_decision_required="Preserve the shadow database for investigation; do not promote it.",
            ))
        # A dormant pre-import SQLite file remains non-authoritative, but a
        # populated migration shadow with explicit history/manifest defects is
        # not safe to reuse or activate.
        for code in status.get("issues") or []:
            if not _is_canonical_migration_issue(str(code)):
                continue
            category = _canonical_issue_category(str(code))
            issues.append(issue(
                str(code),
                category,
                "BLOCKER",
                {
                    "execution_store_state": state,
                    "schema_version": status.get("schema_version"),
                    "generation": status.get("generation"),
                    "activation_manifest": status.get("activation_manifest"),
                    "migration_diagnostics": _sanitized_migration_diagnostics(
                        _canonical_migration_diagnostics(status)
                    ),
                },
                operator_decision_required=(
                    "Reconcile or discard the incomplete migration shadow; do not activate it."
                ),
                human_economic_reconciliation_required=category in {
                    "order_position",
                    "pnl",
                    "transition",
                    "audit_journal",
                },
            ))
        return status, issues

    if state == NO_SQLITE_CONFIGURED:
        return status, issues

    for code in status.get("issues") or []:
        category = _canonical_issue_category(str(code))
        issues.append(issue(
            str(code),
            category,
            "BLOCKER",
            {
                "execution_store_state": state,
                "database": status.get("database"),
                "schema_version": status.get("schema_version"),
                "generation": status.get("generation"),
                "activation_manifest": status.get("activation_manifest"),
                "migration_diagnostics": _sanitized_migration_diagnostics(
                    _canonical_migration_diagnostics(status)
                ),
            },
            operator_decision_required=(
                "Restore/regenerate projections from a verified canonical snapshot under maintenance control."
                if category == "json_projection"
                else (
                    "Reconcile canonical migration provenance and imported history under maintenance control."
                    if category == "migration_manifest"
                    else "Restore or reconcile canonical SQLite and activation metadata under maintenance control."
                )
            ),
            human_economic_reconciliation_required=(
                state in {CANONICAL_SQLITE_UNAVAILABLE, CANONICAL_SQLITE_CORRUPT}
                or category in {"order_position", "pnl", "transition", "audit_journal"}
            ),
        ))
    if state != ACTIVE_CANONICAL_SQLITE and not issues:
        issues.append(issue(
            "CANONICAL_EXECUTION_STORE_NOT_READY",
            "schema",
            "BLOCKER",
            {"execution_store_state": state},
            operator_decision_required="Resolve canonical execution-store readiness before runtime.",
        ))
    return status, issues


def reconcile_snapshot_root(
    snapshot_root: Path,
    *,
    source_manifest: list[dict[str, Any]] | None = None,
    runtime_process_active: bool = False,
) -> dict[str, Any]:
    root = Path(snapshot_root)
    snapshot_manifest = sha256_manifest(root)
    data, issues = _load_snapshot(root)
    if runtime_process_active:
        issues.append(issue(
            "RUNTIME_OR_WRITER_PROCESS_ACTIVE",
            "runtime",
            "BLOCKER",
            {},
            operator_decision_required="Stop runtime/writers and repeat reconciliation during a maintenance window.",
            auto_correctable_future_task=False,
        ))

    orders = data.get("orders") if isinstance(data.get("orders"), list) else []
    positions = data.get("positions") if isinstance(data.get("positions"), list) else []
    daily_state = data.get("daily_state") if isinstance(data.get("daily_state"), dict) else {}
    trade_journal = data.get("trade_journal") if isinstance(data.get("trade_journal"), list) else []
    audit_log = data.get("audit_log") if isinstance(data.get("audit_log"), list) else []
    exit_intents = data.get("paper_exit_intents") if isinstance(data.get("paper_exit_intents"), list) else []
    transition_events = data.get("paper_position_transition_events") if isinstance(data.get("paper_position_transition_events"), list) else []
    exit_commit_journal = data.get("paper_exit_commit_journal") if isinstance(data.get("paper_exit_commit_journal"), dict) else {}
    pnl_postings = data.get("paper_pnl_postings") if isinstance(data.get("paper_pnl_postings"), list) else []

    # Resolve authority before applying legacy-only evidence requirements.  Once
    # SQLite claims canonical authority, compatibility JSON is a projection and
    # raw legacy exit-intent/transition files are no longer authoritative (and
    # are not all projected).  Canonical migration/accounting diagnostics own
    # those checks instead.
    sqlite, sqlite_issues = _sqlite_status(root)
    issues.extend(sqlite_issues)
    canonical_projection_authority = bool(sqlite.get("canonical_claimed"))
    canonical_history_diagnostics_ready = (
        canonical_projection_authority
        and _canonical_migration_diagnostics_clean(sqlite)
    )

    position_ids = [_position_id(p) for p in positions if isinstance(p, dict)]
    order_ids = [_text(o.get("order_id")) for o in orders if isinstance(o, dict)]
    duplicate_positions = _duplicate_values(position_ids)
    duplicate_orders = _duplicate_values(order_ids)
    if duplicate_positions:
        issues.append(issue("DUPLICATE_POSITION_ID", "position", "BLOCKER", {"position_ids": duplicate_positions}, operator_decision_required="Human reconcile duplicate position identities.", human_economic_reconciliation_required=True))
    if duplicate_orders:
        issues.append(issue("DUPLICATE_ORDER_ID", "order_position", "BLOCKER", {"order_ids": duplicate_orders}, operator_decision_required="Human reconcile duplicate order identities.", human_economic_reconciliation_required=True))

    positions_by_order: dict[str, list[dict[str, Any]]] = {}
    positions_by_id: dict[str, dict[str, Any]] = {}
    for position in positions:
        if not isinstance(position, dict):
            continue
        pid = _position_id(position)
        positions_by_id[pid] = position
        positions_by_order.setdefault(_text(position.get("order_id")), []).append(position)
        status = _status(position.get("status"))
        if status not in ACTIVE_POSITION_STATUSES | TERMINAL_POSITION_STATUSES:
            issues.append(issue("UNKNOWN_POSITION_STATUS", "position", "BLOCKER", {"position_id": pid, "status": status}, operator_decision_required="Classify or repair invalid position status before activation.", human_economic_reconciliation_required=True))
        if status in {"OPEN", "EXIT_PENDING"}:
            issues.append(issue(
                f"{status}_POSITION_BLOCKS_ACTIVATION",
                "position",
                "BLOCKER",
                {"position_id": pid, "order_id": position.get("order_id"), "symbol": position.get("symbol")},
                operator_decision_required="Close/reconcile the in-flight position in a separate authorized maintenance process before activation.",
                human_economic_reconciliation_required=True,
            ))
        if status == "OPEN" and any(position.get(k) not in {None, ""} for k in ("exit_time", "closed_at", "exit_price", "exit_fill_price")):
            issues.append(issue("OPEN_POSITION_HAS_FINAL_EXIT_EVIDENCE", "position", "BLOCKER", {"position_id": pid}, operator_decision_required="Human reconcile contradictory open/final-exit state.", human_economic_reconciliation_required=True))
        if status == "EXIT_PENDING" and not canonical_history_diagnostics_ready:
            key = _text(position.get("exit_request_id"))
            matching_intent = any(_text(_event_payload(row).get("idempotency_key")) == key for row in exit_intents)
            matching_commit = key in exit_commit_journal
            if not key or not (matching_intent or matching_commit):
                issues.append(issue("EXIT_PENDING_WITHOUT_REPLAYABLE_INTENT", "transition", "BLOCKER", {"position_id": pid, "idempotency_key": key}, operator_decision_required="Human reconcile pending exit intent before activation.", human_economic_reconciliation_required=True))
        if status in TERMINAL_POSITION_STATUSES and not (position.get("entry_price") not in {None, ""} and position.get("quantity") not in {None, ""}):
            issues.append(issue("CLOSED_POSITION_MISSING_ENTRY_EVIDENCE", "position", "BLOCKER", {"position_id": pid}, operator_decision_required="Human supply or quarantine missing entry evidence.", human_economic_reconciliation_required=True))
        if status in {"CLOSED", "FORCE_CLOSED"} and position.get("exit_price") in {None, ""} and position.get("exit_fill_price") in {None, ""}:
            issues.append(issue("CLOSED_POSITION_MISSING_EXIT_EVIDENCE", "position", "BLOCKER", {"position_id": pid}, operator_decision_required="Human supply or quarantine missing exit evidence.", human_economic_reconciliation_required=True))

    orders_by_id = {oid: order for oid, order in zip(order_ids, [o for o in orders if isinstance(o, dict)]) if oid}
    for order in orders:
        if not isinstance(order, dict):
            continue
        oid = _text(order.get("order_id"))
        linked = positions_by_order.get(oid, [])
        if _is_entry_order_status(order.get("status")) and not linked:
            issues.append(issue("ORPHAN_ORDER", "order_position", "BLOCKER", {"order_id": oid, "status": order.get("status")}, operator_decision_required="Human reconcile order without position.", human_economic_reconciliation_required=True))
        if len(linked) > 1:
            issues.append(issue("ORDER_LINKED_TO_MULTIPLE_POSITIONS", "order_position", "BLOCKER", {"order_id": oid, "position_ids": [_position_id(p) for p in linked]}, operator_decision_required="Human reconcile order/position cardinality.", human_economic_reconciliation_required=True))
    for position in positions:
        if not isinstance(position, dict):
            continue
        pid = _position_id(position)
        oid = _text(position.get("order_id"))
        order = orders_by_id.get(oid)
        if not order:
            issues.append(issue("ORPHAN_POSITION", "order_position", "BLOCKER", {"position_id": pid, "order_id": oid}, operator_decision_required="Human reconcile position without order.", human_economic_reconciliation_required=True))
            continue
        for field in ("symbol", "quantity", "direction"):
            if _text(position.get(field)) and _text(order.get(field)) and _text(position.get(field)).upper() != _text(order.get(field)).upper():
                issues.append(issue("ORDER_POSITION_FIELD_MISMATCH", "order_position", "BLOCKER", {"position_id": pid, "order_id": oid, "field": field, "position": position.get(field), "order": order.get(field)}, operator_decision_required="Human reconcile conflicting order/position field.", human_economic_reconciliation_required=True))
        if _status(position.get("status")) in {"CLOSED", "FORCE_CLOSED"} and not _is_closed_order_status(order.get("status")):
            issues.append(issue("CLOSED_POSITION_WITHOUT_ORDER_CLOSURE", "order_position", "BLOCKER", {"position_id": pid, "order_id": oid, "order_status": order.get("status")}, operator_decision_required="Human reconcile missing order close evidence.", human_economic_reconciliation_required=True))

    closed_positions = [p for p in positions if isinstance(p, dict) and _status(p.get("status")) in {"CLOSED", "FORCE_CLOSED"}]
    calculated_net = 0.0
    seen_pnl_keys: set[str] = set()
    duplicate_pnl_keys: list[str] = []
    for position in closed_positions:
        pid = _position_id(position)
        key = _text(position.get("exit_request_id") or f"LEGACY:{pid}")
        if key in seen_pnl_keys:
            duplicate_pnl_keys.append(key)
        seen_pnl_keys.add(key)
        recorded = _money(position.get("net_pnl", position.get("pnl")))
        if canonical_history_diagnostics_ready:
            # Canonical postings and the bound migration manifest are the
            # accounting authority.  Reapplying today's charge model to an
            # imported historical fill can change its preserved net P&L.
            if recorded is None:
                issues.append(issue(
                    "CLOSED_POSITION_WITHOUT_PNL",
                    "pnl",
                    "BLOCKER",
                    {"position_id": pid},
                    operator_decision_required="Reconcile the canonical P&L projection with its verified posting history.",
                    human_economic_reconciliation_required=True,
                ))
            else:
                calculated_net = round(calculated_net + recorded, 2)
            continue
        try:
            calc = _recalculate_position_pnl(position)
            calculated_net = round(calculated_net + calc["net_pnl"], 2)
            if recorded is None:
                issues.append(issue("CLOSED_POSITION_WITHOUT_PNL", "pnl", "BLOCKER", {"position_id": pid}, operator_decision_required="Human reconcile missing P&L posting.", human_economic_reconciliation_required=True))
            elif abs(recorded - calc["net_pnl"]) > 0.02:
                issues.append(issue("POSITION_PNL_MISMATCH", "pnl", "BLOCKER", {"position_id": pid, "recorded": recorded, "calculated": calc}, operator_decision_required="Human reconcile P&L mismatch.", human_economic_reconciliation_required=True))
        except Exception as exc:
            issues.append(issue("POSITION_PNL_RECALCULATION_FAILED", "pnl", "BLOCKER", {"position_id": pid, "error_type": type(exc).__name__}, operator_decision_required="Human reconcile position accounting inputs.", human_economic_reconciliation_required=True))
    if duplicate_pnl_keys and not canonical_history_diagnostics_ready:
        issues.append(issue("DUPLICATE_PNL_IDEMPOTENCY_KEY", "pnl", "BLOCKER", {"idempotency_keys": sorted(set(duplicate_pnl_keys))}, operator_decision_required="Human reconcile duplicate P&L key.", human_economic_reconciliation_required=True))
    daily_total = _money(daily_state.get("net_realized_pnl", daily_state.get("realized_pnl")))
    if daily_total is not None and abs(daily_total - calculated_net) > 0.05 and not canonical_history_diagnostics_ready:
        issues.append(issue("DAILY_PNL_MISMATCH", "pnl", "BLOCKER", {"daily_recorded": daily_total, "calculated_from_closed_positions": calculated_net}, operator_decision_required="Human reconcile daily P&L before activation.", human_economic_reconciliation_required=True))

    if not canonical_history_diagnostics_ready:
        exit_keys = [_text(_event_payload(row).get("idempotency_key")) for row in exit_intents]
        duplicate_exit_keys = _duplicate_values(exit_keys)
        if duplicate_exit_keys:
            issues.append(issue("DUPLICATE_EXIT_IDEMPOTENCY_KEY", "transition", "BLOCKER", {"idempotency_keys": duplicate_exit_keys}, operator_decision_required="Human reconcile duplicate exit intents.", human_economic_reconciliation_required=True))
        payloads_by_key: dict[str, str] = {}
        for row in exit_intents:
            payload = _event_payload(row)
            key = _text(payload.get("idempotency_key"))
            if not key:
                continue
            digest = _json_hash(payload)
            if key in payloads_by_key and payloads_by_key[key] != digest:
                issues.append(issue("CONFLICTING_IDEMPOTENCY_KEY_REUSE", "transition", "BLOCKER", {"idempotency_key": key}, operator_decision_required="Human reconcile conflicting idempotency key reuse.", human_economic_reconciliation_required=True))
            payloads_by_key[key] = digest

    for position in closed_positions:
        pid = _position_id(position)
        oid = _text(position.get("order_id"))
        key = _text(position.get("exit_request_id"))
        if not canonical_history_diagnostics_ready:
            has_transition = _has_matching_event(transition_events, position_id=pid, order_id=oid, idempotency_key=key, events={"POSITION_CLOSED"})
            has_audit = _has_matching_event(audit_log, position_id=pid, order_id=oid, idempotency_key=key, events={"POSITION_TRANSITION_OWNER_CLOSED", "POSITION_CLOSED"})
            has_trade = _has_matching_event(trade_journal, position_id=pid, order_id=oid, idempotency_key=key, events={"POSITION_TRANSITION_OWNER_CLOSED", "POSITION_CLOSED"})
            if not has_transition:
                issues.append(issue("STATE_CHANGE_WITHOUT_TRANSITION_EVENT", "transition", "BLOCKER", {"position_id": pid, "order_id": oid, "idempotency_key": key}, operator_decision_required="Human confirm or reconstruct close transition evidence before activation.", human_economic_reconciliation_required=True))
            if not has_audit:
                issues.append(issue("ECONOMIC_CLOSE_WITHOUT_AUDIT_EVENT", "audit_journal", "BLOCKER", {"position_id": pid, "order_id": oid}, operator_decision_required="Human reconcile missing audit evidence before activation.", human_economic_reconciliation_required=True))
            if not has_trade:
                issues.append(issue("ECONOMIC_CLOSE_WITHOUT_TRADE_JOURNAL_EVENT", "audit_journal", "BLOCKER", {"position_id": pid, "order_id": oid}, operator_decision_required="Human reconcile missing trade journal evidence before activation.", human_economic_reconciliation_required=True))
        if _status(position.get("exit_reason")) in {"STOP_LOSS", "STOP_LOSS_GAP", "STOP_LOSS_BREACH_PROTECTION", "TARGET"}:
            quote = position.get("exit_quote") if isinstance(position.get("exit_quote"), dict) else {}
            if not quote.get("evidence_id") and not position.get("exit_quote_evidence_id"):
                issues.append(issue("NORMAL_EXIT_MISSING_QUOTE_EVIDENCE_ID", "transition", "BLOCKER", {"position_id": pid, "exit_reason": position.get("exit_reason")}, operator_decision_required="Human reconcile normal-exit quote evidence identity.", human_economic_reconciliation_required=True))
            if quote.get("fetched_timestamp") and not quote.get("event_timestamp"):
                issues.append(issue("FETCH_TIME_SUBSTITUTED_FOR_EVENT_TIME", "timestamp", "BLOCKER", {"position_id": pid}, operator_decision_required="Human reconcile quote event timestamp before activation.", human_economic_reconciliation_required=True))

    if not canonical_history_diagnostics_ready:
        for row in transition_events:
            payload = _event_payload(row)
            if _status(payload.get("event")) == "POSITION_CLOSED":
                if payload.get("from_state") and _status(payload.get("from_state")) != "EXIT_PENDING":
                    issues.append(issue("INVALID_TRANSITION", "transition", "BLOCKER", {"event": "POSITION_CLOSED", "from_state": payload.get("from_state"), "to_state": payload.get("to_state")}, operator_decision_required="Human reconcile illegal state-machine transition.", human_economic_reconciliation_required=True))
                if payload.get("to_state") and _status(payload.get("to_state")) not in {"CLOSED", "FORCE_CLOSED"}:
                    issues.append(issue("INVALID_TRANSITION", "transition", "BLOCKER", {"event": "POSITION_CLOSED", "from_state": payload.get("from_state"), "to_state": payload.get("to_state")}, operator_decision_required="Human reconcile illegal state-machine transition.", human_economic_reconciliation_required=True))
                pid = _text(payload.get("position_id"))
                oid = _text(payload.get("order_id"))
                if pid not in positions_by_id and oid not in positions_by_order:
                    issues.append(issue("TRANSITION_EVENT_WITHOUT_STATE_CHANGE", "transition", "BLOCKER", {"position_id": pid, "order_id": oid}, operator_decision_required="Human reconcile orphan transition event.", human_economic_reconciliation_required=True))

    source_reference_dt = datetime.now(timezone.utc)
    if source_manifest:
        max_ns = max((int(row.get("mtime_ns") or 0) for row in source_manifest), default=0)
        if max_ns:
            source_reference_dt = datetime.fromtimestamp(max_ns / 1_000_000_000, tz=timezone.utc)
    future_cutoff = source_reference_dt + timedelta(minutes=5)
    for position in positions:
        if not isinstance(position, dict):
            continue
        pid = _position_id(position)
        entry_dt = _parse_dt(position.get("opened_at") or position.get("entry_time") or position.get("created_at"))
        exit_dt = _parse_dt(position.get("closed_at") or position.get("exit_time"))
        if entry_dt and exit_dt and exit_dt < entry_dt:
            issues.append(issue("EXIT_BEFORE_ENTRY", "timestamp", "BLOCKER", {"position_id": pid, "entry_time": entry_dt.isoformat(), "exit_time": exit_dt.isoformat()}, operator_decision_required="Human reconcile impossible timestamp ordering.", human_economic_reconciliation_required=True))
        for field in ("opened_at", "entry_time", "created_at", "closed_at", "exit_time", "exit_quote_event_timestamp"):
            parsed = _parse_dt(position.get(field))
            if parsed and parsed > future_cutoff:
                issues.append(issue("FUTURE_TIMESTAMP", "timestamp", "BLOCKER", {"position_id": pid, "field": field, "timestamp": parsed.isoformat(), "reference": source_reference_dt.isoformat()}, operator_decision_required="Human reconcile future-dated evidence.", human_economic_reconciliation_required=True))
    daily_date = _text(daily_state.get("date"))
    if not canonical_history_diagnostics_ready:
        for position in closed_positions:
            close_dt = _parse_dt(position.get("closed_at") or position.get("exit_time"))
            if daily_date and close_dt and close_dt.date().isoformat() != daily_date and len(closed_positions) == 1:
                issues.append(issue("PNL_DATE_BUCKET_MISMATCH", "timestamp", "BLOCKER", {"position_id": _position_id(position), "daily_state_date": daily_date, "close_date_utc": close_dt.date().isoformat()}, operator_decision_required="Human confirm accounting date bucket before activation.", human_economic_reconciliation_required=True))

    monitor = data.get("position_monitor_owner") if isinstance(data.get("position_monitor_owner"), dict) else {}
    if monitor and _status(monitor.get("status")) == "ACTIVE":
        pid = int(monitor.get("pid") or -1)
        proc_exists = pid > 0 and Path(f"/proc/{pid}").exists()
        issues.append(issue(
            "STALE_OR_ACTIVE_MONITOR_LEASE_RESIDUE",
            "runtime_residue",
            "BLOCKER" if not proc_exists else "WARNING",
            {"owner_id": monitor.get("owner_id"), "pid": pid, "process_exists": proc_exists, "generation": monitor.get("generation")},
            operator_decision_required="Confirm monitor/session residue is historical or stop active owner before activation.",
            auto_correctable_future_task=not proc_exists,
        ))
    session = data.get("paper_session_state") if isinstance(data.get("paper_session_state"), dict) else {}
    if session and _status(session.get("status")) in {"RUNNING", "ACTIVE", "STARTED"}:
        issues.append(issue("STALE_ACTIVE_SESSION_RESIDUE", "runtime_residue", "BLOCKER", {"status": session.get("status"), "session_id": session.get("session_id"), "generation": session.get("generation")}, operator_decision_required="Confirm no active session and close/mark residue in a separate maintenance task.", auto_correctable_future_task=True))
    approval = data.get("war_room_paper_auto_approval") if isinstance(data.get("war_room_paper_auto_approval"), dict) else {}
    if approval and (approval.get("enabled") is True or _status(approval.get("status")) in {"RUNNING", "ACTIVE"}):
        issues.append(issue("STALE_AUTO_APPROVAL_RESIDUE", "runtime_residue", "BLOCKER", {"status": approval.get("status"), "enabled": approval.get("enabled")}, operator_decision_required="Stop/reconcile approval residue before activation.", auto_correctable_future_task=True))

    legacy_snapshot = {
        "source_generation": manifest_digest(source_manifest or snapshot_manifest),
        "orders": orders,
        "positions": positions,
        "daily_state": daily_state,
        "exit_intents": exit_intents,
        "pnl_postings": pnl_postings,
        "transition_events": transition_events,
        "execution_audit_events": _explicit_execution_close_audits(audit_log),
        "exit_commit_journal": exit_commit_journal,
        "trade_journal": trade_journal,
        "audit_log": audit_log,
        "transaction_journal": data.get("paper_transaction_journal", {}),
    }
    simple_report = reconcile_snapshot(legacy_snapshot)
    if not simple_report.get("deterministic") and not canonical_history_diagnostics_ready:
        issues.append(issue(
            "LEGACY_RECONCILE_SNAPSHOT_NON_DETERMINISTIC",
            "json_projection",
            "BLOCKER",
            {
                "order_position_mismatches": simple_report.get("order_position_mismatches"),
                "unresolved_positions": simple_report.get("unresolved_positions"),
                "pnl_mismatch": simple_report.get("pnl_mismatch"),
                "duplicate_identifiers": simple_report.get("duplicate_identifiers"),
            },
            operator_decision_required="Resolve legacy deterministic import blockers before activation.",
            human_economic_reconciliation_required=True,
        ))

    counts = {
        "OPEN": sum(_status(p.get("status")) == "OPEN" for p in positions if isinstance(p, dict)),
        "EXIT_PENDING": sum(_status(p.get("status")) == "EXIT_PENDING" for p in positions if isinstance(p, dict)),
        "CLOSED": sum(_status(p.get("status")) in {"CLOSED", "FORCE_CLOSED"} for p in positions if isinstance(p, dict)),
        "TOTAL_POSITIONS": sum(isinstance(p, dict) for p in positions),
        "TOTAL_ORDERS": sum(isinstance(o, dict) for o in orders),
    }
    categories = {row["category"] for row in issues if row.get("severity") == "BLOCKER"}
    codes = {row["code"] for row in issues if row.get("severity") == "BLOCKER"}
    migration_issue_codes = sorted(
        str(code) for code in codes if _is_canonical_migration_issue(str(code))
    )
    migration_diagnostics = _sanitized_migration_diagnostics(
        _canonical_migration_diagnostics(sqlite)
    )
    if "RUNTIME_OR_WRITER_PROCESS_ACTIVE" in codes:
        verdict = BLOCKED_RUNTIME
    elif counts["OPEN"] or counts["EXIT_PENDING"]:
        verdict = BLOCKED_ACTIVE_POSITION
    elif categories & {"storage"}:
        verdict = BLOCKED_STORAGE
    elif categories & {"schema"}:
        verdict = BLOCKED_SCHEMA
    elif categories & {"runtime_residue", "json_projection", "migration_manifest"}:
        verdict = BLOCKED_PROVENANCE
    elif categories & {"position", "order_position", "pnl", "transition", "audit_journal", "timestamp"}:
        verdict = BLOCKED_ECONOMIC
    else:
        verdict = (
            READY_CANONICAL_ACTIVE
            if sqlite.get("state") == ACTIVE_CANONICAL_SQLITE
            else READY
        )

    return {
        "report_schema_version": "execution-state-reconciliation.v1",
        "primary_verdict": verdict,
        "ready": verdict in {READY, READY_CANONICAL_ACTIVE},
        "position_counts": counts,
        "order_position": {
            "orphan_orders": [row["evidence"] for row in issues if row["code"] in {"ORPHAN_ORDER", "CANONICAL_ORPHAN_ORDER"}],
            "orphan_positions": [row["evidence"] for row in issues if row["code"] in {"ORPHAN_POSITION", "CANONICAL_ORPHAN_POSITION"}],
            "result": "MATCH" if not any(row["category"] == "order_position" and row["severity"] == "BLOCKER" for row in issues) else "BLOCKED",
        },
        "pnl": {
            "calculated_closed_position_net_pnl": calculated_net,
            "daily_recorded_pnl": daily_total,
            "result": "MATCH" if not any(row["category"] == "pnl" and row["severity"] == "BLOCKER" for row in issues) else "BLOCKED",
        },
        "transition_idempotency": {
            "exit_intent_count": len(exit_intents),
            "transition_event_count": len(transition_events),
            "result": "MATCH" if not any(row["category"] == "transition" and row["severity"] == "BLOCKER" for row in issues) else "BLOCKED",
        },
        "audit_journal": {
            "audit_events": len(audit_log),
            "trade_events": len(trade_journal),
            "result": "MATCH" if not any(row["category"] == "audit_journal" and row["severity"] == "BLOCKER" for row in issues) else "BLOCKED",
        },
        "timestamp_date": {
            "result": "MATCH" if not any(row["category"] == "timestamp" and row["severity"] == "BLOCKER" for row in issues) else "BLOCKED",
        },
        "storage": {
            "result": "MATCH" if not any(row["category"] == "storage" and row["severity"] == "BLOCKER" for row in issues) else "BLOCKED",
        },
        "execution_store": {
            "backend": "SQLITE" if sqlite.get("database_present") else "NONE",
            "sqlite_authority": sqlite.get("sqlite_authority"),
            "canonical_sqlite": sqlite,
        },
        "runtime_residue": {
            "result": "MATCH" if not any(row["category"] == "runtime_residue" and row["severity"] == "BLOCKER" for row in issues) else "BLOCKED",
        },
        "migration_integrity": {
            "result": (
                "BLOCKED"
                if migration_issue_codes
                else "MATCH"
                if canonical_history_diagnostics_ready
                else "NOT_APPLICABLE"
            ),
            "issue_codes": migration_issue_codes,
            "diagnostics": migration_diagnostics,
        },
        "source_hashes": {row["path"]: row["sha256"] for row in (source_manifest or snapshot_manifest)},
        "source_manifest_digest": manifest_digest(source_manifest or snapshot_manifest),
        "snapshot_manifest_digest": manifest_digest(snapshot_manifest),
        "canonical_generation_candidate": _json_hash({row["path"]: row["sha256"] for row in (source_manifest or snapshot_manifest)})[:24],
        "existing_migration_report": {
            "deterministic": simple_report.get("deterministic"),
            "generation": simple_report.get("generation"),
            "open_positions": simple_report.get("open_positions"),
            "pending_exits": simple_report.get("pending_exits"),
        },
        "issues": issues,
        "human_economic_reconciliation_required": any(row.get("human_economic_reconciliation_required") for row in issues if row.get("severity") == "BLOCKER"),
        "fresh_canonical_generation_recommended": sqlite.get("state") != ACTIVE_CANONICAL_SQLITE,
        "migration_apply_performed": False,
        "canonical_activation_performed": False,
    }


def _default_report_roots() -> tuple[Path, ...]:
    roots = [
        Path("/root/nse-trading-engine-backups"),
        Path(tempfile.gettempdir()),
    ]
    return tuple(root.resolve() for root in roots if root.exists())


def _assert_approved_report_path(path: Path, approved_root: Path | None = None) -> tuple[Path, Path]:
    resolved_parent = path.parent.resolve()
    resolved_path = resolved_parent / path.name
    roots = (approved_root.resolve(),) if approved_root is not None else _default_report_roots()
    if not roots:
        raise ValueError("REPORT_PATH_UNSAFE:NO_APPROVED_ROOT")
    if not any(resolved_path.is_relative_to(root) for root in roots):
        raise ValueError("REPORT_PATH_UNSAFE:OUTSIDE_APPROVED_ROOT")
    if path.exists() or path.is_symlink():
        raise ValueError("REPORT_PATH_UNSAFE:EXISTS_OR_SYMLINK")
    return resolved_path, resolved_parent


def write_report(path: Path, report: dict[str, Any], *, approved_root: Path | None = None) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    safe_path, _parent = _assert_approved_report_path(path, approved_root)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    payload = json.dumps(report, indent=2, sort_keys=True, default=str).encode("utf-8")
    try:
        fd = os.open(safe_path, flags, 0o600)
    except FileExistsError as exc:
        raise ValueError("REPORT_PATH_UNSAFE:EXISTS_OR_SYMLINK") from exc
    except OSError as exc:
        raise ValueError(f"REPORT_PATH_UNSAFE:{exc.__class__.__name__}") from exc
    with os.fdopen(fd, "wb") as handle:
        handle.write(payload)
        handle.write(b"\n")
        handle.flush()
        os.fsync(handle.fileno())
    os.chmod(safe_path, 0o600)


def sanitized_summary(report: dict[str, Any]) -> dict[str, Any]:
    execution_store = report.get("execution_store") if isinstance(report.get("execution_store"), dict) else {}
    canonical = execution_store.get("canonical_sqlite") if isinstance(execution_store.get("canonical_sqlite"), dict) else {}
    sanitized_canonical = {
        key: canonical.get(key)
        for key in (
            "contract_version",
            "state",
            "active",
            "ready",
            "database_present",
            "integrity_check",
            "schema_version",
            "supported_schema_version",
            "generation",
            "activation_manifest",
            "projection_health",
            "operation_identity",
            "legacy_writes_blocked",
            "silent_json_fallback",
            "issues",
        )
    }
    for key in ("migration_integrity", "migration_accounting"):
        if isinstance(canonical.get(key), dict):
            sanitized_canonical[key] = _sanitized_migration_diagnostics(
                canonical.get(key)
            )
    sanitized_store = {
        "backend": execution_store.get("backend"),
        "sqlite_authority": execution_store.get("sqlite_authority"),
        "canonical_sqlite": sanitized_canonical,
    }
    migration = report.get("migration_integrity") if isinstance(report.get("migration_integrity"), dict) else {}
    return {
        "primary_verdict": report.get("primary_verdict"),
        "ready": report.get("ready"),
        "position_counts": report.get("position_counts"),
        "order_position_result": (report.get("order_position") or {}).get("result"),
        "pnl_result": (report.get("pnl") or {}).get("result"),
        "transition_idempotency_result": (report.get("transition_idempotency") or {}).get("result"),
        "audit_journal_result": (report.get("audit_journal") or {}).get("result"),
        "timestamp_date_result": (report.get("timestamp_date") or {}).get("result"),
        "storage_result": (report.get("storage") or {}).get("result"),
        "runtime_residue_result": (report.get("runtime_residue") or {}).get("result"),
        "migration_integrity_result": migration.get("result"),
        "migration_integrity_issue_codes": [
            str(code) for code in migration.get("issue_codes", [])
        ],
        "migration_integrity": _sanitized_migration_diagnostics(
            migration.get("diagnostics")
        ),
        "execution_store": sanitized_store,
        "source_manifest_digest": report.get("source_manifest_digest"),
        "execution_dependency_identity": report.get("execution_dependency_identity"),
        "snapshot_manifest_digest": report.get("snapshot_manifest_digest"),
        "canonical_generation_candidate": report.get("canonical_generation_candidate"),
        "issue_codes": [row.get("code") for row in report.get("issues", [])],
        "human_economic_reconciliation_required": report.get("human_economic_reconciliation_required"),
        "fresh_canonical_generation_recommended": report.get("fresh_canonical_generation_recommended"),
        "migration_apply_performed": False,
        "canonical_activation_performed": False,
    }
