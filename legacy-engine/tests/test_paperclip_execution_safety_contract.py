from app.paperclip_execution_safety_contract import (
    PaperclipExecutionSafetyContract,
    build_safety_contract,
    NON_BYPASSABLE_KERNELS,
    PAPERCLIP_LIMIT_STATEMENTS,
    BYPASS_POLICY,
)
from app.paperclip_execution_design_gate import SAFETY_FLAGS


def test_non_bypassable_kernels_list_length() -> None:
    assert len(NON_BYPASSABLE_KERNELS) == 14


def test_non_bypassable_kernels_include_expected_guards() -> None:
    expected = [
        "PAPER/live flag guard",
        "credential secrecy guard",
        "Final30 hard guard",
        "exchange calendar guard",
        "provider/data freshness guard",
        "fact packet integrity guard",
        "candidate/verdict/fact/session binding guard",
        "risk ceilings",
        "paper broker journal/lock",
        "position manager hard SL/target/EOD",
        "kill-switch canonical state",
        "startup control plane",
        "state corruption guard",
        "runtime contradiction blocker",
    ]
    assert NON_BYPASSABLE_KERNELS == expected


def test_bypass_policy_is_never_bypass() -> None:
    assert BYPASS_POLICY == "NEVER_BYPASS"


def test_contract_bypass_policy_default() -> None:
    contract = PaperclipExecutionSafetyContract()
    assert contract.bypass_policy == "NEVER_BYPASS"


def test_paperclip_limit_statements_length() -> None:
    assert len(PAPERCLIP_LIMIT_STATEMENTS) == 8


def test_paperclip_limit_statements_contain_core_restrictions() -> None:
    expected = [
        "Paperclip cannot bypass Python safety kernels.",
        "Paperclip cannot access credentials.",
        "Paperclip cannot call broker directly.",
        "Paperclip cannot mutate runtime config.",
        "Paperclip cannot enable live trading.",
        "Paperclip cannot trade outside Final30.",
        "Paperclip cannot bypass kill switch.",
        "Paperclip cannot bypass risk limits.",
    ]
    assert PAPERCLIP_LIMIT_STATEMENTS == expected


def test_paperclip_limit_statements_explicitly_deny_bypassing_kernels() -> None:
    assert "Paperclip cannot bypass Python safety kernels." in PAPERCLIP_LIMIT_STATEMENTS


def test_paperclip_limit_statements_explicitly_deny_accessing_credentials() -> None:
    assert "Paperclip cannot access credentials." in PAPERCLIP_LIMIT_STATEMENTS


def test_all_safety_flags_default_to_false_on_contract() -> None:
    contract = PaperclipExecutionSafetyContract()
    assert contract.runtime_authority_enabled is False
    assert contract.paperclip_paper_execution_enabled is False
    assert contract.production_required_enabled is False
    assert contract.blocking_enabled is False
    assert contract.required_mode_enabled is False
    assert contract.enforcement_enabled is False
    assert contract.automatic_promotion_enabled is False
    assert contract.runtime_config_mutated is False
    assert contract.session_loop_wired is False
    assert contract.agent_bridge_modified is False
    assert contract.broker_path_modified is False
    assert contract.paperclip_can_execute_orders is False
    assert contract.paperclip_can_execute_exits is False
    assert contract.paperclip_can_execute_halts is False


def test_all_safety_flags_default_to_false_in_to_dict() -> None:
    contract = PaperclipExecutionSafetyContract()
    d = contract.to_dict()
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


def test_contract_covers_every_cp11_safety_flag() -> None:
    contract = PaperclipExecutionSafetyContract()
    serialized = contract.to_dict()
    for flag in SAFETY_FLAGS:
        assert getattr(contract, flag) is False
        assert serialized[flag] is False


def test_build_safety_contract_assigns_unique_ids() -> None:
    c1 = build_safety_contract()
    c2 = build_safety_contract()
    assert c1.contract_id != c2.contract_id


def test_build_safety_contract_non_empty_id() -> None:
    contract = build_safety_contract()
    assert contract.contract_id != ""


def test_build_safety_contract_generates_timestamp() -> None:
    contract = build_safety_contract()
    assert contract.generated_at != ""


def test_to_dict_includes_version() -> None:
    from app.paperclip_execution_design_gate import CP11_EXECUTION_DESIGN_VERSION

    contract = PaperclipExecutionSafetyContract()
    d = contract.to_dict()
    assert d["version"] == CP11_EXECUTION_DESIGN_VERSION


def test_to_dict_includes_all_safety_flags() -> None:
    contract = PaperclipExecutionSafetyContract()
    d = contract.to_dict()
    assert "runtime_authority_enabled" in d
    assert "paperclip_paper_execution_enabled" in d
    assert "production_required_enabled" in d
    assert "blocking_enabled" in d
    assert "required_mode_enabled" in d
    assert "enforcement_enabled" in d
    assert "automatic_promotion_enabled" in d
    assert "runtime_config_mutated" in d
    assert "session_loop_wired" in d
    assert "agent_bridge_modified" in d
    assert "broker_path_modified" in d
    assert "paperclip_can_execute_orders" in d
    assert "paperclip_can_execute_exits" in d
    assert "paperclip_can_execute_halts" in d


def test_contract_default_paperclip_limit_is_joined_statements() -> None:
    contract = PaperclipExecutionSafetyContract()
    assert contract.paperclip_limit == " ".join(PAPERCLIP_LIMIT_STATEMENTS)


def test_contract_copies_non_bypassable_kernels_correctly() -> None:
    contract = PaperclipExecutionSafetyContract()
    assert contract.non_bypassable_kernels == NON_BYPASSABLE_KERNELS
    assert contract.non_bypassable_kernels is not NON_BYPASSABLE_KERNELS


def test_contract_copies_paperclip_limit_statements_correctly() -> None:
    contract = PaperclipExecutionSafetyContract()
    assert contract.paperclip_limit_statements == PAPERCLIP_LIMIT_STATEMENTS
    assert contract.paperclip_limit_statements is not PAPERCLIP_LIMIT_STATEMENTS


def test_to_dict_contains_contract_id_and_generated_at() -> None:
    contract = build_safety_contract()
    d = contract.to_dict()
    assert d["contract_id"] == contract.contract_id
    assert d["generated_at"] == contract.generated_at


def test_to_dict_contains_non_bypassable_kernels_and_bypass_policy() -> None:
    contract = build_safety_contract()
    d = contract.to_dict()
    assert d["non_bypassable_kernels"] == NON_BYPASSABLE_KERNELS
    assert d["bypass_policy"] == "NEVER_BYPASS"


def test_build_safety_contract_contract_id_starts_with_safety_contract() -> None:
    contract = build_safety_contract()
    assert contract.contract_id.startswith("safety-contract-")
