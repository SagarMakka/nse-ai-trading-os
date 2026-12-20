from copy import deepcopy

import pytest

from app.phase4.research_loop_intelligence import (
    SECTION_NAME,
    ADVISORY_ONLY,
    build_research_loop_intelligence,
    summarize_research_loop_intelligence,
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
    "research_loop",
    "advisory_only",
    "execution_action",
    "learning_action",
    "mutation_allowed",
    "research_review",
    "research_priorities",
    "blocking_factors",
    "calibration_priorities",
    "hypothesis_priorities",
    "replay_review_points",
]


class TestBuildResearchLoopIntelligence:
    def test_baseline_empty_input_returns_data_insufficient(self):
        result = build_research_loop_intelligence()
        assert isinstance(result, dict)
        assert result["status"] == "DATA_INSUFFICIENT"
        assert result["advisory_only"] is True
        assert result["execution_action"] == "NONE"
        assert result["learning_action"] == "NONE"
        assert result["mutation_allowed"] is False
        assert result["section_name"] == SECTION_NAME

    def test_all_required_keys_exist(self):
        result = build_research_loop_intelligence()
        expected_keys = {
            "section_name", "status", "summary",
            "research_loop_state", "priority_count",
            "research_priorities", "blocking_factors",
            "calibration_priorities", "hypothesis_priorities",
            "replay_review_points", "research_review_points",
            "warnings",
            "advisory_only", "execution_action",
            "learning_action", "mutation_allowed",
        }
        assert result.keys() == expected_keys

    def test_meaningful_input_returns_ready(self):
        result = build_research_loop_intelligence(
            learning_observation={"review_points": ["Review observation data"]},
        )
        assert result["status"] == "READY"
        assert result["research_loop_state"] == "STABLE"

    def test_priority_count_correct(self):
        result = build_research_loop_intelligence(
            learning_observation={"review_points": ["A", "B"]},
            outcome_attribution={"review_points": ["C"]},
        )
        assert result["priority_count"] >= 3

    def test_research_priorities_copied(self):
        result = build_research_loop_intelligence(
            learning_observation={"review_points": ["Investigate drift"]},
        )
        assert "Investigate drift" in result["research_priorities"]

    def test_blocking_factors_cause_warn(self):
        result = build_research_loop_intelligence(
            learning_observation={"review_points": ["test"]},
            warnings=["Data pipeline blocked"],
        )
        assert result["status"] == "WARN"

    def test_blocking_factors_from_containers(self):
        result = build_research_loop_intelligence(
            learning_observation={"warnings": ["API limit reached"]},
        )
        assert "API limit reached" in result["blocking_factors"]

    def test_calibration_priorities_copied(self):
        result = build_research_loop_intelligence(
            confidence_calibration={"calibration_review_points": ["Recalibrate confidence bands"]},
        )
        assert "Recalibrate confidence bands" in result["calibration_priorities"]

    def test_hypothesis_priorities_copied(self):
        result = build_research_loop_intelligence(
            hypothesis_research={"hypothesis_review_points": ["Test new hypothesis"]},
        )
        assert "Test new hypothesis" in result["hypothesis_priorities"]

    def test_replay_review_points_copied(self):
        result = build_research_loop_intelligence(
            replay_review={"review_points": ["Replay failed scenario"]},
        )
        assert "Replay failed scenario" in result["replay_review_points"]

    def test_research_review_points_passive(self):
        result = build_research_loop_intelligence(
            learning_observation={"review_points": ["Check data quality"]},
        )
        assert len(result["research_review_points"]) >= 1

    def test_warnings_cause_warn(self):
        result = build_research_loop_intelligence(
            learning_observation={"review_points": ["test"]},
            warnings=["Research data unavailable"],
        )
        assert result["status"] == "WARN"

    def test_malformed_inputs_do_not_raise(self):
        result = build_research_loop_intelligence(
            learning_observation="bad",
            outcome_attribution=None,
            hypothesis_research={},
            confidence_calibration=[1, 2],
            replay_review="bad",
            warnings="bad",
        )
        assert isinstance(result, dict)

    def test_none_all_inputs(self):
        result = build_research_loop_intelligence(
            learning_observation=None,
            outcome_attribution=None,
            hypothesis_research=None,
            confidence_calibration=None,
            replay_review=None,
            warnings=None,
        )
        assert result["status"] == "DATA_INSUFFICIENT"

    def test_empty_dict_inputs(self):
        result = build_research_loop_intelligence(
            learning_observation={},
            outcome_attribution={},
            hypothesis_research={},
            confidence_calibration={},
            replay_review={},
            warnings=[],
        )
        assert result["status"] == "DATA_INSUFFICIENT"

    def test_no_input_mutation(self):
        lo = {"review_points": ["Check data"]}
        original = deepcopy(lo)
        build_research_loop_intelligence(learning_observation=lo)
        assert lo == original

    def test_deterministic_output(self):
        kwargs = {
            "learning_observation": {"review_points": ["Check data"]},
        }
        r1 = build_research_loop_intelligence(**kwargs)
        r2 = build_research_loop_intelligence(**kwargs)
        assert r1 == r2

    def test_advisory_only_true(self):
        result = build_research_loop_intelligence()
        assert result["advisory_only"] is True

    def test_execution_action_none(self):
        result = build_research_loop_intelligence()
        assert result["execution_action"] == "NONE"

    def test_learning_action_none(self):
        result = build_research_loop_intelligence()
        assert result["learning_action"] == "NONE"

    def test_mutation_allowed_false(self):
        result = build_research_loop_intelligence()
        assert result["mutation_allowed"] is False

    def test_scalar_execution_dangerous_phrase_sanitized(self):
        result = build_research_loop_intelligence(
            learning_observation={"review_points": ["exit now"]},
        )
        assert all(item == "[advisory text sanitized]" for item in result["research_priorities"])

    def test_scalar_learning_dangerous_phrase_sanitized(self):
        result = build_research_loop_intelligence(
            learning_observation={"review_points": ["promote now"]},
        )
        assert all(item == "[advisory text sanitized]" for item in result["research_priorities"])

    def test_promote_phrase_sanitized(self):
        result = build_research_loop_intelligence(
            hypothesis_research={"hypothesis_review_points": ["promote hypothesis"]},
        )
        assert all(item == "[advisory text sanitized]" for item in result["hypothesis_priorities"])

    def test_apply_phrase_sanitized(self):
        result = build_research_loop_intelligence(
            confidence_calibration={"calibration_review_points": ["apply learning"]},
        )
        assert all(item == "[advisory text sanitized]" for item in result["calibration_priorities"])

    def test_write_source_phrase_sanitized(self):
        result = build_research_loop_intelligence(
            replay_review={"review_points": ["write source"]},
        )
        assert all(item == "[advisory text sanitized]" for item in result["replay_review_points"])

    def test_list_execution_dangerous_sanitized(self):
        result = build_research_loop_intelligence(
            outcome_attribution={"review_points": ["place order"]},
        )
        assert all(item == "[advisory text sanitized]" for item in result["research_priorities"])

    def test_list_learning_dangerous_sanitized(self):
        result = build_research_loop_intelligence(
            learning_observation={"review_points": ["write memory"]},
        )
        assert all(item == "[advisory text sanitized]" for item in result["research_priorities"])

    def test_summary_no_dangerous_phrases(self):
        result = build_research_loop_intelligence(
            learning_observation={"review_points": ["Check data"]},
        )
        summary_lower = result["summary"].lower()
        for term in ALL_DANGEROUS:
            assert term not in summary_lower

    def test_passive_labels_not_over_banned(self):
        result = build_research_loop_intelligence(
            learning_observation={"review_points": ["test"]},
        )
        output_str = str(result).lower()
        for label in PASSIVE_LABELS:
            assert label.lower() in output_str, f"Missing passive: {label}"
        summary = summarize_research_loop_intelligence(result)
        assert "no execution action" in summary.lower()
        assert "no learning mutation" in summary.lower()


class TestSummarizeResearchLoopIntelligence:
    def test_none_input(self):
        result = summarize_research_loop_intelligence(None)
        assert "no data" in result

    def test_empty_dict(self):
        result = summarize_research_loop_intelligence({})
        assert "no data" in result

    def test_valid_section(self):
        section = build_research_loop_intelligence(
            learning_observation={"review_points": ["Check data"]},
        )
        result = summarize_research_loop_intelligence(section)
        assert "Research Loop Intelligence" in result
        assert "Advisory only" in result
        assert "no execution action" in result.lower()
        assert "no learning mutation" in result.lower()

    def test_summary_contains_advisory(self):
        section = build_research_loop_intelligence(
            learning_observation={"review_points": ["test"]},
        )
        result = summarize_research_loop_intelligence(section)
        assert "advisory" in result.lower() or "Advisory" in result

    def test_summary_contains_no_execution_action(self):
        section = build_research_loop_intelligence(
            learning_observation={"review_points": ["test"]},
        )
        result = summarize_research_loop_intelligence(section)
        assert "no execution action" in result.lower()

    def test_summary_contains_no_learning_mutation(self):
        section = build_research_loop_intelligence(
            learning_observation={"review_points": ["test"]},
        )
        result = summarize_research_loop_intelligence(section)
        assert "no learning mutation" in result.lower()

    def test_summary_no_dangerous_phrases(self):
        section = build_research_loop_intelligence(
            learning_observation={"review_points": ["test"]},
        )
        result = summarize_research_loop_intelligence(section)
        result_lower = result.lower()
        for term in ALL_DANGEROUS:
            assert term not in result_lower

    def test_prebuilt_malicious_section_sanitized(self):
        section = {
            "section_name": "RESEARCH_LOOP_INTELLIGENCE",
            "status": "WARN",
            "summary": "research review",
            "research_loop_state": "REVIEW",
            "priority_count": 1,
            "research_priorities": ["exit now"],
            "blocking_factors": ["place order"],
            "calibration_priorities": ["buy now"],
            "hypothesis_priorities": ["sell now"],
            "replay_review_points": ["trade now"],
            "research_review_points": ["close now"],
            "warnings": ["enter now"],
        }
        result = summarize_research_loop_intelligence(section)
        result_lower = result.lower()
        for term in EXECUTION_DANGEROUS_PHRASES:
            assert term not in result_lower

    def test_scalar_dangerous_in_section_sanitized(self):
        section = {
            "section_name": "RESEARCH_LOOP_INTELLIGENCE",
            "status": "enter now",
            "summary": "test",
            "research_loop_state": "STABLE",
            "priority_count": 0,
            "research_priorities": [],
            "blocking_factors": [],
            "calibration_priorities": [],
            "hypothesis_priorities": [],
            "replay_review_points": [],
            "research_review_points": [],
            "warnings": [],
        }
        result = summarize_research_loop_intelligence(section)
        assert "enter now" not in result.lower()
        assert "[advisory text sanitized]" in result

    def test_list_dangerous_in_section_sanitized(self):
        section = {
            "section_name": "RESEARCH_LOOP_INTELLIGENCE",
            "status": "READY",
            "summary": "test",
            "research_loop_state": "STABLE",
            "priority_count": 1,
            "research_priorities": ["take trade"],
            "blocking_factors": [],
            "calibration_priorities": [],
            "hypothesis_priorities": [],
            "replay_review_points": [],
            "research_review_points": [],
            "warnings": [],
        }
        result = summarize_research_loop_intelligence(section)
        assert "take trade" not in result.lower()

    def test_final_fallback_removes_unsafe_text(self):
        section = {
            "section_name": "RESEARCH_LOOP_INTELLIGENCE",
            "status": "READY",
            "summary": "replace now",
            "research_loop_state": "STABLE",
            "priority_count": 0,
            "research_priorities": ["replace now"],
            "blocking_factors": [],
            "calibration_priorities": [],
            "hypothesis_priorities": [],
            "replay_review_points": [],
            "research_review_points": [],
            "warnings": [],
        }
        result = summarize_research_loop_intelligence(section)
        assert "replace now" not in result.lower()
        assert "advisory text sanitized" in result

    def test_learning_dangerous_sanitized_in_summary(self):
        section = build_research_loop_intelligence(
            learning_observation={"review_points": ["promote hypothesis"]},
        )
        result = summarize_research_loop_intelligence(section)
        assert "promote hypothesis" not in result.lower()

    def test_passive_labels_survive_in_summary(self):
        section = build_research_loop_intelligence(
            learning_observation={"review_points": ["test"]},
        )
        result = summarize_research_loop_intelligence(section)
        result_lower = result.lower()
        assert "no execution action" in result_lower
        assert "no learning mutation" in result_lower
        assert "advisory" in result_lower
