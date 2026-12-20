from __future__ import annotations

import os
import time
from datetime import datetime, timezone
from typing import Any, Callable, Iterable
from zoneinfo import ZoneInfo

from app.open_position_tick_feed import DEFAULT_STALE_SECONDS, normalize_symbol, open_paper_position_symbols
from app.storage import read_json, write_json

ACTIVE_REST_FALLBACK_CACHE_FILE = "active_position_rest_fallback_cache.json"
ACTIVE_REST_FALLBACK_SOURCE = "ACTIVE_POSITION_REST_FALLBACK"
DEFAULT_REST_FALLBACK_MIN_INTERVAL_SECONDS = 1.0
IST = ZoneInfo("Asia/Kolkata")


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


def rest_fallback_enabled() -> bool:
    return _env_bool("ACTIVE_POSITION_REST_FALLBACK_ENABLED", False)


def active_rest_fallback_stale_seconds() -> float:
    try:
        return max(0.1, float(os.getenv("ACTIVE_POSITION_TICK_STALE_SECONDS", str(DEFAULT_STALE_SECONDS)) or DEFAULT_STALE_SECONDS))
    except Exception:
        return DEFAULT_STALE_SECONDS


class ActivePositionRestFallbackCache:
    def __init__(self, cache_file: str = ACTIVE_REST_FALLBACK_CACHE_FILE):
        self.cache_file = cache_file

    def _read(self) -> dict[str, Any]:
        cache = read_json(self.cache_file, {}) or {}
        return cache if isinstance(cache, dict) else {}

    def rows(self) -> dict[str, Any]:
        cache = self._read()
        rows = cache.get("prices")
        return rows if isinstance(rows, dict) else {}

    def write_price(
        self,
        symbol: Any,
        ltp: Any,
        *,
        event_timestamp: Any = None,
        received_at: Any = None,
        fetched_at: Any = None,
        event_timestamp_source: str | None = None,
        event_timestamp_ambiguous: bool | None = None,
        diagnostic: str | None = None,
    ) -> dict[str, Any] | None:
        normalized = normalize_symbol(symbol)
        value = ltp if isinstance(ltp, dict) else {}
        price = _safe_float(
            value.get("ltp") or value.get("price") or value.get("last_price")
            if isinstance(value, dict) and value
            else ltp
        )
        if not normalized or price is None or price <= 0:
            return None
        event_timestamp = event_timestamp or value.get("event_timestamp") or value.get("event_time")
        received_at = received_at or value.get("received_timestamp") or value.get("received_at")
        fetched_at = fetched_at or value.get("fetched_timestamp") or value.get("fetched_at")
        parsed_event = _parse_utc_dt(event_timestamp) if event_timestamp else None
        parsed_received = _parse_utc_dt(received_at or fetched_at) if (received_at or fetched_at) else None
        received_timestamp = (parsed_received or datetime.now(timezone.utc)).isoformat()
        source = str(event_timestamp_source or value.get("event_timestamp_source") or "MISSING_EVENT_TIME_SOURCE").upper()
        ambiguous_value = event_timestamp_ambiguous
        if ambiguous_value is None:
            ambiguous_value = value.get("event_timestamp_ambiguous")
        ambiguous = bool(ambiguous_value) if ambiguous_value is not None else parsed_event is None
        row: dict[str, Any] = {
            "symbol": normalized,
            "ltp": price,
            "event_timestamp": parsed_event.isoformat() if parsed_event else None,
            "received_at": received_timestamp,
            "fetched_at": (parsed_received or datetime.now(timezone.utc)).isoformat(),
            "event_timestamp_source": source,
            "event_timestamp_ambiguous": ambiguous,
            "source": ACTIVE_REST_FALLBACK_SOURCE,
            "stale_seconds": 0.0,
        }
        if diagnostic:
            row["diagnostic"] = diagnostic
        cache = self._read()
        prices = cache.get("prices") if isinstance(cache.get("prices"), dict) else {}
        prices[normalized] = row
        cache.update({"updated_at": _utc_now(), "source": ACTIVE_REST_FALLBACK_SOURCE, "prices": prices})
        write_json(self.cache_file, cache)
        return row

    def context(self, symbol: Any, *, stale_seconds: float | None = None, now: datetime | None = None) -> dict[str, Any]:
        normalized = normalize_symbol(symbol)
        ttl = active_rest_fallback_stale_seconds() if stale_seconds is None else float(stale_seconds)
        if not normalized:
            return {"price": None, "fresh": False, "source": "ACTIVE_REST_FALLBACK_MALFORMED_SYMBOL", "timestamp": None}
        row = self.rows().get(normalized)
        if not isinstance(row, dict):
            return {"price": None, "fresh": False, "source": "ACTIVE_REST_FALLBACK_MISSING", "timestamp": None}
        price = _safe_float(row.get("ltp"))
        event = _parse_utc_dt(row.get("event_timestamp"))
        received = _parse_utc_dt(row.get("received_at") or row.get("fetched_at"))
        ambiguous = bool(row.get("event_timestamp_ambiguous") or event is None)
        if price is None or price <= 0 or received is None:
            return {"price": None, "fresh": False, "source": "ACTIVE_REST_FALLBACK_INVALID", "timestamp": row.get("fetched_at")}
        current = now.astimezone(timezone.utc) if now else datetime.now(timezone.utc)
        age = (current - event).total_seconds() if event is not None else None
        fresh = bool(
            event is not None
            and not ambiguous
            and event.astimezone(IST).date() == current.astimezone(IST).date()
            and age is not None
            and -30 <= age <= ttl
        )
        return {
            "price": price,
            "fresh": bool(fresh),
            "source": ACTIVE_REST_FALLBACK_SOURCE if fresh else "ACTIVE_REST_FALLBACK_EVENT_TIME_MISSING" if event is None else "ACTIVE_REST_FALLBACK_STALE",
            "timestamp": row.get("event_timestamp"),
            "event_timestamp": row.get("event_timestamp"),
            "received_timestamp": row.get("received_at") or row.get("fetched_at"),
            "event_timestamp_source": row.get("event_timestamp_source"),
            "event_timestamp_ambiguous": ambiguous,
            "stale_seconds": max(0.0, round(age, 3)) if age is not None else None,
            "diagnostic": row.get("diagnostic") if fresh else row.get("diagnostic") or "active position REST fallback stale",
        }


class BoundedOpenPositionRestFallback:
    def __init__(
        self,
        *,
        provider: Callable[[list[str]], dict[str, Any]] | None = None,
        positions_loader: Callable[[], Iterable[Any]] | None = None,
        cache: ActivePositionRestFallbackCache | None = None,
        enabled: bool | None = None,
        min_interval_seconds: float = DEFAULT_REST_FALLBACK_MIN_INTERVAL_SECONDS,
        clock: Callable[[], float] | None = None,
        max_symbols: int | None = None,
    ):
        self.provider = provider
        self.positions_loader = positions_loader or (lambda: read_json("positions.json", []) or [])
        self.cache = cache or ActivePositionRestFallbackCache()
        self.enabled = rest_fallback_enabled() if enabled is None else bool(enabled)
        self.min_interval_seconds = max(DEFAULT_REST_FALLBACK_MIN_INTERVAL_SECONDS, float(min_interval_seconds))
        self.clock = clock or time.monotonic
        self.max_symbols = max_symbols
        self._last_request_at: float | None = None

    def target_symbols(self) -> list[str]:
        return open_paper_position_symbols(self.positions_loader(), max_symbols=self.max_symbols)

    def refresh_if_allowed(self) -> dict[str, Any]:
        if not self.enabled:
            return {"requested": False, "status": "DISABLED", "symbols": []}
        symbols = self.target_symbols()
        if not symbols:
            return {"requested": False, "status": "NO_OPEN_POSITIONS", "symbols": []}
        if self.provider is None:
            return {"requested": False, "status": "NO_PROVIDER", "symbols": symbols}
        now = self.clock()
        if self._last_request_at is not None and now - self._last_request_at < self.min_interval_seconds:
            return {"requested": False, "status": "RATE_LIMITED", "symbols": symbols}
        self._last_request_at = now
        try:
            prices = self.provider(symbols)
        except Exception as exc:
            return {"requested": True, "status": "ERROR", "symbols": symbols, "error": str(exc)[:200]}
        if not isinstance(prices, dict):
            return {"requested": True, "status": "INVALID_PROVIDER_RESPONSE", "symbols": symbols}
        written = []
        for symbol in symbols:
            row = self.cache.write_price(symbol, prices.get(symbol))
            if row:
                written.append(symbol)
        return {"requested": True, "status": "OK", "symbols": symbols, "written": written}


def active_rest_fallback_context(symbol: Any, *, stale_seconds: float | None = None) -> dict[str, Any]:
    if not rest_fallback_enabled():
        return {"price": None, "fresh": False, "source": "ACTIVE_REST_FALLBACK_DISABLED", "timestamp": None}
    return ActivePositionRestFallbackCache().context(symbol, stale_seconds=stale_seconds)
