#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
import time
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any, Callable
from zoneinfo import ZoneInfo
from datetime import datetime

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.paper_auto_approval_state import (
    AMBIGUOUS_BLOCKED,
    AUTO_APPROVAL_STALE_DIAGNOSTIC,
    AUTO_APPROVAL_WITHOUT_SESSION_BLOCKER,
    RUNNING_DATE_SCOPED,
    STALE_AUTO_APPROVAL_NEUTRALIZER_COMMAND,
)
from app.paper_runtime_lifecycle import (
    EXITED_CLEAN,
    NO_SESSION,
    SESSION_RUNNING,
    STOPPED_CLEAN,
)
from app.startup_coordinator import (
    READY_PROVIDER_STATES,
    RepairAction,
    StartupDecision,
    StartupEvidence,
    StartupState,
    collect_startup_evidence,
    decide_startup_state,
    execute_repair_action,
)
from app.storage import read_only_state_context

IST = ZoneInfo("Asia/Kolkata")


class LiveConsoleState(str, Enum):
    PRECHECK = "PRECHECK"
    WAIT_FOR_MARKET_OPEN = "WAIT_FOR_MARKET_OPEN"
    PROVIDER_WARMUP = "PROVIDER_WARMUP"
    FINAL30_DISCOVERY = "FINAL30_DISCOVERY"
    FINAL30_LOCKED_DATA_PARTIAL = "FINAL30_LOCKED_DATA_PARTIAL"
    MARKET_CANDLE_WARMUP = "MARKET_CANDLE_WARMUP"
    FINAL30_HYDRATING = "FINAL30_HYDRATING"
    FINAL30_TRADE_READY = "FINAL30_TRADE_READY"
    VALIDATION = "VALIDATION"
    PAPER_SESSION_STARTING = "PAPER_SESSION_STARTING"
    PAPER_SESSION_RUNNING = "PAPER_SESSION_RUNNING"
    MONITORING = "MONITORING"
    NO_VALID_SETUP = "NO_VALID_SETUP"
    TRUE_EXTERNAL_PROVIDER_BLOCKER = "TRUE_EXTERNAL_PROVIDER_BLOCKER"
    STOPPED_SAFE = "STOPPED_SAFE"


HYDRATION_REPAIR_ACTIONS = {
    RepairAction.RUN_FINAL30_LTP_REFRESH,
    RepairAction.RUN_FINAL30_CANDLE_HYDRATION,
    RepairAction.RUN_FINAL30_TRADE_DATA_REBUILD,
    RepairAction.RUN_FINAL30_REPLACEMENT,
    RepairAction.REBUILD_VERIFIED_SNAPSHOT,
}
AUTO_APPROVAL_STALE_STATES = {
    AUTO_APPROVAL_WITHOUT_SESSION_BLOCKER,
    AUTO_APPROVAL_STALE_DIAGNOSTIC,
    AMBIGUOUS_BLOCKED,
}
NEW_SESSION_CLEAN_LIFECYCLES = {NO_SESSION, STOPPED_CLEAN, EXITED_CLEAN}
SESSION_ACTIVE_STATUSES = {
    SESSION_RUNNING,
    "PAPER_SESSION_READY",
    "PAPER_SESSION_RUNNING",
    "PAPER_SESSION_NO_VALID_SETUP",
    "PAPER_ORDER_READY",
    "PAPER_SESSION_ORDER_PLACED",
    "PAPER_SESSION_MONITORING_POSITION",
    "RUNNING",
    "ACTIVE",
}
VALIDATION_PASS_STATUSES = {"PASS", "NO_VALID_SETUP_BUT_SYSTEM_READY", "PAPER_ORDER_READY"}
SESSION_START_RECHECK_SECONDS = 120


@dataclass
class LiveConsoleOptions:
    paper: bool = True
    interval_seconds: int = 30
    max_warmup_minutes: int = 20
    max_hydration_attempts: int = 5
    start_session_when_ready: bool = True
    monitor_after_start: bool = True
    no_auto_approval: bool = False
    json_output: bool = False
    dry_run_once: bool = False


@dataclass
class LiveConsoleActions:
    collect_evidence: Callable[[], StartupEvidence] = collect_startup_evidence
    decide: Callable[[StartupEvidence], StartupDecision] = decide_startup_state
    repair: Callable[[RepairAction, StartupEvidence, bool], dict[str, Any]] | None = None
    validate_startup: Callable[[StartupEvidence, StartupDecision, bool], dict[str, Any]] | None = None
    start_session: Callable[[StartupEvidence, bool], dict[str, Any]] | None = None
    neutralize_auto_approval: Callable[[StartupEvidence, bool], dict[str, Any]] | None = None
    activate_auto_approval: Callable[[StartupEvidence, bool], dict[str, Any]] | None = None
    sleep: Callable[[float], None] = time.sleep
    monotonic: Callable[[], float] = time.monotonic


@dataclass
class LiveConsoleSnapshot:
    state: LiveConsoleState
    time_ist: str
    market_phase: str
    market_open: bool
    provider_status: str
    provider_readiness_state: str
    zerodha_status: str
    final30_lock_status: str
    final30_count: int
    trade_data_ready_count: int
    min_trade_ready_threshold: int
    router_ready_for_entry_count: int
    active_blocker: str | None
    next_action: str
    paper_session_status: str
    paper_lifecycle_status: str
    paper_auto_approval_state: str
    open_positions: int
    safety_flags: dict[str, bool]
    hydration_attempts: int = 0
    provider_warmup_attempts: int = 0
    elapsed_seconds: int = 0
    last_action: dict[str, Any] | None = None


@dataclass
class LiveConsoleCycle:
    snapshot: LiveConsoleSnapshot
    terminal: bool = False
    exit_code: int = 0


def _default_repair(action: RepairAction, evidence: StartupEvidence, dry_run: bool) -> dict[str, Any]:
    return execute_repair_action(action, evidence, dry_run=dry_run)


def _default_validate_startup(
    evidence: StartupEvidence,
    decision: StartupDecision,
    dry_run: bool,
) -> dict[str, Any]:
    if dry_run:
        ready, blockers = _start_gates_ready(evidence, decision)
        return {
            "action": "MARKET_OPEN_VALIDATION",
            "status": "PASS" if ready else "FAIL",
            "validation_status": "PASS" if ready else "FAIL",
            "dry_run": True,
            "reason": None if ready else (blockers[0] if blockers else "START_GATES_NOT_READY"),
            "new_entries_block_reasons": blockers,
            "next_safe_command": "DRY_RUN_ONLY",
        }
    try:
        from scripts.market_open_validation import build_report

        report = build_report(audit_only=True)
    except Exception as exc:
        return {
            "action": "MARKET_OPEN_VALIDATION",
            "status": "FAIL",
            "validation_status": "VALIDATION_ERROR",
            "reason": type(exc).__name__,
            "error": _bounded(str(exc), 220),
            "dry_run": dry_run,
            "next_safe_command": "nse-market-open-validation --paper --hydrate-and-validate",
        }
    status = _upper(report.get("validation_status"), "FAIL")
    reasons = [str(item) for item in (report.get("new_entries_block_reasons") or []) if item]
    return {
        "action": "MARKET_OPEN_VALIDATION",
        "status": status,
        "validation_status": status,
        "reason": report.get("new_entries_block_reason") or (reasons[0] if reasons else None),
        "new_entries_block_reasons": reasons[:5],
        "next_safe_command": report.get("next_safe_command") or "nse-market-open-validation --paper --hydrate-and-validate",
        "dry_run": dry_run,
    }


def _default_start_session(evidence: StartupEvidence, dry_run: bool) -> dict[str, Any]:
    if dry_run:
        return {
            "status": "DRY_RUN_WOULD_START_PAPER_SESSION",
            "canonical_session_restarted": False,
            "reason": "LIVE_CONSOLE_GATES_PASSED",
        }
    from app.paper_session_control import start_canonical_paper_session_if_safe

    return start_canonical_paper_session_if_safe(reason="LIVE_CONSOLE_GATES_PASSED")


def _default_neutralize_auto_approval(evidence: StartupEvidence, dry_run: bool) -> dict[str, Any]:
    from app.stale_auto_approval_neutralizer import neutralize_stale_auto_approval

    return neutralize_stale_auto_approval(
        reason="AUTO_APPROVAL_WITHOUT_SESSION",
        dry_run=dry_run,
    )


def _default_activate_auto_approval(evidence: StartupEvidence, dry_run: bool) -> dict[str, Any]:
    from app.config import load_config
    from app.paper_auto_approval_state import ensure_current_day_paper_auto_approval

    cfg = load_config()
    return ensure_current_day_paper_auto_approval(
        cfg,
        dry_run=dry_run,
        startup_gate=True,
    )


def _as_int(value: Any, default: int = 0) -> int:
    try:
        if value in {None, ""}:
            return default
        return int(value)
    except Exception:
        return default


def _upper(value: Any, default: str = "") -> str:
    text = str(value or default or "").upper().strip()
    return text or default


def _bounded(value: Any, limit: int = 160) -> str | None:
    if value is None:
        return None
    text = str(value)
    return text if len(text) <= limit else text[: limit - 3] + "..."


def _now_ist() -> str:
    return datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S %Z")


def _router(evidence: StartupEvidence) -> dict[str, Any]:
    return evidence.market_data_router if isinstance(evidence.market_data_router, dict) else {}


def _router_ready_for_entry_count(evidence: StartupEvidence) -> int:
    router = _router(evidence)
    return _as_int(router.get("ready_for_entry_count"))


def _router_next_action(evidence: StartupEvidence) -> str:
    return _upper(_router(evidence).get("next_action"))


def _safety_flags(evidence: StartupEvidence) -> dict[str, bool]:
    return {
        "paper": _upper(evidence.trading_mode, "PAPER") == "PAPER",
        "LIVE_NOT_ALLOWED": bool(evidence.live_not_allowed),
        "live_order_enabled": bool(evidence.live_order_enabled),
        "allow_live_trading": bool(evidence.allow_live_trading),
        "real_broker_order_path_called": bool(evidence.real_broker_order_path_called),
        "credentials_printed": bool(evidence.credentials_printed),
    }


def _paper_safety_ok(evidence: StartupEvidence) -> bool:
    flags = _safety_flags(evidence)
    return bool(
        flags["paper"]
        and flags["LIVE_NOT_ALLOWED"]
        and not flags["live_order_enabled"]
        and not flags["allow_live_trading"]
        and not flags["real_broker_order_path_called"]
        and not flags["credentials_printed"]
    )


def _provider_ready(evidence: StartupEvidence) -> bool:
    return _upper(evidence.provider_readiness_state) in READY_PROVIDER_STATES


def _final30_trade_ready(evidence: StartupEvidence) -> bool:
    threshold = max(1, _as_int(evidence.threshold, 20))
    return bool(
        _upper(evidence.final30_lock_status) == "LOCKED"
        and _as_int(evidence.final30_count) >= 30
        and bool(evidence.final30_can_greenlight_today)
        and _as_int(evidence.trade_data_ready_count) >= threshold
    )


def _paper_session_active(evidence: StartupEvidence) -> bool:
    return bool(
        evidence.paper_session_process_active_now
        and _upper(evidence.paper_session_state) in SESSION_ACTIVE_STATUSES
    )


def _paper_lifecycle_clean_for_start(evidence: StartupEvidence) -> bool:
    status = str(evidence.paper_lifecycle_status or "").upper()
    blockers = [str(item).split(":", 1)[0] for item in evidence.paper_lifecycle_blockers or []]
    extra_blockers = [item for item in blockers if item != "SESSION_NOT_RUNNING"]
    return bool(status in NEW_SESSION_CLEAN_LIFECYCLES and not extra_blockers)


def _auto_approval_stale(evidence: StartupEvidence) -> bool:
    return _upper(evidence.paper_auto_approval_state) in AUTO_APPROVAL_STALE_STATES


def _auto_approval_without_session(evidence: StartupEvidence, decision: StartupDecision) -> bool:
    blockers = {
        str(item).split(":", 1)[0]
        for item in [
            *(evidence.paper_lifecycle_blockers or []),
            *(decision.blockers or []),
            decision.primary_blocker,
        ]
        if item
    }
    return bool(
        "AUTO_APPROVAL_WITHOUT_SESSION" in blockers
        or _upper(evidence.paper_auto_approval_state) == AUTO_APPROVAL_WITHOUT_SESSION_BLOCKER
    )


def _market_candle_warmup(evidence: StartupEvidence, decision: StartupDecision) -> bool:
    blocker = _upper(
        decision.primary_blocker
        or evidence.trade_data_blocker
        or evidence.verified_snapshot_blocker
    )
    return bool(
        blocker == "MARKET_CANDLE_WARMUP"
        or (
            _router_next_action(evidence) == "RUN_FINAL30_CANDLE_HYDRATION"
            and _as_int(evidence.trade_data_ready_count) < max(1, _as_int(evidence.threshold, 20))
        )
    )


def _start_gates_ready(evidence: StartupEvidence, decision: StartupDecision) -> tuple[bool, list[str]]:
    threshold = max(1, _as_int(evidence.threshold, 20))
    blockers: list[str] = []
    if not _paper_safety_ok(evidence):
        blockers.append("PAPER_SAFETY_FLAGS_UNSAFE")
    if not _provider_ready(evidence):
        blockers.append("PROVIDER_NOT_READY")
    if not _final30_trade_ready(evidence):
        blockers.append("FINAL30_TRADE_DATA_NOT_READY")
    if _router_ready_for_entry_count(evidence) < threshold:
        blockers.append("ROUTER_READY_FOR_ENTRY_BELOW_THRESHOLD")
    if not _paper_lifecycle_clean_for_start(evidence):
        blockers.append("PAPER_LIFECYCLE_NOT_CLEAN")
    if _auto_approval_stale(evidence):
        blockers.append("AUTO_APPROVAL_STALE")
    if _as_int(evidence.open_positions) > 0:
        blockers.append("OPEN_POSITIONS_PRESENT")
    if _paper_session_active(evidence):
        blockers.append("PAPER_SESSION_ALREADY_RUNNING")
    if not decision.can_start_session:
        blockers.append("STARTUP_COORDINATOR_DID_NOT_ALLOW_SESSION_START")
    return not blockers, blockers


def _auto_approval_gates_ready(evidence: StartupEvidence) -> tuple[bool, list[str]]:
    threshold = max(1, _as_int(evidence.threshold, 20))
    blockers: list[str] = []
    if not _paper_safety_ok(evidence):
        blockers.append("PAPER_SAFETY_FLAGS_UNSAFE")
    if not _paper_session_active(evidence):
        blockers.append("PAPER_SESSION_NOT_ACTIVE")
    if not _provider_ready(evidence):
        blockers.append("PROVIDER_NOT_READY")
    if not _final30_trade_ready(evidence):
        blockers.append("FINAL30_TRADE_DATA_NOT_READY")
    if _router_ready_for_entry_count(evidence) < threshold:
        blockers.append("ROUTER_READY_FOR_ENTRY_BELOW_THRESHOLD")
    if _auto_approval_stale(evidence):
        blockers.append("AUTO_APPROVAL_STALE")
    if _as_int(evidence.open_positions) > 0:
        blockers.append("OPEN_POSITIONS_PRESENT")
    return not blockers, blockers


def _validation_passed(result: dict[str, Any] | None) -> bool:
    if not isinstance(result, dict):
        return False
    return _upper(result.get("validation_status") or result.get("status")) in VALIDATION_PASS_STATUSES


def _zerodha_status(evidence: StartupEvidence) -> str:
    if evidence.zerodha_auth_required:
        return "AUTH_REQUIRED"
    if evidence.zerodha_market_data_enabled:
        return "CONFIGURED"
    return "NOT_CONFIGURED"


def _active_blocker(evidence: StartupEvidence, decision: StartupDecision, extra: str | None = None) -> str | None:
    if extra:
        return _bounded(extra)
    for value in (
        decision.primary_blocker,
        evidence.trade_data_blocker,
        evidence.verified_snapshot_blocker,
        (decision.blockers or [None])[0],
    ):
        if value:
            return _bounded(value)
    return None


def _public_action(result: dict[str, Any] | None) -> dict[str, Any] | None:
    if not isinstance(result, dict):
        return None
    allowed = (
        "action",
        "status",
        "dry_run",
        "reason",
        "external_blocker",
        "next_data_action",
        "budget_status",
        "validation_status",
        "new_entries_block_reason",
        "next_safe_command",
        "canonical_session_restarted",
        "duplicate_session_blocked",
        "STALE_AUTO_APPROVAL_NEUTRALIZED",
        "activated",
    )
    return {key: _bounded(result.get(key), 220) for key in allowed if key in result}


class LiveConsole:
    def __init__(self, options: LiveConsoleOptions, actions: LiveConsoleActions | None = None) -> None:
        self.options = options
        self.actions = actions or LiveConsoleActions()
        self.actions.repair = self.actions.repair or _default_repair
        self.actions.validate_startup = self.actions.validate_startup or _default_validate_startup
        self.actions.start_session = self.actions.start_session or _default_start_session
        self.actions.neutralize_auto_approval = (
            self.actions.neutralize_auto_approval or _default_neutralize_auto_approval
        )
        self.actions.activate_auto_approval = (
            self.actions.activate_auto_approval or _default_activate_auto_approval
        )
        self.started_at = self.actions.monotonic()
        self.current_state: LiveConsoleState | None = None
        self.state_entered_at = self.started_at
        self.hydration_attempts = 0
        self.provider_warmup_attempts = 0
        self.replacement_attempted = False
        self.session_start_requested = False
        self.session_start_requested_at: float | None = None

    def _transition_state(self, state: LiveConsoleState) -> None:
        if self.current_state != state:
            self.current_state = state
            self.state_entered_at = self.actions.monotonic()

    def _state_elapsed_seconds(self) -> int:
        return int(self.actions.monotonic() - self.state_entered_at)

    def _deadline_exceeded(self, state: LiveConsoleState) -> bool:
        if self.current_state != state:
            return False
        return self._state_elapsed_seconds() >= max(1, self.options.max_warmup_minutes) * 60

    def _snapshot(
        self,
        state: LiveConsoleState,
        evidence: StartupEvidence,
        decision: StartupDecision,
        *,
        action_result: dict[str, Any] | None = None,
        next_action: str | None = None,
        blocker: str | None = None,
    ) -> LiveConsoleSnapshot:
        self._transition_state(state)
        return LiveConsoleSnapshot(
            state=state,
            time_ist=_now_ist(),
            market_phase=evidence.market_phase or ("MARKET_OPEN" if evidence.market_open else "UNKNOWN"),
            market_open=bool(evidence.market_open),
            provider_status=str(evidence.provider_status or "UNKNOWN"),
            provider_readiness_state=str(evidence.provider_readiness_state or "UNKNOWN"),
            zerodha_status=_zerodha_status(evidence),
            final30_lock_status=str(evidence.final30_lock_status or "UNKNOWN"),
            final30_count=_as_int(evidence.final30_count),
            trade_data_ready_count=_as_int(evidence.trade_data_ready_count),
            min_trade_ready_threshold=max(1, _as_int(evidence.threshold, 20)),
            router_ready_for_entry_count=_router_ready_for_entry_count(evidence),
            active_blocker=_active_blocker(evidence, decision, blocker),
            next_action=str(next_action or decision.next_action or decision.repair_action.value),
            paper_session_status=str(evidence.paper_session_state or "UNKNOWN"),
            paper_lifecycle_status=str(evidence.paper_lifecycle_status or "UNKNOWN"),
            paper_auto_approval_state=str(evidence.paper_auto_approval_state or "UNKNOWN"),
            open_positions=_as_int(evidence.open_positions),
            safety_flags=_safety_flags(evidence),
            hydration_attempts=self.hydration_attempts,
            provider_warmup_attempts=self.provider_warmup_attempts,
            elapsed_seconds=self._state_elapsed_seconds(),
            last_action=_public_action(action_result),
        )

    def _run_repair(self, action: RepairAction, evidence: StartupEvidence) -> dict[str, Any]:
        if action == RepairAction.RUN_PROVIDER_WARMUP:
            self.provider_warmup_attempts += 1
        if action in HYDRATION_REPAIR_ACTIONS:
            self.hydration_attempts += 1
        return self.actions.repair(action, evidence, self.options.dry_run_once)

    def _start_request_pending(self) -> bool:
        if not self.session_start_requested:
            return False
        if self.session_start_requested_at is None:
            return True
        age = self.actions.monotonic() - self.session_start_requested_at
        if age < SESSION_START_RECHECK_SECONDS:
            return True
        self.session_start_requested = False
        self.session_start_requested_at = None
        return False

    def step(self) -> LiveConsoleCycle:
        evidence = self.actions.collect_evidence()
        decision = self.actions.decide(evidence)
        if _paper_session_active(evidence):
            self.session_start_requested = False
            self.session_start_requested_at = None

        if not self.options.paper or not _paper_safety_ok(evidence):
            snap = self._snapshot(
                LiveConsoleState.STOPPED_SAFE,
                evidence,
                decision,
                next_action="OPERATOR_REVIEW_REQUIRED",
                blocker="PAPER_SAFETY_FLAGS_UNSAFE",
            )
            return LiveConsoleCycle(snap, terminal=True, exit_code=2)

        if _auto_approval_without_session(evidence, decision):
            action_result = self.actions.neutralize_auto_approval(evidence, self.options.dry_run_once)
            terminal = action_result.get("status") == "BLOCKED"
            snap = self._snapshot(
                LiveConsoleState.PRECHECK,
                evidence,
                decision,
                action_result=action_result,
                next_action=STALE_AUTO_APPROVAL_NEUTRALIZER_COMMAND,
                blocker="AUTO_APPROVAL_WITHOUT_SESSION",
            )
            return LiveConsoleCycle(snap, terminal=terminal, exit_code=2 if terminal else 0)

        if decision.state == StartupState.TRUE_BLOCKED_SAFETY:
            snap = self._snapshot(
                LiveConsoleState.STOPPED_SAFE,
                evidence,
                decision,
                next_action=decision.next_action,
            )
            return LiveConsoleCycle(snap, terminal=True, exit_code=2)

        if decision.state == StartupState.TRUE_EXTERNAL_PROVIDER_BLOCKER:
            snap = self._snapshot(
                LiveConsoleState.TRUE_EXTERNAL_PROVIDER_BLOCKER,
                evidence,
                decision,
                next_action=decision.next_action,
            )
            return LiveConsoleCycle(snap, terminal=True, exit_code=3)

        if _as_int(evidence.open_positions) > 0:
            snap = self._snapshot(
                LiveConsoleState.MONITORING,
                evidence,
                decision,
                next_action=RepairAction.MONITOR_OPEN_POSITION.value,
                blocker=decision.primary_blocker or "OPEN_POSITIONS_PRESENT",
            )
            return LiveConsoleCycle(snap)

        if not evidence.market_open:
            if decision.state == StartupState.SESSION_CLOSED_CLEAN:
                snap = self._snapshot(
                    LiveConsoleState.STOPPED_SAFE,
                    evidence,
                    decision,
                    next_action=decision.next_action,
                    blocker=decision.must_not_start_reason or "SESSION_CLOSED",
                )
                return LiveConsoleCycle(snap, terminal=True, exit_code=0)
            snap = self._snapshot(
                LiveConsoleState.WAIT_FOR_MARKET_OPEN,
                evidence,
                decision,
                next_action=RepairAction.WAIT_FOR_MARKET_OPEN.value,
            )
            return LiveConsoleCycle(snap)

        if decision.repair_action == RepairAction.RUN_PROVIDER_WARMUP:
            if self._deadline_exceeded(LiveConsoleState.PROVIDER_WARMUP):
                snap = self._snapshot(
                    LiveConsoleState.TRUE_EXTERNAL_PROVIDER_BLOCKER,
                    evidence,
                    decision,
                    next_action=RepairAction.REPORT_EXTERNAL_PROVIDER_BLOCKER.value,
                    blocker=decision.primary_blocker or "PROVIDER_WARMUP_DEADLINE_EXCEEDED",
                )
                return LiveConsoleCycle(snap, terminal=True, exit_code=3)
            action_result = self._run_repair(RepairAction.RUN_PROVIDER_WARMUP, evidence)
            snap = self._snapshot(
                LiveConsoleState.PROVIDER_WARMUP,
                evidence,
                decision,
                action_result=action_result,
                next_action=RepairAction.RUN_PROVIDER_WARMUP.value,
            )
            return LiveConsoleCycle(snap)

        if decision.repair_action == RepairAction.RUN_FINAL30_DISCOVERY:
            action_result = self._run_repair(RepairAction.RUN_FINAL30_DISCOVERY, evidence)
            snap = self._snapshot(
                LiveConsoleState.FINAL30_DISCOVERY,
                evidence,
                decision,
                action_result=action_result,
                next_action=RepairAction.RUN_FINAL30_DISCOVERY.value,
            )
            return LiveConsoleCycle(snap)

        if decision.repair_action in HYDRATION_REPAIR_ACTIONS:
            warmup = _market_candle_warmup(evidence, decision)
            state = LiveConsoleState.MARKET_CANDLE_WARMUP if warmup else LiveConsoleState.FINAL30_HYDRATING
            if (
                self.hydration_attempts >= max(1, self.options.max_hydration_attempts)
                or self._deadline_exceeded(state)
            ):
                if not self.replacement_attempted:
                    self.replacement_attempted = True
                    action_result = self._run_repair(RepairAction.RUN_FINAL30_REPLACEMENT, evidence)
                    snap = self._snapshot(
                        LiveConsoleState.FINAL30_HYDRATING,
                        evidence,
                        decision,
                        action_result=action_result,
                        next_action=RepairAction.RUN_FINAL30_REPLACEMENT.value,
                    )
                    return LiveConsoleCycle(snap)
                snap = self._snapshot(
                    LiveConsoleState.TRUE_EXTERNAL_PROVIDER_BLOCKER,
                    evidence,
                    decision,
                    next_action=RepairAction.REPORT_EXTERNAL_PROVIDER_BLOCKER.value,
                    blocker=decision.primary_blocker or "FINAL30_HYDRATION_DEADLINE_EXCEEDED",
                )
                return LiveConsoleCycle(snap, terminal=True, exit_code=3)
            action_result = self._run_repair(decision.repair_action, evidence)
            next_action = (
                RepairAction.RUN_FINAL30_CANDLE_HYDRATION.value
                if warmup
                else decision.repair_action.value
            )
            snap = self._snapshot(
                state,
                evidence,
                decision,
                action_result=action_result,
                next_action=next_action,
                )
            return LiveConsoleCycle(snap)

        if self._start_request_pending():
            snap = self._snapshot(
                LiveConsoleState.PAPER_SESSION_STARTING,
                evidence,
                decision,
                next_action="REVALIDATE_PAPER_SESSION",
                blocker="PAPER_SESSION_START_ALREADY_REQUESTED",
            )
            return LiveConsoleCycle(snap)

        start_ready, start_blockers = _start_gates_ready(evidence, decision)
        if start_ready:
            if not self.options.start_session_when_ready:
                snap = self._snapshot(
                    LiveConsoleState.FINAL30_TRADE_READY,
                    evidence,
                    decision,
                    next_action="START_SESSION_DISABLED_BY_FLAG",
                )
                return LiveConsoleCycle(snap)
            validation_result = self.actions.validate_startup(evidence, decision, self.options.dry_run_once)
            if not _validation_passed(validation_result):
                snap = self._snapshot(
                    LiveConsoleState.VALIDATION,
                    evidence,
                    decision,
                    action_result=validation_result,
                    next_action=validation_result.get("next_safe_command") or "nse-market-open-validation --paper --hydrate-and-validate",
                    blocker=validation_result.get("reason")
                    or validation_result.get("new_entries_block_reason")
                    or "MARKET_OPEN_VALIDATION_FAILED",
                )
                return LiveConsoleCycle(snap)
            action_result = self.actions.start_session(evidence, self.options.dry_run_once)
            status = _upper(action_result.get("status"))
            state = (
                LiveConsoleState.PAPER_SESSION_RUNNING
                if status == "PAPER_SESSION_ALREADY_RUNNING"
                else LiveConsoleState.PAPER_SESSION_STARTING
            )
            terminal = status in {
                "PAPER_SESSION_NOT_STARTED_DUPLICATE_SESSION",
                "PAPER_SESSION_NOT_STARTED_LEGACY_SESSION_PRESENT",
                "PAPER_SESSION_START_FAILED",
            }
            if status in {"PAPER_SESSION_START_REQUESTED", "DRY_RUN_WOULD_START_PAPER_SESSION"}:
                self.session_start_requested = True
                self.session_start_requested_at = self.actions.monotonic()
            snap = self._snapshot(
                state,
                evidence,
                decision,
                action_result=action_result,
                next_action="REVALIDATE_PAPER_SESSION",
                blocker=action_result.get("status") if terminal else None,
            )
            return LiveConsoleCycle(snap, terminal=terminal, exit_code=2 if terminal else 0)

        if decision.state == StartupState.PAPER_SESSION_START_ALLOWED:
            snap = self._snapshot(
                LiveConsoleState.FINAL30_TRADE_READY,
                evidence,
                decision,
                next_action="WAIT_FOR_STRICT_LIVE_CONSOLE_GATES",
                blocker=",".join(start_blockers[:3]) if start_blockers else None,
            )
            return LiveConsoleCycle(snap)

        auto_ready, auto_blockers = _auto_approval_gates_ready(evidence)
        if _paper_session_active(evidence) and auto_ready:
            action_result = None
            if (
                not self.options.no_auto_approval
                and _upper(evidence.paper_auto_approval_state) != RUNNING_DATE_SCOPED
            ):
                action_result = self.actions.activate_auto_approval(evidence, self.options.dry_run_once)
            state = (
                LiveConsoleState.NO_VALID_SETUP
                if decision.state == StartupState.SYSTEM_READY_NO_VALID_SETUP
                else LiveConsoleState.MONITORING
            )
            snap = self._snapshot(
                state,
                evidence,
                decision,
                action_result=action_result,
                next_action="MONITOR_PAPER_RUNTIME" if self.options.monitor_after_start else "STOP_AFTER_START",
            )
            return LiveConsoleCycle(snap, terminal=not self.options.monitor_after_start, exit_code=0)

        if _paper_session_active(evidence):
            snap = self._snapshot(
                LiveConsoleState.PAPER_SESSION_RUNNING,
                evidence,
                decision,
                next_action="WAIT_FOR_AUTO_APPROVAL_GATES",
                blocker=",".join(auto_blockers[:3]) if auto_blockers else None,
            )
            return LiveConsoleCycle(snap)

        if decision.state == StartupState.SYSTEM_READY_NO_VALID_SETUP:
            snap = self._snapshot(
                LiveConsoleState.NO_VALID_SETUP,
                evidence,
                decision,
                next_action="AWAIT_GENUINE_SETUP",
            )
            return LiveConsoleCycle(snap)

        if _upper(evidence.final30_lock_status) == "LOCKED" and not _final30_trade_ready(evidence):
            snap = self._snapshot(
                LiveConsoleState.FINAL30_LOCKED_DATA_PARTIAL,
                evidence,
                decision,
                next_action=decision.next_action,
            )
            return LiveConsoleCycle(snap)

        snap = self._snapshot(
            LiveConsoleState.PRECHECK,
            evidence,
            decision,
            next_action=decision.next_action,
        )
        return LiveConsoleCycle(snap)

    def emit(self, snapshot: LiveConsoleSnapshot) -> None:
        if self.options.json_output:
            print(json.dumps(snapshot_to_dict(snapshot), separators=(",", ":"), default=str), flush=True)
        else:
            print(render_dashboard(snapshot), flush=True)

    def run(self) -> int:
        while True:
            cycle = self.step()
            self.emit(cycle.snapshot)
            if self.options.dry_run_once:
                return 0 if cycle.exit_code in {0, 3} else cycle.exit_code
            if cycle.terminal:
                return cycle.exit_code
            self.actions.sleep(max(1, self.options.interval_seconds))


def snapshot_to_dict(snapshot: LiveConsoleSnapshot) -> dict[str, Any]:
    return {
        "state": snapshot.state.value,
        "time_ist": snapshot.time_ist,
        "market_phase": snapshot.market_phase,
        "market_open": snapshot.market_open,
        "provider_status": snapshot.provider_status,
        "provider_readiness_state": snapshot.provider_readiness_state,
        "zerodha_status": snapshot.zerodha_status,
        "final30_lock_status": snapshot.final30_lock_status,
        "final30_count": snapshot.final30_count,
        "trade_data_ready_count": snapshot.trade_data_ready_count,
        "min_trade_ready_threshold": snapshot.min_trade_ready_threshold,
        "router_ready_for_entry_count": snapshot.router_ready_for_entry_count,
        "active_blocker": snapshot.active_blocker,
        "next_action": snapshot.next_action,
        "paper_session_status": snapshot.paper_session_status,
        "paper_lifecycle_status": snapshot.paper_lifecycle_status,
        "paper_auto_approval_state": snapshot.paper_auto_approval_state,
        "open_positions": snapshot.open_positions,
        "safety_flags": snapshot.safety_flags,
        "hydration_attempts": snapshot.hydration_attempts,
        "provider_warmup_attempts": snapshot.provider_warmup_attempts,
        "elapsed_seconds": snapshot.elapsed_seconds,
        "last_action": snapshot.last_action,
    }


def render_dashboard(snapshot: LiveConsoleSnapshot) -> str:
    flags = snapshot.safety_flags
    last_action = snapshot.last_action or {}
    lines = [
        f"NSE LIVE CONSOLE: {snapshot.state.value}",
        f"time_ist: {snapshot.time_ist}",
        f"market_phase: {snapshot.market_phase} market_open: {str(snapshot.market_open).lower()}",
        f"provider: {snapshot.provider_status}/{snapshot.provider_readiness_state} zerodha: {snapshot.zerodha_status}",
        (
            "final30: "
            f"{snapshot.final30_lock_status} count={snapshot.final30_count} "
            f"trade_ready={snapshot.trade_data_ready_count}/{snapshot.min_trade_ready_threshold} "
            f"router_entry={snapshot.router_ready_for_entry_count}/{snapshot.min_trade_ready_threshold}"
        ),
        f"active_blocker: {snapshot.active_blocker or 'NONE'}",
        f"next_action: {snapshot.next_action}",
        (
            "paper_session: "
            f"{snapshot.paper_session_status} lifecycle={snapshot.paper_lifecycle_status} "
            f"auto={snapshot.paper_auto_approval_state}"
        ),
        f"open_positions: {snapshot.open_positions}",
        (
            "safety: "
            f"PAPER={str(flags.get('paper')).lower()} "
            f"LIVE_NOT_ALLOWED={str(flags.get('LIVE_NOT_ALLOWED')).lower()} "
            f"live_order_enabled={str(flags.get('live_order_enabled')).lower()} "
            f"allow_live_trading={str(flags.get('allow_live_trading')).lower()} "
            f"real_broker_order_path_called={str(flags.get('real_broker_order_path_called')).lower()} "
            f"credentials_printed={str(flags.get('credentials_printed')).lower()}"
        ),
        (
            "attempts: "
            f"provider_warmup={snapshot.provider_warmup_attempts} "
            f"hydration={snapshot.hydration_attempts} elapsed_seconds={snapshot.elapsed_seconds}"
        ),
    ]
    if last_action:
        lines.append(
            "last_action: "
            f"action={last_action.get('action', '-')} "
            f"status={last_action.get('status', '-')} "
            f"reason={last_action.get('reason', '-')}"
        )
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Foreground PAPER-only NSE live console autopilot.")
    parser.add_argument("--paper", action="store_true", default=True, help="PAPER-only guard; enabled by default.")
    parser.add_argument("--interval-seconds", type=int, default=30)
    parser.add_argument("--max-warmup-minutes", type=int, default=20)
    parser.add_argument("--max-hydration-attempts", type=int, default=5)
    parser.add_argument(
        "--start-session-when-ready",
        action=argparse.BooleanOptionalAction,
        default=True,
    )
    parser.add_argument(
        "--monitor-after-start",
        action=argparse.BooleanOptionalAction,
        default=True,
    )
    parser.add_argument("--no-auto-approval", action="store_true")
    parser.add_argument("--json", action="store_true", dest="json_output")
    parser.add_argument("--dry-run-once", action="store_true")
    return parser


def options_from_args(args: argparse.Namespace) -> LiveConsoleOptions:
    return LiveConsoleOptions(
        paper=bool(args.paper),
        interval_seconds=max(1, int(args.interval_seconds or 30)),
        max_warmup_minutes=max(1, int(args.max_warmup_minutes or 20)),
        max_hydration_attempts=max(1, int(args.max_hydration_attempts or 5)),
        start_session_when_ready=bool(args.start_session_when_ready),
        monitor_after_start=bool(args.monitor_after_start),
        no_auto_approval=bool(args.no_auto_approval),
        json_output=bool(args.json_output),
        dry_run_once=bool(args.dry_run_once),
    )


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    options = options_from_args(args)
    try:
        if options.dry_run_once:
            with read_only_state_context():
                return LiveConsole(options).run()
        return LiveConsole(options).run()
    except KeyboardInterrupt:
        print("NSE LIVE CONSOLE: STOPPED_SAFE", flush=True)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
