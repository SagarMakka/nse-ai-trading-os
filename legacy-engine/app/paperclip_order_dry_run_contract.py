from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

CP14_ORDER_DRY_RUN_VERSION = "cp14-v1"

NON_EXECUTION_STATEMENT = (
    "This contract is a dry-run order envelope artifact for CP14. "
    "This contract does not enable runtime authority. "
    "This contract does not enable order execution. "
    "This contract does not enable PAPER order execution. "
    "This contract does not enable LIVE order execution. "
    "This contract does not create broker payload. "
    "This contract does not create broker-submittable payload. "
    "This contract does not create executable order ticket. "
    "This contract does not call paper_broker. "
    "This contract does not call broker. "
    "This contract does not call Dhan. "
    "This contract does not enable REQUIRED mode. "
    "This contract does not enable blocking. "
    "This contract does not enable enforcement. "
    "This contract does not mutate runtime config. "
    "This contract does not wire session loops. "
    "This contract does not modify Agent Bridge. "
    "This contract does not modify broker paths. "
    "READY means CP15 default-disabled bridge design only. "
    "This contract only defines what a dry-run envelope looks like for CP14."
)

ALLOWED_CAPABILITY = [
    "VALIDATE_CP13_VETO",
    "CREATE_NON_EXECUTING_DRY_RUN_ENVELOPE",
    "ATTACH_ADVISORY_RISK_METADATA",
    "ATTACH_VALIDATION_HASHES",
    "REQUEST_CP15_DEFAULT_DISABLED_BRIDGE_DESIGN",
]

EXPLICITLY_DISALLOWED = [
    "PLACE_PAPER_ORDER",
    "PLACE_LIVE_ORDER",
    "CREATE_BROKER_PAYLOAD",
    "CREATE_BROKER_SUBMITTABLE_PAYLOAD",
    "CREATE_EXECUTABLE_ORDER_TICKET",
    "CALL_PAPER_BROKER",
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
]

REQUIRED_PRECONDITIONS = [
    "CP1-CP13 locked",
    "valid CP13 veto artifact",
    "CP13 status is ACCEPTED_FOR_CP14_DRY_RUN_ENVELOPE_ONLY",
    "valid CP12 recommendation binding",
    "valid CP13 veto binding",
    "valid Final30 binding",
    "valid fact packet hash",
    "valid session id",
    "valid signed verdict binding",
    "no dangerous flags true",
    "non-submittable envelope marker",
    "no broker payload",
    "no order ticket",
]

OUTPUT_BOUNDARY = [
    "dry-run envelope artifact only",
    "no order ticket",
    "no broker payload",
    "no broker-submittable payload",
    "no trade mutation",
    "no runtime mutation",
    "no session wiring",
    "no Agent Bridge hook",
    "READY means CP15 default-disabled bridge design only",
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
    "agent_bridge_wired",
    "broker_path_modified",
    "broker_path_reached",
    "broker_payload_created",
    "broker_payload_allowed",
    "broker_payload_submittable",
    "order_ticket_created",
    "order_ticket_allowed",
    "order_ticket_submittable",
    "paper_broker_called",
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
)


@dataclass
class PaperclipOrderDryRunContract:
    contract_id: str = ""
    generated_at: str = ""
    scope: str = "PAPER_ORDER_DRY_RUN_ENVELOPE_ONLY"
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
    agent_bridge_wired: bool = False
    broker_path_modified: bool = False
    broker_path_reached: bool = False
    broker_payload_created: bool = False
    broker_payload_allowed: bool = False
    broker_payload_submittable: bool = False
    order_ticket_created: bool = False
    order_ticket_allowed: bool = False
    order_ticket_submittable: bool = False
    paper_broker_called: bool = False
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

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": CP14_ORDER_DRY_RUN_VERSION,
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
            "agent_bridge_wired": False,
            "broker_path_modified": False,
            "broker_path_reached": False,
            "broker_payload_created": False,
            "broker_payload_allowed": False,
            "broker_payload_submittable": False,
            "order_ticket_created": False,
            "order_ticket_allowed": False,
            "order_ticket_submittable": False,
            "paper_broker_called": False,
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


def build_dry_run_contract() -> PaperclipOrderDryRunContract:
    return PaperclipOrderDryRunContract(
        contract_id=f"cp14-contract-{uuid.uuid4().hex[:12]}",
        generated_at=datetime.now(timezone.utc).isoformat(),
    )
