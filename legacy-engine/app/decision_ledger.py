from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from app.storage import read_json, write_json

LEDGER_FILE = "decision_ledger.json"
MAX_LEDGER_EVENTS = 500


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _first_non_empty(*values: Any) -> Any:
    for value in values:
        if value not in (None, "", [], {}):
            return value
    return None


def _selected_count(summary: dict[str, Any]) -> int:
    count = summary.get("scanner_selected_candidates_count")
    if count is None:
        count = summary.get("selected_candidates_count")
    if count is not None:
        try:
            return int(count)
        except Exception:
            return 0
    selected = summary.get("scanner_selected_candidates") or summary.get("selected_candidates") or []
    return len(selected) if isinstance(selected, list) else 0


def decision_trace_id(summary: dict[str, Any]) -> str:
    existing = summary.get("decision_trace_id")
    if existing:
        return str(existing)

    cycle = summary.get("cycle")
    ts = summary.get("timestamp") or _now()
    score = _as_dict(summary.get("score_components"))
    symbol = (
        summary.get("selected_symbol")
        or summary.get("symbol")
        or score.get("symbol")
        or "NONE"
    )
    safe_ts = str(ts).replace(":", "").replace(".", "")
    return f"cycle-{cycle or 'NA'}-{symbol}-{safe_ts}"


def infer_decision_stage(summary: dict[str, Any]) -> str:
    final_decision = str(summary.get("final_decision") or "").upper()
    status = str(summary.get("status") or "").upper()

    if summary.get("paper_order_id") or final_decision in {"ORDER_PLACED", "POSITION_OPEN"} or "ORDER_PLACED" in status:
        return "ORDER"
    if summary.get("risk_gate_reason"):
        return "RISK_GATE"
    if summary.get("new_entries_blocked") or summary.get("provider_entry_blocked"):
        return "PROVIDER_OR_ENTRY_GATE"
    if summary.get("blockers_status"):
        return "SAFETY_BLOCKER"
    if _selected_count(summary) > 0 and not summary.get("candidate_id"):
        return "SCANNER_TO_STRATEGY"
    if summary.get("candidate_id"):
        return "CANDIDATE_EVALUATED"
    if summary.get("no_trade_reason"):
        return "NO_TRADE_REASONED"
    return "UNKNOWN"


def enrich_decision_summary(summary: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(summary, dict):
        return {}

    enriched = dict(summary)
    score = _as_dict(enriched.get("score_components"))

    final_decision = _first_non_empty(enriched.get("final_decision"), "NO_TRADE")
    no_trade_reason = _first_non_empty(
        enriched.get("risk_gate_reason"),
        enriched.get("new_entries_block_reason"),
        enriched.get("provider_block_reason"),
        enriched.get("blockers_status"),
        enriched.get("no_trade_reason"),
        enriched.get("diagnostic_no_trade_reason"),
    )

    selected_candidates = enriched.get("scanner_selected_candidates") or enriched.get("selected_candidates") or []
    if not isinstance(selected_candidates, list):
        selected_candidates = []

    missing: list[str] = []
    if not final_decision:
        missing.append("final_decision")
    if str(final_decision).upper() == "NO_TRADE" and not no_trade_reason:
        missing.append("no_trade_reason")
    if _selected_count(enriched) > 0 and not enriched.get("candidate_id") and not no_trade_reason:
        missing.append("candidate_or_rejection_reason")
    if not enriched.get("strategy_status"):
        missing.append("strategy_status")
    if not enriched.get("agent_status"):
        missing.append("agent_status")

    decision_event = {
        "decision_trace_id": decision_trace_id(enriched),
        "timestamp": enriched.get("timestamp") or _now(),
        "cycle": enriched.get("cycle"),
        "status": enriched.get("status"),
        "decision_flow_status": "EVIDENCE_COMPLETE" if not missing else "EVIDENCE_INCOMPLETE",
        "decision_blocker_stage": infer_decision_stage(enriched),
        "decision_evidence_missing": missing,
        "final_decision": final_decision,
        "no_trade_reason": no_trade_reason,
        "strategy_status": enriched.get("strategy_status") or "UNKNOWN",
        "agent_status": enriched.get("agent_status") or "UNKNOWN",
        "risk_gate_reason": enriched.get("risk_gate_reason"),
        "provider_entry_blocked": bool(enriched.get("provider_entry_blocked")),
        "new_entries_blocked": bool(enriched.get("new_entries_blocked")),
        "candidate_id": enriched.get("candidate_id"),
        "symbol": _first_non_empty(enriched.get("selected_symbol"), enriched.get("symbol"), score.get("symbol")),
        "direction": _first_non_empty(enriched.get("selected_direction"), score.get("direction")),
        "entry_price": _first_non_empty(enriched.get("entry_price"), score.get("entry_price")),
        "stop_loss": _first_non_empty(enriched.get("stop_loss"), score.get("stop_loss")),
        "target": _first_non_empty(enriched.get("target"), score.get("target")),
        "confidence_score": _first_non_empty(enriched.get("confidence_score"), score.get("confidence")),
        "required_confidence_threshold": enriched.get("required_confidence_threshold"),
        "strategy": _first_non_empty(enriched.get("selected_strategy"), score.get("strategy"), score.get("strategy_id")),
        "scanner_scanned_count": enriched.get("scanner_scanned_count"),
        "scanner_selected_candidates_count": _selected_count(enriched),
        "scanner_selected_candidates": selected_candidates,
        "scanner_top_rejection_reasons": enriched.get("scanner_top_rejection_reasons"),
        "best_rejected_candidate_symbol": enriched.get("best_rejected_candidate_symbol"),
        "rejection_summary": enriched.get("rejection_summary"),
    }

    enriched.update(decision_event)
    return enriched


def append_decision_event(summary: dict[str, Any], *, source: str = "paper_session_loop") -> dict[str, Any]:
    event = enrich_decision_summary(summary)
    event["source"] = source

    ledger = read_json(LEDGER_FILE, []) or []
    if not isinstance(ledger, list):
        ledger = []

    ledger.append(event)
    write_json(LEDGER_FILE, ledger[-MAX_LEDGER_EVENTS:])
    return event


def latest_decision_event() -> dict[str, Any]:
    ledger = read_json(LEDGER_FILE, []) or []
    if isinstance(ledger, list) and ledger:
        last = ledger[-1]
        return last if isinstance(last, dict) else {}
    return {}


def decision_snapshot(summary: dict[str, Any] | None = None) -> dict[str, Any]:
    if isinstance(summary, dict) and summary:
        return enrich_decision_summary(summary)
    return latest_decision_event()
