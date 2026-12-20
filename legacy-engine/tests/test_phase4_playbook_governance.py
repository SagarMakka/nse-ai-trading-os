from __future__ import annotations

from copy import deepcopy

import pytest

from app.phase4.playbook_governance import (
    MODEL_VERSION,
    build_playbook_scorecard,
    evaluate_playbook_maturity,
    safe_float,
    safe_str,
    safe_list,
    clamp_score,
    summarize_playbook_governance,
)


def _trade(**kw):
    base = {
        "playbook_id": "PB_TEST_001",
        "playbook_family": "MOMENTUM",
        "trade_date": "2026-06-01",
        "pnl": 100.0,
        "gross_pnl": 120.0,
        "net_pnl": 95.0,
        "r_multiple": 1.5,
        "result": "WIN",
        "exit_reason": "TARGET_HIT",
        "execution_quality_score": 80.0,
        "trade_quality_score": 75.0,
    }
    base.update(kw)
    return base


def _make_trades(count, **overrides):
    trades = []
    for i in range(count):
        t = _trade(
            trade_date=f"2026-06-{(i % 20) + 1:02d}",
            pnl=overrides.get("pnl", 100.0),
            net_pnl=overrides.get("net_pnl", 95.0),
            r_multiple=overrides.get("r_multiple", 1.5),
            execution_quality_score=overrides.get("execution_quality_score", 80.0),
            trade_quality_score=overrides.get("trade_quality_score", 75.0),
        )
        trades.append(t)
    return trades


class TestSafeHelpers:
    def test_safe_float_none(self):
        assert safe_float(None) == 0.0

    def test_safe_float_valid(self):
        assert safe_float(42) == 42.0

    def test_safe_str_none(self):
        assert safe_str(None) == ""

    def test_safe_list_none(self):
        assert safe_list(None) == []

    def test_clamp_score(self):
        assert clamp_score(150) == 100.0
        assert clamp_score(-10) == 0.0


class TestScorecardSafeDefaults:
    def test_empty_scorecard_safe_defaults(self):
        result = build_playbook_scorecard("PB_EMPTY", None)
        assert result["total_trades"] == 0
        assert result["win_rate"] == 0.0
        assert result["net_pnl"] == 0.0
        assert result["consecutive_losses"] == 0
        assert result["warnings"] == ["No trades provided"]
        assert result["advisory_only"] is True
        assert result["model_version"] == MODEL_VERSION


class TestScorecardAggregation:
    def test_scorecard_aggregates_win_rate_and_pnl(self):
        trades = [
            _trade(pnl=100.0, net_pnl=95.0),
            _trade(pnl=50.0, net_pnl=48.0),
            _trade(pnl=-30.0, net_pnl=-32.0),
        ]
        result = build_playbook_scorecard("PB_TEST_001", trades)
        assert result["total_trades"] == 3
        assert result["win_rate"] == pytest.approx(2 / 3, abs=0.01)
        assert result["net_pnl"] == pytest.approx(95.0 + 48.0 - 32.0, abs=0.01)
        assert result["gross_pnl"] == pytest.approx(120.0 + 120.0 + 120.0, abs=0.01)

    def test_scorecard_aggregates_avg_r_multiple(self):
        trades = [
            _trade(r_multiple=2.0),
            _trade(r_multiple=1.0),
            _trade(r_multiple=0.5),
        ]
        result = build_playbook_scorecard("PB_TEST_001", trades)
        assert result["avg_r_multiple"] == pytest.approx((2.0 + 1.0 + 0.5) / 3, abs=0.01)

    def test_scorecard_aggregates_quality_scores(self):
        trades = [
            _trade(execution_quality_score=90.0, trade_quality_score=85.0),
            _trade(execution_quality_score=70.0, trade_quality_score=65.0),
        ]
        result = build_playbook_scorecard("PB_TEST_001", trades)
        assert result["avg_execution_quality_score"] == pytest.approx(80.0, abs=0.01)
        assert result["avg_trade_quality_score"] == pytest.approx(75.0, abs=0.01)

    def test_scorecard_counts_trading_days(self):
        trades = [
            _trade(trade_date="2026-06-01"),
            _trade(trade_date="2026-06-01"),
            _trade(trade_date="2026-06-02"),
        ]
        result = build_playbook_scorecard("PB_TEST_001", trades)
        assert result["trading_days"] == 2

    def test_scorecard_counts_trailing_consecutive_losses(self):
        trades = [
            _trade(pnl=100.0, net_pnl=100.0),
            _trade(pnl=-20.0, net_pnl=-20.0),
            _trade(pnl=-30.0, net_pnl=-30.0),
            _trade(pnl=50.0, net_pnl=50.0),
            _trade(pnl=-10.0, net_pnl=-10.0),
        ]
        result = build_playbook_scorecard("PB_TEST_001", trades)
        assert result["consecutive_losses"] == 1


class TestScorecardOutputShape:
    def test_scorecard_output_shape_exact(self):
        trades = [_trade()]
        result = build_playbook_scorecard("PB_TEST_001", trades)
        expected_keys = {
            "model_version", "playbook_id", "playbook_family",
            "total_trades", "trading_days", "win_rate", "avg_r_multiple",
            "gross_pnl", "net_pnl", "max_drawdown_pct",
            "avg_execution_quality_score", "avg_trade_quality_score",
            "consecutive_losses", "last_trade_date", "warnings", "advisory_only",
        }
        assert set(result.keys()) == expected_keys


class TestMaturityAssessment:
    def test_experimental_to_watch_when_thresholds_met(self):
        trades = _make_trades(5, pnl=50.0, net_pnl=48.0, r_multiple=1.0)
        sc = build_playbook_scorecard("PB_TEST_001", trades)
        result = evaluate_playbook_maturity(sc, "EXPERIMENTAL")
        assert result["recommended_state"] == "WATCH"
        assert result["eligible_for_promotion"] is True

    def test_watch_to_active_when_all_thresholds_met(self):
        trades = []
        for i in range(16):
            trades.append(_trade(
                trade_date=f"2026-06-{(i % 10) + 1:02d}",
                pnl=100.0, net_pnl=95.0, r_multiple=1.5,
                execution_quality_score=85.0, trade_quality_score=80.0,
            ))
        sc = build_playbook_scorecard("PB_TST_002", trades)
        result = evaluate_playbook_maturity(sc, "WATCH")
        assert result["recommended_state"] == "ACTIVE"
        assert result["eligible_for_promotion"] is True

    def test_no_one_day_promotion_to_active(self):
        trades = _make_trades(15, pnl=50.0, net_pnl=45.0,
                              r_multiple=1.2,
                              execution_quality_score=80.0,
                              trade_quality_score=75.0)
        sc = build_playbook_scorecard("PB_NODAY", trades)
        sc["trading_days"] = 1  # override - only 1 trading day
        result = evaluate_playbook_maturity(sc, "WATCH")
        assert result["recommended_state"] != "ACTIVE"
        assert result["recommended_state"] == "WATCH"

    def test_active_degrades_on_consecutive_losses(self):
        trades = [_trade(pnl=-30.0, net_pnl=-32.0) for _ in range(6)]
        sc = build_playbook_scorecard("PB_DEGRADE", trades)
        result = evaluate_playbook_maturity(sc, "ACTIVE")
        assert result["recommended_state"] == "DEGRADED"
        assert result["eligible_for_demotion"] is True

    def test_active_degrades_on_drawdown_breach(self):
        trades = [_trade(pnl=-2000.0, net_pnl=-2000.0) for _ in range(15)]
        sc = build_playbook_scorecard("PB_DD", trades)
        result = evaluate_playbook_maturity(sc, "ACTIVE")
        assert result["recommended_state"] == "DEGRADED"

    def test_degraded_retires_on_ten_consecutive_losses(self):
        trades = [_trade(pnl=-10.0, net_pnl=-12.0) for _ in range(11)]
        sc = build_playbook_scorecard("PB_RETIRE", trades)
        result = evaluate_playbook_maturity(sc, "DEGRADED")
        assert result["recommended_state"] == "RETIRED"
        assert result["eligible_for_demotion"] is True

    def test_retired_stays_retired(self):
        trades = _make_trades(5, pnl=50.0)
        sc = build_playbook_scorecard("PB_RET2", trades)
        result = evaluate_playbook_maturity(sc, "RETIRED")
        assert result["recommended_state"] == "RETIRED"

    def test_insufficient_data_returns_warning(self):
        result = evaluate_playbook_maturity({}, "EXPERIMENTAL")
        assert result["recommended_state"] == "EXPERIMENTAL"
        assert result["governance_status"] == "UNKNOWN"
        assert any("No trade history" in w for w in result["warnings"])

    def test_thresholds_can_be_overridden_safely(self):
        trades = _make_trades(4, pnl=50.0, net_pnl=48.0)
        sc = build_playbook_scorecard("PB_THRESH", trades)
        result = evaluate_playbook_maturity(sc, "EXPERIMENTAL",
                                            {"watch_min_trades": 3})
        assert result["recommended_state"] == "WATCH"
        assert result["thresholds"]["watch_min_trades"] == 3.0


class TestGovernanceOutputShape:
    def test_governance_output_shape_exact(self):
        trades = _make_trades(6, pnl=50.0)
        sc = build_playbook_scorecard("PB_SHAPE", trades)
        result = evaluate_playbook_maturity(sc, "EXPERIMENTAL")
        expected_keys = {
            "model_version", "playbook_id", "previous_state",
            "recommended_state", "governance_status",
            "eligible_for_promotion", "eligible_for_demotion",
            "metrics", "thresholds", "reasons", "warnings", "advisory_only",
        }
        assert set(result.keys()) == expected_keys

    def test_advisory_only_true(self):
        trades = _make_trades(3, pnl=50.0)
        sc = build_playbook_scorecard("PB_ADV", trades)
        result = evaluate_playbook_maturity(sc, "EXPERIMENTAL")
        assert result["advisory_only"] is True

        result2 = evaluate_playbook_maturity(None, "EXPERIMENTAL")
        assert result2["advisory_only"] is True


class TestNoInputMutation:
    def test_no_input_mutation(self):
        trades = [_trade()]
        trades_copy = [dict(t) for t in trades]
        sc = build_playbook_scorecard("PB_MUT", trades)
        assert trades == trades_copy

        sc_copy = dict(sc)
        gov = evaluate_playbook_maturity(sc, "EXPERIMENTAL")
        assert sc == sc_copy


class TestSummary:
    def test_summary_safe_and_short(self):
        trades = _make_trades(5, pnl=50.0)
        sc = build_playbook_scorecard("PB_SUM", trades)
        gov = evaluate_playbook_maturity(sc, "EXPERIMENTAL")
        summary = summarize_playbook_governance(gov)
        assert isinstance(summary, str)
        assert len(summary) > 0
        assert len(summary) < 500

    def test_summary_empty(self):
        summary = summarize_playbook_governance({})
        assert isinstance(summary, str)

    def test_summary_none(self):
        summary = summarize_playbook_governance(None)
        assert summary == "PLAYBOOK_GOVERNANCE: no data"


class TestModuleSafety:
    def test_no_dhan_provider_broker_config_imports(self):
        import inspect
        from app.phase4 import playbook_governance as pg_module
        source = inspect.getsource(pg_module)
        lower_src = source.lower()
        assert "dhan" not in lower_src
        assert "broker" not in lower_src
        assert "order" not in lower_src
        assert "import app." not in source

    def test_no_file_io_or_config_mutation_terms(self):
        import inspect
        from app.phase4 import playbook_governance as pg_module
        source = inspect.getsource(pg_module)
        lower_src = source.lower()
        for term in ["open(", "file.write", "data/*.json", "config.",
                      "strategy_registry", "playbook_registry"]:
            assert term not in lower_src

    def test_no_source_or_strategy_mutation_terms(self):
        import inspect
        from app.phase4 import playbook_governance as pg_module
        source = inspect.getsource(pg_module)
        lower_src = source.lower()
        for term in ["place_order", "execute_trade", "approve_trade", "block_trade",
                     "override_gate", "weaken_gate"]:
            assert term not in lower_src


class TestTrailingConsecutiveLosses:
    def test_trailing_consecutive_losses_counts_only_current_streak(self):
        trades = [
            _trade(pnl=100.0, net_pnl=100.0),
            _trade(pnl=-20.0, net_pnl=-20.0),
            _trade(pnl=-30.0, net_pnl=-30.0),
        ]
        result = build_playbook_scorecard("PB_CURRENT", trades)
        assert result["consecutive_losses"] == 2

    def test_historical_loss_streak_does_not_count_if_recovered(self):
        trades = [
            _trade(pnl=-50.0, net_pnl=-50.0, trade_date="2026-06-01"),
            _trade(pnl=-50.0, net_pnl=-50.0, trade_date="2026-06-02"),
            _trade(pnl=-50.0, net_pnl=-50.0, trade_date="2026-06-03"),
            _trade(pnl=100.0, net_pnl=100.0, trade_date="2026-06-04"),
            _trade(pnl=80.0, net_pnl=80.0, trade_date="2026-06-05"),
            _trade(pnl=-10.0, net_pnl=-10.0, trade_date="2026-06-06"),
        ]
        result = build_playbook_scorecard("PB_RECOV", trades)
        assert result["consecutive_losses"] == 1


class TestDegradedSevereMetricsRetirement:
    def _scorecard_from_trades(self, trades, pb_id="PB_SEVERE"):
        return build_playbook_scorecard(pb_id, trades)

    def test_degraded_retires_on_severe_poor_metrics_negative_expectancy(self):
        trades = [_trade(pnl=-50.0, net_pnl=-52.0, r_multiple=-0.5) for _ in range(15)]
        sc = self._scorecard_from_trades(trades)
        result = evaluate_playbook_maturity(sc, "DEGRADED")
        assert result["recommended_state"] == "RETIRED"
        assert result["eligible_for_demotion"] is True
        assert any("Severe poor metrics" in r for r in result["reasons"])

    def test_degraded_retires_on_severe_drawdown_and_negative_pnl(self):
        trades = [_trade(pnl=200.0, net_pnl=200.0) for _ in range(5)]
        trades += [_trade(pnl=-500.0, net_pnl=-500.0) for _ in range(10)]
        sc = self._scorecard_from_trades(trades)
        result = evaluate_playbook_maturity(sc, "DEGRADED")
        assert result["recommended_state"] == "RETIRED"
        assert result["eligible_for_demotion"] is True
        assert any("drawdown" in r.lower() for r in result["reasons"])

    def test_degraded_retires_on_low_win_rate_and_negative_pnl(self):
        trades = [_trade(pnl=100.0, net_pnl=95.0) for _ in range(3)]
        trades += [_trade(pnl=-50.0, net_pnl=-52.0) for _ in range(12)]
        sc = self._scorecard_from_trades(trades)
        result = evaluate_playbook_maturity(sc, "DEGRADED")
        assert result["recommended_state"] == "RETIRED"
        assert result["eligible_for_demotion"] is True
        assert any("Low win rate" in r for r in result["reasons"])
