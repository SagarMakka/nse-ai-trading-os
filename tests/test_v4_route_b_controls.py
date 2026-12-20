import pytest

from nse_v2.v4_route_b_controls import (
    atomic_pair_accept,
    daily_loss_blocked,
    drawdown_series,
    exposure_allowed,
    round_trip_cost,
    size_for_nav,
    symmetric_target_stop,
)


def test_cost_is_one_round_trip_floor_per_leg():
    assert round_trip_cost(100_000, 20) == pytest.approx(200)
    assert round_trip_cost(100_000, 30) == pytest.approx(300)


def test_size_uses_current_nav_and_blocks_nonpositive():
    assert size_for_nav(1_000_000, 100, .01) == 1000
    assert size_for_nav(500_000, 100, .01) == 500
    assert size_for_nav(0, 100, .01) == 0
    assert size_for_nav(-1, 100, .01) == 0


def test_daily_loss_gate_and_next_day_reset_contract():
    assert not daily_loss_blocked(-7_499, 1_000_000)
    assert daily_loss_blocked(-7_500, 1_000_000)
    assert not daily_loss_blocked(0, 1_000_000)


def test_drawdown_is_from_canonical_nav_path():
    assert drawdown_series([1_000_000, 1_010_000, 990_000]) == pytest.approx([0, 0, -20_000 / 1_010_000])
    with pytest.raises(ValueError):
        drawdown_series([1_000_000, float("nan")])


def test_exposure_and_position_count_are_pre_execution_controls():
    assert exposure_allowed(1_000_000, 300_000, 200_000, positions=3, new_positions=2)
    assert not exposure_allowed(1_000_000, 400_000, 200_000, positions=4, new_positions=1)
    assert not exposure_allowed(1_000_000, 0, 600_000, positions=0)


def test_pair_is_atomic():
    assert atomic_pair_accept(True, True)
    assert not atomic_pair_accept(True, False)
    assert not atomic_pair_accept(False, True)


def test_symmetric_target_stop_preserves_target_side_for_long_and_short():
    assert symmetric_target_stop(100.0, 102.0) == pytest.approx(98.0)
    assert symmetric_target_stop(100.0, 98.0) == pytest.approx(102.0)
