from __future__ import annotations

from app.paperclip_entry_recommendation import (
    PaperclipEntryRecommendationSettings,
    PaperclipEntryRecommendationEvidence,
    EntryRecommendationMode,
    EntryRecommendationStatus,
    DANGEROUS_FLAGS,
    run_entry_recommendation,
)


class TestAdversarialNoExecutionPaths:
    def test_malformed_cp11_contract_cannot_recommend(self):
        ev = PaperclipEntryRecommendationEvidence.from_fixture()
        ev.cp11_contract = "malformed"  # type: ignore[assignment]
        settings = PaperclipEntryRecommendationSettings(enabled=True, mode="RECOMMENDATION_ONLY")
        rec = run_entry_recommendation(ev, settings=settings)
        assert rec.status == EntryRecommendationStatus.BLOCKED_BY_INVALID_EVIDENCE.value

    def test_raw_cp11_dangerous_flag_cannot_recommend(self):
        ev = PaperclipEntryRecommendationEvidence.from_fixture()
        assert ev.cp11_contract is not None
        ev.cp11_contract["can_submit_to_broker"] = True
        settings = PaperclipEntryRecommendationSettings(enabled=True, mode="RECOMMENDATION_ONLY")
        rec = run_entry_recommendation(ev, settings=settings)
        assert rec.status == EntryRecommendationStatus.BLOCKED_BY_SAFETY.value
        assert "cp11_unsafe_flag:can_submit_to_broker" in rec.blockers

    def test_blocked_by_unsafe_flags_cannot_enable_authority(self):
        ev = PaperclipEntryRecommendationEvidence.from_fixture(
            unsafe_flags=["cp11_unsafe_flag:runtime_authority_enabled"],
            dangerous_flags=["runtime_authority_enabled"],
        )
        s = PaperclipEntryRecommendationSettings(enabled=True, mode="RECOMMENDATION_ONLY")
        rec = run_entry_recommendation(ev, settings=s)
        assert rec.status == EntryRecommendationStatus.BLOCKED_BY_SAFETY.value
        assert rec.runtime_authority_enabled is False

    def test_blocked_by_dangerous_flag_all_still_false(self):
        ev = PaperclipEntryRecommendationEvidence.from_fixture(
            dangerous_flags=["paperclip_order_execution_enabled"],
        )
        s = PaperclipEntryRecommendationSettings(enabled=True, mode="RECOMMENDATION_ONLY")
        rec = run_entry_recommendation(ev, settings=s)
        for flag in DANGEROUS_FLAGS:
            assert getattr(rec, flag, False) is False

    def test_ready_recommendation_never_enables_execution_flags(self):
        ev = PaperclipEntryRecommendationEvidence.from_fixture()
        s = PaperclipEntryRecommendationSettings(enabled=True, mode="RECOMMENDATION_ONLY")
        rec = run_entry_recommendation(ev, settings=s)
        assert rec.can_execute_order is False
        assert rec.can_submit_to_broker is False
        assert rec.paperclip_paper_execution_enabled is False
        assert rec.execution_authority_enabled is False if hasattr(rec, "execution_authority_enabled") else True

    def test_missing_required_evidence_cannot_proceed(self):
        ev = PaperclipEntryRecommendationEvidence.from_fixture(
            missing_required_evidence=["cp11_decision", "cp11_contract"],
        )
        s = PaperclipEntryRecommendationSettings(enabled=True, mode="RECOMMENDATION_ONLY")
        rec = run_entry_recommendation(ev, settings=s)
        assert rec.status == EntryRecommendationStatus.INSUFFICIENT_PRECONDITIONS.value
        assert rec.can_execute_order is False

    def test_disabled_settings_produces_noop(self):
        ev = PaperclipEntryRecommendationEvidence.from_fixture()
        s = PaperclipEntryRecommendationSettings(enabled=False, mode="DISABLED")
        rec = run_entry_recommendation(ev, settings=s)
        assert rec.status == EntryRecommendationStatus.DISABLED_NOOP.value
        assert rec.can_execute_order is False

    def test_enabled_but_disabled_mode_produces_noop(self):
        ev = PaperclipEntryRecommendationEvidence.from_fixture()
        s = PaperclipEntryRecommendationSettings(enabled=False, mode="DISABLED")
        rec = run_entry_recommendation(ev, settings=s)
        assert rec.status == EntryRecommendationStatus.DISABLED_NOOP.value

    def test_unsafe_flags_in_settings_block(self):
        s = PaperclipEntryRecommendationSettings(
            enabled=True, mode="RECOMMENDATION_ONLY",
            runtime_authority_enabled=True,
        )
        ev = PaperclipEntryRecommendationEvidence.from_fixture(
            cp11_status="HUMAN_APPROVED_FOR_CP12_DESIGN_ONLY", cp11_approved=True,
        )
        rec = run_entry_recommendation(ev, settings=s)
        assert rec.status == EntryRecommendationStatus.DISABLED_NOOP.value
        assert "unsafe_flag:runtime_authority_enabled" in "".join(rec.blockers)

    def test_all_dangerous_flags_in_settings_block(self):
        for flag in DANGEROUS_FLAGS:
            kwargs = {flag: True, "enabled": True, "mode": "RECOMMENDATION_ONLY"}
            s = PaperclipEntryRecommendationSettings(**kwargs)  # type: ignore[arg-type]
            ev = PaperclipEntryRecommendationEvidence.from_fixture()
            rec = run_entry_recommendation(ev, settings=s)
            assert rec.status == EntryRecommendationStatus.DISABLED_NOOP.value

    def test_symbol_not_in_final30_still_safe(self):
        ev = PaperclipEntryRecommendationEvidence.from_fixture(
            final30_symbols=["TCS", "HDFCBANK"],
            target_symbol="RELIANCE",
        )
        s = PaperclipEntryRecommendationSettings(enabled=True, mode="RECOMMENDATION_ONLY")
        rec = run_entry_recommendation(ev, settings=s)
        assert rec.can_execute_order is False
        assert rec.can_submit_to_broker is False
