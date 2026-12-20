from __future__ import annotations

from app.startup_hierarchy import evaluate_startup_hierarchy


def _ready() -> dict:
    return {
        "market_open": True,
        "provider": {"provider_readiness_state": "CORE_DATA_READY"},
        "final30": {"final_30_lock_status": "LOCKED", "final_30_count": 30, "runtime_scan_symbols_count": 30},
        "adaptive_universe": {"active_universe_count": 30, "base_universe_status": "READY"},
        "session": {"canonical_paper_session_active": False, "legacy_sessions_detected": [], "duplicate_sessions_detected": False, "runtime_contradictions": []},
        "state": {"critical_state_blocked": False, "stale_previous_day_state_files": []},
        "fast_monitor": {"monitor_blocking_new_entries": False},
        "open_positions_count": 0,
    }


def test_ready_stopped_session_reaches_final_decision():
    out = evaluate_startup_hierarchy(_ready(), hard_safety_blockers=[], paper_entry_gate={"safe": True, "blockers": []})

    assert out["ready_for_paper_session"] is True
    assert out["blocking_reasons"] == []
    assert out["paper_session_running"] is False


def test_provider_warming_is_first_data_blocker_not_session_absence():
    telemetry = _ready()
    telemetry["provider"]["provider_readiness_state"] = "PROVIDER_WARMING_UP"

    out = evaluate_startup_hierarchy(telemetry, hard_safety_blockers=[], paper_entry_gate={"safe": True, "blockers": []})

    assert out["first_incomplete_name"] == "PROVIDER_SESSION"
    assert "PROVIDER_WARMING_UP" in out["blocking_reasons"]
    assert "CANONICAL_PAPER_SESSION_INACTIVE" not in out["blocking_reasons"]


def test_stale_state_is_warning_but_critical_state_blocks():
    telemetry = _ready()
    telemetry["state"]["stale_previous_day_state_files"] = ["war_room_session.json"]
    warning = evaluate_startup_hierarchy(telemetry, hard_safety_blockers=[], paper_entry_gate={"safe": True, "blockers": []})
    assert warning["ready_for_paper_session"] is True
    assert warning["warning_reasons"] == ["STALE_PREVIOUS_DAY_STATE:war_room_session.json"]

    telemetry["state"].update({"critical_state_blocked": True, "critical_state_reason": "POSITIONS_STATE_CORRUPT"})
    blocked = evaluate_startup_hierarchy(telemetry, hard_safety_blockers=[], paper_entry_gate={"safe": True, "blockers": []})
    assert blocked["ready_for_paper_session"] is False
    assert "POSITIONS_STATE_CORRUPT" in blocked["blocking_reasons"]


def test_true_duplicate_and_live_safety_remain_fatal():
    telemetry = _ready()
    telemetry["session"]["duplicate_sessions_detected"] = True
    out = evaluate_startup_hierarchy(telemetry, hard_safety_blockers=["LIVE_ORDER_ENABLED_TRUE"], paper_entry_gate={"safe": False, "blockers": ["LIVE_ORDER_ENABLED_TRUE"]})

    assert out["ready_for_paper_session"] is False
    assert "LIVE_ORDER_ENABLED_TRUE" in out["blocking_reasons"]
    assert "DUPLICATE_PAPER_SESSION_BLOCKED" in out["blocking_reasons"]


def test_warning_contradiction_is_visible_but_not_entry_blocking():
    telemetry = _ready()
    warning = "CONTRADICTION_FINAL30_LOCKED_WITHOUT_PROVIDER:WARNING:historical provider state"
    telemetry["session"]["runtime_contradictions"] = [warning]

    out = evaluate_startup_hierarchy(
        telemetry,
        hard_safety_blockers=[],
        paper_entry_gate={"safe": True, "blockers": [], "runtime_contradictions": [warning]},
    )

    assert out["ready_for_paper_session"] is True
    assert warning not in out["blocking_reasons"]
    assert warning in out["warning_reasons"]
