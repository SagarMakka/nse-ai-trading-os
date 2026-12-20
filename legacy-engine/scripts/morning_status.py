#!/usr/bin/env python3
from __future__ import annotations

import json
import shutil
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
IST = ZoneInfo("Asia/Kolkata")

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.morning_truth_state import MorningTruthState, canonical_final30_state, resolve_truth, format_final_dashboard
from app.market_phase_machine import market_phase_from_calendar
from app.nse_time import is_market_open_window
from app.storage import read_json, read_only_state_context
from app.universe_discovery import final_30_lock_status


def credential_hygiene_warning() -> dict:
    return {"count": None, "warning": None, "blocking": False, "inspection_skipped": "SECRET_FILE_INSPECTION_FORBIDDEN"}


def _rj(path: str, default=None):
    val = read_json(path, default)
    return val if val is not None else ({} if isinstance(default, dict) else [] if isinstance(default, list) else default)


def build_status() -> dict:
    with read_only_state_context():
        return _build_status()


def _build_status() -> dict:

    from app.config import load_config
    cfg = load_config()

    from app.exchange_calendar import calendar_status
    calendar = calendar_status(getattr(cfg, "dhan_exchange_segment", "NSE_EQ"))

    from app.dhan_market_data import provider_readiness_state
    provider = provider_readiness_state(cfg)

    from app.auto_healer import auto_healer_section
    healer = auto_healer_section()

    from app.state_guard import paper_entry_allowed
    paper_gate = paper_entry_allowed()

    from app.runtime_guard import runtime_contradictions
    contradictions = runtime_contradictions({})
    if isinstance(contradictions, list):
        contradictions = [str(c) for c in contradictions]

    provider_state = _rj("dhan_provider_state.json", {})
    paper_session_state = _rj("paper_session_state.json", {})
    positions = _rj("positions.json", []) or []
    open_positions = [p for p in positions if isinstance(p, dict) and str(p.get("status", "")).upper() == "OPEN"] if isinstance(positions, list) else []

    today = datetime.now(IST).date().isoformat()
    final30 = final_30_lock_status(today)
    final30_state = canonical_final30_state(final30, provider, session_date=today)

    provider_data = {
        "provider_status": provider.get("provider_status") or provider_state.get("provider_status"),
        "provider_readiness_state": provider.get("provider_readiness_state") or provider_state.get("provider_readiness_state"),
        "cooldown_active": provider.get("cooldown_active") or provider_state.get("cooldown_active", False),
    }

    live_not_allowed = (
        str(cfg.trading_mode).upper() == "PAPER"
        and not bool(cfg.dhan_live_order_enabled)
        and not bool(cfg.allow_live_trading)
    )
    hard_safety = {
        "trading_mode": str(cfg.trading_mode).upper(),
        "LIVE_NOT_ALLOWED": live_not_allowed,
        "live_order_enabled": bool(cfg.dhan_live_order_enabled),
        "allow_live_trading": bool(cfg.allow_live_trading),
        "real_broker_order_path_called": False,
        "credentials_printed": False,
    }

    war_room_state = _rj("war_room_session.json", {})

    state = resolve_truth(
        hard_safety=hard_safety,
        market_calendar=calendar,
        provider=provider_data,
        final30=final30_state,
        paper_session=paper_session_state,
        open_positions=open_positions,
        auto_healer=healer,
        war_room=war_room_state,
        paper_entry_gate={"safe": paper_gate.get("safe"), "blockers": paper_gate.get("blockers")},
        contradictions=contradictions,
        session_date=today,
    )

    if is_market_open_window() and state.market_phase == "POST_MARKET_RECONCILED":
        state.market_phase = "TRUE_BLOCKED"
        state.runtime_contradictions = list(state.runtime_contradictions or []) + [
            "MARKET_PHASE_CONTRADICTION_IST_OPEN_BUT_POST_MARKET"
        ]
    if state.market_phase in {"PRE_MARKET_PREP", "PRE_MARKET_WAITING_FOR_OPEN", "MARKET_OPEN_HYDRATING", "MARKET_OPEN_READY"} and not shutil.which("nse-provider-diagnose"):
        state.runtime_contradictions = list(state.runtime_contradictions or []) + [
            "PROVIDER_DIAGNOSE_WRAPPER_NOT_INSTALLED"
        ]
        state.next_safe_command = "sudo scripts/install_cli_wrappers.sh"

    daily_state = _rj("daily_state.json", {})
    state.trades_today = int(daily_state.get("paper_trades") or daily_state.get("trades") or 0)
    state.no_trade_reason = paper_gate.get("blockers", [None])[0] if paper_gate.get("blockers") else None

    if not state.next_safe_command:
        state.next_safe_command = "nse-start-now"
    state.final_verdict = state.final_verdict_label()

    hygiene = credential_hygiene_warning()
    dashboard = format_final_dashboard(state)
    if hygiene["warning"]:
        dashboard = f"{dashboard}\n\nNON_BLOCKING_WARNINGS:\n{hygiene['warning']}"

    return {
        "final_verdict": state.final_verdict,
        "truth": state.to_dict(),
        "dashboard": dashboard,
        "credential_hygiene": hygiene,
    }


def main() -> int:
    result = build_status()
    print(result["dashboard"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
