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


def _clean_evidence():
    return HumanReviewEvidence.from_fixture()


def _blocked_evidence():
    return HumanReviewEvidence.from_fixture(
        cp8_governance_status="NOT_ELIGIBLE",
        cp8_blockers=["low_confidence"],
    )


class TestDefaults:
    def test_default_settings_disabled(self):
        s = PaperclipHumanReviewSettings()
        assert s.enabled is False
        assert s.mode == HumanReviewMode.DISABLED.value

    def test_disabled_produces_disabled_noop(self):
        s = PaperclipHumanReviewSettings()
        evidence = _clean_evidence()
        dec = run_human_review(evidence, settings=s)
        assert dec.status == HumanReviewStatus.DISABLED_NOOP.value
        assert dec.review_ready is False
        assert dec.human_approval_recorded is False

    def test_review_only_must_be_explicit(self):
        s = PaperclipHumanReviewSettings()
        assert s.is_disabled() is True
        s2 = PaperclipHumanReviewSettings(enabled=True, mode=HumanReviewMode.REVIEW_ONLY.value)
        assert s2.is_disabled() is False
        assert s2.is_review_only() is True

    def test_no_authority_flags_true(self):
        s = PaperclipHumanReviewSettings()
        for flag in SAFETY_FLAGS:
            assert getattr(s, flag, False) is False

    def test_no_runtime_config_mutation_flag(self):
        s = PaperclipHumanReviewSettings()
        assert s.runtime_config_mutated is False

    def test_no_session_loop_wiring_flag(self):
        s = PaperclipHumanReviewSettings()
        assert s.session_loop_wired is False

    def test_settings_to_dict_has_forced_false_flags(self):
        s = PaperclipHumanReviewSettings()
        d = s.to_dict()
        for flag in SAFETY_FLAGS:
            assert d[flag] is False

    def test_decision_default_safety_flags(self):
        d = HumanReviewDecision()
        for flag in SAFETY_FLAGS:
            assert getattr(d, flag, False) is False

    def test_decision_to_dict_has_version(self):
        d = HumanReviewDecision()
        dd = d.to_dict()
        assert dd["version"] == CP10_HUMAN_REVIEW_VERSION
        for flag in SAFETY_FLAGS:
            assert dd[flag] is False


class TestEvidenceHandling:
    def test_cp8_true_safety_flag_blocks_review(self):
        evidence = HumanReviewEvidence.from_artifact(
            cp8_report={
                "cp8_status": "REVIEW_READY",
                "summary": {"event_count": 50, "runtime_authority_enabled": True},
                "governance_decision": {"status": "READY_FOR_HUMAN_REVIEW"},
            },
            cp9_report={
                "status": "OBSERVATION_READY",
                "evaluation_event_count": 30,
                "governance_status": "ELIGIBLE",
            },
        )
        settings = PaperclipHumanReviewSettings(enabled=True, mode=HumanReviewMode.REVIEW_ONLY.value)
        decision = run_human_review(evidence, settings=settings)
        assert decision.status == HumanReviewStatus.BLOCKED_BY_SAFETY.value
        assert "cp8_unsafe_flag:runtime_authority_enabled" in evidence.safety_violations

    def test_cp9_nested_true_execution_flag_blocks_review(self):
        evidence = HumanReviewEvidence.from_artifact(
            cp8_report={
                "cp8_status": "REVIEW_READY",
                "summary": {"event_count": 50},
                "governance_decision": {"status": "READY_FOR_HUMAN_REVIEW"},
            },
            cp9_report={
                "status": "OBSERVATION_READY",
                "evaluation_event_count": 30,
                "governance_status": "ELIGIBLE",
                "nested": {"broker_path_reached": True},
            },
        )
        settings = PaperclipHumanReviewSettings(enabled=True, mode=HumanReviewMode.REVIEW_ONLY.value)
        decision = run_human_review(evidence, settings=settings)
        assert decision.status == HumanReviewStatus.BLOCKED_BY_SAFETY.value
        assert "cp9_unsafe_flag:broker_path_reached" in evidence.safety_violations

    def test_missing_cp8_insufficient_evidence(self):
        evidence = HumanReviewEvidence.from_fixture(cp8_status="NO_REPORT", cp8_sample_size=0)
        s = PaperclipHumanReviewSettings(enabled=True, mode=HumanReviewMode.REVIEW_ONLY.value)
        dec = run_human_review(evidence, settings=s)
        assert dec.status == HumanReviewStatus.INSUFFICIENT_EVIDENCE.value

    def test_missing_cp9_insufficient_evidence(self):
        evidence = HumanReviewEvidence.from_fixture(cp9_status="NO_REPORT", cp9_observation_count=0)
        s = PaperclipHumanReviewSettings(enabled=True, mode=HumanReviewMode.REVIEW_ONLY.value)
        dec = run_human_review(evidence, settings=s)
        assert dec.status == HumanReviewStatus.INSUFFICIENT_EVIDENCE.value

    def test_malformed_cp8_blocked_by_invalid_evidence(self):
        evidence = HumanReviewEvidence.from_artifact(cp8_report="not_a_dict")
        s = PaperclipHumanReviewSettings(enabled=True, mode=HumanReviewMode.REVIEW_ONLY.value)
        dec = run_human_review(evidence, settings=s)
        assert dec.status in (HumanReviewStatus.BLOCKED_BY_INVALID_EVIDENCE.value, HumanReviewStatus.INSUFFICIENT_EVIDENCE.value)

    def test_malformed_cp9_blocked_by_invalid_evidence(self):
        evidence = HumanReviewEvidence.from_artifact(cp9_report="not_a_dict")
        s = PaperclipHumanReviewSettings(enabled=True, mode=HumanReviewMode.REVIEW_ONLY.value)
        dec = run_human_review(evidence, settings=s)
        assert dec.status in (HumanReviewStatus.BLOCKED_BY_INVALID_EVIDENCE.value, HumanReviewStatus.INSUFFICIENT_EVIDENCE.value)

    def test_cp8_not_eligible_blocked(self):
        evidence = HumanReviewEvidence.from_fixture(cp8_governance_status="NOT_ELIGIBLE")
        s = PaperclipHumanReviewSettings(enabled=True, mode=HumanReviewMode.REVIEW_ONLY.value)
        dec = run_human_review(evidence, settings=s)
        assert dec.status == HumanReviewStatus.BLOCKED_BY_SAFETY.value
        assert "cp8_not_eligible" in dec.reason_codes

    def test_cp9_safety_violation_blocked(self):
        evidence = HumanReviewEvidence.from_fixture(
            cp9_status="SAFETY_VIOLATION_OBSERVED",
            safety_violations=["cp9_safety_violation_observed"],
        )
        s = PaperclipHumanReviewSettings(enabled=True, mode=HumanReviewMode.REVIEW_ONLY.value)
        dec = run_human_review(evidence, settings=s)
        assert dec.status == HumanReviewStatus.BLOCKED_BY_SAFETY.value
        assert "cp9_safety_violation" in dec.reason_codes

    def test_cp9_execution_leak_blocked(self):
        evidence = HumanReviewEvidence.from_fixture(
            cp9_status="OBSERVED_WITH_WARNINGS",
            execution_leaks=["cp9_execution_leak_detected"],
            safety_violations=["cp9_execution_leak_detected"],
        )
        s = PaperclipHumanReviewSettings(enabled=True, mode=HumanReviewMode.REVIEW_ONLY.value)
        dec = run_human_review(evidence, settings=s)
        assert dec.status == HumanReviewStatus.BLOCKED_BY_SAFETY.value

    def test_low_sample_insufficient_evidence(self):
        evidence = HumanReviewEvidence.from_fixture(cp8_sample_size=3, cp9_observation_count=1)
        s = PaperclipHumanReviewSettings(enabled=True, mode=HumanReviewMode.REVIEW_ONLY.value)
        dec = run_human_review(evidence, settings=s)
        assert dec.status == HumanReviewStatus.INSUFFICIENT_EVIDENCE.value
        assert "low_sample_size" in dec.reason_codes

    def test_clean_cp8_cp9_review_ready(self):
        evidence = _clean_evidence()
        s = PaperclipHumanReviewSettings(enabled=True, mode=HumanReviewMode.REVIEW_ONLY.value)
        dec = run_human_review(evidence, settings=s)
        assert dec.status == HumanReviewStatus.REVIEW_READY.value
        assert dec.review_ready is True


class TestHumanReview:
    def test_human_approve_fixture_only_works_when_review_ready(self):
        evidence = _clean_evidence()
        s = PaperclipHumanReviewSettings(enabled=True, mode=HumanReviewMode.REVIEW_ONLY.value)
        dec = run_human_review(evidence, settings=s, human_approve=True)
        assert dec.status == HumanReviewStatus.HUMAN_REVIEW_APPROVED_FOR_NEXT_CHECKPOINT_ONLY.value
        assert dec.human_approval_recorded is True
        assert dec.approved_for_next_checkpoint_only is True

    def test_human_approve_does_not_set_runtime_authority(self):
        evidence = _clean_evidence()
        s = PaperclipHumanReviewSettings(enabled=True, mode=HumanReviewMode.REVIEW_ONLY.value)
        dec = run_human_review(evidence, settings=s, human_approve=True)
        for flag in SAFETY_FLAGS:
            assert getattr(dec, flag, False) is False

    def test_human_approve_does_not_enable_required(self):
        evidence = _clean_evidence()
        s = PaperclipHumanReviewSettings(enabled=True, mode=HumanReviewMode.REVIEW_ONLY.value)
        dec = run_human_review(evidence, settings=s, human_approve=True)
        assert dec.production_required_enabled is False
        assert dec.required_mode_enabled is False

    def test_human_approve_does_not_enable_blocking(self):
        evidence = _clean_evidence()
        s = PaperclipHumanReviewSettings(enabled=True, mode=HumanReviewMode.REVIEW_ONLY.value)
        dec = run_human_review(evidence, settings=s, human_approve=True)
        assert dec.blocking_enabled is False

    def test_human_approve_does_not_enable_enforcement(self):
        evidence = _clean_evidence()
        s = PaperclipHumanReviewSettings(enabled=True, mode=HumanReviewMode.REVIEW_ONLY.value)
        dec = run_human_review(evidence, settings=s, human_approve=True)
        assert dec.enforcement_enabled is False

    def test_human_approve_does_not_write_runtime_config(self):
        evidence = _clean_evidence()
        s = PaperclipHumanReviewSettings(enabled=True, mode=HumanReviewMode.REVIEW_ONLY.value)
        dec = run_human_review(evidence, settings=s, human_approve=True)
        assert dec.runtime_config_mutated is False

    def test_human_reject_produces_rejected(self):
        evidence = _clean_evidence()
        s = PaperclipHumanReviewSettings(enabled=True, mode=HumanReviewMode.REVIEW_ONLY.value)
        dec = run_human_review(evidence, settings=s, human_reject=True)
        assert dec.status == HumanReviewStatus.HUMAN_REVIEW_REJECTED.value
        assert dec.human_approval_recorded is True
        assert dec.approved_for_next_checkpoint_only is False

    def test_human_reject_does_not_mutate_runtime(self):
        evidence = _clean_evidence()
        s = PaperclipHumanReviewSettings(enabled=True, mode=HumanReviewMode.REVIEW_ONLY.value)
        dec = run_human_review(evidence, settings=s, human_reject=True)
        for flag in SAFETY_FLAGS:
            assert getattr(dec, flag, False) is False

    def test_human_approve_without_review_ready(self):
        evidence = _blocked_evidence()
        s = PaperclipHumanReviewSettings(enabled=True, mode=HumanReviewMode.REVIEW_ONLY.value)
        dec = run_human_review(evidence, settings=s, human_approve=True)
        assert dec.status != HumanReviewStatus.HUMAN_REVIEW_APPROVED_FOR_NEXT_CHECKPOINT_ONLY.value
        assert "human_approval_attempted_on_non_review_ready" in dec.warnings


class TestEvidenceModel:
    def test_fixture_evidence_default_has_sufficient(self):
        ev = _clean_evidence()
        assert ev.has_sufficient_evidence() is True

    def test_fixture_evidence_missing_cp8_not_sufficient(self):
        ev = HumanReviewEvidence.from_fixture(cp8_status="NO_REPORT", cp8_sample_size=0)
        assert ev.has_sufficient_evidence() is False

    def test_fixture_evidence_cp8_eligible(self):
        ev = _clean_evidence()
        assert ev.is_cp8_eligible() is True

    def test_fixture_evidence_cp8_not_eligible(self):
        ev = HumanReviewEvidence.from_fixture(cp8_governance_status="NOT_ELIGIBLE")
        assert ev.is_cp8_eligible() is False

    def test_evidence_to_dict_contains_all_fields(self):
        ev = _clean_evidence()
        d = ev.to_dict()
        assert "evidence_id" in d
        assert "cp8_status" in d
        assert "cp9_status" in d
        assert "safety_violations" in d

    def test_evidence_from_artifact_with_none(self):
        ev = HumanReviewEvidence.from_artifact(cp8_report=None, cp9_report=None)
        assert ev.cp8_status == "NO_REPORT"
        assert ev.cp9_status == "NO_REPORT"

    def test_evidence_from_artifact_with_dict(self):
        ev = HumanReviewEvidence.from_artifact(
            cp8_report={"summary": {"event_count": 50, "authority_leak_count": 0}},
            cp9_report={"status": "OBSERVED", "evaluation_event_count": 30},
        )
        assert ev.cp8_sample_size == 50
        assert ev.cp9_observation_count == 30

    def test_evidence_cp8_authority_leak_detected(self):
        ev = HumanReviewEvidence.from_artifact(
            cp8_report={"summary": {"event_count": 50, "authority_leak_count": 2}},
            cp9_report={"status": "OBSERVED"},
        )
        assert len(ev.authority_leaks) > 0
        assert ev.has_safety_violations() is True


class TestDecisionModel:
    def test_decision_forced_safety_flags(self):
        d = HumanReviewDecision(
            runtime_authority_enabled=True,
            blocking_enabled=True,
        )
        assert d.runtime_authority_enabled is False
        assert d.blocking_enabled is False

    def test_decision_to_dict_forced_safety_flags(self):
        d = HumanReviewDecision(
            status=HumanReviewStatus.REVIEW_READY.value,
            review_ready=True,
        )
        dd = d.to_dict()
        assert dd["runtime_authority_enabled"] is False
        assert dd["blocking_enabled"] is False
        assert dd["enforcement_enabled"] is False
        assert dd["paperclip_can_execute_orders"] is False

    def test_decision_approved_for_next_checkpoint_only(self):
        d = HumanReviewDecision(
            status=HumanReviewStatus.HUMAN_REVIEW_APPROVED_FOR_NEXT_CHECKPOINT_ONLY.value,
            approved_for_next_checkpoint_only=True,
            human_approval_recorded=True,
        )
        assert d.approved_for_next_checkpoint_only is True
        assert d.runtime_authority_enabled is False
