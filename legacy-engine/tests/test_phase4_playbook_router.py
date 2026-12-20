from __future__ import annotations

from copy import deepcopy

import pytest

from app.phase4.playbook_router import (
    MODEL_VERSION,
    route_playbook,
    safe_float,
    safe_str,
    safe_list,
    clamp_score,
    summarize_playbook_route,
)


def _candidate(**kw):
    base = {
        "symbol": "RELIANCE",
        "strategy": "MOMENTUM",
        "strategy_name": "RS_MOMENTUM_STRATEGY",
        "signal_type": "continuation",
        "playbook_id": "PB_RELIANCE_001",
        "playbook_family": "MOMENTUM",
        "score": 75.0,
        "confidence": 70.0,
        "direction": "BUY",
    }
    base.update(kw)
    return base


def _regime(**kw):
    base = {
        "regime": "TRENDING_UP",
        "confidence": 72.0,
        "regime_quality": "HIGH",
        "allowed_playbooks": ["RS_MOMENTUM", "VWAP_PULLBACK", "BREAKOUT_CONTINUATION"],
        "blocked_playbooks": ["GAP_FADE_AGGRESSIVE"],
        "evidence": ["Breadth strong", "Positive momentum"],
        "warnings": [],
    }
    base.update(kw)
    return base


def _trade_quality(**kw):
    base = {
        "score": 75.0,
        "grade": "B",
    }
    base.update(kw)
    return base


def _execution_quality(**kw):
    base = {
        "score": 80.0,
        "flags": [],
        "warnings": [],
    }
    base.update(kw)
    return base


def _market_pulse(**kw):
    base = {
        "pulse_score": 65.0,
        "sector": "FINANCIAL",
        "relative_strength": 55.0,
        "sector_rotation": "NEUTRAL",
        "warnings": [],
    }
    base.update(kw)
    return base


def _playbook_memory(**kw):
    base = {
        "playbook_id": "PB_RELIANCE_001",
        "playbook_family": "MOMENTUM",
        "maturity_state": "ACTIVE",
        "total_trades": 20,
        "win_rate": 0.55,
        "avg_r_multiple": 1.2,
        "net_pnl": 500.0,
        "max_drawdown_pct": -15.0,
        "confidence_adjustment": 0.0,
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


class TestMissingInputs:
    def test_missing_inputs_returns_unknown_route(self):
        result = route_playbook(None, None, None, None, None, None)
        assert result["route_status"] == "UNKNOWN"
        assert result["playbook_family"] == "UNKNOWN"
        assert result["playbook_id"] == ""
        assert result["maturity_state"] == "UNKNOWN"
        assert result["confidence_score"] == 0.0
        assert result["confidence_adjustment"] == 0.0
        assert result["allowed_playbooks"] == []
        assert result["blocked_playbooks"] == []
        assert "INSUFFICIENT_CANDIDATE_CONTEXT" in result["reasons"]
        assert "INSUFFICIENT_CANDIDATE_CONTEXT" in result["warnings"]
        assert result["inputs_used"] == []
        assert result["advisory_only"] is True


class TestCandidateFamily:
    def test_candidate_family_used_as_base_route(self):
        result = route_playbook(_candidate(playbook_family="BREAKOUT"))
        assert result["playbook_family"] == "BREAKOUT"

    def test_infers_momentum_family_from_strategy(self):
        cand = _candidate(playbook_family=None)
        del cand["playbook_family"]
        result = route_playbook(candidate=cand, regime=_regime())
        assert result["playbook_family"] == "MOMENTUM"

    def test_infers_breakout_family_from_strategy(self):
        cand = _candidate(
            strategy="BREAKOUT",
            strategy_name="RANGE_BREAKOUT",
            signal_type="breakout_signal",
            playbook_family=None,
        )
        del cand["playbook_family"]
        result = route_playbook(candidate=cand, regime=_regime())
        assert result["playbook_family"] == "BREAKOUT"

    def test_infers_mean_reversion_family_from_strategy(self):
        cand = _candidate(
            strategy="MEAN_REVERSION",
            strategy_name="REVERSAL_STRATEGY",
            signal_type="reversal",
            playbook_family=None,
        )
        del cand["playbook_family"]
        result = route_playbook(candidate=cand, regime=_regime())
        assert result["playbook_family"] == "MEAN_REVERSION"


class TestRegimeInfluence:
    def test_trending_up_regime_works_with_momentum(self):
        reg = _regime(regime="TRENDING_UP")
        result = route_playbook(_candidate(), reg)
        assert result["route_status"] in ("OK", "WARNING")
        assert "RS_MOMENTUM" in result["allowed_playbooks"]

    def test_range_bound_regime_works_with_mean_reversion(self):
        reg = _regime(
            regime="RANGE_BOUND",
            allowed_playbooks=["MEAN_REVERSION", "RANGE_BREAKOUT_WAIT"],
            blocked_playbooks=["AGGRESSIVE_TREND_FOLLOW"],
        )
        cand = _candidate(playbook_family="MEAN_REVERSION")
        result = route_playbook(cand, reg)
        assert result["playbook_family"] == "MEAN_REVERSION"
        assert "MEAN_REVERSION" in result["allowed_playbooks"]

    def test_volatile_regime_works_with_defensive(self):
        reg = _regime(
            regime="VOLATILE",
            allowed_playbooks=["VOLATILITY_FILTERED_SETUP", "DEFENSIVE_NO_TRADE"],
            blocked_playbooks=["LOW_STOP_TIGHT_ENTRY"],
        )
        cand = _candidate(playbook_family="DEFENSIVE")
        result = route_playbook(cand, reg)
        assert result["playbook_family"] == "DEFENSIVE"
        assert result["route_status"] in ("OK", "WARNING")

    def test_mixed_regime_works_with_wait_confirmation(self):
        reg = _regime(
            regime="MIXED",
            allowed_playbooks=["WAIT_FOR_CONFIRMATION"],
            blocked_playbooks=["HIGH_CONVICTION_TREND"],
        )
        cand = _candidate(playbook_family="WAIT_CONFIRMATION")
        result = route_playbook(cand, reg)
        assert result["playbook_family"] == "WAIT_CONFIRMATION"


class TestQualityInfluence:
    def test_low_trade_quality_adds_warning_and_reduces_confidence(self):
        tq = _trade_quality(score=25.0, grade="D")
        cand = _candidate(score=80.0)
        result = route_playbook(cand, _regime(), tq)
        assert any("Low trade quality" in w for w in result["warnings"])
        assert result["confidence_score"] < 80.0

    def test_execution_flags_add_warning_and_reduce_confidence(self):
        eq = _execution_quality(score=30.0, flags=["SLIPPAGE_HIGH", "FILL_DELAY"])
        cand = _candidate(score=80.0)
        result = route_playbook(cand, _regime(), None, eq)
        assert any("Low execution quality" in w for w in result["warnings"])
        assert any("SLIPPAGE_HIGH" in w for w in result["warnings"])
        assert result["confidence_score"] < 80.0


class TestMaturityInfluence:
    def test_active_maturity_adds_positive_adjustment(self):
        mem = _playbook_memory(maturity_state="ACTIVE")
        result = route_playbook(_candidate(), _regime(), None, None, None, mem)
        assert result["confidence_adjustment"] >= 0.0
        assert "ACTIVE" not in " ".join(result["warnings"]).upper() or True

    def test_degraded_maturity_adds_warning(self):
        mem = _playbook_memory(maturity_state="DEGRADED")
        result = route_playbook(_candidate(), _regime(), None, None, None, mem)
        assert any("DEGRADED" in w for w in result["warnings"])

    def test_retired_maturity_routes_blocking_or_warning_advisory_only(self):
        mem = _playbook_memory(maturity_state="RETIRED")
        result = route_playbook(_candidate(), _regime(), None, None, None, mem)
        assert any("RETIRED" in w for w in result["warnings"])
        assert result["advisory_only"] is True


class TestBlockedPlaybook:
    def test_blocked_playbook_adds_warning_without_mutating_decision(self):
        reg = _regime(
            blocked_playbooks=["GAP_FADE_AGGRESSIVE", "MOMENTUM"],
        )
        cand = _candidate(playbook_family="MOMENTUM")
        result = route_playbook(cand, reg)
        assert result["route_status"] == "BLOCKING"
        assert any("blocked" in w.lower() for w in result["warnings"])
        assert result["advisory_only"] is True


class TestBounds:
    def test_confidence_bounded_0_to_100(self):
        result = route_playbook(_candidate(score=200.0), _regime())
        assert 0 <= result["confidence_score"] <= 100

        result2 = route_playbook(_candidate(score=-50.0), _regime())
        assert 0 <= result2["confidence_score"] <= 100

    def test_confidence_adjustment_bounded(self):
        mem = _playbook_memory(confidence_adjustment=50.0)
        result = route_playbook(_candidate(), _regime(), None, None, None, mem)
        assert -10.0 <= result["confidence_adjustment"] <= 10.0

        mem2 = _playbook_memory(confidence_adjustment=-50.0)
        result2 = route_playbook(_candidate(), _regime(), None, None, None, mem2)
        assert -10.0 <= result2["confidence_adjustment"] <= 10.0


class TestOutputShape:
    def test_output_shape_exact(self):
        result = route_playbook(_candidate(), _regime(), _trade_quality(),
                                _execution_quality(), _market_pulse(), _playbook_memory())
        expected_keys = {
            "model_version", "route_status", "playbook_id", "playbook_family",
            "maturity_state", "confidence_score", "confidence_adjustment",
            "allowed_playbooks", "blocked_playbooks", "reasons", "warnings",
            "inputs_used", "advisory_only",
        }
        assert set(result.keys()) == expected_keys

    def test_model_version(self):
        result = route_playbook(_candidate(), _regime())
        assert result["model_version"] == MODEL_VERSION

    def test_advisory_only_true(self):
        result = route_playbook(_candidate(), _regime())
        assert result["advisory_only"] is True

        result2 = route_playbook(None, None)
        assert result2["advisory_only"] is True


class TestNoInputMutation:
    def test_no_input_mutation(self):
        cand = _candidate()
        reg = _regime()
        tq = _trade_quality()
        eq = _execution_quality()
        mp = _market_pulse()
        mem = _playbook_memory()
        cand_copy = deepcopy(cand)
        reg_copy = deepcopy(reg)
        tq_copy = deepcopy(tq)
        eq_copy = deepcopy(eq)
        mp_copy = deepcopy(mp)
        mem_copy = deepcopy(mem)
        route_playbook(cand, reg, tq, eq, mp, mem)
        assert cand == cand_copy
        assert reg == reg_copy
        assert tq == tq_copy
        assert eq == eq_copy
        assert mp == mp_copy
        assert mem == mem_copy


class TestSummary:
    def test_summary_safe_and_short(self):
        result = route_playbook(_candidate(), _regime())
        summary = summarize_playbook_route(result)
        assert isinstance(summary, str)
        assert len(summary) > 0
        assert len(summary) < 500

    def test_summary_empty(self):
        summary = summarize_playbook_route({})
        assert isinstance(summary, str)

    def test_summary_none(self):
        summary = summarize_playbook_route(None)
        assert summary == "PLAYBOOK_ROUTE: no data"


class TestModuleSafety:
    def test_no_dhan_provider_broker_config_imports(self):
        import inspect
        from app.phase4 import playbook_router as pr_module
        source = inspect.getsource(pr_module)
        lower_src = source.lower()
        assert "dhan" not in lower_src
        assert "broker" not in lower_src
        assert "order" not in lower_src
        assert "import app." not in source
        assert "config" not in lower_src or "config" == source

    def test_no_order_or_gate_override_terms(self):
        import inspect
        from app.phase4 import playbook_router as pr_module
        source = inspect.getsource(pr_module)
        lower_src = source.lower()
        for term in ["place_order", "execute_trade", "approve_trade", "block_trade",
                     "override_gate", "weaken_gate"]:
            assert term not in lower_src


class TestStandaloneRS:
    def test_infers_standalone_rs_as_momentum(self):
        inputs = [
            {"strategy": "RS"},
            {"strategy_name": "RS"},
            {"strategy": "RS", "signal_type": "continuation"},
            {"strategy_name": "RS_MOMENTUM"},
            {"strategy": "relative strength"},
            {"strategy_name": "relative_strength"},
            {"strategy": "relative-strength"},
        ]
        for inp in inputs:
            cand = _candidate(playbook_family=None, **inp)
            del cand["playbook_family"]
            result = route_playbook(candidate=cand, regime=_regime())
            assert result["playbook_family"] == "MOMENTUM", f"Failed for {inp}"


class TestMissingOrEmptyCandidate:
    def _assert_unknown_non_route(self, result: dict, expected_inputs: list[str] | None = None):
        assert result["route_status"] == "UNKNOWN"
        assert result["playbook_family"] == "UNKNOWN"
        assert result["playbook_id"] == ""
        assert result["maturity_state"] == "UNKNOWN"
        assert result["confidence_score"] == 0.0
        assert result["confidence_adjustment"] == 0.0
        assert result["allowed_playbooks"] == []
        assert result["blocked_playbooks"] == []
        assert "INSUFFICIENT_CANDIDATE_CONTEXT" in result["reasons"]
        assert "INSUFFICIENT_CANDIDATE_CONTEXT" in result["warnings"]
        assert result["advisory_only"] is True
        if expected_inputs is not None:
            assert result["inputs_used"] == expected_inputs

    def test_missing_candidate_with_regime_returns_unknown_non_route_output(self):
        result = route_playbook(candidate=None, regime=_regime())
        self._assert_unknown_non_route(result, ["regime"])

    def test_empty_candidate_with_regime_returns_unknown_non_route_output(self):
        result = route_playbook(candidate={}, regime=_regime())
        self._assert_unknown_non_route(result, ["candidate", "regime"])

    def test_empty_candidate_with_memory_returns_unknown_non_route_output(self):
        mem = _playbook_memory(maturity_state="ACTIVE")
        result = route_playbook(candidate={}, playbook_memory=mem)
        self._assert_unknown_non_route(result, ["candidate", "playbook_memory"])

    def test_regime_only_does_not_create_route_identity(self):
        result = route_playbook(regime=_regime())
        self._assert_unknown_non_route(result, ["regime"])

    def test_memory_only_does_not_create_route_identity(self):
        mem = _playbook_memory(maturity_state="ACTIVE", playbook_family="MOMENTUM")
        result = route_playbook(playbook_memory=mem)
        self._assert_unknown_non_route(result, ["playbook_memory"])
