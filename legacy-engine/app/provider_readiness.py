from __future__ import annotations

from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from app.config import load_config
from app.dhan_market_data import provider_readiness_state


PROVIDER_STATES = {
    "PROVIDER_NOT_READY",
    "PROVIDER_WARMING_UP",
    "PROVIDER_PARTIAL_READY",
    "CORE_DATA_READY",
    "PROVIDER_READY",
    "PROVIDER_CACHE_ONLY",
    "PROVIDER_STALE_CACHE_ONLY",
    "PROVIDER_PARTIAL_FRESH",
    "PROVIDER_FRESH_ENOUGH",
    "PROVIDER_RATE_LIMITED",
    "PROVIDER_AUTH_FAILED",
    "PROVIDER_FAILED",
    "PROVIDER_CANDLES_STALE",
    "PROVIDER_DATA_STALE",
}


def normalize_provider_state(raw: Any) -> str:
    state = str(raw or "").upper()
    if state in PROVIDER_STATES:
        return state
    if state in {"CACHE_FALLBACK", "CACHE_ONLY"}:
        return "PROVIDER_CACHE_ONLY"
    if state in {"STALE_CACHE"}:
        return "PROVIDER_STALE_CACHE_ONLY"
    if state in {"RATE_LIMITED", "DHAN_RATE_LIMITED", "PROVIDER_COOLDOWN_ACTIVE"}:
        return "PROVIDER_RATE_LIMITED"
    if state in {"COOLDOWN", "COOLDOWN_ACTIVE"}:
        return "PROVIDER_RATE_LIMITED"
    if state in {"POST_MARKET", "OUTSIDE_SESSION", "MARKET_CLOSED"}:
        return "PROVIDER_NOT_READY"
    if state in {"PRE_MARKET", "PREOPEN"}:
        return "PROVIDER_WARMING_UP"
    if state in {"DHAN_TOKEN_UNAUTHORIZED", "UNAUTHORIZED", "AUTH_FAILED", "IP_BLOCKED"}:
        return "PROVIDER_AUTH_FAILED"
    if state in {"PROVIDER_FRESH_ENOUGH", "OK", "READY"}:
        return "PROVIDER_READY"
    return "PROVIDER_NOT_READY"


def provider_usable_for_validation(state: Any) -> bool:
    return normalize_provider_state(state) in {"PROVIDER_PARTIAL_READY", "CORE_DATA_READY", "PROVIDER_READY", "PROVIDER_FRESH_ENOUGH"}


def provider_trading_ready(state: Any) -> bool:
    return normalize_provider_state(state) in {"CORE_DATA_READY", "PROVIDER_READY", "PROVIDER_FRESH_ENOUGH"}



TRADING_READY_STATES = {"CORE_DATA_READY", "PROVIDER_READY", "PROVIDER_FRESH_ENOUGH"}
VALIDATION_ONLY_STATES = {"PROVIDER_PARTIAL_READY", "PROVIDER_PARTIAL_FRESH"}
PARTIAL_RECONCILABLE_REASONS = {
    "PROVIDER_TRADING_READY_FALSE",
    "DATA_NOT_READY_FOR_PAPER_CYCLE",
    "DATA_NOT_USABLE_FOR_STRATEGY",
    "PROVIDER_PARTIAL_READY",
    "PROVIDER_PARTIAL_FRESH",
    "PROVIDER_VALIDATION_ONLY_NOT_TRADING_READY",
    "CORE_LTP_ONLY",
}
HARD_PROVIDER_FAILURE_TOKENS = {
    "AUTH",
    "UNAUTHORIZED",
    "IP_BLOCK",
    "RATE_LIMIT",
    "COOLDOWN",
    "TRANSPORT",
    "CONNECTION",
    "NETWORK",
    "PIPELINE_FAILURE",
    "PROVIDER_FAILED",
    "PROVIDER_UNUSABLE",
    "PARSER_ERROR",
}
IST = ZoneInfo("Asia/Kolkata")
BENIGN_PROVIDER_ERROR_SUMMARIES = {
    "",
    "-",
    "NONE",
    "NULL",
    "OK",
    "CORE_DATA_READY",
    "FULL_UNIVERSE_PARTIAL",
    "PROVIDER_READY",
    "PROVIDER_FRESH_ENOUGH",
}


def _as_bool(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    if value is None:
        return None
    raw = str(value).strip().lower()
    if raw in {"true", "1", "yes", "y"}:
        return True
    if raw in {"false", "0", "no", "n"}:
        return False
    return None


def _hard_provider_error_summary(value: Any) -> bool:
    text = str(value or "").upper().strip()
    if text in BENIGN_PROVIDER_ERROR_SUMMARIES:
        return False
    return bool(text)


def _core_provider_ready_without_final30(
    *,
    raw_readiness: Any,
    raw_provider_status: str,
    fresh_ltp_count: int,
    missing_ltp_count: int,
    stale_ltp_count: int,
    fresh_candle_count: int,
    stale_candle_count: int,
    required_candle_count: int,
    cache_current: bool,
    cooldown_active: bool,
    error_summary: str,
) -> bool:
    """Keep provider health scoped to provider evidence, not Final30 availability.

    A missing/blocked Final30 set must block entries through the Final30 gate. It
    must not downgrade an otherwise current provider to a global provider outage.
    """
    return bool(
        normalize_provider_state(raw_readiness) in TRADING_READY_STATES
        and raw_provider_status in {"OK", "CORE_DATA_READY", "FULL_UNIVERSE_PARTIAL"}
        and fresh_ltp_count > 0
        and missing_ltp_count == 0
        and stale_ltp_count == 0
        and fresh_candle_count >= required_candle_count
        and stale_candle_count == 0
        and cache_current
        and not cooldown_active
        and not _hard_provider_error_summary(error_summary)
    )


def _partial_provider_hard_failure(report: dict[str, Any]) -> bool:
    if report.get("cooldown_active"):
        return True
    for key in ("transport_ok", "provider_usable", "market_data_pipeline_ok"):
        if _as_bool(report.get(key)) is False:
            return True
    text = " ".join(
        str(report.get(key) or "")
        for key in (
            "provider_failure_reason",
            "provider_error_summary",
            "provider_block_reason",
            "transport_failure",
            "market_data_pipeline_failure",
        )
    ).upper()
    return any(token in text for token in HARD_PROVIDER_FAILURE_TOKENS)


def provider_partial_entry_authority(
    report: dict[str, Any] | None,
    *,
    final30_authority: dict[str, Any] | None,
    safety: dict[str, Any] | None,
    runtime_blockers: list[str] | None = None,
) -> dict[str, Any]:
    """Reconcile partial provider health with locked-Final30 entry authority.

    This does not claim full provider health. It only proves that partial
    degradation is non-blocking for the already locked, individually screened
    symbols. All downstream execution, risk, position, and state gates remain
    authoritative.
    """
    provider = report if isinstance(report, dict) else {}
    final30 = final30_authority if isinstance(final30_authority, dict) else {}
    flags = safety if isinstance(safety, dict) else {}
    state = normalize_provider_state(
        provider.get("provider_readiness_state")
        or provider.get("provider_status")
        or provider.get("status")
    )
    trading_mode = str(flags.get("trading_mode") or "").upper()
    live_not_allowed = _as_bool(flags.get("live_not_allowed"))
    if live_not_allowed is None:
        live_not_allowed = _as_bool(flags.get("LIVE_NOT_ALLOWED"))
    live_order_enabled = bool(flags.get("live_order_enabled") or flags.get("dhan_live_order_enabled"))
    allow_live_trading = bool(flags.get("allow_live_trading"))

    lock_status = str(
        final30.get("final_30_lock_status")
        or final30.get("final30_lock_status")
        or final30.get("lock_status")
        or ""
    ).upper()
    trading_date = str(final30.get("trading_date") or final30.get("date") or "")
    today = datetime.now(IST).date().isoformat()
    freshness = str(final30.get("freshness_class") or "CURRENT").upper()
    trade_status = str(
        final30.get("final30_trade_data_status")
        or final30.get("trade_data_status")
        or final30.get("snapshot_status")
        or ""
    ).upper()
    minimum_configured = False
    try:
        ready_count = int(final30.get("trade_data_ready_count") or 0)
        minimum_raw = final30.get("min_trade_ready_final30")
        minimum = int(minimum_raw) if minimum_raw not in {None, ""} else 0
        minimum_configured = minimum > 0
    except Exception:
        ready_count = 0
        minimum = 0
    exact_blocker = final30.get("exact_blocker") or final30.get("blocker")
    final30_router = (
        final30.get("market_data_router")
        if isinstance(final30.get("market_data_router"), dict)
        else {}
    )
    provider_router = (
        provider.get("market_data_router")
        if isinstance(provider.get("market_data_router"), dict)
        else {}
    )
    external_blockers = [
        str(item)
        for router in (final30_router, provider_router)
        for item in (router.get("external_blockers") or [])
        if item
    ]
    hard_external = any(
        any(token in item.upper() for token in HARD_PROVIDER_FAILURE_TOKENS)
        for item in external_blockers
    )
    runtime = [str(item) for item in (runtime_blockers or []) if item]

    allowed = bool(
        state in VALIDATION_ONLY_STATES
        and provider_usable_for_validation(state)
        and not _partial_provider_hard_failure(provider)
        and not hard_external
        and trading_mode == "PAPER"
        and live_not_allowed is True
        and not live_order_enabled
        and not allow_live_trading
        and lock_status == "LOCKED"
        and trading_date == today
        and freshness == "CURRENT"
        and trade_status == "FINAL30_TRADE_DATA_READY"
        and minimum_configured
        and ready_count >= minimum
        and not exact_blocker
        and not runtime
    )
    bad_rows = final30.get("bad_symbols") if isinstance(final30.get("bad_symbols"), list) else []
    excluded_symbols = [
        str(row.get("symbol") or "").upper()
        for row in bad_rows
        if isinstance(row, dict) and str(row.get("symbol") or "").strip()
    ]
    return {
        "non_blocking": allowed,
        "provider_health": "DEGRADED" if state in VALIDATION_ONLY_STATES else state,
        "warning": "PROVIDER_PARTIAL_READY_FINAL30_THRESHOLD_SATISFIED" if allowed else None,
        "ready_count": ready_count,
        "minimum_ready_count": minimum,
        "excluded_symbols": list(dict.fromkeys(excluded_symbols)),
        "per_symbol_exclusion_preserved": True,
        "full_provider_health_claimed": False,
    }


def provider_entry_block_reasons(
    report: dict[str, Any] | None,
    *,
    final30_authority: dict[str, Any] | None = None,
    safety: dict[str, Any] | None = None,
    runtime_blockers: list[str] | None = None,
) -> list[str]:
    """Return deterministic reasons why NEW paper entries must be blocked.

    This is intentionally stricter than provider_usable_for_validation().
    Partial provider data may be enough for diagnostics/Final30 validation,
    but not enough to open a new paper position.

    Open-position monitoring must continue even when this returns reasons.
    """
    report = report or {}
    raw_state = (
        report.get("provider_readiness_state")
        or report.get("provider_status")
        or report.get("status")
        or report.get("reason")
    )
    state = normalize_provider_state(raw_state)
    reasons: list[str] = []

    explicit_trading_ready = _as_bool(report.get("provider_trading_ready"))
    if explicit_trading_ready is None:
        explicit_trading_ready = _as_bool(report.get("trading_ready"))
    if explicit_trading_ready is False:
        reasons.append("PROVIDER_TRADING_READY_FALSE")

    data_ready = _as_bool(report.get("data_ready_for_paper_cycle"))
    if data_ready is False:
        reasons.append("DATA_NOT_READY_FOR_PAPER_CYCLE")

    usable = _as_bool(report.get("usable_for_strategy"))
    if usable is False:
        reasons.append("DATA_NOT_USABLE_FOR_STRATEGY")

    if report.get("cooldown_active"):
        reasons.append("PROVIDER_COOLDOWN_ACTIVE")

    provider_failure_reason = str(report.get("provider_failure_reason") or "").upper().strip()
    if provider_failure_reason and provider_failure_reason not in {"NONE", "NULL", "-"}:
        reasons.append(provider_failure_reason)

    error_summary = str(
        report.get("provider_error_summary")
        or report.get("provider_failure_reason")
        or report.get("provider_block_reason")
        or ""
    ).upper()

    if "CACHE_STALE_PREVIOUS" in error_summary:
        reasons.append("CACHE_STALE_PREVIOUS_CORE_DATA_READY")
    if "WRONG_DATE" in error_summary:
        reasons.append("WRONG_DATE_PROVIDER_DATA")

    if not provider_trading_ready(state):
        reasons.append(state)

    if state in VALIDATION_ONLY_STATES:
        reasons.append("PROVIDER_VALIDATION_ONLY_NOT_TRADING_READY")

    deduped: list[str] = []
    for reason in reasons:
        reason = str(reason or "").upper()
        if reason and reason not in deduped:
            deduped.append(reason)
    reconciliation = provider_partial_entry_authority(
        report,
        final30_authority=final30_authority,
        safety=safety,
        runtime_blockers=runtime_blockers,
    )
    if reconciliation["non_blocking"]:
        deduped = [reason for reason in deduped if reason not in PARTIAL_RECONCILABLE_REASONS]
    return deduped


def provider_snapshot(cfg: Any | None = None, symbols: list[str] | None = None) -> dict[str, Any]:
    cfg = cfg or load_config()
    try:
        from app.canonical_market_data_plane import canonical_readiness_from_store, load_active_plane_status

        if bool(getattr(cfg, "market_data_plane_enabled", True)) and load_active_plane_status().get("active"):
            canonical = canonical_readiness_from_store(symbols or getattr(cfg, "symbols", []), cfg=cfg)
            state = "PROVIDER_READY" if canonical.get("ready") else "PROVIDER_NOT_READY"
            return {
                "provider_status": canonical.get("readiness_state"),
                "provider_readiness_state": state,
                "provider_error_summary": ",".join(canonical.get("blockers") or []),
                "fresh_ltp_count": canonical.get("canonical_fresh_ltp_count", 0),
                "missing_ltp_count": max(0, int(canonical.get("candidate_symbol_count") or 0) - int(canonical.get("canonical_fresh_ltp_count") or 0)),
                "stale_ltp_count": canonical.get("stale_symbol_count", 0),
                "fresh_candle_count": canonical.get("canonical_fresh_candle_count", 0),
                "missing_candle_count": canonical.get("gap_count", 0),
                "stale_candle_count": 0 if canonical.get("readiness_state") == "BLOCKED_CANDLE_WARMUP" else canonical.get("gap_count", 0),
                "provider_trading_ready": canonical.get("ready"),
                "trading_ready": canonical.get("ready"),
                "data_ready_for_paper_cycle": canonical.get("ready"),
                "usable_for_strategy": canonical.get("ready"),
                "market_data_plane": canonical,
                "cache_fallback_tradable": False,
            }
    except Exception:
        pass
    try:
        raw = provider_readiness_state(cfg, symbols)
    except Exception as exc:
        raw = {"provider_readiness_state": "PROVIDER_FAILED", "provider_error_summary": str(exc)[:180]}
    raw_readiness = raw.get("provider_readiness_state")
    raw_status_value = raw.get("provider_status")
    state = normalize_provider_state(raw_readiness if raw_readiness is not None else raw_status_value)
    if not isinstance(raw, dict) or not raw:
        state = "PROVIDER_NOT_READY"
    elif raw_readiness is None or (raw_status_value is None and state in TRADING_READY_STATES):
        state = "PROVIDER_NOT_READY"
    final30_count = int(raw.get("final30_count") or raw.get("final_30_count") or raw.get("target_symbol_count") or (len(symbols) if symbols else 0) or 0)
    fresh_ltp_count = int(raw.get("fresh_ltp_count") or 0)
    missing_ltp_count = int(raw.get("missing_ltp_count") or 0)
    stale_ltp_count = int(raw.get("stale_ltp_count") or 0)
    fresh_candle_count = int(raw.get("fresh_candle_count") or 0)
    missing_candle_count = int(raw.get("candle_missing_count") or raw.get("missing_candle_count") or 0)
    stale_candle_count = int(raw.get("stale_candle_count") or 0)
    market_status = str(raw.get("market_status") or raw.get("provider_status_context") or raw.get("market_phase") or "").upper()
    market_open = bool(raw.get("market_open")) or market_status in {"MARKET_OPEN", "MARKET_OPEN_TRADING"}
    token_probe_recovered = bool(raw.get("token_changed_since_last_failure")) and bool(raw.get("fresh_probe_success"))
    raw_provider_status = str(raw.get("provider_status") or "").upper()
    try:
        cache_age = float(raw.get("cache_age_seconds"))
    except Exception:
        cache_age = None
    cache_ttl = int(getattr(cfg, "dhan_ltp_cache_ttl_seconds", None) or getattr(cfg, "provider_cache_ttl_seconds", None) or 180)
    cache_current = raw.get("cache_stale") is False or (cache_age is not None and cache_age <= cache_ttl)
    error_summary = str(
        raw.get("provider_error_summary")
        or raw.get("provider_failure_reason")
        or raw.get("provider_block_reason")
        or ""
    ).upper()
    required_candle_count = max(
        1,
        min(
            final30_count or len(symbols or []) or fresh_candle_count or fresh_ltp_count or 1,
            int(getattr(cfg, "min_core_candle_ready_symbols", 3) or 3),
        ),
    )
    fresh_candle_threshold_ready = bool(fresh_candle_count >= required_candle_count and stale_candle_count == 0)
    candle_coverage_current = bool(
        final30_count > 0
        and fresh_candle_count >= final30_count
        and missing_candle_count == 0
        and stale_candle_count == 0
    )
    current_core_data_proven = bool(
        normalize_provider_state(raw_readiness) in TRADING_READY_STATES
        and raw_provider_status in {"CACHE_FALLBACK", "CACHE_ONLY", "STALE_CACHE"}
        and final30_count > 0
        and fresh_ltp_count >= final30_count
        and missing_ltp_count == 0
        and stale_ltp_count == 0
        and candle_coverage_current
        and not raw.get("cooldown_active")
        and cache_current
        and "CACHE_STALE_PREVIOUS" not in error_summary
        and "WRONG_DATE" not in error_summary
    )
    raw_cache_fallback = (
        raw_provider_status in {"CACHE_FALLBACK", "CACHE_ONLY", "STALE_CACHE"}
        and not current_core_data_proven
    )
    state_fallback = state in {"PROVIDER_CACHE_ONLY", "PROVIDER_STALE_CACHE_ONLY"}
    cache_fallback = raw_cache_fallback or state_fallback
    if current_core_data_proven:
        state = "CORE_DATA_READY"
        state_fallback = False
        cache_fallback = False
        raw_status_value = "OK"
    cache_tradable_val = not cache_fallback
    if raw.get("cooldown_active") and not token_probe_recovered:
        state = "PROVIDER_RATE_LIMITED"
    core_ready_without_final30 = _core_provider_ready_without_final30(
        raw_readiness=raw_readiness,
        raw_provider_status=raw_provider_status,
        fresh_ltp_count=fresh_ltp_count,
        missing_ltp_count=missing_ltp_count,
        stale_ltp_count=stale_ltp_count,
        fresh_candle_count=fresh_candle_count,
        stale_candle_count=stale_candle_count,
        required_candle_count=required_candle_count,
        cache_current=cache_current,
        cooldown_active=bool(raw.get("cooldown_active")),
        error_summary=error_summary,
    )
    if state in TRADING_READY_STATES:
        if stale_ltp_count > 0:
            state = "PROVIDER_DATA_STALE"
        elif stale_candle_count > 0:
            state = "PROVIDER_CANDLES_STALE"
        elif not fresh_candle_threshold_ready:
            state = "PROVIDER_PARTIAL_READY" if fresh_ltp_count > 0 or fresh_candle_count > 0 else "PROVIDER_NOT_READY"
        elif final30_count <= 0 and not core_ready_without_final30:
            state = "PROVIDER_NOT_READY"
        elif market_open and (fresh_ltp_count < final30_count or missing_ltp_count > 0):
            state = "PROVIDER_NOT_READY"
        elif cache_fallback:
            state = "PROVIDER_CACHE_ONLY"
    if final30_count > 0 and 0 < fresh_ltp_count < final30_count:
        state = "PROVIDER_PARTIAL_READY"
    elif final30_count > 0 and fresh_ltp_count == 0 and market_open:
        state = "PROVIDER_FAILED"
    router_overlay: dict[str, Any] = {}
    if symbols:
        try:
            from app.market_data_router import create_default_market_data_router, market_data_router_report_to_dict

            router_report = create_default_market_data_router(cfg).build_report(symbols)
            router_overlay = market_data_router_report_to_dict(router_report)
            fresh_ltp_count = int(router_report.fresh_ltp_count)
            missing_ltp_count = int(router_report.missing_ltp_count)
            stale_ltp_count = int(router_report.stale_ltp_count)
            fresh_candle_count = int(router_report.fresh_candle_count)
            missing_candle_count = int(router_report.missing_candle_count)
            stale_candle_count = int(router_report.stale_candle_count)
            if final30_count <= 0:
                final30_count = len(router_report.symbols_requested)
            router_threshold = max(
                1,
                min(
                    final30_count or len(router_report.symbols_requested),
                    int((final30_count or len(router_report.symbols_requested)) * 0.8),
                ),
            )
            if (
                router_report.ready_for_entry_count >= router_threshold
                and router_report.stale_ltp_count == 0
                and router_report.stale_candle_count == 0
            ):
                state = "CORE_DATA_READY"
                raw_status_value = "OK"
                cache_fallback = False
            elif router_report.stale_ltp_count > 0:
                state = "PROVIDER_DATA_STALE"
            elif router_report.stale_candle_count > 0:
                state = "PROVIDER_CANDLES_STALE"
            elif router_report.fresh_ltp_count > 0 or router_report.fresh_candle_count > 0:
                state = "PROVIDER_PARTIAL_READY"
        except Exception as exc:
            router_overlay = {"data_router_status": "ROUTER_UNAVAILABLE", "error": type(exc).__name__}
    received_count = fresh_ltp_count
    missing_count = max(missing_ltp_count, max(0, final30_count - received_count))
    provider_data_tradable = bool(cache_tradable_val and state not in {"PROVIDER_CANDLES_STALE", "PROVIDER_DATA_STALE"})
    return {
        **raw,
        "provider_status": raw_status_value,
        "provider_readiness_state": state,
        "tradable": provider_trading_ready(state) and not cache_fallback,
        "cache_is_tradable": False,
        "cache_fallback": cache_fallback,
        "cache_tradable": cache_tradable_val,
        "provider_data_tradable": provider_data_tradable,
        "provider_state_reason": state,
        "blocker": None if provider_usable_for_validation(state) else state,
        "next_retry_time": raw.get("next_retry_time") or raw.get("cooldown_until"),
        "fresh_ltp_count": fresh_ltp_count,
        "missing_ltp_count": missing_ltp_count,
        "stale_ltp_count": stale_ltp_count,
        "fresh_candle_count": fresh_candle_count,
        "missing_candle_count": missing_candle_count,
        "stale_candle_count": stale_candle_count,
        "provider_stale_reason": raw.get("provider_stale_reason") or ("PROVIDER_CANDLES_STALE" if stale_candle_count else "PROVIDER_DATA_STALE" if stale_ltp_count else None),
        "market_data_router": router_overlay,
        "selected_ltp_sources": router_overlay.get("selected_ltp_sources") if isinstance(router_overlay, dict) else {},
        "selected_candle_sources": router_overlay.get("selected_candle_sources") if isinstance(router_overlay, dict) else {},
        "provider_disagreement_count": router_overlay.get("provider_disagreement_count") if isinstance(router_overlay, dict) else None,
        "final30_candle_coverage_state": (
            "FINAL30_CANDLES_STALE"
            if stale_candle_count > 0
            else "FINAL30_DATA_PARTIAL"
            if market_open and final30_count > 0 and (fresh_candle_count < final30_count or missing_candle_count > 0)
            else "FINAL30_CANDLES_OK"
        ),
        "final30_count": final30_count,
        "requested_count": final30_count,
        "received_count": received_count,
        "missing_count": missing_count,
        "market_phase": market_status,
    }
