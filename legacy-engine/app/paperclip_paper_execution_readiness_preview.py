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
from app.paperclip_paper_execution_null_adapter import (
    PaperclipPaperExecutionNullAdapter,
    NullAdapterResult,
)


class ReadinessPreviewStatus:
    NO_PREVIEW_DISABLED = "NO_PREVIEW_DISABLED"
    PREVIEW_BLOCKED = "PREVIEW_BLOCKED"
    PREVIEW_READY_FOR_CP17_FIXTURE_REHEARSAL_ONLY = (
        "PREVIEW_READY_FOR_CP17_FIXTURE_REHEARSAL_ONLY"
    )


class ReadinessPreviewNextStep:
    CP17_FIXTURE_ONLY_REHEARSAL_DESIGN = "CP17_FIXTURE_ONLY_REHEARSAL_DESIGN"


@dataclass
class PaperclipPaperExecutionReadinessPreview:
    preview_id: str = ""
    generated_at: str = ""
    status: str = ReadinessPreviewStatus.NO_PREVIEW_DISABLED
    contract_id: str = ""
    contract_hash: str = ""
    null_adapter_id: str = ""
    null_adapter_hash: str = ""
    symbol: str = ""
    side: str = "NONE"
    market: str = "NSE_EQUITY"
    timeframe: str = "5m"
    product_scope: str = "INTRADAY_PAPER_ONLY"

    advisory_quantity_metadata: dict[str, Any] = field(default_factory=dict)
    advisory_risk_metadata: dict[str, Any] = field(default_factory=dict)
    advisory_only: bool = True
    not_broker_usable: bool = True
    non_executing: bool = True
    non_submittable: bool = True
    broker_payload: Any = None
    order_ticket: Any = None
    executable_quantity: Any = None
    executable_price: Any = None
    order_type: Any = None
    next_step: str = ""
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

    def __post_init__(self):
        self._force_safety_flags()

    def _force_safety_flags(self):
        self.advisory_only = True
        self.not_broker_usable = True
        self.non_executing = True
        self.non_submittable = True
        self.broker_payload = None
        self.order_ticket = None
        self.executable_quantity = None
        self.executable_price = None
        self.order_type = None
        for flag in DANGEROUS_FLAGS:
            if hasattr(self, flag):
                setattr(self, flag, False)

    def to_dict(self) -> dict[str, Any]:
        self._force_safety_flags()
        return {
            "version": CP16_PAPER_EXECUTION_ADAPTER_VERSION,
            "preview_id": self.preview_id,
            "generated_at": self.generated_at,
            "status": self.status,
            "contract_id": self.contract_id,
            "contract_hash": self.contract_hash,
            "null_adapter_id": self.null_adapter_id,
            "null_adapter_hash": self.null_adapter_hash,
            "symbol": self.symbol,
            "side": self.side,
            "market": self.market,
            "timeframe": self.timeframe,
            "product_scope": self.product_scope,
            "advisory_quantity_metadata": dict(self.advisory_quantity_metadata),
            "advisory_risk_metadata": dict(self.advisory_risk_metadata),
            "advisory_only": True,
            "not_broker_usable": True,
            "non_executing": True,
            "non_submittable": True,
            "broker_payload": None,
            "order_ticket": None,
            "executable_quantity": None,
            "executable_price": None,
            "order_type": None,
            "next_step": self.next_step,
            "dangerous_flags": list(self.dangerous_flags),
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


def build_readiness_preview(
    policy: PaperclipPaperExecutionAdapterPolicy,
    contract: PaperclipPaperExecutionAdapterContract | None = None,
    null_adapter: PaperclipPaperExecutionNullAdapter | None = None,
) -> PaperclipPaperExecutionReadinessPreview:
    preview = PaperclipPaperExecutionReadinessPreview(
        preview_id=f"cp16-preview-{uuid.uuid4().hex[:12]}",
        generated_at=datetime.now(timezone.utc).isoformat(),
    )

    if policy.is_disabled():
        preview.status = ReadinessPreviewStatus.NO_PREVIEW_DISABLED
        preview.next_step = ""
        return preview

    if contract is None or null_adapter is None:
        preview.status = ReadinessPreviewStatus.PREVIEW_BLOCKED
        preview.next_step = ""
        preview.dangerous_flags = ["missing_contract_or_null_adapter"]
        return preview

    ready_status = (
        PaperExecutionAdapterStatus.NULL_ADAPTER_READY_FOR_CP17_FIXTURE_REHEARSAL_ONLY.value
    )
    if contract.status != ready_status:
        preview.status = ReadinessPreviewStatus.PREVIEW_BLOCKED
        preview.next_step = ""
        preview.dangerous_flags = [f"contract_not_ready:{contract.status}"]
        return preview

    if null_adapter.result != NullAdapterResult.REFUSED_EXECUTION_BY_DESIGN:
        preview.status = ReadinessPreviewStatus.PREVIEW_BLOCKED
        preview.next_step = ""
        preview.dangerous_flags = [f"null_adapter_not_refused:{null_adapter.result}"]
        return preview

    preview.contract_id = contract.contract_id
    preview.contract_hash = _hash_dict(contract.to_dict())
    preview.null_adapter_id = null_adapter.adapter_id
    preview.null_adapter_hash = _hash_dict(null_adapter.to_dict())
    preview.symbol = contract.symbol
    preview.side = contract.side
    preview.market = contract.market
    preview.timeframe = contract.timeframe
    preview.product_scope = contract.product_scope

    preview.advisory_quantity_metadata = {
        "advisory_only": True,
        "non_executing": True,
        "metadata_type": "advisory_display_only",
    }
    preview.advisory_risk_metadata = {
        "advisory_only": True,
        "non_executing": True,
        "metadata_type": "advisory_display_only",
    }

    preview.status = (
        ReadinessPreviewStatus.PREVIEW_READY_FOR_CP17_FIXTURE_REHEARSAL_ONLY
    )
    preview.next_step = (
        ReadinessPreviewNextStep.CP17_FIXTURE_ONLY_REHEARSAL_DESIGN
    )

    return preview
