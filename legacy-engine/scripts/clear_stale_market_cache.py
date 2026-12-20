#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import load_config
from app.storage import read_json, write_json

IST = ZoneInfo("Asia/Kolkata")
CACHE_FILES = (
    "dhan_ltp_cache.json",
    "dhan_candle_cache.json",
    "dhan_market_snapshot.json",
    "dhan_provider_state.json",
)


def _paper_safe() -> dict[str, Any]:
    cfg = load_config()
    safe = str(getattr(cfg, "trading_mode", "")).upper() == "PAPER" and not bool(getattr(cfg, "allow_live_trading", False)) and not bool(getattr(cfg, "dhan_live_order_enabled", False))
    return {
        "safe": safe,
        "trading_mode": str(getattr(cfg, "trading_mode", "")).upper(),
        "LIVE_NOT_ALLOWED": safe,
        "live_order_enabled": bool(getattr(cfg, "dhan_live_order_enabled", False)),
        "allow_live_trading": bool(getattr(cfg, "allow_live_trading", False)),
    }


def quarantine_market_cache(target_date: str | None = None) -> dict[str, Any]:
    flags = _paper_safe()
    if not flags["safe"]:
        return {"ok": False, "status": "SAFETY_BLOCKER_LIVE_FLAGS", "live_flags": flags}
    target_date = target_date or datetime.now(IST).date().isoformat()
    archive_name = f"stale_market_cache_quarantine_{target_date}_{datetime.now(IST).strftime('%H%M%S')}.json"
    archive = {"date": target_date, "archived_at": datetime.now(IST).isoformat(), "files": {}}
    for name in CACHE_FILES:
        archive["files"][name] = read_json(name, None)
    write_json(archive_name, archive)
    placeholder = {
        "date": target_date,
        "status": "QUARANTINED_STALE_MARKET_CACHE",
        "archived_to": archive_name,
        "trading_ready": False,
        "provider_readiness_state": "PROVIDER_NOT_READY",
        "real_broker_order_path_called": False,
        "credentials_printed": False,
    }
    for name in CACHE_FILES:
        write_json(name, dict(placeholder, cache_file=name))
    return {
        "ok": True,
        "status": "STALE_MARKET_CACHE_QUARANTINED",
        "date": target_date,
        "archive": archive_name,
        "cleared_files": list(CACHE_FILES),
        "orders_positions_trade_history_touched": False,
        "live_flags": flags,
        "next_safe_command": "nse-start --skip-token",
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="PAPER-only stale market cache quarantine. Does not touch orders/positions/journal.")
    parser.add_argument("--paper", action="store_true", required=True)
    parser.add_argument("--date")
    parser.add_argument("--json", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    out = quarantine_market_cache(args.date)
    if args.json:
        print(json.dumps(out, indent=2, default=str))
    else:
        for key in ("status", "date", "archive", "cleared_files", "orders_positions_trade_history_touched", "next_safe_command"):
            print(f"{key}: {out.get(key)}")
        flags = out.get("live_flags") if isinstance(out.get("live_flags"), dict) else {}
        print(f"live_order_enabled: {str(bool(flags.get('live_order_enabled'))).lower()}")
        print(f"allow_live_trading: {str(bool(flags.get('allow_live_trading'))).lower()}")
        print("real_broker_order_path_called: false")
        print("credentials_printed: false")
    return 0 if out.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())

