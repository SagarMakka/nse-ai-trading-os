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
    collect_truth_graph,
    truth_graph_to_dict,
)

BLOCKED_VERDICTS: frozenset[str] = frozenset({
    BLOCKED_PROVIDER_FAILED,
    BLOCKED_FINAL30_TRADE_DATA_INSUFFICIENT,
    BLOCKED_FAST_MONITOR_STALE,
    BLOCKED_RUNTIME_CONTRADICTION,
    CLOSED_SESSION_NO_NEW_ENTRIES,
    UNKNOWN_NEEDS_OPERATOR_REVIEW,
})

RUNTIME_TRUTH_SOURCE = "RuntimeTruthGraph"


def is_green_forbidden(verdict: str) -> bool:
    """Return True if the canonical verdict must never display GREEN."""
    return is_blocked_or_yellow(verdict)


def is_blocked_or_yellow(verdict: str) -> bool:
    """Return True if the canonical verdict prevents new paper entries."""
    return verdict in BLOCKED_VERDICTS or verdict == YELLOW_NO_VALID_SETUP


def collect_and_render_truth(cfg: Any = None) -> dict[str, Any]:
    """Collect the canonical RuntimeTruthGraph and return a standardized
    dict of the fields that every operator/status command must agree on.

    This is the single source of truth for CP4 command unification.
    """
    graph = collect_truth_graph(cfg)
    data = truth_graph_to_dict(graph)

    canonical_verdict = data["verdict"]
    canonical_blockers = list(data["risk_paper_entry"]["safety_blockers"] or [])
    if data["contradictions"]["blocking"]:
        for c in data["contradictions"]["blocking"]:
            if c not in canonical_blockers:
                canonical_blockers.append(c)

    if canonical_verdict == CLOSED_SESSION_NO_NEW_ENTRIES:
        canonical_blockers = ["SESSION_CLOSED"]

    if canonical_verdict in BLOCKED_VERDICTS and not canonical_blockers:
        canonical_blockers.append(canonical_verdict)

    canonical_paper_entry_allowed = bool(data["risk_paper_entry"]["paper_entry_allowed"])
    if is_blocked_or_yellow(canonical_verdict):
        canonical_paper_entry_allowed = False

    if canonical_verdict == GREEN_READY_PAPER_ENTRY_ALLOWED:
        next_action = "nse-paper-check"
    elif canonical_verdict == CLOSED_SESSION_NO_NEW_ENTRIES:
        next_action = "NO_NEW_ENTRIES_SESSION_CLOSED"
    elif canonical_verdict == YELLOW_NO_VALID_SETUP:
        next_action = "nse-market-open-validation --paper --hydrate-and-validate"
    elif canonical_verdict == BLOCKED_FAST_MONITOR_STALE:
        next_action = "nse-paper-watch --once"
    elif canonical_verdict in (BLOCKED_PROVIDER_FAILED, BLOCKED_FINAL30_TRADE_DATA_INSUFFICIENT):
        next_action = "nse-market-open-validation --paper --hydrate-and-validate"
    else:
        next_action = "nse-market-open-validation --paper --hydrate-and-validate"

    return {
        "canonical_verdict": canonical_verdict,
        "canonical_verdict_reason": data["verdict_reason"],
        "canonical_paper_entry_allowed": canonical_paper_entry_allowed,
        "canonical_blockers": canonical_blockers,
        "canonical_provider_readiness_state": data["provider"]["provider_readiness_state"],
        "canonical_provider_status": data["provider"]["provider_status"],
        "canonical_final30_lock_status": data["final30"]["lock_status"],
        "canonical_final30_trade_data_status": data["final30"]["trade_data_status"],
        "canonical_final30_trade_data_ready_count": data["final30"]["trade_data_ready_count"],
        "canonical_min_trade_ready_final30": data["final30"]["min_trade_ready_final30"],
        "canonical_final30_blocker": data["final30"]["blocker"],
        "canonical_runtime_contradictions": list(data["contradictions"]["blocking"] or []),
        "canonical_fast_monitor_status": data["position_monitor"]["fast_monitor_status"],
        "canonical_fast_monitor_blocking": data["position_monitor"]["monitor_blocking_new_entries"],
        "canonical_session_closed_clean": data["eod"]["session_closed_clean"],
        "canonical_open_positions_count": data["position_monitor"]["open_positions_count"],
        "canonical_next_safe_action": next_action,
        "RUNTIME_TRUTH_SOURCE": RUNTIME_TRUTH_SOURCE,
    }


def inject_canonical_truth(output: dict[str, Any], cfg: Any = None) -> dict[str, Any]:
    """Inject canonical RuntimeTruthGraph fields into an existing command
    output dict. Adds fields with 'canonical_' prefix plus RUNTIME_TRUTH_SOURCE.

    Existing non-canonical command keys keep their format. Canonical fields are
    always sourced from RuntimeTruthGraph so callers cannot preserve stale truth.
    """
    canonical = collect_and_render_truth(cfg)
    for key, value in canonical.items():
        output[key] = value
    return output
