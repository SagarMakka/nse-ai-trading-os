from __future__ import annotations

from copy import deepcopy

import pytest

from app.phase4.evidence_board import (
    MODEL_VERSION,
    build_evidence_board,
    safe_float,
    safe_str,
    safe_list,
    summarize_evidence_board,
)


def _candidate(**kw):
    base = {
        "symbol": "RELIANCE",
        "direction": "BUY",
        "entry_price": 100.0,
        "stop_loss": 99.0,
        "target": 102.0,
        "strategy": "MOMENTUM",
        "confidence": 80.0,
    }
    base.update(kw)
    return base


def _regime(**kw):
    base = {
        "regime": "TRENDING_UP",
        "confidence": 75.0,
        "regime_quality": "HIGH",
        "evidence": ["Breadth strong", "Positive average change"],
        "warnings": [],
        "allowed_playbooks": ["RS_MOMENTUM", "VWAP_PULLBACK", "BREAKOUT_CONTINUATION"],
        "blocked_playbooks": ["GAP_FADE_AGGRESSIVE"],
    }
    base.update(kw)
    return base


def _trade_quality(**kw):
    base = {
        "score": 75.0,
        "grade": "B",
        "trade_quality_score": 75.0,
    }
    base.update(kw)
    return base


def _execution_quality(**kw):
    base = {
        "score": 80.0,
        "execution_quality_score": 80.0,
        "flags": [],
        "warnings": [],
    }
    base.update(kw)
    return base


def _risk(**kw):
    base = {
        "risk_status": "PASS",
        "reasons": [],
    }
    base.update(kw)
    return base


class TestSafeHelpers:
    def test_safe_float_none(self):
        assert safe_float(None) is None

    def test_safe_str_none(self):
        assert safe_str(None) == ""

    def test_safe_list_none(self):
        assert safe_list(None) == []


class TestMissingInputs:
    def test_all_none_returns_unknown(self):
        result = build_evidence_board(None, None, None, None, None, None)
        assert result["status"] == "UNKNOWN"
        assert result["advisory_only"] is True
        assert result["model_version"] == MODEL_VERSION

    def test_all_empty_dicts_returns_unknown(self):
        result = build_evidence_board({}, {}, {}, {}, {}, [])
        assert result["status"] == "UNKNOWN"

    def test_empty_blockers(self):
        result = build_evidence_board(_candidate(), _regime(), _trade_quality(),
                                       _execution_quality(), _risk(), [])
        assert result["status"] != "UNKNOWN"


class TestPassSetup:
    def test_pass_setup_evidence_board(self):
        result = build_evidence_board(
            _candidate(), _regime(), _trade_quality(),
            _execution_quality(), _risk(), [],
        )
        assert result["status"] == "PASS"
        assert result["symbol"] == "RELIANCE"
        assert result["decision"] == "BUY"
        assert result["next_best_action"] == "Monitor setup through existing paper gates"

    def test_pass_has_positive_evidence(self):
        result = build_evidence_board(
            _candidate(), _regime(), _trade_quality(),
            _execution_quality(), _risk(), [],
        )
        assert len(result["evidence"]) > 0
        assert "Symbol: RELIANCE" in result["evidence"]
        assert "Candidate confidence: 80.0" in result["evidence"] or "Candidate confidence: 80" in result["evidence"]


class TestBlockingSetup:
    def test_blocking_with_blockers(self):
        result = build_evidence_board(
            _candidate(), _regime(), _trade_quality(),
            _execution_quality(), _risk(), ["MAX_POSITIONS_REACHED"],
        )
        assert result["status"] == "BLOCKING"
        assert "MAX_POSITIONS_REACHED" in result["blockers"]

    def test_blocking_with_risk_status(self):
        rsk = _risk(risk_status="BLOCKING", reasons=["Capital limit exceeded"])
        result = build_evidence_board(
            _candidate(), _regime(), _trade_quality(),
            _execution_quality(), rsk, [],
        )
        assert result["status"] == "BLOCKING"
        assert any("BLOCKING" in b or "Capital" in b for b in result["blockers"])

    def test_blocking_primary_reason(self):
        result = build_evidence_board(
            _candidate(), _regime(), _trade_quality(),
            _execution_quality(), _risk(), ["RISK_LIMIT_EXCEEDED"],
        )
        assert result["status"] == "BLOCKING"
        assert result["primary_reason"] != ""


class TestWarning:
    def test_warning_for_low_trade_quality(self):
        tq = _trade_quality(score=25.0, grade="D")
        result = build_evidence_board(
            _candidate(), _regime(), tq,
            _execution_quality(), _risk(), [],
        )
        assert result["status"] == "WARNING"

    def test_warning_for_low_regime_quality(self):
        reg = _regime(regime_quality="LOW", confidence=30.0)
        result = build_evidence_board(
            _candidate(), reg, _trade_quality(),
            _execution_quality(), _risk(), [],
        )
        assert result["status"] == "WARNING"

    def test_warning_for_low_regime_confidence(self):
        reg = _regime(confidence=20.0, regime_quality="MEDIUM")
        result = build_evidence_board(
            _candidate(), reg, _trade_quality(),
            _execution_quality(), _risk(), [],
        )
        assert result["status"] == "WARNING"


class TestScores:
    def test_uses_trade_quality_score_and_grade(self):
        tq = _trade_quality(score=85.0, grade="A")
        result = build_evidence_board(
            _candidate(), _regime(), tq,
            _execution_quality(), _risk(), [],
        )
        assert result["scores"]["trade_quality_score"] == 85.0
        assert result["quality"]["trade_quality_grade"] == "A"

    def test_uses_execution_quality_score_and_flags(self):
        eq = _execution_quality(score=60.0, flags=["SLIPPAGE_WARNING"])
        result = build_evidence_board(
            _candidate(), _regime(), _trade_quality(),
            eq, _risk(), [],
        )
        assert result["scores"]["execution_quality_score"] == 60.0
        assert "SLIPPAGE_WARNING" in result["quality"]["execution_quality_flags"]

    def test_scores_are_preserved(self):
        result = build_evidence_board(
            _candidate(confidence=90.0),
            _regime(confidence=80.0),
            _trade_quality(score=70.0),
            _execution_quality(score=65.0),
            _risk(), [],
        )
        assert result["scores"]["candidate_score"] == 90.0
        assert result["scores"]["regime_confidence"] == 80.0
        assert result["scores"]["trade_quality_score"] == 70.0
        assert result["scores"]["execution_quality_score"] == 65.0


class TestRegimeInBoard:
    def test_uses_regime_allowed_blocked_playbooks(self):
        reg = _regime(
            regime="TRENDING_UP",
            quality="HIGH",
            allowed_playbooks=["RS_MOMENTUM"],
            blocked_playbooks=["GAP_FADE_AGGRESSIVE"],
        )
        result = build_evidence_board(
            _candidate(), reg, _trade_quality(),
            _execution_quality(), _risk(), [],
        )
        assert result["regime"]["regime"] == "TRENDING_UP"
        assert result["regime"]["quality"] == "HIGH"
        assert "RS_MOMENTUM" in result["regime"]["allowed_playbooks"]
        assert "GAP_FADE_AGGRESSIVE" in result["regime"]["blocked_playbooks"]

    def test_regime_evidence_passed_through(self):
        reg = _regime(evidence=["Strong breadth", "Positive momentum"])
        result = build_evidence_board(
            _candidate(), reg, _trade_quality(),
            _execution_quality(), _risk(), [],
        )
        assert "Strong breadth" in result["evidence"]
        assert "Positive momentum" in result["evidence"]

    def test_regime_warnings_passed_through(self):
        reg = _regime(warnings=["STALE_OR_CACHE_DATA"])
        result = build_evidence_board(
            _candidate(), reg, _trade_quality(),
            _execution_quality(), _risk(), [],
        )
        assert "STALE_OR_CACHE_DATA" in result["warnings"]


class TestRisk:
    def test_uses_risk_reasons(self):
        rsk = _risk(reasons=["Margin insufficient", "Drawdown limit"])
        result = build_evidence_board(
            _candidate(), _regime(), _trade_quality(),
            _execution_quality(), rsk, [],
        )
        for reason in ["Margin insufficient", "Drawdown limit"]:
            assert reason in result["risk"]["risk_reasons"]
        assert result["risk"]["risk_status"] == "PASS"


class TestBlockersDeduped:
    def test_blockers_are_deduped(self):
        rsk = _risk(reasons=["CAPITAL_LIMIT"])
        result = build_evidence_board(
            _candidate(), _regime(), _trade_quality(),
            _execution_quality(), rsk, ["CAPITAL_LIMIT"],
        )
        assert result["blockers"].count("CAPITAL_LIMIT") == 1


class TestNextBestAction:
    def test_blocking_action(self):
        result = build_evidence_board(
            _candidate(), _regime(), _trade_quality(),
            _execution_quality(), _risk(risk_status="BLOCKING"), [],
        )
        assert result["next_best_action"] == "Review blockers before next cycle"

    def test_warning_action(self):
        tq = _trade_quality(score=25.0, grade="D")
        result = build_evidence_board(
            _candidate(), _regime(), tq,
            _execution_quality(), _risk(), [],
        )
        assert result["next_best_action"] == "Wait for stronger confirmation"

    def test_pass_action(self):
        result = build_evidence_board(
            _candidate(), _regime(), _trade_quality(),
            _execution_quality(), _risk(), [],
        )
        assert result["next_best_action"] == "Monitor setup through existing paper gates"

    def test_unknown_action(self):
        result = build_evidence_board(None, None, None, None, None, None)
        assert result["next_best_action"] == "Collect more evidence before action"


class TestOutputShape:
    def test_output_shape_exact(self):
        result = build_evidence_board(
            _candidate(), _regime(), _trade_quality(),
            _execution_quality(), _risk(), [],
        )
        expected_top_keys = {
            "model_version", "symbol", "decision", "status", "primary_reason",
            "evidence", "blockers", "warnings", "scores", "regime", "quality",
            "risk", "next_best_action", "advisory_only",
        }
        assert set(result.keys()) == expected_top_keys
        assert set(result["scores"].keys()) == {"candidate_score", "trade_quality_score",
                                                 "execution_quality_score", "regime_confidence"}
        assert set(result["regime"].keys()) == {"regime", "quality", "allowed_playbooks", "blocked_playbooks"}
        assert set(result["quality"].keys()) == {"trade_quality_grade", "execution_quality_flags", "advisory_only"}
        assert set(result["risk"].keys()) == {"risk_status", "risk_reasons"}

    def test_model_version(self):
        result = build_evidence_board(
            _candidate(), _regime(), _trade_quality(),
            _execution_quality(), _risk(), [],
        )
        assert result["model_version"] == MODEL_VERSION

    def test_advisory_only_true(self):
        result = build_evidence_board(
            _candidate(), _regime(), _trade_quality(),
            _execution_quality(), _risk(), [],
        )
        assert result["advisory_only"] is True
        assert result["quality"]["advisory_only"] is True

        result2 = build_evidence_board(None, None)
        assert result2["advisory_only"] is True


class TestNoInputMutation:
    def test_no_input_mutation(self):
        cand = _candidate()
        reg = _regime()
        tq = _trade_quality()
        eq = _execution_quality()
        rsk = _risk()
        blk = ["TEST"]
        cand_copy = deepcopy(cand)
        reg_copy = deepcopy(reg)
        tq_copy = deepcopy(tq)
        eq_copy = deepcopy(eq)
        rsk_copy = deepcopy(rsk)
        blk_copy = list(blk)
        build_evidence_board(cand, reg, tq, eq, rsk, blk)
        assert cand == cand_copy
        assert reg == reg_copy
        assert tq == tq_copy
        assert eq == eq_copy
        assert rsk == rsk_copy
        assert blk == blk_copy


class TestSummary:
    def test_summary_safe_and_short(self):
        result = build_evidence_board(
            _candidate(), _regime(), _trade_quality(),
            _execution_quality(), _risk(), ["TEST_BLOCKER"],
        )
        summary = summarize_evidence_board(result)
        assert isinstance(summary, str)
        assert len(summary) > 0
        assert len(summary) < 500

    def test_summary_empty(self):
        summary = summarize_evidence_board({})
        assert isinstance(summary, str)

    def test_summary_none(self):
        summary = summarize_evidence_board(None)
        assert summary == "EVIDENCE_BOARD: no data"


class TestModuleSafety:
    def test_no_dhan_or_provider_imports(self):
        import inspect
        from app.phase4 import evidence_board as eb_module
        source = inspect.getsource(eb_module)
        lower_src = source.lower()
        assert "dhan" not in lower_src
        assert "broker" not in lower_src
        assert "order" not in lower_src
        assert "import app." not in source

    def test_no_order_placement_or_gate_override_terms(self):
        import inspect
        from app.phase4 import evidence_board as eb_module
        source = inspect.getsource(eb_module)
        lower_src = source.lower()
        for term in ["place_order", "execute_trade", "approve_trade", "block_trade",
                     "override_gate", "weaken_gate"]:
            assert term not in lower_src
