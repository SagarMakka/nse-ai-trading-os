from __future__ import annotations

from typing import Any

from app.final30_hydration import final30_trade_data_preflight

READY_CONTEXT = "FINAL30_CURRENT_PROVIDER_READY"
ZERO_FRESH_CONTRADICTION = "CONTRADICTION_PROVIDER_READY_WITH_ZERO_FRESH_DATA"
STALE_LTP_REASON = "STALE_LTP"
NORMAL_NO_TRADE_REASONS = {
    "LOW_CANDLE_VOLUME",
    "CHANGE_PCT_BELOW_THRESHOLD",
    "STALE_SIGNAL_TIMESTAMP",
    "TRADE_NOTIONAL_EXCEEDS_CAP",
}


def _as_int(value: Any, default: int = 0) -> int:
    try:
        if value in {None, ""}:
            return default
        return int(value)
    except Exception:
        return default


def final30_provider_ready(provider_ready: dict[str, Any], status: dict[str, Any]) -> bool:
    final30_count = _as_int(status.get("final_30_count"), 30)
    required = max(1, min(30, final30_count or 30))
    symbols = status.get("final_30_symbols") or status.get("symbols") or []
    if isinstance(symbols, list) and symbols:
        trade_data = final30_trade_data_preflight(symbols)
        status["final30_trade_data_status"] = trade_data.get("final30_trade_data_status")
        status["trade_data_ready_count"] = trade_data.get("trade_data_ready_count")
        status["min_trade_ready_final30"] = trade_data.get("min_trade_ready_final30")
        status["missing_candle_count"] = trade_data.get("missing_candle_count")
        status["stale_candle_count"] = trade_data.get("stale_candle_count")
        status["hydration_pending_count"] = trade_data.get("hydration_pending_count")
        status["replacement_required_count"] = trade_data.get("replacement_required_count")
        status["next_data_action"] = trade_data.get("next_data_action")
        status["final30_trade_data_blocker"] = trade_data.get("exact_blocker")
        if trade_data.get("exact_blocker"):
            return False
    return bool(
        str(provider_ready.get("provider_status") or "").upper() == "OK"
        and str(provider_ready.get("provider_readiness_state") or "").upper() == "CORE_DATA_READY"
        and _as_int(provider_ready.get("fresh_ltp_count")) >= required
        and _as_int(provider_ready.get("fresh_candle_count")) >= required
        and _as_int(provider_ready.get("missing_ltp_count")) == 0
        and str(status.get("final_30_lock_status") or "").upper() == "LOCKED"
        and str(status.get("final_30_health") or "").upper() in {"OK", "HEALTHY"}
    )


def overlay_final30_provider_ready(status: dict[str, Any], provider_ready: dict[str, Any]) -> bool:
    if not final30_provider_ready(provider_ready, status):
        return False

    broad_stale = _as_int(status.get("broad_universe_stale_ltp_count"), -1)
    if broad_stale < 0:
        broad_stale = _as_int(status.get("stale_ltp_count"))

    fresh_ltp = _as_int(provider_ready.get("fresh_ltp_count"))
    fresh_candle = _as_int(provider_ready.get("fresh_candle_count"))
    missing_ltp = _as_int(provider_ready.get("missing_ltp_count"))
    current_stale = _as_int(provider_ready.get("stale_ltp_count"))

    status["provider_status"] = provider_ready.get("provider_status") or "OK"
    status["provider_readiness_state"] = provider_ready.get("provider_readiness_state") or "CORE_DATA_READY"
    status["current_live_fresh_ltp_count"] = fresh_ltp
    status["fresh_ltp_count"] = fresh_ltp
    status["fresh_candle_count"] = fresh_candle
    status["missing_ltp_count"] = missing_ltp
    status["stale_ltp_count"] = current_stale
    if (
        _as_int(status.get("current_live_fresh_ltp_count"))
        >= max(1, _as_int(status.get("final_30_count"), 30))
        and _as_int(status.get("missing_ltp_count")) == 0
    ):
        status["stale_ltp_count"] = 0
    status["broad_universe_stale_ltp_count"] = max(0, broad_stale)
    status["provider_blocking_readiness"] = False
    status["provider_status_context"] = READY_CONTEXT

    warnings = {str(w) for w in status.get("non_blocking_warnings") or [] if w}
    if broad_stale > 0:
        warnings.add(f"BROAD_UNIVERSE_NOT_SCANNED_BY_DESIGN:{broad_stale}")
    status["non_blocking_warnings"] = sorted(warnings)

    status["top_rejection_reasons"] = normalize_rejection_reasons(
        status.get("top_rejection_reasons"),
        broad_stale_count=broad_stale,
        final30_ready=True,
    )
    return True


def normalize_rejection_reasons(
    reasons: Any,
    *,
    broad_stale_count: int = 0,
    final30_ready: bool,
) -> Any:
    if not final30_ready or not isinstance(reasons, dict):
        return reasons
    normalized: dict[str, Any] = {}
    for key, value in reasons.items():
        reason = str(key)
        if reason == STALE_LTP_REASON:
            if broad_stale_count > 0:
                normalized["BROAD_UNIVERSE_STALE_LTP_NON_BLOCKING"] = value
            continue
        normalized[reason] = value
    return normalized


def sanitize_warnings(warnings: Any, *, final30_ready: bool) -> list[str]:
    out = [str(w) for w in (warnings or []) if w]
    if not final30_ready:
        return out
    return [
        warning
        for warning in out
        if not warning.startswith("data timestamp stale")
        and not warning.startswith("provider_status=")
    ]


def sanitize_runtime_contradictions(contradictions: Any, *, final30_ready: bool) -> list[str]:
    out = [str(item) for item in (contradictions or []) if item]
    if not final30_ready:
        return out
    return [item for item in out if not item.startswith(ZERO_FRESH_CONTRADICTION)]


def sanitize_paper_entry_gate(gate: dict[str, Any], *, final30_ready: bool) -> dict[str, Any]:
    if not isinstance(gate, dict):
        return gate
    gate["runtime_contradictions"] = sanitize_runtime_contradictions(
        gate.get("runtime_contradictions"),
        final30_ready=final30_ready,
    )
    if final30_ready and not gate["runtime_contradictions"]:
        blockers = [str(item) for item in gate.get("blockers") or [] if item]
        gate["blockers"] = [
            item for item in blockers if not item.startswith(ZERO_FRESH_CONTRADICTION)
        ]
    return gate


def _broad_stale_count(status: dict[str, Any]) -> int:
    broad_stale = _as_int(status.get("broad_universe_stale_ltp_count"), -1)
    if broad_stale >= 0:
        return broad_stale
    stale = _as_int(status.get("stale_ltp_count"), -1)
    if stale >= 0:
        return stale
    reasons = status.get("top_rejection_reasons") or status.get("scanner_top_rejection_reasons")
    if isinstance(reasons, dict):
        return _as_int(reasons.get(STALE_LTP_REASON), 0)
    return 0


def _session_running(snapshot: dict[str, Any]) -> bool:
    runtime = snapshot.get("runtime") if isinstance(snapshot.get("runtime"), dict) else {}
    session_state = str(runtime.get("tmux_session") or "").lower()
    if session_state == "active":
        return True
    session = snapshot.get("session") if isinstance(snapshot.get("session"), dict) else {}
    return bool(
        session.get("canonical_paper_session_active")
        or session.get("paper_session_running")
        or snapshot.get("canonical_paper_session_active")
    )


def _trusted_provider_ready(provider_ready: dict[str, Any] | None = None) -> dict[str, Any] | None:
    if isinstance(provider_ready, dict) and provider_ready:
        return provider_ready
    try:
        from app.config import load_config
        from app.dhan_market_data import provider_readiness_state

        return provider_readiness_state(load_config())
    except Exception:
        return None


def _can_finalize_watch_snapshot(snapshot: dict[str, Any], provider_ready: dict[str, Any] | None) -> bool:
    scanner = snapshot.get("scanner") if isinstance(snapshot.get("scanner"), dict) else {}
    runtime = snapshot.get("runtime") if isinstance(snapshot.get("runtime"), dict) else {}
    if runtime.get("session_closed_clean") is True:
        return False
    provider = provider_ready or {
        "provider_status": scanner.get("provider_status"),
        "provider_readiness_state": scanner.get("provider_readiness_state"),
        "fresh_ltp_count": scanner.get("fresh_ltp_count") or scanner.get("current_live_fresh_ltp_count"),
        "fresh_candle_count": scanner.get("fresh_candle_count"),
        "missing_ltp_count": scanner.get("missing_ltp_count"),
        "stale_ltp_count": 0,
    }
    paper_allowed = snapshot.get("paper_entry_allowed")
    paper_safe = snapshot.get("paper_entry_allowed_safe")
    gate = snapshot.get("paper_entry_gate_report") if isinstance(snapshot.get("paper_entry_gate_report"), dict) else {}
    entry_allowed = paper_allowed is True or paper_safe is True or gate.get("safe") is True or gate.get("paper_entry_allowed") is True
    return bool(
        entry_allowed
        and str(provider.get("provider_status") or "").upper() == "OK"
        and str(provider.get("provider_readiness_state") or "").upper() == "CORE_DATA_READY"
        and _as_int(provider.get("missing_ltp_count")) == 0
    )


def finalize_final30_ready_snapshot(
    snapshot: dict[str, Any],
    provider_ready: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Last-mile active-session canonicalization for completed watch snapshots."""
    provider_ready = _trusted_provider_ready(provider_ready)
    if not isinstance(snapshot, dict) or not _can_finalize_watch_snapshot(snapshot, provider_ready):
        return snapshot

    scanner = snapshot.setdefault("scanner", {})
    runtime = snapshot.setdefault("runtime", {})
    provider = provider_ready or {}
    broad_stale = _broad_stale_count(scanner)
    scanner["broad_universe_stale_ltp_count"] = broad_stale
    overlay_final30_provider_ready(scanner, provider)
    scanner["broad_universe_stale_ltp_count"] = broad_stale
    scanner["provider_status_context"] = READY_CONTEXT
    scanner["provider_blocking_readiness"] = False
    scanner["provider_status"] = "OK"
    scanner["provider_readiness_state"] = "CORE_DATA_READY"
    scanner["top_rejection_reasons"] = normalize_rejection_reasons(
        scanner.get("top_rejection_reasons"),
        broad_stale_count=broad_stale,
        final30_ready=True,
    )

    running = _session_running(snapshot)
    runtime["next_safe_command"] = "nse-paper-watch --once" if running else "nse-paper-start"
    runtime["warnings"] = sanitize_warnings(runtime.get("warnings"), final30_ready=True)
    runtime["runtime_contradictions"] = sanitize_runtime_contradictions(
        runtime.get("runtime_contradictions"),
        final30_ready=True,
    )
    runtime["runtime_consistency"] = "YELLOW_CONTRADICTION" if runtime["runtime_contradictions"] else "OK"

    gate = snapshot.get("paper_entry_gate_report")
    if isinstance(gate, dict):
        sanitize_paper_entry_gate(gate, final30_ready=True)
        snapshot["paper_entry_allowed_blockers"] = gate.get("blockers")

    healer = snapshot.get("auto_healer")
    if isinstance(healer, dict):
        healer["next_safe_command"] = "nse-paper-watch --once" if running else "nse-paper-start"
        blockers = [
            str(item)
            for item in (healer.get("current_blockers") or [])
            if item and not str(item).startswith(ZERO_FRESH_CONTRADICTION) and str(item) != STALE_LTP_REASON
        ]
        healer["current_blockers"] = blockers
        if not blockers:
            healer["auto_healer_status"] = "PASS"
            healer["health_classification"] = "GREEN_READY"
            healer["escalation_required"] = False

    return snapshot


def finalize_final30_ready_row(
    row: dict[str, Any],
    provider_ready: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Canonicalize a flat paper-session cycle/status row before persistence."""
    if not isinstance(row, dict):
        return row
    status_view = {
        "final_30_lock_status": row.get("final_30_lock_status"),
        "final_30_health": row.get("final_30_health"),
        "final_30_count": row.get("final_30_count"),
        "stale_ltp_count": row.get("stale_ltp_count"),
        "broad_universe_stale_ltp_count": row.get("broad_universe_stale_ltp_count"),
        "top_rejection_reasons": row.get("scanner_top_rejection_reasons") or row.get("top_rejection_reasons"),
    }
    provider = provider_ready or {
        "provider_status": row.get("provider_status"),
        "provider_readiness_state": row.get("provider_readiness_state"),
        "fresh_ltp_count": row.get("fresh_ltp_count") or row.get("current_live_fresh_ltp_count"),
        "fresh_candle_count": row.get("fresh_candle_count"),
        "missing_ltp_count": row.get("missing_ltp_count"),
        "stale_ltp_count": 0,
    }
    if not final30_provider_ready(provider, status_view):
        return row
    broad_stale = _broad_stale_count(status_view)
    status_view["broad_universe_stale_ltp_count"] = broad_stale
    overlay_final30_provider_ready(status_view, provider)
    status_view["broad_universe_stale_ltp_count"] = broad_stale
    row.update(
        {
            "provider_status": "OK",
            "provider_readiness_state": "CORE_DATA_READY",
            "provider_status_context": READY_CONTEXT,
            "current_live_fresh_ltp_count": status_view.get("current_live_fresh_ltp_count"),
            "fresh_ltp_count": status_view.get("fresh_ltp_count"),
            "fresh_candle_count": status_view.get("fresh_candle_count"),
            "missing_ltp_count": status_view.get("missing_ltp_count"),
            "stale_ltp_count": 0,
            "broad_universe_stale_ltp_count": broad_stale,
            "non_blocking_warnings": status_view.get("non_blocking_warnings"),
            "scanner_top_rejection_reasons": status_view.get("top_rejection_reasons"),
        }
    )
    row["warnings"] = sanitize_warnings(row.get("warnings"), final30_ready=True)
    row["runtime_contradictions"] = sanitize_runtime_contradictions(
        row.get("runtime_contradictions"),
        final30_ready=True,
    )
    return row
