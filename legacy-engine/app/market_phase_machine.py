from __future__ import annotations

from typing import Any

from app.morning_truth_state import MARKET_PHASES
from app.nse_time import calendar_market_phase

_TRANSITIONS: dict[str, set[str]] = {
    "PRE_MARKET_PREP": {"PRE_MARKET_WAITING_FOR_OPEN", "MARKET_OPEN_HYDRATING", "MARKET_HOLIDAY_CLOSED", "TRUE_BLOCKED", "UNSAFE_STOPPED"},
    "PRE_MARKET_WAITING_FOR_OPEN": {"MARKET_OPEN_HYDRATING", "PRE_MARKET_PREP", "MARKET_HOLIDAY_CLOSED", "TRUE_BLOCKED"},
    "MARKET_OPEN_HYDRATING": {"MARKET_OPEN_READY", "PAPER_SESSION_STARTING", "PRE_MARKET_WAITING_FOR_OPEN", "TRUE_BLOCKED", "UNSAFE_STOPPED"},
    "MARKET_OPEN_READY": {"PAPER_SESSION_STARTING", "READY_NO_VALID_SETUP_WAITING", "EOD_NO_NEW_ENTRIES", "POST_MARKET_RECONCILED", "TRUE_BLOCKED"},
    "PAPER_SESSION_STARTING": {"PAPER_SESSION_RUNNING", "READY_NO_VALID_SETUP_WAITING", "PAPER_ORDER_READY", "TRUE_BLOCKED"},
    "PAPER_SESSION_RUNNING": {"PAPER_ORDER_READY", "PAPER_POSITION_OPEN", "READY_NO_VALID_SETUP_WAITING", "EOD_NO_NEW_ENTRIES", "TRUE_BLOCKED"},
    "READY_NO_VALID_SETUP_WAITING": {"PAPER_SESSION_RUNNING", "PAPER_ORDER_READY", "EOD_NO_NEW_ENTRIES", "POST_MARKET_RECONCILED"},
    "PAPER_ORDER_READY": {"PAPER_POSITION_OPEN", "PAPER_SESSION_RUNNING", "READY_NO_VALID_SETUP_WAITING", "EOD_NO_NEW_ENTRIES"},
    "PAPER_POSITION_OPEN": {"PAPER_POSITION_MONITORED", "EOD_FORCE_SQUAREOFF", "POST_MARKET_RECONCILED"},
    "PAPER_POSITION_MONITORED": {"EOD_FORCE_SQUAREOFF", "PAPER_POSITION_OPEN", "POST_MARKET_RECONCILED"},
    "EOD_NO_NEW_ENTRIES": {"EOD_FORCE_SQUAREOFF", "POST_MARKET_RECONCILED", "PAPER_SESSION_RUNNING"},
    "EOD_FORCE_SQUAREOFF": {"POST_MARKET_RECONCILED", "TRUE_BLOCKED"},
    "POST_MARKET_RECONCILED": {"PRE_MARKET_PREP"},
    "MARKET_HOLIDAY_CLOSED": {"PRE_MARKET_PREP"},
    "TRUE_BLOCKED": {"PRE_MARKET_PREP"},
    "UNSAFE_STOPPED": set(),
}


def valid_transition(current: str, target: str) -> bool:
    if current not in _TRANSITIONS:
        return target in MARKET_PHASES
    return target in _TRANSITIONS.get(current, set())


def transition(current: str, target: str, context: dict | None = None) -> str:
    if current == target:
        return current
    if target not in MARKET_PHASES:
        return current
    if valid_transition(current, target):
        return target
    return current


def market_phase_from_calendar(calendar: dict | None) -> str:
    return calendar_market_phase(calendar)


def next_safe_command_for_phase(phase: str, truth) -> str:
    commands = {
        "PRE_MARKET_PREP": "nse-start-now",
        "PRE_MARKET_WAITING_FOR_OPEN": "nse-start-now",
        "MARKET_OPEN_HYDRATING": "nse-market-open-validation --paper --no-auto-approval",
        "MARKET_OPEN_READY": "nse-paper-start" if not (truth.paper_session_state and truth.paper_session_state.get("status") in {"RUNNING", "ACTIVE"}) else "nse-paper-watch --once",
        "PAPER_SESSION_STARTING": "nse-paper-watch --once",
        "PAPER_SESSION_RUNNING": "nse-paper-watch --once",
        "READY_NO_VALID_SETUP_WAITING": "nse-paper-watch --once",
        "PAPER_ORDER_READY": "nse-paper-watch --once",
        "PAPER_POSITION_OPEN": "nse-paper-watch --once",
        "PAPER_POSITION_MONITORED": "nse-paper-watch --once",
        "EOD_NO_NEW_ENTRIES": "nse-paper-watch --once",
        "EOD_FORCE_SQUAREOFF": "nse-paper-watch --once",
        "POST_MARKET_RECONCILED": "nse-start-now next morning",
        "MARKET_HOLIDAY_CLOSED": "nse-start-now next morning",
        "TRUE_BLOCKED": "nse-auto-healer --status",
        "UNSAFE_STOPPED": "nse-auto-healer --status",
    }
    return commands.get(phase, "nse-start-now")
