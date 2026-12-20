from __future__ import annotations

from typing import Any


def validate_cp12_evidence(recommendation: Any, contract: Any, package: Any) -> dict[str, Any]:
    result: dict[str, Any] = {
        "valid": False,
        "status": "NO_REPORT",
        "blockers": [],
        "warnings": [],
        "unsafe_flags": [],
    }
    if recommendation is None:
        result["blockers"].append("missing_cp12_recommendation")
        return result
    if not isinstance(recommendation, dict):
        result["status"] = "INVALID_REPORT"
        result["blockers"].append("cp12_recommendation_malformed")
        return result
    if contract is None:
        result["blockers"].append("missing_cp12_contract")
    elif not isinstance(contract, dict):
        result["blockers"].append("cp12_contract_malformed")
        result["unsafe_flags"].append("cp12_contract_invalid")
    if package is None:
        result["blockers"].append("missing_cp12_package")
    elif not isinstance(package, dict):
        result["blockers"].append("cp12_package_malformed")
        result["unsafe_flags"].append("cp12_package_invalid")
    if contract is not None and isinstance(contract, dict):
        rec_scope = str(contract.get("scope", ""))
        if rec_scope != "PAPER_ENTRY_RECOMMENDATION_ONLY":
            result["blockers"].append(f"unexpected_scope:{rec_scope}")
    status = str(recommendation.get("status", "NO_REPORT"))
    result["status"] = status
    if status in ("NO_REPORT", "INVALID_REPORT", "DISABLED_NOOP", "INSUFFICIENT_PRECONDITIONS"):
        result["blockers"].append(f"cp12_status:{status}")
        return result
    if status in ("BLOCKED_BY_CP11", "BLOCKED_BY_INVALID_EVIDENCE", "BLOCKED_BY_SAFETY"):
        result["blockers"].append(f"cp12_status:{status}")
        return result
    if status in ("BLOCKED_BY_FINAL30", "BLOCKED_BY_FACT_PACKET", "BLOCKED_BY_SIGNED_VERDICT"):
        result["blockers"].append(f"cp12_status:{status}")
        return result
    if status == "RECOMMENDATION_REJECTED":
        result["blockers"].append("cp12_recommendation_rejected")
        return result
    if status != "RECOMMENDATION_READY_FOR_PYTHON_VETO":
        result["blockers"].append(f"cp12_status:{status}")
        return result
    python_veto = recommendation.get("python_veto_required", False)
    if not python_veto:
        result["blockers"].append("cp12_missing_python_veto_marker")
        result["unsafe_flags"].append("cp12_missing_python_veto_marker")
    if recommendation.get("can_execute_order", False):
        result["unsafe_flags"].append("cp12_can_execute_order")
    if recommendation.get("can_submit_to_broker", False):
        result["unsafe_flags"].append("cp12_can_submit_to_broker")
    if recommendation.get("can_mutate_runtime", False):
        result["unsafe_flags"].append("cp12_can_mutate_runtime")
    if recommendation.get("can_wire_session_loop", False):
        result["unsafe_flags"].append("cp12_can_wire_session_loop")
    expected_fields = {
        "market": "NSE_EQUITY",
        "timeframe": "5m",
        "product_scope": "INTRADAY_PAPER_ONLY",
        "side": "BUY",
    }
    for field_name, expected in expected_fields.items():
        if field_name in recommendation and recommendation.get(field_name) != expected:
            result["blockers"].append(
                f"cp12_invalid_{field_name}:{recommendation.get(field_name)}"
            )
    for flag_key, flag_value in (recommendation or {}).items():
        if isinstance(flag_value, bool) and flag_value:
            if any(d in flag_key for d in (
                "runtime_authority", "order_execution", "broker",
                "production_required", "blocking", "enforcement",
                "automatic_promotion", "runtime_config_mutated",
                "session_loop_wired", "agent_bridge_modified",
                "broker_path_modified", "exit_authority", "halt_authority",
                "paperclip_can_execute", "order_executed", "exit_executed",
                "halt_executed", "live_trading_enabled", "payload_created",
                "ticket_created",
            )):
                result["unsafe_flags"].append(f"cp12_unsafe_flag:{flag_key}")
    if result["unsafe_flags"]:
        result["blockers"].extend(f"unsafe_flag:{f}" for f in result["unsafe_flags"])
    result["valid"] = status == "RECOMMENDATION_READY_FOR_PYTHON_VETO" and not result["blockers"]
    return result
