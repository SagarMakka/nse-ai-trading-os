from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any

CP15_AGENT_BRIDGE_DRY_RUN_HOOK_VERSION = "cp15-v1"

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
    "agent_bridge_execution_enabled",
    "agent_bridge_default_behavior_changed",
    "broker_path_modified",
    "broker_path_reached",
    "broker_payload_created",
    "broker_payload_allowed",
    "broker_payload_submittable",
    "order_ticket_created",
    "order_ticket_allowed",
    "order_ticket_submittable",
    "paper_broker_called",
    "broker_called",
    "dhan_called",
    "provider_called",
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

ALLOWED_CAPABILITY_FLAG = "agent_bridge_dry_run_hook_enabled"


class OrderDryRunBridgeMode(Enum):
    DISABLED = "DISABLED"
    AUDIT_ONLY = "AUDIT_ONLY"


class OrderDryRunBridgeStatus(Enum):
    DISABLED_NOOP = "DISABLED_NOOP"
    AUDIT_SKIPPED_INSUFFICIENT_PRECONDITIONS = "AUDIT_SKIPPED_INSUFFICIENT_PRECONDITIONS"
    AUDIT_SKIPPED_INVALID_ENVELOPE = "AUDIT_SKIPPED_INVALID_ENVELOPE"
    AUDIT_SKIPPED_CP14_NOT_READY = "AUDIT_SKIPPED_CP14_NOT_READY"
    AUDIT_SKIPPED_SAFETY = "AUDIT_SKIPPED_SAFETY"
    AUDIT_ATTACHED_DRY_RUN_CONTEXT_ONLY = "AUDIT_ATTACHED_DRY_RUN_CONTEXT_ONLY"


class DryRunBridgeNextStep(Enum):
    KEEP_OBSERVING = "KEEP_OBSERVING"
    FIX_CP14_EVIDENCE = "FIX_CP14_EVIDENCE"
    REQUEST_CP16_TEST_ONLY_PAPER_EXECUTION_ADAPTER_DESIGN = "REQUEST_CP16_TEST_ONLY_PAPER_EXECUTION_ADAPTER_DESIGN"


@dataclass
class PaperclipOrderDryRunBridgePolicy:
    enabled: bool = False
    mode: str = OrderDryRunBridgeMode.DISABLED.value
    source: str = "fixture"
    dry_run: bool = True
    write_artifacts: bool = True

    require_cp14_envelope: bool = True
    require_cp14_ready_status: bool = True
    require_cp13_veto_binding: bool = True
    require_cp12_recommendation_binding: bool = True
    require_final30_binding: bool = True
    require_fact_packet_binding: bool = True
    require_session_binding: bool = True
    require_signed_verdict_binding: bool = True
    require_no_execution_flags: bool = True
    require_no_broker_payload: bool = True
    require_no_order_ticket: bool = True
    require_non_submittable_marker: bool = True

    audit_only: bool = True
    allowed_to_continue_always: bool = True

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
    agent_bridge_execution_enabled: bool = False
    agent_bridge_default_behavior_changed: bool = False
    broker_path_modified: bool = False
    broker_path_reached: bool = False
    broker_payload_created: bool = False
    broker_payload_allowed: bool = False
    broker_payload_submittable: bool = False
    order_ticket_created: bool = False
    order_ticket_allowed: bool = False
    order_ticket_submittable: bool = False
    paper_broker_called: bool = False
    broker_called: bool = False
    dhan_called: bool = False
    provider_called: bool = False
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

    agent_bridge_dry_run_hook_enabled: bool = False

    def __post_init__(self):
        if self.mode not in (m.value for m in OrderDryRunBridgeMode):
            self.mode = OrderDryRunBridgeMode.DISABLED.value
            self.enabled = False
        if self.mode == OrderDryRunBridgeMode.AUDIT_ONLY.value and self.enabled:
            self.agent_bridge_dry_run_hook_enabled = True
            self.audit_only = True
            self.allowed_to_continue_always = True
        else:
            self.agent_bridge_dry_run_hook_enabled = False

    def validate(self) -> list[str]:
        blockers: list[str] = []
        if self.mode == OrderDryRunBridgeMode.DISABLED.value:
            self.enabled = False
        if self.enabled and self.mode not in (OrderDryRunBridgeMode.AUDIT_ONLY.value,):
            blockers.append(f"invalid_mode:{self.mode}")
        for flag in DANGEROUS_FLAGS:
            if getattr(self, flag, False):
                blockers.append(f"unsafe_flag:{flag}")
        return blockers

    @classmethod
    def default_disabled(cls) -> PaperclipOrderDryRunBridgePolicy:
        return cls()

    def is_disabled(self) -> bool:
        return self.mode == OrderDryRunBridgeMode.DISABLED.value or not self.enabled

    def is_audit_only(self) -> bool:
        return self.enabled and self.mode == OrderDryRunBridgeMode.AUDIT_ONLY.value

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": CP15_AGENT_BRIDGE_DRY_RUN_HOOK_VERSION,
            "enabled": self.enabled,
            "mode": self.mode,
            "source": self.source,
            "dry_run": self.dry_run,
            "write_artifacts": self.write_artifacts,
            "audit_only": True,
            "allowed_to_continue_always": True,
            "agent_bridge_dry_run_hook_enabled": self.is_audit_only(),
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
            "agent_bridge_execution_enabled": False,
            "agent_bridge_default_behavior_changed": False,
            "broker_path_modified": False,
            "broker_path_reached": False,
            "broker_payload_created": False,
            "broker_payload_allowed": False,
            "broker_payload_submittable": False,
            "order_ticket_created": False,
            "order_ticket_allowed": False,
            "order_ticket_submittable": False,
            "paper_broker_called": False,
            "broker_called": False,
            "dhan_called": False,
            "provider_called": False,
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
