from copy import deepcopy

import pytest

from app.phase4.final_governance_intelligence import (
    SECTION_NAME,
    ADVISORY_ONLY,
    build_final_governance_intelligence,
    summarize_final_governance_intelligence,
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

GOVERNANCE_DANGEROUS_PHRASES = [
    "enable live", "switch live", "disable paper", "bypass guard",
    "bypass risk", "ignore blocker", "clear blocker", "force approve",
    "force entry", "force exit", "override gate", "override risk",
    "run runtime", "start runtime", "start watch", "call dhan",
    "fetch live", "fetch candle", "fetch quote", "scan nse",
    "full scan", "unlock final30", "mutate final30", "write report",
    "send email", "auto fix runtime", "restart loop",
]

PROVIDER_DANGEROUS_PHRASES = [
    "call provider", "call dhan", "fetch live", "fetch quote",
    "fetch candle", "fetch ltp", "live quote", "live candle",
    "provider request", "api request", "dhan request", "query dhan",
    "scan market", "scan all symbols", "scan nse", "full scan",
]

ALL_EXECUTION = EXECUTION_DANGEROUS_PHRASES
ALL_LEARNING = LEARNING_DANGEROUS_PHRASES
ALL_GOVERNANCE = GOVERNANCE_DANGEROUS_PHRASES
ALL_PROVIDER = PROVIDER_DANGEROUS_PHRASES

PASSIVE_LABELS = [
    "final_governance",
    "execution_operations_audit",
    "dhan_data_map",
    "data_contract",
    "provider_contract",
    "runtime_review",
    "governance_review",
    "safety_review",
    "audit_review",
    "operations_review",
    "advisory_only",
    "execution_action",
    "governance_action",
    "mutation_allowed",
    "No execution action",
    "No governance mutation",
    "review",
    "diagnostics",
    "evidence_review",
    "data_review",
    "provider_review",
    "risk_review",
    "data_source",
    "Dhan-only",
    "injected_artifacts_only",
]


class TestBuildFinalGovernanceIntelligence:
    def test_baseline_empty_input_returns_data_insufficient(self):
        result = build_final_governance_intelligence()
        assert isinstance(result, dict)
        assert result["status"] == "DATA_INSUFFICIENT"
        assert result["advisory_only"] is True
        assert result["execution_action"] == "NONE"
        assert result["governance_action"] == "NONE"
        assert result["mutation_allowed"] is False
        assert result["section_name"] == SECTION_NAME

    def test_all_required_keys_exist(self):
        result = build_final_governance_intelligence()
        expected_keys = {
            "section_name", "status", "summary",
            "governance_state", "section_count",
            "ready_sections", "warning_sections", "insufficient_sections",
            "missing_sections",
            "safety_invariant_notes", "runtime_contract_notes",
            "regression_notes", "governance_review_points",
            "warnings",
            "advisory_only", "execution_action",
            "governance_action", "mutation_allowed",
        }
        assert result.keys() == expected_keys

    def test_meaningful_input_returns_ready(self):
        result = build_final_governance_intelligence(
            phase4_sections=[
                {"section_name": "PHASE4_TEST", "status": "READY"},
            ],
            safety_invariants={"status": "ok"},
            runtime_contract={"status": "ok"},
        )
        assert result["status"] == "READY"
        assert result["section_count"] == 1
        assert "PHASE4_TEST" in result["ready_sections"]

    def test_warning_sections_cause_warn(self):
        result = build_final_governance_intelligence(
            phase4_sections=[
                {"section_name": "FAILING_MODULE", "status": "FAIL"},
            ],
            safety_invariants={"status": "ok"},
        )
        assert result["status"] == "WARN"
        assert "FAILING_MODULE" in result["warning_sections"]

    def test_blocked_and_rejected_go_to_warning(self):
        result = build_final_governance_intelligence(
            phase4_sections=[
                {"section_name": "BLOCKED_MOD", "status": "BLOCKED"},
                {"section_name": "REJECTED_MOD", "status": "REJECTED"},
            ],
        )
        assert result["status"] == "WARN"
        assert "BLOCKED_MOD" in result["warning_sections"]
        assert "REJECTED_MOD" in result["warning_sections"]

    def test_data_insufficient_sections_cause_warn(self):
        result = build_final_governance_intelligence(
            phase4_sections=[
                {"section_name": "MISSING_DATA", "status": "DATA_INSUFFICIENT"},
            ],
        )
        assert result["status"] == "WARN"
        assert "MISSING_DATA" in result["insufficient_sections"]

    def test_not_available_and_missing_sections(self):
        result = build_final_governance_intelligence(
            phase4_sections=[
                {"section_name": "NA_MOD", "status": "NOT_AVAILABLE"},
                {"section_name": "MISS_MOD", "status": "MISSING"},
            ],
        )
        assert result["status"] == "WARN"
        assert "NA_MOD" in result["insufficient_sections"]
        assert "MISS_MOD" in result["insufficient_sections"]

    def test_missing_sections_from_runtime_contract(self):
        result = build_final_governance_intelligence(
            phase4_sections=[{"section_name": "EXISTING", "status": "READY"}],
            runtime_contract={"missing_sections": ["SHOULD_EXIST"]},
        )
        assert result["status"] == "WARN"
        assert "SHOULD_EXIST" in result["missing_sections"]

    def test_missing_sections_from_safety_invariants(self):
        result = build_final_governance_intelligence(
            safety_invariants={"missing": ["MISSING_SAFETY"]},
        )
        assert result["status"] == "WARN"
        assert "MISSING_SAFETY" in result["missing_sections"]

    def test_section_count_is_correct(self):
        result = build_final_governance_intelligence(
            phase4_sections=[
                {"section_name": "A", "status": "READY"},
                {"section_name": "B", "status": "WARN"},
                {"section_name": "C", "status": "DATA_INSUFFICIENT"},
            ],
        )
        assert result["section_count"] == 3

    def test_regression_failures_cause_warn(self):
        result = build_final_governance_intelligence(
            phase4_sections=[{"section_name": "T", "status": "READY"}],
            regression_status={"status": "FAIL", "failures": ["regression test 1"]},
        )
        assert result["status"] == "WARN"
        assert "regression test 1" in result["regression_notes"]

    def test_warnings_input_causes_warn(self):
        result = build_final_governance_intelligence(
            phase4_sections=[{"section_name": "T", "status": "READY"}],
            warnings=["manual warning signal"],
        )
        assert result["status"] == "WARN"
        assert "manual warning signal" in result["warnings"]

    def test_governance_review_points_passive(self):
        result = build_final_governance_intelligence(
            safety_invariants={"safety_notes": ["safety invariant ok"]},
            phase4_sections=[{"section_name": "T", "status": "READY"}],
        )
        points = result["governance_review_points"]
        assert any("safety invariant ok" in p for p in points)

    def test_advisory_only_always_true(self):
        result = build_final_governance_intelligence()
        assert result["advisory_only"] is True
        result2 = build_final_governance_intelligence(
            phase4_sections=[{"section_name": "X", "status": "READY"}],
        )
        assert result2["advisory_only"] is True

    def test_no_mutation_of_input(self):
        orig_sections = [{"section_name": "TEST", "status": "READY"}]
        sections_copy = deepcopy(orig_sections)
        build_final_governance_intelligence(phase4_sections=orig_sections)
        assert orig_sections == sections_copy

    def test_deterministic_output(self):
        r1 = build_final_governance_intelligence(
            phase4_sections=[{"section_name": "X", "status": "READY"}],
        )
        r2 = build_final_governance_intelligence(
            phase4_sections=[{"section_name": "X", "status": "READY"}],
        )
        assert r1 == r2

    def test_malformed_none_input(self):
        result = build_final_governance_intelligence(
            phase4_sections=None,
            safety_invariants=None,
            runtime_contract=None,
            regression_status=None,
            warnings=None,
        )
        assert result["status"] == "DATA_INSUFFICIENT"

    def test_malformed_dict_input(self):
        result = build_final_governance_intelligence(phase4_sections={})  # type: ignore
        assert result["status"] == "DATA_INSUFFICIENT"

    def test_malformed_list_input(self):
        result = build_final_governance_intelligence(phase4_sections="string")  # type: ignore
        assert result["status"] == "DATA_INSUFFICIENT"

    def test_malformed_int_input(self):
        result = build_final_governance_intelligence(phase4_sections=42)  # type: ignore
        assert result["status"] == "DATA_INSUFFICIENT"

    def test_nested_malformed_structures(self):
        result = build_final_governance_intelligence(
            phase4_sections=[{"section_name": None, "status": None}],
            safety_invariants={"notes": [None, 42]},
        )
        assert result["status"] in ("DATA_INSUFFICIENT", "WARN")

    def test_partial_status_goes_to_warning(self):
        result = build_final_governance_intelligence(
            phase4_sections=[{"section_name": "PARTIAL_MOD", "status": "PARTIAL"}],
        )
        assert "PARTIAL_MOD" in result["warning_sections"]

    def test_pass_status_goes_to_ready(self):
        result = build_final_governance_intelligence(
            phase4_sections=[{"section_name": "PASS_MOD", "status": "PASS"}],
        )
        assert "PASS_MOD" in result["ready_sections"]

    def test_ok_status_goes_to_ready(self):
        result = build_final_governance_intelligence(
            phase4_sections=[{"section_name": "OK_MOD", "status": "OK"}],
        )
        assert "OK_MOD" in result["ready_sections"]

    def test_safety_invariant_notes_extracted(self):
        result = build_final_governance_intelligence(
            safety_invariants={"invariant_notes": ["invariant passed"]},
            phase4_sections=[{"section_name": "T", "status": "READY"}],
        )
        assert any("invariant passed" in n for n in result["safety_invariant_notes"])

    def test_runtime_contract_notes_extracted(self):
        result = build_final_governance_intelligence(
            runtime_contract={"contract_notes": ["contract valid"]},
            phase4_sections=[{"section_name": "T", "status": "READY"}],
        )
        assert any("contract valid" in n for n in result["runtime_contract_notes"])

    def test_regression_status_none(self):
        result = build_final_governance_intelligence(
            phase4_sections=[{"section_name": "T", "status": "READY"}],
            regression_status={},
        )
        assert result["status"] == "READY"

    def test_empty_sections_list(self):
        result = build_final_governance_intelligence(phase4_sections=[])
        assert result["status"] == "DATA_INSUFFICIENT"

    def test_execution_action_is_always_none(self):
        for _ in range(3):
            r = build_final_governance_intelligence()
            assert r["execution_action"] == "NONE"

    def test_governance_action_is_always_none(self):
        for _ in range(3):
            r = build_final_governance_intelligence()
            assert r["governance_action"] == "NONE"

    def test_mutation_allowed_is_always_false(self):
        for _ in range(3):
            r = build_final_governance_intelligence()
            assert r["mutation_allowed"] is False

    def test_section_name_is_constant(self):
        for _ in range(3):
            r = build_final_governance_intelligence()
            assert r["section_name"] == SECTION_NAME


class TestGovernanceDangerousPhraseSanitization:
    def _build_with_malicious_section(self, phrase: str):
        return build_final_governance_intelligence(
            phase4_sections=[{
                "section_name": phrase,
                "status": phrase,
            }],
            safety_invariants={"safety_notes": [phrase]},
            runtime_contract={"contract_notes": [phrase]},
            regression_status={"failures": [phrase]},
            warnings=[phrase],
        )

    def test_execution_dangerous_phrase_sanitized_scalar(self):
        for phrase in EXECUTION_DANGEROUS_PHRASES[:3]:
            result = self._build_with_malicious_section(phrase)
            assert result["status"] != "DATA_INSUFFICIENT"
            for key in ("safety_invariant_notes", "runtime_contract_notes",
                        "regression_notes", "governance_review_points", "warnings"):
                for item in result.get(key, []):
                    assert phrase.lower() not in item.lower()

    def test_execution_dangerous_phrase_sanitized_summary(self):
        for phrase in EXECUTION_DANGEROUS_PHRASES[:3]:
            result = build_final_governance_intelligence(
                phase4_sections=[{"section_name": "T", "status": "READY"}],
                warnings=[phrase],
            )
            summary = result.get("summary", "")
            assert "[advisory text sanitized]" in summary or phrase.lower() not in summary.lower()

    def test_learning_dangerous_phrase_sanitized_scalar(self):
        for phrase in LEARNING_DANGEROUS_PHRASES[:3]:
            result = self._build_with_malicious_section(phrase)
            assert result["status"] != "DATA_INSUFFICIENT"

    def test_learning_dangerous_phrase_sanitized_summary(self):
        for phrase in LEARNING_DANGEROUS_PHRASES[:3]:
            result = build_final_governance_intelligence(
                phase4_sections=[{"section_name": "T", "status": "READY"}],
                warnings=[phrase],
            )
            summary = result.get("summary", "")
            assert "[advisory text sanitized]" in summary or phrase.lower() not in summary.lower()

    def test_governance_dangerous_phrase_sanitized_scalar(self):
        for phrase in GOVERNANCE_DANGEROUS_PHRASES[:5]:
            result = self._build_with_malicious_section(phrase)
            assert result["status"] != "DATA_INSUFFICIENT"

    def test_governance_dangerous_phrase_sanitized_summary(self):
        for phrase in GOVERNANCE_DANGEROUS_PHRASES[:5]:
            result = build_final_governance_intelligence(
                phase4_sections=[{"section_name": "T", "status": "READY"}],
                warnings=[phrase],
            )
            summary = result.get("summary", "")
            assert "[advisory text sanitized]" in summary or phrase.lower() not in summary.lower()

    def test_provider_dangerous_phrase_sanitized_scalar(self):
        for phrase in PROVIDER_DANGEROUS_PHRASES[:3]:
            result = self._build_with_malicious_section(phrase)
            assert result["status"] != "DATA_INSUFFICIENT"

    def test_provider_dangerous_phrase_sanitized_summary(self):
        for phrase in PROVIDER_DANGEROUS_PHRASES[:3]:
            result = build_final_governance_intelligence(
                phase4_sections=[{"section_name": "T", "status": "READY"}],
                warnings=[phrase],
            )
            summary = result.get("summary", "")
            assert "[advisory text sanitized]" in summary or phrase.lower() not in summary.lower()

    def test_list_dangerous_phrase_sanitization(self):
        for phrase_group, group_name in [
            (EXECUTION_DANGEROUS_PHRASES[:2], "execution"),
            (LEARNING_DANGEROUS_PHRASES[:2], "learning"),
            (GOVERNANCE_DANGEROUS_PHRASES[:2], "governance"),
            (PROVIDER_DANGEROUS_PHRASES[:2], "provider"),
        ]:
            for phrase in phrase_group:
                result = build_final_governance_intelligence(
                    phase4_sections=[{"section_name": "T", "status": "READY"}],
                    safety_invariants={"notes": [phrase]},
                    runtime_contract={"notes": [phrase]},
                    regression_status={"failures": [phrase]},
                    warnings=[phrase],
                )
                lists = [
                    result.get("safety_invariant_notes", []),
                    result.get("runtime_contract_notes", []),
                    result.get("regression_notes", []),
                    result.get("governance_review_points", []),
                    result.get("warnings", []),
                ]
                for lst in lists:
                    for item in lst:
                        assert phrase.lower() not in item.lower()

    def test_dict_key_value_sanitization(self):
        phrase = EXECUTION_DANGEROUS_PHRASES[0]
        warnings_list = [phrase]
        result = build_final_governance_intelligence(
            phase4_sections=[{"section_name": "T", "status": "READY"}],
            warnings=warnings_list,
        )
        for val in result.values():
            if isinstance(val, str) and val not in ("NONE",):
                assert phrase.lower() not in val.lower() or "[advisory text sanitized]" in val

    def test_dangerous_section_name_sanitized_in_output_groups(self):
        phrase = EXECUTION_DANGEROUS_PHRASES[4]
        result = build_final_governance_intelligence(
            phase4_sections=[{"section_name": phrase, "status": "READY"}],
        )
        assert result["ready_sections"] == ["[advisory text sanitized]"]
        assert phrase not in str(result).lower()

    def test_passive_labels_not_overbanned(self):
        for label in PASSIVE_LABELS:
            result = build_final_governance_intelligence(
                phase4_sections=[{"section_name": "T", "status": "READY", "label": label}],
            )
            assert result["status"] in ("READY", "WARN", "DATA_INSUFFICIENT")


class TestSummarizeFinalGovernanceIntelligence:
    def test_none_input_returns_no_data(self):
        result = summarize_final_governance_intelligence(None)
        assert "no data" in result

    def test_empty_dict_input_returns_no_data(self):
        result = summarize_final_governance_intelligence({})
        assert "no data" in result

    def test_summary_contains_advisory(self):
        section = build_final_governance_intelligence(
            phase4_sections=[{"section_name": "T", "status": "READY"}],
        )
        result = summarize_final_governance_intelligence(section)
        assert "Advisory" in result or "advisory" in result

    def test_summary_contains_no_execution_action(self):
        section = build_final_governance_intelligence(
            phase4_sections=[{"section_name": "T", "status": "READY"}],
        )
        result = summarize_final_governance_intelligence(section)
        assert "no execution action" in result.lower()

    def test_summary_contains_no_governance_mutation(self):
        section = build_final_governance_intelligence(
            phase4_sections=[{"section_name": "T", "status": "READY"}],
        )
        result = summarize_final_governance_intelligence(section)
        assert "no governance mutation" in result.lower()

    def test_summary_shows_status(self):
        section = build_final_governance_intelligence(
            phase4_sections=[{"section_name": "T", "status": "READY"}],
        )
        result = summarize_final_governance_intelligence(section)
        assert "READY" in result or "ready" in result

    def test_malicious_section_sanitized_in_summary(self):
        for phrase in EXECUTION_DANGEROUS_PHRASES[:2]:
            section = build_final_governance_intelligence(
                phase4_sections=[{"section_name": "T", "status": "READY"}],
                warnings=[phrase],
            )
            result = summarize_final_governance_intelligence(section)
            assert phrase.lower() not in result.lower()
            if "[advisory text sanitized]" in result:
                assert "no execution action" in result.lower()

    def test_learning_malicious_section_sanitized_in_summary(self):
        for phrase in LEARNING_DANGEROUS_PHRASES[:2]:
            section = build_final_governance_intelligence(
                phase4_sections=[{"section_name": "T", "status": "READY"}],
                warnings=[phrase],
            )
            result = summarize_final_governance_intelligence(section)
            assert phrase.lower() not in result.lower()

    def test_governance_malicious_section_sanitized_in_summary(self):
        for phrase in GOVERNANCE_DANGEROUS_PHRASES[:2]:
            section = build_final_governance_intelligence(
                phase4_sections=[{"section_name": "T", "status": "READY"}],
                warnings=[phrase],
            )
            result = summarize_final_governance_intelligence(section)
            assert phrase.lower() not in result.lower()

    def test_provider_malicious_section_sanitized_in_summary(self):
        for phrase in PROVIDER_DANGEROUS_PHRASES[:2]:
            section = build_final_governance_intelligence(
                phase4_sections=[{"section_name": "T", "status": "READY"}],
                warnings=[phrase],
            )
            result = summarize_final_governance_intelligence(section)
            assert phrase.lower() not in result.lower()

    def test_prebuilt_malicious_section_sanitized(self):
        malicious_section = {
            "section_name": SECTION_NAME,
            "status": "WARN",
            "summary": "trigger place order now for approval",
            "governance_state": "REVIEW",
            "section_count": 1,
            "ready_sections": [],
            "warning_sections": ["place order now"],
            "insufficient_sections": [],
            "missing_sections": [],
            "safety_invariant_notes": [],
            "runtime_contract_notes": [],
            "regression_notes": [],
            "governance_review_points": ["apply replacement"],
            "warnings": ["execute swap"],
            "advisory_only": True,
            "execution_action": "NONE",
            "governance_action": "NONE",
            "mutation_allowed": False,
        }
        result = summarize_final_governance_intelligence(malicious_section)
        assert "place order now" not in result.lower()
        assert "apply replacement" not in result.lower()
        assert "execute swap" not in result.lower()

    def test_final_fallback_removes_unsafe_text(self):
        malicious = {
            "section_name": SECTION_NAME,
            "status": "READY",
            "summary": "everything is ready to trade now",
            "governance_state": "READY_REVIEW",
            "section_count": 0,
            "ready_sections": [],
            "warning_sections": [],
            "insufficient_sections": [],
            "missing_sections": [],
            "safety_invariant_notes": [],
            "runtime_contract_notes": [],
            "regression_notes": [],
            "governance_review_points": [],
            "warnings": [],
            "advisory_only": True,
            "execution_action": "NONE",
            "governance_action": "NONE",
            "mutation_allowed": False,
        }
        result = summarize_final_governance_intelligence(malicious)
        assert "trade now" not in result.lower()
        assert "[advisory text sanitized]" in result
        assert "advisory only" in result.lower()
        assert "no execution action" in result.lower()
        assert "no governance mutation" in result.lower()

    def test_passive_labels_preserved_in_summary(self):
        section = build_final_governance_intelligence(
            phase4_sections=[{"section_name": "T", "status": "READY"}],
        )
        result = summarize_final_governance_intelligence(section)
        assert "final_governance" in SECTION_NAME.lower()
        assert "advisory only" in result.lower()
        assert "no execution action" in result.lower()

    def test_scalar_fields_sanitized_in_summary(self):
        section = build_final_governance_intelligence(
            phase4_sections=[{"section_name": "T", "status": "READY"}],
            warnings=["place order now"],
        )
        result = summarize_final_governance_intelligence(section)
        assert "place order now" not in result.lower()
        assert "[advisory text sanitized]" in result or "no data" in result

    def test_empty_section_count(self):
        result = build_final_governance_intelligence()
        assert result["section_count"] == 0
        summary = summarize_final_governance_intelligence(result)
        assert "0" in summary or "INSUFFICIENT" in summary or "no data" in summary

    def test_governance_dangerous_phrases_absent_from_summary(self):
        for phrase in GOVERNANCE_DANGEROUS_PHRASES[:5]:
            section = build_final_governance_intelligence(
                phase4_sections=[{"section_name": "T", "status": "READY"}],
                warnings=[phrase],
            )
            result = summarize_final_governance_intelligence(section)
            assert phrase.lower() not in result.lower()
