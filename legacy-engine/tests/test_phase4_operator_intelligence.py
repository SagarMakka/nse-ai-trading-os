from __future__ import annotations

from copy import deepcopy

import pytest

from app.phase4.operator_intelligence import (
    SECTION_NAME,
    ADVISORY_ONLY,
    safe_dict,
    safe_list,
    safe_str,
    build_operator_intelligence_pack,
    summarize_operator_intelligence,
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
]


class TestSafeHelpers:
    def test_safe_dict_none(self):
        assert safe_dict(None) == {}

    def test_safe_dict_dict(self):
        assert safe_dict({"a": 1}) == {"a": 1}

    def test_safe_dict_list(self):
        assert safe_dict([1, 2]) == {}

    def test_safe_list_none(self):
        assert safe_list(None) == []

    def test_safe_list_list(self):
        assert safe_list([1, 2]) == [1, 2]

    def test_safe_list_dict(self):
        assert safe_list({"a": 1}) == []

    def test_safe_str_none(self):
        assert safe_str(None) == ""

    def test_safe_str_value(self):
        assert safe_str("hello") == "hello"

    def test_safe_str_int(self):
        assert safe_str(42) == "42"

    def test_safe_str_default(self):
        assert safe_str(None, "fallback") == "fallback"


class TestBuildOperatorIntelligencePack:
    def test_baseline_empty_input_returns_data_insufficient(self):
        result = build_operator_intelligence_pack()
        assert isinstance(result, dict)
        assert result["status"] == "DATA_INSUFFICIENT"
        assert result["advisory_only"] is True
        assert result["execution_action"] == "NONE"
        assert result["section_name"] == SECTION_NAME

    def test_all_required_keys_exist(self):
        result = build_operator_intelligence_pack()
        expected_keys = {
            "section_name", "status", "summary", "regime", "pulse",
            "evidence", "playbook", "governance", "replacement",
            "trade_quality", "smart_exit", "runtime_health",
            "warnings", "operator_notes", "advisory_only",
            "execution_action",
        }
        assert result.keys() == expected_keys

    def test_meaningful_artifacts_return_ready(self):
        result = build_operator_intelligence_pack(
            market_regime={"regime": "TRENDING_UP", "regime_quality": "HIGH"},
            current_day_pulse={"pulse_status": "OK"},
        )
        assert result["status"] == "READY"

    def test_warning_artifact_returns_warn(self):
        result = build_operator_intelligence_pack(
            warnings=["SOME_WARNING"],
        )
        assert result["status"] == "WARN"

    def test_blocked_replacement_signal_returns_warn(self):
        result = build_operator_intelligence_pack(
            replacement_advisory={"status": "BLOCKED"},
        )
        assert result["status"] == "WARN"

    def test_rejected_playbook_signal_returns_warn(self):
        result = build_operator_intelligence_pack(
            playbook_route={"route_status": "REJECTED"},
        )
        assert result["status"] == "WARN"

    def test_malformed_inputs_do_not_raise(self):
        result = build_operator_intelligence_pack(
            market_regime="not_a_dict",
            current_day_pulse=None,
            evidence_board=[1, 2, 3],
            playbook_route=42,
            warnings="not_a_list",
        )
        assert isinstance(result, dict)
        assert result["status"] in ("DATA_INSUFFICIENT", "READY", "WARN")

    def test_warnings_list_copied(self):
        original_warnings = ["WARN_A", "WARN_B"]
        result = build_operator_intelligence_pack(
            warnings=original_warnings,
        )
        assert result["warnings"] == original_warnings
        original_warnings.append("WARN_C")
        assert result["warnings"] != original_warnings

    def test_no_input_mutation(self):
        regime = {"regime": "TRENDING_UP", "regime_quality": "HIGH"}
        original = deepcopy(regime)
        build_operator_intelligence_pack(market_regime=regime)
        assert regime == original

    def test_deterministic_output(self):
        kwargs = {
            "market_regime": {"regime": "TRENDING_UP", "regime_quality": "HIGH"},
            "warnings": ["test_warning"],
        }
        r1 = build_operator_intelligence_pack(**kwargs)
        r2 = build_operator_intelligence_pack(**kwargs)
        assert r1 == r2

    def test_summary_contains_advisory_wording(self):
        result = build_operator_intelligence_pack(
            market_regime={"regime": "TRENDING_UP", "regime_quality": "HIGH"},
        )
        assert "advisory" in result["summary"].lower() or "intelligence" in result["summary"].lower()

    def test_summary_has_no_actionable_language(self):
        actionable = [
            "replace now", "apply replacement", "execute swap", "swap now",
            "trade now", "place order", "send order", "modify order",
            "cancel order", "buy now", "sell now",
        ]
        result = build_operator_intelligence_pack(
            market_regime={"regime": "TRENDING_UP", "regime_quality": "HIGH"},
        )
        summary_lower = result["summary"].lower()
        for term in actionable:
            assert term not in summary_lower, f"Found actionable term: {term}"

    def test_operator_notes_no_execution_instruction(self):
        result = build_operator_intelligence_pack(
            market_regime={"regime": "TRENDING_UP", "regime_quality": "HIGH"},
        )
        for note in result["operator_notes"]:
            note_lower = note.lower()
            assert "buy" not in note_lower or "review" in note_lower
            assert "sell" not in note_lower or "review" in note_lower


class TestSummarizeOperatorIntelligence:
    def test_none_input(self):
        result = summarize_operator_intelligence(None)
        assert "no data" in result

    def test_empty_dict(self):
        result = summarize_operator_intelligence({})
        assert "no data" in result

    def test_valid_pack(self):
        pack = build_operator_intelligence_pack(
            market_regime={"regime": "TRENDING_UP", "regime_quality": "HIGH"},
        )
        result = summarize_operator_intelligence(pack)
        assert "Operator Intelligence" in result
        assert "Advisory only" in result

    def test_summary_no_actionable_language(self):
        pack = build_operator_intelligence_pack(
            market_regime={"regime": "TRENDING_UP", "regime_quality": "HIGH"},
        )
        result = summarize_operator_intelligence(pack)
        result_lower = result.lower()
        for term in DANGEROUS_PHRASES:
            assert term not in result_lower, f"Found actionable term: {term}"


class TestActionablePhraseSanitization:
    def test_actionable_warning_sanitized_in_pack(self):
        pack = build_operator_intelligence_pack(
            warnings=["please place order now"],
        )
        for w in pack["warnings"]:
            assert "place order" not in w.lower()
            assert "buy now" not in w.lower()
            assert "sell now" not in w.lower()

    def test_actionable_warning_sanitized_in_summary(self):
        pack = build_operator_intelligence_pack(
            warnings=["execute swap immediately"],
        )
        result = summarize_operator_intelligence(pack)
        result_lower = result.lower()
        for term in DANGEROUS_PHRASES:
            assert term not in result_lower, f"Found actionable term: {term}"

    def test_actionable_notes_sanitized_in_summary(self):
        pack = {
            "section_name": "OPERATOR_INTELLIGENCE",
            "status": "WARN",
            "summary": "review advisory",
            "warnings": ["test"],
            "operator_notes": ["Operator review: you must replace now"],
        }
        result = summarize_operator_intelligence(pack)
        result_lower = result.lower()
        for term in DANGEROUS_PHRASES:
            assert term not in result_lower, f"Found actionable term: {term}"

    def test_prebuilt_malicious_pack_sanitized(self):
        pack = {
            "section_name": "OPERATOR_INTELLIGENCE",
            "status": "WARN",
            "summary": "apply replacement immediately",
            "warnings": ["trade now", "buy now"],
            "operator_notes": ["sell now"],
        }
        result = summarize_operator_intelligence(pack)
        result_lower = result.lower()
        for term in DANGEROUS_PHRASES:
            assert term not in result_lower, f"Found actionable term: {term}"

    def test_no_dangerous_phrase_in_summarize_output(self):
        pack = {
            "section_name": "OPERATOR_INTELLIGENCE",
            "status": "WARN",
            "summary": "replace now and cancel order",
            "warnings": ["swap now", "modify order"],
            "operator_notes": ["send order immediately"],
        }
        result = summarize_operator_intelligence(pack)
        result_lower = result.lower()
        for term in DANGEROUS_PHRASES:
            assert term not in result_lower, f"Found actionable term: {term}"

    def test_prebuilt_pack_status_buy_now_sanitized(self):
        pack = {
            "section_name": "OPERATOR_INTELLIGENCE",
            "status": "buy now",
            "summary": "test advisory",
            "warnings": ["test warning"],
            "operator_notes": ["test note"],
        }
        result = summarize_operator_intelligence(pack)
        result_lower = result.lower()
        assert "buy now" not in result_lower
        assert "[advisory text sanitized]" in result_lower

    def test_prebuilt_pack_all_dangerous_statuses_absent(self):
        for phrase in DANGEROUS_PHRASES:
            pack = {
                "section_name": "OPERATOR_INTELLIGENCE",
                "status": phrase,
                "summary": "test",
                "warnings": [],
                "operator_notes": [],
            }
            result = summarize_operator_intelligence(pack)
            result_lower = result.lower()
            assert phrase not in result_lower, f"Found dangerous phrase in status: {phrase}"
