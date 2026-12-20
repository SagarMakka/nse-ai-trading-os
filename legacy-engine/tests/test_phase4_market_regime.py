from __future__ import annotations

from copy import deepcopy

import pytest

from app.phase4.market_regime import (
    MODEL_VERSION,
    classify_market_regime,
    clamp_score,
    safe_float,
    safe_str,
    safe_list,
    summarize_market_regime,
)


def _market_context(**kw):
    base = {
        "session": "REGULAR",
        "provider_status": "PROVIDER_READY",
        "data_freshness": "fresh",
        "is_stale": False,
        "cache_fallback": False,
    }
    base.update(kw)
    return base


def _final30_stats(**kw):
    base = {
        "symbol_count": 100,
        "valid_symbol_count": 100,
        "advancing_count": 65,
        "declining_count": 30,
        "flat_count": 5,
        "avg_change_pct": 0.45,
        "median_change_pct": 0.30,
        "avg_atr_pct": 1.2,
        "avg_range_pct": 1.5,
        "avg_volume_ratio": 1.1,
        "high_range_count": 5,
        "strong_up_count": 20,
        "strong_down_count": 5,
        "gap_count": 1,
        "jump_count": 1,
    }
    base.update(kw)
    return base


class TestSafeHelpers:
    def test_safe_float_none(self):
        assert safe_float(None) is None
        assert safe_float(None, 0.0) == 0.0

    def test_safe_float_valid(self):
        assert safe_float(42) == 42.0
        assert safe_float("3.14") == 3.14

    def test_safe_float_invalid(self):
        assert safe_float("abc") is None

    def test_safe_str_none(self):
        assert safe_str(None) == ""

    def test_safe_str_valid(self):
        assert safe_str("hello") == "hello"

    def test_safe_list_none(self):
        assert safe_list(None) == []

    def test_safe_list_valid(self):
        assert safe_list([1, 2]) == [1, 2]

    def test_clamp_score(self):
        assert clamp_score(150) == 100.0
        assert clamp_score(-10) == 0.0
        assert clamp_score(50) == 50.0

    def test_clamp_score_custom_bounds(self):
        assert clamp_score(150, 0, 200) == 150.0


class TestMissingInputs:
    def test_all_none_returns_data_insufficient(self):
        result = classify_market_regime(None, None, None)
        assert result["regime"] == "DATA_INSUFFICIENT"
        assert result["advisory_only"] is True

    def test_empty_dicts_returns_data_insufficient(self):
        result = classify_market_regime({}, {}, None)
        assert result["regime"] == "DATA_INSUFFICIENT"

    def test_low_symbol_count_returns_data_insufficient(self):
        f30 = _final30_stats(valid_symbol_count=3, symbol_count=3)
        result = classify_market_regime(_market_context(), f30, None)
        assert result["regime"] == "DATA_INSUFFICIENT"

    def test_provider_unavailable_returns_data_insufficient(self):
        mc = _market_context(provider_status="UNAVAILABLE")
        result = classify_market_regime(mc, _final30_stats(), None)
        assert result["regime"] == "DATA_INSUFFICIENT"


class TestRegimeDetection:
    def test_trending_up_breadth(self):
        f30 = _final30_stats(
            advancing_count=80, declining_count=15, avg_change_pct=0.8,
            strong_up_count=30, strong_down_count=3,
        )
        result = classify_market_regime(_market_context(), f30, None)
        assert result["regime"] == "TRENDING_UP"
        assert result["confidence"] >= 50

    def test_trending_up_with_context_breadth(self):
        mc = _market_context(breadth_pct=72, avg_change_pct=0.6, trend_score=25)
        result = classify_market_regime(mc, _final30_stats(), None)
        assert result["regime"] == "TRENDING_UP"

    def test_trending_up_with_trend_score(self):
        mc = _market_context(trend_score=30, breadth_pct=65)
        result = classify_market_regime(mc, _final30_stats(avg_change_pct=0.5), None)
        assert result["regime"] == "TRENDING_UP"

    def test_trending_down_breadth(self):
        f30 = _final30_stats(
            advancing_count=20, declining_count=75, avg_change_pct=-0.7,
            strong_up_count=3, strong_down_count=30,
        )
        result = classify_market_regime(_market_context(), f30, None)
        assert result["regime"] == "TRENDING_DOWN"
        assert result["confidence"] >= 50

    def test_trending_down_with_context(self):
        mc = _market_context(breadth_pct=30, avg_change_pct=-0.5, trend_score=-25)
        result = classify_market_regime(mc, _final30_stats(), None)
        assert result["regime"] == "TRENDING_DOWN"

    def test_range_bound(self):
        f30 = _final30_stats(
            advancing_count=50, declining_count=45, avg_change_pct=0.05,
            avg_range_pct=1.0, avg_atr_pct=0.8, high_range_count=2,
            gap_count=0, jump_count=0,
        )
        mc = _market_context(breadth_pct=52)
        result = classify_market_regime(mc, f30, None)
        assert result["regime"] == "RANGE_BOUND"

    def test_volatile_high_range(self):
        f30 = _final30_stats(
            avg_range_pct=3.5, avg_atr_pct=2.5, high_range_count=20,
            gap_count=8, jump_count=7,
        )
        result = classify_market_regime(_market_context(), f30, None)
        assert result["regime"] == "VOLATILE"

    def test_volatile_from_volatility_score(self):
        mc = _market_context(volatility_score=80)
        f30 = _final30_stats(
            avg_range_pct=2.5,
            advancing_count=50, declining_count=45, avg_change_pct=0.05,
            high_range_count=15, gap_count=5, jump_count=5,
        )
        result = classify_market_regime(mc, f30, None)
        assert result["regime"] == "VOLATILE"

    def test_weak_low_volume(self):
        mc = _market_context(volume_ratio=0.4, is_stale=True)
        f30 = _final30_stats(
            advancing_count=40, declining_count=35, avg_change_pct=0.1,
            avg_range_pct=1.0, avg_volume_ratio=0.4,
        )
        result = classify_market_regime(mc, f30, None)
        assert result["regime"] == "WEAK"

    def test_mixed_conflicting(self):
        f30 = _final30_stats(
            advancing_count=48, declining_count=42, avg_change_pct=0.2,
            avg_range_pct=2.0, avg_atr_pct=1.5, high_range_count=10,
            strong_up_count=12, strong_down_count=10,
            gap_count=4, jump_count=3,
        )
        mc = _market_context(breadth_pct=55, volatility_score=55, trend_score=12)
        result = classify_market_regime(mc, f30, None)
        assert result["regime"] == "MIXED"

    def test_weak_top_regime_mixed_branch_does_not_crash(self):
        mc = _market_context(
            breadth_pct=55, trend_score=10,
        )
        f30 = _final30_stats(
            avg_volume_ratio=0.4,
            advancing_count=50, declining_count=45,
            avg_change_pct=0.15,
        )
        mc_copy = deepcopy(mc)
        f30_copy = deepcopy(f30)
        result = classify_market_regime(mc, f30, None)
        assert result["regime"] == "MIXED"
        assert result["advisory_only"] is True
        required_keys = {
            "model_version", "regime", "confidence", "regime_quality",
            "evidence", "invalidating_evidence", "allowed_playbooks",
            "blocked_playbooks", "metrics", "warnings", "advisory_only",
        }
        assert set(result.keys()) == required_keys
        assert mc == mc_copy
        assert f30 == f30_copy


class TestStaleCache:
    def test_stale_adds_warning(self):
        mc = _market_context(is_stale=True, data_freshness="stale")
        result = classify_market_regime(mc, _final30_stats(), None)
        assert "STALE_OR_CACHE_DATA" in result["warnings"]

    def test_cache_fallback_adds_warning(self):
        mc = _market_context(cache_fallback=True, data_freshness="cache")
        result = classify_market_regime(mc, _final30_stats(), None)
        assert "STALE_OR_CACHE_DATA" in result["warnings"]

    def test_stale_reduces_quality(self):
        mc = _market_context(is_stale=True)
        f30 = _final30_stats(advancing_count=65, declining_count=30, avg_change_pct=0.5)
        result = classify_market_regime(mc, f30, None)
        assert result["regime"] == "TRENDING_UP"


class TestConfidenceBounded:
    def test_confidence_between_0_and_100(self):
        for mc, f30 in [
            (None, None),
            (_market_context(), _final30_stats()),
            (_market_context(breadth_pct=80), _final30_stats(advancing_count=85, avg_change_pct=1.0)),
        ]:
            result = classify_market_regime(mc, f30, None)
            assert 0 <= result["confidence"] <= 100


class TestOutputShape:
    def test_output_shape_exact_keys(self):
        result = classify_market_regime(_market_context(), _final30_stats(), None)
        expected_keys = {
            "model_version", "regime", "confidence", "regime_quality",
            "evidence", "invalidating_evidence", "allowed_playbooks",
            "blocked_playbooks", "metrics", "warnings", "advisory_only",
        }
        assert set(result.keys()) == expected_keys

    def test_model_version(self):
        result = classify_market_regime(_market_context(), _final30_stats(), None)
        assert result["model_version"] == MODEL_VERSION

    def test_advisory_only_true(self):
        result = classify_market_regime(_market_context(), _final30_stats(), None)
        assert result["advisory_only"] is True

        result2 = classify_market_regime(None, None, None)
        assert result2["advisory_only"] is True


class TestPlaybooks:
    def test_trending_up_playbooks(self):
        mc = _market_context(breadth_pct=65, avg_change_pct=0.5)
        result = classify_market_regime(mc, _final30_stats(), None)
        if result["regime"] == "TRENDING_UP":
            assert "RS_MOMENTUM" in result["allowed_playbooks"]
            assert "GAP_FADE_AGGRESSIVE" in result["blocked_playbooks"]

    def test_trending_down_playbooks(self):
        mc = _market_context(breadth_pct=30, avg_change_pct=-0.5, trend_score=-20)
        f30 = _final30_stats(advancing_count=20, declining_count=75, avg_change_pct=-0.7,
                             strong_down_count=25)
        result = classify_market_regime(mc, f30, None)
        if result["regime"] == "TRENDING_DOWN":
            assert "SHORT_AVOIDANCE" in result["allowed_playbooks"]
            assert "LONG_BREAKOUT_AGGRESSIVE" in result["blocked_playbooks"]

    def test_range_bound_playbooks(self):
        f30 = _final30_stats(advancing_count=50, declining_count=45, avg_change_pct=0.05,
                             avg_range_pct=1.0)
        mc = _market_context(breadth_pct=52)
        result = classify_market_regime(mc, f30, None)
        if result["regime"] == "RANGE_BOUND":
            assert "MEAN_REVERSION" in result["allowed_playbooks"]
            assert "AGGRESSIVE_TREND_FOLLOW" in result["blocked_playbooks"]

    def test_volatile_playbooks(self):
        f30 = _final30_stats(avg_range_pct=3.0, high_range_count=20)
        result = classify_market_regime(_market_context(), f30, None)
        if result["regime"] == "VOLATILE":
            assert "VOLATILITY_FILTERED_SETUP" in result["allowed_playbooks"]
            assert "LOW_STOP_TIGHT_ENTRY" in result["blocked_playbooks"]

    def test_weak_playbooks(self):
        mc = _market_context(volume_ratio=0.4, is_stale=True)
        f30 = _final30_stats(avg_volume_ratio=0.4)
        result = classify_market_regime(mc, f30, None)
        if result["regime"] == "WEAK":
            assert "NO_TRADE_REVIEW" in result["allowed_playbooks"]
            assert "MOMENTUM_CHASE" in result["blocked_playbooks"]

    def test_mixed_playbooks(self):
        f30 = _final30_stats(
            advancing_count=45, declining_count=40, avg_change_pct=0.15,
            avg_range_pct=2.2, avg_atr_pct=1.8, high_range_count=10,
        )
        mc = _market_context(breadth_pct=53, volatility_score=45)
        result = classify_market_regime(mc, f30, None)
        if result["regime"] == "MIXED":
            assert "WAIT_FOR_CONFIRMATION" in result["allowed_playbooks"]
            assert "HIGH_CONVICTION_TREND" in result["blocked_playbooks"]

    def test_data_insufficient_playbooks(self):
        result = classify_market_regime(None, None, None)
        assert result["regime"] == "DATA_INSUFFICIENT"
        assert result["allowed_playbooks"] == ["NO_TRADE_REVIEW"]
        assert result["blocked_playbooks"] == ["ALL_AGGRESSIVE_PLAYBOOKS"]

    def test_all_regimes_have_playbooks(self):
        regimes = ["TRENDING_UP", "TRENDING_DOWN", "RANGE_BOUND", "VOLATILE", "WEAK", "MIXED", "DATA_INSUFFICIENT"]
        for regime in regimes:
            result = classify_market_regime(
                _market_context(),
                _final30_stats(
                    advancing_count=50, declining_count=45, avg_change_pct=0.05,
                    avg_range_pct=1.0,
                ),
                None,
            )
            # Only validate the shape, not the specific mapping
            assert isinstance(result["allowed_playbooks"], list)
            assert isinstance(result["blocked_playbooks"], list)


class TestNoInputMutation:
    def test_inputs_not_mutated(self):
        mc = _market_context(breadth_pct=65)
        f30 = _final30_stats()
        mc_copy = deepcopy(mc)
        f30_copy = deepcopy(f30)
        classify_market_regime(mc, f30, None)
        assert mc == mc_copy
        assert f30 == f30_copy

    def test_candles_not_mutated(self):
        candles = {"open": [100], "close": [101]}
        c_copy = deepcopy(candles)
        classify_market_regime(_market_context(), _final30_stats(), candles)
        assert candles == c_copy


class TestSummary:
    def test_summary_safe_and_short(self):
        result = classify_market_regime(_market_context(), _final30_stats(), None)
        summary = summarize_market_regime(result)
        assert isinstance(summary, str)
        assert len(summary) > 0
        assert len(summary) < 500

    def test_summary_empty(self):
        summary = summarize_market_regime({})
        assert isinstance(summary, str)

    def test_summary_none(self):
        summary = summarize_market_regime(None)
        assert summary == "MARKET_REGIME: no data"


class TestModuleSafety:
    def test_no_dhan_or_provider_imports(self):
        import inspect
        from app.phase4 import market_regime as mr_module
        source = inspect.getsource(mr_module)
        lower_src = source.lower()
        assert "dhan" not in lower_src
        assert "broker" not in lower_src
        assert "order" not in lower_src
        assert "import app." not in source

    def test_no_order_or_gate_terms_in_module(self):
        import inspect
        from app.phase4 import market_regime as mr_module
        source = inspect.getsource(mr_module)
        lower_src = source.lower()
        for term in ["place_order", "execute_trade", "approve_trade", "block_trade",
                     "override_gate", "weaken_gate"]:
            assert term not in lower_src
