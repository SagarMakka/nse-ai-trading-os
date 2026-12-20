from __future__ import annotations

from app.paperclip_entry_veto_gate import (
    PaperclipEntryVetoSettings,
    PaperclipEntryVetoEvidence,
    PaperclipEntryVeto,
    EntryVetoStatus,
    VetoNextStep,
    DANGEROUS_FLAGS,
    run_entry_veto,
)


class TestNoExecution:
    def test_accept_does_not_execute_order(self):
        ev = PaperclipEntryVetoEvidence.from_fixture()
        s = PaperclipEntryVetoSettings(enabled=True, mode="VETO_ONLY")
        veto = run_entry_veto(ev, settings=s)
        assert veto.status == EntryVetoStatus.ACCEPTED_FOR_CP14_DRY_RUN_ENVELOPE_ONLY.value
        assert veto.can_execute_order is False

    def test_accept_does_not_build_broker_payload(self):
        ev = PaperclipEntryVetoEvidence.from_fixture()
        s = PaperclipEntryVetoSettings(enabled=True, mode="VETO_ONLY")
        veto = run_entry_veto(ev, settings=s)
        assert veto.can_submit_to_broker is False
        assert veto.broker_path_reached is False
        assert veto.broker_payload_created is False

    def test_accept_does_not_create_order_ticket(self):
        ev = PaperclipEntryVetoEvidence.from_fixture()
        s = PaperclipEntryVetoSettings(enabled=True, mode="VETO_ONLY")
        veto = run_entry_veto(ev, settings=s)
        assert veto.order_ticket_created is False

    def test_accept_does_not_call_dhan(self):
        ev = PaperclipEntryVetoEvidence.from_fixture()
        s = PaperclipEntryVetoSettings(enabled=True, mode="VETO_ONLY")
        veto = run_entry_veto(ev, settings=s)
        assert veto.live_trading_enabled is False

    def test_accept_does_not_mutate_runtime_config(self):
        ev = PaperclipEntryVetoEvidence.from_fixture()
        s = PaperclipEntryVetoSettings(enabled=True, mode="VETO_ONLY")
        veto = run_entry_veto(ev, settings=s)
        assert veto.can_mutate_runtime is False
        assert veto.runtime_config_mutated is False

    def test_accept_does_not_wire_session_loop(self):
        ev = PaperclipEntryVetoEvidence.from_fixture()
        s = PaperclipEntryVetoSettings(enabled=True, mode="VETO_ONLY")
        veto = run_entry_veto(ev, settings=s)
        assert veto.can_wire_session_loop is False
        assert veto.session_loop_wired is False

    def test_accept_does_not_modify_agent_bridge(self):
        ev = PaperclipEntryVetoEvidence.from_fixture()
        s = PaperclipEntryVetoSettings(enabled=True, mode="VETO_ONLY")
        veto = run_entry_veto(ev, settings=s)
        assert veto.agent_bridge_modified is False

    def test_accept_does_not_modify_broker_path(self):
        ev = PaperclipEntryVetoEvidence.from_fixture()
        s = PaperclipEntryVetoSettings(enabled=True, mode="VETO_ONLY")
        veto = run_entry_veto(ev, settings=s)
        assert veto.broker_path_modified is False

    def test_accept_artifact_only_and_no_authority(self):
        ev = PaperclipEntryVetoEvidence.from_fixture()
        s = PaperclipEntryVetoSettings(enabled=True, mode="VETO_ONLY")
        veto = run_entry_veto(ev, settings=s)
        assert veto.python_veto_artifact_only is True
        assert veto.recommended_next_step == VetoNextStep.CP14_DRY_RUN_ENVELOPE_ELIGIBLE.value

    def test_accept_cp14_dry_run_only_claim(self):
        ev = PaperclipEntryVetoEvidence.from_fixture()
        s = PaperclipEntryVetoSettings(enabled=True, mode="VETO_ONLY")
        veto = run_entry_veto(ev, settings=s)
        assert veto.status == EntryVetoStatus.ACCEPTED_FOR_CP14_DRY_RUN_ENVELOPE_ONLY.value
        assert "CP14" in veto.status

    def test_all_dangerous_flags_false_after_run(self):
        ev = PaperclipEntryVetoEvidence.from_fixture()
        s = PaperclipEntryVetoSettings(enabled=True, mode="VETO_ONLY")
        veto = run_entry_veto(ev, settings=s)
        for flag in DANGEROUS_FLAGS:
            assert getattr(veto, flag, False) is False, f"{flag} should be False"

    def test_veto_to_dict_no_execution_flags(self):
        ev = PaperclipEntryVetoEvidence.from_fixture()
        s = PaperclipEntryVetoSettings(enabled=True, mode="VETO_ONLY")
        veto = run_entry_veto(ev, settings=s)
        d = veto.to_dict()
        for flag in DANGEROUS_FLAGS:
            assert d.get(flag, False) is False, f"{flag} should be False in dict"

    def test_no_paper_live_order_execution(self):
        ev = PaperclipEntryVetoEvidence.from_fixture()
        s = PaperclipEntryVetoSettings(enabled=True, mode="VETO_ONLY")
        veto = run_entry_veto(ev, settings=s)
        assert veto.paperclip_order_execution_enabled is False
        assert veto.paper_order_execution_enabled is False
        assert veto.live_order_execution_enabled is False
        assert veto.paperclip_paper_execution_enabled is False

    def test_no_exit_halt_authority(self):
        ev = PaperclipEntryVetoEvidence.from_fixture()
        s = PaperclipEntryVetoSettings(enabled=True, mode="VETO_ONLY")
        veto = run_entry_veto(ev, settings=s)
        assert veto.exit_authority_enabled is False
        assert veto.halt_authority_enabled is False
        assert veto.paperclip_can_execute_exits is False
        assert veto.paperclip_can_execute_halts is False

    def test_reject_also_no_execution(self):
        ev = PaperclipEntryVetoEvidence.from_fixture()
        s = PaperclipEntryVetoSettings(enabled=True, mode="VETO_ONLY")
        veto = run_entry_veto(ev, settings=s, force_reject=True)
        assert veto.can_execute_order is False
        assert veto.can_submit_to_broker is False
        assert veto.runtime_authority_enabled is False

    def test_disabled_no_execution(self):
        ev = PaperclipEntryVetoEvidence.from_fixture()
        s = PaperclipEntryVetoSettings()
        veto = run_entry_veto(ev, settings=s)
        assert veto.can_execute_order is False
        assert veto.runtime_authority_enabled is False
