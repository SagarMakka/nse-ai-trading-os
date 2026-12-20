from __future__ import annotations

from app.paperclip_entry_veto_contract import (
    PaperclipEntryVetoContract,
    build_veto_contract,
    NON_EXECUTION_STATEMENT,
    ALLOWED_CAPABILITY,
    EXPLICITLY_DISALLOWED,
    REQUIRED_PRECONDITIONS,
    OUTPUT_BOUNDARY,
    DANGEROUS_FLAGS,
)


class TestVetoContract:
    def test_scope_is_veto_only(self):
        c = PaperclipEntryVetoContract()
        assert c.scope == "PYTHON_ENTRY_VETO_ONLY"

    def test_allowed_capability_no_execution(self):
        for cap in ALLOWED_CAPABILITY:
            assert "EXECUTE" not in cap
            assert "ORDER" not in cap
            assert "BROKER" not in cap
            assert "PAYLOAD" not in cap
            assert "TICKET" not in cap

    def test_explicitly_disallowed_includes_execution(self):
        assert "PLACE_PAPER_ORDER" in EXPLICITLY_DISALLOWED
        assert "PLACE_LIVE_ORDER" in EXPLICITLY_DISALLOWED
        assert "CALL_BROKER" in EXPLICITLY_DISALLOWED
        assert "CALL_DHAN" in EXPLICITLY_DISALLOWED
        assert "MODIFY_AGENT_BRIDGE" in EXPLICITLY_DISALLOWED
        assert "MODIFY_BROKER_PATH" in EXPLICITLY_DISALLOWED
        assert "ENABLE_REQUIRED" in EXPLICITLY_DISALLOWED
        assert "ENABLE_BLOCKING" in EXPLICITLY_DISALLOWED
        assert "ENABLE_ENFORCEMENT" in EXPLICITLY_DISALLOWED
        assert "MUTATE_RUNTIME_CONFIG" in EXPLICITLY_DISALLOWED
        assert "WIRE_SESSION_LOOP" in EXPLICITLY_DISALLOWED
        assert "EXIT_AUTHORITY" in EXPLICITLY_DISALLOWED
        assert "HALT_AUTHORITY" in EXPLICITLY_DISALLOWED
        assert "EXECUTE_ORDER" in EXPLICITLY_DISALLOWED
        assert "CREATE_ORDER_TICKET" in EXPLICITLY_DISALLOWED
        assert "CREATE_BROKER_PAYLOAD" in EXPLICITLY_DISALLOWED
        assert "AUTOMATIC_PROMOTION" in EXPLICITLY_DISALLOWED
        assert "AUTOMATIC_CP14_ENROLLMENT" in EXPLICITLY_DISALLOWED
        assert "BYPASS_PYTHON_SAFETY_KERNELS" in EXPLICITLY_DISALLOWED

    def test_output_boundary_artifact_only(self):
        assert "veto artifact only" in OUTPUT_BOUNDARY
        assert "no order ticket" in OUTPUT_BOUNDARY
        assert "no broker payload" in OUTPUT_BOUNDARY
        assert "no trade mutation" in OUTPUT_BOUNDARY
        assert "no runtime mutation" in OUTPUT_BOUNDARY
        assert "ACCEPT means CP14 dry-run-envelope eligibility only" in OUTPUT_BOUNDARY

    def test_non_execution_statement(
        self,
    ):
        assert "does not enable runtime authority" in NON_EXECUTION_STATEMENT
        assert "does not enable order execution" in NON_EXECUTION_STATEMENT
        assert "does not enable PAPER order execution" in NON_EXECUTION_STATEMENT
        assert "does not enable LIVE order execution" in NON_EXECUTION_STATEMENT
        assert "does not create broker payload" in NON_EXECUTION_STATEMENT
        assert "does not create order tickets" in NON_EXECUTION_STATEMENT
        assert "does not call Dhan" in NON_EXECUTION_STATEMENT
        assert "does not mutate runtime config" in NON_EXECUTION_STATEMENT
        assert "does not wire session loops" in NON_EXECUTION_STATEMENT
        assert "does not modify Agent Bridge" in NON_EXECUTION_STATEMENT
        assert "does not modify broker paths" in NON_EXECUTION_STATEMENT
        assert "ACCEPT means CP14 dry-run-envelope eligibility only" in NON_EXECUTION_STATEMENT

    def test_all_dangerous_flags_false(self):
        c = PaperclipEntryVetoContract()
        for flag in DANGEROUS_FLAGS:
            assert getattr(c, flag, False) is False

    def test_to_dict_all_dangerous_flags_false(self):
        c = PaperclipEntryVetoContract()
        d = c.to_dict()
        for flag in DANGEROUS_FLAGS:
            assert d.get(flag, False) is False

    def test_build_contract_has_id(self):
        c = build_veto_contract()
        assert c.contract_id.startswith("cp13-contract-")
        assert c.generated_at != ""

    def test_build_contract_scope(self):
        c = build_veto_contract()
        assert c.scope == "PYTHON_ENTRY_VETO_ONLY"

    def test_required_preconditions(self):
        assert "CP1-CP12 locked" in REQUIRED_PRECONDITIONS
        assert "CP12 RECOMMENDATION_READY_FOR_PYTHON_VETO" in REQUIRED_PRECONDITIONS
        assert "clean dangerous flags" in REQUIRED_PRECONDITIONS
        assert "safe mode" in REQUIRED_PRECONDITIONS
