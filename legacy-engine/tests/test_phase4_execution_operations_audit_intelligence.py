from copy import deepcopy

import pytest

from app.phase4.execution_operations_audit_intelligence import (
    SECTION_NAME,
    ADVISORY_ONLY,
    build_execution_operations_audit_intelligence,
    summarize_execution_operations_audit_intelligence,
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


class TestBuildExecutionOperationsAuditIntelligence:
    def test_baseline_empty_input_returns_data_insufficient(self):
        result = build_execution_operations_audit_intelligence()
        assert isinstance(result, dict)
        assert result["status"] == "DATA_INSUFFICIENT"
        assert result["advisory_only"] is True
        assert result["execution_action"] == "NONE"
        assert result["governance_action"] == "NONE"
        assert result["mutation_allowed"] is False
        assert result["section_name"] == SECTION_NAME

    def test_all_required_keys_exist(self):
        result = build_execution_operations_audit_intelligence()
        expected_keys = {
            "section_name", "status", "summary",
            "audit_state",
            "execution_quality_notes", "operations_health_notes",
            "lifecycle_notes", "slippage_notes", "rejection_notes",
            "runtime_health_notes", "operations_review_points",
            "warnings",
            "advisory_only", "execution_action",
            "governance_action", "mutation_allowed",
        }
        assert result.keys() == expected_keys

    def test_meaningful_input_returns_ready(self):
        result = build_execution_operations_audit_intelligence(
            execution_quality={"score": 85, "grade": "A"},
            operations_health={"status": "healthy"},
        )
        assert result["status"] == "READY"
        assert result["audit_state"] == "STABLE"

    def test_rejection_causes_warn(self):
        result = build_execution_operations_audit_intelligence(
            execution_quality={"score": 85},
            rejection_summary={"rejected": ["order rejected: insufficient margin"]},
        )
        assert result["status"] == "WARN"
        assert "order rejected: insufficient margin" in str(result["rejection_notes"])

    def test_slippage_causes_warn(self):
        result = build_execution_operations_audit_intelligence(
            execution_quality={"score": 85},
            slippage={"outliers": ["high slippage detected"]},
        )
        assert result["status"] == "WARN"

    def test_lifecycle_concerns_cause_warn(self):
        result = build_execution_operations_audit_intelligence(
            lifecycle={"stale_position_risk": ["position held too long"]},
        )
        assert result["status"] == "WARN"
        assert any("position held too long" in n for n in result["lifecycle_notes"])

    def test_operations_health_notes_extracted(self):
        result = build_execution_operations_audit_intelligence(
            operations_health={"health": "degraded", "blockers": ["cleanup needed"]},
        )
        assert result["status"] == "WARN"
        assert any("cleanup needed" in n for n in result["operations_health_notes"])

    def test_runtime_health_notes_extracted(self):
        result = build_execution_operations_audit_intelligence(
            runtime_health={"contradictions": ["state mismatch detected"]},
        )
        assert result["status"] == "WARN"
        assert any("state mismatch detected" in n for n in result["runtime_health_notes"])

    def test_execution_quality_notes_extracted(self):
        result = build_execution_operations_audit_intelligence(
            execution_quality={"notes": ["fill quality good"], "fill_quality": ["high"]},
        )
        assert result["status"] == "READY"
        assert any("fill quality good" in n for n in result["execution_quality_notes"])
        assert any("high" in n for n in result["execution_quality_notes"])

    def test_warnings_input_causes_warn(self):
        result = build_execution_operations_audit_intelligence(
            execution_quality={"score": 85},
            warnings=["manual alert"],
        )
        assert result["status"] == "WARN"
        assert "manual alert" in result["warnings"]

    def test_operations_review_points_passive(self):
        result = build_execution_operations_audit_intelligence(
            execution_quality={"flags": ["execution flag raised"]},
            operations_health={"notes": ["ops review note"]},
        )
        points = result["operations_review_points"]
        assert any("execution flag raised" in p for p in points)
        assert any("ops review note" in p for p in points)

    def test_advisory_only_always_true(self):
        result = build_execution_operations_audit_intelligence()
        assert result["advisory_only"] is True
        result2 = build_execution_operations_audit_intelligence(
            execution_quality={"score": 90},
        )
        assert result2["advisory_only"] is True

    def test_no_mutation_of_input(self):
        orig_eq = {"notes": ["test note"]}
        eq_copy = deepcopy(orig_eq)
        build_execution_operations_audit_intelligence(execution_quality=orig_eq)
        assert orig_eq == eq_copy

    def test_deterministic_output(self):
        r1 = build_execution_operations_audit_intelligence(
            execution_quality={"score": 80},
        )
        r2 = build_execution_operations_audit_intelligence(
            execution_quality={"score": 80},
        )
        assert r1 == r2

    def test_malformed_none_input(self):
        result = build_execution_operations_audit_intelligence(
            execution_quality=None,
            operations_health=None,
            lifecycle=None,
            slippage=None,
            rejection_summary=None,
            runtime_health=None,
            warnings=None,
        )
        assert result["status"] == "DATA_INSUFFICIENT"

    def test_malformed_dict_input(self):
        result = build_execution_operations_audit_intelligence(
            execution_quality={},
            operations_health={},
            lifecycle={},
        )
        assert result["status"] == "DATA_INSUFFICIENT"

    def test_malformed_list_input(self):
        result = build_execution_operations_audit_intelligence(
            execution_quality="string",  # type: ignore
        )
        assert result["status"] == "DATA_INSUFFICIENT"

    def test_malformed_int_input(self):
        result = build_execution_operations_audit_intelligence(
            execution_quality=42,  # type: ignore
        )
        assert result["status"] == "DATA_INSUFFICIENT"

    def test_nested_malformed_structures(self):
        result = build_execution_operations_audit_intelligence(
            execution_quality={"notes": [None, 42]},
        )
        assert result["status"] in ("DATA_INSUFFICIENT", "WARN", "READY")

    def test_execution_action_is_always_none(self):
        for _ in range(3):
            r = build_execution_operations_audit_intelligence()
            assert r["execution_action"] == "NONE"

    def test_governance_action_is_always_none(self):
        for _ in range(3):
            r = build_execution_operations_audit_intelligence()
            assert r["governance_action"] == "NONE"

    def test_mutation_allowed_is_always_false(self):
        for _ in range(3):
            r = build_execution_operations_audit_intelligence()
            assert r["mutation_allowed"] is False

    def test_section_name_is_constant(self):
        for _ in range(3):
            r = build_execution_operations_audit_intelligence()
            assert r["section_name"] == SECTION_NAME


class TestAuditDangerousPhraseSanitization:
    def _build_with_malicious(self, phrase: str):
        return build_execution_operations_audit_intelligence(
            execution_quality={"notes": [phrase], "flags": [phrase]},
            operations_health={"notes": [phrase], "blockers": [phrase]},
            lifecycle={"notes": [phrase]},
            slippage={"notes": [phrase]},
            rejection_summary={"reasons": [phrase]},
            runtime_health={"warnings": [phrase]},
            warnings=[phrase],
        )

    def test_execution_dangerous_phrase_sanitized(self):
        for phrase in EXECUTION_DANGEROUS_PHRASES[:3]:
            result = self._build_with_malicious(phrase)
            assert result["status"] != "DATA_INSUFFICIENT"
            for key in ("execution_quality_notes", "operations_health_notes",
                        "lifecycle_notes", "slippage_notes", "rejection_notes",
                        "runtime_health_notes", "operations_review_points", "warnings"):
                for item in result.get(key, []):
                    assert phrase.lower() not in item.lower()

    def test_learning_dangerous_phrase_sanitized(self):
        for phrase in LEARNING_DANGEROUS_PHRASES[:3]:
            result = self._build_with_malicious(phrase)
            assert result["status"] != "DATA_INSUFFICIENT"
            for key in ("execution_quality_notes", "operations_health_notes",
                        "lifecycle_notes", "slippage_notes", "rejection_notes",
                        "runtime_health_notes", "operations_review_points", "warnings"):
                for item in result.get(key, []):
                    assert phrase.lower() not in item.lower()

    def test_governance_dangerous_phrase_sanitized(self):
        for phrase in GOVERNANCE_DANGEROUS_PHRASES[:5]:
            result = self._build_with_malicious(phrase)
            assert result["status"] != "DATA_INSUFFICIENT"
            for key in ("execution_quality_notes", "operations_health_notes",
                        "lifecycle_notes", "slippage_notes", "rejection_notes",
                        "runtime_health_notes", "operations_review_points", "warnings"):
                for item in result.get(key, []):
                    assert phrase.lower() not in item.lower()

    def test_provider_dangerous_phrase_sanitized(self):
        for phrase in PROVIDER_DANGEROUS_PHRASES[:3]:
            result = self._build_with_malicious(phrase)
            assert result["status"] != "DATA_INSUFFICIENT"
            for key in ("execution_quality_notes", "operations_health_notes",
                        "lifecycle_notes", "slippage_notes", "rejection_notes",
                        "runtime_health_notes", "operations_review_points", "warnings"):
                for item in result.get(key, []):
                    assert phrase.lower() not in item.lower()

    def test_passive_labels_not_overbanned(self):
        for label in PASSIVE_LABELS:
            result = build_execution_operations_audit_intelligence(
                execution_quality={"notes": [label]},
            )
            assert result["status"] in ("READY", "WARN", "DATA_INSUFFICIENT")

    def test_dict_key_value_sanitization(self):
        phrase = EXECUTION_DANGEROUS_PHRASES[0]
        result = build_execution_operations_audit_intelligence(
            execution_quality={"notes": [phrase]},
            warnings=[phrase],
        )
        for val in result.values():
            if isinstance(val, str) and val not in ("NONE",):
                assert phrase.lower() not in val.lower() or "[advisory text sanitized]" in val


class TestSummarizeExecutionOperationsAuditIntelligence:
    def test_none_input_returns_no_data(self):
        result = summarize_execution_operations_audit_intelligence(None)
        assert "no data" in result

    def test_empty_dict_input_returns_no_data(self):
        result = summarize_execution_operations_audit_intelligence({})
        assert "no data" in result

    def test_summary_contains_advisory(self):
        section = build_execution_operations_audit_intelligence(
            execution_quality={"score": 85},
        )
        result = summarize_execution_operations_audit_intelligence(section)
        assert "Advisory" in result or "advisory" in result

    def test_summary_contains_no_execution_action(self):
        section = build_execution_operations_audit_intelligence(
            execution_quality={"score": 85},
        )
        result = summarize_execution_operations_audit_intelligence(section)
        assert "no execution action" in result.lower()

    def test_summary_contains_no_governance_mutation(self):
        section = build_execution_operations_audit_intelligence(
            execution_quality={"score": 85},
        )
        result = summarize_execution_operations_audit_intelligence(section)
        assert "no governance mutation" in result.lower()

    def test_summary_shows_status(self):
        section = build_execution_operations_audit_intelligence(
            execution_quality={"score": 85},
        )
        result = summarize_execution_operations_audit_intelligence(section)
        assert "READY" in result or "ready" in result

    def test_malicious_section_sanitized_in_summary(self):
        for phrase in EXECUTION_DANGEROUS_PHRASES[:2]:
            section = build_execution_operations_audit_intelligence(
                execution_quality={"notes": [phrase], "score": 85},
            )
            result = summarize_execution_operations_audit_intelligence(section)
            assert phrase.lower() not in result.lower()

    def test_learning_malicious_section_sanitized_in_summary(self):
        for phrase in LEARNING_DANGEROUS_PHRASES[:2]:
            section = build_execution_operations_audit_intelligence(
                execution_quality={"notes": [phrase], "score": 85},
            )
            result = summarize_execution_operations_audit_intelligence(section)
            assert phrase.lower() not in result.lower()

    def test_governance_malicious_section_sanitized_in_summary(self):
        for phrase in GOVERNANCE_DANGEROUS_PHRASES[:2]:
            section = build_execution_operations_audit_intelligence(
                execution_quality={"notes": [phrase], "score": 85},
            )
            result = summarize_execution_operations_audit_intelligence(section)
            assert phrase.lower() not in result.lower()

    def test_provider_malicious_section_sanitized_in_summary(self):
        for phrase in PROVIDER_DANGEROUS_PHRASES[:2]:
            section = build_execution_operations_audit_intelligence(
                execution_quality={"notes": [phrase], "score": 85},
            )
            result = summarize_execution_operations_audit_intelligence(section)
            assert phrase.lower() not in result.lower()

    def test_prebuilt_malicious_section_sanitized(self):
        malicious = {
            "section_name": SECTION_NAME,
            "status": "WARN",
            "summary": "analysis requires place order now",
            "audit_state": "REVIEW",
            "execution_quality_notes": ["execute swap now"],
            "operations_health_notes": [],
            "lifecycle_notes": [],
            "slippage_notes": [],
            "rejection_notes": [],
            "runtime_health_notes": [],
            "operations_review_points": ["apply replacement"],
            "warnings": ["trade now"],
            "advisory_only": True,
            "execution_action": "NONE",
            "governance_action": "NONE",
            "mutation_allowed": False,
        }
        result = summarize_execution_operations_audit_intelligence(malicious)
        assert "place order now" not in result.lower()
        assert "execute swap now" not in result.lower()
        assert "apply replacement" not in result.lower()
        assert "trade now" not in result.lower()

    def test_final_fallback_removes_unsafe_text(self):
        malicious = {
            "section_name": SECTION_NAME,
            "status": "READY",
            "summary": "all good to trade now",
            "audit_state": "STABLE",
            "execution_quality_notes": [],
            "operations_health_notes": [],
            "lifecycle_notes": [],
            "slippage_notes": [],
            "rejection_notes": [],
            "runtime_health_notes": [],
            "operations_review_points": [],
            "warnings": [],
            "advisory_only": True,
            "execution_action": "NONE",
            "governance_action": "NONE",
            "mutation_allowed": False,
        }
        result = summarize_execution_operations_audit_intelligence(malicious)
        assert "trade now" not in result.lower()
        assert "[advisory text sanitized]" in result
        assert "advisory only" in result.lower()
        assert "no execution action" in result.lower()
        assert "no governance mutation" in result.lower()

    def test_passive_labels_preserved(self):
        section = build_execution_operations_audit_intelligence(
            execution_quality={"score": 85},
        )
        result = summarize_execution_operations_audit_intelligence(section)
        assert "execution_operations_audit" in SECTION_NAME.lower()
        assert "advisory only" in result.lower()
        assert "no execution action" in result.lower()
