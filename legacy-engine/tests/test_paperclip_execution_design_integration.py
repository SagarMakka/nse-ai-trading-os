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
    read_latest_execution_design_decision,
    read_latest_execution_authority_contract,
    read_latest_execution_safety_contract,
    read_latest_execution_design_evidence,
)


class TestCP11Integration:
    def test_full_clean_path(self):
        evidence = PaperclipExecutionDesignEvidence.from_fixture()
        settings = PaperclipExecutionDesignSettings(enabled=True, mode=ExecutionDesignMode.DESIGN_ONLY.value)
        decision = run_execution_design(evidence, settings=settings)
        assert decision.status == ExecutionDesignStatus.DESIGN_READY_FOR_HUMAN_REVIEW.value
        assert decision.design_ready is True

        authority_contract = build_authority_contract()
        safety_contract = build_safety_contract()

        assert authority_contract.scope == "PAPER_ONLY_DESIGN"
        assert safety_contract.bypass_policy == "NEVER_BYPASS"

    def test_human_approve_full_path(self):
        evidence = PaperclipExecutionDesignEvidence.from_fixture()
        settings = PaperclipExecutionDesignSettings(enabled=True, mode=ExecutionDesignMode.DESIGN_ONLY.value)
        decision = run_execution_design(evidence, settings=settings, human_approve=True)
        assert decision.status == ExecutionDesignStatus.HUMAN_APPROVED_FOR_CP12_DESIGN_ONLY.value
        assert decision.approved_for_cp12_design_only is True
        assert decision.human_approval_recorded is True
        assert decision.design_ready is True

    def test_human_reject_full_path(self):
        evidence = PaperclipExecutionDesignEvidence.from_fixture()
        settings = PaperclipExecutionDesignSettings(enabled=True, mode=ExecutionDesignMode.DESIGN_ONLY.value)
        decision = run_execution_design(evidence, settings=settings, human_reject=True)
        assert decision.status == ExecutionDesignStatus.HUMAN_REJECTED.value
        assert decision.approved_for_cp12_design_only is False
        assert decision.human_approval_recorded is True
        assert decision.design_ready is False

    def test_disabled_path(self):
        evidence = PaperclipExecutionDesignEvidence.from_fixture()
        settings = PaperclipExecutionDesignSettings()
        decision = run_execution_design(evidence, settings=settings)
        assert decision.status == ExecutionDesignStatus.DISABLED_NOOP.value
        assert decision.enabled is False

    def test_missing_cp10_full_path(self):
        evidence = PaperclipExecutionDesignEvidence.from_fixture(cp10_status="NO_REPORT")
        evidence.cp10_decision = None
        evidence.cp10_dossier = None
        evidence.missing_required_evidence = ["cp10_decision", "cp10_dossier"]
        settings = PaperclipExecutionDesignSettings(enabled=True, mode=ExecutionDesignMode.DESIGN_ONLY.value)
        decision = run_execution_design(evidence, settings=settings)
        assert decision.status == ExecutionDesignStatus.INSUFFICIENT_PRECONDITIONS.value

    def test_safety_blocked_full_path(self):
        evidence = PaperclipExecutionDesignEvidence.from_fixture(
            cp10_status="BLOCKED_BY_SAFETY", cp10_approved_next=False,
            safety_violations=["cp10_safety_violation"],
        )
        settings = PaperclipExecutionDesignSettings(enabled=True, mode=ExecutionDesignMode.DESIGN_ONLY.value)
        decision = run_execution_design(evidence, settings=settings)
        assert decision.status == ExecutionDesignStatus.BLOCKED_BY_SAFETY.value

    def test_store_write_read_roundtrip(self, tmp_path):
        evidence = PaperclipExecutionDesignEvidence.from_fixture()
        settings = PaperclipExecutionDesignSettings(enabled=True, mode=ExecutionDesignMode.DESIGN_ONLY.value)
        decision = run_execution_design(evidence, settings=settings, human_approve=True)
        authority_contract = build_authority_contract()
        safety_contract = build_safety_contract()

        write_execution_design_decision(decision, project_root=tmp_path)
        write_execution_authority_contract(authority_contract, project_root=tmp_path)
        write_execution_safety_contract(safety_contract, project_root=tmp_path)
        write_execution_design_evidence(evidence, project_root=tmp_path)

        read_dec = read_latest_execution_design_decision(project_root=tmp_path)
        assert read_dec is not None
        assert read_dec["status"] == ExecutionDesignStatus.HUMAN_APPROVED_FOR_CP12_DESIGN_ONLY.value
        assert read_dec["runtime_authority_enabled"] is False
        assert read_dec["paperclip_paper_execution_enabled"] is False

        read_con = read_latest_execution_authority_contract(project_root=tmp_path)
        assert read_con is not None
        assert read_con["scope"] == "PAPER_ONLY_DESIGN"
        assert read_con["runtime_authority_enabled"] is False

        read_safe = read_latest_execution_safety_contract(project_root=tmp_path)
        assert read_safe is not None
        assert read_safe["bypass_policy"] == "NEVER_BYPASS"
        assert read_safe["runtime_authority_enabled"] is False

        read_ev = read_latest_execution_design_evidence(project_root=tmp_path)
        assert read_ev is not None
        assert "cp10_status" in read_ev

    def test_all_safety_flags_forced_false_in_artifacts(self, tmp_path):
        evidence = PaperclipExecutionDesignEvidence.from_fixture()
        settings = PaperclipExecutionDesignSettings(enabled=True, mode=ExecutionDesignMode.DESIGN_ONLY.value)
        decision = run_execution_design(evidence, settings=settings)
        authority_contract = build_authority_contract()
        safety_contract = build_safety_contract()

        for artifact in [decision, authority_contract, safety_contract]:
            d = artifact.to_dict() if hasattr(artifact, "to_dict") else {}
            for flag in SAFETY_FLAGS:
                assert d[flag] is False, f"{type(artifact).__name__}.{flag} is missing or true"

    def test_sanitize_strips_sensitive_data(self):
        malicious = {
            "raw_nonce": "abc123",
            "signature": "signed",
            "secret": "mysecret",
            "access_token": "tok123",
            "api_key": "key123",
            "runtime_authority_enabled": True,
            "paperclip_paper_execution_enabled": True,
        }
        cleaned = sanitize_execution_design_artifact(malicious)
        assert "raw_nonce" not in cleaned
        assert "signature" not in cleaned
        assert "secret" not in cleaned
        assert "access_token" not in cleaned
        assert "api_key" not in cleaned
        assert cleaned.get("runtime_authority_enabled") is False
        assert cleaned.get("paperclip_paper_execution_enabled") is False

    def test_missing_store_reads_return_none(self, tmp_path):
        assert read_latest_execution_design_decision(project_root=tmp_path) is None
        assert read_latest_execution_authority_contract(project_root=tmp_path) is None
        assert read_latest_execution_safety_contract(project_root=tmp_path) is None
        assert read_latest_execution_design_evidence(project_root=tmp_path) is None

    def test_non_authority_statement_present(self):
        assert "does not enable runtime authority" in NON_AUTHORITY_STATEMENT
        assert "does not enable PAPER execution" in NON_AUTHORITY_STATEMENT
