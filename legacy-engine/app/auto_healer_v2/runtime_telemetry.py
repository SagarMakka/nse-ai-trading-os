from __future__ import annotations

from typing import Any

from app.provider_readiness import provider_usable_for_validation
from app.state_guard import safety_blockers
from app.telemetry import collect_telemetry


def collect_runtime_telemetry() -> dict[str, Any]:
    raw = collect_telemetry()
    return normalize_runtime_telemetry(raw)


def normalize_runtime_telemetry(raw: dict[str, Any]) -> dict[str, Any]:
    provider = raw.get("provider") if isinstance(raw.get("provider"), dict) else {}
    final30 = raw.get("final30") if isinstance(raw.get("final30"), dict) else {}
    adaptive = raw.get("adaptive_universe") if isinstance(raw.get("adaptive_universe"), dict) else {}
    discovery = raw.get("discovery") if isinstance(raw.get("discovery"), dict) else {}
    session = raw.get("session") if isinstance(raw.get("session"), dict) else {}
    monitor = raw.get("fast_monitor") if isinstance(raw.get("fast_monitor"), dict) else {}
    safety = raw.get("safety") if isinstance(raw.get("safety"), dict) else {}
    market_open = bool(raw.get("market_open"))
    final30_count = int(final30.get("final_30_count") or final30.get("final30_count") or 0)
    provider_state = provider.get("provider_readiness_state") or provider.get("provider_status")
    provider_blocking = not provider_usable_for_validation(provider_state)
    current_live_fresh = int(provider.get("current_live_fresh_ltp_count") or provider.get("fresh_ltp_count") or 0)
    blockers = list(safety_blockers())
    if provider_blocking:
        blockers.append(str(provider_state or "PROVIDER_NOT_READY"))
    if final30.get("final_30_lock_status") != "LOCKED":
        if final30_count == 0:
            blockers.extend(["FINAL30_COUNT_0_BLOCK_NEW_ENTRIES", "FINAL30_MISSING_BLOCK_NEW_ENTRIES"])
        blockers.append("NO_VALIDATED_LOCK")
    if adaptive.get("exact_blocker") and adaptive.get("progressive_lock_status") not in {"PARTIAL_FINAL_LOCK", "FINAL30_LOCKED"}:
        blockers.append(str(adaptive.get("exact_blocker")))
    if session.get("canonical_paper_session_active") is False and market_open:
        blockers.append("CANONICAL_PAPER_SESSION_INACTIVE")
    if session.get("duplicate_sessions_detected"):
        blockers.append("DUPLICATE_PAPER_SESSION_BLOCKED")
    if monitor.get("monitor_blocking_new_entries"):
        blockers.append(str(monitor.get("monitor_block_reason") or "FAST_MONITOR_BLOCKING_NEW_ENTRIES"))
    normalized = {
        **raw,
        "current_blockers": sorted({b for b in blockers if b}),
        "market_state": "OPEN" if market_open else "CLOSED",
        "market_open_trading_intended": market_open,
        "provider": {
            **provider,
            "provider_status": provider.get("provider_status") or provider_state,
            "provider_blocking_readiness": provider_blocking,
            "current_live_fresh_ltp_count": current_live_fresh,
        },
        "final30": {
            **final30,
            "final30_count": final30_count,
            "target_final30_locked": final30.get("final_30_lock_status") == "LOCKED",
            "current_day_validated_symbol_count": int(adaptive.get("validated_symbol_count") or 0),
        },
        "scanner": {
            "fresh_ltp_count": current_live_fresh,
            "current_live_fresh_ltp_count": current_live_fresh,
            "missing_ltp_count": int(provider.get("missing_ltp_count") or 0),
            "stale_ltp_count": int(provider.get("stale_ltp_count") or 0),
            "runtime_scan_symbols_count": int(final30.get("runtime_scan_symbols_count") or 0),
            "current_day_validated_symbol_count": int(adaptive.get("validated_symbol_count") or 0),
            "candidate_pool_count": discovery.get("candidate_pool_count"),
        },
        "session": {
            **session,
            "market_open_trading_intended": market_open,
        },
        "safety": {
            "trading_mode": safety.get("trading_mode") or "PAPER",
            "live_order_enabled": bool(safety.get("live_order_enabled")),
            "allow_live_trading": bool(safety.get("allow_live_trading")),
            "real_broker_order_path_called": bool(safety.get("real_broker_order_path_called")),
        },
    }
    return normalized
