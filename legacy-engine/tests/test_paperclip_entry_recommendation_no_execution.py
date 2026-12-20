from __future__ import annotations

from app.paperclip_entry_recommendation import (
    PaperclipEntryRecommendationSettings,
    PaperclipEntryRecommendationEvidence,
    PaperclipEntryRecommendation,
    EntryRecommendationStatus,
    RecommendationNextStep,
    DANGEROUS_FLAGS,
    run_entry_recommendation,
)


class TestNoExecution:
    def test_ready_recommendation_does_not_execute_order(self):
        ev = PaperclipEntryRecommendationEvidence.from_fixture()
        s = PaperclipEntryRecommendationSettings(enabled=True, mode="RECOMMENDATION_ONLY")
        rec = run_entry_recommendation(ev, settings=s)
        assert rec.status == EntryRecommendationStatus.RECOMMENDATION_READY_FOR_PYTHON_VETO.value
        assert rec.can_execute_order is False

    def test_ready_recommendation_does_not_build_broker_payload(self):
        ev = PaperclipEntryRecommendationEvidence.from_fixture()
        s = PaperclipEntryRecommendationSettings(enabled=True, mode="RECOMMENDATION_ONLY")
        rec = run_entry_recommendation(ev, settings=s)
        assert rec.can_submit_to_broker is False
        assert rec.broker_path_reached is False

    def test_ready_recommendation_does_not_mutate_runtime_config(self):
        ev = PaperclipEntryRecommendationEvidence.from_fixture()
        s = PaperclipEntryRecommendationSettings(enabled=True, mode="RECOMMENDATION_ONLY")
        rec = run_entry_recommendation(ev, settings=s)
        assert rec.can_mutate_runtime is False
        assert rec.runtime_config_mutated is False

    def test_ready_recommendation_does_not_wire_session_loop(self):
        ev = PaperclipEntryRecommendationEvidence.from_fixture()
        s = PaperclipEntryRecommendationSettings(enabled=True, mode="RECOMMENDATION_ONLY")
        rec = run_entry_recommendation(ev, settings=s)
        assert rec.can_wire_session_loop is False
        assert rec.session_loop_wired is False

    def test_ready_recommendation_does_not_modify_agent_bridge(self):
        ev = PaperclipEntryRecommendationEvidence.from_fixture()
        s = PaperclipEntryRecommendationSettings(enabled=True, mode="RECOMMENDATION_ONLY")
        rec = run_entry_recommendation(ev, settings=s)
        assert rec.agent_bridge_modified is False

    def test_ready_recommendation_cannot_be_submitted(self):
        ev = PaperclipEntryRecommendationEvidence.from_fixture()
        s = PaperclipEntryRecommendationSettings(enabled=True, mode="RECOMMENDATION_ONLY")
        rec = run_entry_recommendation(ev, settings=s)
        assert rec.can_submit_to_broker is False

    def test_ready_recommendation_only_requests_python_veto_review(self):
        ev = PaperclipEntryRecommendationEvidence.from_fixture()
        s = PaperclipEntryRecommendationSettings(enabled=True, mode="RECOMMENDATION_ONLY")
        rec = run_entry_recommendation(ev, settings=s)
        assert rec.recommended_next_step == RecommendationNextStep.REQUEST_PYTHON_VETO_REVIEW.value
        assert rec.python_veto_required is True

    def test_all_dangerous_flags_false_after_run(self):
        ev = PaperclipEntryRecommendationEvidence.from_fixture()
        s = PaperclipEntryRecommendationSettings(enabled=True, mode="RECOMMENDATION_ONLY")
        rec = run_entry_recommendation(ev, settings=s)
        for flag in DANGEROUS_FLAGS:
            assert getattr(rec, flag, False) is False, f"{flag} should be False"

    def test_recommendation_to_dict_no_execution_flags(self):
        ev = PaperclipEntryRecommendationEvidence.from_fixture()
        s = PaperclipEntryRecommendationSettings(enabled=True, mode="RECOMMENDATION_ONLY")
        rec = run_entry_recommendation(ev, settings=s)
        d = rec.to_dict()
        for flag in DANGEROUS_FLAGS:
            assert d[flag] is False, f"{flag} should be False in dict"

    def test_no_quantity_execution_instruction(self):
        ev = PaperclipEntryRecommendationEvidence.from_fixture()
        s = PaperclipEntryRecommendationSettings(enabled=True, mode="RECOMMENDATION_ONLY")
        rec = run_entry_recommendation(ev, settings=s)
        assert rec.paperclip_order_execution_enabled is False
        assert rec.paper_order_execution_enabled is False
        assert rec.live_order_execution_enabled is False
