#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import load_config
from app.candle_evidence import current_session_completed_candles
from app.dhan_market_data import data_status, get_dhan_ltp_snapshot
from app.exchange_calendar import calendar_status, should_skip_provider
from app.storage import read_json, write_json
from app.universe import resolve_dynamic_universe


def _fresh_candle_count(symbols: list[str]) -> int:
    cache = read_json("dhan_candle_cache.json", {}) or {}
    count = 0
    for symbol in symbols:
        row = cache.get(symbol) if isinstance(cache, dict) else None
        if current_session_completed_candles(row)["count"] >= 5:
            count += 1
    return count


def run_canary(max_symbols: int) -> dict:
    write_json("mode_state.json", {"TRADING_MODE": "PAPER"})
    cfg = load_config()
    cal = calendar_status(getattr(cfg, "dhan_exchange_segment", "NSE_EQ"))
    if should_skip_provider(cal):
        out = {
            "market_status": cal.get("calendar_status"),
            "dhan_request_attempted": False,
            "symbols_checked": 0,
            "fresh_ltp_count": 0,
            "fresh_candle_count": 0,
            "provider_status": None,
            "cooldown_status": "NOT_CHECKED_MARKET_CLOSED",
            "final_verdict": "WAIT_FOR_MARKET_OPEN",
        }
        write_json("market_open_canary_last.json", out)
        return out
    status = data_status(cfg)
    if status.get("cooldown_active"):
        out = {
            "market_status": cal.get("calendar_status"),
            "dhan_request_attempted": False,
            "symbols_checked": 0,
            "fresh_ltp_count": 0,
            "fresh_candle_count": 0,
            "provider_status": status.get("provider_status"),
            "cooldown_status": "PROVIDER_COOLDOWN_ACTIVE",
            "final_verdict": "PROVIDER_COOLDOWN_ACTIVE",
        }
        write_json("market_open_canary_last.json", out)
        return out
    universe = resolve_dynamic_universe(cfg, min_symbols=min(max_symbols, 10), max_symbols=max_symbols)
    symbols = [str(s).upper() for s in (universe.get("symbols") or cfg.symbols)[:max_symbols]]
    snap = get_dhan_ltp_snapshot(symbols, cfg, force_refresh=False)
    fresh_ltp = len(snap.get("prices") or {})
    fresh_candles = _fresh_candle_count(symbols)
    provider_status = snap.get("provider_status")
    if provider_status in {"OK", "CACHE_FALLBACK"} and fresh_ltp and fresh_candles:
        verdict = "CANARY_DATA_OK"
    elif provider_status in {"OK", "CACHE_FALLBACK", "MARKET_CLOSED"} and fresh_ltp:
        verdict = "CANARY_DATA_PARTIAL"
    elif provider_status in {"RATE_LIMITED", "PROVIDER_COOLDOWN_ACTIVE", "STALE_CACHE"}:
        verdict = "PROVIDER_COOLDOWN_ACTIVE"
    elif provider_status:
        verdict = "PROVIDER_ERROR"
    else:
        verdict = "BLOCKED_WITH_REASON"
    out = {
        "market_status": cal.get("calendar_status"),
        "dhan_request_attempted": True,
        "symbols_checked": len(symbols),
        "fresh_ltp_count": fresh_ltp,
        "fresh_candle_count": fresh_candles,
        "provider_status": provider_status,
        "cooldown_status": "CLEAR",
        "final_verdict": verdict,
    }
    write_json("market_open_canary_last.json", out)
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="One-shot market-open Dhan canary for PAPER mode.")
    parser.add_argument("--paper", action="store_true", required=True)
    parser.add_argument("--max-symbols", type=int, default=10)
    args = parser.parse_args(argv)
    if not args.paper:
        print(json.dumps({"final_verdict": "BLOCKED_WITH_REASON", "reason": "PAPER_REQUIRED"}, indent=2))
        return 2
    out = run_canary(max(1, min(int(args.max_symbols), 50)))
    print(json.dumps(out, indent=2, default=str))
    return 0 if out.get("final_verdict") != "BLOCKED_WITH_REASON" else 1


if __name__ == "__main__":
    raise SystemExit(main())
