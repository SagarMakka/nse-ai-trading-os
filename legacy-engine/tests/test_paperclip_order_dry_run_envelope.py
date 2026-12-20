from __future__ import annotations

from app.paperclip_order_dry_run_envelope import (
    PaperclipOrderDryRunSettings,
    PaperclipOrderDryRunEvidence,
    PaperclipOrderDryRunEnvelope,
    OrderDryRunMode,
    OrderDryRunStatus,
    DryRunNextStep,
    DANGEROUS_FLAGS,
    run_dry_run_envelope,
    CP14_ORDER_DRY_RUN_VERSION,
    _check_guards,
    _unsafe_true_flags,
)


class TestDryRunSettings:
    def test_default_disabled(self):
        s = PaperclipOrderDryRunSettings()
        assert s.enabled is False
        assert s.mode == OrderDryRunMode.DISABLED.value

    def test_default_disabled_from_class(self):
        s = PaperclipOrderDryRunSettings.default_disabled()
        assert s.enabled is False
        assert s.mode == OrderDryRunMode.DISABLED.value

    def test_dry_run_enabled(self):
        s = PaperclipOrderDryRunSettings(enabled=True, mode="DRY_RUN_ENVELOPE_ONLY")
        assert s.enabled is True
        assert s.is_dry_run_envelope_only() is True

    def test_invalid_mode_falls_back_to_disabled(self):
        s = PaperclipOrderDryRunSettings(enabled=True, mode="REQUIRED")
        assert s.enabled is False
        assert s.mode == OrderDryRunMode.DISABLED.value

    def test_validate_clean(self):
        s = PaperclipOrderDryRunSettings(enabled=True, mode="DRY_RUN_ENVELOPE_ONLY")
        assert s.validate() == []

    def test_validate_unsafe_flag(self):
        s = PaperclipOrderDryRunSettings(
            enabled=True, mode="DRY_RUN_ENVELOPE_ONLY",
            runtime_authority_enabled=True,
        )
        blockers = s.validate()
        assert "unsafe_flag:runtime_authority_enabled" in blockers

    def test_validate_all_dangerous_flags(self):
        for flag in DANGEROUS_FLAGS:
            kwargs = {flag: True, "enabled": True, "mode": "DRY_RUN_ENVELOPE_ONLY"}
            s = PaperclipOrderDryRunSettings(**kwargs)
            blockers = s.validate()
            assert f"unsafe_flag:{flag}" in blockers

    def test_to_dict_all_false(self):
        s = PaperclipOrderDryRunSettings()
        d = s.to_dict()
        assert d["runtime_authority_enabled"] is False
        assert d["dry_run_order_envelope_enabled"] is False

    def test_to_dict_dry_run_true(self):
        s = PaperclipOrderDryRunSettings(enabled=True, mode="DRY_RUN_ENVELOPE_ONLY")
        d = s.to_dict()
        assert d["dry_run_order_envelope_enabled"] is True
        assert d["runtime_authority_enabled"] is False

    def test_disabled_from_settings(self):
        s = PaperclipOrderDryRunSettings()
        assert s.is_disabled() is True

    def test_dry_run_not_disabled(self):
        s = PaperclipOrderDryRunSettings(enabled=True, mode="DRY_RUN_ENVELOPE_ONLY")
        assert s.is_disabled() is False


class TestDryRunEvidence:
    def test_fixture_creates_valid_evidence(self):
        ev = PaperclipOrderDryRunEvidence.from_fixture()
        assert ev.cp13_veto is not None
        assert ev.cp13_contract is not None
        assert ev.cp13_package is not None
        assert ev.has_cp13_veto is True

    def test_has_cp13_veto_missing_veto(self):
        ev = PaperclipOrderDryRunEvidence(
            cp13_status="NO_REPORT",
            cp13_accepted=False,
        )
        assert ev.has_cp13_veto is False

    def test_has_sufficient_preconditions_no_report(self):
        ev = PaperclipOrderDryRunEvidence.from_fixture(cp13_status="NO_REPORT")
        assert ev.has_sufficient_preconditions() is False

    def test_has_sufficient_preconditions_missing_evidence(self):
        ev = PaperclipOrderDryRunEvidence.from_fixture(
            missing_required_evidence=["cp13_veto"]
        )
        assert ev.has_sufficient_preconditions() is False

    def test_has_cp13_rejection(self):
        ev = PaperclipOrderDryRunEvidence.from_fixture(cp13_status="REJECTED_BY_PYTHON_VETO")
        assert ev.has_cp13_rejection() is True

    def test_has_cp13_unsafe_flags(self):
        ev = PaperclipOrderDryRunEvidence.from_fixture(
            unsafe_flags=["cp13_unsafe_flag:runtime_authority_enabled"]
        )
        assert ev.has_cp13_unsafe_flags() is True

    def test_valid_final30(self):
        ev = PaperclipOrderDryRunEvidence.from_fixture()
        valid, reason = ev.has_valid_final30()
        assert valid is True

    def test_empty_final30(self):
        ev = PaperclipOrderDryRunEvidence.from_fixture(final30_symbols=[], target_symbol="")
        valid, reason = ev.has_valid_final30()
        assert valid is False
        assert reason == "empty_final30"

    def test_symbol_not_in_final30(self):
        ev = PaperclipOrderDryRunEvidence.from_fixture(
            final30_symbols=["TCS", "HDFCBANK"],
            target_symbol="RELIANCE",
        )
        valid, reason = ev.has_valid_final30()
        assert valid is False
        assert reason == "symbol_not_in_final30"

    def test_valid_fact_packet(self):
        ev = PaperclipOrderDryRunEvidence.from_fixture()
        valid, reason = ev.has_valid_fact_packet()
        assert valid is True

    def test_missing_fact_packet_hash(self):
        ev = PaperclipOrderDryRunEvidence.from_fixture(fact_packet_hash="")
        valid, reason = ev.has_valid_fact_packet()
        assert valid is False

    def test_missing_session_id_via_fact_packet(self):
        ev = PaperclipOrderDryRunEvidence.from_fixture(session_id="")
        valid, reason = ev.has_valid_fact_packet()
        assert valid is False

    def test_fact_hash_mismatch(self):
        ev = PaperclipOrderDryRunEvidence.from_fixture(
            final30_hash="abc", fact_packet_hash="xyz",
        )
        valid, reason = ev.has_valid_fact_packet()
        assert valid is False
        assert reason == "fact_packet_hash_mismatch"

    def test_valid_signed_verdict(self):
        ev = PaperclipOrderDryRunEvidence.from_fixture()
        valid, reason = ev.has_valid_signed_verdict()
        assert valid is True

    def test_missing_signed_verdict_id(self):
        ev = PaperclipOrderDryRunEvidence.from_fixture(signed_verdict_id="")
        valid, reason = ev.has_valid_signed_verdict()
        assert valid is False

    def test_legacy_41_safe(self):
        ev = PaperclipOrderDryRunEvidence.from_fixture()
        assert ev.is_legacy_41_safe() is True

    def test_to_dict_keys(self):
        ev = PaperclipOrderDryRunEvidence.from_fixture()
        d = ev.to_dict()
        assert "evidence_id" in d
        assert "cp13_status" in d
        assert "legacy_41_status" in d


class TestCheckGuards:
    def test_none_veto_no_blockers(self):
        blockers, flags = _check_guards(None)
        assert blockers == []
        assert flags == []

    def test_clean_veto_no_blockers(self):
        veto = {
            "broker_payload_created": False,
            "broker_payload_allowed": False,
            "broker_payload_submittable": False,
            "broker_payload_schema_present": False,
            "broker_route_present": False,
            "broker_method_present": False,
            "paper_broker_called": False,
            "order_ticket_created": False,
            "order_ticket_allowed": False,
            "order_ticket_submittable": False,
            "executable_quantity_present": False,
            "executable_price_present": False,
            "order_type_present": False,
        }
        blockers, flags = _check_guards(veto)
        assert blockers == []
        assert flags == []

    def test_broker_payload_created_blocked(self):
        veto = {"broker_payload_created": True}
        blockers, flags = _check_guards(veto)
        assert "broker_payload_guard:broker_payload_created" in blockers
        assert "broker_payload_created" in flags

    def test_order_ticket_created_blocked(self):
        veto = {"order_ticket_created": True}
        blockers, flags = _check_guards(veto)
        assert "order_ticket_guard:order_ticket_created" in blockers
        assert "order_ticket_created" in flags

    def test_paper_broker_called_blocked(self):
        veto = {"paper_broker_called": True}
        blockers, flags = _check_guards(veto)
        assert "broker_payload_guard:paper_broker_called" in blockers

    def test_executable_quantity_blocked(self):
        veto = {"executable_quantity_present": True}
        blockers, flags = _check_guards(veto)
        assert "order_ticket_guard:executable_quantity_present" in blockers

    def test_executable_price_blocked(self):
        veto = {"executable_price_present": True}
        blockers, flags = _check_guards(veto)
        assert "order_ticket_guard:executable_price_present" in blockers

    def test_order_type_blocked(self):
        veto = {"order_type_present": True}
        blockers, flags = _check_guards(veto)
        assert "order_ticket_guard:order_type_present" in blockers

    def test_all_broker_guard_keys(self):
        broker_guard_keys = [
            "broker_payload_created", "broker_payload_allowed",
            "broker_payload_submittable", "broker_payload_schema_present",
            "broker_route_present", "broker_method_present",
            "paper_broker_called",
        ]
        for key in broker_guard_keys:
            veto = {key: True}
            blockers, _ = _check_guards(veto)
            assert f"broker_payload_guard:{key}" in blockers

    def test_all_ticket_guard_keys(self):
        ticket_guard_keys = [
            "order_ticket_created", "order_ticket_allowed",
            "order_ticket_submittable", "executable_quantity_present",
            "executable_price_present", "order_type_present",
        ]
        for key in ticket_guard_keys:
            veto = {key: True}
            blockers, _ = _check_guards(veto)
            assert f"order_ticket_guard:{key}" in blockers


class TestUnsafeTrueFlags:
    def test_empty_dict(self):
        assert _unsafe_true_flags({}) == set()

    def test_no_dangerous_flags(self):
        assert _unsafe_true_flags({"safe": True}) == set()

    def test_single_dangerous_flag(self):
        result = _unsafe_true_flags({"can_execute_order": True})
        assert result == {"can_execute_order"}

    def test_nested_dangerous_flag(self):
        result = _unsafe_true_flags({"level1": {"can_execute_order": True}})
        assert result == {"can_execute_order"}

    def test_list_of_dicts(self):
        result = _unsafe_true_flags([{"can_execute_order": True}])
        assert result == {"can_execute_order"}

    def test_false_not_included(self):
        result = _unsafe_true_flags({"can_execute_order": False})
        assert result == set()

    def test_multiple_dangerous_flags(self):
        result = _unsafe_true_flags({
            "can_execute_order": True,
            "can_submit_to_broker": True,
        })
        assert result == {"can_execute_order", "can_submit_to_broker"}

    def test_non_bool_true(self):
        result = _unsafe_true_flags({"can_execute_order": 1})
        assert result == {"can_execute_order"}

    def test_ignores_non_dangerous_true(self):
        result = _unsafe_true_flags({"safe_key": True})
        assert result == set()


class TestDryRunRun:
    def test_disabled_settings_returns_noop(self):
        ev = PaperclipOrderDryRunEvidence.from_fixture()
        s = PaperclipOrderDryRunSettings()
        envelope = run_dry_run_envelope(ev, settings=s)
        assert envelope.status == OrderDryRunStatus.DISABLED_NOOP.value
        assert envelope.recommended_next_step == DryRunNextStep.KEEP_OBSERVING.value

    def test_dry_run_accepts_clean_evidence(self):
        ev = PaperclipOrderDryRunEvidence.from_fixture()
        s = PaperclipOrderDryRunSettings(enabled=True, mode="DRY_RUN_ENVELOPE_ONLY")
        envelope = run_dry_run_envelope(ev, settings=s)
        assert envelope.status == OrderDryRunStatus.DRY_RUN_ENVELOPE_READY_FOR_CP15_DESIGN_ONLY.value
        assert envelope.recommended_next_step == DryRunNextStep.REQUEST_CP15_DEFAULT_DISABLED_BRIDGE_DESIGN.value

    def test_missing_cp13_veto(self):
        ev = PaperclipOrderDryRunEvidence.from_fixture(cp13_status="NO_REPORT")
        s = PaperclipOrderDryRunSettings(enabled=True, mode="DRY_RUN_ENVELOPE_ONLY")
        envelope = run_dry_run_envelope(ev, settings=s)
        assert envelope.status == OrderDryRunStatus.INSUFFICIENT_PRECONDITIONS.value

    def test_missing_cp13_contract(self):
        ev = PaperclipOrderDryRunEvidence(
            cp13_status="NO_REPORT", cp13_accepted=False,
            cp13_contract=None, cp13_package=None,
        )
        s = PaperclipOrderDryRunSettings(enabled=True, mode="DRY_RUN_ENVELOPE_ONLY")
        envelope = run_dry_run_envelope(ev, settings=s)
        assert envelope.status == OrderDryRunStatus.INSUFFICIENT_PRECONDITIONS.value

    def test_missing_cp13_package(self):
        ev = PaperclipOrderDryRunEvidence(
            cp13_status="NO_REPORT", cp13_accepted=False,
            cp13_veto=None, cp13_contract=None, cp13_package=None,
        )
        s = PaperclipOrderDryRunSettings(enabled=True, mode="DRY_RUN_ENVELOPE_ONLY")
        envelope = run_dry_run_envelope(ev, settings=s)
        assert envelope.status == OrderDryRunStatus.INSUFFICIENT_PRECONDITIONS.value

    def test_malformed_cp13_evidence(self):
        ev = PaperclipOrderDryRunEvidence.from_fixture(cp13_veto="malformed")
        s = PaperclipOrderDryRunSettings(enabled=True, mode="DRY_RUN_ENVELOPE_ONLY")
        envelope = run_dry_run_envelope(ev, settings=s)
        assert envelope.status == OrderDryRunStatus.BLOCKED_BY_INVALID_EVIDENCE.value

    def test_blocked_by_final30(self):
        ev = PaperclipOrderDryRunEvidence.from_fixture(
            final30_symbols=[], target_symbol="",
        )
        s = PaperclipOrderDryRunSettings(enabled=True, mode="DRY_RUN_ENVELOPE_ONLY")
        envelope = run_dry_run_envelope(ev, settings=s)
        assert envelope.status == OrderDryRunStatus.BLOCKED_BY_FINAL30.value

    def test_blocked_by_fact_packet(self):
        ev = PaperclipOrderDryRunEvidence.from_fixture(fact_packet_hash="")
        s = PaperclipOrderDryRunSettings(enabled=True, mode="DRY_RUN_ENVELOPE_ONLY")
        envelope = run_dry_run_envelope(ev, settings=s)
        assert envelope.status == OrderDryRunStatus.BLOCKED_BY_FACT_PACKET.value

    def test_blocked_by_signed_verdict(self):
        ev = PaperclipOrderDryRunEvidence.from_fixture(signed_verdict_id="")
        s = PaperclipOrderDryRunSettings(enabled=True, mode="DRY_RUN_ENVELOPE_ONLY")
        envelope = run_dry_run_envelope(ev, settings=s)
        assert envelope.status == OrderDryRunStatus.BLOCKED_BY_SIGNED_VERDICT.value

    def test_blocked_by_safety_unsafe_flags(self):
        ev = PaperclipOrderDryRunEvidence.from_fixture(
            unsafe_flags=["cp13_unsafe_flag:runtime_authority_enabled"],
        )
        s = PaperclipOrderDryRunSettings(enabled=True, mode="DRY_RUN_ENVELOPE_ONLY")
        envelope = run_dry_run_envelope(ev, settings=s)
        assert envelope.status == OrderDryRunStatus.BLOCKED_BY_SAFETY.value

    def test_unsafe_settings_block(self):
        s = PaperclipOrderDryRunSettings(
            enabled=True, mode="DRY_RUN_ENVELOPE_ONLY",
            runtime_authority_enabled=True,
        )
        ev = PaperclipOrderDryRunEvidence.from_fixture()
        envelope = run_dry_run_envelope(ev, settings=s)
        assert envelope.status == OrderDryRunStatus.DISABLED_NOOP.value

    def test_all_dangerous_flags_settings_block(self):
        for flag in DANGEROUS_FLAGS:
            kwargs = {flag: True, "enabled": True, "mode": "DRY_RUN_ENVELOPE_ONLY"}
            s = PaperclipOrderDryRunSettings(**kwargs)
            ev = PaperclipOrderDryRunEvidence.from_fixture()
            envelope = run_dry_run_envelope(ev, settings=s)
            assert envelope.status == OrderDryRunStatus.DISABLED_NOOP.value

    def test_cp13_rejected_blocks(self):
        ev = PaperclipOrderDryRunEvidence.from_fixture(cp13_status="REJECTED_BY_PYTHON_VETO")
        s = PaperclipOrderDryRunSettings(enabled=True, mode="DRY_RUN_ENVELOPE_ONLY")
        envelope = run_dry_run_envelope(ev, settings=s)
        assert envelope.status == OrderDryRunStatus.BLOCKED_BY_CP13.value

    def test_broker_payload_safety_blocks(self):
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
            "final30_hash": "abc123def456",
            "fact_packet_hash": "abc123def456",
            "session_id": "session-test-001",
            "signed_verdict_id": "verdict-test-001",
            "signed_verdict_hash": "verdict-hash-001",
            "broker_payload_created": True,
            "broker_payload_allowed": False,
            "order_ticket_created": False,
            "paper_broker_called": False,
        }
        con = {"contract_id": "c1", "scope": "PYTHON_ENTRY_VETO_ONLY"}
        pkg = {"veto": veto, "contract": con}
        ev = PaperclipOrderDryRunEvidence.from_fixture(
            cp13_veto=veto, cp13_contract=con, cp13_package=pkg,
        )
        s = PaperclipOrderDryRunSettings(enabled=True, mode="DRY_RUN_ENVELOPE_ONLY")
        envelope = run_dry_run_envelope(ev, settings=s)
        # broker_payload_created is in DANGEROUS_FLAGS, caught by _unsafe_true_flags first
        assert envelope.status == OrderDryRunStatus.BLOCKED_BY_SAFETY.value

    def test_order_ticket_safety_blocks(self):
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
            "final30_hash": "abc123def456",
            "fact_packet_hash": "abc123def456",
            "session_id": "session-test-001",
            "signed_verdict_id": "verdict-test-001",
            "signed_verdict_hash": "verdict-hash-001",
            "order_ticket_created": True,
            "broker_payload_created": False,
            "paper_broker_called": False,
        }
        con = {"contract_id": "c1", "scope": "PYTHON_ENTRY_VETO_ONLY"}
        pkg = {"veto": veto, "contract": con}
        ev = PaperclipOrderDryRunEvidence.from_fixture(
            cp13_veto=veto, cp13_contract=con, cp13_package=pkg,
        )
        s = PaperclipOrderDryRunSettings(enabled=True, mode="DRY_RUN_ENVELOPE_ONLY")
        envelope = run_dry_run_envelope(ev, settings=s)
        # order_ticket_created is in DANGEROUS_FLAGS, caught by _unsafe_true_flags first
        assert envelope.status == OrderDryRunStatus.BLOCKED_BY_SAFETY.value


class TestEnvelopeDataclass:
    def test_default_safety(self):
        e = PaperclipOrderDryRunEnvelope()
        assert e.dry_run_envelope_only is True
        assert e.non_executing is True
        assert e.non_submittable is True
        assert e.broker_payload_forbidden is True
        assert e.order_ticket_forbidden is True
        assert e.can_execute_order is False
        assert e.can_submit_to_broker is False

    def test_force_safety_flags(self):
        e = PaperclipOrderDryRunEnvelope()
        e._force_safety_flags()
        assert e.dry_run_envelope_only is True
        assert e.non_executing is True
        for flag in DANGEROUS_FLAGS:
            assert getattr(e, flag, False) is False

    def test_to_dict_all_false(self):
        e = PaperclipOrderDryRunEnvelope()
        d = e.to_dict()
        assert d["dry_run_envelope_only"] is True
        assert d["non_executing"] is True
        assert d["non_submittable"] is True
        assert d["broker_payload_forbidden"] is True
        assert d["order_ticket_forbidden"] is True
        assert d["dry_run_order_envelope_enabled"] is False
        for flag in DANGEROUS_FLAGS:
            assert d.get(flag, False) is False

    def test_to_dict_version_present(self):
        e = PaperclipOrderDryRunEnvelope()
        d = e.to_dict()
        assert d["version"] == CP14_ORDER_DRY_RUN_VERSION

    def test_default_status_disabled(self):
        e = PaperclipOrderDryRunEnvelope()
        assert e.status == OrderDryRunStatus.DISABLED_NOOP.value

    def test_default_next_step(self):
        e = PaperclipOrderDryRunEnvelope()
        assert e.recommended_next_step == DryRunNextStep.KEEP_OBSERVING.value

    def test_post_init_forces_safety(self):
        e = PaperclipOrderDryRunEnvelope(
            dry_run_envelope_only=False,
            can_execute_order=True,
        )
        assert e.dry_run_envelope_only is True
        assert e.can_execute_order is False

    def test_to_dict_forces_safety(self):
        e = PaperclipOrderDryRunEnvelope(
            broker_payload_created=True,
            order_ticket_created=True,
        )
        d = e.to_dict()
        assert d["broker_payload_created"] is False
        assert d["order_ticket_created"] is False
