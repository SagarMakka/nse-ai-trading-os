from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any

CP17_PAPER_EXECUTION_REHEARSAL_VERSION = "cp17-v1"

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

ALLOWED_CAPABILITY_FLAG = "paper_execution_rehearsal_fixture_enabled"


class PaperExecutionRehearsalMode(Enum):
    DISABLED = "DISABLED"
    FIXTURE_ONLY_REHEARSAL = "FIXTURE_ONLY_REHEARSAL"


class PaperExecutionRehearsalStatus(Enum):
    DISABLED_NOOP = "DISABLED_NOOP"
    REHEARSAL_READY_FOR_CP18_DISABLED_DESIGN_ONLY = (
        "REHEARSAL_READY_FOR_CP18_DISABLED_DESIGN_ONLY"
    )
    REHEARSAL_BLOCKED_MISSING_CP16_PREVIEW = "REHEARSAL_BLOCKED_MISSING_CP16_PREVIEW"
    REHEARSAL_BLOCKED_UNSAFE_CP16_PREVIEW = "REHEARSAL_BLOCKED_UNSAFE_CP16_PREVIEW"
    REHEARSAL_BLOCKED_MISSING_CP15_AUDIT = "REHEARSAL_BLOCKED_MISSING_CP15_AUDIT"
    REHEARSAL_BLOCKED_UNSAFE_CP15_AUDIT = "REHEARSAL_BLOCKED_UNSAFE_CP15_AUDIT"
    REHEARSAL_BLOCKED_MISSING_CP14_ENVELOPE = "REHEARSAL_BLOCKED_MISSING_CP14_ENVELOPE"
    REHEARSAL_BLOCKED_UNSAFE_CP14_ENVELOPE = "REHEARSAL_BLOCKED_UNSAFE_CP14_ENVELOPE"
    REHEARSAL_BLOCKED_MISSING_CP13_VETO = "REHEARSAL_BLOCKED_MISSING_CP13_VETO"
    REHEARSAL_BLOCKED_UNSAFE_CP13_VETO = "REHEARSAL_BLOCKED_UNSAFE_CP13_VETO"
    REHEARSAL_BLOCKED_MISSING_CP12_RECOMMENDATION = (
        "REHEARSAL_BLOCKED_MISSING_CP12_RECOMMENDATION"
    )
    REHEARSAL_BLOCKED_UNSAFE_CP12_RECOMMENDATION = (
        "REHEARSAL_BLOCKED_UNSAFE_CP12_RECOMMENDATION"
    )
    REHEARSAL_BLOCKED_FINAL30_MISMATCH = "REHEARSAL_BLOCKED_FINAL30_MISMATCH"
    REHEARSAL_BLOCKED_FACT_PACKET_MISMATCH = "REHEARSAL_BLOCKED_FACT_PACKET_MISMATCH"
    REHEARSAL_BLOCKED_SESSION_MISMATCH = "REHEARSAL_BLOCKED_SESSION_MISMATCH"
    REHEARSAL_BLOCKED_SIGNED_VERDICT_MISMATCH = (
        "REHEARSAL_BLOCKED_SIGNED_VERDICT_MISMATCH"
    )
    REHEARSAL_BLOCKED_DANGEROUS_EXECUTION_FIELD = (
        "REHEARSAL_BLOCKED_DANGEROUS_EXECUTION_FIELD"
    )
    REHEARSAL_BLOCKED_DANGEROUS_AUTHORITY_FIELD = (
        "REHEARSAL_BLOCKED_DANGEROUS_AUTHORITY_FIELD"
    )
    REHEARSAL_BLOCKED_INVALID_MODE = "REHEARSAL_BLOCKED_INVALID_MODE"


class PaperExecutionRehearsalNextStep(Enum):
    FIX_PRECONDITIONS = "FIX_PRECONDITIONS"
    KEEP_OBSERVING = "KEEP_OBSERVING"
    REQUEST_CP18_DISABLED_DESIGN_ONLY = "REQUEST_CP18_DISABLED_DESIGN_ONLY"


@dataclass
class PaperclipPaperExecutionRehearsalPolicy:
    enabled: bool = False
    mode: str = PaperExecutionRehearsalMode.DISABLED.value
    source: str = "fixture"
    dry_run: bool = True
    fixture_only: bool = True
    write_artifacts: bool = True

    require_cp16_preview: bool = True
    require_cp16_contract: bool = True
    require_cp15_audit: bool = True
    require_cp15_context: bool = True
    require_cp15_package: bool = True
    require_cp14_envelope: bool = True
    require_cp13_veto: bool = True
    require_cp12_recommendation: bool = True
    require_final30_binding: bool = True
    require_fact_packet_binding: bool = True
    require_session_binding: bool = True
    require_signed_verdict_binding: bool = True
    require_no_execution_flags: bool = True
    require_no_broker_payload: bool = True
    require_no_order_ticket: bool = True
    require_no_executable_fields: bool = True

    non_executing: bool = True
    non_submittable: bool = True
    audit_only: bool = True
    fixture_only_flag: bool = True
    can_execute_order: bool = False
    can_submit_order: bool = False
    can_call_paper_broker: bool = False
    can_call_broker: bool = False
    can_call_dhan: bool = False
    can_call_provider: bool = False
    runtime_authority: bool = False
    exit_authority: bool = False
    halt_authority: bool = False
    agent_bridge_modified: bool = False
    session_loop_wired: bool = False

    def __post_init__(self):
        if self.mode not in (m.value for m in PaperExecutionRehearsalMode):
            self._invalid_mode = self.mode
            self.mode = PaperExecutionRehearsalMode.DISABLED.value
            self.enabled = False
        else:
            self._invalid_mode = None
        if (
            self.mode == PaperExecutionRehearsalMode.FIXTURE_ONLY_REHEARSAL.value
            and self.enabled
        ):
            self.non_executing = True
            self.non_submittable = True
            self.audit_only = True
            self.fixture_only_flag = True
            self.can_execute_order = False
            self.can_submit_order = False
            self.can_call_paper_broker = False
            self.can_call_broker = False
            self.can_call_dhan = False
            self.can_call_provider = False
            self.runtime_authority = False
            self.exit_authority = False
            self.halt_authority = False
            self.agent_bridge_modified = False
            self.session_loop_wired = False

    def validate(self) -> list[str]:
        blockers: list[str] = []
        if self._invalid_mode is not None:
            blockers.append(f"invalid_mode:{self._invalid_mode}")
        if self.mode == PaperExecutionRehearsalMode.DISABLED.value:
            self.enabled = False
        if self.enabled and self.mode not in (
            PaperExecutionRehearsalMode.FIXTURE_ONLY_REHEARSAL.value,
        ):
            blockers.append(f"invalid_mode:{self.mode}")
        for flag in DANGEROUS_FLAGS:
            if getattr(self, flag, False):
                blockers.append(f"unsafe_flag:{flag}")
        return blockers

    @classmethod
    def default_disabled(cls) -> PaperclipPaperExecutionRehearsalPolicy:
        return cls()

    def is_disabled(self) -> bool:
        return (
            self.mode == PaperExecutionRehearsalMode.DISABLED.value
            or not self.enabled
        )

    def is_fixture_rehearsal(self) -> bool:
        return (
            self.enabled
            and self.mode == PaperExecutionRehearsalMode.FIXTURE_ONLY_REHEARSAL.value
            and self.source == "fixture"
            and self.dry_run is True
            and self.fixture_only is True
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": CP17_PAPER_EXECUTION_REHEARSAL_VERSION,
            "enabled": self.enabled,
            "mode": self.mode,
            "source": self.source,
            "dry_run": self.dry_run,
            "fixture_only": True,
            "write_artifacts": self.write_artifacts,
            "non_executing": True,
            "non_submittable": True,
            "audit_only": True,
            "can_execute_order": False,
            "can_submit_order": False,
            "can_call_paper_broker": False,
            "can_call_broker": False,
            "can_call_dhan": False,
            "can_call_provider": False,
            "runtime_authority": False,
            "exit_authority": False,
            "halt_authority": False,
            "agent_bridge_modified": False,
            "session_loop_wired": False,
            "next_checkpoint": "CP18_FUTURE_DISABLED_DESIGN_ONLY",
        }
