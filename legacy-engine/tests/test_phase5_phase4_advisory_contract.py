import copy

from app.phase5.phase4_advisory_contract import (
    ADVISORY_CONTRACT_VERSION,
    SAFE_TEXT_PLACEHOLDER,
    EXECUTION_NONE,
    GOVERNANCE_NONE,
    LEARNING_NONE,
    ADVISORY_REQUIRED_KEYS,
    PASSIVE_LABELS,
    DANGEROUS_TERMS,
    safe_dict,
    safe_list,
    safe_str,
    contains_actionable,
    sanitize_text,
    sanitize_list,
    sanitize_mapping,
    build_advisory_envelope,
    validate_advisory_envelope,
)


def test_imports_cleanly():
    assert ADVISORY_CONTRACT_VERSION == "phase5a.v1"


def test_constants_exist():
    assert SAFE_TEXT_PLACEHOLDER == "[advisory text sanitized]"
    assert EXECUTION_NONE == "NONE"
    assert GOVERNANCE_NONE == "NONE"
    assert LEARNING_NONE == "NONE"
    assert len(ADVISORY_REQUIRED_KEYS) == 3
    assert len(PASSIVE_LABELS) > 0
    assert len(DANGEROUS_TERMS) > 0


def test_safe_dict_handles_malformed():
    assert safe_dict(None) == {}
    assert safe_dict("not_dict") == {}
    assert safe_dict(42) == {}
    assert safe_dict({"a": 1}) == {"a": 1}


def test_safe_list_handles_malformed():
    assert safe_list(None) == []
    assert safe_list("not_list") == []
    assert safe_list(42) == []
    assert safe_list([1, 2]) == [1, 2]


def test_safe_str_handles_malformed():
    assert safe_str(None) == ""
    assert safe_str(42) == "42"
    assert safe_str("hello") == "hello"


def test_contains_actionable_detects_execution():
    assert contains_actionable("place order now")
    assert contains_actionable("buy now for profit")
    assert contains_actionable("sell now and exit")
    assert contains_actionable("Replace now with better")


def test_contains_actionable_detects_learning():
    assert contains_actionable("promote now to active")
    assert contains_actionable("update strategy with new data")
    assert contains_actionable("write memory state")


def test_contains_actionable_detects_governance():
    assert contains_actionable("enable live trading")
    assert contains_actionable("bypass guard completely")
    assert contains_actionable("call dhan api")


def test_contains_actionable_detects_provider():
    assert contains_actionable("fetch live quote")
    assert contains_actionable("query dhan for data")


def test_contains_actionable_safe_text():
    assert not contains_actionable("market is trending up")
    assert not contains_actionable("advisory_only")
    assert not contains_actionable("No execution action")
    assert not contains_actionable("review")
    assert not contains_actionable("phase4_advisory")


def test_sanitize_text_sanitizes_dangerous():
    assert sanitize_text("place order now") == SAFE_TEXT_PLACEHOLDER
    assert sanitize_text("buy now and sell later") == SAFE_TEXT_PLACEHOLDER
    assert sanitize_text("enable live trading") == SAFE_TEXT_PLACEHOLDER
    assert sanitize_text("fetch live candle data") == SAFE_TEXT_PLACEHOLDER


def test_sanitize_text_preserves_safe():
    assert sanitize_text("market regime is trending up") == "market regime is trending up"
    assert sanitize_text("") == ""
    assert sanitize_text("advisory_only") == "advisory_only"
    assert sanitize_text("No execution action") == "No execution action"


def test_sanitize_list_sanitizes_per_item():
    result = sanitize_list(["safe text", "place order now", "also safe"])
    assert result[0] == "safe text"
    assert result[1] == SAFE_TEXT_PLACEHOLDER
    assert result[2] == "also safe"


def test_sanitize_mapping_sanitizes_keys_and_values():
    data = {
        "safe_key": "safe value",
        "unsafe_value_key": "buy now",
        "nested": {"inner": "sell now"},
    }
    result = sanitize_mapping(data)
    assert result["safe_key"] == "safe value"
    assert result["unsafe_value_key"] == SAFE_TEXT_PLACEHOLDER


def test_build_advisory_envelope_valid_section():
    section = {
        "section_name": "TEST_SECTION",
        "advisory_only": True,
        "execution_action": "NONE",
        "summary": "Test summary",
        "status": "OK",
        "data_key": "data_value",
    }
    result = build_advisory_envelope(section)
    assert result["contract_version"] == ADVISORY_CONTRACT_VERSION
    assert result["accepted"] is True
    assert result["status"] == "ACCEPTED"
    assert result["section_name"] == "TEST_SECTION"
    assert result["advisory_only"] is True
    assert result["execution_action"] == "NONE"
    assert result["errors"] == []
    assert result["content"]["data_key"] == "data_value"


def test_build_advisory_envelope_rejects_non_dict():
    result = build_advisory_envelope(None)
    assert result["accepted"] is False
    assert result["status"] == "REJECTED"
    assert "section_empty_or_invalid" in result["errors"]

    result2 = build_advisory_envelope("not_dict")
    assert result2["accepted"] is False


def test_build_advisory_envelope_rejects_empty():
    result = build_advisory_envelope({})
    assert result["accepted"] is False
    assert "section_empty_or_invalid" in result["errors"]


def test_build_advisory_envelope_enforces_advisory_only_true():
    section = {
        "section_name": "TEST",
        "advisory_only": False,
        "execution_action": "NONE",
    }
    result = build_advisory_envelope(section)
    assert result["accepted"] is False
    assert "advisory_only_not_true" in result["errors"]


def test_build_advisory_envelope_enforces_execution_action_none():
    section = {
        "section_name": "TEST",
        "advisory_only": True,
        "execution_action": "BUY_NOW",
    }
    result = build_advisory_envelope(section)
    assert result["accepted"] is False
    assert "execution_action_not_none" in result["errors"]


def test_build_advisory_envelope_enforces_learning_action_none():
    section = {
        "section_name": "TEST",
        "advisory_only": True,
        "execution_action": "NONE",
        "learning_action": "PROMOTE_NOW",
    }
    result = build_advisory_envelope(section)
    assert result["accepted"] is False
    assert "learning_action_not_none" in result["errors"]


def test_build_advisory_envelope_enforces_governance_action_none():
    section = {
        "section_name": "TEST",
        "advisory_only": True,
        "execution_action": "NONE",
        "governance_action": "ENABLE_LIVE",
    }
    result = build_advisory_envelope(section)
    assert result["accepted"] is False
    assert "governance_action_not_none" in result["errors"]


def test_build_advisory_envelope_enforces_mutation_allowed_false():
    section = {
        "section_name": "TEST",
        "advisory_only": True,
        "execution_action": "NONE",
        "mutation_allowed": True,
    }
    result = build_advisory_envelope(section)
    assert result["accepted"] is False
    assert "mutation_allowed_not_false" in result["errors"]


def test_build_advisory_envelope_removes_private_keys():
    section = {
        "section_name": "TEST",
        "advisory_only": True,
        "execution_action": "NONE",
        "_internal": "should_be_removed",
        "raw": "removed",
        "debug": "removed",
        "token": "removed",
        "auth": "removed",
        "secret": "removed",
        "visible": "kept",
    }
    result = build_advisory_envelope(section)
    content = result["content"]
    assert "visible" in content
    assert "_internal" not in content
    assert "raw" not in content
    assert "debug" not in content
    assert "token" not in content
    assert "auth" not in content
    assert "secret" not in content


def test_build_advisory_envelope_never_mutates_input():
    section = {
        "section_name": "TEST",
        "advisory_only": True,
        "execution_action": "NONE",
    }
    original = copy.deepcopy(section)
    build_advisory_envelope(section)
    assert section == original


def test_build_advisory_envelope_deterministic():
    section = {
        "section_name": "TEST",
        "advisory_only": True,
        "execution_action": "NONE",
        "data": "value",
    }
    r1 = build_advisory_envelope(section)
    r2 = build_advisory_envelope(section)
    assert r1 == r2


def test_build_advisory_envelope_rejects_sanitized_dangerous_text():
    section = {
        "section_name": "TEST",
        "advisory_only": True,
        "execution_action": "NONE",
        "comment": "place order now",
    }
    result = build_advisory_envelope(section)
    assert result["accepted"] is False
    assert result["status"] == "REJECTED"
    assert "dangerous_text_in_comment" in result["errors"]
    assert result["content"]["comment"] == SAFE_TEXT_PLACEHOLDER


def test_build_advisory_envelope_sanitizes_nested_and_strips_internal_keys():
    section = {
        "section_name": "TEST",
        "advisory_only": True,
        "execution_action": "NONE",
        "nested": {
            "_debug": "removed",
            "items": [{"note": "buy now"}, {"safe": "kept"}],
        },
    }
    result = build_advisory_envelope(section)
    assert result["accepted"] is False
    assert "_debug" not in result["content"]["nested"]
    assert result["content"]["nested"]["items"][0]["note"] == SAFE_TEXT_PLACEHOLDER
    assert result["content"]["nested"]["items"][1]["safe"] == "kept"


def test_validate_advisory_envelope_valid():
    section = {
        "section_name": "TEST",
        "advisory_only": True,
        "execution_action": "NONE",
    }
    envelope = build_advisory_envelope(section)
    result = validate_advisory_envelope(envelope)
    assert result["valid"] is True
    assert result["errors"] == []


def test_validate_advisory_envelope_rejects_unsafe_direct_envelope():
    envelope = {
        "contract_version": ADVISORY_CONTRACT_VERSION,
        "section_name": "TEST",
        "advisory_only": True,
        "execution_action": "NONE",
        "accepted": True,
        "content": {"comment": "sell now"},
    }
    result = validate_advisory_envelope(envelope)
    assert result["valid"] is False
    assert "dangerous_text_in_content" in result["errors"]
    assert result["normalized"]["content"]["content"]["comment"] == SAFE_TEXT_PLACEHOLDER


def test_validate_advisory_envelope_malformed():
    result = validate_advisory_envelope(None)
    assert result["valid"] is False
    assert "envelope_empty_or_invalid" in result["errors"]

    result2 = validate_advisory_envelope({})
    assert result2["valid"] is False


def test_no_dangerous_phrase_in_final_envelope():
    section = {
        "section_name": "TEST",
        "advisory_only": True,
        "execution_action": "NONE",
        "comment": "consider buying when market dips",
    }
    result = build_advisory_envelope(section)
    str_repr = str(result)
    for phrase in DANGEROUS_TERMS:
        assert phrase.lower() not in str_repr.lower()


def test_passive_labels_preserved():
    for label in PASSIVE_LABELS:
        section = {
            "section_name": "TEST",
            "advisory_only": True,
            "execution_action": "NONE",
            "passive_field": label,
        }
        result = build_advisory_envelope(section)
        assert result["accepted"] is True
