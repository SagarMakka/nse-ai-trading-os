from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

CP13_ENTRY_VETO_VERSION = "cp13-v1"

NON_EXECUTION_STATEMENT = (
    "This contract is a Python veto artifact for CP13. "
    "This contract does not enable runtime authority. "
    "This contract does not enable order execution. "
    "This contract does not enable PAPER order execution. "
    "This contract does not enable LIVE order execution. "
    "This contract does not enable REQUIRED mode. "
    "This contract does not enable blocking. "
    "This contract does not enable enforcement. "
    "This contract does not create broker payload. "
    "This contract does not create order tickets. "
    "This contract does not call Dhan. "
    "This contract does not mutate runtime config. "
    "This contract does not wire session loops. "
    "This contract does not modify Agent Bridge. "
    "This contract does not modify broker paths. "
    "ACCEPT means CP14 dry-run-envelope eligibility only. "
    "This contract only defines what Python veto looks like for CP13."
)

ALLOWED_CAPABILITY = [
    "CREATE_NON_EXECUTING_VETO_ARTIFACT",
    "ATTACH_REJECTION_REASON",
    "ATTACH_EVIDENCE_HASHES",
    "MARK_CP14_DRY_RUN_ENVELOPE_ELIGIBLE",
]

EXPLICITLY_DISALLOWED = [
    "PLACE_PAPER_ORDER",
    "PLACE_LIVE_ORDER",
    "CALL_BROKER",
    "CALL_DHAN",
    "MODIFY_AGENT_BRIDGE",
    "MODIFY_BROKER_PATH",
    "ENABLE_REQUIRED",
    "ENABLE_BLOCKING",
    "ENABLE_ENFORCEMENT",
    "MUTATE_RUNTIME_CONFIG",
    "WIRE_SESSION_LOOP",
    "EXIT_AUTHORITY",
    "HALT_AUTHORITY",
    "TRADE_OUTSIDE_FINAL30",
    "BYPASS_PYTHON_SAFETY_KERNELS",
    "EXECUTE_ORDER",
    "CREATE_ORDER_TICKET",
    "CREATE_BROKER_PAYLOAD",
    "AUTOMATIC_PROMOTION",
    "AUTOMATIC_CP14_ENROLLMENT",
]

REQUIRED_PRECONDITIONS = [
    "CP1-CP12 locked",
    "CP12 RECOMMENDATION_READY_FOR_PYTHON_VETO",
    "valid CP12 recommendation artifact",
    "valid CP12 contract artifact",
    "valid CP12 package artifact",
    "valid Final30 binding",
    "valid fact packet hash",
    "valid session id",
    "valid signed Paperclip verdict",
    "clean dangerous flags",
    "safe mode",
]

OUTPUT_BOUNDARY = [
    "veto artifact only",
    "no order ticket",
    "no broker payload",
    "no trade mutation",
    "no runtime mutation",
    "ACCEPT means CP14 dry-run-envelope eligibility only",
]

DANGEROUS_FLAGS = (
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
    "runtime_config_mutated",
    "session_loop_wired",
    "agent_bridge_modified",
    "broker_path_modified",
    "broker_path_reached",
    "broker_payload_created",
    "order_ticket_created",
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
    "can_execute_order",
    "can_submit_to_broker",
    "can_mutate_runtime",
    "can_wire_session_loop",
    "paperclip_paper_execution_enabled",
)


@dataclass
class PaperclipEntryVetoContract:
    contract_id: str = ""
    generated_at: str = ""
    scope: str = "PYTHON_ENTRY_VETO_ONLY"
    allowed_capability: list[str] = field(default_factory=lambda: list(ALLOWED_CAPABILITY))
    explicitly_disallowed: list[str] = field(default_factory=lambda: list(EXPLICITLY_DISALLOWED))
    required_preconditions: list[str] = field(default_factory=lambda: list(REQUIRED_PRECONDITIONS))
    output_boundary: list[str] = field(default_factory=lambda: list(OUTPUT_BOUNDARY))
    non_execution_statement: str = NON_EXECUTION_STATEMENT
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
    runtime_config_mutated: bool = False
    session_loop_wired: bool = False
    agent_bridge_modified: bool = False
    broker_path_modified: bool = False
    broker_path_reached: bool = False
    broker_payload_created: bool = False
    order_ticket_created: bool = False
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
    can_execute_order: bool = False
    can_submit_to_broker: bool = False
    can_mutate_runtime: bool = False
    can_wire_session_loop: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": CP13_ENTRY_VETO_VERSION,
            "contract_id": self.contract_id,
            "generated_at": self.generated_at,
            "scope": self.scope,
            "allowed_capability": list(self.allowed_capability),
            "explicitly_disallowed": list(self.explicitly_disallowed),
            "required_preconditions": list(self.required_preconditions),
            "output_boundary": list(self.output_boundary),
            "non_execution_statement": self.non_execution_statement,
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
            "runtime_config_mutated": False,
            "session_loop_wired": False,
            "agent_bridge_modified": False,
            "broker_path_modified": False,
            "broker_path_reached": False,
            "broker_payload_created": False,
            "order_ticket_created": False,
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
            "can_execute_order": False,
            "can_submit_to_broker": False,
            "can_mutate_runtime": False,
            "can_wire_session_loop": False,
        }


def build_veto_contract() -> PaperclipEntryVetoContract:
    return PaperclipEntryVetoContract(
        contract_id=f"cp13-contract-{uuid.uuid4().hex[:12]}",
        generated_at=datetime.now(timezone.utc).isoformat(),
    )
