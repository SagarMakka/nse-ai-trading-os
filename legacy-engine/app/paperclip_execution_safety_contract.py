from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from app.paperclip_execution_design_gate import (
    CP11_EXECUTION_DESIGN_VERSION,
)

NON_BYPASSABLE_KERNELS = [
    "PAPER/live flag guard",
    "credential secrecy guard",
    "Final30 hard guard",
    "exchange calendar guard",
    "provider/data freshness guard",
    "fact packet integrity guard",
    "candidate/verdict/fact/session binding guard",
    "risk ceilings",
    "paper broker journal/lock",
    "position manager hard SL/target/EOD",
    "kill-switch canonical state",
    "startup control plane",
    "state corruption guard",
    "runtime contradiction blocker",
]

PAPERCLIP_LIMIT_STATEMENTS = [
    "Paperclip cannot bypass Python safety kernels.",
    "Paperclip cannot access credentials.",
    "Paperclip cannot call broker directly.",
    "Paperclip cannot mutate runtime config.",
    "Paperclip cannot enable live trading.",
    "Paperclip cannot trade outside Final30.",
    "Paperclip cannot bypass kill switch.",
    "Paperclip cannot bypass risk limits.",
]

BYPASS_POLICY = "NEVER_BYPASS"


@dataclass
class PaperclipExecutionSafetyContract:
    contract_id: str = ""
    generated_at: str = ""
    non_bypassable_kernels: list[str] = field(default_factory=lambda: list(NON_BYPASSABLE_KERNELS))
    bypass_policy: str = BYPASS_POLICY
    paperclip_limit: str = " ".join(PAPERCLIP_LIMIT_STATEMENTS)
    paperclip_limit_statements: list[str] = field(default_factory=lambda: list(PAPERCLIP_LIMIT_STATEMENTS))
    runtime_authority_enabled: bool = False
    paperclip_paper_execution_enabled: bool = False
    production_required_enabled: bool = False
    blocking_enabled: bool = False
    required_mode_enabled: bool = False
    enforcement_enabled: bool = False
    automatic_promotion_enabled: bool = False
    runtime_config_mutated: bool = False
    session_loop_wired: bool = False
    agent_bridge_modified: bool = False
    broker_path_modified: bool = False
    paperclip_can_execute_orders: bool = False
    paperclip_can_execute_exits: bool = False
    paperclip_can_execute_halts: bool = False
    broker_path_reached: bool = False
    order_executed: bool = False
    exit_executed: bool = False
    halt_executed: bool = False
    order_execution_changed: bool = False
    exit_execution_changed: bool = False
    halt_execution_changed: bool = False
    live_trading_enabled: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": CP11_EXECUTION_DESIGN_VERSION,
            "contract_id": self.contract_id,
            "generated_at": self.generated_at,
            "non_bypassable_kernels": list(self.non_bypassable_kernels),
            "bypass_policy": self.bypass_policy,
            "paperclip_limit": self.paperclip_limit,
            "paperclip_limit_statements": list(self.paperclip_limit_statements),
            "runtime_authority_enabled": False,
            "paperclip_paper_execution_enabled": False,
            "production_required_enabled": False,
            "blocking_enabled": False,
            "required_mode_enabled": False,
            "enforcement_enabled": False,
            "automatic_promotion_enabled": False,
            "runtime_config_mutated": False,
            "session_loop_wired": False,
            "agent_bridge_modified": False,
            "broker_path_modified": False,
            "paperclip_can_execute_orders": False,
            "paperclip_can_execute_exits": False,
            "paperclip_can_execute_halts": False,
            "broker_path_reached": False,
            "order_executed": False,
            "exit_executed": False,
            "halt_executed": False,
            "order_execution_changed": False,
            "exit_execution_changed": False,
            "halt_execution_changed": False,
            "live_trading_enabled": False,
        }


def build_safety_contract() -> PaperclipExecutionSafetyContract:
    return PaperclipExecutionSafetyContract(
        contract_id=f"safety-contract-{uuid.uuid4().hex[:12]}",
        generated_at=datetime.now(timezone.utc).isoformat(),
    )
