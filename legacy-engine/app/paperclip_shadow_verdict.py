from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone, timedelta
from typing import Any

from app.paperclip_agent_os import CP2_COUNCIL_SIZE, cp2_canonical_agent_ids
from app.paperclip_shadow_council import (
    VOTE_APPROVE,
    VOTE_REJECT,
    VOTE_VETO,
    VOTE_ABSTAIN,
    VOTE_REPORT,
    compute_votes_hash,
    filter_legacy_agents,
)

IST = timezone(timedelta(hours=5, minutes=30))
VERDICT_SCHEMA_VERSION = "1.0.0"

REQUIRED_QUORUM_FACTOR = 0.5


def _ist_now() -> str:
    return datetime.now(IST).isoformat(timespec="seconds")


def _ist_future(minutes: int = 30) -> str:
    return (datetime.now(IST) + timedelta(minutes=minutes)).isoformat(timespec="seconds")


def _count_votes(votes: list[dict[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = {VOTE_APPROVE: 0, VOTE_REJECT: 0, VOTE_VETO: 0, VOTE_ABSTAIN: 0, VOTE_REPORT: 0}
    for v in votes:
        vote_type = v.get("vote", VOTE_ABSTAIN)
        if vote_type in counts:
            counts[vote_type] += 1
    return counts


def _veto_agents(votes: list[dict[str, Any]]) -> list[str]:
    return [v["agent_id"] for v in votes if v.get("vote") == VOTE_VETO]


def _blocking_agents(votes: list[dict[str, Any]]) -> list[str]:
    blocking = []
    for v in votes:
        if v.get("blockers"):
            blocking.append(v["agent_id"])
    return blocking


def _criteria_passed(votes: list[dict[str, Any]]) -> list[str]:
    return [v["agent_id"] for v in votes if v.get("vote") in (VOTE_APPROVE, VOTE_REPORT)]


def _criteria_failed(votes: list[dict[str, Any]]) -> list[str]:
    return [v["agent_id"] for v in votes if v.get("vote") in (VOTE_REJECT, VOTE_VETO)]


def _quorum_met(votes: list[dict[str, Any]]) -> tuple[bool, int, int]:
    canonical = cp2_canonical_agent_ids()
    valid_votes = [v for v in votes if v["agent_id"] in canonical]
    voted = sum(1 for v in valid_votes if v.get("vote") not in (VOTE_ABSTAIN,))
    required = max(1, int(CP2_COUNCIL_SIZE * REQUIRED_QUORUM_FACTOR))
    return voted >= required, voted, required


def _aggregate_entry_verdict(
    votes: list[dict[str, Any]],
    fact_packet: dict[str, Any],
) -> tuple[str, list[str], list[str]]:
    veto = _veto_agents(votes)
    if veto:
        return ("NO_TRADE_SHADOW", veto, _blocking_agents(votes))

    entry_votes = [v for v in votes if v["agent_id"] in (
        "data_freshness", "market_regime", "strategy_selection",
        "entry_quality", "liquidity", "risk", "capital",
        "compliance_scope_kill_switch",
    )]
    rejects = [v for v in entry_votes if v.get("vote") in (VOTE_REJECT, VOTE_VETO)]
    approves = [v for v in entry_votes if v.get("vote") == VOTE_APPROVE]

    if rejects:
        return ("NO_TRADE_SHADOW", [v["agent_id"] for v in rejects], _blocking_agents(entry_votes))

    if approves:
        return ("ENTER_SHADOW", [], [])

    return ("NO_TRADE_SHADOW", [], ["insufficient approval votes"])


def _aggregate_exit_verdict(
    votes: list[dict[str, Any]],
    fact_packet: dict[str, Any],
) -> tuple[str, list[str], list[str]]:
    positions = fact_packet.get("position_facts", {})
    if not positions:
        return ("HOLD_SHADOW", [], [])

    exit_trigger_keys = {
        "exit_signal", "stop_hit", "target_hit", "gap_exit",
        "slippage_exit", "smart_exit", "eod_exit_due",
    }
    triggered = [
        str(symbol)
        for symbol, facts in positions.items()
        if isinstance(facts, dict) and any(bool(facts.get(key)) for key in exit_trigger_keys)
    ]
    if triggered:
        return ("EXIT_SHADOW", [], [f"exit trigger: {symbol}" for symbol in triggered])
    return ("HOLD_SHADOW", [], ["no exit trigger"])


def aggregate_verdict(
    fact_packet: dict[str, Any],
    votes: list[dict[str, Any]],
) -> dict[str, Any]:
    canonical_votes = filter_legacy_agents(votes)
    vote_counts = _count_votes(canonical_votes)
    veto_list = _veto_agents(canonical_votes)
    blocking_list = _blocking_agents(canonical_votes)
    passed = _criteria_passed(canonical_votes)
    failed = _criteria_failed(canonical_votes)
    quorum_ok, quorum_count, quorum_required = _quorum_met(canonical_votes)

    entry_action, entry_blockers, entry_warnings = _aggregate_entry_verdict(canonical_votes, fact_packet)
    exit_action, exit_blockers, exit_warnings = _aggregate_exit_verdict(canonical_votes, fact_packet)

    has_positions = bool(fact_packet.get("position_facts", {}))

    if veto_list:
        action = "NO_TRADE_SHADOW"
    elif has_positions:
        action = exit_action
    elif entry_action in ("ENTER_SHADOW",):
        action = entry_action
    else:
        action = entry_action

    all_blockers = list(set(blocking_list + entry_warnings + exit_warnings))
    all_warnings = list(set(
        (entry_blockers if isinstance(entry_blockers, list) else []) +
        (exit_blockers if isinstance(exit_blockers, list) else [])
    ))

    warnings = all_warnings
    blockers = all_blockers

    if not quorum_ok:
        action = "REPORT_ONLY"
        blockers.append(f"quorum not met: {quorum_count}/{quorum_required}")

    votes_hash = compute_votes_hash(canonical_votes)
    verdict_id_raw = fact_packet.get("fact_id", "") + str(action) + votes_hash
    verdict_id = hashlib.sha256(verdict_id_raw.encode("utf-8")).hexdigest()[:16]

    verdict: dict[str, Any] = {
        "verdict_schema_version": VERDICT_SCHEMA_VERSION,
        "verdict_id": verdict_id,
        "verdict_hash": "",
        "shadow_only": True,
        "action_effect": "NONE",
        "action": action,
        "fact_id": fact_packet.get("fact_id", ""),
        "fact_hash": fact_packet.get("fact_hash", ""),
        "manifest_version": "26",
        "council_version": str(CP2_COUNCIL_SIZE),
        "run_id": fact_packet.get("run_id", ""),
        "session_id": fact_packet.get("session_id", ""),
        "cycle_id": fact_packet.get("cycle_id", ""),
        "candidate_id": "",
        "symbol": "",
        "votes_hash": votes_hash,
        "agent_votes": canonical_votes,
        "blocking_agents": blocking_list,
        "veto_agents": veto_list,
        "quorum_result": {
            "quorum_met": quorum_ok,
            "voting_members": quorum_count,
            "required_members": quorum_required,
            "total_council_size": CP2_COUNCIL_SIZE,
        },
        "criteria_passed": passed,
        "criteria_failed": failed,
        "warnings": warnings,
        "blockers": blockers,
        "issued_at_ist": _ist_now(),
        "expires_at_ist": _ist_future(30),
    }

    verdict["verdict_hash"] = compute_verdict_hash(verdict)
    return verdict


def compute_verdict_hash(verdict: dict[str, Any]) -> str:
    core = {
        k: v for k, v in verdict.items()
        if k not in ("verdict_hash", "agent_votes", "issued_at_ist", "expires_at_ist")
    }
    canonical = json.dumps(core, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
