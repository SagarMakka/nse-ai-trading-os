import json
from copy import deepcopy

from app.auto_healer_v2.io import read_state
from app.auto_healer_v2.risk_recovery import HealConfirmedSlBreach, HealFalsePositiveSlBreach


def test_false_sl_breach_cleared_when_actual_loss_within_tolerance(context_factory, mock_risk_state):
    assert HealFalsePositiveSlBreach(5).execute(context_factory(state_files={"risk": mock_risk_state})).status == "SUCCESS"
    state = read_state(mock_risk_state, {})
    assert state["sl_breach_detected"] is False
    assert any(row["incident_type"] == "FALSE_POSITIVE" for row in state["breach_audit"])
    assert state["breach_audit"][0]["original_breach_amount"] == 0


def test_confirmed_breach_blocks_entries_and_applies_cooldown(context_factory, mock_risk_state):
    state = read_state(mock_risk_state, {})
    state["breach_confirmed_by_live_price"] = True
    mock_risk_state.write_text(json.dumps(state))
    assert HealConfirmedSlBreach(5).execute(context_factory(state_files={"risk": mock_risk_state})).status == "SUCCESS"
    state = read_state(mock_risk_state, {})
    assert state["entries_blocked"] is True
    assert state["strategy_cooldown_active"] is True
    assert state["cooldown_expires_at"]


def test_confirmed_breach_does_not_loosen_risk(context_factory, mock_risk_state):
    before = deepcopy(read_state(mock_risk_state, {})["risk_parameters"])
    state = read_state(mock_risk_state, {})
    state["breach_confirmed_by_live_price"] = True
    mock_risk_state.write_text(json.dumps(state))
    HealConfirmedSlBreach(5).execute(context_factory(state_files={"risk": mock_risk_state}))
    assert read_state(mock_risk_state, {})["risk_parameters"] == before
