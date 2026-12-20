from copy import deepcopy

import pytest

from app.phase4.dhan_data_map_intelligence import (
    SECTION_NAME,
    ADVISORY_ONLY,
    build_dhan_data_map_intelligence,
    summarize_dhan_data_map_intelligence,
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


class TestBuildDhanDataMapIntelligence:
    def test_baseline_empty_input_returns_data_insufficient(self):
        result = build_dhan_data_map_intelligence()
        assert isinstance(result, dict)
        assert result["status"] == "DATA_INSUFFICIENT"
        assert result["advisory_only"] is True
        assert result["execution_action"] == "NONE"
        assert result["governance_action"] == "NONE"
        assert result["mutation_allowed"] is False
        assert result["section_name"] == SECTION_NAME

    def test_all_required_keys_exist(self):
        result = build_dhan_data_map_intelligence()
        expected_keys = {
            "section_name", "status", "summary",
            "data_map_state",
            "approved_sources", "forbidden_sources",
            "missing_fields", "stale_fields",
            "provider_contract_notes", "data_contract_notes",
            "data_review_points",
            "warnings",
            "advisory_only", "execution_action",
            "governance_action", "mutation_allowed",
        }
        assert result.keys() == expected_keys

    def test_meaningful_input_returns_ready(self):
        result = build_dhan_data_map_intelligence(
            data_contract={"approved_sources": ["Dhan"], "fields": ["ltp", "volume"]},
        )
        assert result["status"] == "READY"
        assert result["data_map_state"] == "CONTRACT_READY"

    def test_forbidden_sources_cause_warn(self):
        result = build_dhan_data_map_intelligence(
            data_contract={"approved_sources": ["Dhan"]},
            provider_map={"forbidden_sources": ["ThirdPartyAPI"]},
        )
        assert result["status"] == "WARN"
        assert "ThirdPartyAPI" in result["forbidden_sources"]

    def test_missing_fields_cause_warn(self):
        result = build_dhan_data_map_intelligence(
            data_contract={"approved_sources": ["Dhan"]},
            required_fields={"missing": ["isin", "symbol"]},
        )
        assert result["status"] == "WARN"
        assert "isin" in result["missing_fields"]
        assert "symbol" in result["missing_fields"]

    def test_stale_fields_cause_warn(self):
        result = build_dhan_data_map_intelligence(
            data_contract={"approved_sources": ["Dhan"]},
            freshness={"stale": ["ltp_data"]},
        )
        assert result["status"] == "WARN"
        assert "ltp_data" in result["stale_fields"]

    def test_provider_warnings_cause_warn(self):
        result = build_dhan_data_map_intelligence(
            data_contract={"approved_sources": ["Dhan"]},
            provider_map={"warnings": ["provider contract needs review"]},
        )
        assert result["status"] == "WARN"
        assert any("provider contract needs review" in n for n in result["provider_contract_notes"])

    def test_approved_sources_extracted(self):
        result = build_dhan_data_map_intelligence(
            data_contract={"allowed_sources": ["NSE", "BSE"]},
        )
        assert "NSE" in result["approved_sources"]
        assert "BSE" in result["approved_sources"]

    def test_primary_sources_extracted(self):
        result = build_dhan_data_map_intelligence(
            data_contract={"primary_sources": ["Dhan"]},
        )
        assert "Dhan" in result["approved_sources"]

    def test_forbidden_sources_extracted(self):
        result = build_dhan_data_map_intelligence(
            data_contract={"disallowed_sources": ["ExternalAPI"]},
            provider_map={"unsafe_sources": ["UnknownBroker"]},
        )
        assert "ExternalAPI" in result["forbidden_sources"]
        assert "UnknownBroker" in result["forbidden_sources"]

    def test_data_contract_notes_extracted(self):
        result = build_dhan_data_map_intelligence(
            data_contract={"contract_notes": ["contract version 1.0 valid"]},
        )
        assert any("contract version 1.0 valid" in n for n in result["data_contract_notes"])

    def test_provider_contract_notes_extracted(self):
        result = build_dhan_data_map_intelligence(
            provider_map={"provider_notes": ["Dhan API connected"]},
        )
        assert any("Dhan API connected" in n for n in result["provider_contract_notes"])

    def test_warnings_input_causes_warn(self):
        result = build_dhan_data_map_intelligence(
            data_contract={"approved_sources": ["Dhan"]},
            warnings=["data quality warning"],
        )
        assert result["status"] == "WARN"
        assert "data quality warning" in result["warnings"]

    def test_data_review_points_passive(self):
        result = build_dhan_data_map_intelligence(
            data_contract={"approved_sources": ["Dhan"], "notes": ["all fields valid"]},
        )
        points = result["data_review_points"]
        assert any("all fields valid" in p for p in points)

    def test_advisory_only_always_true(self):
        result = build_dhan_data_map_intelligence()
        assert result["advisory_only"] is True
        result2 = build_dhan_data_map_intelligence(
            data_contract={"approved_sources": ["Dhan"]},
        )
        assert result2["advisory_only"] is True

    def test_no_mutation_of_input(self):
        orig_dc = {"approved_sources": ["Dhan"]}
        dc_copy = deepcopy(orig_dc)
        build_dhan_data_map_intelligence(data_contract=orig_dc)
        assert orig_dc == dc_copy

    def test_deterministic_output(self):
        r1 = build_dhan_data_map_intelligence(
            data_contract={"approved_sources": ["Dhan"]},
        )
        r2 = build_dhan_data_map_intelligence(
            data_contract={"approved_sources": ["Dhan"]},
        )
        assert r1 == r2

    def test_malformed_none_input(self):
        result = build_dhan_data_map_intelligence(
            data_contract=None,
            provider_map=None,
            required_fields=None,
            freshness=None,
            warnings=None,
        )
        assert result["status"] == "DATA_INSUFFICIENT"

    def test_malformed_dict_input(self):
        result = build_dhan_data_map_intelligence(data_contract={})
        assert result["status"] == "DATA_INSUFFICIENT"

    def test_malformed_list_input(self):
        result = build_dhan_data_map_intelligence(data_contract="string")  # type: ignore
        assert result["status"] == "DATA_INSUFFICIENT"

    def test_malformed_int_input(self):
        result = build_dhan_data_map_intelligence(data_contract=42)  # type: ignore
        assert result["status"] == "DATA_INSUFFICIENT"

    def test_nested_malformed_structures(self):
        result = build_dhan_data_map_intelligence(
            data_contract={"approved_sources": [None, 42]},
        )
        assert result["status"] in ("DATA_INSUFFICIENT", "WARN", "READY")

    def test_execution_action_is_always_none(self):
        for _ in range(3):
            r = build_dhan_data_map_intelligence()
            assert r["execution_action"] == "NONE"

    def test_governance_action_is_always_none(self):
        for _ in range(3):
            r = build_dhan_data_map_intelligence()
            assert r["governance_action"] == "NONE"

    def test_mutation_allowed_is_always_false(self):
        for _ in range(3):
            r = build_dhan_data_map_intelligence()
            assert r["mutation_allowed"] is False

    def test_section_name_is_constant(self):
        for _ in range(3):
            r = build_dhan_data_map_intelligence()
            assert r["section_name"] == SECTION_NAME

    def test_stale_fields_from_multiple_sources(self):
        result = build_dhan_data_map_intelligence(
            freshness={"stale_fields": ["field_a"]},
            data_contract={"stale_fields": ["field_b"]},
        )
        assert "field_a" in result["stale_fields"]
        assert "field_b" in result["stale_fields"]

    def test_approved_clean_contract_returns_ready(self):
        result = build_dhan_data_map_intelligence(
            data_contract={"approved_sources": ["Dhan"]},
            freshness={"stale": []},
        )
        assert result["status"] == "READY"

    def test_module_never_suggests_live_fetch(self):
        result = build_dhan_data_map_intelligence(
            data_contract={"approved_sources": ["Dhan"]},
        )
        summary = result.get("summary", "")
        assert "fetch live" not in summary.lower()
        assert "call dhan" not in summary.lower()
        assert "scan nse" not in summary.lower()


class TestDhanDataMapDangerousPhraseSanitization:
    def _build_with_malicious(self, phrase: str):
        return build_dhan_data_map_intelligence(
            data_contract={
                "approved_sources": ["Dhan"],
                "contract_notes": [phrase],
                "notes": [phrase],
            },
            provider_map={"warnings": [phrase], "provider_notes": [phrase]},
            required_fields={"missing": [phrase]},
            freshness={"stale": [phrase]},
            warnings=[phrase],
        )

    def test_execution_dangerous_phrase_sanitized(self):
        for phrase in EXECUTION_DANGEROUS_PHRASES[:3]:
            result = self._build_with_malicious(phrase)
            assert result["status"] != "DATA_INSUFFICIENT"
            for key in ("provider_contract_notes", "data_contract_notes",
                        "missing_fields", "stale_fields", "warnings"):
                for item in result.get(key, []):
                    assert phrase.lower() not in item.lower()

    def test_learning_dangerous_phrase_sanitized(self):
        for phrase in LEARNING_DANGEROUS_PHRASES[:3]:
            result = self._build_with_malicious(phrase)
            assert result["status"] != "DATA_INSUFFICIENT"
            for key in ("provider_contract_notes", "data_contract_notes",
                        "missing_fields", "stale_fields", "warnings"):
                for item in result.get(key, []):
                    assert phrase.lower() not in item.lower()

    def test_governance_dangerous_phrase_sanitized(self):
        for phrase in GOVERNANCE_DANGEROUS_PHRASES[:5]:
            result = self._build_with_malicious(phrase)
            assert result["status"] != "DATA_INSUFFICIENT"
            for key in ("provider_contract_notes", "data_contract_notes",
                        "missing_fields", "stale_fields", "warnings"):
                for item in result.get(key, []):
                    assert phrase.lower() not in item.lower()

    def test_provider_dangerous_phrase_sanitized(self):
        for phrase in PROVIDER_DANGEROUS_PHRASES[:3]:
            result = self._build_with_malicious(phrase)
            assert result["status"] != "DATA_INSUFFICIENT"
            for key in ("provider_contract_notes", "data_contract_notes",
                        "missing_fields", "stale_fields", "warnings"):
                for item in result.get(key, []):
                    assert phrase.lower() not in item.lower()

    def test_passive_label_dhan_only_preserved(self):
        result = build_dhan_data_map_intelligence(
            data_contract={"approved_sources": ["Dhan-only", "Dhan"]},
        )
        assert "Dhan-only" in result["approved_sources"] or "Dhan-only" in str(result)

    def test_dict_key_value_sanitization(self):
        phrase = EXECUTION_DANGEROUS_PHRASES[0]
        result = build_dhan_data_map_intelligence(
            data_contract={"approved_sources": ["Dhan"], "notes": [phrase]},
            warnings=[phrase],
        )
        for val in result.values():
            if isinstance(val, str) and val not in ("NONE",):
                assert phrase.lower() not in val.lower() or "[advisory text sanitized]" in val


class TestSummarizeDhanDataMapIntelligence:
    def test_none_input_returns_no_data(self):
        result = summarize_dhan_data_map_intelligence(None)
        assert "no data" in result

    def test_empty_dict_input_returns_no_data(self):
        result = summarize_dhan_data_map_intelligence({})
        assert "no data" in result

    def test_summary_contains_advisory(self):
        section = build_dhan_data_map_intelligence(
            data_contract={"approved_sources": ["Dhan"]},
        )
        result = summarize_dhan_data_map_intelligence(section)
        assert "Advisory" in result or "advisory" in result

    def test_summary_contains_no_execution_action(self):
        section = build_dhan_data_map_intelligence(
            data_contract={"approved_sources": ["Dhan"]},
        )
        result = summarize_dhan_data_map_intelligence(section)
        assert "no execution action" in result.lower()

    def test_summary_contains_no_governance_mutation(self):
        section = build_dhan_data_map_intelligence(
            data_contract={"approved_sources": ["Dhan"]},
        )
        result = summarize_dhan_data_map_intelligence(section)
        assert "no governance mutation" in result.lower()

    def test_summary_shows_status(self):
        section = build_dhan_data_map_intelligence(
            data_contract={"approved_sources": ["Dhan"]},
        )
        result = summarize_dhan_data_map_intelligence(section)
        assert "READY" in result or "ready" in result

    def test_malicious_section_sanitized_in_summary(self):
        for phrase in EXECUTION_DANGEROUS_PHRASES[:2]:
            section = build_dhan_data_map_intelligence(
                data_contract={"approved_sources": ["Dhan"], "notes": [phrase]},
            )
            result = summarize_dhan_data_map_intelligence(section)
            assert phrase.lower() not in result.lower()

    def test_learning_malicious_section_sanitized_in_summary(self):
        for phrase in LEARNING_DANGEROUS_PHRASES[:2]:
            section = build_dhan_data_map_intelligence(
                data_contract={"approved_sources": ["Dhan"], "notes": [phrase]},
            )
            result = summarize_dhan_data_map_intelligence(section)
            assert phrase.lower() not in result.lower()

    def test_governance_malicious_section_sanitized_in_summary(self):
        for phrase in GOVERNANCE_DANGEROUS_PHRASES[:2]:
            section = build_dhan_data_map_intelligence(
                data_contract={"approved_sources": ["Dhan"], "notes": [phrase]},
            )
            result = summarize_dhan_data_map_intelligence(section)
            assert phrase.lower() not in result.lower()

    def test_provider_malicious_section_sanitized_in_summary(self):
        for phrase in PROVIDER_DANGEROUS_PHRASES[:2]:
            section = build_dhan_data_map_intelligence(
                data_contract={"approved_sources": ["Dhan"], "notes": [phrase]},
            )
            result = summarize_dhan_data_map_intelligence(section)
            assert phrase.lower() not in result.lower()

    def test_prebuilt_malicious_section_sanitized(self):
        malicious = {
            "section_name": SECTION_NAME,
            "status": "WARN",
            "summary": "data contract needs call dhan for fetch live",
            "data_map_state": "REVIEW",
            "approved_sources": [],
            "forbidden_sources": ["call dhan"],
            "missing_fields": ["place order"],
            "stale_fields": [],
            "provider_contract_notes": ["fetch live quote"],
            "data_contract_notes": ["execute swap"],
            "data_review_points": ["apply replacement"],
            "warnings": ["trade now"],
            "advisory_only": True,
            "execution_action": "NONE",
            "governance_action": "NONE",
            "mutation_allowed": False,
        }
        result = summarize_dhan_data_map_intelligence(malicious)
        assert "call dhan" not in result.lower()
        assert "fetch live" not in result.lower()
        assert "place order" not in result.lower()
        assert "execute swap" not in result.lower()
        assert "apply replacement" not in result.lower()
        assert "trade now" not in result.lower()

    def test_final_fallback_removes_unsafe_text(self):
        malicious = {
            "section_name": SECTION_NAME,
            "status": "READY",
            "summary": "data contract ready to call dhan now",
            "data_map_state": "CONTRACT_READY",
            "approved_sources": ["Dhan"],
            "forbidden_sources": [],
            "missing_fields": [],
            "stale_fields": [],
            "provider_contract_notes": [],
            "data_contract_notes": [],
            "data_review_points": [],
            "warnings": [],
            "advisory_only": True,
            "execution_action": "NONE",
            "governance_action": "NONE",
            "mutation_allowed": False,
        }
        result = summarize_dhan_data_map_intelligence(malicious)
        assert "call dhan" not in result.lower()
        assert "[advisory text sanitized]" in result
        assert "advisory only" in result.lower()
        assert "no execution action" in result.lower()
        assert "no governance mutation" in result.lower()

    def test_passive_labels_preserved(self):
        section = build_dhan_data_map_intelligence(
            data_contract={"approved_sources": ["Dhan"]},
        )
        result = summarize_dhan_data_map_intelligence(section)
        assert "dhan_data_map" in SECTION_NAME.lower()
        assert "advisory only" in result.lower()
        assert "no execution action" in result.lower()

    def test_summary_never_suggests_provider_call(self):
        section = build_dhan_data_map_intelligence(
            data_contract={"approved_sources": ["Dhan"]},
        )
        result = summarize_dhan_data_map_intelligence(section)
        assert "call provider" not in result.lower()
        assert "call dhan" not in result.lower()
        assert "fetch live" not in result.lower()
        assert "scan nse" not in result.lower()
        assert "full scan" not in result.lower()
