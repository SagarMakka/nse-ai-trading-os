from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from app.paperclip_execution_design_gate import (
    CP11_EXECUTION_DESIGN_VERSION,
)

NON_AUTHORITY_STATEMENT = (
    "This contract is a future-authority design document only. "
    "This contract does not enable runtime authority. "
    "This contract does not enable PAPER execution. "
    "This contract does not enable REQUIRED mode. "
    "This contract does not enable blocking. "
    "This contract does not enable enforcement. "
    "This contract does not mutate runtime config. "
    "This contract does not wire session loops. "
    "This contract does not permit Paperclip to execute orders, exits, or halts. "
    "This contract only defines what must exist before CP12 may be designed."
)

ALLOWED_FUTURE_AUTHORITY = [
    "PAPER_ENTRY_RECOMMENDATION",
    "PAPER_ENTRY_AUTHORITY_CANDIDATE_FOR_CP12",
]

EXPLICITLY_DISALLOWED_NOW = [
    "LIVE_TRADING",
    "REAL_BROKER_ORDER",
    "PRODUCTION_REQUIRED",
    "BLOCKING",
    "EXIT_AUTHORITY",
    "HALT_AUTHORITY",
    "RUNTIME_CONFIG_MUTATION",
    "SESSION_LOOP_WIRING",
]

REQUIRED_PRECONDITIONS_FOR_CP12 = [
    "CP1-CP10 locked",
    "CP11 locked",
    "human review artifact exists",
    "safety contract accepted",
    "dry-run proof passed",
    "rollback plan accepted",
    "operator approval for CP12 design only",
]

LIMITS_FOR_CP12 = [
    "PAPER only",
    "Final30 only",
    "max position count bounded",
    "max risk bounded",
    "kill switch non-bypassable",
    "broker adapter cannot be bypassed",
    "Python safety kernel final authority",
]


@dataclass
class PaperclipExecutionAuthorityContract:
    contract_id: str = ""
    generated_at: str = ""
    scope: str = "PAPER_ONLY_DESIGN"
    allowed_future_authority: list[str] = field(default_factory=lambda: list(ALLOWED_FUTURE_AUTHORITY))
    explicitly_disallowed_now: list[str] = field(default_factory=lambda: list(EXPLICITLY_DISALLOWED_NOW))
    required_preconditions_for_future_cp12: list[str] = field(default_factory=lambda: list(REQUIRED_PRECONDITIONS_FOR_CP12))
    limits_for_future_cp12: list[str] = field(default_factory=lambda: list(LIMITS_FOR_CP12))
    explicit_non_authority_statement: str = NON_AUTHORITY_STATEMENT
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
            "scope": self.scope,
            "allowed_future_authority": list(self.allowed_future_authority),
            "explicitly_disallowed_now": list(self.explicitly_disallowed_now),
            "required_preconditions_for_future_cp12": list(self.required_preconditions_for_future_cp12),
            "limits_for_future_cp12": list(self.limits_for_future_cp12),
            "explicit_non_authority_statement": self.explicit_non_authority_statement,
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


def build_authority_contract() -> PaperclipExecutionAuthorityContract:
    return PaperclipExecutionAuthorityContract(
        contract_id=f"contract-{uuid.uuid4().hex[:12]}",
        generated_at=datetime.now(timezone.utc).isoformat(),
    )
