from __future__ import annotations

from datetime import datetime, time
from typing import Any
from zoneinfo import ZoneInfo

from app.config import load_config
from app.exchange_calendar import calendar_status
from app.final30_guard import final30_snapshot
from app.health_model import DayState
from app.position_monitor import fast_monitor_health, open_paper_positions
from app.provider_readiness import provider_snapshot, provider_usable_for_validation
from app.session_registry import session_snapshot
from app.state_guard import live_safety_flags, runtime_state_snapshot
from app.storage import read_json
from app.paper_auto_approval_state import canonical_paper_auto_approval
from app.universe_discovery import discovery_progress, final_30_payload
from app.adaptive_universe import adaptive_status
from app.dhan_auth import token_expiry_status
from app.dhan_live_tick_adapter import websocket_dependency_present
from app.final30_hydration import final30_trade_data_preflight

IST = ZoneInfo("Asia/Kolkata")


def _parse_hhmm(raw: Any, default: time) -> time:
    try:
        hh, mm = str(raw).split(":", 1)
        return time(int(hh), int(mm), tzinfo=IST)
    except Exception:
        return default


def _paper_auto_policy(
    cfg: Any,
    *,
    market_open: bool,
    session: dict[str, Any],
    open_positions_count: int,
) -> dict[str, Any]:
    return canonical_paper_auto_approval(
        cfg,
        market_open=market_open,
        session_active=bool(session.get("canonical_paper_session_active")),
        session_status=session.get("paper_session_status"),
        open_positions_count=open_positions_count,
    )


def _dhan_runtime_dependencies(cfg: Any) -> dict[str, Any]:
    expiry = token_expiry_status(getattr(cfg, "dhan_access_token", None))
    return {
        "token_expiry_status": expiry.get("status") or "UNKNOWN",
        "token_seconds_to_expiry": expiry.get("seconds_to_expiry"),
        "websocket_dependency_present": bool(websocket_dependency_present()),
    }


def day_state_from_telemetry(t: dict[str, Any]) -> str:
    now_ist = datetime.now(IST)
    cfg = t["config"]
    no_entry = _parse_hhmm(getattr(cfg, "nse_no_new_entries_after_ist", "15:10"), time(15, 10, tzinfo=IST))
    force_exit = _parse_hhmm(getattr(cfg, "nse_force_exit_after_ist", "15:20"), time(15, 20, tzinfo=IST))
    if now_ist.timetz() >= force_exit and t["open_positions_count"] == 0 and not t["market_open"]:
        return DayState.SESSION_CLOSED_CLEAN.value
    if now_ist.timetz() >= force_exit:
        return DayState.EOD_FORCE_SQUAREOFF.value
    if now_ist.timetz() >= no_entry:
        return DayState.EOD_NO_NEW_ENTRIES.value
    if not t["market_open"]:
        return DayState.PREMARKET_ARMED.value if t["session"]["market_open_supervisor_active"] else DayState.WAIT_FOR_MARKET_OPEN.value
    if t["final30"]["final_30_lock_status"] != "LOCKED":
        progress = t.get("discovery") or {}
        if progress.get("discovery_complete"):
            return DayState.ADAPTIVE_UNIVERSE_DISCOVERY_COMPLETE.value
        return DayState.ADAPTIVE_UNIVERSE_DISCOVERY_RUNNING.value
    if t["final30"].get("exact_blocker") and str(t["provider"].get("provider_status") or "").upper() == "OK":
        return "FINAL30_DATA_PARTIAL"
    if not provider_usable_for_validation(t["provider"]["provider_readiness_state"]):
        return DayState.PROVIDER_WARMUP.value
    if not t["session"]["canonical_paper_session_active"]:
        return DayState.PAPER_SESSION_STARTING.value
    monitor = t["fast_monitor"]
    if monitor.get("monitor_blocking_new_entries"):
        return DayState.PAPER_SESSION_RUNNING.value
    if t["open_positions_count"] > 0:
        return DayState.PAPER_POSITION_MONITORING.value
    return DayState.PAPER_ORDER_READY.value


def collect_telemetry(*, simulate_market_open: bool = False) -> dict[str, Any]:
    cfg = load_config()
    now = datetime.now(IST)
    if simulate_market_open:
        provider = {
            "provider_readiness_state": "PROVIDER_FRESH_ENOUGH",
            "fresh_ltp_count": 30,
            "missing_ltp_count": 0,
            "stale_ltp_count": 0,
            "fresh_candle_count": 30,
            "missing_candle_count": 0,
            "stale_candle_count": 0,
            "cooldown_active": False,
            "next_retry_time": None,
            "tradable": True,
            "cache_is_tradable": False,
        }
        final30 = {"final_30_lock_status": "LOCKED", "final_30_count": 30, "final_30_health": "OK", "runtime_scan_symbols_count": 30, "guard_ok": True, "blockers": []}
        adaptive = {"universe_mode": "ADAPTIVE_DEFAULT", "progressive_lock_status": "FINAL30_LOCKED", "validated_symbol_count": 30, "full_scan_used": False, "full_scan_allowed": False}
        session = {"canonical_paper_session_active": True, "legacy_sessions_detected": [], "duplicate_sessions_detected": False, "market_open_supervisor_active": True, "paper_session_status": "SIMULATED_READY"}
        market = {"market_open": True, "calendar_status": "SIMULATED_MARKET_OPEN", "market_session_status": "SIMULATED_MARKET_OPEN"}
        monitor = {"fast_monitor_status": "NO_OPEN_POSITIONS", "monitor_blocking_new_entries": False, "fast_monitor_loop_interval_seconds": 2}
        state = {"state_file_health": "OK", "critical_state_blocked": False, "date_scope_status": "CURRENT_OR_UNDATED", "state_file_blockers": []}
        open_count = 0
    else:
        try:
            market = calendar_status(getattr(cfg, "dhan_exchange_segment", "NSE_EQ"))
        except Exception as exc:
            market = {"market_open": False, "calendar_status": "UNKNOWN_CALENDAR", "market_session_status": "UNKNOWN_CALENDAR", "error": str(exc)[:160]}
        provider = provider_snapshot(cfg)
        final30 = final30_snapshot()
        symbols = final30.get("final_30_symbols") or final30.get("symbols") or []
        if final30.get("final_30_lock_status") == "LOCKED" and symbols:
            try:
                trade_data = final30_trade_data_preflight(symbols, cfg)
                final30 = {
                    **final30,
                    "trade_data_preflight": trade_data,
                    "final30_trade_data_status": trade_data.get("final30_trade_data_status"),
                    "trade_data_ready_count": trade_data.get("trade_data_ready_count"),
                    "min_trade_ready_final30": trade_data.get("min_trade_ready_final30"),
                    "missing_candle_count": trade_data.get("missing_candle_count"),
                    "stale_candle_count": trade_data.get("stale_candle_count"),
                    "hydration_pending_count": trade_data.get("hydration_pending_count"),
                    "replacement_required_count": trade_data.get("replacement_required_count"),
                    "bad_symbols": trade_data.get("bad_symbols"),
                    "exact_blocker": trade_data.get("exact_blocker"),
                    "next_data_action": trade_data.get("next_data_action"),
                }
            except Exception:
                pass
        adaptive = adaptive_status(cfg)
        session = session_snapshot()
        monitor = fast_monitor_health(market_open=bool(market.get("market_open")))
        state = runtime_state_snapshot()
        open_count = len(open_paper_positions())
    discovery = discovery_progress() or {}
    final_payload = final_30_payload(ignore_lock=True) or {}
    telemetry = {
        "timestamp": now.isoformat(),
        "current_ist_time": now.strftime("%Y-%m-%d %H:%M:%S %Z"),
        "config": cfg,
        "market_open": bool(market.get("market_open")),
        "market": market,
        "provider": provider,
        "final30": final30,
        "adaptive_universe": adaptive,
        "discovery": {
            **discovery,
            "candidate_pool_count": discovery.get("partial_candidate_count") or final_payload.get("candidate_pool_count"),
            "selected_candidates_count": final_payload.get("final_30_count"),
            "top_rejection_reasons": final_payload.get("top_rejection_reasons"),
        },
        "session": session,
        "fast_monitor": monitor,
        "open_positions_count": open_count,
        "paper_auto_approval": _paper_auto_policy(
            cfg,
            market_open=bool(market.get("market_open")),
            session=session,
            open_positions_count=open_count,
        ),
        "dhan_runtime_dependencies": _dhan_runtime_dependencies(cfg),
        "state": state,
        "safety": live_safety_flags(cfg),
        "simulation": simulate_market_open,
    }
    telemetry["day_state"] = DayState.PAPER_ORDER_READY.value if simulate_market_open else day_state_from_telemetry(telemetry)
    telemetry.pop("config", None)
    return telemetry
