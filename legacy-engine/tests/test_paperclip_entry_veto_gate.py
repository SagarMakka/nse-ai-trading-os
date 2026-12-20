from __future__ import annotations

import uuid
from datetime import datetime, timezone

from app.paperclip_entry_veto_gate import (
    PaperclipEntryVetoSettings,
    PaperclipEntryVetoEvidence,
    PaperclipEntryVeto,
    EntryVetoMode,
    EntryVetoStatus,
    VetoNextStep,
    DANGEROUS_FLAGS,
    run_entry_veto,
    CP13_ENTRY_VETO_VERSION,
)


class TestVetoSettings:
    def test_default_disabled(self):
        s = PaperclipEntryVetoSettings()
        assert s.enabled is False
        assert s.mode == EntryVetoMode.DISABLED.value

    def test_default_disabled_from_class(self):
        s = PaperclipEntryVetoSettings.default_disabled()
        assert s.enabled is False
        assert s.mode == EntryVetoMode.DISABLED.value

    def test_veto_only_enabled(self):
        s = PaperclipEntryVetoSettings(enabled=True, mode="VETO_ONLY")
        assert s.enabled is True
        assert s.is_veto_only() is True

    def test_invalid_mode_falls_back_to_disabled(self):
        s = PaperclipEntryVetoSettings(enabled=True, mode="REQUIRED")
        assert s.enabled is False
        assert s.mode == EntryVetoMode.DISABLED.value

    def test_validate_clean(self):
        s = PaperclipEntryVetoSettings(enabled=True, mode="VETO_ONLY")
        assert s.validate() == []

    def test_validate_unsafe_flag(self):
        s = PaperclipEntryVetoSettings(enabled=True, mode="VETO_ONLY", runtime_authority_enabled=True)
        blockers = s.validate()
        assert "unsafe_flag:runtime_authority_enabled" in blockers

    def test_validate_all_dangerous_flags(self):
        for flag in DANGEROUS_FLAGS:
            kwargs = {flag: True, "enabled": True, "mode": "VETO_ONLY"}
            s = PaperclipEntryVetoSettings(**kwargs)
            blockers = s.validate()
            assert f"unsafe_flag:{flag}" in blockers

    def test_to_dict_all_false(self):
        s = PaperclipEntryVetoSettings()
        d = s.to_dict()
        assert d["runtime_authority_enabled"] is False
        assert d["python_entry_veto_enabled"] is False

    def test_to_dict_veto_only_true(self):
        s = PaperclipEntryVetoSettings(enabled=True, mode="VETO_ONLY")
        d = s.to_dict()
        assert d["python_entry_veto_enabled"] is True
        assert d["runtime_authority_enabled"] is False

    def test_disabled_from_settings(self):
        s = PaperclipEntryVetoSettings()
        assert s.is_disabled() is True

    def test_veto_only_not_disabled(self):
        s = PaperclipEntryVetoSettings(enabled=True, mode="VETO_ONLY")
        assert s.is_disabled() is False


class TestVetoEvidence:
    def test_fixture_creates_valid_evidence(self):
        ev = PaperclipEntryVetoEvidence.from_fixture()
        assert ev.cp12_recommendation is not None
        assert ev.cp12_contract is not None
        assert ev.cp12_package is not None
        assert ev.has_cp12_evidence is True

    def test_has_cp12_evidence_missing_recommendation(self):
        ev = PaperclipEntryVetoEvidence(
            cp12_status="NO_REPORT",
            cp12_recommendation_ready=False,
        )
        assert ev.has_cp12_evidence is False

    def test_has_cp12_evidence_missing_contract(self):
        ev = PaperclipEntryVetoEvidence(
            cp12_status="RECOMMENDATION_READY_FOR_PYTHON_VETO",
            cp12_recommendation_ready=True,
            cp12_recommendation={},
        )
        assert ev.has_cp12_evidence is False

    def test_has_cp12_evidence_missing_package(self):
        ev = PaperclipEntryVetoEvidence(
            cp12_status="RECOMMENDATION_READY_FOR_PYTHON_VETO",
            cp12_recommendation_ready=True,
            cp12_recommendation={},
            cp12_contract={},
        )
        assert ev.has_cp12_evidence is False

    def test_has_sufficient_preconditions_no_report(self):
        ev = PaperclipEntryVetoEvidence.from_fixture(cp12_status="NO_REPORT")
        assert ev.has_sufficient_preconditions() is False

    def test_has_sufficient_preconditions_missing_evidence(self):
        ev = PaperclipEntryVetoEvidence.from_fixture(
            missing_required_evidence=["cp12_recommendation"]
        )
        assert ev.has_sufficient_preconditions() is False

    def test_has_cp12_rejection(self):
        ev = PaperclipEntryVetoEvidence.from_fixture(cp12_status="RECOMMENDATION_REJECTED")
        assert ev.has_cp12_rejection() is True

    def test_has_cp12_unsafe_flags(self):
        ev = PaperclipEntryVetoEvidence.from_fixture(
            unsafe_flags=["cp12_unsafe_flag:runtime_authority_enabled"]
        )
        assert ev.has_cp12_unsafe_flags() is True

    def test_valid_final30(self):
        ev = PaperclipEntryVetoEvidence.from_fixture()
        valid, reason = ev.has_valid_final30()
        assert valid is True

    def test_empty_final30(self):
        ev = PaperclipEntryVetoEvidence.from_fixture(final30_symbols=[], target_symbol="")
        valid, reason = ev.has_valid_final30()
        assert valid is False
        assert reason == "empty_final30"

    def test_symbol_not_in_final30(self):
        ev = PaperclipEntryVetoEvidence.from_fixture(
            final30_symbols=["TCS", "HDFCBANK"],
            target_symbol="RELIANCE",
        )
        valid, reason = ev.has_valid_final30()
        assert valid is False
        assert reason == "symbol_not_in_final30"

    def test_valid_fact_packet(self):
        ev = PaperclipEntryVetoEvidence.from_fixture()
        valid, reason = ev.has_valid_fact_packet()
        assert valid is True

    def test_missing_fact_packet_hash(self):
        ev = PaperclipEntryVetoEvidence.from_fixture(fact_packet_hash="")
        valid, reason = ev.has_valid_fact_packet()
        assert valid is False

    def test_missing_session_id_via_fact_packet(self):
        ev = PaperclipEntryVetoEvidence.from_fixture(session_id="")
        valid, reason = ev.has_valid_fact_packet()
        assert valid is False

    def test_fact_hash_mismatch(self):
        ev = PaperclipEntryVetoEvidence.from_fixture(fact_packet_hash="mismatch")
        valid, reason = ev.has_valid_fact_packet()
        assert valid is False
        assert reason == "fact_packet_hash_mismatch"

    def test_valid_signed_verdict(self):
        ev = PaperclipEntryVetoEvidence.from_fixture()
        valid, reason = ev.has_valid_signed_verdict()
        assert valid is True

    def test_missing_signed_verdict_id(self):
        ev = PaperclipEntryVetoEvidence.from_fixture(signed_verdict_id="")
        valid, reason = ev.has_valid_signed_verdict()
        assert valid is False

    def test_legacy_41_safe(self):
        ev = PaperclipEntryVetoEvidence.from_fixture()
        assert ev.is_legacy_41_safe() is True

    def test_to_dict_keys(self):
        ev = PaperclipEntryVetoEvidence.from_fixture()
        d = ev.to_dict()
        assert "evidence_id" in d
        assert "cp12_status" in d
        assert "legacy_41_status" in d


class TestVetoRun:
    def test_disabled_settings_returns_noop(self):
        ev = PaperclipEntryVetoEvidence.from_fixture()
        s = PaperclipEntryVetoSettings()
        veto = run_entry_veto(ev, settings=s)
        assert veto.status == EntryVetoStatus.DISABLED_NOOP.value
        assert veto.recommended_next_step == VetoNextStep.KEEP_OBSERVING.value

    def test_veto_only_accepts_clean_evidence(self):
        ev = PaperclipEntryVetoEvidence.from_fixture()
        s = PaperclipEntryVetoSettings(enabled=True, mode="VETO_ONLY")
        veto = run_entry_veto(ev, settings=s)
        assert veto.status == EntryVetoStatus.ACCEPTED_FOR_CP14_DRY_RUN_ENVELOPE_ONLY.value
        assert veto.recommended_next_step == VetoNextStep.CP14_DRY_RUN_ENVELOPE_ELIGIBLE.value

    def test_force_reject_rejects(self):
        ev = PaperclipEntryVetoEvidence.from_fixture()
        s = PaperclipEntryVetoSettings(enabled=True, mode="VETO_ONLY")
        veto = run_entry_veto(ev, settings=s, force_reject=True)
        assert veto.status == EntryVetoStatus.REJECTED_BY_PYTHON_VETO.value

    def test_missing_cp12_recommendation(self):
        ev = PaperclipEntryVetoEvidence.from_fixture(cp12_recommendation=None, cp12_status="NO_REPORT")
        s = PaperclipEntryVetoSettings(enabled=True, mode="VETO_ONLY")
        veto = run_entry_veto(ev, settings=s)
        assert veto.status == EntryVetoStatus.INSUFFICIENT_PRECONDITIONS.value

    def test_missing_cp12_contract(self):
        rec = {"recommendation_id": "test", "status": "RECOMMENDATION_READY_FOR_PYTHON_VETO"}
        pkg = {"recommendation": rec}
        ev = PaperclipEntryVetoEvidence.from_fixture(
            cp12_recommendation=rec,
            cp12_contract=None,
            cp12_package=pkg,
            missing_required_evidence=["cp12_contract"],
        )
        s = PaperclipEntryVetoSettings(enabled=True, mode="VETO_ONLY")
        veto = run_entry_veto(ev, settings=s)
        assert veto.status == EntryVetoStatus.INSUFFICIENT_PRECONDITIONS.value

    def test_missing_cp12_package(self):
        rec = {"recommendation_id": "test", "status": "RECOMMENDATION_READY_FOR_PYTHON_VETO"}
        con = {"contract_id": "test", "scope": "PAPER_ENTRY_RECOMMENDATION_ONLY"}
        ev = PaperclipEntryVetoEvidence.from_fixture(
            cp12_recommendation=rec,
            cp12_contract=con,
            cp12_package=None,
            missing_required_evidence=["cp12_package"],
        )
        s = PaperclipEntryVetoSettings(enabled=True, mode="VETO_ONLY")
        veto = run_entry_veto(ev, settings=s)
        assert veto.status == EntryVetoStatus.INSUFFICIENT_PRECONDITIONS.value

    def test_blocked_by_invalid_evidence(self):
        ev = PaperclipEntryVetoEvidence.from_fixture(
            cp12_recommendation="malformed",
        )
        s = PaperclipEntryVetoSettings(enabled=True, mode="VETO_ONLY")
        veto = run_entry_veto(ev, settings=s)
        assert veto.status == EntryVetoStatus.BLOCKED_BY_INVALID_EVIDENCE.value

    def test_blocked_by_final30(self):
        ev = PaperclipEntryVetoEvidence.from_fixture(
            final30_symbols=[], target_symbol="",
        )
        s = PaperclipEntryVetoSettings(enabled=True, mode="VETO_ONLY")
        veto = run_entry_veto(ev, settings=s)
        assert veto.status == EntryVetoStatus.BLOCKED_BY_FINAL30.value

    def test_blocked_by_fact_packet(self):
        ev = PaperclipEntryVetoEvidence.from_fixture(fact_packet_hash="")
        s = PaperclipEntryVetoSettings(enabled=True, mode="VETO_ONLY")
        veto = run_entry_veto(ev, settings=s)
        assert veto.status == EntryVetoStatus.BLOCKED_BY_FACT_PACKET.value

    def test_blocked_by_signed_verdict(self):
        ev = PaperclipEntryVetoEvidence.from_fixture(signed_verdict_id="")
        s = PaperclipEntryVetoSettings(enabled=True, mode="VETO_ONLY")
        veto = run_entry_veto(ev, settings=s)
        assert veto.status == EntryVetoStatus.BLOCKED_BY_SIGNED_VERDICT.value

    def test_blocked_by_safety_unsafe_flags(self):
        ev = PaperclipEntryVetoEvidence.from_fixture(
            unsafe_flags=["cp12_unsafe_flag:runtime_authority_enabled"],
        )
        s = PaperclipEntryVetoSettings(enabled=True, mode="VETO_ONLY")
        veto = run_entry_veto(ev, settings=s)
        assert veto.status == EntryVetoStatus.BLOCKED_BY_SAFETY.value

    def test_unsafe_settings_block(self):
        s = PaperclipEntryVetoSettings(
            enabled=True, mode="VETO_ONLY",
            runtime_authority_enabled=True,
        )
        ev = PaperclipEntryVetoEvidence.from_fixture()
        veto = run_entry_veto(ev, settings=s)
        assert veto.status == EntryVetoStatus.DISABLED_NOOP.value

    def test_all_dangerous_flags_settings_block(self):
        for flag in DANGEROUS_FLAGS:
            kwargs = {flag: True, "enabled": True, "mode": "VETO_ONLY"}
            s = PaperclipEntryVetoSettings(**kwargs)
            ev = PaperclipEntryVetoEvidence.from_fixture()
            veto = run_entry_veto(ev, settings=s)
            assert veto.status == EntryVetoStatus.DISABLED_NOOP.value


class TestVetoDataclass:
    def test_default_safety(self):
        v = PaperclipEntryVeto()
        assert v.python_veto_artifact_only is True
        assert v.can_execute_order is False
        assert v.can_submit_to_broker is False

    def test_force_safety_flags(self):
        v = PaperclipEntryVeto()
        v._force_safety_flags()
        for flag in DANGEROUS_FLAGS:
            assert getattr(v, flag, False) is False

    def test_to_dict_all_false(self):
        v = PaperclipEntryVeto()
        d = v.to_dict()
        assert d["python_veto_artifact_only"] is True
        for flag in DANGEROUS_FLAGS:
            assert d.get(flag, False) is False or flag == "broker_payload_created"
        assert d["python_entry_veto_enabled"] is False

    def test_default_status(self):
        v = PaperclipEntryVeto()
        assert v.status == EntryVetoStatus.DISABLED_NOOP.value

    def test_default_next_step(self):
        v = PaperclipEntryVeto()
        assert v.recommended_next_step == VetoNextStep.KEEP_OBSERVING.value
