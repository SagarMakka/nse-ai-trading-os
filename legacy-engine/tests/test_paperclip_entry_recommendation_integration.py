from __future__ import annotations

from app.paperclip_entry_recommendation import (
    PaperclipEntryRecommendationSettings,
    PaperclipEntryRecommendationEvidence,
    EntryRecommendationMode,
    EntryRecommendationStatus,
    RecommendationNextStep,
    run_entry_recommendation,
)


class TestCP11EvidenceIntegration:
    def test_missing_cp11_decision_insufficient_preconditions(self):
        ev = PaperclipEntryRecommendationEvidence.from_fixture(
            cp11_status="NO_REPORT", cp11_approved=False,
            missing_required_evidence=["cp11_decision"],
        )
        s = PaperclipEntryRecommendationSettings(enabled=True, mode="RECOMMENDATION_ONLY")
        rec = run_entry_recommendation(ev, settings=s)
        assert rec.status == EntryRecommendationStatus.INSUFFICIENT_PRECONDITIONS.value

    def test_missing_cp11_contract_insufficient_preconditions(self):
        ev = PaperclipEntryRecommendationEvidence.from_fixture(
            cp11_status="HUMAN_APPROVED_FOR_CP12_DESIGN_ONLY", cp11_approved=True,
        )
        ev.cp11_contract = None
        ev.missing_required_evidence = ["cp11_contract"]
        s = PaperclipEntryRecommendationSettings(enabled=True, mode="RECOMMENDATION_ONLY")
        rec = run_entry_recommendation(ev, settings=s)
        assert rec.status == EntryRecommendationStatus.INSUFFICIENT_PRECONDITIONS.value

    def test_missing_cp11_safety_contract_insufficient_preconditions(self):
        ev = PaperclipEntryRecommendationEvidence.from_fixture(
            cp11_status="HUMAN_APPROVED_FOR_CP12_DESIGN_ONLY", cp11_approved=True,
        )
        ev.cp11_safety_contract = None
        ev.missing_required_evidence = ["cp11_safety_contract"]
        s = PaperclipEntryRecommendationSettings(enabled=True, mode="RECOMMENDATION_ONLY")
        rec = run_entry_recommendation(ev, settings=s)
        assert rec.status == EntryRecommendationStatus.INSUFFICIENT_PRECONDITIONS.value

    def test_cp11_not_approved_blocked(self):
        ev = PaperclipEntryRecommendationEvidence.from_fixture(
            cp11_status="DESIGN_READY_FOR_HUMAN_REVIEW", cp11_approved=False,
        )
        s = PaperclipEntryRecommendationSettings(enabled=True, mode="RECOMMENDATION_ONLY")
        rec = run_entry_recommendation(ev, settings=s)
        assert rec.status == EntryRecommendationStatus.BLOCKED_BY_CP11.value

    def test_cp11_safety_blocked_blocked(self):
        ev = PaperclipEntryRecommendationEvidence.from_fixture(
            cp11_status="BLOCKED_BY_SAFETY", cp11_approved=False,
        )
        s = PaperclipEntryRecommendationSettings(enabled=True, mode="RECOMMENDATION_ONLY")
        rec = run_entry_recommendation(ev, settings=s)
        assert rec.status == EntryRecommendationStatus.BLOCKED_BY_CP11.value

    def test_cp11_rejected_blocked(self):
        ev = PaperclipEntryRecommendationEvidence.from_fixture(
            cp11_status="HUMAN_REVIEW_REJECTED", cp11_approved=False,
        )
        s = PaperclipEntryRecommendationSettings(enabled=True, mode="RECOMMENDATION_ONLY")
        rec = run_entry_recommendation(ev, settings=s)
        assert rec.status == EntryRecommendationStatus.BLOCKED_BY_CP11.value

    def test_cp11_unsafe_flags_blocked(self):
        ev = PaperclipEntryRecommendationEvidence.from_fixture(
            unsafe_flags=["cp11_unsafe_flag:runtime_authority_enabled"],
        )
        s = PaperclipEntryRecommendationSettings(enabled=True, mode="RECOMMENDATION_ONLY")
        rec = run_entry_recommendation(ev, settings=s)
        assert rec.status == EntryRecommendationStatus.BLOCKED_BY_SAFETY.value

    def test_clean_cp11_approval_proceeds_to_recommendation_validation(self):
        ev = PaperclipEntryRecommendationEvidence.from_fixture()
        s = PaperclipEntryRecommendationSettings(enabled=True, mode="RECOMMENDATION_ONLY")
        rec = run_entry_recommendation(ev, settings=s)
        assert rec.status == EntryRecommendationStatus.RECOMMENDATION_READY_FOR_PYTHON_VETO.value


class TestFinal30FactVerdictBinding:
    def test_missing_final30_blocked(self):
        ev = PaperclipEntryRecommendationEvidence.from_fixture(
            final30_symbols=[], target_symbol="",
        )
        s = PaperclipEntryRecommendationSettings(enabled=True, mode="RECOMMENDATION_ONLY")
        rec = run_entry_recommendation(ev, settings=s)
        assert rec.status == EntryRecommendationStatus.BLOCKED_BY_FINAL30.value

    def test_empty_final30_blocked(self):
        ev = PaperclipEntryRecommendationEvidence.from_fixture(
            final30_symbols=[], target_symbol="",
        )
        s = PaperclipEntryRecommendationSettings(enabled=True, mode="RECOMMENDATION_ONLY")
        rec = run_entry_recommendation(ev, settings=s)
        assert rec.status == EntryRecommendationStatus.BLOCKED_BY_FINAL30.value

    def test_symbol_not_in_final30_blocked(self):
        ev = PaperclipEntryRecommendationEvidence.from_fixture(
            final30_symbols=["TCS", "HDFCBANK"],
            target_symbol="RELIANCE",
        )
        s = PaperclipEntryRecommendationSettings(enabled=True, mode="RECOMMENDATION_ONLY")
        rec = run_entry_recommendation(ev, settings=s)
        assert rec.status == EntryRecommendationStatus.BLOCKED_BY_FINAL30.value

    def test_missing_fact_packet_hash_blocked(self):
        ev = PaperclipEntryRecommendationEvidence.from_fixture(
            fact_packet_hash="",
        )
        s = PaperclipEntryRecommendationSettings(enabled=True, mode="RECOMMENDATION_ONLY")
        rec = run_entry_recommendation(ev, settings=s)
        assert rec.status == EntryRecommendationStatus.BLOCKED_BY_FACT_PACKET.value

    def test_missing_session_id_blocked(self):
        ev = PaperclipEntryRecommendationEvidence.from_fixture(
            session_id="",
        )
        s = PaperclipEntryRecommendationSettings(enabled=True, mode="RECOMMENDATION_ONLY")
        rec = run_entry_recommendation(ev, settings=s)
        assert rec.status == EntryRecommendationStatus.BLOCKED_BY_FACT_PACKET.value

    def test_missing_signed_verdict_id_blocked(self):
        ev = PaperclipEntryRecommendationEvidence.from_fixture(
            signed_verdict_id="", signed_verdict_hash="",
        )
        s = PaperclipEntryRecommendationSettings(enabled=True, mode="RECOMMENDATION_ONLY")
        rec = run_entry_recommendation(ev, settings=s)
        assert rec.status == EntryRecommendationStatus.BLOCKED_BY_SIGNED_VERDICT.value

    def test_invalid_signed_verdict_blocked(self):
        ev = PaperclipEntryRecommendationEvidence.from_fixture(
            verdict_validated=False,
        )
        s = PaperclipEntryRecommendationSettings(enabled=True, mode="RECOMMENDATION_ONLY")
        rec = run_entry_recommendation(ev, settings=s)
        assert rec.status == EntryRecommendationStatus.BLOCKED_BY_SIGNED_VERDICT.value

    def test_valid_all_evidence_recommendation_ready(self):
        ev = PaperclipEntryRecommendationEvidence.from_fixture()
        s = PaperclipEntryRecommendationSettings(enabled=True, mode="RECOMMENDATION_ONLY")
        rec = run_entry_recommendation(ev, settings=s)
        assert rec.status == EntryRecommendationStatus.RECOMMENDATION_READY_FOR_PYTHON_VETO.value


class TestHumanActions:
    def test_human_reject_recommendation_rejected(self):
        ev = PaperclipEntryRecommendationEvidence.from_fixture()
        s = PaperclipEntryRecommendationSettings(enabled=True, mode="RECOMMENDATION_ONLY")
        rec = run_entry_recommendation(ev, settings=s, human_reject=True)
        assert rec.status == EntryRecommendationStatus.RECOMMENDATION_REJECTED.value

    def test_human_approve_ready_recommendation(self):
        ev = PaperclipEntryRecommendationEvidence.from_fixture()
        s = PaperclipEntryRecommendationSettings(enabled=True, mode="RECOMMENDATION_ONLY")
        rec = run_entry_recommendation(ev, settings=s, human_approve=True)
        assert "human_approval_recorded_python_veto_still_required" in rec.warnings
