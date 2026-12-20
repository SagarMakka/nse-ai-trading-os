from __future__ import annotations


def _ready_telemetry() -> dict:
    return {
        "market_open": True,
        "provider": {"provider_readiness_state": "PROVIDER_FRESH_ENOUGH"},
        "final30": {"final_30_lock_status": "LOCKED"},
        "session": {"canonical_paper_session_active": True, "legacy_sessions_detected": [], "duplicate_sessions_detected": False},
        "fast_monitor": {"monitor_blocking_new_entries": False},
        "open_positions_count": 0,
    }


def test_green_ready_requires_no_active_runtime_contradictions(monkeypatch):
    import app.auto_healer as healer

    monkeypatch.setattr(healer, "safety_blockers", lambda: [])
    telemetry = _ready_telemetry()
    telemetry["session"]["runtime_contradictions"] = ["READY_BUT_BLOCKED"]

    out = healer.classify_health(telemetry, paper_entry_safe=True)

    assert out != "GREEN_READY"


def test_green_ready_requires_safe_paper_entry_gate(monkeypatch):
    import app.auto_healer as healer

    monkeypatch.setattr(healer, "safety_blockers", lambda: [])

    out = healer.classify_health(_ready_telemetry(), paper_entry_safe=False)

    assert out == "BLACK_HALT"

