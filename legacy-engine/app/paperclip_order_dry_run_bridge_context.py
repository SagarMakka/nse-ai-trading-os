from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from app.paperclip_order_dry_run_bridge_policy import (
    CP15_AGENT_BRIDGE_DRY_RUN_HOOK_VERSION,
    DANGEROUS_FLAGS,
    OrderDryRunBridgeMode,
    OrderDryRunBridgeStatus,
    DryRunBridgeNextStep,
    PaperclipOrderDryRunBridgePolicy,
)


@dataclass
class PaperclipOrderDryRunBridgeContext:
    context_id: str = ""
    generated_at: str = ""
    mode: str = OrderDryRunBridgeMode.DISABLED.value
    status: str = OrderDryRunBridgeStatus.DISABLED_NOOP.value

    cp14_envelope_id: str = ""
    cp14_envelope_hash: str = ""
    cp14_status: str = ""
    cp13_veto_id: str = ""
    cp13_veto_hash: str = ""
    cp12_recommendation_id: str = ""
    cp12_recommendation_hash: str = ""
    symbol: str = ""
    side: str = "NONE"
    timeframe: str = "5m"
    market: str = "NSE_EQUITY"
    product_scope: str = "INTRADAY_PAPER_ONLY"
    trade_date: str = ""
    session_id: str = ""
    final30_hash: str = ""
    fact_packet_hash: str = ""
    signed_verdict_id: str = ""
    signed_verdict_hash: str = ""

    audit_only: bool = True
    non_executing: bool = True
    non_submittable: bool = True
    allowed_to_continue: bool = True
    can_influence_order_decision: bool = False
    can_create_order: bool = False
    can_submit_order: bool = False
    can_call_paper_broker: bool = False
    can_call_broker: bool = False

    validation_summary: dict[str, Any] = field(default_factory=dict)
    blocker_codes: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    next_step: str = DryRunBridgeNextStep.KEEP_OBSERVING.value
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
    broker_payload_schema_present: bool = False
    broker_route_present: bool = False
    broker_method_present: bool = False
    executable_quantity_present: bool = False
    executable_price_present: bool = False
    order_type_present: bool = False

    def __post_init__(self):
        self._force_safety_flags()

    def _force_safety_flags(self):
        self.audit_only = True
        self.non_executing = True
        self.non_submittable = True
        self.allowed_to_continue = True
        self.can_influence_order_decision = False
        self.can_create_order = False
        self.can_submit_order = False
        self.can_call_paper_broker = False
        self.can_call_broker = False
        for flag in DANGEROUS_FLAGS:
            if hasattr(self, flag):
                setattr(self, flag, False)

    def to_dict(self) -> dict[str, Any]:
        self._force_safety_flags()
        return {
            "version": CP15_AGENT_BRIDGE_DRY_RUN_HOOK_VERSION,
            "context_id": self.context_id,
            "generated_at": self.generated_at,
            "mode": self.mode,
            "status": self.status,
            "cp14_envelope_id": self.cp14_envelope_id,
            "cp14_envelope_hash": self.cp14_envelope_hash,
            "cp14_status": self.cp14_status,
            "cp13_veto_id": self.cp13_veto_id,
            "cp13_veto_hash": self.cp13_veto_hash,
            "cp12_recommendation_id": self.cp12_recommendation_id,
            "cp12_recommendation_hash": self.cp12_recommendation_hash,
            "symbol": self.symbol,
            "side": self.side,
            "timeframe": self.timeframe,
            "market": self.market,
            "product_scope": self.product_scope,
            "trade_date": self.trade_date,
            "session_id": self.session_id,
            "final30_hash": self.final30_hash,
            "fact_packet_hash": self.fact_packet_hash,
            "signed_verdict_id": self.signed_verdict_id,
            "signed_verdict_hash": self.signed_verdict_hash,
            "audit_only": True,
            "non_executing": True,
            "non_submittable": True,
            "allowed_to_continue": True,
            "can_influence_order_decision": False,
            "can_create_order": False,
            "can_submit_order": False,
            "can_call_paper_broker": False,
            "can_call_broker": False,
            "validation_summary": dict(self.validation_summary),
            "blocker_codes": list(self.blocker_codes),
            "warnings": list(self.warnings),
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
            "broker_payload_schema_present": False,
            "broker_route_present": False,
            "broker_method_present": False,
            "executable_quantity_present": False,
            "executable_price_present": False,
            "order_type_present": False,
        }


def build_bridge_context(
    policy: PaperclipOrderDryRunBridgePolicy,
    envelope: dict[str, Any] | None = None,
) -> PaperclipOrderDryRunBridgeContext:
    ctx = PaperclipOrderDryRunBridgeContext(
        context_id=f"cp15-context-{uuid.uuid4().hex[:12]}",
        generated_at=datetime.now(timezone.utc).isoformat(),
        mode=policy.mode,
    )

    if policy.is_disabled():
        ctx.status = OrderDryRunBridgeStatus.DISABLED_NOOP.value
        ctx.next_step = DryRunBridgeNextStep.KEEP_OBSERVING.value
        return ctx

    if envelope is None:
        ctx.status = OrderDryRunBridgeStatus.AUDIT_SKIPPED_INSUFFICIENT_PRECONDITIONS.value
        ctx.next_step = DryRunBridgeNextStep.FIX_CP14_EVIDENCE.value
        ctx.blocker_codes = ["missing_cp14_envelope"]
        return ctx

    if not isinstance(envelope, dict):
        ctx.status = OrderDryRunBridgeStatus.AUDIT_SKIPPED_INVALID_ENVELOPE.value
        ctx.next_step = DryRunBridgeNextStep.FIX_CP14_EVIDENCE.value
        ctx.blocker_codes = ["malformed_cp14_envelope"]
        return ctx

    status = str(envelope.get("status", ""))
    envelope_mode = str(envelope.get("mode", ""))
    ready_status = "DRY_RUN_ENVELOPE_READY_FOR_CP15_DESIGN_ONLY"
    if status != ready_status or envelope_mode != "DRY_RUN_ENVELOPE_ONLY":
        ctx.status = OrderDryRunBridgeStatus.AUDIT_SKIPPED_CP14_NOT_READY.value
        ctx.next_step = DryRunBridgeNextStep.FIX_CP14_EVIDENCE.value
        ctx.blocker_codes = [f"cp14_not_ready:status={status},mode={envelope_mode}"]
        return ctx

    unsafe = _find_dangerous(envelope)
    unsafe_structures = _find_forbidden_structures(envelope)
    if unsafe or unsafe_structures:
        ctx.status = OrderDryRunBridgeStatus.AUDIT_SKIPPED_SAFETY.value
        ctx.next_step = DryRunBridgeNextStep.FIX_CP14_EVIDENCE.value
        ctx.blocker_codes = [f"unsafe_flag:{f}" for f in sorted(unsafe)]
        ctx.blocker_codes.extend(f"forbidden_structure:{key}" for key in sorted(unsafe_structures))
        ctx.dangerous_flags = sorted(unsafe)
        return ctx

    required_true = (
        "dry_run_envelope_only", "non_executing", "non_submittable",
        "broker_payload_forbidden", "order_ticket_forbidden",
        "accepted_for_cp15_design_only",
    )
    invalid_markers = [key for key in required_true if envelope.get(key) is not True]
    expected_fields = {
        "market": "NSE_EQUITY",
        "timeframe": "5m",
        "product_scope": "INTRADAY_PAPER_ONLY",
        "side": "BUY",
        "cp13_status": "ACCEPTED_FOR_CP14_DRY_RUN_ENVELOPE_ONLY",
    }
    invalid_fields = [
        key for key, expected in expected_fields.items()
        if envelope.get(key) != expected
    ]
    if invalid_markers or invalid_fields:
        ctx.status = OrderDryRunBridgeStatus.AUDIT_SKIPPED_INVALID_ENVELOPE.value
        ctx.next_step = DryRunBridgeNextStep.FIX_CP14_EVIDENCE.value
        ctx.blocker_codes = [f"invalid_cp14_marker:{key}" for key in invalid_markers]
        ctx.blocker_codes.extend(f"invalid_cp14_field:{key}" for key in invalid_fields)
        return ctx

    cp14_id = str(envelope.get("envelope_id", ""))
    cp14_env_hash = _hash_dict(envelope)

    ctx.cp14_envelope_id = cp14_id
    ctx.cp14_envelope_hash = cp14_env_hash
    ctx.cp14_status = status
    ctx.symbol = str(envelope.get("symbol", ""))
    ctx.side = str(envelope.get("side", "NONE"))
    ctx.timeframe = str(envelope.get("timeframe", "5m"))
    ctx.market = str(envelope.get("market", "NSE_EQUITY"))
    ctx.product_scope = str(envelope.get("product_scope", "INTRADAY_PAPER_ONLY"))
    ctx.trade_date = str(envelope.get("trade_date", ""))
    ctx.session_id = str(envelope.get("session_id", ""))
    ctx.final30_hash = str(envelope.get("final30_hash", ""))
    ctx.fact_packet_hash = str(envelope.get("fact_packet_hash", ""))
    ctx.signed_verdict_id = str(envelope.get("signed_verdict_id", ""))
    ctx.signed_verdict_hash = str(envelope.get("signed_verdict_hash", ""))
    ctx.cp13_veto_id = str(envelope.get("cp13_veto_id", ""))
    ctx.cp13_veto_hash = str(envelope.get("cp13_veto_hash", ""))
    ctx.cp12_recommendation_id = str(envelope.get("cp12_recommendation_id", ""))
    ctx.cp12_recommendation_hash = str(envelope.get("cp12_recommendation_hash", ""))

    binding_blockers: list[str] = []
    if not ctx.session_id:
        binding_blockers.append("missing_session_id")
    if not ctx.final30_hash:
        binding_blockers.append("missing_final30_hash")
    if not ctx.fact_packet_hash:
        binding_blockers.append("missing_fact_packet_hash")
    if not ctx.signed_verdict_id:
        binding_blockers.append("missing_signed_verdict_id")
    if not ctx.signed_verdict_hash:
        binding_blockers.append("missing_signed_verdict_hash")
    if not ctx.cp13_veto_id:
        binding_blockers.append("missing_cp13_veto_binding")
    if not ctx.cp12_recommendation_id:
        binding_blockers.append("missing_cp12_recommendation_binding")
    if not ctx.cp13_veto_hash:
        binding_blockers.append("missing_cp13_veto_hash")
    if not ctx.cp12_recommendation_hash:
        binding_blockers.append("missing_cp12_recommendation_hash")

    evidence_summary = envelope.get("evidence_summary", {})
    if not isinstance(evidence_summary, dict):
        evidence_summary = {}
    final30_symbols = envelope.get("final30_symbols", evidence_summary.get("final30_symbols", []))
    target_symbol = str(evidence_summary.get("target_symbol", ctx.symbol))
    if not isinstance(final30_symbols, list) or not final30_symbols:
        binding_blockers.append("missing_final30_symbols")
    elif ctx.symbol not in final30_symbols or target_symbol != ctx.symbol:
        binding_blockers.append("symbol_not_in_final30")

    binding_values = {
        "fact_packet_hash": (ctx.fact_packet_hash, ctx.final30_hash),
        "cp13_veto_hash": (ctx.cp13_veto_hash, ctx.final30_hash),
        "cp12_recommendation_hash": (ctx.cp12_recommendation_hash, ctx.final30_hash),
        "evidence_final30_hash": (str(evidence_summary.get("final30_hash", ctx.final30_hash)), ctx.final30_hash),
        "evidence_fact_packet_hash": (str(evidence_summary.get("fact_packet_hash", ctx.fact_packet_hash)), ctx.fact_packet_hash),
        "evidence_session_id": (str(evidence_summary.get("session_id", ctx.session_id)), ctx.session_id),
        "evidence_signed_verdict_id": (str(evidence_summary.get("signed_verdict_id", ctx.signed_verdict_id)), ctx.signed_verdict_id),
        "evidence_signed_verdict_hash": (str(evidence_summary.get("signed_verdict_hash", ctx.signed_verdict_hash)), ctx.signed_verdict_hash),
        "evidence_cp13_veto_id": (str(evidence_summary.get("cp13_veto_id", ctx.cp13_veto_id)), ctx.cp13_veto_id),
        "evidence_cp12_recommendation_id": (str(evidence_summary.get("cp12_recommendation_id", ctx.cp12_recommendation_id)), ctx.cp12_recommendation_id),
    }
    binding_blockers.extend(
        f"binding_mismatch:{name}"
        for name, (actual, expected) in binding_values.items()
        if actual != expected
    )

    if binding_blockers:
        ctx.status = OrderDryRunBridgeStatus.AUDIT_SKIPPED_INSUFFICIENT_PRECONDITIONS.value
        ctx.next_step = DryRunBridgeNextStep.FIX_CP14_EVIDENCE.value
        ctx.blocker_codes = binding_blockers
        ctx.validation_summary = {"bindings_missing": binding_blockers}
        return ctx

    ctx.status = OrderDryRunBridgeStatus.AUDIT_ATTACHED_DRY_RUN_CONTEXT_ONLY.value
    ctx.next_step = DryRunBridgeNextStep.REQUEST_CP16_TEST_ONLY_PAPER_EXECUTION_ADAPTER_DESIGN.value
    ctx.validation_summary = {
        "cp14_status_valid": True,
        "bindings_valid": True,
        "no_dangerous_flags": True,
        "non_executing": bool(envelope.get("non_executing", True)),
        "non_submittable": bool(envelope.get("non_submittable", True)),
    }
    return ctx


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
        "broker_payload", "order_ticket", "order_type", "executable_quantity",
        "executable_price", "paper_broker", "submit", "route", "broker_route",
        "broker_method",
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


def _hash_dict(data: dict[str, Any]) -> str:
    raw = json.dumps(data, sort_keys=True, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]
