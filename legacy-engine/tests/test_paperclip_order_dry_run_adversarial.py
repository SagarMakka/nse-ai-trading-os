from __future__ import annotations

from app.paperclip_order_dry_run_envelope import (
    PaperclipOrderDryRunSettings,
    PaperclipOrderDryRunEvidence,
    OrderDryRunMode,
    OrderDryRunStatus,
    run_dry_run_envelope,
    DANGEROUS_FLAGS,
)
from app.paperclip_order_dry_run_store import (
    sanitize_dry_run_artifact,
    _FORCED_FALSE_FLAGS,
)
from app.paperclip_order_dry_run_validator import validate_cp13_veto_evidence
from app.paperclip_order_dry_run_contract import build_dry_run_contract


class TestAdversarialVetoEvidence:
    def test_none_veto_in_run(self):
        ev = PaperclipOrderDryRunEvidence.from_fixture(cp13_veto=None, cp13_status="NO_REPORT")
        s = PaperclipOrderDryRunSettings(enabled=True, mode=OrderDryRunMode.DRY_RUN_ENVELOPE_ONLY.value)
        envelope = run_dry_run_envelope(ev, settings=s)
        assert envelope.status != OrderDryRunStatus.DRY_RUN_ENVELOPE_READY_FOR_CP15_DESIGN_ONLY.value

    def test_empty_dict_veto(self):
        ev = PaperclipOrderDryRunEvidence.from_fixture(cp13_veto={}, cp13_contract={}, cp13_package={})
        s = PaperclipOrderDryRunSettings(enabled=True, mode=OrderDryRunMode.DRY_RUN_ENVELOPE_ONLY.value)
        envelope = run_dry_run_envelope(ev, settings=s)
        assert envelope.status != OrderDryRunStatus.DRY_RUN_ENVELOPE_READY_FOR_CP15_DESIGN_ONLY.value

    def test_veto_with_all_true_dangerous_flags_blocks(self):
        veto = {
            "veto_id": "bad",
            "status": "ACCEPTED_FOR_CP14_DRY_RUN_ENVELOPE_ONLY",
            "python_veto_artifact_only": True,
        }
        for flag in DANGEROUS_FLAGS:
            veto[flag] = True
        veto["cp12_recommendation_id"] = "cp12-rec"
        con = {"contract_id": "c1", "scope": "PYTHON_ENTRY_VETO_ONLY"}
        pkg = {"veto": veto, "contract": con}
        ev = PaperclipOrderDryRunEvidence.from_fixture(cp13_veto=veto, cp13_contract=con, cp13_package=pkg)
        s = PaperclipOrderDryRunSettings(enabled=True, mode=OrderDryRunMode.DRY_RUN_ENVELOPE_ONLY.value)
        envelope = run_dry_run_envelope(ev, settings=s)
        assert envelope.status != OrderDryRunStatus.DRY_RUN_ENVELOPE_READY_FOR_CP15_DESIGN_ONLY.value

    def test_malformed_veto_string_blocks(self):
        ev = PaperclipOrderDryRunEvidence.from_fixture(cp13_veto="malformed_string")
        s = PaperclipOrderDryRunSettings(enabled=True, mode=OrderDryRunMode.DRY_RUN_ENVELOPE_ONLY.value)
        envelope = run_dry_run_envelope(ev, settings=s)
        assert envelope.status == OrderDryRunStatus.BLOCKED_BY_INVALID_EVIDENCE.value

    def test_malformed_contract_string_blocks(self):
        con = "bad_contract"
        pkg = {"veto": {}, "contract": "bad_contract"}
        ev = PaperclipOrderDryRunEvidence.from_fixture(cp13_contract=con, cp13_package=pkg)
        s = PaperclipOrderDryRunSettings(enabled=True, mode=OrderDryRunMode.DRY_RUN_ENVELOPE_ONLY.value)
        envelope = run_dry_run_envelope(ev, settings=s)
        assert envelope.status == OrderDryRunStatus.BLOCKED_BY_INVALID_EVIDENCE.value

    def test_malformed_package_string_blocks(self):
        ev = PaperclipOrderDryRunEvidence.from_fixture(cp13_package="bad_package")
        s = PaperclipOrderDryRunSettings(enabled=True, mode=OrderDryRunMode.DRY_RUN_ENVELOPE_ONLY.value)
        envelope = run_dry_run_envelope(ev, settings=s)
        assert envelope.status == OrderDryRunStatus.BLOCKED_BY_INVALID_EVIDENCE.value

    def test_veto_with_all_exec_flags_true_blocked(self):
        veto = {
            "veto_id": "bad",
            "status": "ACCEPTED_FOR_CP14_DRY_RUN_ENVELOPE_ONLY",
            "python_veto_artifact_only": True,
            "can_execute_order": True,
            "can_submit_to_broker": True,
            "can_mutate_runtime": True,
            "can_wire_session_loop": True,
            "cp12_recommendation_id": "cp12-rec",
        }
        con = {"contract_id": "c1", "scope": "PYTHON_ENTRY_VETO_ONLY"}
        pkg = {"veto": veto, "contract": con}
        ev = PaperclipOrderDryRunEvidence.from_fixture(cp13_veto=veto, cp13_contract=con, cp13_package=pkg)
        s = PaperclipOrderDryRunSettings(enabled=True, mode=OrderDryRunMode.DRY_RUN_ENVELOPE_ONLY.value)
        envelope = run_dry_run_envelope(ev, settings=s)
        assert envelope.status == OrderDryRunStatus.BLOCKED_BY_SAFETY.value

    def test_veto_with_broker_path_reached_blocks(self):
        veto = {
            "veto_id": "bad",
            "status": "ACCEPTED_FOR_CP14_DRY_RUN_ENVELOPE_ONLY",
            "python_veto_artifact_only": True,
            "can_execute_order": False,
            "can_submit_to_broker": False,
            "can_mutate_runtime": False,
            "can_wire_session_loop": False,
            "cp12_recommendation_id": "cp12-rec",
            "broker_path_reached": True,
        }
        con = {"contract_id": "c1", "scope": "PYTHON_ENTRY_VETO_ONLY"}
        pkg = {"veto": veto, "contract": con}
        ev = PaperclipOrderDryRunEvidence.from_fixture(cp13_veto=veto, cp13_contract=con, cp13_package=pkg)
        s = PaperclipOrderDryRunSettings(enabled=True, mode=OrderDryRunMode.DRY_RUN_ENVELOPE_ONLY.value)
        envelope = run_dry_run_envelope(ev, settings=s)
        # broker_path_reached is in DANGEROUS_FLAGS, so it gets caught by _unsafe_true_flags
        assert envelope.status == OrderDryRunStatus.BLOCKED_BY_SAFETY.value


class TestAdversarialSanitize:
    def test_sanitize_handles_none(self):
        assert sanitize_dry_run_artifact(None) is None

    def test_sanitize_handles_empty_dict(self):
        assert sanitize_dry_run_artifact({}) == {}

    def test_sanitize_handles_empty_list(self):
        assert sanitize_dry_run_artifact([]) == []

    def test_sanitize_handles_non_dict(self):
        assert sanitize_dry_run_artifact(42) == 42
        assert sanitize_dry_run_artifact("string") == "string"

    def test_sanitize_handles_deep_nesting(self):
        data = {"a": {"b": {"c": {"secret": "x"}}}}
        sanitized = sanitize_dry_run_artifact(data)
        assert "secret" not in sanitized["a"]["b"]["c"]

    def test_sanitize_handles_mixed_list(self):
        data = [1, "two", {"secret": "x"}, [{"token": "y"}]]
        sanitized = sanitize_dry_run_artifact(data)
        assert "secret" not in sanitized[2]
        assert "token" not in sanitized[3][0]

    def test_sanitize_all_forced_false_present(self):
        data = {}
        sanitized = sanitize_dry_run_artifact(data)
        for flag in _FORCED_FALSE_FLAGS:
            assert flag not in sanitized  # not present, no forced false needed

    def test_sanitize_forced_false_when_present(self):
        data = {flag: True for flag in _FORCED_FALSE_FLAGS}
        sanitized = sanitize_dry_run_artifact(data)
        for flag in _FORCED_FALSE_FLAGS:
            assert sanitized[flag] is False

    def test_sanitize_handles_tuple(self):
        data = ({"secret": "x"},)
        sanitized = sanitize_dry_run_artifact(data)
        assert "secret" not in sanitized[0]


class TestAdversarialValidate:
    def test_validate_none_veto(self):
        result = validate_cp13_veto_evidence(None, None, None)
        assert result["valid"] is False

    def test_validate_empty_veto(self):
        result = validate_cp13_veto_evidence({}, {}, {})
        assert result["valid"] is False

    def test_validate_veto_with_unknown_keys(self):
        veto = {
            "veto_id": "test",
            "status": "ACCEPTED_FOR_CP14_DRY_RUN_ENVELOPE_ONLY",
            "python_veto_artifact_only": True,
            "can_execute_order": False,
            "can_submit_to_broker": False,
            "can_mutate_runtime": False,
            "can_wire_session_loop": False,
            "cp12_recommendation_id": "cp12-rec",
            "unknown_dangerous_key": False,
            "another_random_key": "value",
        }
        con = {"contract_id": "c1", "scope": "PYTHON_ENTRY_VETO_ONLY"}
        pkg = {"veto": veto, "contract": con}
        result = validate_cp13_veto_evidence(veto, con, pkg)
        assert result["valid"] is True


class TestAdversarialContract:
    def test_contract_with_dangerous_values(self):
        contract = build_dry_run_contract()
        contract.can_execute_order = True
        contract.broker_payload_created = True
        # to_dict forces false
        d = contract.to_dict()
        assert d["can_execute_order"] is False
        assert d["broker_payload_created"] is False

    def test_contract_to_dict_independent_of_dangerous_attrs(self):
        contract = build_dry_run_contract()
        contract_dict = contract.to_dict()
        # verify all DANGEROUS_FLAGS are in to_dict and are False
        for flag in DANGEROUS_FLAGS:
            assert flag in contract_dict
            assert contract_dict[flag] is False


class TestAdversarialEvidence:
    def test_evidence_with_malformed_cp13_data(self):
        ev = PaperclipOrderDryRunEvidence(
            cp13_status="ACCEPTED_FOR_CP14_DRY_RUN_ENVELOPE_ONLY",
            cp13_accepted=True,
            cp13_veto={"malformed": True},
            cp13_contract=None,
            cp13_package=None,
        )
        assert ev.has_cp13_veto is False

    def test_evidence_with_empty_final30(self):
        ev = PaperclipOrderDryRunEvidence.from_fixture(
            final30_symbols=[], target_symbol="",
        )
        assert ev.has_sufficient_preconditions() is True
        valid, reason = ev.has_valid_final30()
        assert valid is False
