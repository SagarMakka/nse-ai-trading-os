from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from app.paperclip_paper_execution_adapter_policy import (
    CP16_PAPER_EXECUTION_ADAPTER_VERSION,
    DANGEROUS_FLAGS,
    PaperExecutionAdapterMode,
    PaperExecutionAdapterStatus,
    PaperclipPaperExecutionAdapterPolicy,
)
from app.paperclip_paper_execution_adapter_contract import (
    PaperclipPaperExecutionAdapterContract,
    _hash_dict,
)


class NullAdapterResult:
    DISABLED_NOOP = "DISABLED_NOOP"
    REFUSED_EXECUTION_BY_DESIGN = "REFUSED_EXECUTION_BY_DESIGN"
    PREVIEW_CREATED_WITHOUT_EXECUTION = "PREVIEW_CREATED_WITHOUT_EXECUTION"
    BLOCKED_UNSAFE_INPUT = "BLOCKED_UNSAFE_INPUT"


@dataclass
class PaperclipPaperExecutionNullAdapter:
    adapter_id: str = ""
    generated_at: str = ""
    mode: str = PaperExecutionAdapterMode.DISABLED.value
    adapter_type: str = "NULL_ADAPTER"
    result: str = NullAdapterResult.DISABLED_NOOP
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
    runtime_config_mutated_local: bool = False
    session_loop_wired_local: bool = False
    agent_bridge_execution_enabled: bool = False
    agent_bridge_default_behavior_changed: bool = False
    broker_path_modified: bool = False
    broker_path_reached: bool = False
    broker_payload_created_local: bool = False
    broker_payload_allowed: bool = False
    broker_payload_submittable: bool = False
    order_ticket_created_local: bool = False
    order_ticket_allowed: bool = False
    order_ticket_submittable: bool = False
    paper_broker_called_local: bool = False
    broker_called_local: bool = False
    dhan_called_local: bool = False
    provider_called_local: bool = False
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

    def __post_init__(self):
        self._force_safety_flags()

    def _force_safety_flags(self):
        for flag in DANGEROUS_FLAGS:
            if hasattr(self, flag):
                setattr(self, flag, False)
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

    def to_dict(self) -> dict[str, Any]:
        self._force_safety_flags()
        return {
            "version": CP16_PAPER_EXECUTION_ADAPTER_VERSION,
            "adapter_id": self.adapter_id,
            "generated_at": self.generated_at,
            "mode": self.mode,
            "adapter_type": "NULL_ADAPTER",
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
        }


def run_null_adapter(
    policy: PaperclipPaperExecutionAdapterPolicy,
    contract: PaperclipPaperExecutionAdapterContract | None = None,
) -> PaperclipPaperExecutionNullAdapter:
    adapter = PaperclipPaperExecutionNullAdapter(
        adapter_id=f"cp16-null-adapter-{uuid.uuid4().hex[:12]}",
        generated_at=datetime.now(timezone.utc).isoformat(),
        mode=policy.mode,
    )

    if policy.is_disabled():
        adapter.result = NullAdapterResult.DISABLED_NOOP
        return adapter

    if contract is None:
        adapter.result = NullAdapterResult.BLOCKED_UNSAFE_INPUT
        adapter.dangerous_flags = ["missing_contract"]
        return adapter

    if contract.status != (
        PaperExecutionAdapterStatus.NULL_ADAPTER_READY_FOR_CP17_FIXTURE_REHEARSAL_ONLY.value
    ):
        adapter.result = NullAdapterResult.BLOCKED_UNSAFE_INPUT
        adapter.dangerous_flags = [f"invalid_contract_status:{contract.status}"]
        return adapter

    dangerous = _find_dangerous(contract.to_dict())
    forbidden = _find_forbidden_structures(contract.to_dict())
    if dangerous or forbidden:
        adapter.result = NullAdapterResult.BLOCKED_UNSAFE_INPUT
        adapter.dangerous_flags = sorted(dangerous)
        return adapter

    adapter.input_contract_id = contract.contract_id
    adapter.input_contract_hash = _hash_dict(contract.to_dict())

    adapter.result = NullAdapterResult.REFUSED_EXECUTION_BY_DESIGN
    return adapter


def _find_dangerous(data: Any) -> set[str]:
    found: set[str] = set()
    if isinstance(data, dict):
        for key, value in data.items():
            if key in DANGEROUS_FLAGS and bool(value):
                found.add(key)
            found.update(_find_dangerous(value))
    elif isinstance(data, (list, tuple)):
        for value in data:
            found.update(_find_dangerous(value))
    return found


def _find_forbidden_structures(data: Any) -> set[str]:
    forbidden = {
        "broker_payload",
        "order_ticket",
        "order_type",
        "executable_quantity",
        "executable_price",
        "paper_broker",
        "submit",
        "route",
        "broker_route",
        "broker_method",
        "place_order",
        "execute_order",
        "send_order",
        "market_order",
        "limit_order",
        "stop_loss_order",
    }
    found: set[str] = set()
    if isinstance(data, dict):
        for key, value in data.items():
            normalized = str(key).lower()
            if (
                normalized in forbidden
                or normalized.startswith("paper_broker_")
                or normalized.startswith("submit_")
                or normalized.endswith("_submit")
            ) and normalized not in DANGEROUS_FLAGS:
                found.add(str(key))
            found.update(_find_forbidden_structures(value))
    elif isinstance(data, (list, tuple)):
        for value in data:
            found.update(_find_forbidden_structures(value))
    return found
