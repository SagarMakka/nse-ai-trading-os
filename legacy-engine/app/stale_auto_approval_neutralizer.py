from __future__ import annotations

import os
import subprocess
from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

from app.paper_auto_approval_state import (
    AUTO_APPROVAL_STALE_DIAGNOSTIC,
    AUTO_APPROVAL_WITHOUT_SESSION_BLOCKER,
    NEUTRALIZED_STALE_SESSION,
    STALE_AUTO_APPROVAL_NEUTRALIZER_COMMAND,
    STOPPED_SESSION_INACTIVE,
)
from app.paper_runtime_lifecycle import canonical_paper_runtime_lifecycle
from app.storage import append_json, read_json, write_json

IST = ZoneInfo("Asia/Kolkata")

SUCCESS_NEXT_SAFE_ACTION = "nse-start"
BLOCKED_CHECK_LIFECYCLE = "CHECK_PAPER_RUNTIME_LIFECYCLE"
BLOCKED_MONITOR = "nse-paper-watch --once"
BLOCKED_CHECK_EXIT = "CHECK_PAPER_EXIT_LIFECYCLE"


def _now_iso(now: datetime | None = None) -> str:
    return (now or datetime.now(timezone.utc)).astimezone(IST).isoformat()


def _today_ist(now: datetime | None = None) -> str:
    return (now or datetime.now(timezone.utc)).astimezone(IST).date().isoformat()


def _upper(value: Any, default: str = "") -> str:
    text = str(value or default or "").upper().strip()
    return text or default


def _as_list(value: Any) -> list[dict[str, Any]]:
    return [row for row in value if isinstance(row, dict)] if isinstance(value, list) else []


def _cfg_flag(cfg: Any | None, name: str, default: bool = False) -> bool:
    if cfg is None:
        return default
    try:
        return bool(getattr(cfg, name, default))
    except Exception:
        return default


def _load_cfg() -> Any | None:
    try:
        from app.config import load_config

        return load_config()
    except Exception:
        return None


def _live_flags(cfg: Any | None) -> dict[str, Any]:
    mode_state = read_json("mode_state.json", {"TRADING_MODE": "PAPER"}) or {}
    trading_mode = _upper(
        getattr(cfg, "trading_mode", None)
        if cfg is not None
        else mode_state.get("TRADING_MODE"),
        "PAPER",
    )
    live_order_enabled = _cfg_flag(
        cfg,
        "dhan_live_order_enabled",
        _cfg_flag(cfg, "live_order_enabled", False),
    )
    allow_live_trading = _cfg_flag(cfg, "allow_live_trading", False)
    live_not_allowed = bool(trading_mode == "PAPER" and not live_order_enabled and not allow_live_trading)
    return {
        "trading_mode": trading_mode,
        "live_not_allowed": live_not_allowed,
        "live_order_enabled": live_order_enabled,
        "allow_live_trading": allow_live_trading,
    }


def _position_open(row: dict[str, Any]) -> bool:
    return _upper(row.get("mode"), "PAPER") == "PAPER" and _upper(row.get("status")) == "OPEN"


def _order_status(row: dict[str, Any]) -> str:
    return _upper(row.get("status") or row.get("order_status") or row.get("state"), "UNKNOWN")


def _pending_order(row: dict[str, Any]) -> bool:
    if bool(row.get("blocked")):
        return False
    return _order_status(row) in {
        "PENDING",
        "OPEN",
        "TRIGGER_PENDING",
        "PAPER_ORDER_READY",
        "PAPER_SESSION_ORDER_PLACED",
        "ORDER_PLACED",
        "ENTRY_CONFIRMED",
    }


def _pending_exit(row: dict[str, Any]) -> bool:
    status = _order_status(row)
    side = _upper(row.get("side") or row.get("direction") or row.get("transaction_type"))
    reason = _upper(row.get("exit_reason") or row.get("reason"))
    return bool(status in {"EXIT_PENDING", "PENDING_EXIT"} or (side in {"SELL", "EXIT"} and "EXIT" in reason and _pending_order(row)))


def _real_broker_order_path_called(*payloads: Any) -> bool:
    def contains(value: Any) -> bool:
        if isinstance(value, dict):
            if bool(value.get("real_broker_order_path_called")):
                return True
            return any(contains(v) for v in value.values())
        if isinstance(value, list):
            return any(contains(item) for item in value)
        return False

    return any(contains(payload) for payload in payloads)


def detect_active_broker_order_process_count() -> int:
    """Return a count only; never expose process command lines in operator output."""
    try:
        proc = subprocess.run(
            ["ps", "-eo", "pid=,command="],
            text=True,
            capture_output=True,
            timeout=5,
        )
    except Exception:
        return 0
    if proc.returncode != 0:
        return 0
    own_pid = os.getpid()
    patterns = (
        "scripts/paper_session_loop.py",
        "scripts/paper_eod_squareoff.py",
        "scripts/eod_paper_reconcile.py",
        "app.paper_broker",
        "app.dhan_broker",
        "broker_order",
    )
    count = 0
    for line in proc.stdout.splitlines():
        parts = line.strip().split(None, 1)
        if len(parts) != 2:
            continue
        try:
            pid = int(parts[0])
        except ValueError:
            continue
        if pid == own_pid:
            continue
        command = parts[1]
        if "neutralize_stale_auto_approval.py" in command:
            continue
        if any(pattern in command for pattern in patterns):
            count += 1
    return count


def _session_activity(
    *,
    session_process_active: bool | None = None,
    session_tmux_active: bool | None = None,
) -> tuple[bool, bool]:
    if session_process_active is not None and session_tmux_active is not None:
        return bool(session_process_active), bool(session_tmux_active)
    try:
        from app.paper_session_control import CANONICAL_PAPER_SESSION, canonical_paper_session_active, tmux_session_exists

        process_active = bool(canonical_paper_session_active()) if session_process_active is None else bool(session_process_active)
        tmux_active = bool(tmux_session_exists(CANONICAL_PAPER_SESSION)) if session_tmux_active is None else bool(session_tmux_active)
        return process_active, tmux_active
    except Exception:
        return bool(session_process_active), bool(session_tmux_active)


def _blocked(reason: str, *, next_safe_action: str, details: dict[str, Any]) -> dict[str, Any]:
    return {
        "status": "BLOCKED",
        "STALE_AUTO_APPROVAL_NEUTRALIZED": False,
        "reason": reason,
        "next_safe_action": next_safe_action,
        **details,
    }


def _safety_details(
    *,
    cfg: Any | None,
    session_process_active: bool | None,
    session_tmux_active: bool | None,
    active_broker_order_process_count: int | None,
    now: datetime | None,
) -> dict[str, Any]:
    positions = _as_list(read_json("positions.json", []) or [])
    orders = _as_list(read_json("orders.json", []) or [])
    journal = read_json("trade_journal.json", []) or []
    auto = read_json("war_room_paper_auto_approval.json", {}) or {}
    if not isinstance(auto, dict):
        auto = {}
    session = read_json("paper_session_state.json", {}) or {}
    if not isinstance(session, dict):
        session = {}

    process_active, tmux_active = _session_activity(
        session_process_active=session_process_active,
        session_tmux_active=session_tmux_active,
    )
    broker_order_count = (
        detect_active_broker_order_process_count()
        if active_broker_order_process_count is None
        else int(active_broker_order_process_count)
    )
    open_positions = [row for row in positions if _position_open(row)]
    pending_exits = [row for row in orders if _pending_exit(row)]
    flags = _live_flags(cfg)
    broker_called = _real_broker_order_path_called(auto, session, orders, positions, journal)
    lifecycle = canonical_paper_runtime_lifecycle(
        cfg=cfg,
        paper_session_state=session,
        auto_approval_state=auto,
        orders=orders,
        positions=positions,
        session_process_active=process_active,
        session_tmux_active=tmux_active,
        market_open=True,
        now=now,
    )
    return {
        "positions": positions,
        "orders": orders,
        "journal": journal,
        "auto": auto,
        "session": session,
        "live_flags": flags,
        "real_broker_order_path_called": broker_called,
        "open_positions_count": len(open_positions),
        "pending_exits_count": len(pending_exits),
        "paper_session_process_active": process_active,
        "paper_session_tmux_active": tmux_active,
        "active_broker_order_process_count": broker_order_count,
        "paper_runtime_lifecycle": lifecycle,
        "trading_date": _today_ist(now),
    }


def evaluate_neutralizer_preconditions(
    *,
    cfg: Any | None = None,
    session_process_active: bool | None = None,
    session_tmux_active: bool | None = None,
    active_broker_order_process_count: int | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    cfg = _load_cfg() if cfg is None else cfg
    details = _safety_details(
        cfg=cfg,
        session_process_active=session_process_active,
        session_tmux_active=session_tmux_active,
        active_broker_order_process_count=active_broker_order_process_count,
        now=now,
    )
    flags = details["live_flags"]
    lifecycle = details["paper_runtime_lifecycle"]
    lifecycle_blockers = [str(item) for item in lifecycle.get("blockers") or []]
    auto_state = str(lifecycle.get("paper_auto_approval_state") or "")
    diagnostic_present = bool(
        "AUTO_APPROVAL_WITHOUT_SESSION" in lifecycle_blockers
        or auto_state in {AUTO_APPROVAL_WITHOUT_SESSION_BLOCKER, AUTO_APPROVAL_STALE_DIAGNOSTIC}
    )
    public_details = {
        "trading_mode": flags["trading_mode"],
        "live_not_allowed": flags["live_not_allowed"],
        "live_order_enabled": flags["live_order_enabled"],
        "allow_live_trading": flags["allow_live_trading"],
        "real_broker_order_path_called": details["real_broker_order_path_called"],
        "open_positions_count": details["open_positions_count"],
        "pending_exits_count": details["pending_exits_count"],
        "paper_session_process_active": details["paper_session_process_active"],
        "paper_session_tmux_active": details["paper_session_tmux_active"],
        "active_broker_order_process_count": details["active_broker_order_process_count"],
        "paper_auto_approval_state": lifecycle.get("paper_auto_approval_state"),
        "paper_lifecycle_status": lifecycle.get("lifecycle_status"),
        "paper_lifecycle_blockers": lifecycle_blockers,
        "paper_lifecycle_next_safe_action": lifecycle.get("next_safe_action"),
    }

    if flags["trading_mode"] != "PAPER":
        return _blocked("TRADING_MODE_NOT_PAPER", next_safe_action=BLOCKED_CHECK_LIFECYCLE, details=public_details)
    if flags["live_not_allowed"] is not True:
        return _blocked("LIVE_NOT_ALLOWED_FALSE", next_safe_action=BLOCKED_CHECK_LIFECYCLE, details=public_details)
    if flags["live_order_enabled"] is not False:
        return _blocked("LIVE_ORDER_ENABLED_TRUE", next_safe_action=BLOCKED_CHECK_LIFECYCLE, details=public_details)
    if flags["allow_live_trading"] is not False:
        return _blocked("ALLOW_LIVE_TRADING_TRUE", next_safe_action=BLOCKED_CHECK_LIFECYCLE, details=public_details)
    if details["real_broker_order_path_called"] is not False:
        return _blocked("REAL_BROKER_ORDER_PATH_CALLED_TRUE", next_safe_action=BLOCKED_CHECK_LIFECYCLE, details=public_details)
    if details["open_positions_count"] != 0:
        return _blocked("OPEN_POSITIONS_PRESENT", next_safe_action=BLOCKED_MONITOR, details=public_details)
    if details["pending_exits_count"] != 0:
        return _blocked("PENDING_EXITS_PRESENT", next_safe_action=BLOCKED_CHECK_EXIT, details=public_details)
    if details["paper_session_process_active"] or details["paper_session_tmux_active"]:
        return _blocked("ACTIVE_PAPER_SESSION_PROCESS", next_safe_action=BLOCKED_MONITOR, details=public_details)
    if details["active_broker_order_process_count"] != 0:
        return _blocked("ACTIVE_BROKER_OR_ORDER_PROCESS", next_safe_action=BLOCKED_MONITOR, details=public_details)
    if not diagnostic_present:
        return _blocked("STALE_AUTO_APPROVAL_BLOCKER_NOT_PRESENT", next_safe_action=BLOCKED_CHECK_LIFECYCLE, details=public_details)

    return {
        "status": "SAFE_TO_NEUTRALIZE",
        **public_details,
        "_details": details,
    }


def neutralize_stale_auto_approval(
    *,
    cfg: Any | None = None,
    reason: str = "AUTO_APPROVAL_WITHOUT_SESSION",
    session_process_active: bool | None = None,
    session_tmux_active: bool | None = None,
    active_broker_order_process_count: int | None = None,
    now: datetime | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    now = now or datetime.now(timezone.utc)
    precheck = evaluate_neutralizer_preconditions(
        cfg=cfg,
        session_process_active=session_process_active,
        session_tmux_active=session_tmux_active,
        active_broker_order_process_count=active_broker_order_process_count,
        now=now,
    )
    if precheck.get("status") != "SAFE_TO_NEUTRALIZE":
        return precheck

    details = precheck.pop("_details")
    timestamp = _now_iso(now)
    reason_text = str(reason or "AUTO_APPROVAL_WITHOUT_SESSION")
    auto_before = dict(details["auto"])
    session_before = dict(details["session"])
    audit_record = {
        "event": "STALE_AUTO_APPROVAL_NEUTRALIZED",
        "timestamp": timestamp,
        "reason": reason_text,
        "previous_auto_status": auto_before.get("status"),
        "previous_auto_enabled": bool(auto_before.get("enabled")),
        "previous_session_status": session_before.get("status"),
        "open_positions_count": 0,
        "pending_exits_count": 0,
        "real_broker_order_path_called": False,
        "command": STALE_AUTO_APPROVAL_NEUTRALIZER_COMMAND,
    }

    if dry_run:
        return {
            "status": "DRY_RUN",
            "STALE_AUTO_APPROVAL_NEUTRALIZED": False,
            "would_neutralize": True,
            "reason": reason_text,
            "next_safe_action": SUCCESS_NEXT_SAFE_ACTION,
            **{k: v for k, v in precheck.items() if not k.startswith("_")},
        }

    auto_audit = list(auto_before.get("neutralization_audit") or [])
    auto_audit.append(audit_record)
    auto_after = {
        **auto_before,
        "enabled": False,
        "status": NEUTRALIZED_STALE_SESSION,
        "paper_auto_approval": NEUTRALIZED_STALE_SESSION,
        "paper_auto_approval_status": NEUTRALIZED_STALE_SESSION,
        "paper_auto_approval_policy": STOPPED_SESSION_INACTIVE,
        "date": _today_ist(now),
        "stopped_at": timestamp,
        "neutralized_at": timestamp,
        "reason": reason_text,
        "neutralization_reason": reason_text,
        "paper_only": True,
        "live_order_enabled": False,
        "allow_live_trading": False,
        "real_broker_order_path_called": False,
        "credentials_printed": False,
        "neutralization_audit": auto_audit,
    }

    session_audit = list(session_before.get("neutralization_audit") or [])
    session_audit.append(audit_record)
    session_after = {
        **session_before,
        "status": "STOPPED_CLEAN",
        "lifecycle_status": "HISTORICAL_DIAGNOSTIC",
        "historical_status": session_before.get("historical_status") or session_before.get("status"),
        "historical_diagnostic_status": session_before.get("status"),
        "stopped_at": timestamp,
        "neutralized_at": timestamp,
        "neutralization_reason": reason_text,
        "paper_only": True,
        "open_positions_count_at_neutralization": 0,
        "real_broker_order_path_called": False,
        "credentials_printed": False,
        "neutralization_audit": session_audit,
        "updated_at": timestamp,
    }

    from app.runtime_lifecycle_coordinator import write_auto_approval_state

    write_auto_approval_state(
        enabled=False,
        status=str(auto_after.get("status") or NEUTRALIZED_STALE_SESSION),
        reason=str(auto_after.get("reason") or reason_text),
        extra=auto_after,
    )
    write_json("paper_session_state.json", session_after)
    append_json("audit_log.json", audit_record)

    return {
        "status": "OK",
        "STALE_AUTO_APPROVAL_NEUTRALIZED": True,
        "open_positions_count": 0,
        "pending_exits_count": 0,
        "real_broker_order_path_called": False,
        "paper_auto_approval_status": NEUTRALIZED_STALE_SESSION,
        "paper_session_state": "STOPPED_CLEAN",
        "stale_session_marked": "HISTORICAL_DIAGNOSTIC",
        "reason": reason_text,
        "neutralized_at": timestamp,
        "next_safe_action": SUCCESS_NEXT_SAFE_ACTION,
    }
