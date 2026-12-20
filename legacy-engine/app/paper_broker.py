from uuid import uuid4
from datetime import datetime, timezone
from dataclasses import dataclass, field
from contextvars import ContextVar
import copy
import fcntl
import json
import math
from typing import Any

from app.position_monitor import entry_blocker
from app import storage
from app.storage import read_json, write_json
from app.journal import trade, audit

JOURNAL_FILE = "paper_transaction_journal.json"

_PAPER_ENTRY_SLIPPAGE_BPS_DEFAULT = 5.0
_PAPER_MIN_ENTRY_SLIPPAGE_BPS = 2.0
_PAPER_MAX_ENTRY_SLIPPAGE_BPS = 25.0
_PAPER_SPREAD_SLIPPAGE_RATIO = 0.50
_PAPER_FILL_MODEL_VERSION = "PAPER_FILL_V2_ENTRY_SLIPPAGE"
_ENTRY_LOCK_HELD: ContextVar[bool] = ContextVar("paper_entry_lock_held", default=False)


@dataclass
class PaperEntryBoundaryDecision:
    ok: bool
    reason: str
    candidate_id: str | None = None
    cfg: Any | None = None
    authoritative_risk: dict[str, Any] = field(default_factory=dict)
    evidence: dict[str, Any] = field(default_factory=dict)


def _boundary_block(reason: str, **evidence: Any) -> PaperEntryBoundaryDecision:
    return PaperEntryBoundaryDecision(
        ok=False,
        reason=str(reason or "PAPER_ENTRY_EVIDENCE_UNKNOWN"),
        evidence=evidence,
    )


def _raw_state(name: str) -> tuple[bool, Any, str | None]:
    """Read authorization state without storage defaults or recovery."""

    path = storage.get_state_root() / name
    if not path.exists():
        return False, None, "MISSING"
    try:
        return True, json.loads(path.read_text()), None
    except (OSError, ValueError, TypeError) as exc:
        return False, None, f"CORRUPT:{type(exc).__name__}"


def _strict_mode_status() -> dict[str, Any]:
    readable, value, failure = _raw_state("mode_state.json")
    if not readable:
        return {
            "ok": False,
            "status": "PAPER_MODE_STATE_MISSING" if failure == "MISSING" else "PAPER_MODE_STATE_CORRUPT",
        }
    if not isinstance(value, dict) or not isinstance(value.get("TRADING_MODE"), str):
        return {"ok": False, "status": "PAPER_MODE_STATE_UNKNOWN"}
    mode = str(value.get("TRADING_MODE") or "").upper().strip()
    if mode != "PAPER":
        return {"ok": False, "status": "PAPER_MODE_REQUIRED", "mode": mode or "UNKNOWN"}
    return {"ok": True, "status": "PAPER_MODE_CONFIRMED", "mode": mode}


def _strict_transaction_inputs() -> dict[str, Any]:
    expected = {
        "orders.json": list,
        "positions.json": list,
    }
    for name, required_type in expected.items():
        readable, value, failure = _raw_state(name)
        if not readable:
            suffix = "MISSING" if failure == "MISSING" else "CORRUPT"
            return {"ok": False, "status": f"{name.replace('.', '_').upper()}_{suffix}"}
        if not isinstance(value, required_type):
            return {"ok": False, "status": f"{name.replace('.', '_').upper()}_UNKNOWN_SHAPE"}

    readable, daily, failure = _raw_state("daily_state.json")
    if not readable:
        suffix = "MISSING" if failure == "MISSING" else "CORRUPT"
        return {"ok": False, "status": f"DAILY_STATE_JSON_{suffix}"}
    if not isinstance(daily, dict):
        return {"ok": False, "status": "DAILY_STATE_JSON_UNKNOWN_SHAPE"}
    date_value = daily.get("date")
    try:
        datetime.fromisoformat(str(date_value)).date()
    except (TypeError, ValueError):
        return {"ok": False, "status": "DAILY_STATE_DATE_UNKNOWN"}
    trades_value = daily.get("paper_trades", daily.get("trades"))
    pnl_value = daily.get(
        "realized_pnl",
        daily.get("net_realized_pnl", daily.get("gross_realized_pnl")),
    )
    for value, status in (
        (trades_value, "DAILY_STATE_TRADE_COUNT_UNKNOWN"),
        (pnl_value, "DAILY_STATE_REALIZED_PNL_UNKNOWN"),
    ):
        if isinstance(value, bool):
            return {"ok": False, "status": status}
        try:
            numeric = float(value)
        except (TypeError, ValueError):
            return {"ok": False, "status": status}
        if not math.isfinite(numeric):
            return {"ok": False, "status": status}

    readable, journal, failure = _raw_state(JOURNAL_FILE)
    if failure and failure != "MISSING":
        return {"ok": False, "status": "PAPER_TRANSACTION_JOURNAL_CORRUPT"}
    if readable and (not isinstance(journal, dict) or not journal):
        return {"ok": False, "status": "PAPER_TRANSACTION_JOURNAL_UNKNOWN_SHAPE"}
    if readable:
        status = str(journal.get("status") or "").upper()
        if status not in {"PENDING", "COMMITTED", "FAILED"} or not str(
            journal.get("transaction_id") or ""
        ).strip():
            return {"ok": False, "status": "PAPER_TRANSACTION_JOURNAL_SCHEMA_INVALID"}
        if status in {"PENDING", "COMMITTED"} and not all(
            str(journal.get(key) or "").strip()
            for key in ("order_id", "position_id", "symbol", "direction")
        ):
            return {"ok": False, "status": "PAPER_TRANSACTION_JOURNAL_SCHEMA_INVALID"}
    return {"ok": True, "status": "PAPER_TRANSACTION_INPUTS_VALID"}


def _load_entry_config() -> Any:
    from app.config import load_config

    return load_config()


def _current_market_status() -> dict[str, Any]:
    from app.market_session import market_status

    return market_status()


def _strict_kill_switch_status() -> dict[str, Any]:
    from app.kill_switch import strict_entry_status

    return strict_entry_status()


def _canonical_final30_entry_status(cfg: Any, symbol: str) -> dict[str, Any]:
    from app.final30_truth import FINAL30_TRADE_READY, LOCKED, reconcile_final30_truth

    truth = reconcile_final30_truth(cfg=cfg, repair=False)
    if not isinstance(truth, dict):
        return {"ok": False, "status": "FINAL30_TRUTH_UNKNOWN"}
    if str(truth.get("lock_status") or "").upper() != LOCKED:
        return {
            "ok": False,
            "status": "FINAL30_NOT_LOCKED",
            "exact_blocker": truth.get("exact_blocker"),
        }
    if str(truth.get("freshness_class") or "").upper() != "CURRENT":
        return {"ok": False, "status": "FINAL30_TRUTH_NOT_CURRENT"}
    warnings = [str(item) for item in truth.get("invariant_warnings") or []]
    if any("FINAL30_TRUTH_DIVERGENCE" in item for item in warnings):
        return {"ok": False, "status": "FINAL30_TRUTH_DIVERGENCE", "warnings": warnings}
    raw_symbols = [
        str(item or "").upper().strip()
        for item in truth.get("symbols") or []
        if str(item or "").strip()
    ]
    symbols = {
        str(item or "").upper().strip()
        for item in raw_symbols
    }
    # Final30 is a hard entry boundary.  An upstream status label must never
    # make a partial or duplicate-reduced universe trade-authorizing.
    if len(raw_symbols) != 30 or len(symbols) != 30:
        return {"ok": False, "status": "FINAL30_EXACT_CARDINALITY_REQUIRED", "count": len(symbols)}
    if symbol not in symbols:
        return {"ok": False, "status": "SYMBOL_OUTSIDE_CANONICAL_FINAL30"}
    ready_count = int(truth.get("trade_data_ready_count") or 0)
    minimum = int(truth.get("min_trade_ready_final30") or 0)
    if (
        not bool(truth.get("can_greenlight_entries"))
        or str(truth.get("trade_readiness_status") or "").upper() != FINAL30_TRADE_READY
        or minimum < 1
        or ready_count < minimum
    ):
        return {
            "ok": False,
            "status": "FINAL30_TRADE_READINESS_INSUFFICIENT",
            "ready_count": ready_count,
            "minimum": minimum,
            "exact_blocker": truth.get("exact_blocker"),
        }
    return {
        "ok": True,
        "status": "FINAL30_ENTRY_READY",
        "trading_date": truth.get("trading_date"),
        "ready_count": ready_count,
        "minimum": minimum,
        "source": truth.get("source"),
    }


def _symbol_protection_status(cfg: Any, candidate: dict[str, Any]) -> dict[str, Any]:
    from app.market_data_router import (
        CacheMarketDataProvider,
        MarketDataRouter,
        evaluate_pre_entry_protection_gate,
    )
    from app.position_monitor import fast_monitor_health

    class _ReadOnlyEntryConfig:
        provider_intelligence_enabled = False

        def __init__(self, base: Any) -> None:
            self._base = base

        def __getattr__(self, name: str) -> Any:
            return getattr(self._base, name)

    symbol = str(candidate.get("symbol") or "").upper().strip()
    report = MarketDataRouter(
        [CacheMarketDataProvider()],
        cfg=_ReadOnlyEntryConfig(cfg),
    ).build_report([symbol])
    gate = evaluate_pre_entry_protection_gate(
        symbol,
        report,
        fast_monitor=fast_monitor_health(),
        stop_loss=_safe_float(candidate.get("stop_loss"), None),
        target=_safe_float(candidate.get("target"), None),
        open_positions=read_json("positions.json", []) or [],
        cfg=cfg,
    )
    if not isinstance(gate, dict) or not gate.get("ok"):
        blockers = list(gate.get("blockers") or []) if isinstance(gate, dict) else []
        return {
            "ok": False,
            "status": blockers[0] if blockers else "SYMBOL_PROTECTION_EVIDENCE_UNKNOWN",
            "blockers": blockers,
        }
    readiness = next(
        (row for row in report.symbols if str(row.symbol or "").upper() == symbol),
        None,
    )
    quote = readiness.quote if readiness is not None else None
    if quote is None or quote.ltp is None or quote.timestamp is None:
        return {"ok": False, "status": "SYMBOL_PROTECTION_EVIDENCE_UNKNOWN"}
    return {
        "ok": True,
        "status": "SYMBOL_PROTECTION_READY",
        "selected_ltp_source": gate.get("selected_ltp_source"),
        "selected_candle_source": gate.get("selected_candle_source"),
        "usable_for_entry": bool(gate.get("usable_for_entry")),
        "usable_for_exit_monitor": bool(gate.get("usable_for_exit_monitor")),
        "ltp": float(quote.ltp),
        "quote_timestamp": quote.timestamp.isoformat(),
        "quote_age_seconds": quote.age_seconds,
    }


def _monitor_ownership_status(cfg: Any, market: dict[str, Any]) -> dict[str, Any]:
    from app.paper_runtime_lifecycle import canonical_paper_runtime_lifecycle
    from app.position_monitor import fast_monitor_health

    health = fast_monitor_health(market_open=True)
    if not isinstance(health, dict):
        return {"ok": False, "status": "MONITOR_OWNERSHIP_UNKNOWN"}
    if health.get("monitor_blocking_new_entries"):
        return {
            "ok": False,
            "status": str(health.get("monitor_block_reason") or "FAST_MONITOR_NOT_READY"),
        }
    age = health.get("fast_monitor_heartbeat_age_seconds")
    threshold = health.get("stale_threshold_seconds")
    if (
        not bool(health.get("fast_monitor_alive"))
        or age is None
        or threshold is None
        or float(age) > float(threshold)
    ):
        return {"ok": False, "status": "MONITOR_OWNERSHIP_UNESTABLISHED"}
    lifecycle = canonical_paper_runtime_lifecycle(
        cfg=cfg,
        market_open=bool(market.get("market_open")),
    )
    lifecycle_status = str(lifecycle.get("lifecycle_status") or "").upper() if isinstance(lifecycle, dict) else ""
    lifecycle_entry_ready = bool(
        isinstance(lifecycle, dict)
        and (
            lifecycle.get("can_allow_entry")
            or lifecycle_status == "MONITORING_POSITION"
            or (
                lifecycle_status == "ORDER_PLACED"
                and int(lifecycle.get("pending_orders_count") or 0) == 0
                and int(lifecycle.get("open_positions_count") or 0) == 0
            )
        )
    )
    if (
        not isinstance(lifecycle, dict)
        or not lifecycle_entry_ready
        or not (
            lifecycle.get("paper_session_process_active")
            or lifecycle.get("paper_session_tmux_active")
        )
    ):
        blockers = list(lifecycle.get("blockers") or []) if isinstance(lifecycle, dict) else []
        return {
            "ok": False,
            "status": blockers[0] if blockers else "MONITOR_OWNER_SESSION_UNAVAILABLE",
        }
    open_count = int(health.get("open_positions_count") or 0)
    if open_count > 0:
        monitored = {
            str(item or "").upper().strip()
            for item in health.get("open_position_symbols_monitored") or []
            if str(item or "").strip()
        }
        positions = read_json("positions.json", None)
        if not isinstance(positions, list):
            return {"ok": False, "status": "MONITOR_OWNERSHIP_UNKNOWN"}
        required = {
            str(row.get("symbol") or "").upper().strip()
            for row in positions
            if isinstance(row, dict) and str(row.get("status") or "").upper() == "OPEN"
        }
        if (
            int(health.get("last_checked_positions_count") or 0) < open_count
            or not required
            or not required.issubset(monitored)
        ):
            return {"ok": False, "status": "MONITOR_EXISTING_POSITION_OWNERSHIP_INCOMPLETE"}
    return {
        "ok": True,
        "status": "MONITOR_OWNERSHIP_ESTABLISHED",
        "heartbeat_age_seconds": age,
        "session_process_active": bool(lifecycle.get("paper_session_process_active")),
        "session_tmux_active": bool(lifecycle.get("paper_session_tmux_active")),
        "lifecycle_status": lifecycle_status,
    }


def _authoritative_risk_status(
    candidate: dict[str, Any],
    market: dict[str, Any],
    cfg: Any,
) -> dict[str, Any]:
    from app.risk_engine import validate

    return validate(candidate, market, cfg)


def _candidate_identity(candidate: dict[str, Any]) -> tuple[str | None, str | None]:
    candidate_id = str(candidate.get("candidate_id") or "").strip()
    if not candidate_id:
        return None, "CANDIDATE_ID_MISSING"
    if len(candidate_id) > 160 or any(ch not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_.:" for ch in candidate_id):
        return None, "CANDIDATE_ID_INVALID"
    return candidate_id, None


def _candidate_shape_status(candidate: dict[str, Any]) -> dict[str, Any]:
    if not str(candidate.get("symbol") or "").strip():
        return {"ok": False, "status": "SYMBOL_MISSING"}
    if str(candidate.get("direction") or "").upper() not in {"BUY", "SELL"}:
        return {"ok": False, "status": "INVALID_DIRECTION_BLOCK_ORDER"}
    if not str(candidate.get("strategy") or "").strip():
        return {"ok": False, "status": "STRATEGY_MISSING"}
    for key in ("entry_price", "stop_loss", "target"):
        value = _safe_float(candidate.get(key), None)
        if value is None or not math.isfinite(value) or value <= 0:
            return {"ok": False, "status": f"CANDIDATE_{key.upper()}_INVALID"}
    return {"ok": True, "status": "CANDIDATE_SHAPE_VALID"}


def _candidate_reservation_status(candidate_id: str) -> dict[str, Any]:
    for name in ("orders.json", "positions.json"):
        rows = read_json(name, None)
        if not isinstance(rows, list):
            return {"ok": False, "status": f"{name.replace('.', '_').upper()}_UNKNOWN_SHAPE"}
        if any(
            isinstance(row, dict)
            and str(row.get("candidate_id") or "") == candidate_id
            for row in rows
        ):
            return {"ok": False, "status": "DUPLICATE_CANDIDATE_ID"}
    journal = _read_journal()
    if (
        isinstance(journal, dict)
        and str(journal.get("candidate_id") or "") == candidate_id
        and str(journal.get("status") or "").upper() in {"PENDING", "COMMITTED"}
    ):
        return {"ok": False, "status": "DUPLICATE_CANDIDATE_ID"}
    return {"ok": True, "status": "CANDIDATE_ID_RESERVED_BY_ENTRY_LOCK"}


def _max_expected_loss(candidate, risk) -> float:
    try:
        risk_per_share = abs(float(candidate["entry_price"]) - float(candidate["stop_loss"]))
        return round(risk_per_share * int(risk["quantity"]), 2)
    except Exception:
        return 0.0


def _safe_float(value, default=0.0):
    try:
        if value in {None, ""}:
            return default
        return float(value)
    except Exception:
        return default


def _optional_float(*values):
    for value in values:
        if value in {None, ""}:
            continue
        try:
            parsed = float(value)
        except Exception:
            continue
        if parsed > 0:
            return parsed
    return None


def _normalize_side(candidate) -> str | None:
    side = str(candidate.get("direction") or "").upper()
    if side in ("BUY", "LONG"):
        return "BUY"
    if side in ("SELL", "SHORT"):
        return "SELL"
    return None


def _candidate_spread_pct(candidate) -> float | None:
    spread = candidate.get("spread_pct")
    if spread is not None:
        try:
            return float(spread)
        except (TypeError, ValueError):
            return None
    return None


def _entry_slippage_bps(candidate) -> float:
    spread_pct = _candidate_spread_pct(candidate)
    if spread_pct is None:
        return 0.0
    spread_bps = spread_pct * 100.0
    slippage = max(_PAPER_ENTRY_SLIPPAGE_BPS_DEFAULT, spread_bps * _PAPER_SPREAD_SLIPPAGE_RATIO)
    return max(_PAPER_MIN_ENTRY_SLIPPAGE_BPS, min(_PAPER_MAX_ENTRY_SLIPPAGE_BPS, slippage))


def _simulated_entry_fill(candidate) -> dict:
    intended_entry = _safe_float(candidate.get("entry_price"))
    if intended_entry is None or intended_entry <= 0:
        return {
            "fill_model_version": _PAPER_FILL_MODEL_VERSION,
            "intended_entry": None,
            "simulated_fill_price": None,
            "entry_slippage_bps": 0.0,
            "entry_slippage_pct": 0.0,
            "entry_slippage_abs": 0.0,
            "slippage_reason": "INVALID_ENTRY",
            "fill_quality": "AT_MARKET_FALLBACK",
        }

    side = _normalize_side(candidate)
    if side is None:
        return {
            "fill_model_version": _PAPER_FILL_MODEL_VERSION,
            "intended_entry": round(intended_entry, 2),
            "simulated_fill_price": round(intended_entry, 2),
            "entry_slippage_bps": 0.0,
            "entry_slippage_pct": 0.0,
            "entry_slippage_abs": 0.0,
            "slippage_reason": "INVALID_SIDE",
            "fill_quality": "AT_MARKET_FALLBACK",
        }

    spread_pct = _candidate_spread_pct(candidate)
    if spread_pct is None:
        return {
            "fill_model_version": _PAPER_FILL_MODEL_VERSION,
            "intended_entry": round(intended_entry, 2),
            "simulated_fill_price": round(intended_entry, 2),
            "entry_slippage_bps": 0.0,
            "entry_slippage_pct": 0.0,
            "entry_slippage_abs": 0.0,
            "slippage_reason": "MISSING_SPREAD_FALLBACK",
            "fill_quality": "AT_MARKET_FALLBACK",
        }

    slippage_bps = _entry_slippage_bps(candidate)

    if side == "BUY":
        simulated = intended_entry * (1.0 + slippage_bps / 10000.0)
    else:
        simulated = intended_entry * (1.0 - slippage_bps / 10000.0)

    quoted_ask = _safe_float(candidate.get("quoted_ask"))
    quoted_bid = _safe_float(candidate.get("quoted_bid"))

    if side == "BUY" and quoted_ask is not None and quoted_ask > 0:
        simulated = max(simulated, quoted_ask)
    elif side == "SELL" and quoted_bid is not None and quoted_bid > 0:
        simulated = min(simulated, quoted_bid)

    simulated = round(simulated, 2)
    entry_slippage_abs = round(abs(simulated - intended_entry), 4)
    entry_slippage_pct = round(entry_slippage_abs / intended_entry * 100.0, 4) if intended_entry > 0 else 0.0

    result = {
        "fill_model_version": _PAPER_FILL_MODEL_VERSION,
        "intended_entry": round(intended_entry, 2),
        "simulated_fill_price": simulated,
        "entry_slippage_bps": round(slippage_bps, 2),
        "entry_slippage_pct": entry_slippage_pct,
        "entry_slippage_abs": entry_slippage_abs,
        "slippage_reason": "SPREAD_BASED",
        "fill_quality": "SLIPPED",
    }

    if quoted_bid is not None:
        result["quoted_bid"] = quoted_bid
    if quoted_ask is not None:
        result["quoted_ask"] = quoted_ask
    result["spread_pct"] = spread_pct
    spread_abs_raw = candidate.get("spread_abs")
    if spread_abs_raw is not None:
        result["spread_abs"] = _safe_float(spread_abs_raw)

    return result


def _post_fill_safety_check(candidate: dict, risk: dict, quantity: int, simulated_fill_price: float, fill: dict) -> dict:
    side = _normalize_side(candidate)
    stop_loss = _safe_float(candidate.get("stop_loss"))
    target = _safe_float(candidate.get("target"))
    actual_notional = round(quantity * simulated_fill_price, 4)
    current_exposure = _safe_float(risk.get("current_exposure", candidate.get("current_exposure", 0.0)))
    total_exposure_after = round(current_exposure + actual_notional, 4)

    diagnostics = {
        "post_fill_safety_status": "PASS",
        "actual_notional": actual_notional,
        "current_exposure": round(current_exposure, 4),
        "total_exposure_after": total_exposure_after,
    }

    max_notional = _optional_float(risk.get("max_notional_per_trade"), candidate.get("max_notional_per_trade"))
    if max_notional is not None and actual_notional > max_notional:
        return {
            "ok": False,
            "reason": "POST_FILL_NOTIONAL_EXCEEDS_CAP",
            "condition_detail": f"actual_notional={actual_notional} max_notional={max_notional}",
            **diagnostics,
            "post_fill_safety_status": "FAIL",
        }

    paper_capital = _optional_float(risk.get("paper_capital"), candidate.get("paper_capital"))
    if paper_capital is not None and actual_notional > paper_capital:
        return {
            "ok": False,
            "reason": "POST_FILL_INSUFFICIENT_CAPITAL",
            "condition_detail": f"actual_notional={actual_notional} paper_capital={paper_capital}",
            **diagnostics,
            "post_fill_safety_status": "FAIL",
        }

    max_total_exposure = _optional_float(risk.get("max_total_exposure"), candidate.get("max_total_exposure"))
    if max_total_exposure is not None and total_exposure_after > max_total_exposure:
        return {
            "ok": False,
            "reason": "POST_FILL_TOTAL_EXPOSURE_EXCEEDED",
            "condition_detail": f"current_exposure={round(current_exposure, 4)} actual_notional={actual_notional} total_exposure_after={total_exposure_after} max_total_exposure={max_total_exposure}",
            **diagnostics,
            "post_fill_safety_status": "FAIL",
        }

    if side == "BUY":
        actual_risk_per_share = simulated_fill_price - stop_loss
        actual_reward_per_share = target - simulated_fill_price
    elif side == "SELL":
        actual_risk_per_share = stop_loss - simulated_fill_price
        actual_reward_per_share = simulated_fill_price - target
    else:
        actual_risk_per_share = 0.0
        actual_reward_per_share = 0.0

    actual_risk_per_share = round(actual_risk_per_share, 4)
    actual_reward_per_share = round(actual_reward_per_share, 4)
    diagnostics.update({
        "actual_risk_per_share": actual_risk_per_share,
        "actual_reward_per_share": actual_reward_per_share,
    })

    if actual_risk_per_share <= 0 or actual_reward_per_share <= 0:
        return {
            "ok": False,
            "reason": "POST_FILL_INVALID_RISK_REWARD",
            "condition_detail": f"side={side} simulated_fill_price={simulated_fill_price} stop_loss={stop_loss} target={target}",
            **diagnostics,
            "post_fill_safety_status": "FAIL",
        }

    actual_expected_loss = round(actual_risk_per_share * quantity, 4)
    actual_rr = round(actual_reward_per_share / actual_risk_per_share, 4)
    diagnostics.update({
        "actual_expected_loss": actual_expected_loss,
        "actual_rr": actual_rr,
    })

    max_risk = _optional_float(
        risk.get("max_risk_per_trade"),
        risk.get("max_loss"),
        candidate.get("max_risk_per_trade"),
        candidate.get("max_loss"),
    )
    if max_risk is not None and actual_expected_loss > max_risk:
        return {
            "ok": False,
            "reason": "POST_FILL_MAX_RISK_EXCEEDED",
            "condition_detail": f"actual_expected_loss={actual_expected_loss} max_risk={max_risk} actual_risk_per_share={actual_risk_per_share} quantity={quantity}",
            **diagnostics,
            "post_fill_safety_status": "FAIL",
        }

    min_rr = _optional_float(risk.get("min_rr"), risk.get("required_rr"), candidate.get("min_rr"), candidate.get("required_rr"))
    if min_rr is not None and actual_rr < min_rr:
        return {
            "ok": False,
            "reason": "POST_FILL_MIN_RR_BREACH",
            "condition_detail": f"actual_rr={actual_rr} min_rr={min_rr}",
            **diagnostics,
            "post_fill_safety_status": "FAIL",
        }

    return {"ok": True, **diagnostics}


def _entry_preflight(candidate, risk) -> dict:
    monitor = entry_blocker()
    if not monitor.get("ok"):
        return {"ok": False, "reason": monitor.get("reason"), "fast_monitor": monitor}
    direction = str(candidate.get("direction") or "").upper()
    entry = _safe_float(candidate.get("entry_price"))
    stop = _safe_float(candidate.get("stop_loss"))
    target = _safe_float(candidate.get("target"))
    qty = int(_safe_float(risk.get("quantity"), 0))
    if stop <= 0:
        return {"ok": False, "reason": "MISSING_STOP_LOSS_BLOCK_ORDER"}
    if target <= 0:
        return {"ok": False, "reason": "INVALID_TARGET_BLOCK_ORDER"}
    if qty <= 0:
        return {"ok": False, "reason": "INVALID_QUANTITY_BLOCK_ORDER"}
    if direction == "BUY" and stop >= entry:
        return {"ok": False, "reason": "INVALID_STOP_LOSS_SIDE_BLOCK_ORDER"}
    if direction == "BUY" and target <= entry:
        return {"ok": False, "reason": "INVALID_TARGET_SIDE_BLOCK_ORDER"}
    if direction == "SELL" and stop <= entry:
        return {"ok": False, "reason": "INVALID_STOP_LOSS_SIDE_BLOCK_ORDER"}
    if direction == "SELL" and target >= entry:
        return {"ok": False, "reason": "INVALID_TARGET_SIDE_BLOCK_ORDER"}
    if direction not in {"BUY", "SELL"}:
        return {"ok": False, "reason": "INVALID_DIRECTION_BLOCK_ORDER"}
    return {"ok": True, "reason": "ENTRY_PREFLIGHT_PASS"}


def _sovereign_entry_decision(candidate: dict[str, Any]) -> PaperEntryBoundaryDecision:
    """Reconstruct every entry-critical fact while the broker lock is held."""

    symbol = str(candidate.get("symbol") or "").upper().strip()
    if not symbol:
        return _boundary_block("SYMBOL_MISSING")

    shape = _candidate_shape_status(candidate)
    if not shape.get("ok"):
        return _boundary_block(str(shape.get("status")))

    candidate_id, identity_error = _candidate_identity(candidate)
    if identity_error:
        return _boundary_block(identity_error)

    transaction_inputs = _strict_transaction_inputs()
    if not transaction_inputs.get("ok"):
        return _boundary_block(str(transaction_inputs.get("status")))

    mode = _strict_mode_status()
    if not mode.get("ok"):
        return _boundary_block(str(mode.get("status")), mode=mode.get("mode"))

    kill = _strict_kill_switch_status()
    if not isinstance(kill, dict) or not kill.get("ok"):
        return _boundary_block(
            str(kill.get("status") if isinstance(kill, dict) else "KILL_SWITCH_STATE_UNKNOWN")
        )

    try:
        cfg = _load_entry_config()
    except Exception as exc:
        return _boundary_block("PAPER_ENTRY_CONFIG_UNAVAILABLE", error=type(exc).__name__)

    try:
        from app.dhan_broker import LIVE_ORDER_EXECUTION_STATUS
        from app.state_guard import validate_safety_flags

        if LIVE_ORDER_EXECUTION_STATUS != "LIVE_ORDER_EXECUTION_HARD_DISABLED":
            return _boundary_block("LIVE_EXECUTION_HARD_DISABLE_UNVERIFIED")
        flags = validate_safety_flags(cfg)
    except Exception as exc:
        return _boundary_block("PAPER_LIVE_SAFETY_EVIDENCE_UNKNOWN", error=type(exc).__name__)
    if not isinstance(flags, dict) or not flags.get("safe"):
        blockers = list(flags.get("blockers") or []) if isinstance(flags, dict) else []
        return _boundary_block(blockers[0] if blockers else "PAPER_LIVE_SAFETY_BLOCKED")
    if str(getattr(cfg, "dhan_exchange_segment", "") or "").upper() != "NSE_EQ":
        return _boundary_block("PAPER_ENTRY_SCOPE_REQUIRES_NSE_EQ")
    if str(getattr(cfg, "dhan_product_type", "") or "").upper() != "INTRADAY":
        return _boundary_block("PAPER_ENTRY_SCOPE_REQUIRES_INTRADAY")

    try:
        market = _current_market_status()
    except Exception as exc:
        return _boundary_block("MARKET_SESSION_EVIDENCE_UNKNOWN", error=type(exc).__name__)
    if not isinstance(market, dict):
        return _boundary_block("MARKET_SESSION_EVIDENCE_UNKNOWN")
    if market.get("market_open") is not True:
        return _boundary_block(
            "MARKET_SESSION_CLOSED",
            session=market.get("session"),
            calendar_status=market.get("calendar_status"),
        )
    if (
        str(market.get("session") or "").upper() != "OPEN"
        or str(market.get("calendar_status") or "").upper() != "MARKET_OPEN"
    ):
        return _boundary_block("MARKET_SESSION_EVIDENCE_UNKNOWN")

    readiness = check_paper_entry_readiness()
    if not readiness.get("ready"):
        return _boundary_block(f"PAPER_TRANSACTION_{readiness.get('blocker') or 'UNKNOWN'}")

    try:
        from app.state_guard import paper_entry_allowed

        state_gate = paper_entry_allowed(cfg=cfg)
    except Exception as exc:
        return _boundary_block("PAPER_ENTRY_STATE_GUARD_UNKNOWN", error=type(exc).__name__)
    if not isinstance(state_gate, dict) or not state_gate.get("safe"):
        blockers = list(state_gate.get("blockers") or []) if isinstance(state_gate, dict) else []
        return _boundary_block(blockers[0] if blockers else "PAPER_ENTRY_STATE_GUARD_BLOCKED")

    try:
        final30 = _canonical_final30_entry_status(cfg, symbol)
    except Exception as exc:
        return _boundary_block("FINAL30_TRUTH_UNKNOWN", error=type(exc).__name__)
    if not isinstance(final30, dict) or not final30.get("ok"):
        return _boundary_block(
            str(final30.get("status") if isinstance(final30, dict) else "FINAL30_TRUTH_UNKNOWN")
        )

    try:
        protection = _symbol_protection_status(cfg, candidate)
    except Exception as exc:
        return _boundary_block("SYMBOL_PROTECTION_EVIDENCE_UNKNOWN", error=type(exc).__name__)
    if not isinstance(protection, dict) or not protection.get("ok"):
        return _boundary_block(
            str(
                protection.get("status")
                if isinstance(protection, dict)
                else "SYMBOL_PROTECTION_EVIDENCE_UNKNOWN"
            )
        )

    entry_price = _safe_float(candidate.get("entry_price"), None)
    protected_ltp = _safe_float(protection.get("ltp"), None)
    if entry_price is None or entry_price <= 0 or protected_ltp is None or protected_ltp <= 0:
        return _boundary_block("ENTRY_PRICE_QUOTE_EVIDENCE_UNKNOWN")
    try:
        max_deviation_bps = float(getattr(cfg, "market_data_disagreement_bps", 50.0) or 50.0)
    except (TypeError, ValueError):
        return _boundary_block("ENTRY_PRICE_QUOTE_POLICY_UNKNOWN")
    if not math.isfinite(max_deviation_bps) or max_deviation_bps <= 0:
        return _boundary_block("ENTRY_PRICE_QUOTE_POLICY_UNKNOWN")
    entry_quote_deviation_bps = abs(entry_price - protected_ltp) / protected_ltp * 10_000.0
    if entry_quote_deviation_bps > max_deviation_bps:
        return _boundary_block(
            "ENTRY_PRICE_QUOTE_DIVERGENCE",
            deviation_bps=round(entry_quote_deviation_bps, 4),
            maximum_bps=max_deviation_bps,
        )

    try:
        monitor = _monitor_ownership_status(cfg, market)
    except Exception as exc:
        return _boundary_block("MONITOR_OWNERSHIP_UNKNOWN", error=type(exc).__name__)
    if not isinstance(monitor, dict) or not monitor.get("ok"):
        return _boundary_block(
            str(monitor.get("status") if isinstance(monitor, dict) else "MONITOR_OWNERSHIP_UNKNOWN")
        )

    reservation = _candidate_reservation_status(str(candidate_id))
    if not reservation.get("ok"):
        return _boundary_block(str(reservation.get("status") or "CANDIDATE_RESERVATION_UNKNOWN"))

    try:
        from app.risk_engine import max_open_positions_for_mode

        positions = read_json("positions.json", None)
        if not isinstance(positions, list):
            return _boundary_block("POSITIONS_JSON_UNKNOWN_SHAPE")
        active_positions = [
            row
            for row in positions
            if isinstance(row, dict)
            and str(row.get("status") or "").upper() in {"OPEN", "PENDING_ENTRY", "EXIT_PENDING"}
        ]
        for row in active_positions:
            status = str(row.get("status") or "").upper()
            if status == "PENDING_ENTRY":
                return _boundary_block("UNRESOLVED_PENDING_ENTRY_POSITION")
            if (
                not str(row.get("position_id") or row.get("order_id") or "").strip()
                or not str(row.get("symbol") or "").strip()
                or str(row.get("direction") or "").upper() not in {"BUY", "SELL"}
                or str(row.get("mode") or "PAPER").upper() != "PAPER"
            ):
                return _boundary_block("ACTIVE_POSITION_STATE_INVALID")
            for key in ("quantity", "entry_price", "stop_loss", "target"):
                value = _safe_float(row.get(key), None)
                if value is None or not math.isfinite(value) or value <= 0:
                    return _boundary_block(f"ACTIVE_POSITION_{key.upper()}_INVALID")
        max_positions = int(max_open_positions_for_mode(cfg))
    except Exception as exc:
        return _boundary_block("POSITION_CAPACITY_EVIDENCE_UNKNOWN", error=type(exc).__name__)
    if max_positions < 1 or len(active_positions) >= max_positions:
        return _boundary_block("MAX_OPEN_POSITIONS_REACHED")

    try:
        authoritative_risk = _authoritative_risk_status(candidate, market, cfg)
    except Exception as exc:
        return _boundary_block("AUTHORITATIVE_RISK_EVIDENCE_UNKNOWN", error=type(exc).__name__)
    if not isinstance(authoritative_risk, dict) or authoritative_risk.get("approved") is not True:
        risk_reason = (
            str(authoritative_risk.get("reason") or "UNKNOWN")
            if isinstance(authoritative_risk, dict)
            else "UNKNOWN"
        )
        return _boundary_block(f"AUTHORITATIVE_RISK_REJECTED:{risk_reason}")
    authoritative_risk = dict(authoritative_risk)
    try:
        configured_min_rr = float(getattr(cfg, "min_rr"))
    except (AttributeError, TypeError, ValueError):
        return _boundary_block("AUTHORITATIVE_MIN_RR_UNKNOWN")
    if not math.isfinite(configured_min_rr) or configured_min_rr <= 0:
        return _boundary_block("AUTHORITATIVE_MIN_RR_UNKNOWN")
    authoritative_risk["min_rr"] = configured_min_rr
    try:
        quantity = int(authoritative_risk.get("quantity"))
    except (TypeError, ValueError):
        quantity = 0
    if quantity <= 0:
        return _boundary_block("AUTHORITATIVE_QUANTITY_INVALID")

    evidence = {
        "mode_status": mode.get("status"),
        "kill_switch_status": kill.get("status"),
        "market_session": market.get("session"),
        "calendar_status": market.get("calendar_status"),
        "final30_status": final30.get("status"),
        "final30_trading_date": final30.get("trading_date"),
        "final30_ready_count": final30.get("ready_count"),
        "final30_minimum": final30.get("minimum"),
        "protection_status": protection.get("status"),
        "selected_ltp_source": protection.get("selected_ltp_source"),
        "selected_candle_source": protection.get("selected_candle_source"),
        "protected_ltp": protected_ltp,
        "protected_quote_timestamp": protection.get("quote_timestamp"),
        "entry_quote_deviation_bps": round(entry_quote_deviation_bps, 4),
        "monitor_ownership_status": monitor.get("status"),
        "candidate_reservation_status": reservation.get("status"),
        "max_open_positions": max_positions,
        "active_positions_before": len(active_positions),
    }
    return PaperEntryBoundaryDecision(
        ok=True,
        reason="PAPER_ENTRY_BOUNDARY_PASS",
        candidate_id=candidate_id,
        cfg=cfg,
        authoritative_risk=authoritative_risk,
        evidence=evidence,
    )


# -- Transaction journal helpers --


def _read_journal() -> dict | None:
    readable, raw, _failure = _raw_state(JOURNAL_FILE)
    if readable and isinstance(raw, dict):
        return raw
    return None


def _journal_file_corrupt() -> bool:
    readable, raw, failure = _raw_state(JOURNAL_FILE)
    return bool(failure and failure != "MISSING") or bool(
        readable and (not isinstance(raw, dict) or not raw)
    )


def _write_journal(record: dict) -> None:
    write_json(JOURNAL_FILE, record)


def _create_txn_record(
    txn_id: str,
    order_id: str,
    position_id: str,
    symbol: str,
    direction: str,
    candidate_id: str,
) -> dict:
    now = datetime.now(timezone.utc).isoformat()
    record = {
        "transaction_id": txn_id,
        "transaction_type": "PAPER_ENTRY_ORDER_POSITION",
        "status": "PENDING",
        "created_at": now,
        "updated_at": now,
        "symbol": symbol,
        "direction": direction,
        "candidate_id": candidate_id,
        "order_id": order_id,
        "position_id": position_id,
        "expected_files": ["orders.json", "positions.json"],
        "failure_reason": None,
        "recovery_action": None,
        "real_broker_order_path_called": False,
        "credentials_printed": False,
    }
    _write_journal(record)
    return record


def _update_journal_status(txn_id: str, status: str, **kwargs) -> dict | None:
    record = _read_journal()
    if not record or record.get("transaction_id") != txn_id:
        return None
    record["status"] = status
    record["updated_at"] = datetime.now(timezone.utc).isoformat()
    for key, value in kwargs.items():
        record[key] = value
    _write_journal(record)
    return record


def _resolve_pending_journal() -> dict:
    journal = _read_journal()
    if journal is None and _journal_file_corrupt():
        return {"journal_status": "CORRUPT", "blocker": "CORRUPT_TRANSACTION_JOURNAL", "can_recover": False, "journal": None}
    if not journal:
        return {"journal_status": "NO_JOURNAL", "blocker": None, "can_recover": True, "journal": None}
    status = str(journal.get("status") or "").upper()
    txn_id = journal.get("transaction_id")

    if status == "FAILED":
        return {"journal_status": "FAILED", "blocker": "PAPER_TRANSACTION_RECOVERY_REQUIRED", "can_recover": False, "journal": journal}

    if status not in {"PENDING", "COMMITTED"}:
        return {"journal_status": "CORRUPT", "blocker": "CORRUPT_TRANSACTION_JOURNAL", "can_recover": False, "journal": journal}

    orders = read_json("orders.json", None)
    positions = read_json("positions.json", None)
    if not isinstance(orders, list) or not isinstance(positions, list):
        return {
            "journal_status": f"{status}_CORRUPT",
            "blocker": "CORRUPT_TRANSACTION_JOURNAL",
            "can_recover": False,
            "journal": journal,
            "detail": "ORDER_OR_POSITION_STORE_INVALID",
        }

    if (
        status == "COMMITTED"
        and not txn_id
        and str(journal.get("json_authority") or "").upper() == "PROJECTION_ONLY"
        and journal.get("canonical_generation")
        and orders == []
        and positions == []
    ):
        return {
            "journal_status": "COMMITTED_PROJECTION_ONLY",
            "blocker": None,
            "can_recover": True,
            "journal": journal,
            "detail": "CANONICAL_SQLITE_AUTHORITY_PROJECTION_MARKER",
        }

    oid = journal.get("order_id")
    pid = journal.get("position_id")
    order_record = next((o for o in orders if isinstance(o, dict) and o.get("order_id") == oid), None)
    position_record = next((p for p in positions if isinstance(p, dict) and (p.get("position_id") == pid or p.get("order_id") == pid)), None)
    order_exists = order_record is not None
    position_exists = position_record is not None

    if order_exists and position_exists:
        order_status = str(order_record.get("status") or "").upper()
        position_status = str(position_record.get("status") or "").upper()
        allowed_order_statuses = {"FILLED", "OPEN", "PENDING", "PLACED"}
        allowed_position_statuses = {"OPEN", "PENDING_ENTRY"}
        if status == "COMMITTED":
            allowed_order_statuses.update({"CLOSED", "EXITED", "COMPLETE", "COMPLETED"})
            allowed_position_statuses.update({"CLOSED", "EXITED", "EXIT_PENDING"})
        if order_status not in allowed_order_statuses or position_status not in allowed_position_statuses:
            return {"journal_status": f"{status}_CORRUPT", "blocker": "CORRUPT_TRANSACTION_JOURNAL", "can_recover": False, "journal": journal, "detail": "MATCHED_RECORD_STATUS_INVALID"}
        journal_symbol = str(journal.get("symbol") or "").upper()
        journal_direction = str(journal.get("direction") or "").upper()
        if (
            not order_record.get("symbol")
            or not position_record.get("symbol")
            or not position_record.get("direction")
            or str(order_record.get("symbol") or "").upper() != journal_symbol
            or str(position_record.get("symbol") or "").upper() != journal_symbol
            or str(position_record.get("direction") or "").upper() != journal_direction
        ):
            return {"journal_status": f"{status}_CORRUPT", "blocker": "CORRUPT_TRANSACTION_JOURNAL", "can_recover": False, "journal": journal, "detail": "MATCHED_RECORD_SHAPE_INVALID"}
        candidate_id = str(journal.get("candidate_id") or "")
        if candidate_id and any(
            str(record.get("candidate_id") or "") != candidate_id
            for record in (order_record, position_record)
        ):
            return {"journal_status": f"{status}_CORRUPT", "blocker": "CORRUPT_TRANSACTION_JOURNAL", "can_recover": False, "journal": journal, "detail": "MATCHED_CANDIDATE_ID_INVALID"}
        if candidate_id and any(
            str(record.get("transaction_id") or "") != str(txn_id or "")
            for record in (order_record, position_record)
        ):
            return {"journal_status": f"{status}_CORRUPT", "blocker": "CORRUPT_TRANSACTION_JOURNAL", "can_recover": False, "journal": journal, "detail": "MATCHED_TRANSACTION_ID_INVALID"}
        if any(bool(record.get(flag)) for record in (order_record, position_record) for flag in ("real_broker_order_path_called", "credentials_printed")):
            return {"journal_status": f"{status}_CORRUPT", "blocker": "CORRUPT_TRANSACTION_JOURNAL", "can_recover": False, "journal": journal, "detail": "MATCHED_RECORD_SAFETY_FLAG_UNSAFE"}
        if status == "COMMITTED":
            return {"journal_status": "COMMITTED", "blocker": None, "can_recover": True, "journal": journal}
        if not _ENTRY_LOCK_HELD.get():
            return {
                "journal_status": "PENDING_RECOVERY_REQUIRED",
                "blocker": "PAPER_TRANSACTION_RECOVERY_REQUIRED",
                "can_recover": True,
                "journal": journal,
                "detail": "RECOVERY_REQUIRES_ENTRY_LOCK",
            }
        _update_journal_status(txn_id, "COMMITTED", recovery_action="AUTO_COMPLETED_BOTH_FILES_PRESENT")
        return {"journal_status": "RESOLVED_COMMITTED", "blocker": None, "can_recover": True, "journal": _read_journal()}

    if order_exists and not position_exists:
        return {"journal_status": f"{status}_INCOMPLETE", "blocker": "PAPER_TRANSACTION_PENDING_INCOMPLETE", "can_recover": False, "journal": journal, "detail": "ORDER_WITHOUT_POSITION"}

    if position_exists and not order_exists:
        return {"journal_status": f"{status}_INCOMPLETE", "blocker": "PAPER_TRANSACTION_PENDING_INCOMPLETE", "can_recover": False, "journal": journal, "detail": "POSITION_WITHOUT_ORDER"}

    return {"journal_status": f"{status}_STALE", "blocker": "PAPER_TRANSACTION_RECOVERY_REQUIRED", "can_recover": False, "journal": journal, "detail": "NEITHER_FILE_UPDATED"}


def _detect_paper_transaction_issues() -> dict:
    orders = read_json("orders.json", []) or []
    positions = read_json("positions.json", []) or []
    issues = []
    if not isinstance(orders, list):
        issues.append({"type": "CORRUPT_TRANSACTION_RECORD", "file": "orders.json", "reason": "ORDERS_NOT_LIST"})
        orders = []
    if not isinstance(positions, list):
        issues.append({"type": "CORRUPT_TRANSACTION_RECORD", "file": "positions.json", "reason": "POSITIONS_NOT_LIST"})
        positions = []

    order_ids = {str(o["order_id"]) for o in orders if isinstance(o, dict) and o.get("order_id")}
    position_ids = set()
    for idx, p in enumerate(positions):
        if not isinstance(p, dict):
            issues.append({"type": "CORRUPT_TRANSACTION_RECORD", "file": "positions.json", "index": idx, "reason": "POSITION_NOT_OBJECT"})
            continue
        status = str(p.get("status") or "").upper()
        pid = p.get("position_id") or p.get("order_id")
        if status in ("OPEN", "PENDING_ENTRY") and not pid:
            issues.append({"type": "CORRUPT_TRANSACTION_RECORD", "file": "positions.json", "index": idx, "reason": "ACTIVE_POSITION_MISSING_ID"})
            continue
        if status == "OPEN" and (not p.get("symbol") or not p.get("direction")):
            issues.append({"type": "CORRUPT_TRANSACTION_RECORD", "file": "positions.json", "index": idx, "reason": "OPEN_POSITION_MISSING_SYMBOL_OR_DIRECTION"})
            continue
        if pid:
            position_ids.add(str(pid))

    can_recover = not issues

    for idx, o in enumerate(orders):
        if not isinstance(o, dict):
            issues.append({"type": "CORRUPT_TRANSACTION_RECORD", "file": "orders.json", "index": idx, "reason": "ORDER_NOT_OBJECT"})
            can_recover = False
            continue
        status = str(o.get("status") or "").upper()
        oid = o.get("order_id")
        if status in ("FILLED", "OPEN", "PENDING", "PLACED") and not oid:
            issues.append({"type": "CORRUPT_TRANSACTION_RECORD", "file": "orders.json", "index": idx, "reason": "ACTIVE_ORDER_MISSING_ORDER_ID"})
            can_recover = False
            continue
        if status in ("FILLED", "OPEN", "PENDING", "PLACED") and not o.get("symbol"):
            issues.append({"type": "CORRUPT_TRANSACTION_RECORD", "file": "orders.json", "index": idx, "reason": "ACTIVE_ORDER_MISSING_SYMBOL"})
            can_recover = False
            continue
        if oid and status in ("FILLED", "OPEN", "PENDING", "PLACED") and str(oid) not in position_ids:
            issues.append({"type": "ORDER_WITHOUT_POSITION", "order_id": str(oid), "symbol": str(o.get("symbol") or ""), "status": status})
            can_recover = False

    for p in positions:
        if isinstance(p, dict):
            pid = p.get("position_id") or p.get("order_id")
            if not pid:
                continue
            status = str(p.get("status") or "").upper()
            if status in ("OPEN", "PENDING_ENTRY") and str(pid) not in order_ids:
                issues.append({"type": "POSITION_WITHOUT_ORDER", "position_id": str(pid), "symbol": str(p.get("symbol") or ""), "status": status})
                can_recover = False

    for idx, o in enumerate(orders):
        if isinstance(o, dict) and bool(o.get("real_broker_order_path_called")):
            issues.append({"type": "UNSAFE_SAFETY_FLAGS", "file": "orders.json", "index": idx, "order_id": o.get("order_id"), "reason": "REAL_BROKER_ORDER_PATH_CALLED_TRUE"})
            can_recover = False
        if isinstance(o, dict) and bool(o.get("credentials_printed")):
            issues.append({"type": "UNSAFE_SAFETY_FLAGS", "file": "orders.json", "index": idx, "order_id": o.get("order_id"), "reason": "CREDENTIALS_PRINTED_TRUE"})
            can_recover = False

    for p in positions:
        if isinstance(p, dict) and bool(p.get("real_broker_order_path_called")):
            issues.append({"type": "UNSAFE_SAFETY_FLAGS", "file": "positions.json", "position_id": p.get("position_id") or p.get("order_id"), "reason": "REAL_BROKER_ORDER_PATH_CALLED_TRUE"})
            can_recover = False
        if isinstance(p, dict) and bool(p.get("credentials_printed")):
            issues.append({"type": "UNSAFE_SAFETY_FLAGS", "file": "positions.json", "position_id": p.get("position_id") or p.get("order_id"), "reason": "CREDENTIALS_PRINTED_TRUE"})
            can_recover = False

    open_by_key = {}
    for p in positions:
        if not isinstance(p, dict):
            continue
        if str(p.get("status") or "").upper() == "OPEN":
            symbol = str(p.get("symbol") or "").upper()
            direction = str(p.get("direction") or "").upper()
            key = f"{symbol}|{direction}"
            open_by_key.setdefault(key, []).append(str(p.get("position_id") or p.get("order_id") or ""))

    for key, ids in open_by_key.items():
        if len(ids) > 1:
            symbol, direction = key.split("|", 1)
            issues.append({"type": "DUPLICATE_POSITION", "symbol": symbol, "direction": direction, "position_ids": ids})
            can_recover = False

    blocker = issues[0]["type"] if issues else None
    return {"issues": issues, "blocker": blocker, "can_recover": can_recover}


def paper_transaction_status() -> dict:
    journal_state = _resolve_pending_journal()
    file_state = _detect_paper_transaction_issues()
    combined_issues = list(file_state["issues"])
    combined_blocker = file_state["blocker"]
    combined_can_recover = file_state["can_recover"]

    if journal_state["blocker"]:
        combined_issues.insert(0, {
            "type": journal_state["blocker"],
            "journal_status": journal_state["journal_status"],
            "detail": journal_state.get("detail"),
        })
        combined_blocker = journal_state["blocker"]
        combined_can_recover = journal_state["can_recover"]

    return {
        "issues": combined_issues,
        "blocker": combined_blocker,
        "can_recover": combined_can_recover,
        "journal_status": journal_state["journal_status"],
    }


def check_paper_entry_readiness() -> dict:
    status = paper_transaction_status()
    if status["issues"]:
        return {
            "ready": False,
            "blocker": status["blocker"],
            "issues": status["issues"],
            "can_recover": status["can_recover"],
            "journal_status": status["journal_status"],
        }
    return {"ready": True, "blocker": None, "issues": [], "can_recover": True, "journal_status": status["journal_status"]}


def _transaction_payload_matches_candidate(
    order: dict[str, Any],
    position: dict[str, Any],
    candidate: dict[str, Any],
    *,
    candidate_id: str,
    quantity: int,
) -> bool:
    if not isinstance(order, dict) or not isinstance(position, dict):
        return False
    order_id = str(order.get("order_id") or "")
    if (
        not order_id
        or str(position.get("position_id") or "") != order_id
        or str(position.get("order_id") or "") != order_id
        or str(order.get("candidate_id") or "") != candidate_id
        or str(position.get("candidate_id") or "") != candidate_id
        or str(order.get("mode") or "").upper() != "PAPER"
        or str(position.get("mode") or "").upper() != "PAPER"
        or str(order.get("status") or "").upper() != "FILLED"
        or str(position.get("status") or "").upper() != "OPEN"
        or int(_safe_float(order.get("quantity"), 0)) != quantity
        or int(_safe_float(position.get("quantity"), 0)) != quantity
    ):
        return False
    for key in ("symbol", "direction", "strategy"):
        expected = str(candidate.get(key) or "").upper().strip()
        if (
            str(order.get(key) or "").upper().strip() != expected
            or str(position.get(key) or "").upper().strip() != expected
        ):
            return False
    for key in ("stop_loss", "target"):
        expected = _safe_float(candidate.get(key), None)
        order_value = _safe_float(order.get(key), None)
        position_value = _safe_float(position.get(key), None)
        if (
            expected is None
            or order_value is None
            or position_value is None
            or not math.isclose(order_value, expected, rel_tol=0.0, abs_tol=1e-9)
            or not math.isclose(position_value, expected, rel_tol=0.0, abs_tol=1e-9)
        ):
            return False
    order_entry = _safe_float(order.get("entry_price"), None)
    position_entry = _safe_float(position.get("entry_price"), None)
    if (
        order_entry is None
        or order_entry <= 0
        or position_entry is None
        or not math.isclose(order_entry, position_entry, rel_tol=0.0, abs_tol=1e-9)
        or bool(order.get("real_broker_order_path_called"))
        or bool(position.get("real_broker_order_path_called"))
        or bool(order.get("credentials_printed"))
        or bool(position.get("credentials_printed"))
    ):
        return False
    return True


def _write_paper_transactional(order: dict, position: dict, orders_list: list, positions_list: list, candidate: dict, risk: dict) -> dict:
    if not _ENTRY_LOCK_HELD.get():
        return {
            "blocked": True,
            "status": "PAPER_ENTRY_BOUNDARY_BLOCKED",
            "entry_rejected_reason": "ENTRY_LOCK_NOT_HELD",
            "real_broker_order_path_called": False,
            "credentials_printed": False,
        }
    txn_id = "TXN-" + uuid4().hex[:12].upper()
    symbol = str(candidate.get("symbol") or "").upper()
    direction = str(candidate.get("direction") or "").upper()
    oid = order["order_id"]
    pid = position["position_id"]

    # Final point-of-commit authorization.  This deliberately repeats every
    # volatile gate after in-memory order construction and immediately before
    # the first durable write (the PENDING transaction reservation).
    commit_decision = _sovereign_entry_decision(candidate)
    if not commit_decision.ok:
        return {
            "blocked": True,
            "mode": "PAPER",
            "symbol": symbol,
            "status": "PAPER_ENTRY_BOUNDARY_BLOCKED",
            "entry_rejected_reason": commit_decision.reason,
            "real_broker_order_path_called": False,
            "credentials_printed": False,
        }
    candidate_id = str(commit_decision.candidate_id or "")
    authoritative_risk = commit_decision.authoritative_risk
    quantity = int(_safe_float(authoritative_risk.get("quantity"), 0))
    if (
        str(order.get("candidate_id") or "") != candidate_id
        or str(position.get("candidate_id") or "") != candidate_id
        or int(_safe_float(order.get("quantity"), 0)) != quantity
        or int(_safe_float(position.get("quantity"), 0)) != quantity
    ):
        return {
            "blocked": True,
            "mode": "PAPER",
            "symbol": symbol,
            "status": "PAPER_ENTRY_BOUNDARY_BLOCKED",
            "entry_rejected_reason": "AUTHORITATIVE_DECISION_CHANGED_BEFORE_COMMIT",
            "real_broker_order_path_called": False,
            "credentials_printed": False,
        }
    final_post_fill = _post_fill_safety_check(
        candidate,
        authoritative_risk,
        quantity,
        _safe_float(order.get("entry_price")),
        order,
    )
    if not final_post_fill.get("ok"):
        return {
            "blocked": True,
            "mode": "PAPER",
            "symbol": symbol,
            "status": "PAPER_ENTRY_BOUNDARY_BLOCKED",
            "entry_rejected_reason": final_post_fill.get("reason") or "FINAL_POST_FILL_SAFETY_FAILED",
            "real_broker_order_path_called": False,
            "credentials_printed": False,
        }
    for record in (order, position):
        record["risk_per_share"] = final_post_fill.get("actual_risk_per_share")
        record["max_expected_loss"] = final_post_fill.get("actual_expected_loss")
        record["expected_loss"] = final_post_fill.get("actual_expected_loss")
        record["actual_notional"] = final_post_fill.get("actual_notional")
        record["total_exposure_after"] = final_post_fill.get("total_exposure_after")
        record["actual_risk_per_share"] = final_post_fill.get("actual_risk_per_share")
        record["actual_expected_loss"] = final_post_fill.get("actual_expected_loss")
        record["actual_rr"] = final_post_fill.get("actual_rr")
        record["entry_boundary_status"] = commit_decision.reason
        record["entry_boundary_evidence"] = dict(commit_decision.evidence)
        record["transaction_id"] = txn_id

    if not _transaction_payload_matches_candidate(
        order,
        position,
        candidate,
        candidate_id=candidate_id,
        quantity=quantity,
    ):
        return {
            "blocked": True,
            "mode": "PAPER",
            "symbol": symbol,
            "status": "PAPER_ENTRY_BOUNDARY_BLOCKED",
            "entry_rejected_reason": "PAPER_TRANSACTION_PAYLOAD_MISMATCH",
            "real_broker_order_path_called": False,
            "credentials_printed": False,
        }

    current_orders = read_json("orders.json", None)
    current_positions = read_json("positions.json", None)
    if (
        not isinstance(current_orders, list)
        or not isinstance(current_positions, list)
        or len(orders_list) != len(current_orders) + 1
        or len(positions_list) != len(current_positions) + 1
        or orders_list[:-1] != current_orders
        or positions_list[:-1] != current_positions
        or orders_list[-1] is not order
        or positions_list[-1] is not position
    ):
        return {
            "blocked": True,
            "mode": "PAPER",
            "symbol": symbol,
            "status": "PAPER_ENTRY_BOUNDARY_BLOCKED",
            "entry_rejected_reason": "PAPER_TRANSACTION_PAYLOAD_NOT_CANONICAL",
            "real_broker_order_path_called": False,
            "credentials_printed": False,
        }

    _create_txn_record(txn_id, oid, pid, symbol, direction, candidate_id)

    try:
        write_json("orders.json", orders_list)
        write_json("positions.json", positions_list)

        orders_verify = read_json("orders.json", []) or []
        positions_verify = read_json("positions.json", []) or []
        if not isinstance(orders_verify, list):
            orders_verify = []
        if not isinstance(positions_verify, list):
            positions_verify = []

        order_found = any(isinstance(o, dict) and o.get("order_id") == oid for o in orders_verify)
        position_found = any(isinstance(p, dict) and (p.get("position_id") == pid or p.get("order_id") == pid) for p in positions_verify)

        if not order_found or not position_found:
            _update_journal_status(txn_id, "FAILED", failure_reason=f"VERIFY_MISSING_ORDER={not order_found}_POSITION={not position_found}")
            return {"blocked": True, "status": "PAPER_ENTRY_TRANSACTION_FAILED", "entry_rejected_reason": "PAPER_TRANSACTION_VERIFY_FAILED", "real_broker_order_path_called": False, "credentials_printed": False}

        for rec in orders_verify:
            if isinstance(rec, dict) and bool(rec.get("real_broker_order_path_called")):
                _update_journal_status(txn_id, "FAILED", failure_reason="order contains real_broker_order_path_called=true after write")
                return {"blocked": True, "status": "PAPER_ENTRY_TRANSACTION_FAILED", "entry_rejected_reason": "PAPER_TRANSACTION_SAFETY_FAILED", "real_broker_order_path_called": True, "credentials_printed": False}
            if isinstance(rec, dict) and bool(rec.get("credentials_printed")):
                _update_journal_status(txn_id, "FAILED", failure_reason="order contains credentials_printed=true after write")
                return {"blocked": True, "status": "PAPER_ENTRY_TRANSACTION_FAILED", "entry_rejected_reason": "PAPER_TRANSACTION_SAFETY_FAILED", "real_broker_order_path_called": False, "credentials_printed": True}

        for rec in positions_verify:
            if isinstance(rec, dict) and bool(rec.get("real_broker_order_path_called")):
                _update_journal_status(txn_id, "FAILED", failure_reason="position contains real_broker_order_path_called=true after write")
                return {"blocked": True, "status": "PAPER_ENTRY_TRANSACTION_FAILED", "entry_rejected_reason": "PAPER_TRANSACTION_SAFETY_FAILED", "real_broker_order_path_called": True, "credentials_printed": False}
            if isinstance(rec, dict) and bool(rec.get("credentials_printed")):
                _update_journal_status(txn_id, "FAILED", failure_reason="position contains credentials_printed=true after write")
                return {"blocked": True, "status": "PAPER_ENTRY_TRANSACTION_FAILED", "entry_rejected_reason": "PAPER_TRANSACTION_SAFETY_FAILED", "real_broker_order_path_called": False, "credentials_printed": True}

        _update_journal_status(txn_id, "COMMITTED")
        return {"ok": True, "transaction_id": txn_id}

    except Exception as exc:
        _update_journal_status(txn_id, "FAILED", failure_reason=str(exc)[:240])
        return {"blocked": True, "status": "PAPER_ENTRY_TRANSACTION_FAILED", "entry_rejected_reason": f"PAPER_TRANSACTION_WRITE_FAILED", "real_broker_order_path_called": False, "credentials_printed": False}


def _place_order_locked(candidate, risk):
    if not _ENTRY_LOCK_HELD.get():
        return {
            "blocked": True,
            "mode": "PAPER",
            "symbol": candidate.get("symbol"),
            "status": "PAPER_ENTRY_BOUNDARY_BLOCKED",
            "entry_rejected_reason": "ENTRY_LOCK_NOT_HELD",
            "real_broker_order_path_called": False,
            "credentials_printed": False,
        }
    transaction_inputs = _strict_transaction_inputs()
    if not transaction_inputs.get("ok"):
        return {
            "blocked": True,
            "mode": "PAPER",
            "symbol": candidate.get("symbol"),
            "status": "PAPER_ENTRY_BOUNDARY_BLOCKED",
            "entry_rejected_reason": str(transaction_inputs.get("status")),
            "real_broker_order_path_called": False,
            "credentials_printed": False,
        }
    mode = _strict_mode_status()
    if not mode.get("ok"):
        return {
            "blocked": True,
            "mode": "PAPER",
            "symbol": candidate.get("symbol"),
            "status": "PAPER_ENTRY_BOUNDARY_BLOCKED",
            "entry_rejected_reason": str(mode.get("status")),
            "real_broker_order_path_called": False,
            "credentials_printed": False,
        }
    kill = _strict_kill_switch_status()
    if not isinstance(kill, dict) or not kill.get("ok"):
        return {
            "blocked": True,
            "mode": "PAPER",
            "symbol": candidate.get("symbol"),
            "status": "PAPER_ENTRY_BOUNDARY_BLOCKED",
            "entry_rejected_reason": str(
                kill.get("status") if isinstance(kill, dict) else "KILL_SWITCH_STATE_UNKNOWN"
            ),
            "real_broker_order_path_called": False,
            "credentials_printed": False,
        }
    candidate_id, identity_error = _candidate_identity(candidate)
    if identity_error:
        return {
            "blocked": True,
            "mode": "PAPER",
            "symbol": candidate.get("symbol"),
            "status": "PAPER_ENTRY_BOUNDARY_BLOCKED",
            "entry_rejected_reason": identity_error,
            "real_broker_order_path_called": False,
            "credentials_printed": False,
        }
    shape = _candidate_shape_status(candidate)
    if not shape.get("ok"):
        return {
            "blocked": True,
            "mode": "PAPER",
            "symbol": candidate.get("symbol"),
            "status": "PAPER_ENTRY_BOUNDARY_BLOCKED",
            "entry_rejected_reason": str(shape.get("status")),
            "real_broker_order_path_called": False,
            "credentials_printed": False,
        }
    reservation = _candidate_reservation_status(str(candidate_id))
    if not reservation.get("ok"):
        return {
            "blocked": True,
            "mode": "PAPER",
            "symbol": candidate.get("symbol"),
            "status": "PAPER_ENTRY_BOUNDARY_BLOCKED",
            "entry_rejected_reason": str(reservation.get("status")),
            "real_broker_order_path_called": False,
            "credentials_printed": False,
        }
    initial_monitor = entry_blocker()
    if not isinstance(initial_monitor, dict) or not initial_monitor.get("ok"):
        reason = (
            str(initial_monitor.get("reason") or "FAST_MONITOR_NOT_READY")
            if isinstance(initial_monitor, dict)
            else "FAST_MONITOR_EVIDENCE_UNKNOWN"
        )
        return {
            "blocked": True,
            "mode": "PAPER",
            "symbol": candidate.get("symbol"),
            "status": "PAPER_ENTRY_BOUNDARY_BLOCKED",
            "entry_rejected_reason": reason,
            "real_broker_order_path_called": False,
            "credentials_printed": False,
        }
    decision = _sovereign_entry_decision(candidate)
    if not decision.ok:
        row = {
            "mode": "PAPER",
            "symbol": candidate.get("symbol"),
            "status": "PAPER_ENTRY_BOUNDARY_BLOCKED",
            "entry_preflight_status": "REJECTED",
            "entry_rejected_reason": decision.reason,
            "real_broker_order_path_called": False,
            "credentials_printed": False,
        }
        try:
            audit("PAPER_ORDER_ENTRY_BOUNDARY_REJECTED", row)
        except Exception:
            row["audit_recorded"] = False
        return {"blocked": True, **row}

    risk = decision.authoritative_risk
    preflight = _entry_preflight(candidate, risk)
    if not preflight.get("ok"):
        row = {
            "mode": "PAPER",
            "symbol": candidate.get("symbol"),
            "status": "REJECTED",
            "entry_preflight_status": "REJECTED",
            "entry_rejected_reason": preflight.get("reason"),
            "real_broker_order_path_called": False,
            "credentials_printed": False,
        }
        try:
            audit("PAPER_ORDER_ENTRY_PREFLIGHT_REJECTED", row)
        except Exception:
            row["audit_recorded"] = False
        return {"blocked": True, **row}

    symbol = str(candidate.get("symbol") or "").upper()
    direction = str(candidate.get("direction") or "").upper()
    positions = read_json("positions.json", []) or []
    for p in positions:
        if isinstance(p, dict) and str(p.get("status") or "").upper() == "OPEN" and str(p.get("symbol") or "").upper() == symbol and str(p.get("direction") or "").upper() == direction:
            return {
                "blocked": True,
                "mode": "PAPER",
                "symbol": candidate.get("symbol"),
                "status": "PAPER_ENTRY_BLOCKED",
                "entry_rejected_reason": f"DUPLICATE_OPEN_POSITION_{symbol}_{direction}",
                "real_broker_order_path_called": False,
                "credentials_printed": False,
            }

    order_id = "PAPER-" + uuid4().hex[:10].upper()
    now = datetime.now(timezone.utc).isoformat()

    fill_result = _simulated_entry_fill(candidate)
    simulated_entry = fill_result["simulated_fill_price"]
    quantity = int(_safe_float(risk.get("quantity"), 0))
    if simulated_entry is None:
        simulated_entry = _safe_float(candidate.get("entry_price"))
    post_fill = _post_fill_safety_check(candidate, risk, quantity, simulated_entry, fill_result)
    if not post_fill.get("ok"):
        return {
            "blocked": True,
            "approved": False,
            "mode": "PAPER",
            "symbol": candidate.get("symbol"),
            "status": "REJECTED",
            "reason": post_fill.get("reason"),
            "entry_rejected_reason": post_fill.get("reason"),
            "condition_detail": post_fill.get("condition_detail"),
            "real_broker_order_path_called": False,
            "credentials_printed": False,
            **fill_result,
            **{k: v for k, v in post_fill.items() if k != "ok"},
        }

    order = {
        "order_id": order_id,
        "candidate_id": decision.candidate_id,
        "created_at": now,
        "mode": "PAPER",
        "symbol": candidate["symbol"],
        "direction": candidate["direction"],
        "entry_price": simulated_entry,
        "stop_loss": candidate["stop_loss"],
        "target": candidate["target"],
        "quantity": quantity,
        "strategy": candidate["strategy"],
        "risk_per_share": post_fill.get("actual_risk_per_share"),
        "max_expected_loss": post_fill.get("actual_expected_loss"),
        "expected_loss": post_fill.get("actual_expected_loss"),
        "quantity_source": "RISK_ENGINE",
        "entry_preflight_status": "PASS",
        "entry_rejected_reason": None,
        "real_broker_order_path_called": False,
        "credentials_printed": False,
        "status": "FILLED",
        "fill_model_version": fill_result.get("fill_model_version"),
        "intended_entry": fill_result.get("intended_entry"),
        "simulated_fill_price": simulated_entry,
        "entry_slippage_bps": fill_result.get("entry_slippage_bps", 0.0),
        "entry_slippage_pct": fill_result.get("entry_slippage_pct", 0.0),
        "entry_slippage_abs": fill_result.get("entry_slippage_abs", 0.0),
        "slippage_reason": fill_result.get("slippage_reason"),
        "fill_quality": fill_result.get("fill_quality"),
        "quoted_ask": fill_result.get("quoted_ask"),
        "quoted_bid": fill_result.get("quoted_bid"),
        "spread_pct": fill_result.get("spread_pct"),
        "spread_abs": fill_result.get("spread_abs"),
        "post_fill_safety_status": post_fill.get("post_fill_safety_status"),
        "actual_notional": post_fill.get("actual_notional"),
        "total_exposure_after": post_fill.get("total_exposure_after"),
        "actual_risk_per_share": post_fill.get("actual_risk_per_share"),
        "actual_expected_loss": post_fill.get("actual_expected_loss"),
        "actual_rr": post_fill.get("actual_rr"),
        "entry_boundary_status": decision.reason,
        "entry_boundary_evidence": dict(decision.evidence),
    }

    position = dict(order)
    position["position_id"] = order_id
    position["opened_at"] = now
    position["status"] = "OPEN"
    position["exit_price"] = None
    position["exit_reason"] = None
    position["pnl"] = 0
    position["stop_loss_enforced"] = False
    position["last_sl_check_at"] = None
    position["last_sl_check_source"] = None
    position["exit_trigger_price"] = None
    position["exit_fill_price"] = None
    position["slippage_from_stop"] = 0.0
    position["slippage_breach"] = False
    position["emergency_exit_triggered"] = False

    try:
        from app.execution_quality import execution_quality_snapshot
        _eq_snapshot = execution_quality_snapshot(order=order, position=position, candidate=candidate)
        order["execution_quality_audit"] = _eq_snapshot
        position["execution_quality_audit"] = _eq_snapshot
    except Exception:
        order.setdefault("execution_quality_audit_error", "snapshot_failed_on_entry")
        position.setdefault("execution_quality_audit_error", "snapshot_failed_on_entry")

    try:
        from app.canonical_execution_store import canonical_store_for_mutation

        canonical_store = canonical_store_for_mutation()
    except Exception:
        return {
            "blocked": True,
            "mode": "PAPER",
            "symbol": candidate.get("symbol"),
            "status": "CANONICAL_STORE_STATUS_UNKNOWN",
            "entry_rejected_reason": "CANONICAL_STORE_STATUS_UNKNOWN",
            "real_broker_order_path_called": False,
            "credentials_printed": False,
        }

    if canonical_store is not None:
        try:
            txn_result = canonical_store.commit_entry(
                order,
                position,
                idempotency_key=f"ENTRY:{decision.candidate_id}",
            )
            canonical_store.project_json_compatibility()
            txn_result = {"ok": True, "transaction_id": txn_result.get("order_id")}
        except Exception:
            return {
                "blocked": True,
                "mode": "PAPER",
                "symbol": candidate.get("symbol"),
                "status": "CANONICAL_ENTRY_TRANSACTION_FAILED",
                "entry_rejected_reason": "CANONICAL_ENTRY_TRANSACTION_FAILED",
                "real_broker_order_path_called": False,
                "credentials_printed": False,
            }
    else:
        orders_list = read_json("orders.json", [])
        positions_list = read_json("positions.json", [])
        orders_list.append(order)
        positions_list.append(position)
        txn_result = _write_paper_transactional(order, position, orders_list, positions_list, candidate, risk)
    if not txn_result.get("ok"):
        return txn_result

    # Phase-1 shadow integration: this runs only after the canonical JSON
    # order/position transaction is committed and verified.  It is opt-in,
    # non-blocking, and no production reader consults the SQLite mirror.
    if canonical_store is None:
        try:
            from app.execution_store import shadow_record_entry

            shadow_record_entry(
                order,
                position,
                txn_result.get("transaction_id"),
            )
        except Exception:
            pass

    if canonical_store is not None:
        order["post_commit_audit_status"] = "RECORDED_CANONICAL"
        return order
    try:
        trade("PAPER_ORDER_FILLED", order)
        audit("PAPER_POSITION_OPENED", position)
        order["post_commit_audit_status"] = "RECORDED"
    except Exception:
        order["post_commit_audit_status"] = "FAILED_NON_BLOCKING"
    return order


def place_order(candidate, risk):
    """Serialize duplicate detection and the order/position transaction."""
    try:
        from app.canonical_execution_store import canonical_store_for_mutation

        canonical_store_for_mutation()
    except Exception:
        return {
            "blocked": True, "mode": "PAPER", "symbol": candidate.get("symbol") if isinstance(candidate, dict) else None,
            "status": "CANONICAL_STORE_STATUS_UNKNOWN", "entry_rejected_reason": "CANONICAL_STORE_STATUS_UNKNOWN",
            "real_broker_order_path_called": False, "credentials_printed": False,
        }
    if not isinstance(candidate, dict):
        return {
            "blocked": True,
            "mode": "PAPER",
            "symbol": None,
            "status": "PAPER_ENTRY_BOUNDARY_BLOCKED",
            "entry_rejected_reason": "CANDIDATE_UNKNOWN_SHAPE",
            "real_broker_order_path_called": False,
            "credentials_printed": False,
        }
    try:
        candidate = copy.deepcopy(candidate)
    except Exception as exc:
        return {
            "blocked": True,
            "mode": "PAPER",
            "symbol": candidate.get("symbol"),
            "status": "PAPER_ENTRY_BOUNDARY_BLOCKED",
            "entry_rejected_reason": f"CANDIDATE_SNAPSHOT_FAILED:{type(exc).__name__}",
            "real_broker_order_path_called": False,
            "credentials_printed": False,
        }
    try:
        state_root = storage.get_state_root()
        storage.assert_state_write_allowed(state_root)
        state_root.mkdir(parents=True, exist_ok=True)
        lock_dir = state_root / ".locks"
        storage.assert_state_write_allowed(lock_dir)
        lock_dir.mkdir(parents=True, exist_ok=True)
        lock_path = lock_dir / "paper-entry-transaction.lock"
    except Exception as exc:
        return {
            "blocked": True,
            "mode": "PAPER",
            "symbol": candidate.get("symbol"),
            "status": "PAPER_ENTRY_BOUNDARY_BLOCKED",
            "entry_rejected_reason": f"ENTRY_LOCK_UNAVAILABLE:{type(exc).__name__}",
            "real_broker_order_path_called": False,
            "credentials_printed": False,
        }
    try:
        with lock_path.open("a+") as lock:
            try:
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return {
                    "blocked": True,
                    "mode": "PAPER",
                    "symbol": candidate.get("symbol"),
                    "status": "PAPER_ENTRY_BLOCKED",
                    "entry_rejected_reason": "CONCURRENT_ENTRY_CAPACITY_RESERVATION",
                    "real_broker_order_path_called": False,
                    "credentials_printed": False,
                }
            try:
                token = _ENTRY_LOCK_HELD.set(True)
                try:
                    return _place_order_locked(candidate, risk)
                finally:
                    _ENTRY_LOCK_HELD.reset(token)
            finally:
                fcntl.flock(lock.fileno(), fcntl.LOCK_UN)
    except OSError as exc:
        return {
            "blocked": True,
            "mode": "PAPER",
            "symbol": candidate.get("symbol"),
            "status": "PAPER_ENTRY_BOUNDARY_BLOCKED",
            "entry_rejected_reason": f"ENTRY_LOCK_UNAVAILABLE:{type(exc).__name__}",
            "real_broker_order_path_called": False,
            "credentials_printed": False,
        }
