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
    PaperExecutionAdapterNextStep,
)


def _hash_dict(data: dict[str, Any]) -> str:
    import hashlib
    import json
    raw = json.dumps(data, sort_keys=True, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


@dataclass
class PaperclipPaperExecutionAdapterContract:
    contract_id: str = ""
    generated_at: str = ""
    mode: str = PaperExecutionAdapterMode.DISABLED.value
    status: str = PaperExecutionAdapterStatus.DISABLED_NOOP.value

    cp15_bridge_context_id: str = ""
    cp15_bridge_audit_id: str = ""
    cp15_bridge_context_hash: str = ""
    cp15_bridge_audit_hash: str = ""
    cp14_envelope_id: str = ""
    cp14_envelope_hash: str = ""
    cp13_veto_id: str = ""
    cp13_veto_hash: str = ""
    cp12_recommendation_id: str = ""
    cp12_recommendation_hash: str = ""
    symbol: str = ""
    side: str = "NONE"
    market: str = "NSE_EQUITY"
    timeframe: str = "5m"
    product_scope: str = "INTRADAY_PAPER_ONLY"
    trade_date: str = ""
    session_id: str = ""
    final30_hash: str = ""
    fact_packet_hash: str = ""
    signed_verdict_id: str = ""
    signed_verdict_hash: str = ""

    null_adapter_only: bool = True
    fixture_only: bool = True
    non_executing: bool = True
    non_submittable: bool = True
    cannot_create_order: bool = True
    cannot_submit_order: bool = True
    cannot_call_paper_broker: bool = True
    cannot_call_broker: bool = True
    cannot_call_dhan: bool = True

    validation_summary: dict[str, Any] = field(default_factory=dict)
    blocker_codes: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    next_step: str = PaperExecutionAdapterNextStep.KEEP_OBSERVING.value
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
        self.null_adapter_only = True
        self.fixture_only = True
        self.non_executing = True
        self.non_submittable = True
        self.cannot_create_order = True
        self.cannot_submit_order = True
        self.cannot_call_paper_broker = True
        self.cannot_call_broker = True
        self.cannot_call_dhan = True
        for flag in DANGEROUS_FLAGS:
            if hasattr(self, flag):
                setattr(self, flag, False)

    def to_dict(self) -> dict[str, Any]:
        self._force_safety_flags()
        return {
            "version": CP16_PAPER_EXECUTION_ADAPTER_VERSION,
            "contract_id": self.contract_id,
            "generated_at": self.generated_at,
            "mode": self.mode,
            "status": self.status,
            "cp15_bridge_context_id": self.cp15_bridge_context_id,
            "cp15_bridge_audit_id": self.cp15_bridge_audit_id,
            "cp15_bridge_context_hash": self.cp15_bridge_context_hash,
            "cp15_bridge_audit_hash": self.cp15_bridge_audit_hash,
            "cp14_envelope_id": self.cp14_envelope_id,
            "cp14_envelope_hash": self.cp14_envelope_hash,
            "cp13_veto_id": self.cp13_veto_id,
            "cp13_veto_hash": self.cp13_veto_hash,
            "cp12_recommendation_id": self.cp12_recommendation_id,
            "cp12_recommendation_hash": self.cp12_recommendation_hash,
            "symbol": self.symbol,
            "side": self.side,
            "market": self.market,
            "timeframe": self.timeframe,
            "product_scope": self.product_scope,
            "trade_date": self.trade_date,
            "session_id": self.session_id,
            "final30_hash": self.final30_hash,
            "fact_packet_hash": self.fact_packet_hash,
            "signed_verdict_id": self.signed_verdict_id,
            "signed_verdict_hash": self.signed_verdict_hash,
            "null_adapter_only": True,
            "fixture_only": True,
            "non_executing": True,
            "non_submittable": True,
            "cannot_create_order": True,
            "cannot_submit_order": True,
            "cannot_call_paper_broker": True,
            "cannot_call_broker": True,
            "cannot_call_dhan": True,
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
        }


def build_adapter_contract(
    policy: PaperclipPaperExecutionAdapterPolicy,
    cp15_context: dict[str, Any] | None = None,
    cp15_audit: dict[str, Any] | None = None,
    cp14_envelope: dict[str, Any] | None = None,
    *,
    cp15_package_present: bool = True,
) -> PaperclipPaperExecutionAdapterContract:
    contract = PaperclipPaperExecutionAdapterContract(
        contract_id=f"cp16-contract-{uuid.uuid4().hex[:12]}",
        generated_at=datetime.now(timezone.utc).isoformat(),
        mode=policy.mode,
    )

    if policy.is_disabled():
        contract.status = PaperExecutionAdapterStatus.DISABLED_NOOP.value
        contract.next_step = PaperExecutionAdapterNextStep.KEEP_OBSERVING.value
        return contract

    policy_blockers = policy.validate()
    if policy_blockers:
        contract.status = (
            PaperExecutionAdapterStatus.BLOCKED_UNSAFE_EXECUTION_REQUEST.value
        )
        contract.next_step = PaperExecutionAdapterNextStep.FIX_PRECONDITIONS.value
        contract.blocker_codes = policy_blockers
        return contract

    missing: list[str] = []
    if cp15_context is None:
        missing.append("missing_cp15_bridge_context")
    if cp15_audit is None:
        missing.append("missing_cp15_bridge_audit")
    if cp14_envelope is None:
        missing.append("missing_cp14_envelope")
    if not cp15_package_present:
        missing.append("missing_cp15_bridge_package")
    if missing:
        contract.status = (
            PaperExecutionAdapterStatus.BLOCKED_INSUFFICIENT_PRECONDITIONS.value
        )
        contract.next_step = PaperExecutionAdapterNextStep.FIX_PRECONDITIONS.value
        contract.blocker_codes = missing
        return contract

    ctx_status = str(cp15_context.get("status", ""))
    ctx_mode = str(cp15_context.get("mode", ""))
    audit_outcome = str(cp15_audit.get("outcome", ""))
    attached_status = "AUDIT_ATTACHED_DRY_RUN_CONTEXT_ONLY"
    if (
        ctx_mode != "AUDIT_ONLY"
        or ctx_status != attached_status
        or audit_outcome != attached_status
    ):
        contract.status = (
            PaperExecutionAdapterStatus.BLOCKED_INVALID_CP15_AUDIT.value
        )
        contract.next_step = PaperExecutionAdapterNextStep.FIX_PRECONDITIONS.value
        contract.blocker_codes = [
            f"cp15_not_attached_audit_only:ctx_status={ctx_status},"
            f"ctx_mode={ctx_mode},audit_outcome={audit_outcome}"
        ]
        return contract

    cp15_audit_only = bool(cp15_context.get("audit_only", False))
    cp15_allowed = bool(cp15_context.get("allowed_to_continue", False))
    audit_only = bool(cp15_audit.get("audit_only", False))
    audit_allowed = bool(cp15_audit.get("allowed_to_continue", False))
    cp15_can_influence = bool(
        cp15_context.get("can_influence_order_decision", False)
    )
    cp15_can_create = bool(cp15_context.get("can_create_order", False))
    cp15_can_submit = bool(cp15_context.get("can_submit_order", False))
    cp15_can_call_pb = bool(cp15_context.get("can_call_paper_broker", False))
    cp15_can_call_broker = bool(cp15_context.get("can_call_broker", False))

    invalid_req = []
    if not cp15_audit_only:
        invalid_req.append("cp15_audit_only_false")
    if not cp15_allowed:
        invalid_req.append("cp15_allowed_to_continue_false")
    if not audit_only:
        invalid_req.append("cp15_audit_audit_only_false")
    if not audit_allowed:
        invalid_req.append("cp15_audit_allowed_to_continue_false")
    if cp15_can_influence:
        invalid_req.append("cp15_can_influence_order_decision_true")
    if cp15_can_create:
        invalid_req.append("cp15_can_create_order_true")
    if cp15_can_submit:
        invalid_req.append("cp15_can_submit_order_true")
    if cp15_can_call_pb:
        invalid_req.append("cp15_can_call_paper_broker_true")
    if cp15_can_call_broker:
        invalid_req.append("cp15_can_call_broker_true")

    cp15_dangerous = _find_dangerous(cp15_context)
    cp15_forbidden = _find_forbidden_structures(cp15_context)
    cp15_audit_dangerous = _find_dangerous(cp15_audit)
    cp15_audit_forbidden = _find_forbidden_structures(cp15_audit)
    cp14_dangerous = _find_dangerous(cp14_envelope)
    cp14_forbidden = _find_forbidden_structures(cp14_envelope)
    combined_dangerous = cp15_dangerous | cp15_audit_dangerous | cp14_dangerous
    combined_forbidden = cp15_forbidden | cp15_audit_forbidden | cp14_forbidden
    if combined_dangerous or combined_forbidden:
        contract.status = (
            PaperExecutionAdapterStatus.BLOCKED_UNSAFE_EXECUTION_REQUEST.value
        )
        contract.next_step = PaperExecutionAdapterNextStep.FIX_PRECONDITIONS.value
        contract.blocker_codes = [f"unsafe_flag:{f}" for f in sorted(combined_dangerous)]
        contract.blocker_codes.extend(
            f"forbidden_structure:{key}" for key in sorted(combined_forbidden)
        )
        contract.blocker_codes.extend(invalid_req)
        contract.dangerous_flags = sorted(combined_dangerous)
        return contract

    if invalid_req:
        contract.status = (
            PaperExecutionAdapterStatus.BLOCKED_UNSAFE_EXECUTION_REQUEST.value
        )
        contract.next_step = PaperExecutionAdapterNextStep.FIX_PRECONDITIONS.value
        contract.blocker_codes = invalid_req
        return contract

    cp14_id = str(cp14_envelope.get("envelope_id", ""))
    cp14_status = str(cp14_envelope.get("status", ""))
    cp14_mode = str(cp14_envelope.get("mode", ""))
    ready_status = "DRY_RUN_ENVELOPE_READY_FOR_CP15_DESIGN_ONLY"
    if cp14_status != ready_status or cp14_mode != "DRY_RUN_ENVELOPE_ONLY":
        contract.status = (
            PaperExecutionAdapterStatus.BLOCKED_INVALID_CP14_CHAIN.value
        )
        contract.next_step = PaperExecutionAdapterNextStep.FIX_PRECONDITIONS.value
        contract.blocker_codes = [
            f"cp14_not_ready:status={cp14_status},mode={cp14_mode}"
        ]
        return contract

    cp14_safety_markers = {
        "dry_run_envelope_only": True,
        "non_executing": True,
        "non_submittable": True,
        "accepted_for_cp15_design_only": True,
        "broker_payload_forbidden": True,
        "order_ticket_forbidden": True,
    }
    marker_blockers = [
        f"invalid_cp14_marker:{key}"
        for key, expected in cp14_safety_markers.items()
        if cp14_envelope.get(key) is not expected
    ]
    if cp14_envelope.get("cp13_status") != "ACCEPTED_FOR_CP14_DRY_RUN_ENVELOPE_ONLY":
        marker_blockers.append("cp13_not_accepted_for_cp14")
    if marker_blockers:
        contract.status = PaperExecutionAdapterStatus.BLOCKED_INVALID_CP14_CHAIN.value
        contract.next_step = PaperExecutionAdapterNextStep.FIX_PRECONDITIONS.value
        contract.blocker_codes = marker_blockers
        return contract

    contract.cp15_bridge_context_id = str(
        cp15_context.get("context_id", "")
    )
    contract.cp15_bridge_audit_id = str(cp15_audit.get("audit_id", ""))
    contract.cp15_bridge_context_hash = _hash_dict(cp15_context)
    contract.cp15_bridge_audit_hash = _hash_dict(cp15_audit)
    contract.cp14_envelope_id = cp14_id
    contract.cp14_envelope_hash = _hash_dict(cp14_envelope)
    contract.symbol = str(cp14_envelope.get("symbol", ""))
    contract.side = str(cp14_envelope.get("side", "NONE"))
    contract.timeframe = str(cp14_envelope.get("timeframe", "5m"))
    contract.market = str(cp14_envelope.get("market", "NSE_EQUITY"))
    contract.product_scope = str(
        cp14_envelope.get("product_scope", "INTRADAY_PAPER_ONLY")
    )
    contract.trade_date = str(cp14_envelope.get("trade_date", ""))
    contract.session_id = str(cp14_envelope.get("session_id", ""))
    contract.final30_hash = str(cp14_envelope.get("final30_hash", ""))
    contract.fact_packet_hash = str(cp14_envelope.get("fact_packet_hash", ""))
    contract.signed_verdict_id = str(
        cp14_envelope.get("signed_verdict_id", "")
    )
    contract.signed_verdict_hash = str(
        cp14_envelope.get("signed_verdict_hash", "")
    )
    contract.cp13_veto_id = str(cp14_envelope.get("cp13_veto_id", ""))
    contract.cp13_veto_hash = str(cp14_envelope.get("cp13_veto_hash", ""))
    contract.cp12_recommendation_id = str(
        cp14_envelope.get("cp12_recommendation_id", "")
    )
    contract.cp12_recommendation_hash = str(
        cp14_envelope.get("cp12_recommendation_hash", "")
    )

    binding_blockers: list[str] = []
    expected_bindings = {
        "cp15_bridge_context_id": contract.cp15_bridge_context_id,
        "cp15_bridge_audit_id": contract.cp15_bridge_audit_id,
        "cp14_envelope_id": contract.cp14_envelope_id,
        "cp13_veto_id": contract.cp13_veto_id,
        "cp13_veto_hash": contract.cp13_veto_hash,
        "cp12_recommendation_id": contract.cp12_recommendation_id,
        "cp12_recommendation_hash": contract.cp12_recommendation_hash,
        "session_id": contract.session_id,
        "final30_hash": contract.final30_hash,
        "fact_packet_hash": contract.fact_packet_hash,
        "signed_verdict_id": contract.signed_verdict_id,
        "signed_verdict_hash": contract.signed_verdict_hash,
    }
    for name, value in expected_bindings.items():
        if not value:
            binding_blockers.append(f"missing_{name}")

    if binding_blockers:
        contract.status = (
            PaperExecutionAdapterStatus.BLOCKED_INSUFFICIENT_PRECONDITIONS.value
        )
        contract.next_step = PaperExecutionAdapterNextStep.FIX_PRECONDITIONS.value
        contract.blocker_codes = binding_blockers
        contract.validation_summary = {"bindings_missing": binding_blockers}
        return contract

    evidence_summary = cp14_envelope.get("evidence_summary", {})
    if not isinstance(evidence_summary, dict):
        evidence_summary = {}
    final30_symbols = cp14_envelope.get(
        "final30_symbols",
        evidence_summary.get("final30_symbols", []),
    )
    target_symbol = str(
        evidence_summary.get("target_symbol", contract.symbol)
    )
    if not isinstance(final30_symbols, list) or not final30_symbols:
        binding_blockers.append("missing_final30_symbols")
    elif contract.symbol not in final30_symbols or target_symbol != contract.symbol:
        binding_blockers.append("symbol_not_in_final30")

    evidence_bindings = {
        "final30_hash": contract.final30_hash,
        "fact_packet_hash": contract.fact_packet_hash,
        "session_id": contract.session_id,
        "signed_verdict_id": contract.signed_verdict_id,
        "signed_verdict_hash": contract.signed_verdict_hash,
    }
    for name, expected in evidence_bindings.items():
        if str(evidence_summary.get(name, "")) != expected:
            binding_blockers.append(f"{name}_mismatch")

    cp15_bindings = {
        "cp14_envelope_id": contract.cp14_envelope_id,
        "session_id": contract.session_id,
        "final30_hash": contract.final30_hash,
        "fact_packet_hash": contract.fact_packet_hash,
        "signed_verdict_id": contract.signed_verdict_id,
        "signed_verdict_hash": contract.signed_verdict_hash,
        "cp13_veto_id": contract.cp13_veto_id,
        "cp13_veto_hash": contract.cp13_veto_hash,
        "cp12_recommendation_id": contract.cp12_recommendation_id,
        "cp12_recommendation_hash": contract.cp12_recommendation_hash,
    }
    for name, expected in cp15_bindings.items():
        if str(cp15_context.get(name, "")) != expected:
            binding_blockers.append(f"cp15_{name}_mismatch")

    if binding_blockers:
        contract.status = (
            PaperExecutionAdapterStatus.BLOCKED_INSUFFICIENT_PRECONDITIONS.value
        )
        contract.next_step = PaperExecutionAdapterNextStep.FIX_PRECONDITIONS.value
        contract.blocker_codes = binding_blockers
        contract.validation_summary = {"bindings_missing": binding_blockers}
        return contract

    valid_markets = {"NSE_EQUITY", "NSE_FNO", "BSE_EQUITY"}
    valid_timeframes = {"1m", "3m", "5m", "10m", "15m", "30m", "1h", "4h", "1d"}
    valid_product_scopes = {"INTRADAY_PAPER_ONLY", "SWING_PAPER_ONLY"}
    valid_sides = {"BUY", "SELL"}
    domain_blockers: list[str] = []
    if contract.market not in valid_markets:
        domain_blockers.append(f"invalid_market:{contract.market}")
    if contract.timeframe not in valid_timeframes:
        domain_blockers.append(f"invalid_timeframe:{contract.timeframe}")
    if contract.product_scope not in valid_product_scopes:
        domain_blockers.append(f"invalid_product_scope:{contract.product_scope}")
    if contract.side not in valid_sides:
        domain_blockers.append(f"invalid_side:{contract.side}")
    if domain_blockers:
        contract.status = (
            PaperExecutionAdapterStatus.BLOCKED_INSUFFICIENT_PRECONDITIONS.value
        )
        contract.next_step = PaperExecutionAdapterNextStep.FIX_PRECONDITIONS.value
        contract.blocker_codes = domain_blockers
        return contract

    contract.status = (
        PaperExecutionAdapterStatus.NULL_ADAPTER_READY_FOR_CP17_FIXTURE_REHEARSAL_ONLY.value
    )
    contract.next_step = (
        PaperExecutionAdapterNextStep.REQUEST_CP17_FIXTURE_ONLY_EXECUTION_REHEARSAL.value
    )
    contract.validation_summary = {
        "cp15_audit_valid": True,
        "cp15_bindings_valid": True,
        "cp14_chain_valid": True,
        "no_dangerous_flags": True,
        "domain_valid": True,
        "non_executing": True,
        "non_submittable": True,
        "null_adapter_only": True,
        "fixture_only": True,
    }
    return contract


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
