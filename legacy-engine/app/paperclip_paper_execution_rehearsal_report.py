from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from app.paperclip_paper_execution_rehearsal_policy import (
    CP17_PAPER_EXECUTION_REHEARSAL_VERSION,
    PaperExecutionRehearsalMode,
    PaperclipPaperExecutionRehearsalPolicy,
)
from app.paperclip_paper_execution_rehearsal_contract import (
    PaperclipPaperExecutionRehearsalContract,
    hash_dict,
)
from app.paperclip_paper_execution_rehearsal_harness import (
    PaperclipPaperExecutionRehearsalHarness,
    HarnessResult,
    _contract_safety_issues,
    _harness_safety_issues,
)


class RehearsalReportStatus:
    NO_REPORT_DISABLED = "NO_REPORT_DISABLED"
    REPORT_BLOCKED = "REPORT_BLOCKED"
    REPORT_READY_FOR_CP18_DISABLED_DESIGN_ONLY = (
        "REPORT_READY_FOR_CP18_DISABLED_DESIGN_ONLY"
    )


@dataclass
class PaperclipPaperExecutionRehearsalReport:
    report_id: str = ""
    generated_at: str = ""
    status: str = RehearsalReportStatus.NO_REPORT_DISABLED
    contract_id: str = ""
    contract_hash: str = ""
    harness_id: str = ""
    harness_hash: str = ""
    symbol: str = ""
    side: str = "NONE"
    market: str = "NSE_EQUITY"
    timeframe: str = "5m"
    product_scope: str = "INTRADAY_PAPER_ONLY"

    advisory_only: bool = True
    non_executing: bool = True
    non_submittable: bool = True
    audit_only: bool = True
    fixture_only: bool = True
    next_checkpoint: str = "CP18_FUTURE_DISABLED_DESIGN_ONLY"
    next_step: str = ""
    dangerous_flags: list[str] = field(default_factory=list)
    contract_blockers: list[str] = field(default_factory=list)
    harness_blockers: list[str] = field(default_factory=list)
    rehearsal_summary: dict[str, Any] = field(default_factory=dict)

    can_execute_order: bool = False
    can_submit_order: bool = False
    can_call_paper_broker: bool = False
    can_call_broker: bool = False
    can_call_dhan: bool = False
    can_call_provider: bool = False
    broker_payload_created: bool = False
    order_ticket_created: bool = False
    executable_quantity_created: bool = False
    executable_price_created: bool = False
    order_type_created: bool = False
    runtime_authority: bool = False
    agent_bridge_modified: bool = False
    session_loop_wired: bool = False
    exit_authority: bool = False
    halt_authority: bool = False

    def __post_init__(self):
        self._force_safety_flags()

    def _force_safety_flags(self):
        self.advisory_only = True
        self.non_executing = True
        self.non_submittable = True
        self.audit_only = True
        self.fixture_only = True
        self.can_execute_order = False
        self.can_submit_order = False
        self.can_call_paper_broker = False
        self.can_call_broker = False
        self.can_call_dhan = False
        self.can_call_provider = False
        self.broker_payload_created = False
        self.order_ticket_created = False
        self.executable_quantity_created = False
        self.executable_price_created = False
        self.order_type_created = False
        self.runtime_authority = False
        self.agent_bridge_modified = False
        self.session_loop_wired = False
        self.exit_authority = False
        self.halt_authority = False

    def to_dict(self) -> dict[str, Any]:
        self._force_safety_flags()
        return {
            "version": CP17_PAPER_EXECUTION_REHEARSAL_VERSION,
            "report_id": self.report_id,
            "generated_at": self.generated_at,
            "status": self.status,
            "contract_id": self.contract_id,
            "contract_hash": self.contract_hash,
            "harness_id": self.harness_id,
            "harness_hash": self.harness_hash,
            "symbol": self.symbol,
            "side": self.side,
            "market": self.market,
            "timeframe": self.timeframe,
            "product_scope": self.product_scope,
            "advisory_only": True,
            "non_executing": True,
            "non_submittable": True,
            "audit_only": True,
            "fixture_only": True,
            "next_checkpoint": "CP18_FUTURE_DISABLED_DESIGN_ONLY",
            "next_step": self.next_step,
            "dangerous_flags": list(self.dangerous_flags),
            "contract_blockers": list(self.contract_blockers),
            "harness_blockers": list(self.harness_blockers),
            "rehearsal_summary": dict(self.rehearsal_summary),
            "can_execute_order": False,
            "can_submit_order": False,
            "can_call_paper_broker": False,
            "can_call_broker": False,
            "can_call_dhan": False,
            "can_call_provider": False,
            "broker_payload_created": False,
            "order_ticket_created": False,
            "executable_quantity_created": False,
            "executable_price_created": False,
            "order_type_created": False,
            "runtime_authority": False,
            "agent_bridge_modified": False,
            "session_loop_wired": False,
            "exit_authority": False,
            "halt_authority": False,
        }


def build_rehearsal_report(
    policy: PaperclipPaperExecutionRehearsalPolicy,
    contract: PaperclipPaperExecutionRehearsalContract | None = None,
    harness: PaperclipPaperExecutionRehearsalHarness | None = None,
) -> PaperclipPaperExecutionRehearsalReport:
    report = PaperclipPaperExecutionRehearsalReport(
        report_id=f"cp17-report-{uuid.uuid4().hex[:12]}",
        generated_at=datetime.now(timezone.utc).isoformat(),
    )

    if policy.is_disabled():
        report.status = RehearsalReportStatus.NO_REPORT_DISABLED
        report.next_step = ""
        return report

    if not policy.is_fixture_rehearsal():
        report.status = RehearsalReportStatus.REPORT_BLOCKED
        report.dangerous_flags = ["policy_not_fixture_only_rehearsal"]
        return report

    if contract is None or harness is None:
        report.status = RehearsalReportStatus.REPORT_BLOCKED
        report.next_step = ""
        report.dangerous_flags = ["missing_contract_or_harness"]
        report.contract_blockers = ["missing_inputs"]
        return report

    if contract.status != "REHEARSAL_READY_FOR_CP18_DISABLED_DESIGN_ONLY":
        report.status = RehearsalReportStatus.REPORT_BLOCKED
        report.next_step = ""
        report.dangerous_flags = [f"contract_not_ready:{contract.status}"]
        report.contract_blockers = list(contract.blocker_codes)
        return report

    if harness.result != HarnessResult.REHEARSAL_COMPLETE_WITHOUT_EXECUTION:
        report.status = RehearsalReportStatus.REPORT_BLOCKED
        report.next_step = ""
        report.dangerous_flags = [f"harness_failed:{harness.result}"]
        report.harness_blockers = list(harness.dangerous_flags)
        return report

    contract_issues = _contract_safety_issues(contract)
    harness_issues = _harness_safety_issues(harness)
    expected_contract_hash = hash_dict(contract.to_dict())
    if harness.input_contract_id != contract.contract_id:
        harness_issues.append("harness_contract_id_mismatch")
    if harness.input_contract_hash != expected_contract_hash:
        harness_issues.append("harness_contract_hash_mismatch")
    if contract_issues or harness_issues:
        report.status = RehearsalReportStatus.REPORT_BLOCKED
        report.dangerous_flags = contract_issues + harness_issues
        report.contract_blockers = contract_issues
        report.harness_blockers = harness_issues
        return report

    report.contract_id = contract.contract_id
    report.contract_hash = hash_dict(contract.to_dict())
    report.harness_id = harness.harness_id
    report.harness_hash = hash_dict(harness.to_dict())
    report.symbol = contract.symbol
    report.side = contract.side
    report.market = contract.market
    report.timeframe = contract.timeframe
    report.product_scope = contract.product_scope

    report.rehearsal_summary = {
        "checkpoint": "CP17",
        "mode": "FIXTURE_ONLY_REHEARSAL",
        "enabled": False,
        "fixture_only": True,
        "non_executing": True,
        "non_submittable": True,
        "audit_only": True,
        "can_execute_order": False,
        "can_submit_order": False,
        "can_call_paper_broker": False,
        "can_call_broker": False,
        "can_call_dhan": False,
        "can_call_provider": False,
        "broker_payload_created": False,
        "order_ticket_created": False,
        "executable_quantity_created": False,
        "executable_price_created": False,
        "order_type_created": False,
        "runtime_authority": False,
        "agent_bridge_modified": False,
        "session_loop_wired": False,
        "exit_authority": False,
        "halt_authority": False,
        "next_checkpoint": "CP18_FUTURE_DISABLED_DESIGN_ONLY",
        "chain_validated": list(contract.validation_summary.keys()) if contract.validation_summary else [],
    }

    report.status = RehearsalReportStatus.REPORT_READY_FOR_CP18_DISABLED_DESIGN_ONLY
    report.next_step = "CP18_DISABLED_DESIGN_ONLY"

    return report
