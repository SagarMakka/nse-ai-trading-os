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
from app.data_provider import DataProvider
from app.dhan_market_data import data_status
from app.exchange_calendar import calendar_status, should_skip_provider
from app.preflight import preflight_matrix
from app.self_heal import paper_readiness, trade_blockers
from app.storage import write_json
from app.universe import resolve_dynamic_universe
from app.war_room_os import cycle_run, session_start


def _next_action(preflight: dict, data: dict, readiness: dict) -> str:
    if preflight.get("calendar_status") != "MARKET_OPEN":
        return "WAIT_FOR_MARKET_OPEN"
    if "DHAN_CREDENTIALS_MISSING" in str(preflight.get("blockers", [])):
        return "REFRESH_DHAN_TOKEN"
    if data.get("cooldown_active") or readiness.get("paper_readiness_status") == "DATA_COOLDOWN":
        return "PROVIDER_COOLDOWN_ACTIVE"
    if readiness.get("paper_readiness_status") == "PAPER_ORDER_READY":
        return "PAPER_ORDER_READY"
    if readiness.get("paper_readiness_status") in {"PAPER_READY_WAITING_FOR_SIGNAL", "NO_VALID_SETUP_BUT_SYSTEM_READY"}:
        return "PAPER_READY_WAITING_FOR_SIGNAL"
    if preflight.get("final_preflight_status") == "PAPER_PREFLIGHT_READY":
        return "DATA_READY_RUN_PAPER_SESSION"
    return "BLOCKED_WITH_REASON"


def main() -> int:
    parser = argparse.ArgumentParser(description="One guarded Monday paper-mode market validation.")
    parser.add_argument("--paper", action="store_true", required=True)
    parser.add_argument("--no-auto-approval", action="store_true", help="Compatibility no-op; normal PAPER startup may auto-arm after gates pass.")
    args = parser.parse_args()
    if not args.paper:
        print(json.dumps({"next_action": "BLOCKED_WITH_REASON", "reason": "PAPER_REQUIRED"}, indent=2))
        return 2

    write_json("mode_state.json", {"TRADING_MODE": "PAPER"})
    if args.no_auto_approval:
        from app.runtime_lifecycle_coordinator import write_auto_approval_state

        write_auto_approval_state(
            enabled=False,
            status="STOPPED",
            reason="monday_validation_no_auto_approval",
        )
    cfg = load_config()
    cal = calendar_status(getattr(cfg, "dhan_exchange_segment", "NSE_EQ"))
    if should_skip_provider(cal):
        out = {
            "calendar_status": cal.get("calendar_status"),
            "market_open": False,
            "dhan_call_attempted": False,
            "paper_auto_approval": "UNCHANGED",
            "next_action": "WAIT_FOR_MARKET_OPEN",
        }
        print(json.dumps(out, indent=2, default=str))
        return 0

    status_before = data_status(cfg)
    if status_before.get("cooldown_active"):
        out = {
            "calendar_status": cal.get("calendar_status"),
            "market_open": True,
            "dhan_call_attempted": False,
            "cooldown_remaining_seconds": status_before.get("cooldown_remaining_seconds"),
            "next_action": "PROVIDER_COOLDOWN_ACTIVE",
        }
        print(json.dumps(out, indent=2, default=str))
        return 0

    universe = resolve_dynamic_universe(
        cfg,
        min_symbols=int(getattr(cfg, "paper_scan_min_symbols", 15) or 15),
        max_symbols=int(getattr(cfg, "paper_scan_max_symbols", 50) or 50),
    )
    provider = DataProvider(cfg)
    warmup = provider.warmup_market_data(
        universe.get("symbols") or cfg.symbols,
        max_symbols=int(getattr(cfg, "paper_scan_max_symbols", 50) or 50),
        dry_run=False,
        force=False,
        mode="dynamic",
    )
    preflight = preflight_matrix(include_live=False)
    session = session_start()
    cycle = cycle_run() if session.get("active") else {"final_decision": "NO_TRADE", "reason": session.get("no_trade_reason")}
    readiness = paper_readiness()
    blockers = trade_blockers()
    next_action = _next_action(preflight, warmup, readiness)
    out = {
        "calendar_status": cal.get("calendar_status"),
        "market_open": True,
        "dhan_call_attempted": True,
        "warmup_status": warmup.get("status") or warmup.get("provider_status"),
        "preflight_status": preflight.get("final_preflight_status"),
        "session_status": session.get("session_start_status"),
        "cycle_decision": cycle.get("final_decision"),
        "paper_readiness_status": readiness.get("paper_readiness_status"),
        "trade_blockers_status": blockers.get("status"),
        "paper_auto_approval": "UNCHANGED" if not args.no_auto_approval else "STOPPED",
        "paper_auto_approval_reason": "VALIDATION_DOES_NOT_ARM_APPROVAL" if not args.no_auto_approval else "PAPER_AUTO_APPROVAL_DISABLED_BY_VALIDATION",
        "paper_auto_approval_next_action": "nse-start arms PAPER approval automatically after all startup gates pass.",
        "live_flags": {
            "live_not_allowed": str(cfg.trading_mode).upper() == "PAPER" and not bool(cfg.allow_live_trading) and not bool(cfg.dhan_live_order_enabled),
            "live_order_enabled": bool(cfg.dhan_live_order_enabled),
            "allow_live_trading": bool(cfg.allow_live_trading),
        },
        "next_action": next_action,
    }
    print(json.dumps(out, indent=2, default=str))
    return 0 if next_action != "BLOCKED_WITH_REASON" else 1


if __name__ == "__main__":
    raise SystemExit(main())
