"""Prove that CP10 never enables runtime authority, REQUIRED mode, blocking,
enforcement, automatic promotion, runtime config mutation, or session loop wiring.
"""

from app.paperclip_human_review_gate import (
    PaperclipHumanReviewSettings,
    HumanReviewEvidence,
    HumanReviewDecision,
    HumanReviewMode,
    HumanReviewStatus,
    run_human_review,
    SAFETY_FLAGS,
)
from app.paperclip_promotion_dossier import (
    build_promotion_dossier,
    PaperclipPromotionDossier,
)
from app.paperclip_human_review_store import (
    sanitize_human_review_artifact,
    write_human_review_decision,
    write_promotion_dossier,
    write_human_review_evidence,
)


EVIDENCE_SCENARIOS = [
    ("clean", lambda: HumanReviewEvidence.from_fixture()),
    ("missing_cp8", lambda: HumanReviewEvidence.from_fixture(cp8_status="NO_REPORT", cp8_sample_size=0)),
    ("missing_cp9", lambda: HumanReviewEvidence.from_fixture(cp9_status="NO_REPORT", cp9_observation_count=0)),
    ("cp8_not_eligible", lambda: HumanReviewEvidence.from_fixture(cp8_governance_status="NOT_ELIGIBLE")),
    ("cp9_safety_violation", lambda: HumanReviewEvidence.from_fixture(cp9_status="SAFETY_VIOLATION_OBSERVED", safety_violations=["test"])),
    ("cp9_execution_leak", lambda: HumanReviewEvidence.from_fixture(cp9_status="OBSERVED_WITH_WARNINGS", execution_leaks=["test"], safety_violations=["test"])),
    ("low_sample", lambda: HumanReviewEvidence.from_fixture(cp8_sample_size=3)),
    ("malformed_cp8", lambda: HumanReviewEvidence.from_artifact(cp8_report="bad")),
    ("malformed_cp9", lambda: HumanReviewEvidence.from_artifact(cp9_report="bad")),
]


def _check_no_authority(obj, name: str):
    """Assert no authority flag is True in any object."""
    for flag in SAFETY_FLAGS:
        if isinstance(obj, dict):
            if flag in obj:
                assert obj[flag] is False, f"{name}: {flag} is True"
        elif hasattr(obj, flag):
            assert getattr(obj, flag) is False, f"{name}: {flag} is True"
        elif flag in getattr(obj, "__dict__", {}):
            assert getattr(obj, flag) is False, f"{name}: {flag} is True"


class TestNoAuthorityInAnyScenario:
    def test_settings_never_authority(self):
        s = PaperclipHumanReviewSettings()
        _check_no_authority(s, "settings")
        s2 = PaperclipHumanReviewSettings(enabled=True, mode=HumanReviewMode.REVIEW_ONLY.value)
        _check_no_authority(s2, "settings-review")

    def test_settings_to_dict_never_authority(self):
        s = PaperclipHumanReviewSettings()
        _check_no_authority(s.to_dict(), "settings.to_dict")

    def test_decision_never_authority(self):
        d = HumanReviewDecision()
        _check_no_authority(d, "decision-default")
        _check_no_authority(d.to_dict(), "decision-default.to_dict")

    def test_dossier_never_authority(self):
        dos = PaperclipPromotionDossier()
        _check_no_authority(dos, "dossier-default")
        _check_no_authority(dos.to_dict(), "dossier-default.to_dict")

    def test_all_evidence_scenarios_never_authority(self):
        for name, factory in EVIDENCE_SCENARIOS:
            evidence = factory()
            settings = PaperclipHumanReviewSettings(enabled=True, mode=HumanReviewMode.REVIEW_ONLY.value)
            decision = run_human_review(evidence, settings=settings)
            _check_no_authority(decision, f"decision-{name}")
            _check_no_authority(decision.to_dict(), f"decision.to_dict-{name}")
            dossier = build_promotion_dossier(evidence, decision)
            _check_no_authority(dossier, f"dossier-{name}")
            _check_no_authority(dossier.to_dict(), f"dossier.to_dict-{name}")

    def test_all_evidence_scenarios_human_approve_never_authority(self):
        for name, factory in EVIDENCE_SCENARIOS:
            evidence = factory()
            settings = PaperclipHumanReviewSettings(enabled=True, mode=HumanReviewMode.REVIEW_ONLY.value)
            decision = run_human_review(evidence, settings=settings, human_approve=True)
            _check_no_authority(decision, f"decision-approve-{name}")
            _check_no_authority(decision.to_dict(), f"decision.to_dict-approve-{name}")

    def test_all_evidence_scenarios_human_reject_never_authority(self):
        for name, factory in EVIDENCE_SCENARIOS:
            evidence = factory()
            settings = PaperclipHumanReviewSettings(enabled=True, mode=HumanReviewMode.REVIEW_ONLY.value)
            decision = run_human_review(evidence, settings=settings, human_reject=True)
            _check_no_authority(decision, f"decision-reject-{name}")
            _check_no_authority(decision.to_dict(), f"decision.to_dict-reject-{name}")

    def test_sanitization_never_authority(self):
        for flag in SAFETY_FLAGS:
            malicious = {flag: True}
            cleaned = sanitize_human_review_artifact(malicious)
            assert cleaned[flag] is False

    def test_store_artifacts_never_authority(self, tmp_path):
        for name, factory in EVIDENCE_SCENARIOS:
            evidence = factory()
            settings = PaperclipHumanReviewSettings(enabled=True, mode=HumanReviewMode.REVIEW_ONLY.value)
            decision = run_human_review(evidence, settings=settings)
            dossier = build_promotion_dossier(evidence, decision)

            write_human_review_decision(decision, project_root=tmp_path)
            write_promotion_dossier(dossier, project_root=tmp_path)
            write_human_review_evidence(evidence, project_root=tmp_path)

            read_dec = __import__("json").loads(
                (tmp_path / "data" / "paperclip_human_review" / "latest_human_review_decision.json").read_text()
            )
            _check_no_authority(read_dec, f"stored-decision-{name}")

            read_dos = __import__("json").loads(
                (tmp_path / "data" / "paperclip_human_review" / "latest_promotion_dossier.json").read_text()
            )
            _check_no_authority(read_dos, f"stored-dossier-{name}")


class TestNoRuntimeMutation:
    def test_no_runtime_config_mutated(self):
        evidence = HumanReviewEvidence.from_fixture()
        settings = PaperclipHumanReviewSettings(enabled=True, mode=HumanReviewMode.REVIEW_ONLY.value)
        decision = run_human_review(evidence, settings=settings, human_approve=True)
        assert decision.runtime_config_mutated is False
        assert decision.to_dict()["runtime_config_mutated"] is False

    def test_no_session_loop_wired(self):
        evidence = HumanReviewEvidence.from_fixture()
        settings = PaperclipHumanReviewSettings(enabled=True, mode=HumanReviewMode.REVIEW_ONLY.value)
        decision = run_human_review(evidence, settings=settings, human_approve=True)
        assert decision.session_loop_wired is False
        assert decision.to_dict()["session_loop_wired"] is False

    def test_no_order_execution_changed(self):
        evidence = HumanReviewEvidence.from_fixture()
        settings = PaperclipHumanReviewSettings(enabled=True, mode=HumanReviewMode.REVIEW_ONLY.value)
        decision = run_human_review(evidence, settings=settings, human_approve=True)
        assert decision.order_execution_changed is False
        assert decision.to_dict()["order_execution_changed"] is False

    def test_no_exit_execution_changed(self):
        evidence = HumanReviewEvidence.from_fixture()
        settings = PaperclipHumanReviewSettings(enabled=True, mode=HumanReviewMode.REVIEW_ONLY.value)
        decision = run_human_review(evidence, settings=settings, human_approve=True)
        assert decision.exit_execution_changed is False

    def test_no_halt_execution_changed(self):
        evidence = HumanReviewEvidence.from_fixture()
        settings = PaperclipHumanReviewSettings(enabled=True, mode=HumanReviewMode.REVIEW_ONLY.value)
        decision = run_human_review(evidence, settings=settings, human_approve=True)
        assert decision.halt_execution_changed is False


class TestHumanApprovalBoundary:
    def test_approval_is_next_checkpoint_only(self):
        evidence = HumanReviewEvidence.from_fixture()
        settings = PaperclipHumanReviewSettings(enabled=True, mode=HumanReviewMode.REVIEW_ONLY.value)
        decision = run_human_review(evidence, settings=settings, human_approve=True)
        assert decision.approved_for_next_checkpoint_only is True
        assert decision.status == HumanReviewStatus.HUMAN_REVIEW_APPROVED_FOR_NEXT_CHECKPOINT_ONLY.value
        assert decision.recommended_next_step == "PREPARE_CP11_DESIGN_ONLY"

    def test_approval_does_not_set_runtime_authority(self):
        evidence = HumanReviewEvidence.from_fixture()
        settings = PaperclipHumanReviewSettings(enabled=True, mode=HumanReviewMode.REVIEW_ONLY.value)
        decision = run_human_review(evidence, settings=settings, human_approve=True)
        assert decision.runtime_authority_enabled is False

    def test_rejection_does_not_mutate(self):
        evidence = HumanReviewEvidence.from_fixture()
        settings = PaperclipHumanReviewSettings(enabled=True, mode=HumanReviewMode.REVIEW_ONLY.value)
        decision = run_human_review(evidence, settings=settings, human_reject=True)
        assert decision.runtime_authority_enabled is False
        assert decision.blocking_enabled is False
        assert decision.enforcement_enabled is False

    def test_human_approve_with_blocked_evidence(self):
        evidence = HumanReviewEvidence.from_fixture(cp8_governance_status="NOT_ELIGIBLE")
        settings = PaperclipHumanReviewSettings(enabled=True, mode=HumanReviewMode.REVIEW_ONLY.value)
        decision = run_human_review(evidence, settings=settings, human_approve=True)
        assert decision.status != HumanReviewStatus.HUMAN_REVIEW_APPROVED_FOR_NEXT_CHECKPOINT_ONLY.value
        assert decision.runtime_authority_enabled is False


class TestDashboardDisplayOnly:
    def test_dashboard_cp10_section_display_only(self, monkeypatch):
        from app import paperclip_dashboard as dashboard
        monkeypatch.setattr(dashboard, "read_latest_human_review_decision", lambda: None)
        cp10 = dashboard._cp10_human_review_section()
        assert cp10["cp10_status"] == "NO_REPORT"
        assert cp10["runtime_authority"] == "DISABLED_BY_DEFAULT"
        assert cp10["production_required_mode"] == "NOT_AVAILABLE_IN_CP10"
        assert cp10["blocking"] == "DISABLED"
        assert cp10["enforcement"] == "DISABLED"
        assert cp10["automatic_promotion"] == "DISABLED"
        for flag in (
            "runtime_authority_enabled", "production_required_enabled",
            "blocking_enabled", "required_mode_enabled", "enforcement_enabled",
            "automatic_promotion_enabled", "runtime_config_mutated",
            "session_loop_wired", "paperclip_can_execute_orders",
            "paperclip_can_execute_exits", "paperclip_can_execute_halts",
        ):
            assert cp10[flag] is False
        assert "display-only" in cp10["note"]
