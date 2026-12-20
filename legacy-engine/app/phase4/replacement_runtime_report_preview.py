from __future__ import annotations

from copy import deepcopy
from typing import Any

from app.phase4.replacement_operator_bridge import (
    build_controlled_replacement_operator_section,
)
from app.operator_report import operator_snapshot, render_operator_snapshot


def render_controlled_replacement_runtime_report_preview(
    *,
    controlled_replacement_section: dict | None = None,
    replacement_plan: dict | None = None,
    positions: list | None = None,
    daily_state: dict | None = None,
    market_context: dict | None = None,
    trade_decision: dict | None = None,
    safety_data: dict | None = None,
    warnings: list | None = None,
) -> str:
    if isinstance(controlled_replacement_section, dict) and controlled_replacement_section:
        section = deepcopy(controlled_replacement_section)
    elif isinstance(replacement_plan, dict) and replacement_plan:
        built = build_controlled_replacement_operator_section(
            replacement_plan=replacement_plan,
        )
        if isinstance(built, dict) and built:
            section = built
        else:
            section = None
    else:
        section = None

    safe_positions = list(positions) if positions is not None else []
    safe_daily_state = dict(daily_state) if daily_state is not None else {}
    safe_market_context = dict(market_context) if market_context is not None else {}
    safe_trade_decision = dict(trade_decision) if trade_decision is not None else {}
    safe_safety_data = dict(safety_data) if safety_data is not None else {}
    safe_warnings = list(warnings) if warnings is not None else []

    snapshot = operator_snapshot(
        market_context=safe_market_context,
        trade_decision=safe_trade_decision,
        positions=safe_positions,
        pnl_data=safe_daily_state,
        quality_data={},
        safety_data=safe_safety_data,
        warnings=safe_warnings,
        controlled_replacement_section=section,
    )

    return render_operator_snapshot(snapshot)
