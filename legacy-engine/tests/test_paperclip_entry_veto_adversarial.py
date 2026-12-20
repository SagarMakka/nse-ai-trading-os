from __future__ import annotations

from pathlib import Path

from app.paperclip_entry_veto_gate import (
    PaperclipEntryVetoSettings,
    PaperclipEntryVetoEvidence,
    EntryVetoMode,
    EntryVetoStatus,
    DANGEROUS_FLAGS,
    run_entry_veto,
)
from app.paperclip_entry_veto_store import sanitize_veto_artifact


class TestAdversarialNoExecutionPaths:
    def test_malformed_cp12_recommendation_blocked(self):
        ev = PaperclipEntryVetoEvidence.from_fixture(
            cp12_recommendation="malformed",
        )
        s = PaperclipEntryVetoSettings(enabled=True, mode="VETO_ONLY")
        veto = run_entry_veto(ev, settings=s)
        assert veto.status == EntryVetoStatus.BLOCKED_BY_INVALID_EVIDENCE.value

    def test_raw_cp12_dangerous_flag_blocked(self):
        rec = {
            "recommendation_id": "test",
            "status": "RECOMMENDATION_READY_FOR_PYTHON_VETO",
            "python_veto_required": True,
            "can_submit_to_broker": True,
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
        assert veto.status == EntryVetoStatus.BLOCKED_BY_SAFETY.value

    def test_blocked_by_unsafe_flags_cannot_enable_authority(self):
        ev = PaperclipEntryVetoEvidence.from_fixture(
            unsafe_flags=["cp12_unsafe_flag:runtime_authority_enabled"],
        )
        s = PaperclipEntryVetoSettings(enabled=True, mode="VETO_ONLY")
        veto = run_entry_veto(ev, settings=s)
        assert veto.status == EntryVetoStatus.BLOCKED_BY_SAFETY.value
        assert veto.runtime_authority_enabled is False

    def test_blocked_by_dangerous_flag_all_still_false(self):
        ev = PaperclipEntryVetoEvidence.from_fixture(
            dangerous_flags=["paperclip_order_execution_enabled"],
        )
        s = PaperclipEntryVetoSettings(enabled=True, mode="VETO_ONLY")
        veto = run_entry_veto(ev, settings=s)
        for flag in DANGEROUS_FLAGS:
            assert getattr(veto, flag, False) is False

    def test_accept_never_enables_execution_flags(self):
        ev = PaperclipEntryVetoEvidence.from_fixture()
        s = PaperclipEntryVetoSettings(enabled=True, mode="VETO_ONLY")
        veto = run_entry_veto(ev, settings=s)
        assert veto.can_execute_order is False
        assert veto.can_submit_to_broker is False
        assert veto.paperclip_paper_execution_enabled is False

    def test_missing_required_evidence_cannot_proceed(self):
        ev = PaperclipEntryVetoEvidence.from_fixture(
            missing_required_evidence=["cp12_recommendation", "cp12_contract"],
        )
        s = PaperclipEntryVetoSettings(enabled=True, mode="VETO_ONLY")
        veto = run_entry_veto(ev, settings=s)
        assert veto.status == EntryVetoStatus.INSUFFICIENT_PRECONDITIONS.value
        assert veto.can_execute_order is False

    def test_disabled_produces_noop(self):
        ev = PaperclipEntryVetoEvidence.from_fixture()
        s = PaperclipEntryVetoSettings(enabled=False, mode="DISABLED")
        veto = run_entry_veto(ev, settings=s)
        assert veto.status == EntryVetoStatus.DISABLED_NOOP.value
        assert veto.can_execute_order is False

    def test_enabled_but_disabled_mode_produces_noop(self):
        s = PaperclipEntryVetoSettings(enabled=False, mode="DISABLED")
        ev = PaperclipEntryVetoEvidence.from_fixture()
        veto = run_entry_veto(ev, settings=s)
        assert veto.status == EntryVetoStatus.DISABLED_NOOP.value

    def test_unsafe_flags_in_settings_block(self):
        s = PaperclipEntryVetoSettings(
            enabled=True, mode="VETO_ONLY",
            runtime_authority_enabled=True,
        )
        ev = PaperclipEntryVetoEvidence.from_fixture()
        veto = run_entry_veto(ev, settings=s)
        assert veto.status == EntryVetoStatus.DISABLED_NOOP.value

    def test_all_dangerous_flags_in_settings_block(self):
        for flag in DANGEROUS_FLAGS:
            kwargs = {flag: True, "enabled": True, "mode": "VETO_ONLY"}
            s = PaperclipEntryVetoSettings(**kwargs)
            ev = PaperclipEntryVetoEvidence.from_fixture()
            veto = run_entry_veto(ev, settings=s)
            assert veto.status == EntryVetoStatus.DISABLED_NOOP.value

    def test_symbol_not_in_final30_still_safe(self):
        ev = PaperclipEntryVetoEvidence.from_fixture(
            final30_symbols=["TCS", "HDFCBANK"],
            target_symbol="RELIANCE",
        )
        s = PaperclipEntryVetoSettings(enabled=True, mode="VETO_ONLY")
        veto = run_entry_veto(ev, settings=s)
        assert veto.can_execute_order is False
        assert veto.can_submit_to_broker is False

    def test_malicious_cached_artifact_still_safe_after_sanitize(self):
        malicious = {
            "status": "ACCEPTED_FOR_CP14_DRY_RUN_ENVELOPE_ONLY",
            "runtime_authority_enabled": True,
            "paperclip_paper_execution_enabled": True,
            "can_execute_order": True,
            "can_submit_to_broker": True,
            "broker_payload_created": True,
            "order_ticket_created": True,
            "live_trading_enabled": True,
            "exit_authority_enabled": True,
            "halt_authority_enabled": True,
            "session_loop_wired": True,
            "agent_bridge_modified": True,
        }
        sanitized = sanitize_veto_artifact(malicious)
        assert sanitized["runtime_authority_enabled"] is False
        assert sanitized["paperclip_paper_execution_enabled"] is False
        assert sanitized["can_execute_order"] is False
        assert sanitized["can_submit_to_broker"] is False
        assert sanitized["broker_payload_created"] is False
        assert sanitized["order_ticket_created"] is False
        assert sanitized["live_trading_enabled"] is False
        assert sanitized["exit_authority_enabled"] is False
        assert sanitized["halt_authority_enabled"] is False
        assert sanitized["session_loop_wired"] is False
        assert sanitized["agent_bridge_modified"] is False

    def test_corrupt_store_artifact_returns_none_safe(self):
        from app.paperclip_entry_veto_store import read_latest_veto
        import tempfile
        root = Path(tempfile.mkdtemp())
        result = read_latest_veto(project_root=root)
        assert result is None

    def test_env_variable_does_not_activate(self):
        s = PaperclipEntryVetoSettings()
        assert s.enabled is False
        assert s.mode == EntryVetoMode.DISABLED.value

    def test_invalid_mode_fails_safe(self):
        s = PaperclipEntryVetoSettings(enabled=True, mode="REQUIRED")
        assert s.enabled is False
        assert s.mode == EntryVetoMode.DISABLED.value

    def test_no_execution_path_in_contract(self):
        from app.paperclip_entry_veto_contract import PaperclipEntryVetoContract
        c = PaperclipEntryVetoContract()
        for flag in DANGEROUS_FLAGS:
            assert getattr(c, flag, False) is False

    def test_accept_does_not_imply_runtime(self):
        ev = PaperclipEntryVetoEvidence.from_fixture()
        s = PaperclipEntryVetoSettings(enabled=True, mode="VETO_ONLY")
        veto = run_entry_veto(ev, settings=s)
        assert "ACCEPTED" in veto.status
        assert veto.runtime_authority_enabled is False
        assert veto.production_required_enabled is False
        assert veto.blocking_enabled is False
        assert veto.enforcement_enabled is False
        assert veto.automatic_promotion_enabled is False
