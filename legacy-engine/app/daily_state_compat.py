from __future__ import annotations

import math


def safe_float(value, default=0.0):
    if value is None:
        return default
    try:
        result = float(value)
        if math.isnan(result) or math.isinf(result):
            return default
        return result
    except (TypeError, ValueError):
        return default


def daily_pnl_snapshot(state: dict | None) -> dict:
    if not isinstance(state, dict):
        return {
            "realized_pnl": 0.0,
            "gross_realized_pnl": 0.0,
            "net_realized_pnl": 0.0,
            "paper_charges_total": 0.0,
            "pnl_source": "EMPTY",
        }

    legacy_realized = safe_float(state.get("realized_pnl", 0.0))
    gross = safe_float(state.get("gross_realized_pnl", legacy_realized))
    net = safe_float(state.get("net_realized_pnl", gross))
    charges = safe_float(state.get("paper_charges_total", 0.0))

    if "gross_realized_pnl" in state or "net_realized_pnl" in state:
        source = "GROSS_NET"
    elif "realized_pnl" in state:
        source = "LEGACY_REALIZED"
    else:
        source = "EMPTY"

    return {
        "realized_pnl": legacy_realized,
        "gross_realized_pnl": gross,
        "net_realized_pnl": net,
        "paper_charges_total": charges,
        "pnl_source": source,
    }


def daily_loss_breached(state: dict | None, max_daily_loss: float) -> tuple:
    limit = abs(safe_float(max_daily_loss, 0.0))
    snap = daily_pnl_snapshot(state)
    if limit <= 0:
        return False, snap
    breached = snap["gross_realized_pnl"] <= -limit or snap["net_realized_pnl"] <= -limit
    return breached, {
        "gross_realized_pnl": snap["gross_realized_pnl"],
        "net_realized_pnl": snap["net_realized_pnl"],
        "realized_pnl": snap["realized_pnl"],
        "paper_charges_total": snap["paper_charges_total"],
        "daily_loss_limit": limit,
        "daily_loss_basis": "GROSS_OR_NET",
        "pnl_source": snap["pnl_source"],
    }
