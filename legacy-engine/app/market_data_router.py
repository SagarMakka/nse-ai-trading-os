from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import datetime, timezone
from time import monotonic
from typing import Any
from zoneinfo import ZoneInfo

from app import storage
from app.candidate_normalizer import candidate_symbol, normalize_candidates
from app.candle_evidence import candle_evidence
from app.symbol_ltp_freshness import event_time_source_allowed, resolve_symbol_ltp_event_evidence

IST = ZoneInfo("Asia/Kolkata")

PRIMARY = "PRIMARY"
BACKUP = "BACKUP"
CACHE = "CACHE"
DERIVED = "DERIVED"

ROUTER_READY = "ROUTER_READY"
ROUTER_PARTIAL = "ROUTER_PARTIAL"
ROUTER_DISAGREEMENT = "PROVIDER_DISAGREEMENT_BLOCKING"
TRUE_EXTERNAL_PROVIDER_BLOCKER = "TRUE_EXTERNAL_PROVIDER_BLOCKER"
NO_SYMBOLS = "NO_SYMBOLS"

PRICE_DISAGREEMENT_BLOCK_ENTRY = "PRICE_DISAGREEMENT_BLOCK_ENTRY"
CONSENSUS_OK = "CONSENSUS_OK"
NO_FRESH_LTP = "NO_FRESH_LTP"
NO_FRESH_CANDLES = "NO_FRESH_CANDLES"

_PROVIDER_WIDE_FAILURE_STATUSES = frozenset(
    {
        "AUTH_REQUIRED",
        "RATE_LIMITED",
        "PROVIDER_ERROR",
        "PROVIDER_FAILED",
        "PROVIDER_DOWN",
        "ZERODHA_AUTH_REQUIRED",
        "ZERODHA_RATE_LIMITED",
        "ZERODHA_PROVIDER_ERROR",
        "DHAN_TOKEN_UNAUTHORIZED",
        "DHAN_TOKEN_UNAUTHORIZED_WITH_IP_BLOCK_HINT",
        "DHAN_RATE_LIMITED",
        "DHAN_RATE_LIMITED_805",
        "DHAN_PROVIDER_REJECTED_REQUEST",
        "PROVIDER_COOLDOWN_ACTIVE",
        "PARSER_ERROR",
        "NO_DATA",
        "ENTITLEMENT_EMPTY",
    }
)


def _provider_wide_failure_status(provider: "MarketDataProvider") -> str | None:
    status = str(getattr(provider.source, "health_status", "") or "").upper().strip()
    return status if status in _PROVIDER_WIDE_FAILURE_STATUSES else None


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


def _parse_ts(raw: Any) -> datetime | None:
    if raw in {None, ""}:
        return None
    if isinstance(raw, datetime):
        return raw.astimezone(timezone.utc) if raw.tzinfo else raw.replace(tzinfo=IST).astimezone(timezone.utc)
    if isinstance(raw, (int, float)):
        try:
            value = float(raw)
            if value > 10_000_000_000:
                value /= 1000.0
            return datetime.fromtimestamp(value, tz=timezone.utc)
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


def _symbol_key(value: Any) -> str:
    symbol = candidate_symbol(value) if isinstance(value, dict) else None
    return str(symbol or value or "").upper().strip()


def _dedupe_symbols(symbols: list[Any], *, max_symbols: int = 50) -> list[str]:
    out: list[str] = []
    for row in normalize_candidates(symbols):
        symbol = _symbol_key(candidate_symbol(row) or row)
        if symbol and symbol not in out:
            out.append(symbol)
        if len(out) >= max_symbols:
            break
    return out


def _iso(ts: datetime | None) -> str | None:
    return ts.isoformat() if isinstance(ts, datetime) else None


@dataclass
class ProviderHealth:
    name: str
    kind: str = "UNKNOWN"
    status: str = "UNKNOWN"
    last_success_at: str | None = None
    last_error: str | None = None
    enabled: bool = True


@dataclass
class MarketDataSource:
    name: str
    kind: str
    priority: int
    enabled: bool = True
    supports_ltp: bool = True
    supports_candles: bool = True
    supports_streaming: bool = False
    last_success_at: str | None = None
    last_error: str | None = None
    health_status: str = "UNKNOWN"


@dataclass
class MarketQuote:
    symbol: str
    ltp: float | None = None
    timestamp: datetime | None = None
    event_timestamp: datetime | None = None
    received_timestamp: datetime | None = None
    fetched_timestamp: datetime | None = None
    evidence_type: str = "LTP"
    event_timestamp_source: str = "MISSING_EVENT_TIME_SOURCE"
    event_timestamp_ambiguous: bool = False
    source: str = "UNKNOWN"
    source_priority: int = 999
    age_seconds: int | None = None
    fresh: bool = False
    stale_reason: str | None = None
    security_id: str | None = None
    raw_provider_status: str | None = None
    usable_for_entry: bool = False
    usable_for_exit_monitor: bool = False
    confidence: float = 0.0
    warnings: list[str] = field(default_factory=list)


@dataclass
class ExitQuote:
    symbol: str
    price: float | None
    source: str | None
    event_timestamp: datetime | None
    received_timestamp: datetime | None
    age: int | None
    freshness: bool
    disagreement_status: str = CONSENSUS_OK
    use_allowed_for_normal_exit: bool = False
    reason: str = ""
    evidence_type: str = "LTP"
    fetched_timestamp: datetime | None = None
    trading_date: str | None = None
    provider_health_state: str | None = None
    router_selection_reason: str = ""
    use_allowed_for_emergency_exit: bool = False
    rejection_reason: str | None = None
    evidence_id: str | None = None
    selected_provider_role: str | None = None
    event_timestamp_source: str = "MISSING_EVENT_TIME_SOURCE"
    event_timestamp_ambiguous: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "symbol": self.symbol,
            "price": self.price,
            "source": self.source,
            "provider": self.source,
            "evidence_type": self.evidence_type,
            "event_timestamp": _iso(self.event_timestamp),
            "received_timestamp": _iso(self.received_timestamp),
            "fetched_timestamp": _iso(self.fetched_timestamp),
            "age": self.age,
            "trading_date": self.trading_date,
            "freshness": self.freshness,
            "provider_health_state": self.provider_health_state,
            "router_selection_reason": self.router_selection_reason or self.reason,
            "disagreement_status": self.disagreement_status,
            "use_allowed_for_normal_exit": self.use_allowed_for_normal_exit,
            "use_allowed_for_emergency_exit": self.use_allowed_for_emergency_exit,
            "rejection_reason": self.rejection_reason,
            "reason": self.reason,
            "evidence_id": self.evidence_id,
            "quote_generation": self.evidence_id,
            "selected_provider_role": self.selected_provider_role,
            "event_timestamp_source": self.event_timestamp_source,
            "event_timestamp_ambiguous": self.event_timestamp_ambiguous,
        }


@dataclass
class MarketCandleSet:
    symbol: str
    candles: list[dict[str, Any]] = field(default_factory=list)
    latest_timestamp: datetime | None = None
    source: str = "UNKNOWN"
    age_seconds: int | None = None
    fresh: bool = False
    stale_reason: str | None = None
    required_count: int = 5
    usable_for_entry: bool = False
    warnings: list[str] = field(default_factory=list)


@dataclass
class SymbolMarketReadiness:
    symbol: str
    quote: MarketQuote | None = None
    exit_quote: ExitQuote | None = None
    candles: MarketCandleSet | None = None
    ltp_fresh: bool = False
    candles_fresh: bool = False
    usable_for_entry: bool = False
    usable_for_exit_monitor: bool = False
    blocker: str | None = None
    warnings: list[str] = field(default_factory=list)
    selected_ltp_source: str | None = None
    selected_candle_source: str | None = None
    provider_disagreement: bool = False
    consensus_status: str = CONSENSUS_OK

    @property
    def candle_fresh(self) -> bool:
        return self.candles_fresh


@dataclass
class MarketDataRouterReport:
    trading_date: str
    generated_at: str
    symbols_requested: list[str]
    ready_for_entry_count: int
    ready_for_exit_monitor_count: int
    stale_ltp_count: int
    missing_ltp_count: int
    fresh_ltp_count: int
    fresh_candle_count: int
    stale_candle_count: int
    missing_candle_count: int
    provider_health: list[dict[str, Any]]
    external_blockers: list[str]
    warnings: list[str]
    no_full_scan: bool
    data_router_status: str
    next_action: str
    symbols: list[SymbolMarketReadiness] = field(default_factory=list)
    provider_disagreement_count: int = 0
    selected_ltp_sources: dict[str, str] = field(default_factory=dict)
    selected_candle_sources: dict[str, str] = field(default_factory=dict)
    provider_reliability_scorecard: dict[str, Any] = field(default_factory=dict)
    provider_intelligence_summary: dict[str, Any] = field(default_factory=dict)


class MarketDataProvider:
    name = "provider"
    source = MarketDataSource(name="provider", kind=PRIMARY, priority=100)

    def get_ltp(self, symbols: list[str]) -> dict[str, Any]:
        raise NotImplementedError

    def get_candles(self, symbols: list[str], interval: str | None = None, lookback: int | None = None) -> dict[str, Any]:
        raise NotImplementedError

    def health(self) -> ProviderHealth:
        return ProviderHealth(
            name=self.source.name,
            kind=self.source.kind,
            status=self.source.health_status,
            last_success_at=self.source.last_success_at,
            last_error=self.source.last_error,
            enabled=self.source.enabled,
        )


class CacheMarketDataProvider(MarketDataProvider):
    name = "dhan_cache"

    def __init__(self, *, enabled: bool = True, priority: int = 80) -> None:
        self.source = MarketDataSource(
            name=self.name,
            kind=CACHE,
            priority=priority,
            enabled=enabled,
            supports_ltp=True,
            supports_candles=True,
            supports_streaming=False,
            health_status="CACHE_READ_ONLY" if enabled else "DISABLED",
        )

    def get_ltp(self, symbols: list[str]) -> dict[str, Any]:
        wanted = {_symbol_key(s) for s in symbols if _symbol_key(s)}
        out: dict[str, dict[str, Any]] = {}
        cache = storage.read_json("dhan_ltp_cache.json", {}) or {}
        if isinstance(cache, dict):
            prices = cache.get("prices") if isinstance(cache.get("prices"), dict) else {}
            for symbol in wanted:
                price = _as_float(prices.get(symbol))
                if price is None:
                    continue
                evidence = resolve_symbol_ltp_event_evidence(symbol, cache)
                symbol_ts = _parse_ts(evidence.get("event_timestamp"))
                received_ts = _parse_ts(evidence.get("received_timestamp"))
                out[symbol] = {
                    "symbol": symbol,
                    "ltp": price,
                    "event_timestamp": symbol_ts,
                    "received_timestamp": received_ts,
                    "fetched_timestamp": _parse_ts(cache.get("timestamp")),
                    "timestamp": symbol_ts,
                    "global_timestamp": _parse_ts(cache.get("timestamp")),
                    "event_timestamp_source": evidence.get("event_timestamp_source"),
                    "event_timestamp_ambiguous": bool(evidence.get("event_timestamp_ambiguous") or symbol_ts is None),
                    "source": self.source.name,
                    "raw_provider_status": cache.get("provider_status") or cache.get("status") or "CACHE",
                    "security_id": None,
                    "stale_reason": None if symbol_ts and not evidence.get("event_timestamp_ambiguous") else "SYMBOL_LTP_EVENT_TIMESTAMP_AMBIGUOUS",
                }
        snapshots = storage.read_json("market_snapshots.json", []) or []
        if isinstance(snapshots, list):
            for snap in snapshots[-200:]:
                if not isinstance(snap, dict):
                    continue
                prices = snap.get("prices") if isinstance(snap.get("prices"), dict) else {}
                for symbol in wanted:
                    price = _as_float(prices.get(symbol))
                    if price is None:
                        continue
                    evidence = resolve_symbol_ltp_event_evidence(symbol, snap)
                    ts = _parse_ts(evidence.get("event_timestamp"))
                    received_ts = _parse_ts(evidence.get("received_timestamp"))
                    current_ts = out.get(symbol, {}).get("timestamp")
                    if current_ts is None or (ts is not None and ts > current_ts):
                        out[symbol] = {
                            "symbol": symbol,
                            "ltp": price,
                            "event_timestamp": ts,
                            "received_timestamp": received_ts,
                            "fetched_timestamp": _parse_ts(snap.get("timestamp")),
                            "timestamp": ts,
                            "global_timestamp": _parse_ts(snap.get("timestamp")),
                            "event_timestamp_source": evidence.get("event_timestamp_source"),
                            "event_timestamp_ambiguous": bool(evidence.get("event_timestamp_ambiguous") or ts is None),
                            "source": self.source.name,
                            "raw_provider_status": snap.get("provider_status") or snap.get("status") or "MARKET_SNAPSHOT_CACHE",
                            "security_id": None,
                            "stale_reason": None if ts and not evidence.get("event_timestamp_ambiguous") else "SYMBOL_LTP_EVENT_TIMESTAMP_AMBIGUOUS",
                        }
        return out

    def get_candles(self, symbols: list[str], interval: str | None = None, lookback: int | None = None) -> dict[str, Any]:
        _ = lookback
        from app.strategy_candle_data import load_strategy_candle_cache

        # Readiness historically consumed the Dhan 1-minute cache when the
        # caller did not request a specific interval. Strategy callers pass
        # their explicit (normally 5-minute) interval.
        source_map = load_strategy_candle_cache(symbols, interval=interval or "1minute")
        out: dict[str, Any] = {}
        for symbol in symbols:
            normalized = str(candidate_symbol(symbol) or _symbol_key(symbol)).upper().strip()
            row = source_map.get(normalized)
            if row is not None:
                out[normalized] = row
        return out


class ActivePositionTickMarketDataProvider(MarketDataProvider):
    """Exit-only adapter for the generation-owned open-position tick cache."""

    name = "active_position_tick"
    exit_only = True

    def __init__(self, *, priority: int = 1) -> None:
        self.source = MarketDataSource(
            name=self.name,
            kind=PRIMARY,
            priority=priority,
            enabled=True,
            supports_ltp=True,
            supports_candles=False,
            supports_streaming=True,
            health_status="ACTIVE_POSITION_TICK_CACHE",
        )

    def get_ltp(self, symbols: list[str]) -> dict[str, Any]:
        from app.open_position_tick_feed import OpenPositionTickCache

        cache = OpenPositionTickCache()
        out: dict[str, Any] = {}
        for raw_symbol in symbols:
            symbol = _symbol_key(raw_symbol)
            context = cache.context(symbol)
            if context.get("price") is None:
                continue
            out[symbol] = {
                "symbol": symbol,
                "ltp": context.get("price"),
                "event_timestamp": context.get("event_timestamp"),
                "received_timestamp": context.get("received_timestamp"),
                "fetched_timestamp": context.get("received_timestamp"),
                "event_timestamp_source": context.get("event_timestamp_source"),
                "event_timestamp_ambiguous": context.get("event_timestamp_ambiguous"),
                "source": self.source.name,
                "raw_provider_status": context.get("feed_status") or context.get("source"),
                "stale_reason": None if context.get("fresh") else context.get("source"),
            }
        self.source.health_status = "ACTIVE_POSITION_TICK_READY" if out else "ACTIVE_POSITION_TICK_EMPTY"
        return out

    def get_candles(self, symbols: list[str], interval: str | None = None, lookback: int | None = None) -> dict[str, Any]:
        _ = symbols, interval, lookback
        return {}


class ActivePositionRestCacheMarketDataProvider(MarketDataProvider):
    """Exit-only adapter for bounded REST fallback evidence already cached."""

    name = "active_position_rest_cache"
    exit_only = True

    def __init__(self, *, priority: int = 15) -> None:
        self.source = MarketDataSource(
            name=self.name,
            kind=BACKUP,
            priority=priority,
            enabled=True,
            supports_ltp=True,
            supports_candles=False,
            supports_streaming=False,
            health_status="ACTIVE_POSITION_REST_CACHE",
        )

    def get_ltp(self, symbols: list[str]) -> dict[str, Any]:
        from app.open_position_fresh_data import ActivePositionRestFallbackCache

        cache = ActivePositionRestFallbackCache()
        out: dict[str, Any] = {}
        for raw_symbol in symbols:
            symbol = _symbol_key(raw_symbol)
            context = cache.context(symbol)
            if context.get("price") is None:
                continue
            out[symbol] = {
                "symbol": symbol,
                "ltp": context.get("price"),
                "event_timestamp": context.get("event_timestamp"),
                "received_timestamp": context.get("received_timestamp"),
                "fetched_timestamp": context.get("received_timestamp"),
                "event_timestamp_source": context.get("event_timestamp_source"),
                "event_timestamp_ambiguous": context.get("event_timestamp_ambiguous"),
                "source": self.source.name,
                "raw_provider_status": context.get("source"),
                "stale_reason": None if context.get("fresh") else context.get("source"),
            }
        self.source.health_status = "ACTIVE_POSITION_REST_READY" if out else "ACTIVE_POSITION_REST_EMPTY"
        return out

    def get_candles(self, symbols: list[str], interval: str | None = None, lookback: int | None = None) -> dict[str, Any]:
        _ = symbols, interval, lookback
        return {}


class DhanMarketDataProvider(MarketDataProvider):
    name = "dhan"

    def __init__(self, cfg: Any, *, enabled: bool = True, force_refresh: bool = False, priority: int = 10) -> None:
        self.cfg = cfg
        self.force_refresh = force_refresh
        self.source = MarketDataSource(
            name=self.name,
            kind=PRIMARY,
            priority=priority,
            enabled=enabled,
            supports_ltp=True,
            supports_candles=True,
            supports_streaming=False,
            health_status="ENABLED" if enabled else "DISABLED",
        )
        self._last_status = "UNKNOWN"
        self._last_error: str | None = None
        self._last_success_at: str | None = None

    def _record(self, status: Any, *, error: Any = None, success_at: Any = None) -> None:
        self._last_status = str(status or "UNKNOWN")
        self._last_error = str(error)[:180] if error else None
        self._last_success_at = str(success_at) if success_at else self._last_success_at
        self.source.health_status = self._last_status
        self.source.last_error = self._last_error
        self.source.last_success_at = self._last_success_at

    def get_ltp(self, symbols: list[str]) -> dict[str, Any]:
        from app.dhan_market_data import get_dhan_ltp_snapshot

        snapshot = get_dhan_ltp_snapshot(symbols, self.cfg, force_refresh=self.force_refresh)
        status = snapshot.get("provider_status") or snapshot.get("status")
        self._record(
            status,
            error=snapshot.get("provider_failure_reason") or snapshot.get("reason"),
            success_at=snapshot.get("last_provider_success_at") or snapshot.get("timestamp"),
        )
        prices = snapshot.get("prices") if isinstance(snapshot.get("prices"), dict) else {}
        quotes = snapshot.get("quotes") if isinstance(snapshot.get("quotes"), dict) else {}
        out: dict[str, Any] = {}
        for symbol in symbols:
            normalized = _symbol_key(symbol)
            price = _as_float(prices.get(normalized))
            if price is None:
                continue
            evidence = resolve_symbol_ltp_event_evidence(normalized, snapshot)
            quote_row = quotes.get(normalized) if isinstance(quotes.get(normalized), dict) else {}
            event_ts = _parse_ts(evidence.get("event_timestamp"))
            received_ts = _parse_ts(evidence.get("received_timestamp"))
            fetched_ts = _parse_ts(snapshot.get("timestamp") or snapshot.get("fetched_at") or snapshot.get("updated_at"))
            out[normalized] = {
                "symbol": normalized,
                "ltp": price,
                "event_timestamp": event_ts,
                "received_timestamp": received_ts,
                "fetched_timestamp": fetched_ts,
                "timestamp": event_ts,
                "evidence_type": "LTP",
                "event_timestamp_source": evidence.get("event_timestamp_source"),
                "event_timestamp_ambiguous": bool(evidence.get("event_timestamp_ambiguous") or event_ts is None),
                "source": self.source.name,
                "raw_provider_status": status,
                "security_id": quote_row.get("security_id") or quote_row.get("securityId"),
            }
        return out

    def get_candles(self, symbols: list[str], interval: str | None = None, lookback: int | None = None) -> dict[str, Any]:
        _ = lookback
        from app.dhan_market_data import get_dhan_intraday_candles

        snapshot = get_dhan_intraday_candles(
            symbols,
            self.cfg,
            interval=interval or getattr(self.cfg, "candle_interval", "5minute"),
            force_refresh=self.force_refresh,
            dry_run=False,
        )
        status = snapshot.get("provider_status") or snapshot.get("status")
        self._record(
            status,
            error=snapshot.get("provider_failure_reason") or snapshot.get("reason"),
            success_at=snapshot.get("timestamp"),
        )
        rows = snapshot.get("candles") if isinstance(snapshot.get("candles"), dict) else {}
        out: dict[str, Any] = {}
        for symbol in symbols:
            normalized = _symbol_key(symbol)
            value = rows.get(normalized)
            if value is not None:
                out[normalized] = {
                    "symbol": normalized,
                    "source": self.source.name,
                    "timestamp": snapshot.get("timestamp"),
                    "event_timestamp": snapshot.get("event_timestamp") or snapshot.get("timestamp"),
                    "received_timestamp": snapshot.get("received_timestamp") or snapshot.get("timestamp"),
                    "provider_status": status,
                    "candles": value,
                }
        return out

    def health(self) -> ProviderHealth:
        return ProviderHealth(
            name=self.source.name,
            kind=self.source.kind,
            status=self._last_status,
            last_success_at=self._last_success_at,
            last_error=self._last_error,
            enabled=self.source.enabled,
        )


class BackupMarketDataProvider(MarketDataProvider):
    name = "backup_disabled"

    def __init__(self, *, name: str = "backup_disabled", enabled: bool = False, priority: int = 20) -> None:
        self.name = name
        self.source = MarketDataSource(
            name=name,
            kind=BACKUP,
            priority=priority,
            enabled=enabled,
            supports_ltp=True,
            supports_candles=True,
            supports_streaming=False,
            health_status="DISABLED" if not enabled else "UNCONFIGURED",
        )

    def get_ltp(self, symbols: list[str]) -> dict[str, Any]:
        _ = symbols
        return {}

    def get_candles(self, symbols: list[str], interval: str | None = None, lookback: int | None = None) -> dict[str, Any]:
        _ = symbols, interval, lookback
        return {}


class DerivedLtpCandleProvider(MarketDataProvider):
    name = "ltp_derived_candles"

    def __init__(self, *, enabled: bool = False, priority: int = 90) -> None:
        self.source = MarketDataSource(
            name=self.name,
            kind=DERIVED,
            priority=priority,
            enabled=enabled,
            supports_ltp=False,
            supports_candles=True,
            supports_streaming=False,
            health_status="ADVISORY_DISABLED" if not enabled else "ADVISORY_ENABLED",
        )

    def get_ltp(self, symbols: list[str]) -> dict[str, Any]:
        _ = symbols
        return {}

    def get_candles(self, symbols: list[str], interval: str | None = None, lookback: int | None = None) -> dict[str, Any]:
        _ = symbols, interval, lookback
        return {}


DhanProvider = DhanMarketDataProvider
CacheProvider = CacheMarketDataProvider
BackupProvider = BackupMarketDataProvider


class MarketDataRouter:
    def __init__(
        self,
        providers: list[MarketDataProvider] | None = None,
        *,
        cfg: Any | None = None,
        ltp_ttl_seconds: int | None = None,
        candle_ttl_seconds: int | None = None,
        exit_ltp_ttl_seconds: int | None = None,
        disagreement_bps: float | None = None,
        required_candle_count: int | None = None,
        max_symbols: int | None = None,
        now_fn: Any | None = None,
    ) -> None:
        self.cfg = cfg
        self.providers = providers if providers is not None else [CacheMarketDataProvider(), BackupMarketDataProvider()]
        self._now_fn = now_fn or _now_utc
        self.ltp_ttl_seconds = max(30, _as_int(ltp_ttl_seconds or getattr(cfg, "trade_ready_ltp_ttl_seconds", None) or os.getenv("TRADE_READY_LTP_TTL_SECONDS"), 180))
        self.candle_ttl_seconds = max(300, _as_int(candle_ttl_seconds or getattr(cfg, "trade_ready_candle_ttl_seconds", None) or os.getenv("TRADE_READY_CANDLE_TTL_SECONDS"), 1800))
        self.exit_ltp_ttl_seconds = max(1, _as_int(exit_ltp_ttl_seconds or getattr(cfg, "monitor_ltp_hard_stale_seconds", None) or os.getenv("MONITOR_LTP_HARD_STALE_SECONDS"), 15))
        self.disagreement_bps = float(disagreement_bps if disagreement_bps is not None else getattr(cfg, "market_data_disagreement_bps", None) or os.getenv("MARKET_DATA_DISAGREEMENT_BPS", 50))
        self.required_candle_count = max(1, _as_int(required_candle_count or getattr(cfg, "min_trade_ready_candle_count", None) or os.getenv("MIN_TRADE_READY_CANDLE_COUNT"), 5))
        self.max_symbols = max(1, _as_int(max_symbols or getattr(cfg, "market_data_router_max_symbols", None) or os.getenv("MARKET_DATA_ROUTER_MAX_SYMBOLS"), 50))
        self.provider_intelligence_enabled = _cfg_bool(cfg, "provider_intelligence_enabled", "PROVIDER_INTELLIGENCE_ENABLED", True)
        self._provider_intelligence_observations: list[Any] = []
        self._provider_intelligence_decisions = self._load_provider_intelligence_decisions()

    def _now_utc(self) -> datetime:
        return self._now_fn()

    def _today_ist(self) -> str:
        return self._now_utc().astimezone(IST).date().isoformat()

    def _age_seconds(self, ts: datetime | None) -> int | None:
        if ts is None:
            return None
        return max(0, int((self._now_utc() - ts.astimezone(timezone.utc)).total_seconds()))

    def _is_today(self, ts: datetime | None) -> bool:
        return bool(ts and ts.astimezone(IST).date().isoformat() == self._today_ist())

    def _provider_names(self) -> list[str]:
        return [provider.source.name for provider in sorted(self.providers, key=lambda item: item.source.priority)]

    def _configured_provider_roles(self) -> tuple[dict[str, str], dict[str, str]]:
        ordered = sorted(self.providers, key=lambda item: item.source.priority)

        def first_name(predicate: Any, exclude: str | None = None) -> str | None:
            for provider in ordered:
                if exclude and provider.source.name == exclude:
                    continue
                if predicate(provider):
                    return provider.source.name
            return None

        ltp_primary = first_name(lambda provider: provider.source.enabled and provider.source.supports_ltp)
        ltp_backup = first_name(lambda provider: provider.source.enabled and provider.source.supports_ltp, exclude=ltp_primary)
        candle_primary = first_name(lambda provider: provider.source.enabled and provider.source.supports_candles)
        candle_backup = first_name(lambda provider: provider.source.enabled and provider.source.supports_candles, exclude=candle_primary)
        monitor_primary = first_name(lambda provider: provider.source.enabled and provider.source.supports_streaming) or ltp_primary
        monitor_backup = first_name(lambda provider: provider.source.enabled and provider.source.supports_ltp, exclude=monitor_primary)
        return (
            {
                "LTP": ltp_primary or "",
                "CANDLE": candle_primary or "",
                "WEBSOCKET": monitor_primary or "",
                "MONITOR": monitor_primary or "",
                "FINAL30": candle_primary or ltp_primary or "",
            },
            {
                "LTP": ltp_backup or "",
                "CANDLE": candle_backup or "",
                "WEBSOCKET": monitor_backup or "",
                "MONITOR": monitor_backup or "",
                "FINAL30": candle_backup or ltp_backup or "",
            },
        )

    def _load_provider_intelligence_decisions(self) -> dict[str, dict[str, Any]]:
        if not self.provider_intelligence_enabled:
            return {}
        try:
            from app.provider_intelligence import build_provider_intelligence_report, report_to_dict

            primary, backup = self._configured_provider_roles()
            report = report_to_dict(build_provider_intelligence_report(
                provider_names=self._provider_names(),
                configured_primary_by_data_type=primary,
                configured_backup_by_data_type=backup,
                rolling_sessions=max(1, _as_int(getattr(self.cfg, "provider_intelligence_rolling_sessions", None), 5)),
                min_observations=max(1, _as_int(getattr(self.cfg, "provider_intelligence_min_observations", None), 20)),
                min_sessions=max(1, _as_int(getattr(self.cfg, "provider_intelligence_min_sessions", None), 2)),
            ))
            return {
                str(row.get("data_type")): row
                for row in report.get("selection_decisions", [])
                if isinstance(row, dict) and row.get("data_type")
            }
        except Exception:
            return {}

    def _intelligence_sort_key(self, source: str, data_type: str, priority: int, age_seconds: int | None) -> tuple[int, int, int]:
        decision = self._provider_intelligence_decisions.get(data_type) if self.provider_intelligence_enabled else None
        if not isinstance(decision, dict) or not decision.get("enough_evidence"):
            return (1, priority, age_seconds or 0)
        selected = str(decision.get("selected_provider") or "").lower()
        if selected and selected == str(source or "").lower():
            return (0, priority, age_seconds or 0)
        return (1, priority, age_seconds or 0)

    def _append_provider_observation(
        self,
        *,
        provider: MarketDataProvider,
        data_type: str,
        symbol: str,
        success: bool,
        fresh: bool = False,
        stale: bool = False,
        missing: bool = False,
        latency_ms: float | None = None,
        error_code: str | None = None,
        error_class: str | None = None,
    ) -> None:
        if not self.provider_intelligence_enabled:
            return
        try:
            from app.provider_intelligence import build_observation

            self._provider_intelligence_observations.append(build_observation(
                provider_name=provider.source.name,
                data_type=data_type,
                symbol=symbol,
                success=success,
                latency_ms=latency_ms,
                fresh=fresh,
                stale=stale,
                missing=missing,
                error_code=error_code,
                error_class=error_class,
            ))
        except Exception:
            return

    def _mark_selected_provider_observations(self, rows: list[SymbolMarketReadiness]) -> None:
        if not self._provider_intelligence_observations:
            return
        backup_names = {provider.source.name.lower() for provider in self.providers if provider.source.kind == BACKUP}
        selected = {
            ("LTP", row.symbol, str(row.selected_ltp_source or "").lower())
            for row in rows
            if row.selected_ltp_source
        } | {
            ("CANDLE", row.symbol, str(row.selected_candle_source or "").lower())
            for row in rows
            if row.selected_candle_source
        }
        for obs in self._provider_intelligence_observations:
            for data_type, symbol, source in selected:
                if obs.data_type == data_type and obs.symbol == symbol and obs.provider_name == source:
                    obs.used_as_selected_source = True
                    obs.backup_used = source in backup_names

    def _persist_provider_intelligence_observations(self) -> None:
        if not self._provider_intelligence_observations:
            return
        try:
            from app.provider_intelligence import record_provider_observations

            record_provider_observations(
                self._provider_intelligence_observations,
                keep_sessions=max(1, _as_int(getattr(self.cfg, "provider_intelligence_keep_sessions", None), 30)),
            )
        except Exception:
            return

    def _normalize_quote(self, symbol: str, raw: Any, provider: MarketDataProvider) -> MarketQuote:
        if isinstance(raw, MarketQuote):
            quote = raw
            quote.source_priority = provider.source.priority
            return self._finalize_quote(quote, provider)
        row = raw if isinstance(raw, dict) else {}
        ltp = _as_float(row.get("ltp") or row.get("price") or row.get("last_price"))
        explicit_event_ts = _parse_ts(
            row.get("event_timestamp")
            or row.get("event_time")
            or row.get("last_trade_time")
            or row.get("last_traded_time")
        )
        event_ts = explicit_event_ts
        received_ts = _parse_ts(
            row.get("received_timestamp")
            or row.get("received_at")
            or row.get("fetched_at")
            or row.get("updated_at")
        )
        fetched_ts = _parse_ts(row.get("fetched_timestamp") or row.get("fetched_at") or row.get("updated_at"))
        source = str(row.get("event_timestamp_source") or "").upper()
        ambiguous_source = source in {
            "FETCH_TIME",
            "PROVIDER_FETCH_TIME",
            "RECEIVED_TIME",
            "WEBSOCKET_TICK_INGEST_TIME",
            "INGEST_TIME",
        }
        generic_timestamp_claimed = row.get("timestamp") not in {None, ""}
        quote = MarketQuote(
            symbol=symbol,
            ltp=ltp,
            timestamp=event_ts,
            event_timestamp=event_ts,
            received_timestamp=received_ts,
            fetched_timestamp=fetched_ts,
            evidence_type=str(row.get("evidence_type") or "LTP"),
            event_timestamp_source=source or "MISSING_EVENT_TIME_SOURCE",
            event_timestamp_ambiguous=bool(
                row.get("event_timestamp_ambiguous")
                or ambiguous_source
                or (explicit_event_ts is None and generic_timestamp_claimed)
            ),
            source=str(row.get("source") or provider.source.name),
            source_priority=provider.source.priority,
            security_id=str(row.get("security_id") or row.get("securityId") or "") or None,
            raw_provider_status=str(row.get("raw_provider_status") or row.get("provider_status") or provider.source.health_status or ""),
        )
        if row.get("stale_reason") and quote.timestamp is None:
            quote.stale_reason = str(row.get("stale_reason"))
        return self._finalize_quote(quote, provider)

    def _finalize_quote(self, quote: MarketQuote, provider: MarketDataProvider) -> MarketQuote:
        quote.source_priority = provider.source.priority
        quote.fetched_timestamp = quote.fetched_timestamp or quote.received_timestamp
        quote.timestamp = quote.event_timestamp
        quote.age_seconds = quote.age_seconds if quote.age_seconds is not None else self._age_seconds(quote.event_timestamp)
        if quote.ltp is None:
            quote.fresh = False
            quote.stale_reason = "LTP_MISSING"
        elif quote.age_seconds is None:
            quote.fresh = False
            quote.stale_reason = quote.stale_reason or "LTP_TIMESTAMP_MISSING"
        elif quote.event_timestamp_ambiguous:
            quote.fresh = False
            quote.stale_reason = "LTP_EVENT_TIMESTAMP_AMBIGUOUS"
        elif not event_time_source_allowed(quote.event_timestamp_source):
            quote.fresh = False
            quote.stale_reason = "LTP_EVENT_TIMESTAMP_SOURCE_INVALID"
        elif not self._is_today(quote.event_timestamp):
            quote.fresh = False
            quote.stale_reason = "LTP_EVENT_TIMESTAMP_NOT_TRADING_DATE"
        elif quote.event_timestamp and (self._now_utc() - quote.event_timestamp.astimezone(timezone.utc)).total_seconds() < -30:
            quote.fresh = False
            quote.stale_reason = "LTP_TIMESTAMP_FUTURE"
        elif quote.received_timestamp is None:
            quote.fresh = False
            quote.stale_reason = "LTP_RECEIVED_TIMESTAMP_MISSING"
        elif (self._now_utc() - quote.received_timestamp.astimezone(timezone.utc)).total_seconds() < -30:
            quote.fresh = False
            quote.stale_reason = "LTP_RECEIVED_TIMESTAMP_FUTURE"
        elif quote.event_timestamp and quote.received_timestamp < quote.event_timestamp:
            quote.fresh = False
            quote.stale_reason = "LTP_RECEIVED_BEFORE_EVENT"
        elif quote.age_seconds > self.ltp_ttl_seconds:
            quote.fresh = False
            quote.stale_reason = "LTP_STALE"
        else:
            quote.fresh = True
            quote.stale_reason = None
        quote.usable_for_entry = bool(
            quote.fresh
            and quote.ltp is not None
            and quote.received_timestamp is not None
            and not quote.event_timestamp_ambiguous
            and not bool(getattr(provider, "exit_only", False))
        )
        quote.usable_for_exit_monitor = bool(
            quote.fresh
            and quote.event_timestamp is not None
            and quote.ltp is not None
            and quote.received_timestamp is not None
            and quote.age_seconds is not None
            and quote.age_seconds <= self.exit_ltp_ttl_seconds
            and not quote.event_timestamp_ambiguous
        )
        quote.confidence = 1.0 if quote.usable_for_entry else 0.5 if quote.ltp is not None else 0.0
        if provider.source.kind == CACHE and not quote.fresh:
            quote.warnings.append("CACHE_LTP_STALE_NOT_TRADABLE")
        return quote

    def _normalize_candles(self, symbol: str, raw: Any, provider: MarketDataProvider) -> MarketCandleSet:
        if isinstance(raw, MarketCandleSet):
            return self._finalize_candles(raw, provider)
        row = raw if isinstance(raw, dict) else {}
        raw_candles = row.get("candles") if isinstance(row.get("candles"), list) else raw if isinstance(raw, list) else []
        candles = [c for c in raw_candles if isinstance(c, dict)]
        latest: datetime | None = None
        current_day: list[dict[str, Any]] = []
        seen_event_times: set[datetime] = set()
        malformed = False
        rejected_reasons: list[str] = []
        for candle in candles:
            close = _as_float(candle.get("close"))
            if close is None:
                malformed = True
                continue
            evidence = candle_evidence(
                candle,
                row,
                source=str(row.get("source") or provider.source.name),
                interval=row.get("interval") or getattr(self.cfg, "candle_interval", None),
                now=self._now_utc(),
            )
            candle = {**candle, **evidence.as_dict()}
            ts = evidence.event_time
            if not self._is_today(ts):
                rejected_reasons.append(evidence.freshness_reason)
                continue
            if not evidence.completed_bar:
                rejected_reasons.append(evidence.freshness_reason)
                continue
            if ts in seen_event_times:
                rejected_reasons.append("DUPLICATE_CANDLE_EVENT_TIME")
                continue
            seen_event_times.add(ts)
            current_day.append(candle)
            if ts and (latest is None or ts > latest):
                latest = ts
        # Envelope receive/fetch timestamps are not exchange event times.
        candle_set = MarketCandleSet(
            symbol=symbol,
            candles=current_day,
            latest_timestamp=latest,
            source=str(row.get("source") or provider.source.name),
            required_count=self.required_candle_count,
        )
        if malformed and not current_day:
            candle_set.stale_reason = "CANDLE_PROVIDER_ERROR"
        elif candles and not current_day:
            if any(reason in {"INCOMPLETE_BAR", "DUPLICATE_CANDLE_EVENT_TIME"} for reason in rejected_reasons):
                candle_set.stale_reason = "CANDLES_NO_DISTINCT_COMPLETED_BARS"
            else:
                candle_set.stale_reason = rejected_reasons[-1] if rejected_reasons else "CANDLES_NO_DISTINCT_COMPLETED_BARS"
        elif rejected_reasons:
            candle_set.warnings.extend(sorted(set(rejected_reasons)))
        return self._finalize_candles(candle_set, provider)

    def _finalize_candles(self, candle_set: MarketCandleSet, provider: MarketDataProvider) -> MarketCandleSet:
        latest_bar_end = None
        for candle in candle_set.candles or []:
            evidence = candle_evidence(candle, candle, interval=candle.get("interval"), source=candle.get("source"), now=self._now_utc())
            if evidence.bar_end_time and (latest_bar_end is None or evidence.bar_end_time > latest_bar_end):
                latest_bar_end = evidence.bar_end_time
        freshness_timestamp = latest_bar_end or candle_set.latest_timestamp
        candle_set.age_seconds = candle_set.age_seconds if candle_set.age_seconds is not None else self._age_seconds(freshness_timestamp)
        count = len(candle_set.candles or [])
        if count <= 0:
            candle_set.fresh = False
            candle_set.stale_reason = candle_set.stale_reason or "CANDLES_MISSING"
        elif count < candle_set.required_count:
            candle_set.fresh = False
            candle_set.stale_reason = "CANDLES_INSUFFICIENT"
        elif not self._is_today(candle_set.latest_timestamp):
            candle_set.fresh = False
            candle_set.stale_reason = "CANDLES_NOT_CURRENT_DAY"
        elif candle_set.age_seconds is None:
            candle_set.fresh = False
            candle_set.stale_reason = "CANDLE_TIMESTAMP_MISSING"
        elif candle_set.age_seconds > self.candle_ttl_seconds:
            candle_set.fresh = False
            candle_set.stale_reason = "CANDLES_STALE"
        else:
            candle_set.fresh = True
            candle_set.stale_reason = None
        candle_set.usable_for_entry = bool(candle_set.fresh)
        if provider.source.kind == DERIVED:
            candle_set.warnings.append("DERIVED_CANDLES_ADVISORY_ONLY")
        if provider.source.kind == CACHE and not candle_set.fresh:
            candle_set.warnings.append("CACHE_CANDLES_STALE_NOT_TRADABLE")
        return candle_set

    def _collect_quotes(self, symbols: list[str]) -> tuple[dict[str, list[MarketQuote]], list[str]]:
        by_symbol: dict[str, list[MarketQuote]] = {symbol: [] for symbol in symbols}
        warnings: list[str] = []
        for provider in self.providers:
            if not provider.source.enabled or not provider.source.supports_ltp:
                continue
            started = monotonic()
            try:
                raw = provider.get_ltp(symbols) or {}
                latency_ms = (monotonic() - started) * 1000
            except Exception as exc:
                latency_ms = (monotonic() - started) * 1000
                provider.source.last_error = str(exc)[:180]
                provider.source.health_status = "ERROR"
                warnings.append(f"{provider.source.name}:ltp_error={type(exc).__name__}")
                self._append_provider_observation(
                    provider=provider,
                    data_type="LTP",
                    symbol="__PROVIDER_WIDE__",
                    success=False,
                    missing=True,
                    latency_ms=latency_ms,
                    error_code=type(exc).__name__,
                    error_class="PROVIDER_EXCEPTION",
                )
                continue
            provider_wide_status = _provider_wide_failure_status(provider)
            if provider_wide_status:
                warnings.append(
                    f"{provider.source.name}:ltp_provider_wide={provider_wide_status}"
                )
                self._append_provider_observation(
                    provider=provider,
                    data_type="LTP",
                    symbol="__PROVIDER_WIDE__",
                    success=False,
                    missing=True,
                    latency_ms=latency_ms,
                    error_code=provider_wide_status,
                    error_class="PROVIDER_WIDE_STATUS",
                )
            for symbol in symbols:
                row = raw.get(symbol) if isinstance(raw, dict) else None
                if row is None:
                    if provider_wide_status:
                        continue
                    self._append_provider_observation(
                        provider=provider,
                        data_type="LTP",
                        symbol=symbol,
                        success=False,
                        missing=True,
                        latency_ms=latency_ms,
                        error_code=provider.source.health_status,
                    )
                    continue
                quote = self._normalize_quote(symbol, row, provider)
                by_symbol[symbol].append(quote)
                self._append_provider_observation(
                    provider=provider,
                    data_type="LTP",
                    symbol=symbol,
                    success=bool(quote.fresh and quote.ltp is not None),
                    fresh=quote.fresh,
                    stale=bool(quote.ltp is not None and not quote.fresh),
                    missing=quote.ltp is None,
                    latency_ms=latency_ms,
                    error_code=quote.stale_reason,
                    error_class=quote.raw_provider_status,
                )
        return by_symbol, warnings

    def _collect_candles(self, symbols: list[str], *, interval: str | None, lookback: int | None) -> tuple[dict[str, list[MarketCandleSet]], list[str]]:
        by_symbol: dict[str, list[MarketCandleSet]] = {symbol: [] for symbol in symbols}
        warnings: list[str] = []
        for provider in self.providers:
            if not provider.source.enabled or not provider.source.supports_candles:
                continue
            started = monotonic()
            try:
                raw = provider.get_candles(symbols, interval=interval, lookback=lookback) or {}
                latency_ms = (monotonic() - started) * 1000
            except Exception as exc:
                latency_ms = (monotonic() - started) * 1000
                provider.source.last_error = str(exc)[:180]
                provider.source.health_status = "ERROR"
                warnings.append(f"{provider.source.name}:candle_error={type(exc).__name__}")
                self._append_provider_observation(
                    provider=provider,
                    data_type="CANDLE",
                    symbol="__PROVIDER_WIDE__",
                    success=False,
                    missing=True,
                    latency_ms=latency_ms,
                    error_code=type(exc).__name__,
                    error_class="PROVIDER_EXCEPTION",
                )
                continue
            provider_wide_status = _provider_wide_failure_status(provider)
            if provider_wide_status:
                warnings.append(
                    f"{provider.source.name}:candle_provider_wide={provider_wide_status}"
                )
                self._append_provider_observation(
                    provider=provider,
                    data_type="CANDLE",
                    symbol="__PROVIDER_WIDE__",
                    success=False,
                    missing=True,
                    latency_ms=latency_ms,
                    error_code=provider_wide_status,
                    error_class="PROVIDER_WIDE_STATUS",
                )
            for symbol in symbols:
                row = raw.get(symbol) if isinstance(raw, dict) else None
                if row is None:
                    if provider_wide_status:
                        continue
                    self._append_provider_observation(
                        provider=provider,
                        data_type="CANDLE",
                        symbol=symbol,
                        success=False,
                        missing=True,
                        latency_ms=latency_ms,
                        error_code=provider.source.health_status,
                    )
                    continue
                candle_set = self._normalize_candles(symbol, row, provider)
                by_symbol[symbol].append(candle_set)
                self._append_provider_observation(
                    provider=provider,
                    data_type="CANDLE",
                    symbol=symbol,
                    success=candle_set.fresh,
                    fresh=candle_set.fresh,
                    stale=bool(candle_set.candles and not candle_set.fresh),
                    missing=not bool(candle_set.candles),
                    latency_ms=latency_ms,
                    error_code=candle_set.stale_reason,
                )
        return by_symbol, warnings

    def _select_quote(self, candidates: list[MarketQuote]) -> MarketQuote | None:
        fresh = [q for q in candidates if q.fresh and q.ltp is not None]
        if fresh:
            streaming_sources = {
                provider.source.name
                for provider in self.providers
                if provider.source.enabled and provider.source.supports_streaming
            }
            streaming = [
                q for q in fresh
                if q.source in streaming_sources
                or str(q.raw_provider_status or "").upper() == "ZERODHA_WS_LTP"
                or str(q.source or "").lower() == "zerodha_ws"
            ]
            if streaming:
                return sorted(streaming, key=lambda q: (q.age_seconds or 0, q.source_priority))[0]
            return sorted(fresh, key=lambda q: self._intelligence_sort_key(q.source, "LTP", q.source_priority, q.age_seconds))[0]
        available = [q for q in candidates if q.ltp is not None]
        if available:
            return sorted(available, key=lambda q: self._intelligence_sort_key(q.source, "LTP", q.source_priority, q.age_seconds if q.age_seconds is not None else 10**9))[0]
        return None

    def _provider_role(self, source: str | None) -> str | None:
        if not source:
            return None
        for provider in self.providers:
            if str(provider.source.name) == str(source):
                return provider.source.kind
        return None

    def _provider_health_state(self, source: str | None) -> str | None:
        if not source:
            return None
        for provider in self.providers:
            if str(provider.source.name) == str(source):
                return provider.source.health_status
        return None

    def _exit_quote_rejection(self, quote: MarketQuote | None) -> str | None:
        if quote is None:
            return "LTP_MISSING"
        if quote.ltp is None:
            return "LTP_MISSING"
        if quote.event_timestamp_ambiguous:
            return "LTP_EVENT_TIMESTAMP_AMBIGUOUS"
        if quote.event_timestamp is None:
            return "LTP_EVENT_TIMESTAMP_MISSING"
        if not event_time_source_allowed(quote.event_timestamp_source):
            return "LTP_EVENT_TIMESTAMP_SOURCE_INVALID"
        if quote.received_timestamp is None:
            return "LTP_RECEIVED_TIMESTAMP_MISSING"
        if not self._is_today(quote.event_timestamp):
            return "LTP_EVENT_TIMESTAMP_NOT_TRADING_DATE"
        if (self._now_utc() - quote.event_timestamp.astimezone(timezone.utc)).total_seconds() < -30:
            return "LTP_EVENT_TIMESTAMP_FUTURE"
        if (self._now_utc() - quote.received_timestamp.astimezone(timezone.utc)).total_seconds() < -30:
            return "LTP_RECEIVED_TIMESTAMP_FUTURE"
        if quote.received_timestamp < quote.event_timestamp:
            return "LTP_RECEIVED_BEFORE_EVENT"
        if quote.age_seconds is None:
            return "LTP_TIMESTAMP_MISSING"
        if quote.age_seconds > self.exit_ltp_ttl_seconds:
            return "LTP_STALE"
        if not quote.fresh:
            return quote.stale_reason or "LTP_NOT_FRESH"
        return None

    def _exit_quote_evidence_id(self, quote: MarketQuote | None) -> str | None:
        if quote is None:
            return None
        event = quote.event_timestamp.isoformat() if quote.event_timestamp else "missing-event"
        received = quote.received_timestamp.isoformat() if quote.received_timestamp else "missing-received"
        return f"{quote.symbol}:{quote.source}:{quote.evidence_type}:{quote.event_timestamp_source}:{event}:{received}:{quote.ltp}"

    def _select_exit_quote(
        self,
        symbol: str,
        candidates: list[MarketQuote],
        *,
        disagreement: bool,
        consensus_status: str,
    ) -> ExitQuote:
        selected = self._select_quote(candidates)
        if disagreement:
            return ExitQuote(
                symbol=symbol,
                price=None,
                source="DISAGREEMENT",
                event_timestamp=None,
                received_timestamp=None,
                age=None,
                freshness=False,
                disagreement_status=consensus_status,
                reason="PROVIDER_PRICE_DISAGREEMENT",
                router_selection_reason="PROVIDER_PRICE_DISAGREEMENT",
                rejection_reason="PROVIDER_PRICE_DISAGREEMENT",
            )
        if selected is None:
            return ExitQuote(
                symbol=symbol,
                price=None,
                source=None,
                event_timestamp=None,
                received_timestamp=None,
                age=None,
                freshness=False,
                disagreement_status=consensus_status,
                reason="LTP_MISSING",
                router_selection_reason="NO_PROVIDER_QUOTE",
                rejection_reason="LTP_MISSING",
            )
        rejection = self._exit_quote_rejection(selected)
        freshness = bool(selected.fresh and selected.ltp is not None and selected.event_timestamp is not None and rejection is None)
        allowed = bool(selected.usable_for_exit_monitor and freshness)
        reason = "OK" if allowed else (rejection or selected.stale_reason or "EXIT_QUOTE_NOT_USABLE")
        role = self._provider_role(selected.source)
        selection_reason = "PRIMARY_PROVIDER_SELECTED" if role == PRIMARY else "BACKUP_PROVIDER_SELECTED" if role == BACKUP else "CACHE_PROVIDER_SELECTED" if role == CACHE else "SELECTED_PROVIDER_QUOTE"
        return ExitQuote(
            symbol=symbol,
            price=selected.ltp,
            source=selected.source,
            event_timestamp=selected.event_timestamp,
            received_timestamp=selected.received_timestamp,
            age=selected.age_seconds,
            freshness=freshness,
            disagreement_status=consensus_status,
            use_allowed_for_normal_exit=allowed,
            reason=reason,
            evidence_type=selected.evidence_type,
            fetched_timestamp=selected.fetched_timestamp,
            trading_date=selected.event_timestamp.astimezone(IST).date().isoformat() if selected.event_timestamp else None,
            provider_health_state=self._provider_health_state(selected.source),
            router_selection_reason=selection_reason,
            use_allowed_for_emergency_exit=False,
            rejection_reason=None if allowed else reason,
            evidence_id=self._exit_quote_evidence_id(selected),
            selected_provider_role=role,
            event_timestamp_source=selected.event_timestamp_source,
            event_timestamp_ambiguous=selected.event_timestamp_ambiguous,
        )

    def _select_candles(self, candidates: list[MarketCandleSet]) -> MarketCandleSet | None:
        fresh = [c for c in candidates if c.fresh]
        if fresh:
            return sorted(fresh, key=lambda c: self._intelligence_sort_key(c.source, "CANDLE", self._source_priority(c.source), c.age_seconds))[0]
        available = [c for c in candidates if c.candles]
        if available:
            return sorted(available, key=lambda c: self._intelligence_sort_key(c.source, "CANDLE", self._source_priority(c.source), c.age_seconds if c.age_seconds is not None else 10**9))[0]
        if candidates:
            return sorted(candidates, key=lambda c: self._source_priority(c.source))[0]
        return None

    def _source_priority(self, name: str) -> int:
        for provider in self.providers:
            if provider.source.name == name:
                return provider.source.priority
        return 999

    def _price_disagreement(self, candidates: list[MarketQuote]) -> tuple[bool, str, list[str]]:
        fresh = [q for q in candidates if q.fresh and q.ltp is not None]
        if len(fresh) < 2:
            return False, CONSENSUS_OK, []
        ordered = sorted(fresh, key=lambda q: (q.source_priority, q.age_seconds or 0))
        baseline = ordered[0]
        warnings: list[str] = []
        for other in ordered[1:]:
            if not baseline.ltp:
                continue
            diff_bps = abs(float(other.ltp) - float(baseline.ltp)) / float(baseline.ltp) * 10_000
            if diff_bps > self.disagreement_bps:
                warnings.append(
                    f"provider_price_disagreement:{baseline.source}={baseline.ltp};{other.source}={other.ltp};diff_bps={round(diff_bps, 2)}"
                )
        if warnings:
            return True, PRICE_DISAGREEMENT_BLOCK_ENTRY, warnings
        return False, CONSENSUS_OK, []

    def _with_reliability_scorecard(self, report: MarketDataRouterReport) -> MarketDataRouterReport:
        try:
            from app.provider_reliability_scorecard import build_provider_reliability_scorecard

            report.provider_reliability_scorecard = build_provider_reliability_scorecard(report, cfg=self.cfg)
        except Exception as exc:
            report.provider_reliability_scorecard = {
                "provider_reliability_status": "PROVIDER_RELIABILITY_UNAVAILABLE",
                "provider_demoted_reason": type(exc).__name__,
                "advisory_only": True,
                "blocking_enabled": False,
                "blocks_trading": False,
            }
        if not self.provider_intelligence_enabled:
            report.provider_intelligence_summary = {
                "provider_intelligence_status": "PROVIDER_INTELLIGENCE_DISABLED",
                "advisory_only": True,
                "recommended_operator_action": "CHECK_PROVIDER_INTELLIGENCE_REPORT",
            }
            return report
        try:
            from app.provider_intelligence import build_provider_intelligence_report, provider_intelligence_summary, report_to_dict

            primary, backup = self._configured_provider_roles()
            intelligence = build_provider_intelligence_report(
                provider_names=self._provider_names(),
                configured_primary_by_data_type=primary,
                configured_backup_by_data_type=backup,
                rolling_sessions=max(1, _as_int(getattr(self.cfg, "provider_intelligence_rolling_sessions", None), 5)),
                min_observations=max(1, _as_int(getattr(self.cfg, "provider_intelligence_min_observations", None), 20)),
                min_sessions=max(1, _as_int(getattr(self.cfg, "provider_intelligence_min_sessions", None), 2)),
            )
            summary = provider_intelligence_summary(intelligence)
            summary["report"] = report_to_dict(intelligence)
            report.provider_intelligence_summary = summary
        except Exception as exc:
            report.provider_intelligence_summary = {
                "provider_intelligence_status": "PROVIDER_INTELLIGENCE_UNAVAILABLE",
                "advisory_only": True,
                "recommended_operator_action": "CHECK_PROVIDER_INTELLIGENCE_REPORT",
                "error": type(exc).__name__,
            }
        return report

    def build_report(
        self,
        symbols: list[Any],
        *,
        interval: str | None = None,
        lookback: int | None = None,
        include_candles: bool = True,
    ) -> MarketDataRouterReport:
        normalized = _dedupe_symbols(symbols, max_symbols=self.max_symbols)
        warnings: list[str] = []
        if len(normalized) < len([s for s in symbols if str(s or "").strip()]):
            warnings.append(f"bounded_symbol_list_truncated_to={self.max_symbols}")
        if not normalized:
            return self._with_reliability_scorecard(MarketDataRouterReport(
                trading_date=self._today_ist(),
                generated_at=self._now_utc().isoformat(),
                symbols_requested=[],
                ready_for_entry_count=0,
                ready_for_exit_monitor_count=0,
                stale_ltp_count=0,
                missing_ltp_count=0,
                fresh_ltp_count=0,
                fresh_candle_count=0,
                stale_candle_count=0,
                missing_candle_count=0,
                provider_health=[provider_health_to_dict(p.health()) for p in self.providers],
                external_blockers=[],
                warnings=["no_symbols_requested"],
                no_full_scan=True,
                data_router_status=NO_SYMBOLS,
                next_action="PROVIDE_BOUNDED_SYMBOL_LIST",
            ))

        quotes, quote_warnings = self._collect_quotes(normalized)
        candle_sets, candle_warnings = (
            self._collect_candles(normalized, interval=interval, lookback=lookback)
            if include_candles
            else ({symbol: [] for symbol in normalized}, [])
        )
        warnings.extend(quote_warnings)
        warnings.extend(candle_warnings)

        rows: list[SymbolMarketReadiness] = []
        for symbol in normalized:
            quote = self._select_quote(quotes.get(symbol) or [])
            candles = self._select_candles(candle_sets.get(symbol) or [])
            disagreement, consensus, disagreement_warnings = self._price_disagreement(quotes.get(symbol) or [])
            exit_quote = self._select_exit_quote(
                symbol,
                quotes.get(symbol) or [],
                disagreement=disagreement,
                consensus_status=consensus,
            )
            row_warnings = list(disagreement_warnings)
            if quote:
                row_warnings.extend(quote.warnings)
            if candles:
                row_warnings.extend(candles.warnings)

            ltp_fresh = bool(quote and quote.fresh)
            candles_fresh = bool(candles and candles.fresh)
            usable_for_exit = bool(exit_quote.use_allowed_for_normal_exit)
            blocker = None
            if quote is None or quote.ltp is None:
                blocker = "LTP_MISSING"
                consensus = NO_FRESH_LTP
            elif not ltp_fresh:
                blocker = quote.stale_reason or "LTP_STALE"
                consensus = NO_FRESH_LTP
            elif disagreement:
                blocker = PRICE_DISAGREEMENT_BLOCK_ENTRY
            elif candles is None:
                blocker = "CANDLES_MISSING"
                consensus = NO_FRESH_CANDLES
            elif not candles_fresh:
                blocker = candles.stale_reason or "CANDLES_STALE"
                consensus = NO_FRESH_CANDLES

            usable_for_entry = bool(
                quote
                and candles
                and quote.usable_for_entry
                and candles.usable_for_entry
                and not disagreement
            )
            rows.append(
                SymbolMarketReadiness(
                    symbol=symbol,
                    quote=quote,
                    exit_quote=exit_quote,
                    candles=candles,
                    ltp_fresh=ltp_fresh,
                    candles_fresh=candles_fresh,
                    usable_for_entry=usable_for_entry,
                    usable_for_exit_monitor=usable_for_exit,
                    blocker=blocker,
                    warnings=list(dict.fromkeys(row_warnings)),
                    selected_ltp_source=quote.source if quote else None,
                    selected_candle_source=candles.source if candles else None,
                    provider_disagreement=disagreement,
                    consensus_status=consensus,
                )
            )

        ready_entry = sum(1 for row in rows if row.usable_for_entry)
        ready_exit = sum(1 for row in rows if row.usable_for_exit_monitor)
        fresh_ltp = sum(1 for row in rows if row.ltp_fresh)
        missing_ltp = sum(1 for row in rows if row.quote is None or row.quote.ltp is None)
        stale_ltp = sum(1 for row in rows if row.quote is not None and row.quote.ltp is not None and not row.ltp_fresh)
        fresh_candle = sum(1 for row in rows if row.candles_fresh)
        missing_candle = sum(1 for row in rows if row.candles is None or not row.candles.candles)
        stale_candle = sum(1 for row in rows if row.candles is not None and row.candles.candles and not row.candles_fresh)
        disagreement_count = sum(1 for row in rows if row.provider_disagreement)

        external_blockers: list[str] = []
        if normalized and (fresh_ltp == 0 or fresh_candle == 0):
            external_blockers.append(TRUE_EXTERNAL_PROVIDER_BLOCKER)
        if disagreement_count:
            status = ROUTER_DISAGREEMENT
            next_action = "REVIEW_PROVIDER_DISAGREEMENT"
        elif ready_entry == len(normalized):
            status = ROUTER_READY
            next_action = "EVALUATE_DATA_READY_SYMBOLS"
        elif fresh_ltp == 0:
            status = TRUE_EXTERNAL_PROVIDER_BLOCKER
            next_action = "RUN_FINAL30_LTP_REFRESH"
        elif fresh_candle == 0:
            status = TRUE_EXTERNAL_PROVIDER_BLOCKER
            next_action = "RUN_FINAL30_CANDLE_HYDRATION"
        else:
            status = ROUTER_PARTIAL
            if missing_ltp or stale_ltp:
                next_action = "RUN_FINAL30_LTP_REFRESH"
            elif missing_candle or stale_candle:
                next_action = "RUN_FINAL30_CANDLE_HYDRATION"
            else:
                next_action = "OPERATOR_REVIEW_REQUIRED"

        backup_configured = any(provider.source.kind == BACKUP and provider.source.enabled for provider in self.providers)
        if (
            not backup_configured
            and status in {TRUE_EXTERNAL_PROVIDER_BLOCKER, ROUTER_PARTIAL}
            and (missing_ltp or stale_ltp or missing_candle or stale_candle)
        ):
            warnings.append("BACKUP_PROVIDER_NOT_CONFIGURED")

        self._mark_selected_provider_observations(rows)
        self._persist_provider_intelligence_observations()
        return self._with_reliability_scorecard(MarketDataRouterReport(
            trading_date=self._today_ist(),
            generated_at=self._now_utc().isoformat(),
            symbols_requested=normalized,
            ready_for_entry_count=ready_entry,
            ready_for_exit_monitor_count=ready_exit,
            stale_ltp_count=stale_ltp,
            missing_ltp_count=missing_ltp,
            fresh_ltp_count=fresh_ltp,
            fresh_candle_count=fresh_candle,
            stale_candle_count=stale_candle,
            missing_candle_count=missing_candle,
            provider_health=[provider_health_to_dict(provider.health()) for provider in self.providers],
            external_blockers=list(dict.fromkeys(external_blockers)),
            warnings=list(dict.fromkeys(warnings + [w for row in rows for w in row.warnings])),
            no_full_scan=True,
            data_router_status=status,
            next_action=next_action,
            symbols=rows,
            provider_disagreement_count=disagreement_count,
            selected_ltp_sources={row.symbol: row.selected_ltp_source or "NONE" for row in rows},
            selected_candle_sources={row.symbol: row.selected_candle_source or "NONE" for row in rows},
        ))


def create_default_market_data_router(
    cfg: Any | None = None,
    *,
    include_dhan_provider: bool = False,
    force_refresh: bool = False,
    providers: list[MarketDataProvider] | None = None,
) -> MarketDataRouter:
    if providers is not None:
        return MarketDataRouter(providers, cfg=cfg)
    resolved: list[MarketDataProvider] = []
    try:
        from app.open_position_tick_feed import active_tick_feed_enabled

        if active_tick_feed_enabled():
            resolved.append(ActivePositionTickMarketDataProvider())
    except Exception:
        pass
    try:
        from app.open_position_fresh_data import rest_fallback_enabled

        if rest_fallback_enabled():
            resolved.append(ActivePositionRestCacheMarketDataProvider())
    except Exception:
        pass
    if include_dhan_provider:
        if cfg is None:
            from app.config import load_config

            cfg = load_config()
        resolved.append(DhanMarketDataProvider(cfg, force_refresh=force_refresh))
    try:
        from app.zerodha_market_data import ZerodhaMarketDataProvider, zerodha_market_data_enabled

        if zerodha_market_data_enabled(cfg):
            resolved.append(ZerodhaMarketDataProvider(cfg))
        else:
            resolved.append(BackupMarketDataProvider(name="zerodha_backup_disabled"))
    except Exception as exc:
        disabled = BackupMarketDataProvider(name="zerodha_backup_unavailable")
        disabled.source.last_error = str(exc)[:180]
        disabled.source.health_status = "ZERODHA_PROVIDER_UNAVAILABLE"
        resolved.append(disabled)
    resolved.append(CacheMarketDataProvider())
    return MarketDataRouter(resolved, cfg=cfg)


def router_bounded_ltp_refresh(symbols: list[Any], cfg: Any | None = None) -> dict[str, Any]:
    if cfg is None:
        from app.config import load_config

        cfg = load_config()
    normalized = _dedupe_symbols(symbols, max_symbols=_as_int(getattr(cfg, "market_data_router_max_symbols", None), 50))
    provider = DhanMarketDataProvider(cfg, force_refresh=True)
    try:
        rows = provider.get_ltp(normalized)
        status = provider.health().status
    except Exception as exc:
        rows = {}
        status = "LTP_REFRESH_FAILED"
        provider.source.last_error = str(exc)[:180]
    report = create_default_market_data_router(cfg).build_report(normalized)
    return {
        "status": status,
        "provider_status": status,
        "requested_symbols_count": len(normalized),
        "returned_symbols_count": len(rows),
        "cache_age_seconds": None,
        "provider_failure_reason": provider.source.last_error,
        "refresh_symbols": normalized,
        "full_scan_used": False,
        "bounded_scope": "FINAL30_LOCKED_OR_OPEN_POSITIONS",
        "router_report": market_data_router_report_to_dict(report),
    }


def router_bounded_candle_refresh(symbols: list[Any], cfg: Any | None = None, *, interval: str | None = None) -> dict[str, Any]:
    if cfg is None:
        from app.config import load_config

        cfg = load_config()
    normalized = _dedupe_symbols(symbols, max_symbols=_as_int(getattr(cfg, "market_data_router_max_symbols", None), 50))
    provider = DhanMarketDataProvider(cfg, force_refresh=True)
    try:
        rows = provider.get_candles(normalized, interval=interval or getattr(cfg, "candle_interval", "5minute"))
        status = provider.health().status
    except Exception as exc:
        rows = {}
        status = "CANDLE_REFRESH_FAILED"
        provider.source.last_error = str(exc)[:180]
    report = create_default_market_data_router(cfg).build_report(normalized)
    return {
        "status": status,
        "provider_status": status,
        "requested_symbols_count": len(normalized),
        "returned_symbols_count": len(rows),
        "provider_failure_reason": provider.source.last_error,
        "refresh_symbols": normalized,
        "full_scan_used": False,
        "bounded_scope": "FINAL30_LOCKED_OR_ACTIVE_UNIVERSE",
        "router_report": market_data_router_report_to_dict(report),
    }


def _cfg_bool(cfg: Any | None, attr: str, env_name: str, default: bool) -> bool:
    value = getattr(cfg, attr, None) if cfg is not None else None
    if value is None:
        value = os.getenv(env_name, str(default))
    if isinstance(value, bool):
        return value
    return str(value).lower() in {"1", "true", "yes", "y", "on"}


def _cfg_int(cfg: Any | None, attr: str, env_name: str, default: int) -> int:
    return _as_int(getattr(cfg, attr, None) if cfg is not None else None or os.getenv(env_name), default)


def evaluate_open_position_protection(
    positions: list[dict[str, Any]],
    router_report: MarketDataRouterReport,
    *,
    fast_monitor: dict[str, Any] | None = None,
    cfg: Any | None = None,
) -> dict[str, Any]:
    open_rows = [
        p for p in positions
        if isinstance(p, dict)
        and str(p.get("mode", "PAPER")).upper() == "PAPER"
        and str(p.get("status", "")).upper() == "OPEN"
    ]
    by_symbol = {row.symbol: row for row in router_report.symbols}
    soft = max(1, _cfg_int(cfg, "monitor_ltp_soft_stale_seconds", "MONITOR_LTP_SOFT_STALE_SECONDS", 5))
    hard = max(soft, _cfg_int(cfg, "monitor_ltp_hard_stale_seconds", "MONITOR_LTP_HARD_STALE_SECONDS", 15))
    paper_auto = _cfg_bool(cfg, "paper_stale_monitor_auto_squareoff", "PAPER_STALE_MONITOR_AUTO_SQUAREOFF", True)
    live_auto = _cfg_bool(cfg, "live_stale_monitor_auto_squareoff", "LIVE_STALE_MONITOR_AUTO_SQUAREOFF", False)
    fast_monitor = fast_monitor or {}
    fast_status = str(fast_monitor.get("fast_monitor_status") or fast_monitor.get("status") or "").upper()
    fast_blocking = bool(fast_monitor.get("monitor_blocking_new_entries")) or fast_status in {"FAST_MONITOR_STALE", "FAST_MONITOR_PROVIDER_FAILED"}
    monitor_owner_explicit = "monitor_owner_ok" in fast_monitor or "monitor_owner_status" in fast_monitor
    monitor_owner_ok = True if not monitor_owner_explicit else bool(fast_monitor.get("monitor_owner_ok"))

    duplicate_symbols = sorted({symbol for symbol in [_symbol_key(p.get("symbol")) for p in open_rows] if symbol and sum(1 for p in open_rows if _symbol_key(p.get("symbol")) == symbol) > 1})
    rows: list[dict[str, Any]] = []
    hard_actions = 0
    soft_actions = 0
    blockers: list[str] = []

    for pos in open_rows:
        symbol = _symbol_key(pos.get("symbol"))
        readiness = by_symbol.get(symbol)
        quote = readiness.quote if readiness else None
        exit_quote = readiness.exit_quote if readiness else None
        age = exit_quote.age if exit_quote else None
        sl_present = _as_float(pos.get("stop_loss") or pos.get("sl")) is not None
        target_present = _as_float(pos.get("target") or pos.get("take_profit") or pos.get("tp")) is not None
        duplicate_exit = bool(pos.get("exit_pending") or pos.get("exit_request_id") or str(pos.get("status") or "").upper() == "EXIT_PENDING")
        quote_exit_ready = bool(exit_quote and exit_quote.use_allowed_for_normal_exit)
        opened_at = _parse_ts(pos.get("opened_at") or pos.get("entry_time") or pos.get("entry_timestamp"))
        quote_event_before_open = bool(
            quote_exit_ready
            and opened_at is not None
            and exit_quote
            and exit_quote.event_timestamp is not None
            and exit_quote.event_timestamp < opened_at
        )
        if quote_event_before_open:
            quote_exit_ready = False
        action = "PROTECTED"
        reason = None
        if symbol in duplicate_symbols:
            action = "DUPLICATE_OPEN_POSITION_BLOCK"
            reason = "DUPLICATE_OPEN_POSITION"
        elif duplicate_exit:
            action = "DUPLICATE_EXIT_BLOCKED"
            reason = "DUPLICATE_EXIT_BLOCKED"
        elif not sl_present or not target_present:
            action = "PROTECTION_NOT_READY"
            reason = "SL_TARGET_MISSING"
        elif fast_blocking:
            action = "MONITOR_ATTENTION_REQUIRED"
            reason = fast_status or "FAST_MONITOR_BLOCKING"
        elif not monitor_owner_ok:
            action = "PROTECTION_NOT_READY"
            reason = str(fast_monitor.get("monitor_owner_status") or "MONITOR_OWNER_UNKNOWN")
        elif exit_quote and exit_quote.disagreement_status != CONSENSUS_OK:
            action = "MONITOR_ATTENTION_REQUIRED"
            reason = exit_quote.reason or exit_quote.disagreement_status
        elif age is None or age > hard:
            action = "PAPER_STALE_MONITOR_SQUAREOFF" if paper_auto else "PAPER_STALE_MONITOR_SQUAREOFF_RECOMMENDED"
            reason = (exit_quote.reason or exit_quote.disagreement_status) if exit_quote and exit_quote.disagreement_status != CONSENSUS_OK else "MONITOR_LTP_HARD_STALE"
            hard_actions += 1
        elif age > soft:
            action = "MONITOR_LTP_REFRESH"
            reason = "MONITOR_LTP_SOFT_STALE" if not (exit_quote and exit_quote.disagreement_status != CONSENSUS_OK) else (exit_quote.reason or exit_quote.disagreement_status)
            soft_actions += 1
        elif quote_event_before_open:
            action = "MONITOR_LTP_REFRESH"
            reason = "LTP_EVENT_BEFORE_POSITION_OPEN"
            soft_actions += 1
        elif quote_exit_ready:
            action = "PROTECTED"
        else:
            action = "MONITOR_LTP_REFRESH"
            reason = readiness.blocker if readiness else "ROUTER_QUOTE_MISSING"
            soft_actions += 1
        if reason:
            blockers.append(reason)
        rows.append(
            {
                "symbol": symbol,
                "quote_source": exit_quote.source if exit_quote else None,
                "protection_provider": exit_quote.source if quote_exit_ready else None,
                "protection_level": (
                    "PROTECTED_WITH_ZERODHA_BACKUP"
                    if quote_exit_ready and str(exit_quote.source or "").lower().startswith("zerodha")
                    else "PROTECTED_WITH_DHAN"
                    if quote_exit_ready and str(exit_quote.source or "").lower().startswith("dhan")
                    else "EMERGENCY_ONLY_PROTECTION"
                    if exit_quote and exit_quote.use_allowed_for_emergency_exit and not quote_exit_ready and not quote_event_before_open
                    else "TEMPORARILY_UNPROTECTED"
                    if exit_quote is not None
                    else "UNKNOWN_BLOCKED"
                ),
                "quote_age_seconds": age,
                "quote_usable_for_exit_monitor": quote_exit_ready,
                "exit_quote": exit_quote_to_dict(exit_quote),
                "sl_present": sl_present,
                "target_present": target_present,
                "duplicate_exit": duplicate_exit,
                "action": action,
                "reason": reason,
            }
        )

    if not open_rows:
        status = "NO_OPEN_POSITIONS"
        next_action = "NO_ACTION_REQUIRED"
    elif hard_actions:
        status = "HARD_STALE_FAILSAFE"
        next_action = "PAPER_STALE_MONITOR_SQUAREOFF" if paper_auto else "REVIEW_PAPER_STALE_MONITOR_SQUAREOFF"
    elif soft_actions or blockers:
        status = "SOFT_STALE_REFRESH"
        next_action = "MONITOR_LTP_REFRESH"
    else:
        status = "PROTECTED"
        next_action = "MONITOR_POSITIONS"

    return {
        "status": status,
        "open_positions_count": len(open_rows),
        "block_new_entries": status in {"HARD_STALE_FAILSAFE", "SOFT_STALE_REFRESH"},
        "paper_auto_squareoff_enabled": paper_auto,
        "live_auto_squareoff_enabled": live_auto,
        "squareoff_live_allowed": False,
        "soft_stale_seconds": soft,
        "hard_stale_seconds": hard,
        "next_action": next_action,
        "blockers": list(dict.fromkeys(blockers)),
        "positions": rows,
        "router_status": router_report.data_router_status,
        "ready_for_exit_monitor_count": router_report.ready_for_exit_monitor_count,
    }


def evaluate_pre_entry_protection_gate(
    symbol: str,
    router_report: MarketDataRouterReport,
    *,
    fast_monitor: dict[str, Any] | None = None,
    stop_loss: float | None = None,
    target: float | None = None,
    open_positions: list[dict[str, Any]] | None = None,
    cfg: Any | None = None,
    live_flags: dict[str, Any] | None = None,
) -> dict[str, Any]:
    normalized = _symbol_key(symbol)
    readiness = next((row for row in router_report.symbols if row.symbol == normalized), None)
    blockers: list[str] = []
    warnings: list[str] = []

    live_flags = live_flags or {}
    trading_mode = str(getattr(cfg, "trading_mode", live_flags.get("trading_mode", "PAPER"))).upper()
    live_order_enabled = bool(getattr(cfg, "dhan_live_order_enabled", live_flags.get("live_order_enabled", False)))
    allow_live = bool(getattr(cfg, "allow_live_trading", live_flags.get("allow_live_trading", False)))
    if trading_mode != "PAPER" or live_order_enabled or allow_live:
        blockers.append("LIVE_PATH_NOT_ALLOWED")

    if not normalized:
        blockers.append("PROTECTION_SYMBOL_MISSING")
    elif readiness is None:
        blockers.append("SYMBOL_MARKET_DATA_NOT_READY")
    else:
        if not readiness.usable_for_entry:
            blockers.append(readiness.blocker or "ENTRY_MARKET_DATA_NOT_READY")
        if not readiness.usable_for_exit_monitor:
            blockers.append("EXIT_MONITOR_QUOTE_NOT_FRESH")
        if readiness.provider_disagreement:
            blockers.append(PRICE_DISAGREEMENT_BLOCK_ENTRY)
        warnings.extend(readiness.warnings)

    if _as_float(stop_loss) is None or _as_float(target) is None:
        blockers.append("SL_TARGET_NOT_READY")

    fast_monitor = fast_monitor or {}
    fast_status = str(fast_monitor.get("fast_monitor_status") or fast_monitor.get("status") or "NO_OPEN_POSITIONS").upper()
    if fast_status not in {"NO_OPEN_POSITIONS", "FAST_MONITOR_READY", "OK"} and fast_monitor.get("monitor_blocking_new_entries"):
        blockers.append("FAST_MONITOR_NOT_READY")

    for pos in open_positions or []:
        if isinstance(pos, dict) and str(pos.get("status", "")).upper() == "OPEN" and _symbol_key(pos.get("symbol")) == normalized:
            blockers.append("DUPLICATE_OPEN_POSITION")
            break

    return {
        "ok": not blockers,
        "status": "PROTECTION_READY" if not blockers else "PROTECTION_NOT_READY",
        "symbol": normalized,
        "blockers": list(dict.fromkeys(blockers)),
        "warnings": list(dict.fromkeys(warnings)),
        "selected_ltp_source": readiness.selected_ltp_source if readiness else None,
        "selected_candle_source": readiness.selected_candle_source if readiness else None,
        "usable_for_entry": bool(readiness and readiness.usable_for_entry),
        "usable_for_exit_monitor": bool(readiness and readiness.usable_for_exit_monitor),
        "next_safe_action": "PLACE_PAPER_ORDER" if not blockers else "BLOCK_PAPER_ORDER",
        "real_broker_order_path_called": False,
        "credentials_printed": False,
    }


def provider_health_to_dict(health: ProviderHealth) -> dict[str, Any]:
    return {
        "name": health.name,
        "kind": health.kind,
        "status": health.status,
        "last_success_at": health.last_success_at,
        "last_error": health.last_error,
        "enabled": health.enabled,
    }


def quote_to_dict(quote: MarketQuote | None) -> dict[str, Any] | None:
    if quote is None:
        return None
    return {
        "symbol": quote.symbol,
        "ltp": quote.ltp,
        "timestamp": _iso(quote.timestamp),
        "event_timestamp": _iso(quote.event_timestamp),
        "received_timestamp": _iso(quote.received_timestamp),
        "fetched_timestamp": _iso(quote.fetched_timestamp),
        "evidence_type": quote.evidence_type,
        "event_timestamp_ambiguous": quote.event_timestamp_ambiguous,
        "source": quote.source,
        "source_priority": quote.source_priority,
        "age_seconds": quote.age_seconds,
        "fresh": quote.fresh,
        "stale_reason": quote.stale_reason,
        "security_id": quote.security_id,
        "raw_provider_status": quote.raw_provider_status,
        "usable_for_entry": quote.usable_for_entry,
        "usable_for_exit_monitor": quote.usable_for_exit_monitor,
        "confidence": quote.confidence,
        "warnings": quote.warnings,
    }


def exit_quote_to_dict(quote: ExitQuote | None) -> dict[str, Any] | None:
    return quote.as_dict() if quote is not None else None


def candles_to_dict(candles: MarketCandleSet | None) -> dict[str, Any] | None:
    if candles is None:
        return None
    return {
        "symbol": candles.symbol,
        "candles": candles.candles,
        "latest_timestamp": _iso(candles.latest_timestamp),
        "source": candles.source,
        "age_seconds": candles.age_seconds,
        "fresh": candles.fresh,
        "stale_reason": candles.stale_reason,
        "required_count": candles.required_count,
        "usable_for_entry": candles.usable_for_entry,
        "warnings": candles.warnings,
    }


def symbol_readiness_to_dict(row: SymbolMarketReadiness) -> dict[str, Any]:
    ltp_age = row.quote.age_seconds if row.quote is not None else None
    candle_age = row.candles.age_seconds if row.candles is not None else None
    return {
        "symbol": row.symbol,
        "quote": quote_to_dict(row.quote),
        "exit_quote": exit_quote_to_dict(row.exit_quote),
        "candles": candles_to_dict(row.candles),
        "ltp_source": row.selected_ltp_source,
        "candle_source": row.selected_candle_source,
        "freshness": "FRESH" if row.usable_for_entry else "STALE_OR_PARTIAL",
        "stale_reason": row.blocker,
        "age_seconds": max([x for x in (ltp_age, candle_age) if x is not None], default=None),
        "mapping_status": "SECURITY_ID_PRESENT" if row.quote and row.quote.security_id else "SECURITY_ID_UNKNOWN",
        "blocker_lifecycle_status": "ACTIVE" if row.blocker else "RECOVERED",
        "ltp_fresh": row.ltp_fresh,
        "candle_fresh": row.candle_fresh,
        "candles_fresh": row.candles_fresh,
        "usable_for_entry": row.usable_for_entry,
        "usable_for_exit_monitor": row.usable_for_exit_monitor,
        "blocker": row.blocker,
        "warnings": row.warnings,
        "selected_ltp_source": row.selected_ltp_source,
        "selected_candle_source": row.selected_candle_source,
        "provider_disagreement": row.provider_disagreement,
        "consensus_status": row.consensus_status,
    }


def market_data_router_report_to_dict(report: MarketDataRouterReport) -> dict[str, Any]:
    return {
        "trading_date": report.trading_date,
        "generated_at": report.generated_at,
        "symbols_requested": report.symbols_requested,
        "ready_for_entry_count": report.ready_for_entry_count,
        "ready_for_exit_monitor_count": report.ready_for_exit_monitor_count,
        "stale_ltp_count": report.stale_ltp_count,
        "missing_ltp_count": report.missing_ltp_count,
        "fresh_ltp_count": report.fresh_ltp_count,
        "fresh_candle_count": report.fresh_candle_count,
        "stale_candle_count": report.stale_candle_count,
        "missing_candle_count": report.missing_candle_count,
        "provider_health": report.provider_health,
        "external_blockers": report.external_blockers,
        "warnings": report.warnings,
        "no_full_scan": report.no_full_scan,
        "data_router_status": report.data_router_status,
        "next_action": report.next_action,
        "provider_disagreement_count": report.provider_disagreement_count,
        "selected_ltp_sources": report.selected_ltp_sources,
        "selected_candle_sources": report.selected_candle_sources,
        "provider_reliability_scorecard": report.provider_reliability_scorecard,
        "provider_intelligence_summary": report.provider_intelligence_summary,
        "symbols": [symbol_readiness_to_dict(row) for row in report.symbols],
    }
