#!/usr/bin/env python3
from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import load_config
from app.daily_accounting import summarize_positions_for_day
from app.paper_risk_summary import classify_stop_loss_breach, paper_position_date
from app.risk_engine import max_trades_per_day_for_mode, paper_trades_today
from app.storage import read_json, write_json

IST = ZoneInfo("Asia/Kolkata")


def reconcile() -> dict:
    write_json("mode_state.json", {"TRADING_MODE": "PAPER"})
    cfg = load_config()
    today = datetime.now(IST).date().isoformat()
    projection_health: dict = {"authority": "JSON_COMPATIBILITY", "projection_healthy": True}
    try:
        from app.canonical_execution_store import canonical_operational_execution_snapshot

        canonical = canonical_operational_execution_snapshot()
        if canonical is not None:
            # Reconciliation's economic answer is DB-native.  JSON remains a
            # compatibility projection and must not hide open/pending rows or
            # fabricate stale exposure after canonical activation.
            positions = canonical.get("positions", [])
            orders = canonical.get("orders", [])
            projection_health = canonical
        else:
            orders = read_json("orders.json", []) or []
            positions = read_json("positions.json", []) or []
    except Exception:
        return {
            "final_verdict": "BLOCKED_WITH_REASON",
            "risk_limit_status": "BLOCKED",
            "canonical_economic_status": "CANONICAL_STORE_UNAVAILABLE",
            "open_positions_count": None,
            "dhan_call_attempted": False,
            "broker_call_attempted": False,
        }
    daily = read_json("daily_state.json", {}) or {}
    paper_orders_today = [
        o for o in orders
        if isinstance(o, dict)
        and str(o.get("mode", "")).upper() == "PAPER"
        and str(o.get("created_at") or o.get("timestamp") or "").startswith(today)
    ]
    entry_orders_today = [o for o in paper_orders_today if str(o.get("side") or o.get("transaction_type") or o.get("order_type") or "").upper() not in {"SELL", "EXIT"}]
    exit_orders_today = [o for o in paper_orders_today if o not in entry_orders_today]
    active_positions = [
        p for p in positions
        if isinstance(p, dict)
        and str(p.get("status") or "").upper() in {"OPEN", "EXIT_PENDING"}
    ]
    open_positions = active_positions
    accounting = summarize_positions_for_day(positions, today)
    closed_positions = accounting["economic_closed_positions"]
    closed_today = accounting["economic_closed_today"]
    stale_cleared_today = accounting["stale_cleared_today"]
    symbols = [str(p.get("symbol", "")).upper() for p in open_positions]
    duplicate_symbols = sorted({s for s in symbols if symbols.count(s) > 1 and s})
    realized_pnl = accounting["realized_pnl"]
    risk_blockers = []
    paper_trade_count = paper_trades_today(daily)
    paper_trade_limit = max_trades_per_day_for_mode(cfg)
    if paper_trade_count > paper_trade_limit:
        risk_blockers.append("MAX_TRADES_PER_DAY_EXCEEDED")
    if float(daily.get("realized_pnl", 0) or 0) <= -abs(float(getattr(cfg, "max_daily_loss", 0))):
        risk_blockers.append("MAX_DAILY_LOSS_BREACHED")
    if duplicate_symbols:
        risk_blockers.append("DUPLICATE_OPEN_POSITION")
    sl_classifications = [classify_stop_loss_breach(p) for p in closed_today]
    confirmed_sl_breaches = [row for row in sl_classifications if row["confirmed_breach"]]
    if confirmed_sl_breaches:
        risk_blockers.append("CONFIRMED_STOP_LOSS_BREACH")
    verdict = "MANUAL_REVIEW_OPEN_POSITIONS" if open_positions else "EOD_RECONCILED_OK"
    if risk_blockers:
        verdict = "BLOCKED_WITH_REASON"
    return {
        "paper_orders_today": len(paper_orders_today),
        "accounting_date": today,
        "orders_today": len(paper_orders_today),
        "entry_orders_today": len(entry_orders_today),
        "exit_orders_today": len(exit_orders_today),
        "trade_pairs_closed_today": len(closed_today),
        "positions_open_at_eod": len(active_positions),
        "positions_force_closed_eod": int(daily.get("eod_force_closed_positions_count", 0) or 0),
        "positions_closed_total_today": len(closed_today),
        "open_positions_count": len(active_positions),
        "closed_positions_count": len(closed_positions),
        "closed_positions_count_scope": "economic_paper_positions_all_time",
        "stale_cleared_positions_today": len(stale_cleared_today),
        "gross_realized_pnl": accounting["gross_realized_pnl"],
        "paper_charges_total": accounting["paper_charges_total"],
        "net_realized_pnl": accounting["net_realized_pnl"],
        "realized_pnl": realized_pnl,
        "pending_exits": [{"order_id": p.get("order_id"), "symbol": p.get("symbol")} for p in open_positions],
        "stale_positions": [],
        "duplicate_position_risk": duplicate_symbols,
        "daily_trade_count": daily.get("trades", 0),
        "paper_trades_today": paper_trade_count,
        "paper_max_trades_per_day": paper_trade_limit,
        "risk_limit_status": "PASS" if not risk_blockers else "BLOCKED",
        "live_flags": {
            "live_not_allowed": str(cfg.trading_mode).upper() == "PAPER" and not bool(cfg.allow_live_trading) and not bool(cfg.dhan_live_order_enabled),
            "live_order_enabled": bool(cfg.dhan_live_order_enabled),
            "allow_live_trading": bool(cfg.allow_live_trading),
        },
        "dhan_call_attempted": False,
        "broker_call_attempted": False,
        "canonical_economic_status": projection_health.get("authority"),
        "canonical_db_revision": projection_health.get("source_db_revision"),
        "projection_healthy": projection_health.get("projection_healthy"),
        "final_verdict": verdict,
    }


def main() -> int:
    print(json.dumps(reconcile(), indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
