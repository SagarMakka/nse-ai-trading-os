import copy

from app.phase5.phase4_section_registry import (
    REGISTRY_VERSION,
    PHASE4_SECTION_REGISTRY,
    list_registered_sections,
    get_section_spec,
    is_registered_section,
    validate_section_keys,
)


def test_imports_cleanly():
    assert REGISTRY_VERSION == "phase5a.registry.v1"


def test_registry_version_exists():
    assert REGISTRY_VERSION is not None
    assert isinstance(REGISTRY_VERSION, str)
    assert REGISTRY_VERSION.startswith("phase5a.registry")


def test_registry_is_non_empty():
    assert len(PHASE4_SECTION_REGISTRY) > 0


def test_all_registered_specs_have_required_fields():
    required_fields = {
        "phase", "module", "required_keys", "optional_keys",
        "requires_advisory_only", "requires_execution_none",
        "requires_learning_none", "requires_governance_none",
        "requires_mutation_false", "display_allowed",
    }
    for section_name, spec in PHASE4_SECTION_REGISTRY.items():
        for field in required_fields:
            assert field in spec, f"{section_name} missing {field}"


def test_list_registered_sections_deterministic_and_sorted():
    result1 = list_registered_sections()
    result2 = list_registered_sections()
    assert result1 == result2
    assert result1 == sorted(result1)


def test_get_section_spec_handles_known():
    known = list_registered_sections()[0]
    result = get_section_spec(known)
    assert result["exists"] is True
    assert "spec" in result
    assert result["error"] == ""


def test_get_section_spec_handles_unknown():
    result = get_section_spec("NONEXISTENT_SECTION_XYZ")
    assert result["exists"] is False
    assert result["error"] != ""


def test_get_section_spec_handles_malformed():
    result = get_section_spec(None)
    assert result["exists"] is False

    result2 = get_section_spec(123)
    assert result2["exists"] is False


def test_is_registered_section_returns_true_false():
    all_sections = list_registered_sections()
    assert is_registered_section(all_sections[0]) is True
    assert is_registered_section("FAKE_SECTION") is False
    assert is_registered_section(None) is False
    assert is_registered_section(42) is False


def test_validate_section_keys_handles_valid():
    section = {
        "section_name": "OPERATOR_INTELLIGENCE",
        "status": "OK",
        "advisory_only": True,
        "execution_action": "NONE",
    }
    result = validate_section_keys(section)
    assert result["registered"] is True
    assert result["errors"] == []


def test_validate_section_keys_reports_missing_required():
    section = {
        "section_name": "OPERATOR_INTELLIGENCE",
    }
    result = validate_section_keys(section)
    assert result["registered"] is True
    assert len(result["missing_required_keys"]) > 0


def test_validate_section_keys_handles_malformed():
    result = validate_section_keys(None)
    assert result["registered"] is False
    assert "section_empty_or_invalid" in result["errors"]

    result2 = validate_section_keys({})
    assert result2["registered"] is False


def test_no_input_mutation():
    section = {
        "section_name": "OPERATOR_INTELLIGENCE",
        "status": "OK",
        "advisory_only": True,
        "execution_action": "NONE",
    }
    original = copy.deepcopy(section)
    validate_section_keys(section)
    assert section == original


def test_registry_includes_batch_a():
    batch_a = {"OPERATOR_INTELLIGENCE", "PLAYBOOK_INTELLIGENCE", "PHASE4_BATCH_A_REPORT"}
    registered = set(list_registered_sections())
    assert batch_a.issubset(registered)


def test_registry_includes_batch_b():
    batch_b = {
        "ENTRY_QUALITY_INTELLIGENCE", "TRADE_DECISION_EXPLAINER",
        "POSITION_LIFECYCLE_INTELLIGENCE", "SMART_EXIT_INTELLIGENCE",
    }
    registered = set(list_registered_sections())
    assert batch_b.issubset(registered)


def test_registry_includes_batch_c():
    batch_c = {
        "LEARNING_OBSERVATION_INTELLIGENCE", "OUTCOME_ATTRIBUTION_INTELLIGENCE",
        "HYPOTHESIS_RESEARCH_INTELLIGENCE", "CONFIDENCE_CALIBRATION_INTELLIGENCE",
        "RESEARCH_LOOP_INTELLIGENCE",
    }
    registered = set(list_registered_sections())
    assert batch_c.issubset(registered)


def test_registry_includes_batch_d():
    batch_d = {
        "FINAL_GOVERNANCE_INTELLIGENCE",
        "EXECUTION_OPERATIONS_AUDIT_INTELLIGENCE",
        "DHAN_DATA_MAP_INTELLIGENCE",
    }
    registered = set(list_registered_sections())
    assert batch_d.issubset(registered)


def test_registry_includes_replacement_advisory():
    registered = set(list_registered_sections())
    assert "CONTROLLED_REPLACEMENT_ADVISORY" in registered
    assert "CONTROLLED_REPLACEMENT" in registered


def test_registry_does_not_contain_dangerous_phrases():
    dangerous = [
        "place order", "buy now", "sell now", "enable live",
        "call dhan", "fetch live", "write report", "send email",
    ]
    str_repr = str(PHASE4_SECTION_REGISTRY).lower()
    for phrase in dangerous:
        assert phrase not in str_repr


def test_passive_labels_preserved():
    passive = [
        "requires_advisory_only",
        "requires_execution_none",
        "requires_learning_none",
        "requires_governance_none",
        "requires_mutation_false",
        "display_allowed",
    ]
    str_repr = str(PHASE4_SECTION_REGISTRY).lower()
    for label in passive:
        assert label in str_repr


def test_no_app_phase4_imports():
    import app.phase5.phase4_section_registry as mod
    import inspect
    source = inspect.getsource(mod)
    assert "app.phase4" not in source
    assert "import app.phase4" not in source
