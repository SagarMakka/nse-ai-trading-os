from __future__ import annotations

from datetime import datetime
from typing import Any, Callable
from zoneinfo import ZoneInfo

from app.final30_guard import final30_snapshot
from app.health_model import PlaybookResult
from app.incident_manager import create_incident_report
from app.position_manager import force_close_open_paper_positions
from app.position_monitor import run_position_check
from app.provider_readiness import provider_snapshot
from app.provider_readiness import provider_trading_ready, provider_usable_for_validation
from app.session_registry import session_snapshot
from app.state_guard import safety_blockers
from app.storage import read_json, write_json

IST = ZoneInfo("Asia/Kolkata")


def _audit(name: str, result: PlaybookResult) -> None:
    state = read_json("auto_healer_audit.json", []) or []
    if not isinstance(state, list):
        state = []
    row = {"timestamp": datetime.now(IST).isoformat(), "playbook": name, **result.as_dict()}
    state.append(row)
    write_json("auto_healer_audit.json", state[-500:])


def _noop(name: str, reason: str, next_safe: str = "nse-auto-healer --status") -> PlaybookResult:
    return PlaybookResult(name=name, status="SKIPPED", action="NO_HEAL_DRY_RUN", reason=reason, next_safe_command=next_safe)


def _as_int(value: Any) -> int:
    try:
        return int(value or 0)
    except Exception:
        return 0


def _provider_ltp_only_candle_gap(provider: dict[str, Any]) -> bool:
    fresh_ltp = _as_int(provider.get("fresh_ltp_count"))
    fresh_candles = _as_int(provider.get("fresh_candle_count") or provider.get("candle_ready_count"))
    missing_candles = _as_int(provider.get("candle_missing_count"))
    reason = str(provider.get("provider_error_summary") or provider.get("provider_block_reason") or "").upper()
    return bool(
        fresh_ltp > 0
        and fresh_candles == 0
        and (
            missing_candles > 0
            or reason in {"CORE_LTP_ONLY", "DHAN_CANDLE_PROVIDER_ERROR", "DHAN_CANDLES_MISSING"}
        )
    )


def _hard_provider_wait(provider: dict[str, Any]) -> bool:
    provider_state = str(provider.get("provider_readiness_state") or "").upper()
    provider_status = str(provider.get("provider_status") or "").upper()
    return bool(
        provider.get("cooldown_active")
        or provider_state in {"PROVIDER_AUTH_FAILED", "PROVIDER_RATE_LIMITED"}
        or provider_status in {"DHAN_TOKEN_UNAUTHORIZED", "RATE_LIMITED", "PROVIDER_COOLDOWN_ACTIVE"}
    )


def _final30_trade_data_blocked(final30: dict[str, Any]) -> bool:
    status = str(final30.get("final30_trade_data_status") or final30.get("trade_data_status") or "").upper()
    return bool(
        final30.get("exact_blocker")
        or status in {"FINAL30_NOT_TRADE_READY", "FINAL30_DATA_PARTIAL", "SNAPSHOT_NOT_TRADE_READY", "SNAPSHOT_DATA_PARTIAL"}
    )


def _bounded_symbols_from_payload(*payloads: dict[str, Any], cfg: Any | None = None) -> list[str]:
    cap = max(1, int(getattr(cfg, "market_open_active_refresh_max_symbols", 250) or 250))
    seen: set[str] = set()
    symbols: list[str] = []
    for payload in payloads:
        if not isinstance(payload, dict):
            continue
        raw = payload.get("symbols") or payload.get("final_30_symbols") or payload.get("active_symbols") or []
        for item in raw:
            symbol = str(item or "").upper().strip()
            if symbol and symbol not in seen:
                symbols.append(symbol)
                seen.add(symbol)
            if len(symbols) >= cap:
                return symbols
    return symbols


def heal_premarket_arming(t: dict[str, Any], *, no_heal: bool = False) -> PlaybookResult:
    if no_heal:
        return _noop("HEAL_PREMARKET_ARMING", "NO_HEAL_REQUESTED", "nse-start")
    from scripts.daily_start import arm_market_open_supervisor

    out = arm_market_open_supervisor(False)
    status = "SUCCESS" if out.get("armed") else "FAILED"
    return PlaybookResult("HEAL_PREMARKET_ARMING", status, "ARM_MARKET_OPEN_SUPERVISOR", out.get("reason"), next_safe_command="nse-paper-check", details=out)


def heal_market_open_stuck(t: dict[str, Any], *, no_heal: bool = False) -> PlaybookResult:
    if no_heal:
        return _noop("HEAL_MARKET_OPEN_STUCK", "NO_HEAL_REQUESTED", "nse-auto-healer --once")
    provider = provider_snapshot()
    if not provider_trading_ready(provider.get("provider_readiness_state")):
        return PlaybookResult("HEAL_MARKET_OPEN_STUCK", "WAIT_RETRY", "PROVIDER_WARMUP_DEFERRED", provider.get("provider_readiness_state"), provider.get("next_retry_time"), "nse-market-open-validation --paper --hydrate-and-validate", details=provider)
    return heal_final30_missing({**t, "provider": provider}, no_heal=False)


def heal_provider_warmup(t: dict[str, Any], *, no_heal: bool = False) -> PlaybookResult:
    provider = t.get("provider") or {}
    state = provider.get("provider_readiness_state")
    if state == "PROVIDER_AUTH_FAILED":
        report = create_incident_report("AUTH_FAILED_OR_IP_BLOCKED", t, playbook="HEAL_PROVIDER_WARMUP")
        return PlaybookResult("HEAL_PROVIDER_WARMUP", "HEAL_PROVIDER_WARMUP_FAILED_AUTH", "INCIDENT_REPORTED", "AUTH_FAILED_OR_IP_BLOCKED", next_safe_command="Review Dhan token/IP and rerun nse-start", manual_action_required=True, details=report)
    if no_heal or provider.get("cooldown_active"):
        status = "HEAL_PROVIDER_WARMUP_RETRY_SCHEDULED" if no_heal else "HEAL_PROVIDER_WARMUP_FAILED_RATE_LIMIT"
        return PlaybookResult("HEAL_PROVIDER_WARMUP", status, "RESPECT_DHAN_COOLDOWN", state, provider.get("next_retry_time"), "nse-market-open-validation --paper --hydrate-and-validate", details=provider)
    if not t.get("market_open"):
        return PlaybookResult("HEAL_PROVIDER_WARMUP", "HEAL_PROVIDER_WARMUP_RETRY_SCHEDULED", "WAIT_FOR_MARKET_OPEN", state, provider.get("next_retry_time"), "nse-market-open-validation --paper --hydrate-and-validate", details=provider)

    from app.config import load_config
    from app.adaptive_universe import build_active_universe, adaptive_status

    try:
        out = build_active_universe(load_config())
        refreshed = provider_snapshot()
    except Exception as exc:
        return PlaybookResult("HEAL_PROVIDER_WARMUP", "HEAL_PROVIDER_WARMUP_FAILED_REDUCED_UNIVERSE_VALIDATION", "RUN_ADAPTIVE_ACTIVE_UNIVERSE", str(exc)[:160], next_safe_command="nse-market-open-validation --paper --hydrate-and-validate")

    details = {"active_universe": out, "provider": refreshed, "adaptive_universe": adaptive_status(load_config())}
    if provider_usable_for_validation(refreshed.get("provider_readiness_state")) and not _provider_ltp_only_candle_gap(refreshed):
        return PlaybookResult("HEAL_PROVIDER_WARMUP", "HEAL_PROVIDER_WARMUP_PASS", "RUN_ADAPTIVE_ACTIVE_UNIVERSE", refreshed.get("provider_readiness_state"), next_safe_command="nse-market-open-validation --paper --hydrate-and-validate", details=details)
    if refreshed.get("cooldown_active") or refreshed.get("provider_readiness_state") == "PROVIDER_RATE_LIMITED":
        return PlaybookResult("HEAL_PROVIDER_WARMUP", "HEAL_PROVIDER_WARMUP_FAILED_RATE_LIMIT", "RUN_ADAPTIVE_ACTIVE_UNIVERSE", refreshed.get("provider_readiness_state"), refreshed.get("next_retry_time"), "nse-market-open-validation --paper --hydrate-and-validate", details=details)
    fresh_ltp = int(refreshed.get("fresh_ltp_count") or 0)
    fresh_candle = int(refreshed.get("fresh_candle_count") or 0)
    if fresh_ltp > 0 and fresh_candle == 0:
        from app.dhan_market_data import warmup_market_data
        from app.config import load_config as lcfg
        from app.universe_discovery import final_30_lock_status
        cfg = lcfg()
        f30 = final_30_lock_status()
        f30_symbols = [str(s).upper() for s in f30.get("final_30_symbols", []) if str(s or "").strip()][:30]
        refresh_symbols = f30_symbols or _bounded_symbols_from_payload(out, details.get("adaptive_universe") or {}, t.get("adaptive_universe") or {}, cfg=cfg)
        if refresh_symbols:
            final30_refresh = warmup_market_data(refresh_symbols, cfg, max_symbols=len(refresh_symbols), dry_run=False, force=True, mode="active_universe")
            refreshed = provider_snapshot()
            details["bounded_candle_refresh"] = final30_refresh
            details["bounded_candle_refresh_symbol_count"] = len(refresh_symbols)
            details["bounded_candle_refresh_scope"] = "FINAL30" if f30_symbols else "ACTIVE_UNIVERSE"
            if not f30_symbols:
                try:
                    active_retry = build_active_universe(cfg)
                    refreshed = provider_snapshot()
                    details["active_universe_after_candle_refresh"] = active_retry
                except Exception as exc:
                    details["active_universe_after_candle_refresh"] = {"status": "FAILED", "reason": str(exc)[:160]}
            details["provider_after_bounded_candle_refresh"] = refreshed
            if provider_usable_for_validation(refreshed.get("provider_readiness_state")) and not _provider_ltp_only_candle_gap(refreshed):
                action = "FINAL30_BOUNDED_CANDLE_REFRESH" if f30_symbols else "ACTIVE_UNIVERSE_BOUNDED_CANDLE_REFRESH"
                return PlaybookResult("HEAL_PROVIDER_WARMUP", "HEAL_PROVIDER_WARMUP_PASS", action, refreshed.get("provider_readiness_state"), next_safe_command="nse-market-open-validation --paper --hydrate-and-validate", details=details)
    status = "HEAL_PROVIDER_WARMUP_FAILED_NO_DATA" if fresh_ltp == 0 else "HEAL_PROVIDER_WARMUP_FAILED_REDUCED_UNIVERSE_VALIDATION"
    return PlaybookResult("HEAL_PROVIDER_WARMUP", status, "RUN_ADAPTIVE_ACTIVE_UNIVERSE", refreshed.get("provider_readiness_state"), refreshed.get("next_retry_time"), "nse-market-open-validation --paper --hydrate-and-validate", details=details)


def heal_final30_missing(t: dict[str, Any], *, no_heal: bool = False) -> PlaybookResult:
    provider = t.get("provider") or {}
    if not provider_usable_for_validation(provider.get("provider_readiness_state")):
        return PlaybookResult("HEAL_FINAL30_MISSING", "WAIT_RETRY", "WAIT_FOR_PROVIDER_FRESH_DATA", provider.get("provider_readiness_state"), provider.get("next_retry_time"), "nse-market-open-validation --paper --hydrate-and-validate", details=provider)
    if no_heal:
        return _noop("HEAL_FINAL30_MISSING", "NO_HEAL_REQUESTED", "nse-market-open-validation --paper --hydrate-and-validate")
    from app.config import load_config
    from app.adaptive_universe import build_active_universe, adaptive_status

    out = build_active_universe(load_config())
    lock = final30_snapshot()
    status = "SUCCESS" if lock.get("final_30_lock_status") == "LOCKED" else "WAIT_RETRY"
    return PlaybookResult("HEAL_FINAL30_MISSING", status, "RUN_ADAPTIVE_ACTIVE_UNIVERSE", lock.get("reason") or out.get("reason"), out.get("next_allowed_request_time"), "nse-paper-check", details={"discovery": out, "final30": lock, "adaptive_universe": adaptive_status(load_config())})


def heal_final30_trade_data_partial(t: dict[str, Any], *, no_heal: bool = False) -> PlaybookResult:
    provider = t.get("provider") or {}
    final30 = t.get("final30") or {}
    if final30.get("final_30_lock_status") != "LOCKED":
        if not provider_usable_for_validation(provider.get("provider_readiness_state")):
            return PlaybookResult(
                "HEAL_FINAL30_TRADE_DATA_PARTIAL",
                "WAIT_RETRY",
                "WAIT_FOR_PROVIDER_GLOBAL_READY",
                provider.get("provider_readiness_state"),
                provider.get("next_retry_time"),
                "nse-market-open-validation --paper --hydrate-and-validate",
                details=provider,
            )
        return heal_final30_missing(t, no_heal=no_heal)
    if no_heal:
        return _noop(
            "HEAL_FINAL30_TRADE_DATA_PARTIAL",
            str(final30.get("exact_blocker") or "FINAL30_DATA_PARTIAL"),
            "nse-market-open-validation --paper --hydrate-and-validate",
        )
    provider_state = str(provider.get("provider_readiness_state") or "").upper()
    provider_status = str(provider.get("provider_status") or "").upper()
    if _hard_provider_wait(provider):
        return PlaybookResult(
            "HEAL_FINAL30_TRADE_DATA_PARTIAL",
            "WAIT_RETRY",
            "WAIT_FOR_PROVIDER_GLOBAL_READY",
            provider_state or provider_status,
            provider.get("next_retry_time"),
            "nse-market-open-validation --paper --hydrate-and-validate",
            details=provider,
        )
    prefer_direct_final30_repair = bool(
        provider_state == "PROVIDER_FAILED"
        and final30.get("final_30_lock_status") == "LOCKED"
        and _final30_trade_data_blocked(final30)
    )
    from app.config import load_config
    try:
        from app.startup_coordinator import (
            RepairAction,
            collect_startup_evidence,
            decide_startup_state,
            execute_repair_action,
            revalidate_after_repair,
            select_repair_action,
            startup_decision_to_dict,
        )

        if not prefer_direct_final30_repair:
            cfg = load_config()
            evidence = collect_startup_evidence(cfg=cfg)
            decision = decide_startup_state(evidence)
            action = select_repair_action(decision)
            coordinator_actions = {
                RepairAction.RUN_FINAL30_LTP_REFRESH,
                RepairAction.RUN_FINAL30_CANDLE_HYDRATION,
                RepairAction.RUN_FINAL30_TRADE_DATA_REBUILD,
                RepairAction.RUN_FINAL30_REPLACEMENT,
                RepairAction.REBUILD_VERIFIED_SNAPSHOT,
            }
            if action in coordinator_actions:
                repair = execute_repair_action(action, evidence, dry_run=False)
                after = revalidate_after_repair(repair_result=repair, previous_evidence=evidence)
                after_dict = startup_decision_to_dict(after)
                if after.paper_runtime_allowed or after.can_start_session:
                    status = "SUCCESS"
                elif after.state.value == "TRUE_EXTERNAL_PROVIDER_BLOCKER":
                    status = "ESCALATED"
                else:
                    status = "WAIT_RETRY"
                return PlaybookResult(
                    "HEAL_FINAL30_TRADE_DATA_PARTIAL",
                    status,
                    action.value,
                    after.primary_blocker or after.state.value,
                    next_safe_command=after.next_action,
                    manual_action_required=after.state.value == "TRUE_EXTERNAL_PROVIDER_BLOCKER",
                    details={
                        "before": startup_decision_to_dict(decision),
                        "repair": repair,
                        "after": after_dict,
                    },
                )
    except Exception:
        pass

    from app.final30_hydration import hydrate_or_replace_final30

    out = hydrate_or_replace_final30(load_config(), no_heal=False)
    if out.get("status") == "FINAL30_TRADE_DATA_READY":
        status = "SUCCESS"
    elif out.get("next_data_action") == "TRUE_EXTERNAL_DHAN_LTP_BLOCKER":
        status = "ESCALATED"
    else:
        status = "WAIT_RETRY"
    return PlaybookResult(
        "HEAL_FINAL30_TRADE_DATA_PARTIAL",
        status,
        out.get("action") or "RUN_FINAL30_HYDRATION_OR_REPLACEMENT",
        out.get("status"),
        next_safe_command="nse-paper-check",
        manual_action_required=out.get("next_data_action") == "TRUE_EXTERNAL_DHAN_LTP_BLOCKER",
        details=out,
    )


def heal_base_universe_missing(t: dict[str, Any], *, no_heal: bool = False) -> PlaybookResult:
    if no_heal:
        return _noop("HEAL_BASE_UNIVERSE_MISSING", "NO_HEAL_REQUESTED", "nse-eod-build-next-universe")
    from app.config import load_config
    from app.adaptive_universe import build_base_universe

    out = build_base_universe(load_config())
    return PlaybookResult("HEAL_BASE_UNIVERSE_MISSING", "SUCCESS" if out.get("symbol_count", 0) >= 10 else "FAILED", "BUILD_FALLBACK_BASE_UNIVERSE", out.get("status"), next_safe_command="nse-build-active-universe", details=out)


def heal_partial_final_lock_missing(t: dict[str, Any], *, no_heal: bool = False) -> PlaybookResult:
    if no_heal:
        return _noop("HEAL_PARTIAL_FINAL_LOCK_MISSING", "NO_HEAL_REQUESTED", "nse-market-open-validation --paper --hydrate-and-validate")
    return heal_final30_missing(t, no_heal=False)


def heal_partial_discovery_stuck(t: dict[str, Any], *, no_heal: bool = False) -> PlaybookResult:
    return heal_final30_missing(t, no_heal=no_heal)


def heal_stale_market_cache(t: dict[str, Any], *, no_heal: bool = False) -> PlaybookResult:
    if no_heal:
        return _noop("HEAL_STALE_MARKET_CACHE", "NO_HEAL_REQUESTED", "nse-clear-stale-market-cache --paper")
    try:
        from scripts.clear_stale_market_cache import quarantine_market_cache

        out = quarantine_market_cache(target_date=datetime.now(IST).date().isoformat())
    except Exception as exc:
        out = {"status": "FAILED", "reason": str(exc)[:160]}
    return PlaybookResult("HEAL_STALE_MARKET_CACHE", "SUCCESS" if out.get("ok") else "FAILED", "QUARANTINE_STALE_CACHE", out.get("reason"), next_safe_command="nse-market-open-validation --paper --hydrate-and-validate", details=out)


def heal_canonical_session_missing(t: dict[str, Any], *, no_heal: bool = False) -> PlaybookResult:
    if no_heal:
        return _noop("HEAL_CANONICAL_SESSION_MISSING", "NO_HEAL_REQUESTED", "nse-paper-start")
    from app.paper_session_control import start_canonical_paper_session_if_safe

    out = start_canonical_paper_session_if_safe(reason="MARKET_OPEN_SESSION_STOPPED")
    ok = out.get("status") in {"PAPER_SESSION_START_REQUESTED", "PAPER_SESSION_ALREADY_RUNNING"}
    return PlaybookResult("HEAL_CANONICAL_SESSION_MISSING", "SUCCESS" if ok else "FAILED", "START_CANONICAL_PAPER_SESSION", out.get("status"), next_safe_command="nse-paper-check", details=out)


def heal_legacy_session_conflict(t: dict[str, Any], *, no_heal: bool = False) -> PlaybookResult:
    sessions = (t.get("session") or {}).get("legacy_sessions_detected") or []
    from app.runtime_guard import cleanup_legacy_runtime

    out = cleanup_legacy_runtime(no_heal=no_heal)
    if out.get("cleanup_result") == "SUCCESS":
        return PlaybookResult("HEAL_LEGACY_RUNTIME_CONFLICT", "SUCCESS", "TERMINATE_LEGACY_RUNTIME_ONLY", f"legacy_sessions={sessions}", next_safe_command="nse-paper-check", details=out)
    if out.get("cleanup_result") == "NOT_RUN_NO_HEAL":
        return PlaybookResult("HEAL_LEGACY_RUNTIME_CONFLICT", "SKIPPED", "NO_HEAL_STATUS_ONLY", f"legacy_sessions={sessions}", next_safe_command="nse-auto-healer --once", details=out)
    return PlaybookResult("HEAL_LEGACY_RUNTIME_CONFLICT", "ESCALATED", "BLOCK_NEW_ENTRIES_LEGACY_RUNTIME_CONFLICT", ",".join(out.get("blockers") or []) or f"legacy_sessions={sessions}", next_safe_command=out.get("next_operator_command") or "nse-paper-watch --once", manual_action_required=True, details=out)


def heal_operator_stopped_stale(t: dict[str, Any], *, no_heal: bool = False) -> PlaybookResult:
    stop_state = read_json("paper_session_stop.json", {}) or {}
    today = datetime.now(IST).date().isoformat()
    if stop_state.get("date") == today:
        return PlaybookResult("HEAL_OPERATOR_STOPPED_STALE", "SKIPPED", "RESPECT_CURRENT_DAY_OPERATOR_STOP", "CURRENT_DAY_OPERATOR_STOP", next_safe_command="nse-paper-start", manual_action_required=True)
    if no_heal:
        return _noop("HEAL_OPERATOR_STOPPED_STALE", "STALE_OPERATOR_STOP_MARKER", "nse-auto-healer --once")
    write_json("paper_session_stop.json", {"date": today, "status": "CLEARED_STALE_OPERATOR_STOP", "cleared_at": datetime.now(IST).isoformat()})
    return PlaybookResult("HEAL_OPERATOR_STOPPED_STALE", "SUCCESS", "CLEAR_STALE_OPERATOR_STOP", "STALE_PREVIOUS_DAY_OPERATOR_STOP", next_safe_command="nse-auto-healer --once")


def heal_fast_monitor_stale(t: dict[str, Any], *, no_heal: bool = False) -> PlaybookResult:
    if no_heal:
        return _noop("HEAL_FAST_MONITOR_STALE", "NO_HEAL_REQUESTED", "nse-position-monitor-status")
    out = run_position_check()
    ok = out.get("status") in {"OK", "NO_OPEN_POSITIONS"}
    return PlaybookResult("HEAL_FAST_MONITOR_STALE", "SUCCESS" if ok else "FAILED", "RUN_FAST_POSITION_CHECK", out.get("status"), next_safe_command="nse-paper-watch --once", details=out)


def heal_stale_open_position(t: dict[str, Any], *, no_heal: bool = False) -> PlaybookResult:
    if no_heal:
        return _noop("HEAL_STALE_OPEN_POSITION", "NO_HEAL_REQUESTED", "nse-paper-clear-stale --paper")
    out = force_close_open_paper_positions(reason="STALE_PREVIOUS_DAY_PAPER_POSITION_AUTO_HEAL")
    if not out.get("ok"):
        return PlaybookResult(
            "HEAL_STALE_OPEN_POSITION",
            "ESCALATED",
            "PRESERVE_ECONOMIC_STATE_FOR_REVIEW",
            out.get("reason") or out.get("status"),
            next_safe_command="nse-paper-check",
            manual_action_required=True,
            details=out,
        )
    return PlaybookResult("HEAL_STALE_OPEN_POSITION", "SUCCESS", "PAPER_FORCE_CLOSE_STALE_POSITIONS", out.get("reason"), next_safe_command="nse-paper-check", details=out)


def heal_eod_squareoff(t: dict[str, Any], *, no_heal: bool = False) -> PlaybookResult:
    if no_heal:
        return _noop("HEAL_EOD_SQUAREOFF", "NO_HEAL_REQUESTED", "nse-paper-check")
    out = force_close_open_paper_positions(reason="EOD_FORCE_CLOSE")
    status = "SUCCESS" if out.get("ok") else "ESCALATED"
    return PlaybookResult(
        "HEAL_EOD_SQUAREOFF",
        status,
        "FORCE_CLOSE_PAPER_POSITIONS" if out.get("ok") else "TYPED_EOD_QUOTE_REQUIRED",
        out.get("reason") or out.get("status"),
        next_safe_command="nse-paper-check",
        manual_action_required=not bool(out.get("ok")),
        details=out,
    )


def heal_corrupt_state(t: dict[str, Any], *, no_heal: bool = False) -> PlaybookResult:
    report = create_incident_report("STATE_FILE_CORRUPT_BLOCK_TRADING", t, playbook="HEAL_CORRUPT_STATE")
    return PlaybookResult("HEAL_CORRUPT_STATE", "ESCALATED", "INCIDENT_REPORTED", "STATE_FILE_CORRUPT_BLOCK_TRADING", next_safe_command="Review data/backups and rerun nse-preflight", manual_action_required=True, details=report)


def heal_paper_auto_approval_ambiguity(t: dict[str, Any], *, no_heal: bool = False) -> PlaybookResult:
    policy = t.get("paper_auto_approval") or {}
    if not policy.get("configured"):
        return PlaybookResult("HEAL_PAPER_AUTO_APPROVAL_AMBIGUITY", "WAIT_RETRY", "WAIT_FOR_SAFE_DAILY_STARTUP", "PAPER_AUTO_APPROVAL_MANAGED_BY_NSE_START", next_safe_command=policy.get("next_safe_command") or "nse-start")
    if no_heal:
        return _noop("HEAL_PAPER_AUTO_APPROVAL_AMBIGUITY", "NO_HEAL_REQUESTED", "nse-start")
    if provider_usable_for_validation(t.get("provider", {}).get("provider_readiness_state")) and t.get("final30", {}).get("final_30_lock_status") == "LOCKED":
        return PlaybookResult(
            "HEAL_PAPER_AUTO_APPROVAL_AMBIGUITY",
            "AWAITING_APPROVAL",
            "NEEDS_OPERATOR_APPROVAL",
            "PAPER_AUTO_APPROVAL_REQUIRES_EXPLICIT_OPERATOR_APPROVAL",
            next_safe_command=policy.get("next_safe_command") or "nse-start",
            manual_action_required=True,
            details={"configured": True, "enabled": bool(policy.get("enabled")), "paper_only": True},
        )
    return PlaybookResult("HEAL_PAPER_AUTO_APPROVAL_AMBIGUITY", "WAIT_RETRY", "WAIT_FOR_STARTUP_GATES", "PROVIDER_OR_FINAL30_NOT_READY", next_safe_command="nse-market-open-validation --paper --hydrate-and-validate")


def heal_schema_drift(t: dict[str, Any], *, no_heal: bool = False) -> PlaybookResult:
    return PlaybookResult("HEAL_SCHEMA_DRIFT", "SUCCESS", "NORMALIZE_OR_REJECT_MALFORMED_PAYLOADS", "candidate_normalizer_active", next_safe_command="nse-paper-check")


PLAYBOOKS: dict[str, Callable[[dict[str, Any]], PlaybookResult]] = {}


def choose_playbook(t: dict[str, Any]) -> str | None:
    if safety_blockers():
        return "HEAL_CORRUPT_STATE" if (t.get("state") or {}).get("critical_state_blocked") else None
    session = t.get("session") or {}
    provider = t.get("provider") or {}
    final30 = t.get("final30") or {}
    monitor = t.get("fast_monitor") or {}
    if session.get("duplicate_sessions_detected") or session.get("legacy_sessions_detected"):
        return "HEAL_LEGACY_RUNTIME_CONFLICT"
    if not t.get("market_open"):
        adaptive = t.get("adaptive_universe") or {}
        if adaptive and adaptive.get("base_universe_status") in {None, "SAFE_BLOCKED"}:
            return "HEAL_BASE_UNIVERSE_MISSING"
        market = t.get("market") or {}
        if str(market.get("calendar_status") or market.get("market_session_status") or "").upper() in {"POST_MARKET", "MARKET_CLOSED", "WEEKEND_CLOSED", "EXCHANGE_HOLIDAY"}:
            return None
        return "HEAL_PREMARKET_ARMING"
    if (
        final30.get("final_30_lock_status") == "LOCKED"
        and _final30_trade_data_blocked(final30)
        and not _hard_provider_wait(provider)
    ):
        return "HEAL_FINAL30_TRADE_DATA_PARTIAL"
    if not provider_trading_ready(provider.get("provider_readiness_state")):
        if provider.get("provider_readiness_state") in {"PROVIDER_CACHE_ONLY", "PROVIDER_STALE_CACHE_ONLY"}:
            return "HEAL_STALE_MARKET_CACHE"
        return "HEAL_PROVIDER_WARMUP"
    if final30.get("final_30_lock_status") != "LOCKED":
        adaptive = t.get("adaptive_universe") or {}
        if int(adaptive.get("validated_symbol_count") or 0) >= 10:
            return "HEAL_PARTIAL_FINAL_LOCK_MISSING"
        return "HEAL_PARTIAL_DISCOVERY_STUCK" if (t.get("discovery") or {}).get("candidate_pool_count") else "HEAL_FINAL30_MISSING"
    if final30.get("exact_blocker") or final30.get("final30_trade_data_status") in {"FINAL30_NOT_TRADE_READY", "FINAL30_DATA_PARTIAL"}:
        return "HEAL_FINAL30_TRADE_DATA_PARTIAL"
    if monitor.get("monitor_blocking_new_entries") and int(t.get("open_positions_count") or 0) > 0:
        return "HEAL_FAST_MONITOR_STALE"
    # Session launch belongs to the final startup gate, after every readiness
    # fact has been revalidated. A stopped session and stopped paper approval
    # are normal prelaunch states, not incidents for the healer to escalate.
    return None


def run_playbook(name: str, telemetry: dict[str, Any], *, no_heal: bool = False) -> PlaybookResult:
    funcs: dict[str, Callable[..., PlaybookResult]] = {
        "HEAL_PREMARKET_ARMING": heal_premarket_arming,
        "HEAL_MARKET_OPEN_STUCK": heal_market_open_stuck,
        "HEAL_PROVIDER_WARMUP": heal_provider_warmup,
        "HEAL_FINAL30_MISSING": heal_final30_missing,
        "HEAL_FINAL30_TRADE_DATA_PARTIAL": heal_final30_trade_data_partial,
        "HEAL_BASE_UNIVERSE_MISSING": heal_base_universe_missing,
        "HEAL_BASE_UNIVERSE_WEAK": heal_base_universe_missing,
        "HEAL_PARTIAL_FINAL_LOCK_MISSING": heal_partial_final_lock_missing,
        "HEAL_PARTIAL_DISCOVERY_STUCK": heal_partial_discovery_stuck,
        "HEAL_STALE_MARKET_CACHE": heal_stale_market_cache,
        "HEAL_CANONICAL_SESSION_MISSING": heal_canonical_session_missing,
        "HEAL_LEGACY_SESSION_CONFLICT": heal_legacy_session_conflict,
        "HEAL_LEGACY_RUNTIME_CONFLICT": heal_legacy_session_conflict,
        "HEAL_OPERATOR_STOPPED_STALE": heal_operator_stopped_stale,
        "HEAL_FAST_MONITOR_STALE": heal_fast_monitor_stale,
        "HEAL_STALE_OPEN_POSITION": heal_stale_open_position,
        "HEAL_EOD_SQUAREOFF": heal_eod_squareoff,
        "HEAL_CORRUPT_STATE": heal_corrupt_state,
        "HEAL_PAPER_AUTO_APPROVAL_AMBIGUITY": heal_paper_auto_approval_ambiguity,
        "HEAL_SCHEMA_DRIFT": heal_schema_drift,
    }
    func = funcs.get(name)
    if not func:
        result = PlaybookResult(name, "FAILED", "UNKNOWN_PLAYBOOK", "UNKNOWN_PLAYBOOK", manual_action_required=True)
    else:
        result = func(telemetry, no_heal=no_heal)
    _audit(name, result)
    return result
