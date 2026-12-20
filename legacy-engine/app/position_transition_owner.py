from __future__ import annotations

import fcntl
import math
import os
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator
from zoneinfo import ZoneInfo

from app import storage
from app.storage import append_json, read_json, write_json
from app.symbol_ltp_freshness import event_time_source_allowed

TRANSITION_LOCK_NAME = "position-transition-owner"
MONITOR_OWNER_FILE = "position_monitor_owner.json"
EXIT_INTENTS_FILE = "paper_exit_intents.json"
TRANSITION_EVENTS_FILE = "paper_position_transition_events.json"
EXIT_COMMIT_JOURNAL_FILE = "paper_exit_commit_journal.json"
DEFAULT_MONITOR_LEASE_TTL_SECONDS = 10.0
IST = ZoneInfo("Asia/Kolkata")


class PositionTransitionError(RuntimeError):
    pass


class MonitorOwnershipError(PositionTransitionError):
    pass


class InvalidPositionTransition(PositionTransitionError):
    pass


@dataclass(frozen=True)
class TransitionResult:
    ok: bool
    status: str
    idempotency_key: str | None = None
    generation: int | None = None
    evidence: dict[str, Any] | None = None


def _utc_now_dt() -> datetime:
    return datetime.now(timezone.utc)


def _utc_now() -> str:
    return _utc_now_dt().isoformat()


def _parse_dt(value: Any) -> datetime | None:
    if value in {None, ""}:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except Exception:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _process_start_identity(pid: int) -> str | None:
    """Return a Linux process start token when available.

    The token is intentionally non-secret and comes from /proc stat field 22.
    It lets the lease distinguish a reused PID from the original process.
    """

    try:
        raw = Path(f"/proc/{int(pid)}/stat").read_text(encoding="utf-8")
        tail = raw.rsplit(")", 1)[-1].strip().split()
        # After the closing paren, field 3 is at index 0, so field 22 is index 19.
        return str(tail[19])
    except Exception:
        return None


def _normalize_symbol(value: Any) -> str:
    return str(value or "").upper().strip()


def _active_status(value: Any) -> str:
    return str(value or "").upper().strip()


def _open_or_pending_positions() -> list[dict[str, Any]]:
    try:
        from app.canonical_execution_store import canonical_operational_snapshot

        snapshot = canonical_operational_snapshot()
        if snapshot is not None:
            return [
                row for row in snapshot.get("positions", [])
                if isinstance(row, dict)
                and str(row.get("mode", "PAPER")).upper() == "PAPER"
                and _active_status(row.get("status")) in {"OPEN", "EXIT_PENDING"}
            ]
    except Exception:
        # A missing canonical store is not evidence that shutdown is safe.
        return [{"symbol": "CANONICAL_STORE_UNAVAILABLE", "status": "EXIT_PENDING", "mode": "PAPER"}]
    positions = read_json("positions.json", []) or []
    if not isinstance(positions, list):
        return []
    return [
        row
        for row in positions
        if isinstance(row, dict)
        and str(row.get("mode", "PAPER")).upper() == "PAPER"
        and _active_status(row.get("status")) in {"OPEN", "EXIT_PENDING"}
    ]


def _lock_path() -> Path:
    root = storage.get_state_root()
    lock_dir = root / ".locks"
    storage.assert_state_write_allowed(lock_dir)
    lock_dir.mkdir(parents=True, exist_ok=True)
    return lock_dir / f"{TRANSITION_LOCK_NAME}.lock"


@contextmanager
def position_transition_lock(writer: str = "position-transition-owner") -> Iterator[None]:
    """Serialize all JSON-backed PAPER economic transitions.

    This is the compatibility CAS boundary used while canonical SQLite remains
    prohibited for production activation. It prevents independent writers from
    racing position/order/P&L/audit updates.
    """

    path = _lock_path()
    with path.open("a+") as handle:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def current_monitor_owner_id() -> str:
    return f"position-monitor:{os.getpid()}"


def _lease_expired(lease: dict[str, Any], now: datetime | None = None) -> bool:
    expires_at = _parse_dt(lease.get("expires_at"))
    return expires_at is None or expires_at <= (now or _utc_now_dt())


def acquire_monitor_lease(
    *,
    owner_id: str | None = None,
    pid: int | None = None,
    symbols: list[str] | None = None,
    ttl_seconds: float = DEFAULT_MONITOR_LEASE_TTL_SECONDS,
    force: bool = False,
) -> dict[str, Any]:
    owner_id = owner_id or current_monitor_owner_id()
    pid = int(pid if pid is not None else os.getpid())
    process_start_identity = _process_start_identity(pid)
    normalized_symbols = sorted({_normalize_symbol(symbol) for symbol in symbols or [] if _normalize_symbol(symbol)})
    now = _utc_now_dt()
    with position_transition_lock("monitor_lease.acquire"):
        existing = read_json(MONITOR_OWNER_FILE, {}) or {}
        if not isinstance(existing, dict):
            existing = {}
        active = (
            str(existing.get("status") or "").upper() == "ACTIVE"
            and not _lease_expired(existing, now)
        )
        same_owner = (
            str(existing.get("owner_id") or "") == owner_id
            and int(existing.get("pid") or -1) == pid
            and (
                not existing.get("process_start_identity")
                or existing.get("process_start_identity") == process_start_identity
            )
        )
        if active and not same_owner and not force:
            return {
                "ok": False,
                "status": "MONITOR_OWNER_ALREADY_ACTIVE",
                "owner_id": existing.get("owner_id"),
                "pid": existing.get("pid"),
                "generation": existing.get("generation"),
                "expires_at": existing.get("expires_at"),
            }
        generation = int(existing.get("generation") or 0)
        if not same_owner or not active:
            generation += 1
        expires_at = now + timedelta(seconds=max(1.0, float(ttl_seconds)))
        lease = {
            "version": 1,
            "status": "ACTIVE",
            "owner_id": owner_id,
            "pid": pid,
            "process_start_identity": process_start_identity,
            "generation": generation,
            "heartbeat_at": now.isoformat(),
            "acquired_at": existing.get("acquired_at") if same_owner and active else now.isoformat(),
            "expires_at": expires_at.isoformat(),
            "symbol_coverage": normalized_symbols,
            "handoff_required": False,
            "handoff_acknowledged": False,
            "paper_only": True,
            "real_broker_order_path_called": False,
            "credentials_printed": False,
        }
        write_json(MONITOR_OWNER_FILE, lease)
        append_json(
            TRANSITION_EVENTS_FILE,
            {
                "time": now.isoformat(),
                "event": "MONITOR_LEASE_ACQUIRED",
                "owner_id": owner_id,
                "pid": pid,
                "generation": generation,
                "symbol_coverage": normalized_symbols,
            },
        )
        return {"ok": True, "status": "MONITOR_OWNER_ACTIVE", **lease}


def heartbeat_monitor_lease(
    *,
    owner_id: str | None = None,
    pid: int | None = None,
    generation: int | None = None,
    symbols: list[str] | None = None,
    ttl_seconds: float = DEFAULT_MONITOR_LEASE_TTL_SECONDS,
) -> dict[str, Any]:
    owner_id = owner_id or current_monitor_owner_id()
    pid = int(pid if pid is not None else os.getpid())
    process_start_identity = _process_start_identity(pid)
    with position_transition_lock("monitor_lease.heartbeat"):
        lease = read_json(MONITOR_OWNER_FILE, {}) or {}
        if not isinstance(lease, dict):
            return {"ok": False, "status": "MONITOR_OWNER_UNKNOWN"}
        if str(lease.get("owner_id") or "") != owner_id or int(lease.get("pid") or -1) != pid:
            return {"ok": False, "status": "MONITOR_OWNER_PID_MISMATCH", "lease": lease}
        if lease.get("process_start_identity") and lease.get("process_start_identity") != process_start_identity:
            return {"ok": False, "status": "MONITOR_OWNER_PID_REUSED", "lease": lease}
        if generation is not None and int(lease.get("generation") or -1) != int(generation):
            return {"ok": False, "status": "MONITOR_OWNER_GENERATION_STALE", "lease": lease}
        now = _utc_now_dt()
        coverage = sorted({_normalize_symbol(symbol) for symbol in symbols or [] if _normalize_symbol(symbol)})
        lease.update(
            {
                "status": "ACTIVE",
                "heartbeat_at": now.isoformat(),
                "expires_at": (now + timedelta(seconds=max(1.0, float(ttl_seconds)))).isoformat(),
                "symbol_coverage": coverage,
                "process_start_identity": process_start_identity,
            }
        )
        write_json(MONITOR_OWNER_FILE, lease)
        return {"ok": True, "status": "MONITOR_OWNER_HEARTBEAT", **lease}


def monitor_owner_status(required_symbols: list[str] | None = None) -> dict[str, Any]:
    lease = read_json(MONITOR_OWNER_FILE, {}) or {}
    if not isinstance(lease, dict) or not lease:
        return {"ok": False, "status": "MONITOR_OWNER_UNKNOWN"}
    if str(lease.get("status") or "").upper() != "ACTIVE":
        return {"ok": False, "status": "MONITOR_OWNER_NOT_ACTIVE", "lease": lease}
    if _lease_expired(lease):
        return {"ok": False, "status": "MONITOR_OWNER_EXPIRED", "lease": lease}
    pid = int(lease.get("pid") or -1)
    current_identity = _process_start_identity(pid) if pid > 0 else None
    lease_identity = lease.get("process_start_identity")
    if lease_identity and current_identity != lease_identity:
        return {"ok": False, "status": "MONITOR_OWNER_PID_REUSED", "lease": lease}
    if pid > 0 and lease_identity is None and current_identity is None:
        return {"ok": False, "status": "MONITOR_OWNER_PROCESS_MISSING", "lease": lease}
    required = {_normalize_symbol(symbol) for symbol in required_symbols or [] if _normalize_symbol(symbol)}
    covered = {_normalize_symbol(symbol) for symbol in lease.get("symbol_coverage") or [] if _normalize_symbol(symbol)}
    missing = sorted(required - covered)
    if missing:
        return {
            "ok": False,
            "status": "MONITOR_OWNER_SYMBOL_COVERAGE_INCOMPLETE",
            "missing_symbols": missing,
            "lease": lease,
        }
    return {"ok": True, "status": "MONITOR_OWNER_ACTIVE", "lease": lease}


def request_monitor_handoff(*, owner_id: str | None = None, pid: int | None = None, generation: int | None = None) -> dict[str, Any]:
    owner_id = owner_id or current_monitor_owner_id()
    pid = int(pid if pid is not None else os.getpid())
    with position_transition_lock("monitor_lease.handoff_request"):
        lease = read_json(MONITOR_OWNER_FILE, {}) or {}
        if not isinstance(lease, dict) or not lease:
            return {"ok": False, "status": "MONITOR_OWNER_UNKNOWN"}
        if str(lease.get("owner_id") or "") != owner_id or int(lease.get("pid") or -1) != pid:
            return {"ok": False, "status": "MONITOR_OWNER_PID_MISMATCH"}
        if generation is not None and int(lease.get("generation") or -1) != int(generation):
            return {"ok": False, "status": "MONITOR_OWNER_GENERATION_STALE"}
        lease["handoff_required"] = True
        lease["handoff_requested_at"] = _utc_now()
        lease["handoff_acknowledged"] = False
        write_json(MONITOR_OWNER_FILE, lease)
        return {"ok": True, "status": "MONITOR_HANDOFF_REQUIRED", "lease": lease}


def acknowledge_monitor_handoff(*, next_owner_id: str, acknowledged_by: str = "operator") -> dict[str, Any]:
    with position_transition_lock("monitor_lease.handoff_ack"):
        lease = read_json(MONITOR_OWNER_FILE, {}) or {}
        if not isinstance(lease, dict) or not lease:
            return {"ok": False, "status": "MONITOR_OWNER_UNKNOWN"}
        lease["handoff_acknowledged"] = True
        lease["handoff_acknowledged_at"] = _utc_now()
        lease["handoff_next_owner_id"] = str(next_owner_id)
        lease["handoff_acknowledged_by"] = str(acknowledged_by)
        write_json(MONITOR_OWNER_FILE, lease)
        return {"ok": True, "status": "MONITOR_HANDOFF_ACKNOWLEDGED", "lease": lease}


def release_monitor_owner_if_safe(*, owner_id: str | None = None, pid: int | None = None, generation: int | None = None) -> dict[str, Any]:
    owner_id = owner_id or current_monitor_owner_id()
    pid = int(pid if pid is not None else os.getpid())
    with position_transition_lock("monitor_lease.release"):
        active_positions = _open_or_pending_positions()
        lease = read_json(MONITOR_OWNER_FILE, {}) or {}
        if active_positions:
            if not isinstance(lease, dict) or not lease.get("handoff_acknowledged"):
                return {
                    "ok": False,
                    "status": "MONITOR_HANDOFF_REQUIRED_BEFORE_OWNER_EXIT",
                    "open_or_pending_positions_count": len(active_positions),
                }
        if isinstance(lease, dict) and lease:
            if str(lease.get("owner_id") or "") == owner_id and int(lease.get("pid") or -1) == pid:
                if generation is not None and int(lease.get("generation") or -1) != int(generation):
                    return {"ok": False, "status": "MONITOR_OWNER_GENERATION_STALE"}
                lease["status"] = "RELEASED"
                lease["released_at"] = _utc_now()
                write_json(MONITOR_OWNER_FILE, lease)
        return {"ok": True, "status": "MONITOR_OWNER_RELEASED"}


def session_shutdown_guard() -> dict[str, Any]:
    active = _open_or_pending_positions()
    if active:
        return {
            "ok": False,
            "status": "SESSION_SHUTDOWN_BLOCKED_OPEN_OR_PENDING_POSITIONS",
            "open_or_pending_positions_count": len(active),
            "symbols": sorted({_normalize_symbol(row.get("symbol")) for row in active if _normalize_symbol(row.get("symbol"))}),
        }
    return {"ok": True, "status": "SESSION_SHUTDOWN_ALLOWED"}


def stable_exit_idempotency_key(position: dict[str, Any], reason: str) -> str:
    base = (
        position.get("position_id")
        or position.get("order_id")
        or f"{_normalize_symbol(position.get('symbol'))}:{position.get('opened_at') or position.get('entry_time') or ''}"
    )
    return f"{base}:{str(reason or 'EXIT').upper()}"


NORMAL_EXIT_REASONS = {"STOP_LOSS", "STOP_LOSS_GAP", "STOP_LOSS_BREACH_PROTECTION", "TARGET"}


def _normal_exit_quote_ttl_seconds() -> float:
    try:
        return max(1.0, float(os.getenv("MONITOR_LTP_HARD_STALE_SECONDS", "15") or 15))
    except Exception:
        return 15.0


def validate_normal_exit_quote_evidence(
    evidence: dict[str, Any] | None,
    *,
    symbol: str | None = None,
    opened_at: Any = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    if not isinstance(evidence, dict):
        return {"ok": False, "status": "NORMAL_EXIT_QUOTE_EVIDENCE_REQUIRED"}
    missing = [
        key
        for key in (
            "symbol",
            "price",
            "source",
            "event_timestamp",
            "received_timestamp",
            "event_timestamp_source",
            "evidence_id",
            "evidence_type",
        )
        if evidence.get(key) in {None, ""}
    ]
    if missing:
        return {"ok": False, "status": "NORMAL_EXIT_QUOTE_EVIDENCE_INCOMPLETE", "missing": missing}
    try:
        price = float(evidence.get("price"))
    except Exception:
        price = float("nan")
    if not math.isfinite(price) or price <= 0:
        return {"ok": False, "status": "NORMAL_EXIT_QUOTE_PRICE_INVALID"}
    if str(evidence.get("evidence_type") or "").upper() != "LTP":
        return {"ok": False, "status": "NORMAL_EXIT_EVIDENCE_TYPE_INVALID"}
    if not evidence.get("freshness"):
        return {"ok": False, "status": "NORMAL_EXIT_QUOTE_NOT_FRESH"}
    if str(evidence.get("disagreement_status") or "") != "CONSENSUS_OK":
        return {
            "ok": False,
            "status": "NORMAL_EXIT_PROVIDER_DISAGREEMENT",
            "disagreement_status": evidence.get("disagreement_status"),
        }
    if not evidence.get("use_allowed_for_normal_exit"):
        return {
            "ok": False,
            "status": "NORMAL_EXIT_QUOTE_NOT_USABLE",
            "reason": evidence.get("rejection_reason") or evidence.get("reason"),
            "disagreement_status": evidence.get("disagreement_status"),
        }
    if evidence.get("event_timestamp_ambiguous"):
        return {"ok": False, "status": "NORMAL_EXIT_EVENT_TIMESTAMP_AMBIGUOUS"}
    if not event_time_source_allowed(evidence.get("event_timestamp_source")):
        return {"ok": False, "status": "NORMAL_EXIT_EVENT_TIMESTAMP_SOURCE_INVALID"}
    event = _parse_dt(evidence.get("event_timestamp"))
    received = _parse_dt(evidence.get("received_timestamp"))
    now_utc = (now or _utc_now_dt()).astimezone(timezone.utc)
    if event is None or received is None:
        return {"ok": False, "status": "NORMAL_EXIT_QUOTE_TIMESTAMP_INVALID"}
    if event > now_utc:
        return {"ok": False, "status": "NORMAL_EXIT_QUOTE_TIMESTAMP_FUTURE"}
    if event.astimezone(IST).date() != now_utc.astimezone(IST).date():
        return {"ok": False, "status": "NORMAL_EXIT_QUOTE_WRONG_TRADING_DAY"}
    if received > now_utc:
        return {"ok": False, "status": "NORMAL_EXIT_QUOTE_RECEIVED_TIMESTAMP_FUTURE"}
    if received < event:
        return {"ok": False, "status": "NORMAL_EXIT_QUOTE_RECEIVED_BEFORE_EVENT"}
    if (now_utc - event).total_seconds() > _normal_exit_quote_ttl_seconds():
        return {"ok": False, "status": "NORMAL_EXIT_QUOTE_STALE"}
    if symbol and _normalize_symbol(evidence.get("symbol")) != _normalize_symbol(symbol):
        return {"ok": False, "status": "NORMAL_EXIT_QUOTE_SYMBOL_MISMATCH"}
    if opened_at is not None:
        opened = _parse_dt(opened_at)
        if opened is None:
            return {"ok": False, "status": "NORMAL_EXIT_POSITION_OPEN_TIMESTAMP_INVALID"}
        if event < opened:
            return {"ok": False, "status": "NORMAL_EXIT_EVENT_BEFORE_POSITION_OPEN"}
    return {"ok": True, "status": "NORMAL_EXIT_QUOTE_OK", "evidence_id": evidence.get("evidence_id")}


def reserve_exit_pending(
    *,
    position_id: str | None = None,
    order_id: str | None = None,
    symbol: str | None = None,
    reason: str,
    idempotency_key: str | None = None,
    writer: str = "position-transition-owner",
    expected_generation: int | None = None,
    exit_quote_evidence: dict[str, Any] | None = None,
    exit_classification: str | None = None,
) -> dict[str, Any]:
    """Durably reserve OPEN -> EXIT_PENDING for PAPER JSON compatibility."""

    now = _utc_now()
    with position_transition_lock(writer):
        positions = read_json("positions.json", []) or []
        orders = read_json("orders.json", []) or []
        if not isinstance(positions, list):
            return {"ok": False, "status": "POSITIONS_SCHEMA_INVALID"}
        if not isinstance(orders, list):
            orders = []
        target: dict[str, Any] | None = None
        for row in positions:
            if not isinstance(row, dict):
                continue
            if position_id and str(row.get("position_id") or "") != str(position_id):
                continue
            if order_id and str(row.get("order_id") or "") != str(order_id):
                continue
            if symbol and _normalize_symbol(row.get("symbol")) != _normalize_symbol(symbol):
                continue
            if _active_status(row.get("status")) in {"OPEN", "EXIT_PENDING", "CLOSED"}:
                target = row
                break
        if target is None:
            return {"ok": False, "status": "POSITION_NOT_FOUND"}
        key = idempotency_key or stable_exit_idempotency_key(target, reason)
        status = _active_status(target.get("status"))
        if target.get("exit_request_id") == key and status in {"EXIT_PENDING", "CLOSED"}:
            return {
                "ok": True,
                "status": f"IDEMPOTENT_{status}",
                "idempotency_key": key,
                "generation": int(target.get("generation") or 0),
            }
        if status != "OPEN":
            return {"ok": False, "status": "INVALID_POSITION_STATE", "position_status": status}
        if (
            str(exit_classification or "").upper() == "NORMAL"
            or str(reason or "").upper() in NORMAL_EXIT_REASONS
        ):
            validation = validate_normal_exit_quote_evidence(
                exit_quote_evidence,
                symbol=_normalize_symbol(target.get("symbol")),
                opened_at=target.get("opened_at") or target.get("entry_time"),
            )
            if not validation.get("ok"):
                return validation
        generation = int(target.get("generation") or 0)
        if expected_generation is not None and generation != int(expected_generation):
            return {
                "ok": False,
                "status": "POSITION_GENERATION_STALE",
                "expected_generation": expected_generation,
                "actual_generation": generation,
            }
        next_generation = generation + 1
        target["status"] = "EXIT_PENDING"
        target["exit_pending"] = True
        target["exit_request_id"] = key
        target["exit_reason"] = reason
        if isinstance(exit_quote_evidence, dict):
            target["exit_quote"] = exit_quote_evidence
            target["exit_quote_evidence_id"] = exit_quote_evidence.get("evidence_id")
            target["exit_quote_source"] = exit_quote_evidence.get("source")
            target["exit_quote_event_timestamp"] = exit_quote_evidence.get("event_timestamp")
        target["exit_requested_at"] = now
        target["exit_requested_by"] = writer
        target["generation"] = next_generation
        for order in orders:
            if isinstance(order, dict) and str(order.get("order_id") or "") == str(target.get("order_id") or ""):
                order["status"] = "EXIT_PENDING"
                order["exit_request_id"] = key
                order["exit_reason"] = reason
                if isinstance(exit_quote_evidence, dict):
                    order["exit_quote"] = exit_quote_evidence
                    order["exit_quote_evidence_id"] = exit_quote_evidence.get("evidence_id")
                    order["exit_quote_source"] = exit_quote_evidence.get("source")
                    order["exit_quote_event_timestamp"] = exit_quote_evidence.get("event_timestamp")
                order["exit_requested_at"] = now
                order["generation"] = int(order.get("generation") or 0) + 1
        write_json("positions.json", positions)
        write_json("orders.json", orders)
        append_json(
            EXIT_INTENTS_FILE,
            {
                "time": now,
                "status": "EXIT_PENDING",
                "position_id": target.get("position_id"),
                "order_id": target.get("order_id"),
                "symbol": target.get("symbol"),
                "reason": reason,
                "idempotency_key": key,
                "writer": writer,
                "generation": next_generation,
                "exit_quote_evidence": exit_quote_evidence if isinstance(exit_quote_evidence, dict) else None,
            },
        )
        append_json(
            TRANSITION_EVENTS_FILE,
            {
                "time": now,
                "event": "POSITION_EXIT_PENDING",
                "from_state": "OPEN",
                "to_state": "EXIT_PENDING",
                "position_id": target.get("position_id"),
                "order_id": target.get("order_id"),
                "symbol": target.get("symbol"),
                "idempotency_key": key,
                "generation": next_generation,
                "exit_quote_evidence_id": exit_quote_evidence.get("evidence_id") if isinstance(exit_quote_evidence, dict) else None,
            },
        )
        return {
            "ok": True,
            "status": "EXIT_PENDING",
            "idempotency_key": key,
            "generation": next_generation,
        }


def _pnl(direction: str, entry: float, exit_price: float, quantity: int) -> float:
    if str(direction or "").upper() == "BUY":
        return round((exit_price - entry) * quantity, 2)
    return round((entry - exit_price) * quantity, 2)


def _read_list(name: str) -> list[Any]:
    value = read_json(name, []) or []
    return value if isinstance(value, list) else []


def _append_unique(name: str, item: dict[str, Any], *, idempotency_key: str, event: str | None = None) -> None:
    rows = _read_list(name)
    for row in rows:
        if not isinstance(row, dict):
            continue
        payload = row.get("payload") if isinstance(row.get("payload"), dict) else row
        if payload.get("idempotency_key") == idempotency_key and (
            event is None or row.get("event") == event or payload.get("event") == event
        ):
            return
    append_json(name, item)


def _daily_posted_keys(daily: dict[str, Any]) -> set[str]:
    raw = daily.get("posted_exit_idempotency_keys") or []
    return {str(item) for item in raw if str(item)}


def _mark_daily_posted(daily: dict[str, Any], key: str, pnl: float) -> dict[str, Any]:
    posted = _daily_posted_keys(daily)
    if key not in posted:
        daily["trades"] = int(daily.get("trades", 0) or 0) + 1
        daily["realized_pnl"] = round(float(daily.get("realized_pnl", 0) or 0) + pnl, 2)
        posted.add(key)
        daily["posted_exit_idempotency_keys"] = sorted(posted)
    return daily


def commit_exit_fill(
    *,
    idempotency_key: str,
    exit_price: float,
    reason: str | None = None,
    writer: str = "position-transition-owner",
    fault_injection: Any | None = None,
) -> dict[str, Any]:
    """Close a reserved EXIT_PENDING PAPER position under the owner lock.

    The JSON compatibility layer cannot provide SQLite-level multi-file WAL
    atomicity. This function is the single JSON/CAS boundary before canonical
    activation and is replay-repairable by idempotency key.
    """

    def fault(step: str) -> None:
        if callable(fault_injection):
            fault_injection(step)

    now = _utc_now()
    with position_transition_lock(writer):
        fault("before_read")
        positions = read_json("positions.json", []) or []
        orders = read_json("orders.json", []) or []
        daily = read_json("daily_state.json", {}) or {}
        if not isinstance(positions, list):
            return {"ok": False, "status": "POSITIONS_SCHEMA_INVALID"}
        if not isinstance(orders, list):
            orders = []
        if not isinstance(daily, dict):
            daily = {}
        target = next(
            (
                row
                for row in positions
                if isinstance(row, dict)
                and str(row.get("exit_request_id") or "") == str(idempotency_key)
            ),
            None,
        )
        if target is None:
            return {"ok": False, "status": "EXIT_INTENT_NOT_FOUND"}
        status = _active_status(target.get("status"))
        if status not in {"EXIT_PENDING", "CLOSED"}:
            return {"ok": False, "status": "POSITION_NOT_EXIT_PENDING"}
        quantity = max(1, int(float(target.get("quantity") or 1)))
        entry = float(target.get("entry_price") or 0.0)
        fill = float(exit_price)
        pnl = float(target.get("pnl")) if status == "CLOSED" and target.get("pnl") not in {None, ""} else _pnl(str(target.get("direction") or ""), entry, fill, quantity)
        reason_text = reason or target.get("exit_reason") or "EXIT_FILL"
        journal = read_json(EXIT_COMMIT_JOURNAL_FILE, {}) or {}
        if not isinstance(journal, dict):
            journal = {}
        journal[idempotency_key] = {
            "status": "IN_PROGRESS",
            "updated_at": now,
            "position_id": target.get("position_id"),
            "order_id": target.get("order_id"),
            "symbol": target.get("symbol"),
            "exit_price": fill,
            "reason": reason_text,
            "pnl": pnl,
            "writer": writer,
        }
        fault("before_exit_commit_journal")
        write_json(EXIT_COMMIT_JOURNAL_FILE, journal)
        fault("after_exit_commit_journal")
        fault("after_pnl_before_mutation")
        generation = int(target.get("generation") or 0) + (0 if status == "CLOSED" else 1)
        target.update(
            {
                "status": "CLOSED",
                "exit_pending": False,
                "paper_exit_order_created": True,
                "paper_only": True,
                "exit_reason": reason_text,
                "exit_price": fill,
                "exit_fill_price": fill,
                "exit_trigger_price": target.get("exit_trigger_price", fill),
                "exit_time": now,
                "closed_at": now,
                "pnl": pnl,
                "generation": generation,
                "real_broker_order_path_called": False,
                "credentials_printed": False,
            }
        )
        fault("before_position_update")
        write_json("positions.json", positions)
        fault("after_position_update")
        for order in orders:
            if isinstance(order, dict) and str(order.get("order_id") or "") == str(target.get("order_id") or ""):
                order.update(
                    {
                        "status": "CLOSED",
                        "exit_request_id": idempotency_key,
                        "paper_exit_order_created": True,
                        "paper_only": True,
                        "exit_reason": target.get("exit_reason"),
                        "exit_price": fill,
                        "exit_fill_price": fill,
                        "exit_time": now,
                        "closed_at": now,
                        "pnl": pnl,
                        "generation": int(order.get("generation") or 0) + 1,
                        "real_broker_order_path_called": False,
                        "credentials_printed": False,
                    }
                )
        fault("before_order_update")
        write_json("orders.json", orders)
        fault("after_order_update")
        fault("before_pnl_posting")
        daily = _mark_daily_posted(daily, idempotency_key, pnl)
        write_json("daily_state.json", daily)
        fault("after_pnl_posting")
        transition_event = {
            "time": now,
            "event": "POSITION_CLOSED",
            "from_state": "EXIT_PENDING",
            "to_state": "CLOSED",
            "position_id": target.get("position_id"),
            "order_id": target.get("order_id"),
            "symbol": target.get("symbol"),
            "idempotency_key": idempotency_key,
            "generation": generation,
            "pnl": pnl,
            "exit_quote_evidence_id": target.get("exit_quote_evidence_id"),
            "exit_quote": target.get("exit_quote") if isinstance(target.get("exit_quote"), dict) else None,
        }
        _append_unique(
            TRANSITION_EVENTS_FILE,
            transition_event,
            idempotency_key=idempotency_key,
            event="POSITION_CLOSED",
        )
        fault("before_audit_event")
        audit_item = {
            "time": now,
            "event": "POSITION_TRANSITION_OWNER_CLOSED",
            "payload": {
                "position_id": target.get("position_id"),
                "order_id": target.get("order_id"),
                "symbol": target.get("symbol"),
                "idempotency_key": idempotency_key,
                "writer": writer,
                "exit_quote_evidence_id": target.get("exit_quote_evidence_id"),
                "exit_quote": target.get("exit_quote") if isinstance(target.get("exit_quote"), dict) else None,
            },
        }
        _append_unique(
            "audit_log.json",
            audit_item,
            idempotency_key=idempotency_key,
            event="POSITION_TRANSITION_OWNER_CLOSED",
        )
        _append_unique(
            "trade_journal.json",
            {"time": now, "event": "POSITION_TRANSITION_OWNER_CLOSED", "payload": dict(audit_item["payload"], pnl=pnl)},
            idempotency_key=idempotency_key,
            event="POSITION_TRANSITION_OWNER_CLOSED",
        )
        fault("after_audit_event")
        journal[idempotency_key]["status"] = "COMPLETE"
        journal[idempotency_key]["completed_at"] = _utc_now()
        fault("before_final_close_acknowledgement")
        write_json(EXIT_COMMIT_JOURNAL_FILE, journal)
        fault("after_final_close_acknowledgement")
        return {
            "ok": True,
            "status": "IDEMPOTENT_CLOSED" if status == "CLOSED" else "CLOSED",
            "idempotency_key": idempotency_key,
            "position_id": target.get("position_id"),
            "generation": generation,
            "pnl": pnl,
        }
