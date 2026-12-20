from __future__ import annotations

from typing import Any

CANONICAL_PAPERCLIP_AGENTS: list[dict[str, Any]] = [
    {
        "agent_id": "chief_trading_officer",
        "canonical_name": "Chief Trading Officer",
        "aliases": ["CEO", "ceo"],
        "authority": "BLOCKING",
        "runtime_status": "AUTHORITATIVE",
        "allowed_phases": ["PRE_MARKET_CHECK", "APPROVAL_REVIEW", "PAPER_EXECUTION", "EOD_REVIEW"],
        "can_mutate_state": True,
        "can_touch_order_path": False,
        "description": "Final trading authority. Root of reporting chain. Required consensus agent.",
        "source": "war_room_os",
    },
    {
        "agent_id": "cto",
        "canonical_name": "CTO",
        "aliases": ["Chief Technology Officer"],
        "authority": "BLOCKING",
        "runtime_status": "AUTHORITATIVE",
        "allowed_phases": ["PRE_MARKET_CHECK", "APPROVAL_REVIEW", "SESSION_CLOSED"],
        "can_mutate_state": True,
        "can_touch_order_path": False,
        "description": "System safety and orchestration. Reports to Chief Trading Officer.",
        "source": "war_room_os",
    },
    {
        "agent_id": "market_scanner_agent",
        "canonical_name": "Market Scanner Agent",
        "aliases": ["Scanner Agent", "scanner"],
        "authority": "ADVISORY",
        "runtime_status": "AUTHORITATIVE",
        "allowed_phases": ["DISCOVERY_SCAN"],
        "can_mutate_state": False,
        "can_touch_order_path": False,
        "description": "Scans market universe for trading opportunities. Reports to CTO.",
        "source": "war_room_os",
    },
    {
        "agent_id": "market_regime_classifier_agent",
        "canonical_name": "Market Regime Classifier Agent",
        "aliases": ["Regime Classifier", "regime"],
        "authority": "ADVISORY",
        "runtime_status": "AUTHORITATIVE",
        "allowed_phases": ["MARKET_OPEN_OBSERVATION", "STRATEGY_SELECTION"],
        "can_mutate_state": False,
        "can_touch_order_path": False,
        "description": "Classifies market regime state. Reports to Strategy Arbiter Agent.",
        "source": "war_room_os",
    },
    {
        "agent_id": "strategy_arbiter_agent",
        "canonical_name": "Strategy Arbiter Agent",
        "aliases": ["Strategy Arbiter", "strategy-arbiter"],
        "authority": "BLOCKING",
        "runtime_status": "AUTHORITATIVE",
        "allowed_phases": ["STRATEGY_SELECTION", "CANDIDATE_CREATION", "APPROVAL_REVIEW"],
        "can_mutate_state": True,
        "can_touch_order_path": False,
        "description": "Selects strategy and initiates candidate creation. Required consensus agent. Reports to Chief Trading Officer.",
        "source": "war_room_os",
    },
    {
        "agent_id": "risk_sovereign_agent",
        "canonical_name": "Risk Sovereign Agent",
        "aliases": ["Risk Agent", "risk"],
        "authority": "BLOCKING",
        "runtime_status": "AUTHORITATIVE",
        "allowed_phases": ["RISK_REVIEW", "CAPITAL_REVIEW", "APPROVAL_REVIEW"],
        "can_mutate_state": False,
        "can_touch_order_path": False,
        "description": "Risk veto authority. Required consensus agent. Reports to Chief Trading Officer.",
        "source": "war_room_os",
    },
    {
        "agent_id": "capital_allocation_agent",
        "canonical_name": "Capital Allocation Agent",
        "aliases": ["Capital Agent", "capital"],
        "authority": "BLOCKING",
        "runtime_status": "AUTHORITATIVE",
        "allowed_phases": ["CAPITAL_REVIEW", "APPROVAL_REVIEW"],
        "can_mutate_state": False,
        "can_touch_order_path": False,
        "description": "Position sizing and capital verdict. Required consensus agent. Reports to Risk Sovereign Agent.",
        "source": "war_room_os",
    },
    {
        "agent_id": "compliance_kill_switch_agent",
        "canonical_name": "Compliance & Kill Switch Agent",
        "aliases": ["Compliance Agent", "compliance", "Kill Switch Agent"],
        "authority": "BLOCKING",
        "runtime_status": "AUTHORITATIVE",
        "allowed_phases": ["COMPLIANCE_REVIEW", "APPROVAL_REVIEW", "POSITION_MONITORING"],
        "can_mutate_state": True,
        "can_touch_order_path": False,
        "description": "Compliance veto and kill switch review. Required consensus agent. Reports to Chief Trading Officer.",
        "source": "war_room_os",
    },
    {
        "agent_id": "broker_gateway_agent",
        "canonical_name": "Broker Gateway Agent",
        "aliases": ["Broker Agent", "execution", "broker"],
        "authority": "ADVISORY",
        "runtime_status": "AUTHORITATIVE",
        "allowed_phases": ["APPROVAL_REVIEW", "PAPER_EXECUTION"],
        "can_mutate_state": False,
        "can_touch_order_path": False,
        "description": "Paper execution readiness and order reconciliation. Reports to CTO.",
        "source": "war_room_os",
    },
    {
        "agent_id": "trade_journal_agent",
        "canonical_name": "Trade Journal Agent",
        "aliases": ["Journal Agent", "journal"],
        "authority": "REPORTING",
        "runtime_status": "AUTHORITATIVE",
        "allowed_phases": ["POSITION_MONITORING", "EOD_REVIEW", "SESSION_CLOSED"],
        "can_mutate_state": True,
        "can_touch_order_path": False,
        "description": "Audit journal and closed history review. Reports to CTO.",
        "source": "war_room_os",
    },
    {
        "agent_id": "market_close_performance_email_agent",
        "canonical_name": "Market Close Performance Email/Delivery Agent",
        "aliases": ["Performance Email Agent", "EOD Email Agent", "performance-email"],
        "authority": "REPORTING",
        "runtime_status": "AUTHORITATIVE",
        "allowed_phases": ["EOD_REVIEW", "SESSION_CLOSED"],
        "can_mutate_state": False,
        "can_touch_order_path": False,
        "description": "Generates EOD performance summary email. Reports to Trade Journal Agent.",
        "source": "war_room_os",
    },
    {
        "agent_id": "eod_square_off_agent",
        "canonical_name": "EOD Square-Off Agent",
        "aliases": ["Square-Off Agent", "eod-squareoff"],
        "authority": "ADVISORY",
        "runtime_status": "AUTHORITATIVE",
        "allowed_phases": ["EOD_REVIEW", "TIME_EXIT_REVIEW"],
        "can_mutate_state": False,
        "can_touch_order_path": False,
        "description": "Session close flattening review. Reports to Compliance & Kill Switch Agent.",
        "source": "war_room_os",
    },
    {
        "agent_id": "instrument_scope_guard_agent",
        "canonical_name": "Instrument Scope Guard Agent",
        "aliases": ["Scope Guard Agent", "scope-guard"],
        "authority": "BLOCKING",
        "runtime_status": "REGISTRY_ONLY",
        "allowed_phases": ["PRE_MARKET_CHECK", "COMPLIANCE_REVIEW"],
        "can_mutate_state": False,
        "can_touch_order_path": False,
        "description": "NSE_EQ/INTRADAY scope veto. CONDITIONAL_SPECIALIST - activated on demand. Reports to Compliance & Kill Switch Agent.",
        "source": "war_room_os",
    },
    {
        "agent_id": "cmo",
        "canonical_name": "CMO",
        "aliases": ["Chief Marketing Officer", "cmo"],
        "authority": "DISPLAY_ONLY",
        "runtime_status": "DISABLED_FOR_TRADING",
        "allowed_phases": [],
        "can_mutate_state": False,
        "can_touch_order_path": False,
        "description": "Marketing support only. DISABLED_FOR_TRADING. Reports to Chief Trading Officer.",
        "source": "war_room_os",
    },
    {
        "agent_id": "uxdesigner",
        "canonical_name": "UXDesigner",
        "aliases": ["UX Designer", "designer"],
        "authority": "DISPLAY_ONLY",
        "runtime_status": "DISABLED_FOR_TRADING",
        "allowed_phases": [],
        "can_mutate_state": False,
        "can_touch_order_path": False,
        "description": "UI/UX support only. DISABLED_FOR_TRADING. Reports to CTO.",
        "source": "war_room_os",
    },
    {
        "agent_id": "runtime_guardian",
        "canonical_name": "Runtime Guardian",
        "aliases": [],
        "authority": "BLOCKING",
        "runtime_status": "ADVISORY_ONLY",
        "allowed_phases": ["PRE_MARKET_CHECK"],
        "can_mutate_state": False,
        "can_touch_order_path": False,
        "description": "System safety layer agent. Validates runtime integrity at startup.",
        "source": "existing_code",
    },
    {
        "agent_id": "exchange_calendar_guardian",
        "canonical_name": "Exchange Calendar Guardian",
        "aliases": [],
        "authority": "BLOCKING",
        "runtime_status": "ADVISORY_ONLY",
        "allowed_phases": ["PRE_MARKET_CHECK"],
        "can_mutate_state": False,
        "can_touch_order_path": False,
        "description": "System safety layer agent. Validates exchange calendar state.",
        "source": "existing_code",
    },
    {
        "agent_id": "dhan_provider_guardian",
        "canonical_name": "Dhan Provider Guardian",
        "aliases": [],
        "authority": "BLOCKING",
        "runtime_status": "ADVISORY_ONLY",
        "allowed_phases": ["PRE_MARKET_CHECK"],
        "can_mutate_state": False,
        "can_touch_order_path": False,
        "description": "System safety layer agent. Validates Dhan data provider health.",
        "source": "existing_code",
    },
    {
        "agent_id": "kill_switch",
        "canonical_name": "Kill Switch",
        "aliases": ["Emergency Stop"],
        "authority": "BLOCKING",
        "runtime_status": "ADVISORY_ONLY",
        "allowed_phases": ["PRE_MARKET_CHECK", "POSITION_MONITORING", "SESSION_CLOSED"],
        "can_mutate_state": False,
        "can_touch_order_path": False,
        "description": "System safety layer agent. Emergency halt capability.",
        "source": "existing_code",
    },
    {
        "agent_id": "compliance_guard",
        "canonical_name": "Compliance Guard",
        "aliases": [],
        "authority": "BLOCKING",
        "runtime_status": "ADVISORY_ONLY",
        "allowed_phases": ["PRE_MARKET_CHECK", "COMPLIANCE_REVIEW"],
        "can_mutate_state": False,
        "can_touch_order_path": False,
        "description": "System safety layer agent. Compliance pre-flight check.",
        "source": "existing_code",
    },
    {
        "agent_id": "quant_research_lead",
        "canonical_name": "Quant Research Lead",
        "aliases": ["Quant Research Lead Agent", "quant-research"],
        "authority": "ADVISORY",
        "runtime_status": "REGISTRY_ONLY",
        "allowed_phases": ["STRATEGY_SELECTION"],
        "can_mutate_state": False,
        "can_touch_order_path": False,
        "description": "Strategy layer agent. Quant research and strategy development. CONDITIONAL_SPECIALIST.",
        "source": "existing_code",
    },
    {
        "agent_id": "strategy_intelligence_engine",
        "canonical_name": "Strategy Intelligence Engine",
        "aliases": ["Strategy Engine", "strategy"],
        "authority": "ADVISORY",
        "runtime_status": "AUTHORITATIVE",
        "allowed_phases": ["STRATEGY_SELECTION", "CANDIDATE_CREATION"],
        "can_mutate_state": False,
        "can_touch_order_path": False,
        "description": "Evaluates market data and generates strategy candidates. Core runtime component.",
        "source": "existing_code",
    },
    {
        "agent_id": "paper_execution_gate",
        "canonical_name": "Paper Execution Gate",
        "aliases": [],
        "authority": "BLOCKING",
        "runtime_status": "REGISTRY_ONLY",
        "allowed_phases": ["PAPER_EXECUTION"],
        "can_mutate_state": False,
        "can_touch_order_path": False,
        "description": "Execution governance layer agent. Gates paper order execution.",
        "source": "existing_code",
    },
    {
        "agent_id": "live_readiness_approver",
        "canonical_name": "Live Readiness Approver",
        "aliases": [],
        "authority": "BLOCKING",
        "runtime_status": "DISABLED_FOR_TRADING",
        "allowed_phases": [],
        "can_mutate_state": False,
        "can_touch_order_path": False,
        "description": "Execution governance layer agent. Live trading readiness approval. Not active in PAPER mode.",
        "source": "existing_code",
    },
    {
        "agent_id": "live_incident_commander",
        "canonical_name": "Live Incident Commander",
        "aliases": ["Live Incident Commander Agent", "incident-commander"],
        "authority": "REPAIR",
        "runtime_status": "DISABLED_FOR_TRADING",
        "allowed_phases": [],
        "can_mutate_state": False,
        "can_touch_order_path": False,
        "description": "Execution governance layer agent. Incident response for live trading. Not active in PAPER mode.",
        "source": "existing_code",
    },
    {
        "agent_id": "strategy_evolution_agent",
        "canonical_name": "Strategy Evolution Agent",
        "aliases": [],
        "authority": "ADVISORY",
        "runtime_status": "REGISTRY_ONLY",
        "allowed_phases": [],
        "can_mutate_state": False,
        "can_touch_order_path": False,
        "description": "Referenced in reporting.py agent task recommendations. Not in DEFAULT_AGENT_REGISTRY or AGENT_LAYER_BY_NAME.",
        "source": "existing_code",
    },
]

CANONICAL_AGENT_IDS: list[str] = [a["agent_id"] for a in CANONICAL_PAPERCLIP_AGENTS]
CANONICAL_AGENT_NAMES: list[str] = [a["canonical_name"] for a in CANONICAL_PAPERCLIP_AGENTS]
ALL_ALIASES: dict[str, str] = {}
for _a in CANONICAL_PAPERCLIP_AGENTS:
    ALL_ALIASES[_a["canonical_name"]] = _a["agent_id"]
    for _alias in _a["aliases"]:
        ALL_ALIASES[_alias] = _a["agent_id"]


def canonical_agent_ids() -> list[str]:
    return list(CANONICAL_AGENT_IDS)


def canonical_agent_names() -> list[str]:
    return list(CANONICAL_AGENT_NAMES)


def find_canonical_agent_by_name(name: str) -> dict[str, Any] | None:
    canonical_name = ALL_ALIASES.get(name)
    if canonical_name:
        for agent in CANONICAL_PAPERCLIP_AGENTS:
            if agent["agent_id"] == canonical_name:
                return dict(agent)
    for agent in CANONICAL_PAPERCLIP_AGENTS:
        if agent["canonical_name"] == name:
            return dict(agent)
        if name in agent["aliases"]:
            return dict(agent)
    return None


def classify_agent_name(name: str) -> str:
    agent = find_canonical_agent_by_name(name)
    if agent:
        return agent["runtime_status"]
    name_lower = name.lower().replace(" ", "_").replace("&", "and")
    for agent in CANONICAL_PAPERCLIP_AGENTS:
        aid = agent["agent_id"]
        if aid in name_lower or name_lower in aid:
            return agent["runtime_status"]
    return "UNKNOWN"
