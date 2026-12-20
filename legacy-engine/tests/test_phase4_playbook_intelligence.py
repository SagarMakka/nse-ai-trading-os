from __future__ import annotations

from copy import deepcopy

import pytest

from app.phase4.playbook_intelligence import (
    SECTION_NAME,
    ADVISORY_ONLY,
    build_playbook_intelligence,
    summarize_playbook_intelligence,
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


class TestBuildPlaybookIntelligence:
    def test_baseline_empty_input_returns_data_insufficient(self):
        result = build_playbook_intelligence()
        assert isinstance(result, dict)
        assert result["status"] == "DATA_INSUFFICIENT"
        assert result["advisory_only"] is True
        assert result["execution_action"] == "NONE"
        assert result["section_name"] == SECTION_NAME

    def test_accepted_playbook_route_returns_ready(self):
        result = build_playbook_intelligence(
            playbook_route={
                "route_status": "OK",
                "playbook_id": "TEST_PB",
                "playbook_family": "MOMENTUM",
                "maturity_state": "ACTIVE",
                "confidence_score": 75.0,
            },
        )
        assert result["status"] == "READY"

    def test_rejected_blocked_route_returns_warn(self):
        result = build_playbook_intelligence(
            playbook_route={
                "route_status": "BLOCKED",
                "playbook_id": "TEST_PB",
                "maturity_state": "EXPERIMENTAL",
                "confidence_score": 30.0,
            },
        )
        assert result["status"] == "WARN"

    def test_degraded_governance_returns_warn(self):
        result = build_playbook_intelligence(
            playbook_governance={
                "governance_status": "WARNING",
                "playbook_id": "TEST_PB",
            },
        )
        assert result["status"] == "WARN"

    def test_selected_playbook_extracted_from_route(self):
        result = build_playbook_intelligence(
            playbook_route={
                "route_status": "OK",
                "playbook_id": "ROUTE_PB",
                "playbook_family": "MOMENTUM",
                "maturity_state": "ACTIVE",
                "confidence_score": 70.0,
            },
        )
        assert result["selected_playbook"] == "ROUTE_PB"

    def test_selected_playbook_falls_back_to_governance(self):
        result = build_playbook_intelligence(
            playbook_governance={
                "governance_status": "OK",
                "playbook_id": "GOV_PB",
            },
        )
        assert result["selected_playbook"] == "GOV_PB"

    def test_supporting_factors_copied_safely(self):
        result = build_playbook_intelligence(
            playbook_route={
                "route_status": "OK",
                "playbook_id": "PB1",
                "maturity_state": "ACTIVE",
                "confidence_score": 80.0,
            },
            market_regime={"regime": "TRENDING_UP"},
        )
        assert isinstance(result["supporting_factors"], list)

    def test_blockers_copied_safely(self):
        result = build_playbook_intelligence(
            playbook_route={
                "route_status": "BLOCKED",
                "playbook_id": "PB1",
                "maturity_state": "DEGRADED",
                "confidence_score": 20.0,
                "warnings": ["BLOCKED_BY_REGIME"],
            },
        )
        assert isinstance(result["blockers"], list)

    def test_malformed_inputs_do_not_raise(self):
        result = build_playbook_intelligence(
            playbook_route="not_a_dict",
            playbook_governance=None,
            market_regime=[1, 2, 3],
            warnings="not_a_list",
        )
        assert isinstance(result, dict)
        assert result["status"] in ("DATA_INSUFFICIENT", "READY", "WARN")

    def test_no_input_mutation(self):
        route = {
            "route_status": "OK",
            "playbook_id": "PB1",
            "maturity_state": "ACTIVE",
            "confidence_score": 75.0,
        }
        original = deepcopy(route)
        build_playbook_intelligence(playbook_route=route)
        assert route == original

    def test_deterministic_output(self):
        kwargs = {
            "playbook_route": {
                "route_status": "OK",
                "playbook_id": "PB1",
                "maturity_state": "ACTIVE",
                "confidence_score": 75.0,
            },
            "warnings": ["test_warning"],
        }
        r1 = build_playbook_intelligence(**kwargs)
        r2 = build_playbook_intelligence(**kwargs)
        assert r1 == r2

    def test_summary_advisory_only(self):
        result = build_playbook_intelligence(
            playbook_route={
                "route_status": "OK",
                "playbook_id": "PB1",
                "maturity_state": "ACTIVE",
                "confidence_score": 75.0,
            },
        )
        assert "advisory" in result["summary"].lower() or "intelligence" in result["summary"].lower()

    def test_no_actionable_language(self):
        actionable = [
            "replace now", "apply replacement", "execute swap", "swap now",
            "trade now", "place order", "send order", "modify order",
            "cancel order", "buy now", "sell now",
        ]
        result = build_playbook_intelligence(
            playbook_route={
                "route_status": "OK",
                "playbook_id": "PB1",
                "maturity_state": "ACTIVE",
                "confidence_score": 75.0,
            },
        )
        summary_lower = result["summary"].lower()
        for term in actionable:
            assert term not in summary_lower, f"Found actionable term: {term}"


class TestSummarizePlaybookIntelligence:
    def test_none_input(self):
        result = summarize_playbook_intelligence(None)
        assert "no data" in result

    def test_empty_dict(self):
        result = summarize_playbook_intelligence({})
        assert "no data" in result

    def test_valid_section(self):
        section = build_playbook_intelligence(
            playbook_route={
                "route_status": "OK",
                "playbook_id": "PB1",
                "maturity_state": "ACTIVE",
                "confidence_score": 75.0,
            },
        )
        result = summarize_playbook_intelligence(section)
        assert "Playbook Intelligence" in result
        assert "Advisory only" in result

    def test_no_actionable_language(self):
        section = build_playbook_intelligence(
            playbook_route={
                "route_status": "OK",
                "playbook_id": "PB1",
                "maturity_state": "ACTIVE",
                "confidence_score": 75.0,
            },
        )
        result = summarize_playbook_intelligence(section)
        result_lower = result.lower()
        for term in DANGEROUS_PHRASES:
            assert term not in result_lower, f"Found actionable term: {term}"


class TestActionablePhraseSanitization:
    def test_actionable_warning_sanitized_in_section(self):
        section = build_playbook_intelligence(
            warnings=["place order now"],
        )
        for w in section.get("warnings", []):
            assert "place order" not in w.lower()

    def test_actionable_blocker_sanitized(self):
        section = build_playbook_intelligence(
            playbook_route={
                "warnings": ["execute swap now"],
                "route_status": "BLOCKED",
            },
        )
        for b in section.get("blockers", []):
            assert "execute swap" not in b.lower()

    def test_actionable_diagnostic_sanitized(self):
        section = build_playbook_intelligence(
            playbook_governance={
                "governance_status": "WARNING",
                "reasons": ["Reason: replace now"],
            },
        )
        for d in section.get("diagnostics", []):
            assert "replace now" not in d.lower()

    def test_prebuilt_malicious_section_sanitized_in_summarize(self):
        section = {
            "section_name": "PLAYBOOK_INTELLIGENCE",
            "status": "WARN",
            "selected_playbook": "PB1",
            "route_status": "OK",
            "maturity_state": "ACTIVE",
            "confidence_band": "HIGH",
            "supporting_factors": ["factor1"],
            "weaknesses": ["weak1"],
            "blockers": ["buy now"],
            "warnings": ["sell now"],
            "advisory_only": True,
            "execution_action": "NONE",
        }
        result = summarize_playbook_intelligence(section)
        result_lower = result.lower()
        for term in DANGEROUS_PHRASES:
            assert term not in result_lower, f"Found actionable term: {term}"

    def test_inputs_used_sanitized_in_diagnostics(self):
        section = build_playbook_intelligence(
            playbook_route={
                "route_status": "OK",
                "playbook_id": "PB1",
                "maturity_state": "ACTIVE",
                "confidence_score": 75.0,
                "inputs_used": ["buy now"],
            },
        )
        for d in section.get("diagnostics", []):
            d_lower = d.lower()
            for term in DANGEROUS_PHRASES:
                assert term not in d_lower, f"Found actionable term: {term}"
        diag_text = " ".join(section.get("diagnostics", []))
        assert "[advisory text sanitized]" in diag_text

    def test_inputs_used_sanitized_in_summarize(self):
        section = build_playbook_intelligence(
            playbook_route={
                "route_status": "OK",
                "playbook_id": "PB1",
                "maturity_state": "ACTIVE",
                "confidence_score": 75.0,
                "inputs_used": ["buy now"],
            },
        )
        result = summarize_playbook_intelligence(section)
        result_lower = result.lower()
        for term in DANGEROUS_PHRASES:
            assert term not in result_lower, f"Found actionable term: {term}"

    def test_no_dangerous_phrase_in_summarize_output(self):
        section = {
            "section_name": "PLAYBOOK_INTELLIGENCE",
            "status": "WARN",
            "selected_playbook": "PB1",
            "route_status": "OK",
            "maturity_state": "ACTIVE",
            "confidence_band": "MEDIUM",
            "supporting_factors": ["factor1", "replace now"],
            "weaknesses": ["trade now"],
            "blockers": ["modify order", "place order"],
            "warnings": ["cancel order"],
            "advisory_only": True,
            "execution_action": "NONE",
        }
        result = summarize_playbook_intelligence(section)
        result_lower = result.lower()
        for term in DANGEROUS_PHRASES:
            assert term not in result_lower, f"Found actionable term: {term}"

    def test_build_selected_playbook_sanitized_when_dangerous(self):
        section = build_playbook_intelligence(
            playbook_route={
                "playbook_id": "buy now",
                "route_status": "OK",
                "maturity_state": "ACTIVE",
                "confidence_score": 75.0,
            },
        )
        assert section["selected_playbook"] == "[advisory text sanitized]"

    def test_build_selected_playbook_dangerous_not_in_summarize(self):
        section = build_playbook_intelligence(
            playbook_route={
                "playbook_id": "buy now",
                "route_status": "OK",
                "maturity_state": "ACTIVE",
                "confidence_score": 75.0,
            },
        )
        result = summarize_playbook_intelligence(section)
        result_lower = result.lower()
        assert "buy now" not in result_lower

    def test_prebuilt_malicious_scalar_fields_sanitized(self):
        section = {
            "section_name": "PLAYBOOK_INTELLIGENCE",
            "status": "buy now",
            "selected_playbook": "sell now",
            "route_status": "place order",
            "maturity_state": "execute swap",
            "confidence_band": "replace now",
            "supporting_factors": [],
            "weaknesses": [],
            "blockers": [],
            "warnings": [],
            "advisory_only": True,
            "execution_action": "NONE",
        }
        result = summarize_playbook_intelligence(section)
        result_lower = result.lower()
        for term in DANGEROUS_PHRASES:
            assert term not in result_lower, f"Found dangerous phrase: {term}"
