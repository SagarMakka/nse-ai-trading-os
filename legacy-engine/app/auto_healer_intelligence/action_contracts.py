from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable


@dataclass
class ActionContract:
    action_id: str
    description: str
    category: str
    allowed_modes: list[str]
    mutates_state: bool
    requires_approval: bool
    requires_no_open_position: bool
    requires_market_closed: bool
    preconditions: list[str]
    postconditions: list[str]
    rollback_possible: bool
    rollback_plan: str
    safety_invariants: list[str]
    execute: Callable | None = None
    rollback: Callable | None = None
    maximum_attempts: int = 1
    cool_down_seconds: int = 0


SAFE_ACTION_CONTRACTS: dict[str, ActionContract] = {
    "WRITE_DIAGNOSTICS_REPORT": ActionContract(
        action_id="WRITE_DIAGNOSTICS_REPORT",
        description="Write diagnostics report to reports directory",
        category="REPORTING",
        allowed_modes=["SAFE_AUTO_ELIGIBLE"],
        mutates_state=False,
        requires_approval=False,
        requires_no_open_position=False,
        requires_market_closed=False,
        preconditions=["diagnostics completed"],
        postconditions=["report file exists"],
        rollback_possible=True,
        rollback_plan="Delete report file",
        safety_invariants=["no network calls", "no state mutation"],
        maximum_attempts=3,
        cool_down_seconds=0,
    ),
    "WRITE_PLAN_REPORT": ActionContract(
        action_id="WRITE_PLAN_REPORT",
        description="Write advisory action plan to reports directory",
        category="REPORTING",
        allowed_modes=["SAFE_AUTO_ELIGIBLE"],
        mutates_state=False,
        requires_approval=False,
        requires_no_open_position=False,
        requires_market_closed=False,
        preconditions=["plan completed"],
        postconditions=["plan file exists"],
        rollback_possible=True,
        rollback_plan="Delete plan file",
        safety_invariants=["no network calls", "no state mutation"],
        maximum_attempts=3,
        cool_down_seconds=0,
    ),
    "WRITE_INCIDENT_REPORT": ActionContract(
        action_id="WRITE_INCIDENT_REPORT",
        description="Write incident report to reports directory",
        category="REPORTING",
        allowed_modes=["SAFE_AUTO_ELIGIBLE"],
        mutates_state=False,
        requires_approval=False,
        requires_no_open_position=False,
        requires_market_closed=False,
        preconditions=["incident detected"],
        postconditions=["incident file exists"],
        rollback_possible=True,
        rollback_plan="Delete incident file",
        safety_invariants=["no network calls", "no state mutation"],
        maximum_attempts=3,
        cool_down_seconds=0,
    ),
    "WRITE_RECOVERY_JOURNAL": ActionContract(
        action_id="WRITE_RECOVERY_JOURNAL",
        description="Write recovery journal entry",
        category="REPORTING",
        allowed_modes=["SAFE_AUTO_ELIGIBLE"],
        mutates_state=False,
        requires_approval=False,
        requires_no_open_position=False,
        requires_market_closed=False,
        preconditions=["cycle completed"],
        postconditions=["journal entry written"],
        rollback_possible=False,
        rollback_plan="N/A - journal is append-only",
        safety_invariants=["no secrets in output", "no state mutation"],
        maximum_attempts=3,
        cool_down_seconds=0,
    ),
    "MARK_HUMAN_REQUIRED": ActionContract(
        action_id="MARK_HUMAN_REQUIRED",
        description="Mark a condition as requiring human intervention",
        category="REPORTING",
        allowed_modes=["SAFE_AUTO_ELIGIBLE"],
        mutates_state=False,
        requires_approval=False,
        requires_no_open_position=False,
        requires_market_closed=False,
        preconditions=["human_required condition detected"],
        postconditions=["escalation recorded"],
        rollback_possible=False,
        rollback_plan="N/A",
        safety_invariants=["no network calls", "no order actions"],
        maximum_attempts=1,
        cool_down_seconds=0,
    ),
    "CLASSIFY_TOKEN_EXPIRED": ActionContract(
        action_id="CLASSIFY_TOKEN_EXPIRED",
        description="Classify and report expired Dhan token",
        category="DHAN_AUTH",
        allowed_modes=["SAFE_AUTO_ELIGIBLE"],
        mutates_state=False,
        requires_approval=False,
        requires_no_open_position=False,
        requires_market_closed=False,
        preconditions=["token expiry check done"],
        postconditions=["token classified"],
        rollback_possible=False,
        rollback_plan="N/A",
        safety_invariants=["no network calls", "no token value exposed"],
        maximum_attempts=1,
        cool_down_seconds=0,
    ),
}

APPROVAL_REQUIRED_CONTRACTS: dict[str, ActionContract] = {
    "PAPER_AUTO_APPROVAL_ENABLEMENT": ActionContract(
        action_id="PAPER_AUTO_APPROVAL_ENABLEMENT",
        description="Enable paper auto-approval",
        category="PAPER_SAFETY",
        allowed_modes=["APPROVAL_REQUIRED"],
        mutates_state=True,
        requires_approval=True,
        requires_no_open_position=True,
        requires_market_closed=False,
        preconditions=["paper safety flags OK", "kill switch not halted"],
        postconditions=["auto-approval policy updated"],
        rollback_possible=True,
        rollback_plan="Revert to previous auto-approval policy",
        safety_invariants=["must not enable live trading"],
        maximum_attempts=1,
        cool_down_seconds=60,
    ),
    "CANONICAL_SESSION_START": ActionContract(
        action_id="CANONICAL_SESSION_START",
        description="Start canonical paper session",
        category="SESSION",
        allowed_modes=["APPROVAL_REQUIRED"],
        mutates_state=True,
        requires_approval=True,
        requires_no_open_position=False,
        requires_market_closed=False,
        preconditions=["no legacy sessions", "Final30 ready", "provider ready"],
        postconditions=["canonical session active"],
        rollback_possible=True,
        rollback_plan="Stop canonical session with nse-paper-stop",
        safety_invariants=["must not start with live flags unsafe"],
        maximum_attempts=3,
        cool_down_seconds=30,
    ),
    "LEGACY_RUNTIME_CLEANUP": ActionContract(
        action_id="LEGACY_RUNTIME_CLEANUP",
        description="Clean up legacy runtime sessions and processes",
        category="RUNTIME",
        allowed_modes=["APPROVAL_REQUIRED"],
        mutates_state=True,
        requires_approval=True,
        requires_no_open_position=False,
        requires_market_closed=False,
        preconditions=["legacy sessions detected"],
        postconditions=["legacy sessions removed"],
        rollback_possible=False,
        rollback_plan="N/A - cannot restore killed sessions",
        safety_invariants=["must not kill canonical session"],
        maximum_attempts=1,
        cool_down_seconds=30,
    ),
    "FINAL30_REBUILD": ActionContract(
        action_id="FINAL30_REBUILD",
        description="Rebuild Final30 lock",
        category="FINAL30",
        allowed_modes=["APPROVAL_REQUIRED", "PLAN_ONLY"],
        mutates_state=True,
        requires_approval=True,
        requires_no_open_position=False,
        requires_market_closed=True,
        preconditions=["provider ready", "symbol master available"],
        postconditions=["Final30 locked with 30 symbols"],
        rollback_possible=False,
        rollback_plan="N/A - Final30 rebuild is destructive",
        safety_invariants=["must not run with open positions"],
        maximum_attempts=3,
        cool_down_seconds=120,
    ),
    "CACHE_QUARANTINE": ActionContract(
        action_id="CACHE_QUARANTINE",
        description="Quarantine stale or corrupted cache files",
        category="CACHE",
        allowed_modes=["APPROVAL_REQUIRED"],
        mutates_state=True,
        requires_approval=True,
        requires_no_open_position=False,
        requires_market_closed=True,
        preconditions=["cache files identified as stale/corrupt"],
        postconditions=["cache files moved to quarantine"],
        rollback_possible=True,
        rollback_plan="Restore quarantined files from backup",
        safety_invariants=["must not quarantine during trading hours"],
        maximum_attempts=1,
        cool_down_seconds=60,
    ),
    "FORCE_CLOSE_POSITIONS": ActionContract(
        action_id="FORCE_CLOSE_POSITIONS",
        description="Force-close all open paper positions (EOD squareoff)",
        category="POSITION",
        allowed_modes=["APPROVAL_REQUIRED"],
        mutates_state=True,
        requires_approval=True,
        requires_no_open_position=False,
        requires_market_closed=True,
        preconditions=["positions exist", "market closed or EOD"],
        postconditions=["no open positions remaining"],
        rollback_possible=False,
        rollback_plan="N/A - cannot reopen closed positions",
        safety_invariants=["must use paper broker only", "must not call real broker"],
        maximum_attempts=1,
        cool_down_seconds=30,
    ),
}

ALL_CONTRACTS: dict[str, ActionContract] = {}
ALL_CONTRACTS.update(SAFE_ACTION_CONTRACTS)
ALL_CONTRACTS.update(APPROVAL_REQUIRED_CONTRACTS)


def get_contract(action_id: str) -> ActionContract | None:
    return ALL_CONTRACTS.get(action_id)


def contract_is_safe_auto(action_id: str) -> bool:
    contract = get_contract(action_id)
    if not contract:
        return False
    return "SAFE_AUTO_ELIGIBLE" in contract.allowed_modes
