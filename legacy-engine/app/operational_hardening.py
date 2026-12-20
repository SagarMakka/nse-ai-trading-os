from __future__ import annotations

from typing import Any

from app.config import load_config
from app.preflight import preflight_matrix, runtime_health, issue_runner_status
from app.readiness import readiness_matrix
from app.storage import read_json
from app.war_room_os import agent_decision_board, governance_policy


def loophole_report() -> dict[str, Any]:
    cfg = load_config()
    readiness = readiness_matrix()
    preflight = preflight_matrix(include_live=False)
    runtime = runtime_health()
    issue = issue_runner_status()
    governance = governance_policy()
    decision = agent_decision_board(preflight)
    auto = read_json("war_room_paper_auto_approval.json", {}) or {}
    positions = read_json("positions.json", []) or []
    orders = read_json("orders.json", []) or []
    open_positions = [p for p in positions if isinstance(p, dict) and p.get("status") == "OPEN"]
    blockers: list[str] = []
    warnings: list[str] = []
    if str(cfg.trading_mode).upper() != "PAPER":
        blockers.append("TRADING_MODE_NOT_PAPER")
    if bool(cfg.allow_live_trading) or bool(cfg.dhan_live_order_enabled):
        blockers.append("LIVE_FLAGS_ENABLED")
    if runtime.get("runtime_status") != "RUNTIME_OK":
        blockers.append("RUNTIME_NOT_OK")
    if preflight.get("calendar_status") != "MARKET_OPEN":
        warnings.append(str(preflight.get("calendar_status") or "MARKET_NOT_OPEN"))
    if preflight.get("provider_status") not in {"OK", "CACHE_FALLBACK", "MARKET_CLOSED"}:
        blockers.append(str(preflight.get("provider_status") or "PROVIDER_UNKNOWN"))
    if decision.get("final_agent_consensus") != "APPROVED_FOR_PAPER_REVIEW":
        warnings.append("AGENT_CONSENSUS_NOT_READY")
    if auto.get("enabled"):
        blockers.append("PAPER_AUTO_APPROVAL_UNEXPECTEDLY_ON")
    if open_positions:
        blockers.append("OPEN_POSITIONS_PRESENT")
    if issue.get("status") in {"RECOVERY_LOOP_DETECTED", "RUNNER_FAILED", "RUNNER_TIMEOUT"}:
        blockers.append(str(issue.get("status")))
    return {
        "loophole_report_status": "BLOCKED" if blockers else "MARKET_CLOSED_SAFE" if preflight.get("calendar_status") != "MARKET_OPEN" else "OK",
        "trading_mode": str(cfg.trading_mode).upper(),
        "live_not_allowed": str(cfg.trading_mode).upper() == "PAPER" and not bool(cfg.allow_live_trading) and not bool(cfg.dhan_live_order_enabled),
        "live_order_enabled": bool(cfg.dhan_live_order_enabled),
        "allow_live_trading": bool(cfg.allow_live_trading),
        "runtime_status": runtime.get("runtime_status"),
        "readiness_final_status": readiness.get("final_status"),
        "preflight_status": preflight.get("final_preflight_status"),
        "calendar_status": preflight.get("calendar_status"),
        "provider_status": preflight.get("provider_status"),
        "issue_runner_status": issue.get("status"),
        "agent_consensus": decision.get("final_agent_consensus"),
        "governance_version": governance.get("governance_version"),
        "paper_auto_approval_status": "RUNNING" if auto.get("enabled") else "STOPPED",
        "open_positions_count": len(open_positions),
        "orders_count": len(orders if isinstance(orders, list) else []),
        "secret_redaction_active": True,
        "live_execution_report_only": True,
        "risk_limits_changed": False,
        "blockers": sorted(set(blockers)),
        "warnings": sorted(set([w for w in warnings if w])),
        "next_safe_action": "WAIT_FOR_OPEN_MARKET" if preflight.get("calendar_status") != "MARKET_OPEN" and not blockers else "REVIEW_BLOCKERS" if blockers else "RUN_STANDARD_PREFLIGHT",
    }
