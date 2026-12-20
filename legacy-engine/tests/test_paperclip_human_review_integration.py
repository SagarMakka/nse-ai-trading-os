import json
from pathlib import Path

from app.paperclip_human_review_gate import (
    PaperclipHumanReviewSettings,
    HumanReviewEvidence,
    HumanReviewDecision,
    HumanReviewMode,
    HumanReviewStatus,
    RecommendedNextStep,
    run_human_review,
    SAFETY_FLAGS,
    CP10_HUMAN_REVIEW_VERSION,
)
from app.paperclip_promotion_dossier import (
    build_promotion_dossier,
    PaperclipPromotionDossier,
)
from app.paperclip_human_review_store import (
    write_human_review_decision,
    write_promotion_dossier,
    write_human_review_evidence,
    read_latest_human_review_decision,
    read_latest_promotion_dossier,
    read_latest_human_review_evidence,
    sanitize_human_review_artifact,
)


class TestFullPipeline:
    def test_full_review_ready_pipeline(self, tmp_path):
        evidence = HumanReviewEvidence.from_fixture()
        settings = PaperclipHumanReviewSettings(enabled=True, mode=HumanReviewMode.REVIEW_ONLY.value)
        decision = run_human_review(evidence, settings=settings)
        dossier = build_promotion_dossier(evidence, decision)

        write_human_review_decision(decision, project_root=tmp_path)
        write_promotion_dossier(dossier, project_root=tmp_path)
        write_human_review_evidence(evidence, project_root=tmp_path)

        read_dec = read_latest_human_review_decision(tmp_path)
        read_dos = read_latest_promotion_dossier(tmp_path)
        read_ev = read_latest_human_review_evidence(tmp_path)

        assert read_dec is not None
        assert read_dos is not None
        assert read_ev is not None
        assert read_dec["status"] == HumanReviewStatus.REVIEW_READY.value
        assert read_dos["runtime_authority_enabled"] is False
        assert read_dec["runtime_authority_enabled"] is False

    def test_full_approved_pipeline(self, tmp_path):
        evidence = HumanReviewEvidence.from_fixture()
        settings = PaperclipHumanReviewSettings(enabled=True, mode=HumanReviewMode.REVIEW_ONLY.value)
        decision = run_human_review(evidence, settings=settings, human_approve=True)
        dossier = build_promotion_dossier(evidence, decision)

        write_human_review_decision(decision, project_root=tmp_path)
        write_promotion_dossier(dossier, project_root=tmp_path)
        write_human_review_evidence(evidence, project_root=tmp_path)

        read_dec = read_latest_human_review_decision(tmp_path)
        assert read_dec["status"] == HumanReviewStatus.HUMAN_REVIEW_APPROVED_FOR_NEXT_CHECKPOINT_ONLY.value
        assert read_dec["approved_for_next_checkpoint_only"] is True
        assert read_dec["runtime_authority_enabled"] is False

    def test_full_rejected_pipeline(self, tmp_path):
        evidence = HumanReviewEvidence.from_fixture()
        settings = PaperclipHumanReviewSettings(enabled=True, mode=HumanReviewMode.REVIEW_ONLY.value)
        decision = run_human_review(evidence, settings=settings, human_reject=True)
        dossier = build_promotion_dossier(evidence, decision)

        write_human_review_decision(decision, project_root=tmp_path)
        write_promotion_dossier(dossier, project_root=tmp_path)

        read_dec = read_latest_human_review_decision(tmp_path)
        assert read_dec["status"] == HumanReviewStatus.HUMAN_REVIEW_REJECTED.value
        assert read_dec["approved_for_next_checkpoint_only"] is False
        assert read_dec["runtime_authority_enabled"] is False

    def test_full_blocked_pipeline(self, tmp_path):
        evidence = HumanReviewEvidence.from_fixture(
            cp9_status="SAFETY_VIOLATION_OBSERVED",
            safety_violations=["cp9_safety_violation_observed"],
        )
        settings = PaperclipHumanReviewSettings(enabled=True, mode=HumanReviewMode.REVIEW_ONLY.value)
        decision = run_human_review(evidence, settings=settings)
        dossier = build_promotion_dossier(evidence, decision)

        write_human_review_decision(decision, project_root=tmp_path)
        write_promotion_dossier(dossier, project_root=tmp_path)

        read_dec = read_latest_human_review_decision(tmp_path)
        assert read_dec["status"] == HumanReviewStatus.BLOCKED_BY_SAFETY.value
        assert read_dec["review_ready"] is False
        assert read_dec["runtime_authority_enabled"] is False

    def test_full_insufficient_evidence_pipeline(self, tmp_path):
        evidence = HumanReviewEvidence.from_fixture(cp8_status="NO_REPORT", cp8_sample_size=0)
        settings = PaperclipHumanReviewSettings(enabled=True, mode=HumanReviewMode.REVIEW_ONLY.value)
        decision = run_human_review(evidence, settings=settings)
        dossier = build_promotion_dossier(evidence, decision)

        write_human_review_decision(decision, project_root=tmp_path)

        read_dec = read_latest_human_review_decision(tmp_path)
        assert read_dec["status"] == HumanReviewStatus.INSUFFICIENT_EVIDENCE.value

    def test_decision_to_dict_contains_all_safety_flags(self):
        evidence = HumanReviewEvidence.from_fixture()
        settings = PaperclipHumanReviewSettings(enabled=True, mode=HumanReviewMode.REVIEW_ONLY.value)
        decision = run_human_review(evidence, settings=settings, human_approve=True)
        dd = decision.to_dict()
        for flag in SAFETY_FLAGS:
            assert dd[flag] is False

    def test_dossier_to_dict_contains_all_safety_flags(self):
        evidence = HumanReviewEvidence.from_fixture()
        settings = PaperclipHumanReviewSettings(enabled=True, mode=HumanReviewMode.REVIEW_ONLY.value)
        decision = run_human_review(evidence, settings=settings)
        dossier = build_promotion_dossier(evidence, decision)
        dd = dossier.to_dict()
        for flag in SAFETY_FLAGS:
            assert dd[flag] is False

    def test_sanitized_artifact_removes_unsafe_flags(self):
        malicious = {
            "runtime_authority_enabled": True,
            "blocking_enabled": True,
            "paperclip_can_execute_orders": True,
            "session_loop_wired": True,
            "name": "test",
        }
        cleaned = sanitize_human_review_artifact(malicious)
        assert cleaned["runtime_authority_enabled"] is False
        assert cleaned["blocking_enabled"] is False
        assert cleaned["paperclip_can_execute_orders"] is False
        assert cleaned["session_loop_wired"] is False
        assert cleaned["name"] == "test"
