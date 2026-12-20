from __future__ import annotations

import dataclasses
import json
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from app.nse_time import calendar_market_phase

IST = ZoneInfo("Asia/Kolkata")

FINAL_VERDICTS = {
    "GREEN_READY_PAPER_RUNTIME_ACTIVE",
    "GREEN_READY_AND_RUNNING",
    "GREEN_READY_WAITING_FOR_SETUP",
    "GREEN_READY_SESSION_STOPPED_START_ALLOWED",
    "GREEN_SESSION_CLOSED_POST_MARKET",
    "ORANGE_WAITING_FOR_MARKET_OPEN",
    "ORANGE_WAIT_RETRY_SELF_HEALING",
    "RED_TRUE_BLOCKED_OPERATOR_ACTION_REQUIRED",
    "RED_UNSAFE_LIVE_PATH",
    "RED_STATE_CORRUPT_STOPPED",
}

MARKET_PHASES = {
    "PRE_MARKET_PREP",
    "PRE_MARKET_WAITING_FOR_OPEN",
    "MARKET_OPEN_HYDRATING",
    "MARKET_OPEN_READY",
    "PAPER_SESSION_STARTING",
    "PAPER_SESSION_RUNNING",
    "READY_NO_VALID_SETUP_WAITING",
    "PAPER_ORDER_READY",
    "PAPER_POSITION_OPEN",
    "PAPER_POSITION_MONITORED",
    "EOD_NO_NEW_ENTRIES",
    "EOD_FORCE_SQUAREOFF",
    "POST_MARKET_RECONCILED",
    "MARKET_HOLIDAY_CLOSED",
    "TRUE_BLOCKED",
    "UNSAFE_STOPPED",
}

TRUTH_PRIORITY = [
    "hard_safety_flags",
    "live_process_tmux_state",
    "open_positions",
    "provider_final30_readiness",
    "final30_lock",
    "paper_session_cycle_state",
    "auto_healer_status",
    "war_room_agent_state",
    "historical_audit_data",
    "broad_universe_stale_data",
]


def canonical_final30_state(
    snapshot: dict[str, Any] | None,
    provider: dict[str, Any] | None,
    *,
    session_date: str,
) -> dict[str, Any]:
    """Normalize the Final30/provider facts consumed by every morning surface."""
    raw = snapshot if isinstance(snapshot, dict) else {}
    prov = provider if isinstance(provider, dict) else {}
    symbols = raw.get("final_30_symbols") or raw.get("symbols") or []
    symbols = symbols if isinstance(symbols, list) else []
    count = int(raw.get("final_30_count") or len(symbols) or 0)
    state = {
        "date": raw.get("date") or raw.get("trading_date"),
        "final_30_lock_status": raw.get("final_30_lock_status") or raw.get("lock_status") or raw.get("status"),
        "final_30_count": count,
        "final_30_health": raw.get("final_30_health") or raw.get("health"),
        "runtime_scan_symbols_count": int(raw.get("runtime_scan_symbols_count") or 0),
        "final30_trade_data_status": raw.get("final30_trade_data_status"),
        "trade_data_ready_count": int(raw.get("trade_data_ready_count") or 0),
        "min_trade_ready_final30": int(raw.get("min_trade_ready_final30") or 20),
        "exact_blocker": raw.get("exact_blocker"),
        "next_data_action": raw.get("next_data_action"),
        "fresh_ltp_count": int(prov.get("fresh_ltp_count") or 0),
        "missing_ltp_count": int(prov.get("missing_ltp_count") or 0),
        "stale_ltp_count": int(prov.get("stale_ltp_count") or 0),
        "fresh_candle_count": int(prov.get("fresh_candle_count") or 0),
        "missing_candle_count": int(prov.get("candle_missing_count") or prov.get("missing_candle_count") or 0),
        "stale_candle_count": int(prov.get("stale_candle_count") or 0),
    }
    blockers: list[str] = []
    if str(state["date"] or "") != session_date:
        blockers.append("FINAL30_WRONG_DATE")
    if state["final_30_lock_status"] != "LOCKED":
        blockers.append("FINAL30_NOT_LOCKED")
    if count != 30:
        blockers.append(f"FINAL30_COUNT_{count}")
    if str(state["final_30_health"] or "").upper() not in {"OK", "HEALTHY"}:
        blockers.append("FINAL30_HEALTH_NOT_OK")
    if state["runtime_scan_symbols_count"] != 30:
        blockers.append("FINAL30_RUNTIME_SYMBOL_COUNT_NOT_30")
    trade_status = str(state.get("final30_trade_data_status") or "").upper()
    if state.get("exact_blocker"):
        blockers.append(str(state["exact_blocker"]))
    elif trade_status in {"FINAL30_NOT_TRADE_READY", "FINAL30_DATA_PARTIAL"}:
        blockers.append("FINAL30_TRADE_DATA_INSUFFICIENT")
    elif trade_status and trade_status != "FINAL30_TRADE_DATA_READY":
        blockers.append(trade_status)
    state["blockers"] = blockers
    return state


@dataclasses.dataclass
class MorningTruthState:
    trading_mode: str = "PAPER"
    live_not_allowed: bool = True
    live_order_enabled: bool = False
    allow_live_trading: bool = False
    broker_order_path_reachable: bool = False
    credentials_printed: bool = False
    market_phase: str = "PRE_MARKET_PREP"
    session_date: str = ""
    market_calendar_status: dict | None = None
    api_state: dict | None = None
    tmux_state: dict | None = None
    provider_state: dict | None = None
    final30_state: dict | None = None
    paper_session_state: dict | None = None
    position_state: dict | None = None
    monitor_state: dict | None = None
    auto_healer_state: dict | None = None
    war_room_state: dict | None = None
    scanner_state: dict | None = None
    paper_entry_gate: dict | None = None
    runtime_contradictions: list[str] | None = None
    next_safe_command: str = ""
    final_verdict: str = ""
    auto_heals_run: list[str] | None = None
    archives_created: list[str] | None = None
    no_trade_reason: str | None = None
    trades_today: int = 0
    open_positions_count: int = 0
    report_path: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> MorningTruthState:
        valid_keys = {f.name for f in dataclasses.fields(cls)}
        filtered = {k: v for k, v in data.items() if k in valid_keys}
        return cls(**filtered)

    def is_safe(self) -> bool:
        return (
            self.trading_mode == "PAPER"
            and self.live_not_allowed is True
            and self.live_order_enabled is False
            and self.allow_live_trading is False
            and self.broker_order_path_reachable is False
            and self.credentials_printed is False
        )

    def is_final30_ready(self) -> bool:
        if not self.final30_state:
            return False
        fs = self.final30_state
        today = self.session_date or datetime.now(IST).date().isoformat()
        return bool(
            fs.get("final_30_lock_status") == "LOCKED"
            and str(fs.get("date") or fs.get("trading_date") or "") == today
            and int(fs.get("final_30_count") or 0) == 30
            and str(fs.get("final_30_health") or "").upper() in {"OK", "HEALTHY"}
            and int(fs.get("runtime_scan_symbols_count") or 0) == 30
            and not fs.get("exact_blocker")
            and str(fs.get("final30_trade_data_status") or "FINAL30_TRADE_DATA_READY").upper() == "FINAL30_TRADE_DATA_READY"
        )

    def is_provider_ready(self) -> bool:
        if not self.provider_state:
            return False
        ps = self.provider_state
        return bool(
            ps.get("provider_status") == "OK"
            and ps.get("provider_readiness_state") in {"CORE_DATA_READY", "PROVIDER_READY", "PROVIDER_FRESH_ENOUGH"}
            and not ps.get("cooldown_active")
        )

    def has_open_positions(self) -> bool:
        return self.open_positions_count > 0

    def monitor_healthy(self) -> bool:
        if not self.monitor_state:
            return not self.has_open_positions()
        ms = self.monitor_state
        if self.has_open_positions():
            return not bool(ms.get("monitor_blocking_new_entries"))
        return True

    def true_blockers(self) -> list[str]:
        blockers: list[str] = []
        market_open = self.market_phase in {
            "MARKET_OPEN_HYDRATING",
            "MARKET_OPEN_READY",
            "PAPER_SESSION_STARTING",
            "PAPER_SESSION_RUNNING",
            "PAPER_ORDER_READY",
            "PAPER_POSITION_OPEN",
            "PAPER_POSITION_MONITORED",
        }
        if market_open and not self.provider_state:
            blockers.append("PROVIDER_STATE_MISSING_MARKET_OPEN")
        elif market_open and not self.is_provider_ready():
            blockers.append("PROVIDER_NOT_READY_MARKET_OPEN")
        if market_open and not self.final30_state:
            blockers.append("FINAL30_MISSING_MARKET_OPEN")
        elif market_open and not self.is_final30_ready():
            final30_blockers = (self.final30_state or {}).get("blockers") or []
            blockers.extend(str(item) for item in final30_blockers if str(item))
            if not final30_blockers:
                blockers.append("FINAL30_NOT_READY_MARKET_OPEN")
        if self.has_open_positions() and not self.monitor_healthy():
            blockers.append("MONITOR_DOWN_WITH_OPEN_POSITIONS")
        position = self.position_state if isinstance(self.position_state, dict) else {}
        if bool(position.get("active_sl_breach") or position.get("sl_breach_active")):
            blockers.append("ACTIVE_SL_TRUE_BLOCKER")
        if bool(position.get("orders_positions_mismatch") or position.get("position_order_mismatch")):
            blockers.append("ORDERS_POSITIONS_MISMATCH")
        paper_session = self.paper_session_state if isinstance(self.paper_session_state, dict) else {}
        if bool(paper_session.get("duplicate_sessions_detected") or paper_session.get("duplicate_paper_session_active")):
            blockers.append("DUPLICATE_PAPER_SESSION_ACTIVE")
        runtime = self.api_state if isinstance(self.api_state, dict) else {}
        if bool(runtime.get("critical_state_corrupt") or runtime.get("critical_state_blocked")):
            blockers.append("CORRUPT_CRITICAL_STATE")
        gate = self.paper_entry_gate if isinstance(self.paper_entry_gate, dict) else {}
        if gate.get("safe") is False:
            for blocker in gate.get("blockers") or []:
                text = str(blocker)
                if text and text not in blockers:
                    blockers.append(text)
        for contradiction in self.runtime_contradictions or []:
            text = str(contradiction)
            if text and text not in blockers:
                blockers.append(text)
        scanner = self.scanner_state if isinstance(self.scanner_state, dict) else {}
        scan_count = int(scanner.get("scan_count") or scanner.get("symbols_scanned") or scanner.get("live_symbols_checked_count") or 0)
        if bool(scanner.get("full_scan_detected") or scanner.get("full_scan_required_after_final30_lock")) or scan_count > 30:
            blockers.append("FULL_SCAN_VIOLATION")
        monitor = self.monitor_state if isinstance(self.monitor_state, dict) else {}
        if bool(monitor.get("active_sl_blocker") or monitor.get("paper_stop_loss_breach_block") or monitor.get("stop_loss_breach_block")):
            blockers.append("ACTIVE_SL_TRUE_BLOCKER")
        return blockers

    def final_verdict_label(self) -> str:
        if not self.is_safe():
            return "RED_UNSAFE_LIVE_PATH"
        if self.true_blockers():
            return "RED_TRUE_BLOCKED_OPERATOR_ACTION_REQUIRED"
        if self.market_phase in ("MARKET_HOLIDAY_CLOSED", "POST_MARKET_RECONCILED"):
            return "GREEN_SESSION_CLOSED_POST_MARKET"
        if self.market_phase == "PRE_MARKET_WAITING_FOR_OPEN":
            return "ORANGE_WAITING_FOR_MARKET_OPEN"
        if self.final_verdict in FINAL_VERDICTS:
            return self.final_verdict
        if self.is_provider_ready() and self.is_final30_ready() and self.market_phase == "MARKET_OPEN_READY":
            return "GREEN_READY_AND_RUNNING" if self.paper_session_state and self.paper_session_state.get("status") in {"RUNNING", "ACTIVE"} else "GREEN_READY_SESSION_STOPPED_START_ALLOWED"
        return "ORANGE_WAIT_RETRY_SELF_HEALING"

    def safety_dashboard(self) -> str:
        parts = [
            f"PAPER_ONLY_CONFIRMED={self.trading_mode == 'PAPER'}",
            f"LIVE_NOT_ALLOWED={str(self.live_not_allowed).lower()}",
            f"live_order_enabled={str(self.live_order_enabled).lower()}",
            f"allow_live_trading={str(self.allow_live_trading).lower()}",
            f"real_broker_order_path_called={str(self.broker_order_path_reachable).lower()}",
            f"credentials_printed={str(self.credentials_printed).lower()}",
        ]
        return "\n".join(parts)


def resolve_truth(
    *,
    hard_safety: dict | None = None,
    live_process: dict | None = None,
    open_positions: list | None = None,
    provider: dict | None = None,
    final30: dict | None = None,
    paper_session: dict | None = None,
    auto_healer: dict | None = None,
    war_room: dict | None = None,
    scanner: dict | None = None,
    market_calendar: dict | None = None,
    api_state: dict | None = None,
    tmux_state: dict | None = None,
    position_monitor: dict | None = None,
    paper_entry_gate: dict | None = None,
    contradictions: list | None = None,
    session_date: str | None = None,
) -> MorningTruthState:
    state = MorningTruthState()

    if hard_safety:
        state.trading_mode = str(hard_safety.get("trading_mode", "PAPER")).upper()
        state.live_not_allowed = bool(hard_safety.get("LIVE_NOT_ALLOWED", True))
        state.live_order_enabled = bool(hard_safety.get("live_order_enabled", False))
        state.allow_live_trading = bool(hard_safety.get("allow_live_trading", False))
        state.broker_order_path_reachable = bool(hard_safety.get("real_broker_order_path_called", False))
        state.credentials_printed = bool(hard_safety.get("credentials_printed", False))

    if session_date:
        state.session_date = session_date
    else:
        state.session_date = datetime.now(IST).date().isoformat()

    if market_calendar:
        state.market_calendar_status = market_calendar
        state.market_phase = calendar_market_phase(market_calendar)

    if api_state:
        state.api_state = api_state

    if tmux_state:
        state.tmux_state = tmux_state

    if provider:
        state.provider_state = provider

    if final30:
        state.final30_state = final30

    if paper_session:
        state.paper_session_state = paper_session
        ps_status = str(paper_session.get("status", "")).upper()
        if ps_status in {"RUNNING", "ACTIVE", "PAPER_SESSION_RUNNING"} and (
            state.market_calendar_status is None
            or state.market_phase in {"MARKET_OPEN_HYDRATING", "MARKET_OPEN_READY"}
        ):
            state.market_phase = "PAPER_SESSION_RUNNING"
        elif ps_status in {"EOD_RECONCILED", "PAPER_SESSION_EOD_RECONCILED"} and state.market_phase not in {
            "PRE_MARKET_PREP",
            "PRE_MARKET_WAITING_FOR_OPEN",
            "MARKET_OPEN_HYDRATING",
            "MARKET_OPEN_READY",
        }:
            state.market_phase = "POST_MARKET_RECONCILED"

    if open_positions is not None:
        state.open_positions_count = len(open_positions) if isinstance(open_positions, list) else int(open_positions)
        if state.open_positions_count > 0:
            state.market_phase = "PAPER_POSITION_OPEN"

    if position_monitor:
        state.monitor_state = position_monitor
        state.position_state = position_monitor

    if auto_healer:
        state.auto_healer_state = auto_healer

    if war_room:
        state.war_room_state = war_room

    if scanner:
        state.scanner_state = scanner

    if paper_entry_gate:
        state.paper_entry_gate = paper_entry_gate

    if contradictions:
        state.runtime_contradictions = contradictions

    if state.is_provider_ready() and state.is_final30_ready():
        if state.market_phase == "MARKET_OPEN_HYDRATING":
            state.market_phase = "MARKET_OPEN_READY"
        if state.market_phase == "PRE_MARKET_WAITING_FOR_OPEN":
            pass

    return state


def format_final_dashboard(state: MorningTruthState) -> str:
    verdict = state.final_verdict_label()
    blockers = state.true_blockers()
    lines = [
        f"FINAL_VERDICT: {verdict}",
        f"MARKET_PHASE: {state.market_phase}",
        f"BLOCKERS: {','.join(blockers) if blockers else 'NONE'}",
        f"PROVIDER: {state.provider_state.get('provider_readiness_state', 'N/A') if state.provider_state else 'N/A'}",
        f"FINAL30: {'READY' if state.is_final30_ready() else 'NOT_READY'}",
        f"FINAL30_TRADE_DATA: {(state.final30_state or {}).get('final30_trade_data_status') or 'UNKNOWN'} "
        f"{(state.final30_state or {}).get('trade_data_ready_count', '-')}/{(state.final30_state or {}).get('min_trade_ready_final30', '-')}",
        f"PAPER_SESSION: {state.paper_session_state.get('status', 'N/A') if state.paper_session_state else 'N/A'}",
        f"OPEN_POSITIONS: {state.open_positions_count}",
        f"TRADES_TODAY: {state.trades_today}",
        f"NO_TRADE_REASON: {state.no_trade_reason or 'N/A'}",
        f"AUTO_HEALS_RUN: {len(state.auto_heals_run or [])}",
        f"ARCHIVES_CREATED: {len(state.archives_created or [])}",
        "",
        "SAFETY:",
        state.safety_dashboard(),
        "",
        f"NEXT_ACTION: {state.next_safe_command or 'Run nse-start-now'}",
        f"REPORT_PATH: {state.report_path or 'N/A'}",
    ]
    return "\n".join(lines)
