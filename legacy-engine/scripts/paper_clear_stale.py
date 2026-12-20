#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import load_config
from app.daily_accounting import STALE_CLEARED_STATUS
from app.paper_risk_summary import paper_position_date, stale_open_intraday_positions
from app.position_transition_owner import position_transition_lock
from app.storage import append_json, read_json, write_json

IST = ZoneInfo("Asia/Kolkata")

_STALE_CLEAR_ECONOMIC_FIELDS = {
    "pnl",
    "gross_pnl",
    "net_pnl",
    "paper_charges",
    "exit_price",
    "exit_fill_price",
    "exit_trigger_price",
    "charges_model_version",
}


def _next_date() -> str:
    return (datetime.now(IST).date() + timedelta(days=1)).isoformat()


def _safety_flags() -> dict[str, Any]:
    cfg = load_config()
    return {
        "trading_mode": str(getattr(cfg, "trading_mode", "")).upper(),
        "live_order_enabled": bool(getattr(cfg, "dhan_live_order_enabled", False)),
        "allow_live_trading": bool(getattr(cfg, "allow_live_trading", False)),
        "LIVE_NOT_ALLOWED": str(getattr(cfg, "trading_mode", "")).upper() == "PAPER"
        and not bool(getattr(cfg, "dhan_live_order_enabled", False))
        and not bool(getattr(cfg, "allow_live_trading", False)),
        "real_broker_order_path_called": False,
        "credentials_printed": False,
    }


def clear_stale_paper_position(
    *,
    symbol: str,
    reason: str,
    target_date: str | None = None,
    cleared_by: str = "operator_codex",
) -> dict[str, Any]:
    with position_transition_lock("paper_clear_stale.clear_stale_paper_position"):
        return _clear_stale_paper_position_locked(
            symbol=symbol,
            reason=reason,
            target_date=target_date,
            cleared_by=cleared_by,
        )


def _clear_stale_paper_position_locked(
    *,
    symbol: str,
    reason: str,
    target_date: str | None = None,
    cleared_by: str = "operator_codex",
) -> dict[str, Any]:
    symbol = str(symbol or "").upper().strip()
    if not symbol:
        return {"ok": False, "status": "SYMBOL_REQUIRED"}
    target_date = target_date or _next_date()
    flags = _safety_flags()
    if flags["trading_mode"] != "PAPER" or flags["live_order_enabled"] or flags["allow_live_trading"] or not flags["LIVE_NOT_ALLOWED"]:
        return {"ok": False, "status": "SAFETY_BLOCKER_LIVE_FLAGS", "live_flags": flags}

    positions = read_json("positions.json", []) or []
    orders = read_json("orders.json", []) or []
    if not isinstance(positions, list):
        return {"ok": False, "status": "POSITIONS_SCHEMA_INVALID"}
    if not isinstance(orders, list):
        orders = []

    now = datetime.now(IST).isoformat()
    cleared: list[dict[str, Any]] = []
    for pos in positions:
        if not isinstance(pos, dict):
            continue
        if str(pos.get("mode", "PAPER")).upper() != "PAPER":
            continue
        if str(pos.get("status", "")).upper() != "OPEN":
            continue
        if str(pos.get("symbol") or "").upper() != symbol:
            continue
        opened_date = paper_position_date(pos)
        if not opened_date or opened_date >= target_date:
            continue

        order_id = pos.get("order_id")
        pos["status"] = STALE_CLEARED_STATUS
        pos["exit_reason"] = STALE_CLEARED_STATUS
        pos["closed_at"] = now
        pos["stale_clear_accounting"] = "NON_ECONOMIC_NO_FILL_NO_PNL"
        for field in _STALE_CLEAR_ECONOMIC_FIELDS:
            pos.pop(field, None)
        pos["stale_clear_reason"] = reason
        pos["stale_clear_date"] = datetime.now(IST).date().isoformat()
        pos["stale_clear_target_date"] = target_date
        pos["cleared_by"] = cleared_by
        pos["transition_owner"] = "paper_clear_stale.clear_stale_paper_position"
        pos["real_broker_order_path_called"] = False
        pos["credentials_printed"] = False
        cleared.append({"symbol": symbol, "order_id": order_id, "opened_date": opened_date})

        for order in orders:
            if isinstance(order, dict) and order.get("order_id") == order_id:
                order["status"] = STALE_CLEARED_STATUS
                order["exit_reason"] = STALE_CLEARED_STATUS
                order["closed_at"] = now
                order["stale_clear_accounting"] = "NON_ECONOMIC_NO_FILL_NO_PNL"
                for field in _STALE_CLEAR_ECONOMIC_FIELDS:
                    order.pop(field, None)
                order["stale_clear_reason"] = reason
                order["stale_clear_date"] = datetime.now(IST).date().isoformat()
                order["stale_clear_target_date"] = target_date
                order["cleared_by"] = cleared_by
                order["transition_owner"] = "paper_clear_stale.clear_stale_paper_position"
                order["real_broker_order_path_called"] = False
                order["credentials_printed"] = False

    if not cleared:
        return {
            "ok": True,
            "status": "NO_STALE_POSITION_MATCH",
            "symbol": symbol,
            "target_date": target_date,
            "stale_open_positions": stale_open_intraday_positions(target_date),
            "live_flags": flags,
        }

    write_json("positions.json", positions)
    write_json("orders.json", orders)
    audit = {
        "event": "PAPER_STALE_POSITION_CLEARED",
        "timestamp": now,
        "symbol": symbol,
        "target_date": target_date,
        "reason": reason,
        "cleared_by": cleared_by,
        "cleared_positions": cleared,
        "paper_only": True,
        "real_broker_order_path_called": False,
        "credentials_printed": False,
    }
    append_json("audit_log.json", audit)
    return {
        "ok": True,
        "status": "STALE_POSITION_CLEARED",
        "symbol": symbol,
        "target_date": target_date,
        "cleared_positions": cleared,
        "stale_open_positions": stale_open_intraday_positions(target_date),
        "live_flags": flags,
        "audit": audit,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="PAPER-only targeted stale open position cleanup.")
    parser.add_argument("--paper", action="store_true", required=True)
    parser.add_argument("--symbol", required=True)
    parser.add_argument("--reason", default="PRE_MARKET_STALE_POSITION_CLEANUP")
    parser.add_argument("--target-date", default=None)
    parser.add_argument("--json", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    out = clear_stale_paper_position(symbol=args.symbol, reason=args.reason, target_date=args.target_date)
    if args.json:
        print(json.dumps(out, indent=2, default=str))
    else:
        print(f"status: {out.get('status')}")
        print(f"symbol: {out.get('symbol')}")
        print(f"target_date: {out.get('target_date')}")
        print(f"cleared_count: {len(out.get('cleared_positions') or [])}")
        stale = out.get("stale_open_positions") if isinstance(out.get("stale_open_positions"), dict) else {}
        print(f"stale_open_positions_count: {stale.get('count')}")
        flags = out.get("live_flags") if isinstance(out.get("live_flags"), dict) else {}
        print(f"live_order_enabled: {str(bool(flags.get('live_order_enabled'))).lower()}")
        print(f"allow_live_trading: {str(bool(flags.get('allow_live_trading'))).lower()}")
        print(f"real_broker_order_path_called: false")
        print(f"credentials_printed: false")
    return 0 if out.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
