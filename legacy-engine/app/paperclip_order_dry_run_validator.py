from __future__ import annotations

from typing import Any


def validate_cp13_veto_evidence(veto: Any, contract: Any, package: Any) -> dict[str, Any]:
    result: dict[str, Any] = {
        "valid": False,
        "status": "NO_REPORT",
        "blockers": [],
        "warnings": [],
        "unsafe_flags": [],
    }
    if veto is None:
        result["blockers"].append("missing_cp13_veto_decision")
        return result
    if not isinstance(veto, dict):
        result["status"] = "INVALID_REPORT"
        result["blockers"].append("cp13_veto_malformed")
        return result
    if contract is None:
        result["blockers"].append("missing_cp13_contract")
    elif not isinstance(contract, dict):
        result["blockers"].append("cp13_contract_malformed")
        result["unsafe_flags"].append("cp13_contract_invalid")
    if package is None:
        result["blockers"].append("missing_cp13_package")
    elif not isinstance(package, dict):
        result["blockers"].append("cp13_package_malformed")
        result["unsafe_flags"].append("cp13_package_invalid")
    if contract is not None and isinstance(contract, dict):
        v_scope = str(contract.get("scope", ""))
        if v_scope != "PYTHON_ENTRY_VETO_ONLY":
            result["blockers"].append(f"unexpected_scope:{v_scope}")
    status = str(veto.get("status", "NO_REPORT"))
    result["status"] = status
    if status in ("NO_REPORT", "INVALID_REPORT", "DISABLED_NOOP", "INSUFFICIENT_PRECONDITIONS"):
        result["blockers"].append(f"cp13_status:{status}")
        return result
    if status in ("BLOCKED_BY_CP12", "BLOCKED_BY_INVALID_EVIDENCE", "BLOCKED_BY_SAFETY"):
        result["blockers"].append(f"cp13_status:{status}")
        return result
    if status in ("BLOCKED_BY_FINAL30", "BLOCKED_BY_FACT_PACKET", "BLOCKED_BY_SIGNED_VERDICT"):
        result["blockers"].append(f"cp13_status:{status}")
        return result
    if status == "REJECTED_BY_PYTHON_VETO":
        result["blockers"].append("cp13_veto_rejected")
        return result
    if status != "ACCEPTED_FOR_CP14_DRY_RUN_ENVELOPE_ONLY":
        result["blockers"].append(f"cp13_status:{status}")
        return result
    python_veto_only = veto.get("python_veto_artifact_only", True)
    if not python_veto_only:
        result["unsafe_flags"].append("cp13_not_veto_artifact_only")
    if veto.get("can_execute_order", False):
        result["unsafe_flags"].append("cp13_can_execute_order")
    if veto.get("can_submit_to_broker", False):
        result["unsafe_flags"].append("cp13_can_submit_to_broker")
    if veto.get("can_mutate_runtime", False):
        result["unsafe_flags"].append("cp13_can_mutate_runtime")
    if veto.get("can_wire_session_loop", False):
        result["unsafe_flags"].append("cp13_can_wire_session_loop")
    expected_fields = {
        "market": "NSE_EQUITY",
        "timeframe": "5m",
        "product_scope": "INTRADAY_PAPER_ONLY",
        "side": "BUY",
    }
    for field_name, expected in expected_fields.items():
        if field_name in veto and veto.get(field_name) != expected:
            result["blockers"].append(
                f"cp13_invalid_{field_name}:{veto.get(field_name)}"
            )
    cp12_rec_id = str(veto.get("cp12_recommendation_id", "") or "")
    if not cp12_rec_id:
        result["blockers"].append("cp13_missing_cp12_recommendation_binding")
    for flag_key, flag_value in (veto or {}).items():
        if isinstance(flag_value, bool) and flag_value:
            if any(d in flag_key for d in (
                "runtime_authority", "order_execution", "broker",
                "production_required", "blocking", "enforcement",
                "automatic_promotion", "runtime_config_mutated",
                "session_loop_wired", "agent_bridge_modified",
                "broker_path_modified", "exit_authority", "halt_authority",
                "paperclip_can_execute", "order_executed", "exit_executed",
                "halt_executed", "live_trading_enabled",
                "payload_created", "ticket_created",
            )):
                result["unsafe_flags"].append(f"cp13_unsafe_flag:{flag_key}")
    if result["unsafe_flags"]:
        result["blockers"].extend(f"unsafe_flag:{f}" for f in result["unsafe_flags"])
    result["valid"] = status == "ACCEPTED_FOR_CP14_DRY_RUN_ENVELOPE_ONLY" and not result["blockers"]
    return result
