import os
import math
from datetime import datetime, time as datetime_time, timedelta, timezone
import time
import requests
from zoneinfo import ZoneInfo
from app import storage
from app.dhan_auth import load_dhan_auth_config, token_expiry_status, token_fingerprint_hash
from app.exchange_calendar import calendar_status, should_skip_provider
from app.instruments import find_security_ids
from app.storage import read_json, write_json
from app import provider_telemetry
from app.status_taxonomy import classify_candle_readiness, ltp_thresholds
from app.candle_evidence import candle_evidence, interval_delta
from app.symbol_ltp_freshness import evaluate_symbol_ltp_freshness, resolve_symbol_ltp_event_evidence

LTP_URL = "https://api.dhan.co/v2/marketfeed/ltp"
QUOTE_URL = "https://api.dhan.co/v2/marketfeed/quote"
INTRADAY_CHART_URL = "https://api.dhan.co/v2/charts/intraday"
LTP_CACHE_FILE = "dhan_ltp_cache.json"
CANDLE_CACHE_FILE = "dhan_candle_cache.json"
MARKET_SNAPSHOT_FILE = "dhan_market_snapshot.json"
PROVIDER_STATE_FILE = "dhan_provider_state.json"
_MEMORY_CACHE = None
_COOLDOWN_UNTIL = None
_LAST_REQUEST_AT = None
_LAST_DHAN_HTTP_AT = None
_STATE_DATA_DIR = None
IST = ZoneInfo("Asia/Kolkata")
NSE_CANDLE_SESSION_START = datetime_time(9, 15)
NSE_CANDLE_SESSION_END = datetime_time(15, 30)
DHAN_INTRADAY_TIMESTAMP_POLICY = "EPOCH_OR_AWARE_DATETIME_AS_UTC;NAIVE_REJECTED"
DHAN_INTRADAY_CANDLE_LABEL = "INTERVAL_START"


def _now():
    return datetime.now(timezone.utc)


def _provider_audit(event, payload):
    return provider_telemetry.record_provider_event(event, payload)


def _snapshot_telemetry(snapshot):
    prices = snapshot.get("prices") if isinstance(snapshot.get("prices"), dict) else {}
    quotes = snapshot.get("quotes") if isinstance(snapshot.get("quotes"), dict) else {}
    missing = snapshot.get("missing_symbols") if isinstance(snapshot.get("missing_symbols"), list) else []
    return {
        "source": snapshot.get("source"),
        "provider_status": snapshot.get("provider_status"),
        "provider_failure_reason": snapshot.get("provider_failure_reason"),
        "requested_symbols_count": snapshot.get("requested_symbols_count"),
        "returned_symbols_count": snapshot.get("returned_symbols_count") or len(prices),
        "missing_symbols_count": len(missing),
        "quote_count": len(quotes),
        "cache_age_seconds": snapshot.get("cache_age_seconds"),
        "using_cached_data": bool(snapshot.get("using_cached_data")),
    }


def _parse_ts(raw):
    if raw in {None, ""}:
        return None
    if isinstance(raw, (int, float)):
        try:
            val = float(raw)
            if val > 10_000_000_000:
                val /= 1000.0
            return datetime.fromtimestamp(val, tz=timezone.utc)
        except Exception:
            return None
    text = str(raw).strip()
    if not text:
        return None
    if text.replace(".", "", 1).isdigit():
        try:
            return _parse_ts(float(text))
        except Exception:
            return None
    try:
        ts = datetime.fromisoformat(text.replace("Z", "+00:00"))
        return ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)
    except Exception:
        return None


def _parse_dhan_event_ts(raw):
    parsed = _parse_ts(raw)
    if parsed is not None and not isinstance(raw, str):
        return parsed.astimezone(timezone.utc)
    text = str(raw or "").strip()
    if not text:
        return None
    for pattern in ("%d/%m/%Y %H:%M:%S", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(text, pattern).replace(tzinfo=IST).astimezone(timezone.utc)
        except ValueError:
            pass
    try:
        value = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=IST)
    return value.astimezone(timezone.utc)


def _int_env(name, default):
    try:
        return int(os.getenv(name, default))
    except Exception:
        return default


def _settings():
    return {
        "cache_ttl_seconds": _int_env("DHAN_LTP_CACHE_TTL_SECONDS", 180),
        "min_refresh_interval_seconds": _int_env("DHAN_LTP_MIN_REFRESH_INTERVAL_SECONDS", 45),
        "rate_limit_cooldown_seconds": _int_env("DHAN_LTP_RATE_LIMIT_COOLDOWN_SECONDS", 120),
        "request_timeout_seconds": _int_env("DHAN_LTP_TIMEOUT_SECONDS", 10),
        "candle_ttl_seconds": _int_env("DHAN_CANDLE_CACHE_TTL_SECONDS", 900),
        "candle_min_bars": _int_env("DHAN_CANDLE_MIN_BARS", 5),
        "quote_min_interval_seconds": max(1, _int_env("DHAN_QUOTE_MIN_INTERVAL_SECONDS", 1)),
    }


def _endpoint_path():
    return "/v2/marketfeed/quote"


def _provider_state():
    global _MEMORY_CACHE, _COOLDOWN_UNTIL, _LAST_REQUEST_AT, _LAST_DHAN_HTTP_AT, _STATE_DATA_DIR
    data_dir = str(storage.DATA)
    if _STATE_DATA_DIR is not None and _STATE_DATA_DIR != data_dir:
        _MEMORY_CACHE = None
        _COOLDOWN_UNTIL = None
        _LAST_REQUEST_AT = None
        _LAST_DHAN_HTTP_AT = None
    _STATE_DATA_DIR = data_dir
    state = read_json(PROVIDER_STATE_FILE, {})
    return state if isinstance(state, dict) else {}


def _state_cooldown_until():
    global _COOLDOWN_UNTIL
    state_until = _parse_ts(_provider_state().get("cooldown_until"))
    if state_until and (_COOLDOWN_UNTIL is None or state_until > _COOLDOWN_UNTIL):
        _COOLDOWN_UNTIL = state_until
    return _COOLDOWN_UNTIL


def _state_last_request_at():
    global _LAST_REQUEST_AT
    state_last = _parse_ts(_provider_state().get("last_dhan_request_at"))
    if state_last and (_LAST_REQUEST_AT is None or state_last > _LAST_REQUEST_AT):
        _LAST_REQUEST_AT = state_last
    return _LAST_REQUEST_AT


def _write_provider_state(**updates):
    state = _provider_state()
    now = _now()
    minute_key = now.strftime("%Y-%m-%dT%H:%M")
    day_key = now.strftime("%Y-%m-%d")
    if updates.pop("count_request", False):
        if state.get("request_minute_key") != minute_key:
            state["request_minute_key"] = minute_key
            state["request_count_current_minute"] = 0
        if state.get("request_day_key") != day_key:
            state["request_day_key"] = day_key
            state["request_count_current_day"] = 0
        state["request_count_current_minute"] = int(state.get("request_count_current_minute", 0) or 0) + 1
        state["request_count_current_day"] = int(state.get("request_count_current_day", 0) or 0) + 1
        state["last_dhan_request_at"] = now.isoformat()
    state.update({k: v for k, v in updates.items() if v is not None})
    write_json(PROVIDER_STATE_FILE, state)
    return state


def _clear_provider_auth_failure(reason: str = "TOKEN_CHANGED"):
    global _COOLDOWN_UNTIL
    state = _provider_state()
    changed = False
    for key in (
        "cooldown_until",
        "provider_block_reason",
        "provider_error_summary",
        "provider_status",
        "last_auth_failure_reason",
    ):
        if key in state:
            state.pop(key, None)
            changed = True
    if changed:
        state["auth_failure_cleared_at"] = _now().isoformat()
        state["auth_failure_cleared_reason"] = reason
        write_json(PROVIDER_STATE_FILE, state)
    _COOLDOWN_UNTIL = None
    return state


def _auth_config_for_cfg(cfg=None):
    if cfg is not None:
        token = str(getattr(cfg, "dhan_access_token", "") or "").strip()
        client = str(getattr(cfg, "dhan_client_id", "") or "").strip()
        loaded = load_dhan_auth_config(reload_env=False)
        if token or client:
            return {
                **loaded.sanitized(),
                "client_id_present": bool(client),
                "token_present": bool(token),
                "token_length": len(token),
                "token_dot_count": token.count("."),
                "token_fingerprint_hash": token_fingerprint_hash(token),
            }
    return load_dhan_auth_config(reload_env=False).sanitized()


def _classify_auth_config(cfg=None):
    auth = _auth_config_for_cfg(cfg)
    if not auth.get("client_id_present") or not auth.get("token_present"):
        return "DHAN_TOKEN_MISSING", "AUTH_CONFIG_MISSING"
    if int(auth.get("token_dot_count") or 0) != 2:
        return "DHAN_TOKEN_MALFORMED", "AUTH_CONFIG_MALFORMED"
    return None, None


def _auth_error_summary(status_code: int | None = None, body=None, text: str | None = None):
    raw = f"{body or ''} {text or ''}".lower()
    if "ip" in raw or "whitelist" in raw or "white list" in raw or "blocked" in raw:
        return "DHAN_TOKEN_UNAUTHORIZED_WITH_IP_BLOCK_HINT", "AUTH_FAILED_OR_IP_BLOCKED"
    if status_code == 401 or "unauthorized" in raw or "invalid token" in raw or "authentication" in raw:
        return "DHAN_TOKEN_UNAUTHORIZED", "AUTH_FAILED"
    return "PROVIDER_UNAVAILABLE", "PROVIDER_UNAVAILABLE"


def _token_changed_since_last_auth_failure(cfg=None):
    state = _provider_state()
    current = _auth_config_for_cfg(cfg).get("token_fingerprint_hash")
    previous = state.get("last_auth_failure_token_fingerprint_hash")
    return bool(current and previous and current != previous)


def _auth_failure_cleared_by_success(provider_state: dict | None) -> bool:
    state = provider_state if isinstance(provider_state, dict) else {}
    last_success = _parse_ts(state.get("last_successful_ltp_at"))
    last_401 = _parse_ts(state.get("last_401_at"))
    if str(state.get("auth_failure_cleared_reason") or "").upper() == "AUTH_SUCCESS":
        cleared_at = _parse_ts(state.get("auth_failure_cleared_at"))
        if last_401 and cleared_at and last_401 > cleared_at:
            return bool(last_success and last_success > last_401)
        return True
    return bool(last_success and last_401 and last_success > last_401)


def _cooldown_status_for_cfg(cfg=None, *, mutate_provider_state: bool = True):
    cooldown = _cooldown_status()
    bypass = False
    token_changed = _token_changed_since_last_auth_failure(cfg)
    if cooldown.get("cooldown_active") and token_changed and mutate_provider_state:
        _clear_provider_auth_failure("TOKEN_CHANGED_BYPASS_AUTH_COOLDOWN")
        cooldown = _cooldown_status()
        bypass = True
    return {**cooldown, "token_changed_since_last_failure": token_changed, "cooldown_bypassed_due_to_token_change": bypass}


def _load_cache():
    global _MEMORY_CACHE
    _MEMORY_CACHE = read_json(LTP_CACHE_FILE, {})
    return _MEMORY_CACHE if isinstance(_MEMORY_CACHE, dict) else {}


def _save_cache(snapshot):
    global _MEMORY_CACHE
    settings = _settings()
    existing = read_json(LTP_CACHE_FILE, {})
    existing = existing if isinstance(existing, dict) else {}
    existing_prices = existing.get("prices", {}) if isinstance(existing.get("prices"), dict) else {}
    existing_quotes = existing.get("quotes", {}) if isinstance(existing.get("quotes"), dict) else {}
    now = _now()
    ttl = settings["cache_ttl_seconds"]
    merged_prices = {}
    merged_quotes = {}
    merged_price_timestamps = {}
    merged_received_timestamps = {}
    merged_timestamp_sources = {}
    merged_timestamp_ambiguous = {}

    for raw_symbol, raw_price in existing_prices.items():
        symbol = str(raw_symbol or "").upper().strip()
        if not symbol or raw_price is None:
            continue
        evidence = resolve_symbol_ltp_event_evidence(symbol, existing)
        event = _parse_ts(evidence.get("event_timestamp"))
        received = _parse_ts(evidence.get("received_timestamp"))
        if (
            event is None
            or evidence.get("event_timestamp_ambiguous")
            or (now - event).total_seconds() > ttl
        ):
            continue
        try:
            merged_prices[symbol] = float(raw_price)
        except Exception:
            continue
        quote = existing_quotes.get(symbol) or existing_quotes.get(raw_symbol)
        if isinstance(quote, dict):
            merged_quotes[symbol] = quote
        merged_price_timestamps[symbol] = event.isoformat()
        if received is not None:
            merged_received_timestamps[symbol] = received.isoformat()
        merged_timestamp_sources[symbol] = str(evidence.get("event_timestamp_source"))
        merged_timestamp_ambiguous[symbol] = False

    snapshot_received = snapshot.get("timestamp") or snapshot.get("received_timestamp") or now.isoformat()
    snapshot_maps = {
        "price_timestamps": snapshot.get("price_timestamps") or {},
        "price_received_timestamps": snapshot.get("price_received_timestamps") or {},
        "price_timestamp_sources": snapshot.get("price_timestamp_sources") or {},
        "price_timestamp_ambiguous": snapshot.get("price_timestamp_ambiguous") or {},
    }
    if not snapshot_maps["price_timestamp_sources"]:
        snapshot_maps = _snapshot_event_maps(
            snapshot.get("prices") or {},
            snapshot.get("quotes") or {},
            snapshot_received,
        )
    snapshot_for_evidence = {**snapshot, **snapshot_maps, "timestamp": snapshot_received}
    for raw_symbol, raw_price in (snapshot.get("prices") or {}).items():
        symbol = str(raw_symbol or "").upper().strip()
        if not symbol or raw_price is None:
            continue
        evidence = resolve_symbol_ltp_event_evidence(symbol, snapshot_for_evidence)
        event = _parse_ts(evidence.get("event_timestamp"))
        received = _parse_ts(evidence.get("received_timestamp"))
        if event is None or received is None or evidence.get("event_timestamp_ambiguous"):
            continue
        try:
            merged_prices[symbol] = float(raw_price)
        except Exception:
            continue
        quote = (snapshot.get("quotes") or {}).get(raw_symbol) or (snapshot.get("quotes") or {}).get(symbol)
        if isinstance(quote, dict):
            merged_quotes[symbol] = quote
        merged_price_timestamps[symbol] = event.isoformat()
        merged_received_timestamps[symbol] = received.isoformat()
        merged_timestamp_sources[symbol] = str(evidence.get("event_timestamp_source"))
        merged_timestamp_ambiguous[symbol] = False

    cached = {
        "timestamp": str(snapshot_received),
        "source": snapshot.get("source"),
        "prices": merged_prices,
        "quotes": merged_quotes,
        "price_timestamps": merged_price_timestamps,
        "price_received_timestamps": merged_received_timestamps,
        "price_timestamp_sources": merged_timestamp_sources,
        "price_timestamp_ambiguous": merged_timestamp_ambiguous,
        "event_provenance_schema_version": 1,
        "requested_symbols_count": snapshot.get("requested_symbols_count"),
        "returned_symbols_count": len(merged_prices),
        "missing_symbols": snapshot.get("missing_symbols", []),
        "last_provider_success_at": snapshot.get("last_provider_success_at") or snapshot.get("timestamp"),
    }
    _MEMORY_CACHE = cached
    write_json(LTP_CACHE_FILE, cached)


def _set_rate_limit_cooldown(reason="DHAN_RATE_LIMITED"):
    global _COOLDOWN_UNTIL
    settings = _settings()
    _COOLDOWN_UNTIL = _now() + timedelta(seconds=settings["rate_limit_cooldown_seconds"])
    updates = {
        "cooldown_until": _COOLDOWN_UNTIL.isoformat(),
        "provider_block_reason": reason,
    }
    if reason == "DHAN_RATE_LIMITED_805":
        updates["last_805_at"] = _now().isoformat()
    else:
        updates["last_429_at"] = _now().isoformat()
    _write_provider_state(**updates)
    _provider_audit("DHAN_PROVIDER_COOLDOWN", {"cooldown_until": _COOLDOWN_UNTIL.isoformat(), "reason": reason})
    return _COOLDOWN_UNTIL


def _set_provider_cooldown(reason: str, cfg=None, provider_status: str | None = None, provider_error_summary: str | None = None):
    global _COOLDOWN_UNTIL
    settings = _settings()
    _COOLDOWN_UNTIL = _now() + timedelta(seconds=settings["rate_limit_cooldown_seconds"])
    updates = {
        "cooldown_until": _COOLDOWN_UNTIL.isoformat(),
        "provider_block_reason": reason,
    }
    if reason == "DHAN_TOKEN_UNAUTHORIZED":
        updates["last_401_at"] = _now().isoformat()
    if provider_status:
        updates["provider_status"] = provider_status
    if provider_error_summary:
        updates["provider_error_summary"] = provider_error_summary
    if reason in {"DHAN_TOKEN_UNAUTHORIZED", "DHAN_TOKEN_UNAUTHORIZED_WITH_IP_BLOCK_HINT"}:
        updates["last_auth_failure_reason"] = reason
        updates["last_auth_failure_token_fingerprint_hash"] = _auth_config_for_cfg(cfg).get("token_fingerprint_hash")
    _write_provider_state(**updates)
    _provider_audit("DHAN_PROVIDER_COOLDOWN", {"cooldown_until": _COOLDOWN_UNTIL.isoformat(), "reason": reason})
    return _COOLDOWN_UNTIL


def _cooldown_status():
    cooldown_until = _state_cooldown_until()
    remaining = 0
    active = False
    stale_ignored = False
    if cooldown_until:
        remaining = max(0, int((cooldown_until - _now()).total_seconds()))
        active = remaining > 0
        stale_ignored = not active
    return {"cooldown_active": active, "cooldown_until": cooldown_until.isoformat() if active and cooldown_until else None, "cooldown_remaining_seconds": remaining, "stale_discovery_cooldown_ignored": stale_ignored}


def _guarded_dhan_post(url, cfg, payload, settings, count_request=True):
    global _LAST_DHAN_HTTP_AT
    last_http = _LAST_DHAN_HTTP_AT or _parse_ts(_provider_state().get("last_dhan_http_at"))
    if last_http:
        wait = settings["quote_min_interval_seconds"] - (_now() - last_http).total_seconds()
        if wait > 0:
            time.sleep(wait)
    _LAST_DHAN_HTTP_AT = _now()
    if count_request:
        _write_provider_state(count_request=True, last_dhan_http_at=_LAST_DHAN_HTTP_AT.isoformat())
    response = requests.post(url, headers=_headers(cfg), json=payload, timeout=settings["request_timeout_seconds"])
    body = {}
    try:
        body = response.json()
    except Exception:
        body = {}
    body_text = str(body).lower()
    body_code = str(body.get("code") or body.get("errorCode") or body.get("error_code") or "") if isinstance(body, dict) else ""
    if response.status_code == 429:
        _set_rate_limit_cooldown("DHAN_RATE_LIMITED")
    elif body_code == "805" or "too many" in body_text:
        _set_rate_limit_cooldown("DHAN_RATE_LIMITED_805")
    return response, body


def _cache_age(cache):
    ts = _parse_ts(cache.get("timestamp"))
    if not ts:
        return None
    return max(0.0, (_now() - ts).total_seconds())


def _price_timestamp(cache, symbol):
    evidence = resolve_symbol_ltp_event_evidence(str(symbol).upper(), cache)
    if evidence.get("event_timestamp_ambiguous"):
        return None
    return _parse_ts(evidence.get("event_timestamp"))


def _cache_prices(cache, symbols, settings=None):
    requested = [str(s).upper() for s in symbols]
    ttl = (settings or {}).get("cache_ttl_seconds") if isinstance(settings, dict) else None
    now = _now()
    prices = {}
    for symbol in requested:
        result = evaluate_symbol_ltp_freshness(
            symbol,
            cache,
            now=now,
            ttl_seconds=float(ttl if ttl is not None else 10**9),
        )
        if result.get("fresh") and result.get("price") is not None:
            prices[symbol] = float(result["price"])
    return prices


def _cache_state(cache, symbols, settings):
    age = _cache_age(cache)
    requested = [str(s).upper() for s in symbols]
    raw = cache.get("prices", {}) if isinstance(cache, dict) else {}
    prices = _cache_prices(cache, requested, settings)
    stale_symbols = []
    now = _now()
    for symbol in requested:
        if raw.get(symbol) is None or symbol in prices:
            continue
        ts = _price_timestamp(cache, symbol)
        if not ts or (now - ts).total_seconds() > settings["cache_ttl_seconds"]:
            stale_symbols.append(symbol)
    has_timestamp = age is not None
    has_prices = any(raw.get(symbol) is not None for symbol in requested)
    fresh = bool(prices and not stale_symbols)
    empty = bool(has_timestamp and not has_prices)
    stale = bool(has_timestamp and (not has_prices or age > settings["cache_ttl_seconds"] or stale_symbols))
    if prices and not stale_symbols:
        stale = False
    return {
        "age": age,
        "prices": prices,
        "has_timestamp": has_timestamp,
        "has_prices": has_prices,
        "fresh": fresh,
        "empty": empty,
        "stale": stale,
        "stale_symbols": stale_symbols,
        "stale_count": len(stale_symbols),
    }


def _cache_snapshot(symbols, status, reason, settings, using_cached=True):
    requested = [str(s).upper() for s in symbols]
    cache = _load_cache()
    state = _cache_state(cache, requested, settings)
    prices = state["prices"]
    raw_quotes = cache.get("quotes", {}) if isinstance(cache, dict) else {}
    quotes = {s: raw_quotes.get(s) for s in requested if isinstance(raw_quotes.get(s), dict)}
    age = state["age"]
    missing_ltp = [s for s in requested if s not in prices]
    provider_state = _provider_state()
    return {
        "timestamp": _now().isoformat(),
        "source": "DHAN_QUOTE_CACHE",
        "prices": prices,
        "quotes": quotes,
        "price_timestamps": {
            symbol: cache.get("price_timestamps", {}).get(symbol)
            for symbol in prices
            if isinstance(cache.get("price_timestamps"), dict)
            and cache.get("price_timestamps", {}).get(symbol)
        },
        "price_received_timestamps": {
            symbol: cache.get("price_received_timestamps", {}).get(symbol)
            for symbol in prices
            if isinstance(cache.get("price_received_timestamps"), dict)
            and cache.get("price_received_timestamps", {}).get(symbol)
        },
        "price_timestamp_sources": {
            symbol: cache.get("price_timestamp_sources", {}).get(symbol)
            for symbol in prices
            if isinstance(cache.get("price_timestamp_sources"), dict)
            and cache.get("price_timestamp_sources", {}).get(symbol)
        },
        "price_timestamp_ambiguous": {symbol: False for symbol in prices},
        "event_provenance_schema_version": 1,
        "provider_status": status,
        "provider_failure_reason": reason,
        "requested_symbols_count": len(requested),
        "returned_symbols_count": len(prices),
        "missing_symbols": missing_ltp,
        "last_provider_success_at": (cache.get("last_provider_success_at") or cache.get("timestamp")) if prices else cache.get("last_provider_success_at"),
        "last_provider_error_at": _now().isoformat() if status in {"RATE_LIMITED", "PROVIDER_ERROR", "STALE_CACHE", "NO_DATA", "EMPTY_CACHE", "ENTITLEMENT_EMPTY", "UNAUTHORIZED", "PARSER_ERROR"} else None,
        "cache_age_seconds": age,
        "cache_ttl_seconds": settings["cache_ttl_seconds"],
        "cooldown_until": _COOLDOWN_UNTIL.isoformat() if _COOLDOWN_UNTIL else None,
        "using_cached_data": bool(using_cached and prices),
        "last_dhan_request_at": provider_state.get("last_dhan_request_at"),
        "request_count_current_minute": provider_state.get("request_count_current_minute", 0),
        "request_count_current_day": provider_state.get("request_count_current_day", 0),
        "last_429_at": provider_state.get("last_429_at"),
        "last_successful_ltp_at": provider_state.get("last_successful_ltp_at"),
        "last_empty_data_at": provider_state.get("last_empty_data_at"),
        "last_market_closed_skip_at": provider_state.get("last_market_closed_skip_at"),
        "last_forced_diagnostic_at": provider_state.get("last_forced_diagnostic_at"),
        "provider_block_reason": reason,
    }


def _record_snapshot(snapshot):
    snapshots = read_json("market_snapshots.json", [])
    snapshots.append(snapshot)
    write_json("market_snapshots.json", snapshots[-500:])
    _provider_audit("DHAN_LTP_SNAPSHOT", _snapshot_telemetry(snapshot))
    return snapshot


def _market_closed_snapshot(symbols, cfg, settings, status):
    reason = str(status.get("calendar_status") or "MARKET_CLOSED")
    _write_provider_state(last_market_closed_skip_at=_now().isoformat(), provider_block_reason=reason)
    _provider_audit("MARKET_CLOSED_SKIP_DHAN", {"calendar_status": reason, "segment": getattr(cfg, "dhan_exchange_segment", "NSE_EQ")})
    return _record_snapshot(_cache_snapshot(symbols, "MARKET_CLOSED", reason, settings, using_cached=False))


def reset_dhan_ltp_runtime_state():
    global _MEMORY_CACHE, _COOLDOWN_UNTIL, _LAST_REQUEST_AT, _LAST_DHAN_HTTP_AT, _STATE_DATA_DIR
    _MEMORY_CACHE = None
    _COOLDOWN_UNTIL = None
    _LAST_REQUEST_AT = None
    _LAST_DHAN_HTTP_AT = None
    _STATE_DATA_DIR = str(storage.DATA)


def _build_symbol_mapping(symbols):
    requested = [str(s).upper() for s in symbols]
    symbol_map_result = find_security_ids(requested)
    mapping = {str(k).upper(): str(v) for k, v in symbol_map_result["mapping"].items()}
    return requested, mapping, symbol_map_result.get("missing", [])


def _reverse_symbol_mapping(mapping):
    return {str(v): str(k).upper() for k, v in (mapping or {}).items()}


def _build_payload(segment, mapping):
    return {str(segment).upper(): [int(v) for v in mapping.values()]}


def _headers(cfg):
    return {
        "Accept": "application/json",
        "Content-Type": "application/json",
        "access-token": cfg.dhan_access_token,
        "client-id": cfg.dhan_client_id,
    }


def _safe_error(exc):
    text = str(exc)
    for token in ("access-token", "client-id", "Authorization", "Bearer"):
        text = text.replace(token, token.upper())
    return text[:240]


def _first_value(row, keys):
    if not isinstance(row, dict):
        return None
    lower = {str(k).lower(): v for k, v in row.items()}
    for key in keys:
        if key in row:
            return row.get(key)
        if key.lower() in lower:
            return lower[key.lower()]
    return None


def _parse_price_value(item):
    if isinstance(item, (int, float, str)):
        try:
            price = float(item)
            return price if price > 0 else None
        except Exception:
            return None
    value = _first_value(item, ["last_price", "lastPrice", "ltp", "LTP", "price"])
    try:
        price = float(value)
        return price if price > 0 else None
    except Exception:
        return None


def _parse_security_id(item, fallback=None):
    raw = _first_value(item, ["security_id", "securityId", "securityID", "security_id", "scripCode", "scrip_code", "instrument_token"])
    if raw is None:
        raw = fallback
    return str(raw).strip() if raw is not None else None


def _parse_price_rows(container, reverse_map, prices):
    if isinstance(container, dict):
        if _parse_price_value(container) is not None and _parse_security_id(container):
            sec_id = _parse_security_id(container)
            symbol = reverse_map.get(str(sec_id))
            if symbol:
                prices[symbol] = _parse_price_value(container)
            return
        for key, item in container.items():
            if isinstance(item, dict):
                sec_id = _parse_security_id(item, fallback=key)
                price = _parse_price_value(item)
                if price is None:
                    _parse_price_rows(item, reverse_map, prices)
                    continue
            else:
                sec_id = str(key)
                price = _parse_price_value(item)
            symbol = reverse_map.get(str(sec_id))
            if symbol and price is not None:
                prices[symbol] = price
    elif isinstance(container, list):
        for item in container:
            if not isinstance(item, dict):
                continue
            sec_id = _parse_security_id(item)
            price = _parse_price_value(item)
            symbol = reverse_map.get(str(sec_id))
            if symbol and price is not None:
                prices[symbol] = price


def _to_float(value):
    try:
        if value is None or value == "":
            return None
        return float(str(value).replace(",", ""))
    except Exception:
        return None


def _parse_depth_side(raw):
    if not isinstance(raw, list) or not raw:
        return None
    first = raw[0]
    if not isinstance(first, dict):
        return None
    return {
        "price": _to_float(_first_value(first, ["price", "bid_price", "ask_price"])),
        "quantity": _to_float(_first_value(first, ["quantity", "qty", "bid_quantity", "ask_quantity"])),
        "orders": _to_float(_first_value(first, ["orders", "order_count"])),
    }


def _parse_quote_value(item):
    if not isinstance(item, dict):
        return {}
    depth = _first_value(item, ["depth", "marketDepth", "market_depth"]) or {}
    buy_depth = {}
    sell_depth = {}
    if isinstance(depth, dict):
        buy_depth = _first_value(depth, ["buy", "bids", "bid"]) or []
        sell_depth = _first_value(depth, ["sell", "asks", "ask"]) or []
    bid = _to_float(_first_value(item, ["best_bid_price", "bestBidPrice", "bid", "bidPrice"]))
    ask = _to_float(_first_value(item, ["best_ask_price", "bestAskPrice", "ask", "askPrice"]))
    best_bid = _parse_depth_side(buy_depth)
    best_ask = _parse_depth_side(sell_depth)
    bid = bid if bid is not None else (best_bid or {}).get("price")
    ask = ask if ask is not None else (best_ask or {}).get("price")
    ltp = _parse_price_value(item)
    spread = round(ask - bid, 4) if bid is not None and ask is not None and ask >= bid else None
    spread_pct = round((spread / ltp) * 100.0, 4) if spread is not None and ltp else None
    event_time = _parse_dhan_event_ts(
        _first_value(
            item,
            [
                "last_trade_time",
                "lastTradeTime",
                "last_traded_time",
                "lastTradedTime",
                "exchange_timestamp",
            ],
        )
    )
    return {
        "ltp": ltp,
        "volume": _to_float(_first_value(item, ["volume", "tradedQuantity", "traded_quantity", "totalTradedVolume", "total_traded_volume"])),
        "turnover": _to_float(_first_value(item, ["turnover", "totalTradedValue", "tradedValue", "value"])),
        "open": _to_float(_first_value(item, ["open", "openPrice"])),
        "high": _to_float(_first_value(item, ["high", "highPrice"])),
        "low": _to_float(_first_value(item, ["low", "lowPrice"])),
        "close": _to_float(_first_value(item, ["close", "closePrice", "previousClose"])),
        "bid": bid,
        "ask": ask,
        "spread": spread,
        "spread_pct": spread_pct,
        "depth": {"best_bid": best_bid, "best_ask": best_ask, "available": bool(best_bid or best_ask)},
        "event_timestamp": event_time.isoformat() if event_time else None,
        "event_timestamp_source": "DHAN_LAST_TRADE_TIME" if event_time else "MISSING_EVENT_TIME_SOURCE",
        "event_timestamp_ambiguous": event_time is None,
    }


def _parse_quote_rows(container, reverse_map, quotes):
    if isinstance(container, dict):
        for key, item in container.items():
            if not isinstance(item, dict):
                continue
            sec_id = _parse_security_id(item, fallback=key)
            symbol = reverse_map.get(str(sec_id))
            if symbol:
                quote = {**item, **_parse_quote_value(item)}
                if any(v is not None and v != {} for v in quote.values()):
                    quotes[symbol] = quote
            _parse_quote_rows(item, reverse_map, quotes)
    elif isinstance(container, list):
        for item in container:
            if not isinstance(item, dict):
                continue
            symbol = reverse_map.get(str(_parse_security_id(item)))
            if symbol:
                quote = {**item, **_parse_quote_value(item)}
                if any(v is not None and v != {} for v in quote.values()):
                    quotes[symbol] = quote


def parse_dhan_quotes(body, segment, reverse_map):
    quotes = {}
    if not isinstance(body, dict):
        return quotes
    data = body.get("data", body)
    segment_key = str(segment).upper()
    containers = []
    if isinstance(data, dict):
        for key in (segment_key, segment_key.lower(), segment_key.replace("_", ""), "quote", "QUOTE", "ohlc", "OHLC"):
            if key in data:
                containers.append(data.get(key))
        containers.append(data)
    elif isinstance(data, list):
        containers.append(data)
    for container in containers:
        _parse_quote_rows(container, reverse_map, quotes)
    return quotes


def parse_dhan_ltp_prices(body, segment, reverse_map):
    prices = {}
    if not isinstance(body, dict):
        return prices
    data = body.get("data", body)
    segment_key = str(segment).upper()
    containers = []
    if isinstance(data, dict):
        for key in (segment_key, segment_key.lower(), segment_key.replace("_", ""), "ltp", "LTP"):
            if key in data:
                containers.append(data.get(key))
        containers.append(data)
    elif isinstance(data, list):
        containers.append(data)
    for container in containers:
        _parse_price_rows(container, reverse_map, prices)
    return prices


def normalize_dhan_ltp_response(body, segment, mapping):
    reverse_map = _reverse_symbol_mapping(mapping)
    prices = parse_dhan_ltp_prices(body, segment, reverse_map)
    quotes = parse_dhan_quotes(body, segment, reverse_map)
    return prices, quotes


def _snapshot_event_maps(prices, quotes, received_at):
    event_times = {}
    received_times = {}
    sources = {}
    ambiguous = {}
    for raw_symbol in prices or {}:
        symbol = str(raw_symbol or "").upper().strip()
        quote = (quotes or {}).get(raw_symbol) or (quotes or {}).get(symbol) or {}
        event = _parse_dhan_event_ts(quote.get("event_timestamp")) if isinstance(quote, dict) else None
        source = str((quote or {}).get("event_timestamp_source") or "MISSING_EVENT_TIME_SOURCE").upper()
        is_ambiguous = bool((quote or {}).get("event_timestamp_ambiguous") or event is None or source != "DHAN_LAST_TRADE_TIME")
        if event is not None:
            event_times[symbol] = event.isoformat()
        received_times[symbol] = str(received_at)
        sources[symbol] = source
        ambiguous[symbol] = is_ambiguous
    return {
        "price_timestamps": event_times,
        "price_received_timestamps": received_times,
        "price_timestamp_sources": sources,
        "price_timestamp_ambiguous": ambiguous,
    }


def _direct_dhan_request(symbols, cfg, settings):
    requested, mapping, missing = _build_symbol_mapping(symbols)
    segment = str(cfg.dhan_exchange_segment).upper()
    if missing:
        return requested, mapping, missing, None, None, None
    payload = _build_payload(segment, mapping)
    response = requests.post(QUOTE_URL, headers=_headers(cfg), json=payload, timeout=settings["request_timeout_seconds"])
    body = None
    try:
        body = response.json()
    except Exception:
        body = {}
    return requested, mapping, missing, payload, response, body


def dhan_ltp_forced_refresh_diagnostic(
    symbols,
    cfg,
    force=False,
    dry_run=False,
    *,
    persist_cache: bool = False,
):
    settings = _settings()
    requested, mapping, missing = _build_symbol_mapping(symbols)
    segment = str(cfg.dhan_exchange_segment).upper()
    payload = _build_payload(segment, mapping) if not missing else {segment: []}
    diagnostic = {
        "endpoint_path": _endpoint_path(),
        "http_status_code": None,
        "request_exchange_segment_keys": list(payload.keys()),
        "requested_security_ids_count": len(next(iter(payload.values()), [])),
        "response_top_level_keys": [],
        "returned_symbol_security_count": 0,
        "provider_error_message": None,
        "parser_result_count": 0,
        "event_ready_symbol_count": 0,
        "event_not_ready_symbol_count": 0,
        "event_evidence_status": "DHAN_EVENT_TIME_NOT_READY",
        "event_evidence_reasons": {},
        "cache_persisted": False,
        "cache_persisted_symbols_count": 0,
    }
    if not cfg.dhan_client_id or not cfg.dhan_access_token:
        diagnostic["provider_error_message"] = "Dhan credentials missing"
        return diagnostic
    if missing:
        diagnostic["provider_error_message"] = f"Missing security IDs for {len(missing)} requested symbols"
        return diagnostic
    cal = calendar_status(getattr(cfg, "dhan_exchange_segment", "NSE_EQ"))
    diagnostic["calendar_status"] = cal.get("calendar_status")
    diagnostic["session_status"] = cal.get("market_session_status")
    if dry_run:
        diagnostic["provider_error_message"] = "DRY_RUN_NO_DHAN_CALL"
        return diagnostic
    if should_skip_provider(cal):
        _write_provider_state(last_market_closed_skip_at=_now().isoformat(), provider_block_reason=cal.get("calendar_status"))
        diagnostic["provider_error_message"] = str(cal.get("calendar_status"))
        return diagnostic
    state = _provider_state()
    cooldown_until = _parse_ts(state.get("cooldown_until"))
    if cooldown_until and _now() < cooldown_until:
        diagnostic["cooldown_until"] = cooldown_until.isoformat()
        diagnostic["provider_error_message"] = "PROVIDER_COOLDOWN_ACTIVE"
        return diagnostic
    cal = calendar_status(getattr(cfg, "dhan_exchange_segment", "NSE_EQ"))
    diagnostic["calendar_status"] = cal.get("calendar_status")
    diagnostic["session_status"] = cal.get("market_session_status")
    try:
        _write_provider_state(last_forced_diagnostic_at=_now().isoformat())
        response, body = _guarded_dhan_post(QUOTE_URL, cfg, payload, settings)
        diagnostic["http_status_code"] = response.status_code
        diagnostic["response_top_level_keys"] = list(body.keys()) if isinstance(body, dict) else []
        segment_data = body.get("data", {}).get(segment, {}) if isinstance(body, dict) else {}
        diagnostic["returned_symbol_security_count"] = len(segment_data) if hasattr(segment_data, "__len__") else 0
        prices, quotes = normalize_dhan_ltp_response(body, segment, mapping)
        diagnostic["quote_parser_result_count"] = len(quotes)
        diagnostic["parser_result_count"] = len(prices)
        diagnostic["parser_symbols"] = sorted(prices)
        received_at = _now().isoformat()
        event_maps = _snapshot_event_maps(prices, quotes, received_at)
        event_snapshot = {
            "timestamp": received_at,
            "source": "DHAN_QUOTE",
            "prices": prices,
            "quotes": quotes,
            **event_maps,
        }
        event_freshness = {
            symbol: evaluate_symbol_ltp_freshness(
                symbol,
                event_snapshot,
                now=_now(),
                ttl_seconds=float(settings["cache_ttl_seconds"]),
            )
            for symbol in prices
        }
        event_ready_symbols = sorted(
            symbol for symbol, evidence in event_freshness.items() if evidence.get("fresh") is True
        )
        event_reasons: dict[str, int] = {}
        for evidence in event_freshness.values():
            reason = str(evidence.get("reason") or "SYMBOL_LTP_EVENT_EVIDENCE_UNKNOWN")
            event_reasons[reason] = event_reasons.get(reason, 0) + 1
        diagnostic["event_ready_symbol_count"] = len(event_ready_symbols)
        diagnostic["event_ready_symbols"] = event_ready_symbols
        diagnostic["event_not_ready_symbol_count"] = max(0, len(prices) - len(event_ready_symbols))
        diagnostic["event_time_missing_count"] = sum(
            count
            for reason, count in event_reasons.items()
            if reason in {"SYMBOL_LTP_TIMESTAMP_MISSING", "SYMBOL_LTP_EVENT_TIMESTAMP_AMBIGUOUS"}
        )
        diagnostic["event_evidence_reasons"] = dict(sorted(event_reasons.items()))
        diagnostic["event_evidence_status"] = (
            "DHAN_EVENT_TIME_READY" if event_ready_symbols else "DHAN_EVENT_TIME_NOT_READY"
        )
        body_text = str(body).lower()
        body_code = str(
            body.get("code") or body.get("errorCode") or body.get("error_code") or ""
        ) if isinstance(body, dict) else ""
        body_status = str(body.get("status") or "").lower() if isinstance(body, dict) else ""
        body_has_data = bool(body.get("data")) if isinstance(body, dict) else False
        body_auth_failure = any(
            term in body_text
            for term in ("unauthorized", "invalid token", "authentication failed")
        )
        body_entitlement_failure = any(
            term in body_text
            for term in ("entitlement", "not subscribed", "market data access")
        )
        if response.status_code == 401 or body_auth_failure:
            provider_status, error_summary = _auth_error_summary(response.status_code, body)
            _set_provider_cooldown(
                provider_status,
                cfg=cfg,
                provider_status=provider_status,
                provider_error_summary=error_summary,
            )
            diagnostic["provider_error_message"] = provider_status
        elif response.status_code == 429 or body_code == "805" or "too many" in body_text:
            diagnostic["provider_error_message"] = (
                "DHAN_RATE_LIMITED_805" if body_code == "805" or "too many" in body_text
                else "DHAN_RATE_LIMITED"
            )
        elif response.status_code >= 400:
            diagnostic["provider_error_message"] = f"DHAN_HTTP_{response.status_code}"
        elif body_entitlement_failure:
            diagnostic["provider_error_message"] = "DHAN_ENTITLEMENT_EMPTY"
            _write_provider_state(
                provider_status="ENTITLEMENT_EMPTY",
                provider_block_reason="DHAN_ENTITLEMENT_EMPTY",
                provider_error_summary="ENTITLEMENT_OR_SUBSCRIPTION_REQUIRED",
            )
        elif body_status and body_status not in {"success", "ok"} and not body_has_data:
            diagnostic["provider_error_message"] = "DHAN_PROVIDER_REJECTED_REQUEST"
            _write_provider_state(provider_block_reason="DHAN_PROVIDER_REJECTED_REQUEST")
        elif not prices:
            diagnostic["provider_error_message"] = "No LTP prices returned from Dhan"
        elif not event_ready_symbols:
            diagnostic["provider_error_message"] = (
                "DHAN_EVENT_TIME_MISSING"
                if diagnostic["event_time_missing_count"] == len(prices)
                else "DHAN_EVENT_TIME_STALE_OR_WRONG_SESSION"
            )
        elif persist_cache:
            timestamp = received_at
            requested_symbols = [str(symbol).upper() for symbol in requested]
            safe_prices = {symbol: prices[symbol] for symbol in event_ready_symbols}
            safe_quotes = {symbol: quotes[symbol] for symbol in event_ready_symbols if symbol in quotes}
            snapshot = {
                "timestamp": timestamp,
                "source": "DHAN_QUOTE",
                "prices": safe_prices,
                "quotes": safe_quotes,
                **event_maps,
                "provider_status": "OK",
                "requested_symbols_count": len(requested_symbols),
                "returned_symbols_count": len(safe_prices),
                "missing_symbols": [symbol for symbol in requested_symbols if symbol not in safe_prices],
                "provider_failure_reason": "DHAN_EVENT_TIME_PARTIAL" if len(safe_prices) != len(prices) else None,
                "last_provider_success_at": timestamp,
                "last_provider_error_at": None,
                "cache_age_seconds": 0,
                "cache_ttl_seconds": settings["cache_ttl_seconds"],
                "cooldown_until": None,
                "using_cached_data": False,
            }
            _clear_provider_auth_failure("AUTH_SUCCESS")
            _write_provider_state(
                last_successful_ltp_at=timestamp,
                provider_block_reason=None,
            )
            _save_cache(snapshot)
            _record_snapshot(snapshot)
            diagnostic["cache_persisted"] = True
            diagnostic["cache_persisted_symbols_count"] = len(safe_prices)
    except requests.RequestException as exc:
        diagnostic["provider_error_message"] = f"DHAN_PROVIDER_ERROR: {_safe_error(exc)}"
    except Exception as exc:
        diagnostic["provider_error_message"] = f"DHAN_DIAGNOSTIC_ERROR: {_safe_error(exc)}"
    return diagnostic


def get_dhan_ltp_snapshot(symbols, cfg, force_refresh=False):
    global _COOLDOWN_UNTIL, _LAST_REQUEST_AT
    auth_status, auth_summary = _classify_auth_config(cfg)
    if auth_status:
        settings = _settings()
        _write_provider_state(provider_status=auth_status, provider_block_reason=auth_status, provider_error_summary=auth_summary)
        return _record_snapshot(_cache_snapshot(symbols, auth_status, auth_status, settings, using_cached=False))

    settings = _settings()
    now = _now()
    cache = _load_cache()
    cache_state = _cache_state(cache, symbols, settings)
    cache_fresh = cache_state["fresh"]
    cal = calendar_status(getattr(cfg, "dhan_exchange_segment", "NSE_EQ"))

    if not force_refresh and should_skip_provider(cal):
        return _market_closed_snapshot(symbols, cfg, settings, cal)

    cooldown_diag = _cooldown_status_for_cfg(cfg)
    cooldown_until = _parse_ts(cooldown_diag.get("cooldown_until"))
    if cooldown_until and now < cooldown_until:
        status = "CACHE_FALLBACK" if cache_fresh else "STALE_CACHE"
        _write_provider_state(cooldown_until=cooldown_until.isoformat(), provider_block_reason="PROVIDER_COOLDOWN_ACTIVE")
        return _record_snapshot(_cache_snapshot(symbols, status, "PROVIDER_COOLDOWN_ACTIVE", settings))

    last_request_at = _state_last_request_at()
    if not force_refresh and last_request_at and (now - last_request_at).total_seconds() < settings["min_refresh_interval_seconds"]:
        if cache_fresh:
            return _record_snapshot(_cache_snapshot(symbols, "CACHE_FALLBACK", "MIN_REFRESH_INTERVAL_ACTIVE", settings))
        _write_provider_state(provider_block_reason="DHAN_ANTI_SPAM_GUARD_ACTIVE")
        return _record_snapshot(_cache_snapshot(symbols, "STALE_CACHE", "DHAN_ANTI_SPAM_GUARD_ACTIVE", settings, using_cached=False))

    requested, mapping, missing = _build_symbol_mapping(symbols)
    if not mapping:
        return _record_snapshot(
            _cache_snapshot(
                symbols,
                "NO_DATA",
                f"Missing security IDs for all {len(requested)} requested symbols",
                settings,
                using_cached=False,
            )
        )
    mapped_requested = [symbol for symbol in requested if symbol in mapping]
    payload = _build_payload(str(cfg.dhan_exchange_segment).upper(), mapping)

    try:
        _LAST_REQUEST_AT = now
        r, body = _guarded_dhan_post(QUOTE_URL, cfg, payload, settings)
        _write_provider_state(provider_block_reason=None)
        _provider_audit("DHAN_LTP_REQUEST_BUNDLED", {"exchange_segment_keys": list(payload.keys()), "requested_security_ids_count": len(next(iter(payload.values()), []))})
        if r.status_code == 429:
            status = "CACHE_FALLBACK" if cache_fresh else "RATE_LIMITED"
            reason = "DHAN_RATE_LIMITED; using fresh cache" if cache_fresh else "DHAN_RATE_LIMITED; cache stale or missing"
            return _record_snapshot(_cache_snapshot(symbols, status, reason, settings))
        if r.status_code == 401:
            provider_status, error_summary = _auth_error_summary(r.status_code, body)
            _set_provider_cooldown(provider_status, cfg=cfg, provider_status=provider_status, provider_error_summary=error_summary)
            status = "CACHE_FALLBACK" if cache_fresh else "DHAN_TOKEN_UNAUTHORIZED"
            return _record_snapshot(_cache_snapshot(symbols, status, provider_status, settings, using_cached=cache_fresh))
        if body is None:
            _write_provider_state(provider_block_reason="PARSER_ERROR")
            return _record_snapshot(_cache_snapshot(symbols, "PARSER_ERROR", "DHAN_RESPONSE_JSON_PARSE_FAILED", settings, using_cached=False))
        r.raise_for_status()
    except requests.RequestException as exc:
        status = "CACHE_FALLBACK" if cache_fresh else "PROVIDER_ERROR"
        reason = f"DHAN_PROVIDER_ERROR: {_safe_error(exc)}"
        _write_provider_state(provider_block_reason=reason)
        return _record_snapshot(_cache_snapshot(symbols, status, reason, settings))

    body_status = str(body.get("status", "")).lower() if isinstance(body, dict) else ""
    body_code = str(body.get("code") or body.get("errorCode") or body.get("error_code") or "")
    if body_code == "805" or "too many" in str(body).lower():
        status = "CACHE_FALLBACK" if cache_fresh else "RATE_LIMITED"
        return _record_snapshot(_cache_snapshot(symbols, status, "DHAN_RATE_LIMITED_805", settings))
    if body_status and body_status not in {"success", "ok"} and not body.get("data"):
        _write_provider_state(provider_block_reason="PROVIDER_ERROR")
        return _record_snapshot(_cache_snapshot(symbols, "PROVIDER_ERROR", "DHAN_PROVIDER_REJECTED_REQUEST", settings, using_cached=False))

    try:
        prices, quotes = normalize_dhan_ltp_response(body, str(cfg.dhan_exchange_segment).upper(), mapping)
    except Exception:
        _write_provider_state(provider_block_reason="PARSER_ERROR")
        return _record_snapshot(_cache_snapshot(symbols, "PARSER_ERROR", "DHAN_LTP_PARSER_ERROR", settings, using_cached=False))

    if not prices:
        _write_provider_state(last_empty_data_at=_now().isoformat(), provider_block_reason="DHAN_RETURNED_EMPTY_DATA")
        _provider_audit("DHAN_EMPTY_DATA_OPEN_MARKET", {"exchange_segment": str(cfg.dhan_exchange_segment).upper(), "requested_symbols_count": len(requested)})
        if cache_fresh:
            return _record_snapshot(_cache_snapshot(symbols, "CACHE_FALLBACK", "No LTP prices returned from Dhan; using fresh cache", settings))
        status = "EMPTY_CACHE" if cache_state["empty"] else "NO_DATA"
        return _record_snapshot(_cache_snapshot(symbols, "ENTITLEMENT_EMPTY" if status == "NO_DATA" else status, "DHAN_RETURNED_EMPTY_DATA", settings, using_cached=False))
    received_at = _now().isoformat()
    event_maps = _snapshot_event_maps(prices, quotes, received_at)
    safe_prices = {
        symbol: price
        for symbol, price in prices.items()
        if event_maps["price_timestamps"].get(symbol)
        and not event_maps["price_timestamp_ambiguous"].get(symbol, True)
    }
    safe_quotes = {symbol: quotes[symbol] for symbol in safe_prices if symbol in quotes}
    if not safe_prices:
        _write_provider_state(last_empty_data_at=received_at, provider_block_reason="DHAN_EVENT_TIME_MISSING")
        if cache_fresh:
            return _record_snapshot(_cache_snapshot(symbols, "CACHE_FALLBACK", "DHAN_EVENT_TIME_MISSING", settings))
        return _record_snapshot(_cache_snapshot(symbols, "NO_DATA", "DHAN_EVENT_TIME_MISSING", settings, using_cached=False))
    missing_ltp = [s for s in requested if s not in safe_prices]
    provider_failure_reason = None
    if missing or missing_ltp:
        provider_failure_reason = (
            f"DHAN_QUOTE_PARTIAL: {len(safe_prices)}/{len(requested)} symbols returned with event time"
            + (f"; missing_security_ids={len(missing)}" if missing else "")
        )

    snapshot = {
        "timestamp": received_at,
        "source": "DHAN_QUOTE",
        "prices": safe_prices,
        "quotes": safe_quotes,
        **event_maps,
        "provider_status": "OK",
        "requested_symbols_count": len(requested),
        "returned_symbols_count": len(safe_prices),
        "missing_symbols": missing_ltp,
        "provider_failure_reason": provider_failure_reason,
        "missing_security_id_symbols": missing,
        "last_provider_success_at": _now().isoformat(),
        "last_provider_error_at": None,
        "cache_age_seconds": 0,
        "cache_ttl_seconds": settings["cache_ttl_seconds"],
        "cooldown_until": _COOLDOWN_UNTIL.isoformat() if _COOLDOWN_UNTIL else None,
        "using_cached_data": False,
    }
    _clear_provider_auth_failure("AUTH_SUCCESS")
    _write_provider_state(last_successful_ltp_at=snapshot["last_provider_success_at"], provider_block_reason=None)
    _save_cache(snapshot)
    return _record_snapshot(snapshot)


def _normalize_dhan_intraday_timestamp(raw):
    """Normalize Dhan intraday timestamps under one source-specific policy.

    Dhan intraday numeric epochs are absolute UTC instants. Aware datetime/ISO
    values are converted to UTC. Naive datetime strings are rejected because
    silently guessing UTC or IST would change the trading date/session.
    """

    if raw in {None, ""}:
        return None
    if isinstance(raw, datetime):
        parsed = raw
    elif isinstance(raw, (int, float)):
        try:
            number = float(raw)
            if not math.isfinite(number):
                return None
            if abs(number) > 10_000_000_000:
                number /= 1000.0
            parsed = datetime.fromtimestamp(number, tz=timezone.utc)
        except (TypeError, ValueError, OSError, OverflowError):
            return None
    else:
        text = str(raw).strip()
        if not text:
            return None
        try:
            number = float(text)
        except ValueError:
            try:
                parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
            except ValueError:
                return None
        else:
            return _normalize_dhan_intraday_timestamp(number)
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(timezone.utc)


def _positive_finite_number(raw):
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) and value > 0 else None


def _nonnegative_finite_number(raw):
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) and value >= 0 else None


def _validate_dhan_candle(
    raw,
    *,
    interval,
    received_at,
    now,
    requested_trading_date,
):
    if not isinstance(raw, dict):
        return None, "MALFORMED_CANDLE_ROW"
    event_time = _normalize_dhan_intraday_timestamp(
        raw.get("event_time")
        or raw.get("timestamp")
        or raw.get("time")
        or raw.get("datetime")
        or raw.get("start_time")
        or raw.get("date")
    )
    if event_time is None:
        return None, "INVALID_TIMESTAMP"
    values = {
        key: _positive_finite_number(raw.get(key))
        for key in ("open", "high", "low", "close")
    }
    if any(value is None for value in values.values()):
        return None, "INVALID_OHLC"
    volume = _nonnegative_finite_number(raw.get("volume"))
    if volume is None:
        return None, "INVALID_VOLUME"
    delta = interval_delta(interval)
    if delta is None:
        return None, "INVALID_INTERVAL"
    local_start = event_time.astimezone(IST)
    bar_end_time = event_time + delta
    local_end = bar_end_time.astimezone(IST)
    if local_start.date().isoformat() != requested_trading_date:
        reason = (
            "PREVIOUS_TRADING_DATE"
            if local_start.date().isoformat() < requested_trading_date
            else "FUTURE_TRADING_DATE"
        )
        return None, reason
    if (
        local_start.time().replace(tzinfo=None) < NSE_CANDLE_SESSION_START
        or local_end.date() != local_start.date()
        or local_end.time().replace(tzinfo=None) > NSE_CANDLE_SESSION_END
    ):
        return None, "OUTSIDE_NSE_SESSION"
    if bar_end_time > now:
        return None, "INCOMPLETE_BAR"
    normalized = {
        **raw,
        "timestamp": event_time.isoformat(),
        **values,
        "volume": volume,
    }
    evidence = candle_evidence(
        normalized,
        {"interval": interval, "received_at": received_at},
        interval=interval,
        source="DHAN",
        now=now,
    )
    if not evidence.completed_bar:
        return None, evidence.freshness_reason
    normalized.update(evidence.as_dict())
    normalized["candle_label_semantics"] = DHAN_INTRADAY_CANDLE_LABEL
    return normalized, None


def _dhan_candle_arrays(body):
    data = body.get("data", body) if isinstance(body, dict) else None
    if not isinstance(data, dict):
        return None, {}, "MALFORMED_RESPONSE_BODY"
    arrays = {
        "open": data.get("open") if data.get("open") is not None else data.get("o"),
        "high": data.get("high") if data.get("high") is not None else data.get("h"),
        "low": data.get("low") if data.get("low") is not None else data.get("l"),
        "close": data.get("close") if data.get("close") is not None else data.get("c"),
        "volume": data.get("volume") if data.get("volume") is not None else data.get("v"),
        "timestamp": (
            data.get("timestamp")
            if data.get("timestamp") is not None
            else data.get("time")
            if data.get("time") is not None
            else data.get("t")
        ),
    }
    lengths = {key: len(value) if isinstance(value, list) else None for key, value in arrays.items()}
    if any(length is None for length in lengths.values()) or len(set(lengths.values())) != 1:
        return None, lengths, "OHLCV_ARRAY_LENGTH_MISMATCH"
    return arrays, lengths, None


def _parse_dhan_candles_with_diagnostics(
    body,
    *,
    interval=None,
    received_at=None,
    now=None,
    requested_trading_date=None,
):
    now_utc = now or received_at or _now()
    if not isinstance(now_utc, datetime) or now_utc.tzinfo is None:
        raise ValueError("Dhan candle normalization requires an aware current time")
    now_utc = now_utc.astimezone(timezone.utc)
    received_utc = received_at or now_utc
    if not isinstance(received_utc, datetime) or received_utc.tzinfo is None:
        raise ValueError("Dhan candle normalization requires an aware receive time")
    received_utc = received_utc.astimezone(timezone.utc)
    trading_date = requested_trading_date or now_utc.astimezone(IST).date().isoformat()
    arrays, lengths, shape_error = _dhan_candle_arrays(body)
    summary = {
        "timestamp_policy": DHAN_INTRADAY_TIMESTAMP_POLICY,
        "candle_label_semantics": DHAN_INTRADAY_CANDLE_LABEL,
        "requested_trading_date": trading_date,
        "array_lengths": lengths,
        "arrays_aligned": shape_error is None,
        "raw_candle_count": lengths.get("timestamp") or 0,
        "accepted_candle_count": 0,
        "rejected_candle_count": 0,
        "rejection_reasons": [],
    }
    if shape_error:
        summary["rejection_reasons"] = [shape_error]
        summary["rejected_candle_count"] = max((length or 0) for length in lengths.values()) if lengths else 0
        return [], summary
    candles = []
    rejection_reasons = []
    for idx in range(lengths["timestamp"]):
        raw = {key: values[idx] for key, values in arrays.items()}
        candle, reason = _validate_dhan_candle(
            raw,
            interval=interval,
            received_at=received_utc,
            now=now_utc,
            requested_trading_date=trading_date,
        )
        if candle is None:
            rejection_reasons.append(reason or "INVALID_CANDLE")
            continue
        candles.append(candle)
    summary["accepted_candle_count"] = len(candles)
    summary["rejected_candle_count"] = len(rejection_reasons)
    summary["rejection_reasons"] = sorted(set(rejection_reasons))
    return candles, summary


def _normalize_interval(interval: str | None) -> str:
    raw = str(interval or "5minute").strip().lower()
    mapping = {"1m": "1", "1minute": "1", "5m": "5", "5minute": "5", "15m": "15", "15minute": "15"}
    return mapping.get(raw, raw.replace("minute", ""))


def _to_dhan_intraday_datetime_string(ts):
    try:
        from app.exchange_calendar import IST

        local = ts.astimezone(IST)
    except Exception:
        local = ts
    return local.strftime("%Y-%m-%d %H:%M:%S")


def _dhan_intraday_request_range(now):
    try:
        from app.exchange_calendar import IST

        local = now.astimezone(IST)
        start = local.replace(hour=9, minute=15, second=0, microsecond=0)
    except Exception:
        local = now
        start = now.replace(hour=9, minute=15, second=0, microsecond=0)
    if local < start:
        start = local - timedelta(days=1)
    return _to_dhan_intraday_datetime_string(start), _to_dhan_intraday_datetime_string(local)


def _response_keys(body):
    if isinstance(body, dict):
        data = body.get("data") if isinstance(body.get("data"), dict) else body
        return sorted(str(key) for key in data.keys())
    if isinstance(body, list):
        return ["<list>"]
    return [type(body).__name__]


def _candle_diagnostic(
    *,
    payload,
    security_id_count,
    response=None,
    body=None,
    candles=None,
    parse_summary=None,
    exception=None,
):
    candles = candles if isinstance(candles, list) else []
    parse_summary = parse_summary if isinstance(parse_summary, dict) else {}
    first_ts = None
    last_ts = None
    for candle in candles:
        ts = _parse_ts(candle.get("timestamp")) if isinstance(candle, dict) else None
        if ts and (first_ts is None or ts < first_ts):
            first_ts = ts
        if ts and (last_ts is None or ts > last_ts):
            last_ts = ts
    provider_error_body = None
    if isinstance(body, dict):
        provider_error_body = {
            key: body.get(key)
            for key in ("status", "code", "errorCode", "error_code", "message", "remarks")
            if key in body
        }
    return {
        "endpoint": INTRADAY_CHART_URL,
        "endpoint_path": "/v2/charts/intraday",
        "request_range": {
            "fromDate": payload.get("fromDate") if isinstance(payload, dict) else None,
            "toDate": payload.get("toDate") if isinstance(payload, dict) else None,
        },
        "interval": payload.get("interval") if isinstance(payload, dict) else None,
        "exchangeSegment": payload.get("exchangeSegment") if isinstance(payload, dict) else None,
        "instrument": payload.get("instrument") if isinstance(payload, dict) else None,
        "security_id_count": security_id_count,
        "http_status": getattr(response, "status_code", None),
        "response_keys": _response_keys(body),
        "parsed_candle_count": len(candles),
        "accepted_candle_count": len(candles),
        "raw_candle_count": parse_summary.get("raw_candle_count"),
        "rejected_candle_count": parse_summary.get("rejected_candle_count", 0),
        "rejection_reasons": list(parse_summary.get("rejection_reasons") or []),
        "array_lengths": parse_summary.get("array_lengths"),
        "arrays_aligned": parse_summary.get("arrays_aligned"),
        "timestamp_policy": parse_summary.get("timestamp_policy", DHAN_INTRADAY_TIMESTAMP_POLICY),
        "candle_label_semantics": parse_summary.get(
            "candle_label_semantics", DHAN_INTRADAY_CANDLE_LABEL
        ),
        "requested_trading_date": parse_summary.get("requested_trading_date"),
        "first_candle_timestamp": first_ts.isoformat() if first_ts else None,
        "last_candle_timestamp": last_ts.isoformat() if last_ts else None,
        "exception": _safe_error(exception) if exception else None,
        "provider_error_body": provider_error_body,
    }


def _parse_dhan_candles(body, *, interval=None, received_at=None):
    candles, _summary = _parse_dhan_candles_with_diagnostics(
        body,
        interval=interval,
        received_at=received_at,
    )
    return candles


def _candle_row_timestamp(row, candle):
    for key in ("event_time", "timestamp", "time", "datetime", "start_time", "date"):
        ts = _normalize_dhan_intraday_timestamp(candle.get(key)) if isinstance(candle, dict) else None
        if ts:
            return ts
    return None


def _validated_cached_dhan_candles(row, *, now=None):
    if not isinstance(row, dict):
        return [], []
    candles = row.get("candles") if isinstance(row.get("candles"), list) else []
    now_utc = now or _now()
    if not isinstance(now_utc, datetime) or now_utc.tzinfo is None:
        return [], ["INVALID_CURRENT_TIME"]
    now_utc = now_utc.astimezone(timezone.utc)
    trading_date = now_utc.astimezone(IST).date().isoformat()
    accepted = []
    rejected = []
    for candle in candles:
        normalized, reason = _validate_dhan_candle(
            candle,
            interval=(candle.get("interval") if isinstance(candle, dict) else None) or row.get("interval"),
            received_at=_normalize_dhan_intraday_timestamp(
                candle.get("received_at") if isinstance(candle, dict) else None
            )
            or _normalize_dhan_intraday_timestamp(row.get("fetched_at"))
            or now_utc,
            now=now_utc,
            requested_trading_date=trading_date,
        )
        if normalized is None:
            rejected.append(reason or "INVALID_CANDLE")
        else:
            accepted.append(normalized)
    accepted.sort(key=lambda candle: _candle_row_timestamp(row, candle) or datetime.min.replace(tzinfo=timezone.utc))
    return accepted, sorted(set(rejected))


def _latest_current_day_candle_timestamp(row):
    accepted, _rejected = _validated_cached_dhan_candles(row, now=_now())
    if not accepted:
        return None
    return _candle_row_timestamp(row, accepted[-1])


def _load_candle_cache():
    cache = read_json(CANDLE_CACHE_FILE, {})
    return cache if isinstance(cache, dict) else {}


def _save_candle_cache(cache):
    write_json(CANDLE_CACHE_FILE, cache if isinstance(cache, dict) else {})


def _fresh_cached_candles(symbols, settings, allow_stale: bool = False):
    cache = _load_candle_cache()
    out = {}
    for symbol in [str(s).upper() for s in symbols]:
        row = cache.get(symbol) if isinstance(cache, dict) else None
        if not isinstance(row, dict):
            continue
        now = _now()
        candles, rejected = _validated_cached_dhan_candles(row, now=now)
        latest_end = _normalize_dhan_intraday_timestamp(candles[-1].get("bar_end_time")) if candles else None
        age_seconds = (now - latest_end).total_seconds() if latest_end else None
        fresh = bool(age_seconds is not None and 0 <= age_seconds <= settings["candle_ttl_seconds"])
        if candles and (fresh or allow_stale):
            out[symbol] = {
                **row,
                "candles": candles,
                "accepted_candle_count": len(candles),
                "rejected_candle_reasons": rejected,
                "latest_completed_bar_end_time": latest_end.isoformat() if latest_end else None,
                "fresh_completed_candle": fresh,
            }
    return out


def get_dhan_intraday_candles(symbols, cfg, interval=None, force_refresh=False, dry_run=False):
    settings = _settings()
    requested, mapping, missing = _build_symbol_mapping(symbols)
    cal = calendar_status(getattr(cfg, "dhan_exchange_segment", "NSE_EQ"))
    result = {
        "timestamp": _now().isoformat(),
        "source": "DHAN_INTRADAY_CANDLES",
        "provider_status": None,
        "provider_failure_reason": None,
        "symbols_requested": requested,
        "symbols_returned": [],
        "candles": {},
        "missing_symbols": list(missing),
        "candle_count": 0,
        **_cooldown_status(),
    }
    if dry_run:
        result["provider_status"] = "DRY_RUN"
        return result
    auth_status, auth_summary = _classify_auth_config(cfg)
    if auth_status:
        result["provider_status"] = auth_status
        result["provider_failure_reason"] = auth_status
        result["provider_error_summary"] = auth_summary
        _write_provider_state(provider_status=auth_status, provider_block_reason=auth_status, provider_error_summary=auth_summary)
        return result
    if should_skip_provider(cal):
        _write_provider_state(last_market_closed_skip_at=_now().isoformat(), provider_block_reason=cal.get("calendar_status"))
        result["provider_status"] = "MARKET_CLOSED"
        result["provider_failure_reason"] = str(cal.get("calendar_status"))
        return result
    cooldown = _cooldown_status_for_cfg(cfg)
    if cooldown["cooldown_active"]:
        result.update(cooldown)
        result["provider_status"] = "PROVIDER_COOLDOWN_ACTIVE"
        result["provider_failure_reason"] = "PROVIDER_COOLDOWN_ACTIVE"
        return result

    cached = {} if force_refresh else _fresh_cached_candles(requested, settings)
    if not missing and len(cached) >= len(requested):
        result["provider_status"] = "USING_FRESH_CACHE"
        result["symbols_returned"] = list(cached)
        result["candles"] = {k: v.get("candles", []) for k, v in cached.items()}
        result["candle_count"] = len(result["candles"])
        return result

    cache = _load_candle_cache()
    interval_value = _normalize_interval(interval or getattr(cfg, "candle_interval", "5minute"))
    fetch_now = _now()
    requested_trading_date = fetch_now.astimezone(IST).date().isoformat()
    from_date, to_date = _dhan_intraday_request_range(fetch_now)
    errors = {}
    diagnostics = {}
    security_id_count = len(requested) - len(missing)
    for symbol in requested:
        if symbol in missing:
            errors[symbol] = "MISSING_SECURITY_ID"
            diagnostics[symbol] = _candle_diagnostic(
                payload={
                    "fromDate": from_date,
                    "toDate": to_date,
                    "interval": interval_value,
                    "exchangeSegment": str(cfg.dhan_exchange_segment).upper(),
                    "instrument": "EQUITY",
                },
                security_id_count=security_id_count,
                parse_summary={
                    "requested_trading_date": requested_trading_date,
                    "accepted_candle_count": 0,
                    "rejection_reasons": ["MISSING_SECURITY_ID"],
                    "arrays_aligned": None,
                },
            )
            continue
        if not force_refresh and symbol in cached:
            continue
        payload = {
            "securityId": str(mapping.get(symbol)),
            "exchangeSegment": str(cfg.dhan_exchange_segment).upper(),
            "instrument": "EQUITY",
            "interval": interval_value,
            "oi": False,
            "fromDate": from_date,
            "toDate": to_date,
        }
        try:
            response, body = _guarded_dhan_post(INTRADAY_CHART_URL, cfg, payload, settings)
            if response.status_code == 429:
                result.update(_cooldown_status())
                result["provider_status"] = "PROVIDER_COOLDOWN_ACTIVE"
                result["provider_failure_reason"] = "DHAN_RATE_LIMITED"
                break
            if response.status_code == 401:
                provider_status, error_summary = _auth_error_summary(response.status_code, body)
                _set_provider_cooldown(provider_status, cfg=cfg, provider_status=provider_status, provider_error_summary=error_summary)
                result.update(_cooldown_status())
                result["provider_status"] = provider_status
                result["provider_failure_reason"] = provider_status
                result["provider_error_summary"] = error_summary
                break
            body_code = str(body.get("code") or body.get("errorCode") or body.get("error_code") or "") if isinstance(body, dict) else ""
            if body_code == "805" or "too many" in str(body).lower():
                result.update(_cooldown_status())
                result["provider_status"] = "PROVIDER_COOLDOWN_ACTIVE"
                result["provider_failure_reason"] = "DHAN_RATE_LIMITED_805"
                break
            response.raise_for_status()
            received_at = _now()
            candles, parse_summary = _parse_dhan_candles_with_diagnostics(
                body,
                interval=interval_value,
                received_at=received_at,
                now=received_at,
                requested_trading_date=requested_trading_date,
            )
            diagnostics[symbol] = _candle_diagnostic(
                payload=payload,
                security_id_count=security_id_count,
                response=response,
                body=body,
                candles=candles,
                parse_summary=parse_summary,
            )
            if not candles:
                reasons = parse_summary.get("rejection_reasons") or []
                errors[symbol] = reasons[0] if reasons else "DHAN_CANDLES_MISSING"
                cache[symbol] = {
                    "symbol": symbol,
                    "source": "DHAN_INTRADAY",
                    "interval": interval_value,
                    "requested_trading_date": requested_trading_date,
                    "timestamp_policy": DHAN_INTRADAY_TIMESTAMP_POLICY,
                    "candle_label_semantics": DHAN_INTRADAY_CANDLE_LABEL,
                    "fetched_at": _now().isoformat(),
                    "candles": [],
                    "exclusion_reasons": reasons or ["DHAN_CANDLES_MISSING"],
                }
                continue
            row = {
                "symbol": symbol,
                "source": "DHAN_INTRADAY",
                "interval": interval_value,
                "requested_trading_date": requested_trading_date,
                "timestamp_policy": DHAN_INTRADAY_TIMESTAMP_POLICY,
                "candle_label_semantics": DHAN_INTRADAY_CANDLE_LABEL,
                "fetched_at": _now().isoformat(),
                "candles": candles[-100:],
            }
            cache[symbol] = row
            if len(candles) < settings["candle_min_bars"]:
                errors[symbol] = f"DHAN_CANDLE_THRESHOLD_NOT_MET:{len(candles)}/{settings['candle_min_bars']}"
        except requests.RequestException as exc:
            errors[symbol] = f"DHAN_CANDLE_PROVIDER_ERROR: {_safe_error(exc)}"
            diagnostics[symbol] = _candle_diagnostic(
                payload=payload,
                security_id_count=security_id_count,
                exception=exc,
            )
        except Exception as exc:
            errors[symbol] = f"DHAN_CANDLE_PROVIDER_ERROR: {_safe_error(exc)}"
            diagnostics[symbol] = _candle_diagnostic(
                payload=payload,
                security_id_count=security_id_count,
                exception=exc,
            )

    _save_candle_cache(cache)
    all_fresh = _fresh_cached_candles(requested, settings)
    all_fresh = {symbol: row for symbol, row in all_fresh.items() if symbol not in missing}
    result["symbols_returned"] = list(all_fresh)
    result["candles"] = {k: v.get("candles", []) for k, v in all_fresh.items()}
    result["candle_count"] = len(result["candles"])
    result["missing_symbols"] = [s for s in requested if s not in all_fresh]
    ready_symbols = [
        symbol
        for symbol, candles in result["candles"].items()
        if len(candles) >= settings["candle_min_bars"]
    ]
    result["candle_ready_symbols"] = ready_symbols
    result["candle_ready_count"] = len(ready_symbols)
    result["not_ready_symbols"] = [s for s in requested if s not in ready_symbols]
    result["symbol_errors"] = errors
    result["candle_diagnostics"] = diagnostics
    result["diagnostic_accepted_symbol_count"] = sum(
        1 for diagnostic in diagnostics.values() if int(diagnostic.get("accepted_candle_count") or 0) > 0
    )
    result["candle_request_summary"] = {
        "endpoint_path": "/v2/charts/intraday",
        "fromDate": from_date,
        "toDate": to_date,
        "interval": interval_value,
        "security_id_count": security_id_count,
    }
    if result.get("provider_status") in {"PROVIDER_COOLDOWN_ACTIVE", "DHAN_TOKEN_UNAUTHORIZED"}:
        pass
    elif result["candle_count"]:
        required_ready_symbols = max(
            1,
            min(
                len(requested),
                int(getattr(cfg, "min_core_candle_ready_symbols", 3) or 3),
            ),
        )
        threshold_met = result["candle_ready_count"] >= required_ready_symbols
        partial = bool(result["missing_symbols"] or result["not_ready_symbols"])
        result["provider_status"] = "OK" if threshold_met and not partial else "PARTIAL"
        if partial:
            result["provider_failure_reason"] = "DHAN_CANDLES_PARTIAL" if threshold_met else "DHAN_CANDLE_COVERAGE_BELOW_THRESHOLD"
            result["provider_error_summary"] = result["provider_failure_reason"]
        _clear_provider_auth_failure("AUTH_SUCCESS")
        _write_provider_state(last_successful_candle_at=_now().isoformat(), provider_block_reason=None)
    else:
        result["provider_status"] = "NO_DATA"
        transport_error = any(str(error).startswith("DHAN_CANDLE_PROVIDER_ERROR") for error in errors.values())
        result["provider_failure_reason"] = "DHAN_CANDLE_PROVIDER_ERROR" if transport_error else "DHAN_CANDLES_MISSING"
        result["provider_error_summary"] = result["provider_failure_reason"]
        _write_provider_state(provider_block_reason=result["provider_failure_reason"])
    return result


def _core_symbols(cfg):
    symbols = getattr(cfg, "data_warmup_core_symbols", None) or getattr(cfg, "symbols", []) or []
    return [str(s).upper() for s in symbols][: int(getattr(cfg, "data_warmup_max_symbols_startup", 6) or 6)]


def _market_snapshot_payload(
    symbols,
    ltp_snapshot,
    candle_snapshot,
    cfg,
    reason=None,
    *,
    persist_snapshot=True,
    mutate_provider_state: bool = True,
):
    settings = _settings()
    now = _now()
    ltp_prices = (ltp_snapshot or {}).get("prices") or {}
    if isinstance(candle_snapshot, dict) and isinstance(candle_snapshot.get("candles"), dict):
        candle_map = candle_snapshot["candles"]
    else:
        cached_candles = _fresh_cached_candles(symbols, settings)
        candle_map = {symbol: row.get("candles", []) for symbol, row in cached_candles.items()}
    requested = [str(s).upper() for s in symbols]
    missing_ltp = [s for s in requested if s not in ltp_prices]
    missing_candle = [s for s in requested if s not in candle_map or len(candle_map.get(s, [])) < settings["candle_min_bars"]]
    ready_candle_map = {
        symbol: rows
        for symbol, rows in candle_map.items()
        if isinstance(rows, list) and len(rows) >= settings["candle_min_bars"]
    }
    core = _core_symbols(cfg)
    core_ltp = [s for s in core if s in ltp_prices]
    core_candles = [s for s in core if s in ready_candle_map]
    cooldown = _cooldown_status_for_cfg(cfg, mutate_provider_state=mutate_provider_state)
    min_core = int(getattr(cfg, "min_core_eligible_symbols", 3) or 3)
    min_core_candles = int(getattr(cfg, "min_core_candle_ready_symbols", 3) or 3)
    full_mode = bool(getattr(cfg, "data_warmup_full_universe_enabled", False))
    threshold_source = {
        "ltp_count": len(ltp_prices),
        "min_core_eligible_symbols": min_core,
        "available_candle_count": len(ready_candle_map),
        "required_candle_count": min_core_candles,
        "minimum_required_for_strategy": min_core_candles,
        "total_symbols_loaded": len(requested),
        "missing_candle_count": len(missing_candle),
    }
    candle_ready = classify_candle_readiness(threshold_source)
    ltp_ready = ltp_thresholds(threshold_source)
    core_ready = bool(candle_ready["candle_strategy_ready"] and ltp_ready["ltp_strategy_ready"])
    strategy_ready_count = len(set(ltp_prices) & set(ready_candle_map))
    required_for_strategy = max(1, min(len(requested), min_core_candles))
    active_universe_ready = bool(strategy_ready_count >= required_for_strategy and len(ltp_prices) >= required_for_strategy)
    full_ready = not missing_ltp and not missing_candle and bool(requested)
    usable = bool(core_ready or active_universe_ready)
    if cooldown["cooldown_active"]:
        status_reason = "PROVIDER_COOLDOWN_ACTIVE"
    elif not ltp_prices:
        status_reason = "NO_USABLE_DATA"
    elif len(ltp_prices) >= min_core and not candle_ready["candle_strategy_ready"]:
        status_reason = "CORE_LTP_ONLY"
    elif usable and (missing_ltp or missing_candle):
        status_reason = "FULL_UNIVERSE_PARTIAL"
    elif usable:
        status_reason = "CORE_DATA_READY"
    elif missing_candle:
        status_reason = "CANDLES_MISSING"
    else:
        status_reason = reason or "NO_USABLE_DATA"
    provider_status = (ltp_snapshot or {}).get("provider_status") or (candle_snapshot or {}).get("provider_status") or "NO_DATA"
    if ltp_prices and str(provider_status).upper() in {"NO_DATA", "EMPTY_CACHE", "ENTITLEMENT_EMPTY"}:
        provider_status = "OK"
    payload = {
        "generated_at_ist": now.isoformat(),
        "source": "DHAN_UNIFIED_DATA_PROVIDER",
        "data_mode": "FULL" if full_mode else "CORE_FIRST",
        "core_symbols": core,
        "symbols_requested": requested,
        "symbols_returned": sorted(set(ltp_prices) | set(candle_map)),
        "ltp_count": len(ltp_prices),
        "candle_count": len(candle_map),
        "accepted_candle_symbol_count": len(candle_map),
        "required_candle_count": min_core_candles,
        "available_candle_count": len(ready_candle_map),
        "candle_ready_count": len(ready_candle_map),
        "candle_min_bars_per_symbol": settings["candle_min_bars"],
        "candle_coverage_ratio": round((len(candle_map) / len(requested)), 4) if requested else 0.0,
        "candle_ready_coverage_ratio": round((len(ready_candle_map) / len(requested)), 4) if requested else 0.0,
        "minimum_required_for_strategy": min_core_candles,
        "missing_ltp": missing_ltp,
        "missing_candle": missing_candle,
        "stale_ltp": [],
        "stale_candle": [],
        "core_ltp_ready_count": len(core_ltp),
        "core_candle_ready_count": len(core_candles),
        "eligible_symbols_count": strategy_ready_count if usable else (len(core_candles) if not full_mode else max(0, len(requested) - len(set(missing_ltp + missing_candle)))),
        "provider_status": provider_status,
        "provider_block_reason": (ltp_snapshot or {}).get("provider_failure_reason") or (candle_snapshot or {}).get("provider_failure_reason") or status_reason,
        "provider_error_summary": (candle_snapshot or {}).get("provider_error_summary") or (ltp_snapshot or {}).get("provider_error_summary"),
        "candle_request_summary": (candle_snapshot or {}).get("candle_request_summary"),
        "candle_diagnostics": (candle_snapshot or {}).get("candle_diagnostics"),
        "diagnostic_accepted_symbol_count": (candle_snapshot or {}).get("diagnostic_accepted_symbol_count"),
        "last_ltp_success_at": (ltp_snapshot or {}).get("last_provider_success_at") or _provider_state().get("last_successful_ltp_at"),
        "last_candle_success_at": _provider_state().get("last_successful_candle_at"),
        "cache_age_seconds": (ltp_snapshot or {}).get("cache_age_seconds"),
        **cooldown,
        "usable_for_strategy": usable,
        "data_ready_for_strategy": usable,
        "data_ready_for_paper_cycle": usable,
        "candle_readiness_status": candle_ready["status"],
        "candle_warnings": candle_ready["warnings"],
        "reason": status_reason,
    }
    if persist_snapshot:
        write_json(MARKET_SNAPSHOT_FILE, payload)
    return payload


def warmup_market_data(symbols, cfg, max_symbols=None, dry_run=False, force=False, mode="core_only"):
    requested = [str(s).upper() for s in symbols]
    cal = calendar_status(getattr(cfg, "dhan_exchange_segment", "NSE_EQ"))

    mode_name = str(mode).lower()
    active_refresh_cap = int(getattr(cfg, "market_open_active_refresh_max_symbols", 250) or 250)
    market_open_force_active = bool(
        force
        and cal.get("market_open")
        and 10 <= len(requested) <= active_refresh_cap
    )

    # Startup may warm only the core symbols, but market-open forced refresh must not
    # silently truncate an active universe to 6 symbols.
    if mode_name in {"active_universe", "active"}:
        requested = requested[:active_refresh_cap]
    elif mode_name in {"core_only", "core"} and not market_open_force_active:
        requested = requested[: int(max_symbols or getattr(cfg, "data_warmup_max_symbols_startup", 6) or 6)]
    if should_skip_provider(cal):
        return _market_snapshot_payload(requested, {}, {}, cfg, reason="MARKET_CLOSED") | {"status": "MARKET_CLOSED", "calendar_status": cal.get("calendar_status")}
    cooldown = _cooldown_status()
    if cooldown["cooldown_active"] and not dry_run:
        payload = _market_snapshot_payload(requested, {}, {}, cfg, reason="PROVIDER_COOLDOWN_ACTIVE")
        return {**payload, "status": "PROVIDER_COOLDOWN_ACTIVE"}
    existing = read_json(MARKET_SNAPSHOT_FILE, {}) or {}
    if not force and not dry_run and existing.get("usable_for_strategy") and not cooldown["cooldown_active"]:
        return {**existing, "status": "USING_FRESH_CACHE"}
    if dry_run:
        return _market_snapshot_payload(requested, {}, {}, cfg, reason="DRY_RUN") | {"status": "DRY_RUN"}
    _, warmup_mapping, warmup_missing = _build_symbol_mapping(requested)
    fetch_requested = [symbol for symbol in requested if symbol in warmup_mapping]
    if not fetch_requested:
        payload = _market_snapshot_payload(requested, {}, {}, cfg, reason="NO_MAPPED_SECURITY_IDS")
        payload.update({
            "status": "NO_DATA",
            "missing_security_id_symbols": warmup_missing,
            "missing_security_id_count": len(warmup_missing),
        })
        return payload

    ltp = get_dhan_ltp_snapshot(fetch_requested, cfg, force_refresh=force)
    if ltp.get("provider_status") in {"RATE_LIMITED", "STALE_CACHE", "PROVIDER_ERROR", "NO_DATA", "UNAUTHORIZED", "PARSER_ERROR"}:
        payload = _market_snapshot_payload(fetch_requested, ltp, {}, cfg, reason=ltp.get("provider_status"))
        payload.update({
            "status": ltp.get("provider_status"),
            "symbols_requested_original_count": len(requested),
            "symbols_fetch_attempted_count": len(fetch_requested),
            "missing_security_id_symbols": warmup_missing,
            "missing_security_id_count": len(warmup_missing),
        })
        return payload
    candles = get_dhan_intraday_candles(fetch_requested, cfg, interval=getattr(cfg, "candle_interval", "5minute"), force_refresh=force, dry_run=False)
    payload = _market_snapshot_payload(fetch_requested, ltp, candles, cfg)
    payload.update({
        "symbols_requested_original_count": len(requested),
        "symbols_fetch_attempted_count": len(fetch_requested),
        "missing_security_id_symbols": warmup_missing,
        "missing_security_id_count": len(warmup_missing),
    })
    payload["status"] = "CORE_DATA_READY" if payload["usable_for_strategy"] else payload["reason"]
    return payload


def data_status(cfg=None, *, persist_snapshot=True, mutate_provider_state: bool = True):
    if cfg is None:
        from app.config import load_config

        cfg = load_config()
    cached = read_json(MARKET_SNAPSHOT_FILE, {}) or {}
    settings = _settings()
    cache = _load_cache()
    symbols = cached.get("symbols_requested") or [str(s).upper() for s in getattr(cfg, "symbols", [])]
    ltp_prices = _cache_prices(cache, symbols, settings)
    candles = _fresh_cached_candles(symbols, settings, allow_stale=True)
    payload = _market_snapshot_payload(
        symbols,
        {
            "prices": ltp_prices,
            "provider_status": cached.get("provider_status"),
            "cache_age_seconds": _cache_age(cache),
        },
        {"candles": {k: v.get("candles", []) for k, v in candles.items()}},
        cfg,
        reason=cached.get("reason"),
        persist_snapshot=persist_snapshot,
        mutate_provider_state=mutate_provider_state,
    )
    return {**cached, **payload, "safe_next_action": "WAIT_FOR_COOLDOWN" if payload["cooldown_active"] else "RUN_CORE_WARMUP" if not payload["usable_for_strategy"] else "RUN_PAPER_CYCLE"}


def provider_readiness_state(cfg=None, symbols: list[str] | None = None, *, mutate_provider_state: bool = True) -> dict:
    if cfg is None:
        from app.config import load_config

        cfg = load_config()
    settings = _settings()
    try:
        trade_ready_candle_ttl = int(getattr(cfg, "trade_ready_candle_ttl_seconds", 0) or 0)
    except Exception:
        trade_ready_candle_ttl = 0
    if trade_ready_candle_ttl > 0:
        settings = {**settings, "candle_ttl_seconds": max(settings["candle_ttl_seconds"], trade_ready_candle_ttl)}
    cached = read_json(MARKET_SNAPSHOT_FILE, {}) or {}
    provider_state = _provider_state()
    cache = _load_cache()
    requested = symbols or cached.get("symbols_requested") or [str(s).upper() for s in getattr(cfg, "symbols", [])]
    requested = [str(s).upper() for s in requested if str(s or "").strip()]
    # Check Final30 lock health to weight readiness toward active universe
    try:
        from app.universe_discovery import final_30_lock_status
        f30 = final_30_lock_status()
        final30_locked = f30.get("final_30_lock_status") == "LOCKED" and f30.get("final_30_health") == "HEALTHY"
        final30_symbols = [str(s).upper() for s in f30.get("final_30_symbols", [])]
        # If Final30 is locked and symbols are provided, focus on active universe
        if final30_locked and final30_symbols:
            requested = [s for s in requested if s in final30_symbols] or requested
    except Exception:
        final30_locked = False
        final30_symbols = []
    ltp_state = _cache_state(cache, requested, settings)
    fresh_ltp_count = len(ltp_state.get("prices") or {})
    missing_ltp_count = max(0, len(requested) - fresh_ltp_count)
    stale_ltp_count = int(ltp_state.get("stale_count") or (len(requested) if ltp_state.get("stale") and not fresh_ltp_count else 0))
    candles = _fresh_cached_candles(requested, settings, allow_stale=True)
    fresh_candle_count = 0
    stale_candle_count = 0
    candle_present_count = 0
    now = _now()
    for symbol in requested:
        row = candles.get(symbol) if isinstance(candles, dict) else None
        ts = None
        candle_threshold_met = False
        if isinstance(row, dict):
            rows = row.get("candles") if isinstance(row.get("candles"), list) else []
            candle_threshold_met = len(rows) >= settings["candle_min_bars"]
            event_rows = [
                (candle, candle_evidence(candle, row, interval=row.get("interval"), source=row.get("source"), now=_now()))
                for candle in rows
                if isinstance(candle, dict)
            ]
            completed = [item for item in event_rows if item[1].completed_bar]
            if completed:
                _candle, evidence = max(completed, key=lambda item: item[1].event_time or datetime.min.replace(tzinfo=timezone.utc))
                ts = evidence.bar_end_time
        if row:
            candle_present_count += 1
        if candle_threshold_met and ts and 0 <= (now - ts).total_seconds() <= settings["candle_ttl_seconds"]:
            fresh_candle_count += 1
        elif candle_threshold_met:
            stale_candle_count += 1
    provider_status = str(cached.get("provider_status") or "NO_DATA").upper()
    provider_error = (
        cached.get("provider_block_reason")
        or cached.get("provider_failure_reason")
        or cached.get("reason")
        or provider_state.get("provider_block_reason")
    )
    auth_status, auth_summary = _classify_auth_config(cfg)
    cooldown = _cooldown_status_for_cfg(cfg, mutate_provider_state=mutate_provider_state)
    stale_auth_cleared = _auth_failure_cleared_by_success(provider_state)
    auth_failure_values = {
        "DHAN_TOKEN_UNAUTHORIZED",
        "DHAN_TOKEN_UNAUTHORIZED_WITH_IP_BLOCK_HINT",
        "UNAUTHORIZED",
        "AUTH_FAILED_OR_IP_BLOCKED",
        "AUTH_FAILED",
    }
    if stale_auth_cleared:
        if provider_status in auth_failure_values:
            provider_status = "OK" if fresh_ltp_count else "NO_DATA"
        if str(provider_error or "").upper() in auth_failure_values:
            provider_error = None
        if str(provider_state.get("provider_error_summary") or "").upper() in auth_failure_values:
            provider_state = {**provider_state, "provider_error_summary": None}
        if str(provider_state.get("provider_block_reason") or "").upper() in auth_failure_values:
            provider_state = {**provider_state, "provider_block_reason": None}
        if cooldown.get("cooldown_active") and str(provider_state.get("last_auth_failure_reason") or "").upper() in auth_failure_values:
            cooldown = {**cooldown, "cooldown_active": False, "cooldown_until": None, "cooldown_remaining_seconds": 0}
    if fresh_ltp_count and provider_status in {"NO_DATA", "EMPTY_CACHE", "ENTITLEMENT_EMPTY"}:
        provider_status = "OK"
    cache_age = _cache_age(cache)
    cache_stale = cache_age is None or cache_age > settings["cache_ttl_seconds"]
    required_ready_count = max(1, min(len(requested), int(getattr(cfg, "min_core_candle_ready_symbols", 3) or 3))) if requested else 1
    fresh_candles_ready = bool(fresh_candle_count >= required_ready_count and stale_candle_count == 0)
    stale_data_reason = None
    if stale_ltp_count and stale_candle_count:
        stale_data_reason = "PROVIDER_DATA_STALE"
    elif stale_candle_count:
        stale_data_reason = "PROVIDER_CANDLES_STALE"
    strategy_ready = bool(
        fresh_ltp_count >= required_ready_count
        and fresh_candles_ready
        and stale_ltp_count == 0
        and not cooldown.get("cooldown_active")
    )
    if auth_status:
        state = "PROVIDER_AUTH_FAILED"
        legacy_state = "PROVIDER_FAILED"
        provider_status = auth_status
        provider_error = auth_status
    elif provider_status in {"DHAN_TOKEN_UNAUTHORIZED", "DHAN_TOKEN_UNAUTHORIZED_WITH_IP_BLOCK_HINT", "UNAUTHORIZED"} or str(provider_error or "").upper() in {"DHAN_TOKEN_UNAUTHORIZED", "DHAN_TOKEN_UNAUTHORIZED_WITH_IP_BLOCK_HINT", "AUTH_FAILED_OR_IP_BLOCKED", "AUTH_FAILED"}:
        state = "PROVIDER_AUTH_FAILED"
        legacy_state = "PROVIDER_FAILED"
    elif cooldown.get("cooldown_active") or provider_status == "RATE_LIMITED":
        state = "PROVIDER_RATE_LIMITED"
        legacy_state = state
    elif provider_status in {"PROVIDER_ERROR", "PARSER_ERROR", "DHAN_TOKEN_UNAUTHORIZED", "NO_DATA", "ENTITLEMENT_EMPTY", "EMPTY_CACHE"}:
        state = "PROVIDER_FAILED" if provider_status in {"PROVIDER_ERROR", "PARSER_ERROR", "DHAN_TOKEN_UNAUTHORIZED"} else "PROVIDER_NOT_READY"
        legacy_state = state
    elif provider_status == "CACHE_FALLBACK":
        state = "PROVIDER_STALE_CACHE_ONLY"
        legacy_state = "PROVIDER_CACHE_ONLY"
    elif requested and fresh_ltp_count and fresh_candle_count and not stale_ltp_count and not stale_candle_count and not cooldown.get("cooldown_active") and str(cached.get("reason") or "").upper() in {"CORE_DATA_READY", "FULL_UNIVERSE_PARTIAL"}:
        core_min = max(1, min(len(requested), int(getattr(cfg, "min_core_candle_ready_symbols", 3) or 3)))
        state = "CORE_DATA_READY" if min(fresh_ltp_count, fresh_candle_count) >= core_min else "PROVIDER_PARTIAL_READY"
        legacy_state = "PROVIDER_FRESH_ENOUGH" if state == "CORE_DATA_READY" else "PROVIDER_PARTIAL_FRESH"
    elif stale_ltp_count or stale_candle_count:
        if stale_candle_count:
            state = stale_data_reason or "PROVIDER_CANDLES_STALE"
            legacy_state = "PROVIDER_NOT_READY"
        else:
            has_ltp_evidence = bool(fresh_ltp_count or stale_ltp_count)
            state = "PROVIDER_PARTIAL_READY" if has_ltp_evidence and candle_present_count and not cooldown.get("cooldown_active") else "PROVIDER_WARMING_UP" if fresh_ltp_count else "PROVIDER_NOT_READY"
            legacy_state = "PROVIDER_PARTIAL_FRESH" if has_ltp_evidence else state
    elif provider_status == "OK" and requested and fresh_ltp_count >= max(1, min(len(requested), int(len(requested) * 0.8))):
        if strategy_ready:
            state = "CORE_DATA_READY"
            legacy_state = "PROVIDER_FRESH_ENOUGH"
        elif fresh_candle_count:
            state = "PROVIDER_PARTIAL_READY"
            legacy_state = "PROVIDER_PARTIAL_FRESH"
        else:
            state = "PROVIDER_PARTIAL_READY"
            legacy_state = "PROVIDER_PARTIAL_FRESH"
    elif fresh_ltp_count:
        if strategy_ready:
            state = "CORE_DATA_READY"
            legacy_state = "PROVIDER_FRESH_ENOUGH"
        else:
            state = "PROVIDER_WARMING_UP"
            legacy_state = "PROVIDER_PARTIAL_FRESH"
    else:
        state = "PROVIDER_NOT_READY"
        legacy_state = state
    next_retry = cooldown.get("cooldown_until") or cached.get("next_allowed_request_time")
    error_summary = auth_summary if auth_status else provider_state.get("provider_error_summary") or ("AUTH_FAILED_OR_IP_BLOCKED" if state == "PROVIDER_AUTH_FAILED" else provider_error)
    if stale_data_reason and state in {"PROVIDER_CANDLES_STALE", "PROVIDER_DATA_STALE"}:
        error_summary = stale_data_reason
    if state in {"PROVIDER_WARMING_UP", "PROVIDER_NOT_READY"} and provider_error in {"CORE_DATA_READY", "FULL_UNIVERSE_PARTIAL"} and cache_stale:
        error_summary = "CACHE_STALE_PREVIOUS_CORE_DATA_READY"
    if (
        state in {"CORE_DATA_READY", "PROVIDER_READY", "PROVIDER_FRESH_ENOUGH"}
        and provider_status in {"CACHE_FALLBACK", "CACHE_ONLY", "STALE_CACHE"}
        and not cache_stale
        and not stale_ltp_count
        and not stale_candle_count
        and not cooldown.get("cooldown_active")
    ):
        provider_status = "OK"
        if provider_error in {"CORE_DATA_READY", "FULL_UNIVERSE_PARTIAL"}:
            provider_error = None
            error_summary = provider_state.get("provider_error_summary")
    return {
        "provider_readiness_state": state,
        "provider_legacy_readiness_state": legacy_state,
        "provider_status": provider_status,
        "fresh_ltp_count": fresh_ltp_count,
        "missing_ltp_count": missing_ltp_count,
        "stale_ltp_count": stale_ltp_count,
        "fresh_candle_count": fresh_candle_count,
        "candle_ready_count": fresh_candle_count,
        "stale_candle_count": stale_candle_count,
        "candle_present_count": candle_present_count,
        "candle_missing_count": max(0, len(requested) - candle_present_count),
        "provider_stale_reason": stale_data_reason,
        "candle_readiness_state": "PROVIDER_CANDLES_STALE" if stale_candle_count else "FRESH_CANDLES_READY" if fresh_candles_ready else "CANDLES_NOT_READY",
        "cooldown_active": bool(cooldown.get("cooldown_active")),
        "cooldown_until": cooldown.get("cooldown_until"),
        "next_retry_time": next_retry,
        "cache_age_seconds": cache_age,
        "last_live_success_at": cached.get("last_provider_success_at") or provider_state.get("last_successful_ltp_at"),
        "provider_error_summary": error_summary,
        "cache_stale": bool(cache_stale),
        "trading_ready": state in {"CORE_DATA_READY", "PROVIDER_READY", "PROVIDER_FRESH_ENOUGH"},
        "token_changed_since_last_failure": cooldown.get("token_changed_since_last_failure"),
        "cooldown_bypassed_due_to_token_change": cooldown.get("cooldown_bypassed_due_to_token_change"),
    }


def dhan_auth_diagnostic(cfg=None, *, reload_env: bool = False) -> dict:
    if cfg is None:
        from app.config import load_config

        cfg = load_config(reload_env=reload_env)
    auth = load_dhan_auth_config(reload_env=reload_env).sanitized()
    state = _provider_state()
    provider = provider_readiness_state(cfg)
    token_changed = _token_changed_since_last_auth_failure(cfg)
    auth_status, auth_summary = _classify_auth_config(cfg)
    auth_result = auth_summary or provider.get("provider_readiness_state")
    expiry = token_expiry_status(getattr(cfg, "dhan_access_token", None))
    return {
        **auth,
        "token_expiry_status": expiry.get("status"),
        "token_exp": expiry.get("exp"),
        "token_seconds_to_expiry": expiry.get("seconds_to_expiry"),
        "token_changed_since_last_failure": token_changed,
        "provider_cooldown_active": bool(provider.get("cooldown_active")),
        "cooldown_bypassed_due_to_token_change": bool(provider.get("cooldown_bypassed_due_to_token_change")),
        "auth_result": auth_result,
        "provider_status": auth_status or provider.get("provider_status") or state.get("provider_status"),
        "provider_error_summary": auth_summary or provider.get("provider_error_summary") or state.get("provider_error_summary"),
    }
