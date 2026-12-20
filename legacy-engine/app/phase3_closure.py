from __future__ import annotations

import copy
from typing import Any

MODEL_VERSION = "PHASE3_CLOSURE_AUDIT_V1"

_CHECK_KEYS = [
    "pair1_daily_loss_alignment",
    "pair1_agent_bridge_approve_shape",
    "pair2_smart_exit_advisory_only",
    "pair2_lifecycle_pure",
    "pair3_execution_quality_advisory_only",
    "pair3_trade_quality_advisory_only",
    "pair4_operator_report_pure",
    "no_config_drift",
    "no_live_route_drift",
    "no_dhan_imports_in_pure_modules",
    "no_gate_weakening",
    "no_max_open_positions_reduction",
    "targeted_tests_pass",
]


def safe_bool(value: Any, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    try:
        return bool(value)
    except Exception:
        return default


def phase3_closure_check(
    daily_state_compat_available: Any = True,
    agent_bridge_ok_shape: Any = True,
    smart_exit_advisory_only: Any = True,
    lifecycle_diagnostics_pure: Any = True,
    execution_quality_advisory_only: Any = True,
    trade_quality_advisory_only: Any = True,
    operator_report_pure: Any = True,
    no_config_drift: Any = True,
    no_live_route_drift: Any = True,
    no_dhan_imports_in_pure_modules: Any = True,
    no_gate_weakening: Any = True,
    no_max_open_positions_reduction: Any = True,
    targeted_tests_pass: Any = True,
    warnings: Any = None,
) -> dict[str, Any]:
    raw_warnings: list[str] = _normalize_warnings(warnings)

    checks: dict[str, bool] = {
        "pair1_daily_loss_alignment": safe_bool(daily_state_compat_available, True),
        "pair1_agent_bridge_approve_shape": safe_bool(agent_bridge_ok_shape, True),
        "pair2_smart_exit_advisory_only": safe_bool(smart_exit_advisory_only, True),
        "pair2_lifecycle_pure": safe_bool(lifecycle_diagnostics_pure, True),
        "pair3_execution_quality_advisory_only": safe_bool(execution_quality_advisory_only, True),
        "pair3_trade_quality_advisory_only": safe_bool(trade_quality_advisory_only, True),
        "pair4_operator_report_pure": safe_bool(operator_report_pure, True),
        "no_config_drift": safe_bool(no_config_drift, True),
        "no_live_route_drift": safe_bool(no_live_route_drift, True),
        "no_dhan_imports_in_pure_modules": safe_bool(no_dhan_imports_in_pure_modules, True),
        "no_gate_weakening": safe_bool(no_gate_weakening, True),
        "no_max_open_positions_reduction": safe_bool(no_max_open_positions_reduction, True),
        "targeted_tests_pass": safe_bool(targeted_tests_pass, True),
    }

    all_pass = all(checks.values())
    failed_checks = [k for k in _CHECK_KEYS if not checks.get(k, False)]

    if all_pass:
        if raw_warnings:
            status = "WARNING"
        else:
            status = "PASS"
    else:
        status = "FAIL"

    return {
        "model_version": MODEL_VERSION,
        "status": status,
        "checks": checks,
        "warnings": raw_warnings,
        "failed_checks": failed_checks,
        "ready_to_close_phase3": status == "PASS",
    }


def _normalize_warnings(warnings: Any) -> list[str]:
    if warnings is None:
        return []
    if isinstance(warnings, str):
        return []
    if isinstance(warnings, list):
        seen: set[str] = set()
        deduped: list[str] = []
        for w in warnings:
            if isinstance(w, str) and w not in seen:
                seen.add(w)
                deduped.append(w)
        return deduped
    try:
        wlist = list(warnings)
    except Exception:
        return []
    seen2: set[str] = set()
    deduped2: list[str] = []
    for w in wlist:
        if isinstance(w, str) and w not in seen2:
            seen2.add(w)
            deduped2.append(w)
    return deduped2


def summarize_phase3_closure(result: Any) -> str:
    if not isinstance(result, dict):
        return "PHASE3_CLOSURE_SUMMARY: invalid result (not a dict)"

    status = result.get("status", "UNKNOWN")
    ready = result.get("ready_to_close_phase3", False)
    failed = result.get("failed_checks", [])
    warnings = result.get("warnings", [])

    failed_count = len(failed) if isinstance(failed, (list, tuple)) else 0
    warning_count = len(warnings) if isinstance(warnings, (list, tuple)) else 0

    summary = (
        f"PHASE3 status={status} ready_to_close={ready} "
        f"failed_checks={failed_count} warnings={warning_count}"
    )
    if len(summary) > 200:
        summary = summary[:197] + "..."
    return summary
