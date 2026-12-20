from __future__ import annotations

from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from enum import Enum
from typing import Any
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")

SCHEMA_VERSION = "cp7-v1"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _safe_str(value: Any, fallback: str = "unknown") -> str:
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


ALLOWED_CODES = "ALLOWED"
BLOCKED_CODE = "BLOCKED"
UNKNOWN_CODE = "UNKNOWN"
NOT_APPLICABLE_CODE = "NOT_APPLICABLE"


class SchemaStatus(str, Enum):
    ALLOWED = "ALLOWED"
    BLOCKED = "BLOCKED"
    UNKNOWN = "UNKNOWN"


# ---------------------------------------------------------------------------
# Common base dataclass — NOT inherited (JSON-safe composition)
# ---------------------------------------------------------------------------
@dataclass
class DecisionBase:
    schema_version: str = SCHEMA_VERSION
    generated_at: str = ""
    source: str = ""
    status: str = SchemaStatus.UNKNOWN.value
    allowed: bool = False
    blocker_code: str | None = None
    reason_code: str | None = None
    human_message: str = ""
    blockers: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    evidence: dict[str, Any] = field(default_factory=dict)
    next_safe_action: str = "nse-auto-healer --status"
    raw_input_ref: str | None = None


# ---------------------------------------------------------------------------
# 1. ProviderDecision
# ---------------------------------------------------------------------------
@dataclass
class ProviderDecision(DecisionBase):
    provider_ready: bool = False
    ltp_ready: bool = False
    candles_ready: bool = False
    data_source: str = "unknown"
    ltp_count: int = 0
    candle_count: int = 0
    ltp_missing_count: int = 0
    candle_missing_count: int = 0
    candle_stale_count: int = 0
    cooldown_active: bool = False
    budget_blocked: bool = False

    def __post_init__(self) -> None:
        if not self.generated_at:
            self.generated_at = _now_iso()
        if not self.source:
            self.source = "decision_schemas.provider_decision_from_contract"


def provider_decision_from_contract(
    summary: Any | None = None,
    raw_snapshot: dict[str, Any] | None = None,
) -> ProviderDecision:
    raw_snapshot = raw_snapshot or {}
    dec = ProviderDecision(generated_at=_now_iso(), source="decision_schemas.provider_decision_from_contract")

    if summary is None:
        dec.status = SchemaStatus.UNKNOWN.value
        dec.allowed = False
        dec.blocker_code = "KNOWN_PROVIDER"
        dec.human_message = "No provider summary available"
        return dec

    provider_status = _safe_str(getattr(summary, "provider_status", raw_snapshot.get("provider_status") or "unknown"))
    readiness = _safe_str(getattr(summary, "provider_readiness_state", raw_snapshot.get("provider_readiness_state") or "unknown"))
    ready_states = {"CORE_DATA_READY", "PROVIDER_READY", "PROVIDER_FRESH_ENOUGH", "PROVIDER_PARTIAL_READY"}

    dec.provider_ready = readiness in ready_states
    dec.ltp_ready = bool(getattr(summary, "fresh_ltp_count", 0) or raw_snapshot.get("fresh_ltp_count", 0)) > 0
    dec.candles_ready = bool(getattr(summary, "fresh_candle_count", 0) or raw_snapshot.get("fresh_candle_count", 0)) > 0
    dec.data_source = _safe_str(getattr(summary, "source_summary", raw_snapshot.get("data_source_summary") or "unknown"))
    dec.ltp_count = _safe_int(getattr(summary, "fresh_ltp_count", raw_snapshot.get("fresh_ltp_count", 0)))
    dec.candle_count = _safe_int(getattr(summary, "fresh_candle_count", raw_snapshot.get("fresh_candle_count", 0)))
    dec.ltp_missing_count = _safe_int(getattr(summary, "missing_ltp_count", raw_snapshot.get("missing_ltp_count", 0)))
    dec.candle_missing_count = _safe_int(getattr(summary, "missing_candle_count", raw_snapshot.get("missing_candle_count", 0)))
    dec.candle_stale_count = _safe_int(getattr(summary, "stale_candle_count", raw_snapshot.get("stale_candle_count", 0)))
    dec.cooldown_active = _safe_bool(getattr(summary, "cooldown_active", raw_snapshot.get("cooldown_active", False)))
    dec.budget_blocked = _safe_bool(getattr(summary, "budget_blocked", raw_snapshot.get("budget_blocked", False)))

    blockers: list[str] = []
    if not dec.provider_ready:
        blockers.append(f"provider_not_ready:{readiness}")
    if dec.cooldown_active:
        blockers.append("provider_cooldown_active")
    if dec.budget_blocked:
        blockers.append("provider_budget_blocked")
    if dec.ltp_count == 0:
        blockers.append("no_ltp_data")
    if dec.candle_count == 0:
        blockers.append("no_candle_data")

    raw_blockers = getattr(summary, "exact_blockers", raw_snapshot.get("exact_blockers") or raw_snapshot.get("blockers") or [])
    if isinstance(raw_blockers, list):
        blockers.extend(raw_blockers)

    dec.blockers = blockers
    dec.evidence = {
        "provider_status": provider_status,
        "provider_readiness_state": readiness,
        "fresh_ltp_count": dec.ltp_count,
        "fresh_candle_count": dec.candle_count,
        "source_summary": dec.data_source,
    }

    if dec.provider_ready and not blockers:
        dec.status = SchemaStatus.ALLOWED.value
        dec.allowed = True
        dec.blocker_code = ALLOWED_CODES
        dec.reason_code = "PROVIDER_READY"
        dec.human_message = "Provider is ready with sufficient LTP and candle data"
        dec.next_safe_action = "nse-market-open-validation --paper --hydrate-and-validate"
    elif "PROVIDER_AUTH_FAILED" in str(readiness).upper() or "AUTH_FAILED" in str(readiness).upper():
        dec.status = SchemaStatus.BLOCKED.value
        dec.blocker_code = "PROVIDER_AUTH_FAILED"
        dec.reason_code = "DHAN_AUTH_FAILED"
        dec.human_message = "Dhan authentication failed; token may need refresh"
        dec.next_safe_action = "FIX_DHAN_AUTH"
    elif readiness in {"PROVIDER_FAILED", "PROVIDER_ERROR"}:
        dec.status = SchemaStatus.BLOCKED.value
        dec.blocker_code = "PROVIDER_FAILED"
        dec.reason_code = "PROVIDER_FAILED"
        dec.human_message = f"Provider in failed state ({readiness})"
        dec.next_safe_action = "RUN_PROVIDER_HYDRATION"
    else:
        dec.status = SchemaStatus.BLOCKED.value
        dec.blocker_code = dec.blockers[0] if dec.blockers else "PROVIDER_NOT_READY"
        dec.reason_code = "PROVIDER_NOT_READY"
        dec.human_message = f"Provider not ready (state={readiness})"
        dec.next_safe_action = "WAIT_FOR_PROVIDER_RECOVERY"

    return dec


# ---------------------------------------------------------------------------
# 2. Final30Decision
# ---------------------------------------------------------------------------
@dataclass
class Final30Decision(DecisionBase):
    lock_status: str = "unknown"
    trade_data_status: str | None = None
    trade_data_ready_count: int = 0
    min_trade_ready_count: int = 20
    allowed_for_strategy: bool = False
    bad_symbol_count: int = 0
    missing_candle_count: int = 0
    stale_candle_count: int = 0
    total_symbols: int = 0


def final30_decision_from_snapshot(
    snapshot: Any | None = None,
    raw_facts: dict[str, Any] | None = None,
) -> Final30Decision:
    dec = Final30Decision(generated_at=_now_iso(), source="decision_schemas.final30_decision_from_snapshot")

    if snapshot is None and raw_facts is None:
        dec.human_message = "No Final30 snapshot or facts available"
        dec.blocker_code = "NO_FINAL30_DATA"
        return dec

    def _get(key: str, default: Any = None) -> Any:
        if snapshot is not None and hasattr(snapshot, key):
            return getattr(snapshot, key)
        if raw_facts is not None:
            return raw_facts.get(key, default)
        return default

    dec.lock_status = _safe_str(_get("lock_status", "unknown").upper())
    dec.trade_data_status = _safe_str(_get("trade_data_status") or _get("snapshot_status") or "unknown", None)
    dec.trade_data_ready_count = _safe_int(_get("trade_data_ready_count", 0))
    dec.min_trade_ready_count = _safe_int(_get("min_trade_ready_final30") or _get("min_trade_ready_threshold") or 20, 20)
    dec.total_symbols = _safe_int(_get("total_symbols") or _get("count") or _get("final30_count") or 0)

    if dec.total_symbols == 0:
        dec.total_symbols = _safe_int(_get("count") or _get("final30_count") or len(_safe_list(_get("symbols"))), 0)

    dec.missing_candle_count = _safe_int(_get("missing_candle_count", 0))
    dec.stale_candle_count = _safe_int(_get("stale_candle_count", 0))
    dec.bad_symbol_count = dec.missing_candle_count + dec.stale_candle_count
    dec.allowed_for_strategy = bool(
        dec.lock_status == "LOCKED"
        and dec.trade_data_status == "FINAL30_TRADE_DATA_READY"
        and dec.trade_data_ready_count >= dec.min_trade_ready_count
    )

    dec.evidence = {
        "lock_status": dec.lock_status,
        "trade_data_status": dec.trade_data_status,
        "trade_data_ready_count": dec.trade_data_ready_count,
        "min_trade_ready_count": dec.min_trade_ready_count,
        "total_symbols": dec.total_symbols,
    }

    blockers: list[str] = []
    if dec.lock_status != "LOCKED":
        blockers.append(f"FINAL30_{dec.lock_status}")
    if dec.trade_data_status != "FINAL30_TRADE_DATA_READY":
        blockers.append(f"trade_data_status={dec.trade_data_status}")
    if dec.trade_data_ready_count < dec.min_trade_ready_count:
        blockers.append(f"ready_count={dec.trade_data_ready_count}/{dec.min_trade_ready_count}")

    raw_blocker = _get("blocker")
    if raw_blocker:
        blockers.append(_safe_str(raw_blocker))

    warnings: list[str] = []
    if dec.stale_candle_count > 0:
        warnings.append(f"stale_candle_count={dec.stale_candle_count}")
    if dec.missing_candle_count > 0:
        warnings.append(f"missing_candle_count={dec.missing_candle_count}")

    dec.blockers = blockers
    dec.warnings = warnings

    if dec.allowed_for_strategy:
        dec.status = SchemaStatus.ALLOWED.value
        dec.allowed = True
        dec.blocker_code = ALLOWED_CODES
        dec.reason_code = "FINAL30_TRADE_DATA_READY"
        dec.human_message = f"Final30 locked and trade data ready ({dec.trade_data_ready_count}/{dec.min_trade_ready_count})"
        dec.next_safe_action = "EVALUATE_DATA_READY_SYMBOLS"
    elif dec.lock_status != "LOCKED":
        dec.status = SchemaStatus.BLOCKED.value
        dec.blocker_code = f"FINAL30_NOT_LOCKED:{dec.lock_status}"
        dec.reason_code = "FINAL30_NOT_LOCKED"
        dec.human_message = f"Final30 not locked (status={dec.lock_status})"
        dec.next_safe_action = "RUN_FINAL30_DISCOVERY"
    else:
        dec.status = SchemaStatus.BLOCKED.value
        dec.blocker_code = blockers[0] if blockers else "FINAL30_TRADE_DATA_INSUFFICIENT"
        dec.reason_code = "FINAL30_TRADE_DATA_INSUFFICIENT"
        dec.human_message = f"Final30 trade data insufficient ({dec.trade_data_ready_count}/{dec.min_trade_ready_count})"
        dec.next_safe_action = "RUN_FINAL30_HYDRATION_OR_REPLACEMENT"

    return dec


# ---------------------------------------------------------------------------
# 3. StrategyDecision
# ---------------------------------------------------------------------------
@dataclass
class StrategyDecision(DecisionBase):
    strategy_status: str = "NO_TRADE"
    symbol: str = ""
    direction: str = ""
    entry_price: float | None = None
    stop_loss: float | None = None
    target: float | None = None
    confidence: float = 0.0
    strategy_id: str = ""
    can_pass_to_risk: bool = False
    score: float = 0.0


def strategy_decision_from_candidate(
    raw: dict[str, Any] | None = None,
    *,
    decision: str | None = None,
    symbol: str | None = None,
    direction: str | None = None,
    entry_price: float | None = None,
    stop_loss: float | None = None,
    target: float | None = None,
    confidence: float | None = None,
    strategy_id: str | None = None,
    score: float | None = None,
    reason: str | None = None,
) -> StrategyDecision:
    raw = raw or {}
    dec = StrategyDecision(generated_at=_now_iso(), source="decision_schemas.strategy_decision_from_candidate")

    dec.strategy_status = _safe_str(decision or raw.get("final_strategy_decision") or raw.get("decision") or "NO_TRADE").upper()
    dec.symbol = _safe_str(symbol or raw.get("selected_symbol") or raw.get("symbol") or "")
    dec.direction = _safe_str(direction or raw.get("selected_direction") or raw.get("direction") or "")
    dec.entry_price = _safe_float(entry_price or raw.get("entry_price"))
    dec.stop_loss = _safe_float(stop_loss or raw.get("stop_loss"))
    dec.target = _safe_float(target or raw.get("target"))
    dec.confidence = _safe_float(confidence or raw.get("confidence") or 0.0) or 0.0
    dec.strategy_id = _safe_str(strategy_id or raw.get("selected_strategy") or raw.get("strategy_id") or "")
    dec.score = _safe_float(score or raw.get("strategy_score") or raw.get("score") or 0.0) or 0.0

    no_trade_reason = raw.get("no_trade_reason") or raw.get("reason") or reason or ""

    dec.evidence = {
        "strategy_status": dec.strategy_status,
        "confidence": dec.confidence,
        "score": dec.score,
    }

    blockers: list[str] = []

    if dec.strategy_status == "PROCEED":
        dec.can_pass_to_risk = bool(dec.symbol and dec.direction and dec.entry_price is not None)
        if dec.can_pass_to_risk:
            dec.status = SchemaStatus.ALLOWED.value
            dec.allowed = True
            dec.blocker_code = ALLOWED_CODES
            dec.reason_code = "STRATEGY_PROCEED"
            dec.human_message = f"Strategy {dec.strategy_id} selected {dec.symbol} {dec.direction} (conf={dec.confidence:.1f})"
            dec.next_safe_action = "PASS_TO_RISK"
        else:
            dec.status = SchemaStatus.BLOCKED.value
            dec.blocker_code = "INCOMPLETE_CANDIDATE"
            dec.reason_code = "INCOMPLETE_CANDIDATE"
            dec.human_message = "Strategy PROCEED but candidate has incomplete fields"
            dec.next_safe_action = "REVIEW_CANDIDATE"
            blockers.append("incomplete_candidate_fields")
    else:
        dec.status = SchemaStatus.BLOCKED.value
        dec.allowed = False
        dec.blocker_code = "NO_TRADE"
        dec.reason_code = no_trade_reason or "NO_TRADE"
        dec.can_pass_to_risk = False
        dec.human_message = no_trade_reason or "No trade selected by strategy"
        dec.next_safe_action = "nse-auto-healer --status"
        blockers.append(no_trade_reason or "NO_TRADE")

    dec.blockers = blockers
    return dec


# ---------------------------------------------------------------------------
# 4. RiskDecision
# ---------------------------------------------------------------------------
@dataclass
class RiskDecision(DecisionBase):
    risk_status: str = "REJECTED"
    quantity: int = 0
    risk_per_share: float = 0.0
    max_loss: float = 0.0
    notional: float = 0.0
    max_notional: float = 0.0
    can_pass_to_agent_bridge: bool = False


def risk_decision_from_risk_result(
    raw: dict[str, Any] | None = None,
    *,
    approved: bool | None = None,
    reason: str | None = None,
    quantity: int | None = None,
    notional: float | None = None,
    blockers: list[str] | None = None,
) -> RiskDecision:
    raw = raw or {}
    dec = RiskDecision(generated_at=_now_iso(), source="decision_schemas.risk_decision_from_risk_result")

    approved_val = approved if approved is not None else raw.get("approved")
    reason_val = reason or raw.get("reason") or ""

    dec.quantity = _safe_int(quantity or raw.get("quantity"))
    dec.risk_per_share = _safe_float(raw.get("risk_per_share")) or 0.0
    dec.max_loss = _safe_float(raw.get("max_loss")) or 0.0
    dec.notional = _safe_float(notional or raw.get("notional")) or 0.0
    dec.max_notional = _safe_float(raw.get("max_notional_per_trade") or raw.get("max_notional")) or 0.0

    dec.evidence = {
        "approved": approved_val,
        "quantity": dec.quantity,
        "notional": dec.notional,
        "max_notional": dec.max_notional,
    }

    dec.blockers = _safe_list(blockers or [])
    if isinstance(raw.get("blockers"), list):
        dec.blockers.extend(raw["blockers"])
    if not approved_val and reason_val:
        dec.blockers.append(reason_val)

    if approved_val is True:
        dec.risk_status = "APPROVED"
        dec.status = SchemaStatus.ALLOWED.value
        dec.allowed = True
        dec.blocker_code = ALLOWED_CODES
        dec.reason_code = "RISK_APPROVED"
        dec.can_pass_to_agent_bridge = True
        dec.human_message = "Risk gate approved"
        dec.next_safe_action = "PASS_TO_AGENT_BRIDGE"
    elif approved_val is False:
        dec.risk_status = "REJECTED"
        dec.status = SchemaStatus.BLOCKED.value
        dec.allowed = False
        dec.blocker_code = reason_val or "RISK_REJECTED"
        dec.reason_code = reason_val or "RISK_REJECTED"
        dec.can_pass_to_agent_bridge = False
        dec.human_message = reason_val or "Risk gate rejected"
        dec.next_safe_action = "REVIEW_RISK_REJECTION"
    else:
        dec.risk_status = "BLOCKED"
        dec.status = SchemaStatus.BLOCKED.value
        dec.allowed = False
        dec.blocker_code = "RISK_UNKNOWN"
        dec.reason_code = "RISK_UNKNOWN"
        dec.can_pass_to_agent_bridge = False
        dec.human_message = "Risk result unknown or missing"
        dec.next_safe_action = "CHECK_RISK_ENGINE"

    return dec


# ---------------------------------------------------------------------------
# 5. AgentBridgeDecision
# ---------------------------------------------------------------------------
@dataclass
class AgentBridgeDecision(DecisionBase):
    bridge_status: str = "REJECTED"
    signed_verdict_ok: bool = False
    bridge_gate_ok: bool = False
    can_pass_to_paper_broker: bool = False


def agent_bridge_decision_from_bridge_result(
    raw: dict[str, Any] | None = None,
    *,
    ok: bool | None = None,
    blocked: bool | None = None,
    reason: str | None = None,
) -> AgentBridgeDecision:
    raw = raw or {}
    dec = AgentBridgeDecision(generated_at=_now_iso(), source="decision_schemas.agent_bridge_decision_from_bridge_result")

    ok_val = ok if ok is not None else raw.get("ok")
    blocked_val = blocked if blocked is not None else raw.get("blocked")
    reason_val = reason or raw.get("reason") or ""

    dec.signed_verdict_ok = bool(ok_val)
    dec.bridge_gate_ok = not bool(blocked_val)
    dec.evidence = {"ok": ok_val, "blocked": blocked_val, "reason": reason_val}

    if ok_val is True:
        dec.bridge_status = "APPROVED"
        dec.status = SchemaStatus.ALLOWED.value
        dec.allowed = True
        dec.blocker_code = ALLOWED_CODES
        dec.reason_code = "BRIDGE_APPROVED"
        dec.can_pass_to_paper_broker = True
        dec.human_message = "Agent bridge approved order execution"
        dec.next_safe_action = "EXECUTE_PAPER_ORDER"
    elif blocked_val is True:
        dec.bridge_status = "BLOCKED"
        dec.status = SchemaStatus.BLOCKED.value
        dec.allowed = False
        dec.blocker_code = reason_val or "BRIDGE_BLOCKED"
        dec.reason_code = reason_val or "BRIDGE_BLOCKED"
        dec.can_pass_to_paper_broker = False
        dec.human_message = reason_val or "Agent bridge blocked execution"
        dec.next_safe_action = "REVIEW_BRIDGE_REJECTION"
    else:
        ok_fallback = raw.get("candidate", {}).get("status") if isinstance(raw.get("candidate"), dict) else ""
        if ok_val is False and not blocked_val:
            dec.bridge_status = "REJECTED"
            dec.status = SchemaStatus.BLOCKED.value
            dec.allowed = False
            dec.blocker_code = reason_val or f"BRIDGE_REJECTED:{ok_fallback}"
            dec.reason_code = "BRIDGE_REJECTED"
            dec.can_pass_to_paper_broker = False
            dec.human_message = reason_val or f"Bridge rejected (status={ok_fallback})"
        else:
            dec.bridge_status = "REJECTED"
            dec.status = SchemaStatus.BLOCKED.value
            dec.blocker_code = "BRIDGE_UNKNOWN"
            dec.reason_code = "BRIDGE_UNKNOWN"

    return dec


# ---------------------------------------------------------------------------
# 6. PaperOrderDecision
# ---------------------------------------------------------------------------
@dataclass
class PaperOrderDecision(DecisionBase):
    order_status: str = "NO_ORDER"
    paper_order_id: str = ""
    symbol: str = ""
    quantity: int = 0
    fill_price: float | None = None
    is_live_path_touched: bool = False
    direction: str = ""
    strategy_id: str = ""


def paper_order_decision_from_order_result(
    raw: dict[str, Any] | None = None,
    *,
    order_id: str | None = None,
    symbol: str | None = None,
    quantity: int | None = None,
    status: str | None = None,
    is_live_path: bool | None = None,
) -> PaperOrderDecision:
    raw = raw or {}
    dec = PaperOrderDecision(generated_at=_now_iso(), source="decision_schemas.paper_order_decision_from_order_result")

    dec.paper_order_id = _safe_str(order_id or raw.get("order_id") or "")
    dec.symbol = _safe_str(symbol or raw.get("symbol") or "")
    dec.quantity = _safe_int(quantity or raw.get("quantity"))
    dec.fill_price = _safe_float(raw.get("entry_price") or raw.get("fill_price") or raw.get("simulated_fill_price"))
    dec.direction = _safe_str(raw.get("direction") or "")
    dec.strategy_id = _safe_str(raw.get("strategy") or "")

    dec.is_live_path_touched = _safe_bool(is_live_path if is_live_path is not None else raw.get("real_broker_order_path_called", False))
    if dec.is_live_path_touched:
        dec.warnings.append("REAL_BROKER_ORDER_PATH_WAS_CALLED")

    order_status = _safe_str(status or raw.get("status") or "NO_ORDER").upper()

    dec.evidence = {
        "order_status": order_status,
        "symbol": dec.symbol,
        "quantity": dec.quantity,
        "is_live_path_touched": dec.is_live_path_touched,
    }

    blocked = raw.get("blocked", False)
    rejected_reason = raw.get("entry_rejected_reason") or raw.get("reason") or ""

    if dec.is_live_path_touched:
        dec.order_status = "ORDER_BLOCKED"
        dec.status = SchemaStatus.BLOCKED.value
        dec.allowed = False
        dec.blocker_code = "REAL_BROKER_ORDER_PATH_CALLED"
        dec.reason_code = "REAL_BROKER_ORDER_PATH_CALLED"
        dec.human_message = "Real broker order path was touched; paper order decision is unsafe"
        dec.next_safe_action = "HALT_AND_REVIEW_LIVE_PATH"
        dec.blockers = ["REAL_BROKER_ORDER_PATH_CALLED"]
    elif order_status == "FILLED" and not blocked:
        dec.order_status = "ORDER_PLACED"
        dec.status = SchemaStatus.ALLOWED.value
        dec.allowed = True
        dec.blocker_code = ALLOWED_CODES
        dec.reason_code = "ORDER_PLACED"
        dec.human_message = f"Paper order {dec.paper_order_id} filled for {dec.symbol}"
        dec.next_safe_action = "nse-paper-tail --human"
    elif blocked or order_status in ("REJECTED", "PAPER_ENTRY_BLOCKED", "PAPER_ENTRY_GATE_BLOCKED", "PAPER_ENTRY_TRANSACTION_FAILED"):
        dec.order_status = "ORDER_BLOCKED" if blocked else "ORDER_REJECTED"
        dec.status = SchemaStatus.BLOCKED.value
        dec.allowed = False
        dec.blocker_code = rejected_reason or order_status
        dec.reason_code = rejected_reason or "ORDER_REJECTED"
        dec.human_message = rejected_reason or f"Order rejected (status={order_status})"
        dec.next_safe_action = "REVIEW_ORDER_REJECTION"
        dec.blockers = [rejected_reason] if rejected_reason else [order_status]
    else:
        dec.order_status = "NO_ORDER"
        dec.status = SchemaStatus.UNKNOWN.value
        dec.allowed = False

    return dec


# ---------------------------------------------------------------------------
# 7. FastMonitorDecision
# ---------------------------------------------------------------------------
@dataclass
class FastMonitorDecision(DecisionBase):
    monitor_status: str = "unknown"
    open_positions_count: int = 0
    loop_interval_seconds: float = 2.0
    heartbeat_age_seconds: int | None = None
    monitored_symbols: list[str] = field(default_factory=list)
    duplicate_exit_attempts: int = 0


def fast_monitor_decision_from_status(
    raw: dict[str, Any] | None = None,
    *,
    status: str | None = None,
    open_positions: int | None = None,
    heartbeat_age: int | None = None,
    blocking: bool | None = None,
    block_reason: str | None = None,
) -> FastMonitorDecision:
    raw = raw or {}
    dec = FastMonitorDecision(generated_at=_now_iso(), source="decision_schemas.fast_monitor_decision_from_status")
    has_input = bool(raw) or status is not None or open_positions is not None or heartbeat_age is not None or blocking is not None or block_reason is not None

    dec.monitor_status = _safe_str(status or raw.get("fast_monitor_status") or raw.get("monitor_status") or "unknown").upper()
    dec.open_positions_count = _safe_int(open_positions if open_positions is not None else raw.get("open_positions_count"))
    dec.heartbeat_age_seconds = _safe_int(heartbeat_age if heartbeat_age is not None else raw.get("fast_monitor_heartbeat_age_seconds"), fallback=None)
    dec.loop_interval_seconds = _safe_float(raw.get("loop_interval_seconds") or raw.get("fast_monitor_loop_interval_seconds") or 2.0) or 2.0
    dec.duplicate_exit_attempts = _safe_int(raw.get("duplicate_exit_attempts") or 0)

    monitored = raw.get("monitored_symbols") or raw.get("symbols") or raw.get("positions") or []
    if isinstance(monitored, list):
        dec.monitored_symbols = [_safe_str(s) for s in monitored if s]

    blocking_val = blocking if blocking is not None else raw.get("monitor_blocking_new_entries")
    block_reason_val = block_reason or raw.get("monitor_block_reason") or ""

    dec.evidence = {
        "monitor_status": dec.monitor_status,
        "open_positions_count": dec.open_positions_count,
        "heartbeat_age_seconds": dec.heartbeat_age_seconds,
        "monitor_blocking_new_entries": blocking_val,
    }

    blockers: list[str] = []

    if not has_input:
        dec.status = SchemaStatus.UNKNOWN.value
        dec.allowed = False
        dec.blocker_code = "FAST_MONITOR_UNKNOWN"
        dec.reason_code = "FAST_MONITOR_INPUT_MISSING"
        dec.human_message = "Fast monitor status input missing"
        dec.next_safe_action = "CHECK_FAST_MONITOR"
        blockers.append("FAST_MONITOR_INPUT_MISSING")
    elif dec.open_positions_count == 0:
        dec.status = SchemaStatus.ALLOWED.value
        dec.allowed = True
        dec.blocker_code = ALLOWED_CODES
        dec.reason_code = "NO_OPEN_POSITIONS"
        dec.human_message = "No open positions; monitor not needed"
        dec.next_safe_action = "nse-auto-healer --status"
    elif dec.monitor_status in ("FAST_MONITOR_READY", "NO_OPEN_POSITIONS"):
        dec.status = SchemaStatus.ALLOWED.value
        dec.allowed = True
        dec.blocker_code = ALLOWED_CODES
        dec.reason_code = "FAST_MONITOR_READY"
        dec.human_message = f"Fast monitor healthy ({dec.monitor_status})"
        dec.next_safe_action = "nse-paper-tail --human"
    elif blocking_val:
        dec.status = SchemaStatus.BLOCKED.value
        dec.allowed = False
        dec.blocker_code = dec.monitor_status
        dec.reason_code = block_reason_val or "FAST_MONITOR_BLOCKING"
        dec.human_message = f"Fast monitor blocking new entries: {block_reason_val or dec.monitor_status}"
        dec.next_safe_action = "HEAL_FAST_MONITOR"
        blockers.append(block_reason_val or dec.monitor_status)
    else:
        dec.status = SchemaStatus.BLOCKED.value
        dec.allowed = False
        dec.blocker_code = dec.monitor_status
        dec.reason_code = "FAST_MONITOR_UNHEALTHY"
        dec.human_message = f"Fast monitor status: {dec.monitor_status}"
        dec.next_safe_action = "CHECK_FAST_MONITOR"
        blockers.append(dec.monitor_status)

    dec.blockers = blockers
    return dec


# ---------------------------------------------------------------------------
# 8. AutoHealerDecision
# ---------------------------------------------------------------------------
@dataclass
class AutoHealerDecision(DecisionBase):
    action_name: str = ""
    action_verdict: str = "NO_ACTION_AVAILABLE"
    dry_run: bool = True
    safe_to_run: bool = False
    state_changed: bool = False


def auto_healer_decision_from_action_report(
    report: Any | None = None,
    raw: dict[str, Any] | None = None,
) -> AutoHealerDecision:
    dec = AutoHealerDecision(generated_at=_now_iso(), source="decision_schemas.auto_healer_decision_from_action_report")

    if report is not None and hasattr(report, "to_dict"):
        report_dict = report.to_dict() if hasattr(report, "to_dict") else {}
    elif isinstance(report, dict):
        report_dict = report
    else:
        report_dict = raw or {}

    dec.action_name = _safe_str(report_dict.get("action_name") or getattr(report, "action_name", "") or "")
    dec.action_verdict = _safe_str(report_dict.get("action_verdict") or getattr(report, "action_verdict", "") or "NO_ACTION_AVAILABLE")
    dec.dry_run = _safe_bool(report_dict.get("dry_run") if report_dict.get("dry_run") is not None else getattr(report, "dry_run", True))
    dec.safe_to_run = _safe_bool(report_dict.get("safe_to_run") if report_dict.get("safe_to_run") is not None else getattr(report, "safe_to_run", False))
    dec.state_changed = _safe_bool(report_dict.get("state_changed") if report_dict.get("state_changed") is not None else getattr(report, "state_changed", False))

    blockers = report_dict.get("blockers") or []
    if isinstance(blockers, list):
        dec.blockers = blockers
    if isinstance(report_dict.get("preconditions"), dict):
        dec.evidence["preconditions"] = report_dict["preconditions"]
    dec.evidence["action_name"] = dec.action_name
    dec.evidence["dry_run"] = dec.dry_run

    if dec.action_verdict in ("SUCCESS", "PARTIAL_SUCCESS"):
        dec.status = SchemaStatus.ALLOWED.value
        dec.allowed = True
        dec.blocker_code = ALLOWED_CODES
        dec.reason_code = dec.action_verdict
        dec.human_message = f"Auto-healer {dec.action_name} completed ({dec.action_verdict})"
    elif dec.action_verdict == "DRY_RUN_ONLY":
        dec.status = SchemaStatus.UNKNOWN.value
        dec.allowed = False
        dec.blocker_code = "DRY_RUN"
        dec.reason_code = "DRY_RUN_ONLY"
        dec.human_message = f"Dry-run: would execute {dec.action_name}"
    elif dec.action_verdict in ("NOT_SAFE_TO_RUN", "SAFE_BLOCKED"):
        dec.status = SchemaStatus.BLOCKED.value
        dec.allowed = False
        dec.blocker_code = dec.action_verdict
        dec.reason_code = dec.action_verdict
        dec.human_message = f"Action {dec.action_name} blocked: {'; '.join(dec.blockers)}"
    elif dec.action_verdict == "FAILED_WITH_REASON":
        dec.status = SchemaStatus.BLOCKED.value
        dec.allowed = False
        dec.blocker_code = "HEAL_FAILED"
        dec.reason_code = "FAILED_WITH_REASON"
        dec.human_message = f"Auto-healer {dec.action_name} failed"
    else:
        dec.status = SchemaStatus.UNKNOWN.value
        dec.allowed = False
        dec.blocker_code = dec.action_verdict
        dec.reason_code = "HEAL_UNKNOWN"

    next_action = report_dict.get("next_safe_action") or report_dict.get("operator_message") or ""
    if next_action:
        dec.next_safe_action = _safe_str(next_action)

    return dec


# ---------------------------------------------------------------------------
# 9. FinalRuntimeDecision
# ---------------------------------------------------------------------------
@dataclass
class FinalRuntimeDecision(DecisionBase):
    final_verdict: str = "UNKNOWN_NEEDS_OPERATOR_REVIEW"
    paper_entry_allowed: bool = False
    can_trade_now: bool = False
    primary_blocker: str | None = None
    source_components: dict[str, Any] = field(default_factory=dict)


def final_runtime_decision_from_runtime_truth(
    graph: Any | None = None,
    *,
    provider_dec: ProviderDecision | None = None,
    final30_dec: Final30Decision | None = None,
    strategy_dec: StrategyDecision | None = None,
    risk_dec: RiskDecision | None = None,
    agent_bridge_dec: AgentBridgeDecision | None = None,
    paper_order_dec: PaperOrderDecision | None = None,
    monitor_dec: FastMonitorDecision | None = None,
    healer_dec: AutoHealerDecision | None = None,
    raw_verdict: str | None = None,
    raw_blockers: list[str] | None = None,
) -> FinalRuntimeDecision:
    dec = FinalRuntimeDecision(generated_at=_now_iso(), source="decision_schemas.final_runtime_decision_from_runtime_truth")

    verdict = UNKNOWN_CODE
    if graph is not None:
        verdict = _safe_str(getattr(graph, "verdict", "unknown"))
    elif raw_verdict:
        verdict = _safe_str(raw_verdict)
    dec.final_verdict = verdict
    graph_blockers: list[str] = []
    graph_allows_entry = False
    if graph is not None:
        safety = getattr(graph, "safety", None)
        if safety is not None:
            if getattr(safety, "trading_mode", "PAPER") != "PAPER":
                graph_blockers.append("TRADING_MODE_NOT_PAPER")
            if getattr(safety, "LIVE_NOT_ALLOWED", None) is False:
                graph_blockers.append("LIVE_NOT_ALLOWED_FALSE")
            if getattr(safety, "live_order_enabled", False):
                graph_blockers.append("LIVE_ORDER_ENABLED")
            if getattr(safety, "allow_live_trading", False):
                graph_blockers.append("ALLOW_LIVE_TRADING")
            if getattr(safety, "real_broker_order_path_called", False):
                graph_blockers.append("REAL_BROKER_ORDER_PATH_CALLED")
            if getattr(safety, "credentials_printed", False):
                graph_blockers.append("CREDENTIALS_PRINTED")
        graph_allows_entry = verdict == "GREEN_READY_PAPER_ENTRY_ALLOWED" and not graph_blockers
        if not graph_allows_entry and verdict not in (UNKNOWN_CODE, "unknown"):
            graph_blockers.append(verdict)
    elif raw_verdict is not None:
        graph_allows_entry = verdict == "GREEN_READY_PAPER_ENTRY_ALLOWED"
        if not graph_allows_entry and verdict not in (UNKNOWN_CODE, "unknown"):
            graph_blockers.append(verdict)

    sub_decisions = {
        "provider": provider_dec,
        "final30": final30_dec,
        "strategy": strategy_dec,
        "risk": risk_dec,
        "agent_bridge": agent_bridge_dec,
        "paper_order": paper_order_dec,
        "monitor": monitor_dec,
        "auto_healer": healer_dec,
    }

    has_any_input = any([
        graph is not None,
        raw_verdict is not None,
        raw_blockers is not None,
        any(v is not None for v in sub_decisions.values()),
    ])
    if not has_any_input:
        dec.status = SchemaStatus.UNKNOWN.value
        dec.allowed = False
        return dec

    all_blockers: list[str] = _safe_list(raw_blockers or [])
    all_blockers.extend(graph_blockers)
    all_warnings: list[str] = []
    component_statuses: dict[str, Any] = {}

    for name, sub_dec in sub_decisions.items():
        if sub_dec is None:
            continue
        component_statuses[name] = {
            "status": sub_dec.status if hasattr(sub_dec, "status") else SchemaStatus.UNKNOWN.value,
            "allowed": sub_dec.allowed if hasattr(sub_dec, "allowed") else False,
            "blocker_code": sub_dec.blocker_code if hasattr(sub_dec, "blocker_code") else None,
        }
        if hasattr(sub_dec, "blockers") and isinstance(sub_dec.blockers, list):
            all_blockers.extend(sub_dec.blockers)
        if hasattr(sub_dec, "warnings") and isinstance(sub_dec.warnings, list):
            all_warnings.extend(sub_dec.warnings)

    dec.source_components = component_statuses
    all_blockers = list(dict.fromkeys(all_blockers))
    all_warnings = list(dict.fromkeys(all_warnings))

    dec.blockers = all_blockers
    dec.warnings = all_warnings

    any_critical_blocked = bool(graph_blockers) or any(
        cs.get("allowed") is False for cs in component_statuses.values()
    )
    any_unknown = any(
        cs.get("status") == SchemaStatus.UNKNOWN.value for cs in component_statuses.values()
    )

    if graph is not None:
        dec.paper_entry_allowed = graph_allows_entry and not any_critical_blocked
        dec.can_trade_now = graph_allows_entry and not any_critical_blocked and not any_unknown
    else:
        dec.paper_entry_allowed = not any_critical_blocked
        dec.can_trade_now = not any_critical_blocked and not any_unknown

    dec.evidence = {
        "final_verdict": dec.final_verdict,
        "paper_entry_allowed": dec.paper_entry_allowed,
        "can_trade_now": dec.can_trade_now,
    }

    if dec.can_trade_now:
        dec.status = SchemaStatus.ALLOWED.value
        dec.allowed = True
        dec.blocker_code = ALLOWED_CODES
        dec.reason_code = "ALL_GATES_PASS"
        dec.human_message = "All gates pass: ready for paper entry"
        dec.next_safe_action = "nse-paper-check"
    elif any_unknown:
        dec.status = SchemaStatus.UNKNOWN.value
        dec.allowed = False
        dec.blocker_code = "UNKNOWN_COMPONENT"
        dec.reason_code = "UNKNOWN_COMPONENT"
        dec.human_message = "One or more component decisions are unknown"
    else:
        for name, cs in component_statuses.items():
            if cs.get("allowed") is False and cs.get("blocker_code"):
                dec.primary_blocker = cs["blocker_code"]
                break
        if dec.primary_blocker is None and all_blockers:
            dec.primary_blocker = all_blockers[0]
        dec.status = SchemaStatus.BLOCKED.value
        dec.allowed = False
        dec.blocker_code = dec.primary_blocker or "BLOCKED"
        dec.reason_code = dec.primary_blocker or "BLOCKED"
        dec.human_message = f"Blocked by {dec.primary_blocker or 'critical component'}"

    return dec


# ---------------------------------------------------------------------------
# Generic serialization
# ---------------------------------------------------------------------------
def decision_to_dict(dec: Any) -> dict[str, Any]:
    if hasattr(dec, "__dataclass_fields__"):
        return asdict(dec)
    if isinstance(dec, dict):
        return dec
    return {"error": "unknown_decision_type", "raw": str(dec)[:200]}
