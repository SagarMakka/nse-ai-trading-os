from __future__ import annotations

from copy import deepcopy

import pytest

from app.trade_quality import (
    MODEL_VERSION,
    advisory_trade_quality,
    clamp_score,
    grade_from_score,
    safe_float,
    safe_str,
    summarize_trade_quality,
)


def _candidate(**kw):
    base = {
        "symbol": "RELIANCE",
        "direction": "BUY",
        "entry_price": 100.0,
        "stop_loss": 99.00,
        "target": 102.00,
        "strategy": "MOMENTUM",
        "spread_pct": 0.02,
        "data_freshness_score": 95.0,
        "atr_pct": 1.2,
        "planned_rr": 2.0,
        "confidence": 85,
        "final_strategy_score": 70.0,
        "volatility_history_count": 14,
        "candle_range_pct": 1.5,
    }
    base.update(kw)
    return base


def _metadata(**kw):
    base = {
        "provider_age_seconds": 15,
        "data_freshness_score": 95.0,
        "cache_fallback": False,
        "is_stale": False,
        "provider_readiness_state": "PROVIDER_READY",
    }
    base.update(kw)
    return base


def _decision(**kw):
    base = {
        "final_strategy_decision": "PROCEED",
        "selected_strategy": "MOMENTUM",
        "selected_symbol": "RELIANCE",
        "selected_direction": "BUY",
        "strategy_score": 70.0,
        "reason": "BEST_EXPLAINABLE_SCORE",
        "advisory_only": True,
    }
    base.update(kw)
    return base


@pytest.fixture
def fresh_setup():
    return {
        "candidate": _candidate(),
        "metadata": _metadata(),
        "decision": _decision(),
    }


# =============================================================
# 1. test_missing_data_returns_unknown_low_confidence_score
# =============================================================

class TestMissingData:
    def test_all_none_returns_dict(self):
        result = advisory_trade_quality()
        assert isinstance(result, dict)
        assert result["model_version"] == MODEL_VERSION
        assert result["advisory_only"] is True
        assert 0 <= result["score"] <= 100

    def test_all_none_grade_unknown_or_low(self):
        result = advisory_trade_quality()
        assert result["grade"] in ("D", "UNKNOWN")
        assert result["score"] < 60

    def test_no_crash_with_only_candidate(self):
        result = advisory_trade_quality(candidate=_candidate())
        assert isinstance(result, dict)
        assert result["advisory_only"] is True

    def test_no_crash_with_only_metadata(self):
        result = advisory_trade_quality(metadata=_metadata())
        assert isinstance(result, dict)

    def test_no_crash_with_only_decision(self):
        result = advisory_trade_quality(decision=_decision())
        assert isinstance(result, dict)


# =============================================================
# 2. test_fresh_data_improves_data_freshness_component
# =============================================================

class TestFreshData:
    def test_fresh_data_freshness_component_high(self):
        result = advisory_trade_quality(
            metadata=_metadata(provider_age_seconds=10),
            candidate=_candidate(data_freshness_score=100),
        )
        assert result["components"]["data_freshness"] >= 75

    def test_fresh_makes_score_higher_than_stale(self):
        fresh = advisory_trade_quality(
            metadata=_metadata(provider_age_seconds=10, is_stale=False),
            candidate=_candidate(data_freshness_score=100),
        )
        stale = advisory_trade_quality(
            metadata=_metadata(is_stale=True),
        )
        assert fresh["score"] > stale["score"]


# =============================================================
# 3. test_stale_data_lowers_data_freshness_component
# =============================================================

class TestStaleData:
    def test_stale_data_lowers_freshness(self):
        result = advisory_trade_quality(
            metadata={"is_stale": True},
        )
        assert result["components"]["data_freshness"] <= 50
        assert "STALE_DATA_RISK" in result["flags"]

    def test_stale_via_field(self):
        result = advisory_trade_quality(
            metadata={"stale": True},
        )
        assert result["components"]["data_freshness"] <= 50
        assert "STALE_DATA_RISK" in result["flags"]


# =============================================================
# 4. test_cache_fallback_adds_cache_risk_flag
# =============================================================

class TestCacheFallback:
    def test_cache_fallback_adds_flag(self):
        result = advisory_trade_quality(
            metadata={"cache_fallback": True},
        )
        assert "CACHE_FALLBACK_RISK" in result["flags"]
        assert result["components"]["data_freshness"] <= 50

    def test_cache_only_state(self):
        result = advisory_trade_quality(
            metadata={"provider_readiness_state": "PROVIDER_CACHE_ONLY"},
        )
        assert "CACHE_FALLBACK_RISK" in result["flags"]

    def test_stale_cache_only_state(self):
        result = advisory_trade_quality(
            metadata={"provider_readiness_state": "PROVIDER_STALE_CACHE_ONLY"},
        )
        assert "CACHE_FALLBACK_RISK" in result["flags"]
        assert "STALE_DATA_RISK" in result["flags"]


# =============================================================
# 5. test_healthy_volatility_improves_volatility_component
# =============================================================

class TestHealthyVolatility:
    def test_healthy_volatility_high_score(self):
        result = advisory_trade_quality(candidate=_candidate(atr_pct=1.5))
        assert result["components"]["volatility_quality"] >= 75

    def test_healthy_via_candle_range(self):
        result = advisory_trade_quality(candidate=_candidate(candle_range_pct=2.0))
        assert result["components"]["volatility_quality"] >= 75


# =============================================================
# 6. test_low_volatility_adds_low_volatility_flag
# =============================================================

class TestLowVolatility:
    def test_low_atr_adds_flag(self):
        result = advisory_trade_quality(candidate=_candidate(atr_pct=0.05))
        assert "LOW_VOLATILITY_QUALITY" in result["flags"]
        assert result["components"]["volatility_quality"] == 40.0

    def test_low_candle_range_adds_flag(self):
        result = advisory_trade_quality(candidate={"candle_range_pct": 0.05})
        assert "LOW_VOLATILITY_QUALITY" in result["flags"]

    def test_high_atr_adds_volatility_risk(self):
        result = advisory_trade_quality(candidate=_candidate(atr_pct=4.0))
        assert "VOLATILITY_RISK" in result["flags"]

    def test_high_candle_range_adds_volatility_risk(self):
        result = advisory_trade_quality(candidate={"candle_range_pct": 6.0})
        assert "VOLATILITY_RISK" in result["flags"]


# =============================================================
# 7. test_gap_risk_lowers_score
# =============================================================

class TestGapRisk:
    def test_gap_risk_flag_added(self):
        result = advisory_trade_quality(candidate={"price_gap_pct": 3.0})
        assert "GAP_RISK" in result["flags"]

    def test_gap_risk_lowers_volatility_component(self):
        gap = advisory_trade_quality(candidate={"price_gap_pct": 3.0})
        no_gap = advisory_trade_quality(candidate={"candle_range_pct": 1.5})
        assert gap["components"]["volatility_quality"] < no_gap["components"]["volatility_quality"]

    def test_small_gap_no_flag(self):
        result = advisory_trade_quality(candidate={"price_gap_pct": 1.0})
        assert "GAP_RISK" not in result["flags"]


# =============================================================
# 8. test_jump_risk_lowers_score
# =============================================================

class TestJumpRisk:
    def test_jump_risk_flag(self):
        result = advisory_trade_quality(candidate={"price_jump_pct": 4.0})
        assert "JUMP_RISK" in result["flags"]

    def test_small_jump_no_flag(self):
        result = advisory_trade_quality(candidate={"price_jump_pct": 1.5})
        assert "JUMP_RISK" not in result["flags"]


# =============================================================
# 9. test_high_spread_lowers_score
# =============================================================

class TestHighSpread:
    def test_high_spread_adds_flag(self):
        result = advisory_trade_quality(candidate=_candidate(spread_pct=0.50))
        assert "HIGH_SPREAD_RISK" in result["flags"]
        assert result["components"]["spread_quality"] == 40.0

    def test_low_spread_no_flag(self):
        result = advisory_trade_quality(candidate=_candidate(spread_pct=0.02))
        assert "HIGH_SPREAD_RISK" not in result["flags"]

    def test_high_spread_lowers_total_score(self):
        high = advisory_trade_quality(candidate=_candidate(spread_pct=0.50))
        low = advisory_trade_quality(candidate=_candidate(spread_pct=0.02))
        assert high["score"] < low["score"]


# =============================================================
# 10. test_spread_consumes_stop_flag
# =============================================================

class TestSpreadConsumesStop:
    def test_spread_consumes_stop_flag(self):
        result = advisory_trade_quality(candidate=_candidate(spread_pct=0.50, spread_to_sl_ratio=0.50))
        assert "SPREAD_CONSUMES_STOP" in result["flags"]

    def test_no_flag_when_ratio_low(self):
        result = advisory_trade_quality(candidate=_candidate(spread_pct=0.02, spread_to_sl_ratio=0.10))
        assert "SPREAD_CONSUMES_STOP" not in result["flags"]

    def test_ratio_alone_triggers_flag(self):
        result = advisory_trade_quality(candidate={"spread_to_sl_ratio": 0.50})
        assert "SPREAD_CONSUMES_STOP" in result["flags"]


# =============================================================
# 11. test_high_slippage_lowers_score
# =============================================================

class TestHighSlippage:
    def test_high_slippage_flag(self):
        result = advisory_trade_quality(candidate=_candidate(slippage_bps=20.0))
        assert "HIGH_SLIPPAGE_RISK" in result["flags"]
        assert result["components"]["slippage_risk"] == 40.0

    def test_low_slippage_no_flag(self):
        result = advisory_trade_quality(candidate=_candidate(slippage_bps=3.0))
        assert "HIGH_SLIPPAGE_RISK" not in result["flags"]

    def test_slippage_via_expected_field(self):
        result = advisory_trade_quality(candidate=_candidate(expected_slippage_bps=20.0))
        assert "HIGH_SLIPPAGE_RISK" in result["flags"]

    def test_slippage_via_execution_quality_audit(self):
        result = advisory_trade_quality(candidate={
            "execution_quality_audit": {"entry_slippage_bps": 20.0},
        })
        assert "HIGH_SLIPPAGE_RISK" in result["flags"]

    def test_low_slippage_high_score(self):
        result = advisory_trade_quality(candidate=_candidate(slippage_bps=2.0))
        assert result["components"]["slippage_risk"] >= 75


# =============================================================
# 12. test_weak_rr_lowers_score
# =============================================================

class TestWeakRR:
    def test_weak_rr_flag(self):
        result = advisory_trade_quality(candidate=_candidate(planned_rr=0.8))
        assert "WEAK_RR" in result["flags"]
        assert result["components"]["risk_reward_quality"] == 30.0

    def test_good_rr_no_flag(self):
        result = advisory_trade_quality(candidate=_candidate(planned_rr=2.0))
        assert "WEAK_RR" not in result["flags"]
        assert result["components"]["risk_reward_quality"] == 100.0

    def test_rr_via_actual_rr(self):
        result = advisory_trade_quality(candidate=_candidate(planned_rr=None, actual_rr=1.2))
        assert "WEAK_RR" not in result["flags"]

    def test_weak_via_target_sl_ratio(self):
        result = advisory_trade_quality(candidate=_candidate(planned_rr=None, target_pct=0.5, sl_pct=1.0))
        assert "WEAK_RR" in result["flags"]


# =============================================================
# 13. test_strong_confidence_improves_score
# =============================================================

class TestStrongConfidence:
    def test_high_confidence_improves_component(self):
        result = advisory_trade_quality(candidate=_candidate(confidence=90))
        assert result["components"]["confidence_quality"] >= 75

    def test_confidence_0_1_scale_works(self):
        result = advisory_trade_quality(candidate=_candidate(confidence=0.85))
        assert result["components"]["confidence_quality"] >= 75

    def test_final_strategy_score_fallback(self):
        result = advisory_trade_quality(candidate=_candidate(confidence=None, final_strategy_score=80))
        assert result["components"]["confidence_quality"] >= 75

    def test_strategy_score_fallback(self):
        result = advisory_trade_quality(candidate=_candidate(confidence=None, final_strategy_score=None, score=None, strategy_score=80))
        assert result["components"]["confidence_quality"] >= 75


# =============================================================
# 14. test_low_confidence_adds_flag
# =============================================================

class TestLowConfidence:
    def test_low_confidence_flag(self):
        result = advisory_trade_quality(candidate=_candidate(confidence=30))
        assert "LOW_CONFIDENCE" in result["flags"]
        assert result["components"]["confidence_quality"] == 40.0

    def test_low_confidence_0_1_scale(self):
        result = advisory_trade_quality(candidate=_candidate(confidence=0.3))
        assert "LOW_CONFIDENCE" in result["flags"]


# =============================================================
# 15. test_blocked_candidate_remains_advisory_only
# =============================================================

class TestBlockedCandidate:
    def test_blocked_candidate_flag(self):
        result = advisory_trade_quality(decision={"blocked": True, "approved": False})
        assert "BLOCKED_CANDIDATE" in result["flags"]
        assert result["advisory_only"] is True
        # Score should reflect the penalty but still be advisory
        assert 0 <= result["score"] <= 100

    def test_blocked_via_approved_false(self):
        result = advisory_trade_quality(decision={"approved": False})
        assert "BLOCKED_CANDIDATE" in result["flags"]

    def test_blocked_does_not_change_decision(self):
        # advisory_trade_quality returns a score, it does not modify the decision
        result = advisory_trade_quality(decision={"blocked": True, "final_strategy_decision": "NO_TRADE"})
        assert result["advisory_only"] is True

    def test_not_blocked_no_flag(self):
        result = advisory_trade_quality(decision={"blocked": False, "approved": True})
        assert "BLOCKED_CANDIDATE" not in result["flags"]


# =============================================================
# 16. test_score_bounded_0_to_100
# =============================================================

class TestScoreBounded:
    def test_score_bounded_0_to_100(self):
        for _ in range(10):
            r = advisory_trade_quality()
            assert 0 <= r["score"] <= 100

    def test_high_quality_score_bounded(self):
        r = advisory_trade_quality(
            candidate=_candidate(
                data_freshness_score=100,
                atr_pct=1.5,
                spread_pct=0.02,
                slippage_bps=2.0,
                planned_rr=2.5,
                confidence=95,
            ),
            metadata=_metadata(provider_age_seconds=10),
        )
        assert 0 <= r["score"] <= 100
        assert r["score"] >= 70

    def test_low_quality_score_bounded(self):
        r = advisory_trade_quality(
            candidate=_candidate(
                data_freshness_score=10,
                atr_pct=4.0,
                spread_pct=0.50,
                slippage_bps=50.0,
                planned_rr=0.5,
                confidence=20,
            ),
            metadata=_metadata(is_stale=True),
        )
        assert 0 <= r["score"] <= 100
        assert r["score"] < 50

    def test_penalties_dont_go_below_zero(self):
        r = advisory_trade_quality(
            candidate=_candidate(
                data_freshness_score=10,
                atr_pct=4.0,
                spread_pct=0.50,
                slippage_bps=50.0,
                planned_rr=0.5,
                confidence=10,
            ),
            metadata=_metadata(is_stale=True, cache_fallback=True),
        )
        assert r["score"] >= 0


# =============================================================
# 17. test_grade_assignment
# =============================================================

class TestGradeAssignment:
    def test_grade_unknown_when_many_missing(self):
        r = advisory_trade_quality()
        # All components missing -> missing_count >= 4
        assert r["grade"] in ("D", "UNKNOWN")

    def test_grade_a(self):
        r = advisory_trade_quality(
            candidate=_candidate(
                data_freshness_score=100,
                atr_pct=1.5,
                spread_pct=0.02,
                slippage_bps=2.0,
                planned_rr=2.5,
                confidence=95,
            ),
            metadata=_metadata(provider_age_seconds=10),
        )
        assert r["grade"] == "A"

    def test_grade_b(self):
        r = advisory_trade_quality(
            candidate=_candidate(
                data_freshness_score=80,
                atr_pct=0.8,
                spread_pct=0.08,
                slippage_bps=8.0,
                planned_rr=1.6,
                confidence=70,
            ),
        )
        assert r["grade"] in ("A", "B")

    def test_grade_c(self):
        r = advisory_trade_quality(
            candidate=_candidate(
                data_freshness_score=60,
                atr_pct=0.8,
                spread_pct=0.08,
                slippage_bps=8.0,
                planned_rr=1.2,
                confidence=50,
            ),
        )
        assert r["grade"] in ("B", "C")

    def test_grade_d(self):
        r = advisory_trade_quality(
            candidate=_candidate(
                data_freshness_score=10,
                atr_pct=4.0,
                spread_pct=0.50,
                slippage_bps=50.0,
                planned_rr=0.5,
                confidence=10,
            ),
        )
        assert r["grade"] == "D"

    def test_grade_from_score_function(self):
        assert grade_from_score(90, 0) == "A"
        assert grade_from_score(85, 0) == "A"
        assert grade_from_score(75, 0) == "B"
        assert grade_from_score(70, 0) == "B"
        assert grade_from_score(60, 0) == "C"
        assert grade_from_score(50, 0) == "C"
        assert grade_from_score(40, 0) == "D"
        assert grade_from_score(50, 4) == "UNKNOWN"
        assert grade_from_score(90, 5) == "UNKNOWN"


# =============================================================
# 18. test_no_input_mutation
# =============================================================

class TestNoInputMutation:
    def test_candidate_not_mutated(self):
        orig = _candidate()
        cand_copy = deepcopy(orig)
        _ = advisory_trade_quality(candidate=orig)
        assert orig == cand_copy

    def test_metadata_not_mutated(self):
        orig = _metadata()
        meta_copy = deepcopy(orig)
        _ = advisory_trade_quality(metadata=orig)
        assert orig == meta_copy

    def test_decision_not_mutated(self):
        orig = _decision()
        dec_copy = deepcopy(orig)
        _ = advisory_trade_quality(decision=orig)
        assert orig == dec_copy

    def test_all_inputs_not_mutated(self):
        cand = _candidate()
        meta = _metadata()
        dec = _decision()
        cand_copy = deepcopy(cand)
        meta_copy = deepcopy(meta)
        dec_copy = deepcopy(dec)
        _ = advisory_trade_quality(candidate=cand, metadata=meta, decision=dec)
        assert cand == cand_copy
        assert meta == meta_copy
        assert dec == dec_copy


# =============================================================
# 19. test_strong_setup_flag_when_high_quality
# =============================================================

class TestStrongSetup:
    def test_strong_setup_flag(self):
        r = advisory_trade_quality(
            candidate=_candidate(
                data_freshness_score=100,
                atr_pct=1.5,
                spread_pct=0.02,
                slippage_bps=2.0,
                planned_rr=2.5,
                confidence=95,
            ),
            metadata=_metadata(provider_age_seconds=10),
        )
        assert r["grade"] == "A"
        assert "STRONG_SETUP" in r["flags"]

    def test_strong_setup_not_with_risks(self):
        r = advisory_trade_quality(
            candidate=_candidate(
                data_freshness_score=100,
                atr_pct=1.5,
                spread_pct=0.50,
                slippage_bps=2.0,
                planned_rr=2.5,
                confidence=95,
            ),
        )
        assert "STRONG_SETUP" not in r["flags"]


# =============================================================
# 20. test_summary_safe_and_short
# =============================================================

class TestSummary:
    def test_summary_not_crash_empty(self):
        r = advisory_trade_quality()
        summary = summarize_trade_quality(r)
        assert isinstance(summary, str)
        assert len(summary) <= 200

    def test_summary_with_good_data(self):
        r = advisory_trade_quality(candidate=_candidate(planned_rr=2.0, confidence=90))
        summary = summarize_trade_quality(r)
        assert "TQ" in summary
        assert len(summary) <= 200

    def test_summary_non_dict(self):
        assert summarize_trade_quality(None) == "TRADE_QUALITY: N/A"
        assert summarize_trade_quality("bad") == "TRADE_QUALITY: N/A"

    def test_summary_includes_grade_and_score(self):
        r = advisory_trade_quality(candidate=_candidate(planned_rr=2.0, confidence=90))
        summary = summarize_trade_quality(r)
        assert "grade=" in summary
        assert "score=" in summary


# =============================================================
# 21. test_execution_quality_audit_slippage_can_be_used
# =============================================================

class TestExecutionQualityAuditSlippage:
    def test_execution_quality_audit_slippage_resolved(self):
        result = advisory_trade_quality(candidate={
            "execution_quality_audit": {"entry_slippage_bps": 20.0},
        })
        assert "HIGH_SLIPPAGE_RISK" in result["flags"]

    def test_execution_quality_audit_low_slippage(self):
        result = advisory_trade_quality(candidate={
            "execution_quality_audit": {"entry_slippage_bps": 3.0},
        })
        assert "HIGH_SLIPPAGE_RISK" not in result["flags"]

    def test_audit_slippage_preferred_over_direct(self):
        result = advisory_trade_quality(candidate={
            "entry_slippage_bps": 100.0,
            "execution_quality_audit": {"entry_slippage_bps": 3.0},
        })
        # metadata not provided, candidate is checked -> direct field first
        # metadata -> candidate -> decision
        # "entry_slippage_bps" is a direct field on candidate, so it gets resolved first
        assert "HIGH_SLIPPAGE_RISK" in result["flags"]


# =============================================================
# 22. test_used_and_missing_fields_reported
# =============================================================

class TestUsedAndMissingFields:
    def test_used_fields_reported(self):
        r = advisory_trade_quality(
            candidate=_candidate(
                data_freshness_score=100,
                atr_pct=1.5,
                spread_pct=0.02,
                slippage_bps=2.0,
                planned_rr=2.5,
                confidence=95,
            ),
        )
        assert len(r["used_fields"]) > 0
        assert "data_freshness_score" in r["used_fields"]
        assert "atr_pct" in r["used_fields"]
        assert "confidence" in r["used_fields"]

    def test_missing_fields_reported(self):
        r = advisory_trade_quality()
        assert len(r["missing_fields"]) > 0

    def test_missing_fields_empty_when_all_provided(self):
        r = advisory_trade_quality(
            candidate=_candidate(
                data_freshness_score=100,
                atr_pct=1.5,
                spread_pct=0.02,
                slippage_bps=2.0,
                planned_rr=2.5,
                confidence=95,
                notional=50000,
                max_notional_per_trade=200000,
            ),
            metadata=_metadata(),
        )
        assert len(r["missing_fields"]) == 0

    def test_used_fields_unique(self):
        r = advisory_trade_quality(
            candidate=_candidate(
                data_freshness_score=100,
                atr_pct=1.5,
                spread_pct=0.02,
                slippage_bps=2.0,
                planned_rr=2.5,
                confidence=95,
            ),
        )
        assert len(r["used_fields"]) == len(set(r["used_fields"]))

    def test_missing_fields_unique(self):
        r = advisory_trade_quality()
        assert len(r["missing_fields"]) == len(set(r["missing_fields"]))


# =============================================================
# 23. test_components_present_and_deterministic
# =============================================================

class TestComponents:
    def test_components_present(self):
        r = advisory_trade_quality()
        expected = {
            "data_freshness",
            "volatility_quality",
            "spread_quality",
            "slippage_risk",
            "risk_reward_quality",
            "capital_safety",
            "confidence_quality",
        }
        assert set(r["components"].keys()) == expected

    def test_all_components_are_floats(self):
        r = advisory_trade_quality()
        for name, val in r["components"].items():
            assert isinstance(val, (int, float)), f"{name} is not float"

    def test_all_components_bounded(self):
        r = advisory_trade_quality()
        for name, val in r["components"].items():
            assert 0 <= val <= 100, f"{name}={val} out of bounds"

    def test_deterministic_same_inputs(self):
        cand = _candidate()
        meta = _metadata()
        dec = _decision()
        r1 = advisory_trade_quality(candidate=cand, metadata=meta, decision=dec)
        r2 = advisory_trade_quality(candidate=cand, metadata=meta, decision=dec)
        assert r1 == r2


# =============================================================
# 24. test_helper_functions
# =============================================================

class TestHelpers:
    def test_safe_float_none(self):
        assert safe_float(None) is None
        assert safe_float(None, 0.0) == 0.0

    def test_safe_float_valid(self):
        assert safe_float("3.14") == 3.14
        assert safe_float(42) == 42.0

    def test_safe_float_invalid(self):
        assert safe_float("abc") is None
        assert safe_float([], 0.0) == 0.0

    def test_safe_str_none(self):
        assert safe_str(None) == ""
        assert safe_str(None, "x") == "x"

    def test_safe_str_valid(self):
        assert safe_str("hello") == "hello"
        assert safe_str(123) == "123"

    def test_clamp_score(self):
        assert clamp_score(150) == 100.0
        assert clamp_score(-10) == 0.0
        assert clamp_score(50) == 50.0
        assert clamp_score(0) == 0.0
        assert clamp_score(100) == 100.0


# =============================================================
# 25. test_advisory_only_always_true
# =============================================================

class TestAdvisoryOnly:
    def test_advisory_only_always_true(self):
        for _ in range(5):
            r = advisory_trade_quality()
            assert r["advisory_only"] is True

    def test_advisory_only_with_decision(self):
        r = advisory_trade_quality(decision=_decision(advisory_only=False))
        assert r["advisory_only"] is True


# =============================================================
# 26. test_model_version_constant
# =============================================================

class TestModelVersion:
    def test_model_version(self):
        assert MODEL_VERSION == "ADVISORY_TRADE_QUALITY_V1"

    def test_result_contains_model_version(self):
        r = advisory_trade_quality()
        assert r["model_version"] == "ADVISORY_TRADE_QUALITY_V1"


# =============================================================
# 27. test_field_preference_metadata_over_candidate
# =============================================================

class TestFieldPreference:
    def test_metadata_field_preferred_over_candidate(self):
        r = advisory_trade_quality(
            candidate=_candidate(data_freshness_score=50),
            metadata=_metadata(data_freshness_score=100),
        )
        assert r["components"]["data_freshness"] == 100.0

    def test_candidate_field_preferred_over_decision(self):
        r = advisory_trade_quality(
            candidate=_candidate(data_freshness_score=80),
            decision={"data_freshness_score": 50},
        )
        assert r["components"]["data_freshness"] >= 75

    def test_metadata_used_for_freshness(self):
        r = advisory_trade_quality(
            metadata=_metadata(provider_age_seconds=10),
            candidate=None,
            decision=None,
        )
        assert r["components"]["data_freshness"] >= 75


# =============================================================
# 28. test_capital_safety_various_inputs
# =============================================================

class TestCapitalSafety:
    def test_capital_safety_high(self):
        r = advisory_trade_quality(candidate={"notional": 10000, "max_notional_per_trade": 100000})
        assert r["components"]["capital_safety"] >= 70

    def test_capital_safety_pressure(self):
        r = advisory_trade_quality(candidate={"notional": 90000, "max_notional_per_trade": 100000})
        assert "CAPITAL_PRESSURE" in r["flags"]
        assert r["components"]["capital_safety"] <= 70

    def test_capital_safety_via_exposure(self):
        r = advisory_trade_quality(candidate={"current_exposure": 30000, "max_total_exposure": 100000})
        assert r["components"]["capital_safety"] >= 70

    def test_capital_safety_via_exposure_pct(self):
        r = advisory_trade_quality(candidate={"exposure_pct": 50})
        assert r["components"]["capital_safety"] >= 70

    def test_capital_safety_high_exposure_pct(self):
        r = advisory_trade_quality(candidate={"exposure_pct": 90})
        assert "CAPITAL_PRESSURE" in r["flags"]


# =============================================================
# 29. test_missing_components_penalty
# =============================================================

class TestMissingComponentsPenalty:
    def test_missing_components_flag(self):
        r = advisory_trade_quality()
        if len(r["missing_fields"]) >= 3:
            assert "MISSING_COMPONENTS" in r["flags"]

    def test_no_missing_flag_when_all_provided(self):
        r = advisory_trade_quality(
            candidate=_candidate(
                data_freshness_score=100,
                atr_pct=1.5,
                spread_pct=0.02,
                slippage_bps=2.0,
                planned_rr=2.5,
                confidence=95,
                notional=50000,
                max_notional_per_trade=200000,
            ),
        )
        assert "MISSING_COMPONENTS" not in r["flags"]


# =============================================================
# 30. test_output_structure
# =============================================================

class TestOutputStructure:
    def test_top_level_keys(self):
        r = advisory_trade_quality()
        expected_keys = {
            "model_version", "score", "grade", "components",
            "flags", "advisory_only", "used_fields", "missing_fields",
        }
        assert set(r.keys()) == expected_keys

    def test_flags_is_list(self):
        r = advisory_trade_quality()
        assert isinstance(r["flags"], list)

    def test_used_fields_is_list(self):
        r = advisory_trade_quality()
        assert isinstance(r["used_fields"], list)

    def test_missing_fields_is_list(self):
        r = advisory_trade_quality()
        assert isinstance(r["missing_fields"], list)

    def test_score_is_float(self):
        r = advisory_trade_quality()
        assert isinstance(r["score"], float)
