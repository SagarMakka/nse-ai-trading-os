from copy import deepcopy

import pytest

from app.phase4.learning_observation_intelligence import (
    SECTION_NAME,
    ADVISORY_ONLY,
    build_learning_observation_intelligence,
    summarize_learning_observation_intelligence,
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
    "learning_observation",
    "advisory_only",
    "execution_action",
    "learning_action",
    "mutation_allowed",
    "review",
    "learning_review_points",
]


class TestBuildLearningObservationIntelligence:
    def test_baseline_empty_input_returns_data_insufficient(self):
        result = build_learning_observation_intelligence()
        assert isinstance(result, dict)
        assert result["status"] == "DATA_INSUFFICIENT"
        assert result["advisory_only"] is True
        assert result["execution_action"] == "NONE"
        assert result["learning_action"] == "NONE"
        assert result["mutation_allowed"] is False
        assert result["section_name"] == SECTION_NAME

    def test_all_required_keys_exist(self):
        result = build_learning_observation_intelligence()
        expected_keys = {
            "section_name", "status", "summary",
            "observation_state", "observation_count",
            "feature_drift_items", "pattern_notes",
            "market_context_notes", "learning_review_points",
            "warnings",
            "advisory_only", "execution_action",
            "learning_action", "mutation_allowed",
        }
        assert result.keys() == expected_keys

    def test_meaningful_observations_return_ready(self):
        result = build_learning_observation_intelligence(
            observations=["Pattern detected: bullish flag"],
            pattern_observations={"notes": ["Trend continuation likely"]},
        )
        assert result["status"] == "READY"
        assert result["observation_count"] == 1
        assert result["observation_state"] == "STABLE"

    def test_feature_drift_warning_causes_warn(self):
        result = build_learning_observation_intelligence(
            observations=["Observed price pattern"],
            feature_drift={"warnings": ["Feature drift detected in momentum"]},
        )
        assert result["status"] == "WARN"

    def test_drift_items_copied(self):
        result = build_learning_observation_intelligence(
            observations=["test"],
            feature_drift={"items": ["Drift in RSI", "Drift in volume"]},
        )
        assert len(result["feature_drift_items"]) >= 2
        assert "Drift in RSI" in result["feature_drift_items"]

    def test_pattern_notes_copied(self):
        result = build_learning_observation_intelligence(
            observations=["test"],
            pattern_observations={"notes": ["Bull flag forming"]},
        )
        assert "Bull flag forming" in result["pattern_notes"]

    def test_market_context_notes_copied(self):
        result = build_learning_observation_intelligence(
            observations=["test"],
            market_context={"notes": ["High volatility session"], "regime": "TRENDING"},
        )
        assert any("High volatility session" in n for n in result["market_context_notes"])
        assert any("TRENDING" in n for n in result["market_context_notes"])

    def test_warnings_cause_warn(self):
        result = build_learning_observation_intelligence(
            observations=["test"],
            warnings=["Data quality issue"],
        )
        assert result["status"] == "WARN"

    def test_learning_review_points_passive(self):
        result = build_learning_observation_intelligence(
            observations=["Observed pattern strength"],
            pattern_observations={"notes": ["Consistent volume"]},
        )
        assert len(result["learning_review_points"]) >= 2
        for pt in result["learning_review_points"]:
            assert "review" in pt.lower() or "observed" in pt.lower() or "consistent" in pt.lower()

    def test_observation_containing_learning_mutation_phrase_sanitized(self):
        result = build_learning_observation_intelligence(
            observations=["promote hypothesis based on results"],
        )
        for item in result["learning_review_points"]:
            assert item == "[advisory text sanitized]"

    def test_malformed_inputs_do_not_raise(self):
        result = build_learning_observation_intelligence(
            observations="not_a_list",
            feature_drift=None,
            pattern_observations={},
            market_context=[1, 2, 3],
            warnings="not_a_list",
        )
        assert isinstance(result, dict)
        assert result["status"] in ("DATA_INSUFFICIENT", "READY", "WARN")

    def test_none_all_inputs(self):
        result = build_learning_observation_intelligence(
            observations=None,
            feature_drift=None,
            pattern_observations=None,
            market_context=None,
            warnings=None,
        )
        assert result["status"] == "DATA_INSUFFICIENT"

    def test_empty_dict_inputs(self):
        result = build_learning_observation_intelligence(
            observations=[],
            feature_drift={},
            pattern_observations={},
            market_context={},
            warnings=[],
        )
        assert result["status"] == "DATA_INSUFFICIENT"

    def test_list_as_input(self):
        result = build_learning_observation_intelligence(
            observations=["obs1"],
        )
        assert isinstance(result, dict)

    def test_int_as_input(self):
        result = build_learning_observation_intelligence(
            observations=42,
        )
        assert isinstance(result, dict)

    def test_no_input_mutation(self):
        obs = ["pattern A"]
        original = deepcopy(obs)
        build_learning_observation_intelligence(observations=obs)
        assert obs == original

    def test_deterministic_output(self):
        kwargs = {
            "observations": ["pattern A"],
            "pattern_observations": {"notes": ["consistent"]},
        }
        r1 = build_learning_observation_intelligence(**kwargs)
        r2 = build_learning_observation_intelligence(**kwargs)
        assert r1 == r2

    def test_advisory_only_true(self):
        result = build_learning_observation_intelligence()
        assert result["advisory_only"] is True

    def test_execution_action_none(self):
        result = build_learning_observation_intelligence()
        assert result["execution_action"] == "NONE"

    def test_learning_action_none(self):
        result = build_learning_observation_intelligence()
        assert result["learning_action"] == "NONE"

    def test_mutation_allowed_false(self):
        result = build_learning_observation_intelligence()
        assert result["mutation_allowed"] is False

    def test_scalar_execution_dangerous_phrase_sanitized(self):
        result = build_learning_observation_intelligence(
            observations=["exit now"],
        )
        for item in result["learning_review_points"]:
            assert item == "[advisory text sanitized]"

    def test_scalar_learning_dangerous_phrase_sanitized(self):
        result = build_learning_observation_intelligence(
            observations=["promote now"],
        )
        for item in result["learning_review_points"]:
            assert item == "[advisory text sanitized]"

    def test_list_execution_dangerous_phrase_sanitized(self):
        result = build_learning_observation_intelligence(
            observations=["test"],
            pattern_observations={"notes": ["place order immediately"]},
        )
        for item in result["pattern_notes"]:
            assert item == "[advisory text sanitized]"

    def test_list_learning_dangerous_phrase_sanitized(self):
        result = build_learning_observation_intelligence(
            observations=["test"],
            market_context={"notes": ["update memory with findings"]},
        )
        for item in result["market_context_notes"]:
            assert item == "[advisory text sanitized]"

    def test_dict_key_value_sanitized(self):
        result = build_learning_observation_intelligence(
            observations=["test"],
            market_context={"notes": ["buy now"], "regime": "sell now"},
        )
        for item in result["market_context_notes"]:
            assert item == "[advisory text sanitized]"

    def test_observation_count_correct(self):
        result = build_learning_observation_intelligence(
            observations=["a", "b", "c"],
        )
        assert result["observation_count"] == 3

    def test_instability_causes_warn(self):
        result = build_learning_observation_intelligence(
            observations=["test"],
            pattern_observations={"notes": ["instability in trend"]},
        )
        assert result["status"] == "WARN"

    def test_summary_no_dangerous_phrases(self):
        result = build_learning_observation_intelligence(
            observations=["pattern A"],
        )
        summary_lower = result["summary"].lower()
        for term in ALL_DANGEROUS:
            assert term not in summary_lower, f"Found dangerous: {term}"

    def test_passive_labels_not_over_banned(self):
        result = build_learning_observation_intelligence(
            observations=["test"],
        )
        output_str = str(result).lower()
        for label in PASSIVE_LABELS:
            assert label.lower() in output_str, f"Missing passive: {label}"
        summary = summarize_learning_observation_intelligence(result)
        assert "no execution action" in summary.lower()
        assert "no learning mutation" in summary.lower()


class TestSummarizeLearningObservationIntelligence:
    def test_none_input(self):
        result = summarize_learning_observation_intelligence(None)
        assert "no data" in result

    def test_empty_dict(self):
        result = summarize_learning_observation_intelligence({})
        assert "no data" in result

    def test_valid_section(self):
        section = build_learning_observation_intelligence(
            observations=["pattern A"],
        )
        result = summarize_learning_observation_intelligence(section)
        assert "Learning Observation Intelligence" in result
        assert "Advisory only" in result
        assert "no execution action" in result.lower()
        assert "no learning mutation" in result.lower()

    def test_summary_contains_advisory(self):
        section = build_learning_observation_intelligence(
            observations=["test"],
        )
        result = summarize_learning_observation_intelligence(section)
        assert "advisory" in result.lower() or "Advisory" in result

    def test_summary_contains_no_execution_action(self):
        section = build_learning_observation_intelligence(
            observations=["test"],
        )
        result = summarize_learning_observation_intelligence(section)
        assert "no execution action" in result.lower()

    def test_summary_contains_no_learning_mutation(self):
        section = build_learning_observation_intelligence(
            observations=["test"],
        )
        result = summarize_learning_observation_intelligence(section)
        assert "no learning mutation" in result.lower()

    def test_summary_no_dangerous_phrases(self):
        section = build_learning_observation_intelligence(
            observations=["test"],
        )
        result = summarize_learning_observation_intelligence(section)
        result_lower = result.lower()
        for term in ALL_DANGEROUS:
            assert term not in result_lower, f"Found dangerous: {term}"

    def test_prebuilt_malicious_section_sanitized(self):
        section = {
            "section_name": "LEARNING_OBSERVATION_INTELLIGENCE",
            "status": "WARN",
            "summary": "learning observation review",
            "observation_state": "DRIFT_REVIEW",
            "observation_count": 2,
            "feature_drift_items": ["exit now"],
            "pattern_notes": ["place order"],
            "market_context_notes": ["buy now"],
            "learning_review_points": ["sell now"],
            "warnings": ["trade now"],
        }
        result = summarize_learning_observation_intelligence(section)
        result_lower = result.lower()
        for term in EXECUTION_DANGEROUS_PHRASES:
            assert term not in result_lower, f"Found dangerous: {term}"

    def test_scalar_dangerous_in_section_sanitized(self):
        section = {
            "section_name": "LEARNING_OBSERVATION_INTELLIGENCE",
            "status": "enter now",
            "summary": "test",
            "observation_state": "REVIEW",
            "observation_count": 0,
            "feature_drift_items": [],
            "pattern_notes": [],
            "market_context_notes": [],
            "learning_review_points": [],
            "warnings": [],
        }
        result = summarize_learning_observation_intelligence(section)
        assert "enter now" not in result.lower()
        assert "[advisory text sanitized]" in result

    def test_list_dangerous_in_section_sanitized(self):
        section = {
            "section_name": "LEARNING_OBSERVATION_INTELLIGENCE",
            "status": "READY",
            "summary": "test",
            "observation_state": "STABLE",
            "observation_count": 1,
            "feature_drift_items": ["take trade"],
            "pattern_notes": [],
            "market_context_notes": [],
            "learning_review_points": [],
            "warnings": [],
        }
        result = summarize_learning_observation_intelligence(section)
        assert "take trade" not in result.lower()

    def test_final_fallback_removes_unsafe_text(self):
        section = {
            "section_name": "LEARNING_OBSERVATION_INTELLIGENCE",
            "status": "READY",
            "summary": "replace now",
            "observation_state": "STABLE",
            "observation_count": 0,
            "feature_drift_items": ["replace now"],
            "pattern_notes": [],
            "market_context_notes": [],
            "learning_review_points": [],
            "warnings": [],
        }
        result = summarize_learning_observation_intelligence(section)
        assert "replace now" not in result.lower()
        assert "advisory text sanitized" in result

    def test_learning_dangerous_sanitized_in_summary(self):
        section = build_learning_observation_intelligence(
            observations=["promote hypothesis"],
        )
        result = summarize_learning_observation_intelligence(section)
        assert "promote hypothesis" not in result.lower()

    def test_passive_labels_survive_in_summary(self):
        section = build_learning_observation_intelligence(
            observations=["test"],
        )
        result = summarize_learning_observation_intelligence(section)
        result_lower = result.lower()
        assert "no execution action" in result_lower
        assert "no learning mutation" in result_lower
        assert "advisory" in result_lower

    def test_status_sanitized_in_summary(self):
        section = {
            "section_name": "LEARNING_OBSERVATION_INTELLIGENCE",
            "status": "approve entry",
            "summary": "test",
            "observation_state": "STABLE",
            "observation_count": 0,
            "feature_drift_items": [],
            "pattern_notes": [],
            "market_context_notes": [],
            "learning_review_points": [],
            "warnings": [],
        }
        result = summarize_learning_observation_intelligence(section)
        assert "approve entry" not in result.lower()
        assert "[advisory text sanitized]" in result
