"""Read current-session strategy candles from the canonical plane first.

The canonical SQLite store remains authoritative.  The existing Dhan candle
JSON remains a fallback for symbols for which the plane has no completed bar;
it is never allowed to replace or supplement a symbol's canonical session
bars.  This module is deliberately read-only and does not initialize SQLite
or call a provider.
"""

from __future__ import annotations

import json
import sqlite3
import time
from datetime import datetime, time as datetime_time, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from app.candidate_normalizer import candidate_symbol
from app.candle_evidence import candle_evidence, normalize_interval, parse_candle_time
from app.canonical_market_data_plane import (
    CANDLE_COMPLETE,
    CANDLE_COMPLETE_NO_TRADES,
    CanonicalMarketDataStore,
)
from app.nse_time import MARKET_CLOSE, MARKET_OPEN
from app.storage import read_json

IST = ZoneInfo("Asia/Kolkata")
_CANONICAL_SYMBOL_LIMIT = 450
_MAX_BARS_BY_INTERVAL = {"1minute": 390, "5minute": 80}
STRATEGY_MIN_COMPLETED_CANDLES = 5
_COMPLETED_STATES = (CANDLE_COMPLETE, CANDLE_COMPLETE_NO_TRADES)


def _symbol(value: Any) -> str:
    normalized = candidate_symbol(value) if isinstance(value, dict) else candidate_symbol(str(value or ""))
    return str(normalized or value or "").upper().replace("-EQ", "").strip()


def _session_bounds(now: datetime) -> tuple[str, str, str]:
    local = now.astimezone(IST)
    day = local.date()
    start = datetime.combine(day, datetime_time.min, tzinfo=IST).astimezone(timezone.utc)
    end = datetime.combine(day + timedelta(days=1), datetime_time.min, tzinfo=IST).astimezone(timezone.utc)
    return day.isoformat(), start.isoformat(), end.isoformat()


def _table_for_interval(interval: str) -> str | None:
    return {"1minute": "candles_1m", "5minute": "candles_5m"}.get(interval)


def _regular_session_candle(evidence: Any) -> bool:
    """Accept only interval-start candles fully contained in the NSE session."""
    event_time = getattr(evidence, "event_time", None)
    bar_end_time = getattr(evidence, "bar_end_time", None)
    if event_time is None or bar_end_time is None:
        return False
    local_start = event_time.astimezone(IST)
    local_end = bar_end_time.astimezone(IST)
    return (
        local_start.date() == local_end.date()
        and MARKET_OPEN <= local_start.time().replace(tzinfo=None) < MARKET_CLOSE
        and local_end.time().replace(tzinfo=None) <= MARKET_CLOSE
    )


def _canonical_current_session(
    symbols: list[str], *, interval: str, now: datetime
) -> tuple[dict[str, list[dict[str, Any]]], int, float, str | None, bool]:
    """Read a bounded session slice without schema/WAL initialization.

    The final bool distinguishes an absent canonical DB (fallback is allowed)
    from a present but unreadable DB (fail closed; do not mask the fault with a
    potentially stale cache).
    """
    table = _table_for_interval(interval)
    if table is None or not symbols:
        return {}, 0, 0.0, None, False
    path = CanonicalMarketDataStore().path
    try:
        path.stat()
    except FileNotFoundError:
        sidecars = (Path(f"{path}-wal"), Path(f"{path}-shm"))
        if any(sidecar.exists() for sidecar in sidecars):
            return {}, 0, 0.0, "DATABASE_SIDECAR_WITHOUT_MAIN_FILE", True
        return {}, 0, 0.0, None, False
    except OSError as exc:
        return {}, 0, 0.0, type(exc).__name__, True

    trading_date, start, end = _session_bounds(now)
    placeholders = ",".join("?" for _ in symbols)
    limit = _MAX_BARS_BY_INTERVAL[interval]
    query = (
        "WITH ranked AS ("
        f"SELECT symbol, bucket_start, open, high, low, close, volume, tick_count, "
        f"provider_provenance, completion_state, data_quality_state, "
        "ROW_NUMBER() OVER (PARTITION BY symbol ORDER BY bucket_start DESC) AS row_rank "
        f"FROM {table} WHERE symbol IN ({placeholders}) AND bucket_start >= ? "
        "AND bucket_start < ? AND completion_state IN (?, ?)"
        ") SELECT symbol, bucket_start, open, high, low, close, volume, tick_count, "
        "provider_provenance, completion_state, data_quality_state FROM ranked "
        "WHERE row_rank <= ? ORDER BY symbol ASC, bucket_start DESC"
    )
    started = time.perf_counter()
    rows_by_symbol: dict[str, list[dict[str, Any]]] = {}
    rows_read = 0
    try:
        uri = path.resolve().as_uri() + "?mode=ro"
        with sqlite3.connect(uri, uri=True, timeout=0.15) as conn:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA query_only=ON")
            rows = conn.execute(
                query,
                (*symbols, start, end, *_COMPLETED_STATES, limit),
            ).fetchall()
        for row in rows:
            rows_read += 1
            symbol = _symbol(row["symbol"])
            if not symbol:
                continue
            bucket = str(row["bucket_start"] or "")
            candle = {
                "symbol": symbol,
                "timestamp": bucket,
                "event_time": bucket,
                "interval": interval,
                "open": row["open"],
                "high": row["high"],
                "low": row["low"],
                "close": row["close"],
                "volume": row["volume"],
                "tick_count": row["tick_count"],
                "provider_provenance": json.loads(row["provider_provenance"] or "[]"),
                "completion_state": row["completion_state"],
                "data_quality_state": row["data_quality_state"],
                "source": "CANONICAL_MARKET_DATA_PLANE",
                "trading_date": trading_date,
            }
            # Validate timestamp, interval, current date, close, and bar end
            # here so invalid canonical evidence cannot suppress a valid cache
            # fallback for that symbol.
            evidence = candle_evidence(candle, interval=interval, now=now)
            try:
                close = float(candle.get("close"))
            except (TypeError, ValueError):
                continue
            if (
                close <= 0
                or evidence.freshness_reason != "COMPLETED_BAR"
                or not _regular_session_candle(evidence)
            ):
                continue
            bucket_rows = rows_by_symbol.setdefault(symbol, [])
            if len(bucket_rows) < limit:
                bucket_rows.append({**candle, **evidence.as_dict()})
        for symbol, candles in rows_by_symbol.items():
            candles.sort(key=lambda row: parse_candle_time(row.get("event_time")) or datetime.min.replace(tzinfo=timezone.utc))
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        return rows_by_symbol, rows_read, elapsed_ms, None, True
    except (sqlite3.Error, OSError, ValueError, TypeError) as exc:
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        return {}, rows_read, elapsed_ms, type(exc).__name__, True


def _cache_row(cache: Any, symbol: str) -> dict[str, Any] | None:
    if not isinstance(cache, dict):
        return None
    nested = cache.get("candles") if isinstance(cache.get("candles"), dict) else cache
    for key, value in nested.items():
        if _symbol(key) == symbol and isinstance(value, dict):
            return value
    return None


def _valid_cache_fallback(row: dict[str, Any] | None, *, interval: str, now: datetime) -> dict[str, Any] | None:
    if not isinstance(row, dict):
        return None
    raw = row.get("candles") if isinstance(row.get("candles"), list) else []
    accepted: list[dict[str, Any]] = []
    seen: set[datetime] = set()
    for candle in raw:
        if not isinstance(candle, dict):
            continue
        completion_state = str(candle.get("completion_state") or candle.get("data_quality_state") or "").upper()
        if completion_state and completion_state not in {CANDLE_COMPLETE, CANDLE_COMPLETE_NO_TRADES}:
            continue
        if candle.get("completed") is False or candle.get("is_complete") is False:
            continue
        actual_interval = normalize_interval(candle.get("interval") or row.get("interval"))
        if actual_interval != interval:
            continue
        evidence = candle_evidence(candle, row, interval=actual_interval, now=now)
        if (
            evidence.freshness_reason != "COMPLETED_BAR"
            or evidence.trading_date != now.astimezone(IST).date().isoformat()
            or not _regular_session_candle(evidence)
        ):
            continue
        if evidence.event_time in seen:
            continue
        try:
            if float(candle.get("close")) <= 0:
                continue
        except (TypeError, ValueError):
            continue
        seen.add(evidence.event_time)
        accepted.append({**candle, **evidence.as_dict()})
    accepted.sort(key=lambda item: parse_candle_time(item.get("event_time")) or datetime.min.replace(tzinfo=timezone.utc))
    if not accepted:
        return None
    return {**row, "interval": interval, "candles": accepted[-_MAX_BARS_BY_INTERVAL[interval]:]}


def load_strategy_candle_cache(
    symbols: list[Any],
    *,
    interval: str = "5minute",
    now: datetime | None = None,
    fallback_cache: dict[str, Any] | None = None,
) -> dict[str, dict[str, Any]]:
    """Return completed current-session candle envelopes for existing readers.

    Canonical bars win per symbol. Cache bars are used only if the canonical
    store is absent or has no valid current-session bars for that symbol. A
    present but unreadable canonical store fails closed rather than allowing
    cache data to hide a storage fault.
    """
    normalized_interval = normalize_interval(interval)
    if normalized_interval not in _MAX_BARS_BY_INTERVAL:
        return {}
    observed = now or datetime.now(timezone.utc)
    if observed.tzinfo is None:
        observed = observed.replace(tzinfo=timezone.utc)
    observed = observed.astimezone(timezone.utc)
    requested: list[str] = []
    seen: set[str] = set()
    for value in symbols:
        symbol = _symbol(value)
        if symbol and symbol not in seen:
            seen.add(symbol)
            requested.append(symbol)
    if not requested:
        return {}

    canonical: dict[str, list[dict[str, Any]]] = {}
    database_present = False
    for offset in range(0, len(requested), _CANONICAL_SYMBOL_LIMIT):
        canonical_symbols = requested[offset : offset + _CANONICAL_SYMBOL_LIMIT]
        rows, _rows_read, _elapsed_ms, error, present = _canonical_current_session(
            canonical_symbols, interval=normalized_interval, now=observed
        )
        database_present = database_present or present
        if present and error:
            return {}
        canonical.update(rows)
    result: dict[str, dict[str, Any]] = {}
    missing_canonical: list[str] = []
    for symbol in requested:
        rows = canonical.get(symbol)
        if rows:
            result[symbol] = {
                "symbol": symbol,
                "source": "CANONICAL_MARKET_DATA_PLANE",
                "interval": normalized_interval,
                "trading_date": observed.astimezone(IST).date().isoformat(),
                "candles": rows,
            }
        else:
            missing_canonical.append(symbol)
    if missing_canonical and fallback_cache is None:
        fallback_cache = read_json("dhan_candle_cache.json", {}) or {}
    for symbol in missing_canonical:
        fallback = _valid_cache_fallback(_cache_row(fallback_cache, symbol), interval=normalized_interval, now=observed)
        if fallback:
            result[symbol] = fallback
    return result


def canonical_candle_read_diagnostics(
    symbols: list[Any], *, interval: str = "5minute", now: datetime | None = None
) -> dict[str, Any]:
    """Candidate/test-only timing facts for the canonical read primitive."""
    normalized_interval = normalize_interval(interval)
    observed = now or datetime.now(timezone.utc)
    if observed.tzinfo is None:
        observed = observed.replace(tzinfo=timezone.utc)
    requested = list(dict.fromkeys(_symbol(value) for value in symbols if _symbol(value)))[:_CANONICAL_SYMBOL_LIMIT]
    if normalized_interval not in _MAX_BARS_BY_INTERVAL or not requested:
        return {"status": "NO_QUERY", "rows_read": 0, "query_latency_ms": 0.0}
    _rows, rows_read, elapsed_ms, error, present = _canonical_current_session(
        requested, interval=normalized_interval, now=observed.astimezone(timezone.utc)
    )
    return {
        "status": "ERROR" if error else "CANONICAL" if present else "UNAVAILABLE",
        "rows_read": rows_read,
        "query_latency_ms": round(elapsed_ms, 3),
        "error": error,
    }


def strategy_candle_progress(
    symbols: list[Any],
    *,
    interval: str,
    minimum_symbols: int,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Measure the unchanged strategy candle prerequisite from its real source.

    The progress count is the candle count available to the required-th
    trade-ready symbol, so it reaches N/5 only when the existing minimum
    number of symbols can each be evaluated with N valid strategy bars.
    """
    from app.candle_evidence import current_session_completed_candles

    requested = list(dict.fromkeys(_symbol(value) for value in symbols if _symbol(value)))
    required_symbols = max(1, int(minimum_symbols or 1))
    rows = load_strategy_candle_cache(requested, interval=interval, now=now)
    counts: list[int] = []
    for symbol in requested:
        envelope = rows.get(symbol)
        evidence = current_session_completed_candles(envelope, now=now)
        valid_ohlc = 0
        for candle in evidence.get("candles") or []:
            try:
                if all(float(candle.get(key) or 0) > 0 for key in ("open", "high", "low", "close")):
                    valid_ohlc += 1
            except (TypeError, ValueError):
                continue
        counts.append(valid_ohlc)
    counts.sort(reverse=True)
    progress = counts[required_symbols - 1] if len(counts) >= required_symbols else 0
    ready_symbols = sum(1 for count in counts if count >= STRATEGY_MIN_COMPLETED_CANDLES)
    return {
        "interval": normalize_interval(interval),
        "current_valid_candles": min(progress, STRATEGY_MIN_COMPLETED_CANDLES),
        "required_candles": STRATEGY_MIN_COMPLETED_CANDLES,
        "trade_ready_symbols": ready_symbols,
        "minimum_trade_ready_symbols": required_symbols,
        "strategy_data_eligible": (
            len(counts) >= required_symbols
            and progress >= STRATEGY_MIN_COMPLETED_CANDLES
        ),
    }
