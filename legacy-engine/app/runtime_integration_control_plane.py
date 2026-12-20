from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

from app.runtime_truth_graph import (
    collect_truth_graph,
    RuntimeTruthGraph,
    GREEN_READY_PAPER_ENTRY_ALLOWED,
    BLOCKED_PROVIDER_FAILED,
    BLOCKED_FINAL30_TRADE_DATA_INSUFFICIENT,
    BLOCKED_FAST_MONITOR_STALE,
    BLOCKED_RUNTIME_CONTRADICTION,
    CLOSED_SESSION_NO_NEW_ENTRIES,
    YELLOW_NO_VALID_SETUP,
    UNKNOWN_NEEDS_OPERATOR_REVIEW,
)
from app.verified_final30_snapshot import (
    build_verified_final30_snapshot,
    VerifiedFinal30Snapshot,
    SNAPSHOT_TRADE_DATA_READY,
    SNAPSHOT_LOCK_MISSING,
    SNAPSHOT_PROVIDER_UNAVAILABLE,
    SNAPSHOT_DATA_PARTIAL,
    SNAPSHOT_NOT_TRADE_READY,
)
from app.auto_healer_action_graph import (
    calculate_action_recommendation,
    ActionReport,
    ActionVerdict,
)
from app.runtime_checkpoint import (
    compute_resume_plan,
)
from app.ltp_derived_candles import (
    evaluate_ltp_derived_coverage,
    ltp_samples_from_cache_snapshot,
    build_ltp_derived_candles,
    LtpDerivedCoverageReport,
)
from app.paper_execution_lifecycle import (
    build_paper_execution_lifecycle_report,
    PaperExecutionLifecycleReport,
    LIFECYCLE_NO_POSITION,
    LIFECYCLE_ENTRY_CONFIRMED,
    LIFECYCLE_POSITION_OPEN_MONITORED,
    LIFECYCLE_MONITOR_STALE,
    LIFECYCLE_EXIT_REQUIRED,
    LIFECYCLE_EXITED_CLEAN,
    LIFECYCLE_BLOCKED,
    LIFECYCLE_INVALID,
)
from app.paper_execution_integration import (
    NEXT_CHECK_FAST_MONITOR,
    NEXT_CHECK_PAPER_EXIT_LIFECYCLE,
    NEXT_CHECK_POSITION_PROTECTION,
    build_read_only_paper_execution_lifecycle_report,
    paper_execution_lifecycle_summary,
)
from app.decision_journal import (
    inspect_learning_files,
    build_decision_journal_report,
    LearningCleanupReport,
    DecisionJournalReport,
)
from app.provider_fallback_integration import (
    build_provider_fallback_integration_report,
    build_fallback_component_from_integration_report,
    ProviderFallbackIntegrationReport,
    load_provider_fallback_inputs,
)
from app.paper_auto_approval_state import STALE_AUTO_APPROVAL_NEUTRALIZER_COMMAND

IST = ZoneInfo("Asia/Kolkata")

SCHEMA_VERSION = "cp-integration-v1"

# ---------------------------------------------------------------------------
# Status constants
# ---------------------------------------------------------------------------
READY = "READY"
BLOCKED = "BLOCKED"
STALE = "STALE"
PARTIAL = "PARTIAL"
NOT_AVAILABLE = "NOT_AVAILABLE"
UNKNOWN = "UNKNOWN"

# ---------------------------------------------------------------------------
# Final status constants
# ---------------------------------------------------------------------------
READY_FOR_PAPER_RUNTIME = "READY_FOR_PAPER_RUNTIME"
READY_BUT_WAITING = "READY_BUT_WAITING"
BLOCKED_NEEDS_ACTION = "BLOCKED_NEEDS_ACTION"
SESSION_CLOSED_CLEAN = "SESSION_CLOSED_CLEAN"
UNSAFE = "UNSAFE"
FINAL_UNKNOWN = "UNKNOWN"

# ---------------------------------------------------------------------------
# Next safe action constants
# ---------------------------------------------------------------------------
NEXT_RUN_PROVIDER_HYDRATION = "RUN_PROVIDER_HYDRATION"
NEXT_FIX_DHAN_AUTH = "FIX_DHAN_AUTH"
NEXT_RUN_FINAL30_DISCOVERY = "RUN_FINAL30_DISCOVERY"
NEXT_HEAL_FAST_MONITOR = "HEAL_FAST_MONITOR"
NEXT_WAIT_FOR_PROVIDER_RECOVERY = "WAIT_FOR_PROVIDER_RECOVERY"
NEXT_FIX_PAPER_SAFETY = "FIX_PAPER_SAFETY_FLAGS"
NEXT_HALT_RESUME_BLOCKED = "HALT_RESUME_BLOCKED"
NEXT_NO_NEW_ENTRIES_SESSION_CLOSED = "NO_NEW_ENTRIES_SESSION_CLOSED"
NEXT_RUN_AUTO_HEALER_DRY = "DRY_RUN_AUTO_HEALER"
NEXT_AUTO_HEALER_STATUS = "nse-auto-healer --status"
NEXT_OPERATOR_REVIEW = "OPERATOR_REVIEW_REQUIRED"
NEXT_EVALUATE_FALLBACK_CANDIDATE = "EVALUATE_LTP_FALLBACK_CANDIDATE"
NEXT_RUN_FINAL30_HYDRATION_OR_REPLACEMENT = "RUN_FINAL30_HYDRATION_OR_REPLACEMENT"
NEXT_REVIEW_PAPER_EXIT_REQUIRED = "REVIEW_PAPER_EXIT_REQUIRED"
NEXT_RUN_FINAL30_LTP_REFRESH = "RUN_FINAL30_LTP_REFRESH"
NEXT_RUN_FINAL30_CANDLE_HYDRATION = "RUN_FINAL30_CANDLE_HYDRATION"

# ---------------------------------------------------------------------------
# Dataclasses
# ---------------------------------------------------------------------------
@dataclass
class IntegrationComponentStatus:
    component_name: str = ""
    status: str = UNKNOWN
    allowed: bool = False
    blocker_code: str | None = None
    reason_code: str | None = None
    human_message: str = ""
    evidence: dict[str, Any] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    next_safe_action: str = NEXT_AUTO_HEALER_STATUS


@dataclass
class RuntimeIntegrationReport:
    schema_version: str = SCHEMA_VERSION
    generated_at: str = ""
    trading_date: str = ""
    final_status: str = FINAL_UNKNOWN
    paper_entry_allowed: bool = False
    paper_runtime_allowed: bool = False
    paper_exit_attention_required: bool = False
    can_start_new_session: bool = False
    can_resume_existing_session: bool = False
    should_run_auto_healer: bool = False
    should_use_ltp_derived_fallback: bool = False
    should_block_due_to_execution_lifecycle: bool = False
    primary_blocker: str | None = None
    blockers: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    next_safe_action: str = NEXT_AUTO_HEALER_STATUS
    components: dict[str, IntegrationComponentStatus] = field(default_factory=dict)
    source_modules: list[str] = field(default_factory=list)
    evidence_summary: str = ""


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _now_iso() -> str:
    return _now_utc().isoformat()


def _today_ist() -> str:
    return _now_utc().astimezone(IST).date().isoformat()


def _as_int(value: Any, default: int = 0) -> int:
    try:
        if value in {None, ""}:
            return default
        return int(value)
    except Exception:
        return default


def _read_json_read_only(name: str, default: Any) -> Any:
    from pathlib import Path
    import json
    try:
        path = Path(__file__).resolve().parents[1] / "data" / name
        if not path.exists() or not path.is_file():
            return default
        return json.loads(path.read_text())
    except Exception:
        return default


# ---------------------------------------------------------------------------
# Component collectors
# ---------------------------------------------------------------------------
def component_from_runtime_truth(
    graph: RuntimeTruthGraph | None = None,
) -> IntegrationComponentStatus:
    try:
        if graph is None:
            graph = collect_truth_graph()
        verdict = graph.verdict or UNKNOWN_NEEDS_OPERATOR_REVIEW
        evidence = {
            "verdict": verdict,
            "verdict_reason": graph.verdict_reason,
            "trading_mode": graph.safety.trading_mode,
            "live_not_allowed": graph.safety.LIVE_NOT_ALLOWED,
            "live_order_enabled": graph.safety.live_order_enabled,
            "allow_live_trading": graph.safety.allow_live_trading,
            "real_broker_order_path_called": graph.safety.real_broker_order_path_called,
            "credentials_printed": graph.safety.credentials_printed,
            "contradictions_blocking": len(graph.contradictions.blocking_contradictions),
            "contradictions_warnings": len(graph.contradictions.warning_contradictions),
        }
        warnings: list[str] = []
        if graph.contradictions.warning_contradictions:
            warnings = graph.contradictions.warning_contradictions[:3]

        if verdict in (BLOCKED_RUNTIME_CONTRADICTION,):
            return IntegrationComponentStatus(
                component_name="runtime_truth_graph",
                status=BLOCKED,
                allowed=False,
                blocker_code=verdict,
                reason_code=graph.verdict_reason,
                human_message=f"Runtime contradiction blocks: {graph.verdict_reason}",
                evidence=evidence,
                warnings=warnings,
                next_safe_action=NEXT_FIX_PAPER_SAFETY,
            )
        if verdict == GREEN_READY_PAPER_ENTRY_ALLOWED:
            return IntegrationComponentStatus(
                component_name="runtime_truth_graph",
                status=READY,
                allowed=True,
                blocker_code=None,
                reason_code="all_gates_pass",
                human_message="Runtime truth graph: all gates pass",
                evidence=evidence,
                next_safe_action="EVALUATE_DATA_READY_SYMBOLS",
            )
        if verdict == CLOSED_SESSION_NO_NEW_ENTRIES:
            return IntegrationComponentStatus(
                component_name="runtime_truth_graph",
                status=NOT_AVAILABLE,
                allowed=False,
                blocker_code="SESSION_CLOSED",
                reason_code="session_closed_clean",
                human_message="Session closed clean, no new entries",
                evidence=evidence,
                next_safe_action=NEXT_NO_NEW_ENTRIES_SESSION_CLOSED,
            )
        if verdict == BLOCKED_PROVIDER_FAILED:
            return IntegrationComponentStatus(
                component_name="runtime_truth_graph",
                status=BLOCKED,
                allowed=False,
                blocker_code="PROVIDER_FAILED",
                reason_code=graph.verdict_reason,
                human_message=f"Provider failed: {graph.verdict_reason}",
                evidence=evidence,
                next_safe_action=NEXT_RUN_PROVIDER_HYDRATION,
            )
        if verdict in (BLOCKED_FINAL30_TRADE_DATA_INSUFFICIENT,):
            return IntegrationComponentStatus(
                component_name="runtime_truth_graph",
                status=BLOCKED,
                allowed=False,
                blocker_code="FINAL30_TRADE_DATA_INSUFFICIENT",
                reason_code=graph.verdict_reason,
                human_message=f"Final30 trade data insufficient: {graph.verdict_reason}",
                evidence=evidence,
                next_safe_action=NEXT_RUN_FINAL30_HYDRATION_OR_REPLACEMENT,
            )
        if verdict == BLOCKED_FAST_MONITOR_STALE:
            return IntegrationComponentStatus(
                component_name="runtime_truth_graph",
                status=BLOCKED,
                allowed=False,
                blocker_code="FAST_MONITOR_STALE",
                reason_code=graph.verdict_reason,
                human_message=f"Fast monitor stale: {graph.verdict_reason}",
                evidence=evidence,
                next_safe_action=NEXT_HEAL_FAST_MONITOR,
            )
        if verdict == YELLOW_NO_VALID_SETUP:
            reason_text = str(graph.verdict_reason or "")
            blockers = [str(item) for item in (graph.risk.safety_blockers or []) if item]
            if "AUTO_APPROVAL_WITHOUT_SESSION" in reason_text or "AUTO_APPROVAL_WITHOUT_SESSION" in blockers:
                return IntegrationComponentStatus(
                    component_name="runtime_truth_graph",
                    status=BLOCKED,
                    allowed=False,
                    blocker_code="AUTO_APPROVAL_WITHOUT_SESSION",
                    reason_code=graph.verdict_reason,
                    human_message=f"Auto-approval is running without an active paper session: {graph.verdict_reason}",
                    evidence=evidence,
                    warnings=warnings,
                    next_safe_action=STALE_AUTO_APPROVAL_NEUTRALIZER_COMMAND,
                )
            if "SESSION_NOT_RUNNING" in reason_text or "SESSION_NOT_RUNNING" in blockers:
                return IntegrationComponentStatus(
                    component_name="runtime_truth_graph",
                    status=PARTIAL,
                    allowed=False,
                    blocker_code="SESSION_NOT_RUNNING",
                    reason_code=graph.verdict_reason,
                    human_message=f"Paper session is not running: {graph.verdict_reason}",
                    evidence=evidence,
                    warnings=warnings,
                    next_safe_action="START_PAPER_SESSION",
                )
            return IntegrationComponentStatus(
                component_name="runtime_truth_graph",
                status=PARTIAL,
                allowed=False,
                blocker_code="NO_VALID_SETUP",
                reason_code=graph.verdict_reason,
                human_message=f"No valid setup: {graph.verdict_reason}",
                evidence=evidence,
                next_safe_action=NEXT_OPERATOR_REVIEW,
            )
        return IntegrationComponentStatus(
            component_name="runtime_truth_graph",
            status=UNKNOWN,
            allowed=False,
            blocker_code="UNKNOWN_VERDICT",
            reason_code=verdict,
            human_message=f"Unknown verdict: {verdict}",
            evidence=evidence,
            next_safe_action=NEXT_OPERATOR_REVIEW,
        )
    except Exception as e:
        return IntegrationComponentStatus(
            component_name="runtime_truth_graph",
            status=UNKNOWN,
            allowed=False,
            blocker_code="COLLECTOR_ERROR",
            reason_code=str(e),
            human_message=f"Error collecting runtime truth: {e}",
            next_safe_action=NEXT_OPERATOR_REVIEW,
        )



def _canonical_final30_authoritative_ready(graph: RuntimeTruthGraph) -> bool:
    """True only when current canonical Final30 itself proves entry data readiness.

    This does not override authentication failure, hard provider failure,
    runtime safety, execution lifecycle, monitor, risk, or session blockers.
    """
    final30 = graph.final30

    lock_status = str(getattr(final30, "lock_status", "") or "").upper()
    trade_status = str(
        getattr(final30, "trade_data_status", "") or ""
    ).upper()

    count = _as_int(getattr(final30, "count", 0))
    ready = _as_int(
        getattr(final30, "trade_data_ready_count", 0)
    )
    threshold = max(
        1,
        _as_int(
            getattr(final30, "min_trade_ready_final30", 20)
            or 20
        ),
    )

    blocker = getattr(final30, "blocker", None)

    return bool(
        lock_status == "LOCKED"
        and count == 30
        and trade_status == "FINAL30_TRADE_DATA_READY"
        and ready >= threshold
        and not blocker
    )


def component_from_provider_contract(
    graph: RuntimeTruthGraph | None = None,
) -> IntegrationComponentStatus:
    try:
        if graph is None:
            graph = collect_truth_graph()
        provider_state = graph.provider.provider_readiness_state
        evidence = {
            "provider_status": graph.provider.provider_status,
            "provider_readiness_state": provider_state,
            "ltp_count": graph.provider.ltp_count,
            "ltp_missing_count": graph.provider.ltp_missing_count,
            "candle_count": graph.provider.candle_count,
            "candle_missing_count": graph.provider.candle_missing_count,
            "candle_stale_count": graph.provider.candle_stale_count,
            "cooldown_active": graph.provider.cooldown_active,
            "cooldown_until": graph.provider.cooldown_until,
            "market_data_router": graph.provider.market_data_router,
            "provider_intelligence_summary": graph.provider.provider_intelligence_summary,
        }
        warnings: list[str] = []
        if graph.provider.cooldown_active:
            warnings.append(f"provider_cooldown_active_until_{graph.provider.cooldown_until}")
        if graph.provider.candle_stale_count > 0:
            warnings.append(f"stale_candles={graph.provider.candle_stale_count}")
        router = graph.provider.market_data_router if isinstance(graph.provider.market_data_router, dict) else {}
        if router.get("provider_disagreement_count"):
            warnings.append(f"provider_disagreement_count={router.get('provider_disagreement_count')}")
        intelligence = router.get("provider_intelligence_summary") if isinstance(router.get("provider_intelligence_summary"), dict) else graph.provider.provider_intelligence_summary
        if isinstance(intelligence, dict) and intelligence.get("provider_intelligence_status"):
            warnings.append(f"provider_intelligence_status={intelligence.get('provider_intelligence_status')}")

        if "AUTH_FAILED" in provider_state:
            return IntegrationComponentStatus(
                component_name="provider_data_contract",
                status=BLOCKED,
                allowed=False,
                blocker_code="DHAN_AUTH_FAILED",
                reason_code=provider_state,
                human_message="Dhan authentication failed",
                evidence=evidence,
                next_safe_action=NEXT_FIX_DHAN_AUTH,
            )
        if "FAILED" in provider_state:
            return IntegrationComponentStatus(
                component_name="provider_data_contract",
                status=BLOCKED,
                allowed=False,
                blocker_code="PROVIDER_FAILED",
                reason_code=provider_state,
                human_message=f"Provider failed: {provider_state}",
                evidence=evidence,
                next_safe_action=NEXT_RUN_PROVIDER_HYDRATION,
            )
        ready_states = {"CORE_DATA_READY", "PROVIDER_READY", "PROVIDER_FRESH_ENOUGH"}
        if provider_state in ready_states:
            return IntegrationComponentStatus(
                component_name="provider_data_contract",
                status=READY,
                allowed=True,
                blocker_code=None,
                reason_code=provider_state,
                human_message=f"Provider ready: {provider_state}",
                evidence=evidence,
                warnings=warnings,
                next_safe_action="PROVIDER_READY_FOR_TRADING",
            )
        if _canonical_final30_authoritative_ready(graph):
            warnings.append(
                "PROVIDER_PARTIAL_READY_FINAL30_THRESHOLD_SATISFIED"
            )
            return IntegrationComponentStatus(
                component_name="provider_data_contract",
                status=READY,
                allowed=True,
                blocker_code=None,
                reason_code=(
                    f"{provider_state}:"
                    "FINAL30_AUTHORITATIVE_THRESHOLD_READY"
                ),
                human_message=(
                    "Broader provider state is partial/stale, but "
                    "current canonical Final30 independently satisfies "
                    "the configured trade-ready threshold"
                ),
                evidence={
                    **evidence,
                    "canonical_final30_authoritative": True,
                    "final30_count": graph.final30.count,
                    "final30_trade_data_ready_count":
                        graph.final30.trade_data_ready_count,
                    "final30_min_trade_ready":
                        graph.final30.min_trade_ready_final30,
                    "final30_trade_data_status":
                        graph.final30.trade_data_status,
                },
                warnings=warnings,
                next_safe_action="EVALUATE_DATA_READY_SYMBOLS",
            )

        return IntegrationComponentStatus(
            component_name="provider_data_contract",
            status=PARTIAL,
            allowed=False,
            blocker_code="PROVIDER_NOT_READY",
            reason_code=provider_state,
            human_message=f"Provider not ready: {provider_state}",
            evidence=evidence,
            warnings=warnings,
            next_safe_action=NEXT_WAIT_FOR_PROVIDER_RECOVERY,
        )
    except Exception as e:
        return IntegrationComponentStatus(
            component_name="provider_data_contract",
            status=UNKNOWN,
            allowed=False,
            blocker_code="COLLECTOR_ERROR",
            reason_code=str(e),
            human_message=f"Error collecting provider contract: {e}",
            next_safe_action=NEXT_OPERATOR_REVIEW,
        )


def component_from_final30_snapshot(
    snapshot: VerifiedFinal30Snapshot | None = None,
) -> IntegrationComponentStatus:
    try:
        if snapshot is None:
            snapshot = build_verified_final30_snapshot()
        evidence = {
            "snapshot_status": snapshot.snapshot_status,
            "final30_lock_status": snapshot.final30_lock_status,
            "final30_count": snapshot.final30_count,
            "trade_data_ready_count": snapshot.trade_data_ready_count,
            "min_trade_ready_final30": snapshot.min_trade_ready_final30,
            "ltp_ready_count": snapshot.ltp_ready_count,
            "ltp_missing_count": snapshot.ltp_missing_count,
            "ltp_stale_count": snapshot.ltp_stale_count,
            "candle_ready_count": snapshot.candle_ready_count,
            "candle_missing_count": snapshot.candle_missing_count,
            "candle_stale_count": snapshot.candle_stale_count,
            "blocker": snapshot.blocker,
        }
        warnings = list(snapshot.warnings)

        if snapshot.snapshot_status == SNAPSHOT_TRADE_DATA_READY:
            return IntegrationComponentStatus(
                component_name="verified_final30_snapshot",
                status=READY,
                allowed=True,
                blocker_code=None,
                reason_code=f"trade_data_ready={snapshot.trade_data_ready_count}/{snapshot.min_trade_ready_final30}",
                human_message="Final30 trade data ready",
                evidence=evidence,
                next_safe_action="EVALUATE_DATA_READY_SYMBOLS",
            )
        if snapshot.snapshot_status == SNAPSHOT_LOCK_MISSING:
            return IntegrationComponentStatus(
                component_name="verified_final30_snapshot",
                status=BLOCKED,
                allowed=False,
                blocker_code="FINAL30_LOCK_MISSING",
                reason_code="final30_not_locked",
                human_message="Final30 lock missing",
                evidence=evidence,
                next_safe_action=NEXT_RUN_FINAL30_DISCOVERY,
            )
        if snapshot.snapshot_status == SNAPSHOT_PROVIDER_UNAVAILABLE:
            return IntegrationComponentStatus(
                component_name="verified_final30_snapshot",
                status=BLOCKED,
                allowed=False,
                blocker_code="PROVIDER_UNAVAILABLE",
                reason_code="provider_unavailable_for_final30",
                human_message="Provider unavailable for Final30 verification",
                evidence=evidence,
                next_safe_action=NEXT_RUN_PROVIDER_HYDRATION,
            )
        if snapshot.snapshot_status in (SNAPSHOT_DATA_PARTIAL, SNAPSHOT_NOT_TRADE_READY):
            return IntegrationComponentStatus(
                component_name="verified_final30_snapshot",
                status=PARTIAL,
                allowed=False,
                blocker_code=snapshot.blocker or "FINAL30_DATA_INSUFFICIENT",
                reason_code=snapshot.snapshot_status,
                human_message=f"Final30 data partial/not ready: {snapshot.trade_data_ready_count}/{snapshot.min_trade_ready_final30}",
                evidence=evidence,
                warnings=warnings,
                next_safe_action=NEXT_RUN_FINAL30_HYDRATION_OR_REPLACEMENT,
            )
        return IntegrationComponentStatus(
            component_name="verified_final30_snapshot",
            status=UNKNOWN,
            allowed=False,
            blocker_code="UNKNOWN_SNAPSHOT_STATUS",
            reason_code=snapshot.snapshot_status,
            human_message=f"Unknown snapshot status: {snapshot.snapshot_status}",
            evidence=evidence,
            next_safe_action=NEXT_OPERATOR_REVIEW,
        )
    except Exception as e:
        return IntegrationComponentStatus(
            component_name="verified_final30_snapshot",
            status=UNKNOWN,
            allowed=False,
            blocker_code="COLLECTOR_ERROR",
            reason_code=str(e),
            human_message=f"Error collecting Final30 snapshot: {e}",
            next_safe_action=NEXT_OPERATOR_REVIEW,
        )


def component_from_auto_healer_report(
    report: ActionReport | None = None,
    graph: RuntimeTruthGraph | None = None,
) -> IntegrationComponentStatus:
    try:
        if report is None:
            report = calculate_action_recommendation(truth_graph=graph, dry_run=True)
        evidence = {
            "action_name": report.action_name,
            "action_verdict": report.action_verdict,
            "dry_run": report.dry_run,
            "safe_to_run": report.safe_to_run,
            "state_changed": report.state_changed,
            "blockers": list(report.blockers),
        }
        warnings: list[str] = []
        if not report.safe_to_run:
            warnings.extend(report.blockers[:3])

        if report.action_verdict in (
            ActionVerdict.NO_ACTION_AVAILABLE.value,
            ActionVerdict.NOT_APPLICABLE.value,
        ):
            return IntegrationComponentStatus(
                component_name="auto_healer_action_graph",
                status=READY,
                allowed=True,
                blocker_code=None,
                reason_code=f"verdict={report.action_verdict}",
                human_message="No auto-healer action required",
                evidence=evidence,
                next_safe_action=NEXT_AUTO_HEALER_STATUS,
            )
        if report.action_verdict in (
            ActionVerdict.DRY_RUN_ONLY.value,
            ActionVerdict.SAFE_BLOCKED.value,
        ):
            return IntegrationComponentStatus(
                component_name="auto_healer_action_graph",
                status=PARTIAL,
                allowed=False,
                blocker_code="DRY_RUN_ONLY",
                reason_code=f"action={report.action_name}",
                human_message=f"Auto-healer dry-run: would execute {report.action_name}",
                evidence=evidence,
                warnings=warnings,
                next_safe_action=NEXT_RUN_AUTO_HEALER_DRY,
            )
        if report.action_verdict in (
            ActionVerdict.NOT_SAFE_TO_RUN.value,
            ActionVerdict.FAILED_WITH_REASON.value,
        ):
            return IntegrationComponentStatus(
                component_name="auto_healer_action_graph",
                status=BLOCKED,
                allowed=False,
                blocker_code=report.action_verdict,
                reason_code=f"action={report.action_name}",
                human_message=f"Auto-healer not safe or failed: {report.operator_message or report.action_verdict}",
                evidence=evidence,
                warnings=warnings,
                next_safe_action=NEXT_OPERATOR_REVIEW,
            )
        if report.action_verdict in (
            ActionVerdict.SUCCESS.value,
            ActionVerdict.PARTIAL_SUCCESS.value,
        ):
            return IntegrationComponentStatus(
                component_name="auto_healer_action_graph",
                status=READY,
                allowed=True,
                blocker_code=None,
                reason_code=f"action={report.action_name}",
                human_message=f"Auto-healer action {report.action_name} succeeded",
                evidence=evidence,
                next_safe_action=NEXT_AUTO_HEALER_STATUS,
            )
        return IntegrationComponentStatus(
            component_name="auto_healer_action_graph",
            status=UNKNOWN,
            allowed=False,
            blocker_code="UNKNOWN_VERDICT",
            reason_code=report.action_verdict,
            human_message=f"Unknown auto-healer verdict: {report.action_verdict}",
            evidence=evidence,
            next_safe_action=NEXT_OPERATOR_REVIEW,
        )
    except Exception as e:
        return IntegrationComponentStatus(
            component_name="auto_healer_action_graph",
            status=UNKNOWN,
            allowed=False,
            blocker_code="COLLECTOR_ERROR",
            reason_code=str(e),
            human_message=f"Error collecting auto-healer report: {e}",
            next_safe_action=NEXT_OPERATOR_REVIEW,
        )


def component_from_checkpoint_resume_plan(
    plan: dict[str, Any] | None = None,
    graph: RuntimeTruthGraph | None = None,
) -> IntegrationComponentStatus:
    try:
        if plan is None:
            plan = compute_resume_plan(graph=graph, check_only=True)
        evidence = {
            "trading_date": plan.get("trading_date", "unknown"),
            "checkpoint_trading_date": plan.get("checkpoint_trading_date", "unknown"),
            "today_changed": plan.get("today_changed", False),
            "can_resume": plan.get("can_resume", False),
            "completed_stages": len(plan.get("completed_stages", [])),
            "failed_stage": plan.get("failed_stage"),
            "next_stage_to_run": plan.get("next_stage_to_run"),
        }
        cannot_resume_reasons: list[str] = plan.get("cannot_resume_reasons", [])
        warnings: list[str] = []
        if plan.get("today_changed"):
            warnings.append("checkpoint_trading_date_changed")

        if plan.get("today_changed"):
            return IntegrationComponentStatus(
                component_name="runtime_checkpoint",
                status=BLOCKED,
                allowed=False,
                blocker_code="CHECKPOINT_TRADING_DATE_MISMATCH",
                reason_code=";".join(cannot_resume_reasons) if cannot_resume_reasons else "today_changed",
                human_message="Checkpoint trading date is stale; resume blocked",
                evidence=evidence,
                warnings=warnings,
                next_safe_action=NEXT_HALT_RESUME_BLOCKED,
            )
        if cannot_resume_reasons:
            if "SESSION_CLOSED_CLEAN" in cannot_resume_reasons:
                return IntegrationComponentStatus(
                    component_name="runtime_checkpoint",
                    status=NOT_AVAILABLE,
                    allowed=False,
                    blocker_code="SESSION_CLOSED_CLEAN",
                    reason_code=";".join(cannot_resume_reasons),
                    human_message="Session closed clean, checkpoint resume not applicable",
                    evidence=evidence,
                    next_safe_action=NEXT_NO_NEW_ENTRIES_SESSION_CLOSED,
                )
            if any("SAFETY" in r.upper() or "LIVE" in r.upper() for r in cannot_resume_reasons):
                return IntegrationComponentStatus(
                    component_name="runtime_checkpoint",
                    status=BLOCKED,
                    allowed=False,
                    blocker_code="CHECKPOINT_SAFETY_BLOCKED",
                    reason_code=";".join(cannot_resume_reasons),
                    human_message=f"Checkpoint resume blocked: {'; '.join(cannot_resume_reasons)}",
                    evidence=evidence,
                    next_safe_action=NEXT_FIX_PAPER_SAFETY,
                )
            return IntegrationComponentStatus(
                component_name="runtime_checkpoint",
                status=BLOCKED,
                allowed=False,
                blocker_code="CHECKPOINT_CANNOT_RESUME",
                reason_code=";".join(cannot_resume_reasons),
                human_message=f"Checkpoint cannot resume: {'; '.join(cannot_resume_reasons)}",
                evidence=evidence,
                next_safe_action=str(plan.get("next_safe_action", NEXT_HALT_RESUME_BLOCKED)),
            )

        failed_stage = plan.get("failed_stage")
        if plan.get("can_resume") and failed_stage:
            return IntegrationComponentStatus(
                component_name="runtime_checkpoint",
                status=PARTIAL,
                allowed=False,
                blocker_code="CHECKPOINT_STAGE_INCOMPLETE",
                reason_code=f"resume_from={failed_stage}",
                human_message=f"Checkpoint can resume workflow at {failed_stage}, but runtime is not ready",
                evidence=evidence,
                warnings=warnings,
                next_safe_action=str(plan.get("next_safe_action", NEXT_AUTO_HEALER_STATUS)),
            )

        if plan.get("can_resume"):
            return IntegrationComponentStatus(
                component_name="runtime_checkpoint",
                status=READY,
                allowed=True,
                blocker_code=None,
                reason_code=f"resume_ok_next={plan.get('next_stage_to_run', 'unknown')}",
                human_message="Checkpoint state allows resume",
                evidence=evidence,
                warnings=warnings,
                next_safe_action=str(plan.get("next_safe_action", NEXT_AUTO_HEALER_STATUS)),
            )
        return IntegrationComponentStatus(
            component_name="runtime_checkpoint",
            status=BLOCKED,
            allowed=False,
            blocker_code="CHECKPOINT_CANNOT_RESUME",
            reason_code=";".join(cannot_resume_reasons) if cannot_resume_reasons else "unknown",
            human_message=f"Checkpoint cannot resume: {'; '.join(cannot_resume_reasons) if cannot_resume_reasons else 'unknown'}",
            evidence=evidence,
            next_safe_action=str(plan.get("next_safe_action", NEXT_OPERATOR_REVIEW)),
        )
    except Exception as e:
        return IntegrationComponentStatus(
            component_name="runtime_checkpoint",
            status=UNKNOWN,
            allowed=False,
            blocker_code="COLLECTOR_ERROR",
            reason_code=str(e),
            human_message=f"Error collecting checkpoint plan: {e}",
            next_safe_action=NEXT_OPERATOR_REVIEW,
        )


def component_from_ltp_fallback_report(
    report: LtpDerivedCoverageReport | None = None,
) -> IntegrationComponentStatus:
    try:
        if report is None:
            samples = ltp_samples_from_cache_snapshot()
            candles = build_ltp_derived_candles(samples_by_symbol=samples)
            report = evaluate_ltp_derived_coverage(derived_candles=candles)
        evidence = {
            "source": report.source,
            "total_allowed_symbols": report.total_allowed_symbols,
            "derived_count": report.derived_count,
            "good_count": report.good_count,
            "thin_count": report.thin_count,
            "stale_count": report.stale_count,
            "invalid_count": report.invalid_count,
            "usable_for_paper_count": report.usable_for_paper_count,
            "can_use_fallback": report.can_use_fallback,
        }
        warnings = list(report.warnings)

        if report.can_use_fallback and report.usable_for_paper_count > 0:
            return IntegrationComponentStatus(
                component_name="ltp_derived_candles",
                status=READY,
                allowed=True,
                blocker_code=None,
                reason_code=f"usable_for_paper={report.usable_for_paper_count}/{report.total_allowed_symbols}",
                human_message="LTP-derived fallback available",
                evidence=evidence,
                warnings=warnings,
                next_safe_action=NEXT_EVALUATE_FALLBACK_CANDIDATE,
            )
        if report.good_count > 0 or report.thin_count > 0:
            return IntegrationComponentStatus(
                component_name="ltp_derived_candles",
                status=PARTIAL,
                allowed=False,
                blocker_code="LTP_FALLBACK_INSUFFICIENT",
                reason_code=f"usable={report.usable_for_paper_count}/{report.total_allowed_symbols}",
                human_message=f"LTP-derived fallback insufficient: {report.usable_for_paper_count}/{report.total_allowed_symbols} usable",
                evidence=evidence,
                warnings=warnings,
                next_safe_action="COLLECT_MORE_LTP_SAMPLES",
            )
        if report.derived_count == 0:
            return IntegrationComponentStatus(
                component_name="ltp_derived_candles",
                status=NOT_AVAILABLE,
                allowed=False,
                blocker_code="LTP_FALLBACK_NO_SAMPLES",
                reason_code="no_ltp_samples",
                human_message="LTP-derived fallback not available - no samples",
                evidence=evidence,
                next_safe_action="CHECK_NATIVE_CANDLES",
            )
        return IntegrationComponentStatus(
            component_name="ltp_derived_candles",
            status=NOT_AVAILABLE,
            allowed=False,
            blocker_code="LTP_FALLBACK_NOT_AVAILABLE",
            reason_code=f"quality:good={report.good_count}/stale={report.stale_count}/invalid={report.invalid_count}",
            human_message="LTP-derived fallback quality insufficient",
            evidence=evidence,
            warnings=warnings,
            next_safe_action="CHECK_NATIVE_CANDLES",
        )
    except Exception as e:
        return IntegrationComponentStatus(
            component_name="ltp_derived_candles",
            status=UNKNOWN,
            allowed=False,
            blocker_code="COLLECTOR_ERROR",
            reason_code=str(e),
            human_message=f"Error collecting LTP fallback report: {e}",
            next_safe_action=NEXT_OPERATOR_REVIEW,
        )


def component_from_provider_fallback_integration(
    report: ProviderFallbackIntegrationReport | None = None,
) -> IntegrationComponentStatus:
    try:
        if report is None:
            try:
                symbols, native, ltp = load_provider_fallback_inputs()
                report = build_provider_fallback_integration_report(symbols, native, ltp)
            except Exception:
                report = None
        raw = build_fallback_component_from_integration_report(report)
        return IntegrationComponentStatus(
            component_name="provider_fallback_integration",
            status=raw["status"],
            allowed=raw["allowed"],
            blocker_code=raw.get("blocker_code"),
            reason_code=raw.get("reason_code"),
            human_message=raw.get("human_message", ""),
            evidence=raw.get("evidence", {}),
            next_safe_action=raw.get("next_safe_action", NEXT_AUTO_HEALER_STATUS),
        )
    except Exception as e:
        return IntegrationComponentStatus(
            component_name="provider_fallback_integration",
            status=UNKNOWN,
            allowed=False,
            blocker_code="FALLBACK_COLLECTOR_ERROR",
            reason_code=str(e),
            human_message=f"Error collecting provider fallback report: {e}",
            next_safe_action=NEXT_OPERATOR_REVIEW,
        )


def component_from_paper_execution_lifecycle(
    report: PaperExecutionLifecycleReport | None = None,
) -> IntegrationComponentStatus:
    try:
        if report is None:
            report = build_paper_execution_lifecycle_report()
        lifecycle_summary = paper_execution_lifecycle_summary(report)
        evidence = {
            "lifecycle_status": report.lifecycle_status,
            "paper_entry_allowed": report.paper_entry_allowed,
            "paper_exit_allowed": report.paper_exit_allowed,
            "open_positions_count": report.open_positions_count,
            "active_symbols": list(report.active_symbols),
            "primary_blocker": report.primary_blocker,
            "paper_execution_lifecycle": lifecycle_summary,
        }
        warnings = list(report.warnings)

        lifecycle = report.lifecycle_status
        if lifecycle == LIFECYCLE_NO_POSITION:
            return IntegrationComponentStatus(
                component_name="paper_execution_lifecycle",
                status=READY,
                allowed=True,
                blocker_code=None,
                reason_code="no_position_no_execution_risk",
                human_message="No positions; lifecycle has no execution blocker",
                evidence=evidence,
                next_safe_action="CHECK_UPSTREAM_RUNTIME_GATES",
            )
        if lifecycle == LIFECYCLE_ENTRY_CONFIRMED:
            return IntegrationComponentStatus(
                component_name="paper_execution_lifecycle",
                status=READY,
                allowed=False,
                blocker_code="ENTRY_IN_PROGRESS",
                reason_code=lifecycle,
                human_message=f"Paper entry in progress: {lifecycle}",
                evidence=evidence,
                next_safe_action="MONITOR_POSITIONS",
            )
        if lifecycle == LIFECYCLE_POSITION_OPEN_MONITORED:
            return IntegrationComponentStatus(
                component_name="paper_execution_lifecycle",
                status=READY,
                allowed=True,
                blocker_code=None,
                reason_code=lifecycle,
                human_message="Open PAPER position is monitored; new-entry capacity is scoped by risk gates",
                evidence=evidence,
                warnings=warnings,
                next_safe_action="MONITOR_POSITIONS",
            )
        if lifecycle == LIFECYCLE_MONITOR_STALE:
            return IntegrationComponentStatus(
                component_name="paper_execution_lifecycle",
                status=BLOCKED,
                allowed=False,
                blocker_code="MONITOR_STALE",
                reason_code=lifecycle,
                human_message="Fast monitor stale with open positions",
                evidence=evidence,
                warnings=warnings,
                next_safe_action=NEXT_CHECK_FAST_MONITOR,
            )
        if lifecycle == LIFECYCLE_EXIT_REQUIRED:
            return IntegrationComponentStatus(
                component_name="paper_execution_lifecycle",
                status=BLOCKED,
                allowed=False,
                blocker_code="EXIT_REQUIRED",
                reason_code=lifecycle,
                human_message="Exit required for open positions",
                evidence=evidence,
                warnings=warnings,
                next_safe_action=NEXT_CHECK_PAPER_EXIT_LIFECYCLE,
            )
        if lifecycle in (LIFECYCLE_EXITED_CLEAN,):
            return IntegrationComponentStatus(
                component_name="paper_execution_lifecycle",
                status=READY,
                allowed=True,
                blocker_code=None,
                reason_code=lifecycle,
                human_message="Positions exited clean",
                evidence=evidence,
                next_safe_action="SESSION_END_CLEAN",
            )
        if lifecycle == LIFECYCLE_BLOCKED:
            return IntegrationComponentStatus(
                component_name="paper_execution_lifecycle",
                status=BLOCKED,
                allowed=False,
                blocker_code=report.primary_blocker or "LIFECYCLE_BLOCKED",
                reason_code=lifecycle,
                human_message="Paper execution lifecycle blocked",
                evidence=evidence,
                warnings=warnings,
                next_safe_action=NEXT_CHECK_POSITION_PROTECTION if report.primary_blocker in {"MISSING_STOP_LOSS", "MISSING_TARGET"} else NEXT_OPERATOR_REVIEW,
            )
        if lifecycle == LIFECYCLE_INVALID:
            return IntegrationComponentStatus(
                component_name="paper_execution_lifecycle",
                status=BLOCKED,
                allowed=False,
                blocker_code=report.primary_blocker or "INVALID_LIFECYCLE",
                reason_code=lifecycle,
                human_message="Paper execution lifecycle invalid",
                evidence=evidence,
                warnings=warnings,
                next_safe_action=NEXT_OPERATOR_REVIEW,
            )
        return IntegrationComponentStatus(
            component_name="paper_execution_lifecycle",
            status=UNKNOWN,
            allowed=False,
            blocker_code="UNKNOWN_LIFECYCLE",
            reason_code=lifecycle,
            human_message=f"Unknown lifecycle status: {lifecycle}",
            evidence=evidence,
            next_safe_action=NEXT_OPERATOR_REVIEW,
        )
    except Exception as e:
        return IntegrationComponentStatus(
            component_name="paper_execution_lifecycle",
            status=UNKNOWN,
            allowed=False,
            blocker_code="COLLECTOR_ERROR",
            reason_code=str(e),
            human_message=f"Error collecting paper execution lifecycle: {e}",
            next_safe_action=NEXT_OPERATOR_REVIEW,
        )


def component_from_decision_journal_report(
    report: DecisionJournalReport | None = None,
    cleanup_report: LearningCleanupReport | None = None,
    open_positions_count: int = 0,
) -> IntegrationComponentStatus:
    try:
        if cleanup_report is None:
            cleanup_report = inspect_learning_files(dry_run=True)
        if report is None:
            report_obj = build_decision_journal_report([], dry_run=True)
        else:
            report_obj = report
        evidence = {
            "total_events": report_obj.total_events,
            "learning_eligible_count": report_obj.learning_eligible_count,
            "high_signal_count": report_obj.high_signal_count,
            "noisy_count": report_obj.noisy_count,
            "duplicate_count": report_obj.duplicate_count,
            "stale_count": report_obj.stale_count,
            "invalid_count": report_obj.invalid_count,
            "cleanup_file_count": len(cleanup_report.files_inspected),
            "cleanup_total_records": cleanup_report.total_records_seen,
            "cleanup_duplicates": cleanup_report.duplicate_records,
            "cleanup_stale": cleanup_report.stale_records,
            "cleanup_noisy": cleanup_report.noisy_records,
            "cleanup_safe_to_apply": cleanup_report.safe_to_apply,
            "open_positions_count": open_positions_count,
            "cleanup_mode": "dry_run_read_only",
        }
        warnings: list[str] = []
        warnings.extend(report_obj.warnings)
        if cleanup_report.warnings:
            warnings.extend(cleanup_report.warnings[:3])
        if open_positions_count > 0:
            warnings.append("journal_cleanup_read_only_open_positions")

        total_issues = report_obj.duplicate_count + report_obj.stale_count + report_obj.invalid_count
        cleanup_issues = cleanup_report.duplicate_records + cleanup_report.stale_records + cleanup_report.noisy_records

        if total_issues == 0 and cleanup_issues == 0:
            return IntegrationComponentStatus(
                component_name="decision_journal",
                status=READY,
                allowed=True,
                blocker_code=None,
                reason_code="journal_clean_learning_clean",
                human_message="Decision journal and learning data clean",
                evidence=evidence,
                next_safe_action=NEXT_AUTO_HEALER_STATUS,
            )
        if total_issues <= 5 and cleanup_issues <= 50:
            return IntegrationComponentStatus(
                component_name="decision_journal",
                status=READY,
                allowed=True,
                blocker_code=None,
                reason_code=f"journal_minor_issues:events={total_issues}/learn={cleanup_issues}",
                human_message=f"Decision journal minor issues: {total_issues} events, {cleanup_issues} learning records",
                evidence=evidence,
                warnings=warnings,
                next_safe_action=NEXT_AUTO_HEALER_STATUS,
            )
        if total_issues > 20 or cleanup_issues > 200:
            return IntegrationComponentStatus(
                component_name="decision_journal",
                status=PARTIAL,
                allowed=True,
                blocker_code=None,
                reason_code=f"events={total_issues}/learn={cleanup_issues}",
                human_message=f"Decision journal noisy: {total_issues} events, {cleanup_issues} learning records need cleanup",
                evidence=evidence,
                warnings=warnings,
                next_safe_action="DRY_RUN_JOURNAL_CLEANUP",
            )
        return IntegrationComponentStatus(
            component_name="decision_journal",
            status=READY,
            allowed=True,
            blocker_code=None,
            reason_code=f"journal_moderate_issues:events={total_issues}/learn={cleanup_issues}",
            human_message=f"Decision journal moderate issues: {total_issues} events, {cleanup_issues} learning records",
            evidence=evidence,
            warnings=warnings,
            next_safe_action=NEXT_AUTO_HEALER_STATUS,
        )
    except Exception as e:
        return IntegrationComponentStatus(
            component_name="decision_journal",
            status=UNKNOWN,
            allowed=False,
            blocker_code="COLLECTOR_ERROR",
            reason_code=str(e),
            human_message=f"Error collecting decision journal report: {e}",
            next_safe_action=NEXT_OPERATOR_REVIEW,
        )


def component_from_startup_coordinator(
    decision: Any | None = None,
) -> IntegrationComponentStatus:
    try:
        if decision is None:
            from app.startup_coordinator import collect_startup_evidence, decide_startup_state

            decision = decide_startup_state(collect_startup_evidence())
        evidence = {
            "state": getattr(decision.state, "value", str(decision.state)),
            "repair_action": getattr(decision.repair_action, "value", str(decision.repair_action)),
            "primary_blocker": decision.primary_blocker,
            "paper_entry_allowed": decision.paper_entry_allowed,
            "paper_runtime_allowed": decision.paper_runtime_allowed,
            "can_start_session": decision.can_start_session,
            "evidence_hash": decision.evidence_hash,
        }
        status = READY if decision.allowed else BLOCKED
        if decision.can_run_auto_healer or str(decision.repair_action.value).startswith("RUN_"):
            status = PARTIAL
        if decision.state.value in {"SESSION_CLOSED_CLEAN", "PREMARKET_ARMED", "PRE_MARKET_SAFE"}:
            status = NOT_AVAILABLE
        return IntegrationComponentStatus(
            component_name="startup_coordinator",
            status=status,
            allowed=bool(decision.allowed),
            blocker_code=decision.primary_blocker,
            reason_code=decision.state.value,
            human_message=f"Startup coordinator: {decision.state.value}",
            evidence=evidence,
            warnings=list(decision.warnings or []),
            next_safe_action=decision.next_action,
        )
    except Exception as exc:
        return IntegrationComponentStatus(
            component_name="startup_coordinator",
            status=UNKNOWN,
            allowed=False,
            blocker_code="STARTUP_COORDINATOR_COLLECTOR_ERROR",
            reason_code=type(exc).__name__,
            human_message=f"Startup coordinator unavailable: {exc}",
            next_safe_action=NEXT_OPERATOR_REVIEW,
        )


# ---------------------------------------------------------------------------
# Master next_safe_action priority
# ---------------------------------------------------------------------------
_NEXT_ACTION_PRIORITY: list[tuple[str, str, str]] = [
    ("runtime_truth_graph", BLOCKED, NEXT_FIX_PAPER_SAFETY),
    ("runtime_truth_graph", BLOCKED, NEXT_RUN_PROVIDER_HYDRATION),
    ("provider_data_contract", BLOCKED, NEXT_FIX_DHAN_AUTH),
    ("provider_data_contract", BLOCKED, NEXT_RUN_PROVIDER_HYDRATION),
    ("verified_final30_snapshot", BLOCKED, NEXT_RUN_FINAL30_DISCOVERY),
    ("verified_final30_snapshot", PARTIAL, NEXT_RUN_FINAL30_HYDRATION_OR_REPLACEMENT),
    ("runtime_checkpoint", BLOCKED, NEXT_HALT_RESUME_BLOCKED),
    ("runtime_checkpoint", NOT_AVAILABLE, NEXT_NO_NEW_ENTRIES_SESSION_CLOSED),
    ("paper_execution_lifecycle", BLOCKED, NEXT_HEAL_FAST_MONITOR),
    ("paper_execution_lifecycle", PARTIAL, NEXT_REVIEW_PAPER_EXIT_REQUIRED),
    ("auto_healer_action_graph", PARTIAL, NEXT_RUN_AUTO_HEALER_DRY),
    ("decision_journal", PARTIAL, "DRY_RUN_JOURNAL_CLEANUP"),
]


def compute_master_next_safe_action(
    components: dict[str, IntegrationComponentStatus],
) -> str:
    runtime = components.get("runtime_truth_graph")
    provider = components.get("provider_data_contract")
    final30 = components.get("verified_final30_snapshot")
    checkpoint = components.get("runtime_checkpoint")
    lifecycle = components.get("paper_execution_lifecycle")
    healer = components.get("auto_healer_action_graph")
    journal = components.get("decision_journal")

    if runtime and runtime.blocker_code == BLOCKED_RUNTIME_CONTRADICTION:
        return runtime.next_safe_action if runtime.next_safe_action != NEXT_AUTO_HEALER_STATUS else NEXT_FIX_PAPER_SAFETY
    if runtime and runtime.blocker_code == "SESSION_CLOSED":
        return NEXT_NO_NEW_ENTRIES_SESSION_CLOSED
    if runtime and runtime.blocker_code in {"SESSION_NOT_RUNNING", "AUTO_APPROVAL_WITHOUT_SESSION"}:
        return runtime.next_safe_action if runtime.next_safe_action != NEXT_AUTO_HEALER_STATUS else "CHECK_PAPER_SESSION"
    if checkpoint and checkpoint.blocker_code == "SESSION_CLOSED_CLEAN":
        return NEXT_NO_NEW_ENTRIES_SESSION_CLOSED
    if provider and provider.blocker_code == "DHAN_AUTH_FAILED":
        return NEXT_FIX_DHAN_AUTH
    if provider and str(provider.reason_code or "").upper() in {"PROVIDER_RATE_LIMITED", "RATE_LIMITED", "PROVIDER_COOLDOWN_ACTIVE"}:
        return provider.next_safe_action if provider.next_safe_action != NEXT_AUTO_HEALER_STATUS else NEXT_WAIT_FOR_PROVIDER_RECOVERY
    if runtime and runtime.blocker_code == "FINAL30_TRADE_DATA_INSUFFICIENT":
        return runtime.next_safe_action if runtime.next_safe_action != NEXT_AUTO_HEALER_STATUS else NEXT_RUN_FINAL30_HYDRATION_OR_REPLACEMENT
    if final30 and final30.status in (BLOCKED, PARTIAL) and final30.next_safe_action == NEXT_RUN_FINAL30_HYDRATION_OR_REPLACEMENT:
        return NEXT_RUN_FINAL30_HYDRATION_OR_REPLACEMENT
    if provider and provider.status == BLOCKED:
        return provider.next_safe_action if provider.next_safe_action != NEXT_AUTO_HEALER_STATUS else NEXT_RUN_PROVIDER_HYDRATION
    if provider and provider.status == PARTIAL:
        return NEXT_RUN_PROVIDER_HYDRATION
    if runtime and runtime.blocker_code == "PROVIDER_FAILED":
        return runtime.next_safe_action if runtime.next_safe_action != NEXT_AUTO_HEALER_STATUS else NEXT_RUN_PROVIDER_HYDRATION
    if final30 and final30.blocker_code == "FINAL30_LOCK_MISSING":
        return NEXT_RUN_FINAL30_DISCOVERY
    if final30 and final30.status in (BLOCKED, PARTIAL):
        return final30.next_safe_action if final30.next_safe_action != NEXT_AUTO_HEALER_STATUS else NEXT_RUN_FINAL30_HYDRATION_OR_REPLACEMENT
    if checkpoint and checkpoint.status == BLOCKED:
        return checkpoint.next_safe_action if checkpoint.next_safe_action != NEXT_AUTO_HEALER_STATUS else NEXT_HALT_RESUME_BLOCKED
    if lifecycle and lifecycle.status == BLOCKED:
        return lifecycle.next_safe_action if lifecycle.next_safe_action != NEXT_AUTO_HEALER_STATUS else NEXT_HEAL_FAST_MONITOR
    if lifecycle and lifecycle.status == PARTIAL:
        return lifecycle.next_safe_action if lifecycle.next_safe_action != NEXT_AUTO_HEALER_STATUS else NEXT_REVIEW_PAPER_EXIT_REQUIRED
    if healer and healer.status == PARTIAL:
        return healer.next_safe_action if healer.next_safe_action != NEXT_AUTO_HEALER_STATUS else NEXT_RUN_AUTO_HEALER_DRY
    if journal and journal.status == PARTIAL:
        return journal.next_safe_action if journal.next_safe_action != NEXT_AUTO_HEALER_STATUS else "DRY_RUN_JOURNAL_CLEANUP"

    for comp_name, blocked_status, action in _NEXT_ACTION_PRIORITY:
        status = components.get(comp_name)
        if status is None:
            continue
        if status.status == blocked_status:
            if status.next_safe_action and status.next_safe_action != NEXT_AUTO_HEALER_STATUS:
                return status.next_safe_action
            return action
    for comp_name, status_obj in components.items():
        if comp_name not in _CRITICAL_COMPONENTS:
            continue
        if status_obj.status in (BLOCKED, PARTIAL, NOT_AVAILABLE, UNKNOWN):
            if status_obj.next_safe_action and status_obj.next_safe_action != NEXT_AUTO_HEALER_STATUS:
                return status_obj.next_safe_action
    for comp_name, status_obj in components.items():
        if comp_name not in _CRITICAL_COMPONENTS:
            continue
        if status_obj.next_safe_action and status_obj.next_safe_action != NEXT_AUTO_HEALER_STATUS:
            return status_obj.next_safe_action
    return NEXT_AUTO_HEALER_STATUS


# ---------------------------------------------------------------------------
# Graph-to-report helpers
# ---------------------------------------------------------------------------
def _final30_snapshot_from_graph(
    graph: RuntimeTruthGraph,
) -> VerifiedFinal30Snapshot:
    lock_status = graph.final30.lock_status or "MISSING"
    trade_data = graph.final30.trade_data_status
    if lock_status == "LOCKED" and trade_data == "FINAL30_TRADE_DATA_READY":
        snapshot_status = SNAPSHOT_TRADE_DATA_READY
    elif lock_status == "LOCKED" and trade_data in ("FINAL30_DATA_PARTIAL",):
        snapshot_status = SNAPSHOT_DATA_PARTIAL
    elif lock_status != "LOCKED":
        snapshot_status = SNAPSHOT_LOCK_MISSING
    elif trade_data in ("FINAL30_NOT_TRADE_READY",):
        snapshot_status = SNAPSHOT_NOT_TRADE_READY
    else:
        snapshot_status = SNAPSHOT_NOT_TRADE_READY
    return VerifiedFinal30Snapshot(
        snapshot_status=snapshot_status,
        final30_lock_status=lock_status,
        final30_count=graph.final30.count,
        trade_data_ready_count=graph.final30.trade_data_ready_count,
        min_trade_ready_final30=graph.final30.min_trade_ready_final30,
        ltp_ready_count=graph.final30.trade_data_ready_count,
        candle_ready_count=graph.final30.trade_data_ready_count,
        blocker=graph.final30.blocker,
        warnings=[],
        reasons=[],
        next_safe_action=graph.final30.next_data_action or "EVALUATE_SNAPSHOT",
    )


def _lifecycle_report_from_graph(graph: RuntimeTruthGraph) -> PaperExecutionLifecycleReport:
    positions_open = graph.monitor.open_positions_count
    monitor_stale = bool(graph.monitor.monitor_blocking_new_entries)
    if positions_open == 0:
        lifecycle_status = LIFECYCLE_NO_POSITION
        paper_entry = False
        paper_exit = False
        primary_blocker = None
        blockers: list[str] = []
    elif monitor_stale:
        lifecycle_status = LIFECYCLE_MONITOR_STALE
        paper_entry = False
        paper_exit = True
        primary_blocker = "MONITOR_STALE"
        blockers = ["MONITOR_STALE"]
    else:
        lifecycle_status = LIFECYCLE_POSITION_OPEN_MONITORED
        paper_entry = False
        paper_exit = True
        primary_blocker = None
        blockers = []
    return PaperExecutionLifecycleReport(
        lifecycle_status=lifecycle_status,
        paper_entry_allowed=paper_entry,
        paper_exit_allowed=paper_exit,
        open_positions_count=positions_open,
        active_symbols=[],
        primary_blocker=primary_blocker,
        blockers=blockers,
        warnings=[],
        next_safe_action="CHECK_PAPER_SESSION",
    )


# ---------------------------------------------------------------------------
# Master report builder
# ---------------------------------------------------------------------------
def collect_runtime_integration_report(
    *,
    now: datetime | None = None,
    dry_run: bool = True,
    graph: RuntimeTruthGraph | None = None,
) -> RuntimeIntegrationReport:
    _ = dry_run
    generated_at = (now or _now_utc()).isoformat()
    trading_date = _today_ist()

    graph_was_provided = graph is not None
    if graph is None:
        graph = collect_truth_graph()

    components: dict[str, IntegrationComponentStatus] = {}
    startup_decision = None

    components["runtime_truth_graph"] = component_from_runtime_truth(graph)
    components["provider_data_contract"] = component_from_provider_contract(graph)
    if graph_was_provided:
        final30_snapshot = _final30_snapshot_from_graph(graph)
        components["verified_final30_snapshot"] = component_from_final30_snapshot(snapshot=final30_snapshot)
    else:
        components["verified_final30_snapshot"] = component_from_final30_snapshot()
    components["auto_healer_action_graph"] = component_from_auto_healer_report(graph=graph)
    components["runtime_checkpoint"] = component_from_checkpoint_resume_plan(graph=graph)
    components["ltp_derived_candles"] = component_from_ltp_fallback_report()
    components["provider_fallback_integration"] = component_from_provider_fallback_integration()
    if graph_was_provided:
        lifecycle_report = _lifecycle_report_from_graph(graph)
    else:
        try:
            lifecycle_report = build_read_only_paper_execution_lifecycle_report()
        except Exception:
            lifecycle_report = _lifecycle_report_from_graph(graph)
    components["paper_execution_lifecycle"] = component_from_paper_execution_lifecycle(report=lifecycle_report)
    components["decision_journal"] = component_from_decision_journal_report(
        open_positions_count=graph.monitor.open_positions_count,
    )
    if not graph_was_provided and not dry_run:
        try:
            from app.startup_coordinator import collect_startup_evidence, decide_startup_state

            startup_decision = decide_startup_state(collect_startup_evidence(now=now))
            components["startup_coordinator"] = component_from_startup_coordinator(startup_decision)
        except Exception:
            components["startup_coordinator"] = component_from_startup_coordinator(None)

    decision_schemas_comp = _component_from_decision_schemas(graph)
    components["decision_schemas"] = decision_schemas_comp

    source_modules = sorted(components.keys())

    all_blockers: list[str] = []
    all_warnings: list[str] = []
    paper_entry_allowed = True
    paper_exit_attention = False
    should_block_exec_lifecycle = False
    should_use_ltp_fallback = False
    primary_blocker: str | None = None

    for name, comp in components.items():
        if comp.warnings:
            all_warnings.extend(comp.warnings[:2])
        if not comp.allowed and name in _CRITICAL_COMPONENTS:
            paper_entry_allowed = False
            if comp.blocker_code:
                if primary_blocker is None:
                    primary_blocker = comp.blocker_code
                all_blockers.append(comp.blocker_code)
            if name == "paper_execution_lifecycle":
                lifecycle_summary = comp.evidence.get("paper_execution_lifecycle", {}) if isinstance(comp.evidence, dict) else {}
                if lifecycle_summary.get("paper_exit_attention_required"):
                    paper_exit_attention = True
                if lifecycle_summary.get("should_block_due_to_execution_lifecycle") or comp.blocker_code in {"MONITOR_STALE", "EXIT_REQUIRED", "MISSING_STOP_LOSS", "MISSING_TARGET", "ENTRY_IN_PROGRESS"}:
                    should_block_exec_lifecycle = True
        if name == "ltp_derived_candles" and comp.status == READY:
            should_use_ltp_fallback = True
        if name == "provider_fallback_integration" and comp.status == READY:
            should_use_ltp_fallback = True

    if primary_blocker in (None, "NO_VALID_SETUP"):
        for concrete_name in (
            "provider_data_contract",
            "verified_final30_snapshot",
            "runtime_checkpoint",
            "paper_execution_lifecycle",
            "decision_schemas",
        ):
            concrete = components.get(concrete_name)
            if concrete and concrete.blocker_code and not concrete.allowed:
                primary_blocker = concrete.blocker_code
                break

    if not components.get("runtime_truth_graph", IntegrationComponentStatus()).allowed:
        truth = components["runtime_truth_graph"]
        if truth.blocker_code in (BLOCKED_RUNTIME_CONTRADICTION, "SESSION_CLOSED"):
            paper_entry_allowed = False

    can_start = False
    can_resume = False
    should_heal = False

    truth_comp = components.get("runtime_truth_graph", IntegrationComponentStatus())
    checkpoint_comp = components.get("runtime_checkpoint", IntegrationComponentStatus())
    lifecycle_comp = components.get("paper_execution_lifecycle", IntegrationComponentStatus())

    if paper_entry_allowed and truth_comp.status == READY:
        can_start = True
    elif truth_comp.blocker_code == "SESSION_CLOSED":
        can_start = False

    if checkpoint_comp.status == READY and checkpoint_comp.allowed and paper_entry_allowed:
        can_resume = True

    healer_comp = components.get("auto_healer_action_graph", IntegrationComponentStatus())
    if healer_comp.status == PARTIAL and not healer_comp.allowed:
        should_heal = True

    lifecycle_evidence = lifecycle_comp.evidence if isinstance(lifecycle_comp.evidence, dict) else {}
    lifecycle_summary = lifecycle_evidence.get("paper_execution_lifecycle") if isinstance(lifecycle_evidence.get("paper_execution_lifecycle"), dict) else {}
    open_positions_count = _as_int(
        lifecycle_summary.get("open_positions_count")
        if lifecycle_summary.get("open_positions_count") is not None
        else lifecycle_evidence.get("open_positions_count") or graph.monitor.open_positions_count or 0
    )
    if open_positions_count > 0 or lifecycle_comp.blocker_code == "ENTRY_IN_PROGRESS":
        can_start = False
    existing_position_monitored = bool(
        open_positions_count > 0
        and lifecycle_comp.status == READY
        and lifecycle_comp.allowed
        and not paper_exit_attention
        and not should_block_exec_lifecycle
    )
    if (
        primary_blocker == "SESSION_NOT_RUNNING"
        and open_positions_count == 0
        and components.get("provider_data_contract", IntegrationComponentStatus()).allowed
        and components.get("verified_final30_snapshot", IntegrationComponentStatus()).allowed
    ):
        can_start = True
        can_resume = False

    final_status = _compute_final_status(
        components, paper_entry_allowed, graph,
    )

    next_safe_action = compute_master_next_safe_action(components)

    if final_status == SESSION_CLOSED_CLEAN:
        paper_entry_allowed = False
        can_start = False
        can_resume = False
        should_heal = False
        primary_blocker = "SESSION_CLOSED"
        next_safe_action = NEXT_NO_NEW_ENTRIES_SESSION_CLOSED
        historical_blockers = [b for b in all_blockers if b != "SESSION_CLOSED"]
        all_warnings.extend(f"post_close_warning:{b}" for b in historical_blockers)
        all_blockers = ["SESSION_CLOSED"]

    evidence_lines: list[str] = []
    for name, comp in components.items():
        evidence_lines.append(f"{name}={comp.status}(allowed={comp.allowed})")
    evidence_summary = "|".join(evidence_lines)

    deduped_warnings: list[str] = []
    seen_warnings: set[str] = set()
    for w in all_warnings:
        if w not in seen_warnings:
            seen_warnings.add(w)
            deduped_warnings.append(w)

    deduped_blockers: list[str] = []
    seen_blockers: set[str] = set()
    for b in all_blockers:
        if b not in seen_blockers:
            seen_blockers.add(b)
            deduped_blockers.append(b)

    report = RuntimeIntegrationReport(
        schema_version=SCHEMA_VERSION,
        generated_at=generated_at,
        trading_date=trading_date,
        final_status=final_status,
        paper_entry_allowed=paper_entry_allowed,
        paper_runtime_allowed=bool((paper_entry_allowed and not should_block_exec_lifecycle) or existing_position_monitored),
        paper_exit_attention_required=paper_exit_attention,
        can_start_new_session=can_start,
        can_resume_existing_session=can_resume,
        should_run_auto_healer=should_heal,
        should_use_ltp_derived_fallback=should_use_ltp_fallback,
        should_block_due_to_execution_lifecycle=should_block_exec_lifecycle,
        primary_blocker=primary_blocker,
        blockers=deduped_blockers,
        warnings=deduped_warnings,
        next_safe_action=next_safe_action,
        components=components,
        source_modules=source_modules,
        evidence_summary=evidence_summary,
    )
    if startup_decision is not None:
        _apply_startup_coordinator_decision(report, startup_decision)
    return report


_CRITICAL_COMPONENTS = {
    "runtime_truth_graph",
    "provider_data_contract",
    "verified_final30_snapshot",
    "runtime_checkpoint",
    "paper_execution_lifecycle",
    "decision_schemas",
}

_ADVISORY_COMPONENTS = {
    "auto_healer_action_graph",
    "ltp_derived_candles",
    "provider_fallback_integration",
    "decision_journal",
    "startup_coordinator",
}


def _apply_startup_coordinator_decision(
    report: RuntimeIntegrationReport,
    decision: Any,
) -> None:
    state = getattr(decision.state, "value", str(decision.state))
    repair = getattr(decision.repair_action, "value", str(decision.repair_action))
    report.next_safe_action = decision.next_action or repair
    report.primary_blocker = decision.primary_blocker
    report.paper_entry_allowed = bool(decision.paper_entry_allowed)
    report.paper_runtime_allowed = bool(decision.paper_runtime_allowed)
    report.can_start_new_session = bool(decision.can_start_session)
    report.can_resume_existing_session = bool(decision.can_resume_session)
    report.should_run_auto_healer = bool(decision.can_run_auto_healer)
    if decision.blockers:
        report.blockers = list(dict.fromkeys(list(decision.blockers)))
    elif decision.primary_blocker:
        report.blockers = [decision.primary_blocker]
    else:
        report.blockers = []
    report.warnings = list(dict.fromkeys(list(report.warnings or []) + list(decision.warnings or [])))

    if state == "SESSION_CLOSED_CLEAN":
        report.final_status = SESSION_CLOSED_CLEAN
        report.primary_blocker = "SESSION_CLOSED"
        report.blockers = ["SESSION_CLOSED"]
        report.paper_entry_allowed = False
        report.paper_runtime_allowed = False
        report.can_start_new_session = False
        report.can_resume_existing_session = False
        report.should_run_auto_healer = False
        report.next_safe_action = NEXT_NO_NEW_ENTRIES_SESSION_CLOSED
    elif state == "TRUE_BLOCKED_SAFETY":
        report.final_status = UNSAFE
    elif state in {"TRUE_EXTERNAL_PROVIDER_BLOCKER", "FINAL30_TRADE_DATA_REPAIR_REQUIRED", "PROVIDER_WARMING_UP", "FINAL30_DISCOVERY_REQUIRED"}:
        report.final_status = BLOCKED_NEEDS_ACTION
    elif state in {"PRE_MARKET_SAFE", "PREMARKET_ARMED", "MARKET_OPEN_DETECTED", "PROVIDER_READY", "FINAL30_LOCKED"}:
        report.final_status = READY_BUT_WAITING
    elif state in {
        "FINAL30_TRADE_DATA_READY",
        "PAPER_SESSION_START_ALLOWED",
        "READY_FOR_PAPER_RUNTIME",
        "PAPER_SESSION_RUNNING",
        "SYSTEM_READY_NO_VALID_SETUP",
        "PAPER_ORDER_PLACED",
        "POSITION_OPEN_MONITORED",
        "GENUINE_PAPER_TRADE_ACTIVE",
    }:
        report.final_status = READY_FOR_PAPER_RUNTIME
    elif state == "NEW_ENTRIES_BLOCKED_POSITION_OPEN":
        report.final_status = READY_BUT_WAITING


def _compute_final_status(
    components: dict[str, IntegrationComponentStatus],
    paper_entry_allowed: bool,
    graph: RuntimeTruthGraph,
) -> str:
    truth = components.get("runtime_truth_graph", IntegrationComponentStatus())
    if truth.blocker_code == BLOCKED_RUNTIME_CONTRADICTION:
        return UNSAFE
    if graph.eod.session_closed_clean or truth.blocker_code == "SESSION_CLOSED":
        return SESSION_CLOSED_CLEAN
    if not paper_entry_allowed:
        return BLOCKED_NEEDS_ACTION
    all_critical_ready = all(
        comp.status == READY and comp.allowed
        for comp_name, comp in components.items()
        if comp_name in _CRITICAL_COMPONENTS
    )
    if all_critical_ready:
        return READY_FOR_PAPER_RUNTIME
    any_critical_non_ready = any(
        comp.status in (BLOCKED, PARTIAL, NOT_AVAILABLE) or not comp.allowed
        for comp_name, comp in components.items()
        if comp_name in _CRITICAL_COMPONENTS
    )
    if any_critical_non_ready:
        return BLOCKED_NEEDS_ACTION
    return READY_BUT_WAITING


def _component_from_decision_schemas(
    graph: RuntimeTruthGraph | None = None,
) -> IntegrationComponentStatus:
    try:
        if graph is None:
            graph = collect_truth_graph()
        provider_state = str(
            graph.provider.provider_readiness_state or ""
        ).upper()
        provider_hard_failed = (
            "AUTH_FAILED" in provider_state
            or "FAILED" in provider_state
        )
        provider_ready = (
            provider_state
            in {
                "CORE_DATA_READY",
                "PROVIDER_READY",
                "PROVIDER_FRESH_ENOUGH",
            }
            or (
                not provider_hard_failed
                and _canonical_final30_authoritative_ready(graph)
            )
        )
        final30_ready = (
            graph.final30.lock_status == "LOCKED"
            and graph.final30.trade_data_status == "FINAL30_TRADE_DATA_READY"
        )
        evidence: dict[str, Any] = {
            "provider_state": graph.provider.provider_readiness_state,
            "final30_lock_status": graph.final30.lock_status,
            "final30_trade_data_status": graph.final30.trade_data_status,
            "provider_ready": provider_ready,
            "final30_ready": final30_ready,
        }
        both_allowed = provider_ready and final30_ready
        warnings: list[str] = []
        if not provider_ready:
            warnings.append(f"provider={graph.provider.provider_readiness_state}")
        if not final30_ready:
            warnings.append(f"final30_lock={graph.final30.lock_status}/trade={graph.final30.trade_data_status}")
        if both_allowed:
            return IntegrationComponentStatus(
                component_name="decision_schemas",
                status=READY,
                allowed=True,
                blocker_code=None,
                reason_code="provider_and_final30_allowed",
                human_message="Decision schemas: provider and Final30 allowed",
                evidence=evidence,
                next_safe_action="EVALUATE_DATA_READY_SYMBOLS",
            )
        return IntegrationComponentStatus(
            component_name="decision_schemas",
            status=BLOCKED,
            allowed=False,
            blocker_code="SCHEMA_BLOCKED",
            reason_code=f"provider_ready={provider_ready}/final30_ready={final30_ready}",
            human_message="Decision schemas: one or more sub-decisions blocked",
            evidence=evidence,
            warnings=warnings,
            next_safe_action=NEXT_OPERATOR_REVIEW,
        )
    except Exception as e:
        return IntegrationComponentStatus(
            component_name="decision_schemas",
            status=UNKNOWN,
            allowed=False,
            blocker_code="COLLECTOR_ERROR",
            reason_code=str(e),
            human_message=f"Error collecting decision schemas: {e}",
            next_safe_action=NEXT_OPERATOR_REVIEW,
        )


# ---------------------------------------------------------------------------
# Serialization
# ---------------------------------------------------------------------------
def integration_report_to_dict(report: RuntimeIntegrationReport) -> dict[str, Any]:
    lifecycle_component = report.components.get("paper_execution_lifecycle")
    lifecycle_summary = {}
    if lifecycle_component and isinstance(lifecycle_component.evidence, dict):
        lifecycle_summary = lifecycle_component.evidence.get("paper_execution_lifecycle", {}) or {}
    return {
        "schema_version": report.schema_version,
        "generated_at": report.generated_at,
        "trading_date": report.trading_date,
        "final_status": report.final_status,
        "paper_entry_allowed": report.paper_entry_allowed,
        "paper_runtime_allowed": report.paper_runtime_allowed,
        "paper_exit_attention_required": report.paper_exit_attention_required,
        "can_start_new_session": report.can_start_new_session,
        "can_resume_existing_session": report.can_resume_existing_session,
        "should_run_auto_healer": report.should_run_auto_healer,
        "should_use_ltp_derived_fallback": report.should_use_ltp_derived_fallback,
        "should_block_due_to_execution_lifecycle": report.should_block_due_to_execution_lifecycle,
        "primary_blocker": report.primary_blocker,
        "blockers": report.blockers,
        "warnings": report.warnings,
        "next_safe_action": report.next_safe_action,
        "paper_execution_lifecycle": lifecycle_summary,
        "components": {
            name: {
                "component_name": comp.component_name,
                "status": comp.status,
                "allowed": comp.allowed,
                "blocker_code": comp.blocker_code,
                "reason_code": comp.reason_code,
                "human_message": comp.human_message,
                "evidence": comp.evidence,
                "warnings": comp.warnings,
                "next_safe_action": comp.next_safe_action,
            }
            for name, comp in report.components.items()
        },
        "source_modules": report.source_modules,
        "evidence_summary": report.evidence_summary,
    }


def human_readable_summary(report: RuntimeIntegrationReport) -> str:
    lines: list[str] = []
    lines.append("=" * 60)
    lines.append(f"  RUNTIME INTEGRATION CONTROL PLANE REPORT")
    lines.append(f"  Generated: {report.generated_at}")
    lines.append(f"  Trading Date: {report.trading_date}")
    lines.append(f"  Schema: {report.schema_version}")
    lines.append("=" * 60)
    lines.append("")
    lines.append(f"  FINAL STATUS:            {report.final_status}")
    lines.append(f"  PRIMARY BLOCKER:         {report.primary_blocker or '-'}")
    lines.append(f"  NEXT SAFE ACTION:        {report.next_safe_action}")
    lines.append("")
    lines.append(f"  Paper Entry Allowed:     {report.paper_entry_allowed}")
    lines.append(f"  Paper Runtime Allowed:   {report.paper_runtime_allowed}")
    lines.append(f"  Paper Exit Attention:    {report.paper_exit_attention_required}")
    lines.append(f"  Can Start New Session:   {report.can_start_new_session}")
    lines.append(f"  Can Resume Session:      {report.can_resume_existing_session}")
    lines.append(f"  Should Run Auto-Healer:  {report.should_run_auto_healer}")
    lines.append(f"  Use LTP Fallback:        {report.should_use_ltp_derived_fallback}")
    lines.append(f"  Blocked by Exec Life:    {report.should_block_due_to_execution_lifecycle}")
    lifecycle_component = report.components.get("paper_execution_lifecycle")
    lifecycle_summary = {}
    if lifecycle_component and isinstance(lifecycle_component.evidence, dict):
        lifecycle_summary = lifecycle_component.evidence.get("paper_execution_lifecycle", {}) or {}
    if lifecycle_summary:
        lines.append("")
        lines.append(f"  PAPER_EXECUTION_LIFECYCLE: {lifecycle_summary.get('lifecycle_status')}")
        lines.append(f"  OPEN_POSITIONS:          {lifecycle_summary.get('open_positions_count', 0)}")
        lines.append(f"  FAST_MONITOR:            {lifecycle_summary.get('fast_monitor_status')}")
        lines.append(f"  EXIT_ATTENTION_REQUIRED: {str(bool(lifecycle_summary.get('paper_exit_attention_required'))).lower()}")
        lines.append(f"  LIFECYCLE_NEXT_ACTION:   {lifecycle_summary.get('next_safe_action')}")
    lines.append("")
    if report.blockers:
        lines.append("  BLOCKERS:")
        for b in report.blockers:
            lines.append(f"    - {b}")
    if report.warnings:
        lines.append("  WARNINGS:")
        for w in report.warnings:
            lines.append(f"    - {w}")
    lines.append("")
    lines.append("  COMPONENT STATUS:")
    for name in sorted(report.components.keys()):
        comp = report.components[name]
        is_ok = "OK" if comp.status == READY and comp.allowed else "XX"
        lines.append(
            f"    [{is_ok}] {comp.component_name:<35s} "
            f"status={comp.status:<15s} "
            f"allowed={str(comp.allowed):<5s} "
            f"blocker={comp.blocker_code or '-':<20s}"
        )
    lines.append("")
    lines.append("  COMPONENT DETAIL:")
    for name in sorted(report.components.keys()):
        comp = report.components[name]
        lines.append(f"    {comp.component_name}:")
        lines.append(f"      human_message: {comp.human_message}")
        lines.append(f"      reason: {comp.reason_code or '-'}")
        lines.append(f"      next_action: {comp.next_safe_action}")
        if comp.warnings:
            lines.append(f"      warnings: {'; '.join(comp.warnings)}")
    lines.append("")
    lines.append("  EVIDENCE SUMMARY:")
    lines.append(f"    {report.evidence_summary}")
    lines.append("")
    lines.append("=" * 60)
    return "\n".join(lines)
