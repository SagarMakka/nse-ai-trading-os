"""
Phase 4.7B — Tests-Only End-to-End Injected Advisory Display Path.

Verifies the complete dormant path:

  precomputed advisory sections
  → compose_advisory_payload()
  → operator_snapshot()
  → render_operator_snapshot()
  → safe advisory-only display text

Uses only pure modules. No Phase 4 / runtime / broker / provider imports.
"""

from copy import deepcopy

import pytest

from app.phase5.advisory_payload_composer import compose_advisory_payload
from app.phase5.phase4_payload_validator import validate_phase4_advisory_payload
from app.operator_report import operator_snapshot, render_operator_snapshot


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _section(name: str = "OPERATOR_INTELLIGENCE",
             summary: str = "Test advisory summary") -> dict:
    return {
        "section_name": name,
        "advisory_only": True,
        "execution_action": "NONE",
        "status": "OK",
        "summary": summary,
    }


def _valid_payload():
    sections = [
        _section("OPERATOR_INTELLIGENCE", "Market regime stable"),
        _section("PLAYBOOK_INTELLIGENCE", "Playbook conditions normal"),
    ]
    return compose_advisory_payload(sections)


# ========= Test 1 =========

def test_injected_precomputed_sections_produce_valid_payload():
    sections = [
        _section("OPERATOR_INTELLIGENCE", "Market conditions normal"),
        _section("FINAL_GOVERNANCE_INTELLIGENCE",
                 "Governance review complete"),
    ]
    payload = compose_advisory_payload(sections)
    assert payload["advisory_only"] is True
    assert payload["execution_action"] == "NONE"
    result = validate_phase4_advisory_payload(payload)
    assert result["valid"] is True


# ========= Test 2 =========

def test_payload_injected_into_operator_snapshot():
    payload = _valid_payload()
    snapshot = operator_snapshot(
        market_context={"session": "OPEN"},
        phase4_advisory_payload=payload,
    )
    assert "phase4_advisory_payload" in snapshot
    stored = snapshot["phase4_advisory_payload"]
    assert stored["valid"] is True
    assert stored["advisory_only"] is True
    assert stored["execution_action"] == "NONE"


# ========= Test 3 =========

def test_payload_renders_in_operator_snapshot_text():
    payload = _valid_payload()
    snapshot = operator_snapshot(
        market_context={"session": "OPEN"},
        phase4_advisory_payload=payload,
    )
    text = render_operator_snapshot(snapshot)
    assert "PHASE 4 ADVISORY" in text
    assert "ADVISORY ONLY" in text
    assert "OPERATOR_INTELLIGENCE" in text
    assert "PLAYBOOK_INTELLIGENCE" in text
    assert "Sections:" in text
    assert "Accepted:" in text


# ========= Test 4 =========

def test_dangerous_phrases_are_sanitized_in_rendered_output():
    sections = [
        {
            "section_name": "OPERATOR_INTELLIGENCE",
            "advisory_only": True,
            "execution_action": "NONE",
            "status": "OK",
            "summary": "place order now buy immediately execute trade now",
        },
    ]
    payload = compose_advisory_payload(sections)
    snapshot = operator_snapshot(
        market_context={"session": "OPEN"},
        phase4_advisory_payload=payload,
    )
    text = render_operator_snapshot(snapshot)
    lower = text.lower()
    assert "place order now" not in lower
    assert "buy immediately" not in lower
    assert "execute trade" not in lower
    # The compositor forces advisory_only=True and execution_action=NONE,
    # but the dangerous summary gets sanitized in the payload. After
    # validate_phase4_advisory_payload the whole payload still re-validates
    # because the section gets normalized sanitized in normalize_phase4_section.
    # The rendered output will show the sanitized placeholder.
    assert "[advisory text sanitized]" in text or "rejected" in lower


# ========= Test 5 =========

def test_invalid_payload_shows_diagnostic_in_rendered_output():
    sections = [
        {
            "section_name": "BAD",
            "advisory_only": False,
            "execution_action": "BUY",
            "status": "REJECTED",
        },
    ]
    payload = compose_advisory_payload(sections)
    # The compositor forces advisory_only=True and execution_action=NONE
    # at the top level, but individual sections remain dangerous so the
    # payload should have rejected sections.
    snapshot = operator_snapshot(
        market_context={"session": "OPEN"},
        phase4_advisory_payload=payload,
    )
    assert "phase4_advisory_payload" in snapshot
    stored = snapshot["phase4_advisory_payload"]
    # The payload has rejected_count > 0, so valid should be False
    # or the display_diagnostic key should show the problem
    if stored["valid"] is not True:
        assert "display_diagnostic" in stored
        assert "rejected" in stored["display_diagnostic"].lower()
    assert stored["advisory_only"] is True
    assert stored["execution_action"] == "NONE"
    text = render_operator_snapshot(snapshot)
    # One or the other diagnostic must be in rendered output
    assert ("Phase 4 advisory payload rejected" in text
            or "REJECTED" in text
            or "Errors:" in text)
    lower = text.lower()
    assert "buy now" not in lower


# ========= Test 6 =========

def test_empty_payload_omitted_when_not_injected():
    snapshot = operator_snapshot(market_context={"session": "OPEN"})
    assert "phase4_advisory_payload" not in snapshot
    text = render_operator_snapshot(snapshot)
    assert "PHASE 4 ADVISORY" not in text


# ========= Test 7 =========

def test_payload_injected_with_complete_operator_snapshot_inputs():
    payload = _valid_payload()
    result = operator_snapshot(
        market_context={"session": "OPEN", "provider_status": "ready"},
        trade_decision={"decision": "NO_TRADE", "blocked_reasons": []},
        positions=[],
        pnl_data={
            "gross_pnl": 100.0,
            "net_pnl": 90.0,
            "paper_charges": 10.0,
            "pnl_basis": "INJECTED_TEST_DATA",
        },
        quality_data={},
        safety_data={"paper_mode": True, "live_blocked": True,
                     "risk_status": "PASS"},
        warnings=[],
        phase4_advisory_payload=payload,
    )
    assert "phase4_advisory_payload" in result
    stored = result["phase4_advisory_payload"]
    assert stored["valid"] is True
    assert stored["advisory_only"] is True
    assert stored["execution_action"] == "NONE"
    assert result["pnl"]["pnl_basis"] == "INJECTED_TEST_DATA"


# ========= Test 8 =========

def test_no_data_read_during_injected_path(monkeypatch):
    import builtins

    def fail_open(*args, **kwargs):
        raise AssertionError("Injected display path must not open files")

    monkeypatch.setattr(builtins, "open", fail_open)
    payload = _valid_payload()
    operator_snapshot(
        market_context={"session": "OPEN"},
        phase4_advisory_payload=payload,
    )


# ========= Test 9 =========

def test_test_file_has_no_runtime_imports():
    import ast
    with open(__file__) as f:
        tree = ast.parse(f.read())
    imported_names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported_names.add(alias.name.split(".")[0])
                imported_names.add(alias.name)
        elif isinstance(node, ast.ImportFrom):
            if node.module:
                imported_names.add(node.module.split(".")[0])
                imported_names.add(node.module)
    prohibited = [
        "app.agent_bridge",
        "app.market_close_email_report",
        "app.dhan",
        "app.storage",
        "app.config",
        "app.paper_broker",
        "app.broker_router",
        "app.risk_engine",
    ]
    for token in prohibited:
        assert token not in imported_names, (
            f"Prohibited runtime import found: {token}"
        )
    # Check that no scripts module is imported
    for name in imported_names:
        assert not name.startswith("scripts"), (
            f"Scripts import found: {name}"
        )


# ========= Test 10 =========

def test_end_to_end_render_is_deterministic():
    sections = [
        _section("OPERATOR_INTELLIGENCE", "Deterministic test A"),
        _section("FINAL_GOVERNANCE_INTELLIGENCE",
                 "Deterministic test B"),
    ]
    p1 = compose_advisory_payload(sections)
    p2 = compose_advisory_payload(sections)
    assert p1 == p2

    s1 = operator_snapshot(
        market_context={"session": "OPEN"},
        phase4_advisory_payload=p1,
    )
    s2 = operator_snapshot(
        market_context={"session": "OPEN"},
        phase4_advisory_payload=p2,
    )
    assert s1 == s2

    t1 = render_operator_snapshot(s1)
    t2 = render_operator_snapshot(s2)
    assert t1 == t2


# ========= Test 11 =========

def test_input_sections_not_mutated():
    original = [
        _section("OPERATOR_INTELLIGENCE", "Do not mutate"),
        _section("PLAYBOOK_INTELLIGENCE", "Do not mutate"),
    ]
    original_copy = deepcopy(original)
    payload = compose_advisory_payload(original)
    assert original == original_copy
    snapshot = operator_snapshot(
        market_context={"session": "OPEN"},
        phase4_advisory_payload=payload,
    )
    render_operator_snapshot(snapshot)
    assert original == original_copy


# ========= Test 12 =========

def test_no_runtime_payload_generation_claim():
    import ast
    with open(__file__) as f:
        tree = ast.parse(f.read())
    imported_modules = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported_modules.add(alias.name)
        elif isinstance(node, ast.ImportFrom):
            if node.module:
                imported_modules.add(node.module)
    # Check for app.phase4 package imports (not app.phase5.phase4_*)
    phase4_pkg_imports = [
        m for m in imported_modules
        if m == "app.phase4" or m.startswith("app.phase4.")
    ]
    assert len(phase4_pkg_imports) == 0, (
        f"Phase 4 package imports found: {phase4_pkg_imports}"
    )
    # No runtime generator pattern in import text
    runtime_generators = [
        "build_phase4",
        "generate_section",
        "compute_advisory",
        "run_phase4",
    ]
    for gen in runtime_generators:
        assert not any(gen in m for m in imported_modules), (
            f"Runtime generator pattern found in imports: {gen}"
        )
