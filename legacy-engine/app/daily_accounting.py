from __future__ import annotations

from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from app.daily_state_compat import safe_float

IST = ZoneInfo("Asia/Kolkata")

ECONOMIC_CLOSED_STATUSES = {"CLOSED", "FORCE_CLOSED"}
STALE_CLEARED_STATUS = "STALE_CLEARED"


def today_ist() -> str:
    return datetime.now(IST).date().isoformat()


def _parse_date(value: Any) -> str | None:
    if value in {None, ""}:
        return None
    text = str(value)
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if parsed.tzinfo is not None:
            return parsed.astimezone(IST).date().isoformat()
        return parsed.date().isoformat()
    except Exception:
        return text[:10] if len(text) >= 10 else None


def position_accounting_date(position: dict[str, Any]) -> str | None:
    return _parse_date(
        position.get("closed_at")
        or position.get("exit_time")
        or position.get("created_at")
        or position.get("opened_at")
        or position.get("timestamp")
    )


def is_paper_position(position: dict[str, Any]) -> bool:
    return str(position.get("mode", "PAPER")).upper() == "PAPER"


def is_economic_closed_position(position: dict[str, Any]) -> bool:
    status = str(position.get("status") or "").upper().strip()
    if status not in ECONOMIC_CLOSED_STATUSES:
        return False
    if str(position.get("exit_reason") or "").upper().strip() == STALE_CLEARED_STATUS:
        return False
    return is_paper_position(position)


def is_stale_cleared_position(position: dict[str, Any]) -> bool:
    status = str(position.get("status") or "").upper().strip()
    reason = str(position.get("exit_reason") or "").upper().strip()
    return is_paper_position(position) and (status == STALE_CLEARED_STATUS or reason == STALE_CLEARED_STATUS)


def empty_daily_state(
    accounting_date: str,
    *,
    previous: dict[str, Any] | None = None,
    read_projection: bool = False,
) -> dict[str, Any]:
    previous = previous if isinstance(previous, dict) else {}
    state = {
        "date": accounting_date,
        "trades": 0,
        "paper_trades": 0,
        "closed_today": 0,
        "realized_pnl": 0.0,
        "gross_realized_pnl": 0.0,
        "net_realized_pnl": 0.0,
        "paper_charges_total": 0.0,
        "halted": False,
    }
    previous_date = previous.get("date")
    if previous_date and previous_date != accounting_date:
        state["rollover_from_date"] = previous_date
        state["rollover_reason"] = (
            "TRADING_DAY_RESET_READ_PROJECTION" if read_projection else "TRADING_DAY_RESET"
        )
    return state


def daily_state_read_projection(raw_state: dict[str, Any] | None, accounting_date: str) -> dict[str, Any]:
    if not isinstance(raw_state, dict) or raw_state.get("date") != accounting_date:
        return empty_daily_state(accounting_date, previous=raw_state, read_projection=True)
    state = dict(raw_state)
    state.setdefault("trades", int(state.get("paper_trades", 0) or 0))
    state.setdefault("paper_trades", int(state.get("trades", 0) or 0))
    state.setdefault("closed_today", int(state.get("trades", 0) or 0))
    state.setdefault("gross_realized_pnl", safe_float(state.get("realized_pnl", 0.0)))
    state.setdefault("net_realized_pnl", safe_float(state.get("gross_realized_pnl", 0.0)))
    state.setdefault("realized_pnl", safe_float(state.get("net_realized_pnl", 0.0)))
    state.setdefault("paper_charges_total", 0.0)
    state.setdefault("halted", False)
    return state


def summarize_positions_for_day(
    positions: list[Any],
    accounting_date: str,
) -> dict[str, Any]:
    economic_all_time: list[dict[str, Any]] = []
    economic_today: list[dict[str, Any]] = []
    stale_today: list[dict[str, Any]] = []
    for row in positions if isinstance(positions, list) else []:
        if not isinstance(row, dict):
            continue
        row_date = position_accounting_date(row)
        if is_economic_closed_position(row):
            economic_all_time.append(row)
            if row_date == accounting_date:
                economic_today.append(row)
        elif is_stale_cleared_position(row) and row_date == accounting_date:
            stale_today.append(row)

    gross = round(sum(safe_float(p.get("gross_pnl", p.get("pnl"))) for p in economic_today), 2)
    net = round(sum(safe_float(p.get("net_pnl", p.get("pnl"))) for p in economic_today), 2)
    charges = round(sum(safe_float(p.get("paper_charges")) for p in economic_today), 2)
    return {
        "accounting_date": accounting_date,
        "economic_closed_positions": economic_all_time,
        "economic_closed_today": economic_today,
        "stale_cleared_today": stale_today,
        "gross_realized_pnl": gross,
        "paper_charges_total": charges,
        "net_realized_pnl": net,
        "realized_pnl": net,
        "closed_today": len(economic_today),
    }


def authoritative_daily_state_from_positions(
    raw_state: dict[str, Any] | None,
    positions: list[Any],
    accounting_date: str,
) -> dict[str, Any]:
    base = daily_state_read_projection(raw_state, accounting_date)
    summary = summarize_positions_for_day(positions, accounting_date)
    base.update(
        {
            "date": accounting_date,
            "closed_today": summary["closed_today"],
            "gross_realized_pnl": summary["gross_realized_pnl"],
            "paper_charges_total": summary["paper_charges_total"],
            "net_realized_pnl": summary["net_realized_pnl"],
            "realized_pnl": summary["realized_pnl"],
            "accounting_authority": "CLOSED_ECONOMIC_POSITIONS_BY_ACCOUNTING_DATE",
            "accounting_date": accounting_date,
        }
    )
    return base
