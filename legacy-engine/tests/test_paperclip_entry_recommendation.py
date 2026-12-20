from __future__ import annotations

import pytest
from app.paperclip_entry_recommendation import (
    PaperclipEntryRecommendationSettings,
    PaperclipEntryRecommendationEvidence,
    PaperclipEntryRecommendation,
    EntryRecommendationMode,
    EntryRecommendationStatus,
    RecommendationNextStep,
    DANGEROUS_FLAGS,
    run_entry_recommendation,
    CP12_ENTRY_RECOMMENDATION_VERSION,
)


class TestPaperclipEntryRecommendationDefaults:
    def test_default_settings_disabled(self):
        s = PaperclipEntryRecommendationSettings()
        assert s.enabled is False
        assert s.mode == "DISABLED"
        assert s.is_disabled() is True

    def test_disabled_produces_disabled_noop(self):
        s = PaperclipEntryRecommendationSettings()
        ev = PaperclipEntryRecommendationEvidence.from_fixture()
        rec = run_entry_recommendation(ev, settings=s)
        assert rec.status == EntryRecommendationStatus.DISABLED_NOOP.value

    def test_recommendation_only_must_be_explicit(self):
        s = PaperclipEntryRecommendationSettings(enabled=True, mode="RECOMMENDATION_ONLY")
        assert s.is_recommendation_only() is True

    def test_invalid_mode_falls_back_to_disabled(self):
        s = PaperclipEntryRecommendationSettings(enabled=True, mode="INVALID")
        assert s.mode == "DISABLED"
        assert s.enabled is False

    def test_no_runtime_authority(self):
        rec = PaperclipEntryRecommendation()
        assert rec.runtime_authority_enabled is False

    def test_no_order_execution(self):
        rec = PaperclipEntryRecommendation()
        assert rec.paperclip_order_execution_enabled is False
        assert rec.paper_order_execution_enabled is False
        assert rec.live_order_execution_enabled is False

    def test_no_broker_path(self):
        rec = PaperclipEntryRecommendation()
        assert rec.broker_path_reached is False
        assert rec.broker_path_modified is False

    def test_no_runtime_config_mutation(self):
        rec = PaperclipEntryRecommendation()
        assert rec.runtime_config_mutated is False

    def test_no_session_loop_wiring(self):
        rec = PaperclipEntryRecommendation()
        assert rec.session_loop_wired is False

    def test_no_agent_bridge_modification(self):
        rec = PaperclipEntryRecommendation()
        assert rec.agent_bridge_modified is False

    def test_no_exit_authority(self):
        rec = PaperclipEntryRecommendation()
        assert rec.exit_authority_enabled is False

    def test_no_halt_authority(self):
        rec = PaperclipEntryRecommendation()
        assert rec.halt_authority_enabled is False

    def test_all_dangerous_flags_false_in_recommendation(self):
        rec = PaperclipEntryRecommendation()
        for flag in DANGEROUS_FLAGS:
            assert getattr(rec, flag, False) is False, f"{flag} should be False"

    def test_python_veto_cannot_be_disabled_on_recommendation(self):
        rec = PaperclipEntryRecommendation(python_veto_required=False)
        assert rec.python_veto_required is True
        assert rec.to_dict()["python_veto_required"] is True

    def test_settings_cannot_disable_python_veto_requirement(self):
        settings = PaperclipEntryRecommendationSettings(
            enabled=True,
            mode="RECOMMENDATION_ONLY",
            require_python_veto_marker=False,
        )
        assert "python_veto_required" in settings.validate()

    def test_all_dangerous_flags_false_in_settings(self):
        s = PaperclipEntryRecommendationSettings()
        for flag in DANGEROUS_FLAGS:
            assert getattr(s, flag, False) is False, f"{flag} should be False"

    def test_settings_to_dict_paperclip_entry_recommendation_enabled(self):
        s = PaperclipEntryRecommendationSettings(enabled=True, mode="RECOMMENDATION_ONLY")
        d = s.to_dict()
        assert d["paperclip_entry_recommendation_enabled"] is True
        for flag in DANGEROUS_FLAGS:
            assert d[flag] is False, f"{flag} should be False in dict"

    def test_settings_to_dict_disabled_no_recommendation_flag(self):
        s = PaperclipEntryRecommendationSettings()
        d = s.to_dict()
        assert d["paperclip_entry_recommendation_enabled"] is False

    def test_recommendation_to_dict_has_paperclip_entry_recommendation_enabled(self):
        rec = PaperclipEntryRecommendation(mode="RECOMMENDATION_ONLY")
        d = rec.to_dict()
        assert d["paperclip_entry_recommendation_enabled"] is True
        for flag in DANGEROUS_FLAGS:
            assert d[flag] is False, f"{flag} should be False in dict"


class TestPaperclipEntryRecommendationEvidence:
    def test_from_fixture_defaults(self):
        ev = PaperclipEntryRecommendationEvidence.from_fixture()
        assert ev.source == "fixture"
        assert ev.cp11_status == "HUMAN_APPROVED_FOR_CP12_DESIGN_ONLY"
        assert ev.cp11_approved is True
        assert len(ev.final30_symbols) == 3
        assert ev.target_symbol == "RELIANCE"

    def test_from_fixture_no_report(self):
        ev = PaperclipEntryRecommendationEvidence.from_fixture(
            cp11_status="NO_REPORT", cp11_approved=False,
        )
        assert ev.cp11_status == "NO_REPORT"
        assert ev.cp11_approved is False

    def test_has_sufficient_preconditions_no_report_false(self):
        ev = PaperclipEntryRecommendationEvidence.from_fixture(
            cp11_status="NO_REPORT",
        )
        assert ev.has_sufficient_preconditions() is False

    def test_has_sufficient_preconditions_missing_evidence_false(self):
        ev = PaperclipEntryRecommendationEvidence.from_fixture(
            missing_required_evidence=["cp11_decision"],
        )
        assert ev.has_sufficient_preconditions() is False

    def test_has_sufficient_preconditions_valid_true(self):
        ev = PaperclipEntryRecommendationEvidence.from_fixture()
        assert ev.has_sufficient_preconditions() is True

    def test_has_cp11_approval_true(self):
        ev = PaperclipEntryRecommendationEvidence.from_fixture()
        assert ev.has_cp11_approval is True

    def test_has_cp11_approval_false_when_not_approved(self):
        ev = PaperclipEntryRecommendationEvidence.from_fixture(
            cp11_status="DESIGN_READY_FOR_HUMAN_REVIEW", cp11_approved=False,
        )
        assert ev.has_cp11_approval is False

    def test_has_valid_final30_valid(self):
        ev = PaperclipEntryRecommendationEvidence.from_fixture()
        ok, reason = ev.has_valid_final30()
        assert ok is True
        assert reason == ""

    def test_has_valid_final30_empty_symbols(self):
        ev = PaperclipEntryRecommendationEvidence.from_fixture(
            final30_symbols=[], target_symbol="",
        )
        ok, reason = ev.has_valid_final30()
        assert ok is False
        assert reason == "empty_final30"

    def test_has_valid_final30_symbol_not_in_list(self):
        ev = PaperclipEntryRecommendationEvidence.from_fixture(
            final30_symbols=["TCS", "HDFCBANK"],
            target_symbol="RELIANCE",
        )
        ok, reason = ev.has_valid_final30()
        assert ok is False
        assert reason == "symbol_not_in_final30"

    def test_has_valid_final30_no_target(self):
        ev = PaperclipEntryRecommendationEvidence.from_fixture(
            target_symbol="",
        )
        ok, reason = ev.has_valid_final30()
        assert ok is False

    def test_has_valid_fact_packet_missing_hash(self):
        ev = PaperclipEntryRecommendationEvidence.from_fixture(
            fact_packet_hash="",
        )
        ok, reason = ev.has_valid_fact_packet()
        assert ok is False
        assert reason == "missing_fact_packet_hash"

    def test_has_valid_fact_packet_missing_session(self):
        ev = PaperclipEntryRecommendationEvidence.from_fixture(
            session_id="",
        )
        ok, reason = ev.has_valid_fact_packet()
        assert ok is False
        assert reason == "missing_session_id"

    def test_has_valid_signed_verdict_missing_id(self):
        ev = PaperclipEntryRecommendationEvidence.from_fixture(
            signed_verdict_id="",
        )
        ok, reason = ev.has_valid_signed_verdict()
        assert ok is False
        assert reason == "missing_signed_verdict_id"

    def test_has_valid_signed_verdict_not_validated(self):
        ev = PaperclipEntryRecommendationEvidence.from_fixture(
            verdict_validated=False,
        )
        ok, reason = ev.has_valid_signed_verdict()
        assert ok is False
        assert reason == "signed_verdict_not_validated"

    def test_has_valid_signed_verdict_valid(self):
        ev = PaperclipEntryRecommendationEvidence.from_fixture()
        ok, reason = ev.has_valid_signed_verdict()
        assert ok is True
        assert reason == ""

    def test_has_cp11_rejection_true(self):
        for status in ("HUMAN_REVIEW_REJECTED", "INSUFFICIENT_EVIDENCE", "BLOCKED_BY_SAFETY", "BLOCKED_BY_INVALID_EVIDENCE"):
            ev = PaperclipEntryRecommendationEvidence.from_fixture(
                cp11_status=status, cp11_approved=False,
            )
            assert ev.has_cp11_rejection() is True, f"should reject {status}"

    def test_has_cp11_rejection_false(self):
        ev = PaperclipEntryRecommendationEvidence.from_fixture()
        assert ev.has_cp11_rejection() is False

    def test_is_legacy_41_safe(self):
        ev = PaperclipEntryRecommendationEvidence.from_fixture()
        assert ev.is_legacy_41_safe() is True


class TestPaperclipEntryRecommendationEmpty:
    def test_recommendation_force_falses_safety_flags(self):
        rec = PaperclipEntryRecommendation(
            runtime_authority_enabled=True,
            paperclip_paper_execution_enabled=True,
        )
        assert rec.runtime_authority_enabled is False
        assert rec.paperclip_paper_execution_enabled is False
        rec2 = PaperclipEntryRecommendation()
        for flag in DANGEROUS_FLAGS:
            assert getattr(rec2, flag, False) is False
