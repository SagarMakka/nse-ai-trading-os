from __future__ import annotations

from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from app import storage
from app.health_model import HealthClassification
from app.incident_manager import create_incident_report
from app.recovery_playbooks import choose_playbook, run_playbook
from app.provider_readiness import provider_trading_ready
from app.provider_data_contract import is_hard_provider_error_summary
from app.state_guard import paper_entry_allowed, safety_blockers
from app.storage import read_json, write_json
from app.telemetry import collect_telemetry
from app.startup_hierarchy import evaluate_startup_hierarchy
from app.runtime_contradictions import partition_runtime_contradictions
from app.startup_control_plane import canonical_next_action
from app.auto_healer_action_graph import (
    ActionVerdict,
    calculate_action_recommendation,
)

IST = ZoneInfo("Asia/Kolkata")


def _as_int(value: Any, default: int = 0) -> int:
    try:
        if value in {None, ""}:
            return default
        return int(value)
    except Exception:
        return default


def _provider_has_current_recovery_evidence(provider: dict[str, Any]) -> bool:
    state = str(provider.get("provider_readiness_state") or "").upper()
    status = str(provider.get("provider_status") or "").upper()
    error_summary = provider.get("provider_error_summary") or provider.get("provider_failure_reason") or provider.get("provider_block_reason")
    cache_stale = provider.get("cache_stale")
    cache_age_raw = provider.get("cache_age_seconds")
    if cache_age_raw is None:
        cache_age_raw = provider.get("provider_cache_age_seconds")
    try:
        cache_age = float(cache_age_raw)
    except Exception:
        cache_age = None
    cache_ttl = _as_int(provider.get("cache_ttl_seconds"), 300)
    cache_current = cache_stale is False or (cache_age is not None and cache_age <= cache_ttl)
    return bool(
        status == "OK"
        and state in {"CORE_DATA_READY", "PROVIDER_READY", "PROVIDER_FRESH_ENOUGH", "PROVIDER_NOT_READY"}
        and _as_int(provider.get("fresh_ltp_count")) > 0
        and _as_int(provider.get("missing_ltp_count")) == 0
        and _as_int(provider.get("stale_ltp_count")) == 0
        and cache_current
        and not provider.get("cooldown_active")
        and not is_hard_provider_error_summary(error_summary)
    )


def _provider_global_down_blocker(provider: dict[str, Any]) -> str | None:
    state = str(provider.get("provider_readiness_state") or "PROVIDER_NOT_READY").upper()
    if provider_trading_ready(state):
        return None
    if _provider_has_current_recovery_evidence(provider):
        return None
    if state in {"PROVIDER_AUTH_FAILED", "PROVIDER_FAILED", "PROVIDER_NOT_READY"}:
        return "PROVIDER_GLOBAL_DOWN"
    return state or "PROVIDER_NOT_READY"


def _last_heal_result_from_report(
    result: dict[str, Any] | None,
    result_status: str,
    action_report: Any,
) -> str:
    existing = (result or {}).get("status") if result else None
    if existing is not None and existing != "NOT_RUN":
        return str(existing)
    if action_report.action_verdict not in (ActionVerdict.NO_ACTION_AVAILABLE.value,):
        return str(action_report.action_verdict)
    return result_status or "NOT_RUN"


def _last_heal_action_from_report(
    result: dict[str, Any] | None,
    playbook: str | None,
    action_report: Any,
) -> str | None:
    if action_report.action_verdict not in (
        ActionVerdict.NO_ACTION_AVAILABLE.value,
        ActionVerdict.NOT_APPLICABLE.value,
    ):
        return action_report.action_name
    return (result or {}).get("name") or playbook or action_report.action_name


def _active_runtime_contradictions(t: dict[str, Any]) -> list[str]:
    session = t.get("session") or {}
    state = t.get("state") or {}
    contradictions: list[str] = []
    for source in (t.get("runtime_contradictions"), session.get("runtime_contradictions"), state.get("runtime_contradictions")):
        if isinstance(source, list):
            contradictions.extend(str(item) for item in source if item)
        elif source:
            contradictions.append(str(source))
    blockers, _warnings = partition_runtime_contradictions(contradictions)
    return blockers


def _startup_coordinator_decision_from_telemetry(t: dict[str, Any]) -> dict[str, Any] | None:
    try:
        from app.paper_session_control import canonical_paper_session_evidence
        from app.startup_coordinator import StartupEvidence, decide_startup_state, startup_decision_to_dict

        provider = t.get("provider") if isinstance(t.get("provider"), dict) else {}
        final30 = t.get("final30") if isinstance(t.get("final30"), dict) else {}
        session = t.get("session") if isinstance(t.get("session"), dict) else {}
        monitor = t.get("fast_monitor") if isinstance(t.get("fast_monitor"), dict) else {}
        safety = t.get("safety") if isinstance(t.get("safety"), dict) else {}
        approval = t.get("paper_auto_approval") if isinstance(t.get("paper_auto_approval"), dict) else {}
        router = final30.get("market_data_router") if isinstance(final30.get("market_data_router"), dict) else {}
        if not router:
            router = provider.get("market_data_router") if isinstance(provider.get("market_data_router"), dict) else {}
        symbols = final30.get("final_30_symbols") or final30.get("symbols") or []
        final30_count = _as_int(final30.get("final_30_count") or final30.get("count") or len(symbols))
        fresh_ltp_count = _as_int(provider.get("fresh_ltp_count") or final30.get("fresh_ltp_count"))
        fresh_candle_count = _as_int(provider.get("fresh_candle_count") or final30.get("fresh_candle_count"))
        missing_ltp_count = _as_int(provider.get("missing_ltp_count") or final30.get("missing_ltp_count"))
        if final30_count and not missing_ltp_count:
            missing_ltp_count = max(0, final30_count - fresh_ltp_count)
        missing_candle_count = _as_int(
            final30.get("missing_candle_count")
            or provider.get("missing_candle_count")
            or provider.get("candle_missing_count")
        )
        if final30_count and not missing_candle_count:
            missing_candle_count = max(0, final30_count - fresh_candle_count)
        if router:
            fresh_ltp_count = _as_int(router.get("fresh_ltp_count"), fresh_ltp_count)
            fresh_candle_count = _as_int(router.get("fresh_candle_count"), fresh_candle_count)
            missing_ltp_count = _as_int(router.get("missing_ltp_count"), missing_ltp_count)
            missing_candle_count = _as_int(router.get("missing_candle_count"), missing_candle_count)
            stale_ltp_count = _as_int(router.get("stale_ltp_count"), _as_int(provider.get("stale_ltp_count") or final30.get("stale_ltp_count")))
            stale_candle_count = _as_int(router.get("stale_candle_count"), _as_int(final30.get("stale_candle_count") or provider.get("stale_candle_count")))
        else:
            stale_ltp_count = _as_int(provider.get("stale_ltp_count") or final30.get("stale_ltp_count"))
            stale_candle_count = _as_int(final30.get("stale_candle_count") or provider.get("stale_candle_count"))
        market_phase = "OPEN" if t.get("market_open") else (
            "CLOSED" if str(t.get("day_state") or "").upper() == "SESSION_CLOSED_CLEAN" else "PRE_MARKET"
        )
        live_not_allowed = bool(safety.get("LIVE_NOT_ALLOWED", safety.get("live_not_allowed", not bool(safety.get("live_order_enabled")) and not bool(safety.get("allow_live_trading")))))
        paper_session_evidence = canonical_paper_session_evidence(
            {"status": session.get("paper_session_status")},
            session_process_active=bool(session.get("canonical_paper_session_active")),
        )
        evidence = StartupEvidence(
            trading_date=datetime.now(IST).date().isoformat(),
            market_phase=market_phase,
            market_open=bool(t.get("market_open")),
            live_not_allowed=live_not_allowed,
            live_order_enabled=bool(safety.get("live_order_enabled")),
            allow_live_trading=bool(safety.get("allow_live_trading")),
            real_broker_order_path_called=bool(safety.get("real_broker_order_path_called")),
            credentials_printed=bool(safety.get("credentials_printed")),
            provider_status=provider.get("provider_status"),
            provider_readiness_state=provider.get("provider_readiness_state"),
            provider_error_summary=provider.get("provider_error_summary") or final30.get("exact_blocker"),
            fresh_ltp_count=fresh_ltp_count,
            fresh_candle_count=fresh_candle_count,
            missing_ltp_count=missing_ltp_count,
            stale_ltp_count=stale_ltp_count,
            missing_candle_count=missing_candle_count,
            stale_candle_count=stale_candle_count,
            market_data_router=router,
            final30_lock_status=final30.get("final_30_lock_status") or final30.get("lock_status"),
            final30_freshness_class=str(final30.get("freshness_class") or "CURRENT"),
            final30_source_mode=str(final30.get("source_mode") or "CURRENT_SNAPSHOT"),
            final30_current_vs_historical=str(final30.get("current_vs_historical") or "CURRENT_TRADING_DAY_TRUTH"),
            final30_can_greenlight_today=str(final30.get("final_30_lock_status") or final30.get("lock_status") or "").upper() == "LOCKED",
            final30_stale_reason=final30.get("stale_reason"),
            final30_count=final30_count,
            final30_symbols=[str(s).upper() for s in list(symbols)[:30]],
            verified_snapshot_status=final30.get("final30_trade_data_status") or "UNKNOWN",
            trade_data_ready_count=_as_int(final30.get("trade_data_ready_count")),
            threshold=_as_int(final30.get("min_trade_ready_final30"), 20),
            trade_data_blocker=final30.get("exact_blocker") or final30.get("blocker"),
            open_positions=_as_int(t.get("open_positions_count")),
            **paper_session_evidence,
            paper_auto_approval_state=approval.get("paper_auto_approval") or approval.get("paper_auto_approval_policy"),
            monitor_state=monitor.get("fast_monitor_status"),
            runtime_contradictions=list((t.get("runtime_contradictions") or []) + (session.get("runtime_contradictions") or [])),
            auto_healer_previous_result=(t.get("auto_healer") or {}).get("last_heal_result") if isinstance(t.get("auto_healer"), dict) else None,
        )
        rendered = startup_decision_to_dict(decide_startup_state(evidence))
        rendered["available"] = True
        return rendered
    except Exception as exc:
        return {
            "available": False,
            "state": "STARTUP_COORDINATOR_UNAVAILABLE",
            "primary_blocker": "STARTUP_COORDINATOR_UNAVAILABLE",
            "next_action": "nse-market-open-validation --paper --hydrate-and-validate",
            "repair_action": "OPERATOR_REVIEW_REQUIRED",
            "error": type(exc).__name__,
            "reason": str(exc)[:160],
        }


def classify_health(
    t: dict[str, Any],
    playbook: str | None = None,
    *,
    paper_entry_safe: bool | None = None,
    hard_safety_blockers: list[str] | None = None,
) -> str:
    active_safety_blockers = safety_blockers() if hard_safety_blockers is None else hard_safety_blockers
    if active_safety_blockers:
        return HealthClassification.BLACK_HALT.value
    lifecycle_inactive = bool((t.get("paper_auto_approval") or {}).get("paper_auto_approval_lifecycle_inactive"))
    repairable_entry_gate_playbooks = {
        "HEAL_PROVIDER_WARMUP",
        "HEAL_FINAL30_TRADE_DATA_PARTIAL",
        "HEAL_FINAL30_MISSING",
        "HEAL_PARTIAL_FINAL_LOCK_MISSING",
        "HEAL_PARTIAL_DISCOVERY_STUCK",
    }
    if paper_entry_safe is False and not lifecycle_inactive and playbook not in repairable_entry_gate_playbooks:
        return HealthClassification.BLACK_HALT.value
    provider = (t.get("provider") or {}).get("provider_readiness_state")
    session = t.get("session") or {}
    final30 = t.get("final30") or {}
    adaptive = t.get("adaptive_universe") or {}
    monitor = t.get("fast_monitor") or {}
    if provider in {"PROVIDER_AUTH_FAILED", "PROVIDER_FAILED"}:
        return HealthClassification.RED_ESCALATE.value
    legacy_sessions = [s for s in (session.get("legacy_sessions_detected") or []) if s not in set(session.get("api_runtime_sessions") or [])]
    if session.get("duplicate_sessions_detected") or legacy_sessions or _active_runtime_contradictions(t):
        return HealthClassification.YELLOW_SELF_HEALING.value if playbook else HealthClassification.ORANGE_WAIT_RETRY.value
    if monitor.get("monitor_blocking_new_entries") and int(t.get("open_positions_count") or 0) > 0:
        return HealthClassification.BLACK_HALT.value
    prelaunch_ready = _prelaunch_ready_without_session(t, paper_entry_safe=paper_entry_safe)
    if t.get("market_open") and provider_trading_ready(provider) and final30.get("final_30_lock_status") == "LOCKED" and (session.get("canonical_paper_session_active") or prelaunch_ready) and not monitor.get("monitor_blocking_new_entries") and not _active_runtime_contradictions(t) and paper_entry_safe is not False:
        return HealthClassification.GREEN_READY.value
    if playbook and t.get("market_open"):
        return HealthClassification.YELLOW_SELF_HEALING.value
    return HealthClassification.ORANGE_WAIT_RETRY.value


def _prelaunch_ready_without_session(t: dict[str, Any], *, paper_entry_safe: bool | None = None) -> bool:
    provider = t.get("provider") or {}
    final30 = t.get("final30") or {}
    session = t.get("session") or {}
    safety = t.get("safety") or {}
    return bool(
        t.get("market_open")
        and provider_trading_ready(provider.get("provider_readiness_state"))
        and final30.get("final_30_lock_status") == "LOCKED"
        and session.get("canonical_paper_session_active") is False
        and int(t.get("open_positions_count") or 0) == 0
        and paper_entry_safe is not False
        and not bool(safety.get("live_order_enabled"))
        and not bool(safety.get("allow_live_trading"))
        and not bool(safety.get("real_broker_order_path_called"))
        and not bool(safety.get("credentials_printed"))
    )


def _blockers(t: dict[str, Any], *, hard_safety_blockers: list[str] | None = None) -> list[str]:
    blockers = list(safety_blockers() if hard_safety_blockers is None else hard_safety_blockers)
    provider = t.get("provider") or {}
    final30 = t.get("final30") or {}
    session = t.get("session") or {}
    monitor = t.get("fast_monitor") or {}
    adaptive = t.get("adaptive_universe") or {}
    final30_partial_with_provider_ok = bool(
        (final30.get("exact_blocker") or final30.get("final30_trade_data_status") in {"FINAL30_NOT_TRADE_READY", "FINAL30_DATA_PARTIAL"})
        and str(provider.get("provider_status") or "").upper() == "OK"
    )
    if not provider_trading_ready(provider.get("provider_readiness_state")) and not final30_partial_with_provider_ok:
        provider_blocker = _provider_global_down_blocker(provider)
        if provider_blocker:
            blockers.append(provider_blocker)
    if final30.get("final_30_lock_status") != "LOCKED":
        blockers.extend(final30.get("blockers") or ["FINAL30_NOT_LOCKED_BLOCK_NEW_ENTRIES"])
    elif final30.get("exact_blocker"):
        blocker = str(final30.get("exact_blocker"))
        if blocker == "NO_DATA_READY_CANDIDATES":
            blockers.append("NO_DATA_READY_CANDIDATES")
        else:
            blockers.append("FINAL30_DATA_PARTIAL")
    if adaptive.get("exact_blocker") and adaptive.get("progressive_lock_status") not in {"PARTIAL_FINAL_LOCK", "FINAL30_LOCKED"}:
        blockers.append(str(adaptive.get("exact_blocker")))
    if session.get("duplicate_sessions_detected"):
        blockers.append("DUPLICATE_PAPER_SESSION_BLOCKED")
    legacy_sessions = [s for s in (session.get("legacy_sessions_detected") or []) if s not in set(session.get("api_runtime_sessions") or [])]
    if legacy_sessions:
        blockers.append("LEGACY_RUNTIME_CONFLICT_DETECTED")
    contradiction_blockers, _warnings = partition_runtime_contradictions(
        session.get("runtime_contradictions") or []
    )
    blockers.extend(contradiction_blockers)
    if monitor.get("monitor_blocking_new_entries"):
        blockers.append(str(monitor.get("monitor_block_reason") or "FAST_MONITOR_BLOCKING_NEW_ENTRIES"))
    return sorted({b for b in blockers if b})


def build_status(
    *,
    simulate_market_open: bool = False,
    no_heal: bool = True,
    report_only: bool = False,
    telemetry: dict | None = None,
    paper_entry_gate: dict[str, Any] | None = None,
    state_root: str | None = None,
) -> dict[str, Any]:
    """Build healer status, requiring isolated state for simulations."""
    if state_root is not None and not simulate_market_open:
        raise storage.StateRootSafetyError(
            "state_root is valid only with simulate_market_open=True"
        )
    if simulate_market_open and report_only:
        raise storage.StateRootSafetyError(
            "report_only cannot be combined with simulate_market_open"
        )
    if simulate_market_open:
        isolated_root = storage.validate_isolated_state_root(
            state_root,
            purpose="auto-healer simulation",
        )
        with storage.state_root_context(
            isolated_root,
            purpose="auto-healer simulation",
        ):
            return _build_status(
                simulate_market_open=True,
                no_heal=no_heal,
                report_only=report_only,
                telemetry=telemetry,
                paper_entry_gate=paper_entry_gate,
            )
    if no_heal and not report_only:
        with storage.read_only_state_context():
            return _build_status(
                simulate_market_open=False,
                no_heal=True,
                report_only=False,
                telemetry=telemetry,
                paper_entry_gate=paper_entry_gate,
            )
    return _build_status(
        simulate_market_open=False,
        no_heal=no_heal,
        report_only=report_only,
        telemetry=telemetry,
        paper_entry_gate=paper_entry_gate,
    )


def _build_status(
    *,
    simulate_market_open: bool = False,
    no_heal: bool = True,
    report_only: bool = False,
    telemetry: dict | None = None,
    paper_entry_gate: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if telemetry is None:
        telemetry = collect_telemetry(simulate_market_open=simulate_market_open)
    startup_decision = _startup_coordinator_decision_from_telemetry(telemetry)
    playbook = choose_playbook(telemetry)
    action_report = calculate_action_recommendation(telemetry, dry_run=True)
    result = None
    if report_only:
        incident = create_incident_report("REPORT_ONLY_OPERATOR_REQUEST", telemetry, playbook=playbook)
        result = {"name": "REPORT_ONLY", "status": "SUCCESS", "action": "INCIDENT_REPORT_CREATED", "details": incident, "next_safe_command": "nse-auto-healer --status"}
    elif playbook and no_heal:
        if playbook == "HEAL_FINAL30_TRADE_DATA_PARTIAL":
            try:
                from app.final30_hydration import latest_hydration_result_summary

                latest = latest_hydration_result_summary()
            except Exception:
                latest = {}
            if latest:
                status_text = str(latest.get("status") or "").upper()
                if status_text == "FINAL30_TRADE_DATA_READY":
                    result_status = "SUCCESS"
                elif status_text in {"DHAN_CANDLE_BUDGET_INSUFFICIENT", "API_BUDGET_BLOCKED"}:
                    result_status = "BUDGET_BLOCKED"
                elif latest.get("exact_blocker"):
                    result_status = "PARTIAL"
                else:
                    result_status = status_text or "PARTIAL"
                result = {
                    "name": playbook,
                    "status": result_status,
                    "action": latest.get("action") or "RUN_FINAL30_HYDRATION_OR_REPLACEMENT",
                    "refresh_attempted_count": latest.get("refresh_attempted_count"),
                    "refresh_success_count": latest.get("refresh_success_count"),
                    "refresh_failed_count": latest.get("refresh_failed_count"),
                    "trade_data_ready_count": latest.get("trade_data_ready_count"),
                    "exact_blocker": latest.get("exact_blocker"),
                    "budget_status": latest.get("budget_status"),
                    "details": latest,
                    "next_safe_command": "nse-market-open-validation --paper --hydrate-and-validate",
                }
            else:
                result = {
                    "name": playbook,
                    "status": "NOT_RUN",
                    "action": (startup_decision or {}).get("repair_action") or "RUN_FINAL30_HYDRATION_OR_REPLACEMENT",
                    "next_safe_command": (startup_decision or {}).get("next_action") or "nse-market-open-validation --paper --hydrate-and-validate",
                }
        else:
            result = {"name": playbook, "status": "NOT_RUN", "action": "NO_HEAL_STATUS_ONLY", "next_safe_command": "nse-auto-healer --once"}
    elif playbook and not simulate_market_open:
        if action_report.action_verdict == ActionVerdict.DRY_RUN_ONLY.value:
            action_report = calculate_action_recommendation(telemetry, dry_run=False)
            result = action_report.playbook_result
            if result is None and action_report.actions_attempted:
                result = {
                    "name": action_report.action_name,
                    "status": action_report.action_verdict,
                    "action": "ACTION_GRAPH_EXECUTION",
                    "reason": action_report.operator_message,
                    "next_safe_command": action_report.next_safe_action,
                }
        if result is None:
            result = run_playbook(playbook, telemetry, no_heal=no_heal).as_dict()
    if (
        playbook == "HEAL_FINAL30_TRADE_DATA_PARTIAL"
        and isinstance(result, dict)
        and isinstance(startup_decision, dict)
        and startup_decision.get("repair_action")
        and startup_decision.get("repair_action") != "NONE"
        and result.get("action") in {None, "RUN_FINAL30_HYDRATION_OR_REPLACEMENT"}
    ):
        result = {
            **result,
            "action": startup_decision.get("repair_action"),
            "next_safe_command": startup_decision.get("next_action") or result.get("next_safe_command"),
        }
    gate_supplied = isinstance(paper_entry_gate, dict)
    if not gate_supplied:
        paper_entry_gate = paper_entry_allowed() if not simulate_market_open else {"safe": True, "blockers": []}
    canonical_safety_blockers = [] if gate_supplied else None
    health = classify_health(
        telemetry,
        playbook if result else None,
        paper_entry_safe=paper_entry_gate.get("safe"),
        hard_safety_blockers=canonical_safety_blockers,
    )
    if simulate_market_open:
        health = HealthClassification.GREEN_READY.value
    current_blockers = [] if simulate_market_open else _blockers(
        telemetry,
        hard_safety_blockers=canonical_safety_blockers,
    )
    hierarchy = evaluate_startup_hierarchy(
        telemetry,
        hard_safety_blockers=[] if simulate_market_open or gate_supplied else safety_blockers(),
        paper_entry_gate=paper_entry_gate,
    )
    counts = read_json("auto_healer_audit.json", []) or []
    attempts = [row for row in counts if isinstance(row, dict) and str(row.get("timestamp", ""))[:10] == datetime.now(IST).date().isoformat()]
    successes = [row for row in attempts if row.get("status") == "SUCCESS"]
    failures = [row for row in attempts if row.get("status") in {"FAILED", "ESCALATED"}]
    action_report_dict = action_report.to_dict()
    if telemetry.get("day_state") == "SESSION_CLOSED_CLEAN":
        next_safe = "nse-tomorrow-readiness"
    elif health == "GREEN_READY":
        session = telemetry.get("session") if isinstance(telemetry.get("session"), dict) else {}
        next_safe = "nse-paper-watch --once" if session.get("canonical_paper_session_active") else "nse-paper-start"
    else:
        next_safe = (
            (result or {}).get("next_safe_command")
            or (startup_decision or {}).get("next_action")
            or hierarchy.get("next_safe_command")
            or "nse-auto-healer --once"
        )
    result_status = str((result or {}).get("status") or "").upper()
    provider_payload = telemetry.get("provider") if isinstance(telemetry.get("provider"), dict) else {}
    provider_state = str(provider_payload.get("provider_readiness_state") or "").upper()
    final30 = telemetry.get("final30") if isinstance(telemetry.get("final30"), dict) else {}
    final30_partial = bool(
        final30.get("exact_blocker")
        or final30.get("final30_trade_data_status") in {"FINAL30_NOT_TRADE_READY", "FINAL30_DATA_PARTIAL"}
    )
    if health == HealthClassification.GREEN_READY.value:
        resolution_class = "READY"
    elif health == HealthClassification.BLACK_HALT.value:
        resolution_class = "HARD_SAFETY_BLOCK"
    elif bool((result or {}).get("manual_action_required")) or provider_state in {"PROVIDER_AUTH_FAILED", "PROVIDER_FAILED"}:
        resolution_class = "NEEDS_MANUAL_ACTION"
    elif result_status == "SUCCESS" or result_status.endswith("_PASS"):
        resolution_class = "AUTO_REPAIRED"
    elif result_status in {"FAILED", "ESCALATED"} or health == HealthClassification.RED_ESCALATE.value:
        resolution_class = "ESCALATED"
    elif final30_partial:
        resolution_class = "FINAL30_DATA_PARTIAL"
    elif provider_state in {"PROVIDER_NOT_READY", "PROVIDER_WARMING_UP", "PROVIDER_PARTIAL_READY", "PROVIDER_PARTIAL_FRESH", "PROVIDER_RATE_LIMITED"} or not telemetry.get("market_open"):
        resolution_class = "WAIT_FOR_MARKET_OR_PROVIDER"
    else:
        resolution_class = "WARNING_ONLY"
    status = {
        "auto_healer_status": "PASS" if health == "GREEN_READY" else ("ESCALATED" if health in {"RED_ESCALATE", "BLACK_HALT"} else "ACTIVE"),
        "health_classification": health,
        "resolution_class": resolution_class,
        "day_state": telemetry.get("day_state"),
        "last_heal_action": _last_heal_action_from_report(result, playbook, action_report),
        "last_heal_result": _last_heal_result_from_report(
            result, result_status, action_report
        ),
        "current_blockers": current_blockers,
        "provider_blocker_class": (
            None
            if final30_partial and str(provider_payload.get("provider_status") or "").upper() == "OK"
            else _provider_global_down_blocker(provider_payload)
        ),
        "final30_data_classification": (
            "NO_DATA_READY_CANDIDATES"
            if final30.get("exact_blocker") == "NO_DATA_READY_CANDIDATES"
            else "MARKET_CANDLE_WARMUP"
            if any(str((row or {}).get("reason")) == "MARKET_CANDLE_WARMUP" for row in (final30.get("bad_symbols") or []))
            else "SYMBOL_CANDLE_COVERAGE_PARTIAL"
            if final30_partial
            else None
        ),
        "next_data_action": ((startup_decision or {}).get("repair_action") or "RUN_FINAL30_HYDRATION_OR_REPLACEMENT") if final30_partial else None,
        "startup_coordinator": startup_decision,
        "startup_hierarchy": hierarchy,
        "paper_entry_allowed_safe": paper_entry_gate.get("safe"),
        "paper_entry_allowed_blockers": paper_entry_gate.get("blockers"),
        "token_expiry_status": (telemetry.get("dhan_runtime_dependencies") or {}).get("token_expiry_status"),
        "websocket_dependency_present": (telemetry.get("dhan_runtime_dependencies") or {}).get("websocket_dependency_present"),
        "next_retry_time": (result or {}).get("next_retry_time") or (telemetry.get("provider") or {}).get("next_retry_time"),
        "escalation_required": health in {"RED_ESCALATE", "BLACK_HALT"} or bool((result or {}).get("manual_action_required")),
        "last_report_path": ((result or {}).get("details") or {}).get("path"),
        "supervisor_active": (telemetry.get("session") or {}).get("market_open_supervisor_active"),
        "market_open_supervisor_active": (telemetry.get("session") or {}).get("market_open_supervisor_active"),
        "self_healing_playbooks_available": 15,
        "adaptive_universe": telemetry.get("adaptive_universe"),
        "playbooks_attempted_today": len(attempts),
        "playbooks_success_count": len(successes),
        "playbooks_failure_count": len(failures),
        "playbook_selected": playbook,
        "playbook_result": result,
        "next_safe_command": canonical_next_action(
            next_safe,
            session_closed=telemetry.get("day_state") == "SESSION_CLOSED_CLEAN",
        ),
        "telemetry": telemetry,
        "paper_only": True,
        "live_order_enabled": False,
        "allow_live_trading": False,
        "real_broker_order_path_called": False,
        "credentials_printed": False,
        "action_graph_report": action_report_dict,
    }
    if not no_heal or report_only:
        write_json("auto_healer_status.json", {k: v for k, v in status.items() if k != "telemetry"})
    return status


def auto_healer_section(
    *,
    simulate_market_open: bool = False,
    telemetry: dict | None = None,
    paper_entry_gate: dict[str, Any] | None = None,
) -> dict[str, Any]:
    status = build_status(
        simulate_market_open=simulate_market_open,
        no_heal=True,
        telemetry=telemetry,
        paper_entry_gate=paper_entry_gate,
        state_root=str(storage.get_state_root()) if simulate_market_open else None,
    )
    return {k: status.get(k) for k in (
        "auto_healer_status",
        "health_classification",
        "resolution_class",
        "startup_hierarchy",
        "day_state",
        "last_heal_action",
        "last_heal_result",
        "current_blockers",
        "provider_blocker_class",
        "final30_data_classification",
        "next_data_action",
        "paper_entry_allowed_safe",
        "paper_entry_allowed_blockers",
        "next_retry_time",
        "escalation_required",
        "last_report_path",
        "supervisor_active",
        "market_open_supervisor_active",
        "self_healing_playbooks_available",
        "playbooks_attempted_today",
        "playbooks_success_count",
        "playbooks_failure_count",
        "next_safe_command",
    )}
