from __future__ import annotations

import json
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from app.storage import read_json, write_json
from app.symbol_ltp_freshness import event_time_source_allowed
from app.zerodha_instruments import bare_symbol


ZERODHA_WS_ENDPOINT = "wss://ws.kite.trade"
ZERODHA_LTP_CACHE = "zerodha_ltp_cache.json"


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _parse_ts(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc) if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if value in {None, ""}:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).astimezone(timezone.utc)
    except Exception:
        return None


def _age_seconds(value: Any, *, now: datetime | None = None) -> int | None:
    ts = _parse_ts(value)
    if ts is None:
        return None
    return max(0, int(((now or _utc_now()) - ts).total_seconds()))


def _as_float(value: Any) -> float | None:
    try:
        if value in {None, ""}:
            return None
        return float(value)
    except Exception:
        return None


def _cfg_bool(cfg: Any | None, attr: str, env_name: str, default: bool) -> bool:
    value = getattr(cfg, attr, None) if cfg is not None else None
    if value is None:
        value = os.getenv(env_name, str(default))
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {"1", "true", "yes", "y", "on"}


def zerodha_websocket_enabled(cfg: Any | None = None) -> bool:
    return _cfg_bool(cfg, "zerodha_use_websocket", "ZERODHA_USE_WEBSOCKET", True)


def read_zerodha_ltp_cache() -> dict[str, Any]:
    cache = read_json(ZERODHA_LTP_CACHE, {}) or {}
    return cache if isinstance(cache, dict) else {}


def write_zerodha_ltp_cache(payload: dict[str, Any]) -> None:
    write_json(ZERODHA_LTP_CACHE, payload)


def ingest_zerodha_ltp_ticks(
    ticks: list[dict[str, Any]],
    token_to_symbol: dict[int, str] | dict[str, str],
    *,
    now: datetime | None = None,
    persist: bool = True,
) -> dict[str, Any]:
    now = now or _utc_now()
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    now = now.astimezone(timezone.utc)
    cache = read_zerodha_ltp_cache()
    prices = cache.get("prices") if isinstance(cache.get("prices"), dict) else {}
    price_timestamps = cache.get("price_timestamps") if isinstance(cache.get("price_timestamps"), dict) else {}
    received_timestamps = cache.get("price_received_timestamps") if isinstance(cache.get("price_received_timestamps"), dict) else {}
    timestamp_sources = cache.get("price_timestamp_sources") if isinstance(cache.get("price_timestamp_sources"), dict) else {}
    timestamp_ambiguity = cache.get("price_timestamp_ambiguous") if isinstance(cache.get("price_timestamp_ambiguous"), dict) else {}
    instrument_tokens = cache.get("instrument_tokens") if isinstance(cache.get("instrument_tokens"), dict) else {}
    updated = 0
    for tick in ticks:
        try:
            token = int(tick.get("instrument_token"))
        except Exception:
            continue
        symbol = token_to_symbol.get(token) or token_to_symbol.get(str(token))
        symbol = bare_symbol(symbol)
        price = _as_float(tick.get("last_price") or tick.get("ltp"))
        if not symbol or price is None:
            continue
        event = _parse_ts(
            tick.get("exchange_timestamp")
            or tick.get("last_trade_time")
            or tick.get("last_traded_time")
            or tick.get("event_timestamp")
        )
        prices[symbol] = price
        received_timestamps[symbol] = now.isoformat()
        if event is not None:
            price_timestamps[symbol] = event.isoformat()
            timestamp_sources[symbol] = "ZERODHA_WEBSOCKET_EVENT_TIME"
            timestamp_ambiguity[symbol] = False
        else:
            price_timestamps.pop(symbol, None)
            timestamp_sources[symbol] = "WEBSOCKET_TICK_INGEST_TIME"
            timestamp_ambiguity[symbol] = True
        instrument_tokens[symbol] = token
        updated += 1
    payload = {
        "status": "ZERODHA_WS_LTP_READY" if updated else "ZERODHA_WS_NO_TICKS",
        "updated_at": now.isoformat(),
        "source": "zerodha_ws",
        "prices": prices,
        "price_timestamps": price_timestamps,
        "price_received_timestamps": received_timestamps,
        "price_timestamp_sources": timestamp_sources,
        "price_timestamp_ambiguous": timestamp_ambiguity,
        "instrument_tokens": instrument_tokens,
        "updated_symbol_count": updated,
    }
    if persist:
        write_zerodha_ltp_cache(payload)
    return payload


def latest_zerodha_ws_ltp(
    symbols: list[Any],
    *,
    stale_seconds: int = 5,
    now: datetime | None = None,
    cache: dict[str, Any] | None = None,
) -> dict[str, dict[str, Any]]:
    now = now or _utc_now()
    cache = cache if cache is not None else read_zerodha_ltp_cache()
    prices = cache.get("prices") if isinstance(cache.get("prices"), dict) else {}
    price_timestamps = cache.get("price_timestamps") if isinstance(cache.get("price_timestamps"), dict) else {}
    received_timestamps = cache.get("price_received_timestamps") if isinstance(cache.get("price_received_timestamps"), dict) else {}
    timestamp_sources = cache.get("price_timestamp_sources") if isinstance(cache.get("price_timestamp_sources"), dict) else {}
    timestamp_ambiguity = cache.get("price_timestamp_ambiguous") if isinstance(cache.get("price_timestamp_ambiguous"), dict) else {}
    instrument_tokens = cache.get("instrument_tokens") if isinstance(cache.get("instrument_tokens"), dict) else {}
    out: dict[str, dict[str, Any]] = {}
    for raw in symbols:
        symbol = bare_symbol(raw)
        price = _as_float(prices.get(symbol))
        event_ts = price_timestamps.get(symbol)
        received_ts = received_timestamps.get(symbol)
        age = _age_seconds(received_ts, now=now)
        if price is None or age is None:
            continue
        source = timestamp_sources.get(symbol) or "WEBSOCKET_TICK_INGEST_TIME"
        ambiguous = bool(timestamp_ambiguity.get(symbol, event_ts is None)) or not event_time_source_allowed(source)
        out[symbol] = {
            "symbol": symbol,
            "ltp": price,
            "event_timestamp": event_ts,
            "received_timestamp": received_ts,
            "fetched_timestamp": received_ts,
            "timestamp": event_ts,
            "evidence_type": "LTP",
            "event_timestamp_source": source,
            "event_timestamp_ambiguous": ambiguous,
            "source": "zerodha_ws",
            "security_id": str(instrument_tokens.get(symbol) or ""),
            "raw_provider_status": "ZERODHA_WS_LTP" if age <= stale_seconds else "ZERODHA_WS_STALE",
        }
    return out


def zerodha_ws_health(*, stale_seconds: int = 5, now: datetime | None = None, cache: dict[str, Any] | None = None) -> dict[str, Any]:
    now = now or _utc_now()
    cache = cache if cache is not None else read_zerodha_ltp_cache()
    age = _age_seconds(cache.get("updated_at"), now=now)
    if not cache:
        status = "ZERODHA_WS_DISCONNECTED"
    elif age is None or age > stale_seconds:
        status = "ZERODHA_WS_STALE"
    else:
        status = "ZERODHA_WS_READY"
    return {
        "status": status,
        "cache_age_seconds": age,
        "updated_symbol_count": cache.get("updated_symbol_count", 0),
        "endpoint": ZERODHA_WS_ENDPOINT,
    }


@dataclass
class ZerodhaWebSocketSubscription:
    api_key: str
    access_token: str
    mode: str = "ltp"

    def url(self) -> str:
        return f"{ZERODHA_WS_ENDPOINT}?api_key={self.api_key}&access_token={self.access_token}"

    def subscribe_message(self, instrument_tokens: list[int]) -> str:
        return json.dumps({"a": "subscribe", "v": [int(token) for token in instrument_tokens]})

    def mode_message(self, instrument_tokens: list[int]) -> str:
        return json.dumps({"a": "mode", "v": [self.mode, [int(token) for token in instrument_tokens]]})
