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
from app.position_monitor import DEFAULT_LOOP_INTERVAL_SECONDS, fast_monitor_health, monitor_loop


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="PAPER-only fast position monitor/status.")
    parser.add_argument("--paper", action="store_true", help="Required for loop mode.")
    parser.add_argument("--status", action="store_true", help="Print monitor health once.")
    parser.add_argument("--interval-seconds", type=float, default=DEFAULT_LOOP_INTERVAL_SECONDS)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    cfg = load_config()
    live_safe = str(getattr(cfg, "trading_mode", "")).upper() == "PAPER" and not bool(getattr(cfg, "allow_live_trading", False)) and not bool(getattr(cfg, "dhan_live_order_enabled", False))
    if args.status:
        out = {
            **fast_monitor_health(),
            "trading_mode": str(getattr(cfg, "trading_mode", "")).upper(),
            "LIVE_NOT_ALLOWED": live_safe,
            "live_order_enabled": bool(getattr(cfg, "dhan_live_order_enabled", False)),
            "allow_live_trading": bool(getattr(cfg, "allow_live_trading", False)),
            "real_broker_order_path_called": False,
            "credentials_printed": False,
        }
        print(json.dumps(out, indent=2, default=str))
        return 1 if out.get("monitor_blocking_new_entries") else 0
    if not args.paper:
        print(json.dumps({"status": "POSITION_MONITOR_NOT_STARTED", "reason": "PAPER_REQUIRED"}, indent=2))
        return 2
    if not live_safe:
        print(json.dumps({"status": "POSITION_MONITOR_NOT_STARTED", "reason": "LIVE_FLAGS_UNSAFE"}, indent=2))
        return 1
    monitor_loop(loop_interval_seconds=float(args.interval_seconds or DEFAULT_LOOP_INTERVAL_SECONDS))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
