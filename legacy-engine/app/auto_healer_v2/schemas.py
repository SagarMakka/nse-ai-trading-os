from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import Any, Literal

from app.auto_healer_v2.config import HealerConfig
from app.auto_healer_v2.severity import HealingMode, Severity


class IssueType(str, Enum):
    PROVIDER_WARMING_UP = "PROVIDER_WARMING_UP"
    PROVIDER_NOT_READY = "PROVIDER_NOT_READY"
    PROVIDER_STALE_CACHE = "PROVIDER_STALE_CACHE"
    PROVIDER_FRESH_LTP_TOO_LOW = "PROVIDER_FRESH_LTP_TOO_LOW"
    PROVIDER_FRESH_CANDLE_TOO_LOW = "PROVIDER_FRESH_CANDLE_TOO_LOW"
    PROVIDER_BUDGET_BLOCKED = "PROVIDER_BUDGET_BLOCKED"
    PROVIDER_TOKEN_MISSING_OR_EXPIRED = "PROVIDER_TOKEN_MISSING_OR_EXPIRED"
    FINAL30_MISSING = "FINAL30_MISSING"
    FINAL30_STALE = "FINAL30_STALE"
    FINAL30_INVALID = "FINAL30_INVALID"
    FINAL30_COUNT_ZERO = "FINAL30_COUNT_ZERO"
    FINAL30_PROGRESSIVE_LOCK_MISSING = "FINAL30_PROGRESSIVE_LOCK_MISSING"
    FINAL30_CURRENT_DAY_VALIDATION_REQUIRED = "FINAL30_CURRENT_DAY_VALIDATION_REQUIRED"
    SCANNER_STALE_LTP_HIGH = "SCANNER_STALE_LTP_HIGH"
    SCANNER_MISSING_LTP_HIGH = "SCANNER_MISSING_LTP_HIGH"
    SCANNER_RUNTIME_SCAN_ZERO = "SCANNER_RUNTIME_SCAN_ZERO"
    SCANNER_NO_ELIGIBLE_SYMBOLS = "SCANNER_NO_ELIGIBLE_SYMBOLS"
    SCANNER_DISCOVERY_INCOMPLETE = "SCANNER_DISCOVERY_INCOMPLETE"
    SESSION_CANONICAL_MISSING = "SESSION_CANONICAL_MISSING"
    SESSION_TMUX_INACTIVE = "SESSION_TMUX_INACTIVE"
    SESSION_DUPLICATE_DETECTED = "SESSION_DUPLICATE_DETECTED"
    SESSION_CYCLE_STUCK = "SESSION_CYCLE_STUCK"
    SESSION_MONITOR_HEARTBEAT_STALE = "SESSION_MONITOR_HEARTBEAT_STALE"
    SESSION_SUPERVISOR_MISMATCH = "SESSION_SUPERVISOR_MISMATCH"
    RISK_FALSE_POSITIVE_SL_BREACH = "RISK_FALSE_POSITIVE_SL_BREACH"
    RISK_CONFIRMED_SL_BREACH = "RISK_CONFIRMED_SL_BREACH"
    RISK_PREVIOUS_SESSION_EXCESS_LOSS = "RISK_PREVIOUS_SESSION_EXCESS_LOSS"
    RISK_STALE_LOCK = "RISK_STALE_LOCK"
    RISK_OPEN_POSITION_STALE = "RISK_OPEN_POSITION_STALE"
    RISK_EOD_RECONCILE_REQUIRED = "RISK_EOD_RECONCILE_REQUIRED"
    REPORTING_CONTRADICTION = "REPORTING_CONTRADICTION"
    STATE_FILE_CORRUPT = "STATE_FILE_CORRUPT"
    RUNTIME_ARTIFACT_STALE = "RUNTIME_ARTIFACT_STALE"
    UNKNOWN_CRITICAL = "UNKNOWN_CRITICAL"


@dataclass
class NormalizedIssue:
    issue_id: str
    issue_type: IssueType
    severity: Severity
    raw_blockers: list[str]
    evidence: dict[str, Any]
    detected_at: datetime
    root_cause_cluster: str | None = None
    retry_count: int = 0
    max_retries: int = 3


@dataclass
class RootCauseCluster:
    cluster_id: str
    root_cause: str
    contributing_issues: list[NormalizedIssue]
    action_sequence: list[str]
    priority: int


@dataclass
class VerificationResult:
    passed: bool
    checks_performed: list[str]
    failed_checks: list[str]
    evidence: dict[str, Any]


@dataclass
class ActionResult:
    action_id: str
    status: Literal["SUCCESS", "FAILURE", "SKIPPED", "ALREADY_COMPLETE", "AWAITING_APPROVAL", "ESCALATED"]
    message: str
    execution_timestamp: datetime
    duration_seconds: float
    verification_result: VerificationResult | None
    approval_command: str | None = None


@dataclass
class EscalationRecord:
    action_id: str
    reason: str
    severity: Severity
    approval_command: str | None
    timestamp: datetime


@dataclass
class HealContext:
    config: HealerConfig
    current_issues: list[NormalizedIssue]
    root_cause_clusters: list[RootCauseCluster]
    completed_actions: set[str]
    action_attempt_counts: dict[str, int]
    state_files: dict[str, Path]
    is_dry_run: bool
    is_plan_only: bool
    market_state: str
    trading_date: str
    run_id: str = ""
    api_call_count_this_cycle: int = 0


@dataclass
class PolicyDecision:
    allowed: bool
    mode: HealingMode
    reason: str
    approval_command: str | None = None


@dataclass
class HealCycleReport:
    run_id: str
    timestamp: datetime
    mode: HealingMode
    market_state: str
    trading_date: str
    paper_safety_confirmed: bool
    live_order_enabled: bool
    allow_live_trading: bool
    issues_detected: list[NormalizedIssue]
    severity_summary: dict[str, int]
    root_cause_clusters: list[RootCauseCluster]
    actions_planned: list[str]
    actions_executed: list[ActionResult]
    actions_skipped: list[dict[str, str]]
    verifications: list[VerificationResult]
    escalations: list[EscalationRecord]
    false_positive_filter_count: int
    next_safe_command: str | None
    limitations: list[str]
    report_json_path: str | None = None
    report_markdown_path: str | None = None
