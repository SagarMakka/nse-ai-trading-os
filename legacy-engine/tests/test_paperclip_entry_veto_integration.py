from __future__ import annotations

from app.paperclip_entry_veto_gate import (
    PaperclipEntryVetoSettings,
    PaperclipEntryVetoEvidence,
    EntryVetoMode,
    EntryVetoStatus,
    VetoNextStep,
    run_entry_veto,
)


class TestCP12EvidenceIntegration:
    def test_missing_cp12_recommendation_insufficient(self):
        ev = PaperclipEntryVetoEvidence.from_fixture(
            cp12_status="NO_REPORT", cp12_recommendation_ready=False,
            missing_required_evidence=["cp12_recommendation"],
            cp12_recommendation=None, cp12_contract=None, cp12_package=None,
        )
        s = PaperclipEntryVetoSettings(enabled=True, mode="VETO_ONLY")
        veto = run_entry_veto(ev, settings=s)
        assert veto.status == EntryVetoStatus.INSUFFICIENT_PRECONDITIONS.value

    def test_missing_cp12_contract_insufficient(self):
        rec = {
            "recommendation_id": "test",
            "status": "RECOMMENDATION_READY_FOR_PYTHON_VETO",
            "python_veto_required": True,
        }
        pkg = {"recommendation": rec}
        ev = PaperclipEntryVetoEvidence.from_fixture(
            cp12_status="RECOMMENDATION_READY_FOR_PYTHON_VETO",
            cp12_recommendation_ready=True,
            cp12_recommendation=rec,
            cp12_contract=None,
            cp12_package=pkg,
            missing_required_evidence=["cp12_contract"],
        )
        s = PaperclipEntryVetoSettings(enabled=True, mode="VETO_ONLY")
        veto = run_entry_veto(ev, settings=s)
        assert veto.status == EntryVetoStatus.INSUFFICIENT_PRECONDITIONS.value

    def test_missing_cp12_package_insufficient(self):
        rec = {
            "recommendation_id": "test",
            "status": "RECOMMENDATION_READY_FOR_PYTHON_VETO",
            "python_veto_required": True,
        }
        con = {"contract_id": "test", "scope": "PAPER_ENTRY_RECOMMENDATION_ONLY"}
        ev = PaperclipEntryVetoEvidence.from_fixture(
            cp12_status="RECOMMENDATION_READY_FOR_PYTHON_VETO",
            cp12_recommendation_ready=True,
            cp12_recommendation=rec,
            cp12_contract=con,
            cp12_package=None,
            missing_required_evidence=["cp12_package"],
        )
        s = PaperclipEntryVetoSettings(enabled=True, mode="VETO_ONLY")
        veto = run_entry_veto(ev, settings=s)
        assert veto.status == EntryVetoStatus.INSUFFICIENT_PRECONDITIONS.value

    def test_cp12_not_ready_blocked(self):
        rec = {
            "recommendation_id": "test",
            "status": "RECOMMENDATION_READY_FOR_PYTHON_VETO",
            "python_veto_required": False,
        }
        con = {"contract_id": "test", "scope": "PAPER_ENTRY_RECOMMENDATION_ONLY"}
        pkg = {"recommendation": rec, "contract": con}
        ev = PaperclipEntryVetoEvidence.from_fixture(
            cp12_status="RECOMMENDATION_READY_FOR_PYTHON_VETO",
            cp12_recommendation_ready=False,
            cp12_recommendation=rec,
            cp12_contract=con,
            cp12_package=pkg,
        )
        s = PaperclipEntryVetoSettings(enabled=True, mode="VETO_ONLY")
        veto = run_entry_veto(ev, settings=s)
        assert veto.status in (
            EntryVetoStatus.BLOCKED_BY_CP12.value,
            EntryVetoStatus.BLOCKED_BY_SAFETY.value,
        )

    def test_cp12_rejected_blocked(self):
        ev = PaperclipEntryVetoEvidence.from_fixture(
            cp12_status="RECOMMENDATION_REJECTED",
            cp12_recommendation_ready=False,
        )
        s = PaperclipEntryVetoSettings(enabled=True, mode="VETO_ONLY")
        veto = run_entry_veto(ev, settings=s)
        assert veto.status == EntryVetoStatus.BLOCKED_BY_CP12.value

    def test_cp12_unsafe_flags_blocked(self):
        ev = PaperclipEntryVetoEvidence.from_fixture(
            unsafe_flags=["cp12_unsafe_flag:runtime_authority_enabled"],
        )
        s = PaperclipEntryVetoSettings(enabled=True, mode="VETO_ONLY")
        veto = run_entry_veto(ev, settings=s)
        assert veto.status == EntryVetoStatus.BLOCKED_BY_SAFETY.value

    def test_valid_cp12_evidence_accepted(self):
        rec = {
            "recommendation_id": "test",
            "status": "RECOMMENDATION_READY_FOR_PYTHON_VETO",
            "python_veto_required": True,
            "can_execute_order": False,
            "can_submit_to_broker": False,
            "can_mutate_runtime": False,
            "can_wire_session_loop": False,
            "symbol": "RELIANCE",
            "final30_hash": "abc123def456",
            "fact_packet_hash": "abc123def456",
            "session_id": "session-test-001",
            "signed_verdict_id": "verdict-test-001",
            "signed_verdict_hash": "verdict-hash-001",
        }
        con = {"contract_id": "test", "scope": "PAPER_ENTRY_RECOMMENDATION_ONLY"}
        pkg = {"recommendation": rec, "contract": con}
        ev = PaperclipEntryVetoEvidence.from_fixture(
            cp12_status="RECOMMENDATION_READY_FOR_PYTHON_VETO",
            cp12_recommendation_ready=True,
            cp12_recommendation=rec,
            cp12_contract=con,
            cp12_package=pkg,
        )
        s = PaperclipEntryVetoSettings(enabled=True, mode="VETO_ONLY")
        veto = run_entry_veto(ev, settings=s)
        assert veto.status == EntryVetoStatus.ACCEPTED_FOR_CP14_DRY_RUN_ENVELOPE_ONLY.value


class TestFinal30FactVerdictBinding:
    def test_cp12_and_package_binding_mismatches_block(self):
        for field_name in (
            "symbol",
            "final30_hash",
            "fact_packet_hash",
            "session_id",
            "signed_verdict_id",
            "signed_verdict_hash",
        ):
            ev = PaperclipEntryVetoEvidence.from_fixture()
            ev.cp12_recommendation[field_name] = "mismatch"
            ev.cp12_package["recommendation"] = ev.cp12_recommendation
            veto = run_entry_veto(
                ev, settings=PaperclipEntryVetoSettings(enabled=True, mode="VETO_ONLY")
            )
            assert veto.status == EntryVetoStatus.BLOCKED_BY_INVALID_EVIDENCE.value

        ev = PaperclipEntryVetoEvidence.from_fixture()
        ev.cp12_package["contract"] = {"contract_id": "different"}
        veto = run_entry_veto(
            ev, settings=PaperclipEntryVetoSettings(enabled=True, mode="VETO_ONLY")
        )
        assert veto.status == EntryVetoStatus.BLOCKED_BY_INVALID_EVIDENCE.value

    def test_missing_final30_blocked(self):
        ev = PaperclipEntryVetoEvidence.from_fixture(
            final30_symbols=[], target_symbol="",
        )
        s = PaperclipEntryVetoSettings(enabled=True, mode="VETO_ONLY")
        veto = run_entry_veto(ev, settings=s)
        assert veto.status == EntryVetoStatus.BLOCKED_BY_FINAL30.value

    def test_symbol_not_in_final30_blocked(self):
        ev = PaperclipEntryVetoEvidence.from_fixture(
            final30_symbols=["TCS", "HDFCBANK"],
            target_symbol="RELIANCE",
        )
        s = PaperclipEntryVetoSettings(enabled=True, mode="VETO_ONLY")
        veto = run_entry_veto(ev, settings=s)
        assert veto.status == EntryVetoStatus.BLOCKED_BY_FINAL30.value

    def test_missing_fact_packet_hash_blocked(self):
        ev = PaperclipEntryVetoEvidence.from_fixture(
            fact_packet_hash="",
        )
        s = PaperclipEntryVetoSettings(enabled=True, mode="VETO_ONLY")
        veto = run_entry_veto(ev, settings=s)
        assert veto.status == EntryVetoStatus.BLOCKED_BY_FACT_PACKET.value

    def test_fact_hash_mismatch_blocked(self):
        ev = PaperclipEntryVetoEvidence.from_fixture(
            fact_packet_hash="mismatch-hash-input",
        )
        s = PaperclipEntryVetoSettings(enabled=True, mode="VETO_ONLY")
        veto = run_entry_veto(ev, settings=s)
        assert veto.status == EntryVetoStatus.BLOCKED_BY_FACT_PACKET.value

    def test_missing_session_id_blocked(self):
        ev = PaperclipEntryVetoEvidence.from_fixture(
            session_id="",
        )
        s = PaperclipEntryVetoSettings(enabled=True, mode="VETO_ONLY")
        veto = run_entry_veto(ev, settings=s)
        assert veto.status in (
            EntryVetoStatus.BLOCKED_BY_FACT_PACKET.value,
            EntryVetoStatus.BLOCKED_BY_FINAL30.value,
        )

    def test_missing_signed_verdict_id_blocked(self):
        ev = PaperclipEntryVetoEvidence.from_fixture(
            signed_verdict_id="", signed_verdict_hash="",
        )
        s = PaperclipEntryVetoSettings(enabled=True, mode="VETO_ONLY")
        veto = run_entry_veto(ev, settings=s)
        assert veto.status == EntryVetoStatus.BLOCKED_BY_SIGNED_VERDICT.value

    def test_signed_verdict_mismatch_blocked(self):
        ev = PaperclipEntryVetoEvidence.from_fixture(
            verdict_validated=False,
        )
        s = PaperclipEntryVetoSettings(enabled=True, mode="VETO_ONLY")
        veto = run_entry_veto(ev, settings=s)
        assert veto.status == EntryVetoStatus.BLOCKED_BY_SIGNED_VERDICT.value

    def test_valid_all_evidence_accepted(self):
        rec = {
            "recommendation_id": "test",
            "status": "RECOMMENDATION_READY_FOR_PYTHON_VETO",
            "python_veto_required": True,
            "can_execute_order": False,
            "can_submit_to_broker": False,
            "can_mutate_runtime": False,
            "can_wire_session_loop": False,
            "symbol": "RELIANCE",
            "final30_hash": "abc123def456",
            "fact_packet_hash": "abc123def456",
            "session_id": "session-test-001",
            "signed_verdict_id": "verdict-test-001",
            "signed_verdict_hash": "verdict-hash-001",
        }
        con = {"contract_id": "test", "scope": "PAPER_ENTRY_RECOMMENDATION_ONLY"}
        pkg = {"recommendation": rec, "contract": con}
        ev = PaperclipEntryVetoEvidence.from_fixture(
            cp12_status="RECOMMENDATION_READY_FOR_PYTHON_VETO",
            cp12_recommendation_ready=True,
            cp12_recommendation=rec,
            cp12_contract=con,
            cp12_package=pkg,
        )
        s = PaperclipEntryVetoSettings(enabled=True, mode="VETO_ONLY")
        veto = run_entry_veto(ev, settings=s)
        assert veto.status == EntryVetoStatus.ACCEPTED_FOR_CP14_DRY_RUN_ENVELOPE_ONLY.value
