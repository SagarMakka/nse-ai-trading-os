from __future__ import annotations

from copy import deepcopy

import pytest

from app.phase4.report_composer import (
    REPORT_NAME,
    ADVISORY_ONLY,
    build_phase4_batch_a_report_pack,
    compose_phase4_batch_a_report,
    render_phase4_batch_a_report,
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


class TestBuildPhase4BatchAReportPack:
    def test_baseline_empty_input(self):
        result = build_phase4_batch_a_report_pack()
        assert isinstance(result, dict)
        assert result["report_name"] == REPORT_NAME
        assert result["advisory_only"] is True
        assert result["execution_action"] == "NONE"

    def test_all_keys_present(self):
        result = build_phase4_batch_a_report_pack()
        expected_keys = {
            "report_name", "status", "summary",
            "operator_intelligence", "playbook_intelligence",
            "replacement_preview", "extra_sections", "metadata",
            "warnings", "advisory_only", "execution_action",
        }
        assert result.keys() == expected_keys

    def test_prebuilt_sections_respected(self):
        op_intel = {"section_name": "OPERATOR_INTELLIGENCE", "status": "READY", "warnings": []}
        pb_intel = {"section_name": "PLAYBOOK_INTELLIGENCE", "status": "READY", "warnings": []}
        result = build_phase4_batch_a_report_pack(
            operator_intelligence=op_intel,
            playbook_intelligence=pb_intel,
        )
        assert result["operator_intelligence"]["status"] == "READY"
        assert result["playbook_intelligence"]["status"] == "READY"

    def test_report_status_warn_when_section_warns(self):
        op_intel = {"section_name": "OPERATOR_INTELLIGENCE", "status": "WARN", "warnings": ["test"]}
        result = build_phase4_batch_a_report_pack(
            operator_intelligence=op_intel,
        )
        assert result["status"] == "WARN"

    def test_report_status_data_insufficient_when_no_sections(self):
        result = build_phase4_batch_a_report_pack()
        assert result["status"] == "DATA_INSUFFICIENT"

    def test_replacement_preview_included(self):
        result = build_phase4_batch_a_report_pack(
            replacement_preview="Preview: no replacement action recommended.",
        )
        assert "Preview:" in result["replacement_preview"]

    def test_extra_sections_copied_safely(self):
        extra = [{"name": "EXTRA_1", "status": "OK", "summary": "Extra section data"}]
        result = build_phase4_batch_a_report_pack(extra_sections=extra)
        assert len(result["extra_sections"]) == 1
        assert result["extra_sections"][0]["name"] == "EXTRA_1"
        extra.append({"name": "EXTRA_2"})
        assert len(result["extra_sections"]) == 1

    def test_metadata_copied_safely(self):
        meta = {"version": "1.0", "generated_at": "2026-06-16"}
        result = build_phase4_batch_a_report_pack(metadata=meta)
        assert result["metadata"]["version"] == "1.0"
        meta["version"] = "2.0"
        assert result["metadata"]["version"] == "1.0"

    def test_no_input_mutation(self):
        op = {"section_name": "TEST", "status": "READY", "warnings": []}
        original = deepcopy(op)
        build_phase4_batch_a_report_pack(operator_intelligence=op)
        assert op == original

    def test_deterministic_output(self):
        kwargs = {
            "replacement_preview": "Test preview",
            "metadata": {"key": "value"},
        }
        r1 = build_phase4_batch_a_report_pack(**kwargs)
        r2 = build_phase4_batch_a_report_pack(**kwargs)
        assert r1 == r2


class TestComposePhase4BatchAReport:
    def test_compose_builds_operator_and_playbook(self):
        result = compose_phase4_batch_a_report(
            market_regime={"regime": "TRENDING_UP", "regime_quality": "HIGH"},
        )
        assert isinstance(result, dict)
        assert "operator_intelligence" in result
        assert "playbook_intelligence" in result
        assert result["operator_intelligence"]["section_name"] == "OPERATOR_INTELLIGENCE"
        assert result["playbook_intelligence"]["section_name"] == "PLAYBOOK_INTELLIGENCE"

    def test_compose_with_all_params(self):
        result = compose_phase4_batch_a_report(
            market_regime={"regime": "TRENDING_UP", "regime_quality": "HIGH"},
            current_day_pulse={"pulse_status": "OK"},
            evidence_board={"status": "PASS"},
            playbook_route={"route_status": "OK", "playbook_id": "PB1", "maturity_state": "ACTIVE", "confidence_score": 70.0},
            playbook_governance={"governance_status": "OK"},
            replacement_advisory={"status": "APPROVED_ADVISORY"},
            replacement_preview="No replacements needed.",
            trade_quality={"score": 75.0, "grade": "B"},
            smart_exit={"status": "OK"},
            runtime_health={"health_status": "OK"},
            warnings=[],
            metadata={"version": "1.0"},
            extra_sections=[{"name": "CUSTOM", "status": "OK"}],
        )
        assert result["status"] == "READY"
        assert result["operator_intelligence"]["status"] == "READY"
        assert result["playbook_intelligence"]["status"] == "READY"


class TestRenderPhase4BatchAReport:
    def test_render_contains_required_headers(self):
        report = build_phase4_batch_a_report_pack()
        rendered = render_phase4_batch_a_report(report)
        assert "PHASE4_BATCH_A_REPORT" in rendered
        assert "OPERATOR_INTELLIGENCE" in rendered
        assert "PLAYBOOK_INTELLIGENCE" in rendered

    def test_render_contains_advisory_only(self):
        report = build_phase4_batch_a_report_pack()
        rendered = render_phase4_batch_a_report(report)
        assert "Advisory only" in rendered or "ADVISORY ONLY" in rendered

    def test_render_contains_no_execution_action(self):
        report = build_phase4_batch_a_report_pack()
        rendered = render_phase4_batch_a_report(report)
        assert "No execution action" in rendered

    def test_render_no_actionable_language(self):
        report = build_phase4_batch_a_report_pack()
        rendered = render_phase4_batch_a_report(report)
        rendered_lower = rendered.lower()
        for term in DANGEROUS_PHRASES:
            assert term not in rendered_lower, f"Found actionable term: {term}"

    def test_malformed_report_renders_baseline(self):
        rendered = render_phase4_batch_a_report(None)
        assert "PHASE4_BATCH_A_REPORT" in rendered
        assert "DATA_INSUFFICIENT" in rendered

    def test_render_with_content(self):
        report = compose_phase4_batch_a_report(
            market_regime={"regime": "TRENDING_UP", "regime_quality": "HIGH"},
            replacement_preview="Preview: all replacements on hold.",
        )
        rendered = render_phase4_batch_a_report(report)
        assert "TRENDING_UP" in rendered or "TRENDING" in rendered
        assert "Preview:" in rendered

    def test_render_extra_sections(self):
        report = build_phase4_batch_a_report_pack(
            extra_sections=[{"name": "EXTRA_SEC", "status": "OK", "summary": "Test extra"}],
        )
        rendered = render_phase4_batch_a_report(report)
        assert "EXTRA_SEC" in rendered
        assert "OK" in rendered

    def test_deterministic_render(self):
        report = build_phase4_batch_a_report_pack(
            metadata={"test": "value"},
        )
        r1 = render_phase4_batch_a_report(report)
        r2 = render_phase4_batch_a_report(report)
        assert r1 == r2


class TestActionablePhraseSanitization:
    def test_actionable_replacement_preview_sanitized(self):
        report = build_phase4_batch_a_report_pack(
            replacement_preview="Please replace now with new playbook",
        )
        rendered = render_phase4_batch_a_report(report)
        rendered_lower = rendered.lower()
        for term in DANGEROUS_PHRASES:
            assert term not in rendered_lower, f"Found actionable term: {term}"

    def test_actionable_extra_section_summary_sanitized(self):
        report = build_phase4_batch_a_report_pack(
            extra_sections=[{"name": "CUSTOM", "status": "OK", "summary": "trade now advice"}],
        )
        rendered = render_phase4_batch_a_report(report)
        rendered_lower = rendered.lower()
        for term in DANGEROUS_PHRASES:
            assert term not in rendered_lower, f"Found actionable term: {term}"

    def test_actionable_metadata_value_sanitized(self):
        report = build_phase4_batch_a_report_pack(
            metadata={"instruction": "place order immediately"},
        )
        rendered = render_phase4_batch_a_report(report)
        rendered_lower = rendered.lower()
        for term in DANGEROUS_PHRASES:
            assert term not in rendered_lower, f"Found actionable term: {term}"

    def test_actionable_warnings_sanitized(self):
        report = build_phase4_batch_a_report_pack(
            metadata={"key": "val"},
        )
        report["warnings"] = ["execute swap and sell now"]
        rendered = render_phase4_batch_a_report(report)
        rendered_lower = rendered.lower()
        for term in DANGEROUS_PHRASES:
            assert term not in rendered_lower, f"Found actionable term: {term}"

    def test_prebuilt_malicious_top_level_summary_sanitized(self):
        report = build_phase4_batch_a_report_pack()
        report["summary"] = "buy now"
        rendered = render_phase4_batch_a_report(report)
        rendered_lower = rendered.lower()
        for term in DANGEROUS_PHRASES:
            assert term not in rendered_lower, f"Found actionable term: {term}"
        assert "[advisory text sanitized]" in rendered

    def test_actionable_metadata_key_sanitized(self):
        report = build_phase4_batch_a_report_pack(
            metadata={"place order": "execute swap"},
        )
        rendered = render_phase4_batch_a_report(report)
        rendered_lower = rendered.lower()
        for term in DANGEROUS_PHRASES:
            assert term not in rendered_lower, f"Found actionable term: {term}"
        assert "[advisory text sanitized]" in rendered

    def test_final_fallback_returns_safe_report_when_dangerous_phrase_present(self):
        report = build_phase4_batch_a_report_pack()
        report["status"] = "buy now"
        rendered = render_phase4_batch_a_report(report)
        rendered_lower = rendered.lower()
        for term in DANGEROUS_PHRASES:
            assert term not in rendered_lower, f"Found actionable term: {term}"
        assert "PHASE4_BATCH_A_REPORT" in rendered
        assert "Advisory only" in rendered or "ADVISORY ONLY" in rendered
        assert "No execution action" in rendered

    def test_prebuilt_malicious_operator_summary_sanitized(self):
        report = build_phase4_batch_a_report_pack(
            operator_intelligence={
                "section_name": "OPERATOR_INTELLIGENCE",
                "status": "WARN",
                "summary": "apply replacement NOW",
                "warnings": ["replace now"],
                "operator_notes": ["buy now"],
                "advisory_only": True,
                "execution_action": "NONE",
            },
        )
        rendered = render_phase4_batch_a_report(report)
        rendered_lower = rendered.lower()
        for term in DANGEROUS_PHRASES:
            assert term not in rendered_lower, f"Found actionable term: {term}"

    def test_prebuilt_malicious_playbook_summary_sanitized(self):
        report = build_phase4_batch_a_report_pack(
            playbook_intelligence={
                "section_name": "PLAYBOOK_INTELLIGENCE",
                "status": "WARN",
                "selected_playbook": "PB1",
                "route_status": "OK",
                "maturity_state": "ACTIVE",
                "confidence_band": "HIGH",
                "supporting_factors": ["swap now"],
                "weaknesses": ["cancel order"],
                "blockers": ["modify order"],
                "warnings": ["trade now"],
                "advisory_only": True,
                "execution_action": "NONE",
            },
        )
        rendered = render_phase4_batch_a_report(report)
        rendered_lower = rendered.lower()
        for term in DANGEROUS_PHRASES:
            assert term not in rendered_lower, f"Found actionable term: {term}"

    def test_no_dangerous_phrase_in_render_output(self):
        report = build_phase4_batch_a_report_pack(
            replacement_preview="replace now with new plan",
            metadata={"action": "send order immediately"},
            extra_sections=[{"name": "TRADE", "status": "WARN", "summary": "buy now advice"}],
            operator_intelligence={
                "section_name": "OPERATOR_INTELLIGENCE",
                "status": "WARN",
                "summary": "sell now",
                "warnings": ["place order"],
                "operator_notes": ["modify order"],
                "advisory_only": True,
                "execution_action": "NONE",
            },
            playbook_intelligence={
                "section_name": "PLAYBOOK_INTELLIGENCE",
                "status": "WARN",
                "selected_playbook": "PB1",
                "route_status": "OK",
                "maturity_state": "ACTIVE",
                "confidence_band": "LOW",
                "supporting_factors": ["cancel order"],
                "weaknesses": ["execute swap"],
                "blockers": ["apply replacement"],
                "warnings": ["swap now"],
                "advisory_only": True,
                "execution_action": "NONE",
            },
        )
        report["warnings"] = ["replace now warning", "trade now alert"]
        rendered = render_phase4_batch_a_report(report)
        rendered_lower = rendered.lower()
        for term in DANGEROUS_PHRASES:
            assert term not in rendered_lower, f"Found actionable term: {term}"
