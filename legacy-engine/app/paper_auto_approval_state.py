from __future__ import annotations

from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from app.storage import read_json

IST = ZoneInfo("Asia/Kolkata")
AUTO_APPROVAL_FILE = "war_room_paper_auto_approval.json"

STOPPED = "STOPPED"
DRY_RUN_ONLY = "DRY_RUN_ONLY"
RUNNING_DATE_SCOPED = "RUNNING_DATE_SCOPED"
AMBIGUOUS_BLOCKED = "AMBIGUOUS_BLOCKED"
SUSPENDED_CLOSED_SESSION = "SUSPENDED_CLOSED_SESSION"
STOPPED_SESSION_INACTIVE = "STOPPED_SESSION_INACTIVE"
AUTO_APPROVAL_WITHOUT_SESSION_BLOCKER = "AUTO_APPROVAL_WITHOUT_SESSION_BLOCKER"
AUTO_APPROVAL_STALE_DIAGNOSTIC = "AUTO_APPROVAL_STALE_DIAGNOSTIC"
NEUTRALIZED_STALE_SESSION = "NEUTRALIZED_STALE_SESSION"
STALE_AUTO_APPROVAL_NEUTRALIZER_COMMAND = (
    "nse-paper-neutralize-stale-approval --paper --reason AUTO_APPROVAL_WITHOUT_SESSION"
)

CLEAN_CLOSED_SESSION_STATUSES = {
    "PAPER_SESSION_STOPPED_OPERATOR",
    "PAPER_SESSION_STOPPED_MARKET_CLOSED",
    "PAPER_SESSION_EOD_RECONCILED",
    "EOD_RECONCILED_OK",
}
LIFECYCLE_STOP_REASONS = {"session_stopped_cleanly", "market_closed", "eod_reconciled"}

RUNNING_RAW_STATUSES = {"RUNNING", "ACTIVE", "STARTED", "ENABLED", "DATE_SCOPED_ENABLED"}
STOPPED_RAW_STATUSES = {
    "",
    "STOPPED",
    "DISABLED",
    "OFF",
    "DEFAULT_OFF",
    STOPPED_SESSION_INACTIVE,
    NEUTRALIZED_STALE_SESSION,
}
DRY_RUN_RAW_STATUSES = {"DRY_RUN", "DRY_RUN_ONLY", "PAPER_AUTO_APPROVAL_DRY_RUN_PASS"}


def _cfg_bool(cfg: Any, name: str, default: bool = False) -> bool:
    try:
        return bool(getattr(cfg, name, default))
    except Exception:
        return default


def _today_ist() -> str:
    return datetime.now(IST).date().isoformat()


def _paper_safe(cfg: Any | None) -> bool:
    if cfg is None:
        return True
    trading_mode = str(getattr(cfg, "trading_mode", "PAPER") or "PAPER").upper()
    return (
        trading_mode == "PAPER"
        and not _cfg_bool(cfg, "allow_live_trading", False)
        and not _cfg_bool(cfg, "dhan_live_order_enabled", False)
    )


def raw_paper_auto_approval_state() -> dict[str, Any]:
    state = read_json(AUTO_APPROVAL_FILE, {}) or {}
    return state if isinstance(state, dict) else {}


def canonical_paper_auto_approval(
    cfg: Any | None = None,
    *,
    state: dict[str, Any] | None = None,
    today: str | None = None,
    market_open: bool | None = None,
    session_active: bool | None = None,
    session_status: str | None = None,
    open_positions_count: int | None = None,
) -> dict[str, Any]:
    """Return one canonical paper-auto-approval state.

    Canonical states:
    - STOPPED: approval is off or config is off.
    - DRY_RUN_ONLY: dry-run check is allowed, but paper order placement is not.
    - RUNNING_DATE_SCOPED: paper-only approval is enabled for today.
    - SUSPENDED_CLOSED_SESSION: stale running state is lifecycle-inactive.
    - AMBIGUOUS_BLOCKED: runtime/config fields disagree; block new entries.

    This function never enables live trading and never returns can_place_paper_order=True
    unless PAPER safety flags are intact, runtime state is enabled, raw state is running,
    and date equals today's IST date.
    """
    raw = dict(state if state is not None else raw_paper_auto_approval_state())
    today = str(today or _today_ist())
    cfg_intends_auto = _cfg_bool(cfg, "paper_auto_approval", False)
    enabled = bool(raw.get("enabled"))
    raw_status = str(raw.get("status") or "").upper()
    date_value = raw.get("date")
    date_ok = str(date_value or "") == today
    blocker: str | None = None

    lifecycle_closed = bool(
        session_active is False
        and open_positions_count is not None
        and int(open_positions_count) == 0
        and (
            market_open is False
            or str(session_status or "").upper() in CLEAN_CLOSED_SESSION_STATUSES
        )
    )

    if raw_status in DRY_RUN_RAW_STATUSES or bool(raw.get("dry_run")):
        canonical = DRY_RUN_ONLY
        blocker = "PAPER_AUTO_APPROVAL_DRY_RUN_ONLY"
    elif not _paper_safe(cfg):
        canonical = AMBIGUOUS_BLOCKED
        blocker = "PAPER_SAFETY_FLAGS_UNSAFE"
    elif enabled and raw_status in RUNNING_RAW_STATUSES and date_ok and lifecycle_closed:
        canonical = SUSPENDED_CLOSED_SESSION
        blocker = None
    elif enabled and raw_status in RUNNING_RAW_STATUSES and date_ok and session_active is False:
        canonical = AUTO_APPROVAL_WITHOUT_SESSION_BLOCKER if market_open is not False else STOPPED_SESSION_INACTIVE
        blocker = "AUTO_APPROVAL_WITHOUT_SESSION" if market_open is not False else None
    elif enabled and raw_status in RUNNING_RAW_STATUSES and not date_ok and session_active is False:
        canonical = AUTO_APPROVAL_STALE_DIAGNOSTIC
        blocker = None
    elif enabled and raw_status in RUNNING_RAW_STATUSES and date_ok:
        if raw.get("session_generation") in {None, ""} or raw.get("session_id") in {None, ""}:
            canonical = AMBIGUOUS_BLOCKED
            blocker = "PAPER_AUTO_APPROVAL_MISSING_SESSION_BINDING"
        else:
            from app.state_guard import paper_entry_allowed
            gate = paper_entry_allowed(cfg, skip_contradictions=True, skip_lifecycle=True)
            if not gate["safe"]:
                canonical = AMBIGUOUS_BLOCKED
                blocker = f"PAPER_ENTRY_GATE_BLOCKED:{';'.join(gate['blockers'][:3])}"
            else:
                canonical = RUNNING_DATE_SCOPED
                blocker = None
    elif not enabled and raw_status in {STOPPED_SESSION_INACTIVE, NEUTRALIZED_STALE_SESSION}:
        canonical = STOPPED_SESSION_INACTIVE
        blocker = None
    elif not enabled and raw_status in STOPPED_RAW_STATUSES:
        canonical = STOPPED
        blocker = None
    elif enabled and not raw_status:
        canonical = AMBIGUOUS_BLOCKED
        blocker = "PAPER_AUTO_APPROVAL_ENABLED_WITHOUT_STATUS"
    elif enabled and not date_ok:
        canonical = AMBIGUOUS_BLOCKED
        blocker = "PAPER_AUTO_APPROVAL_DATE_SCOPE_MISMATCH"
    elif enabled and raw_status not in RUNNING_RAW_STATUSES:
        canonical = AMBIGUOUS_BLOCKED
        blocker = "PAPER_AUTO_APPROVAL_ENABLED_STATUS_MISMATCH"
    elif (not enabled) and raw_status in RUNNING_RAW_STATUSES:
        canonical = AMBIGUOUS_BLOCKED
        blocker = "PAPER_AUTO_APPROVAL_RUNNING_STATUS_BUT_DISABLED"
    else:
        canonical = AMBIGUOUS_BLOCKED
        blocker = "PAPER_AUTO_APPROVAL_AMBIGUOUS_STATE"

    can_place = canonical == RUNNING_DATE_SCOPED
    policy = (
        "AUTO_ENABLED_FOR_PAPER"
        if can_place
        else (
            "DRY_RUN_ONLY"
            if canonical == DRY_RUN_ONLY
            else (
                "SUSPENDED_CLOSED_SESSION"
                if canonical == SUSPENDED_CLOSED_SESSION
                else (
                    "STOPPED_SESSION_INACTIVE"
                    if canonical == STOPPED_SESSION_INACTIVE
                    else (
                        "AUTO_APPROVAL_WITHOUT_SESSION_BLOCKER"
                        if canonical == AUTO_APPROVAL_WITHOUT_SESSION_BLOCKER
                        else (
                            "AUTO_APPROVAL_STALE_DIAGNOSTIC"
                            if canonical == AUTO_APPROVAL_STALE_DIAGNOSTIC
                            else ("STOPPED" if canonical == STOPPED else "PAPER_AUTO_APPROVAL_BLOCKED")
                        )
                    )
                )
            )
        )
    )
    reason = raw.get("reason")
    if canonical == STOPPED:
        raw_reason_lower = str(reason or "").lower()
        if raw_reason_lower == "manual_stop" and date_ok:
            reason = "PAPER_AUTO_APPROVAL_STOPPED_BY_OPERATOR_TODAY"
        elif not date_ok:
            reason = "PAPER_AUTO_APPROVAL_STOPPED_PREVIOUS_DAY_RESET_REQUIRED"
        else:
            reason = "PAPER_AUTO_APPROVAL_STOPPED"
    elif canonical == RUNNING_DATE_SCOPED:
        if str(reason or "").upper() == "FINAL30_NOT_LOCKED":
            reason = None
        elif not reason:
            reason = "PAPER_AUTO_APPROVAL_ACTIVE_WAITING_FOR_VALID_SETUP"
    elif canonical == SUSPENDED_CLOSED_SESSION:
        reason = "PAPER_AUTO_APPROVAL_SUSPENDED_SESSION_CLOSED"
    elif canonical == STOPPED_SESSION_INACTIVE:
        reason = "PAPER_AUTO_APPROVAL_NEUTRALIZED_STALE_SESSION" if raw_status == NEUTRALIZED_STALE_SESSION else "PAPER_AUTO_APPROVAL_STOPPED_SESSION_INACTIVE"
    elif canonical == AUTO_APPROVAL_WITHOUT_SESSION_BLOCKER:
        reason = "PAPER_AUTO_APPROVAL_RUNNING_WITHOUT_SESSION"
    elif canonical == AUTO_APPROVAL_STALE_DIAGNOSTIC:
        reason = "PAPER_AUTO_APPROVAL_STALE_DIAGNOSTIC"

    return {
        "paper_auto_approval": canonical,
        "paper_auto_approval_status": canonical,
        "paper_auto_approval_policy": policy,
        "paper_auto_approval_enabled": enabled,
        "paper_auto_approval_config_enabled": cfg_intends_auto,
        "paper_auto_approval_date": date_value,
        "paper_auto_approval_today": today,
        "paper_auto_approval_blocker": blocker,
        "paper_auto_approval_ambiguous": canonical == AMBIGUOUS_BLOCKED,
        "paper_auto_approval_raw_status": raw_status or None,
        "paper_auto_approval_reason": reason,
        "can_place_paper_order": can_place,
        "auto_approval_can_run_now": can_place,
        "paper_auto_approval_lifecycle_inactive": canonical in {
            SUSPENDED_CLOSED_SESSION,
            STOPPED_SESSION_INACTIVE,
            AUTO_APPROVAL_STALE_DIAGNOSTIC,
        },
        "paper_only_guard": True,
        "live_order_enabled": False,
        "allow_live_trading": False,
        "real_broker_order_path_called": False,
        "credentials_printed": False,
        "paper_auto_approval_next_safe_command": (
            STALE_AUTO_APPROVAL_NEUTRALIZER_COMMAND
            if canonical == AUTO_APPROVAL_WITHOUT_SESSION_BLOCKER
            else (
                "curl -s -X POST http://127.0.0.1:8080/paperclip/war-room/paper-auto-approval/start "
                "-H 'Content-Type: application/json' -d '{\"dry_run\": true}'"
            )
        ),
    }


def suspend_paper_auto_approval_for_closed_session(
    *,
    reason: str,
    open_positions_count: int,
    today: str | None = None,
) -> dict[str, Any]:
    """Persist clean lifecycle shutdown without touching trading configuration."""
    from app.runtime_lifecycle_coordinator import stop_auto_approval

    raw = raw_paper_auto_approval_state()
    today = str(today or _today_ist())
    if int(open_positions_count or 0) != 0:
        return {"suspended": False, "reason": "OPEN_POSITIONS_PRESENT", "state": raw}
    normalized_reason = str(reason or "session_stopped_cleanly").lower()
    if normalized_reason not in LIFECYCLE_STOP_REASONS:
        normalized_reason = "session_stopped_cleanly"
    stopped = stop_auto_approval(reason=normalized_reason)
    new_state = stopped.get("paper_auto_approval") or raw_paper_auto_approval_state()
    return {"suspended": True, "reason": "CLOSED_SESSION_APPROVAL_SUSPENDED", "state": new_state}


def paper_auto_approval_can_place_order(cfg: Any | None = None, *, state: dict[str, Any] | None = None) -> bool:
    return bool(canonical_paper_auto_approval(cfg, state=state).get("can_place_paper_order"))


def ensure_current_day_paper_auto_approval(
    cfg: Any | None = None,
    *,
    dry_run: bool = False,
    today: str | None = None,
    startup_gate: bool = False,
) -> dict[str, Any]:
    """Idempotent current-day paper-auto-approval activation.

    Detects stale previous-day STOPPED state and transitions to current-day
    STARTED if paper safety validation passes.  Respects explicit same-day
    operator stop (reason=manual_stop + date=today).

    Returns a dict with keys:
      activated  – bool, whether activation was performed
      reason     – short string explaining the result
      state      – current raw persisted state (post-activation if mutated)
    """
    raw = raw_paper_auto_approval_state()
    today = str(today or _today_ist())

    # 1. Already active for today → no-op.
    if raw.get("enabled") and str(raw.get("status") or "").upper() in RUNNING_RAW_STATUSES and str(raw.get("date") or "") == today:
        return {"activated": False, "reason": "ALREADY_CURRENT_DAY_ACTIVE", "state": raw}

    raw_status = str(raw.get("status") or "").upper()
    raw_reason = str(raw.get("reason") or "").lower()
    raw_date = str(raw.get("date") or "")

    # 2. Same-day explicit approval stop → respect. Lifecycle stop may resume
    # only through the normal market-open start gate below.
    if raw_status in STOPPED_RAW_STATUSES and raw_reason == "manual_stop" and raw_date == today:
        return {"activated": False, "reason": "SAME_DAY_MANUAL_STOP_RESPECTED", "state": raw}

    lifecycle_resume = raw_status in STOPPED_RAW_STATUSES and raw_reason in LIFECYCLE_STOP_REASONS and raw_date == today
    startup_activation = startup_gate and not raw.get("enabled") and raw_status in STOPPED_RAW_STATUSES

    # 3. Detect stale previous-day STOPPED state or a clean lifecycle resume.
    is_stale = raw_date != today and not raw.get("enabled") and raw_status in STOPPED_RAW_STATUSES
    if not is_stale and not lifecycle_resume and not startup_activation:
        return {"activated": False, "reason": "NOT_STALE_PREVIOUS_DAY_STATE", "state": raw}

    # 4. Validate paper safety.
    if cfg is None:
        try:
            from app.config import load_config
            cfg = load_config()
        except Exception:
            cfg = None

    if not _paper_safe(cfg):
        return {"activated": False, "reason": "SAFETY_VALIDATION_FAILED", "blocker": "PAPER_SAFETY_FLAGS_UNSAFE", "state": raw}

    if not _cfg_bool(cfg, "paper_auto_approval", False):
        return {"activated": False, "reason": "CONFIG_AUTO_APPROVAL_DISABLED", "state": raw}

    if dry_run:
        return {"activated": False, "reason": "DRY_RUN", "state": raw}

    # 5. Write current-day STARTED state.
    try:
        seg = str(getattr(cfg, "dhan_exchange_segment", "NSE_EQ")) if cfg else "NSE_EQ"
        from app.exchange_calendar import calendar_status
        cal = calendar_status(seg)
        market_open = bool(cal.get("market_open"))
    except Exception:
        market_open = False

    if not market_open:
        return {"activated": False, "reason": "MARKET_NOT_OPEN", "state": raw}

    from app.runtime_lifecycle_coordinator import active_runtime_lease, start_auto_approval_for_active_session
    from app.state_guard import paper_entry_allowed

    active_session = active_runtime_lease()
    if not active_session.get("active"):
        return {
            "activated": False,
            "reason": "NO_ACTIVE_SESSION_LEASE",
            "blocker": active_session.get("status"),
            "state": raw,
        }
    gate = paper_entry_allowed(cfg, skip_contradictions=True)
    if not gate.get("safe"):
        return {"activated": False, "reason": "PAPER_ENTRY_GATE_BLOCKED", "blocker": (gate.get("blockers") or [None])[0], "state": raw}

    activation_reason = "session_start_reactivated" if lifecycle_resume or startup_activation else "auto_reset_stale_previous_day"
    started = start_auto_approval_for_active_session(reason=activation_reason, today=today)
    if not started.get("ok"):
        return {
            "activated": False,
            "reason": started.get("reason") or started.get("status") or "NO_ACTIVE_SESSION_LEASE",
            "state": raw,
        }
    new_state = started.get("paper_auto_approval") or raw_paper_auto_approval_state()
    new_state["market_open"] = market_open

    return {
        "activated": True,
        "reason": "STARTUP_GATE_APPROVAL_ACTIVATED" if startup_activation and not lifecycle_resume else (
            "CLOSED_SESSION_APPROVAL_REACTIVATED" if lifecycle_resume else "STALE_PREVIOUS_DAY_AUTO_RESET_PERFORMED"
        ),
        "previous_state": raw,
        "state": new_state,
    }
