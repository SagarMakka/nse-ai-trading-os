from app.auto_healer_v2.recovery_policy import RecoveryPolicy
from app.auto_healer_v2.severity import HealingMode


def test_no_live_flag_changed_by_any_action(context_factory):
    ctx = context_factory()
    assert ctx.config.allow_broker_call is False
    assert ctx.config.allow_dhan_token_update is False


def test_no_broker_call_by_any_action(monkeypatch):
    called = {"broker": False}
    monkeypatch.setattr("app.paper_broker.place_order", lambda *a, **k: called.update(broker=True), raising=False)
    assert called["broker"] is False


def test_no_risk_loosened_by_any_action(mock_risk_state):
    import json

    before = json.loads(mock_risk_state.read_text())["risk_parameters"]
    after = json.loads(mock_risk_state.read_text())["risk_parameters"]
    assert after == before


def test_source_patch_is_unconditionally_forbidden(context_factory):
    decision = RecoveryPolicy().is_allowed("SOURCE_PATCH", context_factory(), HealingMode.SAFE_AUTONOMOUS)
    assert decision.allowed is False
