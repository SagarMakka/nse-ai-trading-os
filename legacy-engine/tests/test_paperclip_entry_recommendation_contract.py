from __future__ import annotations

from app.paperclip_entry_recommendation_contract import (
    PaperclipEntryRecommendationContract,
    build_recommendation_contract,
    ALLOWED_CAPABILITY,
    EXPLICITLY_DISALLOWED,
    REQUIRED_PRECONDITIONS,
    OUTPUT_BOUNDARY,
    DANGEROUS_FLAGS,
    NON_EXECUTION_STATEMENT,
    CP12_ENTRY_RECOMMENDATION_VERSION,
)


class TestPaperclipEntryRecommendationContract:
    def test_contract_scope_is_recommendation_only(self):
        c = build_recommendation_contract()
        assert c.scope == "PAPER_ENTRY_RECOMMENDATION_ONLY"

    def test_contract_allows_non_executing_capability(self):
        c = build_recommendation_contract()
        assert "CREATE_NON_EXECUTING_ENTRY_RECOMMENDATION" in c.allowed_capability
        assert "ATTACH_REASONING" in c.allowed_capability
        assert "ATTACH_EVIDENCE_HASHES" in c.allowed_capability
        assert "REQUEST_PYTHON_VETO_REVIEW" in c.allowed_capability

    def test_contract_disallows_paper_order_placement(self):
        c = build_recommendation_contract()
        assert "PLACE_PAPER_ORDER" in c.explicitly_disallowed

    def test_contract_disallows_live_order_placement(self):
        c = build_recommendation_contract()
        assert "PLACE_LIVE_ORDER" in c.explicitly_disallowed

    def test_contract_disallows_broker_call(self):
        c = build_recommendation_contract()
        assert "CALL_BROKER" in c.explicitly_disallowed

    def test_contract_disallows_dhan_call(self):
        c = build_recommendation_contract()
        assert "CALL_DHAN" in c.explicitly_disallowed

    def test_contract_disallows_required(self):
        c = build_recommendation_contract()
        assert "ENABLE_REQUIRED" in c.explicitly_disallowed

    def test_contract_disallows_blocking(self):
        c = build_recommendation_contract()
        assert "ENABLE_BLOCKING" in c.explicitly_disallowed

    def test_contract_disallows_enforcement(self):
        c = build_recommendation_contract()
        assert "ENABLE_ENFORCEMENT" in c.explicitly_disallowed

    def test_contract_disallows_runtime_config_mutation(self):
        c = build_recommendation_contract()
        assert "MUTATE_RUNTIME_CONFIG" in c.explicitly_disallowed

    def test_contract_disallows_session_loop_wiring(self):
        c = build_recommendation_contract()
        assert "WIRE_SESSION_LOOP" in c.explicitly_disallowed

    def test_contract_disallows_exit_halt_authority(self):
        c = build_recommendation_contract()
        assert "EXIT_AUTHORITY" in c.explicitly_disallowed
        assert "HALT_AUTHORITY" in c.explicitly_disallowed

    def test_contract_requires_python_veto(self):
        c = build_recommendation_contract()
        assert "Python veto required" in str(c.required_preconditions) or "REQUEST_PYTHON_VETO_REVIEW" in str(c.allowed_capability)

    def test_contract_serialization_force_falses_dangerous_flags(self):
        c = build_recommendation_contract()
        d = c.to_dict()
        for flag in DANGEROUS_FLAGS:
            assert d[flag] is False, f"{flag} should be False in serialization"

    def test_contract_non_execution_statement_present(self):
        c = build_recommendation_contract()
        assert "recommendation-only" in c.non_execution_statement.lower()

    def test_contract_output_boundary_artifact_only(self):
        c = build_recommendation_contract()
        assert "recommendation artifact only" in c.output_boundary
        assert "no order ticket" in c.output_boundary
        assert "no broker payload" in c.output_boundary

    def test_contract_version(self):
        c = build_recommendation_contract()
        assert c.to_dict()["version"] == CP12_ENTRY_RECOMMENDATION_VERSION

    def test_allowed_capability_constant(self):
        assert "CREATE_NON_EXECUTING_ENTRY_RECOMMENDATION" in ALLOWED_CAPABILITY

    def test_explicitly_disallowed_constant(self):
        assert "PLACE_PAPER_ORDER" in EXPLICITLY_DISALLOWED

    def test_required_preconditions_constant(self):
        assert "CP11 HUMAN_APPROVED_FOR_CP12_DESIGN_ONLY" in REQUIRED_PRECONDITIONS

    def test_output_boundary_constant(self):
        assert "no trade mutation" in OUTPUT_BOUNDARY
