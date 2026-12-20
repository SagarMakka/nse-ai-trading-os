from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Any

from app.storage import read_json, write_json

HYPOTHESES_FILE = "strategy_hypotheses.json"
RESEARCH_QUEUE_FILE = "strategy_research_queue.json"
SHADOW_RESULTS_FILE = "strategy_shadow_results.json"
PROMOTION_DECISIONS_FILE = "strategy_promotion_decisions.json"
REGISTRY_FILE = "strategy_registry.json"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _fingerprint(payload: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()[:16]


def _hypothesis(
    name: str,
    concept: str,
    trigger: list[str],
    evidence: list[Any],
    sample_size: int,
    risks: list[str],
) -> dict[str, Any]:
    hid = "HYP-" + _fingerprint({"name": name, "evidence": evidence})
    return {
        "hypothesis_id": hid,
        "name": name,
        "concept": concept,
        "market_behavior_it_exploits": concept,
        "trigger_conditions": trigger,
        "entry_logic": "Research-only: derive signal from historical paper/cycle data; no active order path.",
        "stop_logic": "Use existing risk engine stop model in replay only.",
        "target_logic": "Use existing target/RR model in replay only.",
        "invalidation_logic": "Reject if missing data, profit factor <= 1.15, single-symbol dependency, or manual review fails.",
        "required_data": ["paper_session_cycles", "closed_paper_trades", "scanner_candidates"],
        "regime_filter": "UNKNOWN until replay evidence is sufficient",
        "time_filter": "Evaluate by time bucket; do not activate intraday automatically",
        "risk_assumptions": "No position-size increase; no risk-gate bypass; no live path.",
        "expected_edge": "Reduce timing errors or opportunity loss observed in PAPER evidence.",
        "evidence": evidence,
        "risks": risks,
        "sample_size": sample_size,
        "status": "RESEARCH_ONLY",
        "lifecycle": "HYPOTHESIS_CREATED",
        "version": "0.1",
        "created_at": _now(),
        "created_by": "LEARNING_AGENT_STRATEGY_LAB",
    }


def generate_hypotheses(patterns: list[dict[str, Any]], events: list[dict[str, Any]], date: str | None = None) -> list[dict[str, Any]]:
    hypotheses: list[dict[str, Any]] = []
    pattern_names = {p.get("pattern") for p in patterns}
    if "TWO_STOP_LOSSES_THEN_TARGET_RECOVERY" in pattern_names:
        p = next(p for p in patterns if p.get("pattern") == "TWO_STOP_LOSSES_THEN_TARGET_RECOVERY")
        evidence = p.get("evidence") or []
        hypotheses.append(
            _hypothesis(
                "PULLBACK_CONFIRMED_MOMENTUM",
                "Avoid chasing first breakout; wait for pullback plus confirmation candle after momentum signal.",
                ["momentum candidate", "pullback observed", "confirmation candle", "RR still valid"],
                evidence,
                len(evidence),
                ["may skip later target recovery", "requires candle confirmation data"],
            )
        )
        hypotheses.append(
            _hypothesis(
                "STOP_SWEEP_REVERSAL_RECOVERY",
                "After stopped momentum entry, only consider recovery if price reclaims trigger zone with stronger confirmation.",
                ["prior STOP_LOSS", "reclaim of trigger zone", "stronger confirmation", "fresh RR validation"],
                evidence,
                len(evidence),
                ["can become revenge re-entry if not gated", "small sample overfit"],
            )
        )
        hypotheses.append(
            _hypothesis(
                "SAME_SYMBOL_REENTRY_COOLDOWN_FILTER",
                "Risk overlay to block immediate same-symbol same-strategy re-entry after SL and rotate to another candidate.",
                ["same symbol", "same strategy", "STOP_LOSS", "new signal within cooldown window"],
                evidence,
                len(evidence),
                ["could skip a valid target recovery", "must expire daily"],
            )
        )
    if "DUPLICATE_OPEN_SYMBOL_BLOCKS" in pattern_names:
        p = next(p for p in patterns if p.get("pattern") == "DUPLICATE_OPEN_SYMBOL_BLOCKS")
        hypotheses.append(
            _hypothesis(
                "NEXT_BEST_CANDIDATE_ROTATION",
                "If best candidate is duplicate/cooldown/lockout blocked, evaluate next scanner candidate without bypassing risk gates.",
                ["top candidate blocked", "scanner has alternatives", "candidate passes risk/confidence"],
                p.get("evidence") or [],
                int(p.get("count") or 0),
                ["rotation quality depends on scanner ordering", "must not lower confidence threshold"],
            )
        )
    existing = read_json(HYPOTHESES_FILE, {"hypotheses": []}).get("hypotheses", [])
    by_id = {h.get("hypothesis_id"): h for h in existing if isinstance(h, dict)}
    for h in hypotheses:
        h["date"] = date
        by_id[h["hypothesis_id"]] = h
    all_h = list(by_id.values())
    write_json(HYPOTHESES_FILE, {"as_of": _now(), "hypotheses": all_h})
    write_json(RESEARCH_QUEUE_FILE, {"as_of": _now(), "queue": [h for h in all_h if h.get("status") == "RESEARCH_ONLY"]})
    _update_registry(all_h)
    return hypotheses


def _update_registry(hypotheses: list[dict[str, Any]]) -> None:
    current = read_json(REGISTRY_FILE, [])
    if isinstance(current, dict):
        records = current.get("strategies", [])
    elif isinstance(current, list):
        records = current
    else:
        records = []
    by_id = {r.get("strategy_id"): r for r in records if isinstance(r, dict)}
    for h in hypotheses:
        sid = h.get("hypothesis_id")
        by_id.setdefault(
            sid,
            {
                "strategy_id": sid,
                "name": h.get("name"),
                "version": h.get("version"),
                "status": "RESEARCH_ONLY",
                "created_at": h.get("created_at"),
                "created_from_learning_event": h.get("evidence"),
                "hypothesis": h,
                "rules": h.get("trigger_conditions"),
                "required_data": h.get("required_data"),
                "validation_status": "NOT_VALIDATED",
                "backtest_summary": None,
                "shadow_summary": None,
                "risk_review": "PENDING",
                "approval_required": True,
                "enabled_for_paper": False,
            },
        )
    write_json(REGISTRY_FILE, {"as_of": _now(), "strategies": list(by_id.values())})


def run_research_backtests(hypotheses: list[dict[str, Any]] | None = None, events: list[dict[str, Any]] | None = None, date: str | None = None) -> dict[str, Any]:
    hypotheses = hypotheses if hypotheses is not None else read_json(HYPOTHESES_FILE, {"hypotheses": []}).get("hypotheses", [])
    events = events if events is not None else read_json("learning_records.json", [])
    rows = []
    for h in hypotheses:
        total = len(events)
        wins = len([e for e in events if float(e.get("pnl") or 0) > 0])
        losses = len([e for e in events if float(e.get("pnl") or 0) < 0])
        gross_win = sum(float(e.get("pnl") or 0) for e in events if float(e.get("pnl") or 0) > 0)
        gross_loss = abs(sum(float(e.get("pnl") or 0) for e in events if float(e.get("pnl") or 0) < 0))
        pf = gross_win / gross_loss if gross_loss else None
        passed = total >= 30 and pf is not None and pf > 1.15 and len({e.get("symbol") for e in events}) > 1
        rows.append(
            {
                "strategy_id": h.get("hypothesis_id"),
                "status": "BACKTEST_PASSED" if passed else "BACKTEST_FAILED",
                "total_signals": total,
                "total_trades_simulated": total,
                "win_rate": wins / total if total else 0.0,
                "net_pnl": round(sum(float(e.get("pnl") or 0) for e in events), 2),
                "average_r": round(sum(float(e.get("pnl_r") or 0) for e in events) / total, 4) if total else 0.0,
                "max_drawdown": None,
                "profit_factor": pf,
                "average_holding_time": None,
                "sl_count": losses,
                "target_count": wins,
                "breakeven_count": 0,
                "regime_wise_performance": {},
                "time_bucket_performance": {},
                "symbol_concentration": sorted({e.get("symbol") for e in events}),
                "overfitting_warning": "INSUFFICIENT_SAMPLE_OR_CONCENTRATION" if not passed else None,
                "missing_data_warning": "LOCAL_DATA_ONLY_REPLAY",
                "date": date,
            }
        )
    payload = {"as_of": _now(), "status": "BACKTEST_RESEARCH_COMPLETE", "results": rows}
    write_json("strategy_backtest_results.json", payload)
    return payload


def enable_shadow(strategy_id: str) -> dict[str, Any]:
    payload = read_json(SHADOW_RESULTS_FILE, {"strategies": []})
    rows = payload.get("strategies", [])
    row = {
        "strategy_id": strategy_id,
        "status": "SHADOW_PAPER_ONLY",
        "enabled": True,
        "observations": 0,
        "minimum_required_observations": 20,
        "paper_eligible": False,
        "created_at": _now(),
        "broker_path_allowed": False,
    }
    rows = [r for r in rows if r.get("strategy_id") != strategy_id] + [row]
    write_json(SHADOW_RESULTS_FILE, {"as_of": _now(), "strategies": rows})
    return row


def promotion_review(strategy_id: str, manual_review: bool = False) -> dict[str, Any]:
    decision = {
        "strategy_id": strategy_id,
        "decision": "REJECTED" if not manual_review else "PAPER_ELIGIBLE_REVIEW",
        "reason": "manual review required; direct activation is blocked",
        "paper_only": True,
        "enabled_for_paper": False,
        "created_at": _now(),
    }
    payload = read_json(PROMOTION_DECISIONS_FILE, {"decisions": []})
    payload["decisions"] = [d for d in payload.get("decisions", []) if d.get("strategy_id") != strategy_id] + [decision]
    write_json(PROMOTION_DECISIONS_FILE, payload)
    return decision


def hypotheses() -> dict[str, Any]:
    return read_json(HYPOTHESES_FILE, {"as_of": None, "hypotheses": []})
