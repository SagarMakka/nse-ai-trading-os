from __future__ import annotations

from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from app.storage import read_json

IST = ZoneInfo("Asia/Kolkata")


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        if value in {None, ""}:
            return default
        return float(value)
    except Exception:
        return default


def paper_position_date(position: dict[str, Any]) -> str | None:
    raw = position.get("closed_at") or position.get("created_at") or position.get("opened_at") or position.get("timestamp")
    if not raw:
        return None
    try:
        parsed = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        if parsed.tzinfo is not None:
            return parsed.astimezone(IST).date().isoformat()
        return parsed.date().isoformat()
    except Exception:
        text = str(raw)
        return text[:10] if len(text) >= 10 else None


def planned_loss(position: dict[str, Any]) -> float:
    entry = _safe_float(position.get("entry_price"))
    stop = _safe_float(position.get("stop_loss"))
    qty = max(1, int(_safe_float(position.get("quantity"), 1)))
    return abs(entry - stop) * qty


def classify_stop_loss_breach(position: dict[str, Any]) -> dict[str, Any]:
    entry = _safe_float(position.get("entry_price"))
    expected_stop = _safe_float(position.get("stop_loss"))
    qty = max(1, int(_safe_float(position.get("quantity"), 1)))
    actual_exit_raw = position.get("exit_fill_price") or position.get("exit_price")
    actual_exit = _safe_float(actual_exit_raw)
    pnl = _safe_float(position.get("pnl"))
    expected_loss = _safe_float(position.get("max_expected_loss"), abs(entry - expected_stop) * qty)
    actual_loss = _safe_float(position.get("actual_loss"), abs(min(0.0, pnl)))
    direction = str(position.get("direction") or "BUY").upper()
    price_tolerance = max(0.05, abs(expected_stop) * 0.0001)
    loss_tolerance = max(1.0, abs(expected_loss) * 0.01)
    has_exit = actual_exit_raw not in {None, ""}
    if direction in {"SELL", "SHORT"}:
        price_breach = bool(has_exit and actual_exit > expected_stop + price_tolerance)
    else:
        price_breach = bool(has_exit and actual_exit < expected_stop - price_tolerance)
    loss_breach = actual_loss > expected_loss + loss_tolerance
    stale_source = str(position.get("last_sl_check_source") or "").upper() == "STALE_OR_MISSING_PRICE_SOURCE"
    confirmed = bool(price_breach or loss_breach)
    status = "SL_STATUS_CONFIRMED_BREACH" if confirmed else "SL_STATUS_OK_WITHIN_PLANNED_RISK"
    if stale_source and not confirmed:
        status = "SL_STATUS_UNCONFIRMED_DATA_STALE"
    breach_amount = round(max(0.0, actual_loss - expected_loss), 2) if loss_breach else 0.0
    return {
        "confirmed_breach": confirmed,
        "severity": "CRITICAL" if confirmed else ("UNCONFIRMED" if status == "SL_STATUS_UNCONFIRMED_DATA_STALE" else "OK"),
        "status": status,
        "direction": direction,
        "expected_stop": round(expected_stop, 4),
        "actual_exit": round(actual_exit, 4) if has_exit else None,
        "max_expected_loss": round(expected_loss, 2),
        "actual_loss": round(actual_loss, 2),
        "price_tolerance": round(price_tolerance, 4),
        "loss_tolerance": round(loss_tolerance, 2),
        "price_breach": price_breach,
        "loss_breach": loss_breach,
        "slippage_breach": confirmed,
        "breach_amount": breach_amount,
        "blocked_new_entries_due_to_sl_breach": confirmed,
    }


def previous_session_risk(target_date: str) -> dict[str, Any]:
    positions = read_json("positions.json", []) or []
    worst: dict[str, Any] | None = None
    for pos in positions:
        if not isinstance(pos, dict) or str(pos.get("status", "")).upper() != "CLOSED":
            continue
        if str(pos.get("mode", "PAPER")).upper() != "PAPER":
            continue
        trade_date = paper_position_date(pos)
        if not trade_date or trade_date >= target_date:
            continue
        classification = classify_stop_loss_breach(pos)
        if not classification["confirmed_breach"]:
            continue
        excess = classification["breach_amount"]
        row = {
            "present": True,
            "date": trade_date,
            "symbol": pos.get("symbol"),
            "reason": pos.get("exit_reason") or "STOP_LOSS_BREACH_HISTORY",
            "expected_loss": classification["max_expected_loss"],
            "actual_loss": classification["actual_loss"],
            "excess_loss": excess,
        }
        if worst is None or excess > worst.get("excess_loss", 0):
            worst = row
    return worst or {"present": False}


def stale_open_intraday_positions(target_date: str) -> dict[str, Any]:
    positions = read_json("positions.json", []) or []
    stale: list[dict[str, Any]] = []
    for pos in positions:
        if not isinstance(pos, dict) or str(pos.get("status", "")).upper() != "OPEN":
            continue
        if str(pos.get("mode", "PAPER")).upper() != "PAPER":
            continue
        opened_date = paper_position_date(pos)
        if opened_date and opened_date < target_date:
            stale.append(
                {
                    "symbol": pos.get("symbol"),
                    "direction": pos.get("direction"),
                    "opened_date": opened_date,
                    "order_id": pos.get("order_id"),
                    "strategy": pos.get("strategy"),
                }
            )
    return {
        "present": bool(stale),
        "count": len(stale),
        "positions": stale,
    }
