from app.auto_healer_v2.final30_recovery import HealFinal30CurrentDayLock
from app.auto_healer_v2.io import read_state, write_state
from app.auto_healer_v2.issue_classifier import IssueClassifier


def test_previous_day_seed_is_not_target_day_lock(healer_config_safe, context_factory, mock_final30_state, tmp_path):
    provider = tmp_path / "provider.json"
    write_state(provider, {"trading_mode": "PAPER", "provider_trading_ready": True, "fresh_ltp_count": 30, "fresh_candle_count": 30})
    issues = IssueClassifier(healer_config_safe).classify({"final30": {"final30_is_target_day_lock": False}})
    assert any(i.issue_type.value == "FINAL30_CURRENT_DAY_VALIDATION_REQUIRED" for i in issues)
    assert HealFinal30CurrentDayLock(5).preconditions_met(context_factory(state_files={"final30": mock_final30_state, "provider": provider}))[0] is True


def test_target_day_lock_requires_fresh_validation(context_factory, mock_final30_state, tmp_path):
    provider = tmp_path / "provider.json"
    write_state(provider, {"trading_mode": "PAPER", "provider_trading_ready": True, "fresh_ltp_count": 30, "fresh_candle_count": 30})
    ctx = context_factory(state_files={"final30": mock_final30_state, "provider": provider})
    assert HealFinal30CurrentDayLock(5).execute(ctx).status == "SUCCESS"
    state = read_state(mock_final30_state, {})
    assert state["final30_is_target_day_lock"] is True
    assert state["final30_lock_date"] == ctx.trading_date


def test_entries_remain_blocked_until_valid_lock(context_factory, mock_final30_state, tmp_path):
    provider = tmp_path / "provider.json"
    write_state(provider, {"trading_mode": "PAPER", "provider_trading_ready": False})
    assert HealFinal30CurrentDayLock(5).preconditions_met(context_factory(state_files={"final30": mock_final30_state, "provider": provider}))[0] is False
    assert read_state(mock_final30_state, {})["runtime_entries_blocked_until_final30_locked"] is True
