from __future__ import annotations

import os
import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Iterable
from zoneinfo import ZoneInfo

from app.storage import read_json, write_json

ACTIVE_TICK_CACHE_FILE = "active_position_tick_cache.json"
ACTIVE_TICK_SOURCE = "ACTIVE_POSITION_TICK_FEED"
DEFAULT_STALE_SECONDS = 2.0
DEFAULT_MAX_SYMBOLS = 10
DEFAULT_REST_FALLBACK_MIN_INTERVAL_SECONDS = 1.0
IST = ZoneInfo("Asia/Kolkata")


class TickFeedStatus:
    DISABLED = "DISABLED"
    DISCONNECTED = "DISCONNECTED"
    CONNECTED = "CONNECTED"
    STALE = "STALE"
    ERROR = "ERROR"


@dataclass(frozen=True)
class OpenPositionTick:
    symbol: str
    ltp: float
    received_at: str
    event_timestamp: str | None = None
    event_timestamp_source: str = "MISSING_EVENT_TIME_SOURCE"
    event_timestamp_ambiguous: bool = True
    source: str = ACTIVE_TICK_SOURCE
    feed_status: str = TickFeedStatus.CONNECTED
    stale_seconds: float = 0.0
    sequence: int | None = None
    diagnostic: str | None = None

    def as_cache_row(self) -> dict[str, Any]:
        row: dict[str, Any] = {
            "symbol": self.symbol,
            "ltp": self.ltp,
            "received_at": self.received_at,
            "event_timestamp": self.event_timestamp,
            "event_timestamp_source": self.event_timestamp_source,
            "event_timestamp_ambiguous": self.event_timestamp_ambiguous,
            "source": self.source,
            "feed_status": self.feed_status,
            "stale_seconds": self.stale_seconds,
        }
        if self.sequence is not None:
            row["sequence"] = self.sequence
        if self.diagnostic:
            row["diagnostic"] = self.diagnostic
        return row


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _parse_utc_dt(value: Any) -> datetime | None:
    if value in {None, ""}:
        return None
    text = str(value).strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except Exception:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _safe_float(value: Any, default: float | None = None) -> float | None:
    try:
        if value in {None, ""}:
            return default
        return float(value)
    except Exception:
        return default


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return str(raw).strip().lower() in {"1", "true", "yes", "on"}


def active_tick_feed_enabled() -> bool:
    return _env_bool("ACTIVE_POSITION_TICK_FEED_ENABLED", False)


def rest_fallback_enabled() -> bool:
    return _env_bool("ACTIVE_POSITION_REST_FALLBACK_ENABLED", False)


def active_tick_stale_seconds() -> float:
    try:
        return max(0.1, float(os.getenv("ACTIVE_POSITION_TICK_STALE_SECONDS", str(DEFAULT_STALE_SECONDS)) or DEFAULT_STALE_SECONDS))
    except Exception:
        return DEFAULT_STALE_SECONDS


def active_position_max_symbols() -> int:
    try:
        return max(1, int(float(os.getenv("ACTIVE_POSITION_MAX_SYMBOLS", str(DEFAULT_MAX_SYMBOLS)) or DEFAULT_MAX_SYMBOLS)))
    except Exception:
        return DEFAULT_MAX_SYMBOLS


def normalize_symbol(symbol: Any) -> str | None:
    normalized = str(symbol or "").strip().upper()
    if not normalized or len(normalized) > 32:
        return None
    if not re.fullmatch(r"[A-Z0-9][A-Z0-9&.\-]*", normalized):
        return None
    return normalized


def open_paper_position_symbols(positions: Iterable[Any], *, max_symbols: int | None = None) -> list[str]:
    cap = active_position_max_symbols() if max_symbols is None else max(1, int(max_symbols))
    symbols: list[str] = []
    seen: set[str] = set()
    for pos in positions or []:
        if not isinstance(pos, dict):
            continue
        if str(pos.get("status", "")).upper() != "OPEN":
            continue
        mode = str(pos.get("mode") or pos.get("trading_mode") or "PAPER").upper()
        source = str(pos.get("source") or pos.get("order_source") or mode).upper()
        if "LIVE" in {mode, source} or bool(pos.get("live_position")):
            continue
        if mode != "PAPER" and source != "PAPER" and pos.get("paper") is not True:
            continue
        symbol = normalize_symbol(pos.get("symbol"))
        if not symbol or symbol in seen:
            continue
        symbols.append(symbol)
        seen.add(symbol)
        if len(symbols) >= cap:
            break
    return symbols


class OpenPositionTickCache:
    def __init__(self, cache_file: str = ACTIVE_TICK_CACHE_FILE):
        self.cache_file = cache_file

    def _read(self) -> dict[str, Any]:
        cache = read_json(self.cache_file, {}) or {}
        return cache if isinstance(cache, dict) else {}

    def rows(self) -> dict[str, Any]:
        cache = self._read()
        rows = cache.get("ticks")
        return rows if isinstance(rows, dict) else {}

    def write_tick(
        self,
        symbol: Any,
        ltp: Any,
        *,
        event_timestamp: Any = None,
        received_at: Any = None,
        event_timestamp_source: str | None = None,
        event_timestamp_ambiguous: bool | None = None,
        feed_status: str = TickFeedStatus.CONNECTED,
        sequence: Any = None,
        diagnostic: str | None = None,
    ) -> dict[str, Any] | None:
        normalized = normalize_symbol(symbol)
        price = _safe_float(ltp)
        if not normalized or price is None or price <= 0:
            return None
        parsed_received = _parse_utc_dt(received_at) if received_at else None
        received_timestamp = (parsed_received or datetime.now(timezone.utc)).isoformat()
        parsed_event = _parse_utc_dt(event_timestamp) if event_timestamp else None
        source = str(event_timestamp_source or "MISSING_EVENT_TIME_SOURCE").upper()
        ambiguous = bool(event_timestamp_ambiguous) if event_timestamp_ambiguous is not None else parsed_event is None
        seq = None
        try:
            seq = int(sequence) if sequence not in {None, ""} else None
        except Exception:
            seq = None
        row = OpenPositionTick(
            symbol=normalized,
            ltp=price,
            received_at=received_timestamp,
            event_timestamp=parsed_event.isoformat() if parsed_event else None,
            event_timestamp_source=source,
            event_timestamp_ambiguous=ambiguous,
            feed_status=feed_status,
            stale_seconds=0.0,
            sequence=seq,
            diagnostic=diagnostic,
        ).as_cache_row()
        cache = self._read()
        ticks = cache.get("ticks") if isinstance(cache.get("ticks"), dict) else {}
        ticks[normalized] = row
        cache.update(
            {
                "updated_at": _utc_now(),
                "source": ACTIVE_TICK_SOURCE,
                "feed_status": feed_status,
                "ticks": ticks,
            }
        )
        write_json(self.cache_file, cache)
        return row

    def context(self, symbol: Any, *, stale_seconds: float | None = None, now: datetime | None = None) -> dict[str, Any]:
        normalized = normalize_symbol(symbol)
        ttl = active_tick_stale_seconds() if stale_seconds is None else float(stale_seconds)
        if not normalized:
            return {"price": None, "fresh": False, "source": "ACTIVE_TICK_MALFORMED_SYMBOL", "timestamp": None}
        row = self.rows().get(normalized)
        if not isinstance(row, dict):
            return {"price": None, "fresh": False, "source": "ACTIVE_TICK_MISSING", "timestamp": None}
        price = _safe_float(row.get("ltp"))
        event = _parse_utc_dt(row.get("event_timestamp"))
        received = _parse_utc_dt(row.get("received_at"))
        ambiguous = bool(row.get("event_timestamp_ambiguous") or event is None)
        if price is None or price <= 0 or received is None:
            return {
                "price": None,
                "fresh": False,
                "source": "ACTIVE_TICK_INVALID",
                "timestamp": row.get("received_at"),
                "feed_status": row.get("feed_status"),
                "diagnostic": row.get("diagnostic") or "invalid active tick cache row",
            }
        current = now.astimezone(timezone.utc) if now else datetime.now(timezone.utc)
        age = (current - event).total_seconds() if event is not None else None
        fresh = bool(
            event is not None
            and not ambiguous
            and event.astimezone(IST).date() == current.astimezone(IST).date()
            and age is not None
            and -30 <= age <= ttl
            and str(row.get("feed_status") or TickFeedStatus.CONNECTED).upper() != TickFeedStatus.DISCONNECTED
        )
        return {
            "price": price,
            "fresh": bool(fresh),
            "source": ACTIVE_TICK_SOURCE if fresh else "ACTIVE_TICK_EVENT_TIME_MISSING" if event is None else "ACTIVE_TICK_STALE",
            "timestamp": row.get("event_timestamp"),
            "event_timestamp": row.get("event_timestamp"),
            "received_timestamp": row.get("received_at"),
            "event_timestamp_source": row.get("event_timestamp_source"),
            "event_timestamp_ambiguous": ambiguous,
            "feed_status": row.get("feed_status"),
            "stale_seconds": max(0.0, round(age, 3)) if age is not None else None,
            "sequence": row.get("sequence"),
            "diagnostic": row.get("diagnostic") if fresh else row.get("diagnostic") or "active position tick stale or disconnected",
        }


class RestFallbackLimiter:
    def __init__(self, min_interval_seconds: float = DEFAULT_REST_FALLBACK_MIN_INTERVAL_SECONDS, clock: Callable[[], float] | None = None):
        self.min_interval_seconds = max(DEFAULT_REST_FALLBACK_MIN_INTERVAL_SECONDS, float(min_interval_seconds))
        self.clock = clock or time.monotonic
        self._last_request_at: float | None = None

    def allow(self) -> bool:
        now = self.clock()
        if self._last_request_at is None or now - self._last_request_at >= self.min_interval_seconds:
            self._last_request_at = now
            return True
        return False


class OpenPositionTickFeedEngine:
    def __init__(
        self,
        *,
        stream_client: Any = None,
        positions_loader: Callable[[], Iterable[Any]] | None = None,
        cache: OpenPositionTickCache | None = None,
        enabled: bool | None = None,
        max_symbols: int | None = None,
    ):
        self.stream_client = stream_client
        self.positions_loader = positions_loader or (lambda: read_json("positions.json", []) or [])
        self.cache = cache or OpenPositionTickCache()
        self.enabled = active_tick_feed_enabled() if enabled is None else bool(enabled)
        self.max_symbols = active_position_max_symbols() if max_symbols is None else max(1, int(max_symbols))
        self.subscribed_symbols: set[str] = set()
        self.status = TickFeedStatus.DISABLED if not self.enabled else TickFeedStatus.DISCONNECTED
        self.last_error: str | None = None

    def target_symbols(self) -> list[str]:
        return open_paper_position_symbols(self.positions_loader(), max_symbols=self.max_symbols)

    def on_tick(self, tick: Any = None, *, symbol: Any = None, ltp: Any = None, received_at: Any = None, sequence: Any = None) -> dict[str, Any] | None:
        event_timestamp = None
        event_timestamp_source = None
        event_timestamp_ambiguous = None
        if isinstance(tick, dict):
            symbol = tick.get("symbol", symbol)
            ltp = tick.get("ltp", tick.get("price", ltp))
            received_at = tick.get("received_at", tick.get("timestamp", received_at))
            sequence = tick.get("sequence", tick.get("version", sequence))
            event_timestamp = tick.get("event_timestamp") or tick.get("event_time")
            event_timestamp_source = tick.get("event_timestamp_source")
            event_timestamp_ambiguous = tick.get("event_timestamp_ambiguous")
        return self.cache.write_tick(
            symbol,
            ltp,
            event_timestamp=event_timestamp,
            received_at=received_at,
            event_timestamp_source=event_timestamp_source,
            event_timestamp_ambiguous=event_timestamp_ambiguous,
            feed_status=self.status if self.status != TickFeedStatus.DISABLED else TickFeedStatus.CONNECTED,
            sequence=sequence,
        )

    def sync_subscriptions(self) -> dict[str, Any]:
        if not self.enabled:
            self.status = TickFeedStatus.DISABLED
            return {"started": False, "status": self.status, "subscribed": [], "added": [], "removed": []}
        targets = set(self.target_symbols())
        added = sorted(targets - self.subscribed_symbols)
        removed = sorted(self.subscribed_symbols - targets)
        if self.stream_client is None:
            self.subscribed_symbols = set()
            self.status = TickFeedStatus.DISCONNECTED
            self.last_error = "NO_STREAM_CLIENT_ADAPTER_CONFIGURED"
            return {
                "started": False,
                "status": self.status,
                "subscribed": [],
                "targets": sorted(targets),
                "added": [],
                "removed": removed,
                "diagnostic": "tick feed enabled but no stream client adapter is configured",
                "real_feed_connected": False,
                "error": self.last_error,
            }
        if targets and not hasattr(self.stream_client, "subscribe"):
            self.subscribed_symbols = set()
            self.status = TickFeedStatus.DISCONNECTED
            self.last_error = "STREAM_CLIENT_SUBSCRIBE_UNAVAILABLE"
            return {
                "started": False,
                "status": self.status,
                "subscribed": [],
                "targets": sorted(targets),
                "added": [],
                "removed": removed,
                "diagnostic": "stream client adapter does not expose subscribe",
                "real_feed_connected": False,
                "error": self.last_error,
            }
        try:
            if added and hasattr(self.stream_client, "subscribe"):
                self.stream_client.subscribe(added, self.on_tick)
            if removed and hasattr(self.stream_client, "unsubscribe"):
                self.stream_client.unsubscribe(removed)
            self.subscribed_symbols = targets
            self.status = TickFeedStatus.CONNECTED if targets else TickFeedStatus.DISCONNECTED
            self.last_error = None
        except Exception as exc:
            self.status = TickFeedStatus.ERROR
            self.last_error = str(exc)[:200]
        return {
            "started": self.status == TickFeedStatus.CONNECTED,
            "status": self.status,
            "subscribed": sorted(self.subscribed_symbols),
            "added": added,
            "removed": removed,
            "real_feed_connected": self.status == TickFeedStatus.CONNECTED,
            "error": self.last_error,
        }

    def stop(self) -> dict[str, Any]:
        removed = sorted(self.subscribed_symbols)
        try:
            if self.stream_client is not None and removed and hasattr(self.stream_client, "unsubscribe"):
                self.stream_client.unsubscribe(removed)
        except Exception as exc:
            self.last_error = str(exc)[:200]
            self.status = TickFeedStatus.ERROR
            return {"status": self.status, "removed": [], "error": self.last_error}
        self.subscribed_symbols = set()
        self.status = TickFeedStatus.DISCONNECTED if self.enabled else TickFeedStatus.DISABLED
        return {"status": self.status, "removed": removed}


def active_tick_context(symbol: Any, *, stale_seconds: float | None = None) -> dict[str, Any]:
    if not active_tick_feed_enabled():
        return {"price": None, "fresh": False, "source": "ACTIVE_TICK_DISABLED", "timestamp": None}
    return OpenPositionTickCache().context(symbol, stale_seconds=stale_seconds)
