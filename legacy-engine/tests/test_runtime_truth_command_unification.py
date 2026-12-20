from __future__ import annotations

from typing import Any

from app.runtime_truth_graph import (
    BLOCKED_PROVIDER_FAILED,
    BLOCKED_FINAL30_TRADE_DATA_INSUFFICIENT,
    BLOCKED_FAST_MONITOR_STALE,
    BLOCKED_RUNTIME_CONTRADICTION,
    CLOSED_SESSION_NO_NEW_ENTRIES,
    GREEN_READY_PAPER_ENTRY_ALLOWED,
    UNKNOWN_NEEDS_OPERATOR_REVIEW,
    YELLOW_NO_VALID_SETUP,
)
from app.runtime_truth_command_unification import (
    BLOCKED_VERDICTS,
    collect_and_render_truth,
    inject_canonical_truth,
    is_green_forbidden,
    is_blocked_or_yellow,
)


# ======================================================================
# is_green_forbidden
# ======================================================================


def test_green_forbidden_blocked_provider():
    assert is_green_forbidden(BLOCKED_PROVIDER_FAILED) is True


def test_green_forbidden_blocked_final30():
    assert is_green_forbidden(BLOCKED_FINAL30_TRADE_DATA_INSUFFICIENT) is True


def test_green_forbidden_blocked_monitor():
    assert is_green_forbidden(BLOCKED_FAST_MONITOR_STALE) is True


def test_green_forbidden_blocked_contradiction():
    assert is_green_forbidden(BLOCKED_RUNTIME_CONTRADICTION) is True


def test_green_forbidden_closed_session():
    assert is_green_forbidden(CLOSED_SESSION_NO_NEW_ENTRIES) is True


def test_green_forbidden_unknown():
    assert is_green_forbidden(UNKNOWN_NEEDS_OPERATOR_REVIEW) is True


def test_green_forbidden_green():
    assert is_green_forbidden(GREEN_READY_PAPER_ENTRY_ALLOWED) is False


def test_green_forbidden_yellow():
    assert is_green_forbidden(YELLOW_NO_VALID_SETUP) is True


# ======================================================================
# is_blocked_or_yellow
# ======================================================================


def test_blocked_or_yellow_green():
    assert is_blocked_or_yellow(GREEN_READY_PAPER_ENTRY_ALLOWED) is False


def test_blocked_or_yellow_yellow():
    assert is_blocked_or_yellow(YELLOW_NO_VALID_SETUP) is True


def test_blocked_or_yellow_blocked():
    assert is_blocked_or_yellow(BLOCKED_PROVIDER_FAILED) is True


# ======================================================================
# BLOCKED_VERDICTS
# ======================================================================


def test_blocked_verdicts_all_blocked():
    for v in BLOCKED_VERDICTS:
        assert is_green_forbidden(v) is True


def test_blocked_verdicts_no_extra():
    assert GREEN_READY_PAPER_ENTRY_ALLOWED not in BLOCKED_VERDICTS
    assert YELLOW_NO_VALID_SETUP not in BLOCKED_VERDICTS


# ======================================================================
# collect_and_render_truth
# ======================================================================


def test_collect_and_render_truth_structure():
    truth = collect_and_render_truth()
    assert "canonical_verdict" in truth
    assert "canonical_blockers" in truth
    assert "canonical_paper_entry_allowed" in truth
    assert "canonical_provider_readiness_state" in truth
    assert "canonical_final30_lock_status" in truth
    assert "canonical_final30_trade_data_status" in truth
    assert "canonical_runtime_contradictions" in truth
    assert "canonical_session_closed_clean" in truth
    assert "canonical_next_safe_action" in truth
    assert "RUNTIME_TRUTH_SOURCE" in truth
    assert truth["RUNTIME_TRUTH_SOURCE"] == "RuntimeTruthGraph"


def test_collect_and_render_verdict_string():
    truth = collect_and_render_truth()
    assert isinstance(truth["canonical_verdict"], str)
    assert truth["canonical_verdict"]


def test_collect_and_render_blockers_list():
    truth = collect_and_render_truth()
    assert isinstance(truth["canonical_blockers"], list)


def _truth_dict(verdict: str, *, paper_entry_allowed: bool = True) -> dict[str, Any]:
    return {
        "verdict": verdict,
        "verdict_reason": "test",
        "risk_paper_entry": {
            "paper_entry_allowed": paper_entry_allowed,
            "safety_blockers": [],
        },
        "contradictions": {"blocking": [], "warnings": []},
        "provider": {"provider_readiness_state": "CORE_DATA_READY", "provider_status": "OK"},
        "final30": {
            "lock_status": "LOCKED",
            "trade_data_status": "FINAL30_TRADE_DATA_READY",
            "trade_data_ready_count": 30,
            "min_trade_ready_final30": 20,
            "blocker": None,
        },
        "position_monitor": {
            "fast_monitor_status": "NO_OPEN_POSITIONS",
            "monitor_blocking_new_entries": False,
            "open_positions_count": 0,
        },
        "eod": {"session_closed_clean": False},
    }


def test_blocked_verdict_forces_paper_entry_false(monkeypatch):
    import app.runtime_truth_command_unification as u

    monkeypatch.setattr(u, "collect_truth_graph", lambda cfg=None: object())
    monkeypatch.setattr(
        u,
        "truth_graph_to_dict",
        lambda graph: _truth_dict(BLOCKED_PROVIDER_FAILED, paper_entry_allowed=True),
    )
    truth = u.collect_and_render_truth()
    assert truth["canonical_paper_entry_allowed"] is False
    assert BLOCKED_PROVIDER_FAILED in truth["canonical_blockers"]


def test_closed_session_next_action_does_not_start_entries(monkeypatch):
    import app.runtime_truth_command_unification as u

    payload = _truth_dict(CLOSED_SESSION_NO_NEW_ENTRIES, paper_entry_allowed=False)
    payload["eod"]["session_closed_clean"] = True
    monkeypatch.setattr(u, "collect_truth_graph", lambda cfg=None: object())
    monkeypatch.setattr(u, "truth_graph_to_dict", lambda graph: payload)
    truth = u.collect_and_render_truth()
    assert truth["canonical_next_safe_action"] == "NO_NEW_ENTRIES_SESSION_CLOSED"
    assert truth["canonical_verdict"] == "SESSION_CLOSED_CLEAN"
    assert truth["canonical_paper_entry_allowed"] is False
    assert truth["canonical_blockers"] == ["SESSION_CLOSED"]


def test_all_required_canonical_fields_present():
    truth = collect_and_render_truth()
    for key in (
        "canonical_verdict",
        "canonical_blockers",
        "canonical_paper_entry_allowed",
        "canonical_provider_readiness_state",
        "canonical_final30_lock_status",
        "canonical_final30_trade_data_status",
        "canonical_runtime_contradictions",
        "canonical_fast_monitor_status",
        "canonical_session_closed_clean",
        "canonical_next_safe_action",
        "RUNTIME_TRUTH_SOURCE",
    ):
        assert key in truth


# ======================================================================
# inject_canonical_truth
# ======================================================================


def test_inject_canonical_truth_adds_fields():
    output: dict[str, Any] = {"existing": "value"}
    result = inject_canonical_truth(output)
    assert result["existing"] == "value"
    assert "canonical_verdict" in result
    assert "RUNTIME_TRUTH_SOURCE" in result
    assert result["RUNTIME_TRUTH_SOURCE"] == "RuntimeTruthGraph"


def test_inject_canonical_truth_overwrites_stale_canonical_field():
    output: dict[str, Any] = {"canonical_verdict": "CUSTOM"}
    result = inject_canonical_truth(output)
    assert result["canonical_verdict"] != "CUSTOM"


def test_inject_canonical_truth_blockers_list():
    output: dict[str, Any] = {}
    result = inject_canonical_truth(output)
    assert isinstance(result.get("canonical_blockers"), list)


# ======================================================================
# nse-start-now false GREEN protection (testing the logic, not the full command)
# ======================================================================


def test_false_green_override_logic():
    """Simulate the nse-start-now false GREEN override logic."""
    from app.runtime_truth_command_unification import is_green_forbidden

    local_verdict = "GREEN_READY_PAPER_RUNTIME_ACTIVE"
    canonical_verdict = BLOCKED_PROVIDER_FAILED

    should_override = local_verdict.startswith("GREEN") and is_green_forbidden(canonical_verdict)
    assert should_override is True

    final = canonical_verdict if should_override else local_verdict
    assert final == BLOCKED_PROVIDER_FAILED


def test_green_not_overridden_when_canonical_green():
    local_verdict = "GREEN_READY_PAPER_RUNTIME_ACTIVE"
    canonical_verdict = GREEN_READY_PAPER_ENTRY_ALLOWED

    should_override = local_verdict.startswith("GREEN") and is_green_forbidden(canonical_verdict)
    assert should_override is False


def test_green_overridden_when_canonical_yellow():
    local_verdict = "GREEN_SESSION_CLOSED"
    canonical_verdict = YELLOW_NO_VALID_SETUP

    should_override = local_verdict.startswith("GREEN") and is_green_forbidden(canonical_verdict)
    assert should_override is True


# ======================================================================
# RuntimeTruthGraph is importable and produces consistent verdict types
# ======================================================================


def test_runtime_truth_graph_collectable():
    from app.runtime_truth_graph import collect_truth_graph

    graph = collect_truth_graph()
    assert graph.verdict in (
        GREEN_READY_PAPER_ENTRY_ALLOWED,
        YELLOW_NO_VALID_SETUP,
        BLOCKED_PROVIDER_FAILED,
        BLOCKED_FINAL30_TRADE_DATA_INSUFFICIENT,
        BLOCKED_FAST_MONITOR_STALE,
        BLOCKED_RUNTIME_CONTRADICTION,
        CLOSED_SESSION_NO_NEW_ENTRIES,
        UNKNOWN_NEEDS_OPERATOR_REVIEW,
    )


def test_canonical_verdict_matches_collected():
    truth = collect_and_render_truth()
    from app.runtime_truth_graph import collect_truth_graph

    graph = collect_truth_graph()
    assert truth["canonical_verdict"] == graph.verdict
