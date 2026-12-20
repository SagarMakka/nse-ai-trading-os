"""
Phase 4.6B — Tests for advisory payload composer wrapper.

Verifies:
- Accepts list, tuple, mapping of sections
- Forces advisory safety
- Does not mutate inputs
- Delegates to existing Phase 5A payload builder
- Produces deterministic, validator-compatible output
- Source-level safety (no Phase 4, runtime, provider, broker imports)
"""

from copy import deepcopy

import pytest

from app.phase5.advisory_payload_composer import compose_advisory_payload
from app.phase5.phase4_payload_validator import validate_phase4_advisory_payload


def _valid_section(name: str = "OPERATOR_INTELLIGENCE") -> dict:
    return {
        "section_name": name,
        "summary": "Test summary",
        "advisory_only": True,
        "execution_action": "NONE",
    }


def test_composer_accepts_list_of_precomputed_sections():
    sections = [
        _valid_section("OPERATOR_INTELLIGENCE"),
        _valid_section("PLAYBOOK_INTELLIGENCE"),
    ]
    payload = compose_advisory_payload(sections)
    assert payload["advisory_only"] is True
    assert payload["execution_action"] == "NONE"
    assert payload["section_count"] == 2
    assert payload["accepted_count"] == 2


def test_composer_accepts_tuple_of_sections():
    sections = (
        _valid_section("OPERATOR_INTELLIGENCE"),
        _valid_section("PLAYBOOK_INTELLIGENCE"),
    )
    payload = compose_advisory_payload(sections)
    assert payload["advisory_only"] is True
    assert payload["execution_action"] == "NONE"
    assert payload["section_count"] == 2


def test_composer_accepts_mapping_of_section_name_to_section():
    sections = {
        "OPERATOR_INTELLIGENCE": {
            "summary": "Operator summary",
            "advisory_only": True,
            "execution_action": "NONE",
        },
        "PLAYBOOK_INTELLIGENCE": {
            "summary": "Playbook summary",
            "advisory_only": True,
            "execution_action": "NONE",
        },
    }
    payload = compose_advisory_payload(sections)
    assert payload["advisory_only"] is True
    assert payload["execution_action"] == "NONE"
    assert payload["section_count"] == 2
    section_names = [
        s["section_name"] for s in payload["sections"]
    ]
    assert "OPERATOR_INTELLIGENCE" in section_names
    assert "PLAYBOOK_INTELLIGENCE" in section_names


def test_composer_does_not_mutate_inputs():
    original = [
        {"section_name": "TEST", "advisory_only": True, "execution_action": "NONE"}
    ]
    original_copy = deepcopy(original)
    compose_advisory_payload(original)
    assert original == original_copy


def test_composer_produces_phase5_compatible_payload():
    sections = [
        _valid_section("OPERATOR_INTELLIGENCE"),
    ]
    payload = compose_advisory_payload(sections)
    result = validate_phase4_advisory_payload(payload)
    assert result["valid"] is True


def test_composer_forces_advisory_safety():
    sections = [
        {
            "section_name": "DANGEROUS",
            "advisory_only": False,
            "execution_action": "BUY",
            "summary": "buy immediately",
        }
    ]
    payload = compose_advisory_payload(sections)
    assert payload["advisory_only"] is True
    assert payload["execution_action"] == "NONE"
    for sec in payload["sections"]:
        assert sec["advisory_only"] is True
        assert sec["execution_action"] == "NONE"


def test_invalid_section_becomes_rejected_or_diagnostic():
    sections = ["not_a_dict"]
    payload = compose_advisory_payload(sections)
    assert payload["advisory_only"] is True
    assert payload["execution_action"] == "NONE"
    assert payload["rejected_count"] > 0 or len(payload.get("errors", [])) > 0
    for sec in payload["sections"]:
        assert sec["execution_action"] == "NONE"


def test_dangerous_text_is_sanitized_or_rejected():
    sections = [
        {
            "section_name": "TEST",
            "advisory_only": True,
            "execution_action": "NONE",
            "summary": "place order now and buy immediately",
        }
    ]
    payload = compose_advisory_payload(sections)
    payload_str = str(payload).lower()
    assert "advisory" in payload_str or "rejected" in payload_str or "sanitized" in payload_str
    assert "place" not in payload_str or "[advisory text sanitized]" in payload_str
    assert "buy immediately" not in payload_str or "[advisory text sanitized]" in payload_str


def test_empty_sections_safe_payload():
    payload = compose_advisory_payload([])
    assert payload["advisory_only"] is True
    assert payload["execution_action"] == "NONE"
    assert payload["section_count"] == 0
    assert payload["accepted_count"] == 0


def test_composer_deterministic():
    sections = [
        _valid_section("OPERATOR_INTELLIGENCE"),
        _valid_section("PLAYBOOK_INTELLIGENCE"),
    ]
    p1 = compose_advisory_payload(sections)
    p2 = compose_advisory_payload(sections)
    assert p1 == p2


def test_composer_source_has_no_phase4_import():
    import inspect
    import app.phase5.advisory_payload_composer as mod
    source = inspect.getsource(mod)
    assert "app.phase4" not in source
    assert "phase4." not in source


def test_composer_source_has_no_runtime_imports():
    import inspect
    import app.phase5.advisory_payload_composer as mod
    source = inspect.getsource(mod)
    prohibited = [
        "app.storage", "app.config", "app.risk_engine",
        "app.paper_broker", "app.broker_router",
        "app.dhan", "app.provider", "app.reporting",
        "app.operator_report", "scripts.",
    ]
    for mod_name in prohibited:
        assert mod_name not in source


def test_composer_source_has_no_file_io():
    import inspect
    import app.phase5.advisory_payload_composer as mod
    source = inspect.getsource(mod)
    prohibited = [
        "read_json", "write_json", "append_json",
        "open(", "Path(", "load_dotenv", "os.environ",
        "smtplib", "sendmail",
    ]
    for token in prohibited:
        assert token not in source


def test_composer_import_is_pure():
    import app.phase5.advisory_payload_composer as mod
    assert hasattr(mod, "compose_advisory_payload")
    assert hasattr(mod, "normalize_composer_sections")
