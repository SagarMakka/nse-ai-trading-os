import json
from datetime import time
from pathlib import Path

import pytest

from nse_v2.v3_e2_preregistration import (
    E2EconomicAccessBlocked,
    E2FrozenBoundaries,
    assert_pre_admission_operation,
    calculate_drawdown,
    calculate_expectancy,
    calculate_hit_rate,
    calculate_profit_factor,
    calculate_trade_pnl,
    calculate_trade_return,
    cp3_tightened_limits,
    direction_confirmed,
    entry_minute_after,
    first_breakout,
    known_event_excluded,
    one_attempt_per_issuer_day,
    opening_range,
    opening_rvol,
    prior_60_session_median,
    rank_parent_universe,
    rvol_qualifies,
    select_top_e2,
    stop_distance_allowed,
)


ROOT = Path(__file__).parents[1]


def test_config_and_council_state_are_frozen_without_approval():
    config = json.loads((ROOT / "config" / "v3_e2_high_rvol_opening_continuation_v1.json").read_text())
    council = json.loads((ROOT / "config" / "research_program_v3_strategy_council_v1.json").read_text())
    assert config["expert_id"] == "V3_E2_HIGH_RVOL_OPENING_CONTINUATION_V1"
    assert config["state"] == "PREREGISTERED_DATA_ADMISSION_PENDING"
    assert council["experts"]["E1"]["state"] == "CLOSED_DATA_UNQUALIFIED"
    assert council["experts"]["E2"]["state"] == "CLOSED_DATA_UNQUALIFIED"
    assert council["experts"]["E3"]["state"] == "CLOSED_DATA_UNQUALIFIED"
    assert council["approved_experts"] == 0


def test_monthly_liquidity_and_top_200_are_deterministic():
    assert prior_60_session_median(list(range(1, 61))) == 30.5
    with pytest.raises(ValueError):
        prior_60_session_median([1.0] * 59)
    records = [{"symbol": "B", "isin": "2", "daily_traded_value": [2.0] * 60}, {"symbol": "A", "isin": "1", "daily_traded_value": [2.0] * 60}]
    assert rank_parent_universe(records) == [("A", 2.0), ("B", 2.0)]
    assert len(select_top_e2([(str(i), float(i)) for i in range(300)])) == 200


def test_same_clock_rvol_and_opening_range_are_frozen():
    assert opening_rvol(150.0, [100.0] * 20) == 1.5
    assert rvol_qualifies(150.0, [100.0] * 20)
    assert not rvol_qualifies(149.9, [100.0] * 20)
    high, low = opening_range([
        {"end_minute": 560, "high": 101, "low": 99},
        {"end_minute": 585, "high": 105, "low": 98},
        {"end_minute": 590, "high": 999, "low": 1},
    ])
    assert (high, low) == (105.0, 98.0)


def test_first_completed_breakout_and_direction_confirmation():
    bars = [{"end_minute": 595, "close": 105}, {"end_minute": 600, "close": 106}, {"end_minute": 660, "close": 110}]
    assert first_breakout(bars, 104, 96) == ("LONG", 595)
    assert direction_confirmed("LONG", 0.02, 0.01)
    assert direction_confirmed("SHORT", -0.02, -0.01)
    assert entry_minute_after(600) == 601


def test_stop_attempt_event_exclusion_and_cp3_supremacy():
    assert stop_distance_allowed("LONG", 100.0, 101.0, 99.7)
    assert not stop_distance_allowed("LONG", 100.0, 101.0, 99.71)
    assert stop_distance_allowed("SHORT", 100.0, 100.3, 98.0)
    assert one_attempt_per_issuer_day(0)
    assert not one_attempt_per_issuer_day(1)
    assert known_event_excluded(True)
    assert not known_event_excluded(False)
    assert cp3_tightened_limits({"risk": 0.002, "positions": 10}, {"risk": 0.001, "positions": 5}) == {"risk": 0.001, "positions": 5.0}
    boundaries = E2FrozenBoundaries()
    assert boundaries.opening_start == time(9, 15)
    assert boundaries.signal_end == time(11, 0)
    assert boundaries.time_exit == time(14, 45)


def test_all_economic_metrics_are_blocked_before_admission():
    for function in (calculate_trade_return, calculate_trade_pnl, calculate_profit_factor, calculate_drawdown, calculate_expectancy, calculate_hit_rate):
        with pytest.raises(E2EconomicAccessBlocked, match="DATA_ADMISSION"):
            function(data_admission="PREREGISTERED_DATA_ADMISSION_PENDING")
    for operation in ("coverage", "counts", "missingness", "timestamps", "universe_identity", "signal_opportunity_counts_without_future_returns"):
        assert_pre_admission_operation(operation)
    with pytest.raises(E2EconomicAccessBlocked):
        assert_pre_admission_operation("trade_returns")
