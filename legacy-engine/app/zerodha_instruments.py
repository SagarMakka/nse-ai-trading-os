from __future__ import annotations

import csv
import io
import os
import urllib.request
from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

from app.storage import read_json, write_json


IST = ZoneInfo("Asia/Kolkata")
KITE_API_BASE = "https://api.kite.trade"
ZERODHA_INSTRUMENTS_CACHE = "zerodha_instruments_nse_eq.json"


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _today_ist(now: datetime | None = None) -> str:
    return (now or _utc_now()).astimezone(IST).date().isoformat()


def _cfg_bool(cfg: Any | None, attr: str, env_name: str, default: bool) -> bool:
    value = getattr(cfg, attr, None) if cfg is not None else None
    if value is None:
        value = os.getenv(env_name, str(default))
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {"1", "true", "yes", "y", "on"}


def zerodha_market_data_enabled(cfg: Any | None = None) -> bool:
    return _cfg_bool(cfg, "zerodha_market_data_enabled", "ZERODHA_MARKET_DATA_ENABLED", False)


def normalize_zerodha_symbol(symbol: Any) -> str:
    text = str(symbol or "").strip().upper()
    if not text:
        return ""
    if ":" in text:
        exchange, tradingsymbol = text.split(":", 1)
        return f"{exchange.strip().upper()}:{tradingsymbol.strip().upper()}"
    return f"NSE:{text}"


def bare_symbol(symbol: Any) -> str:
    normalized = normalize_zerodha_symbol(symbol)
    return normalized.split(":", 1)[1] if ":" in normalized else normalized


def _http_get_text(url: str, *, headers: dict[str, str] | None = None, timeout: int = 20) -> str:
    request = urllib.request.Request(url, headers=headers or {})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read().decode("utf-8")


def parse_zerodha_instruments_csv(text: str) -> dict[str, dict[str, Any]]:
    rows: dict[str, dict[str, Any]] = {}
    reader = csv.DictReader(io.StringIO(text or ""))
    for row in reader:
        exchange = str(row.get("exchange") or "").strip().upper()
        instrument_type = str(row.get("instrument_type") or "").strip().upper()
        tradingsymbol = str(row.get("tradingsymbol") or "").strip().upper()
        if exchange != "NSE" or instrument_type != "EQ" or not tradingsymbol:
            continue
        token_raw = row.get("instrument_token")
        try:
            instrument_token = int(str(token_raw).strip())
        except Exception:
            continue
        key = f"NSE:{tradingsymbol}"
        rows[key] = {
            "exchange": "NSE",
            "tradingsymbol": tradingsymbol,
            "instrument_token": instrument_token,
            "name": row.get("name") or "",
            "segment": row.get("segment") or "",
            "instrument_type": "EQ",
        }
    return rows


def load_zerodha_instruments_cache() -> dict[str, Any]:
    cache = read_json(ZERODHA_INSTRUMENTS_CACHE, {}) or {}
    return cache if isinstance(cache, dict) else {}


def save_zerodha_instruments_cache(instruments: dict[str, dict[str, Any]], *, now: datetime | None = None) -> dict[str, Any]:
    now = now or _utc_now()
    payload = {
        "status": "ZERODHA_INSTRUMENTS_READY",
        "updated_at": now.isoformat(),
        "trading_date": _today_ist(now),
        "exchange": "NSE",
        "instrument_type": "EQ",
        "instrument_count": len(instruments),
        "instruments": instruments,
    }
    write_json(ZERODHA_INSTRUMENTS_CACHE, payload)
    return payload


def zerodha_instruments_cache_current(*, now: datetime | None = None) -> bool:
    cache = load_zerodha_instruments_cache()
    return bool(cache.get("trading_date") == _today_ist(now) and isinstance(cache.get("instruments"), dict))


def refresh_zerodha_instruments(
    cfg: Any | None = None,
    *,
    http_get: Any | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    if not zerodha_market_data_enabled(cfg):
        return {
            "status": "ZERODHA_DISABLED",
            "enabled": False,
            "instrument_count": 0,
            "cache_file": ZERODHA_INSTRUMENTS_CACHE,
        }
    http_get = http_get or _http_get_text
    try:
        text = http_get(f"{KITE_API_BASE}/instruments", headers={}, timeout=30)
        instruments = parse_zerodha_instruments_csv(text)
        if not instruments:
            return {
                "status": "ZERODHA_INSTRUMENTS_MISSING",
                "enabled": True,
                "instrument_count": 0,
                "cache_file": ZERODHA_INSTRUMENTS_CACHE,
            }
        payload = save_zerodha_instruments_cache(instruments, now=now)
        return {
            "status": "ZERODHA_INSTRUMENTS_READY",
            "enabled": True,
            "instrument_count": payload["instrument_count"],
            "cache_file": ZERODHA_INSTRUMENTS_CACHE,
            "trading_date": payload["trading_date"],
        }
    except Exception as exc:
        return {
            "status": "ZERODHA_PROVIDER_ERROR",
            "enabled": True,
            "instrument_count": 0,
            "cache_file": ZERODHA_INSTRUMENTS_CACHE,
            "error_type": type(exc).__name__,
        }


def lookup_zerodha_instrument(symbol: Any, *, cache: dict[str, Any] | None = None) -> dict[str, Any] | None:
    cache = cache if cache is not None else load_zerodha_instruments_cache()
    instruments = cache.get("instruments") if isinstance(cache.get("instruments"), dict) else {}
    key = normalize_zerodha_symbol(symbol)
    row = instruments.get(key)
    return row if isinstance(row, dict) else None


def lookup_zerodha_instrument_token(symbol: Any, *, cache: dict[str, Any] | None = None) -> int | None:
    row = lookup_zerodha_instrument(symbol, cache=cache)
    if not row:
        return None
    try:
        return int(row.get("instrument_token"))
    except Exception:
        return None


def bounded_zerodha_instrument_lookup(symbols: list[Any], *, cache: dict[str, Any] | None = None) -> dict[str, Any]:
    cache = cache if cache is not None else load_zerodha_instruments_cache()
    mapping: dict[str, int] = {}
    missing: list[str] = []
    for raw in symbols[:50]:
        symbol = bare_symbol(raw)
        token = lookup_zerodha_instrument_token(symbol, cache=cache)
        if token is None:
            missing.append(symbol)
        else:
            mapping[symbol] = token
    return {
        "status": "ZERODHA_INSTRUMENTS_READY" if not missing else "ZERODHA_INSTRUMENT_TOKEN_MISSING",
        "mapping": mapping,
        "missing": missing,
        "cache_current": bool(cache.get("trading_date") == _today_ist()),
        "bounded": True,
    }
