from __future__ import annotations

from typing import Any

CP2_CANONICAL_AGENTS: list[dict[str, Any]] = [
    {
        "agent_id": "council_orchestrator",
        "agent_name": "Council Orchestrator",
        "agent_version": "1.0.0",
        "role": "COORDINATOR",
        "canonical": True,
        "allowed_phases": ["ALL"],
        "action_effect": "NONE",
        "shadow_only": True,
        "description": "Orchestrates the Paperclip Agent OS shadow council.",
    },
    {
        "agent_id": "data_freshness",
        "agent_name": "Data Freshness Guardian",
        "agent_version": "1.0.0",
        "role": "GUARDIAN",
        "canonical": True,
        "allowed_phases": ["ALL"],
        "action_effect": "NONE",
        "shadow_only": True,
        "description": "Validates fact packet timestamps are fresh.",
    },
    {
        "agent_id": "market_regime",
        "agent_name": "Market Regime Classifier",
        "agent_version": "1.0.0",
        "role": "ADVISORY",
        "canonical": True,
        "allowed_phases": ["OBSERVATION", "STRATEGY_SELECTION"],
        "action_effect": "NONE",
        "shadow_only": True,
        "description": "Classifies market regime from fact packet.",
    },
    {
        "agent_id": "strategy_selection",
        "agent_name": "Strategy Selection Agent",
        "agent_version": "1.0.0",
        "role": "ADVISORY",
        "canonical": True,
        "allowed_phases": ["STRATEGY_SELECTION", "CANDIDATE_CREATION"],
        "action_effect": "NONE",
        "shadow_only": True,
        "description": "Evaluates strategy fit based on regime and facts.",
    },
    {
        "agent_id": "entry_quality",
        "agent_name": "Entry Quality Assessor",
        "agent_version": "1.0.0",
        "role": "ADVISORY",
        "canonical": True,
        "allowed_phases": ["APPROVAL_REVIEW"],
        "action_effect": "NONE",
        "shadow_only": True,
        "description": "Assesses entry quality for candidates.",
    },
    {
        "agent_id": "liquidity",
        "agent_name": "Liquidity Guardian",
        "agent_version": "1.0.0",
        "role": "ADVISORY",
        "canonical": True,
        "allowed_phases": ["APPROVAL_REVIEW"],
        "action_effect": "NONE",
        "shadow_only": True,
        "description": "Evaluates liquidity conditions from fact packet.",
    },
    {
        "agent_id": "risk",
        "agent_name": "Risk Sovereign",
        "agent_version": "1.0.0",
        "role": "BLOCKING",
        "canonical": True,
        "allowed_phases": ["RISK_REVIEW", "APPROVAL_REVIEW"],
        "action_effect": "NONE",
        "shadow_only": True,
        "description": "Shadow risk assessment using fact packet.",
    },
    {
        "agent_id": "capital",
        "agent_name": "Capital Allocation Agent",
        "agent_version": "1.0.0",
        "role": "BLOCKING",
        "canonical": True,
        "allowed_phases": ["CAPITAL_REVIEW", "APPROVAL_REVIEW"],
        "action_effect": "NONE",
        "shadow_only": True,
        "description": "Shadow capital allocation review.",
    },
    {
        "agent_id": "compliance_scope_kill_switch",
        "agent_name": "Compliance Scope & Kill Switch",
        "agent_version": "1.0.0",
        "role": "BLOCKING",
        "canonical": True,
        "allowed_phases": ["COMPLIANCE_REVIEW", "APPROVAL_REVIEW", "POSITION_MONITORING"],
        "action_effect": "NONE",
        "shadow_only": True,
        "description": "Shadow compliance scope and kill switch review.",
    },
    {
        "agent_id": "entry_committee",
        "agent_name": "Entry Committee",
        "agent_version": "1.0.0",
        "role": "DECISION",
        "canonical": True,
        "allowed_phases": ["APPROVAL_REVIEW"],
        "action_effect": "NONE",
        "shadow_only": True,
        "description": "Aggregates entry votes into shadow entry verdict.",
    },
    {
        "agent_id": "position_protection",
        "agent_name": "Position Protection Agent",
        "agent_version": "1.0.0",
        "role": "GUARDIAN",
        "canonical": True,
        "allowed_phases": ["POSITION_MONITORING"],
        "action_effect": "NONE",
        "shadow_only": True,
        "description": "Monitors open positions from fact packet.",
    },
    {
        "agent_id": "exit_committee",
        "agent_name": "Exit Committee",
        "agent_version": "1.0.0",
        "role": "DECISION",
        "canonical": True,
        "allowed_phases": ["POSITION_MONITORING", "TIME_EXIT_REVIEW"],
        "action_effect": "NONE",
        "shadow_only": True,
        "description": "Aggregates exit votes into shadow exit verdict.",
    },
    {
        "agent_id": "journal_reporting",
        "agent_name": "Journal & Reporting Agent",
        "agent_version": "1.0.0",
        "role": "REPORTING",
        "canonical": True,
        "allowed_phases": ["ALL"],
        "action_effect": "NONE",
        "shadow_only": True,
        "description": "Shadow journal and reporting.",
    },
    {
        "agent_id": "learning_research",
        "agent_name": "Learning & Research Agent",
        "agent_version": "1.0.0",
        "role": "REPORTING",
        "canonical": True,
        "allowed_phases": ["ALL"],
        "action_effect": "NONE",
        "shadow_only": True,
        "description": "Shadow learning and research observations.",
    },
]

CP2_CANONICAL_AGENT_IDS: list[str] = [a["agent_id"] for a in CP2_CANONICAL_AGENTS]
CP2_CANONICAL_AGENT_NAMES: list[str] = [a["agent_name"] for a in CP2_CANONICAL_AGENTS]
CP2_COUNCIL_SIZE = len(CP2_CANONICAL_AGENTS)


def cp2_canonical_agent_ids() -> set[str]:
    return set(CP2_CANONICAL_AGENT_IDS)


def cp2_canonical_agent_names() -> list[str]:
    return list(CP2_CANONICAL_AGENT_NAMES)


def is_cp2_canonical(agent_id: str) -> bool:
    return agent_id in CP2_CANONICAL_AGENT_IDS


def is_shadow_council_member(agent_id: str) -> bool:
    return is_cp2_canonical(agent_id)


def legacy_agents_ignored_note() -> str:
    return (
        "Legacy Paperclip UI agents (approximately 41 records) are preserved for audit only "
        "and are IGNORED_FOR_RUNTIME_AUTHORITY. They are not part of the CP2 Paperclip Agent OS "
        "14-agent shadow council. No legacy agent can vote in CP2 shadow proceedings."
    )
