#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time
from threading import Event, Thread
from datetime import datetime, time as dtime, timezone
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.decision_ledger import append_decision_event, enrich_decision_summary
from app.agent_bridge import approve_candidate_and_execute
from app.candidate_normalizer import normalize_candidates
from app.config import load_config
from app.dhan_market_data import data_status, provider_readiness_state
from app.exchange_calendar import calendar_status, should_skip_provider
from app.market_context import market_context
from app.position_monitor import FAST_LOOP_INTERVAL_SECONDS, start_background_monitor, stop_background_monitor, write_heartbeat
from app.position_transition_owner import acquire_monitor_lease, current_monitor_owner_id, heartbeat_monitor_lease, session_shutdown_guard
from app.paper_auto_approval_state import canonical_paper_auto_approval
from app.provider_readiness import provider_entry_block_reasons, provider_partial_entry_authority
from app.position_manager import force_close_open_paper_positions, update_positions
from app.risk_engine import max_open_positions_for_mode, max_trades_per_day_for_mode, paper_trades_today, validate as risk_validate
from app.self_heal import agents_pipeline_diagnostics, liquidity_diagnostics, paper_readiness, strategy_diagnostics, trade_blockers
from app import storage
from app.storage import critical_state_blocker, read_json, state_file_health, write_json
from app.universe_discovery import final_30_lock_status, runtime_candidates
from app.final30_readiness_overlay import finalize_final30_ready_row, overlay_final30_provider_ready
from app.adaptive_universe import adaptive_status
from app.universe_scanner import latest_scan, scanner_enabled
from app.war_room_os import cycle_run, session_start, session_stop
from zoneinfo import ZoneInfo

LOCK_FILE = storage.DATA / "paper_session.lock"
STOP_FILE = storage.DATA / "paper_session_stop.json"
STATE_FILE = "paper_session_state.json"
HEARTBEAT_FILE = storage.DATA / "paper_session_cycles.jsonl"
_DEFAULT_LOCK_FILE = LOCK_FILE
_DEFAULT_STOP_FILE = STOP_FILE
_DEFAULT_HEARTBEAT_FILE = HEARTBEAT_FILE
STALE_LOCK_SECONDS = 900
RUNTIME_FAILURE_LIMIT = 20
IST = ZoneInfo("Asia/Kolkata")
SAFE_CONTINUE_STATUSES = {
    "CORE_DATA_READY",
    "CORE_LTP_ONLY",
    "CANDLES_PARTIAL_STRATEGY_READY",
    "DATA_NOT_READY",
    "DATA_NOT_READY_CANDLES",
    "DATA_NOT_READY_LTP",
    "DHAN_CANDLE_PROVIDER_ERROR",
    "DHAN_COOLDOWN_ACTIVE",
    "DHAN_TOKEN_UNAUTHORIZED",
    "NO_VALID_SETUP_BUT_SYSTEM_READY",
    "NO_STRATEGY_SETUP",
    "NO_TRADE",
    "PROVIDER_ERROR",
    "SYSTEM_READY_NO_TRADE",
    "TECHNICAL_BLOCKER_RUNTIME",
    "PAPER_READY_WAITING_FOR_SIGNAL",
    "PAPER_ORDER_READY",
    "PAPER_SESSION_RUNNING",
    "PAPER_SESSION_NO_VALID_SETUP",
    "PAPER_SESSION_ORDER_PLACED",
    "PAPER_SESSION_MONITORING_POSITION",
    "PAPER_SESSION_EOD_SQUAREOFF",
}


def _data_root() -> Path:
    return storage.get_state_root()


def _lock_file() -> Path:
    return _data_root() / "paper_session.lock" if LOCK_FILE == _DEFAULT_LOCK_FILE else Path(LOCK_FILE)


def _stop_file() -> Path:
    return _data_root() / "paper_session_stop.json" if STOP_FILE == _DEFAULT_STOP_FILE else Path(STOP_FILE)


def _heartbeat_file() -> Path:
    return _data_root() / "paper_session_cycles.jsonl" if HEARTBEAT_FILE == _DEFAULT_HEARTBEAT_FILE else Path(HEARTBEAT_FILE)
RECOVERABLE_TEXT = {
    "CACHE",
    "CANDLE",
    "CANDLES",
    "CORE_LTP_ONLY",
    "DHAN_CANDLE_PROVIDER_ERROR",
    "DNS",
    "NO_CURRENT_CANDIDATE",
    "NO_STRATEGY_SETUP",
    "NO_TRADE",
    "PROVIDER",
    "STALE",
    "TIMEOUT",
}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _ist_now() -> datetime:
    return datetime.now(IST)


def _parse_hhmm(value: str, default: str) -> dtime:
    try:
        hh, mm = str(value or default).split(":", 1)
        return dtime(int(hh), int(mm))
    except Exception:
        hh, mm = default.split(":", 1)
        return dtime(int(hh), int(mm))


def _eod_config(cfg) -> dict[str, Any]:
    return {
        "eod_squareoff_enabled": bool(getattr(cfg, "eod_force_close_paper_positions", True)),
        "no_new_entries_after": getattr(cfg, "nse_no_new_entries_after_ist", "15:10"),
        "force_exit_after": getattr(cfg, "nse_force_exit_after_ist", "15:20"),
        "market_close_time": getattr(cfg, "nse_market_close_ist", "15:30"),
    }


def _eod_window(cfg, now_ist: datetime | None = None) -> dict[str, Any]:
    now_ist = now_ist or _ist_now()
    settings = _eod_config(cfg)
    no_new = _parse_hhmm(settings["no_new_entries_after"], "15:10")
    force_exit = _parse_hhmm(settings["force_exit_after"], "15:20")
    return {
        **settings,
        "no_new_entries_active": now_ist.time() >= no_new,
        "force_exit_active": now_ist.time() >= force_exit,
        "ist_time": now_ist.strftime("%H:%M:%S"),
        "target_date": now_ist.date().isoformat(),
    }


def _eod_fields(cfg, result: dict[str, Any] | None = None) -> dict[str, Any]:
    window = _eod_window(cfg)
    result = result or {}
    return {
        "eod_squareoff_enabled": window["eod_squareoff_enabled"],
        "no_new_entries_after": window["no_new_entries_after"],
        "force_exit_after": window["force_exit_after"],
        "eod_force_close_status": result.get("status"),
        "eod_force_close_reason": result.get("reason"),
        "eod_missing_price_symbols": result.get("missing_price_symbols") or [],
        "eod_closed_positions_count": result.get("closed_positions_count", 0),
    }


def _force_close_eod(cfg, reason: str) -> dict[str, Any]:
    window = _eod_window(cfg)
    if not window["eod_squareoff_enabled"]:
        return {"ok": True, "status": "EOD_FORCE_CLOSE_DISABLED", "closed_positions_count": 0}
    from app.market_data_router import create_default_market_data_router

    symbols = sorted(
        {
            str(row.get("symbol") or "").upper()
            for row in _open_positions()
            if str(row.get("symbol") or "").strip()
        }
    )
    report = create_default_market_data_router(
        cfg,
        include_dhan_provider=True,
        force_refresh=True,
    ).build_report(symbols, include_candles=False)
    exit_quotes = {
        row.symbol: row.exit_quote
        for row in report.symbols
        if row.exit_quote is not None
    }
    return force_close_open_paper_positions(
        reason=reason,
        target_date=window["target_date"],
        exit_quotes=exit_quotes,
    )


def _read_lock() -> dict[str, Any]:
    try:
        return json.loads(_lock_file().read_text())
    except Exception:
        return {}


def _pid_alive(pid: int | None) -> bool:
    if not pid or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except Exception:
        return False


def _lock_age_seconds() -> float:
    try:
        return max(0.0, time.time() - _lock_file().stat().st_mtime)
    except Exception:
        return 0.0


def _lock_is_stale() -> bool:
    lock = _read_lock()
    pid = int(lock.get("pid") or 0)
    return not _pid_alive(pid) or _lock_age_seconds() > STALE_LOCK_SECONDS


def _fsync_parent(path: Path) -> None:
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
    descriptor = os.open(str(path.parent), flags)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _atomic_write_lock(payload: dict[str, Any]) -> None:
    lock_file = _lock_file()
    lock_file.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{lock_file.name}.",
        suffix=".tmp",
        dir=str(lock_file.parent),
    )
    temporary = Path(temporary_name)
    descriptor_open = True
    try:
        os.fchmod(descriptor, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            descriptor_open = False
            json.dump(payload, handle, indent=2, default=str)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, lock_file)
        os.chmod(lock_file, 0o600)
        _fsync_parent(lock_file)
    finally:
        if descriptor_open:
            os.close(descriptor)
        temporary.unlink(missing_ok=True)


def acquire_lock(dry_run: bool = False) -> tuple[bool, dict[str, Any]]:
    _data_root().mkdir(parents=True, exist_ok=True)
    lock_file = _lock_file()
    if lock_file.exists():
        if not _lock_is_stale():
            return False, {"status": "PAPER_SESSION_LOCKED", "lock": _read_lock()}
        lock_file.unlink(missing_ok=True)
    runtime_lease: dict[str, Any] = {}
    if not dry_run:
        try:
            from app.runtime_lifecycle_coordinator import claim_runtime_lease_for_current_process

            claim = claim_runtime_lease_for_current_process(command="nse-paper-session --interval-seconds 60")
            if not claim.get("ok"):
                return False, {
                    "status": "PAPER_SESSION_RUNTIME_LEASE_CLAIM_BLOCKED",
                    "reason": claim.get("status") or "RUNTIME_LEASE_CLAIM_FAILED",
                    "runtime_lease_claim": claim,
                }
            runtime_lease = claim.get("lease") or {}
        except Exception as exc:
            return False, {
                "status": "PAPER_SESSION_RUNTIME_LEASE_CLAIM_BLOCKED",
                "reason": "LEASE_CLAIM_FAILED",
                "error": str(exc)[:160],
            }
    payload = {
        "pid": os.getpid(),
        "started_at": _now(),
        "updated_at": _now(),
        "dry_run": bool(dry_run),
        "project_root": str(ROOT),
        "runtime_lease": runtime_lease,
        "runtime_generation": runtime_lease.get("generation"),
        "runtime_session_id": runtime_lease.get("session_id"),
        "process_identity": runtime_lease.get("process_identity"),
        "process_start_time": runtime_lease.get("process_start_time"),
    }
    fd = os.open(str(lock_file), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        _fsync_parent(lock_file)
    except Exception:
        lock_file.unlink(missing_ok=True)
        raise
    return True, payload


def refresh_lock(cycle: int) -> None:
    lock_file = _lock_file()
    if not lock_file.exists():
        return
    lock = _read_lock()
    if int(lock.get("pid") or 0) != os.getpid():
        raise RuntimeError("PAPER_SESSION_LOCK_OWNERSHIP_CHANGED")
    lock.update({"pid": os.getpid(), "updated_at": _now(), "cycle": cycle})
    _atomic_write_lock(lock)


def release_lock() -> None:
    lock = _read_lock()
    if int(lock.get("pid") or 0) == os.getpid() or _lock_is_stale():
        _lock_file().unlink(missing_ok=True)


def _finalize_status_row(row: dict[str, Any]) -> dict[str, Any]:
    try:
        try:
            provider = provider_readiness_state(load_config(), mutate_provider_state=False)
        except TypeError:
            # Compatibility for deterministic test fixtures and older injected
            # provider adapters that expose the legacy one-argument call.
            provider = provider_readiness_state(load_config())
    except Exception:
        provider = None
    return finalize_final30_ready_row(row, provider)


def _runtime_identity_from_state(state: dict[str, Any] | None = None) -> tuple[int | None, str | None]:
    state = state or {}
    lock = state.get("lock") if isinstance(state.get("lock"), dict) else _read_lock()
    generation = lock.get("runtime_generation") or state.get("runtime_generation")
    session_id = lock.get("runtime_session_id") or state.get("runtime_session_id")
    try:
        generation = int(generation) if generation not in {None, ""} else None
    except Exception:
        generation = None
    return generation, str(session_id) if session_id else None


def _heartbeat_runtime_authority(
    *,
    state: dict[str, Any] | None = None,
    status: str = "RUNNING",
    cycle: int | None = None,
    cycle_phase: str | None = None,
    cycle_completed: bool = False,
) -> dict[str, Any]:
    generation, session_id = _runtime_identity_from_state(state)
    if generation is None or not session_id:
        return {"ok": False, "status": "LEASE_IDENTITY_MISSING"}
    from app.runtime_lifecycle_coordinator import heartbeat_runtime_lease

    return heartbeat_runtime_lease(
        pid=os.getpid(),
        generation=generation,
        session_id=session_id,
        status=status,
        cycle=cycle,
        cycle_phase=cycle_phase,
        cycle_completed=cycle_completed,
    )


def _start_runtime_liveness_heartbeat(lock: dict[str, Any], interval_seconds: int = 20) -> tuple[Event, Thread]:
    stop_event = Event()

    def worker() -> None:
        while not stop_event.wait(max(5, int(interval_seconds))):
            result = _heartbeat_runtime_authority(state={"lock": lock}, status="SESSION_RUNNING")
            if not result.get("ok"):
                stop_event.set()
                return

    thread = Thread(target=worker, name="paper-runtime-liveness-heartbeat", daemon=True)
    thread.start()
    return stop_event, thread


def write_state(**state: Any) -> dict[str, Any]:
    last_cycle = state.get("last_cycle")
    if isinstance(last_cycle, dict):
        state["last_cycle"] = _finalize_status_row(last_cycle)
    lease_heartbeat: dict[str, Any] = {}
    generation, session_id = _runtime_identity_from_state(state)
    if generation and session_id:
        try:
            lease_heartbeat = _heartbeat_runtime_authority(
                state=state,
                status=str(state.get("status") or "RUNNING"),
                cycle=state.get("cycle"),
                cycle_phase="COMPLETED" if state.get("cycle") is not None else None,
                cycle_completed=state.get("cycle") is not None,
            )
        except Exception as exc:
            lease_heartbeat = {"ok": False, "status": "LEASE_HEARTBEAT_FAILED", "error": str(exc)[:160]}
        if not lease_heartbeat.get("ok"):
            terminal_statuses = {
                "PAPER_SESSION_STOPPED_OPERATOR",
                "PAPER_SESSION_STOPPED_MARKET_CLOSED",
                "PAPER_SESSION_EOD_RECONCILED",
            }

            stop_fenced_terminal = (
                str(
                    lease_heartbeat.get("status") or ""
                ).upper() == "LEASE_STOP_FENCED"
                and str(
                    state.get("status") or ""
                ).upper() in terminal_statuses
                and int(state.get("pid") or 0) == os.getpid()
            )

            if stop_fenced_terminal:
                from app.runtime_lifecycle_coordinator import (
                    validate_runtime_lease_authority,
                )

                # Stop fence blocks continued runtime work, but the exact
                # fenced owner must still be allowed to persist its final
                # terminal state. Generation/session/PID/process identity
                # are still validated.
                terminal_authority = validate_runtime_lease_authority(
                    pid=os.getpid(),
                    generation=int(generation),
                    session_id=str(session_id),
                    allow_stop_fence=True,
                )

                if terminal_authority.get("ok"):
                    lease_heartbeat = {
                        "ok": True,
                        "status": (
                            "LEASE_TERMINAL_WRITE_ALLOWED_STOP_FENCED"
                        ),
                        "lease": terminal_authority.get("lease"),
                        "stop_fence": (
                            terminal_authority.get("lease") or {}
                        ).get("stop_fence"),
                    }
                else:
                    raise RuntimeError(
                        "RUNTIME_LEASE_AUTHORITY_LOST:"
                        f"{terminal_authority.get('status')}"
                    )
            else:
                raise RuntimeError(
                    "RUNTIME_LEASE_AUTHORITY_LOST:"
                    f"{lease_heartbeat.get('status')}"
                )
    payload = {"updated_at": _now(), "runtime_lease_heartbeat": lease_heartbeat, **state}
    if lease_heartbeat.get("ok") and isinstance(lease_heartbeat.get("lease"), dict):
        payload["runtime_generation"] = lease_heartbeat["lease"].get("generation")
        payload["runtime_session_id"] = lease_heartbeat["lease"].get("session_id")
        payload["process_identity"] = lease_heartbeat["lease"].get("process_identity")
        payload["process_start_time"] = lease_heartbeat["lease"].get("process_start_time")
    write_json(STATE_FILE, payload)
    return payload


def append_heartbeat(summary: dict[str, Any]) -> None:
    summary = _finalize_status_row(summary)
    lock = _read_lock()
    if lock.get("runtime_generation") and lock.get("runtime_session_id"):
        from app.runtime_lifecycle_coordinator import validate_runtime_lease_authority

        authority = validate_runtime_lease_authority(
            pid=os.getpid(),
            generation=int(lock.get("runtime_generation")),
            session_id=str(lock.get("runtime_session_id")),
        )
        if not authority.get("ok"):
            raise RuntimeError(f"RUNTIME_LEASE_AUTHORITY_LOST:{authority.get('status')}")
    # Bind every cycle to the canonical runtime lease identity.  Timestamp-only
    # filtering cannot distinguish overlapping or later session evidence.
    summary.update(
        {
            "runtime_generation": lock.get("runtime_generation"),
            "runtime_session_id": lock.get("runtime_session_id"),
            "process_identity": lock.get("process_identity"),
            "process_start_time": lock.get("process_start_time"),
        }
    )
    _data_root().mkdir(parents=True, exist_ok=True)
    with _heartbeat_file().open("a") as handle:
        handle.write(json.dumps(summary, separators=(",", ":"), default=str) + "\n")


def request_stop(
    *,
    reason: str = "OPERATOR_STOP",
    requested_by: str = "operator",
) -> dict[str, Any]:
    payload = {
        "requested": True,
        "requested_at": _now(),
        "reason": str(reason or "OPERATOR_STOP").upper(),
        "requested_by": requested_by,
    }
    write_json(_stop_file().name, payload)
    requested_status = (
        "PAPER_SESSION_STOP_REQUESTED_SESSION_CLOSED"
        if payload["reason"] == "SESSION_CLOSED_CLEAN"
        else "PAPER_SESSION_STOPPED_OPERATOR"
    )

    # The external stop requester is not the runtime lease owner.
    # It may write only the stop intent. The running session process
    # owns terminal session-state persistence.
    return {
        "status": requested_status,
        "lock": _read_lock(),
        "stop_request": payload,
        "runtime_owner_state_write_deferred": True,
    }


def _stop_request() -> dict[str, Any]:
    stop = read_json(_stop_file().name, {}) or {}
    return stop if isinstance(stop, dict) else {}


def stop_requested() -> bool:
    return bool(_stop_request().get("requested"))


def clear_stop_request() -> None:
    stop_file = _stop_file()
    if stop_file.exists():
        stop_file.unlink(missing_ok=True)


def _safe_flags(cfg) -> tuple[bool, dict[str, Any]]:
    trading_mode = getattr(cfg, "trading_mode", None)
    allow_live_trading = getattr(cfg, "allow_live_trading", None)
    live_order_enabled = getattr(cfg, "dhan_live_order_enabled", None)
    safe = (
        type(trading_mode) is str
        and trading_mode.upper() == "PAPER"
        and allow_live_trading is False
        and live_order_enabled is False
    )
    return safe, {
        "trading_mode": trading_mode.upper() if type(trading_mode) is str else trading_mode,
        "live_not_allowed": safe,
        "LIVE_NOT_ALLOWED": safe,
        "live_order_enabled": live_order_enabled,
        "allow_live_trading": allow_live_trading,
    }


def _terminal_safety_observation(flags: dict[str, Any] | None) -> dict[str, Any] | None:
    """Retain only the exact safety facts observed from this session's config."""
    if not isinstance(flags, dict):
        return None
    return {
        "trading_mode": flags.get("trading_mode"),
        "live_not_allowed": flags.get("live_not_allowed"),
        "LIVE_NOT_ALLOWED": flags.get("LIVE_NOT_ALLOWED"),
        "live_order_enabled": flags.get("live_order_enabled"),
        "allow_live_trading": flags.get("allow_live_trading"),
    }


def _real_broker_route_observed(value: Any) -> bool:
    """Accept only a direct, current-operation broker-route report."""
    return isinstance(value, dict) and value.get("real_broker_order_path_called") is True


def _valid_terminal_session_identity(attestation: dict[str, Any]) -> bool:
    trading_date = attestation.get("trading_date")
    if type(trading_date) is not str or len(trading_date) != 10:
        return False
    try:
        if datetime.strptime(trading_date, "%Y-%m-%d").strftime("%Y-%m-%d") != trading_date:
            return False
    except ValueError:
        return False
    return (
        type(attestation.get("runtime_generation")) is int
        and attestation["runtime_generation"] > 0
        and type(attestation.get("session_id")) is str
        and bool(attestation["session_id"].strip())
        and type(attestation.get("process_identity")) is str
        and bool(attestation["process_identity"].strip())
    )


def _terminal_paper_safety_attestation(
    *,
    trading_date: str,
    lock: dict[str, Any],
    observed_safety: dict[str, Any] | None,
    real_broker_order_path_called: bool,
) -> dict[str, Any]:
    """Build terminal evidence without reloading configuration during cleanup."""
    attestation = {
        "schema_version": 1,
        "trading_date": trading_date,
        "runtime_generation": lock.get("runtime_generation"),
        "session_id": lock.get("runtime_session_id"),
        "process_identity": lock.get("process_identity"),
        "real_broker_order_path_called": real_broker_order_path_called is True,
    }
    if not _valid_terminal_session_identity(attestation):
        return {
            **attestation,
            "complete": False,
            "safe": False,
            "reason": "SESSION_IDENTITY_INCOMPLETE",
        }
    if observed_safety is None:
        return {
            **attestation,
            "complete": False,
            "safe": False,
            "reason": "SAFETY_OBSERVATION_UNAVAILABLE",
        }

    attestation.update(observed_safety)
    valid_types = (
        type(attestation.get("trading_mode")) is str
        and type(attestation.get("live_not_allowed")) is bool
        and type(attestation.get("LIVE_NOT_ALLOWED")) is bool
        and type(attestation.get("live_order_enabled")) is bool
        and type(attestation.get("allow_live_trading")) is bool
    )
    if not valid_types:
        attestation.update(
            {
                "complete": False,
                "safe": False,
                "reason": "SAFETY_OBSERVATION_INVALID",
            }
        )
        return attestation

    safe = (
        attestation["trading_mode"] == "PAPER"
        and attestation["live_not_allowed"] is True
        and attestation["LIVE_NOT_ALLOWED"] is True
        and attestation["live_order_enabled"] is False
        and attestation["allow_live_trading"] is False
        and attestation["real_broker_order_path_called"] is False
    )
    attestation.update({"complete": True, "safe": safe})
    if not safe:
        attestation["reason"] = (
            "REAL_BROKER_ORDER_PATH_OBSERVED"
            if attestation["real_broker_order_path_called"]
            else "SAFETY_FLAGS_UNSAFE"
        )
    return attestation


def _open_positions() -> list[dict[str, Any]]:
    positions = read_json("positions.json", []) or []
    return [p for p in positions if isinstance(p, dict) and p.get("status") == "OPEN"]


def _closed_positions() -> list[dict[str, Any]]:
    positions = read_json("positions.json", []) or []
    return [p for p in positions if isinstance(p, dict) and p.get("status") == "CLOSED"]


def _duplicate_open_symbols(open_positions: list[dict[str, Any]]) -> list[str]:
    symbols = [str(p.get("symbol", "")).upper() for p in open_positions if p.get("symbol")]
    return sorted({s for s in symbols if symbols.count(s) > 1})


def _paper_orders() -> list[dict[str, Any]]:
    orders = read_json("orders.json", []) or []
    return [o for o in orders if isinstance(o, dict) and str(o.get("mode", "")).upper() == "PAPER"]


def _shutdown_protection_state() -> dict[str, Any]:
    active_position_statuses = {"OPEN", "EXIT_PENDING", "PENDING_EXIT", "PENDING_ENTRY"}
    positions = read_json("positions.json", []) or []
    active_positions = [
        row
        for row in positions
        if isinstance(row, dict)
        and str(row.get("mode") or "PAPER").upper() == "PAPER"
        and str(row.get("status") or "").upper() in active_position_statuses
    ] if isinstance(positions, list) else []
    orders = read_json("orders.json", []) or []
    exit_attention_statuses = {"EXIT_PENDING", "PENDING_EXIT"}
    pending_order_statuses = {
        "PENDING",
        "OPEN",
        "TRIGGER_PENDING",
        "PAPER_ORDER_READY",
        "PAPER_SESSION_ORDER_PLACED",
        "ORDER_PLACED",
        "ENTRY_CONFIRMED",
    }
    pending_exits = [
        row
        for row in orders
        if isinstance(row, dict)
        and str(row.get("mode") or "PAPER").upper() == "PAPER"
        and (
            str(row.get("status") or row.get("order_status") or row.get("state") or "").upper()
            in exit_attention_statuses
            or (
                str(row.get("side") or row.get("direction") or row.get("transaction_type") or "").upper()
                in {"SELL", "EXIT"}
                and "EXIT" in str(row.get("exit_reason") or row.get("reason") or "").upper()
                and str(row.get("status") or row.get("order_status") or row.get("state") or "").upper()
                in pending_order_statuses
                and not bool(row.get("blocked"))
            )
        )
    ] if isinstance(orders, list) else []
    return {
        "open_positions_count": sum(
            1 for row in active_positions if str(row.get("status") or "").upper() == "OPEN"
        ),
        "active_exposure_count": len(active_positions),
        "pending_exit_count": len(pending_exits),
        "paper_exit_attention_required": bool(active_positions or pending_exits),
        "clean_close_shutdown_allowed": not bool(active_positions or pending_exits),
    }


def _order_counter_fields(current_session_orders_placed: int, order_result: dict[str, Any] | None = None) -> dict[str, Any]:
    current_cycle_order_placed = bool((order_result or {}).get("ok") and (order_result or {}).get("order"))
    return {
        "historical_orders_count": len(_paper_orders()),
        "current_session_orders_placed": int(current_session_orders_placed),
        "current_cycle_order_placed": current_cycle_order_placed,
        "orders_placed": int(current_session_orders_placed),
    }


def _paper_trade_capacity_fields(cfg: Any) -> dict[str, Any]:
    return {
        "paper_trades_today": paper_trades_today(),
        "paper_max_trades_per_day": max_trades_per_day_for_mode(cfg),
    }


def _final30_authority_from_maintenance(maintenance: dict[str, Any] | None) -> dict[str, Any]:
    maintenance = maintenance if isinstance(maintenance, dict) else {}
    for key in ("postflight", "preflight"):
        row = maintenance.get(key)
        if isinstance(row, dict) and row:
            return row
    return maintenance



def _final30_entry_authority_ready(final30_maintenance: dict[str, Any] | None) -> bool:
    """True only when current-day exact Final30 has sufficient trade-ready symbols."""
    from datetime import datetime
    from zoneinfo import ZoneInfo

    authority = _final30_authority_from_maintenance(final30_maintenance)
    if not isinstance(authority, dict):
        return False

    lock_status = str(
        authority.get("final_30_lock_status")
        or authority.get("lock_status")
        or ""
    ).upper()

    trade_status = str(
        authority.get("final30_trade_data_status")
        or authority.get("trade_data_status")
        or ""
    ).upper()

    trading_date = str(
        authority.get("trading_date")
        or authority.get("date")
        or ""
    )

    raw_symbols = (
        authority.get("final_30_symbols")
        or authority.get("symbols")
        or authority.get("final30_symbols")
        or []
    )
    symbols = [
        str(x).upper().strip()
        for x in raw_symbols
        if str(x).strip()
    ]

    try:
        declared_count = int(
            authority.get("final_30_count")
            or authority.get("symbol_count")
            or authority.get("final30_count")
            or len(symbols)
            or 0
        )
        ready = int(authority.get("trade_data_ready_count") or 0)
        minimum = int(authority.get("min_trade_ready_final30") or 0)
    except Exception:
        return False

    exact_membership = (
        len(symbols) == 30 and len(set(symbols)) == 30
        if symbols
        else declared_count == 30
    )

    today = datetime.now(ZoneInfo("Asia/Kolkata")).date().isoformat()
    exact_blocker = authority.get("exact_blocker") or authority.get("blocker")

    return bool(
        lock_status == "LOCKED"
        and exact_membership
        and declared_count == 30
        and trading_date == today
        and trade_status == "FINAL30_TRADE_DATA_READY"
        and minimum > 0
        and ready >= minimum
        and not exact_blocker
    )

def _provider_block_reasons(
    status: dict[str, Any] | None,
    *,
    final30_maintenance: dict[str, Any] | None = None,
    cfg: Any | None = None,
    runtime_blockers: list[str] | None = None,
) -> list[str]:
    safe, flags = _safe_flags(cfg) if cfg is not None else (False, {})
    if not safe:
        flags["live_not_allowed"] = False
    reasons = provider_entry_block_reasons(
        status or {},
        final30_authority=_final30_authority_from_maintenance(final30_maintenance),
        safety=flags,
        runtime_blockers=runtime_blockers,
    )

    # Once today's exact Final30 is locked and >= configured trade-ready
    # threshold, global/full-universe cache degradation is diagnostic only.
    # Symbol-level Final30 readiness remains authoritative for new PAPER entries.
    if _final30_entry_authority_ready(final30_maintenance):
        global_only_reasons = {
            "PROVIDER_CACHE_ONLY",
            "PROVIDER_STALE_CACHE_ONLY",
            "CACHE_FALLBACK",
            "PROVIDER_PARTIAL_READY",
            "PROVIDER_PARTIAL_FRESH",
            "PROVIDER_VALIDATION_ONLY_NOT_TRADING_READY",
        }
        reasons = [
            reason for reason in reasons
            if str(reason or "").upper() not in global_only_reasons
        ]

    return reasons


def _provider_hard_block(status: dict[str, Any]) -> bool:
    return bool(provider_entry_block_reasons(status or {}))


def _post_final30_repair_readiness() -> dict[str, Any]:
    summary: dict[str, Any] = {}
    try:
        from app.verified_final30_snapshot import build_verified_final30_snapshot, verified_snapshot_to_dict

        snapshot = build_verified_final30_snapshot()
        summary["verified_final30_snapshot"] = verified_snapshot_to_dict(snapshot)
    except Exception as exc:
        summary["verified_final30_snapshot"] = {
            "snapshot_status": "SNAPSHOT_REFRESH_FAILED",
            "reason": str(exc)[:160],
        }
    try:
        from app.runtime_integration_control_plane import collect_runtime_integration_report

        report = collect_runtime_integration_report(dry_run=True)
        summary["runtime_integration"] = {
            "final_status": report.final_status,
            "paper_entry_allowed": report.paper_entry_allowed,
            "primary_blocker": report.primary_blocker,
            "next_safe_action": report.next_safe_action,
        }
    except Exception as exc:
        summary["runtime_integration"] = {
            "final_status": "RUNTIME_INTEGRATION_REFRESH_FAILED",
            "reason": str(exc)[:160],
        }
    return summary


def _maintain_final30_trade_data(cfg: Any, *, dry_run: bool = False) -> dict[str, Any]:
    """Run bounded Final30 trade-data maintenance when readiness decays."""
    from app.final30_hydration import final30_trade_data_preflight, hydrate_or_replace_final30

    preflight = final30_trade_data_preflight(cfg=cfg)
    if preflight.get("final_30_lock_status") != "LOCKED" or int(preflight.get("final_30_count") or 0) <= 0:
        return {
            "status": "FINAL30_NOT_LOCKED",
            "blocker": None,
            "preflight": preflight,
            "hydration_run": None,
        }
    if not preflight.get("exact_blocker"):
        return {
            "status": preflight.get("final30_trade_data_status") or "FINAL30_TRADE_DATA_READY",
            "blocker": None,
            "preflight": preflight,
            "hydration_run": None,
            "post_repair_readiness": _post_final30_repair_readiness(),
        }
    if dry_run:
        return {
            "status": preflight.get("exact_blocker"),
            "blocker": preflight.get("exact_blocker"),
            "preflight": preflight,
            "hydration_run": {"status": "DRY_RUN_NOT_RUN", "action": "RUN_FINAL30_HYDRATION_OR_REPLACEMENT"},
        }
    hydration = hydrate_or_replace_final30(cfg, no_heal=False)
    postflight = final30_trade_data_preflight(cfg=cfg)
    return {
        "status": postflight.get("exact_blocker") or postflight.get("final30_trade_data_status"),
        "blocker": postflight.get("exact_blocker"),
        "preflight": preflight,
        "hydration_run": hydration,
        "postflight": postflight,
        "post_repair_readiness": _post_final30_repair_readiness(),
    }


def _recoverable_status(status: str | None, details: dict[str, Any] | None = None) -> bool:
    raw = str(status or "").upper()
    if raw in SAFE_CONTINUE_STATUSES:
        return True
    joined = raw + " " + json.dumps(details or {}, default=str).upper()
    return any(token in joined for token in RECOVERABLE_TEXT)


def _no_trade_diagnostic_fields(cycle: dict[str, Any] | None, strategy: dict[str, Any] | None) -> dict[str, Any]:
    cycle = cycle or {}
    strategy = strategy or {}
    best = cycle.get("best_rejected_candidate") or strategy.get("best_rejected_candidate")
    score_components = cycle.get("score_components") or best
    return {
        "best_rejected_candidate_symbol": best.get("symbol") if isinstance(best, dict) else None,
        "confidence_score": cycle.get("confidence_score") if cycle.get("confidence_score") is not None else (best or {}).get("confidence") if isinstance(best, dict) else None,
        "required_confidence_threshold": cycle.get("required_confidence_threshold"),
        "score_components": score_components,
        "rejection_summary": cycle.get("strategy_rejection_summary") or strategy.get("rejection_summary"),
        "risk_gate_reason": cycle.get("risk_gate_reason"),
        "candidate_reached_proceed_stage": bool(cycle.get("candidate_reached_proceed_stage") or (cycle.get("strategy_status") == "PROCEED") or (strategy.get("final_decision") == "PROCEED")),
    }


def _risk_gate_reason(cycle: dict[str, Any] | None, order_result: dict[str, Any] | None) -> str | None:
    cycle_reason = (cycle or {}).get("risk_gate_reason")
    if cycle_reason:
        return cycle_reason
    risk_reason = ((order_result or {}).get("risk") or {}).get("reason")
    if risk_reason:
        return risk_reason
    result_reason = (order_result or {}).get("reason")
    if isinstance(result_reason, str) and result_reason.startswith("Rejected on re-risk: "):
        return result_reason.removeprefix("Rejected on re-risk: ")
    return None


def _scanner_fields(cfg: Any | None = None) -> dict[str, Any]:
    scan = latest_scan()
    lock = final_30_lock_status()
    adaptive = adaptive_status()
    selected = [row["symbol"] for row in normalize_candidates(scan.get("selected_candidates"))]
    out = {
        "scanner_enabled": scan.get("scanner_enabled"),
        "scanner_universe_count": scan.get("universe_count"),
        "scanner_scanned_count": scan.get("scanned_count"),
        "scanner_eligible_count": scan.get("eligible_count"),
        "scanner_selected_candidates_count": scan.get("selected_candidates_count") if scan.get("selected_candidates_count") is not None else len(selected),
        "scanner_selected_candidates": selected,
        "scanner_rejection_summary": scan.get("rejection_summary"),
        "scanner_top_rejection_reasons": scan.get("top_rejection_reasons"),
        "scanner_best_rejected_candidates": scan.get("best_rejected_candidates"),
        "scanner_provider_status": scan.get("provider_status"),
        "scanner_provider_failure_reason": scan.get("provider_failure_reason"),
        "scanner_last_ltp_success_at": scan.get("last_ltp_success_at"),
        "scanner_data_timestamp": scan.get("data_timestamp"),
        "scanner_cache_age_seconds": scan.get("cache_age_seconds"),
        "scanner_missing_ltp_count": scan.get("missing_ltp_count"),
        "scanner_fresh_ltp_count": scan.get("fresh_ltp_count"),
        "scanner_low_scan_reasons": scan.get("low_scan_reasons"),
        "scanner_diagnostics": scan.get("scanner_diagnostics"),
        "final_30_lock_status": lock.get("final_30_lock_status"),
        "progressive_lock_status": lock.get("progressive_lock_status") or adaptive.get("progressive_lock_status"),
        "partial_symbol_count": adaptive.get("partial_symbol_count"),
        "target_final_count": adaptive.get("target_final_count"),
        "can_trade_partial_universe": adaptive.get("can_trade_partial_universe"),
        "current_tradable_universe_source": lock.get("current_tradable_universe_source") or adaptive.get("current_tradable_universe_source"),
        "avoided_full_scan_count": adaptive.get("avoided_full_scan_count"),
        "final_30_source": lock.get("final_30_source") or scan.get("final_30_source"),
        "final_30_count": lock.get("final_30_count") if lock.get("final_30_count") is not None else scan.get("final_30_count"),
        "final_30_symbols": lock.get("final_30_symbols") or scan.get("final_30_symbols"),
        "final_30_health": lock.get("final_30_health") or lock.get("health") or scan.get("final_30_health"),
        "full_universe_discovery_ran_this_cycle": False,
        "runtime_scan_symbols_count": lock.get("runtime_scan_symbols_count") if lock.get("final_30_lock_status") == "LOCKED" else 0,
    }
    status_view = {
        "final_30_lock_status": out.get("final_30_lock_status"),
        "final_30_health": out.get("final_30_health"),
        "final_30_count": out.get("final_30_count"),
        "stale_ltp_count": scan.get("stale_ltp_count"),
        "top_rejection_reasons": out.get("scanner_top_rejection_reasons"),
    }
    try:
        provider = provider_readiness_state(cfg or load_config())
    except Exception:
        provider = {}
    if overlay_final30_provider_ready(status_view, provider):
        out.update(
            {
                "provider_status": status_view.get("provider_status"),
                "provider_readiness_state": status_view.get("provider_readiness_state"),
                "provider_status_context": status_view.get("provider_status_context"),
                "current_live_fresh_ltp_count": status_view.get("current_live_fresh_ltp_count"),
                "fresh_ltp_count": status_view.get("fresh_ltp_count"),
                "missing_ltp_count": status_view.get("missing_ltp_count"),
                "stale_ltp_count": status_view.get("stale_ltp_count"),
                "broad_universe_stale_ltp_count": status_view.get("broad_universe_stale_ltp_count"),
                "fresh_candle_count": status_view.get("fresh_candle_count"),
                "non_blocking_warnings": status_view.get("non_blocking_warnings"),
                "scanner_top_rejection_reasons": status_view.get("top_rejection_reasons"),
            }
        )
    return out


def _final30_readiness_evidence(maintenance: dict[str, Any] | None) -> dict[str, Any]:
    """Return the exact Final30 proof used by this runtime cycle.

    Session qualification consumes cycle telemetry after the process exits.  It
    must not infer trade-data readiness later from a mutable snapshot.
    """
    maintenance = maintenance if isinstance(maintenance, dict) else {}
    postflight = maintenance.get("postflight")
    preflight = maintenance.get("preflight")
    proof = postflight if isinstance(postflight, dict) else preflight if isinstance(preflight, dict) else {}
    return {
        "final30_trade_data_status": proof.get("final30_trade_data_status") or maintenance.get("status"),
        "trade_data_ready_count": proof.get("trade_data_ready_count"),
        "min_trade_ready_final30": proof.get("min_trade_ready_final30"),
    }


def _summarize_cycle(
    cycle_no: int,
    status: str,
    readiness: dict[str, Any],
    cycle: dict[str, Any] | None,
    liquidity: dict[str, Any] | None,
    strategy: dict[str, Any] | None,
    agents: dict[str, Any] | None,
    order_result: dict[str, Any] | None,
    data: dict[str, Any] | None,
    dry_run: bool,
    current_session_orders_placed: int,
    cfg: Any,
    position_update: dict[str, Any] | None = None,
    final30_maintenance: dict[str, Any] | None = None,
) -> dict[str, Any]:
    open_positions = _open_positions()
    max_open_positions = max_open_positions_for_mode(cfg)
    return {
        "type": "paper_session_cycle",
        "cycle": cycle_no,
        "timestamp": _now(),
        "status": status,
        "paper_readiness": readiness.get("paper_readiness_status"),
        "strategy_status": (strategy or {}).get("final_decision") or (strategy or {}).get("status") or (cycle or {}).get("final_decision"),
        "agent_status": (agents or {}).get("final_agent_consensus"),
        "liquidity_status": (liquidity or {}).get("status"),
        "provider_status": (data or {}).get("provider_status"),
        "provider_readiness_state": (data or {}).get("provider_readiness_state") or (data or {}).get("provider_status"),
        "provider_failure_reason": (data or {}).get("provider_failure_reason"),
        "provider_degraded_warning": (data or {}).get("provider_degraded_warning"),
        "provider_partial_entry_authority": (data or {}).get("provider_partial_entry_authority"),
        **_position_update_evidence(position_update),
        **_scanner_fields(cfg),
        **_final30_readiness_evidence(final30_maintenance),
        "ltp_count": (data or {}).get("ltp_count"),
        "candle_count": (data or {}).get("candle_count"),
        "available_candle_count": (data or {}).get("available_candle_count"),
        "required_candle_count": (data or {}).get("required_candle_count"),
        "candidate_id": (cycle or {}).get("candidate_id"),
        "final_decision": (cycle or {}).get("final_decision"),
        "no_trade_reason": (cycle or {}).get("no_trade_reason") or (cycle or {}).get("diagnostic_reason") or (cycle or {}).get("reason"),
        "strategy_diagnostic_reason": (cycle or {}).get("diagnostic_reason") or (strategy or {}).get("diagnostic_reason"),
        "strategy_rejection_summary": (cycle or {}).get("strategy_rejection_summary") or (strategy or {}).get("rejection_summary"),
        "best_rejected_candidate": (cycle or {}).get("best_rejected_candidate") or (strategy or {}).get("best_rejected_candidate"),
        **_no_trade_diagnostic_fields(cycle, strategy),
        "risk_gate_reason": _risk_gate_reason(cycle, order_result),
        "paper_order_id": ((order_result or {}).get("order") or {}).get("order_id"),
        "order_status": (order_result or {}).get("reason") or (order_result or {}).get("status"),
        **_order_counter_fields(current_session_orders_placed, order_result),
        **_paper_trade_capacity_fields(cfg),
        "open_positions_count": len(open_positions),
        "max_open_positions": max_open_positions,
        "remaining_position_slots": max(0, max_open_positions - len(open_positions)),
        "paper_auto_approval": "STOPPED",
        **_paper_auto_approval_policy(cfg),
        "dry_run": dry_run,
        "candidate_normalization_applied": True,
        "state_file_health": state_file_health().get("state_file_health"),
        **_eod_fields(cfg),
    }


def _approval_allowed(args: argparse.Namespace, already_allowed: bool) -> bool:
    if args.dry_run or already_allowed:
        return already_allowed
    prompt = "Enable continuous PAPER execution for today? Type YES: "
    try:
        return input(prompt).strip() == "YES"
    except EOFError:
        return False


def _paper_auto_approval_policy(cfg: Any) -> dict[str, Any]:
    return canonical_paper_auto_approval(cfg)


def _float_or_none(value: Any) -> float | None:
    try:
        if value in {None, ""}:
            return None
        return float(value)
    except Exception:
        return None


def _cycle_value(cycle: dict[str, Any], *keys: str) -> Any:
    for key in keys:
        if cycle.get(key) not in {None, ""}:
            return cycle.get(key)
    for nested_key in ("score_components", "candidate", "selected_candidate", "best_candidate"):
        nested = cycle.get(nested_key)
        if isinstance(nested, dict):
            for key in keys:
                if nested.get(key) not in {None, ""}:
                    return nested.get(key)
    return None


def _pre_entry_protection_gate_for_cycle(cycle: dict[str, Any], cfg: Any) -> dict[str, Any]:
    from app.market_data_router import create_default_market_data_router, evaluate_pre_entry_protection_gate
    from app.position_monitor import fast_monitor_health

    symbol = str(
        _cycle_value(cycle, "symbol", "selected_symbol", "candidate_symbol", "trading_symbol")
        or ""
    ).upper().strip()
    if not symbol:
        return {
            "ok": False,
            "status": "PROTECTION_NOT_READY",
            "symbol": None,
            "blockers": ["PROTECTION_SYMBOL_MISSING"],
            "next_safe_action": "BLOCK_PAPER_ORDER",
            "real_broker_order_path_called": False,
            "credentials_printed": False,
        }
    router_report = create_default_market_data_router(cfg).build_report([symbol])
    return evaluate_pre_entry_protection_gate(
        symbol,
        router_report,
        fast_monitor=fast_monitor_health(),
        stop_loss=_float_or_none(_cycle_value(cycle, "stop_loss", "sl", "exit_trigger")),
        target=_float_or_none(_cycle_value(cycle, "target", "take_profit", "tp")),
        open_positions=_open_positions(),
        cfg=cfg,
        live_flags={
            "trading_mode": str(getattr(cfg, "trading_mode", "PAPER")).upper(),
            "live_order_enabled": bool(getattr(cfg, "dhan_live_order_enabled", False)),
            "allow_live_trading": bool(getattr(cfg, "allow_live_trading", False)),
        },
    )


def _maybe_execute_paper_candidate(
    cycle: dict[str, Any],
    args: argparse.Namespace,
    approval_allowed: bool,
    safety_observer: Callable[[dict[str, Any]], None] | None = None,
) -> tuple[str, dict[str, Any] | None, bool]:
    candidate_id = cycle.get("candidate_id")
    if not candidate_id:
        return "PAPER_SESSION_NO_VALID_SETUP", None, approval_allowed
    if args.dry_run:
        return "PAPER_ORDER_READY", None, approval_allowed
    cfg = load_config()
    policy = _paper_auto_approval_policy(cfg)
    if policy.get("can_place_paper_order"):
        approval_allowed = True
    else:
        approval_allowed = _approval_allowed(args, approval_allowed)
    if not approval_allowed:
        return "PAPER_ORDER_READY", {"blocked": True, "reason": "PAPER_ORDER_BLOCKED_APPROVAL_POLICY", "approval_blocker": policy.get("paper_auto_approval_blocker"), **policy}, approval_allowed
    safe, flags = _safe_flags(cfg)
    if safety_observer is not None:
        safety_observer(flags)
    if not safe:
        return "PAPER_SESSION_STOPPED_SAFETY_BLOCKER", {"blocked": True, "reason": "LIVE_FLAGS_NOT_BLOCKED"}, approval_allowed
    protection_gate = _pre_entry_protection_gate_for_cycle(cycle, cfg)
    if not protection_gate.get("ok"):
        return "PAPER_ORDER_READY", {
            "blocked": True,
            "reason": "PROTECTION_NOT_READY",
            "approval_blocker": "PROTECTION_NOT_READY",
            "protection_gate": protection_gate,
            **policy,
        }, approval_allowed
    result = approve_candidate_and_execute(candidate_id, "Chief Trading Officer", "continuous PAPER session explicit same-process approval", cfg, {"market_open": True}, risk_validate)
    if result.get("ok") and result.get("order"):
        return "PAPER_SESSION_ORDER_PLACED", result, approval_allowed
    return "PAPER_ORDER_READY", result, approval_allowed


def _update_positions_from_cache() -> dict[str, Any]:
    from app.market_data_router import create_default_market_data_router

    cache = read_json("dhan_ltp_cache.json", {}) or {}
    prices = cache.get("prices", {}) if isinstance(cache, dict) else {}
    symbols = sorted(
        {
            str(row.get("symbol") or "").upper()
            for row in _open_positions()
            if str(row.get("symbol") or "").strip()
        }
    )
    report = create_default_market_data_router(load_config()).build_report(
        symbols,
        include_candles=False,
    )
    exit_quotes = {
        row.symbol: row.exit_quote
        for row in report.symbols
        if row.exit_quote is not None
    }
    out = update_positions(prices, exit_quotes=exit_quotes)
    out["prices_used"] = len(prices)
    out["typed_exit_quotes_used"] = len(exit_quotes)
    sources = sorted({str(quote.source).strip().lower() for quote in exit_quotes.values() if quote.source})
    roles = sorted({str(quote.selected_provider_role).strip().upper() for quote in exit_quotes.values() if quote.selected_provider_role})
    out["exit_quote_sources"] = sources
    out["exit_quote_provider_roles"] = roles
    out["zerodha_fallback_exit_quote_used"] = "zerodha" in sources and "BACKUP" in roles
    return out


def _position_update_evidence(position_update: dict[str, Any] | None) -> dict[str, Any]:
    update = position_update if isinstance(position_update, dict) else {}
    natural_reasons = sorted({
        str(row.get("exit_reason") or "").strip().upper()
        for row in (update.get("closed_positions") or [])
        if isinstance(row, dict)
        and str(row.get("exit_reason") or "").strip().upper()
        in {"STOP_LOSS", "STOP_LOSS_GAP", "STOP_LOSS_BREACH_PROTECTION", "TARGET"}
    })
    return {
        "typed_exit_quotes_used": update.get("typed_exit_quotes_used"),
        "exit_quote_sources": update.get("exit_quote_sources") or [],
        "exit_quote_provider_roles": update.get("exit_quote_provider_roles") or [],
        "zerodha_fallback_exit_quote_used": update.get("zerodha_fallback_exit_quote_used") is True,
        "natural_paper_exit_observed": bool(natural_reasons),
        "natural_exit_reasons": natural_reasons,
    }


def _realized_pnl_evidence(closed_positions: list[dict[str, Any]]) -> dict[str, Any]:
    total = 0.0
    incomplete = 0
    for position in closed_positions:
        value = position.get("net_pnl") if position.get("net_pnl") is not None else position.get("pnl")
        if value is None or isinstance(value, bool):
            incomplete += 1
            continue
        try:
            total += float(value)
        except (TypeError, ValueError):
            incomplete += 1
    return {
        "realized_paper_pnl": round(total, 2) if incomplete == 0 else None,
        "realized_paper_pnl_complete": incomplete == 0,
        "closed_positions_missing_pnl_count": incomplete,
    }


def _final_report(counters: dict[str, Any], final_verdict: str, errors: list[str]) -> dict[str, Any]:
    closed = _closed_positions()
    open_positions = _open_positions()
    cfg = load_config()
    max_open_positions = max_open_positions_for_mode(cfg)
    pnl_evidence = _realized_pnl_evidence(closed)
    report_errors = list(errors)
    if not pnl_evidence["realized_paper_pnl_complete"]:
        report_errors.append("CLOSED_POSITION_PNL_EVIDENCE_INCOMPLETE")
    return {
        "type": "paper_session_final",
        "final_verdict": final_verdict,
        "cycles_run": counters.get("cycles_run", 0),
        "signals_found": counters.get("signals_found", 0),
        "paper_orders_placed": counters.get("paper_orders_placed", 0),
        "historical_orders_count": len(_paper_orders()),
        "current_session_orders_placed": counters.get("paper_orders_placed", 0),
        **_paper_trade_capacity_fields(cfg),
        "paper_exits": counters.get("paper_exits", 0),
        **pnl_evidence,
        "open_paper_positions": len(open_positions),
        "open_positions_count": len(open_positions),
        "max_open_positions": max_open_positions,
        "remaining_position_slots": max(0, max_open_positions - len(open_positions)),
        "errors": report_errors,
        "recoveries": counters.get("recoveries", 0),
        "paper_auto_approval": "STOPPED",
        **_paper_auto_approval_policy(cfg),
    }


def _run_eod_reconcile() -> dict[str, Any]:
    try:
        from scripts.eod_paper_reconcile import reconcile

        return reconcile()
    except Exception as exc:
        return {"final_verdict": "PAPER_SESSION_STOPPED_RUNTIME_BLOCKER", "error": str(exc)[:160]}


def _recoverable_exception(exc: Exception) -> bool:
    text = str(exc).upper()
    return any(token in text for token in RECOVERABLE_TEXT)


def _run_loop(args: argparse.Namespace) -> int:
    if Path.cwd().resolve() != ROOT:
        print(json.dumps({"status": "PAPER_SESSION_STOPPED_RUNTIME_BLOCKER", "reason": "PROJECT_ROOT_MISMATCH", "expected": str(ROOT), "actual": str(Path.cwd().resolve())}, indent=2))
        return 2
    if args.stop:
        print(json.dumps(request_stop(), indent=2, default=str))
        return 0

    acquired, lock = acquire_lock(dry_run=args.dry_run)
    if not acquired:
        print(json.dumps({"status": "PAPER_SESSION_STOPPED_RUNTIME_BLOCKER", "reason": "DUPLICATE_SESSION_LOCK", **lock}, indent=2, default=str))
        return 1

    counters = {"cycles_run": 0, "signals_found": 0, "paper_orders_placed": 0, "paper_exits": 0, "recoveries": 0}
    errors: list[str] = []
    runtime_failures = 0
    approval_allowed = False
    final_verdict = "PAPER_SESSION_RUNNING"
    liveness_stop: Event | None = None
    liveness_thread: Thread | None = None
    session_trading_date = _ist_now().date().isoformat()
    observed_safety: dict[str, Any] | None = None
    real_broker_order_path_called = False

    def observe_broker_route(*results: Any) -> None:
        nonlocal real_broker_order_path_called
        if not real_broker_order_path_called and any(
            _real_broker_route_observed(result) for result in results
        ):
            real_broker_order_path_called = True

    def observe_safety_flags(flags: dict[str, Any]) -> None:
        nonlocal observed_safety
        observed_safety = _terminal_safety_observation(flags)

    clear_stop_request()
    write_state(status="PAPER_SESSION_READY", pid=os.getpid(), dry_run=args.dry_run, interval_seconds=args.interval_seconds, cycles_requested=args.cycles, lock=lock)

    try:
        if not args.dry_run and storage.get_state_root().resolve() == storage.PRODUCTION_DATA_ROOT:
            liveness_stop, liveness_thread = _start_runtime_liveness_heartbeat(lock)
        if not args.dry_run:
            start_background_monitor(loop_interval_seconds=FAST_LOOP_INTERVAL_SECONDS)
            lease = acquire_monitor_lease(
                owner_id=current_monitor_owner_id(),
                pid=os.getpid(),
                symbols=[],
            )
            if lease.get("ok"):
                heartbeat = heartbeat_monitor_lease(
                    owner_id=current_monitor_owner_id(),
                    pid=os.getpid(),
                    generation=int(lease.get("generation") or 0),
                    symbols=[],
                )
                write_heartbeat(
                    monitor_active=True,
                    loop_interval_seconds=FAST_LOOP_INTERVAL_SECONDS,
                    last_checked_positions_count=0,
                    open_positions_count=0,
                    status="NO_OPEN_POSITIONS",
                    extra={
                        "fast_monitor_alive": True,
                        "monitor_blocking_new_entries": False,
                        "monitor_owner_status": heartbeat.get("status"),
                        "monitor_owner_ok": bool(heartbeat.get("ok")),
                        "monitor_owner_id": heartbeat.get("owner_id"),
                        "monitor_owner_pid": heartbeat.get("pid"),
                        "monitor_owner_generation": heartbeat.get("generation"),
                        "monitor_owner_expires_at": heartbeat.get("expires_at"),
                        "monitor_symbol_coverage": heartbeat.get("symbol_coverage") or [],
                    },
                )
        session = session_start() if not args.dry_run else {"session_start_status": "DRY_RUN", "active": True}
        if session.get("session_start_status") == "BLOCKED":
            final_verdict = "PAPER_SESSION_STOPPED_SAFETY_BLOCKER" if "live flags" in str(session.get("no_trade_reason", "")).lower() else "PAPER_SESSION_STOPPED_MARKET_CLOSED"
            print(json.dumps({"type": "paper_session_start", "status": final_verdict, "session": session}, indent=2, default=str))
            return 1

        # Activate current-day paper auto-approval if stale previous-day state.
        try:
            from app.paper_auto_approval_state import ensure_current_day_paper_auto_approval
            cfg = load_config()
            approval_activation = ensure_current_day_paper_auto_approval(cfg, dry_run=args.dry_run)
            if approval_activation.get("activated"):
                print(json.dumps({"type": "paper_auto_approval_activation", **approval_activation}, indent=2, default=str))
        except Exception:
            pass

        cycle_limit = int(args.cycles or 0)
        cycle_no = 0
        while True:
            if cycle_limit and cycle_no >= cycle_limit:
                final_verdict = "PAPER_SESSION_STOPPED_OPERATOR"
                break
            stop = _stop_request()
            if stop.get("requested"):
                if str(stop.get("reason") or "").upper() == "SESSION_CLOSED_CLEAN":
                    protection = _shutdown_protection_state()
                    if protection["clean_close_shutdown_allowed"]:
                        final_verdict = "PAPER_SESSION_STOPPED_MARKET_CLOSED"
                        break
                    clear_stop_request()
                    write_state(
                        status="PAPER_SESSION_CLOSE_PROTECTION_ACTIVE",
                        pid=os.getpid(),
                        dry_run=args.dry_run,
                        stop_reason="SESSION_CLOSED_CLEAN",
                        child_shutdown_deferred=True,
                        **protection,
                    )
                else:
                    final_verdict = "PAPER_SESSION_STOPPED_OPERATOR"
                    break
            cycle_no += 1
            refresh_lock(cycle_no)
            if not args.dry_run:
                cycle_authority = _heartbeat_runtime_authority(
                    state={"lock": lock},
                    status="SESSION_RUNNING",
                    cycle=cycle_no,
                    cycle_phase="STARTED",
                )
                if not cycle_authority.get("ok"):
                    final_verdict = "PAPER_SESSION_STOPPED_RUNTIME_BLOCKER"
                    errors.append(f"runtime_lease:{cycle_authority.get('status')}")
                    break
            cfg = load_config()
            safe, live_flags = _safe_flags(cfg)
            observe_safety_flags(live_flags)
            if not safe:
                final_verdict = "PAPER_SESSION_STOPPED_SAFETY_BLOCKER"
                print(json.dumps({"type": "paper_session_cycle", "cycle": cycle_no, "status": final_verdict, "live_flags": live_flags}, indent=2, default=str))
                break
            state_block = critical_state_blocker()
            if state_block.get("blocked"):
                final_verdict = "PAPER_SESSION_STOPPED_RUNTIME_BLOCKER"
                summary = {
                    "type": "paper_session_cycle",
                    "cycle": cycle_no,
                    "timestamp": _now(),
                    "status": final_verdict,
                    "final_decision": "NO_TRADE",
                    "no_trade_reason": "STATE_FILE_CORRUPT_BLOCK_TRADING",
                    "state_file_health": state_block.get("state_file_health"),
                    "state_file_blockers": state_block.get("files"),
                    "paper_order_id": None,
                    "real_broker_order_path_called": False,
                    "credentials_printed": False,
                    **_eod_fields(cfg),
                }
                summary = enrich_decision_summary(summary)
                append_decision_event(summary, source="paper_session_loop")
                append_heartbeat(summary)
                write_state(status=final_verdict, pid=os.getpid(), cycle=cycle_no, dry_run=args.dry_run, last_cycle=summary, live_flags=live_flags, paper_auto_approval="STOPPED")
                print(json.dumps(summary, separators=(",", ":"), default=str), flush=True)
                break
            cal = calendar_status(getattr(cfg, "dhan_exchange_segment", "NSE_EQ"))
            if should_skip_provider(cal):
                try:
                    eod = _force_close_eod(cfg, "MARKET_CLOSE_FORCE_CLOSE")
                    observe_broker_route(eod)
                except Exception as exc:
                    eod = {
                        "ok": False,
                        "status": "EOD_FORCE_CLOSE_FAILED",
                        "reason": type(exc).__name__,
                        "error": str(exc)[:160],
                        "closed_positions_count": 0,
                    }
                protection = _shutdown_protection_state()
                open_after = protection["open_positions_count"]
                final_verdict = (
                    "EOD_CLOSE_FAILED"
                    if protection["paper_exit_attention_required"]
                    else "PAPER_SESSION_STOPPED_MARKET_CLOSED"
                )
                summary = {
                    "type": "paper_session_cycle",
                    "cycle": cycle_no,
                    "timestamp": _now(),
                    "status": final_verdict,
                    "calendar": cal,
                    "dhan_call_attempted": False,
                    "open_positions_count": open_after,
                    **protection,
                    "max_open_positions": max_open_positions_for_mode(cfg),
                    "remaining_position_slots": max(0, max_open_positions_for_mode(cfg) - open_after),
                    "final_decision": "NO_TRADE",
                    "no_trade_reason": "MARKET_CLOSED",
                    **_eod_fields(cfg, eod),
                    "real_broker_order_path_called": False,
                    "credentials_printed": False,
                }
                summary = enrich_decision_summary(summary)
                append_decision_event(summary, source="paper_session_loop")
                append_heartbeat(summary)
                write_state(status=final_verdict, pid=os.getpid(), cycle=cycle_no, dry_run=args.dry_run, last_cycle=summary, live_flags=live_flags, paper_auto_approval="STOPPED")
                print(json.dumps(summary, indent=2, default=str))
                if protection["clean_close_shutdown_allowed"]:
                    break
                if not args.dry_run:
                    time.sleep(max(1, int(args.interval_seconds)))
                continue
            open_positions = _open_positions()
            duplicates = _duplicate_open_symbols(open_positions)
            if duplicates:
                final_verdict = "PAPER_SESSION_STOPPED_RUNTIME_BLOCKER"
                print(json.dumps({"type": "paper_session_cycle", "cycle": cycle_no, "status": final_verdict, "reason": "DUPLICATE_OPEN_POSITION", "symbols": duplicates}, indent=2, default=str))
                break
            try:
                status = data_status(cfg)
                final30_maintenance: dict[str, Any] = {}
                try:
                    from app.provider_readiness import provider_usable_for_validation

                    state_name = status.get("provider_readiness_state") or status.get("provider_status")
                    provider_can_refresh = provider_usable_for_validation(state_name) or str(status.get("provider_status") or "").upper() == "OK"
                    if provider_can_refresh:
                        final30_maintenance = _maintain_final30_trade_data(cfg, dry_run=args.dry_run)
                        if final30_maintenance.get("hydration_run") and not args.dry_run:
                            status = data_status(cfg)
                except Exception as exc:
                    final30_maintenance = {
                        "status": "FINAL30_REFRESH_FAILED",
                        "blocker": "FINAL30_REFRESH_FAILED",
                        "error": str(exc)[:160],
                    }
                provider_authority = provider_partial_entry_authority(
                    status,
                    final30_authority=_final30_authority_from_maintenance(final30_maintenance),
                    safety=live_flags,
                )
                provider_block_reasons = _provider_block_reasons(
                    status,
                    final30_maintenance=final30_maintenance,
                    cfg=cfg,
                )
                if provider_authority.get("non_blocking"):
                    status = {
                        **status,
                        "provider_degraded_warning": provider_authority.get("warning"),
                        "provider_partial_entry_authority": provider_authority,
                    }
                provider_cache_blocked = any(r in {"PROVIDER_CACHE_ONLY", "PROVIDER_STALE_CACHE_ONLY"} for r in provider_block_reasons)
                if provider_block_reasons:
                    # Provider entry gate blocks NEW entries only.
                    # The main loop must still continue so recoverable provider/candle
                    # errors do not freeze cycle telemetry. Run the strategy cycle only
                    # as diagnostics and discard any candidate while provider is blocked.
                    try:
                        diagnostic_cycle = cycle_run() or {}
                        # Cache/stale provider block must not show actionable trade in diagnostics
                        if provider_cache_blocked and diagnostic_cycle.get("final_decision") == "PROCEED":
                            diagnostic_cycle = {
                                "final_decision": "NO_TRADE",
                                "no_trade_reason": provider_block_reasons[0],
                                "diagnostic_override": "PROVIDER_CACHE_BLOCKED",
                            }
                    except Exception as exc:
                        diagnostic_cycle = {
                            "final_decision": "NO_TRADE",
                            "no_trade_reason": "PROVIDER_BLOCK_DIAGNOSTIC_ERROR",
                            "diagnostic_error_type": type(exc).__name__,
                        }

                    position_update = _update_positions_from_cache()
                    observe_broker_route(position_update)
                    counters["paper_exits"] += len(position_update.get("closed_positions") or [])

                    current_open_positions = _open_positions()
                    max_positions = max_open_positions_for_mode(cfg)
                    final_verdict = "PAPER_SESSION_MONITORING_POSITION" if current_open_positions else "PAPER_SESSION_NO_VALID_SETUP"

                    summary = {
                        "type": "paper_session_cycle",
                        "cycle": cycle_no,
                        "timestamp": _now(),
                        "status": final_verdict,
                        "paper_readiness": None,
                        "strategy_status": diagnostic_cycle.get("strategy_status") or "NO_TRADE",
                        "agent_status": diagnostic_cycle.get("agent_status"),
                        "diagnostic_final_decision": diagnostic_cycle.get("final_decision"),
                        "diagnostic_no_trade_reason": diagnostic_cycle.get("no_trade_reason"),
                        "no_trade_reason": provider_block_reasons[0],
                        "provider_status": status.get("provider_status"),
                        "provider_failure_reason": status.get("provider_failure_reason"),
                        "provider_block_reason": status.get("provider_block_reason"),
                        "provider_error_summary": status.get("provider_error_summary"),
                        "provider_readiness_state": status.get("provider_readiness_state") or status.get("provider_status"),
                        "provider_entry_blocked": True,
                        "provider_entry_block_reasons": provider_block_reasons,
                        "provider_cache_blocked": provider_cache_blocked,
                        "new_entries_blocked": True,
                        "new_entries_block_reason": provider_block_reasons[0],
                        "new_entries_block_reasons": provider_block_reasons,
                        "candle_count": status.get("candle_count"),
                        "ltp_count": status.get("ltp_count"),
                        **_scanner_fields(cfg),
                        **_final30_readiness_evidence(final30_maintenance),
                        **_order_counter_fields(counters["paper_orders_placed"]),
                        **_paper_trade_capacity_fields(cfg),
                        "open_positions_count": len(current_open_positions),
                        "max_open_positions": max_positions,
                        "remaining_position_slots": max(0, max_positions - len(current_open_positions)),
                        "final_decision": "NO_TRADE",
                        "paper_order_id": None,
                        "cooldown_active": status.get("cooldown_active"),
                        "position_update_source": "CACHE_MONITORING_ONLY",
                        "position_update_prices_used": position_update.get("prices_used"),
                        **_position_update_evidence(position_update),
                        "paper_auto_approval": "STOPPED",
                        "candidate_normalization_applied": True,
                        **_paper_auto_approval_policy(cfg),
                        **_eod_fields(cfg),
                    }

                    counters["cycles_run"] += 1
                    summary = enrich_decision_summary(summary)
                    append_decision_event(summary, source="paper_session_loop")
                    append_heartbeat(summary)
                    write_state(
                        status=final_verdict,
                        pid=os.getpid(),
                        cycle=cycle_no,
                        dry_run=args.dry_run,
                        last_cycle=summary,
                        live_flags=live_flags,
                        paper_auto_approval="STOPPED",
                    )
                    print(json.dumps(summary, separators=(",", ":"), default=str), flush=True)

                    runtime_failures = 0
                    if cycle_limit and cycle_no >= cycle_limit:
                        break
                    if not args.dry_run:
                        time.sleep(max(1, int(args.interval_seconds)))
                    continue

                final30_blocker = final30_maintenance.get("blocker")
                if final30_blocker:
                    # Final30 blocks only new entries. Existing PAPER positions
                    # must continue through the typed quote/monitor path, and
                    # that protection evidence must survive in cycle telemetry.
                    position_update = _update_positions_from_cache()
                    counters["paper_exits"] += len(position_update.get("closed_positions") or [])
                    current_open_positions = _open_positions()
                    max_positions = max_open_positions_for_mode(cfg)
                    preflight = final30_maintenance.get("postflight") or final30_maintenance.get("preflight") or {}
                    summary = {
                        "type": "paper_session_cycle",
                        "cycle": cycle_no,
                        "timestamp": _now(),
                        "status": "PAPER_SESSION_MONITORING_POSITION" if current_open_positions else "PAPER_SESSION_NO_VALID_SETUP",
                        "paper_readiness": None,
                        "strategy_status": "NO_TRADE",
                        "agent_status": None,
                        "no_trade_reason": final30_blocker,
                        "provider_status": status.get("provider_status"),
                        "provider_readiness_state": status.get("provider_readiness_state") or status.get("provider_status"),
                        "candle_count": status.get("candle_count"),
                        "ltp_count": status.get("ltp_count"),
                        **_scanner_fields(cfg),
                        **_final30_readiness_evidence(final30_maintenance),
                        "final30_trade_data_status": preflight.get("final30_trade_data_status"),
                        "trade_data_ready_count": preflight.get("trade_data_ready_count"),
                        "min_trade_ready_final30": preflight.get("min_trade_ready_final30"),
                        "final30_trade_data_blocker": final30_blocker,
                        "final30_refresh": final30_maintenance,
                        "new_entries_blocked": True,
                        "new_entries_block_reason": final30_blocker,
                        "new_entries_block_reasons": [final30_blocker],
                        **_order_counter_fields(counters["paper_orders_placed"]),
                        **_paper_trade_capacity_fields(cfg),
                        "open_positions_count": len(current_open_positions),
                        "max_open_positions": max_positions,
                        "remaining_position_slots": max(0, max_positions - len(current_open_positions)),
                        "final_decision": "NO_TRADE",
                        "paper_order_id": None,
                        **_position_update_evidence(position_update),
                        "paper_auto_approval": "STOPPED",
                        "candidate_normalization_applied": True,
                        **_paper_auto_approval_policy(cfg),
                        **_eod_fields(cfg),
                    }
                    counters["cycles_run"] += 1
                    summary = enrich_decision_summary(summary)
                    append_decision_event(summary, source="paper_session_loop")
                    append_heartbeat(summary)
                    write_state(status=summary["status"], pid=os.getpid(), cycle=cycle_no, dry_run=args.dry_run, last_cycle=summary, live_flags=live_flags, paper_auto_approval="STOPPED")
                    print(json.dumps(summary, separators=(",", ":"), default=str), flush=True)
                    runtime_failures = 0
                    if cycle_limit and cycle_no >= cycle_limit:
                        final_verdict = summary["status"]
                        break
                    if not args.dry_run:
                        time.sleep(max(1, int(args.interval_seconds)))
                    continue

                position_update = _update_positions_from_cache()
                observe_broker_route(position_update)
                counters["paper_exits"] += len(position_update.get("closed_positions") or [])
                eod_window = _eod_window(cfg)
                eod_result = None
                if eod_window["force_exit_active"] and _open_positions():
                    eod_result = _force_close_eod(cfg, "EOD_FORCE_CLOSE")
                    observe_broker_route(eod_result)
                    counters["paper_exits"] += int(eod_result.get("closed_positions_count") or 0)
                if eod_window["no_new_entries_active"]:
                    current_open_positions = _open_positions()
                    max_positions = max_open_positions_for_mode(cfg)
                    summary = {
                        "type": "paper_session_cycle",
                        "cycle": cycle_no,
                        "timestamp": _now(),
                        "status": "PAPER_SESSION_EOD_SQUAREOFF" if eod_result and eod_result.get("closed_positions_count") else "PAPER_SESSION_NO_VALID_SETUP",
                        "paper_readiness": None,
                        "strategy_status": "NO_TRADE",
                        "agent_status": None,
                        "no_trade_reason": "NO_NEW_ENTRIES_EOD_WINDOW",
                        "provider_status": status.get("provider_status"),
                        "candle_count": status.get("candle_count"),
                        "ltp_count": status.get("ltp_count"),
                        **_scanner_fields(cfg),
                        **_final30_readiness_evidence(final30_maintenance),
                        **_order_counter_fields(counters["paper_orders_placed"]),
                        **_paper_trade_capacity_fields(cfg),
                        "open_positions_count": len(current_open_positions),
                        "max_open_positions": max_positions,
                        "remaining_position_slots": max(0, max_positions - len(current_open_positions)),
                        "final_decision": "NO_TRADE",
                        "paper_order_id": None,
                        **_position_update_evidence(position_update),
                        "paper_auto_approval": "STOPPED",
                        "candidate_normalization_applied": True,
                        **_paper_auto_approval_policy(cfg),
                        **_eod_fields(cfg, eod_result),
                    }
                    counters["cycles_run"] += 1
                    summary = enrich_decision_summary(summary)
                    append_decision_event(summary, source="paper_session_loop")
                    append_heartbeat(summary)
                    write_state(status=summary["status"], pid=os.getpid(), cycle=cycle_no, dry_run=args.dry_run, last_cycle=summary, live_flags=live_flags, paper_auto_approval="STOPPED")
                    print(json.dumps(summary, separators=(",", ":"), default=str), flush=True)
                    runtime_failures = 0
                    if cycle_limit and cycle_no >= cycle_limit:
                        final_verdict = summary["status"]
                        break
                    if not args.dry_run:
                        time.sleep(max(1, int(args.interval_seconds)))
                    continue
                if scanner_enabled(cfg) and not _final30_entry_authority_ready(final30_maintenance):
                    runtime = runtime_candidates(cfg, allow_fallback_scan=False)
                    if runtime.get("block_new_orders"):
                        current_open_positions = _open_positions()
                        max_positions = max_open_positions_for_mode(cfg)
                        summary = {
                            "type": "paper_session_cycle",
                            "cycle": cycle_no,
                            "timestamp": _now(),
                            "status": "PAPER_SESSION_MONITORING_POSITION" if current_open_positions else "PAPER_SESSION_NO_VALID_SETUP",
                            "paper_readiness": None,
                            "strategy_status": "NO_TRADE",
                            "agent_status": None,
                            "no_trade_reason": runtime.get("reason") or "INSUFFICIENT_MORNING_DISCOVERY_BLOCK_NEW_ORDERS",
                            "provider_status": status.get("provider_status"),
                            "candle_count": status.get("candle_count"),
                            "ltp_count": status.get("ltp_count"),
                            **_scanner_fields(cfg),
                            **_final30_readiness_evidence(final30_maintenance),
                            **_order_counter_fields(counters["paper_orders_placed"]),
                            **_paper_trade_capacity_fields(cfg),
                            "open_positions_count": len(current_open_positions),
                            "max_open_positions": max_positions,
                            "remaining_position_slots": max(0, max_positions - len(current_open_positions)),
                            "final_decision": "NO_TRADE",
                            "paper_order_id": None,
                            **_position_update_evidence(position_update),
                            "paper_auto_approval": "STOPPED",
                            "candidate_normalization_applied": True,
                            **_paper_auto_approval_policy(cfg),
                            **_eod_fields(cfg),
                        }
                        counters["cycles_run"] += 1
                        summary = enrich_decision_summary(summary)
                        append_decision_event(summary, source="paper_session_loop")
                        append_heartbeat(summary)
                        write_state(status=summary["status"], pid=os.getpid(), cycle=cycle_no, dry_run=args.dry_run, last_cycle=summary, live_flags=live_flags, paper_auto_approval="STOPPED")
                        print(json.dumps(summary, separators=(",", ":"), default=str), flush=True)
                        runtime_failures = 0
                        if cycle_limit and cycle_no >= cycle_limit:
                            final_verdict = summary["status"]
                            break
                        if not args.dry_run:
                            time.sleep(max(1, int(args.interval_seconds)))
                        continue
                if not args.dry_run:
                    market_context(cfg, refresh=True)
                readiness = paper_readiness()
                blockers = trade_blockers(fast=True)
                if args.dry_run and str(blockers.get("status") or "").startswith("DATA_NOT_READY"):
                    pass
                elif not _recoverable_status(blockers.get("status"), blockers):
                    final_verdict = "PAPER_SESSION_STOPPED_SAFETY_BLOCKER" if str(blockers.get("status", "")).startswith("SAFETY_BLOCKER") else "PAPER_SESSION_STOPPED_RUNTIME_BLOCKER"
                    summary = {
                        "type": "paper_session_cycle",
                        "cycle": cycle_no,
                        "timestamp": _now(),
                        "status": final_verdict,
                        "paper_readiness": readiness.get("paper_readiness_status"),
                        "strategy_status": None,
                        "agent_status": None,
                        "no_trade_reason": blockers.get("status"),
                        "provider_status": status.get("provider_status"),
                        "candle_count": status.get("candle_count"),
                        "ltp_count": status.get("ltp_count"),
                        **_order_counter_fields(counters["paper_orders_placed"]),
                        **_paper_trade_capacity_fields(cfg),
                        "open_positions_count": len(_open_positions()),
                        "max_open_positions": max_open_positions_for_mode(cfg),
                        "remaining_position_slots": max(0, max_open_positions_for_mode(cfg) - len(_open_positions())),
                        "final_decision": "NO_TRADE",
                        "blockers_status": blockers.get("status"),
                        **_position_update_evidence(position_update),
                        **_paper_auto_approval_policy(cfg),
                        **_eod_fields(cfg),
                    }
                    summary = enrich_decision_summary(summary)
                    append_decision_event(summary, source="paper_session_loop")
                    append_heartbeat(summary)
                    write_state(status=final_verdict, pid=os.getpid(), cycle=cycle_no, dry_run=args.dry_run, last_cycle=summary, live_flags=live_flags, paper_auto_approval="STOPPED")
                    print(json.dumps(summary, separators=(",", ":"), default=str), flush=True)
                    break
                cycle = {"final_decision": "NO_TRADE", "no_trade_reason": "DRY_RUN"} if args.dry_run else cycle_run()
                liquidity = liquidity_diagnostics()
                strategy = strategy_diagnostics()
                agents = agents_pipeline_diagnostics()
                status_name, order_result, approval_allowed = _maybe_execute_paper_candidate(
                    cycle,
                    args,
                    approval_allowed,
                    safety_observer=observe_safety_flags,
                )
                # approve_candidate_and_execute returns the actual current-session
                # paper-order operation in its direct ``order`` child.  Observe
                # that authoritative child without recursively traversing the
                # wrapper's diagnostic/risk payloads.
                observe_broker_route(
                    order_result,
                    order_result.get("order") if isinstance(order_result, dict) else None,
                )
                counters["cycles_run"] += 1
                if cycle.get("candidate_id"):
                    counters["signals_found"] += 1
                if status_name == "PAPER_SESSION_ORDER_PLACED":
                    counters["paper_orders_placed"] += 1
                if not cycle.get("candidate_id") and (cycle.get("final_decision") == "NO_TRADE" or readiness.get("paper_readiness_status") == "NO_VALID_SETUP_BUT_SYSTEM_READY"):
                    status_name = "PAPER_SESSION_NO_VALID_SETUP"
                if _open_positions() and status_name != "PAPER_SESSION_ORDER_PLACED":
                    status_name = "PAPER_SESSION_MONITORING_POSITION"
                final_verdict = status_name
                summary = _summarize_cycle(
                    cycle_no,
                    status_name,
                    readiness,
                    cycle,
                    liquidity,
                    strategy,
                    agents,
                    order_result,
                    status,
                    args.dry_run,
                    counters["paper_orders_placed"],
                    cfg,
                    position_update=position_update,
                    final30_maintenance=final30_maintenance,
                )
                summary = enrich_decision_summary(summary)
                append_decision_event(summary, source="paper_session_loop")
                append_heartbeat(summary)
                write_state(status=status_name, pid=os.getpid(), cycle=cycle_no, dry_run=args.dry_run, last_cycle=summary, live_flags=live_flags, paper_auto_approval="STOPPED")
                print(json.dumps(summary, separators=(",", ":"), default=str), flush=True)
                runtime_failures = 0
            except Exception as exc:
                recoverable_exc = _recoverable_exception(exc)
                runtime_failures = 0 if recoverable_exc else runtime_failures + 1
                errors.append(str(exc)[:180])
                cfg_for_summary = load_config()
                max_open_positions = max_open_positions_for_mode(cfg_for_summary)
                open_positions_count = len(_open_positions())
                summary = {
                    "type": "paper_session_cycle",
                    "cycle": cycle_no,
                    "timestamp": _now(),
                    "status": "PAPER_SESSION_STOPPED_RUNTIME_BLOCKER" if runtime_failures >= RUNTIME_FAILURE_LIMIT else "PAPER_SESSION_RUNTIME_RECOVERABLE",
                    "paper_readiness": None,
                    "strategy_status": "NO_TRADE",
                    "agent_status": None,
                    "no_trade_reason": "RECOVERABLE_RUNTIME_EXCEPTION" if recoverable_exc else "RUNTIME_EXCEPTION",
                    "provider_status": None,
                    "candle_count": None,
                    "ltp_count": None,
                    **_order_counter_fields(counters["paper_orders_placed"]),
                    **_paper_trade_capacity_fields(cfg_for_summary),
                    "open_positions_count": open_positions_count,
                    "max_open_positions": max_open_positions,
                    "remaining_position_slots": max(0, max_open_positions - open_positions_count),
                    "final_decision": "NO_TRADE",
                    "error": str(exc)[:160],
                    "runtime_exception_type": type(exc).__name__,
                    "runtime_exception_message": str(exc)[:160],
                    "candidate_normalization_applied": True,
                    "skipped_candidate_reason": "CANDIDATE_INCOMPLETE_DATA" if "candidate" in str(exc).lower() else None,
                    **_paper_auto_approval_policy(cfg_for_summary),
                    **_eod_fields(cfg_for_summary),
                }
                summary = enrich_decision_summary(summary)
                append_decision_event(summary, source="paper_session_loop")
                append_heartbeat(summary)
                write_state(status=summary["status"], pid=os.getpid(), cycle=cycle_no, dry_run=args.dry_run, last_cycle=summary, live_flags=live_flags, paper_auto_approval="STOPPED")
                print(json.dumps(summary, separators=(",", ":"), default=str), flush=True)
                if runtime_failures >= RUNTIME_FAILURE_LIMIT:
                    final_verdict = "PAPER_SESSION_STOPPED_RUNTIME_BLOCKER"
                    break
                counters["recoveries"] += 1
                if not args.dry_run:
                    time.sleep(min(max(1, int(args.interval_seconds)), 30))
            if cycle_limit and cycle_no >= cycle_limit:
                final_verdict = "PAPER_SESSION_STOPPED_OPERATOR" if args.dry_run else final_verdict
                break
            if not args.dry_run:
                time.sleep(max(1, int(args.interval_seconds)))
    finally:
        if liveness_stop is not None:
            liveness_stop.set()
        if liveness_thread is not None:
            liveness_thread.join(timeout=5)
        shutdown_guard = {"ok": True}
        if final_verdict == "PAPER_SESSION_STOPPED_MARKET_CLOSED":
            eod = _run_eod_reconcile()
            if eod.get("final_verdict") == "EOD_RECONCILED_OK":
                final_verdict = "PAPER_SESSION_EOD_RECONCILED"
        else:
            try:
                if not args.dry_run:
                    shutdown_guard = session_shutdown_guard()
                    if not shutdown_guard.get("ok"):
                        if final_verdict in {"PAPER_SESSION_RUNNING", "PAPER_SESSION_MONITORING_POSITION"}:
                            final_verdict = "PAPER_SESSION_MONITORING_POSITION"
                        else:
                            final_verdict = "PAPER_SESSION_STOPPED_RUNTIME_BLOCKER"
                            errors.append(str(shutdown_guard.get("status") or "SESSION_SHUTDOWN_BLOCKED"))
                    else:
                        session_stop()
            except Exception as exc:
                errors.append(f"session_stop:{str(exc)[:120]}")
        if not args.dry_run and shutdown_guard.get("ok"):
            try:
                stop_background_monitor()
            except Exception as exc:
                errors.append(f"position_monitor_stop:{str(exc)[:120]}")
        if not args.dry_run and final_verdict in {
            "PAPER_SESSION_STOPPED_OPERATOR",
            "PAPER_SESSION_STOPPED_MARKET_CLOSED",
            "PAPER_SESSION_EOD_RECONCILED",
        }:
            open_count = len(_open_positions())
            if open_count == 0:
                try:
                    from app.paper_auto_approval_state import suspend_paper_auto_approval_for_closed_session

                    stop_reason = "market_closed" if final_verdict == "PAPER_SESSION_STOPPED_MARKET_CLOSED" else (
                        "eod_reconciled" if final_verdict == "PAPER_SESSION_EOD_RECONCILED" else "session_stopped_cleanly"
                    )
                    suspend_paper_auto_approval_for_closed_session(
                        reason=stop_reason,
                        open_positions_count=open_count,
                    )
                except Exception as exc:
                    errors.append(f"approval_suspend:{str(exc)[:120]}")
        report = _final_report(counters, final_verdict, errors)
        terminal_attestation = _terminal_paper_safety_attestation(
            trading_date=session_trading_date,
            lock=lock,
            observed_safety=observed_safety,
            real_broker_order_path_called=real_broker_order_path_called,
        )
        try:
            write_state(
                status=final_verdict,
                pid=os.getpid(),
                dry_run=args.dry_run,
                final_report=report,
                paper_auto_approval="STOPPED",
                runtime_generation=lock.get("runtime_generation"),
                runtime_session_id=lock.get("runtime_session_id"),
                process_identity=lock.get("process_identity"),
                process_start_time=lock.get("process_start_time"),
                terminal_paper_safety_attestation=terminal_attestation,
            )
        except RuntimeError as exc:
            errors.append(str(exc)[:160])
        # The runtime may record its terminal session state while it is the
        # exact stop-fenced owner, but it must never release its own lease:
        # process absence is an external fact.  The coordinator/reaper performs
        # the final release only after this process has disappeared.
        release_lock()
        print(json.dumps(report, indent=2, default=str), flush=True)
    return 0 if final_verdict in SAFE_CONTINUE_STATUSES | {"PAPER_SESSION_STOPPED_OPERATOR", "PAPER_SESSION_EOD_RECONCILED", "PAPER_SESSION_RUNNING"} else 1


def run_loop(args: argparse.Namespace) -> int:
    state_root = getattr(args, "state_root", None)
    if state_root and not bool(args.dry_run):
        raise storage.StateRootSafetyError(
            "state_root is valid only for paper-session dry-run"
        )
    if not bool(args.dry_run):
        return _run_loop(args)
    if state_root:
        with storage.state_root_context(
            state_root,
            purpose="paper-session dry-run",
        ):
            return _run_loop(args)
    if storage.get_state_root() != storage.PRODUCTION_DATA_ROOT:
        return _run_loop(args)
    with tempfile.TemporaryDirectory(prefix="nse-paper-session-dry-run-") as root:
        with storage.state_root_context(root, purpose="paper-session dry-run"):
            return _run_loop(args)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Continuous intraday PAPER session loop. Never uses live broker paths.")
    parser.add_argument("--paper", action="store_true", required=True)
    parser.add_argument("--interval-seconds", type=int, default=60)
    parser.add_argument("--cycles", type=int)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument(
        "--state-root",
        help="Optional dedicated external state root for --dry-run; a temporary root is used by default.",
    )
    parser.add_argument("--stop", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.paper:
        print(json.dumps({"status": "PAPER_SESSION_STOPPED_SAFETY_BLOCKER", "reason": "PAPER_REQUIRED"}, indent=2))
        return 2
    if args.state_root and not args.dry_run:
        parser.error("--state-root requires --dry-run")
    return run_loop(args)


if __name__ == "__main__":
    raise SystemExit(main())
