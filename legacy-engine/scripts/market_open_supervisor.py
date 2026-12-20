#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import date as calendar_date
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import load_config
from app.dhan_market_data import provider_readiness_state, warmup_market_data
from app.exchange_calendar import calendar_status
from app.paper_session_control import canonical_paper_session_active, duplicate_session_blocker, start_canonical_paper_session_if_safe
from app.runtime_guard import cleanup_legacy_runtime
from app.position_monitor import open_paper_positions
from app.paper_risk_summary import stale_open_intraday_positions
from app.storage import read_json, write_json
from app.adaptive_universe import adaptive_status, build_active_universe
from app.universe_discovery import final_30_lock_status
from app.provider_readiness import provider_usable_for_validation

IST = ZoneInfo("Asia/Kolkata")
STATE_FILE = "market_open_supervisor_state.json"
LOG_FILE = ROOT / "logs" / "market_open_supervisor_events.jsonl"
_SUPERVISOR_GENERATION: int | None = None


def start_paper_session() -> dict[str, Any]:
    return start_canonical_paper_session_if_safe(
        reason="MARKET_OPEN_SESSION_STOPPED",
        requested_by="market_open_supervisor",
        supervisor_generation=_SUPERVISOR_GENERATION,
        supervisor_pid=os.getpid(),
    )


def _paper_child_shutdown_state() -> dict[str, Any]:
    from scripts.paper_session_loop import _shutdown_protection_state

    return _shutdown_protection_state()


def _coordinate_paper_child_shutdown() -> dict[str, Any]:
    if not canonical_paper_session_active():
        return {
            "status": "PAPER_SESSION_ALREADY_STOPPED",
            "shutdown_requested": False,
            "duplicate_session_created": False,
        }
    from scripts.paper_session_loop import request_stop

    result = request_stop(
        reason="SESSION_CLOSED_CLEAN",
        requested_by="market_open_supervisor",
    )
    return {
        "status": result.get("status"),
        "shutdown_requested": True,
        "duplicate_session_created": False,
    }


def _now() -> str:
    return datetime.now(IST).isoformat()


def _emit(phase: str, **fields: Any) -> dict[str, Any]:
    payload = {"timestamp": _now(), "phase": phase, **fields}
    write_json(STATE_FILE, payload)
    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    with LOG_FILE.open("a") as handle:
        handle.write(json.dumps(payload, separators=(",", ":"), default=str) + "\n")
    print(json.dumps(payload, separators=(",", ":"), default=str), flush=True)
    return payload


def _paper_safe(cfg: Any) -> bool:
    return str(getattr(cfg, "trading_mode", "PAPER")).upper() == "PAPER" and not bool(getattr(cfg, "allow_live_trading", False)) and not bool(getattr(cfg, "dhan_live_order_enabled", False))


def _premarket_plane_blockers(status: dict[str, Any]) -> list[str]:
    from app.canonical_market_data_plane import IDENTITY_REGISTRY_DEGRADED_READY, IDENTITY_REGISTRY_READY

    def count(value: Any) -> int:
        try:
            return max(0, int(value or 0))
        except (TypeError, ValueError):
            return 0

    blockers: list[str] = []
    if status.get("active") is not True or status.get("heartbeat_fresh") is not True:
        blockers.append("MARKET_DATA_PLANE_HEARTBEAT_NOT_READY")
    identity_state = str(status.get("identity_registry_status") or "").upper()
    if identity_state not in {IDENTITY_REGISTRY_READY, IDENTITY_REGISTRY_DEGRADED_READY}:
        blockers.append("IDENTITY_REGISTRY_NOT_READY")
    expected = count(status.get("active_subscription_symbol_count"))
    if expected == 0:
        blockers.append("MARKET_DATA_SUBSCRIPTIONS_EMPTY")
    queue = status.get("ingestion_queue") if isinstance(status.get("ingestion_queue"), dict) else {}
    if queue.get("writer_thread_alive") is not True:
        blockers.append("MARKET_DATA_WRITER_NOT_RUNNING")
    if count(queue.get("queue_overflow_count")) or count(queue.get("writer_error_count")):
        blockers.append("MARKET_DATA_QUEUE_OR_WRITER_DEGRADED")
    providers = status.get("providers") if isinstance(status.get("providers"), dict) else {}
    subscribed_transport = False
    for name in ("DHAN", "ZERODHA"):
        provider = providers.get(name) if isinstance(providers.get(name), dict) else {}
        connected = provider.get("client_connected") is True or provider.get("connected") is True
        reader = provider.get("reader_running") is True
        subscribed = provider.get("subscribed")
        subscribed_count = len(subscribed) if isinstance(subscribed, (list, tuple, set)) else count(provider.get("subscribed_count"))
        if connected and reader and expected > 0 and subscribed_count >= expected:
            subscribed_transport = True
    if not subscribed_transport:
        blockers.append("NO_FULLY_SUBSCRIBED_PROVIDER_TRANSPORT")
    return blockers


def _active_plane_trading_date(status: dict[str, Any]) -> str | None:
    """Return the date bound to this active plane owner, without DB writes.

    The status JSON is a projection and does not own the worker's trading
    date. The worker-authority lease in canonical_market_data.sqlite does.
    Only accept that lease when it still identifies the process/generation in
    the active status projection.
    """
    from app.canonical_market_data_plane import CanonicalMarketDataStore

    try:
        with CanonicalMarketDataStore().read_connection() as conn:
            if conn is None:
                return None
            row = conn.execute(
                "SELECT trading_date, generation, pid, status "
                "FROM market_data_worker_authority WHERE authority_key=1"
            ).fetchone()
    except Exception:
        return None
    if row is None or str(row["status"] or "").upper() != "ACTIVE":
        return None
    try:
        status_generation = int(status.get("lifecycle_generation") or status.get("process_generation") or 0)
        status_pid = int(status.get("owner_pid") or 0)
        if int(row["generation"] or 0) != status_generation or int(row["pid"] or 0) != status_pid:
            return None
    except (TypeError, ValueError):
        return None
    trading_date = str(row["trading_date"] or "")
    try:
        return calendar_date.fromisoformat(trading_date).isoformat()
    except ValueError:
        return None


def _current_identity_registry(target_date: str) -> tuple[bool, str | None]:
    """Check the existing date-bound identity registry without rebuilding it."""
    from app.canonical_market_data_plane import (
        IDENTITY_REGISTRY_DEGRADED_READY,
        IDENTITY_REGISTRY_READY,
        InstrumentIdentityRegistry,
    )

    try:
        registry = InstrumentIdentityRegistry.load_current()
    except Exception:
        return False, "IDENTITY_REGISTRY_UNAVAILABLE"
    if registry.get("trading_date") != target_date:
        return False, "IDENTITY_REGISTRY_TRADING_DATE_MISMATCH"
    if str(registry.get("status") or "").upper() not in {
        IDENTITY_REGISTRY_READY,
        IDENTITY_REGISTRY_DEGRADED_READY,
    }:
        return False, "IDENTITY_REGISTRY_NOT_READY"
    return True, None


def prepare_market_data_before_open(calendar: dict[str, Any]) -> dict[str, Any]:
    """Idempotently prepare the existing plane from the resident supervisor.

    This is infrastructure preparation only: it never creates operator
    authorization, a permit, a Final30 lock, or a PAPER session.
    """
    status = str(calendar.get("calendar_status") or "").upper()
    if status not in {"PRE_MARKET_PREP", "PRE_MARKET"}:
        return {"status": "PREMARKET_PREP_NOT_DUE", "calendar_status": status}

    target_date = str(calendar.get("date_ist") or "")
    try:
        target_date = calendar_date.fromisoformat(target_date).isoformat()
    except ValueError:
        return {
            "status": "PREMARKET_PREPARATION_BLOCKED",
            "blocker": "TARGET_TRADING_DATE_INVALID",
            "starts_paper_runtime": False,
            "permit_consumed": False,
        }

    from app.canonical_market_data_plane import load_active_plane_status

    try:
        current = load_active_plane_status()
    except Exception as exc:
        current = {"active": False, "heartbeat_fresh": False, "read_error": type(exc).__name__}
    if current.get("active") is True and current.get("heartbeat_fresh") is True:
        active_date = _active_plane_trading_date(current)
        if active_date != target_date:
            return {
                "status": "PREMARKET_WARMING",
                "action": "WAIT_FOR_STALE_PLANE_OWNER_TO_RELEASE",
                "trading_date": target_date,
                "active_plane_trading_date": active_date,
                "blockers": ["MARKET_DATA_PLANE_TRADING_DATE_MISMATCH"],
                "starts_paper_runtime": False,
                "permit_consumed": False,
            }
        identity_ready, identity_blocker = _current_identity_registry(target_date)
        if not identity_ready:
            return {
                "status": "PREMARKET_WARMING",
                "action": "WAIT_FOR_CURRENT_DATE_IDENTITY_PREPARATION",
                "trading_date": target_date,
                "active_plane_trading_date": active_date,
                "blockers": [identity_blocker or "IDENTITY_REGISTRY_NOT_READY"],
                "starts_paper_runtime": False,
                "permit_consumed": False,
            }
        blockers = _premarket_plane_blockers(current)
        return {
            "status": "PREMARKET_PREPARED" if not blockers else "PREMARKET_WARMING",
            "action": "REUSED_ACTIVE_MARKET_DATA_PLANE",
            "trading_date": calendar.get("date_ist"),
            "market_data_plane_state": current.get("market_data_plane_state"),
            "blockers": blockers,
            "starts_paper_runtime": False,
            "permit_consumed": False,
        }

    from types import SimpleNamespace

    from scripts.nse_market_data_plane import cmd_premarket, cmd_start

    try:
        identity = cmd_premarket(SimpleNamespace(date=target_date, symbols="", dry_run=False))
    except Exception as exc:
        return {
            "status": "PREMARKET_PREPARATION_BLOCKED",
            "trading_date": target_date,
            "blocker": f"IDENTITY_PREPARATION_FAILED:{type(exc).__name__}",
            "starts_paper_runtime": False,
            "permit_consumed": False,
        }
    if identity.get("status") != "MARKET_DATA_PLANE_PREMARKET_READY":
        return {
            "status": "PREMARKET_PREPARATION_BLOCKED",
            "trading_date": target_date,
            "identity_status": identity.get("status"),
            "identity_blockers": identity.get("identity_registry", {}).get("failures", []),
            "starts_paper_runtime": False,
            "permit_consumed": False,
        }

    try:
        started = cmd_start(SimpleNamespace(paper=True))
        verified = load_active_plane_status()
    except Exception as exc:
        return {
            "status": "PREMARKET_PREPARATION_BLOCKED",
            "trading_date": target_date,
            "identity_status": identity.get("status"),
            "blocker": f"MARKET_DATA_PLANE_START_FAILED:{type(exc).__name__}",
            "starts_paper_runtime": False,
            "permit_consumed": False,
        }
    if verified.get("active") is True and verified.get("heartbeat_fresh") is True:
        verified_date = _active_plane_trading_date(verified)
        identity_ready, identity_blocker = _current_identity_registry(target_date)
        if verified_date != target_date or not identity_ready:
            blocker = (
                "MARKET_DATA_PLANE_TRADING_DATE_MISMATCH"
                if verified_date != target_date
                else identity_blocker or "IDENTITY_REGISTRY_NOT_READY"
            )
            return {
                "status": "PREMARKET_WARMING",
                "action": "WAIT_FOR_CURRENT_DATE_PLANE_EVIDENCE",
                "trading_date": target_date,
                "active_plane_trading_date": verified_date,
                "identity_status": identity.get("identity_registry", {}).get("status"),
                "blockers": [blocker],
                "start_status": started.get("status"),
                "starts_paper_runtime": False,
                "permit_consumed": False,
            }
        blockers = _premarket_plane_blockers(verified)
        return {
            "status": "PREMARKET_PREPARED" if not blockers else "PREMARKET_WARMING",
            "action": "MARKET_DATA_PLANE_STARTED",
            "trading_date": target_date,
            "identity_status": identity.get("status"),
            "market_data_plane_state": verified.get("market_data_plane_state"),
            "blockers": blockers,
            "start_status": started.get("status"),
            "starts_paper_runtime": False,
            "permit_consumed": False,
        }
    return {
        "status": "PREMARKET_PREPARATION_BLOCKED",
        "trading_date": target_date,
        "identity_status": identity.get("status"),
        "start_status": started.get("status"),
        "blocker": started.get("blocker") or "MARKET_DATA_PLANE_NOT_ACTIVE_AFTER_START",
        "starts_paper_runtime": False,
        "permit_consumed": False,
    }


def _arm_date_scoped_paper_auto_approval(
    cfg: Any,
    resolved_lock: dict[str, Any],
    provider: dict[str, Any],
    coordinator: dict[str, Any] | None = None,
) -> dict[str, Any]:
    today = datetime.now(IST).date().isoformat()
    coordinator = coordinator or {}
    canonical_ready = bool(
        coordinator.get("allowed")
        or coordinator.get("paper_entry_allowed")
        or coordinator.get("can_start_session")
        or coordinator.get("can_resume_session")
        or str(coordinator.get("state") or "").upper() in {"SESSION_RUNNING", "PAPER_SESSION_RUNNING"}
    )
    if resolved_lock.get("final_30_lock_status") != "LOCKED" or not canonical_ready:
        from app.runtime_lifecycle_coordinator import block_auto_approval

        block_auto_approval(reason="startup_gates_not_ready", blockers=["FINAL30_OR_PROVIDER_NOT_READY"], today=today)
        return {"status": "STOPPED", "enabled": False, "policy": "BLOCKED_UNTIL_GATES_PASS", "reason": "FINAL30_OR_PROVIDER_NOT_READY"}
    from app.runtime_lifecycle_coordinator import start_auto_approval_for_active_session

    activated = start_auto_approval_for_active_session(reason="nse_start_market_open_supervisor_gates_passed", today=today)
    if not activated.get("ok"):
        return {
            "status": "STOPPED",
            "enabled": False,
            "policy": "BLOCKED_UNTIL_GATES_PASS",
            "reason": activated.get("reason") or activated.get("status") or "NO_ACTIVE_SESSION_LEASE",
        }
    return {"status": "PAPER_AUTO_APPROVAL_ACTIVE_FOR_TODAY", "enabled": True, "policy": "AUTO_ENABLED_FOR_PAPER", "date": today}


def _int(value: Any) -> int:
    try:
        return int(value or 0)
    except Exception:
        return 0


def _ltp_only_candle_gap(provider: dict[str, Any]) -> bool:
    fresh_ltp = _int(provider.get("fresh_ltp_count"))
    fresh_candles = _int(provider.get("fresh_candle_count") or provider.get("candle_ready_count"))
    missing_candles = _int(provider.get("candle_missing_count"))
    reason = str(provider.get("provider_error_summary") or provider.get("provider_block_reason") or "").upper()
    return bool(
        fresh_ltp > 0
        and fresh_candles == 0
        and (
            missing_candles > 0
            or reason in {"CORE_LTP_ONLY", "DHAN_CANDLE_PROVIDER_ERROR", "DHAN_CANDLES_MISSING"}
        )
    )


def _bounded_active_symbols(cfg: Any, active: dict[str, Any] | None) -> list[str]:
    raw = []
    if isinstance(active, dict):
        raw = active.get("symbols") or active.get("active_symbols") or []
    cap = max(1, int(getattr(cfg, "market_open_active_refresh_max_symbols", 250) or 250))
    seen: set[str] = set()
    out: list[str] = []
    for item in raw:
        symbol = str(item or "").upper().strip()
        if symbol and symbol not in seen:
            out.append(symbol)
            seen.add(symbol)
        if len(out) >= cap:
            break
    return out


def _run_bounded_candle_repair_if_needed(
    cfg: Any,
    provider: dict[str, Any],
    active: dict[str, Any] | None,
) -> dict[str, Any] | None:
    if provider.get("cooldown_active") or not _ltp_only_candle_gap(provider):
        return None
    symbols = _bounded_active_symbols(cfg, active)
    if not symbols:
        return None
    try:
        result = warmup_market_data(
            symbols,
            cfg,
            max_symbols=len(symbols),
            dry_run=False,
            force=True,
            mode="active_universe",
        )
    except Exception as exc:
        return {
            "status": "ACTIVE_UNIVERSE_BOUNDED_CANDLE_REPAIR_FAILED",
            "reason": str(exc)[:160],
            "symbols_fetch_attempted_count": len(symbols),
        }
    return {
        "status": result.get("status") or result.get("reason") or "UNKNOWN",
        "symbols_fetch_attempted_count": result.get("symbols_fetch_attempted_count", len(symbols)),
        "provider_failure_reason": result.get("provider_failure_reason"),
        "provider_error_summary": result.get("provider_error_summary"),
        "reason": result.get("reason"),
    }


def _initial_session_start_state(duplicate: dict[str, Any]) -> dict[str, Any]:
    return {
        "canonical_session_restarted": False,
        "restart_reason": "GATES_NOT_READY",
        "duplicate_session_blocked": bool(duplicate.get("duplicate_session_blocked")),
        "status": "PAPER_SESSION_NOT_STARTED_GATES_NOT_READY",
    }


def _run_coordinator_once(args: argparse.Namespace) -> dict[str, Any] | None:
    try:
        from app.startup_coordinator import orchestrate_until_stable, startup_decision_to_dict

        decision = orchestrate_until_stable(
            max_steps=max(1, min(3, int(getattr(args, "coordinator_max_steps", 2) or 2))),
            dry_run=False,
        )
        return startup_decision_to_dict(decision)
    except Exception as exc:
        return {
            "state": "STARTUP_COORDINATOR_UNAVAILABLE",
            "error": type(exc).__name__,
            "reason": str(exc)[:160],
        }


def _coordinator_from_supervisor_context(
    *,
    cfg: Any,
    cal: dict[str, Any],
    provider: dict[str, Any],
    lock: dict[str, Any],
    final30_trade_data: dict[str, Any] | None = None,
    open_positions_count: int = 0,
) -> dict[str, Any]:
    try:
        from app.startup_coordinator import StartupEvidence, decide_startup_state, startup_decision_to_dict

        symbols = lock.get("final_30_symbols") or lock.get("symbols") or []
        trade = final30_trade_data if isinstance(final30_trade_data, dict) else {}
        trade_proof = (
            trade.get("postflight")
            if isinstance(trade.get("postflight"), dict)
            else trade.get("preflight")
            if isinstance(trade.get("preflight"), dict)
            else trade
        )
        trade_status = str(
            trade_proof.get("final30_trade_data_status")
            or trade_proof.get("status")
            or "UNKNOWN"
        ).upper()
        trade_ready_count = int(trade_proof.get("trade_data_ready_count") or 0)
        if trade_ready_count <= 0 and trade.get("ready") is True and trade_status == "FINAL30_TRADE_DATA_READY":
            trade_ready_count = int(lock.get("final_30_count") or len(symbols) or 0)
        trade_threshold = int(trade_proof.get("min_trade_ready_final30") or 20)
        trade_can_greenlight = bool(
            trade_status == "FINAL30_TRADE_DATA_READY"
            and trade_ready_count >= trade_threshold
            and not (trade_proof.get("exact_blocker") or trade.get("blocker"))
        )
        session_active = canonical_paper_session_active()
        evidence = StartupEvidence(
            trading_date=datetime.now(IST).date().isoformat(),
            market_phase="OPEN" if cal.get("market_open") else str(cal.get("calendar_status") or "PRE_MARKET"),
            market_open=bool(cal.get("market_open")),
            trading_mode=str(getattr(cfg, "trading_mode", "PAPER")).upper(),
            live_not_allowed=_paper_safe(cfg),
            live_order_enabled=bool(getattr(cfg, "dhan_live_order_enabled", False)),
            allow_live_trading=bool(getattr(cfg, "allow_live_trading", False)),
            provider_status=provider.get("provider_status"),
            provider_readiness_state=provider.get("provider_readiness_state"),
            provider_error_summary=provider.get("provider_error_summary") or trade.get("exact_blocker"),
            provider_cooldown_active=bool(provider.get("cooldown_active")),
            provider_next_retry_time=provider.get("next_retry_time"),
            fresh_ltp_count=int(provider.get("fresh_ltp_count") or 0),
            missing_ltp_count=int(provider.get("missing_ltp_count") or 0),
            stale_ltp_count=int(provider.get("stale_ltp_count") or 0),
            fresh_candle_count=int(provider.get("fresh_candle_count") or 0),
            missing_candle_count=int(trade.get("missing_candle_count") or provider.get("missing_candle_count") or provider.get("candle_missing_count") or 0),
            stale_candle_count=int(trade.get("stale_candle_count") or provider.get("stale_candle_count") or 0),
            final30_lock_status=str(lock.get("final_30_lock_status") or "UNKNOWN").upper(),
            final30_source_mode="CURRENT_SNAPSHOT",
            final30_freshness_class="CURRENT",
            final30_current_vs_historical="CURRENT_TRADING_DAY_TRUTH",
            final30_can_greenlight_today=trade_can_greenlight,
            final30_count=int(lock.get("final_30_count") or len(symbols) or 0),
            final30_symbols=[str(s).upper() for s in list(symbols)[:30]],
            verified_snapshot_status=trade_status,
            trade_data_ready_count=trade_ready_count,
            threshold=trade_threshold,
            trade_data_status=trade_status,
            trade_data_blocker=trade_proof.get("exact_blocker") or trade.get("blocker"),
            open_positions=int(open_positions_count or 0),
            paper_session_state="RUNNING" if session_active else "STOPPED",
            paper_session_source_mode="CURRENT_SNAPSHOT",
            paper_session_freshness_class="CURRENT",
            paper_session_current_vs_historical="CURRENT_SESSION_EVIDENCE",
            paper_session_stale_reason=None,
            paper_session_process_active_now=bool(session_active),
        )
        return startup_decision_to_dict(decide_startup_state(evidence))
    except Exception as exc:
        return {
            "state": "STARTUP_COORDINATOR_UNAVAILABLE",
            "error": type(exc).__name__,
            "reason": str(exc)[:160],
        }


def _hard_provider_wait(provider: dict[str, Any]) -> bool:
    state = str(provider.get("provider_readiness_state") or "").upper()
    status = str(provider.get("provider_status") or "").upper()
    return bool(
        provider.get("cooldown_active")
        or state in {"PROVIDER_AUTH_FAILED", "PROVIDER_RATE_LIMITED"}
        or status in {"DHAN_TOKEN_UNAUTHORIZED", "RATE_LIMITED", "PROVIDER_COOLDOWN_ACTIVE"}
    )


def _final30_symbols_from_lock(lock: dict[str, Any]) -> list[str]:
    raw = lock.get("final_30_symbols") or lock.get("symbols") or []
    symbols: list[str] = []
    seen: set[str] = set()
    for item in raw:
        symbol = str(item or "").upper().strip()
        if symbol and symbol not in seen:
            symbols.append(symbol)
            seen.add(symbol)
        if len(symbols) >= 30:
            break
    return symbols


def _trade_data_ready(row: dict[str, Any]) -> bool:
    return (
        str(row.get("final30_trade_data_status") or "").upper() == "FINAL30_TRADE_DATA_READY"
        and not row.get("exact_blocker")
    )


def _post_repair_readiness_snapshot() -> dict[str, Any]:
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


def _run_final30_trade_data_repair_if_needed(
    cfg: Any,
    resolved_lock: dict[str, Any],
    provider: dict[str, Any],
) -> dict[str, Any]:
    symbols = _final30_symbols_from_lock(resolved_lock)
    if resolved_lock.get("final_30_lock_status") != "LOCKED" or not symbols:
        return {
            "ready": False,
            "status": "FINAL30_NOT_LOCKED",
            "blocker": "FINAL30_LOCK_OR_SYMBOLS_MISSING",
            "symbols_checked_count": len(symbols),
            "full_scan_used": False,
        }
    if _hard_provider_wait(provider):
        return {
            "ready": False,
            "status": "TRUE_EXTERNAL_PROVIDER_BLOCKER",
            "blocker": provider.get("provider_readiness_state") or provider.get("provider_status"),
            "provider_readiness_state": provider.get("provider_readiness_state"),
            "next_retry_time": provider.get("next_retry_time"),
            "symbols_checked_count": len(symbols),
            "full_scan_used": False,
        }
    try:
        from app.final30_hydration import final30_trade_data_preflight, hydrate_or_replace_final30

        preflight = final30_trade_data_preflight(symbols, cfg)
        if _trade_data_ready(preflight):
            return {
                "ready": True,
                "status": "FINAL30_TRADE_DATA_READY",
                "blocker": None,
                "preflight": preflight,
                "hydration_run": None,
                "symbols_checked_count": len(symbols),
                "full_scan_used": False,
            }
        hydration = hydrate_or_replace_final30(cfg, no_heal=False)
        postflight = final30_trade_data_preflight(symbols, cfg)
        post_repair_readiness = _post_repair_readiness_snapshot()
        ready = _trade_data_ready(postflight)
        return {
            "ready": ready,
            "status": "FINAL30_TRADE_DATA_READY" if ready else (
                postflight.get("exact_blocker")
                or postflight.get("final30_trade_data_status")
                or hydration.get("status")
                or "FINAL30_TRADE_DATA_NOT_READY"
            ),
            "blocker": None if ready else (postflight.get("exact_blocker") or hydration.get("next_data_action")),
            "preflight": preflight,
            "hydration_run": hydration,
            "postflight": postflight,
            "post_repair_readiness": post_repair_readiness,
            "symbols_checked_count": len(symbols),
            "full_scan_used": False,
            "next_data_action": postflight.get("next_data_action") or hydration.get("next_data_action"),
        }
    except Exception as exc:
        return {
            "ready": False,
            "status": "FINAL30_TRADE_DATA_REPAIR_FAILED",
            "blocker": type(exc).__name__,
            "reason": str(exc)[:160],
            "symbols_checked_count": len(symbols),
            "full_scan_used": False,
        }


def supervisor_once(args: argparse.Namespace) -> dict[str, Any]:
    cfg = load_config()
    if not _paper_safe(cfg):
        return _emit(
            "BLOCKED_DUE_TO_SAFETY",
            status="FAIL_CLOSED",
            live_order_enabled=bool(getattr(cfg, "dhan_live_order_enabled", False)),
            allow_live_trading=bool(getattr(cfg, "allow_live_trading", False)),
            next_safe_command="nse-preflight",
        )
    cal = calendar_status(getattr(cfg, "dhan_exchange_segment", "NSE_EQ"))
    if not cal.get("market_open"):
        if str(cal.get("calendar_status") or "").upper() in {"MARKET_CLOSED", "POST_MARKET", "OUTSIDE_SESSION"}:
            protection = _paper_child_shutdown_state()
            if protection.get("clean_close_shutdown_allowed"):
                child_shutdown = _coordinate_paper_child_shutdown()
                return _emit(
                    "SESSION_CLOSED_CLEAN",
                    status="SESSION_CLOSED_CLEAN",
                    market_open=False,
                    calendar_status=cal.get("calendar_status"),
                    next_safe_command="NO_NEW_ENTRIES_SESSION_CLOSED",
                    paper_child_shutdown=child_shutdown,
                    **protection,
                )
            return _emit(
                "SESSION_CLOSE_PROTECTION_ACTIVE",
                status="SESSION_CLOSE_PROTECTION_ACTIVE",
                market_open=False,
                calendar_status=cal.get("calendar_status"),
                next_safe_command="MONITOR_POSITIONS_AND_PENDING_EXITS",
                paper_child_shutdown={
                    "status": "DEFERRED_POSITION_PROTECTION_REQUIRED",
                    "shutdown_requested": False,
                    "duplicate_session_created": False,
                },
                **protection,
            )
        premarket = prepare_market_data_before_open(cal)
        return _emit(
            "PREOPEN_WAIT",
            status="SAFE_BUT_WAITING_FOR_MARKET_OPEN",
            market_open=False,
            calendar_status=cal.get("calendar_status"),
            premarket_preparation=premarket,
            next_safe_command="nse-paper-watch --once",
        )
    _emit("MARKET_OPEN_DETECTED", status="MARKET_OPEN", market_open=True)
    cleanup = cleanup_legacy_runtime()
    if cleanup.get("cleanup_result") in {"RED_ESCALATE", "BLACK_HALT"}:
        return _emit(
            "BLOCKED_DUE_TO_LEGACY_RUNTIME",
            status="FAIL_CLOSED_MANUAL_ACTION_REQUIRED",
            legacy_runtime_cleanup=cleanup,
            next_safe_command=cleanup.get("next_operator_command") or "nse-auto-healer --status",
        )
    duplicate = duplicate_session_blocker()
    if duplicate.get("duplicate_session_blocked"):
        return _emit("BLOCKED_DUE_TO_SESSION_TMUX", status="FAIL_CLOSED_MANUAL_ACTION_REQUIRED", **duplicate)
    today = datetime.now(IST).date().isoformat()
    stale_open = stale_open_intraday_positions(today)
    open_positions = open_paper_positions()
    session_restart: dict[str, Any] = _initial_session_start_state(duplicate)
    if stale_open.get("count"):
        session_restart = {
            **session_restart,
            "status": "PAPER_SESSION_NOT_STARTED_STALE_OPEN_POSITIONS",
            "restart_reason": "STALE_OPEN_POSITIONS_BLOCK_RESTART",
        }
    elif open_positions:
        session_restart = {
            **session_restart,
            "status": "PAPER_SESSION_NOT_STARTED_OPEN_POSITIONS_PRESENT",
            "restart_reason": "OPEN_POSITIONS_BLOCK_RESTART",
        }
    symbols = [str(s).upper() for s in getattr(cfg, "symbols", [])][: int(getattr(cfg, "data_warmup_max_symbols_startup", 6) or 6)]
    warmup = warmup_market_data(symbols, cfg, force=False, mode="core_only") if symbols else {"status": "NO_SYMBOLS_CONFIGURED"}
    provider = provider_readiness_state(cfg)
    active_attempt: dict[str, Any] | None = None
    if not provider_usable_for_validation(provider.get("provider_readiness_state")):
        active_attempt = build_active_universe(cfg)
        provider = provider_readiness_state(cfg)
    if not provider_usable_for_validation(provider.get("provider_readiness_state")):
        coordinator = _coordinator_from_supervisor_context(
            cfg=cfg,
            cal=cal,
            provider=provider,
            lock={},
            open_positions_count=len(open_positions),
        )
        return _emit(
            "MARKET_OPEN_BUT_PROVIDER_NOT_READY",
            status="BLOCKED_DUE_TO_DATA",
            warmup_status=warmup.get("status"),
            active_universe_attempt=active_attempt,
            paper_session_restart=session_restart,
            canonical_session_restarted=session_restart.get("canonical_session_restarted"),
            restart_reason=session_restart.get("restart_reason"),
            duplicate_session_blocked=session_restart.get("duplicate_session_blocked"),
            startup_coordinator=coordinator,
            **provider,
            next_safe_command="nse-market-open-validation --paper --hydrate-and-validate",
        )
    lock = final_30_lock_status()
    if lock.get("final_30_lock_status") != "LOCKED":
        active = active_attempt or build_active_universe(cfg)
        provider = provider_readiness_state(cfg)
        candle_repair = _run_bounded_candle_repair_if_needed(cfg, provider, active)
        if candle_repair:
            provider = provider_readiness_state(cfg)
            active = build_active_universe(cfg)
            lock = final_30_lock_status()
        _emit(
            "ADAPTIVE_ACTIVE_UNIVERSE_RUNNING",
            status="ADAPTIVE_DISCOVERY_RUNNING",
            full_scan_used=False,
            full_scan_allowed=False,
            active_universe_count=active.get("active_universe_count"),
            live_symbols_checked_count=active.get("live_symbols_checked_count"),
            avoided_full_scan_count=active.get("avoided_full_scan_count"),
            api_budget_status=(active.get("api_budget") or {}).get("api_budget_status"),
            paper_session_restart=session_restart,
            bounded_candle_repair=candle_repair,
            **provider,
        )
    resolved_lock = (lock.get("lock") or lock) if isinstance(lock, dict) else {}
    if resolved_lock.get("final_30_lock_status") != "LOCKED":
        coordinator = _coordinator_from_supervisor_context(
            cfg=cfg,
            cal=cal,
            provider=provider,
            lock=resolved_lock,
            open_positions_count=len(open_positions),
        )
        return _emit(
            "FINAL30_MISSING",
            status="BLOCKED_DUE_TO_FINAL30",
            final_30_lock=lock,
            adaptive_universe=adaptive_status(cfg),
            provider_status=provider.get("provider_readiness_state"),
            next_retry_time=provider.get("next_retry_time"),
            paper_session_restart=session_restart,
            canonical_session_restarted=session_restart.get("canonical_session_restarted"),
            restart_reason=session_restart.get("restart_reason"),
            duplicate_session_blocked=session_restart.get("duplicate_session_blocked"),
            startup_coordinator=coordinator,
            next_safe_command="nse-market-open-validation --paper --hydrate-and-validate",
        )
    _emit("FINAL30_LOCKED", status="FINAL30_LOCKED", final_30_count=resolved_lock.get("final_30_count"))
    final30_trade_data = _run_final30_trade_data_repair_if_needed(cfg, resolved_lock, provider)
    if final30_trade_data.get("hydration_run"):
        provider = provider_readiness_state(cfg)
    coordinator = _coordinator_from_supervisor_context(
        cfg=cfg,
        cal=cal,
        provider=provider,
        lock=resolved_lock,
        final30_trade_data=final30_trade_data,
        open_positions_count=len(open_positions),
    )
    if not final30_trade_data.get("ready"):
        return _emit(
            "FINAL30_TRADE_DATA_NOT_READY",
            status="BLOCKED_DUE_TO_FINAL30_TRADE_DATA",
            final_30_count=resolved_lock.get("final_30_count"),
            runtime_scan_symbols_count=resolved_lock.get("runtime_scan_symbols_count"),
            final30_trade_data=final30_trade_data,
            paper_session_restart=session_restart,
            canonical_session_restarted=session_restart.get("canonical_session_restarted"),
            restart_reason=session_restart.get("restart_reason"),
            duplicate_session_blocked=session_restart.get("duplicate_session_blocked"),
            provider_status=provider.get("provider_readiness_state"),
            next_retry_time=provider.get("next_retry_time"),
            startup_coordinator=coordinator,
            next_safe_command="nse-market-open-validation --paper --hydrate-and-validate",
        )
    can_transition = bool(
        coordinator.get("can_start_session")
        or coordinator.get("can_resume_session")
        or str(coordinator.get("state") or "").upper() in {"SESSION_RUNNING", "PAPER_SESSION_RUNNING"}
    )
    if not can_transition and not canonical_paper_session_active():
        return _emit(
            "CANONICAL_STARTUP_GATE_BLOCKED",
            status="PAPER_SESSION_NOT_STARTED_CANONICAL_GATE",
            final_30_count=resolved_lock.get("final_30_count"),
            runtime_scan_symbols_count=resolved_lock.get("runtime_scan_symbols_count"),
            final30_trade_data=final30_trade_data,
            startup_coordinator=coordinator,
            provider_status=provider.get("provider_readiness_state"),
            next_safe_command=coordinator.get("next_action") or "WAIT_FOR_CANONICAL_STARTUP_TRANSITION",
        )
    auto = _arm_date_scoped_paper_auto_approval(cfg, resolved_lock, provider, coordinator)
    if session_restart.get("status") in {"PAPER_SESSION_NOT_STARTED_STALE_OPEN_POSITIONS", "PAPER_SESSION_NOT_STARTED_OPEN_POSITIONS_PRESENT"}:
        started = session_restart
    elif session_restart.get("status") in {"PAPER_SESSION_START_REQUESTED", "PAPER_SESSION_ALREADY_RUNNING"}:
        started = session_restart
    elif not canonical_paper_session_active():
        started = start_paper_session()
    else:
        started = {"status": "PAPER_SESSION_ALREADY_RUNNING"}
    phase = "PAPER_SESSION_RUNNING" if started.get("status") in {"PAPER_SESSION_START_REQUESTED", "PAPER_SESSION_ALREADY_RUNNING"} else "BLOCKED_DUE_TO_SESSION_TMUX"
    return _emit(
        phase,
        status=started.get("status"),
        paper_session=started,
        paper_auto_approval=auto,
        adaptive_universe=adaptive_status(cfg),
        final_30_count=resolved_lock.get("final_30_count"),
        runtime_scan_symbols_count=resolved_lock.get("runtime_scan_symbols_count"),
        final30_trade_data=final30_trade_data,
        startup_coordinator=coordinator,
        next_safe_command="nse-market-open-validation --paper --hydrate-and-validate",
    )


def _supervisor_heartbeat_interval_seconds(ttl_seconds: float) -> float:
    """Renew well before expiry while remaining fast enough for deterministic tests."""
    ttl = max(0.15, float(ttl_seconds))
    return max(0.05, min(30.0, ttl / 3.0))


def _supervisor_heartbeat_worker(
    *,
    stop_event,
    lost_event,
    state: dict[str, object],
    generation: int,
    pid: int,
    heartbeat_fn,
    interval_seconds: float,
) -> None:
    """Maintain supervisor authority independently of blocking startup/provider work.

    The supervisor's main thread is allowed to spend multiple minutes inside
    discovery, provider hydration, candle repair, validation, or startup
    coordination.  Lease liveness therefore cannot depend on that thread
    returning to the outer loop.

    Any heartbeat failure is fail-closed: authority is marked lost and the
    main loop refuses further supervisory progress once control returns.
    """
    while not stop_event.wait(interval_seconds):
        try:
            result = heartbeat_fn(
                generation=generation,
                pid=pid,
            )
        except Exception as exc:
            state["status"] = (
                "SUPERVISOR_HEARTBEAT_EXCEPTION:"
                f"{type(exc).__name__}"
            )
            lost_event.set()
            return

        if not result.get("ok"):
            state["status"] = str(
                result.get("status")
                or "SUPERVISOR_HEARTBEAT_FAILED"
            )
            lost_event.set()
            return


def run_supervisor(args: argparse.Namespace) -> int:
    global _SUPERVISOR_GENERATION

    import threading

    from app.runtime_lifecycle_coordinator import (
        SUPERVISOR_LEASE_TTL_SECONDS,
        claim_supervisor_authority,
        heartbeat_supervisor_authority,
        release_supervisor_authority,
    )

    pid = os.getpid()

    claim = claim_supervisor_authority(pid=pid)

    if not claim.get("ok"):
        _emit(
            "SUPERVISOR_AUTHORITY_BLOCKED",
            status=claim.get("status"),
        )
        return 1

    _SUPERVISOR_GENERATION = int(
        (claim.get("lease") or {}).get("generation") or 0
    )

    # Prove authority once before background maintenance begins.
    initial_heartbeat = heartbeat_supervisor_authority(
        generation=_SUPERVISOR_GENERATION,
        pid=pid,
    )

    if not initial_heartbeat.get("ok"):
        _emit(
            "SUPERVISOR_AUTHORITY_LOST",
            status=initial_heartbeat.get("status"),
        )
        _SUPERVISOR_GENERATION = None
        return 1

    heartbeat_stop = threading.Event()
    authority_lost = threading.Event()
    heartbeat_state: dict[str, object] = {}

    heartbeat_interval = _supervisor_heartbeat_interval_seconds(
        SUPERVISOR_LEASE_TTL_SECONDS
    )

    heartbeat_thread = threading.Thread(
        target=_supervisor_heartbeat_worker,
        kwargs={
            "stop_event": heartbeat_stop,
            "lost_event": authority_lost,
            "state": heartbeat_state,
            "generation": _SUPERVISOR_GENERATION,
            "pid": pid,
            "heartbeat_fn": heartbeat_supervisor_authority,
            "interval_seconds": heartbeat_interval,
        },
        name="nse-supervisor-lease-heartbeat",
        daemon=True,
    )

    heartbeat_thread.start()

    try:
        while True:
            if authority_lost.is_set():
                _emit(
                    "SUPERVISOR_AUTHORITY_LOST",
                    status=heartbeat_state.get(
                        "status",
                        "SUPERVISOR_HEARTBEAT_FAILED",
                    ),
                )
                return 1

            # This call may legitimately block for multiple minutes.
            # The dedicated lease keeper continues renewing authority.
            out = supervisor_once(args)

            if authority_lost.is_set():
                _emit(
                    "SUPERVISOR_AUTHORITY_LOST",
                    status=heartbeat_state.get(
                        "status",
                        "SUPERVISOR_HEARTBEAT_FAILED",
                    ),
                )
                return 1

            if args.once or out.get("phase") in {
                "BLOCKED_DUE_TO_SAFETY",
                "SESSION_CLOSED_CLEAN",
            }:
                return (
                    0
                    if out.get("phase")
                    in {
                        "PAPER_SESSION_RUNNING",
                        "SESSION_CLOSED_CLEAN",
                    }
                    else 1
                )

            if out.get("phase") == "PREOPEN_WAIT":
                sleep_for = args.preopen_sleep_seconds
            elif out.get("phase") == "PAPER_SESSION_RUNNING":
                sleep_for = args.session_watch_seconds
            else:
                sleep_for = args.retry_sleep_seconds

            # Wake immediately if lease ownership is lost.
            if authority_lost.wait(max(1, int(sleep_for))):
                _emit(
                    "SUPERVISOR_AUTHORITY_LOST",
                    status=heartbeat_state.get(
                        "status",
                        "SUPERVISOR_HEARTBEAT_FAILED",
                    ),
                )
                return 1

    finally:
        heartbeat_stop.set()

        heartbeat_thread.join(
            timeout=max(1.0, heartbeat_interval * 2.0)
        )

        if _SUPERVISOR_GENERATION:
            release_supervisor_authority(
                generation=_SUPERVISOR_GENERATION,
                reason="supervisor_exit",
                pid=pid,
            )

        _SUPERVISOR_GENERATION = None


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Persistent PAPER market-open startup supervisor.")
    parser.add_argument("--paper", action="store_true", help="Required paper-mode marker.")
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--preopen-sleep-seconds", type=int, default=30)
    parser.add_argument("--retry-sleep-seconds", type=int, default=45)
    parser.add_argument("--session-watch-seconds", type=int, default=60)
    parser.add_argument("--discovery-timeout-seconds", type=int, default=300)
    parser.add_argument("--sleep-cap-seconds", type=int, default=30)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if not args.paper:
        print(json.dumps({"status": "FAIL_CLOSED", "reason": "PAPER_FLAG_REQUIRED"}))
        return 2
    return run_supervisor(args)


if __name__ == "__main__":
    raise SystemExit(main())
