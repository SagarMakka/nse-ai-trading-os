from __future__ import annotations

from datetime import datetime, timezone, timedelta
from typing import Any

from app.paperclip_agent_os import (
    CP2_CANONICAL_AGENTS,
    cp2_canonical_agent_ids,
)
from app.paperclip_fact_packet import FACT_PACKET_SCHEMA_VERSION

IST = timezone(timedelta(hours=5, minutes=30))

VOTE_APPROVE = "APPROVE"
VOTE_REJECT = "REJECT"
VOTE_VETO = "VETO"
VOTE_ABSTAIN = "ABSTAIN"
VOTE_REPORT = "REPORT"

VALID_VOTES = {VOTE_APPROVE, VOTE_REJECT, VOTE_VETO, VOTE_ABSTAIN, VOTE_REPORT}


def _ist_now() -> str:
    return datetime.now(IST).isoformat(timespec="seconds")


def _freshness_seconds(packet: dict[str, Any]) -> float | None:
    try:
        issued = datetime.fromisoformat(packet.get("issued_at_ist", ""))
        now = datetime.now(IST)
        return (now - issued).total_seconds()
    except (ValueError, TypeError):
        return None


def _market_phase(packet: dict[str, Any]) -> str:
    return str(packet.get("market_phase", "UNKNOWN"))


def _final30_symbols(packet: dict[str, Any]) -> set[str]:
    return set(packet.get("final30_symbols", []))


def _symbol_facts(packet: dict[str, Any]) -> dict[str, Any]:
    return packet.get("symbol_facts", {})


def _position_facts(packet: dict[str, Any]) -> dict[str, Any]:
    return packet.get("position_facts", {})


def _risk_limit_facts(packet: dict[str, Any]) -> dict[str, Any]:
    return packet.get("risk_limit_facts", {})


def _provider_readiness_facts(packet: dict[str, Any]) -> dict[str, Any]:
    return packet.get("provider_readiness_facts", {})


def _runtime_blockers(packet: dict[str, Any]) -> list[str]:
    return packet.get("runtime_blockers", [])


def _vote_for_agent(
    agent_def: dict[str, Any],
    packet: dict[str, Any],
) -> dict[str, Any]:
    agent_id = agent_def["agent_id"]
    fact_id = packet.get("fact_id", "")
    fact_hash = packet.get("fact_hash", "")
    phase = _market_phase(packet)

    vote, confidence, reason_codes, warnings, blockers = _determine_vote(
        agent_id, packet
    )

    return {
        "agent_id": agent_id,
        "agent_name": agent_def["agent_name"],
        "agent_version": agent_def.get("agent_version", "0.0.0"),
        "fact_id": fact_id,
        "fact_hash": fact_hash,
        "phase": phase,
        "vote": vote,
        "confidence": confidence,
        "reason_codes": reason_codes,
        "warnings": warnings,
        "blockers": blockers,
        "action_effect": "NONE",
        "shadow_only": True,
        "created_at_ist": _ist_now(),
    }


def _blank_vote(agent_def: dict[str, Any], packet: dict[str, Any]) -> dict[str, Any]:
    return {
        "agent_id": agent_def["agent_id"],
        "agent_name": agent_def["agent_name"],
        "agent_version": agent_def.get("agent_version", "0.0.0"),
        "fact_id": packet.get("fact_id", ""),
        "fact_hash": packet.get("fact_hash", ""),
        "phase": _market_phase(packet),
        "vote": VOTE_ABSTAIN,
        "confidence": 0.0,
        "reason_codes": ["AGENT_NOT_IN_ALLOWLIST"],
        "warnings": [],
        "blockers": [],
        "action_effect": "NONE",
        "shadow_only": True,
        "created_at_ist": _ist_now(),
    }


def _determine_vote(
    agent_id: str,
    packet: dict[str, Any],
) -> tuple[str, float, list[str], list[str], list[str]]:
    phase = _market_phase(packet)
    blockers = _runtime_blockers(packet)
    final30 = _final30_symbols(packet)
    symbols = _symbol_facts(packet)
    positions = _position_facts(packet)
    risk = _risk_limit_facts(packet)
    provider = _provider_readiness_facts(packet)

    if agent_id == "council_orchestrator":
        return VOTE_ABSTAIN, 1.0, ["ORCHESTRATOR_OBSERVING"], [], []

    if agent_id == "data_freshness":
        fresh_sec = _freshness_seconds(packet)
        if fresh_sec is None:
            return VOTE_VETO, 0.0, ["FRESHNESS_UNKNOWN"], ["fact timestamp missing"], ["no_issued_at"]
        if fresh_sec > 300:
            return VOTE_VETO, 0.3, ["FACTS_STALE"], [f"fact packet is {fresh_sec:.0f}s old"], ["stale_data"]
        return VOTE_APPROVE, 0.95, ["FACTS_FRESH"], [], []

    if agent_id == "market_regime":
        if phase in ("FIXTURE_MODE", "OBSERVATION", "MARKET_OPEN"):
            return VOTE_APPROVE, 0.8, ["REGIME_OBSERVED"], [], []
        return VOTE_REJECT, 0.5, ["REGIME_UNKNOWN"], [f"unexpected phase: {phase}"], []

    if agent_id == "strategy_selection":
        if symbols:
            return VOTE_APPROVE, 0.85, ["SYMBOLS_AVAILABLE"], [], []
        return VOTE_ABSTAIN, 0.5, ["NO_SYMBOLS"], ["no symbols in fact packet"], []

    if agent_id == "entry_quality":
        if symbols and all(s in symbols for s in final30):
            return VOTE_APPROVE, 0.8, ["ENTRY_QUALITY_NOMINAL"], [], []
        return VOTE_REJECT, 0.4, ["ENTRY_QUALITY_MISSING"], ["symbols missing from facts"], []

    if agent_id == "liquidity":
        if symbols:
            low_liquidity = [
                s for s, f in symbols.items()
                if isinstance(f, dict) and f.get("avg_trade_value", 0) < 100000
            ]
            if low_liquidity:
                return VOTE_REJECT, 0.6, ["LOW_LIQUIDITY"], [f"low liquidity: {low_liquidity}"], []
            return VOTE_APPROVE, 0.9, ["LIQUIDITY_OK"], [], []
        return VOTE_ABSTAIN, 0.5, ["NO_SYMBOLS"], [], []

    if agent_id == "risk":
        current_drawdown = risk.get("current_drawdown", 0)
        max_daily_loss = risk.get("max_daily_loss", float("inf"))
        if current_drawdown and max_daily_loss and current_drawdown >= max_daily_loss:
            return VOTE_VETO, 0.2, ["MAX_LOSS_REACHED"], ["daily loss limit hit"], ["max_daily_loss_exceeded"]
        if blockers:
            return VOTE_REJECT, 0.4, ["RUNTIME_BLOCKERS"], blockers, blockers
        return VOTE_APPROVE, 0.9, ["RISK_OK"], [], []

    if agent_id == "capital":
        used_margin = risk.get("current_used_margin", 0)
        max_position = risk.get("max_position_size", float("inf"))
        if used_margin and max_position and used_margin >= max_position:
            return VOTE_REJECT, 0.3, ["CAPITAL_EXHAUSTED"], ["position limit reached"], ["max_position_exceeded"]
        return VOTE_APPROVE, 0.9, ["CAPITAL_OK"], [], []

    if agent_id == "compliance_scope_kill_switch":
        if phase == "FIXTURE_MODE":
            return VOTE_APPROVE, 1.0, ["FIXTURE_MODE_OK"], [], []
        has_non_final30 = any(s not in final30 for s in symbols) if symbols else False
        if has_non_final30:
            return VOTE_VETO, 0.1, ["NON_FINAL30_SYMBOLS"], ["symbols outside Final30 scope"], ["scope_violation"]
        if not final30:
            return VOTE_REJECT, 0.3, ["EMPTY_FINAL30"], ["no Final30 symbols defined"], []
        if not provider.get("provider_ready", False) and phase not in ("FIXTURE_MODE",):
            return VOTE_REJECT, 0.4, ["PROVIDER_NOT_READY"], ["data provider not ready"], ["provider_unavailable"]
        return VOTE_APPROVE, 0.95, ["COMPLIANCE_OK"], [], []

    if agent_id == "entry_committee":
        return VOTE_ABSTAIN, 1.0, ["ENTRY_COMMITTEE_DECISION_DEFERRED"], [], []

    if agent_id == "position_protection":
        if positions:
            return VOTE_REPORT, 0.8, ["POSITIONS_MONITORED"], [f"{len(positions)} open position(s)"], []
        return VOTE_REPORT, 1.0, ["NO_OPEN_POSITIONS"], [], []

    if agent_id == "exit_committee":
        if positions:
            return VOTE_ABSTAIN, 0.7, ["EXIT_COMMITTEE_DEFERRED"], [f"{len(positions)} position(s) to evaluate"], []
        return VOTE_ABSTAIN, 1.0, ["EXIT_COMMITTEE_NO_POSITIONS"], [], []

    if agent_id == "journal_reporting":
        return VOTE_REPORT, 1.0, ["JOURNAL_REPORT"], [], []

    if agent_id == "learning_research":
        return VOTE_REPORT, 0.9, ["LEARNING_OBSERVATION"], [], []

    return VOTE_ABSTAIN, 0.0, ["UNKNOWN_AGENT"], ["agent not recognized"], []


def create_shadow_votes(
    fact_packet: dict[str, Any],
    allowlist: set[str] | None = None,
) -> list[dict[str, Any]]:
    if allowlist is None:
        allowlist = cp2_canonical_agent_ids()

    votes: list[dict[str, Any]] = []
    for agent_def in CP2_CANONICAL_AGENTS:
        if agent_def["agent_id"] in allowlist:
            votes.append(_vote_for_agent(agent_def, fact_packet))
    return votes


def filter_legacy_agents(votes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    canonical = cp2_canonical_agent_ids()
    seen: set[str] = set()
    filtered: list[dict[str, Any]] = []
    for vote in votes:
        agent_id = vote.get("agent_id")
        if agent_id not in canonical or agent_id in seen:
            continue
        seen.add(agent_id)
        filtered.append(vote)
    return filtered


def compute_votes_hash(votes: list[dict[str, Any]]) -> str:
    import hashlib, json
    clean = []
    for v in votes:
        c = {k: v[k] for k in ("agent_id", "vote", "confidence", "reason_codes", "warnings", "blockers") if k in v}
        clean.append(c)
    canonical = json.dumps(clean, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
