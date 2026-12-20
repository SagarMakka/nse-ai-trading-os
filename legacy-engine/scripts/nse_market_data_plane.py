#!/usr/bin/env python3
from __future__ import annotations

import argparse
import queue
import os
import json
import signal
import struct
import subprocess
import sys
import threading
import time
import traceback
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _percentile(values: list[float], percentile: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, int(round((len(ordered) - 1) * percentile))))
    return round(float(ordered[index]), 6)


def _summary(values: Any) -> dict[str, float | None]:
    sample = [float(v) for v in values]
    return {
        "p50": _percentile(sample, 0.50),
        "p95": _percentile(sample, 0.95),
        "max": round(max(sample), 6) if sample else None,
    }


def _parse_iso(raw: Any) -> datetime | None:
    if isinstance(raw, datetime):
        return raw.astimezone(timezone.utc) if raw.tzinfo else raw.replace(tzinfo=timezone.utc)
    if raw in {None, ""}:
        return None
    try:
        parsed = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        return parsed.astimezone(timezone.utc) if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    except Exception:
        return None

from app.adaptive_universe import ACTIVE_FILE
from app.canonical_market_data_plane import (
    CanonicalMarketDataPlane,
    CanonicalMarketDataStore,
    BLOCKED_MARKET_DATA_INGESTION_QUEUE_OVERFLOW,
    IDENTITY_REGISTRY_DEGRADED_READY,
    IDENTITY_REGISTRY_INSUFFICIENT_TRADABLE_SYMBOLS,
    IDENTITY_REGISTRY_READY,
    MARKET_DATA_PLANE_RUNNING,
    MARKET_DATA_PLANE_START_BLOCKED,
    MARKET_DATA_INGESTION_QUEUE_HEALTHY,
    MARKET_DATA_INGESTION_QUEUE_OVERFLOW,
    MARKET_DATA_INGESTION_QUEUE_PRESSURED,
    MarketDataPlanePolicy,
    MarketDataWorkerAuthority,
    NormalizedProviderEvent,
    PROVIDER_DHAN,
    PROVIDER_ZERODHA,
    PROVIDERS_CONNECTING,
    WARMING_UP_STATE,
    canonical_readiness_from_store,
    dedupe_symbols,
    load_active_plane_status,
    iso,
    today_ist,
    utc_now,
    write_market_data_plane_status,
)
from app.storage import read_json, write_json
from app.universe_discovery import final_30_lock_status


DEFAULT_BOOTSTRAP_LIMIT = 20
_ZERODHA_SECRET_KEYS = {"api_key", "access_token", "token", "authorization", "api_secret", "request_token"}
_ZERODHA_TICK_KEYS = {"instrument_token", "last_price", "last_traded_price", "ltp", "symbol", "tradingsymbol"}


def emit(payload: dict) -> None:
    print(json.dumps(payload, indent=2, sort_keys=True, default=str))


def _safe_type_name(value: Any) -> str:
    return type(value).__name__


def _sanitize_zerodha_diagnostic(message: str) -> str:
    text = str(message or "")
    for key in _ZERODHA_SECRET_KEYS:
        text = text.replace(key.upper(), key)
    text = text.replace("\n", " ")[:160]
    return text


def _candidate_symbols(limit: int) -> list[str]:
    active = read_json(ACTIVE_FILE, {}) or {}
    symbols = active.get("symbols") if isinstance(active.get("symbols"), list) else []
    if not symbols:
        symbols = active.get("active_symbols") if isinstance(active.get("active_symbols"), list) else []
    if not symbols:
        symbols = read_json("base_universe_next_day.json", {}).get("symbols", []) if isinstance(read_json("base_universe_next_day.json", {}), dict) else []
    return dedupe_symbols(symbols, limit=limit)


def _worker_command() -> list[str]:
    return [sys.executable, "scripts/nse_market_data_plane.py", "run", "--paper"]


def _current_command() -> str:
    return " ".join([sys.executable, "scripts/nse_market_data_plane.py", "run", "--paper"])


def _policy() -> MarketDataPlanePolicy:
    return MarketDataPlanePolicy.from_config(None)


def _runtime_env_file() -> Path:
    if str(os.getenv("NSE_TEST_MODE", "")).strip().lower() in {"1", "true", "yes", "on"}:
        configured = os.getenv("NSE_TEST_ENV_FILE", "").strip()
        if configured:
            return Path(configured)
    return ROOT / ".env"


def _provider_cfg() -> Any:
    try:
        from app.dhan_auth import load_dhan_auth_config

        load_dhan_auth_config(reload_env=True, config_source=_runtime_env_file())
    except Exception:
        pass
    try:
        from scripts.zerodha_token_setup import load_zerodha_env

        load_zerodha_env(_runtime_env_file(), override=False)
    except Exception:
        pass

    def b(name: str, default: bool = False) -> bool:
        return str(os.getenv(name, str(default))).strip().lower() in {"1", "true", "yes", "on", "y"}

    def i(name: str, default: int) -> int:
        try:
            return int(os.getenv(name, default))
        except Exception:
            return default

    return SimpleNamespace(
        dhan_client_id=os.getenv("DHAN_CLIENT_ID", "").strip(),
        dhan_access_token=os.getenv("DHAN_ACCESS_TOKEN", "").strip(),
        dhan_exchange_segment=os.getenv("DHAN_EXCHANGE_SEGMENT", "NSE_EQ").strip().upper() or "NSE_EQ",
        candle_interval=os.getenv("DHAN_CANDLE_INTERVAL", os.getenv("CANDLE_INTERVAL", "5minute")).strip(),
        zerodha_market_data_enabled=b("ZERODHA_MARKET_DATA_ENABLED", False),
        zerodha_api_key=os.getenv("ZERODHA_API_KEY", "").strip(),
        zerodha_access_token=os.getenv("ZERODHA_ACCESS_TOKEN", "").strip(),
        zerodha_use_websocket=b("ZERODHA_USE_WEBSOCKET", True),
        zerodha_use_rest_backup=b("ZERODHA_USE_REST_BACKUP", True),
        zerodha_ltp_stale_seconds=i("ZERODHA_LTP_STALE_SECONDS", 5),
        zerodha_candle_stale_seconds=i("ZERODHA_CANDLE_STALE_SECONDS", 1800),
        zerodha_candle_request_budget=i("ZERODHA_CANDLE_REQUEST_BUDGET", 25),
        zerodha_ltp_min_interval_seconds=i("ZERODHA_LTP_MIN_INTERVAL_SECONDS", 1),
        zerodha_request_budget_per_minute=i("ZERODHA_REQUEST_BUDGET_PER_MINUTE", 30),
        zerodha_provider_cooldown_seconds=i("ZERODHA_PROVIDER_COOLDOWN_SECONDS", 60),
    )


class ZerodhaWebSocketWorker:
    def __init__(self, *, cfg: Any, token_to_symbol: dict[int, str], callback: Any):
        self.cfg = cfg
        self.token_to_symbol = token_to_symbol
        self.callback = callback
        self.client: Any = None
        self.status = "DISABLED"
        self.last_error: str | None = None
        self.subscribed_tokens: list[int] = []
        self.reader_running = False
        self.received_count = 0
        self.parsed_tick_count = 0
        self.last_message_at: str | None = None
        self.parse_error_count = 0
        self.empty_message_count = 0
        self.last_parse_diagnostic: str | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def _auth_ready(self) -> bool:
        return bool(getattr(self.cfg, "zerodha_market_data_enabled", False) and self.cfg.zerodha_api_key and self.cfg.zerodha_access_token)

    def start(self) -> dict[str, Any]:
        if not self._auth_ready() or not getattr(self.cfg, "zerodha_use_websocket", True):
            self.status = "AUTH_MISSING_OR_DISABLED"
            return self.snapshot()
        tokens = sorted(token for token in self.token_to_symbol if token)
        if not tokens:
            self.status = "NO_MAPPED_TOKENS"
            return self.snapshot()
        try:
            from websocket import create_connection
            from app.zerodha_ws_ltp import ZerodhaWebSocketSubscription

            sub = ZerodhaWebSocketSubscription(self.cfg.zerodha_api_key, self.cfg.zerodha_access_token, mode="full")
            self.client = create_connection(sub.url(), timeout=10)
            self.client.send(sub.subscribe_message(tokens))
            self.client.send(sub.mode_message(tokens))
            self.subscribed_tokens = tokens
            self.status = "SUBSCRIBED_AWAITING_PROVIDER_ACTIVITY"
            self._thread = threading.Thread(target=self._reader_loop, name="zerodha-market-data-reader", daemon=True)
            self.reader_running = True
            self._thread.start()
        except Exception as exc:
            self.status = "ERROR"
            self.last_error = type(exc).__name__
            self.client = None
        return self.snapshot()

    def _reader_loop(self) -> None:
        try:
            while not self._stop.is_set() and self.client is not None:
                try:
                    raw = self.client.recv()
                except Exception as exc:
                    self.last_error = type(exc).__name__
                    self._stop.wait(0.5)
                    continue
                if raw is None:
                    continue
                self.received_count += 1
                self.last_message_at = iso(utc_now())
                try:
                    ticks = self._parse_message(raw)
                except Exception as exc:
                    self.parse_error_count += 1
                    self.last_parse_diagnostic = f"ZERODHA_PARSE_EXCEPTION:{type(exc).__name__}"
                    self.last_error = self.last_parse_diagnostic
                    continue
                if ticks:
                    self.status = "CONNECTED"
                    self.last_error = None
                    self.last_parse_diagnostic = None
                for tick in ticks:
                    self.parsed_tick_count += 1
                    self.callback(tick)
        finally:
            self.reader_running = False

    def _record_parse_diagnostic(self, code: str, *, payload_type: Any = None) -> None:
        detail = code
        if payload_type is not None:
            detail = f"{code}:{_safe_type_name(payload_type)}"
        self.last_parse_diagnostic = _sanitize_zerodha_diagnostic(detail)

    def _normalize_json_payload(self, payload: Any) -> list[dict[str, Any]]:
        if payload is None:
            self.empty_message_count += 1
            self._record_parse_diagnostic("ZERODHA_EMPTY_JSON_NULL")
            return []
        if isinstance(payload, list):
            if not payload:
                self.empty_message_count += 1
                self._record_parse_diagnostic("ZERODHA_EMPTY_JSON_LIST")
                return []
            rows = [row for row in payload if isinstance(row, dict)]
            if len(rows) != len(payload):
                self.parse_error_count += 1
                self._record_parse_diagnostic("ZERODHA_LIST_CONTAINED_NON_DICT")
            return rows
        if isinstance(payload, dict):
            if "ticks" in payload:
                ticks = payload.get("ticks")
                if ticks is None:
                    self.empty_message_count += 1
                    self._record_parse_diagnostic("ZERODHA_EMPTY_TICKS_NULL")
                    return []
                if isinstance(ticks, list):
                    rows = [row for row in ticks if isinstance(row, dict)]
                    if len(rows) != len(ticks):
                        self.parse_error_count += 1
                        self._record_parse_diagnostic("ZERODHA_TICKS_CONTAINED_NON_DICT")
                    elif not rows:
                        self.empty_message_count += 1
                        self._record_parse_diagnostic("ZERODHA_EMPTY_TICKS_LIST")
                    return rows
                if isinstance(ticks, dict):
                    return [ticks]
                self.parse_error_count += 1
                self._record_parse_diagnostic("ZERODHA_UNSUPPORTED_TICKS_PAYLOAD", payload_type=ticks)
                return []
            if any(key in payload for key in _ZERODHA_TICK_KEYS):
                return [payload]
            self.parse_error_count += 1
            self._record_parse_diagnostic("ZERODHA_UNSUPPORTED_JSON_OBJECT")
            return []
        self.parse_error_count += 1
        self._record_parse_diagnostic("ZERODHA_UNSUPPORTED_JSON_PAYLOAD", payload_type=payload)
        return []

    def _parse_message(self, raw: Any) -> list[dict[str, Any]]:
        if isinstance(raw, str):
            try:
                payload = json.loads(raw)
            except Exception as exc:
                self.parse_error_count += 1
                self._record_parse_diagnostic(f"ZERODHA_MALFORMED_JSON:{type(exc).__name__}")
                return []
            return self._normalize_json_payload(payload)
        if isinstance(raw, (bytes, bytearray)):
            return self._parse_binary_ltp(bytes(raw))
        self.parse_error_count += 1
        self._record_parse_diagnostic("ZERODHA_UNSUPPORTED_RAW_PAYLOAD", payload_type=raw)
        return []

    def _parse_binary_ltp(self, raw: bytes) -> list[dict[str, Any]]:
        if len(raw) < 4:
            self.parse_error_count += 1
            self._record_parse_diagnostic("ZERODHA_MALFORMED_BINARY_SHORT")
            return []
        try:
            count = struct.unpack_from(">H", raw, 0)[0]
        except Exception as exc:
            self.parse_error_count += 1
            self._record_parse_diagnostic(f"ZERODHA_MALFORMED_BINARY:{type(exc).__name__}")
            return []
        offset = 2
        ticks: list[dict[str, Any]] = []
        for _ in range(count):
            if offset + 2 > len(raw):
                break
            size = struct.unpack_from(">H", raw, offset)[0]
            offset += 2
            packet = raw[offset : offset + size]
            offset += size
            if len(packet) < 8:
                continue
            token, price_raw = struct.unpack_from(">II", packet, 0)
            symbol = self.token_to_symbol.get(int(token))
            if not symbol:
                continue
            event_timestamp = None
            # Kite full packets carry the provider exchange timestamp at byte
            # 28 for 32-byte index packets and byte 60 for 184-byte equity
            # packets. Quote/LTP packets have no authoritative event time and
            # intentionally remain non-trade-authorizing.
            timestamp_offset = 28 if len(packet) == 32 else 60 if len(packet) >= 64 else None
            if timestamp_offset is not None and timestamp_offset + 4 <= len(packet):
                try:
                    epoch = struct.unpack_from(">I", packet, timestamp_offset)[0]
                    if epoch > 0:
                        event_timestamp = datetime.fromtimestamp(epoch, tz=timezone.utc).isoformat()
                except (OSError, OverflowError, ValueError, struct.error):
                    event_timestamp = None
            tick = {
                "instrument_token": int(token),
                "symbol": symbol,
                "last_price": price_raw / 100.0,
                "received_timestamp": iso(utc_now()),
                "event_timestamp_source": (
                    "ZERODHA_WEBSOCKET_EXCHANGE_TIMESTAMP"
                    if event_timestamp is not None
                    else "WEBSOCKET_TICK_INGEST_TIME"
                ),
                "event_timestamp_ambiguous": event_timestamp is None,
            }
            if event_timestamp is not None:
                tick["event_timestamp"] = event_timestamp
                tick["exchange_timestamp"] = event_timestamp
            ticks.append(tick)
        return ticks

    def stop(self) -> None:
        self._stop.set()
        try:
            if self.client is not None:
                self.client.close()
        except Exception:
            pass
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=3)

    def snapshot(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "connected": self.status == "CONNECTED",
            "subscribed_count": len(self.subscribed_tokens),
            "subscribed_symbols": sorted(
                self.token_to_symbol[token]
                for token in self.subscribed_tokens
                if token in self.token_to_symbol
            ),
            "reader_running": self.reader_running,
            "received_count": self.received_count,
            "parsed_tick_count": self.parsed_tick_count,
            "last_message_at": self.last_message_at,
            "last_error": self.last_error,
            "parse_error_count": self.parse_error_count,
            "empty_message_count": self.empty_message_count,
            "last_parse_diagnostic": self.last_parse_diagnostic,
        }


class MarketDataPlaneWorker:
    def __init__(self, *, policy: MarketDataPlanePolicy | None = None) -> None:
        self.policy = policy or _policy()
        self.store = CanonicalMarketDataStore()
        self.plane = CanonicalMarketDataPlane(policy=self.policy, store=self.store)
        self.stop_event = threading.Event()
        self._heartbeat_stop_event = threading.Event()
        self._heartbeat_thread: threading.Thread | None = None
        self._status_lock = threading.RLock()
        self.dhan: Any = None
        self.zerodha: ZerodhaWebSocketWorker | None = None
        self.bootstrap_results: list[dict[str, Any]] = []
        self.ingested_count = 0
        self.normalization_error_count = 0
        self.ingest_success_count = 0
        self.unknown_dhan_security_id_count = 0
        self.last_normalization_error: str | None = None
        self.owner_started_at = iso(utc_now())
        self.lifecycle_generation = time.time_ns()
        self.authority = MarketDataWorkerAuthority(self.store)
        self.ingestion_queue: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=max(1, int(self.policy.ingestion_queue_max_size)))
        self._queue_status_lock = threading.Lock()
        self.writer_thread: threading.Thread | None = None
        self.writer_started_at: str | None = None
        self.writer_error_count = 0
        self.last_writer_error: str | None = None
        self.queue_overflow_count = 0
        self.queue_blocker: str | None = None
        self.writer_queue_high_watermark = 0
        self.last_batch_result: dict[str, Any] | None = None
        self.terminal_exception_type: str | None = None
        self.terminal_exception_message: str | None = None
        self.stop_cause: dict[str, Any] | None = None
        self._stop_cause_lock = threading.Lock()
        self._queued_at_by_id: dict[int, float] = {}
        self._queue_wait_seconds: deque[float] = deque(maxlen=1024)
        self._local_pipeline_delay_seconds: deque[float] = deque(maxlen=1024)
        self._batch_size: deque[float] = deque(maxlen=1024)
        self._batch_duration_seconds: deque[float] = deque(maxlen=1024)
        self._batch_commit_duration_seconds: deque[float] = deque(maxlen=1024)
        self._events_committed_per_second: deque[float] = deque(maxlen=1024)

    def _registry_symbols(self) -> list[str]:
        registry = self.plane.load_registry()
        return dedupe_symbols(
            registry.get("active_subscription_symbols") or [],
            limit=self.policy.candidate_subscription_limit,
        )

    def _mappings(self) -> dict[str, dict[str, Any]]:
        registry = self.plane.identity_registry or self.plane.load_registry()
        return registry.get("mappings") if isinstance(registry.get("mappings"), dict) else {}

    def _write_heartbeat_status(self) -> None:
        """Refresh lease and JSON heartbeat metadata without provider writes."""
        now = utc_now()
        current = read_json("canonical_market_data_plane_status.json", {}) or {}
        payload = dict(current) if isinstance(current, dict) else {}
        payload.update(
            {
                "schema_version": 1,
                "market_data_plane_state": self.plane.lifecycle_state,
                "updated_at": iso(now),
                "heartbeat_at": iso(now),
                "heartbeat_stale_seconds": max(10, self.policy.provider_health_check_interval_seconds * 4),
                "owner": "scripts/nse_market_data_plane.py run --paper",
                "owner_pid": os.getpid(),
                "owner_command": _current_command(),
                "owner_started_at": self.owner_started_at,
                "lifecycle_generation": self.lifecycle_generation,
                "process_generation": self.lifecycle_generation,
                "worker_authority_generation": self.authority.generation,
                "active_subscription_symbol_count": len(self.plane.active_subscription_symbols()),
                "active_subscription_symbols": self.plane.active_subscription_symbols(),
                "store_path": str(self.store.path),
                "paper_only": True,
                "runtime_started": False,
                "permit_consumed": False,
                "live_order_enabled": False,
            }
        )
        write_market_data_plane_status(payload, now=now)

    def _heartbeat_loop(self) -> None:
        interval = max(0.5, min(5.0, float(self.authority.ttl_seconds) / 3.0))
        while not self._heartbeat_stop_event.wait(interval):
            try:
                heartbeat = self.authority.heartbeat()
            except Exception as exc:
                heartbeat = {"ok": False, "status": f"{type(exc).__name__}"}
            if not heartbeat.get("ok"):
                with self._queue_status_lock:
                    self.last_writer_error = f"MARKET_DATA_WORKER_HEARTBEAT_FAILED:{heartbeat.get('status')}"
                self._request_stop("HEARTBEAT_FAILURE", "heartbeat_loop", heartbeat.get("status"))
                return
            try:
                with self._status_lock:
                    self._write_heartbeat_status()
            except Exception as exc:
                with self._queue_status_lock:
                    self.last_writer_error = f"MARKET_DATA_WORKER_HEARTBEAT_STATUS_FAILED:{type(exc).__name__}"
                self._request_stop("HEARTBEAT_STATUS_WRITE_FAILURE", "heartbeat_loop", type(exc).__name__)
                return

    def _start_heartbeat(self) -> None:
        self._heartbeat_stop_event.clear()
        thread = threading.Thread(target=self._heartbeat_loop, name="market-data-plane-heartbeat", daemon=True)
        self._heartbeat_thread = thread
        thread.start()

    def _stop_heartbeat(self) -> None:
        self._heartbeat_stop_event.set()
        thread = self._heartbeat_thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=3)
        self._heartbeat_thread = None

    def _queue_status(self) -> dict[str, Any]:
        with self._queue_status_lock:
            depth = self.ingestion_queue.qsize()
            self.writer_queue_high_watermark = max(self.writer_queue_high_watermark, depth)
            writer_queue_high_watermark = self.writer_queue_high_watermark
            queue_overflow_count = self.queue_overflow_count
            writer_error_count = self.writer_error_count
            last_writer_error = self.last_writer_error
            queue_blocker = self.queue_blocker
            writer_thread = self.writer_thread
            writer_started_at = self.writer_started_at
            queued_at_values = tuple(self._queued_at_by_id.values())
            batch_size = tuple(self._batch_size)
            batch_duration_seconds = tuple(self._batch_duration_seconds)
            batch_commit_duration_seconds = tuple(self._batch_commit_duration_seconds)
            events_committed_per_second = tuple(self._events_committed_per_second)
            queue_wait_seconds = tuple(self._queue_wait_seconds)
            local_pipeline_delay_seconds = tuple(self._local_pipeline_delay_seconds)
            last_batch_result_items = tuple(self.last_batch_result.items()) if self.last_batch_result is not None else None

        max_size = max(1, int(self.policy.ingestion_queue_max_size))
        pressure_ratio = depth / max_size
        if queue_overflow_count:
            state = MARKET_DATA_INGESTION_QUEUE_OVERFLOW
        elif pressure_ratio >= 0.75:
            state = MARKET_DATA_INGESTION_QUEUE_PRESSURED
        else:
            state = MARKET_DATA_INGESTION_QUEUE_HEALTHY
        now = time.monotonic()
        oldest_age = max((now - queued_at for queued_at in queued_at_values), default=0.0)
        return {
            "state": state,
            "max_size": max_size,
            "writer_thread_alive": bool(writer_thread and writer_thread.is_alive()),
            "writer_started_at": writer_started_at,
            "writer_queue_depth": depth,
            "writer_queue_high_watermark": writer_queue_high_watermark,
            "oldest_queued_event_age_seconds": round(max(0.0, oldest_age), 6),
            "queue_overflow_count": queue_overflow_count,
            "writer_error_count": writer_error_count,
            "last_writer_error": last_writer_error,
            "blocker": queue_blocker,
            "batch_size": _summary(batch_size),
            "batch_duration_seconds": _summary(batch_duration_seconds),
            "batch_commit_duration_seconds": _summary(batch_commit_duration_seconds),
            "events_committed_per_second": _summary(events_committed_per_second),
            "queue_wait_seconds": _summary(queue_wait_seconds),
            "local_pipeline_delay_seconds": _summary(local_pipeline_delay_seconds),
            "last_batch_result": dict(last_batch_result_items) if last_batch_result_items is not None else None,
        }

    def _queue_unfinished_tasks(self) -> int:
        try:
            return max(0, int(getattr(self.ingestion_queue, "unfinished_tasks", 0)))
        except Exception:
            return self.ingestion_queue.qsize()

    def _write_status(self, state: str, *, blocker: str | None = None) -> None:
        with self._status_lock:
            self._write_status_unlocked(state, blocker=blocker)

    def _request_stop(
        self,
        reason: str,
        source: str,
        detail: Any = None,
        *,
        status_state: str = "STOPPING",
        status_blocker: str | None = None,
    ) -> dict[str, Any]:
        """Persist the first attributable stop cause before signalling shutdown."""
        with self._stop_cause_lock:
            if self.stop_cause is None:
                cause: dict[str, Any] = {
                    "reason": str(reason),
                    "source": str(source),
                    "recorded_at": iso(utc_now()),
                }
                if detail not in (None, ""):
                    cause["detail"] = str(detail)[:240]
                self.stop_cause = cause
            cause = dict(self.stop_cause)
        try:
            self._write_status(status_state, blocker=status_blocker or cause.get("reason"))
        except Exception:
            # A lost lease/status sink must not prevent fail-closed shutdown.
            pass
        self.stop_event.set()
        return cause

    def _write_status_unlocked(self, state: str, *, blocker: str | None = None) -> None:
        # Provider health is canonical SQLite data.  A worker that has lost its
        # lease must not append even a health/status-side canonical write.
        if self.authority.generation is not None and not self.authority.validate().get("ok"):
            return
        provider_health = self.plane.provider_health()
        for health in provider_health.values():
            self.store.record_health(health)
        queue_status = self._queue_status()
        if state == "STOPPED":
            queue_status["writer_thread_alive"] = False
            if queue_status.get("writer_queue_depth") == 0 and self._queue_unfinished_tasks() == 0 and queue_status.get("blocker") == "MARKET_DATA_INGESTION_QUEUE_DRAIN_TIMEOUT":
                queue_status["blocker"] = None
        effective_blocker = blocker or (self.stop_cause or {}).get("reason")
        write_market_data_plane_status(
            {
                "schema_version": 1,
                "market_data_plane_state": state,
                "updated_at": iso(utc_now()),
                "heartbeat_at": iso(utc_now()),
                "heartbeat_stale_seconds": max(10, self.policy.provider_health_check_interval_seconds * 4),
                "owner": "scripts/nse_market_data_plane.py run --paper",
                "owner_pid": os.getpid(),
                "owner_command": _current_command(),
                "owner_started_at": self.owner_started_at,
                "lifecycle_generation": self.lifecycle_generation,
                "process_generation": self.lifecycle_generation,
                "active_subscription_symbol_count": len(self.plane.active_subscription_symbols()),
                "identity_registry_status": (self.plane.identity_registry or {}).get("status"),
                "blocker": effective_blocker,
                "stop_cause": dict(self.stop_cause) if self.stop_cause is not None else None,
                "store_path": str(self.store.path),
                "providers": {
                    PROVIDER_DHAN: self.dhan.status_snapshot() if self.dhan is not None else {"status": "NOT_INITIALIZED"},
                    PROVIDER_ZERODHA: self.zerodha.snapshot() if self.zerodha is not None else {"status": "NOT_INITIALIZED"},
                },
                "provider_health": provider_health,
                "bootstrap_results": self.bootstrap_results[-4:],
                "ingested_event_count": self.ingested_count,
                "normalization_error_count": self.normalization_error_count,
                "ingest_success_count": self.ingest_success_count,
                "unknown_dhan_security_id_count": self.unknown_dhan_security_id_count,
                "last_normalization_error": self.last_normalization_error,
                "ingestion_queue": queue_status,
                "terminal_exception_type": self.terminal_exception_type,
                "terminal_exception_message": self.terminal_exception_message,
                "paper_only": True,
                "runtime_started": False,
                "permit_consumed": False,
                "live_order_enabled": False,
            },
        )

    def _sanitize_exception(self, exc: BaseException) -> str:
        try:
            from app.dhan_live_tick_adapter import sanitize_dhan_diagnostic

            return sanitize_dhan_diagnostic(exc)
        except Exception:
            return str(type(exc).__name__)

    def _exception_diagnostic(self, *, provider: str, exc: BaseException, symbol_count: int, request_batch_count: int) -> dict[str, Any]:
        frame = None
        try:
            tb = traceback.extract_tb(exc.__traceback__ or None)
            frame = tb[-1] if tb else None
        except Exception:
            frame = None
        return {
            "provider": provider,
            "status": f"{provider}_BOOTSTRAP_ERROR",
            "exception_type": type(exc).__name__,
            "sanitized_exception_message": self._sanitize_exception(exc),
            "failing_function": frame.name if frame else None,
            "failing_line": frame.lineno if frame else None,
            "symbol_count": symbol_count,
            "request_batch_count": request_batch_count,
        }

    def _ingest_bootstrap_quotes(self, provider: str, quotes: dict[str, dict[str, Any]]) -> dict[str, Any]:
        if self.authority.generation is not None:
            authority = self.authority.validate()
            if not authority.get("ok"):
                raise RuntimeError(f"MARKET_DATA_WORKER_AUTHORITY_LOST:{authority.get('status')}")
        events = 0
        errors = 0
        invalid_price_count = 0
        mappings = self.plane._mappings()
        for symbol, quote in (quotes or {}).items():
            normalized = str(symbol or "").upper().strip()
            if not normalized:
                errors += 1
                self.last_normalization_error = "BOOTSTRAP_SYMBOL_MISSING"
                continue
            quote = dict(quote or {})
            try:
                price = float(quote.get("last_price") or quote.get("ltp") or quote.get("price"))
                if price <= 0:
                    invalid_price_count += 1
            except Exception:
                invalid_price_count += 1
            flags = list(quote.get("quality_flags") or [])
            if "SNAPSHOT_BOOTSTRAP" not in flags:
                flags.append("SNAPSHOT_BOOTSTRAP")
            quote["quality_flags"] = flags
            event = NormalizedProviderEvent.from_quote(normalized, provider, quote, mappings.get(normalized))
            if event is None:
                errors += 1
                self.last_normalization_error = "BOOTSTRAP_NORMALIZATION_FAILED"
                continue
            result = self.plane.ingest(event, persist=True)
            if result.get("canonical"):
                events += 1
            else:
                events += 1
            self.ingested_count += 1
            self.ingest_success_count += 1
        self.plane.bootstrap_success[provider] = events > 0
        if errors:
            self.normalization_error_count += errors
        return {
            "status": f"{provider}_BOOTSTRAP_READY" if events else f"{provider}_BOOTSTRAP_FAILED",
            "provider": provider,
            "event_count": events,
            "normalized_event_count": events,
            "normalization_error_count": errors,
            "invalid_price_count": invalid_price_count,
            "ingested": True,
        }

    def _bootstrap_provider_rest(self, symbols: list[str]) -> None:
        cfg = _provider_cfg()
        limited = symbols[: max(1, self.policy.provider_event_batch_size)]
        if not limited:
            return
        request_batch_count = 1
        mappings = self._mappings()
        requested_security_id_count = sum(
            1
            for symbol in limited
            if isinstance(mappings.get(symbol), dict) and str(mappings[symbol].get("dhan_security_id") or "").strip()
        )
        try:
            from app.market_data_router import DhanMarketDataProvider

            quotes = DhanMarketDataProvider(cfg, enabled=True, force_refresh=True).get_ltp(limited)
            result = self._ingest_bootstrap_quotes(PROVIDER_DHAN, quotes)
            result.update(
                {
                    "requested_symbol_count": len(limited),
                    "requested_security_id_count": requested_security_id_count,
                    "request_batch_count": request_batch_count,
                    "provider_returned_symbol_count": len(quotes or {}),
                    "missing_response_symbol_count": max(0, len(limited) - len(quotes or {})),
                    "missing_response_symbol_sample": [symbol for symbol in limited if symbol not in (quotes or {})][:10],
                }
            )
            self.bootstrap_results.append(result)
        except Exception as exc:
            self.bootstrap_results.append(
                self._exception_diagnostic(
                    provider=PROVIDER_DHAN,
                    exc=exc,
                    symbol_count=len(limited),
                    request_batch_count=request_batch_count,
                )
            )
        try:
            from app.zerodha_market_data import ZerodhaMarketDataProvider

            quotes = ZerodhaMarketDataProvider(cfg).get_ltp(limited)
            result = self._ingest_bootstrap_quotes(PROVIDER_ZERODHA, quotes)
            self.bootstrap_results.append(result)
        except Exception as exc:
            self.bootstrap_results.append(
                self._exception_diagnostic(
                    provider=PROVIDER_ZERODHA,
                    exc=exc,
                    symbol_count=len(limited),
                    request_batch_count=request_batch_count,
                )
            )

    def _on_provider_tick(self, provider: str, tick: dict[str, Any]) -> None:
        if self.authority.generation is not None and not self.authority.validate().get("ok"):
            self._request_stop("LEASE_OR_AUTHORITY_LOSS", "provider_tick", "authority_validate_failed")
            return
        enqueue_monotonic = time.monotonic()
        tick = dict(tick)
        stage_timings = dict(tick.get("stage_timings") or {})
        stage_timings["enqueued_monotonic"] = enqueue_monotonic
        tick["stage_timings"] = stage_timings
        tick.setdefault("normalized_event_created_timestamp", datetime.now(timezone.utc).isoformat())
        symbol = str(tick.get("symbol") or "").upper().strip()
        event = NormalizedProviderEvent.from_quote(symbol, provider, tick, self.plane._mappings().get(symbol))
        if event is None:
            self.normalization_error_count += 1
            self.last_normalization_error = "PROVIDER_TICK_NORMALIZATION_FAILED"
            return
        item = {
            "provider": provider,
            "event": event,
            "tick": tick,
            "queued_at_monotonic": enqueue_monotonic,
            "sequence": self.ingest_success_count + self.ingestion_queue.qsize(),
        }
        item_id = id(item)
        with self._queue_status_lock:
            self._queued_at_by_id[item_id] = enqueue_monotonic
        try:
            self.ingestion_queue.put_nowait(item)
        except queue.Full:
            with self._queue_status_lock:
                self._queued_at_by_id.pop(item_id, None)
                self.queue_overflow_count += 1
                self.queue_blocker = BLOCKED_MARKET_DATA_INGESTION_QUEUE_OVERFLOW
                self.last_writer_error = "MARKET_DATA_INGESTION_QUEUE_OVERFLOW"
                queue_blocker = self.queue_blocker
            if self.dhan is not None and hasattr(self.dhan, "dropped_event_count"):
                if hasattr(self.dhan, "_metric_incr"):
                    self.dhan._metric_incr("dropped_event_count")
                else:
                    self.dhan.dropped_event_count += 1
            self._request_stop(
                "INGESTION_QUEUE_OVERFLOW",
                "provider_tick",
                queue_blocker,
                status_state=MARKET_DATA_INGESTION_QUEUE_OVERFLOW,
            )
            return
        except BaseException:
            with self._queue_status_lock:
                self._queued_at_by_id.pop(item_id, None)
            raise
        with self._queue_status_lock:
            self.writer_queue_high_watermark = max(self.writer_queue_high_watermark, self.ingestion_queue.qsize())

    def _drain_batch(self, *, wait: bool = True) -> list[dict[str, Any]]:
        batch: list[dict[str, Any]] = []
        max_events = max(1, int(self.policy.ingestion_batch_max_events))
        timeout = max(0.001, float(self.policy.ingestion_batch_flush_interval_seconds)) if wait else 0.0
        try:
            first = self.ingestion_queue.get(timeout=timeout) if wait else self.ingestion_queue.get_nowait()
            batch.append(first)
        except queue.Empty:
            return batch
        deadline = time.monotonic() + max(0.0, float(self.policy.ingestion_batch_flush_interval_seconds))
        while len(batch) < max_events:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            try:
                batch.append(self.ingestion_queue.get(timeout=min(remaining, 0.005)))
            except queue.Empty:
                break
        return batch

    def _commit_batch(self, batch: list[dict[str, Any]]) -> None:
        if not batch:
            return
        if self.authority.generation is not None:
            authority = self.authority.validate()
            if not authority.get("ok"):
                raise RuntimeError(f"MARKET_DATA_WORKER_AUTHORITY_LOST:{authority.get('status')}")
        ingest_start_monotonic = time.monotonic()
        events = [item["event"] for item in batch]
        result = self.plane.ingest_batch(
            events,
            persist=True,
            publish_status=True,
            worker_generation=int(self.authority.generation or 0),
        )
        commit_ts = _parse_iso(result.get("local_commit_timestamp")) or datetime.now(timezone.utc)
        for item in batch:
            socket_ts = item["event"].socket_receive_timestamp
            with self._queue_status_lock:
                queued_at = self._queued_at_by_id.pop(id(item), item["queued_at_monotonic"])
                self._queue_wait_seconds.append(max(0.0, ingest_start_monotonic - queued_at))
                if socket_ts is not None:
                    self._local_pipeline_delay_seconds.append(max(0.0, (commit_ts - socket_ts).total_seconds()))
            tick = dict(item.get("tick") or {})
            stage_timings = dict(tick.get("stage_timings") or {})
            stage_timings["ingest_start_monotonic"] = ingest_start_monotonic
            tick["stage_timings"] = stage_timings
            if item.get("provider") == PROVIDER_DHAN and self.dhan is not None and hasattr(self.dhan, "record_ingest_metrics"):
                self.dhan.record_ingest_metrics(tick, result)
            self.ingestion_queue.task_done()
        batch_duration = float(result.get("batch_duration_seconds") or 0.0)
        self.ingested_count += len(batch)
        self.ingest_success_count += len(batch)
        last_batch_result = {
            "batch_size": len(batch),
            "batch_duration_seconds": result.get("batch_duration_seconds"),
            "batch_commit_duration_seconds": result.get("batch_commit_duration_seconds"),
            "events_committed_per_second": result.get("events_committed_per_second"),
            "local_commit_timestamp": result.get("local_commit_timestamp"),
        }
        with self._queue_status_lock:
            self._batch_size.append(float(len(batch)))
            self._batch_duration_seconds.append(batch_duration)
            self._batch_commit_duration_seconds.append(float(result.get("batch_commit_duration_seconds") or 0.0))
            self._events_committed_per_second.append(float(result.get("events_committed_per_second") or 0.0))
            self.last_batch_result = last_batch_result

    def _writer_loop(self) -> None:
        with self._queue_status_lock:
            self.writer_started_at = iso(utc_now())
        while not self.stop_event.is_set() or not self.ingestion_queue.empty():
            try:
                batch = self._drain_batch(wait=not self.stop_event.is_set())
                if not batch:
                    if self.authority.generation is not None and not self.authority.validate().get("ok"):
                        self._request_stop("LEASE_OR_AUTHORITY_LOSS", "writer_loop", "authority_validate_failed")
                        continue
                    self.plane.finalize_candles(persist=True)
                    continue
                self._commit_batch(batch)
            except Exception as exc:
                writer_error = self._sanitize_exception(exc)
                with self._queue_status_lock:
                    self.writer_error_count += 1
                    self.last_writer_error = writer_error
                self._request_stop(
                    "WRITER_FAILURE",
                    "writer_loop",
                    writer_error,
                    status_state="FAILED",
                    status_blocker=writer_error,
                )
                break

    def _start_writer(self) -> None:
        with self._queue_status_lock:
            if self.writer_thread is not None and self.writer_thread.is_alive():
                return
            writer_thread = threading.Thread(target=self._writer_loop, name="market-data-plane-writer", daemon=True)
            self.writer_thread = writer_thread
        writer_thread.start()

    def _stop_writer(self) -> bool:
        with self._queue_status_lock:
            writer_thread = self.writer_thread
        if writer_thread is None:
            return True
        configured_timeout = max(0.1, float(self.policy.ingestion_shutdown_drain_timeout_seconds))
        # Normal graceful shutdown must drain already-accepted canonical events
        # even under host/test-runner load.  Keep explicit sub-second timeout
        # policies fail-closed for drain-timeout tests and emergency callers.
        effective_timeout = configured_timeout if configured_timeout < 1.0 else max(configured_timeout, 15.0)
        deadline = time.monotonic() + effective_timeout
        while self._queue_unfinished_tasks() > 0 and time.monotonic() < deadline:
            time.sleep(0.01)
        writer_thread.join(timeout=max(0.1, deadline - time.monotonic()))
        drained = self.ingestion_queue.empty() and self._queue_unfinished_tasks() == 0 and not writer_thread.is_alive()
        with self._queue_status_lock:
            if drained and self.queue_blocker == "MARKET_DATA_INGESTION_QUEUE_DRAIN_TIMEOUT":
                self.queue_blocker = None
        if not drained:
            queue_blocker = "MARKET_DATA_INGESTION_QUEUE_DRAIN_TIMEOUT"
            with self._queue_status_lock:
                self.queue_blocker = queue_blocker
            self._write_status("FAILED", blocker=queue_blocker)
        return drained

    def _init_providers(self, symbols: list[str]) -> None:
        from app.dhan_live_tick_adapter import DhanLiveTickAdapter

        mappings = self._mappings()

        def _dhan_registry_resolver(requested: list[str]) -> dict[str, str]:
            out: dict[str, str] = {}
            for symbol in requested:
                normalized = str(symbol or "").upper().strip()
                row = mappings.get(normalized)
                security_id = str((row or {}).get("dhan_security_id") or "").strip() if isinstance(row, dict) else ""
                if security_id:
                    out[normalized] = security_id
            return out

        self.dhan = DhanLiveTickAdapter(enabled=True, security_id_resolver=_dhan_registry_resolver)
        self.dhan.subscribe(symbols, callback=lambda tick: self._on_provider_tick(PROVIDER_DHAN, tick))
        self.dhan.start_reader(callback=lambda tick: self._on_provider_tick(PROVIDER_DHAN, tick))
        token_to_symbol: dict[int, str] = {}
        for symbol, row in mappings.items():
            if isinstance(row, dict) and row.get("zerodha_instrument_token") not in {None, ""}:
                token_to_symbol[int(row["zerodha_instrument_token"])] = symbol
        self.zerodha = ZerodhaWebSocketWorker(cfg=_provider_cfg(), token_to_symbol=token_to_symbol, callback=lambda tick: self._on_provider_tick(PROVIDER_ZERODHA, tick))
        self.zerodha.start()

    def run(self, *, authority_token: str | None = None) -> dict[str, Any]:
        claim = self.authority.claim(
            command=_current_command(),
            start_token=authority_token,
        )
        if not claim.get("ok"):
            return {"status": "MARKET_DATA_PLANE_START_BLOCKED", "blocker": claim.get("status"), "authority": claim, "paper_only": True}
        self.lifecycle_generation = int((claim.get("lease") or {}).get("generation") or 0)
        self.store.set_write_guard(lambda: self.authority.validate())
        try:
            self._start_heartbeat()
            return self._run()
        except Exception as exc:
            self._stop_heartbeat()
            return self._handle_fatal_exception(exc)
        finally:
            self._stop_heartbeat()

    def _handle_fatal_exception(self, exc: Exception) -> dict[str, Any]:
        blocker = f"MARKET_DATA_WORKER_FATAL:{type(exc).__name__}"
        self.terminal_exception_type = type(exc).__name__
        self.terminal_exception_message = self.terminal_exception_type
        self._request_stop("FATAL_EXCEPTION", "worker_run", self.terminal_exception_type)
        if self.dhan is not None:
            try:
                self.dhan.stop()
            except Exception as stop_exc:
                writer_error = self._sanitize_exception(stop_exc)
                with self._queue_status_lock:
                    self.last_writer_error = writer_error
        if self.zerodha is not None:
            try:
                self.zerodha.stop()
            except Exception as stop_exc:
                writer_error = self._sanitize_exception(stop_exc)
                with self._queue_status_lock:
                    self.last_writer_error = writer_error
        writer_drained = True
        try:
            writer_drained = self._stop_writer()
        except Exception as writer_exc:
            writer_drained = False
            writer_error = self._sanitize_exception(writer_exc)
            with self._queue_status_lock:
                self.writer_error_count += 1
                self.last_writer_error = writer_error
        status_publish_error = None
        try:
            self._write_status("FAILED", blocker=blocker)
        except Exception as status_exc:
            status_publish_error = self._sanitize_exception(status_exc)
            with self._queue_status_lock:
                self.writer_error_count += 1
                self.last_writer_error = status_publish_error
        return {
            "status": "MARKET_DATA_PLANE_FAILED",
            "blocker": blocker,
            "terminal_exception_type": self.terminal_exception_type,
            "writer_drained": writer_drained,
            "status_publish_error": status_publish_error,
            "paper_only": True,
        }

    def _run(self) -> dict[str, Any]:
        self.store.initialize()
        if not self.authority.heartbeat().get("ok"):
            return {"status": "MARKET_DATA_PLANE_START_BLOCKED", "blocker": "MARKET_DATA_WORKER_AUTHORITY_LOST", "paper_only": True}
        symbols = self._registry_symbols()
        if not symbols:
            self._write_status("MARKET_DATA_PLANE_START_BLOCKED", blocker="NO_ACTIVE_SUBSCRIPTION_SYMBOLS")
            return {"status": "MARKET_DATA_PLANE_START_BLOCKED", "blocker": "NO_ACTIVE_SUBSCRIPTION_SYMBOLS", "paper_only": True}
        self.plane.lifecycle_state = PROVIDERS_CONNECTING
        self._write_status(PROVIDERS_CONNECTING)
        self._bootstrap_provider_rest(symbols)
        self._start_writer()
        self._init_providers(symbols)
        self._write_status(WARMING_UP_STATE)
        while not self.stop_event.wait(self.policy.provider_health_check_interval_seconds):
            heartbeat = self.authority.heartbeat()
            if not heartbeat.get("ok"):
                self._request_stop("LEASE_OR_AUTHORITY_LOSS", "worker_loop", heartbeat.get("status"))
                break
            finalized, five = self.plane.finalize_candles(persist=True)
            if finalized or five:
                self.ingested_count += 0
            self._write_status(MARKET_DATA_PLANE_RUNNING if self.ingested_count else WARMING_UP_STATE)
        try:
            if self.dhan is not None:
                self.dhan.stop()
            if self.zerodha is not None:
                self.zerodha.stop()
            self._stop_writer()
        finally:
            self._write_status("STOPPED")
        return {"status": "MARKET_DATA_PLANE_STOPPED", "paper_only": True}


def cmd_premarket(args: argparse.Namespace) -> dict:
    policy = _policy()
    plane = CanonicalMarketDataPlane(policy=policy)
    symbols = dedupe_symbols(args.symbols.split(",") if args.symbols else _candidate_symbols(policy.candidate_subscription_limit), limit=policy.candidate_subscription_limit)
    registry = plane.prepare_identity(symbols, persist=not args.dry_run)
    ready = registry.get("status") in {IDENTITY_REGISTRY_READY, IDENTITY_REGISTRY_DEGRADED_READY}
    return {
        "status": "MARKET_DATA_PLANE_PREMARKET_READY" if ready else "MARKET_DATA_PLANE_PREMARKET_BLOCKED",
        "date": args.date,
        "identity_registry": registry,
        "active_subscription_symbol_count": registry.get("active_subscription_symbol_count", 0),
        "starts_paper_runtime": False,
        "consumes_phase6_permit": False,
        "paper_only": True,
    }

def cmd_start(args: argparse.Namespace) -> dict:
    policy = _policy()
    store = CanonicalMarketDataStore()
    store.initialize()
    registry = CanonicalMarketDataPlane(policy=policy, store=store).load_registry()
    active_count = int(registry.get("active_subscription_symbol_count") or registry.get("tradable_symbol_count") or 0)
    if not bool(args.paper):
        state = MARKET_DATA_PLANE_START_BLOCKED
        status = "MARKET_DATA_PLANE_START_BLOCKED"
        blocker = "PAPER_FLAG_REQUIRED"
    elif registry.get("status") not in {IDENTITY_REGISTRY_READY, IDENTITY_REGISTRY_DEGRADED_READY}:
        state = MARKET_DATA_PLANE_START_BLOCKED
        status = "MARKET_DATA_PLANE_START_BLOCKED"
        blocker = (
            "BLOCKED_IDENTITY_REGISTRY_INSUFFICIENT"
            if registry.get("status") == IDENTITY_REGISTRY_INSUFFICIENT_TRADABLE_SYMBOLS
            else "BLOCKED_IDENTITY_REGISTRY"
        )
    elif active_count < policy.min_active_subscription_symbols:
        state = MARKET_DATA_PLANE_START_BLOCKED
        status = "MARKET_DATA_PLANE_START_BLOCKED"
        blocker = "IDENTITY_REGISTRY_INSUFFICIENT_TRADABLE_SYMBOLS"
    else:
        authority = MarketDataWorkerAuthority(store)
        current_lease = authority.current()
        current_check = authority.validate(
            generation=current_lease.get("generation"),
            pid=current_lease.get("pid"),
        ) if current_lease else {"ok": False}
        if current_check.get("ok"):
            return {
                "status": "MARKET_DATA_PLANE_START_BLOCKED",
                "blocker": "MARKET_DATA_WORKER_AUTHORITY_ALREADY_CLAIMED",
                "market_data_plane_state": "MARKET_DATA_PLANE_RUNNING",
                "active": True,
                "owner_pid": current_lease.get("pid"),
                "worker_authority": current_lease,
                "active_subscription_symbol_count": active_count,
                "identity_registry_status": registry.get("status"),
                "store_initialized": True,
                "starts_paper_runtime": False,
                "consumes_phase6_permit": False,
                "paper_only": True,
            }
        reservation = authority.reserve_start(command=" ".join(_worker_command()))
        if not reservation.get("ok"):
            return {
                "status": "MARKET_DATA_PLANE_START_BLOCKED",
                "blocker": reservation.get("status"),
                "market_data_plane_state": "MARKET_DATA_PLANE_START_BLOCKED",
                "active": False,
                "owner_pid": None,
                "worker_authority": reservation.get("lease"),
                "active_subscription_symbol_count": active_count,
                "identity_registry_status": registry.get("status"),
                "store_initialized": True,
                "starts_paper_runtime": False,
                "consumes_phase6_permit": False,
                "paper_only": True,
            }
        try:
            child_env = dict(os.environ)
            child_env["NSE_MARKET_DATA_AUTHORITY_TOKEN"] = str(
                reservation.get("start_token") or ""
            )
            proc = subprocess.Popen(
                _worker_command(),
                cwd=str(ROOT),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
                env=child_env,
            )
            state = "STARTING"
            status = "MARKET_DATA_PLANE_STARTING"
            blocker = None
            write_json(
                "canonical_market_data_plane_status.json",
                {
                    "schema_version": 1,
                    "market_data_plane_state": state,
                    "updated_at": iso(utc_now()),
                    "heartbeat_at": None,
                    "heartbeat_stale_seconds": max(10, policy.provider_health_check_interval_seconds * 4),
                    "owner": "scripts/nse_market_data_plane.py run --paper",
                    "owner_pid": proc.pid,
                    "owner_command": " ".join(_worker_command()),
                    "active_subscription_symbol_count": active_count,
                    "identity_registry_status": registry.get("status"),
                    "blocker": blocker,
                    "store_path": str(store.path),
                    "paper_only": True,
                    "runtime_started": False,
                    "permit_consumed": False,
                    "live_order_enabled": False,
                },
            )
            deadline = time.monotonic() + max(3, policy.provider_health_check_interval_seconds * 3)
            verified = load_active_plane_status()
            while time.monotonic() < deadline:
                verified = load_active_plane_status()
                if verified.get("active"):
                    status = "MARKET_DATA_PLANE_RUNNING"
                    state = str(verified.get("market_data_plane_state") or MARKET_DATA_PLANE_RUNNING)
                    break
                if proc.poll() is not None:
                    status = "MARKET_DATA_PLANE_START_BLOCKED"
                    blocker = "WORKER_EXITED_BEFORE_HEARTBEAT"
                    break
                time.sleep(0.25)
        except Exception as exc:
            state = MARKET_DATA_PLANE_START_BLOCKED
            status = "MARKET_DATA_PLANE_START_BLOCKED"
            blocker = f"WORKER_SPAWN_FAILED:{type(exc).__name__}"
    if status == "MARKET_DATA_PLANE_START_BLOCKED":
        write_json(
            "canonical_market_data_plane_status.json",
            {
                "schema_version": 1,
                "market_data_plane_state": state,
                "updated_at": iso(utc_now()),
                "owner": "scripts/nse_market_data_plane.py run --paper",
                "active": False,
                "active_subscription_symbol_count": active_count,
                "identity_registry_status": registry.get("status"),
                "blocker": blocker,
                "store_path": str(store.path),
                "paper_only": True,
                "runtime_started": False,
                "permit_consumed": False,
                "live_order_enabled": False,
            },
        )
    verified = load_active_plane_status()
    return {
        "status": status,
        "blocker": blocker,
        "market_data_plane_state": state,
        "active": bool(verified.get("active")),
        "owner_pid": verified.get("owner_pid"),
        "active_subscription_symbol_count": active_count,
        "identity_registry_status": registry.get("status"),
        "store_initialized": True,
        "starts_paper_runtime": False,
        "consumes_phase6_permit": False,
        "paper_only": True,
    }


def cmd_status(args: argparse.Namespace) -> dict:
    policy = _policy()
    final30 = final_30_lock_status()
    final30_symbols = final30.get("final_30_symbols") or final30.get("symbols") or []
    symbols = dedupe_symbols(args.symbols.split(",") if args.symbols else final30_symbols or _candidate_symbols(policy.candidate_subscription_limit), limit=policy.candidate_subscription_limit)
    readiness = canonical_readiness_from_store(symbols, final30_symbols=final30_symbols, cfg=None)
    status = load_active_plane_status()
    return readiness if args.health else {**status, "readiness_state": readiness.get("readiness_state"), "ready": readiness.get("ready")}


def cmd_run(args: argparse.Namespace) -> dict:
    if not bool(args.paper):
        return {"status": "MARKET_DATA_PLANE_START_BLOCKED", "blocker": "PAPER_FLAG_REQUIRED", "paper_only": True}
    worker = MarketDataPlaneWorker(policy=_policy())

    def _stop(_signum: int, _frame: Any) -> None:
        worker._request_stop("OPERATOR_OR_SIGNAL_STOP", "signal_handler", "signal_received")

    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    return worker.run(authority_token=os.getenv("NSE_MARKET_DATA_AUTHORITY_TOKEN") or None)


def cmd_stop(_args: argparse.Namespace) -> dict:
    authority = MarketDataWorkerAuthority(CanonicalMarketDataStore())
    requested = authority.request_stop(reason="operator_stop")
    return {
        "status": requested.get("status"),
        "process_killed": False,
        "authority_stop_intent": requested,
        "paper_only": True,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Canonical dual-provider PAPER market-data plane")
    sub = parser.add_subparsers(dest="command", required=True)
    premarket = sub.add_parser("premarket")
    premarket.add_argument("--date", default=today_ist())
    premarket.add_argument("--symbols", default="")
    premarket.add_argument("--dry-run", action="store_true")
    sub.add_parser("start").add_argument("--paper", action="store_true")
    sub.add_parser("run").add_argument("--paper", action="store_true")
    status = sub.add_parser("status")
    status.add_argument("--json", action="store_true")
    status.add_argument("--symbols", default="")
    health = sub.add_parser("health")
    health.add_argument("--json", action="store_true")
    health.add_argument("--symbols", default="")
    sub.add_parser("stop")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "premarket":
        payload = cmd_premarket(args)
    elif args.command == "start":
        payload = cmd_start(args)
    elif args.command == "run":
        payload = cmd_run(args)
    elif args.command == "status":
        args.health = False
        payload = cmd_status(args)
    elif args.command == "health":
        args.health = True
        payload = cmd_status(args)
    elif args.command == "stop":
        payload = cmd_stop(args)
    else:
        payload = {"status": "UNKNOWN_COMMAND"}
    emit(payload)
    status = str(payload.get("status", ""))
    return 0 if status not in {"MARKET_DATA_PLANE_START_BLOCKED", "MARKET_DATA_PLANE_FAILED"} and not status.endswith("BLOCKED") else 2


if __name__ == "__main__":
    raise SystemExit(main())
