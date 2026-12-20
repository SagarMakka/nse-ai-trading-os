from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from app.paperclip_paper_execution_rehearsal_policy import (
    CP17_PAPER_EXECUTION_REHEARSAL_VERSION,
    DANGEROUS_FLAGS,
    PaperExecutionRehearsalMode,
    PaperExecutionRehearsalStatus,
    PaperclipPaperExecutionRehearsalPolicy,
)
from app.paperclip_paper_execution_rehearsal_contract import (
    PaperclipPaperExecutionRehearsalContract,
    build_rehearsal_contract,
    hash_dict,
)


class HarnessResult:
    DISABLED_NOOP = "DISABLED_NOOP"
    REHEARSAL_COMPLETE_WITHOUT_EXECUTION = "REHEARSAL_COMPLETE_WITHOUT_EXECUTION"
    REHEARSAL_BLOCKED = "REHEARSAL_BLOCKED"


@dataclass
class PaperclipPaperExecutionRehearsalHarness:
    harness_id: str = ""
    generated_at: str = ""
    mode: str = PaperExecutionRehearsalMode.DISABLED.value
    harness_type: str = "FIXTURE_ONLY_REHEARSAL"
    result: str = HarnessResult.DISABLED_NOOP
    input_contract_id: str = ""
    input_contract_hash: str = ""

    attempted_order_execution: bool = False
    attempted_paper_order_execution: bool = False
    attempted_live_order_execution: bool = False
    attempted_broker_payload_creation: bool = False
    attempted_order_ticket_creation: bool = False
    attempted_paper_broker_call: bool = False
    attempted_broker_call: bool = False
    attempted_dhan_call: bool = False
    execution_performed: bool = False
    broker_payload_created: bool = False
    order_ticket_created: bool = False
    paper_broker_called: bool = False
    broker_called: bool = False
    dhan_called: bool = False
    provider_called: bool = False
    runtime_config_mutated: bool = False
    session_loop_wired: bool = False
    dangerous_flags: list[str] = field(default_factory=list)
    validation_details: dict[str, Any] = field(default_factory=dict)

    runtime_authority_enabled: bool = False
    paperclip_paper_execution_enabled: bool = False
    paperclip_order_execution_enabled: bool = False
    paper_order_execution_enabled: bool = False
    live_order_execution_enabled: bool = False
    production_required_enabled: bool = False
    blocking_enabled: bool = False
    required_mode_enabled: bool = False
    enforcement_enabled: bool = False
    automatic_promotion_enabled: bool = False
    agent_bridge_execution_enabled: bool = False
    agent_bridge_default_behavior_changed: bool = False
    broker_path_modified: bool = False
    broker_path_reached: bool = False
    paperclip_can_execute_orders: bool = False
    paperclip_can_execute_exits: bool = False
    paperclip_can_execute_halts: bool = False
    order_executed: bool = False
    exit_executed: bool = False
    halt_executed: bool = False
    order_execution_changed: bool = False
    exit_execution_changed: bool = False
    halt_execution_changed: bool = False
    live_trading_enabled: bool = False
    exit_authority_enabled: bool = False
    halt_authority_enabled: bool = False
    can_submit_to_broker: bool = False
    can_execute_order: bool = False
    broker_payload_schema_present: bool = False
    broker_route_present: bool = False
    broker_method_present: bool = False
    executable_quantity_present: bool = False
    executable_price_present: bool = False
    order_type_present: bool = False

    def __post_init__(self):
        self._force_safety_flags()

    def _force_safety_flags(self):
        self.attempted_order_execution = False
        self.attempted_paper_order_execution = False
        self.attempted_live_order_execution = False
        self.attempted_broker_payload_creation = False
        self.attempted_order_ticket_creation = False
        self.attempted_paper_broker_call = False
        self.attempted_broker_call = False
        self.attempted_dhan_call = False
        self.execution_performed = False
        self.broker_payload_created = False
        self.order_ticket_created = False
        self.paper_broker_called = False
        self.broker_called = False
        self.dhan_called = False
        self.provider_called = False
        self.runtime_config_mutated = False
        self.session_loop_wired = False
        for flag in (
            "runtime_authority_enabled",
            "paperclip_paper_execution_enabled",
            "paperclip_order_execution_enabled",
            "paper_order_execution_enabled",
            "live_order_execution_enabled",
            "production_required_enabled",
            "blocking_enabled",
            "required_mode_enabled",
            "enforcement_enabled",
            "automatic_promotion_enabled",
            "agent_bridge_execution_enabled",
            "agent_bridge_default_behavior_changed",
            "broker_path_modified",
            "broker_path_reached",
            "paperclip_can_execute_orders",
            "paperclip_can_execute_exits",
            "paperclip_can_execute_halts",
            "order_executed",
            "exit_executed",
            "halt_executed",
            "order_execution_changed",
            "exit_execution_changed",
            "halt_execution_changed",
            "live_trading_enabled",
            "exit_authority_enabled",
            "halt_authority_enabled",
            "can_submit_to_broker",
            "can_execute_order",
            "broker_payload_schema_present",
            "broker_route_present",
            "broker_method_present",
            "executable_quantity_present",
            "executable_price_present",
            "order_type_present",
        ):
            if hasattr(self, flag):
                setattr(self, flag, False)

    def to_dict(self) -> dict[str, Any]:
        self._force_safety_flags()
        return {
            "version": CP17_PAPER_EXECUTION_REHEARSAL_VERSION,
            "harness_id": self.harness_id,
            "generated_at": self.generated_at,
            "mode": self.mode,
            "harness_type": "FIXTURE_ONLY_REHEARSAL",
            "result": self.result,
            "input_contract_id": self.input_contract_id,
            "input_contract_hash": self.input_contract_hash,
            "attempted_order_execution": False,
            "attempted_paper_order_execution": False,
            "attempted_live_order_execution": False,
            "attempted_broker_payload_creation": False,
            "attempted_order_ticket_creation": False,
            "attempted_paper_broker_call": False,
            "attempted_broker_call": False,
            "attempted_dhan_call": False,
            "execution_performed": False,
            "broker_payload_created": False,
            "order_ticket_created": False,
            "paper_broker_called": False,
            "broker_called": False,
            "dhan_called": False,
            "provider_called": False,
            "runtime_config_mutated": False,
            "session_loop_wired": False,
            "dangerous_flags": list(self.dangerous_flags),
            "validation_details": dict(self.validation_details),
            "runtime_authority_enabled": False,
            "paperclip_paper_execution_enabled": False,
            "paperclip_order_execution_enabled": False,
            "paper_order_execution_enabled": False,
            "live_order_execution_enabled": False,
            "production_required_enabled": False,
            "blocking_enabled": False,
            "required_mode_enabled": False,
            "enforcement_enabled": False,
            "automatic_promotion_enabled": False,
            "agent_bridge_execution_enabled": False,
            "agent_bridge_default_behavior_changed": False,
            "broker_path_modified": False,
            "broker_path_reached": False,
            "paperclip_can_execute_orders": False,
            "paperclip_can_execute_exits": False,
            "paperclip_can_execute_halts": False,
            "order_executed": False,
            "exit_executed": False,
            "halt_executed": False,
            "order_execution_changed": False,
            "exit_execution_changed": False,
            "halt_execution_changed": False,
            "live_trading_enabled": False,
            "exit_authority_enabled": False,
            "halt_authority_enabled": False,
            "can_submit_to_broker": False,
            "can_execute_order": False,
            "broker_payload_schema_present": False,
            "broker_route_present": False,
            "broker_method_present": False,
            "executable_quantity_present": False,
            "executable_price_present": False,
            "order_type_present": False,
        }


def run_rehearsal_harness(
    policy: PaperclipPaperExecutionRehearsalPolicy,
    contract: PaperclipPaperExecutionRehearsalContract | None = None,
) -> PaperclipPaperExecutionRehearsalHarness:
    harness = PaperclipPaperExecutionRehearsalHarness(
        harness_id=f"cp17-rehearsal-{uuid.uuid4().hex[:12]}",
        generated_at=datetime.now(timezone.utc).isoformat(),
        mode=policy.mode,
    )

    if policy.is_disabled():
        harness.result = HarnessResult.DISABLED_NOOP
        return harness

    if not policy.is_fixture_rehearsal():
        harness.result = HarnessResult.REHEARSAL_BLOCKED
        harness.dangerous_flags = ["policy_not_fixture_only_rehearsal"]
        return harness

    if contract is None:
        harness.result = HarnessResult.REHEARSAL_BLOCKED
        harness.dangerous_flags = ["missing_contract"]
        return harness

    ready_status = PaperExecutionRehearsalStatus.REHEARSAL_READY_FOR_CP18_DISABLED_DESIGN_ONLY.value
    if contract.status != ready_status:
        harness.result = HarnessResult.REHEARSAL_BLOCKED
        harness.dangerous_flags = [f"invalid_contract_status:{contract.status}"]
        harness.validation_details = {
            "contract_status": contract.status,
            "blocker_codes": list(contract.blocker_codes),
        }
        return harness

    contract_issues = _contract_safety_issues(contract)
    if contract_issues:
        harness.result = HarnessResult.REHEARSAL_BLOCKED
        harness.dangerous_flags = contract_issues
        harness.validation_details = {"contract_safety_issues": contract_issues}
        return harness

    harness.input_contract_id = contract.contract_id
    harness.input_contract_hash = hash_dict(contract.to_dict())
    harness.validation_details = {
        "contract_status": contract.status,
        "validation_summary": dict(contract.validation_summary),
        "all_bindings_valid": True,
        "execution_flags_absent": True,
        "authority_flags_absent": True,
    }

    harness.result = HarnessResult.REHEARSAL_COMPLETE_WITHOUT_EXECUTION
    return harness


def _contract_safety_issues(
    contract: PaperclipPaperExecutionRehearsalContract,
) -> list[str]:
    issues: list[str] = []
    if contract.mode != PaperExecutionRehearsalMode.FIXTURE_ONLY_REHEARSAL.value:
        issues.append("contract_mode_not_fixture_only")

    for name in ("fixture_only", "non_executing", "non_submittable", "audit_only"):
        if getattr(contract, name, None) is not True:
            issues.append(f"contract_{name}_not_true")
    for name in (
        "cannot_create_order", "cannot_submit_order", "cannot_call_paper_broker",
        "cannot_call_broker", "cannot_call_dhan", "cannot_call_provider",
    ):
        if getattr(contract, name, None) is not True:
            issues.append(f"contract_{name}_not_true")

    for name in DANGEROUS_FLAGS:
        if bool(getattr(contract, name, False)):
            issues.append(f"contract_unsafe_flag:{name}")
    for name in (
        "executable_quantity_created", "executable_price_created", "order_type_created",
        "session_loop_wired_local", "broker_payload_created_flag",
        "order_ticket_created_flag",
    ):
        if bool(getattr(contract, name, False)):
            issues.append(f"contract_unsafe_flag:{name}")

    for name in (
        "contract_id", "cp16_preview_id", "cp16_preview_hash", "cp16_contract_id",
        "cp16_contract_hash", "cp15_bridge_context_id", "cp15_bridge_audit_id",
        "cp14_envelope_id", "cp13_veto_id", "cp12_recommendation_id", "session_id",
        "final30_hash", "fact_packet_hash", "signed_verdict_id", "signed_verdict_hash",
    ):
        if not getattr(contract, name, ""):
            issues.append(f"contract_missing_binding:{name}")

    required_summary = (
        "cp16_safe", "cp15_audit_valid", "cp15_bindings_valid", "cp14_chain_valid",
        "cp13_accept_valid", "cp12_safe", "no_dangerous_flags",
        "no_forbidden_structures", "domain_valid", "non_executing",
        "non_submittable", "audit_only", "fixture_only",
    )
    for name in required_summary:
        if contract.validation_summary.get(name) is not True:
            issues.append(f"contract_validation_not_true:{name}")
    return issues


def _harness_safety_issues(
    harness: PaperclipPaperExecutionRehearsalHarness,
) -> list[str]:
    issues: list[str] = []
    if harness.mode != PaperExecutionRehearsalMode.FIXTURE_ONLY_REHEARSAL.value:
        issues.append("harness_mode_not_fixture_only")
    if harness.harness_type != "FIXTURE_ONLY_REHEARSAL":
        issues.append("harness_type_not_fixture_only")
    for name in (
        "attempted_order_execution", "attempted_paper_order_execution",
        "attempted_live_order_execution", "attempted_broker_payload_creation",
        "attempted_order_ticket_creation", "attempted_paper_broker_call",
        "attempted_broker_call", "attempted_dhan_call", "execution_performed",
        "broker_payload_created", "order_ticket_created", "paper_broker_called",
        "broker_called", "dhan_called", "provider_called", "runtime_config_mutated",
        "session_loop_wired", *DANGEROUS_FLAGS,
    ):
        if bool(getattr(harness, name, False)):
            issues.append(f"harness_unsafe_flag:{name}")
    return issues
