import json
from pathlib import Path

import pytest

from nse_v2.v3_e2_preregistration import (
    E2EconomicAccessBlocked,
    assert_pre_admission_operation,
    calculate_drawdown,
    calculate_expectancy,
    calculate_hit_rate,
    calculate_profit_factor,
    calculate_trade_pnl,
    calculate_trade_return,
)


ROOT = Path(__file__).parents[1]


def test_admission_manifest_is_fail_closed_and_non_economic():
    manifest = json.loads((ROOT / "reports" / "v3-e2-data-admission-manifest.json").read_text())
    assert manifest["preregistration_identity"] == "PASS"
    assert manifest["monthly_universe_reconstruction"] == "FAIL"
    assert manifest["directional_admission"] == "DATA_UNQUALIFIED"
    assert manifest["returns_calculated"] is False
    assert manifest["backtest_run"] is False
    assert manifest["model_run"] is False
    assert manifest["sealed_economic_content_accessed"] is False
    assert manifest["sealed_unseal_count"] == 0


def test_economic_metrics_are_blocked_until_admission_pass():
    for function in (calculate_trade_return, calculate_trade_pnl, calculate_profit_factor,
                     calculate_drawdown, calculate_expectancy, calculate_hit_rate):
        with pytest.raises(E2EconomicAccessBlocked, match="DATA_ADMISSION"):
            function(data_admission="PREREGISTERED_DATA_ADMISSION_PENDING")
    for operation in ("coverage", "counts", "missingness", "timestamps", "universe_identity",
                      "signal_opportunity_counts_without_future_returns"):
        assert_pre_admission_operation(operation)
    with pytest.raises(E2EconomicAccessBlocked):
        assert_pre_admission_operation("trade_returns")


def test_required_warmup_and_top200_failure_are_explicit():
    manifest = json.loads((ROOT / "reports" / "v3-e2-data-admission-manifest.json").read_text())
    assert manifest["earliest_required_raw_start"] == "2022-04-05"
    assert manifest["historical_universe"]["candidate_snapshot_count"] == 100
    assert manifest["historical_universe"]["required_e2_size"] == 200
    assert manifest["historical_universe"]["monthly_manifests_available"] is False
