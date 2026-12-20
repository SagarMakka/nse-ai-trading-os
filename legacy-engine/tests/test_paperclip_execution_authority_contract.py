from app.paperclip_execution_authority_contract import (
    PaperclipExecutionAuthorityContract,
    build_authority_contract,
    NON_AUTHORITY_STATEMENT,
    ALLOWED_FUTURE_AUTHORITY,
    EXPLICITLY_DISALLOWED_NOW,
    REQUIRED_PRECONDITIONS_FOR_CP12,
    LIMITS_FOR_CP12,
)
from app.paperclip_execution_design_gate import SAFETY_FLAGS


def test_scope_is_paper_only_design():
    c = PaperclipExecutionAuthorityContract()
    assert c.scope == "PAPER_ONLY_DESIGN"


def test_allowed_future_authority():
    assert ALLOWED_FUTURE_AUTHORITY == [
        "PAPER_ENTRY_RECOMMENDATION",
        "PAPER_ENTRY_AUTHORITY_CANDIDATE_FOR_CP12",
    ]


def test_explicitly_disallowed_now():
    assert EXPLICITLY_DISALLOWED_NOW == [
        "LIVE_TRADING",
        "REAL_BROKER_ORDER",
        "PRODUCTION_REQUIRED",
        "BLOCKING",
        "EXIT_AUTHORITY",
        "HALT_AUTHORITY",
        "RUNTIME_CONFIG_MUTATION",
        "SESSION_LOOP_WIRING",
    ]


def test_required_preconditions_for_cp12():
    assert REQUIRED_PRECONDITIONS_FOR_CP12 == [
        "CP1-CP10 locked",
        "CP11 locked",
        "human review artifact exists",
        "safety contract accepted",
        "dry-run proof passed",
        "rollback plan accepted",
        "operator approval for CP12 design only",
    ]


def test_limits_for_cp12():
    assert LIMITS_FOR_CP12 == [
        "PAPER only",
        "Final30 only",
        "max position count bounded",
        "max risk bounded",
        "kill switch non-bypassable",
        "broker adapter cannot be bypassed",
        "Python safety kernel final authority",
    ]


def test_all_safety_flags_false_on_default_contract():
    c = PaperclipExecutionAuthorityContract()
    assert c.runtime_authority_enabled is False
    assert c.paperclip_paper_execution_enabled is False
    assert c.production_required_enabled is False
    assert c.blocking_enabled is False
    assert c.required_mode_enabled is False
    assert c.enforcement_enabled is False
    assert c.automatic_promotion_enabled is False
    assert c.runtime_config_mutated is False
    assert c.session_loop_wired is False
    assert c.agent_bridge_modified is False
    assert c.broker_path_modified is False
    assert c.paperclip_can_execute_orders is False
    assert c.paperclip_can_execute_exits is False
    assert c.paperclip_can_execute_halts is False


def test_all_safety_flags_false_in_to_dict():
    c = PaperclipExecutionAuthorityContract()
    d = c.to_dict()
    assert d["runtime_authority_enabled"] is False
    assert d["paperclip_paper_execution_enabled"] is False
    assert d["production_required_enabled"] is False
    assert d["blocking_enabled"] is False
    assert d["required_mode_enabled"] is False
    assert d["enforcement_enabled"] is False
    assert d["automatic_promotion_enabled"] is False
    assert d["runtime_config_mutated"] is False
    assert d["session_loop_wired"] is False
    assert d["agent_bridge_modified"] is False
    assert d["broker_path_modified"] is False
    assert d["paperclip_can_execute_orders"] is False
    assert d["paperclip_can_execute_exits"] is False
    assert d["paperclip_can_execute_halts"] is False


def test_contract_covers_every_cp11_safety_flag():
    contract = PaperclipExecutionAuthorityContract()
    serialized = contract.to_dict()
    for flag in SAFETY_FLAGS:
        assert getattr(contract, flag) is False
        assert serialized[flag] is False


def test_non_authority_statement_present():
    assert isinstance(NON_AUTHORITY_STATEMENT, str)
    assert len(NON_AUTHORITY_STATEMENT) > 0
    assert "does not enable runtime authority" in NON_AUTHORITY_STATEMENT


def test_build_authority_contract_generates_unique_ids():
    c1 = build_authority_contract()
    c2 = build_authority_contract()
    assert c1.contract_id != c2.contract_id
    assert c1.contract_id.startswith("contract-")
    assert c2.contract_id.startswith("contract-")


def test_to_dict_includes_version_and_all_safety_flags():
    c = build_authority_contract()
    d = c.to_dict()
    assert d["version"] == "cp11-v1"
    assert d["contract_id"] == c.contract_id
    assert d["scope"] == "PAPER_ONLY_DESIGN"
    assert "explicit_non_authority_statement" in d


def test_contract_id_not_empty_after_build():
    c = build_authority_contract()
    assert c.contract_id != ""
    assert c.generated_at != ""
