import json
from datetime import time
from pathlib import Path

import pytest

from nse_v2.v3_e1_preregistration import (
    E1EconomicAccessBlocked,
    E1FrozenBoundaries,
    assert_pre_admission_operation,
    calculate_drawdown,
    calculate_post_entry_return,
    calculate_profit_factor,
    calculate_strategy_expectancy,
    calculate_trade_pnl,
    candidate_sort_key,
    cp3_tightened_limits,
    e1_event_eligibility,
    entry_window_allows,
    opening_confirmation,
    seasonal_earnings_surprise_proxy,
    stop_distance_allowed,
)


ROOT = Path(__file__).parents[1]


def test_council_has_three_slots_and_zero_approved_experts():
    council = json.loads((ROOT / "config" / "research_program_v3_strategy_council_v1.json").read_text())
    e1 = json.loads((ROOT / "config" / "v3_e1_earnings_continuation_v1.json").read_text())
    assert council["council_expert_slots"] == 3
    assert council["approved_experts"] == 0
    assert e1["expert_id"] == "V3_E1_EARNINGS_CONTINUATION_V1"
    assert e1["state"] == "PREREGISTERED_DATA_ADMISSION_PENDING"


def test_seasonal_proxy_uses_exact_formula_and_warmup():
    eps = {index: float(index) for index in range(1, 14)}
    with pytest.raises(ValueError, match="ZERO_SAMPLE_SD"):
        seasonal_earnings_surprise_proxy(eps, 13)
    with pytest.raises(ValueError, match="12_PRECEDING"):
        seasonal_earnings_surprise_proxy({index: 1.0 for index in range(1, 13)}, 13)


def test_event_eligibility_requires_every_frozen_condition():
    kwargs = dict(original=True, after_previous_close=True, available_by_0845=True,
                  consolidated_diluted_eps=True, comparable_eps=True, twelve_quarters=True,
                  units_comparable=True, in_parent_universe=True, trading_eligible=True)
    assert e1_event_eligibility(**kwargs) is True
    kwargs["original"] = False
    assert e1_event_eligibility(**kwargs) is False


def test_execution_boundaries_and_stop_distance():
    assert entry_window_allows(time(9, 46)) is True
    assert entry_window_allows(time(9, 47)) is True
    assert entry_window_allows(time(9, 45, 59)) is False
    assert stop_distance_allowed(100.0, 99.7) is True
    assert stop_distance_allowed(100.0, 99.71) is False
    assert stop_distance_allowed(100.0, 98.0) is True
    assert stop_distance_allowed(100.0, 97.99) is False


def test_opening_confirmation_and_candidate_order_are_deterministic():
    assert opening_confirmation(0.01, 0.005) is True
    assert opening_confirmation(0.01, 0.01) is False
    assert candidate_sort_key(2.0, 100.0, "INEB") < candidate_sort_key(1.0, 1000.0, "INEA")
    assert candidate_sort_key(2.0, 100.0, "INEA") < candidate_sort_key(2.0, 100.0, "INEB")


def test_cp3_supremacy_and_frozen_boundaries():
    assert cp3_tightened_limits({"risk": 0.002, "positions": 10}, {"risk": 0.001, "positions": 5}) == {"risk": 0.001, "positions": 5.0}
    boundaries = E1FrozenBoundaries()
    assert boundaries.max_positions == 5
    assert boundaries.max_participation == 0.01


def test_economic_metrics_are_blocked_before_data_admission():
    for function in (calculate_post_entry_return, calculate_trade_pnl, calculate_profit_factor,
                     calculate_drawdown, calculate_strategy_expectancy):
        with pytest.raises(E1EconomicAccessBlocked, match="DATA_ADMISSION"):
            function(data_admission="PREREGISTERED_DATA_ADMISSION_PENDING")
    for operation in ("data_provenance", "event_counts", "coverage", "timestamps", "identity", "sample_adequacy_estimates"):
        assert_pre_admission_operation(operation)
    with pytest.raises(E1EconomicAccessBlocked):
        assert_pre_admission_operation("post_entry_returns")


def test_no_legacy_sealed_access_and_no_economic_artifacts():
    council = json.loads((ROOT / "config" / "research_program_v3_strategy_council_v1.json").read_text())
    e1 = json.loads((ROOT / "config" / "v3_e1_earnings_continuation_v1.json").read_text())
    assert council["legacy_v2_sealed_holdout"] == "RETAIN_LOCKED"
    assert council["sealed_unseal_count"] == 0
    assert e1["economic_access"]["current_status"] == "PENDING"
    assert e1["edge_proven"] is False
