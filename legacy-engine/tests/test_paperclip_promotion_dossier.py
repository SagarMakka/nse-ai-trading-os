from app.paperclip_human_review_gate import (
    HumanReviewEvidence,
    HumanReviewDecision,
    HumanReviewStatus,
    RecommendedNextStep,
    run_human_review,
    PaperclipHumanReviewSettings,
    HumanReviewMode,
    SAFETY_FLAGS,
)
from app.paperclip_promotion_dossier import (
    build_promotion_dossier,
    PaperclipPromotionDossier,
    NON_AUTHORITY_STATEMENT,
)


def _make_review_ready():
    evidence = HumanReviewEvidence.from_fixture()
    settings = PaperclipHumanReviewSettings(enabled=True, mode=HumanReviewMode.REVIEW_ONLY.value)
    decision = run_human_review(evidence, settings=settings)
    return evidence, decision


def test_dossier_includes_cp1_cp10_chain_summary():
    evidence, decision = _make_review_ready()
    dossier = build_promotion_dossier(evidence, decision)
    chain = dossier.cp_chain_summary
    for cp in ("cp1", "cp2", "cp3", "cp4", "cp5", "cp6", "cp7", "cp8", "cp9", "cp10"):
        assert cp in chain


def test_dossier_includes_evidence_summary():
    evidence, decision = _make_review_ready()
    dossier = build_promotion_dossier(evidence, decision)
    es = dossier.evidence_summary
    assert "cp8_status" in es
    assert "cp9_status" in es
    assert "cp8_sample_size" in es


def test_dossier_includes_safety_summary():
    evidence, decision = _make_review_ready()
    dossier = build_promotion_dossier(evidence, decision)
    ss = dossier.safety_summary
    assert "safety_violations" in ss
    assert "authority_leaks" in ss
    assert "legacy_41_status" in ss


def test_dossier_includes_blockers_and_warnings():
    evidence, decision = _make_review_ready()
    dossier = build_promotion_dossier(evidence, decision)
    assert hasattr(dossier, "blockers")
    assert hasattr(dossier, "warnings")


def test_dossier_includes_explicit_non_authority_statement():
    evidence, decision = _make_review_ready()
    dossier = build_promotion_dossier(evidence, decision)
    assert NON_AUTHORITY_STATEMENT in dossier.explicit_non_authority_statement
    assert "does not enable runtime authority" in dossier.explicit_non_authority_statement
    assert "does not enable REQUIRED mode" in dossier.explicit_non_authority_statement
    assert "does not enable blocking" in dossier.explicit_non_authority_statement
    assert "does not enable enforcement" in dossier.explicit_non_authority_statement
    assert "does not mutate runtime config" in dossier.explicit_non_authority_statement
    assert "does not permit Paperclip to execute orders, exits, or halts" in dossier.explicit_non_authority_statement


def test_dossier_is_deterministic():
    evidence1, decision1 = _make_review_ready()
    evidence2 = HumanReviewEvidence.from_fixture()
    settings = PaperclipHumanReviewSettings(enabled=True, mode=HumanReviewMode.REVIEW_ONLY.value)
    decision2 = run_human_review(evidence2, settings=settings)
    dossier1 = build_promotion_dossier(evidence1, decision1)
    dossier2 = build_promotion_dossier(evidence2, decision2)
    for key in ("cp8_status", "cp9_status", "cp8_sample_size", "cp9_observation_count",
                "cp8_governance_status", "cp9_governance_status"):
        assert dossier1.evidence_summary[key] == dossier2.evidence_summary[key]
    assert dossier1.safety_summary == dossier2.safety_summary
    assert dossier1.blockers == dossier2.blockers


def test_dossier_serialization_safe():
    evidence, decision = _make_review_ready()
    dossier = build_promotion_dossier(evidence, decision)
    dd = dossier.to_dict()
    assert "version" in dd
    assert "dossier_id" in dd
    assert "explicit_non_authority_statement" in dd
    assert dd["runtime_authority_enabled"] is False
    assert dd["production_required_enabled"] is False
    assert dd["blocking_enabled"] is False
    assert dd["required_mode_enabled"] is False
    assert dd["enforcement_enabled"] is False
    assert dd["automatic_promotion_enabled"] is False
    assert dd["runtime_config_mutated"] is False
    assert dd["session_loop_wired"] is False
    assert dd["paperclip_can_execute_orders"] is False
    assert dd["paperclip_can_execute_exits"] is False
    assert dd["paperclip_can_execute_halts"] is False


def test_dossier_blocked_evidence_has_blockers():
    evidence = HumanReviewEvidence.from_fixture(
        cp8_governance_status="NOT_ELIGIBLE",
        cp8_blockers=["low_confidence"],
        safety_violations=["cp8_not_eligible"],
    )
    settings = PaperclipHumanReviewSettings(enabled=True, mode=HumanReviewMode.REVIEW_ONLY.value)
    decision = run_human_review(evidence, settings=settings)
    dossier = build_promotion_dossier(evidence, decision)
    assert len(dossier.blockers) > 0


def test_dossier_next_checkpoint_guardrails():
    evidence, decision = _make_review_ready()
    dossier = build_promotion_dossier(evidence, decision)
    assert len(dossier.next_checkpoint_guardrails) > 0
    guardrails = dossier.next_checkpoint_guardrails
    assert any("runtime authority" in g for g in guardrails)
    assert any("REQUIRED mode" in g for g in guardrails)


def test_dossier_required_human_review_items_for_approved():
    evidence = HumanReviewEvidence.from_fixture()
    settings = PaperclipHumanReviewSettings(enabled=True, mode=HumanReviewMode.REVIEW_ONLY.value)
    decision = run_human_review(evidence, settings=settings, human_approve=True)
    dossier = build_promotion_dossier(evidence, decision)
    assert len(dossier.required_human_review_items) > 0
    assert any("CP11" in item for item in dossier.required_human_review_items)


def test_dossier_required_human_review_items_for_blocked():
    evidence = HumanReviewEvidence.from_fixture(cp8_governance_status="NOT_ELIGIBLE")
    settings = PaperclipHumanReviewSettings(enabled=True, mode=HumanReviewMode.REVIEW_ONLY.value)
    decision = run_human_review(evidence, settings=settings)
    dossier = build_promotion_dossier(evidence, decision)
    assert any("blockers" in item.lower() or "status" in item.lower() for item in dossier.required_human_review_items)
