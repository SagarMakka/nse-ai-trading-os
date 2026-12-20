from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any
from zoneinfo import ZoneInfo

from app.runtime_truth_graph import (
    BLOCKED_PROVIDER_FAILED,
    BLOCKED_FINAL30_TRADE_DATA_INSUFFICIENT,
    BLOCKED_FAST_MONITOR_STALE,
    BLOCKED_RUNTIME_CONTRADICTION,
    CLOSED_SESSION_NO_NEW_ENTRIES,
    GREEN_READY_PAPER_ENTRY_ALLOWED,
    UNKNOWN_NEEDS_OPERATOR_REVIEW,
    YELLOW_NO_VALID_SETUP,
    EodFacts,
    Final30Facts,
    PaperSafetyFacts,
    PaperSessionFacts,
    PositionMonitorFacts,
    ProviderFacts,
    RiskPaperEntryFacts,
    RuntimeContradictionFacts,
    RuntimeTruthGraph,
    StrategyAgentFacts,
    collect_truth_graph,
    _compute_verdict,
)

IST = ZoneInfo("Asia/Kolkata")
run_playbook: Any | None = None


class ActionVerdict(str, Enum):
    SUCCESS = "SUCCESS"
    PARTIAL_SUCCESS = "PARTIAL_SUCCESS"
    SAFE_BLOCKED = "SAFE_BLOCKED"
    EXTERNAL_BLOCKER = "EXTERNAL_BLOCKER"
    NOT_APPLICABLE = "NOT_APPLICABLE"
    NOT_SAFE_TO_RUN = "NOT_SAFE_TO_RUN"
    NO_ACTION_AVAILABLE = "NO_ACTION_AVAILABLE"
    DRY_RUN_ONLY = "DRY_RUN_ONLY"
    FAILED_WITH_REASON = "FAILED_WITH_REASON"


class ActionType(str, Enum):
    NO_ACTION_REQUIRED = "NO_ACTION_REQUIRED"
    NO_ACTION_AVAILABLE = "NO_ACTION_AVAILABLE"
    HEAL_PROVIDER_AUTH = "HEAL_PROVIDER_AUTH"
    HEAL_PROVIDER_WARMUP = "HEAL_PROVIDER_WARMUP"
    HEAL_FINAL30_TRADE_DATA_PARTIAL = "HEAL_FINAL30_TRADE_DATA_PARTIAL"
    HEAL_FINAL30_HYDRATION = "HEAL_FINAL30_HYDRATION"
    HEAL_FINAL30_REPLACEMENT = "HEAL_FINAL30_REPLACEMENT"
    HEAL_DUPLICATE_SESSION = "HEAL_DUPLICATE_SESSION"
    HEAL_FAST_MONITOR_STALE = "HEAL_FAST_MONITOR_STALE"
    HEAL_CLOSED_SESSION_STATE = "HEAL_CLOSED_SESSION_STATE"
    HEAL_RUNTIME_CONTRADICTION = "HEAL_RUNTIME_CONTRADICTION"


@dataclass
class ActionReport:
    action_name: str = ""
    action_verdict: str = ActionVerdict.NO_ACTION_AVAILABLE.value
    started_at: str = ""
    completed_at: str = ""
    dry_run: bool = True
    safe_to_run: bool = False
    preconditions: dict[str, Any] = field(default_factory=dict)
    blockers: list[str] = field(default_factory=list)
    actions_attempted: list[str] = field(default_factory=list)
    actions_succeeded: list[str] = field(default_factory=list)
    actions_failed: list[str] = field(default_factory=list)
    state_changed: bool = False
    next_safe_action: str = "nse-auto-healer --status"
    operator_message: str = ""
    playbook_result: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "action_name": self.action_name,
            "action_verdict": self.action_verdict,
            "started_at": self.started_at,
            "completed_at": self.completed_at,
            "dry_run": self.dry_run,
            "safe_to_run": self.safe_to_run,
            "preconditions": self.preconditions,
            "blockers": self.blockers,
            "actions_attempted": self.actions_attempted,
            "actions_succeeded": self.actions_succeeded,
            "actions_failed": self.actions_failed,
            "state_changed": self.state_changed,
            "next_safe_action": self.next_safe_action,
            "operator_message": self.operator_message,
            "playbook_result": self.playbook_result,
        }


_DUPLICATE_SESSION_CONTRADICTION_CODES = {
    "CONTRADICTION_AUTO_APPROVAL_RUNNING_WITHOUT_SESSION",
    "CONTRADICTION_LEGACY_SESSION_WITH_CANONICAL",
    "CONTRADICTION_SESSION_ACTIVE_WITHOUT_TMUX",
}


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _is_duplicate_session_contradiction(graph: RuntimeTruthGraph) -> bool:
    for code in graph.contradictions.blocking_contradictions:
        for known in _DUPLICATE_SESSION_CONTRADICTION_CODES:
            if known in code:
                return True
    return False


def _as_int(value: Any, default: int = 0) -> int:
    try:
        if value in {None, ""}:
            return default
        return int(value)
    except Exception:
        return default


def _telemetry_contradictions(telemetry: dict[str, Any]) -> RuntimeContradictionFacts:
    session = telemetry.get("session") if isinstance(telemetry.get("session"), dict) else {}
    state = telemetry.get("state") if isinstance(telemetry.get("state"), dict) else {}
    raw: list[Any] = []
    for source in (
        telemetry.get("runtime_contradictions"),
        session.get("runtime_contradictions"),
        state.get("runtime_contradictions"),
    ):
        if isinstance(source, list):
            raw.extend(source)
        elif source:
            raw.append(source)
    blocking: list[str] = []
    warnings: list[str] = []
    for item in raw:
        text = str(item)
        if ":WARNING:" in text or text.endswith(":WARNING"):
            warnings.append(text)
        else:
            blocking.append(text)
    return RuntimeContradictionFacts(
        blocking_contradictions=blocking,
        warning_contradictions=warnings,
        source="auto_healer.telemetry",
    )


def truth_graph_from_telemetry(telemetry: dict[str, Any]) -> RuntimeTruthGraph:
    safety_raw = telemetry.get("safety") if isinstance(telemetry.get("safety"), dict) else {}
    live_order_enabled = bool(safety_raw.get("live_order_enabled", False))
    allow_live_trading = bool(safety_raw.get("allow_live_trading", False))
    live_not_allowed = safety_raw.get("LIVE_NOT_ALLOWED")
    if live_not_allowed is None:
        live_not_allowed = not live_order_enabled and not allow_live_trading
    safety = PaperSafetyFacts(
        trading_mode=str(safety_raw.get("trading_mode") or "PAPER").upper(),
        LIVE_NOT_ALLOWED=bool(live_not_allowed),
        live_order_enabled=live_order_enabled,
        allow_live_trading=allow_live_trading,
        real_broker_order_path_called=bool(safety_raw.get("real_broker_order_path_called", False)),
        credentials_printed=bool(safety_raw.get("credentials_printed", False)),
        source="auto_healer.telemetry.safety",
    )

    provider_raw = telemetry.get("provider") if isinstance(telemetry.get("provider"), dict) else {}
    provider = ProviderFacts(
        provider_status=str(provider_raw.get("provider_status") or "unknown"),
        provider_readiness_state=str(provider_raw.get("provider_readiness_state") or "unknown").upper(),
        ltp_count=_as_int(provider_raw.get("fresh_ltp_count") or provider_raw.get("ltp_count")),
        ltp_missing_count=_as_int(provider_raw.get("missing_ltp_count") or provider_raw.get("ltp_missing_count")),
        candle_count=_as_int(provider_raw.get("fresh_candle_count") or provider_raw.get("candle_count")),
        candle_missing_count=_as_int(provider_raw.get("missing_candle_count") or provider_raw.get("candle_missing_count")),
        candle_stale_count=_as_int(provider_raw.get("stale_candle_count") or provider_raw.get("candle_stale_count")),
        cooldown_active=bool(provider_raw.get("cooldown_active", False)),
        cooldown_until=str(provider_raw.get("next_retry_time") or provider_raw.get("cooldown_until") or ""),
        provider_blocker_class=provider_raw.get("provider_blocker_class"),
        source="auto_healer.telemetry.provider",
    )

    final30_raw = telemetry.get("final30") if isinstance(telemetry.get("final30"), dict) else {}
    symbols = final30_raw.get("final_30_symbols") or final30_raw.get("symbols") or []
    if not isinstance(symbols, list):
        symbols = []
    final30 = Final30Facts(
        lock_status=str(final30_raw.get("final_30_lock_status") or final30_raw.get("lock_status") or "unknown").upper(),
        count=_as_int(final30_raw.get("final_30_count") or final30_raw.get("count") or len(symbols)),
        source=str(final30_raw.get("current_tradable_universe_source") or final30_raw.get("source") or "auto_healer.telemetry.final30"),
        health=str(final30_raw.get("final_30_health") or final30_raw.get("health") or "unknown"),
        symbols=[str(s).upper() for s in symbols if str(s or "").strip()],
        trade_data_status=final30_raw.get("final30_trade_data_status") or final30_raw.get("trade_data_status"),
        trade_data_ready_count=_as_int(final30_raw.get("trade_data_ready_count")),
        min_trade_ready_final30=_as_int(final30_raw.get("min_trade_ready_final30"), 20),
        missing_candle_count=_as_int(final30_raw.get("missing_candle_count")),
        stale_candle_count=_as_int(final30_raw.get("stale_candle_count")),
        next_data_action=final30_raw.get("next_data_action"),
        blocker=final30_raw.get("exact_blocker") or final30_raw.get("blocker"),
    )

    session_raw = telemetry.get("session") if isinstance(telemetry.get("session"), dict) else {}
    duplicate_session = bool(session_raw.get("duplicate_sessions_detected") or session_raw.get("duplicate_session_detected"))
    session = PaperSessionFacts(
        tmux_session_state="active" if session_raw.get("canonical_paper_session_active") else "inactive",
        pid=session_raw.get("pid"),
        duplicate_session_detected=duplicate_session,
        latest_cycle=str(session_raw.get("latest_cycle") or ""),
        current_status=str(session_raw.get("paper_session_status") or session_raw.get("current_status") or ""),
        source="auto_healer.telemetry.session",
    )

    monitor_raw = telemetry.get("fast_monitor") if isinstance(telemetry.get("fast_monitor"), dict) else {}
    monitor = PositionMonitorFacts(
        open_positions_count=_as_int(telemetry.get("open_positions_count")),
        fast_monitor_status=str(monitor_raw.get("fast_monitor_status") or "unknown"),
        fast_monitor_heartbeat_age_seconds=monitor_raw.get("fast_monitor_heartbeat_age_seconds"),
        loop_interval_seconds=float(monitor_raw.get("fast_monitor_loop_interval_seconds") or monitor_raw.get("loop_interval_seconds") or 2.0),
        monitor_blocking_new_entries=bool(monitor_raw.get("monitor_blocking_new_entries", False)),
        monitor_block_reason=monitor_raw.get("monitor_block_reason"),
        duplicate_exit_attempts=_as_int(monitor_raw.get("duplicate_exit_attempts") or monitor_raw.get("duplicate_exit_attempts_blocked")),
        source="auto_healer.telemetry.fast_monitor",
    )

    paper_entry = telemetry.get("paper_entry_allowed")
    risk = RiskPaperEntryFacts(
        paper_entry_allowed=paper_entry if isinstance(paper_entry, bool) else None,
        safety_blockers=list(telemetry.get("paper_entry_allowed_blockers") or []),
        runtime_contradictions=[],
        source="auto_healer.telemetry.paper_entry",
    )
    if duplicate_session and "DUPLICATE_PAPER_SESSION_BLOCKED" not in risk.safety_blockers:
        risk.safety_blockers.append("DUPLICATE_PAPER_SESSION_BLOCKED")
    if risk.paper_entry_allowed is None and risk.safety_blockers:
        risk.paper_entry_allowed = False

    day_state = str(telemetry.get("day_state") or "").upper()
    session_status = str(session.current_status or "").upper()
    eod = EodFacts(
        session_closed_clean=day_state == "SESSION_CLOSED_CLEAN"
        or session_status in {"PAPER_SESSION_EOD_RECONCILED", "PAPER_SESSION_STOPPED_MARKET_CLOSED", "EOD_RECONCILED_OK"},
        source="auto_healer.telemetry.day_state",
    )

    graph = RuntimeTruthGraph(
        safety=safety,
        provider=provider,
        final30=final30,
        session=session,
        strategy=StrategyAgentFacts(source="auto_healer.telemetry"),
        risk=risk,
        monitor=monitor,
        eod=eod,
        contradictions=_telemetry_contradictions(telemetry),
    )
    verdict, reason = _compute_verdict(graph)
    graph.verdict = verdict
    graph.verdict_reason = reason
    return graph


# ---------------------------------------------------------------------------
# Verdict-to-action mapping
# ---------------------------------------------------------------------------

ACTION_ORDER = [
    ActionType.HEAL_PROVIDER_AUTH,
    ActionType.HEAL_PROVIDER_WARMUP,
    ActionType.HEAL_FINAL30_TRADE_DATA_PARTIAL,
    ActionType.HEAL_FINAL30_HYDRATION,
    ActionType.HEAL_FINAL30_REPLACEMENT,
    ActionType.HEAL_DUPLICATE_SESSION,
    ActionType.HEAL_FAST_MONITOR_STALE,
    ActionType.HEAL_CLOSED_SESSION_STATE,
    ActionType.HEAL_RUNTIME_CONTRADICTION,
    ActionType.NO_ACTION_REQUIRED,
    ActionType.NO_ACTION_AVAILABLE,
]


def choose_action(graph: RuntimeTruthGraph) -> str:
    provider_state = graph.provider.provider_readiness_state
    open_positions = graph.monitor.open_positions_count
    monitor_blocking = graph.monitor.monitor_blocking_new_entries
    closed = graph.eod.session_closed_clean
    safety_unsafe = (
        graph.safety.LIVE_NOT_ALLOWED is False
        or graph.safety.live_order_enabled
        or graph.safety.allow_live_trading
        or graph.safety.real_broker_order_path_called
        or graph.safety.credentials_printed
    )

    if graph.verdict == GREEN_READY_PAPER_ENTRY_ALLOWED:
        return ActionType.NO_ACTION_REQUIRED.value

    if graph.session.duplicate_session_detected:
        return ActionType.HEAL_DUPLICATE_SESSION.value

    if safety_unsafe or graph.contradictions.blocking_contradictions:
        if _is_duplicate_session_contradiction(graph):
            return ActionType.HEAL_DUPLICATE_SESSION.value
        if graph.verdict == BLOCKED_RUNTIME_CONTRADICTION:
            return ActionType.HEAL_RUNTIME_CONTRADICTION.value

    if graph.verdict == BLOCKED_PROVIDER_FAILED:
        if "AUTH_FAILED" in str(provider_state).upper():
            return ActionType.HEAL_PROVIDER_AUTH.value
        return ActionType.HEAL_PROVIDER_WARMUP.value

    if graph.verdict == BLOCKED_FINAL30_TRADE_DATA_INSUFFICIENT:
        if graph.final30.trade_data_ready_count == 0 and graph.final30.missing_candle_count >= 25:
            return ActionType.HEAL_FINAL30_HYDRATION.value
        if (graph.final30.missing_candle_count > 0 or graph.final30.stale_candle_count > 0):
            return ActionType.HEAL_FINAL30_REPLACEMENT.value
        return ActionType.HEAL_FINAL30_TRADE_DATA_PARTIAL.value

    if graph.verdict == BLOCKED_FAST_MONITOR_STALE:
        if open_positions > 0 and monitor_blocking:
            return ActionType.HEAL_FAST_MONITOR_STALE.value
        return ActionType.NO_ACTION_REQUIRED.value

    if graph.verdict == CLOSED_SESSION_NO_NEW_ENTRIES:
        return ActionType.HEAL_CLOSED_SESSION_STATE.value

    if graph.verdict == YELLOW_NO_VALID_SETUP:
        if _is_duplicate_session_contradiction(graph):
            return ActionType.HEAL_DUPLICATE_SESSION.value
        if monitor_blocking and open_positions > 0:
            return ActionType.HEAL_FAST_MONITOR_STALE.value
        return ActionType.NO_ACTION_REQUIRED.value

    if graph.verdict == UNKNOWN_NEEDS_OPERATOR_REVIEW:
        return ActionType.NO_ACTION_AVAILABLE.value

    return ActionType.NO_ACTION_AVAILABLE.value


# ---------------------------------------------------------------------------
# Safety preconditions
# ---------------------------------------------------------------------------

PLAYBOOK_FOR_ACTION: dict[str, str | None] = {
    ActionType.HEAL_PROVIDER_AUTH.value: "HEAL_PROVIDER_WARMUP",
    ActionType.HEAL_PROVIDER_WARMUP.value: "HEAL_PROVIDER_WARMUP",
    ActionType.HEAL_FINAL30_TRADE_DATA_PARTIAL.value: "HEAL_FINAL30_TRADE_DATA_PARTIAL",
    ActionType.HEAL_FINAL30_HYDRATION.value: "HEAL_FINAL30_TRADE_DATA_PARTIAL",
    ActionType.HEAL_FINAL30_REPLACEMENT.value: "HEAL_FINAL30_TRADE_DATA_PARTIAL",
    ActionType.HEAL_DUPLICATE_SESSION.value: "HEAL_LEGACY_RUNTIME_CONFLICT",
    ActionType.HEAL_FAST_MONITOR_STALE.value: "HEAL_FAST_MONITOR_STALE",
    ActionType.HEAL_CLOSED_SESSION_STATE.value: None,
    ActionType.HEAL_RUNTIME_CONTRADICTION.value: None,
    ActionType.NO_ACTION_REQUIRED.value: None,
    ActionType.NO_ACTION_AVAILABLE.value: None,
}


def check_safety(action_type: str, graph: RuntimeTruthGraph) -> dict[str, Any]:
    preconditions: dict[str, Any] = {}
    blockers: list[str] = []

    preconditions["trading_mode"] = graph.safety.trading_mode
    preconditions["LIVE_NOT_ALLOWED"] = graph.safety.LIVE_NOT_ALLOWED
    preconditions["live_order_enabled"] = graph.safety.live_order_enabled
    preconditions["allow_live_trading"] = graph.safety.allow_live_trading
    preconditions["real_broker_order_path_called"] = graph.safety.real_broker_order_path_called
    preconditions["credentials_printed"] = graph.safety.credentials_printed

    if graph.safety.trading_mode != "PAPER":
        blockers.append("TRADING_MODE_NOT_PAPER")
    if graph.safety.LIVE_NOT_ALLOWED is False:
        blockers.append("LIVE_NOT_ALLOWED_FALSE")
    if graph.safety.live_order_enabled:
        blockers.append("LIVE_ORDER_ENABLED")
    if graph.safety.allow_live_trading:
        blockers.append("ALLOW_LIVE_TRADING")
    if graph.safety.real_broker_order_path_called:
        blockers.append("REAL_BROKER_ORDER_PATH_CALLED")
    if graph.safety.credentials_printed:
        blockers.append("CREDENTIALS_PRINTED")

    preconditions["open_positions_count"] = graph.monitor.open_positions_count
    preconditions["session_closed_clean"] = graph.eod.session_closed_clean
    preconditions["duplicate_session_detected"] = graph.session.duplicate_session_detected

    if action_type == ActionType.HEAL_PROVIDER_AUTH.value:
        preconditions["auth_required"] = True
        blockers.append("AUTH_REQUIRES_MANUAL_INTERVENTION")

    if action_type == ActionType.HEAL_DUPLICATE_SESSION.value:
        preconditions["open_positions_count"] = graph.monitor.open_positions_count
        if graph.monitor.open_positions_count > 0:
            blockers.append("DUPLICATE_SESSION_WITH_OPEN_POSITIONS")

    if action_type == ActionType.HEAL_CLOSED_SESSION_STATE.value:
        if not graph.eod.session_closed_clean:
            blockers.append("SESSION_NOT_CLOSED")

    if action_type == ActionType.HEAL_FAST_MONITOR_STALE.value:
        preconditions["monitor_blocking_new_entries"] = graph.monitor.monitor_blocking_new_entries
        if graph.monitor.open_positions_count == 0:
            blockers.append("NO_OPEN_POSITIONS_MONITOR_NOT_NEEDED")
        if not graph.monitor.monitor_blocking_new_entries:
            blockers.append("FAST_MONITOR_NOT_BLOCKING")

    if action_type in (
        ActionType.HEAL_FINAL30_TRADE_DATA_PARTIAL.value,
        ActionType.HEAL_FINAL30_HYDRATION.value,
        ActionType.HEAL_FINAL30_REPLACEMENT.value,
    ):
        preconditions["final30_locked"] = graph.final30.lock_status == "LOCKED"
        if graph.final30.lock_status != "LOCKED":
            blockers.append("FINAL30_NOT_LOCKED")

    safe_to_run = not blockers

    return {
        "safe_to_run": safe_to_run,
        "blockers": blockers,
        "preconditions": preconditions,
    }


# ---------------------------------------------------------------------------
# Execution
# ---------------------------------------------------------------------------

def _execute_playbook(
    playbook_name: str,
    telemetry: dict[str, Any],
) -> ActionReport:
    global run_playbook
    if run_playbook is None:
        from app.recovery_playbooks import run_playbook as _run_playbook

        run_playbook = _run_playbook
    result = run_playbook(playbook_name, telemetry, no_heal=False)
    result_dict = result.as_dict() if hasattr(result, 'as_dict') else {}
    status = str(result_dict.get("status") or "").upper()

    if status == "SUCCESS" or status.endswith("_PASS"):
        verdict = ActionVerdict.SUCCESS.value
    elif status in ("PARTIAL", "WAIT_RETRY"):
        verdict = ActionVerdict.PARTIAL_SUCCESS.value
    elif status in ("FAILED", "ESCALATED"):
        verdict = ActionVerdict.FAILED_WITH_REASON.value
    else:
        verdict = ActionVerdict.PARTIAL_SUCCESS.value

    return ActionReport(
        action_name=playbook_name,
        action_verdict=verdict,
        dry_run=False,
        safe_to_run=True,
        state_changed=True,
        next_safe_action=str(result_dict.get("next_safe_command") or "nse-auto-healer --status"),
        operator_message=str(result_dict.get("reason") or ""),
        actions_attempted=[playbook_name],
        actions_succeeded=[playbook_name] if verdict == ActionVerdict.SUCCESS.value else [],
        actions_failed=[playbook_name] if verdict == ActionVerdict.FAILED_WITH_REASON.value else [],
        playbook_result=result_dict,
    )


def _dry_run_report(action_type: str, safety: dict[str, Any]) -> ActionReport:
    if not safety["safe_to_run"]:
        verdict = ActionVerdict.NOT_SAFE_TO_RUN.value
        message = f"Blocked: {'; '.join(safety['blockers'])}"
    else:
        verdict = ActionVerdict.DRY_RUN_ONLY.value
        message = f"Dry-run: would execute {action_type}"

    return ActionReport(
        action_name=action_type,
        action_verdict=verdict,
        dry_run=True,
        safe_to_run=safety["safe_to_run"],
        preconditions=safety["preconditions"],
        blockers=safety["blockers"],
        operator_message=message,
    )


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------

def calculate_action_recommendation(
    telemetry: dict[str, Any] | None = None,
    truth_graph: RuntimeTruthGraph | None = None,
    *,
    dry_run: bool = True,
) -> ActionReport:
    started_at = _now_iso()

    if truth_graph is None:
        truth_graph = truth_graph_from_telemetry(telemetry) if telemetry else collect_truth_graph()
    if telemetry is None:
        telemetry = {}

    action_type = choose_action(truth_graph)
    safety = check_safety(action_type, truth_graph)

    if action_type in (
        ActionType.NO_ACTION_REQUIRED.value,
        ActionType.NO_ACTION_AVAILABLE.value,
    ):
        completed_at = _now_iso()
        verdict = (
            ActionVerdict.NO_ACTION_AVAILABLE.value
            if action_type == ActionType.NO_ACTION_AVAILABLE.value
            else ActionVerdict.NOT_APPLICABLE.value
        )
        return ActionReport(
            action_name=action_type,
            action_verdict=verdict,
            started_at=started_at,
            completed_at=completed_at,
            dry_run=dry_run,
            safe_to_run=True,
            preconditions=safety["preconditions"],
            blockers=safety["blockers"],
            next_safe_action="nse-auto-healer --status",
            operator_message=f"No healing action required (verdict={truth_graph.verdict})",
        )

    if dry_run or not safety["safe_to_run"]:
        report = _dry_run_report(action_type, safety)
        report.started_at = started_at
        report.completed_at = _now_iso()
        return report

    playbook_name = PLAYBOOK_FOR_ACTION.get(action_type)
    if playbook_name is None:
        completed_at = _now_iso()
        return ActionReport(
            action_name=action_type,
            action_verdict=ActionVerdict.NO_ACTION_AVAILABLE.value,
            started_at=started_at,
            completed_at=completed_at,
            dry_run=False,
            safe_to_run=True,
            next_safe_action="nse-auto-healer --status",
            operator_message=f"Action {action_type} has no playbook to execute",
        )

    report = _execute_playbook(playbook_name, telemetry)
    report.started_at = started_at
    report.completed_at = _now_iso()
    report.preconditions = safety["preconditions"]
    report.blockers = safety["blockers"]
    report.safe_to_run = True
    return report
