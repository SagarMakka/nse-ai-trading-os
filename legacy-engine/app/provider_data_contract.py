from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, time, timezone
from typing import Any
from zoneinfo import ZoneInfo
from app.candle_evidence import current_session_completed_candles
from app.symbol_ltp_freshness import evaluate_symbol_ltp_freshness

IST = ZoneInfo("Asia/Kolkata")

# ---------------------------------------------------------------------------
# Data source constants
# ---------------------------------------------------------------------------
LIVE_DHAN = "LIVE_DHAN"
DHAN_CACHE = "DHAN_CACHE"
INTERNAL_LTP_AGGREGATED_CANDLE = "INTERNAL_LTP_AGGREGATED_CANDLE"
FALLBACK_CACHE = "FALLBACK_CACHE"
UNAVAILABLE = "UNAVAILABLE"
UNKNOWN = "UNKNOWN"
FRESH_DHAN_SOURCE_ALIASES = {
    LIVE_DHAN,
    "DHAN_QUOTE",
    "DHAN_LTP",
    "DHAN_INTRADAY",
    "DHAN_UNIFIED_DATA_PROVIDER",
    "DHAN_MARKET_DATA",
}

# ---------------------------------------------------------------------------
# LTP status constants
# ---------------------------------------------------------------------------
LTP_READY = "LTP_READY"
LTP_STALE = "LTP_STALE"
LTP_MISSING = "LTP_MISSING"
LTP_PROVIDER_ERROR = "LTP_PROVIDER_ERROR"
LTP_CACHE_ONLY = "LTP_CACHE_ONLY"
LTP_UNKNOWN = "LTP_UNKNOWN"

# ---------------------------------------------------------------------------
# Candle status constants
# ---------------------------------------------------------------------------
CANDLES_READY = "CANDLES_READY"
CANDLES_STALE = "CANDLES_STALE"
CANDLES_MISSING = "CANDLES_MISSING"
CANDLES_PROVIDER_ERROR = "CANDLES_PROVIDER_ERROR"
CANDLES_CACHE_ONLY = "CANDLES_CACHE_ONLY"
CANDLES_LTP_DERIVED = "CANDLES_LTP_DERIVED"
CANDLES_UNSUPPORTED_FOR_VOLUME_STRATEGY = "CANDLES_UNSUPPORTED_FOR_VOLUME_STRATEGY"
CANDLES_UNKNOWN = "CANDLES_UNKNOWN"

# ---------------------------------------------------------------------------
# Provider blocker class constants
# ---------------------------------------------------------------------------
NONE = "NONE"
DHAN_AUTH_FAILED = "DHAN_AUTH_FAILED"
DHAN_RATE_LIMITED = "DHAN_RATE_LIMITED"
DHAN_LTP_STALE_OR_MISSING = "DHAN_LTP_STALE_OR_MISSING"
DHAN_LTP_OK_CANDLE_MISSING = "DHAN_LTP_OK_CANDLE_MISSING"
DHAN_CANDLE_STALE = "DHAN_CANDLE_STALE"
DHAN_CANDLE_ENDPOINT_ERROR = "DHAN_CANDLE_ENDPOINT_ERROR"
SECURITY_ID_MAPPING_ERROR = "SECURITY_ID_MAPPING_ERROR"
DHAN_SYMBOL_UNSUPPORTED = "DHAN_SYMBOL_UNSUPPORTED"
API_BUDGET_BLOCKED = "API_BUDGET_BLOCKED"
MARKET_CANDLE_WARMUP = "MARKET_CANDLE_WARMUP"
SYMBOL_ILLIQUID_NO_CANDLES = "SYMBOL_ILLIQUID_NO_CANDLES"
CACHE_WRITE_READ_MISMATCH = "CACHE_WRITE_READ_MISMATCH"
PROVIDER_GLOBAL_DOWN = "PROVIDER_GLOBAL_DOWN"
UNKNOWN_PROVIDER_BLOCKER = "UNKNOWN_PROVIDER_BLOCKER"
BENIGN_PROVIDER_ERROR_SUMMARIES = {
    "",
    "-",
    "NONE",
    "NULL",
    "OK",
    "CORE_DATA_READY",
    "FULL_UNIVERSE_PARTIAL",
    "PROVIDER_READY",
    "PROVIDER_FRESH_ENOUGH",
}

# ---------------------------------------------------------------------------
# Per-symbol provider data contract
# ---------------------------------------------------------------------------
@dataclass
class SymbolProviderContract:
    symbol: str = ""
    security_id: str | None = None
    security_id_present: bool = False
    source: str = UNKNOWN
    ltp: float | None = None
    ltp_timestamp: str | None = None
    ltp_age_seconds: int | None = None
    ltp_status: str = LTP_UNKNOWN
    candle_count: int = 0
    required_candle_count: int = 5
    candle_timestamp: str | None = None
    candle_age_seconds: int | None = None
    candle_status: str = CANDLES_UNKNOWN
    current_trading_date_match: bool = False
    volume_available: bool = False
    turnover_available: bool = False
    trade_data_ready: bool = False
    compatible_for_price_only_strategy: bool = False
    compatible_for_volume_strategy: bool = False
    blocker_class: str = NONE
    next_safe_action: str = "EVALUATE_SYMBOL"


# ---------------------------------------------------------------------------
# Provider summary contract
# ---------------------------------------------------------------------------
@dataclass
class ProviderSummaryContract:
    provider_status: str = "unknown"
    provider_readiness_state: str = "unknown"
    source_summary: str = UNKNOWN
    fresh_ltp_count: int = 0
    stale_ltp_count: int = 0
    missing_ltp_count: int = 0
    fresh_candle_count: int = 0
    stale_candle_count: int = 0
    missing_candle_count: int = 0
    cache_age_seconds: int | None = None
    cooldown_active: bool = False
    budget_blocked: bool = False
    trading_ready: bool = False
    paper_entry_data_ready: bool = False
    exact_blockers: list[str] = field(default_factory=list)
    next_safe_action: str = "EVALUATE_PROVIDER"


# ---------------------------------------------------------------------------
# Pure helper utilities
# ---------------------------------------------------------------------------
def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _today_ist() -> str:
    return _now_utc().astimezone(IST).date().isoformat()


def _as_int(value: Any, default: int = 0) -> int:
    try:
        if value in {None, ""}:
            return default
        return int(value)
    except Exception:
        return default


def _as_float(value: Any) -> float | None:
    try:
        if value in {None, ""}:
            return None
        return float(value)
    except Exception:
        return None


def is_hard_provider_error_summary(value: Any) -> bool:
    text = str(value or "").upper().strip()
    if text in BENIGN_PROVIDER_ERROR_SUMMARIES:
        return False
    return bool(text)


def _parse_ts(raw: Any) -> datetime | None:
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
    if text.isdigit():
        return _parse_ts(float(text))
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=IST)
        return parsed.astimezone(timezone.utc)
    except Exception:
        return None


def _age_seconds(ts: datetime | None) -> int | None:
    if ts is None:
        return None
    return max(0, int((_now_utc() - ts.astimezone(timezone.utc)).total_seconds()))


def _is_today(ts: datetime | None) -> bool:
    return bool(ts and ts.astimezone(IST).date().isoformat() == _today_ist())


def _symbol_key(symbol: Any) -> str:
    return str(symbol or "").upper().strip()


def resolve_security_id_map(
    symbols: list[str],
    *seed_maps: dict[str, Any] | None,
) -> dict[str, str]:
    normalized = []
    for symbol in symbols:
        key = _symbol_key(symbol)
        if key and key not in normalized:
            normalized.append(key)

    resolved: dict[str, str] = {}
    for seed in seed_maps:
        if not isinstance(seed, dict):
            continue
        for key, value in seed.items():
            symbol = _symbol_key(key)
            security_id = str(value or "").strip()
            if symbol and security_id:
                resolved[symbol] = security_id

    missing = [symbol for symbol in normalized if symbol not in resolved]
    if not missing:
        return resolved

    try:
        from app.instruments import find_security_ids

        mapping = find_security_ids(missing).get("mapping") or {}
    except Exception:
        mapping = {}

    if isinstance(mapping, dict):
        for key, value in mapping.items():
            symbol = _symbol_key(key)
            security_id = str(value or "").strip()
            if symbol and security_id:
                resolved[symbol] = security_id
    return resolved


def _complete_five_minute_candles_now() -> int:
    now = _now_utc().astimezone(IST)
    session_start = datetime.combine(now.date(), time(9, 15), tzinfo=IST)
    if now <= session_start:
        return 0
    return max(0, int((now - session_start).total_seconds() // 300))


# ---------------------------------------------------------------------------
# Data source classification
# ---------------------------------------------------------------------------
def classify_data_source(
    cache_timestamp: datetime | None = None,
    cache_age_seconds: int | None = None,
    cache_ttl_seconds: int = 180,
    is_fresh_dhan_response: bool = False,
    is_fallback: bool = False,
    is_ltp_derived: bool = False,
) -> str:
    if is_fresh_dhan_response:
        return LIVE_DHAN
    if is_ltp_derived:
        return INTERNAL_LTP_AGGREGATED_CANDLE
    if is_fallback:
        return FALLBACK_CACHE
    if cache_timestamp is not None:
        if cache_age_seconds is not None and cache_age_seconds <= cache_ttl_seconds:
            return DHAN_CACHE
        return FALLBACK_CACHE
    return UNAVAILABLE


# ---------------------------------------------------------------------------
# LTP status classification
# ---------------------------------------------------------------------------
def classify_ltp_status(
    ltp: float | None = None,
    ltp_timestamp: datetime | None = None,
    ltp_age_seconds: int | None = None,
    ltp_ttl_seconds: int = 180,
    provider_error: bool = False,
    cache_only: bool = False,
    source: str = UNKNOWN,
) -> str:
    if provider_error:
        return LTP_PROVIDER_ERROR
    if ltp is None and ltp_timestamp is None:
        return LTP_MISSING
    if ltp is None:
        return LTP_MISSING
    if ltp_age_seconds is None:
        if ltp_timestamp is None:
            return LTP_MISSING
        ltp_age_seconds = _age_seconds(ltp_timestamp)
        if ltp_age_seconds is None:
            return LTP_UNKNOWN
    if cache_only:
        if ltp_age_seconds <= ltp_ttl_seconds:
            return LTP_CACHE_ONLY
        return LTP_STALE
    if ltp_age_seconds <= ltp_ttl_seconds:
        return LTP_READY
    return LTP_STALE


# ---------------------------------------------------------------------------
# Candle status classification
# ---------------------------------------------------------------------------
def classify_candle_status(
    candle_count: int = 0,
    candle_timestamp: datetime | None = None,
    candle_age_seconds: int | None = None,
    required_candle_count: int = 5,
    candle_ttl_seconds: int = 1800,
    provider_error: bool = False,
    cache_only: bool = False,
    is_ltp_derived: bool = False,
    current_day_match: bool = False,
) -> str:
    if provider_error:
        return CANDLES_PROVIDER_ERROR
    if is_ltp_derived:
        if candle_count >= required_candle_count and current_day_match:
            return CANDLES_LTP_DERIVED
        return CANDLES_MISSING
    if cache_only:
        if candle_count <= 0:
            return CANDLES_MISSING
        if candle_count >= required_candle_count and current_day_match and candle_age_seconds is not None and candle_age_seconds <= candle_ttl_seconds:
            return CANDLES_CACHE_ONLY
        return CANDLES_STALE
    if candle_count <= 0:
        return CANDLES_MISSING
    if not current_day_match:
        return CANDLES_STALE
    if candle_count < required_candle_count:
        warmup = _complete_five_minute_candles_now()
        if warmup < required_candle_count:
            return MARKET_CANDLE_WARMUP
        return CANDLES_MISSING
    if candle_age_seconds is not None and candle_age_seconds > candle_ttl_seconds:
        return CANDLES_STALE
    return CANDLES_READY


# ---------------------------------------------------------------------------
# Provider blocker classification
# ---------------------------------------------------------------------------
def classify_provider_blocker(
    ltp_status: str = LTP_UNKNOWN,
    candle_status: str = CANDLES_UNKNOWN,
    security_id_present: bool = True,
    provider_error: bool = False,
    rate_limited: bool = False,
    auth_failed: bool = False,
    budget_blocked: bool = False,
    market_warmup: bool = False,
    is_ltp_derived: bool = False,
    is_cache_only: bool = False,
) -> str:
    if auth_failed:
        return DHAN_AUTH_FAILED
    if rate_limited:
        return DHAN_RATE_LIMITED
    if budget_blocked:
        return API_BUDGET_BLOCKED
    if provider_error and not ltp_status == LTP_READY:
        return PROVIDER_GLOBAL_DOWN
    if not security_id_present:
        return SECURITY_ID_MAPPING_ERROR
    if ltp_status == LTP_READY and candle_status == CANDLES_READY:
        return NONE
    if candle_status == CANDLES_READY and ltp_status in (LTP_STALE, LTP_MISSING, LTP_PROVIDER_ERROR, LTP_UNKNOWN):
        return DHAN_LTP_STALE_OR_MISSING
    if ltp_status == LTP_READY:
        if candle_status in (CANDLES_MISSING, CANDLES_PROVIDER_ERROR):
            return DHAN_LTP_OK_CANDLE_MISSING
        if candle_status == CANDLES_STALE:
            return DHAN_CANDLE_STALE
        if candle_status == DHAN_CANDLE_ENDPOINT_ERROR:
            return DHAN_CANDLE_ENDPOINT_ERROR
        if candle_status == MARKET_CANDLE_WARMUP:
            return MARKET_CANDLE_WARMUP
        if candle_status == SYMBOL_ILLIQUID_NO_CANDLES:
            return SYMBOL_ILLIQUID_NO_CANDLES
        if candle_status == CANDLES_LTP_DERIVED:
            return NONE
    if candle_status == CANDLES_LTP_DERIVED and ltp_status in (LTP_READY, LTP_CACHE_ONLY):
        return NONE
    if is_cache_only and candle_status in (CANDLES_CACHE_ONLY, CANDLES_STALE):
        return CACHE_WRITE_READ_MISMATCH
    return UNKNOWN_PROVIDER_BLOCKER


# ---------------------------------------------------------------------------
# Strategy compatibility
# ---------------------------------------------------------------------------
def is_trade_data_ready(contract: SymbolProviderContract) -> bool:
    return contract.trade_data_ready


def is_price_only_compatible(
    ltp_status: str,
    candle_status: str,
    ltp_present: bool = True,
    ltp_fresh: bool = True,
) -> bool:
    if not ltp_present or not ltp_fresh:
        return False
    if ltp_status in (LTP_READY, LTP_CACHE_ONLY) and candle_status in (
        CANDLES_READY, CANDLES_LTP_DERIVED, CANDLES_CACHE_ONLY, CANDLES_MISSING, MARKET_CANDLE_WARMUP,
    ):
        return True
    return False


def is_volume_strategy_compatible(
    candle_status: str,
    volume_available: bool = False,
    turnover_available: bool = False,
) -> bool:
    if not volume_available and not turnover_available:
        return False
    if candle_status in (CANDLES_READY, CANDLES_CACHE_ONLY):
        return True
    if candle_status == CANDLES_LTP_DERIVED:
        return False
    return False


def _has_numeric_field(rows: list[dict[str, Any]], keys: tuple[str, ...]) -> bool:
    for row in rows:
        for key in keys:
            if _as_float(row.get(key)) is not None:
                return True
    return False


# ---------------------------------------------------------------------------
# Build per-symbol contract from trade-data readiness dict
# ---------------------------------------------------------------------------
def build_symbol_provider_contract_from_trade_data(
    trade_data: dict[str, Any] | None,
    ltp_ttl_seconds: int = 180,
    candle_ttl_seconds: int = 1800,
) -> SymbolProviderContract:
    if not isinstance(trade_data, dict):
        trade_data = {}
    symbol = _symbol_key(trade_data.get("symbol", ""))
    ltp_val = _as_float(trade_data.get("ltp"))
    ltp_ts = _parse_ts(trade_data.get("ltp_timestamp"))
    ltp_age = trade_data.get("ltp_age_seconds")
    if ltp_age is None and ltp_ts is not None:
        ltp_age = _age_seconds(ltp_ts)
    candle_count = _as_int(trade_data.get("candle_count"))
    required = _as_int(trade_data.get("required_candle_count"), 5)
    candle_ts = _parse_ts(trade_data.get("candle_timestamp"))
    candle_age = trade_data.get("candle_age_seconds")
    if candle_age is None and candle_ts is not None:
        candle_age = _age_seconds(candle_ts)
    security_id = trade_data.get("security_id")
    security_id_present = bool(trade_data.get("security_id_present"))
    reason = trade_data.get("reason")
    ltp_fresh_flag = bool(trade_data.get("fresh_ltp"))
    candle_fresh_flag = bool(trade_data.get("fresh_candle"))
    provider_error = reason in ("PROVIDER_ERROR", "PROVIDER_FAILED", "DHAN_TOKEN_UNAUTHORIZED", "DHAN_RATE_LIMITED")

    is_cache_only = False
    is_fallback = False
    source = UNKNOWN
    ltp_source = trade_data.get("ltp_source", "")
    if "cache" in str(ltp_source).lower():
        source = DHAN_CACHE
        is_cache_only = True
    current_day_match = _is_today(candle_ts)

    ltp_status = classify_ltp_status(
        ltp=ltp_val, ltp_timestamp=ltp_ts, ltp_age_seconds=ltp_age,
        ltp_ttl_seconds=ltp_ttl_seconds, provider_error=provider_error,
        cache_only=is_cache_only, source=source,
    )
    candle_status = classify_candle_status(
        candle_count=candle_count, candle_timestamp=candle_ts,
        candle_age_seconds=candle_age, required_candle_count=required,
        candle_ttl_seconds=candle_ttl_seconds, provider_error=provider_error,
        cache_only=is_cache_only, current_day_match=current_day_match,
    )
    trade_ready = bool(reason is None and ltp_status == LTP_READY and candle_status == CANDLES_READY and security_id_present)

    blocker = classify_provider_blocker(
        ltp_status=ltp_status, candle_status=candle_status,
        security_id_present=security_id_present, provider_error=provider_error,
        is_cache_only=is_cache_only,
    )
    if blocker == NONE and not trade_ready:
        if reason == SECURITY_ID_MAPPING_ERROR:
            blocker = SECURITY_ID_MAPPING_ERROR
        elif reason == API_BUDGET_BLOCKED:
            blocker = API_BUDGET_BLOCKED
        elif reason == MARKET_CANDLE_WARMUP:
            blocker = MARKET_CANDLE_WARMUP
        elif reason == SYMBOL_ILLIQUID_NO_CANDLES:
            blocker = SYMBOL_ILLIQUID_NO_CANDLES
        elif reason:
            blocker = UNKNOWN_PROVIDER_BLOCKER

    volume_available = bool(
        trade_data.get("volume_available")
        or _as_float(trade_data.get("volume")) is not None
        or _as_float(trade_data.get("total_traded_quantity")) is not None
    )
    turnover_available = bool(
        trade_data.get("turnover_available")
        or _as_float(trade_data.get("turnover")) is not None
        or _as_float(trade_data.get("traded_value")) is not None
    )
    price_only = is_price_only_compatible(
        ltp_status,
        candle_status,
        ltp_present=ltp_val is not None,
        ltp_fresh=ltp_status in (LTP_READY, LTP_CACHE_ONLY),
    )
    volume_compat = is_volume_strategy_compatible(candle_status, volume_available, turnover_available)

    return SymbolProviderContract(
        symbol=symbol,
        security_id=str(security_id) if security_id else None,
        security_id_present=security_id_present,
        source=source,
        ltp=ltp_val,
        ltp_timestamp=trade_data.get("ltp_timestamp"),
        ltp_age_seconds=ltp_age,
        ltp_status=ltp_status,
        candle_count=candle_count,
        required_candle_count=required,
        candle_timestamp=trade_data.get("candle_timestamp"),
        candle_age_seconds=candle_age,
        candle_status=candle_status,
        current_trading_date_match=current_day_match,
        volume_available=volume_available,
        turnover_available=turnover_available,
        trade_data_ready=trade_ready,
        compatible_for_price_only_strategy=price_only,
        compatible_for_volume_strategy=volume_compat,
        blocker_class=blocker,
        next_safe_action="HYDRATE_OR_REPLACE_SYMBOL" if not trade_ready else "EVALUATE_SYMBOL",
    )


# ---------------------------------------------------------------------------
# Build per-symbol contract from provider snapshot / LTP cache dict
# ---------------------------------------------------------------------------
def build_symbol_provider_contract_from_cache(
    symbol: str,
    ltp_cache: dict[str, Any] | None = None,
    candle_cache: dict[str, dict[str, Any]] | None = None,
    security_map: dict[str, str] | None = None,
    ltp_ttl_seconds: int = 180,
    candle_ttl_seconds: int = 1800,
    required_candle_count: int = 5,
) -> SymbolProviderContract:
    symbol = _symbol_key(symbol)
    ltp_cache = ltp_cache or {}
    candle_cache = candle_cache or {}
    security_map = security_map or {}

    security_id = security_map.get(symbol)
    security_id_present = bool(security_id)

    ltp_evidence = evaluate_symbol_ltp_freshness(
        symbol,
        ltp_cache,
        ttl_seconds=ltp_ttl_seconds,
    )
    ltp_val = _as_float(ltp_evidence.get("price"))
    ltp_ts = _parse_ts(ltp_evidence.get("event_timestamp"))
    ltp_age = _age_seconds(ltp_ts)
    ltp_source = str(ltp_cache.get("source") or "").upper()
    is_fresh_dhan = ltp_source in FRESH_DHAN_SOURCE_ALIASES

    raw_candle = candle_cache.get(symbol) if isinstance(candle_cache.get(symbol), dict) else {}
    candle_source = str(raw_candle.get("source") or candle_cache.get("source") or "").upper()
    is_fresh_dhan_candle = candle_source in FRESH_DHAN_SOURCE_ALIASES
    candle_count = 0
    candle_ts: datetime | None = None
    candle_error: str | None = None
    if raw_candle:
        candle_evidence = current_session_completed_candles(raw_candle)
        candle_count = int(candle_evidence["count"])
        candle_ts = candle_evidence["latest_event_time"]
        current_day_candles = candle_evidence["candles"]
    else:
        current_day_candles = []
    candle_age = _age_seconds(candle_ts)

    source = classify_data_source(
        cache_timestamp=ltp_ts, cache_age_seconds=ltp_age,
        cache_ttl_seconds=ltp_ttl_seconds, is_fresh_dhan_response=is_fresh_dhan,
    )

    ltp_status = classify_ltp_status(
        ltp=ltp_val, ltp_timestamp=ltp_ts, ltp_age_seconds=ltp_age,
        ltp_ttl_seconds=ltp_ttl_seconds,
        cache_only=source in (DHAN_CACHE, FALLBACK_CACHE),
    )

    current_day_match = _is_today(candle_ts)
    is_cache = source in (DHAN_CACHE, FALLBACK_CACHE, UNAVAILABLE) and not is_fresh_dhan_candle

    candle_status = classify_candle_status(
        candle_count=candle_count, candle_timestamp=candle_ts,
        candle_age_seconds=candle_age, required_candle_count=required_candle_count,
        candle_ttl_seconds=candle_ttl_seconds,
        cache_only=is_cache, current_day_match=current_day_match,
    )

    blocker = classify_provider_blocker(
        ltp_status=ltp_status, candle_status=candle_status,
        security_id_present=security_id_present,
        is_cache_only=is_cache,
    )

    volume_available = _has_numeric_field(current_day_candles, ("volume", "total_traded_quantity", "quantity"))
    turnover_available = _has_numeric_field(current_day_candles, ("turnover", "traded_value", "value"))
    trade_ready = ltp_status == LTP_READY and candle_status == CANDLES_READY and security_id_present
    price_only = is_price_only_compatible(ltp_status, candle_status, ltp_present=ltp_val is not None, ltp_fresh=ltp_status in (LTP_READY, LTP_CACHE_ONLY))
    volume_compat = is_volume_strategy_compatible(candle_status, volume_available, turnover_available)

    return SymbolProviderContract(
        symbol=symbol,
        security_id=security_id,
        security_id_present=security_id_present,
        source=source,
        ltp=ltp_val,
        ltp_timestamp=ltp_ts.isoformat() if isinstance(ltp_ts, datetime) else "",
        ltp_age_seconds=ltp_age,
        ltp_status=ltp_status,
        candle_count=candle_count,
        required_candle_count=required_candle_count,
        candle_timestamp=candle_ts.isoformat() if isinstance(candle_ts, datetime) else None,
        candle_age_seconds=candle_age,
        candle_status=candle_status,
        current_trading_date_match=current_day_match,
        volume_available=volume_available,
        turnover_available=turnover_available,
        trade_data_ready=trade_ready,
        compatible_for_price_only_strategy=price_only,
        compatible_for_volume_strategy=volume_compat,
        blocker_class=blocker,
        next_safe_action="EVALUATE_SYMBOL" if trade_ready else "HYDRATE_OR_REPLACE_SYMBOL",
    )


def _value(obj: Any, name: str, default: Any = None) -> Any:
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


def build_symbol_provider_contract_from_router_readiness(
    readiness: Any,
    *,
    security_map: dict[str, str] | None = None,
    ltp_ttl_seconds: int = 180,
    candle_ttl_seconds: int = 1800,
    required_candle_count: int = 5,
) -> SymbolProviderContract:
    """Build the legacy provider contract from canonical router evidence."""
    security_map = security_map or {}
    symbol = _symbol_key(_value(readiness, "symbol", ""))
    quote = _value(readiness, "quote", {}) or {}
    candles = _value(readiness, "candles", {}) or {}

    quote_ts = _parse_ts(_value(quote, "timestamp"))
    quote_age = _value(quote, "age_seconds")
    if quote_age is None:
        quote_age = _age_seconds(quote_ts)
    ltp_val = _as_float(_value(quote, "ltp"))
    quote_fresh = bool(_value(readiness, "ltp_fresh") or _value(quote, "fresh"))
    ltp_status = classify_ltp_status(
        ltp=ltp_val,
        ltp_timestamp=quote_ts,
        ltp_age_seconds=quote_age,
        ltp_ttl_seconds=ltp_ttl_seconds,
        provider_error=False,
        cache_only=False,
        source=str(_value(quote, "source", UNKNOWN)),
    )
    if quote_fresh and ltp_val is not None:
        ltp_status = LTP_READY

    candle_ts = _parse_ts(_value(candles, "latest_timestamp") or _value(candles, "timestamp"))
    candle_age = _value(candles, "age_seconds")
    if candle_age is None:
        candle_age = _age_seconds(candle_ts)
    candle_rows = _value(candles, "candles", []) or []
    candle_count = len(candle_rows) if isinstance(candle_rows, list) else _as_int(_value(candles, "candle_count"))
    current_day_match = _is_today(candle_ts)
    candles_fresh = bool(_value(readiness, "candles_fresh") or _value(candles, "fresh"))
    candle_status = classify_candle_status(
        candle_count=candle_count,
        candle_timestamp=candle_ts,
        candle_age_seconds=candle_age,
        required_candle_count=required_candle_count,
        candle_ttl_seconds=candle_ttl_seconds,
        provider_error=False,
        cache_only=False,
        current_day_match=current_day_match,
    )
    if candles_fresh:
        candle_status = CANDLES_READY

    security_id = str(_value(quote, "security_id") or security_map.get(symbol) or "").strip() or None
    security_id_present = bool(security_id)
    source = str(
        _value(readiness, "selected_ltp_source")
        or _value(quote, "source")
        or _value(readiness, "selected_candle_source")
        or _value(candles, "source")
        or UNKNOWN
    )
    trade_ready = bool(
        _value(readiness, "usable_for_entry")
        and ltp_status == LTP_READY
        and candle_status == CANDLES_READY
        and security_id_present
        and not bool(_value(readiness, "provider_disagreement"))
    )
    blocker = classify_provider_blocker(
        ltp_status=ltp_status,
        candle_status=candle_status,
        security_id_present=security_id_present,
    )
    if bool(_value(readiness, "provider_disagreement")):
        blocker = UNKNOWN_PROVIDER_BLOCKER
    elif blocker == NONE and not trade_ready:
        raw_blocker = str(_value(readiness, "blocker") or "")
        blocker = raw_blocker or UNKNOWN_PROVIDER_BLOCKER

    volume_available = _has_numeric_field(candle_rows if isinstance(candle_rows, list) else [], ("volume", "total_traded_quantity", "quantity"))
    turnover_available = _has_numeric_field(candle_rows if isinstance(candle_rows, list) else [], ("turnover", "traded_value", "value"))
    price_only = is_price_only_compatible(ltp_status, candle_status, ltp_present=ltp_val is not None, ltp_fresh=ltp_status == LTP_READY)
    volume_compat = is_volume_strategy_compatible(candle_status, volume_available, turnover_available)

    return SymbolProviderContract(
        symbol=symbol,
        security_id=security_id,
        security_id_present=security_id_present,
        source=source,
        ltp=ltp_val,
        ltp_timestamp=quote_ts.isoformat() if isinstance(quote_ts, datetime) else None,
        ltp_age_seconds=quote_age,
        ltp_status=ltp_status,
        candle_count=candle_count,
        required_candle_count=required_candle_count,
        candle_timestamp=candle_ts.isoformat() if isinstance(candle_ts, datetime) else None,
        candle_age_seconds=candle_age,
        candle_status=candle_status,
        current_trading_date_match=current_day_match,
        volume_available=volume_available,
        turnover_available=turnover_available,
        trade_data_ready=trade_ready,
        compatible_for_price_only_strategy=price_only,
        compatible_for_volume_strategy=volume_compat,
        blocker_class=blocker,
        next_safe_action="EVALUATE_SYMBOL" if trade_ready else "HYDRATE_OR_REPLACE_SYMBOL",
    )


# ---------------------------------------------------------------------------
# Build provider summary contract from symbol contracts
# ---------------------------------------------------------------------------
def build_provider_summary_contract(
    symbol_contracts: list[SymbolProviderContract],
    provider_snapshot: dict[str, Any] | None = None,
    ltp_ttl_seconds: int = 180,
    candle_ttl_seconds: int = 1800,
    required_candle_count: int = 5,
) -> ProviderSummaryContract:
    provider_snapshot = provider_snapshot or {}

    fresh_ltp = sum(1 for c in symbol_contracts if c.ltp_status == LTP_READY)
    stale_ltp = sum(1 for c in symbol_contracts if c.ltp_status == LTP_STALE)
    missing_ltp = sum(1 for c in symbol_contracts if c.ltp_status == LTP_MISSING)
    fresh_candle = sum(1 for c in symbol_contracts if c.candle_status == CANDLES_READY)
    stale_candle = sum(1 for c in symbol_contracts if c.candle_status == CANDLES_STALE)
    missing_candle = sum(1 for c in symbol_contracts if c.candle_status in (CANDLES_MISSING, CANDLES_PROVIDER_ERROR))

    trading_ready_count = sum(1 for c in symbol_contracts if c.ltp_status == LTP_READY and c.candle_status == CANDLES_READY and c.security_id_present)
    total_symbols = len(symbol_contracts) if symbol_contracts else 1
    pct_ready = (trading_ready_count / total_symbols * 100) if total_symbols else 0
    trading_ready = pct_ready >= 80.0 if symbol_contracts else False

    paper_entry_data_ready = trading_ready_count >= max(1, _as_int(provider_snapshot.get("final30_count"), 20))

    sources = {c.source for c in symbol_contracts if c.source not in (UNKNOWN, UNAVAILABLE)}
    source_summary = ", ".join(sorted(sources)) if sources else UNAVAILABLE

    cooldown_active = bool(provider_snapshot.get("cooldown_active"))
    budget_blocked = bool(provider_snapshot.get("budget_blocked") or provider_snapshot.get("api_budget_blocked"))

    exact_blockers_raw: set[str] = set()
    for c in symbol_contracts:
        if c.blocker_class not in (NONE, ""):
            exact_blockers_raw.add(c.blocker_class)
    block_order = [
        PROVIDER_GLOBAL_DOWN, DHAN_AUTH_FAILED, DHAN_RATE_LIMITED, SECURITY_ID_MAPPING_ERROR,
        API_BUDGET_BLOCKED, DHAN_LTP_STALE_OR_MISSING, DHAN_LTP_OK_CANDLE_MISSING, DHAN_CANDLE_STALE,
        CACHE_WRITE_READ_MISMATCH, MARKET_CANDLE_WARMUP, SYMBOL_ILLIQUID_NO_CANDLES,
        DHAN_CANDLE_ENDPOINT_ERROR, UNKNOWN_PROVIDER_BLOCKER,
    ]
    exact_blockers = [b for b in block_order if b in exact_blockers_raw]

    provider_status = str(provider_snapshot.get("provider_status") or "unknown")
    provider_readiness_state = str(provider_snapshot.get("provider_readiness_state") or "unknown")
    provider_error_present = is_hard_provider_error_summary(provider_snapshot.get("provider_error_summary"))
    if provider_error_present:
        provider_status = "PROVIDER_ERROR"

    cache_age = provider_snapshot.get("cache_age_seconds")
    all_symbols_trade_ready = bool(symbol_contracts) and trading_ready_count == len(symbol_contracts)
    all_sources_fresh_dhan = bool(symbol_contracts) and all(
        c.source in FRESH_DHAN_SOURCE_ALIASES and c.ltp_status == LTP_READY and c.candle_status == CANDLES_READY
        for c in symbol_contracts
    )
    stale_overlay = provider_status.upper() in {
        "UNKNOWN",
        "STALE_CACHE",
        "CACHE_FALLBACK",
        "CACHE_ONLY",
        "PROVIDER_STALE_CACHE_ONLY",
        "PROVIDER_CACHE_ONLY",
    }
    if (
        stale_overlay
        and all_symbols_trade_ready
        and all_sources_fresh_dhan
        and not provider_error_present
        and not cooldown_active
        and not budget_blocked
        and not exact_blockers
    ):
        provider_status = "OK"
        provider_readiness_state = "CORE_DATA_READY"

    next_action = "EVALUATE_PROVIDER"
    if exact_blockers:
        top = exact_blockers[0]
        if top in (PROVIDER_GLOBAL_DOWN, DHAN_AUTH_FAILED, DHAN_RATE_LIMITED):
            next_action = "WAIT_FOR_PROVIDER_RECOVERY"
        elif top == SECURITY_ID_MAPPING_ERROR:
            next_action = "RUN_SECURITY_ID_MAPPING"
        elif top == API_BUDGET_BLOCKED:
            next_action = "WAIT_FOR_API_BUDGET"
        elif top in (DHAN_LTP_STALE_OR_MISSING, DHAN_LTP_OK_CANDLE_MISSING, DHAN_CANDLE_STALE, MARKET_CANDLE_WARMUP, SYMBOL_ILLIQUID_NO_CANDLES):
            next_action = "RUN_FINAL30_HYDRATION_OR_REPLACEMENT"
        elif top == CACHE_WRITE_READ_MISMATCH:
            next_action = "CLEAR_CACHE_AND_REFRESH"
    elif trading_ready:
        next_action = "PROVIDER_READY_FOR_TRADING"

    return ProviderSummaryContract(
        provider_status=provider_status,
        provider_readiness_state=provider_readiness_state,
        source_summary=source_summary,
        fresh_ltp_count=fresh_ltp,
        stale_ltp_count=stale_ltp,
        missing_ltp_count=missing_ltp,
        fresh_candle_count=fresh_candle,
        stale_candle_count=stale_candle,
        missing_candle_count=missing_candle,
        cache_age_seconds=cache_age,
        cooldown_active=cooldown_active,
        budget_blocked=budget_blocked,
        trading_ready=trading_ready,
        paper_entry_data_ready=paper_entry_data_ready,
        exact_blockers=exact_blockers,
        next_safe_action=next_action,
    )


# ---------------------------------------------------------------------------
# Serialization helpers
# ---------------------------------------------------------------------------
def symbol_contract_to_dict(contract: SymbolProviderContract) -> dict[str, Any]:
    return {
        "symbol": contract.symbol,
        "security_id": contract.security_id,
        "security_id_present": contract.security_id_present,
        "source": contract.source,
        "ltp": contract.ltp,
        "ltp_timestamp": contract.ltp_timestamp,
        "ltp_age_seconds": contract.ltp_age_seconds,
        "ltp_status": contract.ltp_status,
        "candle_count": contract.candle_count,
        "required_candle_count": contract.required_candle_count,
        "candle_timestamp": contract.candle_timestamp,
        "candle_age_seconds": contract.candle_age_seconds,
        "candle_status": contract.candle_status,
        "current_trading_date_match": contract.current_trading_date_match,
        "volume_available": contract.volume_available,
        "turnover_available": contract.turnover_available,
        "trade_data_ready": contract.trade_data_ready,
        "compatible_for_price_only_strategy": contract.compatible_for_price_only_strategy,
        "compatible_for_volume_strategy": contract.compatible_for_volume_strategy,
        "blocker_class": contract.blocker_class,
        "next_safe_action": contract.next_safe_action,
    }


def summary_contract_to_dict(contract: ProviderSummaryContract) -> dict[str, Any]:
    return {
        "provider_status": contract.provider_status,
        "provider_readiness_state": contract.provider_readiness_state,
        "source_summary": contract.source_summary,
        "fresh_ltp_count": contract.fresh_ltp_count,
        "stale_ltp_count": contract.stale_ltp_count,
        "missing_ltp_count": contract.missing_ltp_count,
        "fresh_candle_count": contract.fresh_candle_count,
        "stale_candle_count": contract.stale_candle_count,
        "missing_candle_count": contract.missing_candle_count,
        "cache_age_seconds": contract.cache_age_seconds,
        "cooldown_active": contract.cooldown_active,
        "budget_blocked": contract.budget_blocked,
        "trading_ready": contract.trading_ready,
        "paper_entry_data_ready": contract.paper_entry_data_ready,
        "exact_blockers": contract.exact_blockers,
        "next_safe_action": contract.next_safe_action,
    }
