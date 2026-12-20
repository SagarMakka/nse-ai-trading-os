from __future__ import annotations

import json
import math
import os
import re
import struct
import sys
import threading
import time
from collections import deque
from importlib.util import find_spec
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Iterable
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from app.open_position_tick_feed import OpenPositionTickFeedEngine, normalize_symbol

DHAN_LIVE_TICK_SOURCE = "DHAN_LIVE_MARKET_FEED"
DEFAULT_WS_ENDPOINT = "wss://api-feed.dhan.co"
DEFAULT_MAX_INSTRUMENTS_PER_MESSAGE = 100
TICKER_SUBSCRIBE_REQUEST_CODE = 15
TICKER_UNSUBSCRIBE_REQUEST_CODE = 16
DISCONNECT_REQUEST_CODE = 12
TICKER_PACKET_CODE = 2
QUOTE_PACKET_CODE = 4
OI_PACKET_CODE = 5
PREV_CLOSE_PACKET_CODE = 6
MARKET_STATUS_PACKET_CODE = 7
FULL_PACKET_CODE = 8
NSE_EQ_EXCHANGE_SEGMENT = "NSE_EQ"
_RESPONSE_HEADER = struct.Struct("<B H B I")
_FLOAT32 = struct.Struct("<f")
_INT32 = struct.Struct("<i")
IST = ZoneInfo("Asia/Kolkata")
_EXCHANGE_SEGMENT_CODES = {
    0: "IDX_I",
    1: "NSE_EQ",
    2: "NSE_EQ",
    3: "NSE_CURRENCY",
    4: "BSE_EQ",
    5: "MCX_COMM",
    7: "BSE_CURRENCY",
    8: "BSE_FNO",
}
_TICK_PACKET_CODES = {TICKER_PACKET_CODE, QUOTE_PACKET_CODE, FULL_PACKET_CODE}
_AUXILIARY_PACKET_CODES = {OI_PACKET_CODE, PREV_CLOSE_PACKET_CODE, MARKET_STATUS_PACKET_CODE}
_SECRET_QUERY_RE = re.compile(r"(?i)\b(access_token|token|clientId|client_id)=([^&\s,'\"<>)]*)")
_AUTH_HEADER_RE = re.compile(r"(?i)\b(authorization\s*[:=]\s*)(bearer\s+)?[A-Za-z0-9._~+/=-]+")
_BEARER_RE = re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]+")
_DHAN_WS_URL_RE = re.compile(r"(?i)\bwss://api-feed\.dhan\.co[^\s,'\"<>)]*")


class DhanLiveTickAdapterStatus:
    DISABLED = "DISABLED"
    AUTH_MISSING = "AUTH_MISSING"
    DISCONNECTED = "DISCONNECTED"
    CONNECTED = "CONNECTED"
    SOCKET_CONNECTED_NO_VALID_TICKS = "SOCKET_CONNECTED_NO_VALID_TICKS"
    SOCKET_CONNECTED_INGESTING = "SOCKET_CONNECTED_INGESTING"
    ERROR = "ERROR"


@dataclass(frozen=True)
class DhanLiveTick:
    symbol: str
    security_id: str
    exchange_segment: str = NSE_EQ_EXCHANGE_SEGMENT
    ltp: float = 0.0
    ltt: int | None = None
    received_at: str = ""
    socket_receive_timestamp: str | None = None
    socket_receive_monotonic: float | None = None
    parse_begin_monotonic: float | None = None
    parse_end_monotonic: float | None = None
    raw_packet_type: int | None = None
    source: str = DHAN_LIVE_TICK_SOURCE

    def as_foundation_tick(self, *, submitted_monotonic: float | None = None) -> dict[str, Any]:
        event_timestamp = None
        event_timestamp_direct_utc = None
        event_timestamp_ist_wall_clock_utc = None
        conversion_mode = "MISSING_LTT"
        if self.ltt is not None:
            try:
                direct = datetime.fromtimestamp(int(self.ltt), tz=timezone.utc)
                ist_wall_clock = direct.replace(tzinfo=IST).astimezone(timezone.utc)
                event_timestamp_direct_utc = direct.isoformat()
                event_timestamp_ist_wall_clock_utc = ist_wall_clock.isoformat()
                socket_ts = _parse_iso(self.socket_receive_timestamp)
                if socket_ts is not None and direct > socket_ts and (direct - socket_ts).total_seconds() > 300:
                    event_timestamp = ist_wall_clock.isoformat()
                    conversion_mode = "IST_WALL_CLOCK_EPOCH_SELECTED_BY_SOCKET_EVIDENCE"
                else:
                    event_timestamp = direct.isoformat()
                    conversion_mode = "UNIX_EPOCH_UTC"
            except (TypeError, ValueError, OSError, OverflowError):
                event_timestamp = None
                conversion_mode = "INVALID_LTT"
        stage_timings = {
            "socket_receive_monotonic": self.socket_receive_monotonic,
            "parse_begin_monotonic": self.parse_begin_monotonic,
            "parse_end_monotonic": self.parse_end_monotonic,
            "submitted_monotonic": submitted_monotonic,
        }
        return {
            "symbol": self.symbol,
            "ltp": self.ltp,
            "received_at": self.received_at,
            "socket_receive_timestamp": self.socket_receive_timestamp,
            "source": self.source,
            "feed_session_id": self.source,
            "connection_id": "DHAN_WS_V2",
            "security_id": self.security_id,
            "exchange_segment": self.exchange_segment,
            "ltt": self.ltt,
            "event_timestamp": event_timestamp,
            "event_timestamp_direct_utc": event_timestamp_direct_utc,
            "event_timestamp_ist_wall_clock_utc": event_timestamp_ist_wall_clock_utc,
            "event_timestamp_conversion_mode": conversion_mode,
            "event_timestamp_source": "DHAN_LIVE_LTT" if event_timestamp else "MISSING_EVENT_TIME_SOURCE",
            "event_timestamp_ambiguous": event_timestamp is None,
            "raw_packet_type": self.raw_packet_type,
            "stage_timings": {k: v for k, v in stage_timings.items() if v is not None},
        }


@dataclass(frozen=True)
class DhanFeedCredentials:
    client_id: str
    access_token: str

    @property
    def present(self) -> bool:
        return bool(self.client_id and self.access_token)


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return str(raw).strip().lower() in {"1", "true", "yes", "on"}


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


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


def _percentile(values: list[float], percentile: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, int(round((len(ordered) - 1) * percentile))))
    return round(float(ordered[index]), 6)


def _latency_summary(values: Iterable[float]) -> dict[str, float | None]:
    sample = [float(v) for v in values]
    return {
        "p50": _percentile(sample, 0.50),
        "p95": _percentile(sample, 0.95),
        "max": round(max(sample), 6) if sample else None,
    }


def _mask_secret(value: str) -> str:
    text = str(value or "")
    if not text:
        return ""
    if len(text) <= 4:
        return "*" * len(text)
    return f"{text[:2]}***{text[-2:]}"


def sanitize_dhan_diagnostic(value: Any, credentials: DhanFeedCredentials | None = None, *, limit: int = 200) -> str:
    text = str(value or "")

    def _redact_url(match: re.Match[str]) -> str:
        raw = match.group(0)
        base = raw.split("?", 1)[0]
        return f"{base}?<redacted>" if "?" in raw else raw

    text = _DHAN_WS_URL_RE.sub(_redact_url, text)
    text = _SECRET_QUERY_RE.sub(lambda match: f"{match.group(1)}=<redacted>", text)
    text = _AUTH_HEADER_RE.sub(lambda match: f"{match.group(1)}{match.group(2) or ''}<redacted>", text)
    text = _BEARER_RE.sub("Bearer <redacted>", text)
    if credentials is not None:
        for secret in (credentials.access_token, credentials.client_id):
            secret_text = str(secret or "")
            if secret_text:
                text = text.replace(secret_text, "<redacted>")
    return text[:limit]


def default_credentials_provider() -> DhanFeedCredentials:
    return DhanFeedCredentials(
        client_id=os.getenv("DHAN_CLIENT_ID", "").strip(),
        access_token=os.getenv("DHAN_ACCESS_TOKEN", "").strip(),
    )


def default_symbol_security_id_resolver(symbols: Iterable[str]) -> dict[str, str]:
    try:
        from app.instruments import find_security_ids

        result = find_security_ids(list(symbols))
    except Exception:
        return {}
    mapping = result.get("mapping") if isinstance(result, dict) else {}
    if not isinstance(mapping, dict):
        return {}
    return {str(k).upper(): str(v).strip() for k, v in mapping.items() if str(v).strip().isdigit()}


def dhan_live_tick_feed_enabled() -> bool:
    if os.getenv("ACTIVE_POSITION_DHAN_WS_ENABLED") is not None:
        return _env_bool("ACTIVE_POSITION_DHAN_WS_ENABLED", False)
    # Deprecated compatibility alias only. Runtime enablement must not require it.
    return _env_bool("DHAN_LIVE_TICK_FEED_ENABLED", False)


def websocket_dependency_present() -> bool:
    if "websocket" in sys.modules:
        return True
    try:
        return find_spec("websocket") is not None
    except Exception:
        return False


def build_dhan_feed_url(credentials: DhanFeedCredentials, *, endpoint: str = DEFAULT_WS_ENDPOINT) -> str:
    query = urlencode(
        {
            "version": "2",
            "token": credentials.access_token,
            "clientId": credentials.client_id,
            "authType": "2",
        }
    )
    return f"{endpoint}?{query}"


def masked_dhan_feed_url(credentials: DhanFeedCredentials, *, endpoint: str = DEFAULT_WS_ENDPOINT) -> str:
    query = urlencode(
        {
            "version": "2",
            "token": _mask_secret(credentials.access_token),
            "clientId": _mask_secret(credentials.client_id),
            "authType": "2",
        }
    )
    return f"{endpoint}?{query}"


def _chunks(rows: list[dict[str, str]], size: int) -> list[list[dict[str, str]]]:
    return [rows[i : i + size] for i in range(0, len(rows), size)]


class DhanLiveTickAdapter:
    def __init__(
        self,
        *,
        enabled: bool | None = None,
        websocket_factory: Callable[[str], Any] | None = None,
        credential_provider: Callable[[], DhanFeedCredentials | dict[str, str] | None] | None = None,
        security_id_resolver: Callable[[Iterable[str]], dict[str, Any]] | None = None,
        tick_engine: OpenPositionTickFeedEngine | Any | None = None,
        endpoint: str = DEFAULT_WS_ENDPOINT,
        max_instruments_per_message: int = DEFAULT_MAX_INSTRUMENTS_PER_MESSAGE,
    ):
        self.enabled = dhan_live_tick_feed_enabled() if enabled is None else bool(enabled)
        self.websocket_factory = websocket_factory
        self.credential_provider = credential_provider or default_credentials_provider
        self.security_id_resolver = security_id_resolver or default_symbol_security_id_resolver
        self.tick_engine = tick_engine or OpenPositionTickFeedEngine(enabled=True)
        self.endpoint = endpoint
        self.max_instruments_per_message = max(1, int(max_instruments_per_message))
        self.status = DhanLiveTickAdapterStatus.DISABLED if not self.enabled else DhanLiveTickAdapterStatus.DISCONNECTED
        self.client: Any = None
        self.last_error: str | None = None
        self.subscribed_symbols: set[str] = set()
        self.security_id_to_symbol: dict[str, str] = {}
        self.symbol_to_security_id: dict[str, str] = {}
        self.last_url_masked: str | None = None
        self._tick_callback: Callable[[dict[str, Any]], Any] | None = None
        self._reader_thread: threading.Thread | None = None
        self._reader_stop: threading.Event | None = None
        self.reader_running: bool = False
        self.reader_started_at: str | None = None
        self.last_message_at: str | None = None
        self.reader_last_error: str | None = None
        self.reader_error_count: int = 0
        self.max_consecutive_reader_errors: int = 20
        self.received_count: int = 0
        self.received_frame_count: int = 0
        self.received_market_packet_count: int = 0
        self.received_ticker_packet_count: int = 0
        self.received_quote_packet_count: int = 0
        self.received_full_packet_count: int = 0
        self.received_prev_close_packet_count: int = 0
        self.received_oi_packet_count: int = 0
        self.received_market_status_packet_count: int = 0
        self.received_control_packet_count: int = 0
        self.parsed_tick_count: int = 0
        self.unsupported_response_code_count: int = 0
        self.unsupported_exchange_segment_count: int = 0
        self.unsupported_packet_type_count: int = 0
        self.malformed_packet_count: int = 0
        self.unknown_security_id_count: int = 0
        self.normalization_error_count: int = 0
        self.ingest_success_count: int = 0
        self.last_supported_packet_type: int | None = None
        self.last_sanitized_parse_error: str | None = None
        self.last_frame_metadata: dict[str, Any] | None = None
        self.recv_timeout: float = 1.0
        self.metrics_window_size: int = 1024
        self._metrics_lock = threading.RLock()
        self.metrics_window_started_at: str = _utc_now()
        self.socket_received_frame_count: int = 0
        self.parsed_event_count: int = 0
        self.enqueued_event_count: int = 0
        self.ingested_event_count: int = 0
        self.dropped_event_count: int = 0
        self.reader_queue_depth: int = 0
        self.reader_queue_high_watermark: int = 0
        self.oldest_queued_event_age_seconds: float = 0.0
        self._exchange_to_socket_receive_lag_seconds: deque[float] = deque(maxlen=self.metrics_window_size)
        self._socket_receive_to_parse_lag_seconds: deque[float] = deque(maxlen=self.metrics_window_size)
        self._parse_to_ingest_start_lag_seconds: deque[float] = deque(maxlen=self.metrics_window_size)
        self._ingest_duration_seconds: deque[float] = deque(maxlen=self.metrics_window_size)
        self._sqlite_commit_duration_seconds: deque[float] = deque(maxlen=self.metrics_window_size)
        self._end_to_end_exchange_to_commit_lag_seconds: deque[float] = deque(maxlen=self.metrics_window_size)

    def _record_latency(self, name: str, value: float | int | None) -> None:
        if value is None:
            return
        try:
            value = float(value)
        except (TypeError, ValueError):
            return
        if value < 0:
            value = 0.0
        metric = getattr(self, name, None)
        if isinstance(metric, deque):
            with self._metrics_lock:
                metric.append(value)

    def _metric_incr(self, name: str, amount: int = 1) -> None:
        with self._metrics_lock:
            setattr(self, name, int(getattr(self, name, 0) or 0) + amount)

    def _metric_set(self, name: str, value: Any) -> None:
        with self._metrics_lock:
            setattr(self, name, value)

    def record_ingest_metrics(self, tick: dict[str, Any], result: dict[str, Any]) -> None:
        with self._metrics_lock:
            self.ingested_event_count += 1
        timings = tick.get("stage_timings") if isinstance(tick, dict) else {}
        if not isinstance(timings, dict):
            timings = {}
        ingest_start = timings.get("ingest_start_monotonic")
        parse_end = timings.get("parse_end_monotonic")
        self._record_latency(
            "_parse_to_ingest_start_lag_seconds",
            float(ingest_start) - float(parse_end) if ingest_start is not None and parse_end is not None else None,
        )
        self._record_latency("_ingest_duration_seconds", result.get("ingest_duration_seconds") or result.get("batch_duration_seconds"))
        self._record_latency("_sqlite_commit_duration_seconds", result.get("sqlite_commit_duration_seconds") or result.get("batch_commit_duration_seconds"))
        exchange_ts = _parse_iso(tick.get("event_timestamp"))
        committed_ts = _parse_iso(result.get("local_commit_timestamp"))
        if exchange_ts is not None and committed_ts is not None:
            self._record_latency(
                "_end_to_end_exchange_to_commit_lag_seconds",
                (committed_ts - exchange_ts).total_seconds(),
            )

    def _reader_is_alive(self) -> bool:
        return self._reader_thread is not None and self._reader_thread.is_alive()

    def _refresh_reader_state(self) -> bool:
        alive = self._reader_is_alive()
        if not alive:
            self._metric_set("reader_running", False)
        return alive

    def _close_client_quietly(self) -> None:
        client = self.client
        self.client = None
        if client is not None and hasattr(client, "close"):
            try:
                client.close()
            except Exception:
                pass

    def _credentials(self) -> DhanFeedCredentials:
        raw = self.credential_provider() if self.credential_provider else None
        if isinstance(raw, DhanFeedCredentials):
            return raw
        if isinstance(raw, dict):
            return DhanFeedCredentials(
                client_id=str(raw.get("client_id") or raw.get("clientId") or "").strip(),
                access_token=str(raw.get("access_token") or raw.get("token") or "").strip(),
            )
        return DhanFeedCredentials(client_id="", access_token="")

    def status_snapshot(self) -> dict[str, Any]:
        credentials = self._credentials()
        reader_running = self._refresh_reader_state()
        websocket_present = websocket_dependency_present()
        now = datetime.now(timezone.utc)
        with self._metrics_lock:
            subscribed = sorted(self.subscribed_symbols)
            last_frame_metadata = dict(self.last_frame_metadata) if isinstance(self.last_frame_metadata, dict) else self.last_frame_metadata
            metrics = {
                "enabled": self.enabled,
                "status": self.status,
                "client_connected": self.client is not None,
                "subscribed": subscribed,
                "error": self.last_error,
                "reader_running": reader_running,
                "reader_started_at": self.reader_started_at,
                "last_message_at": self.last_message_at,
                "reader_last_error": self.reader_last_error,
                "reader_error_count": self.reader_error_count,
                "received_count": self.received_count,
                "received_frame_count": self.received_frame_count,
                "received_market_packet_count": self.received_market_packet_count,
                "received_ticker_packet_count": self.received_ticker_packet_count,
                "received_quote_packet_count": self.received_quote_packet_count,
                "received_full_packet_count": self.received_full_packet_count,
                "received_prev_close_packet_count": self.received_prev_close_packet_count,
                "received_oi_packet_count": self.received_oi_packet_count,
                "received_market_status_packet_count": self.received_market_status_packet_count,
                "received_control_packet_count": self.received_control_packet_count,
                "parsed_tick_count": self.parsed_tick_count,
                "unsupported_response_code_count": self.unsupported_response_code_count,
                "unsupported_exchange_segment_count": self.unsupported_exchange_segment_count,
                "unsupported_packet_type_count": self.unsupported_packet_type_count,
                "malformed_packet_count": self.malformed_packet_count,
                "unknown_security_id_count": self.unknown_security_id_count,
                "normalization_error_count": self.normalization_error_count,
                "ingest_success_count": self.ingest_success_count,
                "last_supported_packet_type": self.last_supported_packet_type,
                "last_sanitized_parse_error": self.last_sanitized_parse_error,
                "last_frame_metadata": last_frame_metadata,
                "socket_received_frame_count": self.socket_received_frame_count,
                "parsed_event_count": self.parsed_event_count,
                "enqueued_event_count": self.enqueued_event_count,
                "ingested_event_count": self.ingested_event_count,
                "dropped_event_count": self.dropped_event_count,
                "reader_queue_depth": self.reader_queue_depth,
                "reader_queue_high_watermark": self.reader_queue_high_watermark,
                "oldest_queued_event_age_seconds": self.oldest_queued_event_age_seconds,
                "exchange_to_socket_receive_lag_values": tuple(self._exchange_to_socket_receive_lag_seconds),
                "socket_receive_to_parse_lag_values": tuple(self._socket_receive_to_parse_lag_seconds),
                "parse_to_ingest_start_lag_values": tuple(self._parse_to_ingest_start_lag_seconds),
                "ingest_duration_values": tuple(self._ingest_duration_seconds),
                "sqlite_commit_duration_values": tuple(self._sqlite_commit_duration_seconds),
                "end_to_end_exchange_to_commit_lag_values": tuple(self._end_to_end_exchange_to_commit_lag_seconds),
                "metrics_window_started_at": self.metrics_window_started_at,
            }
        metrics_window_started_at = _parse_iso(metrics["metrics_window_started_at"]) or now
        return {
            "enabled": metrics["enabled"],
            "status": metrics["status"],
            "websocket_dependency_present": websocket_present,
            "connected": metrics["client_connected"]
            and metrics["status"]
            in {
                DhanLiveTickAdapterStatus.CONNECTED,
                DhanLiveTickAdapterStatus.SOCKET_CONNECTED_NO_VALID_TICKS,
                DhanLiveTickAdapterStatus.SOCKET_CONNECTED_INGESTING,
            },
            "subscribed": metrics["subscribed"],
            "endpoint_name": "dhan-v2-market-feed",
            "endpoint_version": "2",
            "auth_configured": credentials.present,
            "error": metrics["error"],
            "reader_running": metrics["reader_running"],
            "reader_started_at": metrics["reader_started_at"],
            "last_message_at": metrics["last_message_at"],
            "reader_last_error": metrics["reader_last_error"],
            "reader_error_count": metrics["reader_error_count"],
            "received_count": metrics["received_count"],
            "received_frame_count": metrics["received_frame_count"],
            "received_market_packet_count": metrics["received_market_packet_count"],
            "received_ticker_packet_count": metrics["received_ticker_packet_count"],
            "received_quote_packet_count": metrics["received_quote_packet_count"],
            "received_full_packet_count": metrics["received_full_packet_count"],
            "received_prev_close_packet_count": metrics["received_prev_close_packet_count"],
            "received_oi_packet_count": metrics["received_oi_packet_count"],
            "received_market_status_packet_count": metrics["received_market_status_packet_count"],
            "received_control_packet_count": metrics["received_control_packet_count"],
            "parsed_tick_count": metrics["parsed_tick_count"],
            "unsupported_response_code_count": metrics["unsupported_response_code_count"],
            "unsupported_exchange_segment_count": metrics["unsupported_exchange_segment_count"],
            "unsupported_packet_type_count": metrics["unsupported_packet_type_count"],
            "malformed_packet_count": metrics["malformed_packet_count"],
            "unknown_security_id_count": metrics["unknown_security_id_count"],
            "normalization_error_count": metrics["normalization_error_count"],
            "ingest_success_count": metrics["ingest_success_count"],
            "last_supported_packet_type": metrics["last_supported_packet_type"],
            "last_sanitized_parse_error": metrics["last_sanitized_parse_error"],
            "last_frame_metadata": metrics["last_frame_metadata"],
            "socket_received_frame_count": metrics["socket_received_frame_count"],
            "parsed_event_count": metrics["parsed_event_count"],
            "enqueued_event_count": metrics["enqueued_event_count"],
            "ingested_event_count": metrics["ingested_event_count"],
            "dropped_event_count": metrics["dropped_event_count"],
            "reader_queue_depth": metrics["reader_queue_depth"],
            "reader_queue_high_watermark": metrics["reader_queue_high_watermark"],
            "oldest_queued_event_age_seconds": round(metrics["oldest_queued_event_age_seconds"], 6),
            "exchange_to_socket_receive_lag_seconds": _latency_summary(metrics["exchange_to_socket_receive_lag_values"]),
            "socket_receive_to_parse_lag_seconds": _latency_summary(metrics["socket_receive_to_parse_lag_values"]),
            "parse_to_ingest_start_lag_seconds": _latency_summary(metrics["parse_to_ingest_start_lag_values"]),
            "ingest_duration_seconds": _latency_summary(metrics["ingest_duration_values"]),
            "sqlite_commit_duration_seconds": _latency_summary(metrics["sqlite_commit_duration_values"]),
            "end_to_end_exchange_to_commit_lag_seconds": _latency_summary(metrics["end_to_end_exchange_to_commit_lag_values"]),
            "metrics_window_seconds": round((now - metrics_window_started_at).total_seconds(), 6),
        }

    def connect(self) -> dict[str, Any]:
        if not self.enabled:
            self._close_client_quietly()
            self.last_url_masked = None
            self.status = DhanLiveTickAdapterStatus.DISABLED
            return self.status_snapshot()
        credentials = self._credentials()
        if not credentials.present:
            self._close_client_quietly()
            self.last_url_masked = None
            self.status = DhanLiveTickAdapterStatus.AUTH_MISSING
            self.last_error = "DHAN_FEED_CREDENTIALS_MISSING"
            return self.status_snapshot()
        url = build_dhan_feed_url(credentials, endpoint=self.endpoint)
        self.last_url_masked = masked_dhan_feed_url(credentials, endpoint=self.endpoint)
        try:
            factory = self.websocket_factory
            if factory is None:
                try:
                    from websocket import create_connection
                except Exception as exc:
                    self.client = None
                    self.status = DhanLiveTickAdapterStatus.ERROR
                    self.last_error = "DEPENDENCY_MISSING: websocket create_connection unavailable"
                    detail = sanitize_dhan_diagnostic(exc, credentials)
                    if detail:
                        self.last_error = sanitize_dhan_diagnostic(f"{self.last_error}: {detail}", credentials)
                    return self.status_snapshot()

                factory = create_connection
            self.client = factory(url)
            if hasattr(self.client, "settimeout"):
                try:
                    self.client.settimeout(self.recv_timeout)
                except Exception:
                    pass
            self.status = DhanLiveTickAdapterStatus.CONNECTED
            self.last_error = None
        except Exception as exc:
            self.client = None
            self.status = DhanLiveTickAdapterStatus.ERROR
            self.last_error = sanitize_dhan_diagnostic(exc, credentials)
        return self.status_snapshot()

    def _send_json(self, message: dict[str, Any]) -> None:
        if self.client is None:
            return
        payload = json.dumps(message, separators=(",", ":"))
        if hasattr(self.client, "send"):
            self.client.send(payload)
        elif hasattr(self.client, "send_json"):
            self.client.send_json(message)

    def _mapped_instruments(self, symbols: Iterable[Any]) -> tuple[list[dict[str, str]], list[str]]:
        normalized = [symbol for symbol in (normalize_symbol(s) for s in symbols or []) if symbol]
        if not normalized:
            return [], []
        mapping = self.security_id_resolver(normalized) if self.security_id_resolver else {}
        instruments: list[dict[str, str]] = []
        skipped: list[str] = []
        for symbol in normalized:
            security_id = str(mapping.get(symbol) or "").strip() if isinstance(mapping, dict) else ""
            if not security_id.isdigit():
                skipped.append(symbol)
                continue
            instruments.append({"ExchangeSegment": NSE_EQ_EXCHANGE_SEGMENT, "SecurityId": security_id})
            self.symbol_to_security_id[symbol] = security_id
            self.security_id_to_symbol[security_id] = symbol
        return instruments, skipped

    def build_subscribe_messages(self, symbols: Iterable[Any]) -> tuple[list[dict[str, Any]], list[str]]:
        instruments, skipped = self._mapped_instruments(symbols)
        messages = [
            {"RequestCode": TICKER_SUBSCRIBE_REQUEST_CODE, "InstrumentCount": len(chunk), "InstrumentList": chunk}
            for chunk in _chunks(instruments, self.max_instruments_per_message)
            if chunk
        ]
        return messages, skipped

    def subscribe(self, open_position_symbols: Iterable[Any], callback: Any = None) -> dict[str, Any]:
        if not self.enabled:
            self.status = DhanLiveTickAdapterStatus.DISABLED
            return self.status_snapshot() | {"sent": 0, "skipped": []}
        if self.client is None:
            self.connect()
        if self.status != DhanLiveTickAdapterStatus.CONNECTED:
            return self.status_snapshot() | {"sent": 0, "skipped": []}
        messages, skipped = self.build_subscribe_messages(open_position_symbols)
        sent = 0
        try:
            if callable(callback):
                self._tick_callback = callback
            for message in messages:
                self._send_json(message)
                sent += 1
                for item in message["InstrumentList"]:
                    symbol = self.security_id_to_symbol.get(str(item["SecurityId"]))
                    if symbol:
                        with self._metrics_lock:
                            self.subscribed_symbols.add(symbol)
            self.last_error = None
        except Exception as exc:
            self.status = DhanLiveTickAdapterStatus.ERROR
            self.last_error = sanitize_dhan_diagnostic(exc, self._credentials())
        return self.status_snapshot() | {"sent": sent, "skipped": skipped}

    def unsubscribe(self, symbols: Iterable[Any]) -> dict[str, Any]:
        normalized = [symbol for symbol in (normalize_symbol(s) for s in symbols or []) if symbol]
        instruments = []
        for symbol in normalized:
            security_id = self.symbol_to_security_id.get(symbol)
            if security_id:
                instruments.append({"ExchangeSegment": NSE_EQ_EXCHANGE_SEGMENT, "SecurityId": security_id})
        sent = 0
        try:
            if self.client is not None:
                for chunk in _chunks(instruments, self.max_instruments_per_message):
                    if not chunk:
                        continue
                    self._send_json({"RequestCode": TICKER_UNSUBSCRIBE_REQUEST_CODE, "InstrumentCount": len(chunk), "InstrumentList": chunk})
                    sent += 1
            for symbol in normalized:
                with self._metrics_lock:
                    self.subscribed_symbols.discard(symbol)
                security_id = self.symbol_to_security_id.pop(symbol, None)
                if security_id:
                    self.security_id_to_symbol.pop(security_id, None)
            with self._metrics_lock:
                subscribed_empty = not self.subscribed_symbols
            if subscribed_empty:
                self._tick_callback = None
            self.last_error = None
        except Exception as exc:
            self.status = DhanLiveTickAdapterStatus.ERROR
            self.last_error = sanitize_dhan_diagnostic(exc, self._credentials())
        return self.status_snapshot() | {"sent": sent, "removed": normalized}

    def start_reader(self, callback: Any = None) -> dict[str, Any]:
        if self._reader_is_alive():
            return self.status_snapshot()
        if not self.enabled:
            self._metric_set("reader_last_error", "adapter disabled")
            return self.status_snapshot()
        if self.client is None or self.status != DhanLiveTickAdapterStatus.CONNECTED:
            self._metric_set("reader_last_error", "not connected")
            return self.status_snapshot()
        if callback is not None:
            self._tick_callback = callback
        self._reader_stop = threading.Event()
        with self._metrics_lock:
            self.reader_running = True
            self.reader_started_at = _utc_now()
            self.reader_last_error = None
            self.reader_error_count = 0
            self.last_message_at = None
        self._reader_thread = threading.Thread(
            target=self._reader_loop,
            name="dhan-live-tick-reader",
            daemon=True,
        )
        self._reader_thread.start()
        return self.status_snapshot()

    def stop_reader(self) -> None:
        if self._reader_stop is not None:
            self._reader_stop.set()
        if self._reader_is_alive():
            self._reader_thread.join(timeout=3)
        self._reader_thread = None
        self._reader_stop = None
        self._metric_set("reader_running", False)

    def _reader_loop(self) -> None:
        stop = self._reader_stop
        try:
            while stop is not None and not stop.is_set():
                try:
                    raw = self.client.recv()
                except Exception as exc:
                    sanitized_error = sanitize_dhan_diagnostic(exc, self._credentials())
                    with self._metrics_lock:
                        self.reader_error_count += 1
                        self.reader_last_error = sanitized_error
                        reader_error_count = self.reader_error_count
                    if reader_error_count >= self.max_consecutive_reader_errors:
                        self.status = DhanLiveTickAdapterStatus.ERROR
                        self.last_error = sanitized_error
                        break
                    if stop is not None:
                        stop.wait(0.5)
                    continue
                if raw is None:
                    continue
                socket_receive_monotonic = time.monotonic()
                socket_receive_timestamp = _utc_now()
                with self._metrics_lock:
                    self.reader_error_count = 0
                    self.received_count += 1
                    self.last_message_at = socket_receive_timestamp
                    self.received_frame_count += 1
                    self.socket_received_frame_count += 1
                if isinstance(raw, memoryview):
                    raw = raw.tobytes()
                if isinstance(raw, (bytes, bytearray)):
                    try:
                        try:
                            self.on_binary_message(
                                raw,
                                socket_receive_timestamp=socket_receive_timestamp,
                                socket_receive_monotonic=socket_receive_monotonic,
                            )
                        except TypeError:
                            self.on_binary_message(raw)
                    except Exception as exc:
                        self._metric_set("reader_last_error", sanitize_dhan_diagnostic(exc, self._credentials()))
                else:
                    with self._metrics_lock:
                        self.received_control_packet_count += 1
                        self.last_frame_metadata = {"frame_type": type(raw).__name__, "classification": "CONTROL_OR_TEXT"}
        finally:
            self._metric_set("reader_running", False)

    def stop(self) -> dict[str, Any]:
        self.stop_reader()
        try:
            if self.client is not None:
                self._send_json({"RequestCode": DISCONNECT_REQUEST_CODE})
                if hasattr(self.client, "close"):
                    self.client.close()
        except Exception as exc:
            self.status = DhanLiveTickAdapterStatus.ERROR
            self.last_error = sanitize_dhan_diagnostic(exc, self._credentials())
            return self.status_snapshot()
        finally:
            self.client = None
            with self._metrics_lock:
                self.subscribed_symbols = set()
            self._tick_callback = None
        self.status = DhanLiveTickAdapterStatus.DISCONNECTED if self.enabled else DhanLiveTickAdapterStatus.DISABLED
        self.last_error = None
        return self.status_snapshot()

    def _packet_message_length(self, data: bytes, offset: int = 0) -> int | None:
        try:
            if len(data) - offset < _RESPONSE_HEADER.size:
                return None
            _packet_type, message_length, _exchange_code, _security_id_raw = _RESPONSE_HEADER.unpack_from(data, offset)
            return int(message_length)
        except Exception:
            return None

    def parse_frame(
        self,
        frame: bytes | bytearray | memoryview,
        *,
        socket_receive_timestamp: str | None = None,
        socket_receive_monotonic: float | None = None,
        parse_begin_monotonic: float | None = None,
        parse_end_monotonic: float | None = None,
    ) -> list[DhanLiveTick]:
        data = bytes(frame)
        if not data:
            return []
        ticks: list[DhanLiveTick] = []
        offset = 0
        while offset < len(data):
            if len(data) - offset < _RESPONSE_HEADER.size:
                with self._metrics_lock:
                    self.malformed_packet_count += 1
                    self.last_sanitized_parse_error = "DHAN_MALFORMED_PACKET_SHORT_HEADER"
                break
            length = self._packet_message_length(data, offset)
            remaining = len(data) - offset
            if length is None or length <= 0:
                with self._metrics_lock:
                    self.malformed_packet_count += 1
                    self.last_sanitized_parse_error = "DHAN_MALFORMED_PACKET_BAD_LENGTH"
                break
            if length > remaining:
                with self._metrics_lock:
                    self.malformed_packet_count += 1
                    self.last_sanitized_parse_error = "DHAN_MALFORMED_PACKET_TRUNCATED"
                break
            packet = data[offset : offset + length]
            tick = self.parse_packet(
                packet,
                count_diagnostics=True,
                socket_receive_timestamp=socket_receive_timestamp,
                socket_receive_monotonic=socket_receive_monotonic,
                parse_begin_monotonic=parse_begin_monotonic,
                parse_end_monotonic=parse_end_monotonic,
            )
            if tick is not None:
                ticks.append(tick)
            offset += length
        return ticks

    def parse_packet(
        self,
        packet: bytes | bytearray | memoryview,
        *,
        count_diagnostics: bool = False,
        socket_receive_timestamp: str | None = None,
        socket_receive_monotonic: float | None = None,
        parse_begin_monotonic: float | None = None,
        parse_end_monotonic: float | None = None,
    ) -> DhanLiveTick | None:
        try:
            data = bytes(packet)
            if len(data) < _RESPONSE_HEADER.size:
                if count_diagnostics:
                    with self._metrics_lock:
                        self.malformed_packet_count += 1
                        self.last_sanitized_parse_error = "DHAN_MALFORMED_PACKET_SHORT_HEADER"
                return None
            packet_type, message_length, exchange_code, security_id_raw = _RESPONSE_HEADER.unpack_from(data, 0)
            packet_length = int(message_length or len(data))
            with self._metrics_lock:
                self.last_frame_metadata = {
                    "frame_length": len(data),
                    "packet_length": packet_length,
                    "response_code": packet_type,
                    "exchange_segment": _EXCHANGE_SEGMENT_CODES.get(exchange_code),
                    "security_id": str(security_id_raw),
                    "packet_type": packet_type,
                }
            if packet_type in _AUXILIARY_PACKET_CODES:
                if count_diagnostics:
                    with self._metrics_lock:
                        if packet_type == PREV_CLOSE_PACKET_CODE:
                            self.received_prev_close_packet_count += 1
                        elif packet_type == OI_PACKET_CODE:
                            self.received_oi_packet_count += 1
                        elif packet_type == MARKET_STATUS_PACKET_CODE:
                            self.received_market_status_packet_count += 1
                        self.last_sanitized_parse_error = None
                return None
            if packet_type not in _TICK_PACKET_CODES:
                if count_diagnostics:
                    with self._metrics_lock:
                        if packet_type in {TICKER_SUBSCRIBE_REQUEST_CODE, TICKER_UNSUBSCRIBE_REQUEST_CODE, DISCONNECT_REQUEST_CODE}:
                            self.received_control_packet_count += 1
                        else:
                            self.unsupported_response_code_count += 1
                            self.unsupported_packet_type_count += 1
                            self.last_sanitized_parse_error = f"DHAN_UNSUPPORTED_PACKET_TYPE:{packet_type}"
                return None
            if count_diagnostics:
                with self._metrics_lock:
                    self.received_market_packet_count += 1
                    self.last_supported_packet_type = packet_type
                    if packet_type == TICKER_PACKET_CODE:
                        self.received_ticker_packet_count += 1
                    elif packet_type == QUOTE_PACKET_CODE:
                        self.received_quote_packet_count += 1
                    elif packet_type == FULL_PACKET_CODE:
                        self.received_full_packet_count += 1
            exchange_segment = _EXCHANGE_SEGMENT_CODES.get(exchange_code)
            if exchange_segment != NSE_EQ_EXCHANGE_SEGMENT:
                if count_diagnostics:
                    with self._metrics_lock:
                        self.unsupported_exchange_segment_count += 1
                        self.last_sanitized_parse_error = f"DHAN_UNSUPPORTED_EXCHANGE_SEGMENT:{exchange_code}"
                return None
            if len(data) < _RESPONSE_HEADER.size + _FLOAT32.size:
                if count_diagnostics:
                    with self._metrics_lock:
                        self.malformed_packet_count += 1
                        self.last_sanitized_parse_error = "DHAN_MALFORMED_PACKET_SHORT_LTP"
                return None
            ltp = float(_FLOAT32.unpack_from(data, _RESPONSE_HEADER.size)[0])
            if not math.isfinite(ltp) or ltp <= 0:
                if count_diagnostics:
                    with self._metrics_lock:
                        self.malformed_packet_count += 1
                        self.last_sanitized_parse_error = "DHAN_MALFORMED_PACKET_NON_POSITIVE_LTP"
                return None
            ltt = None
            if packet_type == TICKER_PACKET_CODE and len(data) >= 16:
                ltt = int(_INT32.unpack_from(data, 12)[0])
            elif packet_type in {QUOTE_PACKET_CODE, FULL_PACKET_CODE} and len(data) >= 18:
                ltt = int(_INT32.unpack_from(data, 14)[0])
            if ltt is not None and ltt <= 0:
                ltt = None
            security_id = str(security_id_raw)
            symbol = self.security_id_to_symbol.get(security_id)
            if not symbol:
                if count_diagnostics:
                    with self._metrics_lock:
                        self.unknown_security_id_count += 1
                        self.last_sanitized_parse_error = "DHAN_SECURITY_ID_NOT_IN_ACTIVE_REGISTRY"
                return None
            return DhanLiveTick(
                symbol=symbol,
                security_id=security_id,
                exchange_segment=exchange_segment,
                ltp=ltp,
                ltt=ltt,
                received_at=_utc_now(),
                socket_receive_timestamp=socket_receive_timestamp,
                socket_receive_monotonic=socket_receive_monotonic,
                parse_begin_monotonic=parse_begin_monotonic,
                parse_end_monotonic=parse_end_monotonic,
                raw_packet_type=packet_type,
            )
        except Exception:
            if count_diagnostics:
                with self._metrics_lock:
                    self.malformed_packet_count += 1
                    self.last_sanitized_parse_error = "DHAN_PACKET_PARSE_EXCEPTION"
            return None

    def on_binary_message(
        self,
        packet: bytes | bytearray | memoryview,
        *,
        socket_receive_timestamp: str | None = None,
        socket_receive_monotonic: float | None = None,
    ) -> DhanLiveTick | None:
        socket_receive_timestamp = socket_receive_timestamp or _utc_now()
        socket_receive_monotonic = socket_receive_monotonic if socket_receive_monotonic is not None else time.monotonic()
        parse_begin_monotonic = time.monotonic()
        ticks = self.parse_frame(
            packet,
            socket_receive_timestamp=socket_receive_timestamp,
            socket_receive_monotonic=socket_receive_monotonic,
            parse_begin_monotonic=parse_begin_monotonic,
            parse_end_monotonic=None,
        )
        parse_end_monotonic = time.monotonic()
        if ticks:
            ticks = [
                DhanLiveTick(
                    **{
                        **tick.__dict__,
                        "parse_end_monotonic": parse_end_monotonic,
                    }
                )
                for tick in ticks
            ]
        self._record_latency("_socket_receive_to_parse_lag_seconds", parse_begin_monotonic - socket_receive_monotonic)
        if not ticks:
            if self.client is not None and self.status == DhanLiveTickAdapterStatus.CONNECTED:
                self.status = DhanLiveTickAdapterStatus.SOCKET_CONNECTED_NO_VALID_TICKS
            return None
        first_tick = ticks[0]
        delivered = 0
        failed = 0
        for tick in ticks:
            with self._metrics_lock:
                self.parsed_tick_count += 1
                self.parsed_event_count += 1
            try:
                submitted_monotonic = time.monotonic()
                foundation_tick = tick.as_foundation_tick(submitted_monotonic=submitted_monotonic)
                self._metric_incr("enqueued_event_count")
                exchange_ts = _parse_iso(foundation_tick.get("event_timestamp"))
                socket_ts = _parse_iso(socket_receive_timestamp)
                if exchange_ts is not None and socket_ts is not None:
                    self._record_latency("_exchange_to_socket_receive_lag_seconds", (socket_ts - exchange_ts).total_seconds())
                if self._tick_callback is not None:
                    self._tick_callback(foundation_tick)
                elif hasattr(self.tick_engine, "on_tick"):
                    self.tick_engine.on_tick(foundation_tick)
                delivered += 1
            except Exception as exc:
                failed += 1
                self._metric_incr("dropped_event_count")
                self.status = DhanLiveTickAdapterStatus.ERROR
                self.last_error = sanitize_dhan_diagnostic(exc, self._credentials())
        with self._metrics_lock:
            self.ingest_success_count += delivered
            self.normalization_error_count += failed
        if delivered:
            self.status = DhanLiveTickAdapterStatus.SOCKET_CONNECTED_INGESTING
        return first_tick
