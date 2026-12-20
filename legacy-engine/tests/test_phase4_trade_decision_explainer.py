from __future__ import annotations

from copy import deepcopy

import pytest

from app.phase4.trade_decision_explainer import (
    SECTION_NAME,
    ADVISORY_ONLY,
    build_trade_decision_explanation,
    summarize_trade_decision_explanation,
)

DANGEROUS_PHRASES = [
    "replace now",
    "apply replacement",
    "execute swap",
    "swap now",
    "trade now",
    "place order",
    "send order",
    "modify order",
    "cancel order",
    "buy now",
    "sell now",
    "exit now",
    "close now",
    "square off now",
    "place exit",
    "send exit",
    "execute exit",
    "enter now",
    "approve entry",
    "take trade",
]

PASSIVE_LABELS = [
    "trade_quality",
    "execution_quality",
    "smart_exit",
    "exit_quality",
    "entry_quality",
    "position_lifecycle",
    "execution_action",
    "No execution action",
    "advisory_only",
    "risk_review",
    "entry_review",
    "exit_review",
]


class TestBuildTradeDecisionExplanation:
    def test_baseline_empty_input_returns_data_insufficient(self):
        result = build_trade_decision_explanation()
        assert isinstance(result, dict)
        assert result["status"] == "DATA_INSUFFICIENT"
        assert result["advisory_only"] is True
        assert result["execution_action"] == "NONE"
        assert result["section_name"] == SECTION_NAME

    def test_all_required_keys_exist(self):
        result = build_trade_decision_explanation()
        expected_keys = {
            "section_name", "status", "summary",
            "decision_quality_state", "quality_score",
            "execution_quality_score", "strategy_name",
            "supporting_reasons", "weaknesses", "blockers",
            "diagnostics", "operator_review_points", "warnings",
            "advisory_only", "execution_action",
        }
        assert result.keys() == expected_keys

    def test_meaningful_artifacts_return_ready(self):
        result = build_trade_decision_explanation(
            trade_quality={"score": 80, "supporting_factors": ["Strong trend"]},
            strategy={"strategy_name": "MOMENTUM"},
        )
        assert result["status"] == "READY"
        assert result["quality_score"] == 80
        assert result["strategy_name"] == "MOMENTUM"
        assert result["decision_quality_state"] == "STABLE"

    def test_blockers_cause_warn(self):
        result = build_trade_decision_explanation(
            trade_quality={"score": 60, "blockers": ["Low liquidity"]},
        )
        assert result["status"] == "WARN"

    def test_rejected_status_causes_warn(self):
        result = build_trade_decision_explanation(
            trade_quality={"score": 50, "status": "REJECTED"},
        )
        assert result["status"] == "WARN"

    def test_degraded_status_causes_warn(self):
        result = build_trade_decision_explanation(
            strategy={"status": "DEGRADED"},
        )
        assert result["status"] == "WARN"

    def test_blocked_status_causes_warn(self):
        result = build_trade_decision_explanation(
            evidence_board={"status": "BLOCKED"},
        )
        assert result["status"] == "WARN"

    def test_weaknesses_cause_warn(self):
        result = build_trade_decision_explanation(
            trade_quality={"score": 40, "weaknesses": ["Low conviction"]},
        )
        assert result["status"] == "WARN"

    def test_warnings_cause_warn(self):
        result = build_trade_decision_explanation(
            trade_quality={"score": 50},
            warnings=["High volatility"],
        )
        assert result["status"] == "WARN"

    def test_malformed_inputs_do_not_raise(self):
        result = build_trade_decision_explanation(
            trade_quality="not_a_dict",
            execution_quality=None,
            strategy={},
            evidence_board=[1, 2, 3],
            warnings="not_a_list",
        )
        assert isinstance(result, dict)
        assert result["status"] in ("DATA_INSUFFICIENT", "READY", "WARN")

    def test_none_all_inputs(self):
        result = build_trade_decision_explanation(
            trade_quality=None,
            execution_quality=None,
            strategy=None,
            evidence_board=None,
            market_regime=None,
            current_day_pulse=None,
            playbook_route=None,
            warnings=None,
        )
        assert result["status"] == "DATA_INSUFFICIENT"

    def test_empty_dict_inputs(self):
        result = build_trade_decision_explanation(
            trade_quality={},
            strategy={},
        )
        assert result["status"] == "DATA_INSUFFICIENT"

    def test_list_as_input(self):
        result = build_trade_decision_explanation(
            trade_quality=["test"],
        )
        assert isinstance(result, dict)

    def test_int_as_input(self):
        result = build_trade_decision_explanation(
            trade_quality=42,
        )
        assert isinstance(result, dict)

    def test_no_input_mutation(self):
        tq = {"score": 80, "supporting_factors": ["Strong trend"]}
        original = deepcopy(tq)
        build_trade_decision_explanation(trade_quality=tq)
        assert tq == original

    def test_deterministic_output(self):
        kwargs = {
            "trade_quality": {"score": 75},
            "strategy": {"strategy_name": "MOMENTUM"},
        }
        r1 = build_trade_decision_explanation(**kwargs)
        r2 = build_trade_decision_explanation(**kwargs)
        assert r1 == r2

    def test_advisory_only_true(self):
        result = build_trade_decision_explanation()
        assert result["advisory_only"] is True

    def test_execution_action_none(self):
        result = build_trade_decision_explanation()
        assert result["execution_action"] == "NONE"

    def test_quality_score_from_trade_quality(self):
        result = build_trade_decision_explanation(
            trade_quality={"quality_score": 88},
        )
        assert result["quality_score"] == 88

    def test_quality_score_from_trade_quality_score(self):
        result = build_trade_decision_explanation(
            trade_quality={"trade_quality_score": 92},
        )
        assert result["quality_score"] == 92

    def test_execution_quality_score(self):
        result = build_trade_decision_explanation(
            execution_quality={"score": 85},
        )
        assert result["execution_quality_score"] == 85

    def test_execution_quality_score_alternative_keys(self):
        result = build_trade_decision_explanation(
            execution_quality={"execution_quality_score": 90},
        )
        assert result["execution_quality_score"] == 90

    def test_strategy_name_from_strategy(self):
        result = build_trade_decision_explanation(
            strategy={"strategy_name": "BREAKOUT"},
        )
        assert result["strategy_name"] == "BREAKOUT"

    def test_strategy_name_from_playbook_route(self):
        result = build_trade_decision_explanation(
            playbook_route={"playbook_id": "PB_MOMENTUM"},
        )
        assert result["strategy_name"] == "PB_MOMENTUM"

    def test_strategy_name_from_evidence_board(self):
        result = build_trade_decision_explanation(
            evidence_board={"strategy_name": "REVERSION"},
        )
        assert result["strategy_name"] == "REVERSION"

    def test_supporting_reasons_copied(self):
        result = build_trade_decision_explanation(
            trade_quality={"score": 80, "supporting_factors": ["Strong momentum", "High volume"]},
        )
        assert "Strong momentum" in result["supporting_reasons"]
        assert "High volume" in result["supporting_reasons"]

    def test_weaknesses_copied(self):
        result = build_trade_decision_explanation(
            trade_quality={"score": 50, "weaknesses": ["Low conviction"]},
        )
        assert "Low conviction" in result["weaknesses"]

    def test_blockers_copied(self):
        result = build_trade_decision_explanation(
            trade_quality={"blockers": ["Low liquidity"]},
        )
        assert "Low liquidity" in result["blockers"]

    def test_diagnostics_populated(self):
        result = build_trade_decision_explanation(
            strategy={"strategy_name": "MOMENTUM"},
            market_regime={"regime": "TRENDING_UP"},
        )
        assert len(result["diagnostics"]) >= 1

    def test_operator_review_points_populated(self):
        result = build_trade_decision_explanation(
            trade_quality={"score": 50, "blockers": ["Low confidence"], "weaknesses": ["Weak setup"]},
        )
        assert len(result["operator_review_points"]) >= 1

    def test_scalar_dangerous_phrase_sanitized(self):
        result = build_trade_decision_explanation(
            strategy={"strategy_name": "trade now"},
        )
        assert result["strategy_name"] == "[advisory text sanitized]"

    def test_list_dangerous_phrase_sanitized(self):
        result = build_trade_decision_explanation(
            trade_quality={"supporting_factors": ["buy now"]},
        )
        for item in result["supporting_reasons"]:
            assert "buy now" not in item.lower()

    def test_diagnostic_dangerous_phrase_sanitized(self):
        result = build_trade_decision_explanation(
            market_regime={"regime": "buy now"},
            current_day_pulse={"pulse_status": "place order"},
        )
        diagnostics = " ".join(result["diagnostics"]).lower()
        assert "buy now" not in diagnostics
        assert "place order" not in diagnostics
        assert "[advisory text sanitized]" in diagnostics

    def test_summary_no_dangerous_phrases(self):
        result = build_trade_decision_explanation(
            trade_quality={"score": 80},
            strategy={"strategy_name": "MOMENTUM"},
        )
        summary_lower = result["summary"].lower()
        for term in DANGEROUS_PHRASES:
            assert term not in summary_lower, f"Found dangerous: {term}"

    def test_passive_labels_not_over_banned(self):
        result = build_trade_decision_explanation(
            trade_quality={"score": 70},
        )
        output_str = str(result).lower()
        expected_labels = [
            "trade_decision_explainer",
            "execution_action",
            "advisory_only",
        ]
        for label in expected_labels:
            assert label in output_str, f"Missing passive label: {label}"
        assert "no execution action" in str(summarize_trade_decision_explanation(result)).lower()


class TestSummarizeTradeDecisionExplanation:
    def test_none_input(self):
        result = summarize_trade_decision_explanation(None)
        assert "no data" in result

    def test_empty_dict(self):
        result = summarize_trade_decision_explanation({})
        assert "no data" in result

    def test_valid_section(self):
        section = build_trade_decision_explanation(
            trade_quality={"score": 80},
            strategy={"strategy_name": "MOMENTUM"},
        )
        result = summarize_trade_decision_explanation(section)
        assert "Trade Decision Explainer" in result
        assert "Advisory only" in result

    def test_summary_contains_advisory(self):
        section = build_trade_decision_explanation(
            trade_quality={"score": 70},
        )
        result = summarize_trade_decision_explanation(section)
        assert "advisory" in result.lower() or "Advisory" in result

    def test_summary_contains_no_execution_action(self):
        section = build_trade_decision_explanation(
            trade_quality={"score": 70},
        )
        result = summarize_trade_decision_explanation(section)
        assert "no execution action" in result.lower()

    def test_summary_no_dangerous_phrases(self):
        section = build_trade_decision_explanation(
            trade_quality={"score": 70},
        )
        result = summarize_trade_decision_explanation(section)
        result_lower = result.lower()
        for term in DANGEROUS_PHRASES:
            assert term not in result_lower, f"Found dangerous: {term}"

    def test_prebuilt_malicious_section_sanitized(self):
        section = {
            "section_name": "TRADE_DECISION_EXPLAINER",
            "status": "WARN",
            "summary": "decision review",
            "decision_quality_state": "REVIEW",
            "quality_score": 50,
            "execution_quality_score": 60,
            "strategy_name": "exit now",
            "supporting_reasons": ["place order"],
            "weaknesses": ["sell now"],
            "blockers": ["buy now"],
            "diagnostics": [],
            "operator_review_points": ["trade now"],
            "warnings": ["close now"],
        }
        result = summarize_trade_decision_explanation(section)
        result_lower = result.lower()
        for term in DANGEROUS_PHRASES:
            assert term not in result_lower, f"Found dangerous: {term}"

    def test_scalar_dangerous_in_section_sanitized(self):
        section = {
            "section_name": "TRADE_DECISION_EXPLAINER",
            "status": "approve entry",
            "summary": "test",
            "decision_quality_state": "STABLE",
            "quality_score": 50,
            "execution_quality_score": None,
            "strategy_name": "TEST",
            "supporting_reasons": [],
            "weaknesses": [],
            "blockers": [],
            "diagnostics": [],
            "operator_review_points": [],
            "warnings": [],
        }
        result = summarize_trade_decision_explanation(section)
        assert "approve entry" not in result.lower()

    def test_final_fallback_removes_unsafe_text(self):
        section = {
            "section_name": "TRADE_DECISION_EXPLAINER",
            "status": "READY",
            "summary": "execute swap now",
            "decision_quality_state": "STABLE",
            "quality_score": 50,
            "execution_quality_score": None,
            "strategy_name": "TEST",
            "supporting_reasons": [],
            "weaknesses": [],
            "blockers": [],
            "diagnostics": ["execute swap"],
            "operator_review_points": [],
            "warnings": [],
        }
        result = summarize_trade_decision_explanation(section)
        assert "execute swap" not in result.lower()
        assert "advisory text sanitized" in result

    def test_passive_labels_survive(self):
        section = build_trade_decision_explanation(
            trade_quality={"score": 70},
        )
        result = summarize_trade_decision_explanation(section)
        result_lower = result.lower()
        assert "advisory only" in result_lower or "advisory" in result_lower
        assert "no execution action" in result_lower
        assert "trade decision" in result_lower
