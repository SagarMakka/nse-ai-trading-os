from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

from app.runtime_integration_control_plane import (
    BLOCKED,
    PARTIAL,
    READY,
    READY_FOR_PAPER_RUNTIME,
    SESSION_CLOSED_CLEAN as INTEGRATION_SESSION_CLOSED_CLEAN,
    UNSAFE as INTEGRATION_UNSAFE,
    RuntimeIntegrationReport,
    collect_runtime_integration_report,
)
from app.startup_resume_planner import (
    FINAL_READY_TO_START,
    FINAL_SESSION_ALREADY_RUNNING,
    FINAL_SESSION_CLOSED_CLEAN,
    FINAL_UNSAFE,
    StartupResumePlan,
    build_startup_resume_plan,
)

IST = ZoneInfo("Asia/Kolkata")
SCHEMA_VERSION = "morning-acceptance-ip6-v1"

PASSED = "PASSED"
FAILED = "FAILED"
GATE_BLOCKED = "BLOCKED"
WAITING = "WAITING"
SKIPPED = "SKIPPED"
UNKNOWN = "UNKNOWN"

READY_TO_RUN_PAPER = "READY_TO_RUN_PAPER"
READY_BUT_MARKET_CLOSED = "READY_BUT_MARKET_CLOSED"
BLOCKED_NEEDS_ACTION = "BLOCKED_NEEDS_ACTION"
WAITING_FOR_DHAN_AUTH = "WAITING_FOR_DHAN_AUTH"
WAITING_FOR_PROVIDER_DATA = "WAITING_FOR_PROVIDER_DATA"
WAITING_FOR_FINAL30 = "WAITING_FOR_FINAL30"
WAITING_FOR_FINAL30_TRADE_DATA = "WAITING_FOR_FINAL30_TRADE_DATA"
SESSION_ALREADY_RUNNING = "SESSION_ALREADY_RUNNING"
SESSION_CLOSED_CLEAN = "SESSION_CLOSED_CLEAN"
OPEN_POSITION_ATTENTION_REQUIRED = "OPEN_POSITION_ATTENTION_REQUIRED"
UNSAFE = "UNSAFE"

NEXT_UPDATE_DHAN_TOKEN = "UPDATE_DHAN_TOKEN"
NEXT_RUN_PROVIDER_HYDRATION = "RUN_PROVIDER_HYDRATION"
NEXT_RUN_FINAL30_DISCOVERY = "RUN_FINAL30_DISCOVERY"
NEXT_RUN_FINAL30_HYDRATION_OR_REPLACEMENT = "RUN_FINAL30_HYDRATION_OR_REPLACEMENT"
NEXT_CHECK_RUNTIME_INTEGRATION = "CHECK_RUNTIME_INTEGRATION"
NEXT_CHECK_PAPER_EXECUTION_LIFECYCLE = "CHECK_PAPER_EXECUTION_LIFECYCLE"
NEXT_MONITOR_EXISTING_PAPER_SESSION = "MONITOR_EXISTING_PAPER_SESSION"
NEXT_WAIT_FOR_MARKET_OPEN = "WAIT_FOR_MARKET_OPEN"
NEXT_DO_NOT_START_SESSION_CLOSED = "DO_NOT_START_SESSION_CLOSED"
NEXT_FIX_PAPER_SAFETY_FLAGS = "FIX_PAPER_SAFETY_FLAGS"

GATE_NAMES = [
    "PAPER_SAFETY",
    "ENVIRONMENT",
    "DHAN_AUTH",
    "PROVIDER_DATA",
    "FINAL30_LOCK",
    "FINAL30_TRADE_DATA",
    "LTP_FALLBACK_ELIGIBILITY",
    "CHECKPOINT_RESUME",
    "PAPER_SESSION",
    "PAPER_EXECUTION_LIFECYCLE",
    "FAST_MONITOR",
    "AUTO_APPROVAL",
    "MARKET_SESSION",
    "DECISION_JOURNAL_HEALTH",
]


@dataclass
class MorningAcceptanceGate:
    gate_name: str = ""
    status: str = UNKNOWN
    required: bool = True
    passed: bool = False
    blocker_code: str | None = None
    reason_code: str | None = None
    human_message: str = ""
    evidence: dict[str, Any] = field(default_factory=dict)
    next_safe_action: str = NEXT_CHECK_RUNTIME_INTEGRATION
    warnings: list[str] = field(default_factory=list)


@dataclass
class MorningAcceptanceReport:
    schema_version: str = SCHEMA_VERSION
    generated_at: str = ""
    trading_date: str = ""
    final_verdict: str = UNKNOWN
    ready_to_run_paper: bool = False
    can_start_now: bool = False
    can_resume_now: bool = False
    should_not_start: bool = True
    paper_entry_allowed: bool = False
    paper_runtime_allowed: bool = False
    primary_blocker: str | None = None
    blockers: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    next_safe_action: str = NEXT_CHECK_RUNTIME_INTEGRATION
    startup_resume_status: str = UNKNOWN
    runtime_integration_status: str = UNKNOWN
    provider_status: str = UNKNOWN
    final30_status: str = UNKNOWN
    fallback_status: str = UNKNOWN
    paper_execution_status: str = UNKNOWN
    gates: list[MorningAcceptanceGate] = field(default_factory=list)
    command_guidance: str = ""
    evidence_summary: str = ""


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _today_ist(now: datetime | None = None) -> str:
    return (now or _now_utc()).astimezone(IST).date().isoformat()


def _component(report: RuntimeIntegrationReport, name: str) -> Any | None:
    return (report.components or {}).get(name)


def _startup_step(plan: StartupResumePlan, name: str) -> Any | None:
    for step in plan.steps or []:
        if step.step_name == name:
            return step
    return None


def _component_gate(
    gate_name: str,
    comp: Any | None,
    *,
    required: bool = True,
    passed_when_ready: bool = True,
) -> MorningAcceptanceGate:
    if comp is None:
        return MorningAcceptanceGate(
            gate_name=gate_name,
            status=UNKNOWN if required else SKIPPED,
            required=required,
            passed=False,
            blocker_code=f"{gate_name}_MISSING" if required else None,
            human_message=f"{gate_name} component unavailable",
        )
    status = getattr(comp, "status", UNKNOWN)
    allowed = bool(getattr(comp, "allowed", False))
    blocker = getattr(comp, "blocker_code", None)
    passed = bool((status == READY and allowed) if passed_when_ready else allowed)
    gate_status = PASSED if passed else GATE_BLOCKED if blocker or status in {BLOCKED, PARTIAL} else WAITING
    return MorningAcceptanceGate(
        gate_name=gate_name,
        status=gate_status,
        required=required,
        passed=passed,
        blocker_code=blocker,
        reason_code=getattr(comp, "reason_code", None),
        human_message=getattr(comp, "human_message", ""),
        evidence=dict(getattr(comp, "evidence", {}) or {}),
        next_safe_action=getattr(comp, "next_safe_action", NEXT_CHECK_RUNTIME_INTEGRATION),
        warnings=list(getattr(comp, "warnings", []) or []),
    )


def _step_gate(gate_name: str, step: Any | None, *, required: bool = True) -> MorningAcceptanceGate:
    if step is None:
        return MorningAcceptanceGate(gate_name=gate_name, status=UNKNOWN, required=required, blocker_code=f"{gate_name}_STEP_MISSING")
    status = str(getattr(step, "status", UNKNOWN) or UNKNOWN)
    passed = status in {"READY", "ALREADY_DONE", "SKIPPED"}
    gate_status = PASSED if passed else GATE_BLOCKED if status == "BLOCKED" else WAITING if status in {"NEEDS_RUN", "STALE"} else UNKNOWN
    return MorningAcceptanceGate(
        gate_name=gate_name,
        status=gate_status,
        required=required,
        passed=passed,
        blocker_code=getattr(step, "blocker_code", None),
        reason_code=getattr(step, "reason_code", None),
        human_message=getattr(step, "human_message", ""),
        evidence=dict(getattr(step, "evidence", {}) or {}),
        next_safe_action=getattr(step, "next_safe_action", NEXT_CHECK_RUNTIME_INTEGRATION),
        warnings=list(getattr(step, "warnings", []) or []),
    )


def _build_gates(integration: RuntimeIntegrationReport, startup: StartupResumePlan) -> list[MorningAcceptanceGate]:
    provider = _component(integration, "provider_data_contract")
    final30 = _component(integration, "verified_final30_snapshot")
    lifecycle = _component(integration, "paper_execution_lifecycle")
    fallback = _component(integration, "provider_fallback_integration") or _component(integration, "ltp_derived_candles")
    gates = [
        _component_gate("PAPER_SAFETY", _component(integration, "runtime_truth_graph")),
        _step_gate("ENVIRONMENT", _startup_step(startup, "VERIFY_ENVIRONMENT")),
        _step_gate("DHAN_AUTH", _startup_step(startup, "VERIFY_DHAN_AUTH")),
        _component_gate("PROVIDER_DATA", provider),
        _component_gate("FINAL30_LOCK", final30),
        _component_gate("FINAL30_TRADE_DATA", final30),
        _component_gate("LTP_FALLBACK_ELIGIBILITY", fallback, required=False),
        _component_gate("CHECKPOINT_RESUME", _component(integration, "runtime_checkpoint")),
        _step_gate("PAPER_SESSION", _startup_step(startup, "CHECK_PAPER_SESSION")),
        _component_gate("PAPER_EXECUTION_LIFECYCLE", lifecycle),
        _step_gate("FAST_MONITOR", _startup_step(startup, "CHECK_FAST_MONITOR")),
        _step_gate("AUTO_APPROVAL", _startup_step(startup, "CHECK_AUTO_APPROVAL")),
        MorningAcceptanceGate(
            gate_name="MARKET_SESSION",
            status=GATE_BLOCKED if integration.final_status == INTEGRATION_SESSION_CLOSED_CLEAN else PASSED,
            required=True,
            passed=integration.final_status != INTEGRATION_SESSION_CLOSED_CLEAN,
            blocker_code="SESSION_CLOSED" if integration.final_status == INTEGRATION_SESSION_CLOSED_CLEAN else None,
            next_safe_action=NEXT_DO_NOT_START_SESSION_CLOSED if integration.final_status == INTEGRATION_SESSION_CLOSED_CLEAN else NEXT_CHECK_RUNTIME_INTEGRATION,
        ),
        _component_gate("DECISION_JOURNAL_HEALTH", _component(integration, "decision_journal"), required=False),
    ]

    if provider and getattr(provider, "blocker_code", None) == "DHAN_AUTH_FAILED":
        gates[2].status = WAITING
        gates[2].passed = False
        gates[2].blocker_code = "DHAN_AUTH_FAILED"
        gates[2].next_safe_action = NEXT_UPDATE_DHAN_TOKEN

    if final30:
        blocker = str(getattr(final30, "blocker_code", "") or "")
        reason = str(getattr(final30, "reason_code", "") or "")
        final30_ready = getattr(final30, "status", UNKNOWN) == READY and bool(getattr(final30, "allowed", False))
        if not final30_ready and ("LOCK" in blocker or "locked" in reason.lower()):
            gates[4].status = WAITING
            gates[4].passed = False
            gates[4].next_safe_action = NEXT_RUN_FINAL30_DISCOVERY
        elif not final30_ready and ("TRADE_DATA" in blocker or "trade_data" in reason.lower()):
            gates[5].status = WAITING
            gates[5].passed = False
            gates[5].next_safe_action = NEXT_RUN_FINAL30_HYDRATION_OR_REPLACEMENT

    return gates


def _gate(gates: list[MorningAcceptanceGate], name: str) -> MorningAcceptanceGate:
    return next((g for g in gates if g.gate_name == name), MorningAcceptanceGate(gate_name=name))


def _has_blocker(values: list[str], *needles: str) -> bool:
    hay = "|".join(str(v).upper() for v in values if v)
    return any(n.upper() in hay for n in needles)


def _derive_verdict(
    integration: RuntimeIntegrationReport,
    startup: StartupResumePlan,
    gates: list[MorningAcceptanceGate],
) -> tuple[str, str | None, str]:
    blockers = list(integration.blockers or []) + list(startup.blockers or [])
    primary = integration.primary_blocker or startup.primary_blocker
    lifecycle = _gate(gates, "PAPER_EXECUTION_LIFECYCLE")
    provider = _gate(gates, "PROVIDER_DATA")
    final30 = _gate(gates, "FINAL30_LOCK")
    final30_trade = _gate(gates, "FINAL30_TRADE_DATA")

    if integration.final_status == INTEGRATION_UNSAFE or startup.final_status == FINAL_UNSAFE:
        return UNSAFE, primary or "UNSAFE", NEXT_FIX_PAPER_SAFETY_FLAGS
    if startup.final_status == FINAL_SESSION_ALREADY_RUNNING:
        return SESSION_ALREADY_RUNNING, primary or "SESSION_ALREADY_RUNNING", NEXT_MONITOR_EXISTING_PAPER_SESSION
    if integration.final_status == INTEGRATION_SESSION_CLOSED_CLEAN or startup.final_status == FINAL_SESSION_CLOSED_CLEAN:
        return SESSION_CLOSED_CLEAN, primary or "SESSION_CLOSED", NEXT_DO_NOT_START_SESSION_CLOSED
    lifecycle_summary = lifecycle.evidence.get("paper_execution_lifecycle", {}) if isinstance(lifecycle.evidence, dict) else {}
    if lifecycle_summary.get("paper_exit_attention_required") or lifecycle.blocker_code in {"EXIT_REQUIRED", "MONITOR_STALE", "MISSING_STOP_LOSS", "MISSING_TARGET"}:
        return OPEN_POSITION_ATTENTION_REQUIRED, lifecycle.blocker_code or "PAPER_EXECUTION_LIFECYCLE", NEXT_CHECK_PAPER_EXECUTION_LIFECYCLE
    if lifecycle.blocker_code == "POSITION_OPEN" or int(lifecycle.evidence.get("open_positions_count") or 0) > 0:
        return SESSION_ALREADY_RUNNING, "SESSION_ALREADY_RUNNING", NEXT_MONITOR_EXISTING_PAPER_SESSION
    if _has_blocker(blockers + [provider.blocker_code or ""], "DHAN_AUTH", "AUTH_FAILED"):
        return WAITING_FOR_DHAN_AUTH, "DHAN_AUTH_FAILED", NEXT_UPDATE_DHAN_TOKEN
    if provider.status != PASSED:
        return WAITING_FOR_PROVIDER_DATA, provider.blocker_code or "PROVIDER_NOT_READY", NEXT_RUN_PROVIDER_HYDRATION
    if final30.status != PASSED and _has_blocker([final30.blocker_code or "", final30.reason_code or ""], "FINAL30_LOCK", "LOCK_MISSING", "NOT_LOCKED"):
        return WAITING_FOR_FINAL30, final30.blocker_code or "FINAL30_NOT_LOCKED", NEXT_RUN_FINAL30_DISCOVERY
    if final30_trade.status != PASSED and _has_blocker([final30_trade.blocker_code or "", final30_trade.reason_code or ""], "TRADE_DATA", "DATA_PARTIAL", "INSUFFICIENT"):
        return WAITING_FOR_FINAL30_TRADE_DATA, final30_trade.blocker_code or "FINAL30_TRADE_DATA_INSUFFICIENT", NEXT_RUN_FINAL30_HYDRATION_OR_REPLACEMENT
    if startup.should_not_start_new_session:
        return BLOCKED_NEEDS_ACTION, primary or "SHOULD_NOT_START", startup.next_safe_action or NEXT_CHECK_RUNTIME_INTEGRATION
    if (
        integration.final_status == READY_FOR_PAPER_RUNTIME
        and startup.final_status == FINAL_READY_TO_START
        and integration.paper_entry_allowed
        and integration.paper_runtime_allowed
        and startup.can_start
    ):
        return READY_TO_RUN_PAPER, None, "READY_TO_RUN_PAPER"
    if not primary and not blockers:
        return UNKNOWN, "READINESS_NOT_PROVEN", NEXT_CHECK_RUNTIME_INTEGRATION
    return BLOCKED_NEEDS_ACTION, primary or (blockers[0] if blockers else "BLOCKED_NEEDS_ACTION"), integration.next_safe_action or startup.next_safe_action or NEXT_CHECK_RUNTIME_INTEGRATION


def build_command_guidance(report: MorningAcceptanceReport) -> str:
    mapping = {
        READY_TO_RUN_PAPER: "All critical gates passed for PAPER runtime. Starting remains an operator action.",
        READY_BUT_MARKET_CLOSED: "Runtime is ready, but market is closed. Wait for market open; do not force a session.",
        BLOCKED_NEEDS_ACTION: "Resolve the primary blocker before starting paper runtime.",
        WAITING_FOR_DHAN_AUTH: "Update or verify Dhan token/auth; do not start paper runtime yet.",
        WAITING_FOR_PROVIDER_DATA: "Run provider hydration/check; do not start paper runtime yet.",
        WAITING_FOR_FINAL30: "Run Final30 discovery/lock validation before paper runtime.",
        WAITING_FOR_FINAL30_TRADE_DATA: "Run Final30 hydration or replacement before paper runtime.",
        SESSION_ALREADY_RUNNING: "Monitor existing paper session; do not start a duplicate session.",
        SESSION_CLOSED_CLEAN: "Session is closed cleanly; do not restart trading for this session.",
        OPEN_POSITION_ATTENTION_REQUIRED: "Check paper execution lifecycle and monitor/exit state before new entries.",
        UNSAFE: "Fix PAPER safety flags before any startup action.",
        UNKNOWN: "Readiness is unknown; inspect runtime integration and startup resume diagnostics.",
    }
    return mapping.get(report.final_verdict, mapping[UNKNOWN])


def _apply_startup_coordinator_gate(
    report: MorningAcceptanceReport,
    integration: RuntimeIntegrationReport,
) -> None:
    comp = _component(integration, "startup_coordinator")
    if comp is None:
        return
    evidence = comp.evidence if isinstance(comp.evidence, dict) else {}
    state = str(evidence.get("state") or comp.reason_code or "").upper()
    next_action = str(evidence.get("repair_action") or comp.next_safe_action or report.next_safe_action)
    primary = str(evidence.get("primary_blocker") or comp.blocker_code or report.primary_blocker or "") or None

    if state in {"PAPER_SESSION_START_ALLOWED", "READY_FOR_PAPER_RUNTIME", "PAPER_SESSION_RUNNING", "SYSTEM_READY_NO_VALID_SETUP"}:
        report.final_verdict = READY_TO_RUN_PAPER
        report.ready_to_run_paper = True
        report.can_start_now = state in {"PAPER_SESSION_START_ALLOWED", "READY_FOR_PAPER_RUNTIME"}
        report.can_resume_now = False
        report.should_not_start = not report.can_start_now
        report.primary_blocker = None
        report.next_safe_action = "READY_TO_RUN_PAPER" if report.can_start_now else "MONITOR_EXISTING_PAPER_SESSION"
    elif state == "SESSION_CLOSED_CLEAN":
        report.final_verdict = SESSION_CLOSED_CLEAN
        report.ready_to_run_paper = False
        report.can_start_now = False
        report.can_resume_now = False
        report.should_not_start = True
        report.primary_blocker = "SESSION_CLOSED"
        report.next_safe_action = NEXT_DO_NOT_START_SESSION_CLOSED
    elif state in {"PREMARKET_ARMED", "PRE_MARKET_SAFE"}:
        report.final_verdict = READY_BUT_MARKET_CLOSED
        report.ready_to_run_paper = False
        report.can_start_now = False
        report.can_resume_now = False
        report.should_not_start = True
        report.primary_blocker = primary
        report.next_safe_action = NEXT_WAIT_FOR_MARKET_OPEN
    elif state == "TRUE_BLOCKED_SAFETY":
        report.final_verdict = UNSAFE
        report.ready_to_run_paper = False
        report.can_start_now = False
        report.can_resume_now = False
        report.should_not_start = True
        report.primary_blocker = primary or "UNSAFE"
        report.next_safe_action = NEXT_FIX_PAPER_SAFETY_FLAGS
    elif state == "TRUE_EXTERNAL_PROVIDER_BLOCKER":
        report.final_verdict = WAITING_FOR_PROVIDER_DATA
        report.ready_to_run_paper = False
        report.can_start_now = False
        report.can_resume_now = False
        report.should_not_start = True
        report.primary_blocker = primary or "TRUE_EXTERNAL_PROVIDER_BLOCKER"
        report.next_safe_action = next_action
    elif state == "FINAL30_DISCOVERY_REQUIRED":
        report.final_verdict = WAITING_FOR_FINAL30
        report.ready_to_run_paper = False
        report.can_start_now = False
        report.can_resume_now = False
        report.should_not_start = True
        report.primary_blocker = primary or "FINAL30_NOT_LOCKED"
        report.next_safe_action = next_action
    elif state == "FINAL30_TRADE_DATA_REPAIR_REQUIRED":
        report.final_verdict = WAITING_FOR_FINAL30_TRADE_DATA
        report.ready_to_run_paper = False
        report.can_start_now = False
        report.can_resume_now = False
        report.should_not_start = True
        report.primary_blocker = primary or "FINAL30_TRADE_DATA_INSUFFICIENT"
        report.next_safe_action = next_action
    elif state == "PROVIDER_WARMING_UP":
        report.final_verdict = WAITING_FOR_PROVIDER_DATA
        report.ready_to_run_paper = False
        report.can_start_now = False
        report.can_resume_now = False
        report.should_not_start = True
        report.primary_blocker = primary or "PROVIDER_NOT_READY"
        report.next_safe_action = next_action

    if report.primary_blocker:
        report.blockers = list(dict.fromkeys(list(report.blockers or []) + [report.primary_blocker]))


def collect_morning_acceptance_report(
    *,
    now: datetime | None = None,
    dry_run: bool = True,
    runtime_integration_report: RuntimeIntegrationReport | None = None,
    startup_resume_plan: StartupResumePlan | None = None,
) -> MorningAcceptanceReport:
    now = now or _now_utc()
    integration = runtime_integration_report or collect_runtime_integration_report(now=now, dry_run=dry_run)
    startup = startup_resume_plan or build_startup_resume_plan(integration_report=integration, dry_run=dry_run)
    gates = _build_gates(integration, startup)
    verdict, blocker, next_action = _derive_verdict(integration, startup, gates)
    blockers = list(dict.fromkeys([b for b in list(integration.blockers or []) + list(startup.blockers or []) + ([blocker] if blocker else []) if b]))
    warnings = list(dict.fromkeys(list(integration.warnings or []) + list(startup.warnings or []) + [w for g in gates for w in g.warnings]))

    provider_comp = _component(integration, "provider_data_contract")
    final30_comp = _component(integration, "verified_final30_snapshot")
    fallback_comp = _component(integration, "provider_fallback_integration") or _component(integration, "ltp_derived_candles")
    lifecycle_comp = _component(integration, "paper_execution_lifecycle")

    report = MorningAcceptanceReport(
        generated_at=now.isoformat(),
        trading_date=_today_ist(now),
        final_verdict=verdict,
        ready_to_run_paper=verdict == READY_TO_RUN_PAPER,
        can_start_now=bool(verdict == READY_TO_RUN_PAPER and startup.can_start and not startup.should_not_start_new_session),
        can_resume_now=bool(verdict == READY_TO_RUN_PAPER and startup.can_resume and not startup.should_not_start_new_session),
        should_not_start=bool(verdict != READY_TO_RUN_PAPER or startup.should_not_start_new_session),
        paper_entry_allowed=bool(integration.paper_entry_allowed),
        paper_runtime_allowed=bool(integration.paper_runtime_allowed),
        primary_blocker=blocker,
        blockers=blockers,
        warnings=warnings,
        next_safe_action=next_action,
        startup_resume_status=startup.final_status,
        runtime_integration_status=integration.final_status,
        provider_status=getattr(provider_comp, "status", UNKNOWN) if provider_comp else UNKNOWN,
        final30_status=getattr(final30_comp, "status", UNKNOWN) if final30_comp else UNKNOWN,
        fallback_status=getattr(fallback_comp, "status", UNKNOWN) if fallback_comp else UNKNOWN,
        paper_execution_status=getattr(lifecycle_comp, "status", UNKNOWN) if lifecycle_comp else UNKNOWN,
        gates=gates,
        evidence_summary="|".join(f"{g.gate_name}={g.status}(passed={g.passed})" for g in gates),
    )
    _apply_startup_coordinator_gate(report, integration)
    report.command_guidance = build_command_guidance(report)
    return report


def morning_acceptance_report_to_dict(report: MorningAcceptanceReport) -> dict[str, Any]:
    d = asdict(report)
    d["gates"] = [asdict(g) for g in report.gates]
    return d


def render_morning_acceptance_human(report: MorningAcceptanceReport) -> str:
    lines = [
        f"MORNING_ACCEPTANCE: {report.final_verdict}",
        f"READY_TO_RUN_PAPER: {str(report.ready_to_run_paper).lower()}",
        f"CAN_START_NOW: {str(report.can_start_now).lower()}",
        f"CAN_RESUME_NOW: {str(report.can_resume_now).lower()}",
        f"PRIMARY_BLOCKER: {report.primary_blocker or 'NONE'}",
        f"NEXT_SAFE_ACTION: {report.next_safe_action}",
        f"COMMAND_GUIDANCE: {report.command_guidance}",
        f"RUNTIME_INTEGRATION: {report.runtime_integration_status}",
        f"STARTUP_RESUME: {report.startup_resume_status}",
    ]
    if report.blockers:
        lines.append(f"BLOCKERS: {'; '.join(report.blockers)}")
    if report.warnings:
        lines.append(f"WARNINGS: {'; '.join(report.warnings[:6])}")
    lines.append("GATES:")
    for gate in report.gates:
        marker = "OK" if gate.passed else "XX" if gate.required else "--"
        lines.append(f"  [{marker}] {gate.gate_name}: {gate.status} blocker={gate.blocker_code or '-'} next={gate.next_safe_action}")
    return "\n".join(lines)


def safe_collect_morning_acceptance_report(*, now: datetime | None = None, dry_run: bool = True) -> MorningAcceptanceReport:
    try:
        return collect_morning_acceptance_report(now=now, dry_run=dry_run)
    except Exception as exc:
        now = now or _now_utc()
        report = MorningAcceptanceReport(
            generated_at=now.isoformat(),
            trading_date=_today_ist(now),
            final_verdict=UNKNOWN,
            ready_to_run_paper=False,
            can_start_now=False,
            can_resume_now=False,
            should_not_start=True,
            primary_blocker="MORNING_ACCEPTANCE_COLLECTOR_ERROR",
            blockers=["MORNING_ACCEPTANCE_COLLECTOR_ERROR"],
            warnings=[str(exc)[:160]],
            next_safe_action=NEXT_CHECK_RUNTIME_INTEGRATION,
        )
        report.command_guidance = build_command_guidance(report)
        return report
