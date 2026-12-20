from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any

from app.paperclip_order_dry_run_validator import validate_cp13_veto_evidence


CP14_ORDER_DRY_RUN_VERSION = "cp14-v1"


class OrderDryRunMode(Enum):
    DISABLED = "DISABLED"
    DRY_RUN_ENVELOPE_ONLY = "DRY_RUN_ENVELOPE_ONLY"


class OrderDryRunStatus(Enum):
    DISABLED_NOOP = "DISABLED_NOOP"
    INSUFFICIENT_PRECONDITIONS = "INSUFFICIENT_PRECONDITIONS"
    BLOCKED_BY_CP13 = "BLOCKED_BY_CP13"
    BLOCKED_BY_INVALID_VETO = "BLOCKED_BY_INVALID_VETO"
    BLOCKED_BY_INVALID_EVIDENCE = "BLOCKED_BY_INVALID_EVIDENCE"
    BLOCKED_BY_SAFETY = "BLOCKED_BY_SAFETY"
    BLOCKED_BY_FINAL30 = "BLOCKED_BY_FINAL30"
    BLOCKED_BY_FACT_PACKET = "BLOCKED_BY_FACT_PACKET"
    BLOCKED_BY_SIGNED_VERDICT = "BLOCKED_BY_SIGNED_VERDICT"
    BLOCKED_BY_BROKER_PAYLOAD_GUARD = "BLOCKED_BY_BROKER_PAYLOAD_GUARD"
    BLOCKED_BY_ORDER_TICKET_GUARD = "BLOCKED_BY_ORDER_TICKET_GUARD"
    DRY_RUN_ENVELOPE_READY_FOR_CP15_DESIGN_ONLY = "DRY_RUN_ENVELOPE_READY_FOR_CP15_DESIGN_ONLY"


class DryRunNextStep(Enum):
    KEEP_OBSERVING = "KEEP_OBSERVING"
    FIX_VETO_EVIDENCE = "FIX_VETO_EVIDENCE"
    REQUEST_CP15_DEFAULT_DISABLED_BRIDGE_DESIGN = "REQUEST_CP15_DEFAULT_DISABLED_BRIDGE_DESIGN"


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


def _unsafe_true_flags(value: Any) -> set[str]:
    found: set[str] = set()
    if isinstance(value, dict):
        for key, item in value.items():
            if key in DANGEROUS_FLAGS and bool(item):
                found.add(key)
            found.update(_unsafe_true_flags(item))
    elif isinstance(value, (list, tuple)):
        for item in value:
            found.update(_unsafe_true_flags(item))
    return found


def _check_guards(
    cp13_veto: dict[str, Any] | None,
) -> tuple[list[str], list[str]]:
    blockers: list[str] = []
    guard_flags: list[str] = []
    if cp13_veto is None:
        return blockers, guard_flags
    broker_guard_keys = [
        "broker_payload_created", "broker_payload_allowed",
        "broker_payload_submittable", "broker_payload_schema_present",
        "broker_route_present", "broker_method_present",
        "paper_broker_called",
    ]
    ticket_guard_keys = [
        "order_ticket_created", "order_ticket_allowed",
        "order_ticket_submittable", "executable_quantity_present",
        "executable_price_present", "order_type_present",
    ]
    for key in broker_guard_keys:
        if cp13_veto.get(key, False):
            blockers.append(f"broker_payload_guard:{key}")
            guard_flags.append(key)
    for key in ticket_guard_keys:
        if cp13_veto.get(key, False):
            blockers.append(f"order_ticket_guard:{key}")
            guard_flags.append(key)
    return blockers, guard_flags


@dataclass
class PaperclipOrderDryRunSettings:
    enabled: bool = False
    mode: str = OrderDryRunMode.DISABLED.value
    source: str = "fixture"
    dry_run: bool = True
    write_artifacts: bool = True

    require_cp13_veto: bool = True
    require_cp13_acceptance: bool = True
    require_cp12_recommendation_binding: bool = True
    require_final30_binding: bool = True
    require_fact_packet_binding: bool = True
    require_session_binding: bool = True
    require_signed_verdict_binding: bool = True
    require_no_execution_flags: bool = True
    require_no_broker_payload: bool = True
    require_no_order_ticket: bool = True
    require_non_submittable_marker: bool = True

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

    def __post_init__(self):
        if self.mode not in (m.value for m in OrderDryRunMode):
            self.mode = OrderDryRunMode.DISABLED.value
            self.enabled = False

    def validate(self) -> list[str]:
        blockers: list[str] = []
        if self.mode == OrderDryRunMode.DISABLED.value:
            self.enabled = False
        if self.enabled and self.mode not in (OrderDryRunMode.DRY_RUN_ENVELOPE_ONLY.value,):
            blockers.append(f"invalid_mode:{self.mode}")
        for flag in DANGEROUS_FLAGS:
            if getattr(self, flag, False):
                blockers.append(f"unsafe_flag:{flag}")
        return blockers

    @classmethod
    def default_disabled(cls) -> PaperclipOrderDryRunSettings:
        return cls()

    def is_disabled(self) -> bool:
        return self.mode == OrderDryRunMode.DISABLED.value or not self.enabled

    def is_dry_run_envelope_only(self) -> bool:
        return self.enabled and self.mode == OrderDryRunMode.DRY_RUN_ENVELOPE_ONLY.value

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": CP14_ORDER_DRY_RUN_VERSION,
            "enabled": self.enabled,
            "mode": self.mode,
            "source": self.source,
            "dry_run": self.dry_run,
            "write_artifacts": self.write_artifacts,
            "dry_run_order_envelope_enabled": self.is_dry_run_envelope_only(),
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


@dataclass
class PaperclipOrderDryRunEvidence:
    evidence_id: str = ""
    timestamp: str = ""
    source: str = "fixture"

    cp13_veto: dict[str, Any] | None = None
    cp13_contract: dict[str, Any] | None = None
    cp13_package: dict[str, Any] | None = None
    cp13_status: str = "NO_REPORT"
    cp13_accepted: bool = False
    cp13_unsafe_flags: list[str] = field(default_factory=list)
    cp13_blockers: list[str] = field(default_factory=list)

    final30_symbols: list[str] = field(default_factory=list)
    target_symbol: str = ""
    final30_hash: str = ""
    fact_packet_hash: str = ""
    session_id: str = ""
    trade_date: str = ""
    signed_verdict_id: str = ""
    signed_verdict_hash: str = ""
    verdict_validated: bool = False

    cp12_recommendation_id: str = ""
    cp13_veto_id: str = ""

    missing_required_evidence: list[str] = field(default_factory=list)
    unsafe_flags: list[str] = field(default_factory=list)
    dangerous_flags: list[str] = field(default_factory=list)
    legacy_41_status: str = "IGNORED_FOR_RUNTIME_AUTHORITY"

    @classmethod
    def from_fixture(
        cls,
        cp13_status: str = "ACCEPTED_FOR_CP14_DRY_RUN_ENVELOPE_ONLY",
        cp13_accepted: bool = True,
        final30_symbols: list[str] | None = None,
        target_symbol: str = "RELIANCE",
        final30_hash: str | None = None,
        fact_packet_hash: str | None = None,
        session_id: str | None = None,
        trade_date: str | None = None,
        signed_verdict_id: str | None = None,
        signed_verdict_hash: str | None = None,
        verdict_validated: bool = True,
        cp13_veto: dict[str, Any] | None = None,
        cp13_contract: dict[str, Any] | None = None,
        cp13_package: dict[str, Any] | None = None,
        cp12_recommendation_id: str | None = None,
        cp13_veto_id: str | None = None,
        missing_required_evidence: list[str] | None = None,
        unsafe_flags: list[str] | None = None,
        dangerous_flags: list[str] | None = None,
    ) -> PaperclipOrderDryRunEvidence:
        default_symbols = ["RELIANCE", "TCS", "HDFCBANK"]
        default_hash = "abc123def456"
        default_session = "session-test-001"
        default_date = "2026-06-21"
        default_verdict_id = "verdict-test-001"
        default_verdict_hash = "verdict-hash-001"
        default_cp13_veto_id = cp13_veto_id or "cp13-veto-test-001"
        default_cp12_rec_id = cp12_recommendation_id or "cp12-rec-test-001"

        if cp13_veto is None:
            cp13_veto = {
                "veto_id": default_cp13_veto_id,
                "status": cp13_status,
                "python_veto_artifact_only": True,
                "can_execute_order": False,
                "can_submit_to_broker": False,
                "can_mutate_runtime": False,
                "can_wire_session_loop": False,
                "cp12_recommendation_id": default_cp12_rec_id,
                "symbol": target_symbol,
                "final30_hash": default_hash,
                "fact_packet_hash": default_hash,
                "session_id": default_session,
                "signed_verdict_id": default_verdict_id,
                "signed_verdict_hash": default_verdict_hash,
                "broker_payload_created": False,
                "broker_payload_allowed": False,
                "broker_payload_submittable": False,
                "order_ticket_created": False,
                "order_ticket_allowed": False,
                "order_ticket_submittable": False,
                "paper_broker_called": False,
                "broker_payload_schema_present": False,
                "broker_route_present": False,
                "broker_method_present": False,
                "executable_quantity_present": False,
                "executable_price_present": False,
                "order_type_present": False,
            } if cp13_status not in ("NO_REPORT",) else None
        if cp13_contract is None:
            cp13_contract = {
                "contract_id": "cp13-contract-test-001",
                "scope": "PYTHON_ENTRY_VETO_ONLY",
            } if cp13_status not in ("NO_REPORT",) else None
        if cp13_package is None:
            cp13_package = {
                "veto": cp13_veto,
                "contract": cp13_contract,
            } if cp13_status not in ("NO_REPORT",) else None

        return cls(
            evidence_id=f"fixture-{uuid.uuid4().hex[:8]}",
            timestamp=datetime.now(timezone.utc).isoformat(),
            source="fixture",
            cp13_veto=cp13_veto,
            cp13_contract=cp13_contract,
            cp13_package=cp13_package,
            cp13_status=cp13_status,
            cp13_accepted=cp13_accepted,
            final30_symbols=final30_symbols if final30_symbols is not None else list(default_symbols),
            target_symbol=target_symbol,
            final30_hash=final30_hash if final30_hash is not None else default_hash,
            fact_packet_hash=fact_packet_hash if fact_packet_hash is not None else default_hash,
            session_id=session_id if session_id is not None else default_session,
            trade_date=trade_date if trade_date is not None else default_date,
            signed_verdict_id=signed_verdict_id if signed_verdict_id is not None else default_verdict_id,
            signed_verdict_hash=signed_verdict_hash if signed_verdict_hash is not None else default_verdict_hash,
            verdict_validated=verdict_validated,
            cp12_recommendation_id=default_cp12_rec_id,
            cp13_veto_id=default_cp13_veto_id,
            missing_required_evidence=missing_required_evidence or [],
            unsafe_flags=unsafe_flags or [],
            dangerous_flags=dangerous_flags or [],
        )

    @property
    def has_cp13_veto(self) -> bool:
        return (
            self.cp13_status == "ACCEPTED_FOR_CP14_DRY_RUN_ENVELOPE_ONLY"
            and self.cp13_accepted
            and self.cp13_veto is not None
            and self.cp13_contract is not None
            and self.cp13_package is not None
        )

    def has_sufficient_preconditions(self) -> bool:
        if self.cp13_status in ("NO_REPORT", "INVALID_REPORT", "DISABLED_NOOP"):
            return False
        if self.missing_required_evidence:
            return False
        return True

    def has_cp13_rejection(self) -> bool:
        return self.cp13_status in (
            "REJECTED_BY_PYTHON_VETO", "INSUFFICIENT_PRECONDITIONS",
            "BLOCKED_BY_SAFETY", "BLOCKED_BY_INVALID_EVIDENCE",
            "BLOCKED_BY_CP12",
        )

    def has_cp13_unsafe_flags(self) -> bool:
        return bool(self.unsafe_flags) or bool(self.dangerous_flags) or bool(self.cp13_unsafe_flags)

    def has_valid_final30(self) -> tuple[bool, str]:
        if not self.final30_symbols:
            return False, "empty_final30"
        if not self.target_symbol:
            return False, "no_target_symbol"
        if self.target_symbol not in self.final30_symbols:
            return False, "symbol_not_in_final30"
        if not self.final30_hash:
            return False, "missing_final30_hash"
        return True, ""

    def has_valid_fact_packet(self) -> tuple[bool, str]:
        if not self.fact_packet_hash:
            return False, "missing_fact_packet_hash"
        if not self.session_id:
            return False, "missing_session_id"
        if self.fact_packet_hash != self.final30_hash:
            return False, "fact_packet_hash_mismatch"
        return True, ""

    def has_valid_signed_verdict(self) -> tuple[bool, str]:
        if not self.signed_verdict_id:
            return False, "missing_signed_verdict_id"
        if not self.signed_verdict_hash:
            return False, "missing_signed_verdict_hash"
        if not self.verdict_validated:
            return False, "signed_verdict_not_validated"
        return True, ""

    def is_legacy_41_safe(self) -> bool:
        return True

    def to_dict(self) -> dict[str, Any]:
        return {
            "evidence_id": self.evidence_id,
            "timestamp": self.timestamp,
            "source": self.source,
            "cp13_status": self.cp13_status,
            "cp13_accepted": self.cp13_accepted,
            "cp13_unsafe_flags": list(self.cp13_unsafe_flags),
            "cp13_blockers": list(self.cp13_blockers),
            "missing_required_evidence": list(self.missing_required_evidence),
            "unsafe_flags": list(self.unsafe_flags),
            "dangerous_flags": list(self.dangerous_flags),
            "final30_symbols": list(self.final30_symbols),
            "target_symbol": self.target_symbol,
            "final30_hash": self.final30_hash,
            "fact_packet_hash": self.fact_packet_hash,
            "session_id": self.session_id,
            "trade_date": self.trade_date,
            "signed_verdict_id": self.signed_verdict_id,
            "signed_verdict_hash": self.signed_verdict_hash,
            "verdict_validated": self.verdict_validated,
            "cp12_recommendation_id": self.cp12_recommendation_id,
            "cp13_veto_id": self.cp13_veto_id,
            "legacy_41_status": self.legacy_41_status,
        }


@dataclass
class PaperclipOrderDryRunEnvelope:
    envelope_id: str = ""
    generated_at: str = ""
    mode: str = OrderDryRunMode.DISABLED.value
    status: str = OrderDryRunStatus.DISABLED_NOOP.value

    symbol: str = ""
    side: str = "NONE"
    timeframe: str = "5m"
    market: str = "NSE_EQUITY"
    product_scope: str = "INTRADAY_PAPER_ONLY"

    final30_hash: str = ""
    final30_symbols_hash: str = ""
    fact_packet_hash: str = ""
    session_id: str = ""
    trade_date: str = ""
    signed_verdict_id: str = ""
    signed_verdict_hash: str = ""

    cp13_veto_id: str = ""
    cp13_veto_hash: str = ""
    cp13_status: str = ""
    cp12_recommendation_id: str = ""
    cp12_recommendation_hash: str = ""

    dry_run_envelope_only: bool = True
    non_executing: bool = True
    non_submittable: bool = True
    broker_payload_forbidden: bool = True
    order_ticket_forbidden: bool = True
    accepted_for_cp15_design_only: bool = False

    envelope_reason: str = ""

    advisory_quantity_metadata: dict[str, Any] = field(default_factory=lambda: {
        "advisory_only": True,
        "not_broker_usable": True,
        "quantity_source": "fixture",
        "estimated_quantity": None,
        "max_capital_hint": None,
        "risk_notes": [],
    })

    validation_summary: dict[str, Any] = field(default_factory=dict)
    safety_precheck_summary: dict[str, Any] = field(default_factory=dict)

    blocker_codes: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    evidence_summary: dict[str, Any] = field(default_factory=dict)

    recommended_next_step: str = DryRunNextStep.KEEP_OBSERVING.value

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

    dangerous_flags: list[str] = field(default_factory=list)

    def __post_init__(self):
        self._force_safety_flags()

    def _force_safety_flags(self):
        self.dry_run_envelope_only = True
        self.non_executing = True
        self.non_submittable = True
        self.broker_payload_forbidden = True
        self.order_ticket_forbidden = True
        for flag in DANGEROUS_FLAGS:
            if hasattr(self, flag):
                setattr(self, flag, False)

    def to_dict(self) -> dict[str, Any]:
        self._force_safety_flags()
        return {
            "version": CP14_ORDER_DRY_RUN_VERSION,
            "envelope_id": self.envelope_id,
            "generated_at": self.generated_at,
            "mode": self.mode,
            "status": self.status,
            "symbol": self.symbol,
            "side": self.side,
            "timeframe": self.timeframe,
            "market": self.market,
            "product_scope": self.product_scope,
            "final30_hash": self.final30_hash,
            "final30_symbols_hash": self.final30_symbols_hash,
            "fact_packet_hash": self.fact_packet_hash,
            "session_id": self.session_id,
            "trade_date": self.trade_date,
            "signed_verdict_id": self.signed_verdict_id,
            "signed_verdict_hash": self.signed_verdict_hash,
            "cp13_veto_id": self.cp13_veto_id,
            "cp13_veto_hash": self.cp13_veto_hash,
            "cp13_status": self.cp13_status,
            "cp12_recommendation_id": self.cp12_recommendation_id,
            "cp12_recommendation_hash": self.cp12_recommendation_hash,
            "dry_run_envelope_only": True,
            "non_executing": True,
            "non_submittable": True,
            "broker_payload_forbidden": True,
            "order_ticket_forbidden": True,
            "accepted_for_cp15_design_only": self.accepted_for_cp15_design_only,
            "envelope_reason": self.envelope_reason,
            "advisory_quantity_metadata": {
                "advisory_only": True,
                "not_broker_usable": True,
                "quantity_source": self.advisory_quantity_metadata.get("quantity_source", "fixture"),
                "estimated_quantity": self.advisory_quantity_metadata.get("estimated_quantity"),
                "max_capital_hint": self.advisory_quantity_metadata.get("max_capital_hint"),
                "risk_notes": list(self.advisory_quantity_metadata.get("risk_notes", [])),
            },
            "validation_summary": dict(self.validation_summary),
            "safety_precheck_summary": dict(self.safety_precheck_summary),
            "dry_run_order_envelope_enabled": (
                self.mode == OrderDryRunMode.DRY_RUN_ENVELOPE_ONLY.value
                and self.status == OrderDryRunStatus.DRY_RUN_ENVELOPE_READY_FOR_CP15_DESIGN_ONLY.value
            ),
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
            "blocker_codes": list(self.blocker_codes),
            "warnings": list(self.warnings),
            "evidence_summary": dict(self.evidence_summary),
            "recommended_next_step": self.recommended_next_step,
        }


def run_dry_run_envelope(
    evidence: PaperclipOrderDryRunEvidence,
    settings: PaperclipOrderDryRunSettings | None = None,
) -> PaperclipOrderDryRunEnvelope:
    if settings is None:
        settings = PaperclipOrderDryRunSettings.default_disabled()

    blockers = settings.validate()
    if blockers:
        return PaperclipOrderDryRunEnvelope(
            envelope_id=str(uuid.uuid4()),
            generated_at=datetime.now(timezone.utc).isoformat(),
            mode=settings.mode,
            status=OrderDryRunStatus.DISABLED_NOOP.value,
            recommended_next_step=DryRunNextStep.FIX_VETO_EVIDENCE.value,
            blocker_codes=blockers,
        )

    if settings.is_disabled():
        return PaperclipOrderDryRunEnvelope(
            envelope_id=str(uuid.uuid4()),
            generated_at=datetime.now(timezone.utc).isoformat(),
            mode=settings.mode,
            status=OrderDryRunStatus.DISABLED_NOOP.value,
            recommended_next_step=DryRunNextStep.KEEP_OBSERVING.value,
        )

    envelope = PaperclipOrderDryRunEnvelope(
        envelope_id=str(uuid.uuid4()),
        generated_at=datetime.now(timezone.utc).isoformat(),
        mode=settings.mode,
        evidence_summary=evidence.to_dict(),
    )

    if not evidence.has_sufficient_preconditions():
        envelope.status = OrderDryRunStatus.INSUFFICIENT_PRECONDITIONS.value
        envelope.recommended_next_step = DryRunNextStep.FIX_VETO_EVIDENCE.value
        envelope.blocker_codes = list(evidence.missing_required_evidence)
        return envelope

    if evidence.cp13_veto is None:
        envelope.status = OrderDryRunStatus.INSUFFICIENT_PRECONDITIONS.value
        envelope.recommended_next_step = DryRunNextStep.FIX_VETO_EVIDENCE.value
        envelope.blocker_codes = ["missing_cp13_veto"]
        return envelope

    if evidence.cp13_contract is None:
        envelope.status = OrderDryRunStatus.INSUFFICIENT_PRECONDITIONS.value
        envelope.recommended_next_step = DryRunNextStep.FIX_VETO_EVIDENCE.value
        envelope.blocker_codes = ["missing_cp13_contract"]
        return envelope

    if evidence.cp13_package is None:
        envelope.status = OrderDryRunStatus.INSUFFICIENT_PRECONDITIONS.value
        envelope.recommended_next_step = DryRunNextStep.FIX_VETO_EVIDENCE.value
        envelope.blocker_codes = ["missing_cp13_package"]
        return envelope

    if not all(isinstance(value, dict) for value in (
        evidence.cp13_veto,
        evidence.cp13_contract,
        evidence.cp13_package,
    )):
        envelope.status = OrderDryRunStatus.BLOCKED_BY_INVALID_EVIDENCE.value
        envelope.recommended_next_step = DryRunNextStep.FIX_VETO_EVIDENCE.value
        envelope.blocker_codes = ["malformed_cp13_evidence"]
        return envelope

    raw_unsafe_flags = sorted(_unsafe_true_flags({
        "veto": evidence.cp13_veto,
        "contract": evidence.cp13_contract,
        "package": evidence.cp13_package,
    }))
    if raw_unsafe_flags:
        envelope.status = OrderDryRunStatus.BLOCKED_BY_SAFETY.value
        envelope.recommended_next_step = DryRunNextStep.FIX_VETO_EVIDENCE.value
        envelope.blocker_codes = [f"cp13_unsafe_flag:{flag}" for flag in raw_unsafe_flags]
        return envelope

    cp13_validation = validate_cp13_veto_evidence(
        evidence.cp13_veto,
        evidence.cp13_contract,
        evidence.cp13_package,
    )
    if cp13_validation["unsafe_flags"]:
        envelope.status = OrderDryRunStatus.BLOCKED_BY_SAFETY.value
        envelope.recommended_next_step = DryRunNextStep.FIX_VETO_EVIDENCE.value
        envelope.blocker_codes = list(cp13_validation["unsafe_flags"])
        return envelope

    if evidence.has_cp13_unsafe_flags():
        envelope.status = OrderDryRunStatus.BLOCKED_BY_SAFETY.value
        envelope.recommended_next_step = DryRunNextStep.FIX_VETO_EVIDENCE.value
        envelope.blocker_codes = list(evidence.unsafe_flags + evidence.dangerous_flags + evidence.cp13_unsafe_flags)
        return envelope

    if not cp13_validation["valid"]:
        envelope.status = OrderDryRunStatus.BLOCKED_BY_CP13.value
        envelope.recommended_next_step = DryRunNextStep.FIX_VETO_EVIDENCE.value
        envelope.blocker_codes = list(cp13_validation["blockers"] or ["cp13_validation_failed"])
        return envelope

    if evidence.has_cp13_rejection():
        envelope.status = OrderDryRunStatus.BLOCKED_BY_CP13.value
        envelope.recommended_next_step = DryRunNextStep.FIX_VETO_EVIDENCE.value
        envelope.blocker_codes = [f"cp13_status:{evidence.cp13_status}"]
        return envelope

    if not evidence.has_cp13_veto:
        envelope.status = OrderDryRunStatus.BLOCKED_BY_CP13.value
        envelope.recommended_next_step = DryRunNextStep.FIX_VETO_EVIDENCE.value
        envelope.blocker_codes = ["cp13_not_accepted_for_cp14"]
        return envelope

    cp12_rec_id = str(evidence.cp13_veto.get("cp12_recommendation_id", "") or "")
    if not cp12_rec_id:
        envelope.status = OrderDryRunStatus.BLOCKED_BY_INVALID_VETO.value
        envelope.recommended_next_step = DryRunNextStep.FIX_VETO_EVIDENCE.value
        envelope.blocker_codes = ["cp13_missing_cp12_binding"]
        return envelope

    guard_blockers, guard_flags = _check_guards(evidence.cp13_veto)
    if guard_blockers:
        has_broker = any("broker" in b for b in guard_blockers)
        envelope.status = (
            OrderDryRunStatus.BLOCKED_BY_BROKER_PAYLOAD_GUARD.value
            if has_broker
            else OrderDryRunStatus.BLOCKED_BY_ORDER_TICKET_GUARD.value
        )
        envelope.recommended_next_step = DryRunNextStep.FIX_VETO_EVIDENCE.value
        envelope.blocker_codes = guard_blockers
        envelope.dangerous_flags = guard_flags
        return envelope

    f30_valid, f30_reason = evidence.has_valid_final30()
    if not f30_valid:
        envelope.status = OrderDryRunStatus.BLOCKED_BY_FINAL30.value
        envelope.recommended_next_step = DryRunNextStep.FIX_VETO_EVIDENCE.value
        envelope.blocker_codes = [f"final30:{f30_reason}"]
        return envelope

    fp_valid, fp_reason = evidence.has_valid_fact_packet()
    if not fp_valid:
        envelope.status = OrderDryRunStatus.BLOCKED_BY_FACT_PACKET.value
        envelope.recommended_next_step = DryRunNextStep.FIX_VETO_EVIDENCE.value
        envelope.blocker_codes = [f"fact_packet:{fp_reason}"]
        return envelope

    sv_valid, sv_reason = evidence.has_valid_signed_verdict()
    if not sv_valid:
        envelope.status = OrderDryRunStatus.BLOCKED_BY_SIGNED_VERDICT.value
        envelope.recommended_next_step = DryRunNextStep.FIX_VETO_EVIDENCE.value
        envelope.blocker_codes = [f"signed_verdict:{sv_reason}"]
        return envelope

    veto = evidence.cp13_veto
    binding_checks = {
        "veto_id": evidence.cp13_veto_id,
        "cp12_recommendation_id": evidence.cp12_recommendation_id,
        "symbol": evidence.target_symbol,
        "final30_hash": evidence.final30_hash,
        "fact_packet_hash": evidence.fact_packet_hash,
        "session_id": evidence.session_id,
        "signed_verdict_id": evidence.signed_verdict_id,
        "signed_verdict_hash": evidence.signed_verdict_hash,
    }
    binding_blockers = [
        f"cp13_{field_name}_mismatch"
        for field_name, expected in binding_checks.items()
        if veto.get(field_name) != expected
    ]
    if evidence.cp13_package.get("veto") != veto:
        binding_blockers.append("cp13_package_veto_mismatch")
    if evidence.cp13_package.get("contract") != evidence.cp13_contract:
        binding_blockers.append("cp13_package_contract_mismatch")
    if binding_blockers:
        envelope.status = OrderDryRunStatus.BLOCKED_BY_INVALID_EVIDENCE.value
        envelope.recommended_next_step = DryRunNextStep.FIX_VETO_EVIDENCE.value
        envelope.blocker_codes = binding_blockers
        return envelope

    envelope.status = OrderDryRunStatus.DRY_RUN_ENVELOPE_READY_FOR_CP15_DESIGN_ONLY.value
    envelope.recommended_next_step = DryRunNextStep.REQUEST_CP15_DEFAULT_DISABLED_BRIDGE_DESIGN.value
    envelope.symbol = evidence.target_symbol
    envelope.side = "BUY"
    envelope.final30_hash = evidence.final30_hash
    envelope.final30_symbols_hash = evidence.final30_hash
    envelope.fact_packet_hash = evidence.fact_packet_hash
    envelope.session_id = evidence.session_id
    envelope.trade_date = evidence.trade_date
    envelope.signed_verdict_id = evidence.signed_verdict_id
    envelope.signed_verdict_hash = evidence.signed_verdict_hash
    envelope.cp13_veto_id = str(evidence.cp13_veto.get("veto_id", ""))
    envelope.cp13_veto_hash = str(evidence.cp13_veto.get("final30_hash", ""))
    envelope.cp13_status = evidence.cp13_status
    envelope.cp12_recommendation_id = cp12_rec_id
    envelope.cp12_recommendation_hash = str(evidence.cp13_veto.get("final30_hash", ""))
    envelope.dry_run_envelope_only = True
    envelope.non_executing = True
    envelope.non_submittable = True
    envelope.broker_payload_forbidden = True
    envelope.order_ticket_forbidden = True
    envelope.accepted_for_cp15_design_only = True
    envelope.envelope_reason = "Dry-run envelope ready for CP15 default-disabled bridge design"
    envelope.advisory_quantity_metadata = {
        "advisory_only": True,
        "not_broker_usable": True,
        "quantity_source": "fixture",
        "estimated_quantity": None,
        "max_capital_hint": None,
        "risk_notes": [
            "Advisory metadata only. Not broker-usable.",
            "No executable quantity, price, or order type.",
        ],
    }

    return envelope
