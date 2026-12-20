from __future__ import annotations

from typing import Any


def validate_cp11_evidence(decision: Any, contract: Any, safety: Any) -> dict[str, Any]:
    result: dict[str, Any] = {
        "valid": False,
        "status": "NO_REPORT",
        "approved": False,
        "blockers": [],
        "warnings": [],
        "unsafe_flags": [],
    }
    if decision is None:
        result["blockers"].append("missing_cp11_decision")
        return result
    if not isinstance(decision, dict):
        result["status"] = "INVALID_REPORT"
        result["blockers"].append("cp11_decision_malformed")
        return result
    try:
        status = str(decision.get("status", "NO_REPORT"))
    except (TypeError, ValueError):
        result["status"] = "INVALID_REPORT"
        result["blockers"].append("cp11_decision_status_invalid")
        return result
    result["status"] = status
    if contract is None:
        result["blockers"].append("missing_cp11_contract")
    if safety is None:
        result["blockers"].append("missing_cp11_safety_contract")
    if contract is not None and not isinstance(contract, dict):
        result["blockers"].append("cp11_contract_malformed")
        result["unsafe_flags"].append("cp11_contract_invalid")
    if safety is not None and not isinstance(safety, dict):
        result["blockers"].append("cp11_safety_contract_malformed")
        result["unsafe_flags"].append("cp11_safety_contract_invalid")
    if status in ("NO_REPORT", "INVALID_REPORT", "DISABLED_NOOP"):
        result["approved"] = False
        return result
    if status in ("HUMAN_REVIEW_REJECTED", "INSUFFICIENT_EVIDENCE", "BLOCKED_BY_SAFETY", "BLOCKED_BY_INVALID_EVIDENCE"):
        result["approved"] = False
        return result
    if status != "HUMAN_APPROVED_FOR_CP12_DESIGN_ONLY":
        result["blockers"].append("cp11_status_not_approved_for_cp12")
        return result
    approved = bool(decision.get("approved_for_cp12_design_only", False))
    result["approved"] = approved
    if not approved:
        result["blockers"].append("cp11_not_approved_for_cp12")
    design_unsafe = decision.get("reason_codes", [])
    unsf = [f for f in design_unsafe if "unsafe" in str(f).lower()]
    result["unsafe_flags"].extend(unsf)
    if unsf:
        result["approved"] = False
        result["blockers"].extend(unsf)
    result["valid"] = approved and not result["blockers"]
    return result
