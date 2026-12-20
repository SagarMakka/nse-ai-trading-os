#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import load_config
from app.market_data_router import create_default_market_data_router
from app.position_manager import force_close_open_paper_positions
from app.position_monitor import open_paper_positions

IST = ZoneInfo("Asia/Kolkata")


def _safety_flags() -> dict:
    cfg = load_config()
    safe = str(getattr(cfg, "trading_mode", "")).upper() == "PAPER" and not bool(getattr(cfg, "allow_live_trading", False)) and not bool(getattr(cfg, "dhan_live_order_enabled", False))
    return {
        "trading_mode": str(getattr(cfg, "trading_mode", "")).upper(),
        "LIVE_NOT_ALLOWED": safe,
        "live_order_enabled": bool(getattr(cfg, "dhan_live_order_enabled", False)),
        "allow_live_trading": bool(getattr(cfg, "allow_live_trading", False)),
        "real_broker_order_path_called": False,
        "credentials_printed": False,
        "safe": safe,
    }


def run_squareoff(reason: str, target_date: str | None = None) -> dict:
    flags = _safety_flags()
    if not flags["safe"]:
        return {"ok": False, "status": "SAFETY_BLOCKER_LIVE_FLAGS", "live_flags": flags}
    cfg = load_config()
    symbols = sorted(
        {
            str(row.get("symbol") or "").upper()
            for row in open_paper_positions()
            if str(row.get("symbol") or "").strip()
        }
    )
    report = create_default_market_data_router(
        cfg,
        include_dhan_provider=True,
        force_refresh=True,
    ).build_report(symbols, include_candles=False)
    exit_quotes = {
        row.symbol: row.exit_quote
        for row in report.symbols
        if row.exit_quote is not None
    }
    out = force_close_open_paper_positions(
        reason=reason,
        target_date=target_date or datetime.now(IST).date().isoformat(),
        exit_quotes=exit_quotes,
    )
    return {**out, "live_flags": flags}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="PAPER-only EOD square-off for open intraday paper positions.")
    parser.add_argument("--paper", action="store_true", required=True)
    parser.add_argument("--reason", default="EOD_FORCE_CLOSE")
    parser.add_argument("--target-date")
    parser.add_argument("--json", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    out = run_squareoff(reason=args.reason, target_date=args.target_date)
    if args.json:
        print(json.dumps(out, indent=2, default=str))
    else:
        print(f"status: {out.get('status')}")
        print(f"reason: {out.get('reason')}")
        print(f"target_date: {out.get('target_date')}")
        print(f"closed_positions_count: {out.get('closed_positions_count')}")
        flags = out.get("live_flags") if isinstance(out.get("live_flags"), dict) else {}
        print(f"live_order_enabled: {str(bool(flags.get('live_order_enabled'))).lower()}")
        print(f"allow_live_trading: {str(bool(flags.get('allow_live_trading'))).lower()}")
        print("real_broker_order_path_called: false")
        print("credentials_printed: false")
    return 0 if out.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
