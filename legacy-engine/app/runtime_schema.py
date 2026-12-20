from __future__ import annotations

import json
import shutil
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable
from zoneinfo import ZoneInfo

from app import storage as _storage
from app.stale_state_contract import evaluate_state_payload
from app.storage import _atomic_write_unlocked

IST = ZoneInfo("Asia/Kolkata")

# -- Severity levels --
OK = "OK"
INFO = "INFO"
WARNING = "WARNING"
ENTRY_BLOCKING = "ENTRY_BLOCKING"
CRITICAL = "CRITICAL"

# -- Recovery action enum --
RECOVERY_NONE = "NONE"
RECOVERY_REBUILD_DEFAULT = "REBUILD_DEFAULT_ALLOWED"
RECOVERY_BACKUP_REBUILD = "BACKUP_AND_REBUILD_ALLOWED"
RECOVERY_MANUAL_REVIEW = "MANUAL_REVIEW_REQUIRED"
RECOVERY_BLOCK_ONLY = "BLOCK_ONLY"

# -- Trading date status --
DATE_TODAY = "TODAY"
DATE_STALE = "STALE_DATE"
DATE_MISSING = "MISSING_DATE"
DATE_NA = "NOT_APPLICABLE"


# -- Blocker names --
BLOCKER_INVALID_JSON = "RUNTIME_SCHEMA_INVALID_JSON"
BLOCKER_INVALID_SHAPE = "RUNTIME_SCHEMA_INVALID_SHAPE"
BLOCKER_REQUIRED_KEY_MISSING = "RUNTIME_SCHEMA_REQUIRED_KEY_MISSING"
BLOCKER_UNSAFE_FLAG_TRUE = "RUNTIME_SCHEMA_UNSAFE_FLAG_TRUE"
BLOCKER_STALE_DATE = "RUNTIME_SCHEMA_STALE_TRADING_DATE"
BLOCKER_MISSING_CRITICAL = "RUNTIME_SCHEMA_MISSING_CRITICAL_FILE"
BLOCKER_CORRUPT_TXN_JOURNAL = "RUNTIME_SCHEMA_CORRUPT_TRANSACTION_JOURNAL"
BLOCKER_LIVE_MODE_UNSAFE = "RUNTIME_SCHEMA_LIVE_MODE_UNSAFE"
BLOCKER_MANUAL_REVIEW = "RUNTIME_SCHEMA_MANUAL_REVIEW_REQUIRED"
BLOCKER_ENTRY_BLOCKED = "RUNTIME_SCHEMA_ENTRY_BLOCKED"


@dataclass
class ValidationResult:
    file_name: str
    path: str
    exists: bool
    readable_json: bool
    valid_shape: bool
    valid_schema: bool
    severity: str = OK
    blockers: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    recovery_action: str = RECOVERY_NONE
    safe_to_recover: bool = True
    backup_required: bool = False
    trading_date_status: str = DATE_NA
    source_mode: str = "UNKNOWN"
    freshness_class: str = "UNKNOWN_DATE"
    can_block_today: bool = False
    can_greenlight_today: bool = False
    diagnostic_only: bool = False
    stale_reason: str | None = None
    next_safe_action: str = "EVALUATE_RUNTIME_SCHEMA"
    current_vs_historical: str = "UNKNOWN"
    summary: str = ""


@dataclass
class RecoveryResult:
    file_name: str
    action_taken: str
    backup_path: str
    success: bool
    blockers: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    dry_run: bool = True
    summary: str = ""


@dataclass
class RuntimeSchemaSpec:
    file_name: str
    default_factory: Callable[[], Any]
    required_type: type = dict
    required_keys: list[str] = field(default_factory=list)
    daily_scoped: bool = False
    criticality: str = WARNING
    allow_rebuild_if_missing: bool = False
    allow_rebuild_if_corrupt: bool = False
    preserve_if_unsafe: bool = True


# -- Default factories --

def _empty_list():
    return []

def _empty_dict():
    return {}

def _default_daily_state():
    return {"date": None, "trades": 0, "realized_pnl": 0, "halted": False}

def _default_mode_state():
    return {"TRADING_MODE": "PAPER"}

def _default_war_room_session():
    return {"active": False}

def _default_war_room_auto_approval():
    return {"enabled": False, "status": "STOPPED"}

def _default_final30():
    return {"date": None, "status": "PENDING", "final_30_lock_status": "PENDING"}

def _default_txn_journal():
    return {}


def _is_projection_only_committed_transaction_journal(raw: Any) -> bool:
    return bool(
        isinstance(raw, dict)
        and str(raw.get("status") or "").upper() == "COMMITTED"
        and str(raw.get("json_authority") or "").upper() == "PROJECTION_ONLY"
        and raw.get("canonical_generation")
        and "transaction_id" not in raw
    )


# -- Specs for critical runtime files --

RUNTIME_SCHEMA_SPECS: dict[str, RuntimeSchemaSpec] = {
    "orders.json": RuntimeSchemaSpec(
        file_name="orders.json",
        default_factory=_empty_list,
        required_type=list,
        criticality=ENTRY_BLOCKING,
        allow_rebuild_if_missing=True,
        allow_rebuild_if_corrupt=False,
    ),
    "positions.json": RuntimeSchemaSpec(
        file_name="positions.json",
        default_factory=_empty_list,
        required_type=list,
        criticality=ENTRY_BLOCKING,
        allow_rebuild_if_missing=True,
        allow_rebuild_if_corrupt=False,
    ),
    "paper_transaction_journal.json": RuntimeSchemaSpec(
        file_name="paper_transaction_journal.json",
        default_factory=_default_txn_journal,
        required_type=dict,
        required_keys=["status", "transaction_id"],
        criticality=ENTRY_BLOCKING,
        allow_rebuild_if_missing=False,
        allow_rebuild_if_corrupt=False,
    ),
    "daily_state.json": RuntimeSchemaSpec(
        file_name="daily_state.json",
        default_factory=_default_daily_state,
        required_type=dict,
        required_keys=["date"],
        daily_scoped=True,
        criticality=ENTRY_BLOCKING,
        allow_rebuild_if_missing=True,
        allow_rebuild_if_corrupt=True,
    ),
    "mode_state.json": RuntimeSchemaSpec(
        file_name="mode_state.json",
        default_factory=_default_mode_state,
        required_type=dict,
        required_keys=["TRADING_MODE"],
        criticality=CRITICAL,
        allow_rebuild_if_missing=True,
        allow_rebuild_if_corrupt=True,
    ),
    "war_room_session.json": RuntimeSchemaSpec(
        file_name="war_room_session.json",
        default_factory=_default_war_room_session,
        required_type=dict,
        criticality=WARNING,
        allow_rebuild_if_missing=True,
        allow_rebuild_if_corrupt=True,
    ),
    "war_room_paper_auto_approval.json": RuntimeSchemaSpec(
        file_name="war_room_paper_auto_approval.json",
        default_factory=_default_war_room_auto_approval,
        required_type=dict,
        criticality=WARNING,
        allow_rebuild_if_missing=True,
        allow_rebuild_if_corrupt=True,
    ),
    "dhan_provider_state.json": RuntimeSchemaSpec(
        file_name="dhan_provider_state.json",
        default_factory=_empty_dict,
        required_type=dict,
        criticality=WARNING,
        allow_rebuild_if_missing=True,
        allow_rebuild_if_corrupt=True,
    ),
    "dhan_market_snapshot.json": RuntimeSchemaSpec(
        file_name="dhan_market_snapshot.json",
        default_factory=_empty_dict,
        required_type=dict,
        criticality=INFO,
        allow_rebuild_if_missing=True,
        allow_rebuild_if_corrupt=True,
    ),
    "final_30_today.json": RuntimeSchemaSpec(
        file_name="final_30_today.json",
        default_factory=_default_final30,
        required_type=dict,
        required_keys=["date", "final_30_lock_status"],
        daily_scoped=True,
        criticality=ENTRY_BLOCKING,
        allow_rebuild_if_missing=False,
        allow_rebuild_if_corrupt=False,
    ),
}


# -- Helpers --

def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _today_str() -> str:
    return datetime.now(IST).date().isoformat()


def _read_raw(path: Path) -> Any | None:
    try:
        return json.loads(path.read_text())
    except Exception:
        return None


def _is_valid_json(path: Path) -> bool:
    return _read_raw(path) is not None


def _check_unsafe_flags(data: Any) -> list[str]:
    blockers: list[str] = []
    if isinstance(data, list):
        for idx, item in enumerate(data):
            if isinstance(item, dict):
                if bool(item.get("real_broker_order_path_called")):
                    blockers.append(f"{BLOCKER_UNSAFE_FLAG_TRUE}:{idx}:real_broker_order_path_called")
                if bool(item.get("credentials_printed")):
                    blockers.append(f"{BLOCKER_UNSAFE_FLAG_TRUE}:{idx}:credentials_printed")
    elif isinstance(data, dict):
        if bool(data.get("real_broker_order_path_called")):
            blockers.append(f"{BLOCKER_UNSAFE_FLAG_TRUE}:real_broker_order_path_called")
        if bool(data.get("credentials_printed")):
            blockers.append(f"{BLOCKER_UNSAFE_FLAG_TRUE}:credentials_printed")
    return blockers


def _pending_transaction_evidence(data_dir: Path) -> list[str]:
    orders = _read_raw(data_dir / "orders.json")
    positions = _read_raw(data_dir / "positions.json")
    if not isinstance(orders, list) or not isinstance(positions, list):
        return []

    order_ids = {
        str(o.get("order_id"))
        for o in orders
        if isinstance(o, dict) and o.get("order_id")
    }
    position_ids = {
        str(p.get("position_id") or p.get("order_id"))
        for p in positions
        if isinstance(p, dict) and (p.get("position_id") or p.get("order_id"))
    }

    evidence: list[str] = []
    active_order_statuses = {"FILLED", "OPEN", "PENDING", "PLACED"}
    active_position_statuses = {"OPEN", "PENDING_ENTRY"}
    for order in orders:
        if not isinstance(order, dict):
            continue
        oid = order.get("order_id")
        status = str(order.get("status") or "").upper()
        if oid and status in active_order_statuses and str(oid) not in position_ids:
            evidence.append("ORDER_WITHOUT_POSITION")
    for position in positions:
        if not isinstance(position, dict):
            continue
        pid = position.get("position_id") or position.get("order_id")
        status = str(position.get("status") or "").upper()
        if pid and status in active_position_statuses and str(pid) not in order_ids:
            evidence.append("POSITION_WITHOUT_ORDER")
    return evidence


def _extract_date(data: Any) -> str | None:
    if not isinstance(data, dict):
        return None
    raw = data.get("date") or data.get("trading_date") or ""
    if raw and isinstance(raw, str) and raw[:4].isdigit():
        return raw[:10]
    return None


# -- Core validation --

def validate_runtime_file(path: Path, spec: RuntimeSchemaSpec, *, today: str | None = None) -> ValidationResult:
    today = today or _today_str()
    file_name = spec.file_name
    fpath = str(path)

    if not path.exists():
        severity = spec.criticality if spec.criticality in (ENTRY_BLOCKING, CRITICAL) else WARNING
        blockers = [f"{BLOCKER_MISSING_CRITICAL}:{file_name}"] if severity in (ENTRY_BLOCKING, CRITICAL) else []
        recovery = RECOVERY_REBUILD_DEFAULT if spec.allow_rebuild_if_missing else RECOVERY_BLOCK_ONLY
        return ValidationResult(
            file_name=file_name,
            path=fpath,
            exists=False,
            readable_json=False,
            valid_shape=False,
            valid_schema=False,
            severity=severity,
            blockers=blockers,
            recovery_action=recovery,
            safe_to_recover=spec.allow_rebuild_if_missing,
            summary=f"File missing: {file_name}",
        )

    raw = _read_raw(path)
    if raw is None:
        severity = spec.criticality if spec.criticality in (ENTRY_BLOCKING, CRITICAL) else CRITICAL
        recovery = RECOVERY_BACKUP_REBUILD if spec.allow_rebuild_if_corrupt else RECOVERY_BLOCK_ONLY
        return ValidationResult(
            file_name=file_name,
            path=fpath,
            exists=True,
            readable_json=False,
            valid_shape=False,
            valid_schema=False,
            severity=severity,
            blockers=[f"{BLOCKER_INVALID_JSON}:{file_name}"],
            recovery_action=recovery,
            safe_to_recover=spec.allow_rebuild_if_corrupt,
            summary=f"Invalid JSON: {file_name}",
        )

    # Check type
    if not isinstance(raw, spec.required_type):
        recovery = RECOVERY_BACKUP_REBUILD if spec.allow_rebuild_if_corrupt else RECOVERY_BLOCK_ONLY
        return ValidationResult(
            file_name=file_name,
            path=fpath,
            exists=True,
            readable_json=True,
            valid_shape=False,
            valid_schema=False,
            severity=spec.criticality if spec.criticality in (ENTRY_BLOCKING, CRITICAL) else CRITICAL,
            blockers=[f"{BLOCKER_INVALID_SHAPE}:{file_name}:expected_{spec.required_type.__name__}"],
            recovery_action=recovery,
            safe_to_recover=spec.allow_rebuild_if_corrupt,
            summary=f"Wrong type: {file_name} (expected {spec.required_type.__name__})",
        )

    # Check required keys
    missing_keys: list[str] = []
    if spec.required_keys and isinstance(raw, dict):
        missing_keys = [k for k in spec.required_keys if k not in raw]
        if spec.file_name == "paper_transaction_journal.json" and _is_projection_only_committed_transaction_journal(raw):
            missing_keys = []

    trading_date_status = DATE_NA
    stale_contract = None
    if spec.daily_scoped:
        date_val = _extract_date(raw)
        if date_val is None:
            trading_date_status = DATE_MISSING
        elif date_val == today:
            trading_date_status = DATE_TODAY
        else:
            trading_date_status = DATE_STALE
        stale_contract = evaluate_state_payload(
            raw,
            file_name=file_name,
            path=path,
            can_block_if_current=True,
            can_greenlight_if_current=False,
            next_safe_action_current="EVALUATE_RUNTIME_SCHEMA",
            next_safe_action_stale="REBUILD_CURRENT_DAY_STATE_IF_REQUIRED",
        )

    # Check unsafe flags
    unsafe_blockers = _check_unsafe_flags(raw)

    blockers: list[str] = []
    warnings: list[str] = []

    non_date_missing = [k for k in missing_keys if k not in {"date", "trading_date"}]
    if non_date_missing:
        blockers.append(f"{BLOCKER_REQUIRED_KEY_MISSING}:{file_name}:{','.join(non_date_missing)}")
    elif missing_keys:
        warnings.append(f"RUNTIME_SCHEMA_UNKNOWN_DATE_DIAGNOSTIC_ONLY:{file_name}:{','.join(missing_keys)}")

    if unsafe_blockers:
        blockers.extend(unsafe_blockers)

    if spec.daily_scoped and trading_date_status == DATE_STALE:
        warnings.append(f"STALE_SCHEMA_DIAGNOSTIC_ONLY:{file_name}:{date_val}")
    elif spec.daily_scoped and trading_date_status == DATE_MISSING:
        warnings.append(f"UNKNOWN_DATE_SCHEMA_DIAGNOSTIC_ONLY:{file_name}")

    severity = OK
    recovery = RECOVERY_NONE
    safe_to_recover = True
    backup_required = False

    if blockers:
        severity = spec.criticality if spec.criticality in (ENTRY_BLOCKING, CRITICAL) else WARNING
        recovery = RECOVERY_MANUAL_REVIEW if spec.preserve_if_unsafe and unsafe_blockers else RECOVERY_BLOCK_ONLY
        safe_to_recover = False
    elif warnings:
        severity = WARNING

    summary_parts: list[str] = []
    if blockers:
        summary_parts.append(f"{len(blockers)} issue(s)")
    elif warnings:
        summary_parts.append(";".join(warnings[:2]))
    else:
        summary_parts.append("valid")

    return ValidationResult(
        file_name=file_name,
        path=fpath,
        exists=True,
        readable_json=True,
        valid_shape=True,
        valid_schema=not bool(blockers),
        severity=severity,
        blockers=blockers,
        warnings=warnings,
        recovery_action=recovery,
        safe_to_recover=safe_to_recover,
        backup_required=backup_required,
        trading_date_status=trading_date_status,
        source_mode=stale_contract.source_mode if stale_contract else "UNKNOWN",
        freshness_class=stale_contract.freshness_class if stale_contract else "UNKNOWN_DATE",
        can_block_today=bool(stale_contract.can_block_today) if stale_contract else bool(blockers),
        can_greenlight_today=bool(stale_contract.can_greenlight_today) if stale_contract else False,
        diagnostic_only=bool(stale_contract.diagnostic_only) if stale_contract else False,
        stale_reason=stale_contract.stale_reason if stale_contract else None,
        next_safe_action=stale_contract.next_safe_action if stale_contract else "EVALUATE_RUNTIME_SCHEMA",
        current_vs_historical=stale_contract.current_vs_historical if stale_contract else "UNKNOWN",
        summary=f"{file_name}: {'; '.join(summary_parts)}",
    )


def validate_runtime_state(data_dir: Path | None = None, *, today: str | None = None) -> dict[str, ValidationResult]:
    data_dir = data_dir or _storage.DATA
    today = today or _today_str()
    results: dict[str, ValidationResult] = {}
    for file_name, spec in RUNTIME_SCHEMA_SPECS.items():
        path = data_dir / file_name
        results[file_name] = validate_runtime_file(path, spec, today=today)

    # Special handling: paper_transaction_journal
    if "paper_transaction_journal.json" in results:
        jr = results["paper_transaction_journal.json"]

        # Missing journal is safe: no pending transaction
        if not jr.exists:
            evidence = _pending_transaction_evidence(data_dir)
            if evidence:
                jr.severity = ENTRY_BLOCKING
                jr.valid_schema = False
                jr.blockers = [f"{BLOCKER_CORRUPT_TXN_JOURNAL}:MISSING_JOURNAL_{item}" for item in sorted(set(evidence))]
                jr.recovery_action = RECOVERY_BLOCK_ONLY
                jr.safe_to_recover = False
                jr.summary = "paper_transaction_journal.json missing while incomplete paper transaction evidence exists"
            else:
                jr.severity = OK
                jr.valid_schema = True
                jr.blockers = []
                jr.recovery_action = RECOVERY_NONE
                jr.safe_to_recover = True
                jr.summary = "paper_transaction_journal.json: missing (no pending transaction)"

        elif jr.readable_json and jr.valid_shape:
            raw = _read_raw(data_dir / "paper_transaction_journal.json")
            if isinstance(raw, dict):
                projection_only_committed = False
                if _is_projection_only_committed_transaction_journal(raw):
                    orders = _read_raw(data_dir / "orders.json") or []
                    positions = _read_raw(data_dir / "positions.json") or []
                    if orders == [] and positions == []:
                        jr.severity = OK
                        jr.valid_schema = True
                        jr.blockers = []
                        jr.recovery_action = RECOVERY_NONE
                        jr.safe_to_recover = True
                        jr.summary = "paper_transaction_journal.json: projection-only committed marker (canonical SQLite authoritative)"
                        projection_only_committed = True
                status = str(raw.get("status") or "").upper()
                if not projection_only_committed and status == "PENDING":
                    orders = _read_raw(data_dir / "orders.json") or []
                    positions = _read_raw(data_dir / "positions.json") or []
                    if not isinstance(orders, list):
                        orders = []
                    if not isinstance(positions, list):
                        positions = []
                    oid = raw.get("order_id")
                    pid = raw.get("position_id")
                    order_match = next((o for o in orders if isinstance(o, dict) and o.get("order_id") == oid), None)
                    position_match = next((p for p in positions if isinstance(p, dict) and (p.get("position_id") == pid or p.get("order_id") == pid)), None)
                    if order_match and position_match:
                        pass
                    elif order_match and not position_match:
                        jr.blockers.append(f"{BLOCKER_CORRUPT_TXN_JOURNAL}:ORDER_WITHOUT_POSITION")
                        jr.severity = ENTRY_BLOCKING
                        jr.valid_schema = False
                        jr.recovery_action = RECOVERY_BLOCK_ONLY
                        jr.safe_to_recover = False
                        jr.summary = "Transaction journal has order but no matching position"
                    elif position_match and not order_match:
                        jr.blockers.append(f"{BLOCKER_CORRUPT_TXN_JOURNAL}:POSITION_WITHOUT_ORDER")
                        jr.severity = ENTRY_BLOCKING
                        jr.valid_schema = False
                        jr.recovery_action = RECOVERY_BLOCK_ONLY
                        jr.safe_to_recover = False
                        jr.summary = "Transaction journal has position but no matching order"
                    else:
                        jr.blockers.append(f"{BLOCKER_MANUAL_REVIEW}:PENDING_JOURNAL_NO_MATCHING_FILES")
                        jr.severity = ENTRY_BLOCKING
                        jr.valid_schema = False
                        jr.recovery_action = RECOVERY_BLOCK_ONLY
                        jr.safe_to_recover = False
                        jr.summary = "Transaction journal PENDING with no matching order or position files"
                elif status == "FAILED":
                    jr.blockers.append(f"{BLOCKER_MANUAL_REVIEW}:FAILED_TXN_JOURNAL")
                    jr.severity = ENTRY_BLOCKING
                    jr.valid_schema = False
                    jr.recovery_action = RECOVERY_BLOCK_ONLY
                    jr.safe_to_recover = False
                    jr.summary = "Transaction journal has FAILED status - manual review required"

    # Special handling: mode_state.json LIVE check
    if "mode_state.json" in results:
        mr = results["mode_state.json"]
        if mr.readable_json and mr.valid_shape:
            raw = _read_raw(data_dir / "mode_state.json")
            if isinstance(raw, dict):
                mode = str(raw.get("TRADING_MODE") or "").upper()
                if mode != "PAPER":
                    mr.blockers.append(f"{BLOCKER_LIVE_MODE_UNSAFE}:TRADING_MODE={mode}")
                    mr.severity = CRITICAL
                    mr.valid_schema = False
                    mr.recovery_action = RECOVERY_BLOCK_ONLY
                    mr.safe_to_recover = False
                    mr.summary = f"Trading mode is {mode}, not PAPER"

    return results


def runtime_schema_blockers(data_dir: Path | None = None, *, today: str | None = None) -> list[str]:
    results = validate_runtime_state(data_dir, today=today)
    blockers: list[str] = []
    for file_name, result in results.items():
        blockers.extend(result.blockers)
    return blockers


def runtime_schema_summary(data_dir: Path | None = None, *, today: str | None = None) -> dict:
    results = validate_runtime_state(data_dir, today=today)
    summary: dict[str, Any] = {
        "total_files": len(results),
        "ok_count": sum(1 for r in results.values() if r.severity == OK),
        "warning_count": sum(1 for r in results.values() if r.severity in (INFO, WARNING)),
        "blocking_count": sum(1 for r in results.values() if r.severity in (ENTRY_BLOCKING, CRITICAL)),
        "blockers": [],
        "results": {},
    }
    for file_name, result in results.items():
        summary["results"][file_name] = {
            "severity": result.severity,
            "valid_schema": result.valid_schema,
            "blockers": result.blockers,
            "warnings": result.warnings,
            "trading_date_status": result.trading_date_status,
            "source_mode": result.source_mode,
            "freshness_class": result.freshness_class,
            "can_block_today": result.can_block_today,
            "can_greenlight_today": result.can_greenlight_today,
            "diagnostic_only": result.diagnostic_only,
            "stale_reason": result.stale_reason,
            "next_safe_action": result.next_safe_action,
            "current_vs_historical": result.current_vs_historical,
            "summary": result.summary,
        }
        if result.blockers:
            summary["blockers"].extend(result.blockers)
    return summary


# -- Backup helper --

def _backup_file(path: Path, backup_dir: Path | None = None) -> tuple[str, bool]:
    if backup_dir is None:
        backup_dir = path.parent / "schema_backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f")
    backup_path = backup_dir / f"{path.name}.{ts}.bak"
    try:
        shutil.copy2(str(path), str(backup_path))
        if backup_path.exists():
            return str(backup_path), True
        return str(backup_path), False
    except Exception:
        return str(backup_path), False


# -- Recovery --

def recover_runtime_file(
    path: Path,
    spec: RuntimeSchemaSpec,
    validation_result: ValidationResult,
    *,
    backup_dir: Path | None = None,
    today: str | None = None,
    dry_run: bool = True,
) -> RecoveryResult:
    today = today or _today_str()
    file_name = spec.file_name
    backup_path_str = ""

    if not validation_result.safe_to_recover:
        return RecoveryResult(
            file_name=file_name,
            action_taken="BLOCKED",
            backup_path="",
            success=False,
            blockers=validation_result.blockers,
            dry_run=dry_run,
            summary=f"Cannot recover {file_name}: not safe to recover",
        )

    if validation_result.exists and validation_result.readable_json and validation_result.valid_shape:
        return RecoveryResult(
            file_name=file_name,
            action_taken="NONE",
            backup_path="",
            success=True,
            dry_run=dry_run,
            summary=f"{file_name} is already valid, no recovery needed",
        )

    if validation_result.exists:
        if dry_run:
            return RecoveryResult(
                file_name=file_name,
                action_taken="DRY_RUN",
                backup_path="",
                success=True,
                dry_run=True,
                summary=f"Dry-run: would back up and rebuild {file_name}",
            )

        # Backup first
        backup_path_str, backed_up = _backup_file(path, backup_dir)
        if not backed_up:
            return RecoveryResult(
                file_name=file_name,
                action_taken="BACKUP_FAILED",
                backup_path=backup_path_str,
                success=False,
                blockers=[f"BACKUP_FAILED:{file_name}"],
                dry_run=dry_run,
                summary=f"Failed to back up {file_name} before recovery",
            )

    else:
        # File missing
        if not spec.allow_rebuild_if_missing:
            return RecoveryResult(
                file_name=file_name,
                action_taken="BLOCKED",
                backup_path="",
                success=False,
                blockers=[f"{BLOCKER_MISSING_CRITICAL}:{file_name}"],
                dry_run=dry_run,
                summary=f"{file_name} is missing and rebuild is not allowed",
            )

        if dry_run:
            return RecoveryResult(
                file_name=file_name,
                action_taken="DRY_RUN",
                backup_path="",
                success=True,
                dry_run=True,
                warnings=["NO_ORIGINAL_TO_BACKUP"],
                summary=f"Dry-run: would create default {file_name}",
            )

    # Perform recovery write
    try:
        default = spec.default_factory()
        if spec.daily_scoped and isinstance(default, dict):
            default["date"] = today

        if validation_result.exists:
            _atomic_write_unlocked(path, default)
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            _atomic_write_unlocked(path, default)

        # Validate replacement
        raw = _read_raw(path)
        if raw is None:
            return RecoveryResult(
                file_name=file_name,
                action_taken="WRITE_FAILED",
                backup_path=backup_path_str,
                success=False,
                blockers=[f"RECOVERY_WRITE_INVALID:{file_name}"],
                dry_run=dry_run,
                summary=f"Rebuilt {file_name} but result is not valid JSON",
            )

        return RecoveryResult(
            file_name=file_name,
            action_taken="REBUILT",
            backup_path=backup_path_str,
            success=True,
            dry_run=False,
            summary=f"Rebuilt {file_name} from default{' (backup at ' + backup_path_str + ')' if backup_path_str else ''}",
        )

    except Exception as exc:
        return RecoveryResult(
            file_name=file_name,
            action_taken="FAILED",
            backup_path=backup_path_str,
            success=False,
            blockers=[f"RECOVERY_FAILED:{file_name}:{exc}"],
            dry_run=dry_run,
            summary=f"Recovery failed for {file_name}: {exc}",
        )
