from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
from typing import Any
from urllib.request import Request, urlopen
from uuid import uuid4
from zoneinfo import ZoneInfo

from app.agent_bridge import approve_candidate_and_execute, create_candidate, list_candidates
from app.config import load_config
from app.market_session import market_status
from app.market_context import market_context
from app.risk_engine import validate as risk_validate
from app.storage import append_json, read_json, write_json
from app.history_retention import read_json_history_page
from app.paper_auto_approval_state import canonical_paper_auto_approval
from app.strategy_intelligence import evaluate as strategy_intelligence_evaluate

AGENT_REGISTRY_FILE = "war_room_agent_registry.json"
SESSION_FILE = "war_room_session.json"
BOARD_FILE = "war_room_decision_board.json"
AUDIT_FILE = "war_room_audit.json"
SUPERVISOR_FILE = "war_room_supervisor.json"
VOTES_FILE = "war_room_votes.json"
FINAL_DECISIONS_FILE = "war_room_final_decisions.json"
AUTO_APPROVAL_FILE = "war_room_paper_auto_approval.json"

TRADING_BRAIN_GOVERNANCE_VERSION = "NSE-59.2"
AGENT_DECISION_TTL_SECONDS = 300
REQUIRED_CONSENSUS_AGENTS = {
    "Strategy Arbiter Agent",
    "Risk Sovereign Agent",
    "Capital Allocation Agent",
    "Compliance & Kill Switch Agent",
    "Chief Trading Officer",
}
AGENT_LAYER_BY_NAME = {
    "Runtime Guardian": 0,
    "Exchange Calendar Guardian": 0,
    "Dhan Provider Guardian": 0,
    "Kill Switch": 0,
    "Compliance Guard": 0,
    "Chief Trading Officer": 1,
    "CTO": 1,
    "Quant Research Lead": 2,
    "Quant Research Lead Agent": 2,
    "Strategy Intelligence Engine": 2,
    "Strategy Arbiter Agent": 2,
    "Risk Sovereign Agent": 3,
    "Capital Allocation Agent": 3,
    "Paper Execution Gate": 4,
    "Broker Gateway Agent": 4,
    "Live Readiness Approver": 4,
    "Live Incident Commander": 4,
    "Live Incident Commander Agent": 4,
    "CMO": 5,
    "UXDesigner": 5,
}
VOTE_PERMISSION_BY_TYPE = {
    "approve": {"ceo", "cto", "risk", "compliance", "capital", "execution"},
    "create": {"ceo", "cto", "strategy-arbiter", "execution"},
    "risk_veto": {"risk"},
    "compliance_veto": {"compliance", "regulatory-compliance"},
    "scope_veto": {"scope-guard"},
    "veto": {"ceo", "cto", "risk", "compliance", "scope-guard"},
    "reject": {"ceo", "cto", "risk", "compliance", "capital", "execution", "strategy-arbiter"},
    "observe": {"*"},
    "note": {"*"},
}

REPORTING_CHAIN = {
    "Chief Trading Officer": None,
    "CTO": "Chief Trading Officer",
    "Market Scanner Agent": "CTO",
    "Market Regime Classifier Agent": "Strategy Arbiter Agent",
    "Strategy Arbiter Agent": "Chief Trading Officer",
    "Risk Sovereign Agent": "Chief Trading Officer",
    "Capital Allocation Agent": "Risk Sovereign Agent",
    "Compliance & Kill Switch Agent": "Chief Trading Officer",
    "Broker Gateway Agent": "CTO",
    "Trade Journal Agent": "CTO",
    "Market Close Performance Email/Delivery Agent": "Trade Journal Agent",
    "EOD Square-Off Agent": "Compliance & Kill Switch Agent",
    "Instrument Scope Guard Agent": "Compliance & Kill Switch Agent",
    "CMO": "Chief Trading Officer",
    "UXDesigner": "CTO",
}

AGENT_SKILLS = {
    "Chief Trading Officer": ["final_governance_review", "paper_session_command", "no_trade_authority"],
    "CTO": ["runtime_health", "paperclip_recovery_triage", "system_safety_orchestration"],
    "Market Scanner Agent": ["universe_scan", "ltp_freshness_review"],
    "Market Regime Classifier Agent": ["market_regime_label", "session_context"],
    "Strategy Arbiter Agent": ["strategy_selection", "candidate_creation_request"],
    "Risk Sovereign Agent": ["risk_veto", "position_limit_review", "drawdown_guard"],
    "Capital Allocation Agent": ["position_sizing_review", "capital_verdict"],
    "Compliance & Kill Switch Agent": ["compliance_veto", "kill_switch_review", "scope_review"],
    "Broker Gateway Agent": ["paper_execution_readiness", "order_reconciliation"],
    "Trade Journal Agent": ["audit_journal", "closed_history_review"],
    "Market Close Performance Email/Delivery Agent": ["eod_summary"],
    "EOD Square-Off Agent": ["paper_flatten_review"],
    "Instrument Scope Guard Agent": ["nse_eq_intraday_scope_guard"],
    "CMO": ["non_trading_communications"],
    "UXDesigner": ["non_trading_ui_review"],
}

DAILY_PHASES = [
    "PRE_MARKET_CHECK",
    "MARKET_OPEN_OBSERVATION",
    "DISCOVERY_SCAN",
    "STRATEGY_SELECTION",
    "RISK_REVIEW",
    "COMPLIANCE_REVIEW",
    "CAPITAL_REVIEW",
    "CANDIDATE_CREATION",
    "APPROVAL_REVIEW",
    "PAPER_EXECUTION",
    "POSITION_MONITORING",
    "TIME_EXIT_REVIEW",
    "EOD_REVIEW",
    "SESSION_CLOSED",
]

DEFAULT_AGENT_REGISTRY = [
    {"agent_name": "Chief Trading Officer", "department": "Command", "hierarchy_level": 0, "role": "Final trading authority", "activation_type": "DAILY_CORE"},
    {"agent_name": "CTO", "department": "Technology", "hierarchy_level": 1, "role": "System safety and orchestration", "activation_type": "DAILY_CORE"},
    {"agent_name": "Market Scanner Agent", "department": "Market Discovery", "hierarchy_level": 2, "role": "Find opportunities", "activation_type": "DAILY_CORE"},
    {"agent_name": "Market Regime Classifier Agent", "department": "Strategy", "hierarchy_level": 2, "role": "Market state classification", "activation_type": "DAILY_CORE"},
    {"agent_name": "Strategy Arbiter Agent", "department": "Strategy", "hierarchy_level": 2, "role": "Setup vote", "activation_type": "DAILY_CORE"},
    {"agent_name": "Risk Sovereign Agent", "department": "Risk", "hierarchy_level": 2, "role": "Risk veto", "activation_type": "DAILY_CORE"},
    {"agent_name": "Capital Allocation Agent", "department": "Risk", "hierarchy_level": 2, "role": "Sizing vote", "activation_type": "DAILY_CORE"},
    {"agent_name": "Compliance & Kill Switch Agent", "department": "Compliance", "hierarchy_level": 2, "role": "Compliance veto", "activation_type": "DAILY_CORE"},
    {"agent_name": "Broker Gateway Agent", "department": "Execution", "hierarchy_level": 2, "role": "Paper execution readiness", "activation_type": "DAILY_CORE"},
    {"agent_name": "Trade Journal Agent", "department": "Journal & Reporting", "hierarchy_level": 2, "role": "Audit and journaling", "activation_type": "DAILY_CORE"},
    {"agent_name": "Market Close Performance Email/Delivery Agent", "department": "Journal & Reporting", "hierarchy_level": 2, "role": "EOD summary", "activation_type": "DAILY_CORE"},
    {"agent_name": "EOD Square-Off Agent", "department": "Execution", "hierarchy_level": 2, "role": "Session close flattening", "activation_type": "DAILY_CORE"},
    {"agent_name": "Instrument Scope Guard Agent", "department": "Compliance", "hierarchy_level": 2, "role": "NSE_EQ/INTRADAY scope veto", "activation_type": "CONDITIONAL_SPECIALIST"},
    {"agent_name": "CMO", "department": "Support", "hierarchy_level": 3, "role": "Marketing support only", "activation_type": "DISABLED_FOR_TRADING"},
    {"agent_name": "UXDesigner", "department": "Support", "hierarchy_level": 3, "role": "UI/UX support only", "activation_type": "DISABLED_FOR_TRADING"},
]

ROLE_CLASSIFICATION_MAP = {
    "ceo": "DAILY_CORE",
    "cto": "DAILY_CORE",
    "risk": "DAILY_CORE",
    "compliance": "DAILY_CORE",
    "execution": "DAILY_CORE",
    "operator-console": "DAILY_CORE",
    "market-data": "CONDITIONAL_SPECIALIST",
    "capital": "CONDITIONAL_SPECIALIST",
    "liquidity": "CONDITIONAL_SPECIALIST",
    "relative-strength": "CONDITIONAL_SPECIALIST",
    "walkforward": "CONDITIONAL_SPECIALIST",
    "strategy": "CONDITIONAL_SPECIALIST",
    "journal": "SUPPORT",
    "cost-slippage": "CONDITIONAL_SPECIALIST",
    "strategy-arbiter": "CONDITIONAL_SPECIALIST",
    "incident-commander": "SUPPORT",
    "regulatory-compliance": "CONDITIONAL_SPECIALIST",
    "performance-email": "EOD",
    "strategy-lab": "CONDITIONAL_SPECIALIST",
    "data-warehouse": "SUPPORT",
    "eod-squareoff": "EOD",
    "regime": "CONDITIONAL_SPECIALIST",
    "trade-quality": "SUPPORT",
    "error-detective": "SUPPORT",
    "model-risk": "CONDITIONAL_SPECIALIST",
    "experiment-manager": "SUPPORT",
    "event-risk": "CONDITIONAL_SPECIALIST",
    "feature-engineering": "CONDITIONAL_SPECIALIST",
    "position-sizing": "CONDITIONAL_SPECIALIST",
    "scope-guard": "DAILY_CORE",
    "quant-research": "CONDITIONAL_SPECIALIST",
    "designer": "SUPPORT",
    "cmo": "DISABLED_FOR_TRADING",
    "approver": "DISABLED_FOR_TRADING",
    "broker": "SUPPORT",
    "qa": "SUPPORT",
    "monitoring": "SUPPORT",
}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _now_ist() -> str:
    return datetime.now(ZoneInfo("Asia/Kolkata")).isoformat()


def _classification_from_role(role: str) -> str:
    return ROLE_CLASSIFICATION_MAP.get(str(role or "").strip().lower(), "SUPPORT")


def _normalize_role(role: str) -> str:
    return str(role or "").strip().lower()


def _vote_permission(role: str, vote_type: str) -> tuple[bool, str | None]:
    normalized_role = _normalize_role(role)
    normalized_vote = str(vote_type or "").strip().lower()
    allowed = VOTE_PERMISSION_BY_TYPE.get(normalized_vote)
    if not allowed:
        return False, "UNKNOWN_VOTE_TYPE"
    if "*" in allowed or normalized_role in allowed:
        return True, None
    return False, "ROLE_NOT_ALLOWED_FOR_VOTE_TYPE"


def _agent_layer(name: str | None, activation_type: str | None = None) -> int:
    if name in AGENT_LAYER_BY_NAME:
        return AGENT_LAYER_BY_NAME[name]
    if activation_type == "DISABLED_FOR_TRADING":
        return 5
    if activation_type == "SUPPORT":
        return 5
    if activation_type == "EOD":
        return 4
    if activation_type == "DAILY_CORE":
        return 2
    return 3


def _authority_rank(name: str | None, activation_type: str | None = None) -> int:
    layer = _agent_layer(name, activation_type)
    if layer == 0:
        return 100
    if name in {"Compliance & Kill Switch Agent", "Risk Sovereign Agent"}:
        return 90
    if name == "Capital Allocation Agent":
        return 80
    if name in {"Chief Trading Officer", "CTO"}:
        return 70
    if layer == 2:
        return 50
    if layer == 4:
        return 40
    return 0


def _output_schema() -> dict[str, str]:
    return {
        "agent_id": "string",
        "agent_name": "string",
        "role": "string",
        "timestamp_ist": "iso_datetime",
        "input_freshness_seconds": "number",
        "decision": "APPROVE|REJECT|ABSTAIN|VETO|NO_TRADE|BLOCKED",
        "confidence": "number_0_100",
        "reason": "string",
        "blockers": "array",
        "veto": "boolean",
        "requires_escalation": "boolean",
        "escalation_target": "string",
        "allowed_next_action": "string",
        "trading_action_allowed": "boolean",
        "live_action_allowed": "boolean",
        "paper_only_guard": "boolean",
    }


def normalize_agent_decision(payload: dict[str, Any]) -> dict[str, Any]:
    agent_name = str(payload.get("agent_name") or payload.get("agent_id") or "UNKNOWN_AGENT")
    decision = str(payload.get("decision") or payload.get("verdict") or "BLOCKED").upper()
    if decision not in {"APPROVE", "REJECT", "ABSTAIN", "VETO", "NO_TRADE", "BLOCKED"}:
        decision = "BLOCKED"
    blockers = payload.get("blockers") if isinstance(payload.get("blockers"), list) else []
    if decision == "BLOCKED" and not blockers:
        blockers = ["AMBIGUOUS_OR_INVALID_DECISION"]
    return {
        "agent_id": str(payload.get("agent_id") or agent_name),
        "agent_name": agent_name,
        "role": str(payload.get("role") or payload.get("agent_role") or ""),
        "timestamp_ist": str(payload.get("timestamp_ist") or payload.get("timestamp") or _now_ist()),
        "input_freshness_seconds": float(payload.get("input_freshness_seconds") or 0),
        "decision": decision,
        "confidence": float(payload.get("confidence") or 0),
        "reason": str(payload.get("reason") or ""),
        "blockers": blockers,
        "veto": bool(payload.get("veto") or decision == "VETO" or str(payload.get("vote_type", "")).endswith("_veto")),
        "requires_escalation": bool(payload.get("requires_escalation") or decision in {"VETO", "BLOCKED"}),
        "escalation_target": str(payload.get("escalation_target") or REPORTING_CHAIN.get(agent_name) or "Chief Trading Officer"),
        "allowed_next_action": str(payload.get("allowed_next_action") or ("NO_TRADE" if decision in {"VETO", "REJECT", "NO_TRADE", "BLOCKED"} else "CONTINUE_REVIEW")),
        "trading_action_allowed": False,
        "live_action_allowed": False,
        "paper_only_guard": True,
    }


def _decision_is_stale(decision: dict[str, Any]) -> bool:
    return float(decision.get("input_freshness_seconds") or 0) > AGENT_DECISION_TTL_SECONDS


def _paperclip_agents() -> list[dict[str, Any]]:
    api_url = os.environ.get("PAPERCLIP_API_URL")
    company_id = os.environ.get("PAPERCLIP_COMPANY_ID")
    api_key = os.environ.get("PAPERCLIP_API_KEY")
    if not api_url or not company_id or not api_key:
        return []
    req = Request(
        f"{api_url}/api/companies/{company_id}/agents",
        headers={"Authorization": f"Bearer {api_key}"},
    )
    with urlopen(req, timeout=10) as resp:
        parsed = json.loads(resp.read().decode("utf-8"))
    if isinstance(parsed, list):
        return parsed
    return []


def _enrich_agent_row(row: dict[str, Any]) -> dict[str, Any]:
    name = row.get("agent_name")
    enriched = dict(row)
    enriched.setdefault("reports_to", REPORTING_CHAIN.get(name))
    enriched.setdefault("skills", AGENT_SKILLS.get(name, []))
    enriched.setdefault("skill_count", len(enriched.get("skills") or []))
    enriched.setdefault("layer", _agent_layer(name, enriched.get("activation_type")))
    enriched.setdefault("authority_rank", _authority_rank(name, enriched.get("activation_type")))
    enriched.setdefault("core_skill", ", ".join(enriched.get("skills") or []) or "support_review")
    enriched.setdefault("allowed_actions", _allowed_actions(enriched))
    enriched.setdefault("forbidden_actions", _forbidden_actions(enriched))
    enriched.setdefault("required_inputs", ["market_snapshot", "risk_report", "preflight", "decision_board"])
    enriched.setdefault("output_schema", _output_schema())
    enriched.setdefault("freshness_ttl_seconds", AGENT_DECISION_TTL_SECONDS)
    enriched.setdefault("failure_mode", "BLOCK_AND_ESCALATE" if enriched.get("activation_type") != "DISABLED_FOR_TRADING" else "DISABLED_NO_TRADING_AUTHORITY")
    enriched.setdefault("escalation_target", REPORTING_CHAIN.get(name) or "Chief Trading Officer")
    enriched.setdefault("trading_blocking_if_failed", enriched.get("activation_type") in {"DAILY_CORE", "CONDITIONAL_SPECIALIST"})
    enriched.setdefault("live_blocking_if_failed", enriched.get("activation_type") != "DISABLED_FOR_TRADING")
    enriched.setdefault("can_execute_order", False)
    enriched.setdefault("can_modify_env", False)
    enriched.setdefault("can_enable_live", False)
    enriched.setdefault("can_change_risk_limits", False)
    if enriched.get("activation_type") in {"SUPPORT", "DISABLED_FOR_TRADING"}:
        enriched["can_create_candidate"] = False
        enriched["can_approve_candidate"] = False
        enriched["can_veto_candidate"] = False
    return enriched


def _allowed_actions(row: dict[str, Any]) -> list[str]:
    actions = ["observe", "abstain", "no_trade"]
    if row.get("can_scan_market"):
        actions.append("scan_market")
    if row.get("can_suggest_strategy"):
        actions.append("score_or_select_strategy")
    if row.get("can_create_candidate"):
        actions.append("request_candidate_creation")
    if row.get("can_approve_candidate"):
        actions.append("approve_review_only")
    if row.get("can_veto_candidate"):
        actions.append("veto")
    return actions


def _forbidden_actions(row: dict[str, Any]) -> list[str]:
    forbidden = ["place_real_order", "enable_live_trading", "modify_credentials", "increase_risk_limits", "override_safety_veto"]
    if not row.get("can_execute_order"):
        forbidden.append("execute_order")
    if not row.get("can_approve_candidate"):
        forbidden.append("approve_trade")
    if not row.get("can_veto_candidate"):
        forbidden.append("veto_trade")
    return sorted(set(forbidden))


def _materialize_paperclip_registry() -> list[dict[str, Any]]:
    agents = _paperclip_agents()
    if not agents:
        return []
    items: list[dict[str, Any]] = []
    for a in agents:
        cls = _classification_from_role(a.get("role"))
        item = {
            "agent_id": a.get("id"),
            "agent_name": a.get("name"),
            "agent_role": a.get("role"),
            "department": a.get("title", "Paperclip Agent"),
            "hierarchy_level": 0 if a.get("role") == "ceo" else 1 if a.get("role") == "cto" else 2,
            "reports_to": REPORTING_CHAIN.get(a.get("name")) or ("Chief Trading Officer" if a.get("role") != "ceo" else None),
            "skills": AGENT_SKILLS.get(a.get("name"), []),
            "skill_count": len(AGENT_SKILLS.get(a.get("name"), [])),
            "role": str(a.get("capabilities") or "")[:160],
            "activation_type": cls,
            "activation_condition": "By daily phase" if cls == "DAILY_CORE" else "Only when requested",
            "inputs": ["market_snapshot", "risk_report", "bridge_status"],
            "outputs": ["agent_vote", "decision_note"],
            "can_scan_market": a.get("role") in {"market-data"},
            "can_suggest_stock": cls in {"DAILY_CORE", "CONDITIONAL_SPECIALIST"},
            "can_suggest_strategy": a.get("role") in {"strategy", "relative-strength", "regime"},
            "can_create_candidate": a.get("role") in {"ceo", "cto", "strategy-arbiter", "execution"},
            "can_approve_candidate": a.get("role") in {"ceo", "risk", "compliance", "execution", "capital"},
            "can_veto_candidate": a.get("role") in {"risk", "compliance", "scope-guard"},
            "can_execute_order": False,
            "can_modify_env": False,
            "can_enable_live": False,
            "can_change_risk_limits": False,
            "runtime_status": "DISABLED" if cls == "DISABLED_FOR_TRADING" else "NOT_TESTED",
            "last_runtime_test_at": None,
            "runtime_error_if_any": None,
            "allowed_in_trade_workflow": cls != "DISABLED_FOR_TRADING",
            "notes": "Paper-only profile",
            "status": a.get("status"),
        }
        if cls in {"SUPPORT", "DISABLED_FOR_TRADING"}:
            item["can_create_candidate"] = False
            item["can_approve_candidate"] = False
            item["can_veto_candidate"] = False
        items.append(_enrich_agent_row(item))
    return items


def _materialize_registry() -> list[dict[str, Any]]:
    paperclip_registry = _materialize_paperclip_registry()
    if paperclip_registry:
        write_json(AGENT_REGISTRY_FILE, paperclip_registry)
        return paperclip_registry

    existing = read_json(AGENT_REGISTRY_FILE, [])
    if isinstance(existing, list) and existing:
        enriched_existing = [_enrich_agent_row(row) for row in existing if isinstance(row, dict)]
        write_json(AGENT_REGISTRY_FILE, enriched_existing)
        return enriched_existing

    items = []
    for base in DEFAULT_AGENT_REGISTRY:
        row = dict(base)
        row.update(
            {
                "activation_condition": "By daily phase" if row["activation_type"] == "DAILY_CORE" else "Only when requested",
                "reports_to": REPORTING_CHAIN.get(row["agent_name"]),
                "skills": AGENT_SKILLS.get(row["agent_name"], []),
                "skill_count": len(AGENT_SKILLS.get(row["agent_name"], [])),
                "inputs": ["market_snapshot", "risk_report", "bridge_status"],
                "outputs": ["agent_vote", "decision_note"],
                "can_scan_market": row["agent_name"] in {"Market Scanner Agent"},
                "can_suggest_stock": row["activation_type"] != "DISABLED_FOR_TRADING",
                "can_suggest_strategy": row["department"] in {"Strategy", "Market Discovery"},
                "can_create_candidate": row["agent_name"] in {"CTO", "Strategy Arbiter Agent"},
                "can_approve_candidate": False,
                "can_veto_candidate": row["agent_name"] in {"Risk Sovereign Agent", "Compliance & Kill Switch Agent", "Instrument Scope Guard Agent"},
                "can_execute_order": False,
                "can_modify_env": False,
                "can_enable_live": False,
                "can_change_risk_limits": False,
                "runtime_status": "NOT_TESTED" if row["activation_type"] != "DISABLED_FOR_TRADING" else "DISABLED",
                "last_runtime_test_at": None,
                "runtime_error_if_any": None,
                "allowed_in_trade_workflow": row["activation_type"] != "DISABLED_FOR_TRADING",
                "notes": "Paper-only profile",
            }
        )
        if row["runtime_status"] != "TESTED_OK":
            row["can_create_candidate"] = False
            row["can_approve_candidate"] = False
            row["can_veto_candidate"] = False if row["activation_type"] == "DISABLED_FOR_TRADING" else row["can_veto_candidate"]
        items.append(_enrich_agent_row(row))

    write_json(AGENT_REGISTRY_FILE, items)
    return items


def agent_registry() -> dict[str, Any]:
    agents = _materialize_registry()
    return {"count": len(agents), "governance_version": TRADING_BRAIN_GOVERNANCE_VERSION, "agents": agents}


def hierarchy() -> dict[str, Any]:
    agents = _materialize_registry()
    institutional_layers = [
        {"level": 0, "name": "System Safety Layer", "agents": ["Runtime Guardian", "Exchange Calendar Guardian", "Dhan Provider Guardian", "Kill Switch", "Compliance Guard"]},
        {"level": 1, "name": "Executive Decision Layer", "agents": ["Chief Trading Officer", "CTO"]},
        {"level": 2, "name": "Trading Research & Strategy Layer", "agents": ["Quant Research Lead", "Strategy Intelligence Engine", "Strategy Arbiter Agent"]},
        {"level": 3, "name": "Risk & Capital Layer", "agents": ["Risk Sovereign Agent", "Capital Allocation Agent"]},
        {"level": 4, "name": "Execution Governance Layer", "agents": ["Paper Execution Gate", "Live Readiness Approver", "Live Incident Commander"]},
        {"level": 5, "name": "Non-trading Layer", "agents": ["CMO", "UXDesigner"]},
    ]
    return {
        "root": "Chief Trading Officer",
        "governance_version": TRADING_BRAIN_GOVERNANCE_VERSION,
        "reporting_chain": REPORTING_CHAIN,
        "institutional_layers": institutional_layers,
        "levels": [
            {"level": 0, "agents": ["Chief Trading Officer"]},
            {"level": 1, "agents": ["CTO"]},
            {"level": 2, "agents": [a["agent_name"] for a in agents if a["hierarchy_level"] == 2]},
            {"level": 3, "agents": [a["agent_name"] for a in agents if a["hierarchy_level"] == 3]},
        ],
    }


def skill_matrix() -> dict[str, Any]:
    agents = _materialize_registry()
    rows = []
    for row in agents:
        name = row.get("agent_name")
        skills = row.get("skills") or AGENT_SKILLS.get(name, [])
        rows.append(
            {
                "agent_id": row.get("agent_id") or name,
                "agent_name": name,
                "layer": row.get("layer"),
                "department": row.get("department"),
                "activation_type": row.get("activation_type"),
                "reports_to": row.get("reports_to") if "reports_to" in row else REPORTING_CHAIN.get(name),
                "role": row.get("role"),
                "core_skill": row.get("core_skill"),
                "skills": skills,
                "allowed_actions": row.get("allowed_actions"),
                "forbidden_actions": row.get("forbidden_actions"),
                "required_inputs": row.get("required_inputs"),
                "output_schema": row.get("output_schema"),
                "can_scan_market": bool(row.get("can_scan_market")),
                "can_suggest_stock": bool(row.get("can_suggest_stock")),
                "can_suggest_strategy": bool(row.get("can_suggest_strategy")),
                "can_vote": row.get("activation_type") not in {"DISABLED_FOR_TRADING", "SUPPORT", "EOD"},
                "can_veto": bool(row.get("can_veto_candidate")),
                "can_create_candidate": bool(row.get("can_create_candidate")),
                "can_approve_candidate": bool(row.get("can_approve_candidate")),
                "can_approve_paper": bool(row.get("can_approve_candidate")),
                "can_approve_live": False,
                "can_veto_candidate": bool(row.get("can_veto_candidate")),
                "can_execute_order": bool(row.get("can_execute_order")),
                "can_execute": False,
                "can_enable_live": bool(row.get("can_enable_live")),
                "can_change_risk_limits": bool(row.get("can_change_risk_limits")),
                "authority_rank": row.get("authority_rank"),
                "freshness_ttl_seconds": row.get("freshness_ttl_seconds"),
                "failure_mode": row.get("failure_mode"),
                "escalation_target": row.get("escalation_target"),
                "trading_blocking_if_failed": bool(row.get("trading_blocking_if_failed")),
                "live_blocking_if_failed": bool(row.get("live_blocking_if_failed")),
                "allowed_in_trade_workflow": bool(row.get("allowed_in_trade_workflow")),
            }
        )
    return {"governance_version": TRADING_BRAIN_GOVERNANCE_VERSION, "count": len(rows), "skill_matrix": rows}


def governance_policy() -> dict[str, Any]:
    cfg = load_config()
    return {
        "governance_version": TRADING_BRAIN_GOVERNANCE_VERSION,
        "trading_mode": str(cfg.trading_mode).upper(),
        "paper_only_guard": True,
        "live_not_allowed": str(cfg.trading_mode).upper() == "PAPER" and not bool(cfg.allow_live_trading) and not bool(cfg.dhan_live_order_enabled),
        "live_order_enabled": bool(cfg.dhan_live_order_enabled),
        "allow_live_trading": bool(cfg.allow_live_trading),
        "root_authority": "Chief Trading Officer",
        "reporting_chain": REPORTING_CHAIN,
        "vote_permission_by_type": {k: sorted(v) for k, v in VOTE_PERMISSION_BY_TYPE.items()},
        "required_candidate_controls": [
            "single_agent_cannot_create_and_approve",
            "risk_veto_has_precedence",
            "compliance_veto_has_precedence",
            "scope_veto_has_precedence",
            "support_agents_cannot_vote_to_approve_veto_or_create",
            "order_execution_disabled_for_agents",
            "live_enable_disabled_for_agents",
        ],
        "trading_action_allowed": False,
        "live_action_allowed": False,
    }


def agent_decision_board(preflight: dict[str, Any] | None = None) -> dict[str, Any]:
    candidates = list_candidates()
    current_candidate = _latest_active_candidate(candidates)
    votes_raw = read_json(VOTES_FILE, []) or []
    votes = [normalize_agent_decision(v) for v in votes_raw if isinstance(v, dict)]
    vetoes = [v for v in votes if v.get("veto") or v.get("decision") == "VETO"]
    stale_agents = [v["agent_name"] for v in votes if _decision_is_stale(v)]
    by_agent = {v["agent_name"]: v for v in votes}
    missing_agents = sorted(REQUIRED_CONSENSUS_AGENTS - set(by_agent)) if current_candidate else []
    conflicts: list[dict[str, Any]] = []
    symbols = {v.get("symbol") for v in votes_raw if isinstance(v, dict) and v.get("symbol")}
    directions = {v.get("direction") for v in votes_raw if isinstance(v, dict) and v.get("direction")}
    strategies = {v.get("strategy") for v in votes_raw if isinstance(v, dict) and v.get("strategy")}
    if len(symbols) > 1:
        conflicts.append({"type": "SYMBOL_CONFLICT", "values": sorted(symbols)})
    if len(directions) > 1:
        conflicts.append({"type": "DIRECTION_CONFLICT", "values": sorted(directions)})
    if len(strategies) > 1:
        conflicts.append({"type": "STRATEGY_CONFLICT", "values": sorted(strategies)})
    pre = preflight or {}
    blockers = list(pre.get("trading_blockers") or pre.get("blockers") or [])
    issue_status = pre.get("issue_runner_status")
    if issue_status in {"RECOVERY_LOOP_DETECTED", "RUNNER_FAILED", "RUNNER_TIMEOUT"}:
        blockers.append(issue_status)
    auto = _paper_auto_approval_state()
    if not auto.get("enabled"):
        blockers.append("PAPER_AUTO_APPROVAL_OFF")
    if not current_candidate:
        blockers.append("NO_CURRENT_CANDIDATE")
    if vetoes:
        blockers.append("AGENT_VETO_PRESENT")
    if current_candidate and missing_agents:
        blockers.append("MISSING_REQUIRED_AGENT_DECISION")
    if stale_agents:
        blockers.append("STALE_AGENT_DECISION")
    if conflicts:
        blockers.append("AGENT_CONFLICT")
    if pre.get("calendar_status") and pre.get("calendar_status") != "MARKET_OPEN":
        blockers.append(str(pre.get("calendar_status")))
    if pre.get("provider_status") and pre.get("provider_status") not in {"OK", "CACHE_FALLBACK"}:
        blockers.append(str(pre.get("provider_status")))
    blockers = sorted(set([b for b in blockers if b]))
    consensus = "APPROVED_FOR_PAPER_REVIEW" if not blockers else "NO_TRADE"
    escalation_required = bool(vetoes or conflicts or stale_agents or (current_candidate and missing_agents) or issue_status in {"RECOVERY_LOOP_DETECTED", "RUNNER_FAILED", "RUNNER_TIMEOUT"})
    escalation_target = "Chief Trading Officer"
    if vetoes:
        escalation_target = vetoes[0].get("escalation_target") or "Chief Trading Officer"
    return {
        "governance_version": TRADING_BRAIN_GOVERNANCE_VERSION,
        "current_candidate": current_candidate,
        "agent_votes": votes,
        "vetoes": vetoes,
        "conflicts": conflicts,
        "missing_agents": missing_agents,
        "stale_agents": stale_agents,
        "final_agent_consensus": consensus,
        "consensus_reason": "ALL_REQUIRED_AGENT_CHECKS_PASS" if not blockers else "BLOCKED_BY_AGENT_GOVERNANCE",
        "final_allowed_action": "PAPER_REVIEW_ONLY" if not blockers else "NO_TRADE",
        "no_trade_reason": None if not blockers else ",".join(blockers),
        "blockers": blockers,
        "escalation_required": escalation_required,
        "escalation_target": escalation_target if escalation_required else None,
        "trading_action_allowed": False,
        "live_action_allowed": False,
        "paper_only_guard": True,
    }


def daily_workflow() -> dict[str, Any]:
    return {"phases": DAILY_PHASES}


def _session_state() -> dict[str, Any]:
    return read_json(
        SESSION_FILE,
        {"active": False, "session_id": None, "trading_date": None, "phase": "SESSION_CLOSED", "emergency_halt": False, "processed_cycle_ids": []},
    )


def _supervisor_state() -> dict[str, Any]:
    return read_json(
        SUPERVISOR_FILE,
        {
            "running": False,
            "paper_only": True,
            "last_started_at": None,
            "last_stopped_at": None,
            "last_cycle_at": None,
            "cycle_interval_seconds": 45,
            "reason": None,
        },
    )


def _paper_auto_approval_state() -> dict[str, Any]:
    cfg = load_config()
    return read_json(
        AUTO_APPROVAL_FILE,
        {
            "enabled": False,
            "started_at": None,
            "stopped_at": None,
            "reason": "default_off",
            "paper_only_guard": True,
            "config": {
                "max_trades_per_day": int(getattr(cfg, "paper_auto_approval_max_trades_per_day", getattr(cfg, "max_trades_per_day", 0))),
                "max_open_positions": int(getattr(cfg, "paper_auto_approval_max_open_positions", getattr(cfg, "max_open_positions", 0))),
                "min_confidence": int(getattr(cfg, "paper_auto_approval_min_confidence", getattr(cfg, "min_confidence", 0))),
                "min_rr": float(getattr(cfg, "paper_auto_approval_min_rr", getattr(cfg, "min_rr", 0.0))),
                "block_if_decision_board_stale": bool(getattr(cfg, "paper_auto_approval_block_if_decision_board_stale", True)),
                "block_if_position_monitor_not_ready": bool(getattr(cfg, "paper_auto_approval_block_if_position_monitor_not_ready", True)),
            },
        },
    )


CONTRACT_FIELDS = [
    "cycle_id",
    "session_id",
    "trading_date",
    "market_status",
    "universe_source",
    "degraded_universe_mode",
    "total_symbols_loaded",
    "total_symbols_scanned",
    "fresh_symbols_count",
    "stale_symbols_count",
    "missing_ltp_count",
    "missing_candle_count",
    "eligible_symbols_count",
    "ltp_only_symbols_count",
    "candle_ready_symbols_count",
    "provider_status",
    "provider_failure_reason",
    "last_provider_success_at",
    "last_provider_error_at",
    "cache_age_seconds",
    "cache_ttl_seconds",
    "cooldown_until",
    "using_cached_data",
    "rejected_count",
    "rejection_reasons",
    "selected_strategy",
    "selected_symbol",
    "selected_direction",
    "candidate_id",
    "linked_order_id",
    "final_decision",
    "no_trade_reason",
    "risk_status",
    "compliance_status",
    "scope_status",
    "active_position",
    "current_open_position",
    "latest_candidate",
    "latest_order",
    "active_position_detail",
    "current_session_order",
    "historical_orders",
    "open_positions_count",
    "active_exit_plan",
    "last_update_timestamp",
]


def _latest_active_candidate(candidates: list[dict[str, Any]]) -> dict[str, Any] | None:
    active = [c for c in candidates if c.get("status") in {"PENDING", "APPROVED"}]
    if not active:
        return None
    return sorted(active, key=lambda x: x.get("timestamp", ""))[-1]


def _sync_closed_orders(orders: list[dict[str, Any]], positions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    closed_by_order = {p.get("order_id"): p for p in positions if p.get("status") == "CLOSED" and p.get("order_id")}
    synced: list[dict[str, Any]] = []
    for order in orders:
        row = dict(order)
        pos = closed_by_order.get(row.get("order_id"))
        if pos and row.get("status") != "CLOSED":
            row["status"] = "CLOSED"
            row["exit_price"] = pos.get("exit_price")
            row["exit_reason"] = pos.get("exit_reason")
            row["closed_at"] = pos.get("closed_at") or pos.get("exit_time")
        synced.append(row)
    return synced


def _cycle_contract(board: dict[str, Any]) -> dict[str, Any]:
    clean = {key: board.get(key) for key in CONTRACT_FIELDS}
    for key, value in board.items():
        if key not in clean and key in {
            "phase",
            "top_candidates",
            "top_opportunities",
            "selected_opportunity",
            "strategy_score",
            "risk_verdict",
            "compliance_verdict",
            "capital_verdict",
            "blocking_agent",
            "blocking_rule",
            "reject_due_to",
            "stale_data_status",
            "data_freshness_reason",
            "total_symbols_eligible",
            "DEGRADED_UNIVERSE_MODE",
            "strategy_rejection_summary",
            "no_trade_diagnostics",
            "best_rejected_candidate",
            "diagnostic_reason",
            "selection_report",
            "candidate_reached_proceed_stage",
            "confidence_score",
            "required_confidence_threshold",
            "score_components",
            "risk_gate_reason",
        }:
            clean[key] = value
    return clean


def _hydrate_board(board: dict[str, Any] | None = None) -> dict[str, Any]:
    state = _session_state()
    market = market_status()
    base = dict(board or {})
    candidates = list_candidates()
    latest = _latest_active_candidate(candidates)
    orders = read_json("orders.json", []) or []
    positions = read_json("positions.json", []) or []
    orders = _sync_closed_orders(orders, positions)
    open_position = next((p for p in reversed(positions) if p.get("status") == "OPEN"), None)
    latest_order = orders[-1] if orders else None
    historical_orders = [o for o in orders if isinstance(o, dict) and o.get("status") in {"CLOSED", "CANCELLED", "REJECTED"}]
    ctx = market_context(load_config())
    universe = ctx["universe"]
    freshness = ctx["freshness"]

    base.setdefault("session_id", state.get("session_id"))
    base.setdefault("trading_date", state.get("trading_date"))
    base.setdefault("phase", state.get("phase", "SESSION_CLOSED"))
    base["market_status"] = market.get("session", base.get("market_status", "UNKNOWN"))
    base["last_update_timestamp"] = _now()
    base["universe_source"] = universe.get("source", base.get("universe_source", "SAFE_FALLBACK"))
    base["degraded_universe_mode"] = bool(universe.get("degraded_universe_mode", base.get("degraded_universe_mode", base.get("DEGRADED_UNIVERSE_MODE", True))))
    base["DEGRADED_UNIVERSE_MODE"] = base["degraded_universe_mode"]
    base["total_symbols_loaded"] = int(universe.get("total_symbols_loaded", base.get("total_symbols_loaded", 0)))
    base["total_symbols_scanned"] = int(base.get("total_symbols_scanned") or base["total_symbols_loaded"])
    base["candidate_id"] = latest.get("candidate_id") if latest else None
    if latest and latest.get("status") in {"PENDING", "APPROVED"}:
        base["linked_order_id"] = None
    elif open_position:
        base["linked_order_id"] = open_position.get("order_id")
    elif latest and latest.get("status") == "EXECUTED":
        base["linked_order_id"] = latest.get("linked_order_id")
    else:
        base["linked_order_id"] = None
    base["selected_strategy"] = (latest or {}).get("strategy") or base.get("selected_strategy", "NO_TRADE")
    base["selected_symbol"] = (open_position or latest or {}).get("symbol") or base.get("selected_symbol")
    base["selected_direction"] = (open_position or latest or {}).get("direction") or base.get("selected_direction")
    base["active_position"] = bool(open_position)
    base["active_position_detail"] = open_position
    base["current_open_position"] = open_position
    base["latest_order"] = latest_order
    base["current_session_order"] = latest_order if latest_order and latest_order.get("status") not in {"CLOSED", "CANCELLED", "REJECTED"} else None
    base["historical_orders"] = historical_orders
    base["open_positions_count"] = len([p for p in positions if isinstance(p, dict) and p.get("status") == "OPEN"])
    base["latest_candidate"] = latest
    base["active_exit_plan"] = None if not open_position else {
        "stop_loss": open_position.get("stop_loss"),
        "target": open_position.get("target"),
        "quantity": open_position.get("quantity"),
        "entry": open_position.get("entry_price"),
        "current_pnl": open_position.get("pnl"),
    }
    base["fresh_symbols_count"] = freshness["fresh_symbols_count"]
    base["stale_symbols_count"] = freshness["stale_symbols_count"]
    base["missing_ltp_count"] = freshness["missing_ltp_count"]
    base["missing_candle_count"] = freshness["missing_candle_count"]
    base["eligible_symbols_count"] = freshness["eligible_symbols_count"]
    base["rejected_count"] = freshness["rejected_count"]
    base["rejection_reasons"] = freshness["rejection_reasons"]
    base["data_freshness_reason"] = freshness["data_freshness_reason"]
    base["ltp_only_symbols_count"] = freshness["ltp_only_symbols_count"]
    base["candle_ready_symbols_count"] = freshness["candle_ready_symbols_count"]
    base["provider_status"] = freshness.get("provider_status")
    base["provider_failure_reason"] = freshness.get("provider_failure_reason")
    base["last_provider_success_at"] = freshness.get("last_provider_success_at")
    base["last_provider_error_at"] = freshness.get("last_provider_error_at")
    base["cache_age_seconds"] = freshness.get("cache_age_seconds")
    base["cache_ttl_seconds"] = freshness.get("cache_ttl_seconds")
    base["cooldown_until"] = freshness.get("cooldown_until")
    base["using_cached_data"] = bool(freshness.get("using_cached_data", False))
    base["total_symbols_eligible"] = freshness["eligible_symbols_count"]
    if open_position:
        base["final_decision"] = "POSITION_OPEN"
        base["no_trade_reason"] = None
        base["blocking_agent"] = None
        base["blocking_rule"] = None
        base["risk_status"] = "PASS"
    elif latest and latest.get("status") == "PENDING":
        base["final_decision"] = "CANDIDATE_PENDING_APPROVAL"
        base["no_trade_reason"] = None
        base["blocking_agent"] = None
        base["blocking_rule"] = "APPROVAL_PENDING"
    elif latest and latest.get("status") == "EXECUTED":
        base["final_decision"] = "PAPER_ORDER_FILLED" if latest.get("linked_order_id") else "NO_TRADE"
        base["no_trade_reason"] = None
        base["blocking_agent"] = None
        base["blocking_rule"] = None
    elif state.get("emergency_halt"):
        base["final_decision"] = "EMERGENCY_HALTED"
    else:
        base.setdefault("final_decision", "NO_TRADE")
        if base.get("blocking_rule") == "INITIAL_STATE" and base.get("cycle_id"):
            base["no_trade_reason"] = base.get("no_trade_reason") or "NO_TRADE"
            base["blocking_agent"] = None
            base["blocking_rule"] = None
    return _cycle_contract(base)


def session_start() -> dict[str, Any]:
    cfg = load_config()
    market = market_status()
    blocked_reasons = []
    if str(cfg.trading_mode).upper() != "PAPER":
        blocked_reasons.append("NO_TRADE: trading mode must be PAPER")
    if bool(cfg.allow_live_trading) or bool(cfg.dhan_live_order_enabled):
        blocked_reasons.append("NO_TRADE: live flags must remain false")
    if str(getattr(cfg, "dhan_exchange_segment", "")).upper() != "NSE_EQ":
        blocked_reasons.append("SCOPE_VIOLATION_NO_TRADE")
    if str(getattr(cfg, "dhan_product_type", "")).upper() != "INTRADAY":
        blocked_reasons.append("SCOPE_VIOLATION_NO_TRADE")
    if not market.get("market_open"):
        blocked_reasons.append("NO_TRADE: market closed")

    runtime_start: dict[str, Any] = {}
    if not blocked_reasons:
        from app.runtime_lifecycle_coordinator import start_paper_session

        runtime_start = start_paper_session(reason="WAR_ROOM_SESSION_START", activate_approval=False)
        status = str(runtime_start.get("status") or "").upper()
        if status not in {"PAPER_SESSION_START_REQUESTED", "PAPER_SESSION_ALREADY_RUNNING"}:
            blocked_reasons.append(status or "PAPER_SESSION_START_FAILED")

    state = {
        "active": not blocked_reasons,
        "session_id": f"WR-{uuid4().hex[:10].upper()}",
        "trading_date": datetime.now(timezone.utc).date().isoformat(),
        "phase": "PRE_MARKET_CHECK" if not blocked_reasons else "SESSION_CLOSED",
        "emergency_halt": False,
        "processed_cycle_ids": [],
        "session_start_status": "OK" if not blocked_reasons else "BLOCKED",
        "final_decision": "PROCEED" if not blocked_reasons else "NO_TRADE",
        "no_trade_reason": "; ".join(blocked_reasons) if blocked_reasons else None,
        "runtime_lifecycle": runtime_start,
    }
    write_json(SESSION_FILE, state)
    append_json(AUDIT_FILE, {"timestamp": _now(), "event": "SESSION_START", "state": state})
    return state


def session_stop() -> dict[str, Any]:
    from app.runtime_lifecycle_coordinator import stop_paper_session

    runtime_stop = stop_paper_session(reason="war_room_session_stop")
    state = _session_state()
    state.update({"active": False, "phase": "SESSION_CLOSED", "runtime_lifecycle": runtime_stop})
    write_json(SESSION_FILE, state)
    append_json(AUDIT_FILE, {"timestamp": _now(), "event": "SESSION_STOP", "state": state})
    return state


def cycle_run() -> dict[str, Any]:
    state = _session_state()
    cfg = load_config()
    market = market_status()
    cycle_id = f"CYCLE-{uuid4().hex[:8].upper()}"

    current_day = datetime.now(timezone.utc).date().isoformat()
    if state.get("trading_date") and state.get("trading_date") != current_day:
        return _no_trade(
            state,
            market,
            "Old-day/stale session rejected",
            "Market Session Gate",
            "STALE_DAY_REJECTED",
            stale_data_status="STALE",
            cycle_id=cycle_id,
        )

    if cycle_id in set(state.get("processed_cycle_ids", [])):
        return _no_trade(
            state,
            market,
            "Duplicate cycle rejected",
            "CTO",
            "IDEMPOTENT_DUPLICATE",
            cycle_id=cycle_id,
        )
    state["processed_cycle_ids"] = list(set(state.get("processed_cycle_ids", [])) | {cycle_id})
    write_json(SESSION_FILE, state)

    if state.get("emergency_halt"):
        return _no_trade(state, market, "Emergency halt active", "Compliance & Kill Switch Agent", "EMERGENCY_HALT", cycle_id=cycle_id)
    if str(cfg.trading_mode).upper() != "PAPER" or bool(cfg.allow_live_trading) or bool(cfg.dhan_live_order_enabled):
        return _no_trade(state, market, "Paper-only safety gate failed", "CTO", "PAPER_ONLY_GUARD", cycle_id=cycle_id)
    if str(getattr(cfg, "dhan_exchange_segment", "")).upper() != "NSE_EQ" or str(getattr(cfg, "dhan_product_type", "")).upper() != "INTRADAY":
        return _no_trade(state, market, "SCOPE_VIOLATION_NO_TRADE", "Instrument Scope Guard Agent", "NSE_EQ_INTRADAY_ONLY", cycle_id=cycle_id)
    if not market.get("market_open"):
        return _no_trade(state, market, "Market is closed", "Market Session Gate", "MARKET_CLOSED", cycle_id=cycle_id)

    votes = read_json(VOTES_FILE, [])
    session_votes = [v for v in votes if v.get("session_id") == state.get("session_id")]
    for veto_type, rule, gate in [
        ("risk_veto", "RISK_VETO_PRECEDENCE", "Risk Sovereign Agent"),
        ("compliance_veto", "COMPLIANCE_VETO_PRECEDENCE", "Compliance & Kill Switch Agent"),
        ("scope_veto", "SCOPE_VETO_PRECEDENCE", "Instrument Scope Guard Agent"),
        ("veto", "VETO_PRECEDENCE", "Veto Agent"),
    ]:
        hit = next((v for v in reversed(session_votes) if v.get("vote_type") == veto_type), None)
        if hit:
            return _no_trade(
                state,
                market,
                f"{veto_type} triggered",
                hit.get("agent_name") or gate,
                rule,
                cycle_id=cycle_id,
            )

    market_context(cfg, refresh=True)
    selection = strategy_intelligence_evaluate({"session_id": state.get("session_id"), "market_regime": "UNCLEAR", "refresh_market_data": False})
    if selection.get("final_strategy_decision") != "PROCEED":
        diagnostic_reason = selection.get("diagnostic_reason") or selection.get("reason") or selection.get("no_trade_reason") or "NO_TRADE"
        out = _no_trade(
            state,
            market,
            diagnostic_reason,
            "Strategy Intelligence Engine",
            "META_SELECTOR_NO_TRADE",
            cycle_id=cycle_id,
            strategy_rejection_summary=selection.get("rejection_summary"),
            no_trade_diagnostics=selection.get("no_trade_diagnostics"),
            best_rejected_candidate=selection.get("best_rejected_candidate"),
            diagnostic_reason=diagnostic_reason,
            selection_report=selection.get("selection_report"),
        )
    else:
        selection_report = selection.get("selection_report") or {}
        universe = selection.get("universe") or {}
        ctx = market_context(cfg)
        freshness = ctx["freshness"]
        selected_row = (selection.get("score_breakdown") or {})
        signal_candidate = {
            "symbol": selection.get("selected_symbol"),
            "direction": selection.get("selected_direction"),
            "strategy": selection.get("selected_strategy"),
            "entry_price": selected_row.get("entry_price"),
            "stop_loss": selected_row.get("stop_loss"),
            "target": selected_row.get("target"),
            "confidence": selected_row.get("confidence"),
            "rr": selected_row.get("planned_rr"),
            "change_pct": selected_row.get("change_pct"),
        }
        required_candidate_fields = ["symbol", "direction", "strategy", "entry_price", "stop_loss", "target", "confidence", "rr"]
        if any(signal_candidate.get(k) is None for k in required_candidate_fields):
            risk = {"approved": False, "reason": "CANDIDATE_DATA_INCOMPLETE"}
        else:
            risk = risk_validate(signal_candidate, market, cfg)
        bridge = None
        if risk.get("approved"):
            bridge = create_candidate(signal_candidate, risk, cfg, metadata={"origin": "STRATEGY_INTELLIGENCE", "strategy_grade": "PAPER_TRADABLE", "approval_required": True})
        candidate_id = bridge.get("candidate_id") if isinstance(bridge, dict) and not bridge.get("blocked") else None
        board_final_decision = "CANDIDATE_PENDING_APPROVAL" if candidate_id else "NO_TRADE"
        board_no_trade_reason = None if candidate_id else risk.get("reason")
        board_blocking_rule = "APPROVAL_PENDING" if candidate_id else "RISK_REJECT"
        board_blocking_agent = None if candidate_id else "Risk Sovereign Agent"
        board = {
            "cycle_id": cycle_id,
            "session_id": state.get("session_id"),
            "trading_date": state.get("trading_date"),
            "phase": state.get("phase", "STRATEGY_SELECTION"),
            "market_status": market.get("session", "UNKNOWN"),
            "universe_source": universe.get("source", selection_report.get("universe_source", "SAFE_FALLBACK")),
            "degraded_universe_mode": bool(universe.get("degraded_universe_mode", selection_report.get("degraded_universe_mode", True))),
            "DEGRADED_UNIVERSE_MODE": bool(universe.get("degraded_universe_mode", selection_report.get("degraded_universe_mode", True))),
            "total_symbols_loaded": int(universe.get("total_symbols_loaded", selection_report.get("universe_size", 0))),
            "total_symbols_scanned": int(universe.get("total_symbols_loaded", selection_report.get("universe_size", 0))),
            "total_symbols_eligible": freshness["eligible_symbols_count"],
            "fresh_symbols_count": freshness["fresh_symbols_count"],
            "stale_symbols_count": freshness["stale_symbols_count"],
            "missing_ltp_count": freshness["missing_ltp_count"],
            "missing_candle_count": freshness["missing_candle_count"],
            "eligible_symbols_count": freshness["eligible_symbols_count"],
            "ltp_only_symbols_count": freshness["ltp_only_symbols_count"],
            "candle_ready_symbols_count": freshness["candle_ready_symbols_count"],
            "provider_status": freshness.get("provider_status"),
            "provider_failure_reason": freshness.get("provider_failure_reason"),
            "last_provider_success_at": freshness.get("last_provider_success_at"),
            "last_provider_error_at": freshness.get("last_provider_error_at"),
            "cache_age_seconds": freshness.get("cache_age_seconds"),
            "cache_ttl_seconds": freshness.get("cache_ttl_seconds"),
            "cooldown_until": freshness.get("cooldown_until"),
            "using_cached_data": bool(freshness.get("using_cached_data", False)),
            "rejected_count": freshness["rejected_count"],
            "rejection_reasons": freshness["rejection_reasons"],
            "top_candidates": sorted(
                selection_report.get("strategies_considered", []),
                key=lambda row: float(row.get("final_strategy_score", 0.0)),
                reverse=True,
            )[:5],
            "top_opportunities": sorted(
                selection_report.get("strategies_considered", []),
                key=lambda row: float(row.get("final_strategy_score", 0.0)),
                reverse=True,
            )[:5],
            "selected_strategy": selection.get("selected_strategy"),
            "selected_symbol": selection.get("selected_symbol"),
            "selected_direction": selection.get("selected_direction"),
            "strategy_score": selection.get("strategy_score"),
            "candidate_id": candidate_id,
            "final_decision": board_final_decision,
            "no_trade_reason": board_no_trade_reason,
            "candidate_reached_proceed_stage": True,
            "confidence_score": selected_row.get("confidence"),
            "required_confidence_threshold": getattr(cfg, "min_confidence", None),
            "score_components": selected_row,
            "risk_gate_reason": None if risk.get("approved") else risk.get("reason"),
            "blocking_agent": board_blocking_agent,
            "blocking_rule": board_blocking_rule,
            "risk_status": "PASS" if risk.get("approved") else "BLOCKED",
            "risk_verdict": "RISK_PASS" if risk.get("approved") else "RISK_REJECT",
            "compliance_status": "PASS",
            "scope_status": "PASS",
            "stale_data_status": "FRESH",
            "selection_report": selection.get("selection_report"),
        }
        write_json(BOARD_FILE, board)
        append_json(AUDIT_FILE, {"timestamp": _now(), "event": "CYCLE_STRATEGY_SELECTED", "decision": board})
        out = board
    hydrated = _hydrate_board(out)
    write_json(BOARD_FILE, hydrated)
    sup = _supervisor_state()
    sup["last_cycle_at"] = _now()
    write_json(SUPERVISOR_FILE, sup)
    return hydrated


def _no_trade(
    state: dict[str, Any],
    market: dict[str, Any],
    reason: str,
    agent: str,
    rule: str,
    stale_data_status: str = "FRESH",
    cycle_id: str | None = None,
    strategy_rejection_summary: dict[str, Any] | None = None,
    no_trade_diagnostics: dict[str, Any] | None = None,
    best_rejected_candidate: dict[str, Any] | None = None,
    diagnostic_reason: str | None = None,
    selection_report: dict[str, Any] | None = None,
) -> dict[str, Any]:
    cfg = load_config()
    ctx = market_context(cfg)
    universe = ctx["universe"]
    freshness = ctx["freshness"]
    total_loaded = int(universe.get("total_symbols_loaded", 0))
    total_scanned = total_loaded
    total_eligible = int(freshness["eligible_symbols_count"])
    rejected_count = int(freshness["rejected_count"])
    rejection_reasons = freshness["rejection_reasons"]

    board = {
        "cycle_id": cycle_id,
        "session_id": state.get("session_id"),
        "trading_date": state.get("trading_date"),
        "phase": state.get("phase", "SESSION_CLOSED"),
        "market_status": market.get("session", "UNKNOWN"),
        "universe_source": universe.get("source", "SAFE_FALLBACK"),
        "degraded_universe_mode": bool(universe.get("degraded_universe_mode", True)),
        "DEGRADED_UNIVERSE_MODE": bool(universe.get("degraded_universe_mode", True)),
        "total_symbols_loaded": total_loaded,
        "total_symbols_scanned": total_scanned,
        "fresh_symbols_count": freshness["fresh_symbols_count"],
        "stale_symbols_count": freshness["stale_symbols_count"],
        "missing_ltp_count": freshness["missing_ltp_count"],
        "missing_candle_count": freshness["missing_candle_count"],
        "eligible_symbols_count": total_eligible,
        "total_symbols_eligible": total_eligible,
        "ltp_only_symbols_count": freshness["ltp_only_symbols_count"],
        "candle_ready_symbols_count": freshness["candle_ready_symbols_count"],
        "provider_status": freshness.get("provider_status"),
        "provider_failure_reason": freshness.get("provider_failure_reason"),
        "last_provider_success_at": freshness.get("last_provider_success_at"),
        "last_provider_error_at": freshness.get("last_provider_error_at"),
        "cache_age_seconds": freshness.get("cache_age_seconds"),
        "cache_ttl_seconds": freshness.get("cache_ttl_seconds"),
        "cooldown_until": freshness.get("cooldown_until"),
        "using_cached_data": bool(freshness.get("using_cached_data", False)),
        "rejected_count": rejected_count,
        "rejection_reasons": rejection_reasons,
        "data_freshness_reason": freshness["data_freshness_reason"],
        "top_candidates": [],
        "top_opportunities": [],
        "selected_opportunity": None,
        "selected_strategy": "NO_TRADE",
        "agent_votes": [],
        "risk_verdict": "RISK_REJECT",
        "compliance_verdict": "COMPLIANCE_PASS" if "SCOPE_VIOLATION" not in reason else "COMPLIANCE_REJECT",
        "capital_verdict": "SIZE_REJECT",
        "final_decision": "NO_TRADE",
        "no_trade_reason": reason,
        "blocking_agent": agent,
        "blocking_rule": rule,
        "reject_due_to": rule,
        "candidate_id": None,
        "strategy_rejection_summary": strategy_rejection_summary or {},
        "no_trade_diagnostics": no_trade_diagnostics or {},
        "best_rejected_candidate": best_rejected_candidate,
        "diagnostic_reason": diagnostic_reason or reason,
        "candidate_reached_proceed_stage": False,
        "confidence_score": (best_rejected_candidate or {}).get("confidence") if isinstance(best_rejected_candidate, dict) else None,
        "required_confidence_threshold": getattr(cfg, "min_confidence", None),
        "score_components": best_rejected_candidate,
        "risk_gate_reason": None,
        "selection_report": selection_report,
        "linked_order_id": None,
        "active_position": False,
        "active_exit_plan": None,
        "journal_notes": "Paper-only conservative cycle",
        "next_check_after_seconds": 45,
        "risk_status": "BLOCKED",
        "compliance_status": "BLOCKED" if "COMPLIANCE" in rule or "SCOPE" in rule else "PASS",
        "scope_status": "BLOCKED" if "SCOPE" in rule else "PASS",
        "stale_data_status": stale_data_status if stale_data_status == "STALE" else universe.get("stale_data_status", stale_data_status),
    }
    write_json(BOARD_FILE, board)
    append_json(AUDIT_FILE, {"timestamp": _now(), "event": "CYCLE_NO_TRADE", "decision": board})
    return _cycle_contract(board)


def decision_board() -> dict[str, Any]:
    raw = read_json(BOARD_FILE, {})
    if not raw:
        raw = _no_trade(_session_state(), market_status(), "No cycle run yet", "CTO", "INITIAL_STATE")
    hydrated = _hydrate_board(raw)
    write_json(BOARD_FILE, hydrated)
    return hydrated


def agent_vote(payload: dict[str, Any]) -> dict[str, Any]:
    required = [
        "agent_name",
        "agent_role",
        "vote_type",
        "verdict",
        "reason",
        "confidence",
        "timestamp",
        "session_id",
        "phase",
    ]
    missing = [f for f in required if f not in payload]
    if missing:
        return {"status": "NO_TRADE", "reject_due_to": "INVALID_VOTE_PAYLOAD", "missing_fields": missing}

    cls = _classification_from_role(payload.get("agent_role", ""))
    if cls in {"SUPPORT", "DISABLED_FOR_TRADING"} and payload.get("vote_type") in {"approve", "veto", "create"}:
        return {
            "status": "NO_TRADE",
            "reject_due_to": "SUPPORT_DISABLED_PERMISSION_BLOCK",
            "blocking_agent": payload.get("agent_name"),
            "blocking_rule": "SUPPORT_OR_DISABLED_CANNOT_APPROVE_VETO_CREATE",
        }
    allowed, reason = _vote_permission(payload.get("agent_role", ""), payload.get("vote_type", ""))
    if not allowed:
        return {
            "status": "NO_TRADE",
            "reject_due_to": reason,
            "blocking_agent": payload.get("agent_name"),
            "blocking_rule": "AGENT_GOVERNANCE_PERMISSION_DENIED",
            "trading_action_allowed": False,
        }

    row = dict(payload)
    row["classification"] = cls
    row["governance_version"] = TRADING_BRAIN_GOVERNANCE_VERSION
    row["reports_to"] = REPORTING_CHAIN.get(row.get("agent_name"))
    row["trading_action_allowed"] = False
    append_json(VOTES_FILE, row)
    append_json(AUDIT_FILE, {"timestamp": _now(), "event": "AGENT_VOTE", "vote": row})
    return {"status": "OK", "stored": True, "vote": row}


def final_decision(payload: dict[str, Any]) -> dict[str, Any]:
    decision = str(payload.get("decision", "NO_TRADE")).upper()
    approver_role = str(payload.get("approver_role", "")).strip().lower()
    approver_class = _classification_from_role(approver_role)
    if decision == "APPROVE" and approver_class in {"SUPPORT", "DISABLED_FOR_TRADING", "EOD"}:
        return {
            "status": "NO_TRADE",
            "reject_due_to": "INVALID_APPROVER_ROLE",
            "blocking_rule": "STRICT_APPROVAL_ROLE_REQUIREMENT",
        }
    if decision == "APPROVE" and payload.get("candidate_created_by") and payload.get("candidate_created_by") == payload.get("candidate_approved_by"):
        return {
            "status": "NO_TRADE",
            "reject_due_to": "SINGLE_AGENT_CONTROL_BLOCK",
            "blocking_rule": "SINGLE_AGENT_CANNOT_CREATE_AND_APPROVE",
            "trading_action_allowed": False,
        }
    if decision == "APPROVE":
        allowed, reason = _vote_permission(approver_role, "approve")
        if not allowed:
            return {
                "status": "NO_TRADE",
                "reject_due_to": reason,
                "blocking_rule": "AGENT_GOVERNANCE_PERMISSION_DENIED",
                "trading_action_allowed": False,
            }

    audit_row = {
        "session_id": payload.get("session_id"),
        "candidate_id": payload.get("candidate_id"),
        "decision": decision,
        "candidate_created_by": payload.get("candidate_created_by"),
        "candidate_approved_by": payload.get("candidate_approved_by"),
        "candidate_rejected_by": payload.get("candidate_rejected_by"),
        "creator_role": payload.get("creator_role"),
        "approver_role": payload.get("approver_role"),
        "single_agent_controlled": payload.get("candidate_created_by") == payload.get("candidate_approved_by"),
        "governance_version": TRADING_BRAIN_GOVERNANCE_VERSION,
        "trading_action_allowed": False,
        "timestamp": _now(),
    }
    append_json(FINAL_DECISIONS_FILE, audit_row)
    append_json(AUDIT_FILE, {"timestamp": _now(), "event": "FINAL_DECISION", "decision": audit_row})
    return {"status": "OK", "audit": audit_row}


def status() -> dict[str, Any]:
    registry = _materialize_registry()
    sess = _session_state()
    return {
        "paper_only": True,
        "live_not_allowed": True,
        "session": sess,
        "registry_counts": {
            "total": len(registry),
            "daily_core": len([a for a in registry if a["activation_type"] == "DAILY_CORE"]),
            "disabled_for_trading": len([a for a in registry if a["activation_type"] == "DISABLED_FOR_TRADING"]),
        },
        "bridge_candidates": len(list_candidates()),
    }


def active_agents() -> dict[str, Any]:
    state = _session_state()
    if not state.get("active"):
        return {"phase": state.get("phase"), "active_agents": []}
    regs = _materialize_registry()
    return {
        "phase": state.get("phase"),
        "active_agents": [a["agent_name"] for a in regs if a["activation_type"] == "DAILY_CORE"],
    }


def audit(*, limit: int | None = None, offset: int | None = None) -> dict[str, Any]:
    audit_page = read_json_history_page(AUDIT_FILE, limit=limit, offset=offset)
    votes_page = read_json_history_page(VOTES_FILE, limit=limit, offset=offset)
    decisions_page = read_json_history_page(FINAL_DECISIONS_FILE, limit=limit, offset=offset)
    return {
        "audit": audit_page["items"],
        "votes": votes_page["items"],
        "final_decisions": decisions_page["items"],
        "pagination": {
            "audit": {key: audit_page[key] for key in ("limit", "offset", "next_offset", "total", "has_more", "bounded")},
            "votes": {key: votes_page[key] for key in ("limit", "offset", "next_offset", "total", "has_more", "bounded")},
            "final_decisions": {key: decisions_page[key] for key in ("limit", "offset", "next_offset", "total", "has_more", "bounded")},
        },
    }


def emergency_halt(reason: str) -> dict[str, Any]:
    from app import kill_switch
    from app.runtime_lifecycle_coordinator import stop_auto_approval

    state = _session_state()
    state["emergency_halt"] = True
    state["active"] = False
    state["phase"] = "SESSION_CLOSED"
    write_json(SESSION_FILE, state)
    kill_switch.halt(reason or "emergency_halt")
    approval = stop_auto_approval(reason="emergency_halt")
    append_json(AUDIT_FILE, {"timestamp": _now(), "event": "EMERGENCY_HALT", "reason": reason})
    return {
        "ok": True,
        "emergency_halt": True,
        "reason": reason,
        "kill_switch": kill_switch.strict_entry_status(),
        "paper_auto_approval_cleanup": approval,
    }


def resume_paper_only() -> dict[str, Any]:
    cfg = load_config()
    if str(cfg.trading_mode).upper() != "PAPER" or bool(cfg.allow_live_trading) or bool(cfg.dhan_live_order_enabled):
        return {"blocked": True, "reason": "NO_TRADE: resume allowed only in PAPER mode with live flags false"}
    state = _session_state()
    state["emergency_halt"] = False
    write_json(SESSION_FILE, state)
    append_json(AUDIT_FILE, {"timestamp": _now(), "event": "RESUME_PAPER_ONLY"})
    return {"ok": True, "emergency_halt": False}


def supervisor_status() -> dict[str, Any]:
    return _supervisor_state()


def paper_auto_approval_status() -> dict[str, Any]:
    cfg = load_config()
    state = _paper_auto_approval_state()
    if not read_json(AUTO_APPROVAL_FILE, None):
        state["enabled"] = False
        state["status"] = "STOPPED"
    canonical = canonical_paper_auto_approval(cfg, state=state)
    state.update(canonical)
    blockers = _paper_auto_approval_blockers(cfg)
    board = decision_board()
    state["activation_gate"] = {
        "allowed": not blockers,
        "blockers": blockers,
        "provider_status": board.get("provider_status"),
        "provider_failure_reason": board.get("provider_failure_reason"),
        "last_provider_success_at": board.get("last_provider_success_at"),
        "last_provider_error_at": board.get("last_provider_error_at"),
        "cache_age_seconds": board.get("cache_age_seconds"),
        "cache_ttl_seconds": board.get("cache_ttl_seconds"),
        "cooldown_until": board.get("cooldown_until"),
        "using_cached_data": bool(board.get("using_cached_data", False)),
        "fresh_symbols_count": board.get("fresh_symbols_count"),
        "stale_symbols_count": board.get("stale_symbols_count"),
        "missing_ltp_count": board.get("missing_ltp_count"),
        "eligible_symbols_count": board.get("eligible_symbols_count"),
        "ltp_only_symbols_count": board.get("ltp_only_symbols_count"),
        "candle_ready_symbols_count": board.get("candle_ready_symbols_count"),
        "live_not_allowed": str(cfg.trading_mode).upper() == "PAPER" and not bool(cfg.allow_live_trading) and not bool(cfg.dhan_live_order_enabled),
        "live_order_enabled": bool(cfg.dhan_live_order_enabled),
        "allow_live_trading": bool(cfg.allow_live_trading),
        "trading_mode": str(cfg.trading_mode).upper(),
    }
    return state


def _parse_time(raw: Any) -> datetime | None:
    try:
        ts = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        return ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)
    except Exception:
        return None


def _position_monitor_healthy() -> bool:
    positions = read_json("positions.json", []) or []
    if not isinstance(positions, list):
        return False
    for row in positions:
        if not isinstance(row, dict):
            return False
        if row.get("status") not in {None, "OPEN", "CLOSED"}:
            return False
    try:
        from app.position_monitor import fast_monitor_health

        if fast_monitor_health().get("monitor_blocking_new_entries"):
            return False
    except Exception:
        return False
    return True


def _paper_auto_approval_blockers(cfg) -> list[str]:
    blockers: list[str] = []
    market = market_status()
    board = decision_board()
    positions = read_json("positions.json", []) or []
    open_positions = [p for p in positions if p.get("status") == "OPEN"]
    latest = board.get("latest_candidate") or {}

    if str(cfg.trading_mode).upper() != "PAPER":
        blockers.append("TRADING_MODE_NOT_PAPER")
    if bool(cfg.allow_live_trading):
        blockers.append("ALLOW_LIVE_TRADING_TRUE")
    if bool(cfg.dhan_live_order_enabled):
        blockers.append("LIVE_ORDER_ENABLED_TRUE")
    if not (str(cfg.trading_mode).upper() == "PAPER" and not bool(cfg.allow_live_trading) and not bool(cfg.dhan_live_order_enabled)):
        blockers.append("LIVE_NOT_ALLOWED_FALSE")
    if not market.get("market_open"):
        blockers.append("MARKET_NOT_OPEN")
    provider_status = str(board.get("provider_status") or "NO_DATA").upper()
    cache_age = board.get("cache_age_seconds")
    cache_ttl = board.get("cache_ttl_seconds")
    cache_stale = cache_age is None or cache_ttl is None or float(cache_age or 0) > float(cache_ttl or 0)
    if provider_status == "RATE_LIMITED" and cache_stale:
        blockers.append("PROVIDER_RATE_LIMITED_STALE_CACHE")
    if provider_status in {"STALE_CACHE", "PROVIDER_ERROR", "NO_DATA", "EMPTY_CACHE", "MARKET_CLOSED", "ENTITLEMENT_EMPTY", "UNAUTHORIZED", "PARSER_ERROR", "COOLDOWN_ACTIVE"}:
        blockers.append(provider_status)
    if provider_status == "CACHE_FALLBACK" and cache_stale:
        blockers.append("CACHE_FALLBACK_STALE")
    if board.get("blocking_rule") == "INITIAL_STATE":
        blockers.append("DECISION_BOARD_INITIAL_STATE")
    if bool(getattr(cfg, "paper_auto_approval_block_if_decision_board_stale", True)):
        updated_at = _parse_time(board.get("last_update_timestamp"))
        if updated_at and (datetime.now(timezone.utc) - updated_at).total_seconds() > 300:
            blockers.append("DECISION_BOARD_STALE")
    if board.get("final_decision") == "CANDIDATE_PENDING_APPROVAL" and board.get("no_trade_reason") is not None:
        blockers.append("DECISION_BOARD_INCONSISTENT_PENDING_CANDIDATE")
    if board.get("candidate_id") and latest and latest.get("candidate_id") != board.get("candidate_id"):
        blockers.append("DECISION_BOARD_CANDIDATE_MISMATCH")
    if int(board.get("eligible_symbols_count") or 0) <= 0:
        blockers.append("NO_ELIGIBLE_SYMBOLS")
    if int(board.get("fresh_symbols_count") or 0) <= 0:
        blockers.append("NO_FRESH_LTP_DATA")
    if bool(getattr(cfg, "paper_auto_approval_block_if_position_monitor_not_ready", True)) and not _position_monitor_healthy():
        blockers.append("POSITION_MONITOR_UNHEALTHY")
    if str(board.get("risk_status")).upper() not in {"PASS", "OK", "GREEN"}:
        blockers.append("RISK_NOT_PASS")
    if str(board.get("compliance_status")).upper() not in {"PASS", "OK", "GREEN"}:
        blockers.append("COMPLIANCE_NOT_PASS")
    if str(board.get("scope_status")).upper() not in {"PASS", "OK", "GREEN"}:
        blockers.append("SCOPE_NOT_PASS")
    if len(open_positions) > int(getattr(cfg, "paper_auto_approval_max_open_positions", getattr(cfg, "max_open_positions", 0))):
        blockers.append("MAX_OPEN_POSITIONS_BREACHED")
    daily = read_json("daily_state.json", {}) or {}
    if int(daily.get("trades", 0) or 0) >= int(getattr(cfg, "paper_auto_approval_max_trades_per_day", getattr(cfg, "max_trades_per_day", 0))):
        blockers.append("MAX_TRADES_PER_DAY_BREACHED")
    if latest:
        if int(latest.get("confidence", 0) or 0) < int(getattr(cfg, "paper_auto_approval_min_confidence", getattr(cfg, "min_confidence", 0))):
            blockers.append("CONFIDENCE_BELOW_AUTO_APPROVAL_THRESHOLD")
        if float(latest.get("planned_rr", 0) or 0) < float(getattr(cfg, "paper_auto_approval_min_rr", getattr(cfg, "min_rr", 0.0))):
            blockers.append("RR_BELOW_AUTO_APPROVAL_THRESHOLD")
        allowed_symbols = [str(s).upper() for s in getattr(cfg, "paper_auto_approval_allowed_symbols", [])]
        if allowed_symbols and str(latest.get("symbol", "")).upper() not in allowed_symbols:
            blockers.append("SYMBOL_NOT_AUTO_APPROVAL_ALLOWED")
        allowed_strategies = [str(s).upper() for s in getattr(cfg, "paper_auto_approval_allowed_strategies", [])]
        if allowed_strategies and str(latest.get("strategy", "")).upper() not in allowed_strategies:
            blockers.append("STRATEGY_NOT_AUTO_APPROVAL_ALLOWED")
    else:
        blockers.append("NO_PENDING_CANDIDATE")
    if any(p.get("status") == "OPEN" and latest and p.get("symbol") == latest.get("symbol") for p in open_positions):
        blockers.append("DUPLICATE_OPEN_POSITION")
    return blockers


def _offline_acceptance_execution_allowed() -> bool:
    if os.environ.get("NSE_OFFLINE_ACCEPTANCE_TEST") != "true":
        return False
    try:
        from app import storage

        data_path = storage.DATA.resolve()
        tmp_root = Path("/tmp").resolve()
        return (
            data_path.name.startswith("nse66-offline-")
            and data_path.is_dir()
            and data_path.is_relative_to(tmp_root)
        )
    except Exception:
        return False


def paper_auto_approval_start(dry_run: bool = False, offline_test_execute: bool = False) -> dict[str, Any]:
    cfg = load_config()
    blockers = _paper_auto_approval_blockers(cfg)
    if blockers:
        reason = "WAITING_FOR_CANDIDATE" if "NO_PENDING_CANDIDATE" in blockers else "NO_TRADE: paper auto approval safety gates failed"
        blocked = {"blocked": True, "reason": reason, "blockers": blockers, "dry_run": bool(dry_run)}
        append_json(AUDIT_FILE, {"timestamp": _now(), "event": "PAPER_AUTO_APPROVAL_BLOCKED", "data": blocked})
        return blocked
    if dry_run:
        return {"ok": True, "dry_run": True, "status": "PAPER_AUTO_APPROVAL_DRY_RUN_PASS", "paper_auto_approval_would_start": True}
    if offline_test_execute:
        if not _offline_acceptance_execution_allowed():
            return {"blocked": True, "reason": "OFFLINE_TEST_EXECUTE_NOT_ALLOWED", "blockers": ["NOT_OFFLINE_ACCEPTANCE_TEST"]}
        board = decision_board()
        latest = board.get("latest_candidate") or {}
        if not latest.get("candidate_id"):
            return {"blocked": True, "reason": "WAITING_FOR_CANDIDATE", "blockers": ["NO_PENDING_CANDIDATE"]}
        result = approve_candidate_and_execute(latest["candidate_id"], "Chief Trading Officer", "offline paper auto approval acceptance", cfg, market_status(), risk_validate)
        append_json(AUDIT_FILE, {"timestamp": _now(), "event": "PAPER_AUTO_APPROVAL_OFFLINE_TEST_EXECUTE", "result": result})
        return {"ok": bool(result.get("ok")), "offline_test_execute": True, "result": result}
    from app.runtime_lifecycle_coordinator import start_auto_approval_for_active_session

    started = start_auto_approval_for_active_session(dry_run=dry_run, reason="manual_start")
    if not started.get("ok"):
        blocked = {
            "blocked": True,
            "reason": started.get("reason") or started.get("status") or "NO_ACTIVE_SESSION_LEASE",
            "blockers": [started.get("reason") or started.get("status") or "NO_ACTIVE_SESSION_LEASE"],
            "dry_run": bool(dry_run),
        }
        append_json(AUDIT_FILE, {"timestamp": _now(), "event": "PAPER_AUTO_APPROVAL_BLOCKED", "data": blocked})
        return blocked
    state = started.get("paper_auto_approval") or _paper_auto_approval_state()
    append_json(AUDIT_FILE, {"timestamp": _now(), "event": "PAPER_AUTO_APPROVAL_STARTED", "state": state})
    return {"ok": True, "paper_auto_approval": state}


def paper_auto_approval_stop() -> dict[str, Any]:
    from app.runtime_lifecycle_coordinator import stop_auto_approval

    stopped = stop_auto_approval(reason="manual_stop")
    state = stopped.get("paper_auto_approval") or _paper_auto_approval_state()
    append_json(AUDIT_FILE, {"timestamp": _now(), "event": "PAPER_AUTO_APPROVAL_STOPPED", "state": state})
    return {"ok": True, "paper_auto_approval": state}


def supervisor_start() -> dict[str, Any]:
    cfg = load_config()
    market = market_status()
    if str(cfg.trading_mode).upper() != "PAPER" or bool(cfg.allow_live_trading) or bool(cfg.dhan_live_order_enabled):
        return {"blocked": True, "reason": "NO_TRADE: supervisor can run only in PAPER mode with live flags false"}
    if not market.get("market_open"):
        return {"blocked": True, "reason": "NO_TRADE: market closed"}
    state = _supervisor_state()
    state.update({"running": True, "last_started_at": _now(), "reason": "manual_start"})
    write_json(SUPERVISOR_FILE, state)
    append_json(AUDIT_FILE, {"timestamp": _now(), "event": "SUPERVISOR_START"})
    return {"ok": True, "supervisor": state}


def supervisor_stop(reason: str = "manual_stop") -> dict[str, Any]:
    state = _supervisor_state()
    state.update({"running": False, "last_stopped_at": _now(), "reason": reason})
    write_json(SUPERVISOR_FILE, state)
    append_json(AUDIT_FILE, {"timestamp": _now(), "event": "SUPERVISOR_STOP", "reason": reason})
    return {"ok": True, "supervisor": state}


def eod_summary() -> dict[str, Any]:
    journal = read_json("trade_journal.json", [])
    wins = [j for j in journal if float(j.get("pnl", 0) or 0) > 0]
    losses = [j for j in journal if float(j.get("pnl", 0) or 0) < 0]
    gross_pnl = float(sum(float(j.get("pnl", 0) or 0) for j in journal))
    estimated_charges = float(max(0.0, len(journal) * 20.0))
    estimated_slippage = float(max(0.0, len(journal) * 5.0))
    net_pnl = gross_pnl - estimated_charges - estimated_slippage
    return {
        "trading_date": datetime.now(timezone.utc).date().isoformat(),
        "total_trades": len(journal),
        "gross_pnl": gross_pnl,
        "estimated_charges": estimated_charges,
        "estimated_slippage": estimated_slippage,
        "net_pnl": net_pnl,
        "win_rate": (len(wins) / len(journal) * 100.0) if journal else 0.0,
        "average_win": (sum(float(j.get("pnl", 0) or 0) for j in wins) / len(wins)) if wins else 0.0,
        "average_loss": (sum(float(j.get("pnl", 0) or 0) for j in losses) / len(losses)) if losses else 0.0,
        "paper_only_confirmed": True,
        "live_not_allowed": True,
    }
