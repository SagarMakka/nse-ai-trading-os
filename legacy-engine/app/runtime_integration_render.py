from __future__ import annotations

from typing import Any

from app.runtime_integration_control_plane import (
    collect_runtime_integration_report,
    integration_report_to_dict,
    RuntimeIntegrationReport,
    READY,
    PARTIAL,
    UNKNOWN,
)

_CRITICAL_COMPONENTS_ORDER = [
    "runtime_truth_graph",
    "provider_data_contract",
    "verified_final30_snapshot",
    "runtime_checkpoint",
    "paper_execution_lifecycle",
    "decision_schemas",
]


def integration_summary_dict(
    report: RuntimeIntegrationReport | None = None,
) -> dict[str, Any]:
    if report is None:
        report = safe_collect_integration_summary()
    raw = integration_report_to_dict(report)
    components = raw.get("components", {})
    critical = {k: v for k, v in components.items() if k in _CRITICAL_COMPONENTS_ORDER}
    lifecycle_summary = raw.get("paper_execution_lifecycle") or {}
    return {
        "final_status": raw.get("final_status", "UNKNOWN"),
        "paper_entry_allowed": raw.get("paper_entry_allowed", False),
        "paper_runtime_allowed": raw.get("paper_runtime_allowed", False),
        "paper_exit_attention_required": raw.get("paper_exit_attention_required", False),
        "can_start_new_session": raw.get("can_start_new_session", False),
        "can_resume_existing_session": raw.get("can_resume_existing_session", False),
        "primary_blocker": raw.get("primary_blocker"),
        "blockers": raw.get("blockers", []),
        "warnings": raw.get("warnings", []),
        "next_safe_action": raw.get("next_safe_action", "CHECK_RUNTIME_INTEGRATION"),
        "paper_execution_lifecycle": lifecycle_summary,
        "critical_components": {
            name: {
                "status": info.get("status", UNKNOWN),
                "allowed": info.get("allowed", False),
                "blocker_code": info.get("blocker_code"),
                "reason_code": info.get("reason_code"),
                "next_safe_action": info.get("next_safe_action"),
            }
            for name, info in sorted(critical.items())
        },
    }


def fallback_integration_summary(
    blocker_code: str = "INTEGRATION_RENDER_FAILURE",
) -> dict[str, Any]:
    return {
        "final_status": "UNKNOWN",
        "paper_entry_allowed": False,
        "paper_runtime_allowed": False,
        "paper_exit_attention_required": False,
        "can_start_new_session": False,
        "can_resume_existing_session": False,
        "primary_blocker": blocker_code,
        "blockers": [blocker_code],
        "warnings": ["Runtime integration summary unavailable"],
        "next_safe_action": "CHECK_RUNTIME_INTEGRATION",
        "paper_execution_lifecycle": {
            "lifecycle_status": "UNKNOWN",
            "open_positions_count": 0,
            "paper_exit_attention_required": False,
            "should_block_due_to_execution_lifecycle": True,
            "next_safe_action": "CHECK_RUNTIME_INTEGRATION",
        },
        "critical_components": {},
    }


def render_integration_human(
    report: RuntimeIntegrationReport | None = None,
) -> str:
    if report is None:
        report = safe_collect_integration_summary()
    summary = integration_summary_dict(report)
    lines: list[str] = []
    lines.append(f"INTEGRATION_STATUS: {summary['final_status']}")
    lines.append(f"PAPER_ENTRY_ALLOWED: {str(summary['paper_entry_allowed']).lower()}")
    lines.append(f"PAPER_RUNTIME_ALLOWED: {str(summary['paper_runtime_allowed']).lower()}")
    lines.append(f"PRIMARY_BLOCKER: {summary['primary_blocker'] or 'NONE'}")
    lines.append(f"NEXT_SAFE_ACTION: {summary['next_safe_action']}")
    lifecycle = summary.get("paper_execution_lifecycle") or {}
    if lifecycle:
        lines.append(f"PAPER_EXECUTION_LIFECYCLE: {lifecycle.get('lifecycle_status', 'UNKNOWN')}")
        lines.append(f"OPEN_POSITIONS: {lifecycle.get('open_positions_count', 0)}")
        lines.append(f"FAST_MONITOR: {lifecycle.get('fast_monitor_status', 'UNKNOWN')}")
        lines.append(f"EXIT_ATTENTION_REQUIRED: {str(bool(lifecycle.get('paper_exit_attention_required'))).lower()}")
    lines.append("CRITICAL_COMPONENTS:")
    for name in _CRITICAL_COMPONENTS_ORDER:
        comp = summary.get("critical_components", {}).get(name)
        if comp:
            status = comp.get("status", UNKNOWN)
            allowed = comp.get("allowed", False)
            blocker = comp.get("blocker_code")
            note = f"blocker={blocker}" if blocker else ""
            lines.append(f"  - {name}: {status} (allowed={allowed}) {note}")
        else:
            lines.append(f"  - {name}: NOT_AVAILABLE")
    if summary.get("warnings"):
        lines.append(f"WARNINGS: {'; '.join(summary['warnings'][:5])}")
    return "\n".join(lines)


def render_integration_dry_run(
    report: RuntimeIntegrationReport | None = None,
) -> str:
    if report is None:
        report = safe_collect_integration_summary()
    summary = integration_summary_dict(report)
    lines: list[str] = []
    lines.append(f"FINAL: {summary['final_status']}")
    lines.append(f"PRIMARY_BLOCKER: {summary['primary_blocker'] or 'NONE'}")
    lines.append(f"NEXT_SAFE_ACTION: {summary['next_safe_action']}")
    lines.append(f"PAPER_ENTRY_ALLOWED: {str(summary['paper_entry_allowed']).lower()}")
    lines.append(f"PAPER_RUNTIME_ALLOWED: {str(summary['paper_runtime_allowed']).lower()}")
    lines.append(f"CAN_START_NEW_SESSION: {str(summary['can_start_new_session']).lower()}")
    lines.append(f"CAN_RESUME: {str(summary['can_resume_existing_session']).lower()}")
    lines.append(f"AUTO_HEALER: {'DRY_RUN_ONLY' if _any_healer_pending(report) else 'NOT_NEEDED'}")
    lines.append(f"LTP_FALLBACK: {'AVAILABLE' if _any_fallback_ready(report) else 'NOT_AVAILABLE'}")
    lines.append(f"EXIT_ATTENTION: {str(summary['paper_exit_attention_required']).lower()}")
    lifecycle = summary.get("paper_execution_lifecycle") or {}
    if lifecycle:
        lines.append(f"PAPER_EXECUTION_LIFECYCLE: {lifecycle.get('lifecycle_status', 'UNKNOWN')}")
        lines.append(f"OPEN_POSITIONS: {lifecycle.get('open_positions_count', 0)}")
        lines.append(f"FAST_MONITOR: {lifecycle.get('fast_monitor_status', 'UNKNOWN')}")
    if summary.get("blockers"):
        lines.append(f"BLOCKERS: {'; '.join(summary['blockers'])}")
    if summary.get("warnings"):
        lines.append(f"WARNINGS: {'; '.join(summary['warnings'][:5])}")
    return "\n".join(lines)


def attach_integration_summary(
    payload: dict[str, Any],
    report: RuntimeIntegrationReport | None = None,
) -> dict[str, Any]:
    if report is None:
        report = safe_collect_integration_summary()
    summary = integration_summary_dict(report)
    payload["runtime_integration"] = summary
    return payload


def safe_collect_integration_summary() -> RuntimeIntegrationReport:
    try:
        return collect_runtime_integration_report(dry_run=True)
    except Exception:
        report = RuntimeIntegrationReport(
            final_status="UNKNOWN",
            paper_entry_allowed=False,
            paper_runtime_allowed=False,
            can_start_new_session=False,
            can_resume_existing_session=False,
            primary_blocker="INTEGRATION_MODULE_FAILURE",
            next_safe_action="CHECK_RUNTIME_INTEGRATION",
            blockers=["INTEGRATION_MODULE_FAILURE"],
            warnings=["Runtime integration control plane collection failed"],
        )
        return report


def _any_healer_pending(report: RuntimeIntegrationReport) -> bool:
    if report.should_run_auto_healer:
        return True
    comp = report.components.get("auto_healer_action_graph")
    if comp and comp.status == PARTIAL and not comp.allowed:
        return True
    return False


def _any_fallback_ready(report: RuntimeIntegrationReport) -> bool:
    if report.should_use_ltp_derived_fallback:
        return True
    comp = report.components.get("ltp_derived_candles")
    if comp and comp.status == READY and comp.allowed:
        return True
    comp2 = report.components.get("provider_fallback_integration")
    if comp2 and comp2.status == READY and comp2.allowed:
        return True
    return False
