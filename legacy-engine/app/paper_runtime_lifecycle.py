from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

from app.stale_state_contract import CURRENT, evaluate_state_payload
from app.storage import read_json

IST = ZoneInfo("Asia/Kolkata")

NO_SESSION = "NO_SESSION"
SESSION_STARTING = "SESSION_STARTING"
SESSION_RUNNING = "SESSION_RUNNING"
ORDER_PLACED = "ORDER_PLACED"
MONITORING_POSITION = "MONITORING_POSITION"
EXITED_CLEAN = "EXITED_CLEAN"
STALE_SESSION_DIAGNOSTIC = "STALE_SESSION_DIAGNOSTIC"
AUTO_APPROVAL_CONTRADICTION = "AUTO_APPROVAL_CONTRADICTION"
STOPPED_CLEAN = "STOPPED_CLEAN"

STOPPED = "STOPPED"
RUNNING_DATE_SCOPED = "RUNNING_DATE_SCOPED"
STOPPED_SESSION_INACTIVE = "STOPPED_SESSION_INACTIVE"
AUTO_APPROVAL_STALE_DIAGNOSTIC = "AUTO_APPROVAL_STALE_DIAGNOSTIC"
AUTO_APPROVAL_WITHOUT_SESSION_BLOCKER = "AUTO_APPROVAL_WITHOUT_SESSION_BLOCKER"
NEUTRALIZED_STALE_SESSION = "NEUTRALIZED_STALE_SESSION"
HISTORICAL_NON_BLOCKING = "HISTORICAL_NON_BLOCKING"
STALE_AUTO_APPROVAL_NEUTRALIZER_COMMAND = (
    "nse-paper-neutralize-stale-approval --paper --reason AUTO_APPROVAL_WITHOUT_SESSION"
)

ACTIVE_SESSION_STATUSES = {
    "PAPER_SESSION_READY",
    "PAPER_SESSION_RUNNING",
    "PAPER_SESSION_NO_VALID_SETUP",
    "PAPER_ORDER_READY",
    "PAPER_SESSION_ORDER_PLACED",
    "PAPER_SESSION_MONITORING_POSITION",
    "PAPER_SESSION_EOD_SQUAREOFF",
    "RUNNING",
    "ACTIVE",
}
ORDER_STATE_STATUSES = {
    "PAPER_ORDER_READY",
    "PAPER_SESSION_ORDER_PLACED",
    "ORDER_PLACED",
    "ENTRY_CONFIRMED",
}
STARTING_STATUSES = {"PAPER_SESSION_STARTING", "STARTING"}
CLEAN_STOP_STATUSES = {
    "PAPER_SESSION_STOPPED_OPERATOR",
    "PAPER_SESSION_STOPPED_MARKET_CLOSED",
    "PAPER_SESSION_EOD_RECONCILED",
    "EOD_RECONCILED_OK",
    "SESSION_CLOSED_CLEAN",
    "STOPPED_CLEAN",
    "STOPPED",
}
RUNNING_AUTO_STATUSES = {"RUNNING", "ACTIVE", "STARTED", "ENABLED", "DATE_SCOPED_ENABLED"}
STOPPED_AUTO_STATUSES = {
    "",
    "STOPPED",
    "DISABLED",
    "OFF",
    "DEFAULT_OFF",
    STOPPED_SESSION_INACTIVE,
    NEUTRALIZED_STALE_SESSION,
}
DRY_RUN_AUTO_STATUSES = {"DRY_RUN", "DRY_RUN_ONLY", "PAPER_AUTO_APPROVAL_DRY_RUN_PASS"}


@dataclass
class PaperRuntimeLifecycle:
    trading_date: str
    paper_session_process_active: bool = False
    paper_session_tmux_active: bool = False
    paper_session_state_file_status: str = "UNKNOWN"
    paper_session_state_source_mode: str = "UNKNOWN"
    paper_session_state_freshness: str = "UNKNOWN_DATE"
    paper_session_current_vs_historical: str = "HISTORICAL_DIAGNOSTIC"
    paper_session_stale_reason: str | None = None
    paper_auto_approval_state: str = STOPPED
    auto_approval_can_run_now: bool = False
    open_positions_count: int = 0
    pending_orders_count: int = 0
    pending_exits_count: int = 0
    latest_order_state: str = "NONE"
    lifecycle_status: str = NO_SESSION
    can_allow_entry: bool = False
    can_allow_auto_approval: bool = False
    can_resume_session: bool = False
    can_start_session: bool = False
    blockers: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    next_safe_action: str = "CHECK_PAPER_SESSION"


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _today_ist(now: datetime | None = None) -> str:
    return (now or _now_utc()).astimezone(IST).date().isoformat()


def _upper(value: Any, default: str = "") -> str:
    text = str(value or default or "").upper().strip()
    return text or default


def _as_list(value: Any) -> list[dict[str, Any]]:
    return [row for row in value if isinstance(row, dict)] if isinstance(value, list) else []


def _position_open(row: dict[str, Any]) -> bool:
    return _upper(row.get("mode"), "PAPER") == "PAPER" and _upper(row.get("status")) == "OPEN"


def _order_status(row: dict[str, Any]) -> str:
    return _upper(row.get("status") or row.get("order_status") or row.get("state"), "UNKNOWN")


def _order_ts(row: dict[str, Any]) -> str:
    return str(row.get("updated_at") or row.get("created_at") or row.get("timestamp") or "")


def _pending_order(row: dict[str, Any]) -> bool:
    status = _order_status(row)
    if bool(row.get("blocked")):
        return False
    return status in {
        "PENDING",
        "OPEN",
        "TRIGGER_PENDING",
        "PAPER_ORDER_READY",
        "PAPER_SESSION_ORDER_PLACED",
        "ORDER_PLACED",
        "ENTRY_CONFIRMED",
    }


def _pending_exit(row: dict[str, Any]) -> bool:
    status = _order_status(row)
    side = _upper(row.get("side") or row.get("direction") or row.get("transaction_type"))
    reason = _upper(row.get("exit_reason") or row.get("reason"))
    return bool(status in {"EXIT_PENDING", "PENDING_EXIT"} or (side in {"SELL", "EXIT"} and "EXIT" in reason and _pending_order(row)))


def _latest_order_state(orders: list[dict[str, Any]]) -> str:
    if not orders:
        return "NONE"
    latest = sorted(orders, key=_order_ts)[-1]
    status = _order_status(latest)
    if status in {"COMPLETE", "COMPLETED", "FILLED", "EXECUTED"}:
        return "FILLED_OR_COMPLETED"
    if status in {"CANCELLED", "CANCELED", "REJECTED", "BLOCKED"}:
        return "CLOSED_OR_REJECTED"
    if _pending_exit(latest):
        return "PENDING_EXIT"
    if _pending_order(latest):
        return "PENDING_OR_PLACED"
    return status or "UNKNOWN"


def _detect_tmux_active() -> bool:
    try:
        from app.paper_session_control import CANONICAL_PAPER_SESSION, tmux_session_exists

        return bool(tmux_session_exists(CANONICAL_PAPER_SESSION))
    except Exception:
        return False


def _detect_process_active() -> bool:
    try:
        from app.paper_session_control import canonical_paper_session_active

        return bool(canonical_paper_session_active())
    except Exception:
        return False


def _classify_auto_approval(
    auto_state: dict[str, Any],
    *,
    today: str,
    session_active: bool,
    market_open: bool | None,
    open_positions_count: int,
) -> tuple[str, bool, list[str], list[str]]:
    enabled = bool(auto_state.get("enabled"))
    raw_status = _upper(auto_state.get("status"))
    raw_date = str(auto_state.get("date") or "")
    date_ok = raw_date == today
    blockers: list[str] = []
    warnings: list[str] = []

    if raw_status in DRY_RUN_AUTO_STATUSES or bool(auto_state.get("dry_run")):
        return "DRY_RUN_ONLY", False, blockers, warnings
    if enabled and raw_status in RUNNING_AUTO_STATUSES and date_ok and session_active:
        return RUNNING_DATE_SCOPED, True, blockers, warnings
    if enabled and raw_status in RUNNING_AUTO_STATUSES and date_ok and not session_active:
        if market_open is False and open_positions_count == 0:
            warnings.append("AUTO_APPROVAL_HISTORICAL_SESSION_INACTIVE")
            return STOPPED_SESSION_INACTIVE, False, blockers, warnings
        blockers.append("AUTO_APPROVAL_WITHOUT_SESSION")
        return AUTO_APPROVAL_WITHOUT_SESSION_BLOCKER, False, blockers, warnings
    if enabled and raw_status in RUNNING_AUTO_STATUSES and not date_ok:
        warnings.append("AUTO_APPROVAL_STALE_DATE_DIAGNOSTIC")
        return AUTO_APPROVAL_STALE_DIAGNOSTIC, False, blockers, warnings
    if not enabled and raw_status in {STOPPED_SESSION_INACTIVE, NEUTRALIZED_STALE_SESSION}:
        return STOPPED_SESSION_INACTIVE, False, blockers, warnings
    if not enabled and raw_status in STOPPED_AUTO_STATUSES:
        return STOPPED, False, blockers, warnings
    if not enabled and raw_status in RUNNING_AUTO_STATUSES:
        blockers.append("AUTO_APPROVAL_STATUS_RUNNING_BUT_DISABLED")
        return AUTO_APPROVAL_STALE_DIAGNOSTIC, False, blockers, warnings
    if enabled:
        blockers.append("AUTO_APPROVAL_AMBIGUOUS_STATE")
        return AUTO_APPROVAL_WITHOUT_SESSION_BLOCKER if not session_active else "AMBIGUOUS_BLOCKED", False, blockers, warnings
    return STOPPED, False, blockers, warnings


def build_paper_runtime_lifecycle(
    *,
    cfg: Any | None = None,
    paper_session_state: dict[str, Any] | None = None,
    auto_approval_state: dict[str, Any] | None = None,
    orders: list[dict[str, Any]] | None = None,
    positions: list[dict[str, Any]] | None = None,
    session_process_active: bool | None = None,
    session_tmux_active: bool | None = None,
    market_open: bool | None = None,
    now: datetime | None = None,
) -> PaperRuntimeLifecycle:
    _ = cfg
    now = now or _now_utc()
    today = _today_ist(now)
    state = paper_session_state if isinstance(paper_session_state, dict) else read_json("paper_session_state.json", {}) or {}
    if not isinstance(state, dict):
        state = {}
    auto = auto_approval_state if isinstance(auto_approval_state, dict) else read_json("war_room_paper_auto_approval.json", {}) or {}
    if not isinstance(auto, dict):
        auto = {}
    order_rows = _as_list(orders if orders is not None else read_json("orders.json", []) or [])
    position_rows = _as_list(positions if positions is not None else read_json("positions.json", []) or [])

    contract = evaluate_state_payload(
        state,
        file_name="paper_session_state.json",
        now=now,
        max_current_age_seconds=15 * 60,
        can_block_if_current=True,
        can_greenlight_if_current=False,
        next_safe_action_current="CHECK_RUNTIME_PROCESS_EVIDENCE",
        next_safe_action_stale="IGNORE_HISTORICAL_SESSION_STATE",
    )
    process_active = _detect_process_active() if session_process_active is None else bool(session_process_active)
    tmux_active = _detect_tmux_active() if session_tmux_active is None else bool(session_tmux_active)
    process_evidence = bool(process_active or tmux_active)
    state_status = _upper(state.get("status"), "UNKNOWN")
    state_current = contract.freshness_class == CURRENT
    state_claims_active = state_status in ACTIVE_SESSION_STATUSES or state_status in STARTING_STATUSES
    active_session = bool(
        process_evidence
        and (
            state_status in ACTIVE_SESSION_STATUSES
            or state_status in STARTING_STATUSES
            or state_status in {"UNKNOWN", "NOT_RUNNING", ""}
        )
    )
    process_only_active = bool(active_session and state_status in {"UNKNOWN", "NOT_RUNNING", ""})

    open_positions = [row for row in position_rows if _position_open(row)]
    pending_orders = [row for row in order_rows if _pending_order(row)]
    pending_exits = [row for row in order_rows if _pending_exit(row)]
    latest_order_state = _latest_order_state(order_rows)

    auto_state, auto_can_run, auto_blockers, auto_warnings = _classify_auto_approval(
        auto,
        today=today,
        session_active=active_session,
        market_open=market_open,
        open_positions_count=len(open_positions),
    )
    blockers: list[str] = list(auto_blockers)
    warnings: list[str] = list(auto_warnings)

    if open_positions:
        lifecycle = MONITORING_POSITION
        can_start = False
        can_resume = bool(not active_session)
        can_entry = False
        next_action = "MONITOR_OPEN_POSITION" if active_session else "RESUME_PAPER_SESSION_MONITORING"
        if not active_session:
            blockers.append("SESSION_NOT_RUNNING_WITH_OPEN_POSITION")
    elif auto_state == AUTO_APPROVAL_WITHOUT_SESSION_BLOCKER:
        lifecycle = AUTO_APPROVAL_CONTRADICTION
        can_start = False
        can_resume = False
        can_entry = False
        next_action = STALE_AUTO_APPROVAL_NEUTRALIZER_COMMAND
    elif active_session and state_status in ORDER_STATE_STATUSES:
        lifecycle = ORDER_PLACED
        can_start = False
        can_resume = False
        can_entry = False
        next_action = "MONITOR_ORDER_OR_POSITION"
    elif active_session:
        lifecycle = SESSION_RUNNING
        can_start = False
        can_resume = False
        can_entry = True
        next_action = "EVALUATE_DATA_READY_SYMBOLS"
        if process_only_active:
            warnings.append("SESSION_PROCESS_ACTIVE_STATE_FILE_MISSING")
        elif not state_current:
            warnings.append("SESSION_PROCESS_ACTIVE_STATE_FILE_STALE")
    elif process_evidence and state_status in STARTING_STATUSES:
        lifecycle = SESSION_STARTING
        can_start = False
        can_resume = True
        can_entry = False
        next_action = "WAIT_FOR_PAPER_SESSION_READY"
    elif state_claims_active:
        lifecycle = STALE_SESSION_DIAGNOSTIC
        can_start = auto_state not in {AUTO_APPROVAL_WITHOUT_SESSION_BLOCKER, "AMBIGUOUS_BLOCKED"}
        can_resume = False
        can_entry = False
        next_action = "START_PAPER_SESSION" if can_start else STALE_AUTO_APPROVAL_NEUTRALIZER_COMMAND
        blockers.append("SESSION_NOT_RUNNING")
        if not state_current:
            blockers.append("STALE_SESSION_STATE")
        if state_status in ORDER_STATE_STATUSES or latest_order_state in {"PENDING_OR_PLACED", "FILLED_OR_COMPLETED"}:
            warnings.append("ORDER_STATE_HISTORICAL_DIAGNOSTIC")
    elif pending_exits:
        lifecycle = STALE_SESSION_DIAGNOSTIC
        can_start = False
        can_resume = False
        can_entry = False
        next_action = "REVIEW_PENDING_PAPER_EXIT"
        blockers.append("PENDING_EXIT_WITHOUT_SESSION")
    elif latest_order_state in {"FILLED_OR_COMPLETED", "CLOSED_OR_REJECTED"} or state_status in CLEAN_STOP_STATUSES:
        lifecycle = EXITED_CLEAN if latest_order_state == "FILLED_OR_COMPLETED" else STOPPED_CLEAN
        can_start = auto_state not in {AUTO_APPROVAL_WITHOUT_SESSION_BLOCKER, "AMBIGUOUS_BLOCKED"}
        can_resume = False
        can_entry = False
        next_action = "START_PAPER_SESSION" if can_start else "CHECK_PAPER_SESSION"
        warnings.append("ORDER_STATE_HISTORICAL_DIAGNOSTIC") if latest_order_state in {"PENDING_OR_PLACED", "FILLED_OR_COMPLETED"} else None
    else:
        lifecycle = NO_SESSION
        can_start = auto_state not in {AUTO_APPROVAL_WITHOUT_SESSION_BLOCKER, "AMBIGUOUS_BLOCKED"}
        can_resume = False
        can_entry = False
        next_action = "START_PAPER_SESSION" if can_start else "CHECK_PAPER_SESSION"
        if market_open is True:
            blockers.append("SESSION_NOT_RUNNING")

    blockers = list(dict.fromkeys(str(item) for item in blockers if item))
    warnings = list(dict.fromkeys(str(item) for item in warnings if item))
    return PaperRuntimeLifecycle(
        trading_date=today,
        paper_session_process_active=process_active,
        paper_session_tmux_active=tmux_active,
        paper_session_state_file_status=state_status,
        paper_session_state_source_mode=contract.source_mode,
        paper_session_state_freshness=contract.freshness_class,
        paper_session_current_vs_historical=contract.current_vs_historical,
        paper_session_stale_reason=contract.stale_reason,
        paper_auto_approval_state=auto_state,
        auto_approval_can_run_now=auto_can_run,
        open_positions_count=len(open_positions),
        pending_orders_count=len(pending_orders),
        pending_exits_count=len(pending_exits),
        latest_order_state=latest_order_state,
        lifecycle_status=lifecycle,
        can_allow_entry=can_entry,
        can_allow_auto_approval=auto_can_run,
        can_resume_session=can_resume,
        can_start_session=can_start,
        blockers=blockers,
        warnings=warnings,
        next_safe_action=next_action,
    )


def lifecycle_to_dict(lifecycle: PaperRuntimeLifecycle | dict[str, Any]) -> dict[str, Any]:
    if isinstance(lifecycle, dict):
        return dict(lifecycle)
    return asdict(lifecycle)


def canonical_paper_runtime_lifecycle(**kwargs: Any) -> dict[str, Any]:
    return lifecycle_to_dict(build_paper_runtime_lifecycle(**kwargs))
