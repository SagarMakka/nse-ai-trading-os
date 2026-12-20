from __future__ import annotations

import json
from pathlib import Path


def test_previous_day_stopped_session_is_historical_not_active(monkeypatch, tmp_path) -> None:
    import app.runtime_truth_graph as rtg

    monkeypatch.setattr(rtg, "DATA", tmp_path)
    monkeypatch.setattr(
        "app.paper_session_control.canonical_paper_session_active",
        lambda: False,
    )
    (tmp_path / "paper_session_state.json").write_text(json.dumps({
        "date": "2026-07-08",
        "status": "PAPER_SESSION_STOPPED_OPERATOR",
        "updated_at": "2026-07-08T10:00:00+00:00",
        "last_cycle": {"final_decision": "NO_TRADE", "no_trade_reason": "OLD_REASON"},
    }))

    session = rtg._collect_session_facts()
    strategy = rtg._collect_strategy_agent_facts()

    assert session.tmux_session_state == "inactive"
    assert session.freshness_class == "PREVIOUS_SESSION"
    assert session.can_block_today is False
    assert session.can_greenlight_today is False
    assert strategy.final_decision is None
    assert strategy.current_vs_historical == "HISTORICAL_DIAGNOSTIC"


def test_old_api_pid_without_process_is_diagnostic_only(monkeypatch, tmp_path) -> None:
    import scripts.operator_doctor as doctor

    root = tmp_path
    data = root / "data"
    data.mkdir()
    (data / "api.pid").write_text("999999")
    monkeypatch.setattr(doctor, "ROOT", root)

    status = doctor._api_pid_status()

    assert status["status"] == "API_PID_STALE"
    assert status["pid_alive"] is False
    assert status["can_block_today"] is False
    assert status["can_greenlight_today"] is False
    assert status["next_safe_action"] == "CHECK_RUNTIME_INTEGRATION"


def test_previous_day_open_position_is_persistent_risk() -> None:
    from app.stale_state_contract import evaluate_state_payload
    from datetime import datetime, timezone

    contract = evaluate_state_payload(
        {"date": "2026-07-08", "status": "OPEN"},
        file_name="positions.json",
        now=datetime(2026, 7, 9, 4, 0, tzinfo=timezone.utc),
        persistent_risk=True,
    )

    assert contract.can_block_today is True
    assert contract.can_greenlight_today is False
