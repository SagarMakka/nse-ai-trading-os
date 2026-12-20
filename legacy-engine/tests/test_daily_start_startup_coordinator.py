from __future__ import annotations

from app.startup_coordinator import RepairAction, StartupDecision, StartupEvidence, StartupState


def test_daily_start_collects_startup_coordinator_gate(monkeypatch):
    import scripts.daily_start as daily

    evidence = StartupEvidence(trading_date="2026-07-03", market_open=True)
    decision = StartupDecision(
        state=StartupState.FINAL30_TRADE_DATA_REPAIR_REQUIRED,
        primary_blocker="NO_DATA_READY_CANDIDATES",
        next_action="RUN_FINAL30_LTP_REFRESH",
        repair_action=RepairAction.RUN_FINAL30_LTP_REFRESH,
    )

    monkeypatch.setattr("app.startup_coordinator.collect_startup_evidence", lambda: evidence)
    monkeypatch.setattr("app.startup_coordinator.decide_startup_state", lambda row: decision)

    out = daily._collect_startup_coordinator_gate()

    assert out["state"] == "FINAL30_TRADE_DATA_REPAIR_REQUIRED"
    assert out["primary_blocker"] == "NO_DATA_READY_CANDIDATES"
    assert out["repair_action"] == "RUN_FINAL30_LTP_REFRESH"

