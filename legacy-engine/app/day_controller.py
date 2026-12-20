from __future__ import annotations

from typing import Any

from app import storage
from app.auto_healer import build_status
from app.telemetry import collect_telemetry


def status(
    *,
    simulate_market_open: bool = False,
    state_root: str | None = None,
) -> dict[str, Any]:
    if state_root is not None and not simulate_market_open:
        raise storage.StateRootSafetyError(
            "state_root is valid only with simulate_market_open=True"
        )
    if simulate_market_open:
        isolated_root = storage.validate_isolated_state_root(
            state_root,
            purpose="day-controller simulation",
        )
        with storage.state_root_context(
            isolated_root,
            purpose="day-controller simulation",
        ):
            return _status(simulate_market_open=True)
    with storage.read_only_state_context():
        return _status(simulate_market_open=False)


def _status(*, simulate_market_open: bool) -> dict[str, Any]:
    telemetry = collect_telemetry(simulate_market_open=simulate_market_open)
    if simulate_market_open:
        healer = build_status(
            simulate_market_open=True,
            no_heal=True,
            state_root=str(storage.get_state_root()),
        )
    else:
        healer = build_status(simulate_market_open=False, no_heal=True)
    return {
        "controller_status": "PASS" if healer.get("health_classification") == "GREEN_READY" else "ACTIVE",
        "day_state": telemetry.get("day_state"),
        "health_classification": healer.get("health_classification"),
        "market_open": telemetry.get("market_open"),
        "provider_readiness_state": (telemetry.get("provider") or {}).get("provider_readiness_state"),
        "final_30_lock_status": (telemetry.get("final30") or {}).get("final_30_lock_status"),
        "final_30_count": (telemetry.get("final30") or {}).get("final_30_count"),
        "paper_session_active": (telemetry.get("session") or {}).get("canonical_paper_session_active"),
        "legacy_sessions_detected": (telemetry.get("session") or {}).get("legacy_sessions_detected"),
        "duplicate_sessions_detected": (telemetry.get("session") or {}).get("duplicate_sessions_detected"),
        "runtime_consistency": (telemetry.get("session") or {}).get("runtime_consistency"),
        "runtime_contradictions": (telemetry.get("session") or {}).get("runtime_contradictions"),
        "fast_monitor_status": (telemetry.get("fast_monitor") or {}).get("fast_monitor_status"),
        "current_blockers": healer.get("current_blockers"),
        "next_safe_command": healer.get("next_safe_command"),
        "auto_healer": {k: healer.get(k) for k in ("auto_healer_status", "last_heal_action", "last_heal_result", "next_retry_time", "escalation_required")},
        "paper_only": True,
        "live_order_enabled": False,
        "allow_live_trading": False,
        "real_broker_order_path_called": False,
        "credentials_printed": False,
    }


def run_once(
    *,
    no_heal: bool = False,
    simulate_market_open: bool = False,
    state_root: str | None = None,
) -> dict[str, Any]:
    if state_root is not None and not simulate_market_open:
        raise storage.StateRootSafetyError(
            "state_root is valid only with simulate_market_open=True"
        )
    return build_status(
        simulate_market_open=simulate_market_open,
        no_heal=no_heal,
        state_root=state_root,
    )
