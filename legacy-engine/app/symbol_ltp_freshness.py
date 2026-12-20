from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")

EXPLICIT_EVENT_TIME_SOURCES = frozenset(
    {
        "PROVIDER_EVENT_TIME",
        "EXCHANGE_EVENT_TIME",
        "DHAN_LAST_TRADE_TIME",
        "DHAN_LIVE_LTT",
        "ZERODHA_LAST_TRADE_TIME",
        "ZERODHA_WEBSOCKET_EVENT_TIME",
        "COMPLETED_CANDLE_EVENT_TIME",
        "OFFLINE_FIXTURE_EVENT_TIME",
    }
)
AMBIGUOUS_EVENT_TIME_SOURCES = frozenset(
    {
        "",
        "UNKNOWN",
        "MISSING_EVENT_TIME_SOURCE",
        "FETCH_TIME",
        "PROVIDER_FETCH_TIME",
        "RECEIVED_TIME",
        "WEBSOCKET_TICK_INGEST_TIME",
        "INGEST_TIME",
    }
)


def _environment_flag(name: str) -> bool:
    return str(os.getenv(name, "")).strip().lower() in {"1", "true", "yes", "on"}


def event_time_source_allowed(source: Any) -> bool:
    """Return whether an explicit source may authorize market-time decisions.

    Offline fixture timestamps are deliberately accepted only inside the
    repository's isolated test/replay modes.  They can never become production
    event evidence merely because a payload names the fixture source.
    """

    normalized = str(source or "").upper().strip()
    if normalized == "OFFLINE_FIXTURE_EVENT_TIME":
        return _environment_flag("NSE_TEST_MODE") or _environment_flag(
            "NSE_OFFLINE_ACCEPTANCE_TEST"
        )
    return normalized in EXPLICIT_EVENT_TIME_SOURCES


def _parse_dt(value: Any) -> datetime | None:
    if not _present(value):
        return None
    text = str(value).strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except Exception:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _lookup(mapping: Any, symbol: str) -> Any:
    if not isinstance(mapping, dict):
        return None
    if symbol in mapping:
        return mapping.get(symbol)
    for key, value in mapping.items():
        if str(key or "").upper() == symbol:
            return value
    return None


def _present(value: Any) -> bool:
    return value is not None and value != ""


def _first_value(*values: Any) -> Any:
    for value in values:
        if _present(value):
            return value
    return None


def _quote_price(value: Any) -> Any:
    if isinstance(value, dict):
        return _first_value(value.get("ltp"), value.get("price"), value.get("last_price"), value.get("close"))
    return value


def _quote_event_timestamp(value: Any) -> Any:
    if not isinstance(value, dict):
        return None
    return _first_value(
        value.get("event_timestamp"),
        value.get("event_time"),
        value.get("exchange_timestamp"),
        value.get("last_trade_time"),
        value.get("last_traded_time"),
        value.get("last_traded_at"),
    )


def _quote_received_timestamp(value: Any) -> Any:
    if not isinstance(value, dict):
        return None
    return _first_value(
        value.get("received_timestamp"),
        value.get("received_at"),
        value.get("fetched_timestamp"),
        value.get("fetched_at"),
        value.get("updated_at"),
    )


def _global_timestamp(cache: dict[str, Any]) -> Any:
    return _first_value(
        cache.get("timestamp"),
        cache.get("last_provider_success_at"),
        cache.get("generated_at"),
        cache.get("last_updated"),
    )


def resolve_symbol_ltp_event_evidence(
    symbol: str,
    cache: dict[str, Any] | None,
    *,
    price_overrides: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Resolve one symbol's price with explicit event/receive provenance.

    A timestamp stored in a generic cache field is receive/fetch metadata.  A
    symbol timestamp is accepted as an exchange event only when its source is
    explicitly identified as event time.  This deliberately rejects legacy
    caches that wrote the REST fetch time into ``price_timestamps``.
    """

    normalized = str(symbol or "").upper().strip()
    cache = cache if isinstance(cache, dict) else {}
    prices = cache.get("prices") if isinstance(cache.get("prices"), dict) else {}
    quote = _lookup(prices, normalized)
    override = _lookup(price_overrides, normalized)
    price = _quote_price(override) if _present(override) else _quote_price(quote)

    quotes = cache.get("quotes") if isinstance(cache.get("quotes"), dict) else {}
    quote_row = _lookup(quotes, normalized)
    explicit_quote_event = _first_value(
        _quote_event_timestamp(override),
        _quote_event_timestamp(quote),
        _quote_event_timestamp(quote_row),
    )
    price_timestamps = cache.get("price_timestamps") if isinstance(cache.get("price_timestamps"), dict) else {}
    symbol_timestamps = cache.get("symbol_timestamps") if isinstance(cache.get("symbol_timestamps"), dict) else {}
    timestamps = cache.get("timestamps") if isinstance(cache.get("timestamps"), dict) else {}
    ltp_timestamps = cache.get("ltp_timestamps") if isinstance(cache.get("ltp_timestamps"), dict) else {}
    mapped_event = _first_value(
        _lookup(price_timestamps, normalized),
        _lookup(symbol_timestamps, normalized),
        _lookup(timestamps, normalized),
        _lookup(ltp_timestamps, normalized),
    )
    event_raw = _first_value(explicit_quote_event, mapped_event)

    source_map = cache.get("price_timestamp_sources") if isinstance(cache.get("price_timestamp_sources"), dict) else {}
    explicit_source = _first_value(
        override.get("event_timestamp_source") if isinstance(override, dict) else None,
        quote.get("event_timestamp_source") if isinstance(quote, dict) else None,
        quote_row.get("event_timestamp_source") if isinstance(quote_row, dict) else None,
        _lookup(source_map, normalized),
        cache.get("event_timestamp_source"),
    )
    source = str(explicit_source or "MISSING_EVENT_TIME_SOURCE").upper().strip()

    ambiguity_map = cache.get("price_timestamp_ambiguous") if isinstance(cache.get("price_timestamp_ambiguous"), dict) else {}
    explicit_ambiguous = any(
        bool(value.get("event_timestamp_ambiguous"))
        for value in (override, quote, quote_row)
        if isinstance(value, dict)
    ) or bool(_lookup(ambiguity_map, normalized))
    ambiguous = bool(
        event_raw is not None
        and (
            explicit_ambiguous
            or source in AMBIGUOUS_EVENT_TIME_SOURCES
            or not event_time_source_allowed(source)
        )
    )

    received_map = cache.get("price_received_timestamps") if isinstance(cache.get("price_received_timestamps"), dict) else {}
    received_raw = _first_value(
        _quote_received_timestamp(override),
        _quote_received_timestamp(quote),
        _quote_received_timestamp(quote_row),
        _lookup(received_map, normalized),
        _global_timestamp(cache),
    )
    return {
        "symbol": normalized,
        "price": price,
        "event_timestamp": event_raw,
        "received_timestamp": received_raw,
        "event_timestamp_source": source,
        "event_timestamp_ambiguous": ambiguous,
        "global_timestamp": _global_timestamp(cache),
    }


def evaluate_symbol_ltp_freshness(
    symbol: str,
    cache: dict[str, Any] | None,
    *,
    price_overrides: dict[str, Any] | None = None,
    now: datetime | None = None,
    ttl_seconds: float = 180.0,
) -> dict[str, Any]:
    """Classify one symbol's LTP freshness using only symbol-level timestamps.

    Cache-level timestamps are returned as diagnostics, but they are never used
    as proof that a specific symbol price is fresh.
    """

    normalized = str(symbol or "").upper().strip()
    cache = cache if isinstance(cache, dict) else {}
    now_utc = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)

    evidence = resolve_symbol_ltp_event_evidence(
        normalized,
        cache,
        price_overrides=price_overrides,
    )
    price = evidence.get("price")
    symbol_ts = evidence.get("event_timestamp")
    received_ts = evidence.get("received_timestamp")
    parsed = _parse_dt(symbol_ts)
    received = _parse_dt(received_ts)
    global_ts = evidence.get("global_timestamp")

    result = {
        "symbol": normalized,
        "price": None,
        "timestamp": symbol_ts,
        "symbol_timestamp": symbol_ts,
        "event_timestamp": symbol_ts,
        "received_timestamp": received_ts,
        "event_timestamp_source": evidence.get("event_timestamp_source"),
        "event_timestamp_ambiguous": bool(evidence.get("event_timestamp_ambiguous")),
        "global_timestamp": global_ts,
        "age_seconds": None,
        "fresh": False,
        "is_fresh": False,
        "reason": "SYMBOL_LTP_MISSING",
        "source": "LTP_CACHE_SYMBOL_TIMESTAMP",
    }

    if not _present(price):
        return result

    try:
        result["price"] = float(price)
    except Exception:
        return {**result, "reason": "SYMBOL_LTP_INVALID"}

    if parsed is None:
        return {**result, "reason": "SYMBOL_LTP_TIMESTAMP_MISSING"}

    if evidence.get("event_timestamp_ambiguous"):
        return {**result, "reason": "SYMBOL_LTP_EVENT_TIMESTAMP_AMBIGUOUS"}

    if received is None:
        return {**result, "reason": "SYMBOL_LTP_RECEIVED_TIMESTAMP_MISSING"}

    if received > now_utc + timedelta(seconds=30):
        return {**result, "reason": "SYMBOL_LTP_RECEIVED_TIMESTAMP_IN_FUTURE"}

    if received < parsed:
        return {**result, "reason": "SYMBOL_LTP_RECEIVED_BEFORE_EVENT"}

    age = (now_utc - parsed).total_seconds()
    result["age_seconds"] = max(0.0, round(age, 3))
    if parsed.astimezone(IST).date() != now_utc.astimezone(IST).date():
        return {**result, "reason": "SYMBOL_LTP_WRONG_TRADING_DAY"}
    if age < -30:
        return {**result, "reason": "SYMBOL_LTP_TIMESTAMP_IN_FUTURE"}
    if age > float(ttl_seconds):
        return {**result, "reason": "SYMBOL_LTP_STALE"}
    return {**result, "fresh": True, "is_fresh": True, "reason": "SYMBOL_LTP_FRESH"}
