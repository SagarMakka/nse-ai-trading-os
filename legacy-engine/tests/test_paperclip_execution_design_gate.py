from app.paperclip_execution_design_gate import (
    PaperclipExecutionDesignSettings,
    PaperclipExecutionDesignEvidence,
    PaperclipExecutionDesignDecision,
    ExecutionDesignMode,
    ExecutionDesignStatus,
    DesignNextStep,
    run_execution_design,
    SAFETY_FLAGS,
    CP11_EXECUTION_DESIGN_VERSION,
)


def _clean_evidence():
    return PaperclipExecutionDesignEvidence.from_fixture()


def _blocked_evidence():
    return PaperclipExecutionDesignEvidence.from_fixture(
        cp10_status="HUMAN_REVIEW_APPROVED_FOR_NEXT_CHECKPOINT_ONLY",
        safety_violations=["simulated_block_violation"],
    )


class TestDefaults:
    def test_default_settings_disabled(self):
        s = PaperclipExecutionDesignSettings()
        assert s.enabled is False
        assert s.mode == ExecutionDesignMode.DISABLED.value

    def test_disabled_produces_disabled_noop(self):
        s = PaperclipExecutionDesignSettings()
        evidence = _clean_evidence()
        dec = run_execution_design(evidence, settings=s)
        assert dec.status == ExecutionDesignStatus.DISABLED_NOOP.value
        assert dec.design_ready is False
        assert dec.human_approval_recorded is False

    def test_design_only_must_be_explicit(self):
        s = PaperclipExecutionDesignSettings()
        assert s.is_disabled() is True
        s2 = PaperclipExecutionDesignSettings(enabled=True, mode=ExecutionDesignMode.DESIGN_ONLY.value)
        assert s2.is_disabled() is False
        assert s2.is_design_only() is True

    def test_no_authority_flags_true(self):
        s = PaperclipExecutionDesignSettings()
        for flag in SAFETY_FLAGS:
            assert getattr(s, flag, False) is False

    def test_no_runtime_config_mutation_flag(self):
        s = PaperclipExecutionDesignSettings()
        assert s.runtime_config_mutated is False

    def test_no_session_loop_wiring_flag(self):
        s = PaperclipExecutionDesignSettings()
        assert s.session_loop_wired is False

    def test_settings_to_dict_has_forced_false_flags(self):
        s = PaperclipExecutionDesignSettings()
        d = s.to_dict()
        for flag in SAFETY_FLAGS:
            assert d[flag] is False

    def test_decision_default_safety_flags(self):
        d = PaperclipExecutionDesignDecision()
        for flag in SAFETY_FLAGS:
            assert getattr(d, flag, False) is False

    def test_decision_to_dict_has_version(self):
        d = PaperclipExecutionDesignDecision()
        dd = d.to_dict()
        assert dd["version"] == CP11_EXECUTION_DESIGN_VERSION
        for flag in SAFETY_FLAGS:
            assert dd[flag] is False


class TestEvidenceHandling:
    def test_missing_cp10_decision_insufficient_preconditions(self):
        evidence = PaperclipExecutionDesignEvidence.from_fixture(cp10_status="NO_REPORT")
        s = PaperclipExecutionDesignSettings(enabled=True, mode=ExecutionDesignMode.DESIGN_ONLY.value)
        dec = run_execution_design(evidence, settings=s)
        assert dec.status == ExecutionDesignStatus.INSUFFICIENT_PRECONDITIONS.value

    def test_missing_cp10_dossier_insufficient_preconditions(self):
        evidence = PaperclipExecutionDesignEvidence.from_artifact(
            cp10_decision={"status": "HUMAN_REVIEW_APPROVED_FOR_NEXT_CHECKPOINT_ONLY", "approved_for_next_checkpoint_only": True},
            cp10_dossier=None,
        )
        s = PaperclipExecutionDesignSettings(enabled=True, mode=ExecutionDesignMode.DESIGN_ONLY.value)
        dec = run_execution_design(evidence, settings=s)
        assert dec.status == ExecutionDesignStatus.INSUFFICIENT_PRECONDITIONS.value
        assert "cp10_dossier" in evidence.missing_required_evidence

    def test_cp10_not_ready_insufficient_preconditions(self):
        evidence = PaperclipExecutionDesignEvidence.from_fixture(cp10_status="HUMAN_REVIEW_REJECTED")
        s = PaperclipExecutionDesignSettings(enabled=True, mode=ExecutionDesignMode.DESIGN_ONLY.value)
        dec = run_execution_design(evidence, settings=s)
        assert dec.status == ExecutionDesignStatus.INSUFFICIENT_PRECONDITIONS.value
        assert "cp10_not_ready" in dec.reason_codes

    def test_cp10_safety_blocked(self):
        evidence = PaperclipExecutionDesignEvidence.from_fixture(
            cp10_status="HUMAN_REVIEW_APPROVED_FOR_NEXT_CHECKPOINT_ONLY",
            safety_violations=["cp10_safety_violation"],
        )
        s = PaperclipExecutionDesignSettings(enabled=True, mode=ExecutionDesignMode.DESIGN_ONLY.value)
        dec = run_execution_design(evidence, settings=s)
        assert dec.status == ExecutionDesignStatus.BLOCKED_BY_SAFETY.value

    def test_cp10_blocked_status_without_duplicate_violation_stays_blocked(self):
        evidence = PaperclipExecutionDesignEvidence.from_fixture(
            cp10_status="BLOCKED_BY_SAFETY",
            cp10_approved_next=False,
        )
        settings = PaperclipExecutionDesignSettings(enabled=True, mode=ExecutionDesignMode.DESIGN_ONLY.value)
        decision = run_execution_design(evidence, settings=settings)
        assert decision.status == ExecutionDesignStatus.BLOCKED_BY_SAFETY.value

    def test_cp10_review_ready_without_approval_is_not_design_ready(self):
        evidence = PaperclipExecutionDesignEvidence.from_fixture(
            cp10_status="REVIEW_READY",
            cp10_approved_next=False,
        )
        settings = PaperclipExecutionDesignSettings(enabled=True, mode=ExecutionDesignMode.DESIGN_ONLY.value)
        decision = run_execution_design(evidence, settings=settings)
        assert decision.status == ExecutionDesignStatus.INSUFFICIENT_PRECONDITIONS.value
        assert decision.design_ready is False

    def test_unsafe_flags_detected(self):
        evidence = PaperclipExecutionDesignEvidence.from_fixture(
            cp10_status="HUMAN_REVIEW_APPROVED_FOR_NEXT_CHECKPOINT_ONLY",
            unsafe_flags=["cp10_unsafe_flag:runtime_authority_enabled"],
        )
        s = PaperclipExecutionDesignSettings(enabled=True, mode=ExecutionDesignMode.DESIGN_ONLY.value)
        dec = run_execution_design(evidence, settings=s)
        assert dec.status == ExecutionDesignStatus.BLOCKED_BY_SAFETY.value

    def test_authority_leak_blocked(self):
        evidence = PaperclipExecutionDesignEvidence.from_fixture(
            cp10_status="HUMAN_REVIEW_APPROVED_FOR_NEXT_CHECKPOINT_ONLY",
            authority_leaks=["dossier_runtime_authority_enabled"],
            safety_violations=["dossier_runtime_authority_leak"],
        )
        s = PaperclipExecutionDesignSettings(enabled=True, mode=ExecutionDesignMode.DESIGN_ONLY.value)
        dec = run_execution_design(evidence, settings=s)
        assert dec.status == ExecutionDesignStatus.BLOCKED_BY_SAFETY.value

    def test_runtime_config_mutation_flag_blocked(self):
        evidence = PaperclipExecutionDesignEvidence.from_artifact(
            cp10_decision={
                "status": "HUMAN_REVIEW_APPROVED_FOR_NEXT_CHECKPOINT_ONLY",
                "approved_for_next_checkpoint_only": True,
                "runtime_config_mutated": True,
            },
            cp10_dossier={},
        )
        s = PaperclipExecutionDesignSettings(enabled=True, mode=ExecutionDesignMode.DESIGN_ONLY.value)
        dec = run_execution_design(evidence, settings=s)
        assert dec.status == ExecutionDesignStatus.BLOCKED_BY_SAFETY.value

    def test_session_wiring_flag_blocked(self):
        evidence = PaperclipExecutionDesignEvidence.from_artifact(
            cp10_decision={
                "status": "HUMAN_REVIEW_APPROVED_FOR_NEXT_CHECKPOINT_ONLY",
                "approved_for_next_checkpoint_only": True,
                "session_loop_wired": True,
            },
            cp10_dossier={},
        )
        s = PaperclipExecutionDesignSettings(enabled=True, mode=ExecutionDesignMode.DESIGN_ONLY.value)
        dec = run_execution_design(evidence, settings=s)
        assert dec.status == ExecutionDesignStatus.BLOCKED_BY_SAFETY.value

    def test_clean_cp10_approval_design_ready(self):
        evidence = _clean_evidence()
        s = PaperclipExecutionDesignSettings(enabled=True, mode=ExecutionDesignMode.DESIGN_ONLY.value)
        dec = run_execution_design(evidence, settings=s)
        assert dec.status == ExecutionDesignStatus.DESIGN_READY_FOR_HUMAN_REVIEW.value
        assert dec.design_ready is True

    def test_from_artifact_none_decision(self):
        evidence = PaperclipExecutionDesignEvidence.from_artifact(
            cp10_decision=None, cp10_dossier=None,
        )
        s = PaperclipExecutionDesignSettings(enabled=True, mode=ExecutionDesignMode.DESIGN_ONLY.value)
        dec = run_execution_design(evidence, settings=s)
        assert dec.status == ExecutionDesignStatus.INSUFFICIENT_PRECONDITIONS.value

    def test_from_artifact_malformed_decision_safe(self):
        evidence = PaperclipExecutionDesignEvidence.from_artifact(cp10_decision="not_a_dict")
        s = PaperclipExecutionDesignSettings(enabled=True, mode=ExecutionDesignMode.DESIGN_ONLY.value)
        dec = run_execution_design(evidence, settings=s)
        assert dec.status in (
            ExecutionDesignStatus.INSUFFICIENT_PRECONDITIONS.value,
            ExecutionDesignStatus.BLOCKED_BY_INVALID_EVIDENCE.value,
        )
        assert "cp10_decision_malformed" in evidence.missing_required_evidence


class TestHumanApproval:
    def test_human_approve_only_works_when_design_ready(self):
        evidence = _clean_evidence()
        s = PaperclipExecutionDesignSettings(enabled=True, mode=ExecutionDesignMode.DESIGN_ONLY.value)
        dec = run_execution_design(evidence, settings=s, human_approve=True)
        assert dec.status == ExecutionDesignStatus.HUMAN_APPROVED_FOR_CP12_DESIGN_ONLY.value
        assert dec.human_approval_recorded is True
        assert dec.approved_for_cp12_design_only is True

    def test_human_approve_does_not_set_runtime_authority(self):
        evidence = _clean_evidence()
        s = PaperclipExecutionDesignSettings(enabled=True, mode=ExecutionDesignMode.DESIGN_ONLY.value)
        dec = run_execution_design(evidence, settings=s, human_approve=True)
        for flag in SAFETY_FLAGS:
            assert getattr(dec, flag, False) is False

    def test_human_approve_does_not_enable_paper_execution(self):
        evidence = _clean_evidence()
        s = PaperclipExecutionDesignSettings(enabled=True, mode=ExecutionDesignMode.DESIGN_ONLY.value)
        dec = run_execution_design(evidence, settings=s, human_approve=True)
        assert dec.paperclip_paper_execution_enabled is False
        assert dec.production_required_enabled is False

    def test_human_approve_does_not_write_runtime_config(self):
        evidence = _clean_evidence()
        s = PaperclipExecutionDesignSettings(enabled=True, mode=ExecutionDesignMode.DESIGN_ONLY.value)
        dec = run_execution_design(evidence, settings=s, human_approve=True)
        assert dec.runtime_config_mutated is False

    def test_human_reject_produces_rejected(self):
        evidence = _clean_evidence()
        s = PaperclipExecutionDesignSettings(enabled=True, mode=ExecutionDesignMode.DESIGN_ONLY.value)
        dec = run_execution_design(evidence, settings=s, human_reject=True)
        assert dec.status == ExecutionDesignStatus.HUMAN_REJECTED.value
        assert dec.human_approval_recorded is True
        assert dec.approved_for_cp12_design_only is False

    def test_human_reject_does_not_mutate_runtime(self):
        evidence = _clean_evidence()
        s = PaperclipExecutionDesignSettings(enabled=True, mode=ExecutionDesignMode.DESIGN_ONLY.value)
        dec = run_execution_design(evidence, settings=s, human_reject=True)
        for flag in SAFETY_FLAGS:
            assert getattr(dec, flag, False) is False

    def test_human_approve_without_design_ready(self):
        evidence = _blocked_evidence()
        s = PaperclipExecutionDesignSettings(enabled=True, mode=ExecutionDesignMode.DESIGN_ONLY.value)
        dec = run_execution_design(evidence, settings=s, human_approve=True)
        assert dec.status != ExecutionDesignStatus.HUMAN_APPROVED_FOR_CP12_DESIGN_ONLY.value
        assert "human_approval_attempted_on_non_design_ready" in dec.warnings


class TestEvidenceModel:
    def test_fixture_evidence_default_has_sufficient(self):
        ev = _clean_evidence()
        assert ev.has_sufficient_preconditions() is True

    def test_fixture_evidence_missing_cp10_not_sufficient(self):
        ev = PaperclipExecutionDesignEvidence.from_fixture(cp10_status="NO_REPORT")
        assert ev.has_sufficient_preconditions() is False

    def test_fixture_evidence_cp10_ready(self):
        ev = _clean_evidence()
        assert ev.is_cp10_ready() is True

    def test_fixture_evidence_cp10_not_ready(self):
        ev = PaperclipExecutionDesignEvidence.from_fixture(cp10_status="HUMAN_REVIEW_REJECTED")
        assert ev.is_cp10_ready() is False

    def test_evidence_to_dict_contains_all_fields(self):
        ev = _clean_evidence()
        d = ev.to_dict()
        assert "evidence_id" in d
        assert "cp10_status" in d
        assert "safety_violations" in d
        assert "missing_required_evidence" in d

    def test_evidence_from_artifact_with_none(self):
        ev = PaperclipExecutionDesignEvidence.from_artifact(cp10_decision=None, cp10_dossier=None)
        assert ev.cp10_status == "NO_REPORT"
        assert "cp10_decision" in ev.missing_required_evidence
        assert "cp10_dossier" in ev.missing_required_evidence

    def test_evidence_from_artifact_with_dict(self):
        ev = PaperclipExecutionDesignEvidence.from_artifact(
            cp10_decision={
                "status": "HUMAN_REVIEW_APPROVED_FOR_NEXT_CHECKPOINT_ONLY",
                "approved_for_next_checkpoint_only": True,
            },
            cp10_dossier={"safety_summary": {}},
        )
        assert ev.cp10_status == "HUMAN_REVIEW_APPROVED_FOR_NEXT_CHECKPOINT_ONLY"
        assert ev.cp10_approved_next is True

    def test_evidence_cp10_authority_leak_detected(self):
        ev = PaperclipExecutionDesignEvidence.from_artifact(
            cp10_decision={
                "status": "HUMAN_REVIEW_APPROVED_FOR_NEXT_CHECKPOINT_ONLY",
                "approved_for_next_checkpoint_only": True,
            },
            cp10_dossier={
                "decision": {"runtime_authority_enabled": True},
            },
        )
        assert len(ev.authority_leaks) > 0
        assert ev.has_safety_violations() is True

    def test_evidence_dossier_root_dangerous_flag_detected(self):
        ev = PaperclipExecutionDesignEvidence.from_artifact(
            cp10_decision={
                "status": "HUMAN_REVIEW_APPROVED_FOR_NEXT_CHECKPOINT_ONLY",
                "approved_for_next_checkpoint_only": True,
            },
            cp10_dossier={"live_trading_enabled": True},
        )
        assert "dossier_unsafe_flag:live_trading_enabled" in ev.unsafe_flags
        assert ev.has_safety_violations() is True


class TestDecisionModel:
    def test_decision_forced_safety_flags(self):
        d = PaperclipExecutionDesignDecision(
            runtime_authority_enabled=True,
            blocking_enabled=True,
        )
        assert d.runtime_authority_enabled is False
        assert d.blocking_enabled is False

    def test_decision_to_dict_forced_safety_flags(self):
        d = PaperclipExecutionDesignDecision(
            status=ExecutionDesignStatus.DESIGN_READY_FOR_HUMAN_REVIEW.value,
            design_ready=True,
        )
        dd = d.to_dict()
        assert dd["runtime_authority_enabled"] is False
        assert dd["blocking_enabled"] is False
        assert dd["paperclip_paper_execution_enabled"] is False
        assert dd["paperclip_can_execute_orders"] is False

    def test_decision_approved_for_cp12_design_only(self):
        d = PaperclipExecutionDesignDecision(
            status=ExecutionDesignStatus.HUMAN_APPROVED_FOR_CP12_DESIGN_ONLY.value,
            approved_for_cp12_design_only=True,
            human_approval_recorded=True,
        )
        assert d.approved_for_cp12_design_only is True
        assert d.runtime_authority_enabled is False


class TestSafetyFlags:
    def test_includes_agent_bridge_modified(self):
        assert "agent_bridge_modified" in SAFETY_FLAGS

    def test_includes_broker_path_modified(self):
        assert "broker_path_modified" in SAFETY_FLAGS

    def test_includes_live_trading_enabled(self):
        assert "live_trading_enabled" in SAFETY_FLAGS
