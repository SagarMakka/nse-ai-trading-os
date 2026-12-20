from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from app.paperclip_paper_execution_rehearsal_policy import (
    CP17_PAPER_EXECUTION_REHEARSAL_VERSION,
    DANGEROUS_FLAGS,
    PaperExecutionRehearsalMode,
    PaperExecutionRehearsalStatus,
    PaperExecutionRehearsalNextStep,
)


def hash_dict(data: dict[str, Any]) -> str:
    import hashlib
    import json
    raw = json.dumps(data, sort_keys=True, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


@dataclass
class PaperclipPaperExecutionRehearsalContract:
    contract_id: str = ""
    generated_at: str = ""
    mode: str = PaperExecutionRehearsalMode.DISABLED.value
    status: str = PaperExecutionRehearsalStatus.DISABLED_NOOP.value

    cp16_preview_id: str = ""
    cp16_preview_hash: str = ""
    cp16_contract_id: str = ""
    cp16_contract_hash: str = ""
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

    non_executing: bool = True
    non_submittable: bool = True
    audit_only: bool = True
    fixture_only: bool = True
    cannot_create_order: bool = True
    cannot_submit_order: bool = True
    cannot_call_paper_broker: bool = True
    cannot_call_broker: bool = True
    cannot_call_dhan: bool = True
    cannot_call_provider: bool = True
    broker_payload_created: bool = False
    order_ticket_created: bool = False
    executable_quantity_created: bool = False
    executable_price_created: bool = False
    order_type_created: bool = False

    validation_summary: dict[str, Any] = field(default_factory=dict)
    blocker_codes: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    next_step: str = PaperExecutionRehearsalNextStep.KEEP_OBSERVING.value
    dangerous_flags: list[str] = field(default_factory=list)
    forbidden_structures: list[str] = field(default_factory=list)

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
    session_loop_wired_local: bool = False
    agent_bridge_execution_enabled: bool = False
    agent_bridge_default_behavior_changed: bool = False
    broker_path_modified: bool = False
    broker_path_reached: bool = False
    broker_payload_created_flag: bool = False
    broker_payload_allowed: bool = False
    broker_payload_submittable: bool = False
    order_ticket_created_flag: bool = False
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
        self.non_executing = True
        self.non_submittable = True
        self.audit_only = True
        self.fixture_only = True
        self.cannot_create_order = True
        self.cannot_submit_order = True
        self.cannot_call_paper_broker = True
        self.cannot_call_broker = True
        self.cannot_call_dhan = True
        self.cannot_call_provider = True
        self.broker_payload_created = False
        self.order_ticket_created = False
        self.executable_quantity_created = False
        self.executable_price_created = False
        self.order_type_created = False
        for flag in DANGEROUS_FLAGS:
            if hasattr(self, flag):
                setattr(self, flag, False)

    def to_dict(self) -> dict[str, Any]:
        self._force_safety_flags()
        return {
            "version": CP17_PAPER_EXECUTION_REHEARSAL_VERSION,
            "contract_id": self.contract_id,
            "generated_at": self.generated_at,
            "mode": self.mode,
            "status": self.status,
            "cp16_preview_id": self.cp16_preview_id,
            "cp16_preview_hash": self.cp16_preview_hash,
            "cp16_contract_id": self.cp16_contract_id,
            "cp16_contract_hash": self.cp16_contract_hash,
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
            "non_executing": True,
            "non_submittable": True,
            "audit_only": True,
            "fixture_only": True,
            "cannot_create_order": True,
            "cannot_submit_order": True,
            "cannot_call_paper_broker": True,
            "cannot_call_broker": True,
            "cannot_call_dhan": True,
            "cannot_call_provider": True,
            "broker_payload_created": False,
            "order_ticket_created": False,
            "executable_quantity_created": False,
            "executable_price_created": False,
            "order_type_created": False,
            "validation_summary": dict(self.validation_summary),
            "blocker_codes": list(self.blocker_codes),
            "warnings": list(self.warnings),
            "next_step": self.next_step,
            "dangerous_flags": list(self.dangerous_flags),
            "forbidden_structures": list(self.forbidden_structures),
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


def build_rehearsal_contract(
    policy: PaperclipPaperExecutionRehearsalPolicy,
    cp16_preview: dict[str, Any] | None = None,
    cp16_contract: dict[str, Any] | None = None,
    cp15_context: dict[str, Any] | None = None,
    cp15_audit: dict[str, Any] | None = None,
    cp15_package: dict[str, Any] | None = None,
    cp14_envelope: dict[str, Any] | None = None,
    cp13_veto: dict[str, Any] | None = None,
    cp12_recommendation: dict[str, Any] | None = None,
    *,
    cp15_package_present: bool = True,
) -> PaperclipPaperExecutionRehearsalContract:
    contract = PaperclipPaperExecutionRehearsalContract(
        contract_id=f"cp17-rehearsal-{uuid.uuid4().hex[:12]}",
        generated_at=datetime.now(timezone.utc).isoformat(),
        mode=policy.mode,
    )

    if policy.is_disabled():
        contract.status = PaperExecutionRehearsalStatus.DISABLED_NOOP.value
        contract.next_step = PaperExecutionRehearsalNextStep.KEEP_OBSERVING.value
        return contract

    if not policy.is_fixture_rehearsal():
        contract.status = PaperExecutionRehearsalStatus.REHEARSAL_BLOCKED_INVALID_MODE.value
        contract.next_step = PaperExecutionRehearsalNextStep.FIX_PRECONDITIONS.value
        contract.blocker_codes = [f"invalid_mode:{policy.mode}"]
        return contract

    missing: list[str] = []
    if cp16_preview is None:
        missing.append("missing_cp16_preview")
    if cp16_contract is None:
        missing.append("missing_cp16_contract")
    if cp15_context is None:
        missing.append("missing_cp15_context")
    if cp15_audit is None:
        missing.append("missing_cp15_audit")
    if not cp15_package_present or cp15_package is None:
        missing.append("missing_cp15_package")
    if cp14_envelope is None:
        missing.append("missing_cp14_envelope")
    if cp13_veto is None:
        missing.append("missing_cp13_veto")
    if cp12_recommendation is None:
        missing.append("missing_cp12_recommendation")

    if missing:
        code_map = {
            "missing_cp16_preview": PaperExecutionRehearsalStatus.REHEARSAL_BLOCKED_MISSING_CP16_PREVIEW,
            "missing_cp16_contract": PaperExecutionRehearsalStatus.REHEARSAL_BLOCKED_MISSING_CP16_PREVIEW,
            "missing_cp15_context": PaperExecutionRehearsalStatus.REHEARSAL_BLOCKED_MISSING_CP15_AUDIT,
            "missing_cp15_audit": PaperExecutionRehearsalStatus.REHEARSAL_BLOCKED_MISSING_CP15_AUDIT,
            "missing_cp15_package": PaperExecutionRehearsalStatus.REHEARSAL_BLOCKED_MISSING_CP15_AUDIT,
            "missing_cp14_envelope": PaperExecutionRehearsalStatus.REHEARSAL_BLOCKED_MISSING_CP14_ENVELOPE,
            "missing_cp13_veto": PaperExecutionRehearsalStatus.REHEARSAL_BLOCKED_MISSING_CP13_VETO,
            "missing_cp12_recommendation": PaperExecutionRehearsalStatus.REHEARSAL_BLOCKED_MISSING_CP12_RECOMMENDATION,
        }
        first_missing = missing[0]
        contract.status = code_map.get(first_missing, PaperExecutionRehearsalStatus.REHEARSAL_BLOCKED_MISSING_CP16_PREVIEW).value
        contract.next_step = PaperExecutionRehearsalNextStep.FIX_PRECONDITIONS.value
        contract.blocker_codes = missing
        return contract

    unsafe = _validate_cp16_preview(cp16_preview, cp16_contract, contract)
    if unsafe[0]:
        return _blocked_unsafe_cp16(contract, unsafe[1])

    unsafe = _validate_cp15_audit(cp15_context, cp15_audit, cp15_package, contract)
    if unsafe[0]:
        return _blocked_unsafe_cp15(contract, unsafe[1])

    unsafe = _validate_cp14_envelope(cp14_envelope, contract)
    if unsafe[0]:
        return _blocked_unsafe_cp14(contract, unsafe[1])

    unsafe = _validate_cp13_veto(cp13_veto, contract)
    if unsafe[0]:
        return _blocked_unsafe_cp13(contract, unsafe[1])

    unsafe = _validate_cp12_recommendation(cp12_recommendation, contract)
    if unsafe[0]:
        return _blocked_unsafe_cp12(contract, unsafe[1])

    combined_dangerous = (
        _find_dangerous(cp16_preview)
        | _find_dangerous(cp16_contract)
        | _find_dangerous(cp15_context)
        | _find_dangerous(cp15_audit)
        | _find_dangerous(cp15_package)
        | _find_dangerous(cp14_envelope)
        | _find_dangerous(cp13_veto or {})
        | _find_dangerous(cp12_recommendation or {})
    )
    combined_forbidden = (
        _find_forbidden_structures(cp16_preview)
        | _find_forbidden_structures(cp16_contract)
        | _find_forbidden_structures(cp15_context)
        | _find_forbidden_structures(cp15_audit)
        | _find_forbidden_structures(cp15_package)
        | _find_forbidden_structures(cp14_envelope)
        | _find_forbidden_structures(cp13_veto or {})
        | _find_forbidden_structures(cp12_recommendation or {})
    )
    if combined_dangerous:
        contract.status = PaperExecutionRehearsalStatus.REHEARSAL_BLOCKED_DANGEROUS_EXECUTION_FIELD.value
        contract.next_step = PaperExecutionRehearsalNextStep.FIX_PRECONDITIONS.value
        contract.blocker_codes = [f"unsafe_flag:{f}" for f in sorted(combined_dangerous)]
        contract.dangerous_flags = sorted(combined_dangerous)
        return contract
    if combined_forbidden:
        contract.status = PaperExecutionRehearsalStatus.REHEARSAL_BLOCKED_DANGEROUS_EXECUTION_FIELD.value
        contract.next_step = PaperExecutionRehearsalNextStep.FIX_PRECONDITIONS.value
        contract.blocker_codes = [f"forbidden_structure:{f}" for f in sorted(combined_forbidden)]
        contract.forbidden_structures = sorted(combined_forbidden)
        return contract

    cp16_preview_status = str(cp16_preview.get("status", ""))
    ready_status = "PREVIEW_READY_FOR_CP17_FIXTURE_REHEARSAL_ONLY"
    if cp16_preview_status != ready_status:
        contract.status = PaperExecutionRehearsalStatus.REHEARSAL_BLOCKED_UNSAFE_CP16_PREVIEW.value
        contract.next_step = PaperExecutionRehearsalNextStep.FIX_PRECONDITIONS.value
        contract.blocker_codes = [f"cp16_not_ready:status={cp16_preview_status}"]
        return contract

    contract.cp16_preview_id = str(cp16_preview.get("preview_id", ""))
    contract.cp16_preview_hash = hash_dict(cp16_preview)
    contract.cp16_contract_id = str(cp16_contract.get("contract_id", ""))
    contract.cp16_contract_hash = hash_dict(cp16_contract)

    ctx_status = str(cp15_context.get("status", ""))
    ctx_mode = str(cp15_context.get("mode", ""))
    audit_outcome = str(cp15_audit.get("outcome", ""))
    attached_status = "AUDIT_ATTACHED_DRY_RUN_CONTEXT_ONLY"
    if (
        ctx_mode != "AUDIT_ONLY"
        or ctx_status != attached_status
        or audit_outcome != attached_status
    ):
        contract.status = PaperExecutionRehearsalStatus.REHEARSAL_BLOCKED_UNSAFE_CP15_AUDIT.value
        contract.next_step = PaperExecutionRehearsalNextStep.FIX_PRECONDITIONS.value
        contract.blocker_codes = [
            f"cp15_not_attached_audit_only:ctx_status={ctx_status},"
            f"ctx_mode={ctx_mode},audit_outcome={audit_outcome}"
        ]
        return contract

    cp15_audit_only = bool(cp15_context.get("audit_only", False))
    cp15_allowed = bool(cp15_context.get("allowed_to_continue", False))
    audit_only_bool = bool(cp15_audit.get("audit_only", False))
    audit_allowed = bool(cp15_audit.get("allowed_to_continue", False))
    cp15_can_influence = bool(cp15_context.get("can_influence_order_decision", False))
    cp15_can_create = bool(cp15_context.get("can_create_order", False))
    cp15_can_submit = bool(cp15_context.get("can_submit_order", False))
    cp15_can_call_pb = bool(cp15_context.get("can_call_paper_broker", False))
    cp15_can_call_broker_val = bool(cp15_context.get("can_call_broker", False))
    cp15_audit_can_influence = bool(cp15_audit.get("can_influence_order_decision", False))
    cp15_audit_can_create = bool(cp15_audit.get("can_create_order", False))
    cp15_audit_can_submit = bool(cp15_audit.get("can_submit_order", False))
    cp15_audit_can_call_pb = bool(cp15_audit.get("can_call_paper_broker", False))
    cp15_audit_can_call_broker_val = bool(cp15_audit.get("can_call_broker", False))

    invalid_req = []
    if not cp15_audit_only:
        invalid_req.append("cp15_context_audit_only_false")
    if not cp15_allowed:
        invalid_req.append("cp15_context_allowed_to_continue_false")
    if not audit_only_bool:
        invalid_req.append("cp15_audit_audit_only_false")
    if not audit_allowed:
        invalid_req.append("cp15_audit_allowed_to_continue_false")
    if cp15_can_influence:
        invalid_req.append("cp15_context_can_influence_order_decision_true")
    if cp15_can_create:
        invalid_req.append("cp15_context_can_create_order_true")
    if cp15_can_submit:
        invalid_req.append("cp15_context_can_submit_order_true")
    if cp15_can_call_pb:
        invalid_req.append("cp15_context_can_call_paper_broker_true")
    if cp15_can_call_broker_val:
        invalid_req.append("cp15_context_can_call_broker_true")
    if cp15_audit_can_influence:
        invalid_req.append("cp15_audit_can_influence_order_decision_true")
    if cp15_audit_can_create:
        invalid_req.append("cp15_audit_can_create_order_true")
    if cp15_audit_can_submit:
        invalid_req.append("cp15_audit_can_submit_order_true")
    if cp15_audit_can_call_pb:
        invalid_req.append("cp15_audit_can_call_paper_broker_true")
    if cp15_audit_can_call_broker_val:
        invalid_req.append("cp15_audit_can_call_broker_true")

    if invalid_req:
        contract.status = PaperExecutionRehearsalStatus.REHEARSAL_BLOCKED_UNSAFE_CP15_AUDIT.value
        contract.next_step = PaperExecutionRehearsalNextStep.FIX_PRECONDITIONS.value
        contract.blocker_codes = invalid_req
        return contract

    contract.cp15_bridge_context_id = str(cp15_context.get("context_id", ""))
    contract.cp15_bridge_audit_id = str(cp15_audit.get("audit_id", ""))
    contract.cp15_bridge_context_hash = hash_dict(cp15_context)
    contract.cp15_bridge_audit_hash = hash_dict(cp15_audit)

    cp14_status = str(cp14_envelope.get("status", ""))
    cp14_mode = str(cp14_envelope.get("mode", ""))
    ready_cp14 = "DRY_RUN_ENVELOPE_READY_FOR_CP15_DESIGN_ONLY"
    if cp14_status != ready_cp14 or cp14_mode != "DRY_RUN_ENVELOPE_ONLY":
        contract.status = PaperExecutionRehearsalStatus.REHEARSAL_BLOCKED_UNSAFE_CP14_ENVELOPE.value
        contract.next_step = PaperExecutionRehearsalNextStep.FIX_PRECONDITIONS.value
        contract.blocker_codes = [f"cp14_not_ready:status={cp14_status},mode={cp14_mode}"]
        return contract

    cp14_safety = {
        "dry_run_envelope_only": True,
        "non_executing": True,
        "non_submittable": True,
        "accepted_for_cp15_design_only": True,
        "broker_payload_forbidden": True,
        "order_ticket_forbidden": True,
    }
    marker_blockers = [
        f"invalid_cp14_marker:{key}"
        for key, expected in cp14_safety.items()
        if cp14_envelope.get(key) is not expected
    ]
    if cp14_envelope.get("executable_quantity") is not None:
        marker_blockers.append("cp14_has_executable_quantity")
    if cp14_envelope.get("executable_price") is not None:
        marker_blockers.append("cp14_has_executable_price")
    if cp14_envelope.get("order_type") is not None:
        marker_blockers.append("cp14_has_order_type")

    if marker_blockers:
        contract.status = PaperExecutionRehearsalStatus.REHEARSAL_BLOCKED_UNSAFE_CP14_ENVELOPE.value
        contract.next_step = PaperExecutionRehearsalNextStep.FIX_PRECONDITIONS.value
        contract.blocker_codes = marker_blockers
        return contract

    cp13_accept_status = "ACCEPTED_FOR_CP14_DRY_RUN_ENVELOPE_ONLY"
    if cp13_veto is None or str(cp13_veto.get("status", "")) != cp13_accept_status:
        contract.status = PaperExecutionRehearsalStatus.REHEARSAL_BLOCKED_UNSAFE_CP13_VETO.value
        contract.next_step = PaperExecutionRehearsalNextStep.FIX_PRECONDITIONS.value
        contract.blocker_codes = [
            f"cp13_not_accepted:status={str(cp13_veto.get('status', '')) if cp13_veto else 'MISSING'}"
        ]
        return contract

    if bool(cp13_veto.get("can_execute_order", False)):
        contract.status = PaperExecutionRehearsalStatus.REHEARSAL_BLOCKED_UNSAFE_CP13_VETO.value
        contract.next_step = PaperExecutionRehearsalNextStep.FIX_PRECONDITIONS.value
        contract.blocker_codes = ["cp13_claims_execution_authority"]
        return contract

    cp12_status = str(cp12_recommendation.get("status", ""))
    cp12_mode = str(cp12_recommendation.get("mode", ""))
    if cp12_mode == "EXECUTION_ENABLED" or bool(cp12_recommendation.get("can_execute_order", False)):
        contract.status = PaperExecutionRehearsalStatus.REHEARSAL_BLOCKED_UNSAFE_CP12_RECOMMENDATION.value
        contract.next_step = PaperExecutionRehearsalNextStep.FIX_PRECONDITIONS.value
        contract.blocker_codes = ["cp12_claims_execution_authority"]
        return contract

    contract.cp14_envelope_id = str(cp14_envelope.get("envelope_id", ""))
    contract.cp14_envelope_hash = hash_dict(cp14_envelope)
    contract.cp13_veto_id = str(cp13_veto.get("veto_id", ""))
    contract.cp13_veto_hash = hash_dict(cp13_veto)
    contract.cp12_recommendation_id = str(cp12_recommendation.get("recommendation_id", ""))
    contract.cp12_recommendation_hash = hash_dict(cp12_recommendation)
    contract.symbol = str(cp14_envelope.get("symbol", ""))
    contract.side = str(cp14_envelope.get("side", "NONE"))
    contract.timeframe = str(cp14_envelope.get("timeframe", "5m"))
    contract.market = str(cp14_envelope.get("market", "NSE_EQUITY"))
    contract.product_scope = str(cp14_envelope.get("product_scope", "INTRADAY_PAPER_ONLY"))
    contract.trade_date = str(cp14_envelope.get("trade_date", ""))
    contract.session_id = str(cp14_envelope.get("session_id", ""))
    contract.final30_hash = str(cp14_envelope.get("final30_hash", ""))
    contract.fact_packet_hash = str(cp14_envelope.get("fact_packet_hash", ""))
    contract.signed_verdict_id = str(cp14_envelope.get("signed_verdict_id", ""))
    contract.signed_verdict_hash = str(cp14_envelope.get("signed_verdict_hash", ""))

    binding_blockers: list[str] = []
    expected_bindings = {
        "cp16_preview_id": contract.cp16_preview_id,
        "cp16_contract_id": contract.cp16_contract_id,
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
        contract.status = PaperExecutionRehearsalStatus.REHEARSAL_BLOCKED_MISSING_CP16_PREVIEW.value
        contract.next_step = PaperExecutionRehearsalNextStep.FIX_PRECONDITIONS.value
        contract.blocker_codes = binding_blockers
        contract.validation_summary = {"bindings_missing": binding_blockers}
        return contract

    evidence_summary = cp14_envelope.get("evidence_summary", {})
    if not isinstance(evidence_summary, dict):
        evidence_summary = {}

    final30_symbols = evidence_summary.get("final30_symbols", [])
    target_symbol = str(evidence_summary.get("target_symbol", ""))
    if not isinstance(final30_symbols, list) or not final30_symbols:
        binding_blockers.append("missing_final30_symbols")
    elif contract.symbol not in final30_symbols or target_symbol != contract.symbol:
        binding_blockers.append("symbol_not_in_final30")

    cp16_bindings = {
        "contract_id": str(cp16_preview.get("contract_id", "")),
        "session_id": contract.session_id,
        "final30_hash": contract.final30_hash,
        "fact_packet_hash": contract.fact_packet_hash,
        "signed_verdict_id": contract.signed_verdict_id,
        "signed_verdict_hash": contract.signed_verdict_hash,
        "cp15_bridge_context_id": contract.cp15_bridge_context_id,
        "cp15_bridge_audit_id": contract.cp15_bridge_audit_id,
        "cp14_envelope_id": contract.cp14_envelope_id,
        "cp13_veto_id": contract.cp13_veto_id,
        "cp12_recommendation_id": contract.cp12_recommendation_id,
    }
    for name, expected in cp16_bindings.items():
        if str(cp16_contract.get(name, "")) != expected:
            binding_blockers.append(f"cp16_{name}_mismatch")

    cp14_chain_bindings = {
        "cp13_veto_id": contract.cp13_veto_id,
        "cp13_veto_hash": contract.cp13_veto_hash,
        "cp12_recommendation_id": contract.cp12_recommendation_id,
        "cp12_recommendation_hash": contract.cp12_recommendation_hash,
    }
    for name, expected in cp14_chain_bindings.items():
        if str(cp14_envelope.get(name, "")) != expected:
            binding_blockers.append(f"cp14_{name}_mismatch")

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

    if binding_blockers:
        status = PaperExecutionRehearsalStatus.REHEARSAL_BLOCKED_FINAL30_MISMATCH
        for b in binding_blockers:
            if "session" in b:
                status = PaperExecutionRehearsalStatus.REHEARSAL_BLOCKED_SESSION_MISMATCH
                break
            if "fact_packet" in b or "fact_hash" in b:
                status = PaperExecutionRehearsalStatus.REHEARSAL_BLOCKED_FACT_PACKET_MISMATCH
                break
            if "signed_verdict" in b:
                status = PaperExecutionRehearsalStatus.REHEARSAL_BLOCKED_SIGNED_VERDICT_MISMATCH
                break
            if "final30" in b:
                status = PaperExecutionRehearsalStatus.REHEARSAL_BLOCKED_FINAL30_MISMATCH
                break
        contract.status = status.value
        contract.next_step = PaperExecutionRehearsalNextStep.FIX_PRECONDITIONS.value
        contract.blocker_codes = binding_blockers
        contract.validation_summary = {"bindings_mismatch": binding_blockers}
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
        contract.status = PaperExecutionRehearsalStatus.REHEARSAL_BLOCKED_MISSING_CP16_PREVIEW.value
        contract.next_step = PaperExecutionRehearsalNextStep.FIX_PRECONDITIONS.value
        contract.blocker_codes = domain_blockers
        return contract

    contract.status = PaperExecutionRehearsalStatus.REHEARSAL_READY_FOR_CP18_DISABLED_DESIGN_ONLY.value
    contract.next_step = PaperExecutionRehearsalNextStep.REQUEST_CP18_DISABLED_DESIGN_ONLY.value
    contract.validation_summary = {
        "cp16_safe": True,
        "cp15_audit_valid": True,
        "cp15_bindings_valid": True,
        "cp14_chain_valid": True,
        "cp13_accept_valid": True,
        "cp12_safe": True,
        "no_dangerous_flags": True,
        "no_forbidden_structures": True,
        "domain_valid": True,
        "non_executing": True,
        "non_submittable": True,
        "audit_only": True,
        "fixture_only": True,
    }
    return contract


def _validate_cp16_preview(
    cp16_preview: dict[str, Any],
    cp16_contract: dict[str, Any],
    contract: PaperclipPaperExecutionRehearsalContract,
) -> tuple[bool, list[str]]:
    issues: list[str] = []
    preview_mode = str(cp16_preview.get("mode", ""))
    if preview_mode != "NULL_ADAPTER_TEST_ONLY":
        issues.append(f"cp16_mode_not_null_adapter:{preview_mode}")
    if str(cp16_contract.get("mode", "")) != "NULL_ADAPTER_TEST_ONLY":
        issues.append("cp16_contract_mode_not_null_adapter")
    if str(cp16_contract.get("status", "")) != "NULL_ADAPTER_READY_FOR_CP17_FIXTURE_REHEARSAL_ONLY":
        issues.append("cp16_contract_not_ready")
    for key in ("advisory_only", "not_broker_usable", "non_executing", "non_submittable"):
        if cp16_preview.get(key) is not True:
            issues.append(f"cp16_preview_{key}_not_true")
    for key in ("null_adapter_only", "fixture_only", "non_executing", "non_submittable"):
        if cp16_contract.get(key) is not True:
            issues.append(f"cp16_contract_{key}_not_true")
    if str(cp16_preview.get("contract_id", "")) != str(cp16_contract.get("contract_id", "")):
        issues.append("cp16_preview_contract_id_mismatch")

    for key in ("can_execute_order", "can_submit_to_broker"):
        if bool(cp16_preview.get(key, False)) or bool(cp16_contract.get(key, False)):
            issues.append(f"cp16_{key}_true")

    for key in ("broker_payload_created", "order_ticket_created"):
        if bool(cp16_preview.get(key, False)):
            issues.append(f"cp16_{key}_true")

    for key in ("executable_quantity", "executable_price", "order_type"):
        if cp16_preview.get(key) is not None:
            issues.append(f"cp16_{key}_present")

    for key in ("paper_broker_called", "broker_called", "dhan_called", "provider_called"):
        if bool(cp16_preview.get(key, False)):
            issues.append(f"cp16_{key}_true")

    if bool(cp16_contract.get("runtime_authority_enabled", False)):
        issues.append("cp16_runtime_authority_enabled_true")
    if bool(cp16_contract.get("agent_bridge_execution_enabled", False)):
        issues.append("cp16_agent_bridge_execution_enabled_true")
    if bool(cp16_contract.get("session_loop_wired", False)):
        issues.append("cp16_session_loop_wired_true")
    if bool(cp16_contract.get("required_mode_enabled", False)):
        issues.append("cp16_required_mode_enabled_true")
    if bool(cp16_contract.get("blocking_enabled", False)):
        issues.append("cp16_blocking_enabled_true")
    if bool(cp16_contract.get("enforcement_enabled", False)):
        issues.append("cp16_enforcement_enabled_true")
    if bool(cp16_contract.get("exit_authority_enabled", False)):
        issues.append("cp16_exit_authority_enabled_true")
    if bool(cp16_contract.get("halt_authority_enabled", False)):
        issues.append("cp16_halt_authority_enabled_true")

    for key in ("runtime_authority_enabled", "paperclip_paper_execution_enabled",
                "paperclip_order_execution_enabled", "paper_order_execution_enabled",
                "live_order_execution_enabled", "agent_bridge_default_behavior_changed",
                "broker_path_modified", "broker_path_reached"):
        if bool(cp16_preview.get(key, False)) or bool(cp16_contract.get(key, False)):
            issues.append(f"cp16_{key}_true")

    return (bool(issues), issues)


def _validate_cp15_audit(
    cp15_context: dict[str, Any],
    cp15_audit: dict[str, Any],
    cp15_package: dict[str, Any] | None,
    contract: PaperclipPaperExecutionRehearsalContract,
) -> tuple[bool, list[str]]:
    issues: list[str] = []
    if cp15_package is not None:
        if cp15_package.get("version") != "cp15-v1":
            issues.append("cp15_package_invalid_version")
        if cp15_package.get("context") != cp15_context:
            issues.append("cp15_package_context_mismatch")
        if cp15_package.get("audit") != cp15_audit:
            issues.append("cp15_package_audit_mismatch")
    if not bool(cp15_context.get("audit_only", False)):
        issues.append("cp15_context_not_audit_only")
    if not bool(cp15_audit.get("audit_only", False)):
        issues.append("cp15_audit_not_audit_only")
    if bool(cp15_context.get("can_influence_order_decision", False)):
        issues.append("cp15_context_can_influence_order_decision_true")
    if bool(cp15_audit.get("can_influence_order_decision", False)):
        issues.append("cp15_audit_can_influence_order_decision_true")
    if bool(cp15_context.get("can_create_order", False)):
        issues.append("cp15_context_can_create_order_true")
    if bool(cp15_audit.get("can_create_order", False)):
        issues.append("cp15_audit_can_create_order_true")
    if bool(cp15_context.get("can_submit_order", False)):
        issues.append("cp15_context_can_submit_order_true")
    if bool(cp15_audit.get("can_submit_order", False)):
        issues.append("cp15_audit_can_submit_order_true")
    if bool(cp15_context.get("can_call_paper_broker", False)):
        issues.append("cp15_context_can_call_paper_broker_true")
    if bool(cp15_audit.get("can_call_paper_broker", False)):
        issues.append("cp15_audit_can_call_paper_broker_true")
    return (bool(issues), issues)


def _validate_cp14_envelope(
    cp14_envelope: dict[str, Any],
    contract: PaperclipPaperExecutionRehearsalContract,
) -> tuple[bool, list[str]]:
    issues: list[str] = []
    if not bool(cp14_envelope.get("dry_run_envelope_only", False)):
        issues.append("cp14_not_dry_run_envelope_only")
    if not bool(cp14_envelope.get("non_executing", False)):
        issues.append("cp14_not_non_executing")
    if not bool(cp14_envelope.get("non_submittable", False)):
        issues.append("cp14_not_non_submittable")
    if cp14_envelope.get("broker_payload") is not None:
        issues.append("cp14_has_broker_payload")
    if cp14_envelope.get("order_ticket") is not None:
        issues.append("cp14_has_order_ticket")
    if cp14_envelope.get("executable_quantity") is not None:
        issues.append("cp14_has_executable_quantity")
    if cp14_envelope.get("executable_price") is not None:
        issues.append("cp14_has_executable_price")
    if cp14_envelope.get("order_type") is not None:
        issues.append("cp14_has_order_type")
    return (bool(issues), issues)


def _validate_cp13_veto(
    cp13_veto: dict[str, Any],
    contract: PaperclipPaperExecutionRehearsalContract,
) -> tuple[bool, list[str]]:
    issues: list[str] = []
    cp13_mode = str(cp13_veto.get("mode", ""))
    if cp13_mode == "EXECUTION_ENABLED":
        issues.append("cp13_execution_enabled")
    if bool(cp13_veto.get("can_execute_order", False)):
        issues.append("cp13_can_execute_order_true")
    if bool(cp13_veto.get("can_submit_to_broker", False)):
        issues.append("cp13_can_submit_to_broker_true")
    return (bool(issues), issues)


def _validate_cp12_recommendation(
    cp12_recommendation: dict[str, Any],
    contract: PaperclipPaperExecutionRehearsalContract,
) -> tuple[bool, list[str]]:
    issues: list[str] = []
    cp12_mode = str(cp12_recommendation.get("mode", ""))
    if cp12_mode == "EXECUTION_ENABLED":
        issues.append("cp12_execution_enabled")
    if bool(cp12_recommendation.get("can_execute_order", False)):
        issues.append("cp12_can_execute_order_true")
    if bool(cp12_recommendation.get("can_submit_to_broker", False)):
        issues.append("cp12_can_submit_to_broker_true")
    return (bool(issues), issues)


def _blocked_unsafe_cp16(
    contract: PaperclipPaperExecutionRehearsalContract,
    issues: list[str],
) -> PaperclipPaperExecutionRehearsalContract:
    contract.status = PaperExecutionRehearsalStatus.REHEARSAL_BLOCKED_UNSAFE_CP16_PREVIEW.value
    contract.next_step = PaperExecutionRehearsalNextStep.FIX_PRECONDITIONS.value
    contract.blocker_codes = issues
    return contract


def _blocked_unsafe_cp15(
    contract: PaperclipPaperExecutionRehearsalContract,
    issues: list[str],
) -> PaperclipPaperExecutionRehearsalContract:
    contract.status = PaperExecutionRehearsalStatus.REHEARSAL_BLOCKED_UNSAFE_CP15_AUDIT.value
    contract.next_step = PaperExecutionRehearsalNextStep.FIX_PRECONDITIONS.value
    contract.blocker_codes = issues
    return contract


def _blocked_unsafe_cp14(
    contract: PaperclipPaperExecutionRehearsalContract,
    issues: list[str],
) -> PaperclipPaperExecutionRehearsalContract:
    contract.status = PaperExecutionRehearsalStatus.REHEARSAL_BLOCKED_UNSAFE_CP14_ENVELOPE.value
    contract.next_step = PaperExecutionRehearsalNextStep.FIX_PRECONDITIONS.value
    contract.blocker_codes = issues
    return contract


def _blocked_unsafe_cp13(
    contract: PaperclipPaperExecutionRehearsalContract,
    issues: list[str],
) -> PaperclipPaperExecutionRehearsalContract:
    contract.status = PaperExecutionRehearsalStatus.REHEARSAL_BLOCKED_UNSAFE_CP13_VETO.value
    contract.next_step = PaperExecutionRehearsalNextStep.FIX_PRECONDITIONS.value
    contract.blocker_codes = issues
    return contract


def _blocked_unsafe_cp12(
    contract: PaperclipPaperExecutionRehearsalContract,
    issues: list[str],
) -> PaperclipPaperExecutionRehearsalContract:
    contract.status = PaperExecutionRehearsalStatus.REHEARSAL_BLOCKED_UNSAFE_CP12_RECOMMENDATION.value
    contract.next_step = PaperExecutionRehearsalNextStep.FIX_PRECONDITIONS.value
    contract.blocker_codes = issues
    return contract
