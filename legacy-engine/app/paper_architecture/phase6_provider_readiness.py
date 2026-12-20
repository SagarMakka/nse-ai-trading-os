from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from app.provider_readiness import provider_trading_ready

from .common import IST, parse_timestamp, utc_now


LIVE_READINESS_MAX_AGE = timedelta(minutes=10)
RECONCILIATION_EVIDENCE_MAX_AGE = timedelta(minutes=10)


def _payload(result: Any) -> dict[str, Any]:
    if not isinstance(result, dict):
        return {}
    nested = result.get("payload")
    return nested if isinstance(nested, dict) else result


def _returncode(result: Any) -> int:
    if not isinstance(result, dict):
        return 1
    try:
        return int(result.get("returncode", result.get("exit_code", 1)))
    except (TypeError, ValueError):
        return 1


def _nested_values(payload: Any, keys: set[str]) -> list[Any]:
    values: list[Any] = []
    if isinstance(payload, dict):
        for key, value in payload.items():
            if str(key) in keys:
                values.append(value)
            values.extend(_nested_values(value, keys))
    elif isinstance(payload, list):
        for value in payload:
            values.extend(_nested_values(value, keys))
    return values


def _first_int(payload: Any, keys: set[str], default: int = -1) -> int:
    for value in _nested_values(payload, keys):
        try:
            return int(value)
        except (TypeError, ValueError):
            continue
    return default


_PRESTART_ENTRY_BLOCKER_PREFIXES = {
    "SESSION_NOT_RUNNING",
    "MONITOR_OWNER_NOT_ACTIVE",
    "AGENT_HEALTH_BLOCKED",
    "STALE_SESSION_DETECTED",
    "PAPER_TRANSACTION_PAPER_TRANSACTION_RECOVERY_REQUIRED",
    "RUNTIME_SCHEMA_REQUIRED_KEY_MISSING",
}


def _final30_returncode_acceptably_prestart_only(final30_result: Any, final30: dict[str, Any]) -> bool:
    if _returncode(final30_result) == 0:
        return True
    gate = final30.get("paper_entry_allowed")
    if not isinstance(gate, dict):
        return False
    blockers = [str(item) for item in (gate.get("blockers") or []) if item]
    schema_blockers = [str(item) for item in (gate.get("runtime_schema_blockers") or []) if item]
    all_blockers = blockers + schema_blockers
    if not all_blockers:
        return False
    return all(
        str(item).split(":", 1)[0] in _PRESTART_ENTRY_BLOCKER_PREFIXES
        for item in all_blockers
    )


def _status_values(payload: Any) -> set[str]:
    statuses = set()
    for value in _nested_values(
        payload,
        {
            "status",
            "reason",
            "diagnostic_status",
            "provider_status",
            "provider_readiness_state",
            "provider_block_reason",
            "provider_failure_reason",
            "provider_error_summary",
            "trade_event_evidence_status",
            "final30_trade_data_status",
            "validation_status",
            "exact_blocker",
            "candle_readiness_state",
        },
    ):
        if isinstance(value, str) and value.strip():
            statuses.add(value.strip().upper())
    return statuses


def normalize_provider_readiness(results: dict[str, Any], target_date: str) -> dict[str, Any]:
    core_result = results.get("core")
    dhan_result = results.get("dhan")
    zerodha_result = results.get("zerodha")
    final30_result = results.get("final30")
    core = _payload(core_result)
    dhan = _payload(dhan_result)
    zerodha = _payload(zerodha_result)
    final30 = _payload(final30_result)

    core_statuses = _status_values(core)
    dhan_statuses = _status_values(dhan)
    zerodha_statuses = _status_values(zerodha)
    final30_statuses = _status_values(final30)
    core_ready = _returncode(core_result) == 0 and "CORE_DATA_READY" in core_statuses and core.get("usable_for_strategy") is True
    dhan_state = str(dhan.get("provider_readiness_state") or dhan.get("status") or "")
    dhan_count = dhan.get("fresh_ltp_count", dhan.get("ltp_count", 0))
    dhan_event_count = dhan.get("event_ready_symbol_count", 0)
    try:
        dhan_count = int(dhan_count)
    except (TypeError, ValueError):
        dhan_count = 0
    try:
        dhan_event_count = int(dhan_event_count)
    except (TypeError, ValueError):
        dhan_event_count = 0
    dhan_diag = str(dhan.get("diagnostic_status") or "")
    dhan_ltp_event_status_ok = dhan_diag in {"DHAN_LTP_READY", "CORE_LTP_READY", "FINAL30_LTP_READY"}
    dhan_ready = (
        _returncode(dhan_result) == 0
        and provider_trading_ready(dhan_state)
        and dhan.get("trading_ready") is True
        and dhan.get("live_probe_success") is True
        and dhan_ltp_event_status_ok
        and str(dhan.get("event_evidence_status") or "") == "DHAN_EVENT_TIME_READY"
        and dhan_event_count > 0
        and dhan_count > 0
        and not bool(dhan.get("cooldown_active"))
    )
    dhan_event_ready = (
        dhan_ltp_event_status_ok
        and dhan.get("live_probe_success") is True
        and str(dhan.get("event_evidence_status") or "") == "DHAN_EVENT_TIME_READY"
        and dhan_event_count > 0
        and dhan_count > 0
        and not bool(dhan.get("cooldown_active"))
    )

    zerodha_ready = (
        _returncode(zerodha_result) == 0
        and str(zerodha.get("status") or "") == "ZERODHA_BACKUP_READY"
        and zerodha.get("trade_event_evidence_ready") is True
        and str(zerodha.get("trade_event_evidence_status") or "") == "PROVIDER_EVENT_TIME_READY"
        and zerodha.get("ltp_event_timestamp_ambiguous") is not True
        and zerodha.get("trade_authorizing_ready") is True
    )
    disagreement = bool(dhan.get("provider_disagreement") or zerodha.get("provider_disagreement"))
    final30_section = final30.get("final30") if isinstance(final30.get("final30"), dict) else final30
    router = final30.get("market_data_router") if isinstance(final30.get("market_data_router"), dict) else {}
    if not router and isinstance(final30_section, dict):
        router = final30_section.get("market_data_router") if isinstance(final30_section.get("market_data_router"), dict) else {}
    selected_candle_sources = router.get("selected_candle_sources") if isinstance(router.get("selected_candle_sources"), dict) else {}
    zerodha_current_day_candles = bool(
        router
        and str(router.get("data_router_status") or "") in {"ROUTER_READY", "ROUTER_PARTIAL"}
        and int(router.get("fresh_candle_count") or 0) > 0
        and int(router.get("missing_candle_count") or 0) == 0
        and int(router.get("stale_candle_count") or 0) == 0
        and selected_candle_sources
        and all(str(source or "").lower().startswith("zerodha") for source in selected_candle_sources.values())
    )
    router_disagreement = int(router.get("provider_disagreement_count") or 0) > 0
    if router_disagreement:
        disagreement = True

    symbol_lists = _nested_values(final30, {"final_30_symbols", "symbols"})
    raw_symbols = next((value for value in symbol_lists if isinstance(value, list) and len(value) == 30), [])
    symbols = [str(value).strip().upper() for value in raw_symbols]
    unique_symbols = {value for value in symbols if value}
    declared_count = _first_int(final30, {"final_30_count", "final30_count", "unique_symbol_count"})
    trade_ready_count = _first_int(final30, {"trade_ready_count", "trade_data_ready_count", "final30_trade_ready_count"})
    minimum_trade_ready = _first_int(final30, {"min_trade_ready_final30", "min_trade_ready_count", "min_trade_ready_threshold"})
    dates = {str(value)[:10] for value in _nested_values(final30, {"date", "trading_date", "session_date"}) if value}
    final30_returncode_ok = _final30_returncode_acceptably_prestart_only(final30_result, final30)
    final30_ready = (
        final30_returncode_ok
        and target_date in dates
        and declared_count == 30
        and len(symbols) == 30
        and len(unique_symbols) == 30
        and minimum_trade_ready > 0
        and trade_ready_count >= minimum_trade_ready
        and "FINAL30_TRADE_DATA_READY" in final30_statuses
    )
    mixed_ready = bool(dhan_event_ready and zerodha_current_day_candles and final30_ready and not disagreement)
    mixed_rejection_reason = None
    if not mixed_ready and zerodha_current_day_candles:
        if not dhan_event_ready:
            mixed_rejection_reason = "MIXED_PROVIDER_REJECTED_DHAN_EVENT_EVIDENCE_MISSING"
        elif disagreement:
            mixed_rejection_reason = "MIXED_PROVIDER_REJECTED_PROVIDER_DISAGREEMENT"
        elif not final30_ready:
            mixed_rejection_reason = "MIXED_PROVIDER_REJECTED_FINAL30_NOT_READY"
    elif not mixed_ready and zerodha_ready and not zerodha_current_day_candles:
        mixed_rejection_reason = "MIXED_PROVIDER_REJECTED_ZERODHA_CANDLES_NOT_CURRENT_DAY"

    # Dhan is primary only when both its live event probe and the strategy's
    # approved core cache are ready.  A healthy LTP probe alone may authorize
    # event time only for the explicit mixed route when Final30 proves current
    # Zerodha candles and there is no provider disagreement.
    provider = (
        "DHAN"
        if dhan_ready and core_ready
        else "DHAN_LTP_ZERODHA_CANDLES"
        if mixed_ready
        else "ZERODHA"
        if zerodha_ready
        else None
    )

    blockers: list[str] = []
    hard_candle_blockers = [
        status
        for status in sorted(core_statuses | dhan_statuses | final30_statuses)
        if status in {"DHAN_CANDLE_PROVIDER_ERROR", "PROVIDER_CANDLES_STALE", "CANDLES_NOT_READY", "DHAN_CANDLES_MISSING"}
    ]
    blockers.extend(hard_candle_blockers)
    if not core_ready and not zerodha_ready:
        blockers.append("CORE_DATA_NOT_READY")
    if provider is None:
        blockers.append("NO_APPROVED_PROVIDER_EVENT_EVIDENCE")
    if provider is None and mixed_rejection_reason:
        blockers.append(mixed_rejection_reason)
    if disagreement:
        blockers.append("PROVIDER_DISAGREEMENT")
    if not final30_ready:
        blockers.append("FINAL30_NOT_READY")
    return {
        "ready": (core_ready or zerodha_ready) and provider is not None and not disagreement and final30_ready,
        "core_ready": core_ready,
        "dhan_ready": dhan_ready,
        "zerodha_ready": zerodha_ready,
        "dhan_event_ready": dhan_event_ready,
        "zerodha_current_day_candles": zerodha_current_day_candles,
        "mixed_provider_ready": mixed_ready,
        "mixed_provider_rejection_reason": mixed_rejection_reason,
        "selected_provider": provider,
        "selected_ltp_provider": "DHAN" if provider == "DHAN_LTP_ZERODHA_CANDLES" else provider,
        "selected_candle_provider": "ZERODHA" if provider == "DHAN_LTP_ZERODHA_CANDLES" else provider,
        "current_session_event_data": provider is not None,
        "no_provider_disagreement": not disagreement,
        "final30_ready": final30_ready,
        "final30_command_returncode": _returncode(final30_result),
        "final30_prestart_entry_blockers_ignored": _returncode(final30_result) != 0 and final30_returncode_ok,
        "final30_unique_count": len(unique_symbols),
        "trade_ready_count": trade_ready_count,
        "minimum_trade_ready": minimum_trade_ready,
        "provider_statuses": {
            "core": sorted(core_statuses),
            "dhan": sorted(dhan_statuses),
            "zerodha": sorted(zerodha_statuses),
            "final30": sorted(final30_statuses),
        },
        "blockers": list(dict.fromkeys(blockers)),
    }


def normalize_market_data_plane_readiness(
    plane: Any,
    owner: Any,
    final30: Any,
    *,
    target_date: str,
) -> dict[str, Any]:
    """Aggregate already-maintained domain evidence without collecting it.

    The canonical plane owns transport/event/queue/candle health; the existing
    Final30 preflight owns the bounded lock/trade-data view. This function only
    combines those read results for the Phase6 compatibility artifact.
    """
    plane = plane if isinstance(plane, dict) else {}
    owner = owner if isinstance(owner, dict) else {}
    final30 = final30 if isinstance(final30, dict) else {}
    blockers: list[str] = []

    if owner.get("active") is not True:
        blockers.append("MARKET_DATA_PLANE_NOT_ACTIVE")
    if owner.get("heartbeat_fresh") is not True:
        blockers.append("MARKET_DATA_PLANE_HEARTBEAT_STALE")
    process = owner.get("owner_process")
    if not isinstance(process, dict) or process.get("alive") is not True or process.get("command_matches_market_data_worker") is not True:
        blockers.append("MARKET_DATA_PLANE_OWNER_INVALID")
    if plane.get("trading_date") != target_date:
        blockers.append("MARKET_DATA_PLANE_DATE_MISMATCH")
    plane_blockers = plane.get("blockers") if isinstance(plane.get("blockers"), list) else []
    blockers.extend(str(value) for value in plane_blockers if value)
    if plane.get("ready") is not True:
        blockers.append(str(plane.get("readiness_state") or "MARKET_DATA_PLANE_NOT_READY"))

    symbols = final30.get("symbols") if isinstance(final30.get("symbols"), list) else []
    normalized_symbols = [str(symbol).strip().upper() for symbol in symbols if str(symbol or "").strip()]
    unique_symbols = set(normalized_symbols)
    try:
        declared_count = int(final30.get("final_30_count") or 0)
        trade_ready_count = int(final30.get("trade_ready_count") or final30.get("trade_data_ready_count") or 0)
        minimum_trade_ready = int(final30.get("min_trade_ready_final30") or final30.get("minimum_trade_ready_count") or 0)
        divergence_count = int(plane.get("provider_divergence_count") or 0)
    except (TypeError, ValueError):
        declared_count = trade_ready_count = minimum_trade_ready = 0
        divergence_count = 0
    final30_date = str(final30.get("trading_date") or final30.get("date") or "")[:10]
    final30_ready = bool(
        final30_date == target_date
        and str(final30.get("final_30_lock_status") or "").upper() == "LOCKED"
        and str(final30.get("final30_trade_data_status") or "").upper() == "FINAL30_TRADE_DATA_READY"
        and declared_count == 30
        and len(normalized_symbols) == 30
        and len(unique_symbols) == 30
        and minimum_trade_ready > 0
        and trade_ready_count >= minimum_trade_ready
    )
    if not final30_ready:
        blockers.append(str(final30.get("exact_blocker") or "FINAL30_NOT_READY"))
    if divergence_count > 0:
        blockers.append("PROVIDER_DIVERGENCE")

    dhan_health = str(plane.get("dhan_health_state") or "UNKNOWN").upper()
    zerodha_health = str(plane.get("zerodha_health_state") or "UNKNOWN").upper()
    try:
        fresh_ltp_count = int(plane.get("canonical_fresh_ltp_count") or 0)
    except (TypeError, ValueError):
        fresh_ltp_count = 0
    selected_provider = None
    if plane.get("ready") is True and fresh_ltp_count > 0:
        # The plane's symbol-level arbitration is authoritative. A coarse
        # provider health field cannot establish one global provider when
        # instruments may be leased to different providers.
        selected_provider = "CANONICAL_MARKET_DATA_PLANE"
    if selected_provider is None:
        blockers.append("NO_APPROVED_PROVIDER_EVENT_EVIDENCE")

    ready = bool(
        not blockers
        and plane.get("ready") is True
        and final30_ready
        and selected_provider is not None
    )
    return {
        "ready": ready,
        "core_ready": plane.get("ready") is True,
        "dhan_ready": dhan_health == "HEALTHY",
        "zerodha_ready": zerodha_health == "HEALTHY",
        "dhan_event_ready": _first_int({"count": plane.get("dhan_fresh_symbol_count")}, {"count"}) > 0 and dhan_health == "HEALTHY",
        "zerodha_current_day_candles": None,
        "mixed_provider_ready": False,
        "mixed_provider_rejection_reason": None,
        "selected_provider": selected_provider,
        "selected_ltp_provider": selected_provider,
        "selected_candle_provider": selected_provider,
        "current_session_event_data": fresh_ltp_count > 0,
        "no_provider_disagreement": divergence_count == 0,
        "final30_ready": final30_ready,
        "final30_unique_count": len(unique_symbols),
        "trade_ready_count": trade_ready_count,
        "minimum_trade_ready": minimum_trade_ready,
        "provider_statuses": {
            "plane": [str(plane.get("readiness_state") or "UNKNOWN")],
            "dhan": [dhan_health],
            "zerodha": [zerodha_health],
            "final30": [str(final30.get("final30_trade_data_status") or "UNKNOWN")],
        },
        "blockers": list(dict.fromkeys(blockers)),
    }


def validate_reconciliation_evidence(
    payload: Any,
    *,
    target_date: str,
    expected_digest: str,
    current_execution_identity: dict[str, Any] | None = None,
    now: datetime | None = None,
    maximum_age: timedelta = RECONCILIATION_EVIDENCE_MAX_AGE,
) -> dict[str, Any]:
    """Validate a reconciliation report produced by the existing reconcile command."""
    blockers: list[str] = []
    if not isinstance(payload, dict):
        return {"ok": False, "blockers": ["RECONCILIATION_EVIDENCE_MISSING"]}
    evidence = payload.get("phase6_evidence")
    evidence = evidence if isinstance(evidence, dict) else {}
    if evidence.get("target_session_date") != target_date:
        blockers.append("RECONCILIATION_DATE_MISMATCH")
    if evidence.get("runtime_source_digest") != expected_digest:
        blockers.append("RECONCILIATION_SOURCE_DIGEST_MISMATCH")
    created = parse_timestamp(evidence.get("created_at_utc"))
    observed = now or utc_now()
    if observed.tzinfo is None:
        observed = observed.replace(tzinfo=timezone.utc)
    if created is None:
        blockers.append("RECONCILIATION_TIMESTAMP_INVALID")
    else:
        age = observed.astimezone(timezone.utc) - created
        if age < timedelta(seconds=-30):
            blockers.append("RECONCILIATION_TIMESTAMP_FUTURE")
        elif age > maximum_age:
            blockers.append("RECONCILIATION_EVIDENCE_STALE")
    if payload.get("primary_verdict") != "READY_CANONICAL_ACTIVE":
        blockers.append("RECONCILIATION_NOT_READY_CANONICAL_ACTIVE")
    recorded_execution_identity = payload.get("execution_dependency_identity")
    if not isinstance(current_execution_identity, dict):
        blockers.append("CURRENT_EXECUTION_DEPENDENCY_IDENTITY_UNAVAILABLE")
    elif recorded_execution_identity != current_execution_identity:
        blockers.append("RECONCILIATION_EXECUTION_DEPENDENCY_CHANGED")
    issues = payload.get("issue_codes") if "issue_codes" in payload else payload.get("issues")
    if issues not in ([], ()):
        blockers.append("RECONCILIATION_ISSUES_PRESENT")
    return {"ok": not blockers, "blockers": sorted(set(blockers)), "created_at_utc": evidence.get("created_at_utc")}


def validate_live_readiness_evidence(
    payload: Any,
    *,
    target_date: str,
    expected_digest: str,
    now: datetime | None = None,
    maximum_age: timedelta = LIVE_READINESS_MAX_AGE,
) -> dict[str, Any]:
    blockers: list[str] = []
    if not isinstance(payload, dict):
        return {"ok": False, "blockers": ["LIVE_READINESS_MISSING"]}
    if payload.get("status") != "READY":
        blockers.append("LIVE_READINESS_STATUS_NOT_READY")
    if payload.get("target_session_date") != target_date:
        blockers.append("LIVE_READINESS_DATE_MISMATCH")
    if payload.get("runtime_source_digest") != expected_digest:
        blockers.append("LIVE_READINESS_SOURCE_DIGEST_MISMATCH")
    if payload.get("permit_consumed") is not False:
        blockers.append("LIVE_READINESS_PERMIT_ALREADY_CONSUMED")
    if payload.get("runtime_started") is not False:
        blockers.append("LIVE_READINESS_RUNTIME_ALREADY_STARTED")
    provider = payload.get("provider_readiness")
    if not isinstance(provider, dict) or provider.get("ready") is not True:
        blockers.append("LIVE_READINESS_PROVIDER_NOT_READY")
    market_data_plane = payload.get("market_data_plane_readiness")
    if not isinstance(market_data_plane, dict) or market_data_plane.get("ready") is not True:
        blockers.append("LIVE_READINESS_MARKET_DATA_PLANE_NOT_READY")
    if payload.get("reconciliation_ready") is not True:
        blockers.append("LIVE_READINESS_RECONCILIATION_NOT_READY")
    if payload.get("strategy_data_eligible") is not True:
        blockers.append("LIVE_READINESS_STRATEGY_DATA_NOT_ELIGIBLE")
    created = parse_timestamp(payload.get("created_at_utc"))
    observed = now or utc_now()
    if observed.tzinfo is None:
        observed = observed.replace(tzinfo=timezone.utc)
    observed = observed.astimezone(created.tzinfo if created is not None else IST)
    if created is None:
        blockers.append("LIVE_READINESS_TIMESTAMP_INVALID")
    else:
        age = observed - created
        if age < timedelta(seconds=-30):
            blockers.append("LIVE_READINESS_TIMESTAMP_FUTURE")
        elif age > maximum_age:
            blockers.append("LIVE_READINESS_STALE")
        if created.astimezone(IST).date().isoformat() != target_date:
            blockers.append("LIVE_READINESS_TIMESTAMP_DATE_MISMATCH")
    return {"ok": not blockers, "blockers": sorted(set(blockers))}
