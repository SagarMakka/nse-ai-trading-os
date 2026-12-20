from __future__ import annotations

import csv
from datetime import datetime, timezone
from typing import Any

from app import storage
from app.storage import read_json, write_json
from app.universe_buckets import intraday_equity_rejection_reasons, valid_nse_eq_symbol
from app.symbol_ltp_freshness import evaluate_symbol_ltp_freshness

MASTER_PATH = storage.DATA / "dhan_api_scrip_master.csv"
_DEFAULT_MASTER_PATH = MASTER_PATH
_DEFAULT_MASTER_NAME = "dhan_api_scrip_master.csv"
UNIVERSE_CACHE_FILE = "dynamic_universe_cache.json"


def _get(row: dict[str, Any], names: list[str]) -> str:
    for name in names:
        if name in row:
            return str(row.get(name, "")).strip()
    return ""


def _as_float(value: str) -> float:
    try:
        return float(str(value).replace(",", ""))
    except Exception:
        return 0.0


def _is_tradable_symbol(symbol: str) -> bool:
    return valid_nse_eq_symbol(symbol)


def _read_master_rows() -> list[dict[str, Any]]:
    master_path = MASTER_PATH
    if master_path == _DEFAULT_MASTER_PATH:
        master_path = storage.get_state_root() / _DEFAULT_MASTER_NAME
    if not master_path.exists():
        return []
    with master_path.open(newline="", errors="ignore") as f:
        return list(csv.DictReader(f))


def _parse_ts(raw: Any) -> datetime | None:
    try:
        ts = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        return ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)
    except Exception:
        return None


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _market_date() -> str:
    try:
        from app.exchange_calendar import IST

        return datetime.now(IST).date().isoformat()
    except Exception:
        return datetime.now(timezone.utc).date().isoformat()


def load_cached_universe(cfg=None, max_age_seconds: int = 24 * 60 * 60) -> dict[str, Any]:
    cached = read_json(UNIVERSE_CACHE_FILE, {}) or {}
    if not isinstance(cached, dict) or not cached.get("symbols"):
        symbols = [str(s).upper() for s in getattr(cfg, "symbols", [])] if cfg is not None else []
        return {
            "source": "UNIVERSE_CACHE_MISSING",
            "cache_valid": False,
            "cache_failure_reason": "DATA_NOT_READY_UNIVERSE",
            "symbols": symbols,
            "meta": [{"symbol": s, "ltp_available": False, "data_freshness_status": "MISSING"} for s in symbols],
            "total_symbols_loaded": len(symbols),
            "stale_data_status": "STALE",
            "cache_age_seconds": None,
        }
    ts = _parse_ts(cached.get("timestamp"))
    age = max(0.0, (datetime.now(timezone.utc) - ts).total_seconds()) if ts else None
    valid = bool(ts and age is not None and age <= max_age_seconds and cached.get("market_date") == _market_date())
    out = dict(cached)
    out["cache_age_seconds"] = age
    out["cache_valid"] = bool(valid)
    out["cache_failure_reason"] = None if valid else "UNIVERSE_CACHE_STALE_OR_WRONG_DATE"
    return out


def save_universe_cache(universe: dict[str, Any], duration_ms: int, failure_reason: str | None = None) -> dict[str, Any]:
    payload = {
        **universe,
        "timestamp": _now_iso(),
        "market_date": _market_date(),
        "symbol_count": len(universe.get("symbols") or []),
        "evaluated_symbols": len(universe.get("meta") or []),
        "cache_valid": bool(universe.get("symbols")),
        "cache_failure_reason": failure_reason or universe.get("reason"),
        "build_duration_ms": duration_ms,
    }
    previous = read_json(UNIVERSE_CACHE_FILE, {}) or {}
    if isinstance(previous, dict) and previous.get("cache_valid"):
        payload["last_successful_cache_backup"] = {
            "timestamp": previous.get("timestamp"),
            "market_date": previous.get("market_date"),
            "symbol_count": previous.get("symbol_count"),
        }
    write_json(UNIVERSE_CACHE_FILE, payload)
    return payload


def resolve_dynamic_universe(cfg, min_symbols: int = 25, max_symbols: int = 100) -> dict[str, Any]:
    started = datetime.now(timezone.utc)
    scan_mode = str(getattr(cfg, "paper_scan_mode", "DYNAMIC_LIQUIDITY_RANKED")).upper()
    use_core_only = bool(getattr(cfg, "paper_scan_use_core_only", False))
    full_universe_enabled = bool(getattr(cfg, "paper_scan_full_universe_enabled", False))
    rate_safe = bool(getattr(cfg, "paper_scan_rate_safe", True))
    configured_min = int(getattr(cfg, "paper_scan_min_symbols", min_symbols) or min_symbols)
    configured_max = int(getattr(cfg, "paper_scan_max_symbols", max_symbols) or max_symbols)
    min_symbols = max(1, min(min_symbols, configured_min))
    max_symbols = max(min_symbols, min(max_symbols, configured_max))
    if full_universe_enabled and not rate_safe:
        max_symbols = max(max_symbols, configured_max)
    core_symbols = [str(s).upper() for s in (getattr(cfg, "paper_scan_core_symbols", None) or getattr(cfg, "data_warmup_core_symbols", None) or getattr(cfg, "symbols", []))]
    if use_core_only:
        max_symbols = min(max_symbols, int(getattr(cfg, "data_warmup_max_symbols_startup", len(core_symbols) or 6) or 6))
        min_symbols = min(min_symbols, max_symbols)
    rows = _read_master_rows()
    snapshots = read_json("market_snapshots.json", [])
    # Use most-recent known price per symbol, with that symbol's own timestamp,
    # so a fresh partial snapshot does not incorrectly mark older symbols fresh.
    latest_by_symbol: dict[str, dict[str, Any]] = {}
    now = datetime.now(timezone.utc)
    for snap in reversed(snapshots[-50:]):
        for sym, px in (snap.get("prices", {}) or {}).items():
            if px is None:
                continue
            key = str(sym).upper()
            if key not in latest_by_symbol:
                evidence = evaluate_symbol_ltp_freshness(key, snap, now=now, ttl_seconds=180)
                if evidence.get("event_timestamp_ambiguous") or not evidence.get("event_timestamp"):
                    continue
                latest_by_symbol[key] = {
                    "price": float(px),
                    "timestamp": _parse_ts(evidence.get("event_timestamp")),
                    "source": snap.get("source"),
                    "fresh": bool(evidence.get("fresh")),
                }

    candidates: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row in rows:
        exch = _get(row, ["SEM_EXM_EXCH_ID", "EXCH_ID", "exchange"]).upper()
        segment = _get(row, ["SEM_SEGMENT", "SEGMENT", "segment"]).upper()
        instrument = _get(row, ["SEM_INSTRUMENT_NAME", "INSTRUMENT_NAME", "INSTRUMENT"]).upper()
        sec_id = _get(row, ["SEM_SMST_SECURITY_ID", "SECURITY_ID", "securityId", "security_id"])
        symbol = _get(row, ["SEM_TRADING_SYMBOL", "TRADING_SYMBOL"]).upper().replace("-EQ", "").strip()
        if not symbol:
            symbol = _get(row, ["SEM_CUSTOM_SYMBOL", "CUSTOM_SYMBOL", "DISPLAY_NAME"]).upper().replace("-EQ", "").strip()

        if exch != "NSE":
            continue
        if segment and segment not in {"E", "EQ", "EQUITY"}:
            continue
        if instrument and instrument not in {"EQ", "EQUITY", "EQUITIES"}:
            continue
        if not sec_id.isdigit() or not symbol or symbol in seen:
            continue
        liquidity = _as_float(_get(row, ["SEM_TOT_TRADED_QTY", "TOT_TRADED_QTY", "VOLUME", "volume"]))
        latest = latest_by_symbol.get(symbol)
        ltp = latest.get("price") if latest else None
        ts = latest.get("timestamp") if latest else None
        if intraday_equity_rejection_reasons(symbol, row, ltp=ltp, min_price=20.0, require_security_id=True):
            continue
        seen.add(symbol)
        ltp_stale = bool(ltp is not None and not latest.get("fresh")) if latest else False
        candidates.append(
            {
                "symbol": symbol,
                "security_id": sec_id,
                "liquidity_score": liquidity,
                "ltp": ltp,
                "ltp_available": ltp is not None,
                "ltp_timestamp": ts.isoformat() if ts else None,
                "data_freshness_status": "STALE" if ltp_stale else "FRESH" if ltp is not None else "MISSING",
                "ltp_source": latest.get("source") if latest else None,
            }
        )

    if use_core_only and core_symbols:
        core_set = set(core_symbols)
        candidates = [row for row in candidates if row.get("symbol") in core_set]

    ranked = sorted(
        candidates,
        key=lambda r: (1 if r.get("ltp_available") else 0, float(r.get("liquidity_score", 0.0))),
        reverse=True,
    )
    selected = ranked[:max_symbols]
    if len(selected) < min_symbols and len(ranked) >= min_symbols:
        selected = ranked[:min_symbols]

    symbols = [r["symbol"] for r in selected]
    degraded = len(symbols) < min_symbols
    out = {
        "source": "NSE_EQ_DYNAMIC" if symbols else "SAFE_FALLBACK",
        "scan_mode": scan_mode,
        "data_mode": "CORE_ONLY" if use_core_only else "DYNAMIC_LIQUIDITY_RANKED",
        "scan_tiers": {
            "tier_0_core_symbols": core_symbols[:6],
            "tier_1_top_liquid_limit": min(max_symbols, 25),
            "tier_2_expanded_liquid_limit": max_symbols,
            "tier_3_full_universe_enabled": full_universe_enabled,
            "rate_safe": rate_safe,
        },
        "scan_status": "CORE_ONLY" if use_core_only else "RATE_SAFE_PARTIAL_SCAN" if rate_safe and not full_universe_enabled else "FULL_UNIVERSE_ENABLED",
        "core_symbols": core_symbols,
        "degraded_universe_mode": degraded,
        "reason": None if symbols else "NO_NSE_EQ_MAPPED_SYMBOLS",
        "symbols": symbols if symbols else [str(s).upper() for s in getattr(cfg, "symbols", [])],
        "meta": selected,
        "total_symbols_loaded": len(symbols if symbols else getattr(cfg, "symbols", [])),
        "stale_data_status": "STALE" if any(r.get("data_freshness_status") == "STALE" for r in selected) else "FRESH",
    }
    duration_ms = int((datetime.now(timezone.utc) - started).total_seconds() * 1000)
    out["build_duration_ms"] = duration_ms
    save_universe_cache(out, duration_ms, out.get("reason"))
    return out
