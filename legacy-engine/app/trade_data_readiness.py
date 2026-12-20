from __future__ import annotations

import os
import json
from datetime import datetime, time, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from app.candidate_normalizer import candidate_symbol, normalize_candidates
from app.instruments import find_security_ids
from app import storage
from app.candle_evidence import current_session_completed_candles
from app.symbol_ltp_freshness import evaluate_symbol_ltp_freshness

ROOT = Path(__file__).resolve().parents[1]
TRADE_DATA_MAX_JSON_BYTES = 2_000_000

IST = ZoneInfo("Asia/Kolkata")

TRADE_DATA_READY = "TRADE_DATA_READY"
FINAL30_TRADE_DATA_READY = "FINAL30_TRADE_DATA_READY"
FINAL30_DATA_PARTIAL = "FINAL30_DATA_PARTIAL"
FINAL30_NOT_TRADE_READY = "FINAL30_NOT_TRADE_READY"
FINAL30_TRADE_DATA_INSUFFICIENT = "FINAL30_TRADE_DATA_INSUFFICIENT"
NO_DATA_READY_CANDIDATES = "NO_DATA_READY_CANDIDATES"
MARKET_CANDLE_WARMUP = "MARKET_CANDLE_WARMUP"
SYMBOL_ILLIQUID_NO_CANDLES = "SYMBOL_ILLIQUID_NO_CANDLES"
STALE_CANDLE_CACHE = "STALE_CANDLE_CACHE"
HYDRATION_RETRY_PENDING = "HYDRATION_RETRY_PENDING"
REPLACEMENT_REQUIRED = "REPLACEMENT_REQUIRED"
API_BUDGET_BLOCKED = "API_BUDGET_BLOCKED"
STALE_LTP = "STALE_LTP"
NO_LTP = "NO_LTP"
SECURITY_ID_MAPPING_ERROR = "SECURITY_ID_MAPPING_ERROR"
DHAN_CANDLE_ENDPOINT_ERROR = "DHAN_CANDLE_ENDPOINT_ERROR"
SYMBOL_HYDRATION_RETRY_PENDING = "SYMBOL_HYDRATION_RETRY_PENDING"


def _read_json_snapshot(name: str, default: Any) -> Any:
    try:
        path = storage.DATA / name
        if not path.exists() or not path.is_file():
            return default
        if path.stat().st_size > TRADE_DATA_MAX_JSON_BYTES:
            return default
        return json.loads(path.read_text())
    except Exception:
        return default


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


def required_candle_count(cfg: Any | None = None) -> int:
    configured = getattr(cfg, "min_trade_ready_candle_count", None) or os.getenv("MIN_TRADE_READY_CANDLE_COUNT")
    return max(5, _as_int(configured, 5))


def min_trade_ready_final30(cfg: Any | None = None) -> int:
    configured = getattr(cfg, "min_trade_ready_final30", None) or os.getenv("MIN_TRADE_READY_FINAL30")
    return max(1, min(30, _as_int(configured, 20)))


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _today_ist() -> str:
    return _now_utc().astimezone(IST).date().isoformat()


def _parse_ts(raw: Any) -> datetime | None:
    if raw in {None, ""}:
        return None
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
    if not ts:
        return None
    return max(0, int((_now_utc() - ts.astimezone(timezone.utc)).total_seconds()))


def _is_today(ts: datetime | None) -> bool:
    return bool(ts and ts.astimezone(IST).date().isoformat() == _today_ist())


def _symbol_key(symbol: Any) -> str:
    return str(symbol or "").upper().strip()


def _ltp_lookup(symbols: list[str], *, ttl_seconds: int = 180) -> dict[str, dict[str, Any]]:
    wanted = {_symbol_key(s) for s in symbols if _symbol_key(s)}
    out: dict[str, dict[str, Any]] = {}
    cache = _read_json_snapshot("dhan_ltp_cache.json", {}) or {}
    if isinstance(cache, dict):
        prices = cache.get("prices") if isinstance(cache.get("prices"), dict) else {}
        for symbol in wanted:
            price = _as_float(prices.get(symbol))
            if price is not None:
                evidence = evaluate_symbol_ltp_freshness(
                    symbol,
                    cache,
                    now=_now_utc(),
                    ttl_seconds=ttl_seconds,
                )
                ts = _parse_ts(evidence.get("event_timestamp"))
                out[symbol] = {
                    "ltp": price,
                    "timestamp": ts,
                    "received_timestamp": _parse_ts(evidence.get("received_timestamp")),
                    "global_timestamp": _parse_ts(evidence.get("global_timestamp")),
                    "event_timestamp_source": evidence.get("event_timestamp_source"),
                    "event_timestamp_ambiguous": evidence.get("event_timestamp_ambiguous"),
                    "fresh": bool(evidence.get("fresh")),
                    "source": "dhan_ltp_cache",
                    "stale_reason": None if evidence.get("fresh") else evidence.get("reason"),
                }
    snapshots = _read_json_snapshot("market_snapshots.json", []) or []
    if isinstance(snapshots, list):
        for snap in snapshots[-200:]:
            if not isinstance(snap, dict):
                continue
            prices = snap.get("prices") if isinstance(snap.get("prices"), dict) else {}
            for symbol in wanted:
                price = _as_float(prices.get(symbol))
                if price is None:
                    continue
                evidence = evaluate_symbol_ltp_freshness(
                    symbol,
                    snap,
                    now=_now_utc(),
                    ttl_seconds=ttl_seconds,
                )
                ts = _parse_ts(evidence.get("event_timestamp"))
                current_ts = out.get(symbol, {}).get("timestamp")
                if current_ts is None or (ts is not None and ts > current_ts):
                    out[symbol] = {
                        "ltp": price,
                        "timestamp": ts,
                        "received_timestamp": _parse_ts(evidence.get("received_timestamp")),
                        "global_timestamp": _parse_ts(evidence.get("global_timestamp")),
                        "event_timestamp_source": evidence.get("event_timestamp_source"),
                        "event_timestamp_ambiguous": evidence.get("event_timestamp_ambiguous"),
                        "fresh": bool(evidence.get("fresh")),
                        "source": "market_snapshots",
                        "stale_reason": None if evidence.get("fresh") else evidence.get("reason"),
                    }
    return out


def _candle_timestamp(row: dict[str, Any], candle: dict[str, Any]) -> datetime | None:
    for key in ("timestamp", "time", "datetime", "start_time", "date"):
        ts = _parse_ts(candle.get(key))
        if ts:
            return ts
    return None


def _valid_current_day_candles(row: dict[str, Any]) -> tuple[int, datetime | None, str | None]:
    evidence = current_session_completed_candles(row, now=_now_utc())
    if evidence["count"] == 0 and evidence["malformed"]:
        return 0, evidence["latest_event_time"], DHAN_CANDLE_ENDPOINT_ERROR
    return evidence["count"], evidence["latest_event_time"], None


def _complete_five_minute_candles_now() -> int:
    now = _now_utc().astimezone(IST)
    session_start = datetime.combine(now.date(), time(9, 15), tzinfo=IST)
    if now <= session_start:
        return 0
    return max(0, int((now - session_start).total_seconds() // 300))


def market_candle_warmup(required: int) -> dict[str, Any]:
    complete = _complete_five_minute_candles_now()
    return {
        "status": MARKET_CANDLE_WARMUP if complete < required else "MARKET_CANDLE_WARMUP_COMPLETE",
        "complete_5m_candles": complete,
        "required_candles": required,
        "warmup_active": complete < required,
    }


def _seed_security_id_map(seed_map: dict[str, Any] | None) -> dict[str, str]:
    if not isinstance(seed_map, dict):
        return {}
    out: dict[str, str] = {}
    for key, value in seed_map.items():
        symbol = _symbol_key(key)
        security_id = str(value or "").strip()
        if symbol and security_id:
            out[symbol] = security_id
    return out


def _security_id_map(
    symbols: list[str],
    *,
    seed_map: dict[str, Any] | None = None,
    allow_lookup: bool = True,
) -> dict[str, str]:
    resolved = _seed_security_id_map(seed_map)
    missing = [symbol for symbol in symbols if symbol and symbol not in resolved]
    if not allow_lookup or not missing:
        return resolved
    try:
        lookup = find_security_ids(missing).get("mapping") or {}
    except Exception:
        lookup = {}
    resolved.update({str(k).upper(): str(v) for k, v in lookup.items() if str(v or "").strip()})
    return resolved


def _value(obj: Any, name: str, default: Any = None) -> Any:
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


def _router_rows(router_report: Any | None) -> dict[str, Any]:
    if router_report is None:
        return {}
    rows = _value(router_report, "symbols", []) or []
    out: dict[str, Any] = {}
    for row in rows:
        symbol = _symbol_key(_value(row, "symbol"))
        if symbol:
            out[symbol] = row
    return out


def symbol_trade_data_readiness(
    symbol: str,
    cfg: Any | None = None,
    *,
    ltp_lookup: dict[str, dict[str, Any]] | None = None,
    security_map: dict[str, str] | None = None,
    ignore_missing_security_id: bool = False,
    router_readiness: Any | None = None,
) -> dict[str, Any]:
    required = required_candle_count(cfg)
    ltp_ttl = max(30, _as_int(getattr(cfg, "trade_ready_ltp_ttl_seconds", None) or os.getenv("TRADE_READY_LTP_TTL_SECONDS"), 180))
    candle_ttl = max(300, _as_int(getattr(cfg, "trade_ready_candle_ttl_seconds", None) or os.getenv("TRADE_READY_CANDLE_TTL_SECONDS"), 1800))
    symbol = _symbol_key(candidate_symbol(symbol) or symbol)
    ltp_lookup = ltp_lookup if ltp_lookup is not None else ({} if router_readiness is not None else _ltp_lookup([symbol], ttl_seconds=ltp_ttl))
    security_map = security_map if security_map is not None else _security_id_map([symbol])
    security_id = security_map.get(symbol)
    router_quote = _value(router_readiness, "quote", None) if router_readiness is not None else None
    router_candles = _value(router_readiness, "candles", None) if router_readiness is not None else None
    provider_disagreement = bool(_value(router_readiness, "provider_disagreement", False)) if router_readiness is not None else False
    if router_quote is not None:
        ltp_value = _as_float(_value(router_quote, "ltp"))
        ltp_ts = _parse_ts(_value(router_quote, "timestamp"))
        ltp_age = _value(router_quote, "age_seconds")
        if ltp_age is None:
            ltp_age = _age_seconds(ltp_ts)
        ltp_fresh = bool(_value(router_readiness, "ltp_fresh", False) or _value(router_quote, "fresh", False))
        if not security_id:
            quote_security = str(_value(router_quote, "security_id") or "").strip()
            security_id = quote_security or None
    else:
        ltp = ltp_lookup.get(symbol, {})
        ltp_value = ltp.get("ltp")
        ltp_ts = ltp.get("timestamp")
        ltp_age = _age_seconds(ltp_ts)
        ltp_fresh = bool(
            ltp.get("ltp") is not None
            and ltp.get("fresh")
            and ltp_age is not None
            and ltp_age <= ltp_ttl
        )

    if router_candles is not None:
        candle_rows = _value(router_candles, "candles", []) or []
        candle_count = len(candle_rows) if isinstance(candle_rows, list) else 0
        candle_ts = _parse_ts(_value(router_candles, "latest_timestamp") or _value(router_candles, "timestamp"))
        candle_age = _value(router_candles, "age_seconds")
        if candle_age is None:
            candle_age = _age_seconds(candle_ts)
        candle_fresh = bool(_value(router_readiness, "candles_fresh", False) or _value(router_candles, "fresh", False))
        candle_error = None
        stale_reason = str(_value(router_candles, "stale_reason") or _value(router_readiness, "blocker") or "")
        if stale_reason in {DHAN_CANDLE_ENDPOINT_ERROR, "CANDLE_PROVIDER_ERROR"}:
            candle_error = DHAN_CANDLE_ENDPOINT_ERROR
    else:
        from app.strategy_candle_data import load_strategy_candle_cache

        candles = load_strategy_candle_cache(
            [symbol], interval=getattr(cfg, "candle_interval", None) or "1minute"
        )
        row = candles.get(symbol)
        candle_count = 0
        candle_ts: datetime | None = None
        candle_error: str | None = None
        if isinstance(row, dict):
            candle_count, candle_ts, candle_error = _valid_current_day_candles(row)
        candle_age = _age_seconds(candle_ts)
        candle_fresh = bool(candle_count >= required and candle_age is not None and candle_age <= candle_ttl)

    reason: str | None = None
    security_warning = None
    if not security_id and ignore_missing_security_id:
        security_warning = "SECURITY_ID_MAPPING_MISSING_BOUNDED_DIAGNOSTIC"
    if not security_id and not ignore_missing_security_id:
        reason = SECURITY_ID_MAPPING_ERROR
    elif ltp_value is None:
        reason = NO_LTP
    elif provider_disagreement:
        reason = "PROVIDER_PRICE_DISAGREEMENT"
    elif not ltp_fresh:
        reason = STALE_LTP
    elif candle_error:
        reason = candle_error
    elif candle_count < required:
        warmup = market_candle_warmup(required)
        if warmup["warmup_active"]:
            reason = MARKET_CANDLE_WARMUP
        elif candle_count == 0:
            reason = SYMBOL_ILLIQUID_NO_CANDLES
        else:
            reason = SYMBOL_HYDRATION_RETRY_PENDING
    elif not candle_fresh:
        reason = STALE_CANDLE_CACHE

    hydration_status = "READY" if reason is None else None
    if reason in {MARKET_CANDLE_WARMUP, SYMBOL_ILLIQUID_NO_CANDLES, STALE_CANDLE_CACHE, DHAN_CANDLE_ENDPOINT_ERROR, SYMBOL_HYDRATION_RETRY_PENDING}:
        hydration_status = HYDRATION_RETRY_PENDING
    elif reason == SECURITY_ID_MAPPING_ERROR:
        hydration_status = SECURITY_ID_MAPPING_ERROR
    elif reason in {NO_LTP, STALE_LTP}:
        hydration_status = "LTP_REFRESH_REQUIRED"
    status = TRADE_DATA_READY if reason is None else reason
    return {
        "symbol": symbol,
        "status": status,
        "reason": reason,
        "hydration_status": hydration_status,
        "trade_data_ready": reason is None,
        "fresh_ltp": ltp_fresh,
        "fresh_candle": candle_fresh,
        "ltp": ltp_value,
        "ltp_timestamp": ltp_ts.isoformat() if isinstance(ltp_ts, datetime) else None,
        "ltp_age_seconds": ltp_age,
        "ltp_source": _value(router_readiness, "selected_ltp_source", None) if router_readiness is not None else (ltp_lookup.get(symbol, {}) or {}).get("source"),
        "ltp_stale_reason": (
            _value(router_quote, "stale_reason", None)
            if router_readiness is not None and router_quote is not None
            else (ltp_lookup.get(symbol, {}) or {}).get("stale_reason")
        ),
        "ltp_global_timestamp": (
            (ltp_lookup.get(symbol, {}) or {}).get("global_timestamp").isoformat()
            if router_readiness is None and hasattr((ltp_lookup.get(symbol, {}) or {}).get("global_timestamp"), "isoformat")
            else None
        ),
        "candle_count": candle_count,
        "required_candle_count": required,
        "candle_timestamp": candle_ts.isoformat() if isinstance(candle_ts, datetime) else None,
        "candle_age_seconds": candle_age,
        "candle_source": _value(router_readiness, "selected_candle_source", None) if router_readiness is not None else "dhan_candle_cache",
        "provider_disagreement": provider_disagreement,
        "security_id": security_id,
        "security_id_present": bool(security_id),
        "security_id_warning": security_warning,
        "next_safe_action": "HYDRATE_OR_REPLACE_SYMBOL" if reason else "EVALUATE_SYMBOL",
    }


def final30_trade_data_status(
    symbols: list[Any],
    cfg: Any | None = None,
    *,
    security_map: dict[str, Any] | None = None,
    allow_security_lookup: bool = True,
    ignore_missing_security_id: bool = False,
    router_report: Any | None = None,
) -> dict[str, Any]:
    normalized: list[str] = []
    for row in normalize_candidates(symbols):
        symbol = candidate_symbol(row)
        if symbol and symbol not in normalized:
            normalized.append(symbol)
    if router_report is None and normalized:
        try:
            from app.market_data_router import CacheMarketDataProvider, create_default_market_data_router

            class ReadOnlyTradeDataConfig:
                provider_intelligence_enabled = False

                def __init__(self, base: Any | None) -> None:
                    self._base = base

                def __getattr__(self, name: str) -> Any:
                    if self._base is None:
                        raise AttributeError(name)
                    return getattr(self._base, name)

            router_report = create_default_market_data_router(
                ReadOnlyTradeDataConfig(cfg),
                providers=[CacheMarketDataProvider()],
            ).build_report(normalized)
        except Exception:
            router_report = None
    router_by_symbol = _router_rows(router_report)
    ltp_ttl = max(30, _as_int(getattr(cfg, "trade_ready_ltp_ttl_seconds", None) or os.getenv("TRADE_READY_LTP_TTL_SECONDS"), 180))
    ltp = {} if router_by_symbol else _ltp_lookup(normalized, ttl_seconds=ltp_ttl)
    security_map = _security_id_map(
        normalized,
        seed_map=security_map,
        allow_lookup=allow_security_lookup,
    )
    rows = [
        symbol_trade_data_readiness(
            symbol,
            cfg,
            ltp_lookup=ltp,
            security_map=security_map,
            ignore_missing_security_id=ignore_missing_security_id,
            router_readiness=router_by_symbol.get(symbol),
        )
        for symbol in normalized
    ]
    ready = [row for row in rows if row.get("trade_data_ready")]
    bad = [row for row in rows if not row.get("trade_data_ready")]
    minimum = min_trade_ready_final30(cfg)
    router_ready_for_entry = _as_int(_value(router_report, "ready_for_entry_count") if router_report is not None else 0)
    effective_ready_count = max(len(ready), router_ready_for_entry)
    if effective_ready_count >= minimum:
        status = FINAL30_TRADE_DATA_READY
        blocker = None
    elif effective_ready_count == 0:
        status = FINAL30_NOT_TRADE_READY
        blocker = NO_DATA_READY_CANDIDATES
    else:
        status = FINAL30_DATA_PARTIAL
        blocker = FINAL30_TRADE_DATA_INSUFFICIENT
    summary: dict[str, int] = {}
    for row in bad:
        reason = str(row.get("reason") or "UNKNOWN_DATA_FAILURE")
        summary[reason] = summary.get(reason, 0) + 1
    missing_security_ids = [symbol for symbol in normalized if symbol not in security_map]
    warnings: list[str] = []
    if missing_security_ids and not allow_security_lookup:
        warnings.append(
            "SECURITY_ID_MAPPING_MISSING_BOUNDED_DIAGNOSTIC:"
            + ",".join(missing_security_ids[:10])
        )
    hydration_pending = [
        row["symbol"]
        for row in bad
        if row.get("hydration_status") == HYDRATION_RETRY_PENDING
    ]
    replacement_required = [
        row["symbol"]
        for row in bad
        if row.get("hydration_status") == REPLACEMENT_REQUIRED
    ]
    return {
        "final30_trade_data_status": status,
        "exact_blocker": blocker,
        "final30_count": len(normalized),
        "trade_data_ready_count": effective_ready_count,
        "trade_data_ready_count_from_symbol_rows": len(ready),
        "router_ready_for_entry_count": router_ready_for_entry,
        "min_trade_ready_final30": minimum,
        "required_candle_count": required_candle_count(cfg),
        "ready_symbols": [row["symbol"] for row in ready],
        "bad_symbols": bad[:30],
        "bad_symbol_count": len(bad),
        "missing_candle_count": sum(1 for row in bad if _as_int(row.get("candle_count")) < _as_int(row.get("required_candle_count"))),
        "stale_ltp_count": summary.get(STALE_LTP, 0),
        "stale_candle_count": summary.get(STALE_CANDLE_CACHE, 0),
        "hydration_pending_count": len(hydration_pending),
        "hydration_pending_symbols": hydration_pending,
        "replacement_required_count": len(replacement_required),
        "replacement_required_symbols": replacement_required,
        "security_id_present_count": len(normalized) - len(missing_security_ids),
        "missing_security_id_symbols": missing_security_ids,
        "security_id_lookup_mode": "LOOKUP_ENABLED" if allow_security_lookup else "BOUNDED_CACHE_ONLY",
        "warnings": warnings,
        "failure_summary": summary,
        "market_candle_warmup": market_candle_warmup(required_candle_count(cfg)),
        "market_data_router": {
            "data_router_status": _value(router_report, "data_router_status") if router_report is not None else None,
            "ready_for_entry_count": _value(router_report, "ready_for_entry_count") if router_report is not None else None,
            "ready_for_exit_monitor_count": _value(router_report, "ready_for_exit_monitor_count") if router_report is not None else None,
            "fresh_ltp_count": _value(router_report, "fresh_ltp_count") if router_report is not None else None,
            "stale_ltp_count": _value(router_report, "stale_ltp_count") if router_report is not None else None,
            "missing_ltp_count": _value(router_report, "missing_ltp_count") if router_report is not None else None,
            "fresh_candle_count": _value(router_report, "fresh_candle_count") if router_report is not None else None,
            "stale_candle_count": _value(router_report, "stale_candle_count") if router_report is not None else None,
            "missing_candle_count": _value(router_report, "missing_candle_count") if router_report is not None else None,
            "provider_disagreement_count": _value(router_report, "provider_disagreement_count") if router_report is not None else None,
            "selected_ltp_sources": _value(router_report, "selected_ltp_sources", {}) if router_report is not None else {},
            "selected_candle_sources": _value(router_report, "selected_candle_sources", {}) if router_report is not None else {},
            "external_blockers": _value(router_report, "external_blockers", []) if router_report is not None else [],
            "no_full_scan": _value(router_report, "no_full_scan", True) if router_report is not None else True,
            "next_action": _value(router_report, "next_action") if router_report is not None else None,
            "provider_reliability_scorecard": _value(router_report, "provider_reliability_scorecard", {}) if router_report is not None else {},
        },
        "next_safe_action": "EVALUATE_DATA_READY_SYMBOLS" if blocker is None else "RUN_FINAL30_HYDRATION_OR_REPLACEMENT",
        "next_data_action": (
            _value(router_report, "next_action")
            if router_report is not None
            and _value(router_report, "next_action")
            and bad
            else "EVALUATE_DATA_READY_SYMBOLS"
            if blocker is None
            else "RUN_FINAL30_HYDRATION_OR_REPLACEMENT"
        ),
    }
