from __future__ import annotations

import os
import threading
import time
from datetime import datetime, timezone
from typing import Any

from app.config import load_config
from app.dhan_live_tick_adapter import DhanLiveTickAdapter, sanitize_dhan_diagnostic
from app.exchange_calendar import calendar_status
from app.open_position_tick_feed import OpenPositionTickFeedEngine, active_tick_feed_enabled
from app.position_manager import update_positions
from app.position_transition_owner import (
    DEFAULT_MONITOR_LEASE_TTL_SECONDS,
    MonitorOwnershipError,
    acquire_monitor_lease,
    current_monitor_owner_id,
    heartbeat_monitor_lease,
    monitor_owner_status,
    release_monitor_owner_if_safe,
)
from app.storage import read_json, write_json
from app.symbol_ltp_freshness import evaluate_symbol_ltp_freshness

HEARTBEAT_FILE = "position_monitor_heartbeat.json"
DEFAULT_LOOP_INTERVAL_SECONDS = 2.0
FAST_LOOP_INTERVAL_SECONDS = 0.5
STALE_HEARTBEAT_SECONDS = 5
OPEN_POSITION_LTP_REFRESH_AFTER_SECONDS = 120

_STOP_EVENT = threading.Event()
_THREAD: threading.Thread | None = None


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _parse_dt(raw: Any) -> datetime | None:
    if not raw:
        return None
    try:
        parsed = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    except Exception:
        return None


def _heartbeat_age_seconds(heartbeat: dict[str, Any]) -> int | None:
    parsed = _parse_dt(heartbeat.get("timestamp") or heartbeat.get("last_check_at"))
    if parsed is None:
        return None
    return max(0, int((datetime.now(timezone.utc) - parsed).total_seconds()))


def open_paper_positions() -> list[dict[str, Any]]:
    # JSON is only a compatibility projection after canonical activation.
    # Projection divergence must not make an OPEN/EXIT_PENDING position vanish
    # from exit monitoring.
    try:
        from app.canonical_execution_store import canonical_operational_snapshot

        snapshot = canonical_operational_snapshot()
        if snapshot is not None:
            return [
                row for row in snapshot.get("positions", [])
                if isinstance(row, dict)
                and str(row.get("mode", "PAPER")).upper() == "PAPER"
                and str(row.get("status", "")).upper() in {"OPEN", "EXIT_PENDING"}
            ]
    except Exception:
        # Canonical claimed but unavailable is fail closed: never fall back to
        # a potentially stale projection for an economic control decision.
        return []
    positions = read_json("positions.json", []) or []
    if not isinstance(positions, list):
        return []
    return [
        pos
        for pos in positions
        if isinstance(pos, dict)
        and str(pos.get("mode", "PAPER")).upper() == "PAPER"
        and str(pos.get("status", "")).upper() == "OPEN"
    ]


def _cached_prices() -> dict[str, Any]:
    cache = read_json("dhan_ltp_cache.json", {}) or {}
    prices = cache.get("prices", {}) if isinstance(cache, dict) else {}
    return prices if isinstance(prices, dict) else {}


def _open_position_ltp_refresh_needed(symbols: list[str], required_symbols: list[str] | None = None) -> bool:
    if not symbols:
        return False
    required = required_symbols or symbols
    cache = read_json("dhan_ltp_cache.json", {}) or {}
    for symbol in required:
        freshness = evaluate_symbol_ltp_freshness(
            str(symbol or "").upper(),
            cache if isinstance(cache, dict) else {},
            ttl_seconds=OPEN_POSITION_LTP_REFRESH_AFTER_SECONDS,
        )
        if not freshness.get("fresh"):
            return True
    return False


def _bounded_ltp_refresh_symbols(open_symbols: list[str]) -> list[str]:
    symbols: list[str] = []
    for symbol in open_symbols:
        normalized = str(symbol or "").upper().strip()
        if normalized and normalized not in symbols:
            symbols.append(normalized)
    lock = read_json("final_30_today.json", {}) or {}
    locked = lock.get("final_30_symbols") or lock.get("symbols") if isinstance(lock, dict) else []
    if isinstance(locked, list):
        for symbol in locked:
            normalized = str(symbol or "").upper().strip()
            if normalized and normalized not in symbols:
                symbols.append(normalized)
    return symbols[:40]


def _refresh_open_position_ltp(symbols: list[str]) -> dict[str, Any]:
    refresh_symbols = _bounded_ltp_refresh_symbols(symbols)
    if not _open_position_ltp_refresh_needed(symbols, refresh_symbols):
        return {"status": "NOT_NEEDED", "requested_symbols_count": 0}
    try:
        from app.dhan_market_data import get_dhan_ltp_snapshot

        cfg = load_config()
        out = get_dhan_ltp_snapshot(refresh_symbols, cfg, force_refresh=True)
        return {
            "status": out.get("provider_status") or out.get("status") or "UNKNOWN",
            "requested_symbols_count": len(refresh_symbols),
            "returned_symbols_count": out.get("returned_symbols_count"),
            "cache_age_seconds": out.get("cache_age_seconds"),
            "provider_failure_reason": out.get("provider_failure_reason"),
        }
    except Exception as exc:
        return {
            "status": "OPEN_POSITION_LTP_REFRESH_FAILED",
            "requested_symbols_count": len(refresh_symbols),
            "provider_failure_reason": str(exc)[:160],
        }


def _target_evaluation_interval_seconds(value: float | int | str | None = None, *, open_positions_count: int | None = None) -> float:
    if open_positions_count is not None and int(open_positions_count or 0) > 0:
        return FAST_LOOP_INTERVAL_SECONDS
    raw = value
    if raw is None:
        import os

        raw = os.getenv("ACTIVE_POSITION_TARGET_EVALUATION_SECONDS", str(DEFAULT_LOOP_INTERVAL_SECONDS))
    try:
        return max(0.5, float(raw or DEFAULT_LOOP_INTERVAL_SECONDS))
    except Exception:
        return DEFAULT_LOOP_INTERVAL_SECONDS


def _timestamp_age_seconds(raw: Any) -> float | None:
    parsed = _parse_dt(raw)
    if parsed is None:
        return None
    return max(0.0, round((datetime.now(timezone.utc) - parsed).total_seconds(), 3))


def _open_position_symbols(positions: list[dict[str, Any]] | None = None) -> list[str]:
    rows = positions if positions is not None else open_paper_positions()
    symbols: list[str] = []
    seen: set[str] = set()
    for pos in rows:
        symbol = str(pos.get("symbol") or "").upper()
        if symbol and symbol not in seen:
            symbols.append(symbol)
            seen.add(symbol)
    return symbols


def _position_price_summary(positions: list[dict[str, Any]]) -> dict[str, Any]:
    symbols = _open_position_symbols(positions)
    rows: list[dict[str, Any]] = []
    stale_symbols: list[str] = []
    latest_sl_check_at = None
    latest_status = None
    latest_source = None
    for pos in positions:
        symbol = str(pos.get("symbol") or "").upper()
        ts = pos.get("active_tick_timestamp") or pos.get("active_rest_fallback_timestamp") or pos.get("ltp_timestamp") or pos.get("candle_timestamp")
        ltp_fresh = bool(pos.get("active_tick_fresh") or pos.get("active_rest_fallback_fresh") or pos.get("ltp_fresh"))
        price_source_fresh = bool(pos.get("price_source_fresh"))
        row = {
            "symbol": symbol,
            "latest_ltp": pos.get("latest_ltp") or pos.get("current_price") or pos.get("ltp_at_breach"),
            "ltp_timestamp": ts,
            "ltp_age_seconds": _timestamp_age_seconds(ts),
            "ltp_fresh": ltp_fresh,
            "ltp_freshness_reason": pos.get("ltp_freshness_reason"),
            "price_source": pos.get("last_sl_check_source"),
            "price_source_fresh": price_source_fresh,
            "latest_sl_check_at": pos.get("last_sl_check_at"),
            "latest_sl_check_status": pos.get("last_sl_check_status"),
        }
        rows.append(row)
        if not ltp_fresh:
            stale_symbols.append(symbol)
        if pos.get("last_sl_check_at") and (latest_sl_check_at is None or str(pos.get("last_sl_check_at")) > str(latest_sl_check_at)):
            latest_sl_check_at = pos.get("last_sl_check_at")
            latest_status = pos.get("last_sl_check_status")
            latest_source = pos.get("last_sl_check_source")
    return {
        "open_position_symbols_monitored": symbols,
        "position_price_checks": rows,
        "ltp_fresh": bool(symbols) and not stale_symbols,
        "stale_ltp_symbols": stale_symbols,
        "latest_sl_check_at": latest_sl_check_at,
        "latest_sl_check_status": latest_status,
        "latest_sl_check_source": latest_source,
    }


def _monitor_status_for_open_positions(
    *,
    interval: float,
    summary: dict[str, Any],
    update_result: dict[str, Any] | None = None,
) -> tuple[str, bool, str | None]:
    update_result = update_result or {}
    if interval > FAST_LOOP_INTERVAL_SECONDS + 0.001:
        return "FAST_MONITOR_DHAN_RATE_LIMITED", True, "FAST_MONITOR_DHAN_RATE_LIMITED"
    rate_limited_statuses = {"RATE_LIMITED", "DHAN_RATE_LIMITED", "DHAN_COOLDOWN_ACTIVE", "DHAN_CANDLE_BUDGET_INSUFFICIENT"}
    refresh_status = str(update_result.get("dhan_ltp_refresh_status") or update_result.get("provider_status") or "").upper()
    if refresh_status in rate_limited_statuses:
        return "FAST_MONITOR_DHAN_RATE_LIMITED", True, "FAST_MONITOR_DHAN_RATE_LIMITED"
    if not summary.get("ltp_fresh"):
        return "FAST_MONITOR_PROVIDER_FAILED", True, "FAST_MONITOR_PROVIDER_FAILED"
    return "FAST_MONITOR_READY", False, None


def _maybe_sync_tick_feed() -> dict[str, Any]:
    try:
        return OpenPositionTickFeedEngine().sync_subscriptions()
    except Exception as exc:
        return {"started": False, "status": "ERROR", "error": str(exc)[:200]}


class _DhanWsRuntimeBridge:
    def __init__(self) -> None:
        self._adapter: DhanLiveTickAdapter | None = None
        self._engine: OpenPositionTickFeedEngine | None = None
        self._connected: bool = False

    def _truth(self, result: dict[str, Any]) -> dict[str, Any]:
        result.setdefault("runtime_subscription_wiring_done", bool(self._engine is not None))
        if self._adapter is not None:
            adapter_status = self._adapter.status_snapshot()
            reader_running = bool(adapter_status.get("reader_running"))
            result.setdefault("ws_receive_loop_done", reader_running)
            result.setdefault("reader_started_at", adapter_status.get("reader_started_at"))
            result.setdefault("last_message_at", adapter_status.get("last_message_at"))
            result.setdefault("received_count", adapter_status.get("received_count"))
            result.setdefault("parsed_tick_count", adapter_status.get("parsed_tick_count"))
            result.setdefault("reader_last_error", adapter_status.get("reader_last_error"))
            result.setdefault("reader_error_count", adapter_status.get("reader_error_count"))
            result.setdefault("production_1s_feed_active_now", reader_running)
            if self._adapter.enabled and self._adapter.status == "CONNECTED" and self._connected:
                result.setdefault("production_1s_feed_possible_when_enabled", "YES")
            else:
                result.setdefault("production_1s_feed_possible_when_enabled", "PARTIAL")
        else:
            result.setdefault("ws_receive_loop_done", False)
            result.setdefault("production_1s_feed_active_now", False)
            result.setdefault("production_1s_feed_possible_when_enabled", "PARTIAL")
        return result

    def _ensure_runtime(self) -> None:
        if self._adapter is None:
            self._adapter = DhanLiveTickAdapter()
        if self._engine is None:
            self._engine = OpenPositionTickFeedEngine(stream_client=self._adapter, enabled=True)
        if self._adapter is not None:
            self._adapter.tick_engine = self._engine

    def _stop_runtime(self) -> None:
        if self._adapter is not None:
            try:
                self._adapter.stop_reader()
            except Exception:
                pass
        if self._engine is not None:
            try:
                self._engine.stop()
            except Exception:
                pass
        if self._adapter is not None:
            try:
                self._adapter.stop()
            except Exception:
                pass
        self._connected = False

    def sync(self) -> dict[str, Any]:
        dhan_ws = os.getenv("ACTIVE_POSITION_DHAN_WS_ENABLED", "").strip().lower() in {"1", "true", "yes", "on"}
        if not (active_tick_feed_enabled() and dhan_ws):
            self._stop_runtime()
            return self._truth({"started": False, "status": "DISABLED", "real_feed_connected": False})
        self._ensure_runtime()
        assert self._engine is not None
        targets = self._engine.target_symbols()
        if not targets:
            result = self._engine.sync_subscriptions()
            if self._adapter is not None and self._adapter.client is not None:
                self._adapter.stop()
            self._connected = False
            result.update({"started": False, "status": "NO_OPEN_POSITIONS", "real_feed_connected": False})
            return self._truth(result)
        if not self._connected:
            try:
                assert self._adapter is not None
                cr = self._adapter.connect()
                if cr.get("status") == "CONNECTED":
                    self._connected = True
                else:
                    return self._truth(
                        {
                            "started": False,
                            "status": cr.get("status"),
                            "real_feed_connected": False,
                            "error": self._adapter.last_error,
                        }
                    )
            except Exception as exc:
                return self._truth(
                    {
                        "started": False,
                        "status": "ERROR",
                        "real_feed_connected": False,
                        "error": sanitize_dhan_diagnostic(exc),
                    }
                )
        elif self._adapter is not None and not self._adapter._credentials().present:
            self._stop_runtime()
            return self._truth(
                {
                    "started": False,
                    "status": "AUTH_MISSING",
                    "real_feed_connected": False,
                    "error": "DHAN_FEED_CREDENTIALS_MISSING",
                }
            )
        try:
            result = self._engine.sync_subscriptions()
            if (
                result.get("subscribed")
                and self._adapter is not None
                and not self._adapter.reader_running
                and self._adapter.status == "CONNECTED"
            ):
                self._adapter.start_reader()
            return self._truth(result)
        except Exception as exc:
            self._connected = False
            return self._truth(
                {
                    "started": False,
                    "status": "ERROR",
                    "real_feed_connected": False,
                    "error": sanitize_dhan_diagnostic(exc),
                }
            )


_DHAN_WS_BRIDGE = _DhanWsRuntimeBridge()


def _maybe_sync_dhan_ws_feed() -> dict[str, Any]:
    try:
        return _DHAN_WS_BRIDGE.sync()
    except Exception as exc:
        return {
            "started": False,
            "status": "ERROR",
            "real_feed_connected": False,
            "runtime_subscription_wiring_done": False,
            "ws_receive_loop_done": False,
            "production_1s_feed_active_now": False,
            "production_1s_feed_possible_when_enabled": "PARTIAL",
            "error": sanitize_dhan_diagnostic(exc),
        }


def _reset_dhan_ws_bridge() -> None:
    global _DHAN_WS_BRIDGE
    previous = _DHAN_WS_BRIDGE
    previous_adapter = getattr(previous, "_adapter", None)
    previous_reader = getattr(previous_adapter, "_reader_thread", None)
    previous._stop_runtime()
    if previous_reader is not None:
        previous_reader.join(timeout=3)
        if previous_reader.is_alive():
            raise RuntimeError("DHAN_WS_READER_SHUTDOWN_TIMEOUT")
    _DHAN_WS_BRIDGE = _DhanWsRuntimeBridge()


def write_heartbeat(
    *,
    monitor_active: bool,
    loop_interval_seconds: float,
    last_check_at: str | None = None,
    last_checked_positions_count: int = 0,
    open_positions_count: int | None = None,
    status: str | None = None,
    error: str | None = None,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    open_count = len(open_paper_positions()) if open_positions_count is None else int(open_positions_count)
    resolved_status = status or ("OK" if monitor_active and open_count else "NO_OPEN_POSITIONS")
    now = _utc_now()
    payload: dict[str, Any] = {
        "timestamp": now,
        "monitor_active": bool(monitor_active),
        "loop_interval_seconds": float(loop_interval_seconds),
        "last_check_at": last_check_at or now,
        "last_checked_positions_count": int(last_checked_positions_count),
        "open_positions_count": open_count,
        "status": resolved_status,
        "trading_mode": "PAPER",
        "real_broker_order_path_called": False,
        "credentials_printed": False,
    }
    if error:
        payload["error"] = str(error)[:200]
    if extra:
        payload.update(extra)
    write_json(HEARTBEAT_FILE, payload)
    return payload


def run_position_check(loop_interval_seconds: float = DEFAULT_LOOP_INTERVAL_SECONDS) -> dict[str, Any]:
    open_positions = open_paper_positions()
    interval = _target_evaluation_interval_seconds(loop_interval_seconds, open_positions_count=len(open_positions))
    symbols = _open_position_symbols(open_positions)
    lease = acquire_monitor_lease(
        owner_id=current_monitor_owner_id(),
        pid=os.getpid(),
        symbols=symbols,
        ttl_seconds=max(DEFAULT_MONITOR_LEASE_TTL_SECONDS, interval * 6),
    )
    if not lease.get("ok"):
        return write_heartbeat(
            monitor_active=False,
            loop_interval_seconds=interval,
            last_check_at=_utc_now(),
            last_checked_positions_count=len(open_positions),
            open_positions_count=len(open_positions),
            status="FAST_MONITOR_STALE",
            extra={
                "fast_monitor_alive": False,
                "monitor_blocking_new_entries": True,
                "monitor_block_reason": lease.get("status") or "MONITOR_OWNER_UNKNOWN",
                "monitor_owner_status": lease.get("status"),
                "monitor_owner_ok": False,
                "open_position_symbols_monitored": [],
            },
        )
    lease = heartbeat_monitor_lease(
        owner_id=current_monitor_owner_id(),
        pid=os.getpid(),
        generation=int(lease.get("generation") or 0),
        symbols=symbols,
        ttl_seconds=max(DEFAULT_MONITOR_LEASE_TTL_SECONDS, interval * 6),
    )
    tick_feed_status = _maybe_sync_tick_feed() if open_positions else {"started": False, "status": "NO_OPEN_POSITIONS"}
    dhan_ws_status = _maybe_sync_dhan_ws_feed()
    open_position_ltp_refresh = _refresh_open_position_ltp(symbols) if open_positions else {"status": "NOT_NEEDED", "requested_symbols_count": 0}
    cached_prices = _cached_prices()
    prices = {symbol: cached_prices.get(symbol) for symbol in symbols if cached_prices.get(symbol) is not None}
    last_check_at = _utc_now()
    checked_count = len(open_positions)
    update_result: dict[str, Any] = {}
    router_report = None
    router_error: Exception | None = None
    cfg = None
    if open_positions:
        try:
            from app.market_data_router import create_default_market_data_router

            cfg = load_config()
            router_report = create_default_market_data_router(cfg).build_report(
                symbols,
                include_candles=False,
            )
        except Exception as exc:
            router_error = exc
        exit_quotes = {
            row.symbol: row.exit_quote
            for row in (router_report.symbols if router_report is not None else [])
            if row.exit_quote is not None
        }
        update_result = update_positions(prices, exit_quotes=exit_quotes) or {}
        open_positions = open_paper_positions()
    price_summary = _position_price_summary(open_positions)
    protection: dict[str, Any] = {"status": "NO_OPEN_POSITIONS", "next_action": "NO_ACTION_REQUIRED"}
    auto_squareoff_result: dict[str, Any] | None = None
    if open_positions:
        try:
            from app.market_data_router import (
                evaluate_open_position_protection,
                market_data_router_report_to_dict,
            )

            if router_report is None:
                raise router_error or RuntimeError("ROUTER_REPORT_UNAVAILABLE")
            protection = evaluate_open_position_protection(
                open_positions,
                router_report,
                fast_monitor={
                    "fast_monitor_status": "FAST_MONITOR_READY",
                    "monitor_blocking_new_entries": False,
                },
                cfg=cfg,
            )
            protection["router_report"] = {
                key: value
                for key, value in market_data_router_report_to_dict(router_report).items()
                if key != "symbols"
            }
            if (
                protection.get("next_action") == "PAPER_STALE_MONITOR_SQUAREOFF"
                and protection.get("paper_auto_squareoff_enabled")
            ):
                from app.position_manager import force_close_open_paper_positions

                fresh_exit_quotes = {
                    row.symbol: row.exit_quote
                    for row in router_report.symbols
                    if row.exit_quote is not None
                    and row.exit_quote.use_allowed_for_normal_exit
                    and row.exit_quote.price is not None
                }
                auto_squareoff_result = force_close_open_paper_positions(
                    reason="PAPER_STALE_MONITOR_AUTO_SQUAREOFF",
                    exit_quotes=fresh_exit_quotes,
                )
                protection["auto_squareoff_attempted"] = True
                protection["auto_squareoff_result"] = auto_squareoff_result
                open_positions = open_paper_positions()
                price_summary = _position_price_summary(open_positions)
        except Exception as exc:
            protection = {
                "status": "PROTECTION_CHECK_FAILED",
                "next_action": "CHECK_POSITION_PROTECTION",
                "blockers": [type(exc).__name__],
                "error": str(exc)[:160],
            }
    if checked_count <= 0:
        status, blocking, reason = "NO_OPEN_POSITIONS", False, None
    elif not open_positions:
        status, blocking, reason = "NO_OPEN_POSITIONS", False, None
    else:
        status, blocking, reason = _monitor_status_for_open_positions(
            interval=interval,
            summary=price_summary,
            update_result=update_result,
        )
    if protection.get("block_new_entries"):
        reason = protection.get("next_action") or protection.get("status") or reason
        blocking = True
        if protection.get("next_action") in {"PAPER_STALE_MONITOR_SQUAREOFF", "REVIEW_PAPER_STALE_MONITOR_SQUAREOFF"}:
            status = "FAST_MONITOR_PROVIDER_FAILED"
        elif status not in {"FAST_MONITOR_PROVIDER_FAILED", "FAST_MONITOR_DHAN_RATE_LIMITED"}:
            status = "FAST_MONITOR_STALE"
    heartbeat = write_heartbeat(
        monitor_active=True,
        loop_interval_seconds=interval,
        last_check_at=last_check_at,
        last_checked_positions_count=checked_count,
        open_positions_count=len(open_positions),
        status=status,
        extra={
            **price_summary,
            "fast_monitor_alive": True,
            "monitor_blocking_new_entries": blocking,
            "monitor_block_reason": reason,
            "target_loop_interval_seconds": FAST_LOOP_INTERVAL_SECONDS if checked_count else DEFAULT_LOOP_INTERVAL_SECONDS,
            "checked_open_position_symbols": symbols,
            "open_position_symbols_monitored": symbols,
            "monitor_owner_status": lease.get("status"),
            "monitor_owner_ok": bool(lease.get("ok")),
            "monitor_owner_id": lease.get("owner_id"),
            "monitor_owner_pid": lease.get("pid"),
            "monitor_owner_generation": lease.get("generation"),
            "monitor_owner_expires_at": lease.get("expires_at"),
            "monitor_symbol_coverage": lease.get("symbol_coverage") or symbols,
            "duplicate_exit_attempts_blocked": int(update_result.get("duplicate_exit_attempts_blocked") or 0),
            "closed_positions_count": len(update_result.get("closed_positions") or []),
            "open_position_ltp_refresh": open_position_ltp_refresh,
            "open_position_protection": protection,
            "open_position_protection_status": protection.get("status"),
            "stale_monitor_fail_safe_state": protection.get("status"),
            "stale_monitor_fail_safe_action": protection.get("next_action"),
            "stale_monitor_squareoff_selected": protection.get("next_action") == "PAPER_STALE_MONITOR_SQUAREOFF",
            "stale_monitor_auto_squareoff_attempted": bool(protection.get("auto_squareoff_attempted")),
            "stale_monitor_auto_squareoff_result": auto_squareoff_result,
        },
    )
    heartbeat["tick_feed_status"] = tick_feed_status
    heartbeat["dhan_ws_tick_status"] = dhan_ws_status
    write_json(HEARTBEAT_FILE, heartbeat)
    return heartbeat


def monitor_loop(loop_interval_seconds: float = DEFAULT_LOOP_INTERVAL_SECONDS, stop_event: threading.Event | None = None) -> None:
    event = stop_event or _STOP_EVENT
    while not event.is_set():
        interval = _target_evaluation_interval_seconds(
            loop_interval_seconds,
            open_positions_count=len(open_paper_positions()),
        )
        try:
            run_position_check(interval)
        except Exception as exc:
            write_heartbeat(
                monitor_active=True,
                loop_interval_seconds=interval,
                last_check_at=_utc_now(),
                last_checked_positions_count=0,
                open_positions_count=len(open_paper_positions()),
                status="STALE",
                error=str(exc),
            )
        event.wait(interval)
    write_heartbeat(
        monitor_active=False,
        loop_interval_seconds=interval,
        last_check_at=_utc_now(),
        last_checked_positions_count=0,
        open_positions_count=len(open_paper_positions()),
        status="NOT_RUNNING",
    )


def start_background_monitor(loop_interval_seconds: float = DEFAULT_LOOP_INTERVAL_SECONDS) -> threading.Thread:
    global _THREAD
    if _THREAD and _THREAD.is_alive():
        return _THREAD
    _STOP_EVENT.clear()
    _THREAD = threading.Thread(
        target=monitor_loop,
        kwargs={"loop_interval_seconds": _target_evaluation_interval_seconds(loop_interval_seconds), "stop_event": _STOP_EVENT},
        name="paper-position-monitor",
        daemon=True,
    )
    _THREAD.start()
    return _THREAD


def stop_background_monitor() -> None:
    release = release_monitor_owner_if_safe(
        owner_id=current_monitor_owner_id(),
        pid=os.getpid(),
    )
    if not release.get("ok"):
        write_heartbeat(
            monitor_active=True,
            loop_interval_seconds=DEFAULT_LOOP_INTERVAL_SECONDS,
            last_check_at=_utc_now(),
            last_checked_positions_count=len(open_paper_positions()),
            open_positions_count=len(open_paper_positions()),
            status="MONITOR_HANDOFF_REQUIRED",
            extra={
                "fast_monitor_alive": True,
                "monitor_blocking_new_entries": True,
                "monitor_block_reason": release.get("status"),
                "monitor_owner_release_status": release.get("status"),
            },
        )
        raise MonitorOwnershipError(str(release.get("status") or "MONITOR_HANDOFF_REQUIRED"))
    _STOP_EVENT.set()
    if _THREAD and _THREAD.is_alive():
        _THREAD.join(timeout=3)


def fast_monitor_health(market_open: bool | None = None) -> dict[str, Any]:
    open_count = len(open_paper_positions())
    heartbeat = read_json(HEARTBEAT_FILE, {}) or {}
    if not isinstance(heartbeat, dict):
        heartbeat = {}
    age = _heartbeat_age_seconds(heartbeat) if heartbeat else None
    loop_interval = float(heartbeat.get("loop_interval_seconds") or DEFAULT_LOOP_INTERVAL_SECONDS)
    stale_threshold = min(STALE_HEARTBEAT_SECONDS, max(1, loop_interval * 3))
    explicit_market_open = market_open is True
    if market_open is None and open_count > 0:
        try:
            cfg = load_config()
            market_open = bool(calendar_status(getattr(cfg, "dhan_exchange_segment", "NSE_EQ")).get("market_open"))
        except Exception:
            market_open = False
    elif market_open is None:
        market_open = False

    status = str(heartbeat.get("status") or "").upper() if heartbeat else ""
    required_symbols = _open_position_symbols(open_paper_positions()) if open_count else []
    lease_status = monitor_owner_status(required_symbols=required_symbols)
    reason = None
    if open_count <= 0:
        status = "NO_OPEN_POSITIONS"
        blocking = False
    elif not heartbeat:
        status = "FAST_MONITOR_STALE"
        reason = "FAST_MONITOR_STALE"
        blocking = True
    elif age is None or age > stale_threshold or not bool(heartbeat.get("monitor_active")):
        status = "FAST_MONITOR_STALE"
        reason = "FAST_MONITOR_STALE"
        blocking = True
    elif status == "FAST_MONITOR_READY":
        blocking = False
    elif status in {"FAST_MONITOR_DHAN_RATE_LIMITED", "FAST_MONITOR_PROVIDER_FAILED"}:
        reason = status
        blocking = True
    elif status in {"OK", "NO_OPEN_POSITIONS"}:
        status = "FAST_MONITOR_READY"
        blocking = False
    else:
        status = "FAST_MONITOR_STALE"
        reason = "FAST_MONITOR_STALE"
        blocking = True
    # An empty book has no position-protection obligation.  The paper session
    # acquires the monitor lease during its own bootstrap, before session_start;
    # requiring that lease during pre-session market-open validation would make
    # the admission gate circular.  Once positions exist, the normal stale/
    # ownership checks above remain fail-closed.
    if explicit_market_open and open_count > 0 and not bool(lease_status.get("ok")) and not bool(blocking):
        status = "FAST_MONITOR_STALE"
        reason = str(lease_status.get("status") or "MONITOR_OWNER_UNKNOWN")
        blocking = True

    return {
        "fast_monitor_status": status,
        "fast_monitor_alive": bool(heartbeat.get("monitor_active")) if heartbeat else False,
        "fast_monitor_heartbeat_age_seconds": age,
        "fast_monitor_loop_interval_seconds": loop_interval,
        "fast_monitor_last_check_at": heartbeat.get("last_check_at"),
        "last_checked_positions_count": int(heartbeat.get("last_checked_positions_count") or 0),
        "open_positions_count": open_count,
        "open_position_symbols_monitored": heartbeat.get("open_position_symbols_monitored") or [],
        "monitor_owner_ok": bool(lease_status.get("ok")),
        "monitor_owner_status": lease_status.get("status"),
        "monitor_owner_generation": (
            (lease_status.get("lease") or {}).get("generation")
            if isinstance(lease_status.get("lease"), dict)
            else heartbeat.get("monitor_owner_generation")
        ),
        "monitor_owner_pid": (
            (lease_status.get("lease") or {}).get("pid")
            if isinstance(lease_status.get("lease"), dict)
            else heartbeat.get("monitor_owner_pid")
        ),
        "monitor_owner_id": (
            (lease_status.get("lease") or {}).get("owner_id")
            if isinstance(lease_status.get("lease"), dict)
            else heartbeat.get("monitor_owner_id")
        ),
        "latest_sl_check_at": heartbeat.get("latest_sl_check_at"),
        "latest_sl_check_status": heartbeat.get("latest_sl_check_status"),
        "latest_sl_check_source": heartbeat.get("latest_sl_check_source"),
        "ltp_fresh": heartbeat.get("ltp_fresh") if open_count else None,
        "stale_ltp_symbols": heartbeat.get("stale_ltp_symbols") or [],
        "position_price_checks": heartbeat.get("position_price_checks") or [],
        "open_position_protection_status": heartbeat.get("open_position_protection_status"),
        "stale_monitor_fail_safe_state": heartbeat.get("stale_monitor_fail_safe_state"),
        "stale_monitor_fail_safe_action": heartbeat.get("stale_monitor_fail_safe_action"),
        "stale_monitor_squareoff_selected": bool(heartbeat.get("stale_monitor_squareoff_selected")),
        "stale_monitor_auto_squareoff_attempted": bool(heartbeat.get("stale_monitor_auto_squareoff_attempted")),
        "stale_monitor_auto_squareoff_result": heartbeat.get("stale_monitor_auto_squareoff_result"),
        "market_open": bool(market_open),
        "monitor_blocking_new_entries": bool(blocking),
        "monitor_block_reason": reason,
        "heartbeat_file": HEARTBEAT_FILE,
        "stale_threshold_seconds": stale_threshold,
    }


def entry_blocker() -> dict[str, Any]:
    health = fast_monitor_health()
    if health.get("monitor_blocking_new_entries"):
        return {
            "ok": False,
            "reason": health.get("monitor_block_reason") or "FAST_MONITOR_STALE_BLOCK_NEW_ENTRIES",
            **health,
        }
    return {"ok": True, "reason": "FAST_MONITOR_OK", **health}
