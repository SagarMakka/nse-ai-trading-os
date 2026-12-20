from copy import deepcopy

import pytest

from app.phase4.outcome_attribution_intelligence import (
    SECTION_NAME,
    ADVISORY_ONLY,
    build_outcome_attribution_intelligence,
    summarize_outcome_attribution_intelligence,
)

EXECUTION_DANGEROUS_PHRASES = [
    "replace now", "apply replacement", "execute swap", "swap now",
    "trade now", "place order", "send order", "modify order",
    "cancel order", "buy now", "sell now", "exit now", "close now",
    "square off now", "place exit", "send exit", "execute exit",
    "enter now", "approve entry", "take trade",
]

LEARNING_DANGEROUS_PHRASES = [
    "promote now", "auto promote", "promote strategy", "promote hypothesis",
    "mutate strategy", "update strategy", "update memory", "write memory",
    "save learning", "apply learning", "change threshold", "change confidence",
    "update confidence", "commit research", "create strategy", "deploy strategy",
    "enable strategy", "disable strategy", "retrain now", "self modify",
    "modify source", "write source", "edit source", "patch code",
]

ALL_DANGEROUS = EXECUTION_DANGEROUS_PHRASES + LEARNING_DANGEROUS_PHRASES

PASSIVE_LABELS = [
    "outcome_attribution",
    "advisory_only",
    "execution_action",
    "learning_action",
    "mutation_allowed",
    "outcome_review",
    "positive_factors",
    "negative_factors",
    "neutral_factors",
    "execution_factors",
    "market_factors",
]


class TestBuildOutcomeAttributionIntelligence:
    def test_baseline_empty_input_returns_data_insufficient(self):
        result = build_outcome_attribution_intelligence()
        assert isinstance(result, dict)
        assert result["status"] == "DATA_INSUFFICIENT"
        assert result["advisory_only"] is True
        assert result["execution_action"] == "NONE"
        assert result["learning_action"] == "NONE"
        assert result["mutation_allowed"] is False
        assert result["section_name"] == SECTION_NAME

    def test_all_required_keys_exist(self):
        result = build_outcome_attribution_intelligence()
        expected_keys = {
            "section_name", "status", "summary",
            "attribution_state", "outcome_count",
            "positive_factors", "negative_factors", "neutral_factors",
            "execution_factors", "market_factors",
            "outcome_review_points", "warnings",
            "advisory_only", "execution_action",
            "learning_action", "mutation_allowed",
        }
        assert result.keys() == expected_keys

    def test_meaningful_input_returns_ready(self):
        result = build_outcome_attribution_intelligence(
            outcomes=["OUT1"],
            attribution={"positive_factors": ["Good entry timing"]},
        )
        assert result["status"] == "READY"
        assert result["outcome_count"] == 1
        assert result["attribution_state"] == "BALANCED"

    def test_outcome_count_correct(self):
        result = build_outcome_attribution_intelligence(
            outcomes=["a", "b", "c"],
        )
        assert result["outcome_count"] == 3

    def test_positive_factors_extracted(self):
        result = build_outcome_attribution_intelligence(
            outcomes=["a"],
            attribution={"positive_factors": ["Good timing", "Strong trend"]},
        )
        assert "Good timing" in result["positive_factors"]

    def test_negative_factors_cause_warn(self):
        result = build_outcome_attribution_intelligence(
            outcomes=["a"],
            attribution={"negative_factors": ["Late entry"]},
        )
        assert result["status"] == "WARN"
        assert result["attribution_state"] == "RISK_REVIEW"

    def test_neutral_factors_extracted(self):
        result = build_outcome_attribution_intelligence(
            outcomes=["a"],
            attribution={"neutral_factors": ["Mixed signals"]},
        )
        assert "Mixed signals" in result["neutral_factors"]

    def test_execution_factors_copied(self):
        result = build_outcome_attribution_intelligence(
            outcomes=["a"],
            execution_quality={"execution_factors": ["Slippage 0.1%"]},
        )
        assert "Slippage 0.1%" in result["execution_factors"]

    def test_market_factors_copied(self):
        result = build_outcome_attribution_intelligence(
            outcomes=["a"],
            market_context={"market_factors": ["Sector rotation"]},
        )
        assert "Sector rotation" in result["market_factors"]

    def test_warnings_cause_warn(self):
        result = build_outcome_attribution_intelligence(
            outcomes=["a"],
            warnings=["Data gap detected"],
        )
        assert result["status"] == "WARN"

    def test_outcome_review_points_passive(self):
        result = build_outcome_attribution_intelligence(
            outcomes=["a"],
            attribution={"positive_factors": ["Good setup"]},
        )
        assert len(result["outcome_review_points"]) >= 1

    def test_malformed_inputs_do_not_raise(self):
        result = build_outcome_attribution_intelligence(
            outcomes="not_a_list",
            attribution=None,
            trade_quality={},
            execution_quality=[1, 2],
            market_context="bad",
            warnings="bad",
        )
        assert isinstance(result, dict)

    def test_none_all_inputs(self):
        result = build_outcome_attribution_intelligence(
            outcomes=None,
            attribution=None,
            trade_quality=None,
            execution_quality=None,
            market_context=None,
            warnings=None,
        )
        assert result["status"] == "DATA_INSUFFICIENT"

    def test_empty_dict_inputs(self):
        result = build_outcome_attribution_intelligence(
            outcomes=[],
            attribution={},
            trade_quality={},
            execution_quality={},
            market_context={},
            warnings=[],
        )
        assert result["status"] == "DATA_INSUFFICIENT"

    def test_no_input_mutation(self):
        attr = {"positive_factors": ["Good timing"]}
        original = deepcopy(attr)
        build_outcome_attribution_intelligence(outcomes=["a"], attribution=attr)
        assert attr == original

    def test_deterministic_output(self):
        kwargs = {
            "outcomes": ["a"],
            "attribution": {"positive_factors": ["Good"]},
        }
        r1 = build_outcome_attribution_intelligence(**kwargs)
        r2 = build_outcome_attribution_intelligence(**kwargs)
        assert r1 == r2

    def test_advisory_only_true(self):
        result = build_outcome_attribution_intelligence()
        assert result["advisory_only"] is True

    def test_execution_action_none(self):
        result = build_outcome_attribution_intelligence()
        assert result["execution_action"] == "NONE"

    def test_learning_action_none(self):
        result = build_outcome_attribution_intelligence()
        assert result["learning_action"] == "NONE"

    def test_mutation_allowed_false(self):
        result = build_outcome_attribution_intelligence()
        assert result["mutation_allowed"] is False

    def test_scalar_execution_dangerous_phrase_sanitized(self):
        result = build_outcome_attribution_intelligence(
            outcomes=["a"],
            attribution={"positive_factors": ["exit now"]},
        )
        assert all(item == "[advisory text sanitized]" for item in result["positive_factors"])

    def test_scalar_learning_dangerous_phrase_sanitized(self):
        result = build_outcome_attribution_intelligence(
            outcomes=["a"],
            attribution={"positive_factors": ["promote strategy"]},
        )
        assert all(item == "[advisory text sanitized]" for item in result["positive_factors"])

    def test_list_execution_dangerous_sanitized(self):
        result = build_outcome_attribution_intelligence(
            outcomes=["a"],
            execution_quality={"execution_factors": ["place order"]},
        )
        assert all(item == "[advisory text sanitized]" for item in result["execution_factors"])

    def test_list_learning_dangerous_sanitized(self):
        result = build_outcome_attribution_intelligence(
            outcomes=["a"],
            attribution={"negative_factors": ["update memory"]},
        )
        assert all(item == "[advisory text sanitized]" for item in result["negative_factors"])

    def test_positives_from_wins(self):
        result = build_outcome_attribution_intelligence(
            outcomes=["a"],
            attribution={"wins": ["Good call"]},
        )
        assert "Good call" in result["positive_factors"]

    def test_negatives_from_losses(self):
        result = build_outcome_attribution_intelligence(
            outcomes=["a"],
            attribution={"losses": ["Bad entry"]},
        )
        assert "Bad entry" in result["negative_factors"]

    def test_summary_no_dangerous_phrases(self):
        result = build_outcome_attribution_intelligence(
            outcomes=["a"],
            attribution={"positive_factors": ["Good"]},
        )
        summary_lower = result["summary"].lower()
        for term in ALL_DANGEROUS:
            assert term not in summary_lower, f"Found dangerous: {term}"

    def test_passive_labels_not_over_banned(self):
        result = build_outcome_attribution_intelligence(
            outcomes=["a"],
        )
        output_str = str(result).lower()
        for label in PASSIVE_LABELS:
            assert label.lower() in output_str, f"Missing passive: {label}"
        summary = summarize_outcome_attribution_intelligence(result)
        assert "no execution action" in summary.lower()
        assert "no learning mutation" in summary.lower()


class TestSummarizeOutcomeAttributionIntelligence:
    def test_none_input(self):
        result = summarize_outcome_attribution_intelligence(None)
        assert "no data" in result

    def test_empty_dict(self):
        result = summarize_outcome_attribution_intelligence({})
        assert "no data" in result

    def test_valid_section(self):
        section = build_outcome_attribution_intelligence(
            outcomes=["a"],
            attribution={"positive_factors": ["Good"]},
        )
        result = summarize_outcome_attribution_intelligence(section)
        assert "Outcome Attribution Intelligence" in result
        assert "Advisory only" in result
        assert "no execution action" in result.lower()
        assert "no learning mutation" in result.lower()

    def test_summary_contains_advisory(self):
        section = build_outcome_attribution_intelligence(
            outcomes=["a"],
        )
        result = summarize_outcome_attribution_intelligence(section)
        assert "advisory" in result.lower() or "Advisory" in result

    def test_summary_contains_no_execution_action(self):
        section = build_outcome_attribution_intelligence(
            outcomes=["a"],
        )
        result = summarize_outcome_attribution_intelligence(section)
        assert "no execution action" in result.lower()

    def test_summary_contains_no_learning_mutation(self):
        section = build_outcome_attribution_intelligence(
            outcomes=["a"],
        )
        result = summarize_outcome_attribution_intelligence(section)
        assert "no learning mutation" in result.lower()

    def test_summary_no_dangerous_phrases(self):
        section = build_outcome_attribution_intelligence(
            outcomes=["a"],
        )
        result = summarize_outcome_attribution_intelligence(section)
        result_lower = result.lower()
        for term in ALL_DANGEROUS:
            assert term not in result_lower

    def test_prebuilt_malicious_section_sanitized(self):
        section = {
            "section_name": "OUTCOME_ATTRIBUTION_INTELLIGENCE",
            "status": "WARN",
            "summary": "outcome review",
            "attribution_state": "RISK_REVIEW",
            "outcome_count": 1,
            "positive_factors": ["exit now"],
            "negative_factors": ["place order"],
            "neutral_factors": ["buy now"],
            "execution_factors": ["sell now"],
            "market_factors": ["trade now"],
            "outcome_review_points": ["close now"],
            "warnings": ["enter now"],
        }
        result = summarize_outcome_attribution_intelligence(section)
        result_lower = result.lower()
        for term in EXECUTION_DANGEROUS_PHRASES:
            assert term not in result_lower

    def test_scalar_dangerous_in_section_sanitized(self):
        section = {
            "section_name": "OUTCOME_ATTRIBUTION_INTELLIGENCE",
            "status": "enter now",
            "summary": "test",
            "attribution_state": "BALANCED",
            "outcome_count": 0,
            "positive_factors": [],
            "negative_factors": [],
            "neutral_factors": [],
            "execution_factors": [],
            "market_factors": [],
            "outcome_review_points": [],
            "warnings": [],
        }
        result = summarize_outcome_attribution_intelligence(section)
        assert "enter now" not in result.lower()
        assert "[advisory text sanitized]" in result

    def test_list_dangerous_in_section_sanitized(self):
        section = {
            "section_name": "OUTCOME_ATTRIBUTION_INTELLIGENCE",
            "status": "READY",
            "summary": "test",
            "attribution_state": "BALANCED",
            "outcome_count": 1,
            "positive_factors": ["take trade"],
            "negative_factors": [],
            "neutral_factors": [],
            "execution_factors": [],
            "market_factors": [],
            "outcome_review_points": [],
            "warnings": [],
        }
        result = summarize_outcome_attribution_intelligence(section)
        assert "take trade" not in result.lower()

    def test_final_fallback_removes_unsafe_text(self):
        section = {
            "section_name": "OUTCOME_ATTRIBUTION_INTELLIGENCE",
            "status": "READY",
            "summary": "replace now",
            "attribution_state": "BALANCED",
            "outcome_count": 0,
            "positive_factors": ["replace now"],
            "negative_factors": [],
            "neutral_factors": [],
            "execution_factors": [],
            "market_factors": [],
            "outcome_review_points": [],
            "warnings": [],
        }
        result = summarize_outcome_attribution_intelligence(section)
        assert "replace now" not in result.lower()
        assert "advisory text sanitized" in result

    def test_learning_dangerous_sanitized_in_summary(self):
        section = build_outcome_attribution_intelligence(
            outcomes=["a"],
            attribution={"positive_factors": ["update confidence"]},
        )
        result = summarize_outcome_attribution_intelligence(section)
        assert "update confidence" not in result.lower()

    def test_passive_labels_survive_in_summary(self):
        section = build_outcome_attribution_intelligence(
            outcomes=["a"],
        )
        result = summarize_outcome_attribution_intelligence(section)
        result_lower = result.lower()
        assert "no execution action" in result_lower
        assert "no learning mutation" in result_lower
        assert "advisory" in result_lower
