from __future__ import annotations

import json
from pathlib import Path

from app.paperclip_order_dry_run_envelope import (
    PaperclipOrderDryRunSettings,
    PaperclipOrderDryRunEvidence,
    OrderDryRunMode,
    OrderDryRunStatus,
    DryRunNextStep,
    run_dry_run_envelope,
    CP14_ORDER_DRY_RUN_VERSION,
    DANGEROUS_FLAGS,
)
from app.paperclip_order_dry_run_contract import (
    build_dry_run_contract,
    PaperclipOrderDryRunContract,
    NON_EXECUTION_STATEMENT,
    ALLOWED_CAPABILITY,
    EXPLICITLY_DISALLOWED,
)
from app.paperclip_order_dry_run_store import (
    sanitize_dry_run_artifact,
    write_dry_run_envelope,
    write_dry_run_contract,
    write_dry_run_package,
    read_latest_dry_run_envelope,
    read_latest_dry_run_contract,
    read_latest_dry_run_package,
    _FORCED_FALSE_FLAGS,
)
from app.paperclip_order_dry_run_validator import validate_cp13_veto_evidence


class TestIntegrationHappyPath:
    def test_full_dry_run_lifecycle(self, tmpdir):
        project_root = Path(tmpdir)
        evidence = PaperclipOrderDryRunEvidence.from_fixture()
        settings = PaperclipOrderDryRunSettings(enabled=True, mode=OrderDryRunMode.DRY_RUN_ENVELOPE_ONLY.value)
        envelope = run_dry_run_envelope(evidence, settings=settings)
        contract = build_dry_run_contract()

        assert envelope.status == OrderDryRunStatus.DRY_RUN_ENVELOPE_READY_FOR_CP15_DESIGN_ONLY.value
        assert envelope.non_executing is True
        assert envelope.non_submittable is True

        paths = write_dry_run_envelope(envelope, project_root=project_root)
        write_dry_run_contract(contract, project_root=project_root)
        write_dry_run_package(envelope, contract, settings, project_root=project_root)

        assert paths["envelope"].exists()
        assert (project_root / "data" / "paperclip_order_dry_run" / "latest_order_dry_run_contract.json").exists()
        assert (project_root / "data" / "paperclip_order_dry_run" / "latest_order_dry_run_package.json").exists()

        read_envelope = read_latest_dry_run_envelope(project_root=project_root)
        assert read_envelope is not None
        assert read_envelope["status"] == OrderDryRunStatus.DRY_RUN_ENVELOPE_READY_FOR_CP15_DESIGN_ONLY.value
        assert read_envelope["non_executing"] is True
        assert read_envelope["dry_run_envelope_only"] is True
        for flag in DANGEROUS_FLAGS:
            assert read_envelope.get(flag, False) is False, f"{flag} should be False"

        read_contract = read_latest_dry_run_contract(project_root=project_root)
        assert read_contract is not None
        assert read_contract["scope"] == "PAPER_ORDER_DRY_RUN_ENVELOPE_ONLY"

    def test_full_dry_run_with_evidence_validation(self):
        evidence = PaperclipOrderDryRunEvidence.from_fixture()
        assert evidence.has_cp13_veto is True
        assert evidence.has_sufficient_preconditions() is True
        assert evidence.has_valid_final30() == (True, "")
        assert evidence.has_valid_fact_packet() == (True, "")
        assert evidence.has_valid_signed_verdict() == (True, "")
        assert evidence.is_legacy_41_safe() is True

        settings = PaperclipOrderDryRunSettings(enabled=True, mode=OrderDryRunMode.DRY_RUN_ENVELOPE_ONLY.value)
        envelope = run_dry_run_envelope(evidence, settings=settings)
        assert envelope.blocker_codes == []
        assert envelope.status == OrderDryRunStatus.DRY_RUN_ENVELOPE_READY_FOR_CP15_DESIGN_ONLY.value
        assert envelope.recommended_next_step == DryRunNextStep.REQUEST_CP15_DEFAULT_DISABLED_BRIDGE_DESIGN.value

    def test_contract_safety_checks(self):
        contract = build_dry_run_contract()
        assert contract.contract_id.startswith("cp14-contract-")
        contract_dict = contract.to_dict()
        assert contract_dict["non_execution_statement"] == NON_EXECUTION_STATEMENT
        assert contract_dict["scope"] == "PAPER_ORDER_DRY_RUN_ENVELOPE_ONLY"
        for cap in ALLOWED_CAPABILITY:
            assert cap in contract_dict["allowed_capability"]
        for dis in EXPLICITLY_DISALLOWED:
            assert dis in contract_dict["explicitly_disallowed"]

    def test_sanitized_write_roundtrip(self, tmpdir):
        project_root = Path(tmpdir)
        evidence = PaperclipOrderDryRunEvidence.from_fixture()
        settings = PaperclipOrderDryRunSettings(enabled=True, mode=OrderDryRunMode.DRY_RUN_ENVELOPE_ONLY.value)
        envelope = run_dry_run_envelope(evidence, settings=settings)
        contract = build_dry_run_contract()
        write_dry_run_package(envelope, contract, settings, project_root=project_root)

        read = read_latest_dry_run_package(project_root=project_root)
        assert read is not None
        assert read["envelope"]["status"] == OrderDryRunStatus.DRY_RUN_ENVELOPE_READY_FOR_CP15_DESIGN_ONLY.value
        for key in ["version", "envelope_id", "mode"]:
            assert key in read["envelope"]

    def test_version_consistency(self):
        evidence = PaperclipOrderDryRunEvidence.from_fixture()
        settings = PaperclipOrderDryRunSettings(enabled=True, mode=OrderDryRunMode.DRY_RUN_ENVELOPE_ONLY.value)
        envelope = run_dry_run_envelope(evidence, settings=settings)
        contract = build_dry_run_contract()

        assert envelope.to_dict()["version"] == CP14_ORDER_DRY_RUN_VERSION
        assert contract.to_dict()["version"] == CP14_ORDER_DRY_RUN_VERSION
        assert settings.to_dict()["version"] == CP14_ORDER_DRY_RUN_VERSION


class TestIntegrationBlockedPaths:
    def test_missing_cp13_veto_evidence(self):
        evidence = PaperclipOrderDryRunEvidence.from_fixture(cp13_veto=None, cp13_status="NO_REPORT")
        settings = PaperclipOrderDryRunSettings(enabled=True, mode=OrderDryRunMode.DRY_RUN_ENVELOPE_ONLY.value)
        envelope = run_dry_run_envelope(evidence, settings=settings)
        assert envelope.status in (
            OrderDryRunStatus.INSUFFICIENT_PRECONDITIONS.value,
            OrderDryRunStatus.BLOCKED_BY_CP13.value,
        )

    def test_rejected_cp13_blocks(self):
        evidence = PaperclipOrderDryRunEvidence.from_fixture(cp13_status="REJECTED_BY_PYTHON_VETO")
        settings = PaperclipOrderDryRunSettings(enabled=True, mode=OrderDryRunMode.DRY_RUN_ENVELOPE_ONLY.value)
        envelope = run_dry_run_envelope(evidence, settings=settings)
        assert envelope.status == OrderDryRunStatus.BLOCKED_BY_CP13.value

    def test_unsafe_settings_blocks_all_modes(self):
        evidence = PaperclipOrderDryRunEvidence.from_fixture()
        for flag in DANGEROUS_FLAGS:
            kwargs = {flag: True, "enabled": True, "mode": "DRY_RUN_ENVELOPE_ONLY"}
            settings = PaperclipOrderDryRunSettings(**kwargs)
            envelope = run_dry_run_envelope(evidence, settings=settings)
            assert envelope.status == OrderDryRunStatus.DISABLED_NOOP.value

    def test_disabled_mode_blocks_all(self):
        evidence = PaperclipOrderDryRunEvidence.from_fixture()
        settings = PaperclipOrderDryRunSettings()
        envelope = run_dry_run_envelope(evidence, settings=settings)
        assert envelope.status == OrderDryRunStatus.DISABLED_NOOP.value

    def test_broker_payload_in_veto_blocks(self):
        veto = {
            "veto_id": "cp13-veto-001",
            "status": "ACCEPTED_FOR_CP14_DRY_RUN_ENVELOPE_ONLY",
            "python_veto_artifact_only": True,
            "can_execute_order": False,
            "can_submit_to_broker": False,
            "can_mutate_runtime": False,
            "can_wire_session_loop": False,
            "cp12_recommendation_id": "cp12-rec-001",
            "symbol": "RELIANCE",
            "final30_hash": "abc123",
            "fact_packet_hash": "abc123",
            "session_id": "session-001",
            "signed_verdict_id": "verdict-001",
            "signed_verdict_hash": "vh-001",
            "broker_payload_created": True,
        }
        con = {"contract_id": "c1", "scope": "PYTHON_ENTRY_VETO_ONLY"}
        pkg = {"veto": veto, "contract": con}
        evidence = PaperclipOrderDryRunEvidence.from_fixture(
            cp13_veto=veto, cp13_contract=con, cp13_package=pkg,
        )
        settings = PaperclipOrderDryRunSettings(enabled=True, mode=OrderDryRunMode.DRY_RUN_ENVELOPE_ONLY.value)
        envelope = run_dry_run_envelope(evidence, settings=settings)
        # broker_payload_created is in DANGEROUS_FLAGS, caught by _unsafe_true_flags first
        assert envelope.status == OrderDryRunStatus.BLOCKED_BY_SAFETY.value


class TestIntegrationContractConsistency:
    def test_cp13_and_package_binding_mismatches_block(self):
        for field_name in (
            "veto_id",
            "cp12_recommendation_id",
            "symbol",
            "final30_hash",
            "fact_packet_hash",
            "session_id",
            "signed_verdict_id",
            "signed_verdict_hash",
        ):
            evidence = PaperclipOrderDryRunEvidence.from_fixture()
            evidence.cp13_veto[field_name] = "mismatch"
            evidence.cp13_package["veto"] = evidence.cp13_veto
            result = run_dry_run_envelope(
                evidence,
                PaperclipOrderDryRunSettings(
                    enabled=True, mode=OrderDryRunMode.DRY_RUN_ENVELOPE_ONLY.value
                ),
            )
            assert result.status == OrderDryRunStatus.BLOCKED_BY_INVALID_EVIDENCE.value

        evidence = PaperclipOrderDryRunEvidence.from_fixture()
        evidence.cp13_package["contract"] = {"contract_id": "different"}
        result = run_dry_run_envelope(
            evidence,
            PaperclipOrderDryRunSettings(
                enabled=True, mode=OrderDryRunMode.DRY_RUN_ENVELOPE_ONLY.value
            ),
        )
        assert result.status == OrderDryRunStatus.BLOCKED_BY_INVALID_EVIDENCE.value

    def test_contract_and_envelope_version_match(self):
        contract = build_dry_run_contract()
        evidence = PaperclipOrderDryRunEvidence.from_fixture()
        settings = PaperclipOrderDryRunSettings(enabled=True, mode=OrderDryRunMode.DRY_RUN_ENVELOPE_ONLY.value)
        envelope = run_dry_run_envelope(evidence, settings=settings)
        assert contract.to_dict()["version"] == envelope.to_dict()["version"]

    def test_sanitized_contract_has_no_secrets(self):
        contract = build_dry_run_contract()
        sanitized = sanitize_dry_run_artifact(contract.to_dict())
        assert "secret" not in str(sanitized)
        assert "token" not in str(sanitized)
        assert "auth" not in str(sanitized).lower() or sanitize_dry_run_artifact({"auth": "test"}).get("auth") != "test"

    def test_validate_cp13_evidence_passes_for_valid(self):
        veto = {
            "veto_id": "cp13-veto-test-001",
            "status": "ACCEPTED_FOR_CP14_DRY_RUN_ENVELOPE_ONLY",
            "python_veto_artifact_only": True,
            "can_execute_order": False,
            "can_submit_to_broker": False,
            "can_mutate_runtime": False,
            "can_wire_session_loop": False,
            "cp12_recommendation_id": "cp12-rec-test-001",
            "symbol": "RELIANCE",
            "final30_hash": "abc123def456",
            "fact_packet_hash": "abc123def456",
            "session_id": "session-test-001",
            "signed_verdict_id": "verdict-test-001",
            "signed_verdict_hash": "verdict-hash-001",
        }
        con = {"contract_id": "c1", "scope": "PYTHON_ENTRY_VETO_ONLY"}
        pkg = {"veto": veto, "contract": con}
        result = validate_cp13_veto_evidence(veto, con, pkg)
        assert result["valid"] is True
        envelope_result = run_dry_run_envelope(
            PaperclipOrderDryRunEvidence.from_fixture(
                cp13_veto=veto, cp13_contract=con, cp13_package=pkg,
            ),
            PaperclipOrderDryRunSettings(enabled=True, mode=OrderDryRunMode.DRY_RUN_ENVELOPE_ONLY.value),
        )
        assert envelope_result.status == OrderDryRunStatus.DRY_RUN_ENVELOPE_READY_FOR_CP15_DESIGN_ONLY.value
