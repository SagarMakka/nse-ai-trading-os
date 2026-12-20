from copy import deepcopy

import pytest

from app.phase4.confidence_calibration_intelligence import (
    SECTION_NAME,
    ADVISORY_ONLY,
    build_confidence_calibration_intelligence,
    summarize_confidence_calibration_intelligence,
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
    "confidence_calibration",
    "advisory_only",
    "execution_action",
    "learning_action",
    "mutation_allowed",
    "calibration_review",
    "confidence_band",
    "overconfidence_signals",
    "underconfidence_signals",
    "uncertainty_notes",
]


class TestBuildConfidenceCalibrationIntelligence:
    def test_baseline_empty_input_returns_data_insufficient(self):
        result = build_confidence_calibration_intelligence()
        assert isinstance(result, dict)
        assert result["status"] == "DATA_INSUFFICIENT"
        assert result["advisory_only"] is True
        assert result["execution_action"] == "NONE"
        assert result["learning_action"] == "NONE"
        assert result["mutation_allowed"] is False
        assert result["section_name"] == SECTION_NAME

    def test_all_required_keys_exist(self):
        result = build_confidence_calibration_intelligence()
        expected_keys = {
            "section_name", "status", "summary",
            "calibration_state", "prediction_count", "outcome_count",
            "confidence_band",
            "overconfidence_signals", "underconfidence_signals",
            "uncertainty_notes", "calibration_review_points",
            "warnings",
            "advisory_only", "execution_action",
            "learning_action", "mutation_allowed",
        }
        assert result.keys() == expected_keys

    def test_meaningful_input_returns_ready(self):
        result = build_confidence_calibration_intelligence(
            predictions=["pred1"],
            outcomes=["out1"],
            calibration={"confidence_band": "MEDIUM"},
        )
        assert result["status"] == "READY"
        assert result["prediction_count"] == 1
        assert result["outcome_count"] == 1
        assert result["calibration_state"] == "CALIBRATED"

    def test_prediction_count_correct(self):
        result = build_confidence_calibration_intelligence(
            predictions=["a", "b"],
            outcomes=["c"],
        )
        assert result["prediction_count"] == 2
        assert result["outcome_count"] == 1

    def test_confidence_band_extraction(self):
        result = build_confidence_calibration_intelligence(
            predictions=["a"],
            calibration={"confidence_band": "HIGH"},
        )
        assert result["confidence_band"] == "HIGH"

    def test_confidence_band_default_unknown(self):
        result = build_confidence_calibration_intelligence(
            predictions=["a"],
        )
        assert result["confidence_band"] == "UNKNOWN"

    def test_overconfidence_signals_cause_warn(self):
        result = build_confidence_calibration_intelligence(
            predictions=["a"],
            calibration={"overconfidence": ["Frequent high conf misses"]},
        )
        assert result["status"] == "WARN"
        assert result["calibration_state"] == "CALIBRATION_REVIEW"

    def test_underconfidence_signals_cause_warn(self):
        result = build_confidence_calibration_intelligence(
            predictions=["a"],
            calibration={"underconfidence": ["Low conf but correct"]},
        )
        assert result["status"] == "WARN"

    def test_uncertainty_notes_cause_warn(self):
        result = build_confidence_calibration_intelligence(
            predictions=["a"],
            calibration={"uncertainty": ["High variance in predictions"]},
        )
        assert result["status"] == "WARN"

    def test_calibration_review_points_passive(self):
        result = build_confidence_calibration_intelligence(
            predictions=["a"],
            calibration={"overconfidence": ["Overconfident on trend"]},
        )
        assert len(result["calibration_review_points"]) >= 1

    def test_warnings_cause_warn(self):
        result = build_confidence_calibration_intelligence(
            predictions=["a"],
            warnings=["Calibration data gap"],
        )
        assert result["status"] == "WARN"

    def test_malformed_inputs_do_not_raise(self):
        result = build_confidence_calibration_intelligence(
            predictions="not_a_list",
            outcomes=None,
            calibration={},
            confidence_stats=[1, 2],
            warnings="bad",
        )
        assert isinstance(result, dict)

    def test_none_all_inputs(self):
        result = build_confidence_calibration_intelligence(
            predictions=None,
            outcomes=None,
            calibration=None,
            confidence_stats=None,
            warnings=None,
        )
        assert result["status"] == "DATA_INSUFFICIENT"

    def test_empty_dict_inputs(self):
        result = build_confidence_calibration_intelligence(
            predictions=[],
            outcomes=[],
            calibration={},
            confidence_stats={},
            warnings=[],
        )
        assert result["status"] == "DATA_INSUFFICIENT"

    def test_no_input_mutation(self):
        cal = {"confidence_band": "HIGH"}
        original = deepcopy(cal)
        build_confidence_calibration_intelligence(
            predictions=["a"], calibration=cal,
        )
        assert cal == original

    def test_deterministic_output(self):
        kwargs = {
            "predictions": ["a"],
            "outcomes": ["b"],
            "calibration": {"confidence_band": "MEDIUM"},
        }
        r1 = build_confidence_calibration_intelligence(**kwargs)
        r2 = build_confidence_calibration_intelligence(**kwargs)
        assert r1 == r2

    def test_advisory_only_true(self):
        result = build_confidence_calibration_intelligence()
        assert result["advisory_only"] is True

    def test_execution_action_none(self):
        result = build_confidence_calibration_intelligence()
        assert result["execution_action"] == "NONE"

    def test_learning_action_none(self):
        result = build_confidence_calibration_intelligence()
        assert result["learning_action"] == "NONE"

    def test_mutation_allowed_false(self):
        result = build_confidence_calibration_intelligence()
        assert result["mutation_allowed"] is False

    def test_scalar_execution_dangerous_phrase_sanitized(self):
        result = build_confidence_calibration_intelligence(
            predictions=["a"],
            calibration={"overconfidence": ["exit now"]},
        )
        assert all(item == "[advisory text sanitized]" for item in result["overconfidence_signals"])

    def test_scalar_learning_dangerous_phrase_sanitized(self):
        result = build_confidence_calibration_intelligence(
            predictions=["a"],
            calibration={"overconfidence": ["change confidence"]},
        )
        assert all(item == "[advisory text sanitized]" for item in result["overconfidence_signals"])

    def test_change_confidence_phrase_sanitized(self):
        result = build_confidence_calibration_intelligence(
            predictions=["a"],
            calibration={"uncertainty": ["change threshold"]},
        )
        assert all(item == "[advisory text sanitized]" for item in result["uncertainty_notes"])

    def test_update_confidence_phrase_sanitized(self):
        result = build_confidence_calibration_intelligence(
            predictions=["a"],
            calibration={"underconfidence": ["update confidence"]},
        )
        assert all(item == "[advisory text sanitized]" for item in result["underconfidence_signals"])

    def test_list_execution_dangerous_sanitized(self):
        result = build_confidence_calibration_intelligence(
            predictions=["a"],
            calibration={"overconfidence": ["place order"]},
        )
        assert all(item == "[advisory text sanitized]" for item in result["overconfidence_signals"])

    def test_list_learning_dangerous_sanitized(self):
        result = build_confidence_calibration_intelligence(
            predictions=["a"],
            calibration={"underconfidence": ["write memory"]},
        )
        assert all(item == "[advisory text sanitized]" for item in result["underconfidence_signals"])

    def test_confidence_band_from_stats(self):
        result = build_confidence_calibration_intelligence(
            predictions=["a"],
            confidence_stats={"band": "LOW"},
        )
        assert result["confidence_band"] == "LOW"

    def test_over_confidence_alternative_key(self):
        result = build_confidence_calibration_intelligence(
            predictions=["a"],
            calibration={"over_confidence": ["Test signal"]},
        )
        assert "Test signal" in result["overconfidence_signals"]

    def test_summary_no_dangerous_phrases(self):
        result = build_confidence_calibration_intelligence(
            predictions=["a"],
            outcomes=["b"],
            calibration={"confidence_band": "MEDIUM"},
        )
        summary_lower = result["summary"].lower()
        for term in ALL_DANGEROUS:
            assert term not in summary_lower

    def test_passive_labels_not_over_banned(self):
        result = build_confidence_calibration_intelligence(
            predictions=["a"],
        )
        output_str = str(result).lower()
        for label in PASSIVE_LABELS:
            assert label.lower() in output_str, f"Missing passive: {label}"
        summary = summarize_confidence_calibration_intelligence(result)
        assert "no execution action" in summary.lower()
        assert "no learning mutation" in summary.lower()


class TestSummarizeConfidenceCalibrationIntelligence:
    def test_none_input(self):
        result = summarize_confidence_calibration_intelligence(None)
        assert "no data" in result

    def test_empty_dict(self):
        result = summarize_confidence_calibration_intelligence({})
        assert "no data" in result

    def test_valid_section(self):
        section = build_confidence_calibration_intelligence(
            predictions=["a"],
            outcomes=["b"],
            calibration={"confidence_band": "MEDIUM"},
        )
        result = summarize_confidence_calibration_intelligence(section)
        assert "Confidence Calibration Intelligence" in result
        assert "Advisory only" in result
        assert "no execution action" in result.lower()
        assert "no learning mutation" in result.lower()

    def test_summary_contains_advisory(self):
        section = build_confidence_calibration_intelligence(predictions=["a"])
        result = summarize_confidence_calibration_intelligence(section)
        assert "advisory" in result.lower() or "Advisory" in result

    def test_summary_contains_no_execution_action(self):
        section = build_confidence_calibration_intelligence(predictions=["a"])
        result = summarize_confidence_calibration_intelligence(section)
        assert "no execution action" in result.lower()

    def test_summary_contains_no_learning_mutation(self):
        section = build_confidence_calibration_intelligence(predictions=["a"])
        result = summarize_confidence_calibration_intelligence(section)
        assert "no learning mutation" in result.lower()

    def test_summary_no_dangerous_phrases(self):
        section = build_confidence_calibration_intelligence(predictions=["a"])
        result = summarize_confidence_calibration_intelligence(section)
        result_lower = result.lower()
        for term in ALL_DANGEROUS:
            assert term not in result_lower

    def test_prebuilt_malicious_section_sanitized(self):
        section = {
            "section_name": "CONFIDENCE_CALIBRATION_INTELLIGENCE",
            "status": "WARN",
            "summary": "calibration review",
            "calibration_state": "CALIBRATION_REVIEW",
            "prediction_count": 1,
            "outcome_count": 1,
            "confidence_band": "HIGH",
            "overconfidence_signals": ["exit now"],
            "underconfidence_signals": ["place order"],
            "uncertainty_notes": ["buy now"],
            "calibration_review_points": ["sell now"],
            "warnings": ["trade now"],
        }
        result = summarize_confidence_calibration_intelligence(section)
        result_lower = result.lower()
        for term in EXECUTION_DANGEROUS_PHRASES:
            assert term not in result_lower

    def test_scalar_dangerous_in_section_sanitized(self):
        section = {
            "section_name": "CONFIDENCE_CALIBRATION_INTELLIGENCE",
            "status": "enter now",
            "summary": "test",
            "calibration_state": "CALIBRATED",
            "prediction_count": 0,
            "outcome_count": 0,
            "confidence_band": "UNKNOWN",
            "overconfidence_signals": [],
            "underconfidence_signals": [],
            "uncertainty_notes": [],
            "calibration_review_points": [],
            "warnings": [],
        }
        result = summarize_confidence_calibration_intelligence(section)
        assert "enter now" not in result.lower()
        assert "[advisory text sanitized]" in result

    def test_list_dangerous_in_section_sanitized(self):
        section = {
            "section_name": "CONFIDENCE_CALIBRATION_INTELLIGENCE",
            "status": "READY",
            "summary": "test",
            "calibration_state": "CALIBRATED",
            "prediction_count": 1,
            "outcome_count": 1,
            "confidence_band": "MEDIUM",
            "overconfidence_signals": ["take trade"],
            "underconfidence_signals": [],
            "uncertainty_notes": [],
            "calibration_review_points": [],
            "warnings": [],
        }
        result = summarize_confidence_calibration_intelligence(section)
        assert "take trade" not in result.lower()

    def test_final_fallback_removes_unsafe_text(self):
        section = {
            "section_name": "CONFIDENCE_CALIBRATION_INTELLIGENCE",
            "status": "READY",
            "summary": "replace now",
            "calibration_state": "CALIBRATED",
            "prediction_count": 0,
            "outcome_count": 0,
            "confidence_band": "UNKNOWN",
            "overconfidence_signals": ["replace now"],
            "underconfidence_signals": [],
            "uncertainty_notes": [],
            "calibration_review_points": [],
            "warnings": [],
        }
        result = summarize_confidence_calibration_intelligence(section)
        assert "replace now" not in result.lower()
        assert "advisory text sanitized" in result

    def test_learning_dangerous_sanitized_in_summary(self):
        section = build_confidence_calibration_intelligence(
            predictions=["a"],
            calibration={"overconfidence": ["change confidence"]},
        )
        result = summarize_confidence_calibration_intelligence(section)
        assert "change confidence" not in result.lower()

    def test_passive_labels_survive_in_summary(self):
        section = build_confidence_calibration_intelligence(predictions=["a"])
        result = summarize_confidence_calibration_intelligence(section)
        result_lower = result.lower()
        assert "no execution action" in result_lower
        assert "no learning mutation" in result_lower
        assert "advisory" in result_lower
