from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any
from uuid import uuid4
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
FACT_VERSION = "startup-facts-v1"


class MissionState(str, Enum):
    BOOTSTRAP = "BOOTSTRAP"
    ENV_PREFLIGHT = "ENV_PREFLIGHT"
    CREDENTIAL_CHECK = "CREDENTIAL_CHECK"
    CREDENTIAL_UPDATE_REQUIRED = "CREDENTIAL_UPDATE_REQUIRED"
    MARKET_PHASE_CHECK = "MARKET_PHASE_CHECK"
    STATE_RECONCILIATION = "STATE_RECONCILIATION"
    POSITION_PROTECTION_CHECK = "POSITION_PROTECTION_CHECK"
    PROVIDER_WARMUP = "PROVIDER_WARMUP"
    FINAL30_CHECK = "FINAL30_CHECK"
    SESSION_START_OR_REUSE = "SESSION_START_OR_REUSE"
    APPROVAL_ACTIVATION = "APPROVAL_ACTIVATION"
    POST_ACTION_FACT_REBUILD = "POST_ACTION_FACT_REBUILD"
    ENTRY_GATE_EVALUATION = "ENTRY_GATE_EVALUATION"
    RUNTIME_ACTIVE = "RUNTIME_ACTIVE"
    NO_TRADE_REASONED = "NO_TRADE_REASONED"
    WAIT_RETRY = "WAIT_RETRY"
    SESSION_CLOSED = "SESSION_CLOSED"
    MANUAL_ACTION_REQUIRED = "MANUAL_ACTION_REQUIRED"
    HARD_SAFETY_HALT = "HARD_SAFETY_HALT"
    UNKNOWN_FAIL_CLOSED = "UNKNOWN_FAIL_CLOSED"


class ContradictionSeverity(str, Enum):
    INFO = "INFO"
    WARNING = "WARNING"
    ENTRY_BLOCKING = "ENTRY_BLOCKING"
    FATAL = "FATAL"
    UNKNOWN_FAIL_CLOSED = "UNKNOWN_FAIL_CLOSED"


class EntryGateState(str, Enum):
    OPEN = "OPEN"
    CLOSED_SESSION = "CLOSED_SESSION"
    WAIT_CREDENTIAL = "WAIT_CREDENTIAL"
    WAIT_PROVIDER = "WAIT_PROVIDER"
    WAIT_PREMARKET = "WAIT_PREMARKET"
    WAIT_RATE_LIMIT = "WAIT_RATE_LIMIT"
    BLOCKED_ENVIRONMENT = "BLOCKED_ENVIRONMENT"
    BLOCKED_SAFETY = "BLOCKED_SAFETY"
    BLOCKED_PROVIDER = "BLOCKED_PROVIDER"
    BLOCKED_POSITION_PROTECTION = "BLOCKED_POSITION_PROTECTION"
    BLOCKED_FINAL30 = "BLOCKED_FINAL30"
    BLOCKED_RUNTIME_CONTRADICTION = "BLOCKED_RUNTIME_CONTRADICTION"
    BLOCKED_STATE_CORRUPTION = "BLOCKED_STATE_CORRUPTION"
    MANUAL_ACTION_REQUIRED = "MANUAL_ACTION_REQUIRED"
    NO_TRADE_REASONED = "NO_TRADE_REASONED"
    UNKNOWN_FAIL_CLOSED = "UNKNOWN_FAIL_CLOSED"


@dataclass(frozen=True)
class RetryPolicy:
    max_attempts: int
    sleep_seconds: int
    backoff_policy: str = "EXPONENTIAL_CAPPED"
    max_sleep_seconds: int = 30
    stop_condition: str = "CANONICAL_FACT_READY"
    manual_escalation_condition: str = "RETRY_BUDGET_EXHAUSTED"

    def delay(self, attempt: int) -> int:
        exponent = max(0, int(attempt) - 1)
        return min(self.max_sleep_seconds, self.sleep_seconds * (2 ** exponent))


RETRY_POLICIES = {
    "PROVIDER_WARMING_UP": RetryPolicy(3, 2),
    "RATE_LIMIT_WAIT_RETRY": RetryPolicy(3, 5),
    "NETWORK_WAIT_RETRY": RetryPolicy(3, 2),
    "CANDLE_WARMUP": RetryPolicy(3, 2),
    "TMUX_HEARTBEAT_DELAY": RetryPolicy(5, 1, max_sleep_seconds=5),
}


@dataclass(frozen=True)
class StateContract:
    state_name: MissionState
    inputs: tuple[str, ...]
    safe_actions_allowed: tuple[str, ...]
    safe_actions_forbidden: tuple[str, ...]
    exit_condition: str
    next_state: MissionState
    operator_message: str
    next_action: str


def _contract(state: MissionState, next_state: MissionState, action: str) -> StateContract:
    return StateContract(
        state_name=state,
        inputs=("canonical_facts",),
        safe_actions_allowed=("READ_FACTS", "REBUILD_FACTS"),
        safe_actions_forbidden=("ENABLE_LIVE", "CALL_REAL_BROKER", "BYPASS_GATE", "FULL_UNIVERSE_SCAN"),
        exit_condition=f"{state.value}_COMPLETE",
        next_state=next_state,
        operator_message=state.value.replace("_", " ").title(),
        next_action=action,
    )


STATE_CONTRACTS = {
    state: _contract(state, MissionState.UNKNOWN_FAIL_CLOSED, "Run nse-start-now")
    for state in MissionState
}
STATE_CONTRACTS.update({
    MissionState.BOOTSTRAP: _contract(MissionState.BOOTSTRAP, MissionState.ENV_PREFLIGHT, "Run nse-start-now"),
    MissionState.RUNTIME_ACTIVE: _contract(MissionState.RUNTIME_ACTIVE, MissionState.RUNTIME_ACTIVE, "nse-paper-tail --human"),
    MissionState.SESSION_CLOSED: _contract(MissionState.SESSION_CLOSED, MissionState.SESSION_CLOSED, "Wait for next market session, then run nse-start-now"),
    MissionState.CREDENTIAL_UPDATE_REQUIRED: _contract(MissionState.CREDENTIAL_UPDATE_REQUIRED, MissionState.PROVIDER_WARMUP, "Update Dhan token securely when prompted"),
    MissionState.HARD_SAFETY_HALT: _contract(MissionState.HARD_SAFETY_HALT, MissionState.HARD_SAFETY_HALT, "Correct PAPER safety configuration manually, then run nse-start-now"),
    MissionState.UNKNOWN_FAIL_CLOSED: _contract(MissionState.UNKNOWN_FAIL_CLOSED, MissionState.UNKNOWN_FAIL_CLOSED, "Inspect canonical startup facts; entries remain blocked"),
})


@dataclass
class CanonicalStartupFacts:
    run_id: str = field(default_factory=lambda: uuid4().hex)
    fact_version: str = FACT_VERSION
    timestamp_ist: str = field(default_factory=lambda: datetime.now(IST).isoformat())
    date_context: str = field(default_factory=lambda: datetime.now(IST).date().isoformat())
    market_phase: str = "UNKNOWN_FAIL_CLOSED"
    calendar_state: str = "UNKNOWN_FAIL_CLOSED"
    environment_state: str = "UNKNOWN_FAIL_CLOSED"
    dependency_state: str = "UNKNOWN_FAIL_CLOSED"
    credential_state: str = "UNKNOWN_FAIL_CLOSED"
    credential_update_required: bool = False
    session_allowed: bool = False
    provider_required: bool = True
    provider_readiness: str = "UNKNOWN_FAIL_CLOSED"
    provider_data_freshness: str = "UNKNOWN_FAIL_CLOSED"
    provider_mapping_health: str = "UNKNOWN_FAIL_CLOSED"
    final30_status: str = "UNKNOWN_FAIL_CLOSED"
    final30_count: int = 0
    final30_mapping_health: str = "UNKNOWN_FAIL_CLOSED"
    runtime_scan_count: int = 0
    runtime_scan_scope_valid: bool = False
    paper_session_state: str = "UNKNOWN_FAIL_CLOSED"
    paper_session_owner: str | None = None
    paper_session_heartbeat: str = "UNKNOWN_FAIL_CLOSED"
    paper_approval_state: str = "UNKNOWN_FAIL_CLOSED"
    paper_approval_date: str | None = None
    open_positions_count: int = 0
    position_protection_state: str = "UNKNOWN_FAIL_CLOSED"
    fast_monitor_state: str = "UNKNOWN_FAIL_CLOSED"
    sl_monitor_state: str = "UNKNOWN_FAIL_CLOSED"
    eod_squareoff_state: str = "UNKNOWN_FAIL_CLOSED"
    agent_readiness: str = "UNKNOWN_FAIL_CLOSED"
    cache_fallback_state: str = "UNKNOWN_FAIL_CLOSED"
    state_file_health: str = "UNKNOWN_FAIL_CLOSED"
    runtime_contradictions: list[str] = field(default_factory=list)
    safety_flags: dict[str, Any] = field(default_factory=dict)
    paper_entry_gate: str = EntryGateState.UNKNOWN_FAIL_CLOSED.value
    entry_blockers: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    info_messages: list[str] = field(default_factory=list)
    health_classification: str = "UNKNOWN_FAIL_CLOSED"
    resolution_class: str = "UNKNOWN_FAIL_CLOSED"
    next_action: str = "Inspect canonical startup facts; entries remain blocked"
    decision_state: str = "UNKNOWN_FAIL_CLOSED"
    operator_display_state: str = "UNKNOWN_FAIL_CLOSED"
    manual_action_required: bool = True
    repair_actions_available: list[str] = field(default_factory=list)
    repair_actions_taken: list[str] = field(default_factory=list)
    post_repair_fact_version: str | None = None

    @property
    def is_safe_paper_mode(self) -> bool:
        flags = self.safety_flags
        return bool(
            str(flags.get("trading_mode") or "PAPER").upper() == "PAPER"
            and flags.get("LIVE_NOT_ALLOWED") is True
            and not flags.get("live_order_enabled")
            and not flags.get("allow_live_trading")
            and not flags.get("real_broker_order_path_called")
            and not flags.get("credentials_printed")
        )

    @property
    def is_environment_ready(self) -> bool:
        return self.environment_state == "READY" and self.dependency_state == "READY"

    @property
    def is_credential_valid(self) -> bool:
        return self.credential_state == "VALID"

    @property
    def is_market_open(self) -> bool:
        return self.market_phase == "MARKET_OPEN"

    @property
    def is_session_allowed(self) -> bool:
        return self.session_allowed and self.is_market_open

    @property
    def is_provider_required(self) -> bool:
        return self.provider_required

    @property
    def is_provider_tradeable(self) -> bool:
        return (not self.provider_required) or self.provider_readiness == "CORE_DATA_READY"

    @property
    def is_final30_tradeable(self) -> bool:
        return self.final30_status in {"LOCKED_TRADEABLE", "LOCKED_WARNING"} and self.final30_count == 30

    @property
    def is_runtime_scan_bounded(self) -> bool:
        return self.runtime_scan_scope_valid and self.runtime_scan_count == 30

    @property
    def is_session_running(self) -> bool:
        return self.paper_session_state == "RUNNING"

    @property
    def is_approval_active_today(self) -> bool:
        return self.paper_approval_state == "RUNNING_DATE_SCOPED" and self.paper_approval_date == self.date_context

    @property
    def is_position_protection_safe(self) -> bool:
        return self.position_protection_state in {"SAFE", "NO_OPEN_POSITIONS"}

    @property
    def is_entry_allowed(self) -> bool:
        return self.paper_entry_gate == EntryGateState.OPEN.value and not self.entry_blockers

    @property
    def is_no_trade_reasoned(self) -> bool:
        return self.paper_entry_gate == EntryGateState.NO_TRADE_REASONED.value

    @property
    def can_auto_repair(self) -> bool:
        return bool(self.repair_actions_available) and not self.requires_manual_action

    @property
    def requires_manual_action(self) -> bool:
        return self.manual_action_required or self.paper_entry_gate == EntryGateState.MANUAL_ACTION_REQUIRED.value

    def as_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["derived"] = {
            name: getattr(self, name)
            for name in (
                "is_safe_paper_mode", "is_environment_ready", "is_credential_valid", "is_market_open",
                "is_session_allowed", "is_provider_required", "is_provider_tradeable", "is_final30_tradeable",
                "is_runtime_scan_bounded", "is_session_running", "is_approval_active_today",
                "is_position_protection_safe", "is_entry_allowed", "is_no_trade_reasoned",
                "can_auto_repair", "requires_manual_action",
            )
        }
        return data


def contradiction_severity(value: Any) -> ContradictionSeverity:
    text = str(value or "").upper()
    for severity in ("FATAL", "ENTRY_BLOCKING", "WARNING", "INFO"):
        if f":{severity}:" in text or text.startswith(f"{severity}:"):
            return ContradictionSeverity(severity)
    return ContradictionSeverity.UNKNOWN_FAIL_CLOSED


def canonical_next_action(action: Any, *, session_closed: bool = False) -> str:
    if session_closed:
        return "Wait for next market session, then run nse-start-now"
    text = str(action or "").strip()
    if not text:
        return "Run nse-start-now"
    if text == "nse-start" or text.startswith("nse-start "):
        return "nse-start-now"
    return text


def canonical_mission_verdict(value: Any) -> str:
    verdict = str(value or "").upper()
    if verdict == "GREEN_READY_PAPER_RUNTIME_ACTIVE":
        return verdict
    if verdict in {"GREEN_SESSION_CLOSED", "GREEN_SESSION_CLOSED_POST_MARKET"}:
        return "GREEN_SESSION_CLOSED"
    if verdict.startswith("ORANGE") or verdict == "WAIT_RETRY":
        return "WAIT_RETRY"
    if verdict in {"RED_UNSAFE_LIVE_PATH", "HARD_SAFETY_HALT", "BLACK_HALT"}:
        return "HARD_SAFETY_HALT"
    if verdict.startswith("RED") or verdict == "MANUAL_ACTION_REQUIRED":
        return "MANUAL_ACTION_REQUIRED"
    return "UNKNOWN_FAIL_CLOSED"


def mission_state(value: Any) -> MissionState:
    try:
        return MissionState(str(value or "").upper())
    except ValueError:
        return MissionState.UNKNOWN_FAIL_CLOSED


def retry_policy(state: Any) -> RetryPolicy | None:
    return RETRY_POLICIES.get(str(state or "").upper())


def credential_state_from_provider(provider_state: Any, token_state: Any = None) -> str:
    provider = str(provider_state or "").upper()
    token = str(token_state or "").upper()
    if token in {"MISSING", "EXPIRED"} or provider in {"AUTH_FAILED", "PROVIDER_AUTH_FAILED"}:
        return "REQUIRES_SECURE_INPUT"
    if provider in {"NETWORK_FAILED", "PROVIDER_NETWORK_FAILED"}:
        return "NETWORK_WAIT_RETRY"
    if provider in {"RATE_LIMITED", "PROVIDER_RATE_LIMITED"}:
        return "RATE_LIMIT_WAIT_RETRY"
    if provider in {"CORE_DATA_READY", "PROVIDER_READY", "PROVIDER_FRESH_ENOUGH"}:
        return "VALID"
    return "UNKNOWN_FAIL_CLOSED"


def environment_state_from_checks(checks: dict[str, Any]) -> str:
    if checks.get("disk_free_bytes") is not None and int(checks["disk_free_bytes"]) < 1024 ** 3:
        return "DISK_FULL"
    if checks.get("permission_denied"):
        return "PERMISSION_DENIED"
    if checks.get("tmux_available") is False:
        return "TMUX_UNAVAILABLE"
    if checks.get("pythonpath_valid") is False:
        return "PYTHONPATH_INVALID"
    if checks.get("cli_wrapper_valid") is False:
        return "CLI_WRAPPER_INVALID"
    if checks.get("missing_dependencies"):
        return "MISSING_DEPENDENCY_REPAIRABLE" if checks.get("pinned_requirements_available") else "MISSING_DEPENDENCY_MANUAL"
    return "READY"


def canonicalize_active_runtime(raw: dict[str, Any], *, run_id: str | None = None) -> CanonicalStartupFacts:
    safety = raw.get("safety") if isinstance(raw.get("safety"), dict) else {}
    market_open = raw.get("market_open") is True
    session_active = raw.get("session_active") is True
    approval = str(raw.get("paper_auto_approval") or "UNKNOWN_FAIL_CLOSED")
    provider = str(raw.get("provider_readiness_state") or "UNKNOWN_FAIL_CLOSED")
    lock = str(raw.get("final_30_lock_status") or "UNKNOWN_FAIL_CLOSED")
    final_count = int(raw.get("final_30_count") or 0)
    scan_count = int(raw.get("runtime_scan_symbols_count") or 0)
    gate_open = raw.get("paper_entry_allowed") is True
    blockers = [str(item) for item in raw.get("paper_entry_blockers") or [] if item]
    facts = CanonicalStartupFacts(
        run_id=run_id or uuid4().hex,
        market_phase="MARKET_OPEN" if market_open else "POST_MARKET",
        calendar_state="MARKET_OPEN" if market_open else "HOLIDAY_OR_CLOSED",
        environment_state="READY",
        dependency_state="READY",
        credential_state="VALID",
        credential_update_required=False,
        session_allowed=market_open,
        provider_required=market_open,
        provider_readiness=provider if market_open else "NOT_REQUIRED_CLOSED_SESSION",
        provider_data_freshness="FRESH" if provider == "CORE_DATA_READY" else "NOT_TRADEABLE",
        provider_mapping_health="VALID" if provider == "CORE_DATA_READY" else "UNKNOWN_FAIL_CLOSED",
        final30_status="LOCKED_TRADEABLE" if lock == "LOCKED" and final_count == 30 else "NOT_LOCKED",
        final30_count=final_count,
        final30_mapping_health="VALID" if final_count == 30 else "UNKNOWN_FAIL_CLOSED",
        runtime_scan_count=scan_count,
        runtime_scan_scope_valid=scan_count == 30,
        paper_session_state="RUNNING" if session_active else "NOT_STARTED",
        paper_session_owner="CANONICAL_TMUX" if session_active else None,
        paper_session_heartbeat="READY" if session_active else "NOT_STARTED",
        paper_approval_state=approval,
        paper_approval_date=raw.get("paper_auto_approval_date"),
        open_positions_count=int(raw.get("open_positions_count") or 0),
        position_protection_state="NO_OPEN_POSITIONS" if int(raw.get("open_positions_count") or 0) == 0 else "SAFE",
        fast_monitor_state="READY" if session_active else "NOT_REQUIRED",
        sl_monitor_state="READY" if session_active else "NOT_REQUIRED",
        eod_squareoff_state="READY",
        agent_readiness="READY",
        cache_fallback_state="NOT_ACTIVE",
        state_file_health="OK",
        safety_flags=safety,
        paper_entry_gate=EntryGateState.OPEN.value if gate_open else (
            EntryGateState.CLOSED_SESSION.value if not market_open else EntryGateState.BLOCKED_RUNTIME_CONTRADICTION.value
        ),
        entry_blockers=blockers,
        health_classification="GREEN_READY" if gate_open and session_active else "ENTRY_BLOCKED",
        resolution_class="RUNTIME_ACTIVE" if gate_open and session_active else "BLOCKED",
        next_action=canonical_next_action(
            "nse-paper-tail --human" if gate_open and session_active else "nse-start-now",
            session_closed=not market_open,
        ),
        decision_state="READY",
        operator_display_state="RUNTIME_ACTIVE" if gate_open and session_active else "BLOCKED",
        manual_action_required=False,
    )
    if not facts.is_safe_paper_mode:
        facts.paper_entry_gate = EntryGateState.BLOCKED_SAFETY.value
        facts.entry_blockers = list(dict.fromkeys(facts.entry_blockers + ["PAPER_SAFETY_INVARIANT_FAILED"]))
        facts.health_classification = "HARD_SAFETY_HALT"
        facts.resolution_class = "HARD_SAFETY_HALT"
        facts.manual_action_required = True
        facts.next_action = "Correct PAPER safety configuration manually, then run nse-start-now"
    return facts
