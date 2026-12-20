import copy

from app.phase5.phase4_payload_validator import (
    PAYLOAD_VERSION,
    SAFE_TEXT_PLACEHOLDER,
    EXECUTION_NONE,
    normalize_phase4_section,
    validate_phase4_section,
    build_phase4_advisory_payload,
    validate_phase4_advisory_payload,
    DANGEROUS_TERMS,
)

VALID_SECTION = {
    "section_name": "OPERATOR_INTELLIGENCE",
    "advisory_only": True,
    "execution_action": "NONE",
    "status": "OK",
    "summary": "Market conditions normal",
}


def test_imports_cleanly():
    assert PAYLOAD_VERSION == "phase5a.payload.v1"


def test_normalize_phase4_section_accepts_valid():
    result = normalize_phase4_section(VALID_SECTION)
    assert result["accepted"] is True
    assert result["status"] == "ACCEPTED"
    assert result["section_name"] == "OPERATOR_INTELLIGENCE"
    assert result["errors"] == []


def test_normalize_phase4_section_rejects_malformed():
    result = normalize_phase4_section(None)
    assert result["accepted"] is False

    result2 = normalize_phase4_section("not_dict")
    assert result2["accepted"] is False

    result3 = normalize_phase4_section({})
    assert result3["accepted"] is False
    assert "section_empty_or_invalid" in result3["errors"]


def test_normalize_phase4_section_rejects_advisory_only_false():
    section = dict(VALID_SECTION)
    section["advisory_only"] = False
    result = normalize_phase4_section(section)
    assert result["accepted"] is False
    assert "advisory_only_not_true" in result["errors"]


def test_normalize_phase4_section_rejects_execution_action_not_none():
    section = dict(VALID_SECTION)
    section["execution_action"] = "BUY_NOW"
    result = normalize_phase4_section(section)
    assert result["accepted"] is False
    assert "execution_action_not_none" in result["errors"]


def test_normalize_phase4_section_rejects_learning_action_not_none():
    section = dict(VALID_SECTION)
    section["learning_action"] = "PROMOTE_NOW"
    result = normalize_phase4_section(section)
    assert result["accepted"] is False
    assert "learning_action_not_none" in result["errors"]


def test_normalize_phase4_section_rejects_governance_action_not_none():
    section = dict(VALID_SECTION)
    section["governance_action"] = "ENABLE_LIVE"
    result = normalize_phase4_section(section)
    assert result["accepted"] is False
    assert "governance_action_not_none" in result["errors"]


def test_normalize_phase4_section_rejects_mutation_allowed_true():
    section = dict(VALID_SECTION)
    section["mutation_allowed"] = True
    result = normalize_phase4_section(section)
    assert result["accepted"] is False
    assert "mutation_allowed_not_false" in result["errors"]


def test_normalize_phase4_section_removes_private_keys():
    section = dict(VALID_SECTION)
    section["_private"] = "secret"
    section["token"] = "abc123"
    result = normalize_phase4_section(section)
    content = result["content"]
    assert "_private" not in content
    assert "token" not in content


def test_normalize_phase4_section_sanitizes_scalar_dangerous():
    section = dict(VALID_SECTION)
    section["note"] = "place order now for profit"
    result = normalize_phase4_section(section)
    assert result["accepted"] is False
    assert "dangerous_text_in_note" in result["errors"]
    assert result["content"]["note"] == SAFE_TEXT_PLACEHOLDER


def test_normalize_phase4_section_sanitizes_list_dangerous():
    section = dict(VALID_SECTION)
    section["items"] = ["safe item", "buy now", "another safe"]
    result = normalize_phase4_section(section)
    assert result["accepted"] is False
    assert result["content"]["items"][0] == "safe item"
    assert result["content"]["items"][1] == SAFE_TEXT_PLACEHOLDER
    assert result["content"]["items"][2] == "another safe"


def test_normalize_phase4_section_sanitizes_dict_dangerous():
    section = dict(VALID_SECTION)
    section["nested"] = {"action": "sell now", "safe_key": "ok"}
    result = normalize_phase4_section(section)
    assert result["accepted"] is False
    assert result["content"]["nested"]["action"] == SAFE_TEXT_PLACEHOLDER
    assert result["content"]["nested"].get("safe_key") == "ok"


def test_normalize_phase4_section_sanitizes_nested_list_dicts():
    section = dict(VALID_SECTION)
    section["nested_items"] = [{"note": "buy now"}, {"safe": "kept"}]
    result = normalize_phase4_section(section)
    assert result["accepted"] is False
    assert result["content"]["nested_items"][0]["note"] == SAFE_TEXT_PLACEHOLDER
    assert result["content"]["nested_items"][1]["safe"] == "kept"


def test_validate_phase4_section_returns_valid_true():
    result = validate_phase4_section(VALID_SECTION)
    assert result["valid"] is True
    assert result["errors"] == []


def test_validate_phase4_section_returns_valid_false():
    bad = dict(VALID_SECTION)
    bad["advisory_only"] = False
    result = validate_phase4_section(bad)
    assert result["valid"] is False


def test_build_phase4_advisory_payload_accepts_multiple_safe():
    sections = [VALID_SECTION, dict(VALID_SECTION)]
    sections[1]["section_name"] = "PLAYBOOK_INTELLIGENCE"
    result = build_phase4_advisory_payload(sections)
    assert result["payload_version"] == PAYLOAD_VERSION
    assert result["section_count"] == 2
    assert result["accepted_count"] == 2
    assert result["rejected_count"] == 0
    assert result["errors"] == []


def test_build_phase4_advisory_payload_counts_accepted_rejected():
    sections = [
        VALID_SECTION,
        {"section_name": "BAD", "advisory_only": False, "execution_action": "NONE"},
    ]
    result = build_phase4_advisory_payload(sections)
    assert result["section_count"] == 2
    assert result["accepted_count"] == 1
    assert result["rejected_count"] == 1


def test_build_phase4_advisory_payload_invalid_on_malformed():
    result = build_phase4_advisory_payload(None)
    assert result["section_count"] == 0
    assert result["accepted_count"] == 0
    assert "no_sections_provided" in result["errors"]

    result2 = build_phase4_advisory_payload("not_list")
    assert result2["section_count"] == 0


def test_build_phase4_advisory_payload_no_input_mutation():
    sections = [dict(VALID_SECTION)]
    original = copy.deepcopy(sections)
    build_phase4_advisory_payload(sections)
    assert sections == original


def test_build_phase4_advisory_payload_deterministic():
    sections = [VALID_SECTION, dict(VALID_SECTION)]
    r1 = build_phase4_advisory_payload(sections)
    r2 = build_phase4_advisory_payload(sections)
    assert r1 == r2


def test_validate_phase4_advisory_payload_validates_safe():
    sections = [VALID_SECTION]
    payload = build_phase4_advisory_payload(sections)
    result = validate_phase4_advisory_payload(payload)
    assert result["valid"] is True


def test_validate_phase4_advisory_payload_rejects_rejected_sections():
    sections = [
        VALID_SECTION,
        {"section_name": "BAD", "advisory_only": False, "execution_action": "NONE"},
    ]
    payload = build_phase4_advisory_payload(sections)
    result = validate_phase4_advisory_payload(payload)
    assert result["valid"] is False
    assert "payload_contains_rejected_sections" in result["errors"]
    assert "payload_section_1_not_accepted" in result["errors"]


def test_validate_phase4_advisory_payload_rejects_dangerous_section_text():
    payload = build_phase4_advisory_payload([VALID_SECTION])
    payload["sections"][0]["content"]["note"] = "buy now"
    result = validate_phase4_advisory_payload(payload)
    assert result["valid"] is False
    assert "payload_section_0_contains_dangerous_text" in result["errors"]


def test_validate_phase4_advisory_payload_rejects_unsafe():
    result = validate_phase4_advisory_payload(None)
    assert result["valid"] is False

    result2 = validate_phase4_advisory_payload({})
    assert result2["valid"] is False


def test_execution_phrases_blocked():
    for phrase in [
        "replace now", "apply replacement", "execute swap",
        "trade now", "place order", "send order",
        "buy now", "sell now", "exit now",
    ]:
        section = dict(VALID_SECTION)
        section["note"] = phrase
        result = normalize_phase4_section(section)
        assert result["content"]["note"] == SAFE_TEXT_PLACEHOLDER, f"{phrase} not blocked"


def test_learning_phrases_blocked():
    for phrase in [
        "promote now", "update strategy", "write memory",
        "change threshold", "deploy strategy", "retrain now",
    ]:
        section = dict(VALID_SECTION)
        section["note"] = phrase
        result = normalize_phase4_section(section)
        assert result["content"]["note"] == SAFE_TEXT_PLACEHOLDER, f"{phrase} not blocked"


def test_governance_phrases_blocked():
    for phrase in [
        "enable live", "bypass guard", "override risk",
        "run runtime", "call dhan", "write report",
        "send email", "start runtime",
    ]:
        section = dict(VALID_SECTION)
        section["note"] = phrase
        result = normalize_phase4_section(section)
        assert result["content"]["note"] == SAFE_TEXT_PLACEHOLDER, f"{phrase} not blocked"


def test_provider_phrases_blocked():
    for phrase in [
        "call provider", "fetch live", "fetch quote",
        "query dhan", "live quote", "api request",
    ]:
        section = dict(VALID_SECTION)
        section["note"] = phrase
        result = normalize_phase4_section(section)
        assert result["content"]["note"] == SAFE_TEXT_PLACEHOLDER, f"{phrase} not blocked"


def test_passive_labels_preserved():
    passive = [
        "advisory_only", "execution_action", "review",
        "diagnostics", "final_governance", "phase4_advisory",
        "phase4_payload", "section_registry",
    ]
    for label in passive:
        section = dict(VALID_SECTION)
        section["passive_label"] = label
        result = normalize_phase4_section(section)
        assert result["accepted"] is True


def test_payload_output_no_runtime_action():
    sections = [VALID_SECTION]
    payload = build_phase4_advisory_payload(sections)
    str_repr = str(payload).lower()
    for phrase in DANGEROUS_TERMS:
        assert phrase.lower() not in str_repr


def test_errors_populated_for_rejected():
    bad = {"section_name": "BAD", "advisory_only": False, "execution_action": "BUY"}
    result = normalize_phase4_section(bad)
    assert len(result["errors"]) >= 1


def test_warnings_populated_for_sanitized():
    section = dict(VALID_SECTION)
    section["note"] = "buy now"
    result = normalize_phase4_section(section)
    assert len(result["warnings"]) >= 1


def test_normalized_rejected_section_safe_to_render():
    bad = {"section_name": "BAD", "advisory_only": False, "execution_action": "SELL_NOW"}
    result = normalize_phase4_section(bad)
    assert result["accepted"] is False
    assert result["advisory_only"] is True
    assert result["execution_action"] == EXECUTION_NONE
    str_repr = str(result).lower()
    for phrase in DANGEROUS_TERMS:
        if phrase.lower() not in ("nse",):
            assert phrase.lower() not in str_repr or phrase == "full scan"
