from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
CP10_VERSION = "cp10-v1"

EVENT_TRADE_ALLOWED = "TRADE_ALLOWED"
EVENT_TRADE_BLOCKED = "TRADE_BLOCKED"
EVENT_NO_TRADE = "NO_TRADE"
EVENT_PROVIDER_BLOCKED = "PROVIDER_BLOCKED"
EVENT_FINAL30_BLOCKED = "FINAL30_BLOCKED"
EVENT_STRATEGY_BLOCKED = "STRATEGY_BLOCKED"
EVENT_RISK_REJECTED = "RISK_REJECTED"
EVENT_AGENT_BRIDGE_BLOCKED = "AGENT_BRIDGE_BLOCKED"
EVENT_PAPER_ORDER_PLACED = "PAPER_ORDER_PLACED"
EVENT_PAPER_ORDER_BLOCKED = "PAPER_ORDER_BLOCKED"
EVENT_POSITION_OPENED = "POSITION_OPENED"
EVENT_EXIT_REQUIRED = "EXIT_REQUIRED"
EVENT_EXITED = "EXITED"
EVENT_MONITOR_STALE = "MONITOR_STALE"
EVENT_AUTO_HEALER_ACTION = "AUTO_HEALER_ACTION"
EVENT_CHECKPOINT_RESUME = "CHECKPOINT_RESUME"
EVENT_SESSION_CLOSED = "SESSION_CLOSED"
EVENT_UNKNOWN = "UNKNOWN"

ALL_EVENT_TYPES = [
    EVENT_TRADE_ALLOWED, EVENT_TRADE_BLOCKED, EVENT_NO_TRADE,
    EVENT_PROVIDER_BLOCKED, EVENT_FINAL30_BLOCKED, EVENT_STRATEGY_BLOCKED,
    EVENT_RISK_REJECTED, EVENT_AGENT_BRIDGE_BLOCKED,
    EVENT_PAPER_ORDER_PLACED, EVENT_PAPER_ORDER_BLOCKED,
    EVENT_POSITION_OPENED, EVENT_EXIT_REQUIRED, EVENT_EXITED,
    EVENT_MONITOR_STALE, EVENT_AUTO_HEALER_ACTION,
    EVENT_CHECKPOINT_RESUME, EVENT_SESSION_CLOSED, EVENT_UNKNOWN,
]

LEARNING_HIGH_SIGNAL = "HIGH_SIGNAL"
LEARNING_LOW_SIGNAL = "LOW_SIGNAL"
LEARNING_NOISY = "NOISY"
LEARNING_DUPLICATE = "DUPLICATE"
LEARNING_STALE = "STALE"
LEARNING_INVALID = "INVALID"
LEARNING_NOT_ELIGIBLE = "NOT_ELIGIBLE"

ALL_LEARNING_QUALITIES = [
    LEARNING_HIGH_SIGNAL, LEARNING_LOW_SIGNAL, LEARNING_NOISY,
    LEARNING_DUPLICATE, LEARNING_STALE, LEARNING_INVALID,
    LEARNING_NOT_ELIGIBLE,
]

STALE_TRADING_DATE_DAYS = 7

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"

LEARNING_FILES = [
    "learning_records.json",
    "learning_runs.json",
    "learning_recommendations.json",
    "learning_strategy_scorecard.json",
    "learning_agent_scorecard.json",
    "strategy_selection_reports.json",
    "war_room_audit.json",
    "trade_journal.json",
    "orders.json",
    "positions.json",
]

OVERSIZED_BYTES = 5_000_000


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _now_iso() -> str:
    return _now_utc().isoformat()


def _today_ist() -> str:
    return _now_utc().astimezone(IST).date().isoformat()


def _safe_str(value: Any, fallback: str = "") -> str:
    if value is None:
        return fallback
    text = str(value).strip()
    return text if text else fallback


def _safe_int(value: Any, fallback: int = 0) -> int:
    try:
        v = int(value)
        return v
    except (TypeError, ValueError, OverflowError):
        return fallback


def _safe_float(value: Any, fallback: float | None = None) -> float | None:
    if value is None:
        return fallback
    try:
        return float(value)
    except (TypeError, ValueError):
        return fallback


def _safe_bool(value: Any, fallback: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return fallback
    return bool(value)


def _safe_list(value: Any, fallback: list | None = None) -> list:
    if isinstance(value, list):
        return value
    return list(fallback) if fallback else []


def _safe_dict(value: Any, fallback: dict | None = None) -> dict:
    if isinstance(value, dict):
        return value
    return dict(fallback) if fallback else {}


def _hash_hex(*parts: str) -> str:
    raw = "|".join(parts)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


def _serialize(obj: Any) -> Any:
    if isinstance(obj, datetime):
        return obj.isoformat()
    if isinstance(obj, list):
        return [_serialize(v) for v in obj]
    if isinstance(obj, dict):
        return {k: _serialize(v) for k, v in obj.items()}
    return obj


def _read_data_file(name: str, default: Any = None) -> Any:
    try:
        path = DATA / name
        if not path.exists() or not path.is_file():
            return default
        raw = path.read_text()
        if not raw.strip():
            return default
        return json.loads(raw)
    except Exception:
        return default


def _parse_dt_utc(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc)
    if isinstance(value, (int, float)):
        try:
            val = float(value)
            if val > 10_000_000_000:
                val /= 1000.0
            return datetime.fromtimestamp(val, tz=timezone.utc)
        except Exception:
            return None
    text = _safe_str(value)
    if not text:
        return None
    if text.isdigit():
        return _parse_dt_utc(float(text))
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=IST)
        return parsed.astimezone(timezone.utc)
    except Exception:
        return None


# ---------------------------------------------------------------------------
# 1. DecisionEvent
# ---------------------------------------------------------------------------
@dataclass
class DecisionEvent:
    schema_version: str = CP10_VERSION
    event_id: str = ""
    generated_at: str = ""
    trading_date: str = ""
    session_id: str = ""
    cycle_id: str = ""
    symbol: str = ""
    event_type: str = EVENT_UNKNOWN
    status: str = "UNKNOWN"
    final_verdict: str = ""
    allowed: bool = False
    blocker_code: str | None = None
    reason_code: str | None = None
    human_message: str = ""
    next_safe_action: str = "nse-auto-healer --status"
    source_component: str = ""
    source_schema: str = ""
    evidence: dict[str, Any] = field(default_factory=dict)
    blockers: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    confidence: float = 0.0
    learning_eligible: bool = False
    learning_quality: str = LEARNING_NOT_ELIGIBLE
    tags: list[str] = field(default_factory=list)
    raw_ref_hash: str = ""
    idempotency_key: str = ""


def make_decision_event_id(source: str, event_type: str, symbol: str, generated_at: str) -> str:
    return _hash_hex(source, event_type, symbol, generated_at[:19])


def make_decision_idempotency_key(source: str, event_type: str, blocker_code: str, symbol: str, trading_date: str) -> str:
    return _hash_hex(source, event_type, _safe_str(blocker_code), symbol, trading_date)


def _build_event_base(
    source_component: str,
    source_schema: str,
    raw_decision: Any,
) -> dict[str, Any]:
    if isinstance(raw_decision, dict):
        d = raw_decision
    elif hasattr(raw_decision, "__dataclass_fields__"):
        d = asdict(raw_decision)
    else:
        d = {}

    gen_at = _safe_str(d.get("generated_at") or _now_iso())
    trading_date = _safe_str(d.get("trading_date") or _today_ist())
    event_type = EVENT_UNKNOWN
    status = _safe_str(d.get("status") or "")
    allowed = _safe_bool(d.get("allowed"))
    blocker_code = _safe_str(d.get("blocker_code") or "")
    blocker_code = blocker_code if blocker_code else None
    reason_code = _safe_str(d.get("reason_code") or "")
    reason_code = reason_code if reason_code else None
    human = _safe_str(d.get("human_message") or "")
    next_action = _safe_str(d.get("next_safe_action") or "nse-auto-healer --status")
    symbol = _safe_str(d.get("symbol") or "")
    evidence = _safe_dict(d.get("evidence"))
    blockers = _safe_list(d.get("blockers"))
    warnings = _safe_list(d.get("warnings"))
    confidence = _safe_float(d.get("confidence") or 0.0) or 0.0

    return {
        "generated_at": gen_at,
        "trading_date": trading_date,
        "event_type": event_type,
        "status": status,
        "allowed": allowed,
        "blocker_code": blocker_code,
        "reason_code": reason_code,
        "human_message": human,
        "next_safe_action": next_action,
        "symbol": symbol,
        "evidence": evidence,
        "blockers": blockers,
        "warnings": warnings,
        "confidence": confidence,
        "source_component": source_component,
        "source_schema": source_schema,
    }


def _finalize_event(base: dict[str, Any], raw_decision: Any = None) -> DecisionEvent:
    event_type = base["event_type"]
    source = base["source_component"]
    symbol = base["symbol"]
    gen_at = base["generated_at"]
    blocker_code = base["blocker_code"]
    trading_date = base["trading_date"]

    event_id = make_decision_event_id(source, event_type, symbol, gen_at)
    idempotency_key = make_decision_idempotency_key(source, event_type, _safe_str(blocker_code), symbol, trading_date)

    raw_ref = ""
    if raw_decision is not None:
        try:
            if isinstance(raw_decision, dict):
                raw_ref = _hash_hex(json.dumps(raw_decision, sort_keys=True, default=str))
            elif hasattr(raw_decision, "__dataclass_fields__"):
                raw_ref = _hash_hex(json.dumps(asdict(raw_decision), sort_keys=True, default=str))
        except Exception:
            raw_ref = ""

    tags = base.get("tags", [])
    if not isinstance(tags, list):
        tags = []

    return DecisionEvent(
        schema_version=CP10_VERSION,
        event_id=event_id,
        generated_at=gen_at,
        trading_date=trading_date,
        session_id="",
        cycle_id="",
        symbol=symbol,
        event_type=event_type,
        status=base.get("status") or _status_from_event(event_type, base["allowed"], blocker_code),
        final_verdict=event_type,
        allowed=base["allowed"],
        blocker_code=blocker_code,
        reason_code=base["reason_code"],
        human_message=base["human_message"],
        next_safe_action=base["next_safe_action"],
        source_component=source,
        source_schema=base["source_schema"],
        evidence=base["evidence"],
        blockers=base["blockers"],
        warnings=base["warnings"],
        confidence=base["confidence"],
        learning_eligible=False,
        learning_quality=LEARNING_NOT_ELIGIBLE,
        tags=tags,
        raw_ref_hash=raw_ref,
        idempotency_key=idempotency_key,
    )


def _status_from_event(event_type: str, allowed: bool, blocker_code: str | None = None) -> str:
    if event_type == EVENT_UNKNOWN:
        return "UNKNOWN"
    if event_type == EVENT_NO_TRADE:
        return "NO_TRADE"
    if allowed:
        return "ALLOWED"
    if blocker_code:
        return "BLOCKED"
    return "UNKNOWN"


def classify_learning_quality(event: DecisionEvent) -> tuple[bool, str]:
    if event.event_type == EVENT_UNKNOWN and not event.blocker_code and not event.reason_code:
        return False, LEARNING_INVALID
    has_live_blocker = (
        event.blocker_code == "REAL_BROKER_ORDER_PATH_CALLED"
        or "REAL_BROKER_ORDER_PATH_CALLED" in str(event.blockers)
    )
    if event.event_type in (EVENT_PAPER_ORDER_BLOCKED, EVENT_UNKNOWN) and has_live_blocker:
        return False, LEARNING_NOT_ELIGIBLE

    if event.trading_date:
        try:
            dt = datetime.strptime(event.trading_date, "%Y-%m-%d").replace(tzinfo=IST)
            if (_now_utc() - dt.astimezone(timezone.utc)) > timedelta(days=STALE_TRADING_DATE_DAYS):
                return False, LEARNING_STALE
        except (ValueError, TypeError):
            pass

    if not event.symbol and event.event_type not in (
        EVENT_AUTO_HEALER_ACTION, EVENT_CHECKPOINT_RESUME, EVENT_SESSION_CLOSED, EVENT_UNKNOWN,
        EVENT_MONITOR_STALE, EVENT_RISK_REJECTED,
    ):
        return False, LEARNING_LOW_SIGNAL

    has_blocker_code = bool(event.blocker_code) and event.blocker_code not in ("ALLOWED", "UNKNOWN", "NOT_APPLICABLE", "")
    has_reason_code = bool(event.reason_code) and event.reason_code not in ("ALLOWED", "UNKNOWN", "NOT_APPLICABLE", "")
    has_typed_evidence = bool(event.evidence) and not _is_vague_evidence(event.evidence)

    high_signal_triggers = {
        EVENT_TRADE_ALLOWED: has_blocker_code or has_reason_code or has_typed_evidence,
        EVENT_TRADE_BLOCKED: has_blocker_code,
        EVENT_RISK_REJECTED: has_blocker_code or has_reason_code,
        EVENT_STRATEGY_BLOCKED: has_reason_code,
        EVENT_NO_TRADE: has_reason_code,
        EVENT_PROVIDER_BLOCKED: has_blocker_code,
        EVENT_FINAL30_BLOCKED: has_blocker_code,
        EVENT_AGENT_BRIDGE_BLOCKED: has_blocker_code,
        EVENT_EXIT_REQUIRED: has_reason_code,
        EVENT_EXITED: True,
        EVENT_POSITION_OPENED: True,
        EVENT_PAPER_ORDER_PLACED: True,
        EVENT_AUTO_HEALER_ACTION: has_blocker_code or has_reason_code,
        EVENT_SESSION_CLOSED: True,
        EVENT_CHECKPOINT_RESUME: True,
    }

    if event.event_type in high_signal_triggers and high_signal_triggers[event.event_type]:
        return True, LEARNING_HIGH_SIGNAL

    if has_blocker_code or has_reason_code:
        return True, LEARNING_LOW_SIGNAL

    if event.human_message and not has_blocker_code and not has_reason_code:
        return False, LEARNING_NOISY

    return False, LEARNING_LOW_SIGNAL


def _is_vague_evidence(evidence: dict[str, Any]) -> bool:
    if not evidence:
        return True
    keys = set(evidence.keys())
    if keys == {"raw_status"} or keys == {"status"}:
        return True
    return False


# ---------------------------------------------------------------------------
# CP7 conversion functions
# ---------------------------------------------------------------------------
def decision_event_from_provider_decision(
    decision: Any | None = None,
    *,
    raw_snapshot: dict[str, Any] | None = None,
) -> DecisionEvent:
    from app.decision_schemas import ProviderDecision, provider_decision_from_contract

    if decision is None:
        decision = provider_decision_from_contract(None, raw_snapshot)
    base = _build_event_base("provider", "decision_schemas.provider_decision_from_contract", decision)
    if _safe_bool(getattr(decision, "allowed", False)):
        base["event_type"] = EVENT_TRADE_ALLOWED
    elif getattr(decision, "blocker_code", None) in ("PROVIDER_AUTH_FAILED", "PROVIDER_FAILED", "KNOWN_PROVIDER"):
        base["event_type"] = EVENT_PROVIDER_BLOCKED
    else:
        base["event_type"] = EVENT_PROVIDER_BLOCKED
    if hasattr(decision, "symbol"):
        base["symbol"] = _safe_str(getattr(decision, "symbol", ""))
    event = _finalize_event(base, decision)
    event.learning_eligible, event.learning_quality = classify_learning_quality(event)
    return event


def decision_event_from_final30_decision(
    decision: Any | None = None,
    *,
    raw_facts: dict[str, Any] | None = None,
) -> DecisionEvent:
    from app.decision_schemas import Final30Decision, final30_decision_from_snapshot

    if decision is None:
        decision = final30_decision_from_snapshot(None, raw_facts)
    base = _build_event_base("final30", "decision_schemas.final30_decision_from_snapshot", decision)
    if _safe_bool(getattr(decision, "allowed", False)):
        base["event_type"] = EVENT_TRADE_ALLOWED
    else:
        base["event_type"] = EVENT_FINAL30_BLOCKED
    event = _finalize_event(base, decision)
    event.learning_eligible, event.learning_quality = classify_learning_quality(event)
    return event


def decision_event_from_strategy_decision(
    decision: Any | None = None,
    *,
    raw: dict[str, Any] | None = None,
) -> DecisionEvent:
    from app.decision_schemas import StrategyDecision, strategy_decision_from_candidate

    if decision is None:
        decision = strategy_decision_from_candidate(raw)
    base = _build_event_base("strategy", "decision_schemas.strategy_decision_from_candidate", decision)
    status = _safe_str(getattr(decision, "strategy_status", "")).upper()
    blocker = _safe_str(getattr(decision, "blocker_code", "") or "")
    if status == "PROCEED" and _safe_bool(getattr(decision, "allowed", False)):
        base["event_type"] = EVENT_TRADE_ALLOWED
    elif status == "NO_TRADE" and blocker and blocker != "NO_TRADE":
        base["event_type"] = EVENT_STRATEGY_BLOCKED
    elif status == "NO_TRADE":
        base["event_type"] = EVENT_NO_TRADE
    else:
        base["event_type"] = EVENT_NO_TRADE if not blocker else EVENT_STRATEGY_BLOCKED
    if hasattr(decision, "symbol"):
        base["symbol"] = _safe_str(getattr(decision, "symbol", ""))
    if hasattr(decision, "confidence"):
        base["confidence"] = _safe_float(getattr(decision, "confidence") or 0.0) or 0.0
    event = _finalize_event(base, decision)
    event.learning_eligible, event.learning_quality = classify_learning_quality(event)
    return event


def decision_event_from_risk_decision(
    decision: Any | None = None,
    *,
    raw: dict[str, Any] | None = None,
) -> DecisionEvent:
    from app.decision_schemas import RiskDecision, risk_decision_from_risk_result

    if decision is None:
        decision = risk_decision_from_risk_result(raw)
    base = _build_event_base("risk", "decision_schemas.risk_decision_from_risk_result", decision)
    if _safe_bool(getattr(decision, "allowed", False)):
        base["event_type"] = EVENT_TRADE_ALLOWED
    else:
        base["event_type"] = EVENT_RISK_REJECTED
    event = _finalize_event(base, decision)
    event.learning_eligible, event.learning_quality = classify_learning_quality(event)
    return event


def decision_event_from_agent_bridge_decision(
    decision: Any | None = None,
    *,
    raw: dict[str, Any] | None = None,
) -> DecisionEvent:
    from app.decision_schemas import AgentBridgeDecision, agent_bridge_decision_from_bridge_result

    if decision is None:
        decision = agent_bridge_decision_from_bridge_result(raw)
    base = _build_event_base("agent_bridge", "decision_schemas.agent_bridge_decision_from_bridge_result", decision)
    if _safe_bool(getattr(decision, "allowed", False)):
        base["event_type"] = EVENT_TRADE_ALLOWED
    else:
        base["event_type"] = EVENT_AGENT_BRIDGE_BLOCKED
    event = _finalize_event(base, decision)
    event.learning_eligible, event.learning_quality = classify_learning_quality(event)
    return event


def decision_event_from_paper_order_decision(
    decision: Any | None = None,
    *,
    raw: dict[str, Any] | None = None,
) -> DecisionEvent:
    from app.decision_schemas import PaperOrderDecision, paper_order_decision_from_order_result

    if decision is None:
        decision = paper_order_decision_from_order_result(raw)
    base = _build_event_base("paper_order", "decision_schemas.paper_order_decision_from_order_result", decision)
    status = _safe_str(getattr(decision, "order_status", "")).upper()
    if status == "ORDER_PLACED" and _safe_bool(getattr(decision, "allowed", False)):
        base["event_type"] = EVENT_PAPER_ORDER_PLACED
    elif getattr(decision, "is_live_path_touched", False):
        base["event_type"] = EVENT_PAPER_ORDER_BLOCKED
    elif status in ("ORDER_BLOCKED", "ORDER_REJECTED", "BLOCKED", "REJECTED"):
        base["event_type"] = EVENT_PAPER_ORDER_BLOCKED
    else:
        base["event_type"] = EVENT_UNKNOWN
    if hasattr(decision, "symbol"):
        base["symbol"] = _safe_str(getattr(decision, "symbol", ""))
    event = _finalize_event(base, decision)
    event.learning_eligible, event.learning_quality = classify_learning_quality(event)
    return event


def decision_event_from_fast_monitor_decision(
    decision: Any | None = None,
    *,
    raw: dict[str, Any] | None = None,
) -> DecisionEvent:
    from app.decision_schemas import FastMonitorDecision, fast_monitor_decision_from_status

    if decision is None:
        decision = fast_monitor_decision_from_status(raw)
    base = _build_event_base("fast_monitor", "decision_schemas.fast_monitor_decision_from_status", decision)
    monitor_status = _safe_str(getattr(decision, "monitor_status", "")).upper()
    if "STALE" in monitor_status or "BLOCKING" in str(getattr(decision, "blocker_code", "")).upper():
        base["event_type"] = EVENT_MONITOR_STALE
    elif _safe_bool(getattr(decision, "allowed", False)):
        base["event_type"] = EVENT_TRADE_ALLOWED
    else:
        base["event_type"] = EVENT_MONITOR_STALE
    event = _finalize_event(base, decision)
    event.learning_eligible, event.learning_quality = classify_learning_quality(event)
    return event


def decision_event_from_auto_healer_decision(
    decision: Any | None = None,
    *,
    raw: dict[str, Any] | None = None,
) -> DecisionEvent:
    from app.decision_schemas import AutoHealerDecision, auto_healer_decision_from_action_report

    if decision is None:
        decision = auto_healer_decision_from_action_report(None, raw)
    base = _build_event_base("auto_healer", "decision_schemas.auto_healer_decision_from_action_report", decision)
    base["event_type"] = EVENT_AUTO_HEALER_ACTION
    if hasattr(decision, "action_name"):
        base["tags"] = [_safe_str(getattr(decision, "action_name", ""))]
    event = _finalize_event(base, decision)
    event.learning_eligible, event.learning_quality = classify_learning_quality(event)
    return event


def decision_event_from_final_runtime_decision(
    decision: Any | None = None,
    *,
    raw_verdict: str | None = None,
    raw_blockers: list[str] | None = None,
) -> DecisionEvent:
    from app.decision_schemas import FinalRuntimeDecision, final_runtime_decision_from_runtime_truth

    if decision is None:
        decision = final_runtime_decision_from_runtime_truth(None, raw_verdict=raw_verdict, raw_blockers=raw_blockers)
    base = _build_event_base("final_runtime", "decision_schemas.final_runtime_decision_from_runtime_truth", decision)
    final_verdict = _safe_str(getattr(decision, "final_verdict", "")).upper()
    if _safe_bool(getattr(decision, "allowed", False)) and "GREEN_READY_PAPER_ENTRY" in final_verdict:
        base["event_type"] = EVENT_TRADE_ALLOWED
    elif "BLOCKED" in final_verdict or not _safe_bool(getattr(decision, "allowed", False)):
        base["event_type"] = EVENT_TRADE_BLOCKED
    else:
        base["event_type"] = EVENT_NO_TRADE
    if hasattr(decision, "final_verdict"):
        base["final_verdict"] = _safe_str(getattr(decision, "final_verdict", ""))
    event = _finalize_event(base, decision)
    event.learning_eligible, event.learning_quality = classify_learning_quality(event)
    return event


def decision_event_from_paper_execution_lifecycle(
    report: Any | None = None,
    *,
    raw_report: dict[str, Any] | None = None,
) -> DecisionEvent:
    from app.paper_execution_lifecycle import PaperExecutionLifecycleReport

    if isinstance(report, PaperExecutionLifecycleReport):
        d = asdict(report)
    elif isinstance(report, dict):
        d = report
    elif raw_report:
        d = raw_report
    else:
        d = {}

    base = _build_event_base("paper_execution_lifecycle", "paper_execution_lifecycle.build_paper_execution_lifecycle_report", d)
    lifecycle_status = _safe_str(d.get("lifecycle_status") or "").upper()

    status_to_event = {
        "NO_POSITION": EVENT_NO_TRADE,
        "ENTRY_CONFIRMED": EVENT_POSITION_OPENED,
        "POSITION_OPEN_MONITORED": EVENT_POSITION_OPENED,
        "MONITOR_STALE": EVENT_MONITOR_STALE,
        "EXIT_REQUIRED": EVENT_EXIT_REQUIRED,
        "EXITED_CLEAN": EVENT_EXITED,
        "BLOCKED": EVENT_TRADE_BLOCKED,
        "INVALID": EVENT_UNKNOWN,
    }
    base["event_type"] = status_to_event.get(lifecycle_status, EVENT_UNKNOWN)
    active = d.get("active_symbols") or []
    base["symbol"] = _safe_str(active[0] if isinstance(active, list) and active else "")
    base["allowed"] = False if lifecycle_status in {"NO_POSITION", "EXITED_CLEAN"} else _safe_bool(d.get("paper_entry_allowed", False))
    base["blocker_code"] = _safe_str(d.get("primary_blocker") or None)
    if lifecycle_status == "NO_POSITION":
        base["blocker_code"] = base["blocker_code"] or "UPSTREAM_RUNTIME_GATES_REQUIRED"
        base["reason_code"] = base["reason_code"] or "NO_OPEN_POSITION_ONLY"
    elif lifecycle_status == "EXITED_CLEAN":
        base["blocker_code"] = base["blocker_code"] or "UPSTREAM_RUNTIME_GATES_REQUIRED"
        base["reason_code"] = base["reason_code"] or "POSITION_EXITED_CLEAN"
    base["next_safe_action"] = _safe_str(d.get("next_safe_action") or "nse-auto-healer --status")

    evidence = _safe_dict(base.get("evidence"))
    open_count = _safe_int(d.get("open_positions_count"))
    if open_count > 0:
        evidence["open_positions_count"] = open_count
    if isinstance(active, list):
        evidence["active_symbols"] = active
    base["evidence"] = evidence

    event = _finalize_event(base, d)
    event.learning_eligible, event.learning_quality = classify_learning_quality(event)
    return event


# ---------------------------------------------------------------------------
# Deduplication
# ---------------------------------------------------------------------------
def dedupe_decision_events(events: list[DecisionEvent]) -> list[DecisionEvent]:
    seen: set[str] = set()
    result: list[DecisionEvent] = []
    for ev in events:
        key = ev.idempotency_key or ev.event_id
        if key in seen:
            ev.learning_eligible = False
            ev.learning_quality = LEARNING_DUPLICATE
            continue
        seen.add(key)
        result.append(ev)
    return result


def decision_event_to_dict(event: DecisionEvent) -> dict[str, Any]:
    return _serialize(asdict(event))


# ---------------------------------------------------------------------------
# DecisionJournalReport
# ---------------------------------------------------------------------------
@dataclass
class DecisionJournalReport:
    schema_version: str = CP10_VERSION
    generated_at: str = ""
    total_events: int = 0
    learning_eligible_count: int = 0
    high_signal_count: int = 0
    noisy_count: int = 0
    duplicate_count: int = 0
    stale_count: int = 0
    invalid_count: int = 0
    event_type_counts: dict[str, int] = field(default_factory=dict)
    blocker_code_counts: dict[str, int] = field(default_factory=dict)
    symbols_seen: list[str] = field(default_factory=list)
    latest_event_at: str = ""
    warnings: list[str] = field(default_factory=list)
    blockers: list[str] = field(default_factory=list)
    next_safe_action: str = "nse-auto-healer --status"
    can_write_journal: bool = False
    can_cleanup_learning: bool = False
    dry_run: bool = True


def build_decision_journal_report(
    events: list[DecisionEvent],
    *,
    dry_run: bool = True,
) -> DecisionJournalReport:
    report = DecisionJournalReport(
        generated_at=_now_iso(),
        dry_run=dry_run,
        can_write_journal=False,
        can_cleanup_learning=False,
    )
    if not dry_run:
        report.warnings.append("read_only_report_no_writes_available")

    if not events:
        report.next_safe_action = "nse-auto-healer --status"
        return report

    report.total_events = len(events)
    event_type_counts: dict[str, int] = {}
    blocker_code_counts: dict[str, int] = {}
    symbols: set[str] = set()

    for ev in events:
        et = ev.event_type or EVENT_UNKNOWN
        event_type_counts[et] = event_type_counts.get(et, 0) + 1

        bc = _safe_str(ev.blocker_code) if ev.blocker_code else "NONE"
        blocker_code_counts[bc] = blocker_code_counts.get(bc, 0) + 1

        if ev.symbol:
            symbols.add(ev.symbol)

        if ev.learning_eligible:
            report.learning_eligible_count += 1

        eq = ev.learning_quality
        if eq == LEARNING_HIGH_SIGNAL:
            report.high_signal_count += 1
        elif eq == LEARNING_NOISY:
            report.noisy_count += 1
        elif eq == LEARNING_DUPLICATE:
            report.duplicate_count += 1
        elif eq == LEARNING_STALE:
            report.stale_count += 1
        elif eq == LEARNING_INVALID:
            report.invalid_count += 1

        if ev.generated_at and (not report.latest_event_at or ev.generated_at > report.latest_event_at):
            report.latest_event_at = ev.generated_at

    report.event_type_counts = dict(sorted(event_type_counts.items()))
    report.blocker_code_counts = dict(sorted(blocker_code_counts.items()))
    report.symbols_seen = sorted(symbols)

    if report.duplicate_count > 0:
        report.warnings.append(f"duplicate_events={report.duplicate_count}")
    if report.stale_count > 0:
        report.warnings.append(f"stale_events={report.stale_count}")
    if report.invalid_count > 0:
        report.warnings.append(f"invalid_events={report.invalid_count}")

    return report


# ---------------------------------------------------------------------------
# LearningCleanupReport
# ---------------------------------------------------------------------------
@dataclass
class LearningFileInspection:
    file_name: str = ""
    exists: bool = False
    size_bytes: int = 0
    records_count: int = 0
    valid_records: int = 0
    duplicate_records: int = 0
    stale_records: int = 0
    noisy_records: int = 0
    invalid_records: int = 0
    oversized: bool = False
    warnings: list[str] = field(default_factory=list)


def classify_learning_record(record: Any) -> dict[str, Any]:
    if not isinstance(record, dict):
        return {"valid": False, "reason": "not_a_dict", "learning_quality": LEARNING_INVALID}

    symbol = _safe_str(record.get("symbol") or record.get("ticker") or "")
    outcome = _safe_str(record.get("outcome") or record.get("result") or record.get("event_type") or "").upper()
    reason = _safe_str(record.get("reason") or record.get("reason_code") or record.get("blocker_code") or "")
    raw = _safe_str(record.get("human_message") or record.get("message") or "")
    ts = _safe_str(record.get("timestamp") or record.get("generated_at") or record.get("date") or record.get("trading_date") or "")

    if not symbol and not outcome and not reason:
        return {"valid": False, "reason": "empty_record", "learning_quality": LEARNING_INVALID}

    has_typed = bool(reason) and reason not in ("ALLOWED", "UNKNOWN", "NOT_APPLICABLE", "")
    has_human_only = bool(raw) and not has_typed and not outcome

    quality = LEARNING_INVALID
    if not symbol and not reason:
        quality = LEARNING_NOISY
    elif has_typed:
        quality = LEARNING_LOW_SIGNAL
    elif has_human_only:
        quality = LEARNING_NOISY
    else:
        quality = LEARNING_LOW_SIGNAL

    if ts:
        try:
            dt = _parse_dt_utc(ts)
            if dt and (_now_utc() - dt) > timedelta(days=STALE_TRADING_DATE_DAYS):
                quality = LEARNING_STALE
        except Exception:
            pass

    return {"valid": True, "reason": "", "learning_quality": quality, "has_typed_reason": has_typed}


@dataclass
class LearningCleanupReport:
    schema_version: str = CP10_VERSION
    generated_at: str = ""
    dry_run: bool = True
    files_inspected: list[LearningFileInspection] = field(default_factory=list)
    total_records_seen: int = 0
    valid_records: int = 0
    duplicate_records: int = 0
    stale_records: int = 0
    noisy_records: int = 0
    invalid_records: int = 0
    oversized_files: list[str] = field(default_factory=list)
    proposed_actions: list[str] = field(default_factory=list)
    safe_to_apply: bool = False
    blockers: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    no_data_deleted: bool = True


def inspect_learning_files(
    paths: dict[str, str | Path] | None = None,
    *,
    data_dir: str | Path | None = None,
    dry_run: bool = True,
) -> LearningCleanupReport:
    requested_dry_run = dry_run
    dry_run = True
    data_path = Path(data_dir) if data_dir else DATA
    report = LearningCleanupReport(generated_at=_now_iso(), dry_run=dry_run, no_data_deleted=True)
    if not requested_dry_run:
        report.warnings.append("cleanup_is_read_only_dry_run_forced")

    file_paths: dict[str, Path] = {}
    if paths:
        for name, p in paths.items():
            file_paths[name] = Path(p) if isinstance(p, str) else p
    else:
        for name in LEARNING_FILES:
            file_paths[name] = data_path / name

    all_records: list[tuple[str, Any]] = []
    seen_keys: set[str] = set()

    for fname, fpath in file_paths.items():
        inspection = LearningFileInspection(file_name=fname)
        if not fpath.exists() or not fpath.is_file():
            report.files_inspected.append(inspection)
            continue

        inspection.exists = True
        try:
            inspection.size_bytes = fpath.stat().st_size
        except Exception:
            inspection.size_bytes = 0

        if inspection.size_bytes > OVERSIZED_BYTES:
            inspection.oversized = True
            report.oversized_files.append(fname)
            report.warnings.append(f"oversized:{fname}={inspection.size_bytes}")

        try:
            raw = fpath.read_text()
            if not raw.strip():
                report.files_inspected.append(inspection)
                continue
            data = json.loads(raw)
        except (json.JSONDecodeError, OSError, Exception):
            inspection.warnings.append("corrupt_or_unreadable")
            report.files_inspected.append(inspection)
            continue

        records: list = []
        if isinstance(data, list):
            records = data
        elif isinstance(data, dict):
            for key in ("records", "events", "items", "decisions", "data"):
                val = data.get(key)
                if isinstance(val, list):
                    records = val
                    break
            if not records:
                records = [data]
        else:
            records = []

        inspection.records_count = len(records)

        local_seen: set[str] = set()
        for rec in records:
            all_records.append((fname, rec))
            result = classify_learning_record(rec)
            if result.get("valid"):
                inspection.valid_records += 1

                id_key = _make_record_key(rec)
                if id_key in seen_keys or id_key in local_seen:
                    inspection.duplicate_records += 1
                    report.duplicate_records += 1
                    continue
                local_seen.add(id_key)
                seen_keys.add(id_key)

                q = result.get("learning_quality", LEARNING_LOW_SIGNAL)
                if q == LEARNING_STALE:
                    inspection.stale_records += 1
                    report.stale_records += 1
                elif q == LEARNING_NOISY:
                    inspection.noisy_records += 1
                    report.noisy_records += 1
                else:
                    pass
            else:
                inspection.invalid_records += 1
                report.invalid_records += 1

        report.files_inspected.append(inspection)
        report.total_records_seen += len(records)
        report.valid_records += inspection.valid_records

    report.proposed_actions.append("DRY_RUN: no changes applied")
    if report.invalid_records > 0:
        report.proposed_actions.append(f"DRY_RUN: would flag {report.invalid_records} invalid records for manual review")
    if report.duplicate_records > 0:
        report.proposed_actions.append(f"DRY_RUN: would flag {report.duplicate_records} duplicate records for manual review")
    if report.stale_records > 0:
        report.proposed_actions.append(f"DRY_RUN: would flag {report.stale_records} stale records for manual review")
    if report.oversized_files:
        report.proposed_actions.append(f"DRY_RUN: would flag {len(report.oversized_files)} oversized files for manual review")

    report.safe_to_apply = False
    return report


def _make_record_key(record: dict[str, Any]) -> str:
    symbol = _safe_str(record.get("symbol") or record.get("ticker") or "")
    ts = _safe_str(record.get("timestamp") or record.get("generated_at") or record.get("date") or record.get("trading_date") or "")
    outcome = _safe_str(record.get("outcome") or record.get("result") or record.get("event_type") or "")
    reason = _safe_str(record.get("reason") or record.get("reason_code") or record.get("blocker_code") or "")
    return _hash_hex(symbol, ts[:16], outcome, reason)


def propose_learning_cleanup(report: LearningCleanupReport) -> list[str]:
    return list(report.proposed_actions)


# ---------------------------------------------------------------------------
# Journal report serialization
# ---------------------------------------------------------------------------
def journal_report_to_dict(report: DecisionJournalReport) -> dict[str, Any]:
    return _serialize(asdict(report))


def cleanup_report_to_dict(report: LearningCleanupReport) -> dict[str, Any]:
    d = asdict(report)
    d["files_inspected"] = [_serialize(asdict(f)) for f in report.files_inspected]
    return _serialize(d)
