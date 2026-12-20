import time

from app.auto_healer_v2.io import read_state, write_state
from app.auto_healer_v2.provider_recovery import HealProviderWarmup


def test_warmup_retries_only_within_budget(context_factory, tmp_path, healer_config_safe):
    path = tmp_path / "provider.json"
    write_state(path, {"trading_mode": "PAPER", "provider_trading_ready": False})
    ctx = context_factory(state_files={"provider": path})
    ctx.api_call_count_this_cycle = healer_config_safe.api_budget_max_calls
    assert HealProviderWarmup(5).preconditions_met(ctx)[0] is False


def test_warmup_respects_cooldown(context_factory, tmp_path):
    path = tmp_path / "provider.json"
    write_state(path, {"trading_mode": "PAPER", "provider_trading_ready": False, "last_retry_epoch": time.time() - 30})
    assert HealProviderWarmup(5).preconditions_met(context_factory(state_files={"provider": path}))[0] is False


def test_warmup_no_dhan_call(context_factory, tmp_path, mock_provider):
    path = tmp_path / "provider.json"
    write_state(path, {"trading_mode": "PAPER", "provider_trading_ready": True, "fresh_ltp_count": 30, "fresh_candle_count": 30})
    assert HealProviderWarmup(5).preconditions_met(context_factory(state_files={"provider": path}))[0] is False
    assert mock_provider.call_count == 0
    assert read_state(path, {})["provider_trading_ready"] is True


def test_warmup_recalculates_provider_trading_ready(context_factory, tmp_path):
    path = tmp_path / "provider.json"
    write_state(path, {"trading_mode": "PAPER", "provider_trading_ready": False, "fresh_ltp_count": 30, "fresh_candle_count": 30})

    out = HealProviderWarmup(5).execute(context_factory(state_files={"provider": path}))

    assert out.status == "SUCCESS"
    assert read_state(path, {})["provider_trading_ready"] is True
