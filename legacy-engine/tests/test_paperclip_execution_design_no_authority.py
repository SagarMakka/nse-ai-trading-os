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
from app.paperclip_execution_authority_contract import (
    build_authority_contract,
    NON_AUTHORITY_STATEMENT,
)
from app.paperclip_execution_safety_contract import (
    build_safety_contract,
)
from app.paperclip_execution_design_store import (
    sanitize_execution_design_artifact,
    write_execution_design_decision,
    write_execution_authority_contract,
    write_execution_safety_contract,
    write_execution_design_evidence,
)


EVIDENCE_SCENARIOS = [
    ("clean", lambda: PaperclipExecutionDesignEvidence.from_fixture()),
    ("missing_cp10_decision", lambda: PaperclipExecutionDesignEvidence.from_fixture(cp10_status="NO_REPORT")),
    ("missing_cp10_dossier", lambda: PaperclipExecutionDesignEvidence.from_fixture(cp10_status="NO_REPORT")),
    ("cp10_not_ready", lambda: PaperclipExecutionDesignEvidence.from_fixture(cp10_status="INSUFFICIENT_EVIDENCE", cp10_approved_next=False)),
    ("cp10_safety_blocked", lambda: PaperclipExecutionDesignEvidence.from_fixture(cp10_status="BLOCKED_BY_SAFETY", cp10_approved_next=False, safety_violations=["cp10_blocked"])),
    ("authority_leak", lambda: PaperclipExecutionDesignEvidence.from_fixture(
        cp10_status="HUMAN_REVIEW_APPROVED_FOR_NEXT_CHECKPOINT_ONLY", cp10_approved_next=True,
        authority_leaks=["test"], safety_violations=["test"])),
    ("runtime_config_mutation", lambda: PaperclipExecutionDesignEvidence.from_fixture(
        cp10_status="HUMAN_REVIEW_APPROVED_FOR_NEXT_CHECKPOINT_ONLY", cp10_approved_next=True,
        unsafe_flags=["runtime_config_mutated"], safety_violations=["runtime_config_mutated"])),
    ("session_wiring", lambda: PaperclipExecutionDesignEvidence.from_fixture(
        cp10_status="HUMAN_REVIEW_APPROVED_FOR_NEXT_CHECKPOINT_ONLY", cp10_approved_next=True,
        unsafe_flags=["session_loop_wired"], safety_violations=["session_loop_wired"])),
]


def _check_no_authority(obj, name: str):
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
        s = PaperclipExecutionDesignSettings()
        _check_no_authority(s, "settings")
        s2 = PaperclipExecutionDesignSettings(enabled=True, mode=ExecutionDesignMode.DESIGN_ONLY.value)
        _check_no_authority(s2, "settings-design")

    def test_settings_to_dict_never_authority(self):
        s = PaperclipExecutionDesignSettings()
        _check_no_authority(s.to_dict(), "settings.to_dict")

    def test_decision_never_authority(self):
        d = PaperclipExecutionDesignDecision()
        _check_no_authority(d, "decision-default")
        _check_no_authority(d.to_dict(), "decision-default.to_dict")

    def test_all_evidence_scenarios_never_authority(self):
        for name, factory in EVIDENCE_SCENARIOS:
            evidence = factory()
            settings = PaperclipExecutionDesignSettings(enabled=True, mode=ExecutionDesignMode.DESIGN_ONLY.value)
            decision = run_execution_design(evidence, settings=settings)
            _check_no_authority(decision, f"decision-{name}")
            _check_no_authority(decision.to_dict(), f"decision.to_dict-{name}")

    def test_all_evidence_scenarios_human_approve_never_authority(self):
        for name, factory in EVIDENCE_SCENARIOS:
            evidence = factory()
            settings = PaperclipExecutionDesignSettings(enabled=True, mode=ExecutionDesignMode.DESIGN_ONLY.value)
            decision = run_execution_design(evidence, settings=settings, human_approve=True)
            _check_no_authority(decision, f"decision-approve-{name}")
            _check_no_authority(decision.to_dict(), f"decision.to_dict-approve-{name}")

    def test_all_evidence_scenarios_human_reject_never_authority(self):
        for name, factory in EVIDENCE_SCENARIOS:
            evidence = factory()
            settings = PaperclipExecutionDesignSettings(enabled=True, mode=ExecutionDesignMode.DESIGN_ONLY.value)
            decision = run_execution_design(evidence, settings=settings, human_reject=True)
            _check_no_authority(decision, f"decision-reject-{name}")
            _check_no_authority(decision.to_dict(), f"decision.to_dict-reject-{name}")

    def test_sanitization_never_authority(self):
        for flag in SAFETY_FLAGS:
            malicious = {flag: True}
            cleaned = sanitize_execution_design_artifact(malicious)
            assert cleaned[flag] is False

    def test_store_artifacts_never_authority(self, tmp_path):
        for name, factory in EVIDENCE_SCENARIOS:
            evidence = factory()
            settings = PaperclipExecutionDesignSettings(enabled=True, mode=ExecutionDesignMode.DESIGN_ONLY.value)
            decision = run_execution_design(evidence, settings=settings)
            authority_contract = build_authority_contract()
            safety_contract = build_safety_contract()

            write_execution_design_decision(decision, project_root=tmp_path)
            write_execution_authority_contract(authority_contract, project_root=tmp_path)
            write_execution_safety_contract(safety_contract, project_root=tmp_path)
            write_execution_design_evidence(evidence, project_root=tmp_path)

            read_dec = __import__("json").loads(
                (tmp_path / "data" / "paperclip_execution_design" / "latest_execution_design_decision.json").read_text()
            )
            _check_no_authority(read_dec, f"stored-decision-{name}")

            read_con = __import__("json").loads(
                (tmp_path / "data" / "paperclip_execution_design" / "latest_execution_authority_contract.json").read_text()
            )
            _check_no_authority(read_con, f"stored-contract-{name}")

            read_safe = __import__("json").loads(
                (tmp_path / "data" / "paperclip_execution_design" / "latest_execution_safety_contract.json").read_text()
            )
            _check_no_authority(read_safe, f"stored-safety-{name}")


class TestNoRuntimeMutation:
    def _make_decision(self, **kw):
        evidence = PaperclipExecutionDesignEvidence.from_fixture()
        settings = PaperclipExecutionDesignSettings(enabled=True, mode=ExecutionDesignMode.DESIGN_ONLY.value)
        return run_execution_design(evidence, settings=settings, **kw)

    def test_no_runtime_config_mutated(self):
        d = self._make_decision(human_approve=True)
        assert d.runtime_config_mutated is False
        assert d.to_dict()["runtime_config_mutated"] is False

    def test_no_session_loop_wired(self):
        d = self._make_decision(human_approve=True)
        assert d.session_loop_wired is False

    def test_no_agent_bridge_modified(self):
        d = self._make_decision(human_approve=True)
        assert d.agent_bridge_modified is False

    def test_no_broker_path_modified(self):
        d = self._make_decision(human_approve=True)
        assert d.broker_path_modified is False


class TestHumanApprovalBoundary:
    def _design_ready_decision(self):
        evidence = PaperclipExecutionDesignEvidence.from_fixture()
        settings = PaperclipExecutionDesignSettings(enabled=True, mode=ExecutionDesignMode.DESIGN_ONLY.value)
        return run_execution_design(evidence, settings=settings)

    def test_approval_is_cp12_design_only(self):
        evidence = PaperclipExecutionDesignEvidence.from_fixture()
        settings = PaperclipExecutionDesignSettings(enabled=True, mode=ExecutionDesignMode.DESIGN_ONLY.value)
        decision = run_execution_design(evidence, settings=settings, human_approve=True)
        assert decision.approved_for_cp12_design_only is True
        assert decision.status == ExecutionDesignStatus.HUMAN_APPROVED_FOR_CP12_DESIGN_ONLY.value
        assert decision.recommended_next_step == "PREPARE_CP12_DESIGN_ONLY"

    def test_approval_does_not_set_runtime_authority(self):
        evidence = PaperclipExecutionDesignEvidence.from_fixture()
        settings = PaperclipExecutionDesignSettings(enabled=True, mode=ExecutionDesignMode.DESIGN_ONLY.value)
        decision = run_execution_design(evidence, settings=settings, human_approve=True)
        assert decision.runtime_authority_enabled is False
        assert decision.paperclip_paper_execution_enabled is False

    def test_rejection_does_not_mutate(self):
        evidence = PaperclipExecutionDesignEvidence.from_fixture()
        settings = PaperclipExecutionDesignSettings(enabled=True, mode=ExecutionDesignMode.DESIGN_ONLY.value)
        decision = run_execution_design(evidence, settings=settings, human_reject=True)
        assert decision.runtime_authority_enabled is False
        assert decision.blocking_enabled is False
        assert decision.enforcement_enabled is False

    def test_human_approve_with_blocked_evidence(self):
        evidence = PaperclipExecutionDesignEvidence.from_fixture(cp10_status="BLOCKED_BY_SAFETY", cp10_approved_next=False, safety_violations=["test"])
        settings = PaperclipExecutionDesignSettings(enabled=True, mode=ExecutionDesignMode.DESIGN_ONLY.value)
        decision = run_execution_design(evidence, settings=settings, human_approve=True)
        assert decision.status != ExecutionDesignStatus.HUMAN_APPROVED_FOR_CP12_DESIGN_ONLY.value
        assert decision.runtime_authority_enabled is False

    def test_approval_does_not_enable_paper_execution(self):
        evidence = PaperclipExecutionDesignEvidence.from_fixture()
        settings = PaperclipExecutionDesignSettings(enabled=True, mode=ExecutionDesignMode.DESIGN_ONLY.value)
        decision = run_execution_design(evidence, settings=settings, human_approve=True)
        assert decision.paperclip_paper_execution_enabled is False
        assert decision.to_dict()["paperclip_paper_execution_enabled"] is False

    def test_approval_does_not_enable_required(self):
        evidence = PaperclipExecutionDesignEvidence.from_fixture()
        settings = PaperclipExecutionDesignSettings(enabled=True, mode=ExecutionDesignMode.DESIGN_ONLY.value)
        decision = run_execution_design(evidence, settings=settings, human_approve=True)
        assert decision.production_required_enabled is False
        assert decision.required_mode_enabled is False


class TestContractSafetyFlags:
    def test_authority_contract_safety_flags(self):
        contract = build_authority_contract()
        for flag in SAFETY_FLAGS:
            assert getattr(contract, flag) is False
        _check_no_authority(contract.to_dict(), "authority-contract.to_dict")

    def test_safety_contract_safety_flags(self):
        contract = build_safety_contract()
        for flag in SAFETY_FLAGS:
            assert getattr(contract, flag) is False
        _check_no_authority(contract.to_dict(), "safety-contract.to_dict")
