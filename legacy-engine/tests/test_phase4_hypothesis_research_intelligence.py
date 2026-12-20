from copy import deepcopy

import pytest

from app.phase4.hypothesis_research_intelligence import (
    SECTION_NAME,
    ADVISORY_ONLY,
    build_hypothesis_research_intelligence,
    summarize_hypothesis_research_intelligence,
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
    "hypothesis_research",
    "advisory_only",
    "execution_action",
    "learning_action",
    "mutation_allowed",
    "hypothesis_review",
    "research_quality",
    "supporting_evidence",
    "validation_notes",
    "replay_notes",
]


class TestBuildHypothesisResearchIntelligence:
    def test_baseline_empty_input_returns_data_insufficient(self):
        result = build_hypothesis_research_intelligence()
        assert isinstance(result, dict)
        assert result["status"] == "DATA_INSUFFICIENT"
        assert result["advisory_only"] is True
        assert result["execution_action"] == "NONE"
        assert result["learning_action"] == "NONE"
        assert result["mutation_allowed"] is False
        assert result["section_name"] == SECTION_NAME

    def test_all_required_keys_exist(self):
        result = build_hypothesis_research_intelligence()
        expected_keys = {
            "section_name", "status", "summary",
            "hypothesis_state", "hypothesis_count", "research_quality",
            "supporting_evidence", "weaknesses",
            "validation_notes", "replay_notes",
            "hypothesis_review_points", "warnings",
            "advisory_only", "execution_action",
            "learning_action", "mutation_allowed",
        }
        assert result.keys() == expected_keys

    def test_meaningful_input_returns_ready(self):
        result = build_hypothesis_research_intelligence(
            hypotheses=["H1"],
            evidence={"supporting_evidence": ["Strong correlation"]},
        )
        assert result["status"] == "READY"
        assert result["hypothesis_count"] == 1
        assert result["hypothesis_state"] == "STABLE"

    def test_hypothesis_count_correct(self):
        result = build_hypothesis_research_intelligence(
            hypotheses=["a", "b", "c"],
        )
        assert result["hypothesis_count"] == 3

    def test_research_quality_extraction(self):
        result = build_hypothesis_research_intelligence(
            hypotheses=["a"],
            evidence={"research_quality": "HIGH"},
        )
        assert result["research_quality"] == "HIGH"

    def test_research_quality_default_unknown(self):
        result = build_hypothesis_research_intelligence(
            hypotheses=["a"],
        )
        assert result["research_quality"] == "UNKNOWN"

    def test_weaknesses_cause_warn(self):
        result = build_hypothesis_research_intelligence(
            hypotheses=["a"],
            evidence={"weaknesses": ["Low sample size"]},
        )
        assert result["status"] == "WARN"

    def test_validation_notes_copied(self):
        result = build_hypothesis_research_intelligence(
            hypotheses=["a"],
            validation={"notes": ["Validation passed"]},
        )
        assert "Validation passed" in result["validation_notes"]

    def test_replay_notes_copied(self):
        result = build_hypothesis_research_intelligence(
            hypotheses=["a"],
            replay_results={"notes": ["Replay shows promise"]},
        )
        assert "Replay shows promise" in result["replay_notes"]

    def test_supporting_evidence_copied(self):
        result = build_hypothesis_research_intelligence(
            hypotheses=["a"],
            evidence={"supporting_evidence": ["Data supports hypothesis"]},
        )
        assert "Data supports hypothesis" in result["supporting_evidence"]

    def test_warnings_cause_warn(self):
        result = build_hypothesis_research_intelligence(
            hypotheses=["a"],
            warnings=["Data quality low"],
        )
        assert result["status"] == "WARN"

    def test_hypothesis_review_points_passive(self):
        result = build_hypothesis_research_intelligence(
            hypotheses=["a"],
            evidence={"supporting_evidence": ["Good data"]},
        )
        assert len(result["hypothesis_review_points"]) >= 1

    def test_malformed_inputs_do_not_raise(self):
        result = build_hypothesis_research_intelligence(
            hypotheses="not_a_list",
            validation=None,
            evidence={},
            replay_results=[1, 2],
            warnings="bad",
        )
        assert isinstance(result, dict)

    def test_none_all_inputs(self):
        result = build_hypothesis_research_intelligence(
            hypotheses=None,
            validation=None,
            evidence=None,
            replay_results=None,
            warnings=None,
        )
        assert result["status"] == "DATA_INSUFFICIENT"

    def test_empty_dict_inputs(self):
        result = build_hypothesis_research_intelligence(
            hypotheses=[],
            validation={},
            evidence={},
            replay_results={},
            warnings=[],
        )
        assert result["status"] == "DATA_INSUFFICIENT"

    def test_no_input_mutation(self):
        ev = {"supporting_evidence": ["Good"]}
        original = deepcopy(ev)
        build_hypothesis_research_intelligence(hypotheses=["a"], evidence=ev)
        assert ev == original

    def test_deterministic_output(self):
        kwargs = {
            "hypotheses": ["a"],
            "evidence": {"supporting_evidence": ["Good"]},
        }
        r1 = build_hypothesis_research_intelligence(**kwargs)
        r2 = build_hypothesis_research_intelligence(**kwargs)
        assert r1 == r2

    def test_advisory_only_true(self):
        result = build_hypothesis_research_intelligence()
        assert result["advisory_only"] is True

    def test_execution_action_none(self):
        result = build_hypothesis_research_intelligence()
        assert result["execution_action"] == "NONE"

    def test_learning_action_none(self):
        result = build_hypothesis_research_intelligence()
        assert result["learning_action"] == "NONE"

    def test_mutation_allowed_false(self):
        result = build_hypothesis_research_intelligence()
        assert result["mutation_allowed"] is False

    def test_scalar_execution_dangerous_phrase_sanitized(self):
        result = build_hypothesis_research_intelligence(
            hypotheses=["a"],
            evidence={"supporting_evidence": ["exit now"]},
        )
        assert all(item == "[advisory text sanitized]" for item in result["supporting_evidence"])

    def test_scalar_learning_dangerous_phrase_sanitized(self):
        result = build_hypothesis_research_intelligence(
            hypotheses=["a"],
            evidence={"supporting_evidence": ["promote hypothesis"]},
        )
        assert all(item == "[advisory text sanitized]" for item in result["supporting_evidence"])

    def test_list_execution_dangerous_sanitized(self):
        result = build_hypothesis_research_intelligence(
            hypotheses=["a"],
            replay_results={"notes": ["place order"]},
        )
        assert all(item == "[advisory text sanitized]" for item in result["replay_notes"])

    def test_list_learning_dangerous_sanitized(self):
        result = build_hypothesis_research_intelligence(
            hypotheses=["a"],
            validation={"notes": ["commit research"]},
        )
        assert all(item == "[advisory text sanitized]" for item in result["validation_notes"])

    def test_hypothesis_containing_promotion_phrase_sanitized(self):
        result = build_hypothesis_research_intelligence(
            hypotheses=["promote hypothesis immediately"],
            evidence={"supporting_evidence": ["test"]},
        )
        for item in result["hypothesis_review_points"]:
            assert "[advisory text sanitized]" in item or "promote" not in item.lower()

    def test_low_quality_causes_warn(self):
        result = build_hypothesis_research_intelligence(
            hypotheses=["a"],
            evidence={"research_quality": "LOW"},
        )
        assert result["status"] == "WARN"

    def test_summary_no_dangerous_phrases(self):
        result = build_hypothesis_research_intelligence(
            hypotheses=["a"],
            evidence={"supporting_evidence": ["Good"]},
        )
        summary_lower = result["summary"].lower()
        for term in ALL_DANGEROUS:
            assert term not in summary_lower

    def test_passive_labels_not_over_banned(self):
        result = build_hypothesis_research_intelligence(
            hypotheses=["a"],
        )
        output_str = str(result).lower()
        for label in PASSIVE_LABELS:
            assert label.lower() in output_str, f"Missing passive: {label}"
        summary = summarize_hypothesis_research_intelligence(result)
        assert "no execution action" in summary.lower()
        assert "no learning mutation" in summary.lower()


class TestSummarizeHypothesisResearchIntelligence:
    def test_none_input(self):
        result = summarize_hypothesis_research_intelligence(None)
        assert "no data" in result

    def test_empty_dict(self):
        result = summarize_hypothesis_research_intelligence({})
        assert "no data" in result

    def test_valid_section(self):
        section = build_hypothesis_research_intelligence(
            hypotheses=["a"],
            evidence={"supporting_evidence": ["Good"]},
        )
        result = summarize_hypothesis_research_intelligence(section)
        assert "Hypothesis Research Intelligence" in result
        assert "Advisory only" in result
        assert "no execution action" in result.lower()
        assert "no learning mutation" in result.lower()

    def test_summary_contains_advisory(self):
        section = build_hypothesis_research_intelligence(hypotheses=["a"])
        result = summarize_hypothesis_research_intelligence(section)
        assert "advisory" in result.lower() or "Advisory" in result

    def test_summary_contains_no_execution_action(self):
        section = build_hypothesis_research_intelligence(hypotheses=["a"])
        result = summarize_hypothesis_research_intelligence(section)
        assert "no execution action" in result.lower()

    def test_summary_contains_no_learning_mutation(self):
        section = build_hypothesis_research_intelligence(hypotheses=["a"])
        result = summarize_hypothesis_research_intelligence(section)
        assert "no learning mutation" in result.lower()

    def test_summary_no_dangerous_phrases(self):
        section = build_hypothesis_research_intelligence(hypotheses=["a"])
        result = summarize_hypothesis_research_intelligence(section)
        result_lower = result.lower()
        for term in ALL_DANGEROUS:
            assert term not in result_lower

    def test_prebuilt_malicious_section_sanitized(self):
        section = {
            "section_name": "HYPOTHESIS_RESEARCH_INTELLIGENCE",
            "status": "WARN",
            "summary": "hypothesis review",
            "hypothesis_state": "REVIEW",
            "hypothesis_count": 1,
            "research_quality": "LOW",
            "supporting_evidence": ["exit now"],
            "weaknesses": ["place order"],
            "validation_notes": ["buy now"],
            "replay_notes": ["sell now"],
            "hypothesis_review_points": ["trade now"],
            "warnings": ["close now"],
        }
        result = summarize_hypothesis_research_intelligence(section)
        result_lower = result.lower()
        for term in EXECUTION_DANGEROUS_PHRASES:
            assert term not in result_lower

    def test_scalar_dangerous_in_section_sanitized(self):
        section = {
            "section_name": "HYPOTHESIS_RESEARCH_INTELLIGENCE",
            "status": "enter now",
            "summary": "test",
            "hypothesis_state": "STABLE",
            "hypothesis_count": 0,
            "research_quality": "UNKNOWN",
            "supporting_evidence": [],
            "weaknesses": [],
            "validation_notes": [],
            "replay_notes": [],
            "hypothesis_review_points": [],
            "warnings": [],
        }
        result = summarize_hypothesis_research_intelligence(section)
        assert "enter now" not in result.lower()
        assert "[advisory text sanitized]" in result

    def test_list_dangerous_in_section_sanitized(self):
        section = {
            "section_name": "HYPOTHESIS_RESEARCH_INTELLIGENCE",
            "status": "READY",
            "summary": "test",
            "hypothesis_state": "STABLE",
            "hypothesis_count": 1,
            "research_quality": "MEDIUM",
            "supporting_evidence": ["take trade"],
            "weaknesses": [],
            "validation_notes": [],
            "replay_notes": [],
            "hypothesis_review_points": [],
            "warnings": [],
        }
        result = summarize_hypothesis_research_intelligence(section)
        assert "take trade" not in result.lower()

    def test_final_fallback_removes_unsafe_text(self):
        section = {
            "section_name": "HYPOTHESIS_RESEARCH_INTELLIGENCE",
            "status": "READY",
            "summary": "replace now",
            "hypothesis_state": "STABLE",
            "hypothesis_count": 0,
            "research_quality": "UNKNOWN",
            "supporting_evidence": ["replace now"],
            "weaknesses": [],
            "validation_notes": [],
            "replay_notes": [],
            "hypothesis_review_points": [],
            "warnings": [],
        }
        result = summarize_hypothesis_research_intelligence(section)
        assert "replace now" not in result.lower()
        assert "advisory text sanitized" in result

    def test_learning_dangerous_sanitized_in_summary(self):
        section = build_hypothesis_research_intelligence(
            hypotheses=["a"],
            evidence={"supporting_evidence": ["promote strategy"]},
        )
        result = summarize_hypothesis_research_intelligence(section)
        assert "promote strategy" not in result.lower()

    def test_passive_labels_survive_in_summary(self):
        section = build_hypothesis_research_intelligence(hypotheses=["a"])
        result = summarize_hypothesis_research_intelligence(section)
        result_lower = result.lower()
        assert "no execution action" in result_lower
        assert "no learning mutation" in result_lower
        assert "advisory" in result_lower
