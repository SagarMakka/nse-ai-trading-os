from __future__ import annotations

from copy import deepcopy

import pytest

from app.phase4.entry_quality_intelligence import (
    SECTION_NAME,
    ADVISORY_ONLY,
    build_entry_quality_intelligence,
    summarize_entry_quality_intelligence,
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


class TestBuildEntryQualityIntelligence:
    def test_baseline_empty_input_returns_data_insufficient(self):
        result = build_entry_quality_intelligence()
        assert isinstance(result, dict)
        assert result["status"] == "DATA_INSUFFICIENT"
        assert result["advisory_only"] is True
        assert result["execution_action"] == "NONE"
        assert result["section_name"] == SECTION_NAME

    def test_all_required_keys_exist(self):
        result = build_entry_quality_intelligence()
        expected_keys = {
            "section_name", "status", "summary",
            "entry_quality_state", "entry_quality_score",
            "candidate_symbol", "confluence_evidence",
            "missing_evidence", "rejection_reasons",
            "entry_review_points", "warnings",
            "advisory_only", "execution_action",
        }
        assert result.keys() == expected_keys

    def test_meaningful_artifacts_return_ready(self):
        result = build_entry_quality_intelligence(
            candidate={"symbol": "RELIANCE", "confluence": ["Strong trend"]},
            setup_artifacts={"score": 75},
        )
        assert result["status"] == "READY"
        assert result["candidate_symbol"] == "RELIANCE"
        assert result["entry_quality_score"] == 75
        assert result["entry_quality_state"] == "STABLE"

    def test_rejection_reasons_cause_warn(self):
        result = build_entry_quality_intelligence(
            candidate={"symbol": "RELIANCE", "rejection_reasons": ["Low volume"]},
            trade_quality={"score": 60},
        )
        assert result["status"] == "WARN"

    def test_missing_evidence_cause_warn(self):
        result = build_entry_quality_intelligence(
            candidate={"symbol": "RELIANCE", "missing_evidence": ["No catalyst"]},
        )
        assert result["status"] == "WARN"

    def test_warnings_cause_warn(self):
        result = build_entry_quality_intelligence(
            candidate={"symbol": "RELIANCE"},
            warnings=["Market uncertainty"],
        )
        assert result["status"] == "WARN"

    def test_weak_score_causes_warn(self):
        result = build_entry_quality_intelligence(
            candidate={"symbol": "RELIANCE"},
            trade_quality={"score": 15},
        )
        assert result["status"] == "WARN"
        assert result["entry_quality_state"] in ("WEAK", "REVIEW")

    def test_malformed_inputs_do_not_raise(self):
        result = build_entry_quality_intelligence(
            candidate="not_a_dict",
            setup_artifacts=None,
            trade_quality={},
            evidence_board=[1, 2, 3],
            warnings="not_a_list",
        )
        assert isinstance(result, dict)
        assert result["status"] in ("DATA_INSUFFICIENT", "READY", "WARN")

    def test_none_all_inputs(self):
        result = build_entry_quality_intelligence(
            candidate=None,
            setup_artifacts=None,
            trade_quality=None,
            evidence_board=None,
            market_regime=None,
            current_day_pulse=None,
            warnings=None,
        )
        assert result["status"] == "DATA_INSUFFICIENT"

    def test_empty_dict_inputs(self):
        result = build_entry_quality_intelligence(
            candidate={},
            setup_artifacts={},
            trade_quality={},
        )
        assert result["status"] == "DATA_INSUFFICIENT"

    def test_list_as_input(self):
        result = build_entry_quality_intelligence(
            candidate=["RELIANCE"],
        )
        assert isinstance(result, dict)

    def test_int_as_input(self):
        result = build_entry_quality_intelligence(
            candidate=42,
        )
        assert isinstance(result, dict)

    def test_no_input_mutation(self):
        cand = {"symbol": "RELIANCE", "confluence": ["Strong trend"]}
        original = deepcopy(cand)
        build_entry_quality_intelligence(candidate=cand)
        assert cand == original

    def test_deterministic_output(self):
        kwargs = {
            "candidate": {"symbol": "RELIANCE"},
            "trade_quality": {"score": 70},
        }
        r1 = build_entry_quality_intelligence(**kwargs)
        r2 = build_entry_quality_intelligence(**kwargs)
        assert r1 == r2

    def test_advisory_only_true(self):
        result = build_entry_quality_intelligence()
        assert result["advisory_only"] is True

    def test_execution_action_none(self):
        result = build_entry_quality_intelligence()
        assert result["execution_action"] == "NONE"

    def test_score_from_trade_quality_score(self):
        result = build_entry_quality_intelligence(
            candidate={"symbol": "RELIANCE"},
            trade_quality={"quality_score": 88},
        )
        assert result["entry_quality_score"] == 88

    def test_score_from_trade_quality_trade_quality_score(self):
        result = build_entry_quality_intelligence(
            candidate={"symbol": "RELIANCE"},
            trade_quality={"trade_quality_score": 92},
        )
        assert result["entry_quality_score"] == 92

    def test_score_from_setup_artifacts(self):
        result = build_entry_quality_intelligence(
            candidate={"symbol": "RELIANCE"},
            setup_artifacts={"score": 65},
        )
        assert result["entry_quality_score"] == 65

    def test_score_from_evidence_board(self):
        result = build_entry_quality_intelligence(
            candidate={"symbol": "RELIANCE"},
            evidence_board={"score": 55},
        )
        assert result["entry_quality_score"] == 55

    def test_candidate_symbol_from_trading_symbol(self):
        result = build_entry_quality_intelligence(
            candidate={"trading_symbol": "RELIANCE-EQ"},
        )
        assert result["candidate_symbol"] == "RELIANCE-EQ"

    def test_candidate_symbol_from_setup_artifacts(self):
        result = build_entry_quality_intelligence(
            setup_artifacts={"symbol": "TCS"},
        )
        assert result["candidate_symbol"] == "TCS"

    def test_confluence_evidence_copied(self):
        result = build_entry_quality_intelligence(
            candidate={"symbol": "RELIANCE", "confluence": ["Strong momentum", "High volume"]},
        )
        assert "Strong momentum" in result["confluence_evidence"]
        assert "High volume" in result["confluence_evidence"]

    def test_confluence_from_supporting_factors(self):
        result = build_entry_quality_intelligence(
            candidate={"symbol": "RELIANCE", "supporting_factors": ["Trend alignment"]},
        )
        assert "Trend alignment" in result["confluence_evidence"]

    def test_confluence_from_positives(self):
        result = build_entry_quality_intelligence(
            candidate={"symbol": "RELIANCE", "positives": ["Good setup"]},
        )
        assert "Good setup" in result["confluence_evidence"]

    def test_missing_evidence_copied(self):
        result = build_entry_quality_intelligence(
            candidate={"symbol": "RELIANCE", "missing_evidence": ["No volume confirmation"]},
        )
        assert "No volume confirmation" in result["missing_evidence"]

    def test_rejection_reasons_copied(self):
        result = build_entry_quality_intelligence(
            candidate={"symbol": "RELIANCE", "rejection_reasons": ["Low ADTV"]},
        )
        assert "Low ADTV" in result["rejection_reasons"]

    def test_entry_review_points_populated(self):
        result = build_entry_quality_intelligence(
            candidate={"symbol": "RELIANCE", "rejection_reasons": ["No catalyst"]},
            warnings=["Data stale"],
        )
        assert len(result["entry_review_points"]) >= 1

    def test_scalar_dangerous_phrase_sanitized(self):
        result = build_entry_quality_intelligence(
            candidate={"symbol": "buy now"},
        )
        assert result["candidate_symbol"] == "[advisory text sanitized]"

    def test_list_dangerous_phrase_sanitized(self):
        result = build_entry_quality_intelligence(
            candidate={"symbol": "RELIANCE", "confluence": ["place order immediately"]},
        )
        for item in result["confluence_evidence"]:
            assert item == "[advisory text sanitized]" or "place order" not in item.lower()

    def test_summary_no_dangerous_phrases(self):
        result = build_entry_quality_intelligence(
            candidate={"symbol": "RELIANCE", "confluence": ["Strong trend"]},
        )
        summary_lower = result["summary"].lower()
        for term in DANGEROUS_PHRASES:
            assert term not in summary_lower, f"Found dangerous: {term}"

    def test_passive_labels_not_over_banned(self):
        result = build_entry_quality_intelligence(
            candidate={"symbol": "RELIANCE"},
        )
        output_str = str(result).lower()
        expected_labels = [
            "entry_quality",
            "execution_action",
            "advisory_only",
            "entry_review",
        ]
        for label in expected_labels:
            assert label in output_str, f"Missing passive label: {label}"
        assert "no execution action" in str(summarize_entry_quality_intelligence(result)).lower()

    def test_evidence_board_contributions(self):
        result = build_entry_quality_intelligence(
            candidate={"symbol": "RELIANCE"},
            evidence_board={"confluence": ["Sector strength"]},
        )
        assert result["status"] != "DATA_INSUFFICIENT"
        assert "Sector strength" in result["confluence_evidence"]


class TestSummarizeEntryQualityIntelligence:
    def test_none_input(self):
        result = summarize_entry_quality_intelligence(None)
        assert "no data" in result

    def test_empty_dict(self):
        result = summarize_entry_quality_intelligence({})
        assert "no data" in result

    def test_valid_section(self):
        section = build_entry_quality_intelligence(
            candidate={"symbol": "RELIANCE"},
            setup_artifacts={"score": 80},
        )
        result = summarize_entry_quality_intelligence(section)
        assert "Entry Quality Intelligence" in result
        assert "Advisory only" in result

    def test_summary_contains_advisory(self):
        section = build_entry_quality_intelligence(
            candidate={"symbol": "RELIANCE"},
        )
        result = summarize_entry_quality_intelligence(section)
        assert "advisory" in result.lower() or "Advisory" in result

    def test_summary_contains_no_execution_action(self):
        section = build_entry_quality_intelligence(
            candidate={"symbol": "RELIANCE"},
        )
        result = summarize_entry_quality_intelligence(section)
        assert "no execution action" in result.lower()

    def test_summary_no_dangerous_phrases(self):
        section = build_entry_quality_intelligence(
            candidate={"symbol": "RELIANCE"},
        )
        result = summarize_entry_quality_intelligence(section)
        result_lower = result.lower()
        for term in DANGEROUS_PHRASES:
            assert term not in result_lower, f"Found dangerous: {term}"

    def test_prebuilt_malicious_section_sanitized(self):
        section = {
            "section_name": "ENTRY_QUALITY_INTELLIGENCE",
            "status": "WARN",
            "summary": "entry quality review",
            "entry_quality_state": "REVIEW",
            "entry_quality_score": 50,
            "candidate_symbol": "exit now",
            "confluence_evidence": ["place order"],
            "missing_evidence": [],
            "rejection_reasons": ["buy now"],
            "entry_review_points": ["sell now"],
            "warnings": ["trade now"],
        }
        result = summarize_entry_quality_intelligence(section)
        result_lower = result.lower()
        for term in DANGEROUS_PHRASES:
            assert term not in result_lower, f"Found dangerous: {term}"

    def test_scalar_dangerous_in_section_sanitized(self):
        section = {
            "section_name": "ENTRY_QUALITY_INTELLIGENCE",
            "status": "READY",
            "summary": "entry quality",
            "entry_quality_state": "enter now",
            "entry_quality_score": None,
            "candidate_symbol": "TEST",
            "confluence_evidence": [],
            "missing_evidence": [],
            "rejection_reasons": [],
            "entry_review_points": [],
            "warnings": [],
        }
        result = summarize_entry_quality_intelligence(section)
        assert "enter now" not in result.lower()
        assert "[advisory text sanitized]" in result

    def test_list_dangerous_in_section_sanitized(self):
        section = {
            "section_name": "ENTRY_QUALITY_INTELLIGENCE",
            "status": "READY",
            "summary": "entry quality",
            "entry_quality_state": "STABLE",
            "entry_quality_score": 50,
            "candidate_symbol": "TEST",
            "confluence_evidence": ["take trade immediately"],
            "missing_evidence": [],
            "rejection_reasons": [],
            "entry_review_points": [],
            "warnings": [],
        }
        result = summarize_entry_quality_intelligence(section)
        assert "take trade" not in result.lower()

    def test_final_fallback_removes_unsafe_text(self):
        section = {
            "section_name": "ENTRY_QUALITY_INTELLIGENCE",
            "status": "READY",
            "summary": "replace now",
            "entry_quality_state": "STABLE",
            "entry_quality_score": 50,
            "candidate_symbol": "TEST",
            "confluence_evidence": [],
            "missing_evidence": [],
            "rejection_reasons": ["replace now"],
            "entry_review_points": [],
            "warnings": [],
        }
        result = summarize_entry_quality_intelligence(section)
        assert "replace now" not in result.lower()
        assert "advisory text sanitized" in result

    def test_passive_labels_survive_in_summary(self):
        section = build_entry_quality_intelligence(
            candidate={"symbol": "RELIANCE"},
        )
        result = summarize_entry_quality_intelligence(section)
        result_lower = result.lower()
        assert "entry_quality" not in result_lower or "entry quality" in result_lower
        assert "no execution action" in result_lower
        assert "advisory" in result_lower
