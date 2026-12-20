import os
from typing import Any

from app.storage import read_json, write_json, append_json
from app.journal import trade, audit
from app.pnl_charges import apply_charges_to_pnl, CHARGES_MODEL_VERSION
from app.symbol_ltp_freshness import evaluate_symbol_ltp_freshness
from app.candle_evidence import candle_evidence, candle_exit_eligibility
from app.position_transition_owner import position_transition_lock, validate_normal_exit_quote_evidence
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

try:
    from app.open_position_tick_feed import active_tick_context as _active_tick_context
except ImportError:
    _active_tick_context = None

try:
    from app.open_position_fresh_data import active_rest_fallback_context as _active_rest_fallback_context
except ImportError:
    _active_rest_fallback_context = None

try:
    from app.position_lifecycle import lifecycle_diagnostics as _lifecycle_diagnostics
    _HAS_LIFECYCLE = True
except ImportError:
    _HAS_LIFECYCLE = False
    _lifecycle_diagnostics = None

IST = ZoneInfo("Asia/Kolkata")


def _time_exit_due(position):
    raw = position.get("time_exit_at")
    if not raw:
        return False
    try:
        exit_at = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        return datetime.now(timezone.utc) >= exit_at
    except Exception:
        return False


def _timestamp_ist_date(value: Any) -> str | None:
    if value in {None, ""}:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=IST)
    return parsed.astimezone(IST).date().isoformat()


def _safe_float(value, default=0.0):
    try:
        if value in {None, ""}:
            return default
        return float(value)
    except Exception:
        return default


def _paper_stop_slippage_buffer_rupees() -> float:
    try:
        return max(0.0, float(os.getenv("PAPER_MAX_STOP_SLIPPAGE_RUPEES", "0") or 0))
    except Exception:
        return 0.0


def _paper_slippage_multiplier() -> float:
    try:
        return max(1.0, float(os.getenv("PAPER_MAX_SLIPPAGE_MULTIPLIER", "1.25") or 1.25))
    except Exception:
        return 1.25


def _paper_slippage_abs() -> float:
    try:
        return max(0.0, float(os.getenv("PAPER_MAX_SLIPPAGE_ABS", "200") or 200))
    except Exception:
        return 200.0


def _planned_sl_loss(position) -> float:
    return round(abs(_safe_float(position.get("entry_price")) - _safe_float(position.get("stop_loss"))) * max(1, int(_safe_float(position.get("quantity"), 1))), 2)


def _pnl(direction, entry, exit_price, qty):
    if direction == "BUY":
        return round((exit_price - entry) * qty, 2)
    return round((entry - exit_price) * qty, 2)


def _latest_candle(symbol: str) -> dict:
    cache = read_json("dhan_candle_cache.json", {}) or {}
    row = cache.get(str(symbol).upper()) if isinstance(cache, dict) else None
    candles = row.get("candles") if isinstance(row, dict) else None
    if isinstance(candles, list) and candles:
        return candles[-1] if isinstance(candles[-1], dict) else {}
    return {}


def _latest_ltp_prices() -> dict:
    cache = read_json("dhan_ltp_cache.json", {}) or {}
    return cache.get("prices", {}) if isinstance(cache, dict) and isinstance(cache.get("prices"), dict) else {}


_PRICE_FRESHNESS_TTL_SECONDS = 180.0


def _parse_utc_dt(value):
    if value in {None, ""}:
        return None
    text = str(value).strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except Exception:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _same_ist_trading_day(parsed: datetime | None) -> bool:
    if parsed is None:
        return False
    return parsed.astimezone(IST).date() == datetime.now(IST).date()


def _timestamp_age_seconds(ts) -> float | None:
    parsed = _parse_utc_dt(ts)
    if parsed is None:
        return None
    return max(0.0, round((datetime.now(timezone.utc) - parsed).total_seconds(), 3))


def _timestamp_fresh(ts, *, ttl_seconds: float = _PRICE_FRESHNESS_TTL_SECONDS, allow_unknown: bool = False) -> bool:
    parsed = _parse_utc_dt(ts)
    if parsed is None:
        return bool(allow_unknown)
    if not _same_ist_trading_day(parsed):
        return False
    age = (datetime.now(timezone.utc) - parsed).total_seconds()
    return -30 <= age <= float(ttl_seconds)


def _latest_ltp_context(symbol: str, prices: dict | None) -> dict:
    normalized = str(symbol or "").upper()
    cache = read_json("dhan_ltp_cache.json", {}) or {}
    freshness = evaluate_symbol_ltp_freshness(
        normalized,
        cache if isinstance(cache, dict) else {},
        price_overrides=prices if isinstance(prices, dict) else None,
        ttl_seconds=_PRICE_FRESHNESS_TTL_SECONDS,
    )
    return {
        "price": freshness.get("price"),
        "fresh": bool(freshness.get("fresh")),
        "source": freshness.get("reason") if not freshness.get("fresh") else "LTP",
        "timestamp": freshness.get("timestamp"),
        "age_seconds": freshness.get("age_seconds"),
        "global_timestamp": freshness.get("global_timestamp"),
        "freshness_reason": freshness.get("reason"),
    }


def _active_position_tick_context(symbol: str) -> dict:
    if _active_tick_context is None:
        return {"price": None, "fresh": False, "source": "ACTIVE_TICK_UNAVAILABLE", "timestamp": None}
    try:
        return _active_tick_context(symbol)
    except Exception as exc:
        return {
        "price": None,
            "fresh": False,
            "source": "ACTIVE_TICK_ERROR",
            "timestamp": None,
            "diagnostic": str(exc)[:160],
        }


def _active_position_rest_fallback_context(symbol: str) -> dict:
    if _active_rest_fallback_context is None:
        return {"price": None, "fresh": False, "source": "ACTIVE_REST_FALLBACK_UNAVAILABLE", "timestamp": None}
    try:
        return _active_rest_fallback_context(symbol)
    except Exception as exc:
        return {
            "price": None,
            "fresh": False,
            "source": "ACTIVE_REST_FALLBACK_ERROR",
            "timestamp": None,
            "diagnostic": str(exc)[:160],
        }


def _exit_quote_dict(value: Any) -> dict:
    if isinstance(value, dict):
        return value
    as_dict = getattr(value, "as_dict", None)
    if callable(as_dict):
        try:
            return as_dict()
        except Exception:
            return {}
    return {}


_EXIT_QUOTE_FIELD_MAP = {
    "source": "exit_quote_source",
    "provider": "exit_quote_provider",
    "evidence_type": "exit_quote_evidence_type",
    "event_timestamp": "exit_quote_event_timestamp",
    "received_timestamp": "exit_quote_received_timestamp",
    "fetched_timestamp": "exit_quote_fetched_timestamp",
    "age": "exit_quote_age",
    "trading_date": "exit_quote_trading_date",
    "freshness": "exit_quote_freshness",
    "provider_health_state": "exit_quote_provider_health_state",
    "router_selection_reason": "exit_quote_router_selection_reason",
    "disagreement_status": "exit_quote_disagreement_status",
    "use_allowed_for_normal_exit": "exit_quote_use_allowed_for_normal_exit",
    "use_allowed_for_emergency_exit": "exit_quote_use_allowed_for_emergency_exit",
    "rejection_reason": "exit_quote_rejection_reason",
    "reason": "exit_quote_reason",
    "evidence_id": "exit_quote_evidence_id",
    "quote_generation": "exit_quote_generation",
    "selected_provider_role": "exit_quote_selected_provider_role",
    "event_timestamp_source": "exit_quote_event_timestamp_source",
    "event_timestamp_ambiguous": "exit_quote_event_timestamp_ambiguous",
    "observed_price": "exit_quote_observed_price",
    "paper_fill_price": "exit_quote_paper_fill_price",
    "paper_fill_rule": "exit_quote_paper_fill_rule",
}


def _apply_exit_quote_fields(target: dict, quote_data: dict | None) -> None:
    if not isinstance(target, dict) or not isinstance(quote_data, dict):
        return
    for src, dst in _EXIT_QUOTE_FIELD_MAP.items():
        if src in quote_data:
            target[dst] = quote_data.get(src)
    target["exit_quote"] = quote_data


def _canonical_exit_quote_evidence(
    *,
    request_id: str,
    price: Any,
    source: str,
    event_timestamp: Any,
    quote_data: dict | None = None,
) -> dict:
    quote = dict(quote_data or {})
    if not quote:
        return {}
    quote["observed_price"] = quote.get("observed_price", quote.get("price"))
    quote["price"] = price
    quote["paper_fill_price"] = price
    quote["paper_fill_rule"] = "DETERMINISTIC_PAPER_STOP_TARGET_OR_ACCEPTED_MARKET_FILL"
    quote["source"] = quote.get("source") or source
    # Event and receive timestamps are provider evidence.  Never substitute a
    # position-update or close timestamp for either field.
    quote["event_timestamp"] = quote.get("event_timestamp")
    quote["received_timestamp"] = quote.get("received_timestamp")
    quote["evidence_id"] = quote.get("evidence_id")
    quote["quote_generation"] = quote.get("quote_generation") or quote.get("evidence_id")
    return quote


def _normal_exit_quote_allowed(
    quote_data: dict | None,
    *,
    symbol: str | None = None,
    opened_at: Any = None,
) -> bool:
    return bool(
        validate_normal_exit_quote_evidence(
            quote_data,
            symbol=symbol,
            opened_at=opened_at,
        ).get("ok")
    )


def _select_sl_target_price(
    symbol: str,
    prices: dict | None,
    position: dict | None = None,
    exit_quote: Any | None = None,
) -> tuple[float | None, str, dict, dict, dict, dict]:
    if exit_quote is not None:
        quote = _exit_quote_dict(exit_quote)
        price = _safe_float(quote.get("price"), None) if quote.get("price") is not None else None
        quote_ctx = {
            "price": price,
            "fresh": bool(quote.get("freshness")),
            "source": quote.get("source") or "ROUTER_EXIT_QUOTE",
            "timestamp": quote.get("event_timestamp"),
            "age_seconds": quote.get("age"),
            "freshness_reason": quote.get("reason"),
            "exit_quote": quote,
        }
        if quote.get("use_allowed_for_normal_exit") and price is not None:
            source = "LTP" if str(quote_ctx["source"]).lower() in {"dhan", "dhan_cache", "cache"} else f"ROUTER_EXIT_QUOTE:{quote_ctx['source']}"
            return price, source, {}, {}, quote_ctx, {}
        return None, "ROUTER_EXIT_QUOTE_UNUSABLE", {}, {}, quote_ctx, {}
    active_ctx = _active_position_tick_context(symbol)
    rest_ctx = _active_position_rest_fallback_context(symbol)
    ltp_ctx = _latest_ltp_context(symbol, prices)
    candle_ctx = _latest_candle_context(symbol, position=position)
    return None, "TYPED_EXIT_QUOTE_REQUIRED", active_ctx, rest_ctx, ltp_ctx, candle_ctx


def _latest_candle_context(symbol: str, position: dict | None = None) -> dict:
    normalized = str(symbol or "").upper()
    cache = read_json("dhan_candle_cache.json", {}) or {}
    row = None
    if isinstance(cache, dict):
        if isinstance(cache.get("candles"), dict):
            row = cache.get("candles", {}).get(normalized)
        if row is None:
            row = cache.get(normalized)

    candles = None
    if isinstance(row, dict):
        candles = row.get("candles")
    elif isinstance(row, list):
        candles = row

    candle = candles[-1] if isinstance(candles, list) and candles and isinstance(candles[-1], dict) else {}
    evidence = candle_evidence(
        candle,
        row if isinstance(row, dict) else {},
        source=(row or {}).get("source") if isinstance(row, dict) else None,
        interval=(row or {}).get("interval") if isinstance(row, dict) else None,
    )
    event_time = evidence.event_time
    event_timestamp = event_time.isoformat() if event_time else None
    # A completed bar is fresh relative to its interval end, while its
    # exchange event_time remains the immutable bar-start evidence.
    freshness_timestamp = evidence.bar_end_time.isoformat() if evidence.bar_end_time else event_timestamp
    fresh = bool(candle) and _timestamp_fresh(freshness_timestamp, allow_unknown=False)
    exit_eligible = False
    exit_reason = evidence.freshness_reason
    if position is not None:
        exit_eligible, exit_reason = candle_exit_eligibility(
            evidence,
            position.get("opened_at") or position.get("entry_time"),
        )
        if exit_eligible and not fresh:
            exit_eligible = False
            exit_reason = "STALE_EVENT_TIME"
    return {
        "candle": candle,
        "fresh": fresh,
        "exit_eligible": exit_eligible,
        "freshness_reason": exit_reason,
        "source": "CANDLE",
        "timestamp": event_timestamp,
        "event_time": event_timestamp,
        "received_at": evidence.received_at.isoformat() if evidence.received_at else None,
        "trading_date": evidence.trading_date,
        "interval": evidence.interval,
        "completed_bar": evidence.completed_bar,
        "bar_end_time": evidence.bar_end_time.isoformat() if evidence.bar_end_time else None,
        "high": _candle_value(candle, "high") if candle else None,
        "low": _candle_value(candle, "low") if candle else None,
        "close": _candle_value(candle, "close") if candle else None,
    }


def _candle_value(candle: dict, key: str):
    if not candle or candle.get(key) in {None, ""}:
        return None
    return _safe_float(candle.get(key))


def _breach_threshold(expected: float) -> float:
    return round(expected * _paper_slippage_multiplier() + _paper_slippage_abs(), 2)


def _exit_decision(position, latest_ltp, *, price_source: str = "LTP", ltp_fresh: bool = True, candle_ctx: dict | None = None, exit_quote: dict | None = None):
    direction = str(position.get("direction", "")).upper()
    entry = _safe_float(position.get("entry_price"))
    stop = _safe_float(position.get("stop_loss"))
    target = _safe_float(position.get("target"))
    qty = max(1, int(_safe_float(position.get("quantity"), 1)))
    latest_ltp = _safe_float(latest_ltp)
    candle_ctx = candle_ctx if isinstance(candle_ctx, dict) else _latest_candle_context(str(position.get("symbol") or ""))
    candle_authorized = bool(candle_ctx.get("exit_eligible"))
    candle_high = candle_ctx.get("high") if candle_authorized else None
    candle_low = candle_ctx.get("low") if candle_authorized else None
    buffer_total = _paper_stop_slippage_buffer_rupees()
    buffer_per_share = buffer_total / qty if qty else 0.0
    expected_loss = _planned_sl_loss(position)
    decision = {
        "exit_reason": None,
        "exit_trigger_price": latest_ltp,
        "exit_fill_price": latest_ltp,
        "expected_stop_or_target": None,
        "trigger_ltp": latest_ltp,
        "trigger_time": datetime.now(timezone.utc).isoformat(),
        "check_source": price_source,
        "monitor_loop_age": None,
        "slippage_from_stop_or_target": 0.0,
        "stop_loss_enforced": False,
        "last_sl_check_at": datetime.now(timezone.utc).isoformat(),
        "last_sl_check_source": price_source,
        "last_sl_check_status": "CHECKED",
        "price_source_fresh": bool(ltp_fresh or candle_authorized),
        "ltp_fresh": bool(ltp_fresh),
        "candle_fresh": bool(candle_authorized),
        "candle_timestamp": candle_ctx.get("timestamp"),
        "candle_event_time": candle_ctx.get("event_time"),
        "candle_received_at": candle_ctx.get("received_at"),
        "candle_trading_date": candle_ctx.get("trading_date"),
        "candle_interval": candle_ctx.get("interval"),
        "candle_completed_bar": bool(candle_ctx.get("completed_bar")),
        "candle_freshness_reason": candle_ctx.get("freshness_reason"),
        "slippage_from_stop": 0.0,
        "max_expected_loss": expected_loss,
        "allowed_stop_slippage_buffer": buffer_total,
        "slippage_breach": False,
        "emergency_exit_triggered": False,
        "paper_max_slippage_multiplier": _paper_slippage_multiplier(),
        "paper_max_slippage_abs": _paper_slippage_abs(),
        "slippage_breach_threshold": _breach_threshold(expected_loss),
        "candle_high_at_breach": candle_high,
        "candle_low_at_breach": candle_low,
        "ltp_at_breach": latest_ltp,
        "exit_quote": exit_quote,
        "exit_quote_event_timestamp": exit_quote.get("event_timestamp") if isinstance(exit_quote, dict) else None,
        "exit_quote_received_timestamp": exit_quote.get("received_timestamp") if isinstance(exit_quote, dict) else None,
        "exit_quote_age": exit_quote.get("age") if isinstance(exit_quote, dict) else None,
        "exit_quote_reason": exit_quote.get("reason") if isinstance(exit_quote, dict) else None,
    }

    if direction == "BUY":
        sl_touched = latest_ltp <= stop or (candle_low is not None and candle_low <= stop)
        target_touched = latest_ltp >= target or (candle_high is not None and candle_high >= target)
        if sl_touched:
            trigger = min([v for v in [latest_ltp, candle_low] if v is not None])
            source = "CANDLE_LOW" if candle_low is not None and candle_low <= stop else price_source
            fill = max(trigger, stop - buffer_per_share)
            projected_loss = abs(min(0.0, _pnl(direction, entry, trigger, qty)))
            breach = projected_loss > decision["slippage_breach_threshold"] + 0.01
            decision.update(
                {
                    "exit_reason": "STOP_LOSS_BREACH_PROTECTION" if breach else ("STOP_LOSS_GAP" if trigger < stop else "STOP_LOSS"),
                    "exit_trigger_price": round(trigger, 4),
                    "exit_fill_price": round(fill, 4),
                    "expected_stop_or_target": stop,
                    "trigger_ltp": round(latest_ltp, 4),
                    "slippage_from_stop_or_target": round(max(0.0, stop - fill) * qty, 2),
                    "stop_loss_enforced": True,
                    "last_sl_check_source": source,
                    "slippage_from_stop": round(max(0.0, stop - fill) * qty, 2),
                    "stop_loss_gap_amount": round(max(0.0, stop - trigger) * qty, 2),
                    "projected_loss_at_trigger": round(projected_loss, 2),
                    "projected_slippage_from_stop": round(max(0.0, projected_loss - expected_loss), 2),
                    "slippage_breach": breach,
                    "emergency_exit_triggered": breach,
                }
            )
            if target_touched:
                decision["intrabar_reason"] = "INTRABAR_AMBIGUITY_CONSERVATIVE_SL"
        elif target_touched:
            trigger = max([v for v in [latest_ltp, candle_high] if v is not None])
            source = "CANDLE_HIGH" if candle_high is not None and candle_high >= target else price_source
            decision.update({"exit_reason": "TARGET", "exit_trigger_price": round(trigger, 4), "exit_fill_price": target, "expected_stop_or_target": target, "trigger_ltp": round(latest_ltp, 4), "slippage_from_stop_or_target": round(abs(trigger - target) * qty, 2), "stop_loss_enforced": True, "last_sl_check_source": source, "slippage_from_stop": 0.0})
    else:
        sl_touched = latest_ltp >= stop or (candle_high is not None and candle_high >= stop)
        target_touched = latest_ltp <= target or (candle_low is not None and candle_low <= target)
        if sl_touched:
            trigger = max([v for v in [latest_ltp, candle_high] if v is not None])
            source = "CANDLE_HIGH" if candle_high is not None and candle_high >= stop else price_source
            fill = min(trigger, stop + buffer_per_share)
            projected_loss = abs(min(0.0, _pnl(direction, entry, trigger, qty)))
            breach = projected_loss > decision["slippage_breach_threshold"] + 0.01
            decision.update(
                {
                    "exit_reason": "STOP_LOSS_BREACH_PROTECTION" if breach else ("STOP_LOSS_GAP" if trigger > stop else "STOP_LOSS"),
                    "exit_trigger_price": round(trigger, 4),
                    "exit_fill_price": round(fill, 4),
                    "expected_stop_or_target": stop,
                    "trigger_ltp": round(latest_ltp, 4),
                    "slippage_from_stop_or_target": round(max(0.0, fill - stop) * qty, 2),
                    "stop_loss_enforced": True,
                    "last_sl_check_source": source,
                    "slippage_from_stop": round(max(0.0, fill - stop) * qty, 2),
                    "stop_loss_gap_amount": round(max(0.0, trigger - stop) * qty, 2),
                    "projected_loss_at_trigger": round(projected_loss, 2),
                    "projected_slippage_from_stop": round(max(0.0, projected_loss - expected_loss), 2),
                    "slippage_breach": breach,
                    "emergency_exit_triggered": breach,
                }
            )
            if target_touched:
                decision["intrabar_reason"] = "INTRABAR_AMBIGUITY_CONSERVATIVE_SL"
        elif target_touched:
            trigger = min([v for v in [latest_ltp, candle_low] if v is not None])
            source = "CANDLE_LOW" if candle_low is not None and candle_low <= target else price_source
            decision.update({"exit_reason": "TARGET", "exit_trigger_price": round(trigger, 4), "exit_fill_price": target, "expected_stop_or_target": target, "trigger_ltp": round(latest_ltp, 4), "slippage_from_stop_or_target": round(abs(trigger - target) * qty, 2), "stop_loss_enforced": True, "last_sl_check_source": source, "slippage_from_stop": 0.0})
    decision["actual_loss"] = abs(min(0.0, _pnl(direction, entry, _safe_float(decision["exit_fill_price"]), qty)))
    return decision


def _record_stop_loss_breach_if_needed(position):
    actual_loss = _safe_float(position.get("actual_loss"), abs(min(0.0, _safe_float(position.get("pnl")))))
    expected = _safe_float(position.get("max_expected_loss"), _planned_sl_loss(position))
    allowed = _paper_stop_slippage_buffer_rupees()
    breached = bool(position.get("slippage_breach")) or actual_loss > expected + allowed + 0.01
    if not breached:
        return
    state = read_json("daily_state.json", {})
    state["paper_stop_loss_breach_block"] = True
    state["paper_stop_loss_breach_reason"] = "PAPER_STOP_LOSS_LOSS_EXCEEDED_PLANNED_RISK"
    state["paper_stop_loss_breach_order_id"] = position.get("order_id")
    state["paper_stop_loss_breach_symbol"] = position.get("symbol")
    state["paper_stop_loss_breach_expected_loss"] = expected
    state["paper_stop_loss_breach_actual_loss"] = actual_loss
    state["paper_stop_loss_breach_allowed_buffer"] = allowed
    state["paper_stop_loss_breach_slippage"] = position.get("projected_slippage_from_stop") or position.get("slippage_from_stop")
    state["paper_stop_loss_breach_emergency_exit_triggered"] = bool(position.get("emergency_exit_triggered"))
    locks = state.get("paper_symbol_entry_locks")
    if not isinstance(locks, dict):
        locks = {}
    locks[str(position.get("symbol") or "").upper()] = {
        "reason": "STOP_LOSS_BREACH_PROTECTION",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "order_id": position.get("order_id"),
    }
    state["paper_symbol_entry_locks"] = locks
    write_json("daily_state.json", state)
    append_json(
        "learning_stop_loss_breach_events.jsonl",
        {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "symbol": position.get("symbol"),
            "direction": position.get("direction"),
            "strategy": position.get("strategy"),
            "entry_price": position.get("entry_price"),
            "stop_loss": position.get("stop_loss"),
            "target": position.get("target"),
            "expected_max_loss": expected,
            "actual_loss": actual_loss,
            "projected_loss_at_trigger": position.get("projected_loss_at_trigger"),
            "slippage_amount": position.get("projected_slippage_from_stop") or position.get("slippage_from_stop"),
            "candle_high_at_breach": position.get("candle_high_at_breach"),
            "candle_low_at_breach": position.get("candle_low_at_breach"),
            "ltp_at_breach": position.get("ltp_at_breach"),
            "reason": position.get("exit_reason"),
            "recommended_prevention_rule": "Hard stop-loss must run before candidate scanning; apply symbol cooldown after breach.",
            "broadcast_to": ["RISK", "EXECUTION", "STRATEGY", "OPERATOR", "WAR_ROOM"],
        },
    )


def _paper_safety_flag_blockers(records, source):
    blockers = []
    if not isinstance(records, list):
        return blockers
    for idx, rec in enumerate(records):
        if not isinstance(rec, dict):
            continue
        if bool(rec.get("real_broker_order_path_called")):
            blockers.append(f"{source}[{idx}].REAL_BROKER_ORDER_PATH_CALLED_TRUE")
        if bool(rec.get("credentials_printed")):
            blockers.append(f"{source}[{idx}].CREDENTIALS_PRINTED_TRUE")
    return blockers


def _mark_missing_paper_safety_flags(records):
    if not isinstance(records, list):
        return False
    changed = False
    for rec in records:
        if not isinstance(rec, dict):
            continue
        if "real_broker_order_path_called" not in rec:
            rec["real_broker_order_path_called"] = False
            changed = True
        if "credentials_printed" not in rec:
            rec["credentials_printed"] = False
            changed = True
    return changed


def update_positions(prices, exit_quotes: dict[str, Any] | None = None):
    with position_transition_lock("position_manager.update_positions"):
        return _update_positions_locked(prices, exit_quotes=exit_quotes)


def _update_positions_locked(prices, exit_quotes: dict[str, Any] | None = None):
    try:
        from app.canonical_execution_store import canonical_store_for_mutation

        canonical_store = canonical_store_for_mutation()
    except Exception:
        return {
            "closed_positions": [], "open_positions": [], "blocked": True,
            "status": "CANONICAL_STORE_STATUS_UNKNOWN", "real_broker_order_path_called": False,
            "credentials_printed": False,
        }
    if canonical_store is not None:
        canonical_snapshot = canonical_store.execution_snapshot()
        positions = canonical_snapshot["positions"]
        orders = canonical_snapshot["orders"]
    else:
        positions = read_json("positions.json", [])
        orders = read_json("orders.json", [])
    safety_blockers = _paper_safety_flag_blockers(positions, "positions") + _paper_safety_flag_blockers(orders, "orders")
    if safety_blockers:
        result = {
            "closed_positions": [],
            "open_positions": [p for p in positions if isinstance(p, dict) and p.get("status") == "OPEN"],
            "blocked": True,
            "status": "PAPER_SAFETY_FLAGS_UNSAFE",
            "blockers": safety_blockers,
            "real_broker_order_path_called": any("REAL_BROKER_ORDER_PATH_CALLED_TRUE" in b for b in safety_blockers),
            "credentials_printed": any("CREDENTIALS_PRINTED_TRUE" in b for b in safety_blockers),
        }
        audit("PAPER_POSITION_UPDATE_BLOCKED_UNSAFE_FLAGS", result)
        return result
    changed = False
    orders_changed = False
    closed = []
    duplicate_exit_attempts_blocked = 0

    for p in positions:
        status = str(p.get("status") or "").upper()
        if status == "EXIT_PENDING":
            duplicate_exit_attempts_blocked += 1
            p["duplicate_exit_blocked"] = True
            p["duplicate_exit_block_reason"] = "DUPLICATE_EXIT_BLOCKED"
            p["last_duplicate_exit_blocked_at"] = datetime.now(timezone.utc).isoformat()
            changed = True
            continue
        if status != "OPEN":
            continue

        if p.get("exit_pending") or p.get("exit_request_id"):
            duplicate_exit_attempts_blocked += 1
            p["duplicate_exit_blocked"] = True
            p["duplicate_exit_block_reason"] = "DUPLICATE_EXIT_BLOCKED"
            p["last_duplicate_exit_blocked_at"] = datetime.now(timezone.utc).isoformat()
            p["last_sl_check_at"] = datetime.now(timezone.utc).isoformat()
            p["last_sl_check_status"] = "DUPLICATE_EXIT_BLOCKED"
            changed = True
            continue

        symbol = str(p.get("symbol") or "").upper()
        selected_exit_quote = (exit_quotes or {}).get(symbol) if exit_quotes is not None else None
        price, price_source, active_tick_ctx, active_rest_ctx, ltp_ctx, candle_ctx = _select_sl_target_price(
            symbol,
            prices,
            position=p,
            exit_quote=selected_exit_quote,
        )

        if price is None:
            now = datetime.now(timezone.utc).isoformat()
            p["last_sl_check_at"] = now
            p["last_sl_check_source"] = "TYPED_EXIT_QUOTE_REQUIRED"
            if selected_exit_quote is not None:
                quote_data = _exit_quote_dict(selected_exit_quote)
                p["last_sl_check_source"] = "ROUTER_EXIT_QUOTE_UNUSABLE"
                _apply_exit_quote_fields(p, quote_data)
            p["last_sl_check_status"] = (
                "ROUTER_EXIT_QUOTE_UNUSABLE"
                if selected_exit_quote is not None
                else "TYPED_EXIT_QUOTE_REQUIRED"
            )
            p["price_source_fresh"] = False
            p["ltp_fresh"] = bool(ltp_ctx.get("fresh"))
            p["candle_fresh"] = bool(candle_ctx.get("exit_eligible"))
            p["active_tick_fresh"] = bool(active_tick_ctx.get("fresh"))
            p["active_tick_timestamp"] = active_tick_ctx.get("timestamp")
            p["active_tick_diagnostic"] = active_tick_ctx.get("diagnostic")
            p["active_rest_fallback_fresh"] = bool(active_rest_ctx.get("fresh"))
            p["active_rest_fallback_timestamp"] = active_rest_ctx.get("timestamp")
            p["active_rest_fallback_diagnostic"] = active_rest_ctx.get("diagnostic")
            p["ltp_timestamp"] = ltp_ctx.get("timestamp")
            p["ltp_age_seconds"] = ltp_ctx.get("age_seconds")
            p["ltp_freshness_reason"] = ltp_ctx.get("freshness_reason") or ltp_ctx.get("source")
            p["ltp_global_timestamp"] = ltp_ctx.get("global_timestamp")
            p["candle_timestamp"] = candle_ctx.get("timestamp")
            p.setdefault("stop_loss_enforced", True)
            changed = True
            continue

        p.setdefault("max_expected_loss", _planned_sl_loss(p))
        p.setdefault("risk_per_share", round(abs(_safe_float(p.get("entry_price")) - _safe_float(p.get("stop_loss"))), 4))
        p.setdefault("stop_loss_enforced", False)
        p["last_sl_check_at"] = datetime.now(timezone.utc).isoformat()
        direction = str(p["direction"]).upper()
        entry = _safe_float(p.get("entry_price"))
        qty = max(1, int(_safe_float(p.get("quantity"), 1)))
        decision = _exit_decision(
            p,
            price,
            price_source=price_source,
            ltp_fresh=bool(active_tick_ctx.get("fresh") or active_rest_ctx.get("fresh") or ltp_ctx.get("fresh")),
            candle_ctx=candle_ctx,
            exit_quote=_exit_quote_dict(selected_exit_quote) if selected_exit_quote is not None else None,
        )
        exit_reason = decision.get("exit_reason")

        if exit_reason:
            exit_price = _safe_float(decision.get("exit_fill_price"))
            pnl = _pnl(direction, entry, exit_price, qty)
        else:
            pnl = _pnl(direction, entry, _safe_float(price), qty)
        if exit_reason is None and _time_exit_due(p):
            exit_reason = "TIME_EXIT"
            exit_price = _safe_float(price)
            pnl = _pnl(direction, entry, exit_price, qty)
            decision.update({"exit_reason": exit_reason, "exit_fill_price": exit_price, "exit_trigger_price": price, "actual_loss": abs(min(0.0, pnl))})

        if exit_reason is None:
            try:
                from app.smart_exit import evaluate_smart_exit
                opened_at = p.get("opened_at") or p.get("entry_time")
                time_held = None
                if opened_at:
                    parsed = _parse_utc_dt(opened_at)
                    if parsed:
                        time_held = (datetime.now(timezone.utc) - parsed).total_seconds()
                market_data = {
                    "ltp": price,
                    "candle": candle_ctx.get("candle", {}),
                    "time_held_seconds": time_held,
                }
                sm = evaluate_smart_exit(p, market_data)
                if sm.get("exit_signal"):
                    exit_reason = sm["exit_reason"]
                    rec_price = sm.get("recommended_price")
                    if rec_price is not None and _safe_float(rec_price, 0) > 0:
                        exit_price = rec_price
                    else:
                        exit_price = _safe_float(price)
                    pnl = _pnl(direction, entry, exit_price, qty)
                    decision.update({
                        "exit_reason": exit_reason,
                        "exit_fill_price": exit_price,
                        "exit_trigger_price": rec_price if rec_price is not None else price,
                        "actual_loss": abs(min(0.0, pnl)),
                        "smart_exit_metadata": {
                            "rule_hits": sm.get("rule_hits", []),
                            "rule_details": sm.get("rule_details", {}),
                            "exit_priority": sm.get("exit_priority", 0),
                        },
                    })
            except ImportError:
                pass

        p["pnl"] = pnl
        p["last_sl_check_at"] = decision.get("last_sl_check_at")
        p["last_sl_check_source"] = decision.get("last_sl_check_source")
        p["last_sl_check_status"] = decision.get("last_sl_check_status")
        if selected_exit_quote is not None:
            quote_data = _exit_quote_dict(selected_exit_quote)
            _apply_exit_quote_fields(p, quote_data)
        p["price_source_fresh"] = decision.get("price_source_fresh")
        p["ltp_fresh"] = decision.get("ltp_fresh")
        p["candle_fresh"] = decision.get("candle_fresh")
        p["active_tick_fresh"] = bool(active_tick_ctx.get("fresh"))
        p["active_tick_timestamp"] = active_tick_ctx.get("timestamp")
        p["active_tick_diagnostic"] = active_tick_ctx.get("diagnostic")
        p["active_rest_fallback_fresh"] = bool(active_rest_ctx.get("fresh"))
        p["active_rest_fallback_timestamp"] = active_rest_ctx.get("timestamp")
        p["active_rest_fallback_diagnostic"] = active_rest_ctx.get("diagnostic")
        p["ltp_timestamp"] = ltp_ctx.get("timestamp")
        p["ltp_age_seconds"] = ltp_ctx.get("age_seconds")
        p["ltp_freshness_reason"] = ltp_ctx.get("freshness_reason") or ltp_ctx.get("source")
        p["ltp_global_timestamp"] = ltp_ctx.get("global_timestamp")
        p["latest_ltp"] = price
        p["current_price"] = price
        p["candle_timestamp"] = decision.get("candle_timestamp")

        if exit_reason:
            quote_data = _exit_quote_dict(selected_exit_quote) if selected_exit_quote is not None else None
            if not _normal_exit_quote_allowed(
                quote_data,
                symbol=symbol,
                opened_at=p.get("opened_at") or p.get("entry_time"),
            ):
                p["last_sl_check_status"] = "NORMAL_EXIT_QUOTE_REJECTED"
                p["last_sl_check_source"] = "ROUTER_EXIT_QUOTE_UNUSABLE"
                _apply_exit_quote_fields(p, quote_data)
                changed = True
                continue
            request_id = p.get("exit_request_id") or f"{p.get('order_id') or symbol}:{exit_reason}"
            canonical_generation = int(p.pop("_canonical_generation", 0))
            p["exit_request_id"] = request_id
            p["paper_exit_order_created"] = True
            p["paper_only"] = True
            p["exit_pending"] = False
            p["status"] = "CLOSED"
            p["exit_price"] = decision.get("exit_fill_price", price)
            p["exit_reason"] = exit_reason
            p["exit_trigger_price"] = decision.get("exit_trigger_price")
            p["exit_fill_price"] = decision.get("exit_fill_price", p["exit_price"])
            p["expected_stop_or_target"] = decision.get("expected_stop_or_target")
            p["trigger_ltp"] = decision.get("trigger_ltp")
            p["trigger_time"] = decision.get("trigger_time")
            p["check_source"] = decision.get("check_source")
            p["monitor_loop_age"] = decision.get("monitor_loop_age")
            p["slippage_from_stop_or_target"] = decision.get("slippage_from_stop_or_target")
            p["price_source_fresh"] = decision.get("price_source_fresh")
            p["stop_loss_enforced"] = bool(decision.get("stop_loss_enforced"))
            p["last_sl_check_at"] = decision.get("last_sl_check_at")
            p["last_sl_check_source"] = decision.get("last_sl_check_source")
            p["slippage_from_stop"] = decision.get("slippage_from_stop", 0.0)
            p["stop_loss_gap_amount"] = decision.get("stop_loss_gap_amount", 0.0)
            p["projected_loss_at_trigger"] = decision.get("projected_loss_at_trigger")
            p["projected_slippage_from_stop"] = decision.get("projected_slippage_from_stop")
            p["slippage_breach"] = bool(decision.get("slippage_breach"))
            p["emergency_exit_triggered"] = bool(decision.get("emergency_exit_triggered"))
            p["candle_high_at_breach"] = decision.get("candle_high_at_breach")
            p["candle_low_at_breach"] = decision.get("candle_low_at_breach")
            p["ltp_at_breach"] = decision.get("ltp_at_breach")
            p["slippage_breach_threshold"] = decision.get("slippage_breach_threshold")
            p["max_expected_loss"] = decision.get("max_expected_loss")
            p["allowed_stop_slippage_buffer"] = decision.get("allowed_stop_slippage_buffer", 0.0)
            p["actual_loss"] = abs(min(0.0, pnl))
            if not p.get("charges_model_version"):
                direction_str = str(p.get("direction") or "").upper()
                charge_info = apply_charges_to_pnl(pnl, entry, exit_price, qty, direction_str)
                p["gross_pnl"] = charge_info["gross_pnl"]
                p["paper_charges"] = charge_info["paper_charges"]
                p["net_pnl"] = charge_info["net_pnl"]
                p["pnl"] = charge_info["net_pnl"]
                p["pnl_basis"] = "NET_AFTER_PAPER_CHARGES"
                p["charges_model_version"] = charge_info["charges_model_version"]
                for key, value in charge_info["charges_breakdown"].items():
                    if isinstance(value, dict):
                        continue
                    p[f"charge_{key}"] = value
            p["closed_at"] = datetime.now(timezone.utc).isoformat()
            _matched_order = None
            for order in orders:
                if order.get("order_id") == p.get("order_id"):
                    order["status"] = "CLOSED"
                    order["exit_price"] = p["exit_price"]
                    order["exit_reason"] = exit_reason
                    order["exit_trigger_price"] = p["exit_trigger_price"]
                    order["exit_fill_price"] = p["exit_fill_price"]
                    order["exit_request_id"] = request_id
                    order["paper_exit_order_created"] = True
                    order["paper_only"] = True
                    order["expected_stop_or_target"] = p.get("expected_stop_or_target")
                    order["trigger_ltp"] = p.get("trigger_ltp")
                    order["trigger_time"] = p.get("trigger_time")
                    order["check_source"] = p.get("check_source")
                    order["monitor_loop_age"] = p.get("monitor_loop_age")
                    order["slippage_from_stop_or_target"] = p.get("slippage_from_stop_or_target")
                    order["stop_loss_enforced"] = p["stop_loss_enforced"]
                    order["last_sl_check_at"] = p["last_sl_check_at"]
                    order["last_sl_check_source"] = p["last_sl_check_source"]
                    order["slippage_from_stop"] = p["slippage_from_stop"]
                    order["slippage_breach"] = p["slippage_breach"]
                    order["emergency_exit_triggered"] = p["emergency_exit_triggered"]
                    order["max_expected_loss"] = p["max_expected_loss"]
                    order["allowed_stop_slippage_buffer"] = p["allowed_stop_slippage_buffer"]
                    order["actual_loss"] = p["actual_loss"]
                    _apply_exit_quote_fields(order, quote_data)
                    if "charges_model_version" in p:
                        order["gross_pnl"] = p["gross_pnl"]
                        order["paper_charges"] = p["paper_charges"]
                        order["net_pnl"] = p["net_pnl"]
                        order["pnl"] = p["pnl"]
                        order["pnl_basis"] = p["pnl_basis"]
                        order["charges_model_version"] = p["charges_model_version"]
                    order["closed_at"] = p["closed_at"]
                    orders_changed = True
                    _matched_order = order
            try:
                from app.execution_quality import execution_quality_snapshot
                _matched_order = locals().get("_matched_order")
                _close_ctx = {
                    "symbol": p.get("symbol", ""),
                    "side": p.get("direction", ""),
                    "exit_reason": p.get("exit_reason"),
                    "exit_price": p.get("exit_price"),
                    "gross_pnl": p.get("gross_pnl"),
                    "paper_charges": p.get("paper_charges"),
                    "net_pnl": p.get("net_pnl"),
                    "pnl_basis": p.get("pnl_basis"),
                    "smart_exit_reason": p.get("smart_exit_metadata", {}).get("exit_reason") if isinstance(p.get("smart_exit_metadata"), dict) else None,
                    "post_fill_status": p.get("post_fill_safety_status"),
                }
                _eq_close = execution_quality_snapshot(order=_matched_order, position=p, close_context=_close_ctx)
                p["execution_quality_audit"] = _eq_close
                if _matched_order is not None:
                    _matched_order["execution_quality_audit"] = _eq_close
            except Exception:
                p.setdefault("execution_quality_audit_error", "snapshot_failed_on_close")
            if canonical_store is not None:
                canonical_quote = _canonical_exit_quote_evidence(
                    request_id=str(request_id),
                    price=p.get("exit_fill_price") or p.get("exit_price"),
                    source=str(p.get("last_sl_check_source") or price_source or "POSITION_MONITOR"),
                    event_timestamp=p.get("last_sl_check_at") or p.get("exit_time") or p.get("closed_at"),
                    quote_data=quote_data,
                )
                _apply_exit_quote_fields(p, canonical_quote)
                if _matched_order is not None:
                    _apply_exit_quote_fields(_matched_order, canonical_quote)
                pending = canonical_store.request_exit(
                    str(p.get("position_id") or p.get("order_id")),
                    str(exit_reason),
                    expected_generation=canonical_generation,
                    idempotency_key=str(request_id),
                    payload={
                        "source": "POSITION_MONITOR",
                        "accepted_exit_quote": canonical_quote,
                    },
                )
                canonical_store.commit_exit(
                    pending["exit_intent_id"],
                    expected_generation=canonical_generation + 1,
                    result=p,
                    idempotency_key=f"CLOSE:{request_id}",
                )
            closed.append(p)
            if canonical_store is None:
                trade("POSITION_CLOSED", p)
                audit("POSITION_CLOSED", p)
                _record_stop_loss_breach_if_needed(p)

            if canonical_store is None:
                state = read_json("daily_state.json", {})
                net_pnl_val = float(p.get("net_pnl", pnl))
                gross_pnl_val = float(p.get("gross_pnl", pnl))
                charges_val = float(p.get("paper_charges", 0.0))
                state["trades"] = int(state.get("trades", 0)) + 1
                state["paper_trades"] = int(state.get("paper_trades", state.get("trades", 0) - 1) or 0) + 1
                state["closed_today"] = int(state.get("closed_today", 0) or 0) + 1
                state["realized_pnl"] = round(float(state.get("realized_pnl", 0) or 0) + net_pnl_val, 2)
                state["gross_realized_pnl"] = round(float(state.get("gross_realized_pnl", 0) or 0) + gross_pnl_val, 2)
                state["net_realized_pnl"] = round(float(state.get("net_realized_pnl", 0) or 0) + net_pnl_val, 2)
                state["paper_charges_total"] = round(float(state.get("paper_charges_total", 0) or 0) + charges_val, 2)
                write_json("daily_state.json", state)

        changed = True

    changed = _mark_missing_paper_safety_flags(positions) or changed
    orders_changed = _mark_missing_paper_safety_flags(orders) or orders_changed

    if canonical_store is not None:
        if closed:
            canonical_store.project_json_compatibility()
    else:
        if changed:
            write_json("positions.json", positions)
        if orders_changed:
            write_json("orders.json", orders)

    open_positions = [p for p in positions if p.get("status") == "OPEN"]
    return {"closed_positions": closed, "open_positions": open_positions, "duplicate_exit_attempts_blocked": duplicate_exit_attempts_blocked}


def _eod_exit_price(
    position: dict,
    exit_quotes: dict[str, Any] | None = None,
) -> tuple[float | None, str, dict | None]:
    symbol = str(position.get("symbol") or "").upper()
    quote_data = _exit_quote_dict((exit_quotes or {}).get(symbol))
    if _normal_exit_quote_allowed(
        quote_data,
        symbol=symbol,
        opened_at=position.get("opened_at") or position.get("entry_time"),
    ):
        price = _safe_float(quote_data.get("price"), None)
        if price is not None and price > 0:
            return price, str(quote_data.get("source") or "ROUTER_EXIT_QUOTE"), quote_data
    return None, "TYPED_EOD_EXIT_QUOTE_REQUIRED", quote_data or None


def force_close_open_paper_positions(
    reason: str = "EOD_FORCE_CLOSE",
    target_date: str | None = None,
    prices: dict | None = None,
    exit_quotes: dict[str, Any] | None = None,
) -> dict:
    with position_transition_lock("position_manager.force_close_open_paper_positions"):
        return _force_close_open_paper_positions_locked(
            reason=reason,
            target_date=target_date,
            prices=prices,
            exit_quotes=exit_quotes,
        )


def _force_close_open_paper_positions_locked(
    reason: str = "EOD_FORCE_CLOSE",
    target_date: str | None = None,
    prices: dict | None = None,
    exit_quotes: dict[str, Any] | None = None,
) -> dict:
    _ = prices  # Raw price maps are diagnostic-only and cannot authorize EOD.
    try:
        from app.canonical_execution_store import canonical_store_for_mutation

        canonical_store = canonical_store_for_mutation()
    except Exception:
        return {"ok": False, "status": "CANONICAL_STORE_STATUS_UNKNOWN", "closed_positions": []}
    target_date = target_date or datetime.now(IST).date().isoformat()
    if canonical_store is not None:
        canonical_snapshot = canonical_store.execution_snapshot()
        positions = canonical_snapshot["positions"]
        orders = canonical_snapshot["orders"]
    else:
        positions = read_json("positions.json", []) or []
        orders = read_json("orders.json", []) or []
    if not isinstance(positions, list):
        return {"ok": False, "status": "POSITIONS_SCHEMA_INVALID", "closed_positions": []}
    if not isinstance(orders, list):
        orders = []

    now = datetime.now(IST).isoformat()
    closed: list[dict] = []
    orders_changed = False
    positions_changed = False
    realized_delta = 0.0
    net_realized_delta = 0.0
    charges_delta = 0.0

    missing_prices = []
    invalid_opened_at_symbols = []
    for pos in positions:
        if not isinstance(pos, dict) or str(pos.get("status", "")).upper() != "OPEN" or str(pos.get("mode", "PAPER")).upper() != "PAPER":
            continue
        opened = str(pos.get("opened_at") or pos.get("created_at") or pos.get("timestamp") or "")
        if target_date:
            opened_date = _timestamp_ist_date(opened)
            if opened_date is None:
                invalid_opened_at_symbols.append(str(pos.get("symbol") or "").upper())
                continue
            if opened_date != target_date:
                continue
        exit_price, source, _quote_data = _eod_exit_price(pos, exit_quotes)
        if exit_price is None:
            missing_prices.append(str(pos.get("symbol") or "").upper())
    if invalid_opened_at_symbols:
        return {
            "ok": False,
            "status": "REQUIRES_REVIEW",
            "reason": "POSITION_OPENED_AT_REQUIRED_FOR_EOD_DATE",
            "invalid_opened_at_symbols": invalid_opened_at_symbols,
            "closed_positions_count": 0,
            "closed_positions": [],
            "real_broker_order_path_called": False,
            "credentials_printed": False,
        }
    if missing_prices:
        return {
            "ok": False,
            "status": "REQUIRES_REVIEW",
            "reason": "TYPED_EOD_EXIT_QUOTE_REQUIRED",
            "missing_price_symbols": missing_prices,
            "closed_positions_count": 0,
            "closed_positions": [],
            "real_broker_order_path_called": False,
            "credentials_printed": False,
        }

    for pos in positions:
        if not isinstance(pos, dict) or str(pos.get("status", "")).upper() != "OPEN":
            continue
        if str(pos.get("mode", "PAPER")).upper() != "PAPER":
            continue
        if pos.get("exit_request_id") or str(pos.get("status") or "").upper() == "EXIT_PENDING":
            pos["duplicate_exit_blocked"] = True
            pos["duplicate_exit_block_reason"] = "DUPLICATE_EXIT_BLOCKED"
            pos["last_duplicate_exit_blocked_at"] = now
            positions_changed = True
            continue
        opened = str(pos.get("opened_at") or pos.get("created_at") or pos.get("timestamp") or "")
        if target_date and _timestamp_ist_date(opened) != target_date:
            continue
        direction = str(pos.get("direction") or "").upper()
        entry = _safe_float(pos.get("entry_price"))
        qty = max(1, int(_safe_float(pos.get("quantity"), 1)))
        exit_price, source, quote_data = _eod_exit_price(pos, exit_quotes)
        pnl = _pnl(direction, entry, exit_price, qty)
        canonical_generation = int(pos.pop("_canonical_generation", 0))
        pos["status"] = "CLOSED"
        pos["exit_request_id"] = pos.get("exit_request_id") or f"{pos.get('order_id') or pos.get('symbol')}:EOD_FORCE_CLOSE"
        pos["paper_exit_order_created"] = True
        pos["exit_reason"] = reason if source != "EOD_CLOSE_PRICE_FALLBACK" else f"{reason}_PRICE_FALLBACK"
        pos["exit_price"] = exit_price
        pos["exit_fill_price"] = exit_price
        pos["exit_trigger_price"] = exit_price
        pos["exit_time"] = now
        pos["closed_at"] = now
        pos["pnl"] = pnl
        pos["actual_loss"] = abs(min(0.0, pnl))
        pos.setdefault("max_expected_loss", _planned_sl_loss(pos))
        pos.setdefault("risk_per_share", round(abs(_safe_float(pos.get("entry_price")) - _safe_float(pos.get("stop_loss"))), 4))
        if not pos.get("charges_model_version"):
            direction_str = str(pos.get("direction") or "").upper()
            charge_info = apply_charges_to_pnl(pnl, entry, exit_price, qty, direction_str)
            pos["gross_pnl"] = charge_info["gross_pnl"]
            pos["paper_charges"] = charge_info["paper_charges"]
            pos["net_pnl"] = charge_info["net_pnl"]
            pos["pnl"] = charge_info["net_pnl"]
            pos["pnl_basis"] = "NET_AFTER_PAPER_CHARGES"
            pos["charges_model_version"] = charge_info["charges_model_version"]
            for key, value in charge_info["charges_breakdown"].items():
                if isinstance(value, dict):
                    continue
                pos[f"charge_{key}"] = value
        pos["closed_by"] = "eod_squareoff"
        pos["paper_only"] = True
        pos["eod_force_close_status"] = "CLOSED"
        pos["eod_close_price_source"] = source
        _apply_exit_quote_fields(pos, quote_data)
        pos.setdefault("real_broker_order_path_called", False)
        pos.setdefault("credentials_printed", False)
        positions_changed = True
        net_pnl_for_this = float(pos.get("net_pnl", pnl))
        gross_pnl_for_this = float(pos.get("gross_pnl", pnl))
        charges_for_this = float(pos.get("paper_charges", 0.0))
        realized_delta += gross_pnl_for_this
        net_realized_delta += net_pnl_for_this
        charges_delta += charges_for_this
        closed.append({"symbol": pos.get("symbol"), "order_id": pos.get("order_id"), "exit_price": exit_price, "pnl": net_pnl_for_this, "price_source": source, "exit_reason": pos["exit_reason"]})

        for order in orders:
            if isinstance(order, dict) and order.get("order_id") == pos.get("order_id"):
                order["status"] = "CLOSED"
                order["exit_request_id"] = pos["exit_request_id"]
                order["paper_exit_order_created"] = True
                order["exit_reason"] = pos["exit_reason"]
                order["exit_price"] = exit_price
                order["exit_fill_price"] = exit_price
                order["exit_trigger_price"] = exit_price
                order["exit_time"] = now
                order["closed_at"] = now
                order["pnl"] = pos["pnl"]
                order["actual_loss"] = pos["actual_loss"]
                if "charges_model_version" in pos:
                    order["gross_pnl"] = pos["gross_pnl"]
                    order["paper_charges"] = pos["paper_charges"]
                    order["net_pnl"] = pos["net_pnl"]
                    order["pnl_basis"] = pos["pnl_basis"]
                    order["charges_model_version"] = pos["charges_model_version"]
                order["closed_by"] = "eod_squareoff"
                order["paper_only"] = True
                order["eod_close_price_source"] = source
                _apply_exit_quote_fields(order, quote_data)
                order.setdefault("real_broker_order_path_called", False)
                order.setdefault("credentials_printed", False)
                orders_changed = True
        if canonical_store is not None:
            canonical_quote = _canonical_exit_quote_evidence(
                request_id=str(pos["exit_request_id"]),
                price=exit_price,
                source=source,
                event_timestamp=None,
                quote_data=quote_data,
            )
            _apply_exit_quote_fields(pos, canonical_quote)
            pending = canonical_store.request_exit(
                str(pos.get("position_id") or pos.get("order_id")),
                str(pos["exit_reason"]),
                expected_generation=canonical_generation,
                idempotency_key=str(pos["exit_request_id"]),
                payload={
                    "source": "EOD",
                    "accepted_exit_quote": canonical_quote,
                },
            )
            canonical_store.commit_exit(
                pending["exit_intent_id"],
                expected_generation=canonical_generation + 1,
                result=pos,
                idempotency_key=f"CLOSE:{pos['exit_request_id']}",
            )
        else:
            trade("PAPER_POSITION_EOD_FORCE_CLOSED", pos)
            audit("PAPER_POSITION_EOD_FORCE_CLOSED", pos)

    if canonical_store is not None:
        if closed:
            canonical_store.project_json_compatibility()
    elif positions_changed:
        write_json("positions.json", positions)
        state = read_json("daily_state.json", {}) or {}
        state["realized_pnl"] = round(float(state.get("realized_pnl", 0) or 0) + net_realized_delta, 2)
        state["gross_realized_pnl"] = round(float(state.get("gross_realized_pnl", 0) or 0) + realized_delta, 2)
        state["net_realized_pnl"] = round(float(state.get("net_realized_pnl", 0) or 0) + net_realized_delta, 2)
        state["paper_charges_total"] = round(float(state.get("paper_charges_total", 0) or 0) + charges_delta, 2)
        state["closed_today"] = int(state.get("closed_today", 0) or 0) + len(closed)
        state["last_eod_force_close_at"] = now
        state["last_eod_force_close_reason"] = reason
        state["last_eod_closed_positions_count"] = len(closed)
        write_json("daily_state.json", state)
    if canonical_store is None and orders_changed:
        write_json("orders.json", orders)
    if canonical_store is None and closed:
        append_json(
            "eod_squareoff_audit.json",
            {
                "timestamp": now,
                "reason": reason,
                "target_date": target_date,
                "closed_positions_count": len(closed),
                "closed_positions": closed,
                "paper_only": True,
                "real_broker_order_path_called": False,
                "credentials_printed": False,
            },
        )
    return {
        "ok": True,
        "status": "EOD_FORCE_CLOSE_DONE" if closed else "NO_OPEN_PAPER_POSITIONS",
        "reason": reason,
        "target_date": target_date,
        "closed_positions_count": len(closed),
        "closed_positions": closed,
        "real_broker_order_path_called": False,
        "credentials_printed": False,
    }


def position_state_machine_health() -> dict:
    try:
        positions = read_json("positions.json", []) or []
    except Exception:
        base = {
            "position_state_machine_health": "ERROR",
            "reason": "POSITIONS_READ_FAILED",
            "duplicate_open_positions_detected": False,
            "duplicate_exit_attempts_blocked": 0,
            "stale_cleared_positions_count": 0,
            "eod_force_closed_positions_count": 0,
        }
        if _HAS_LIFECYCLE:
            base["lifecycle_diagnostics"] = {"healthy": False, "status": "ERROR", "error": True, "reasons": ["positions_read_failed"]}
        return base
    if not isinstance(positions, list):
        base = {
            "position_state_machine_health": "BLOCKED",
            "reason": "POSITIONS_SCHEMA_INVALID",
            "duplicate_open_positions_detected": True,
            "duplicate_exit_attempts_blocked": 0,
            "stale_cleared_positions_count": 0,
            "eod_force_closed_positions_count": 0,
        }
        if _HAS_LIFECYCLE:
            base["lifecycle_diagnostics"] = {"healthy": False, "status": "ERROR", "error": True, "reasons": ["positions_schema_invalid"]}
        return base
    active_by_symbol: dict[str, int] = {}
    duplicate_symbols: list[str] = []
    valid_terminal = {"CLOSED", "FORCE_CLOSED", "REJECTED", "CANCELLED", "STALE_CLEARED"}
    valid_active = {"PENDING_ENTRY", "OPEN", "EXIT_PENDING"}
    invalid_states: list[str] = []
    stale_cleared = 0
    eod_force_closed = 0
    for pos in positions:
        if not isinstance(pos, dict):
            invalid_states.append("NON_DICT_POSITION")
            continue
        status = str(pos.get("status") or "").upper()
        symbol = str(pos.get("symbol") or "").upper()
        if status not in valid_active | valid_terminal:
            invalid_states.append(f"{symbol or 'UNKNOWN'}:{status or 'MISSING'}")
        if status in {"OPEN", "EXIT_PENDING"} and symbol:
            active_by_symbol[symbol] = active_by_symbol.get(symbol, 0) + 1
        if status == "STALE_CLEARED":
            stale_cleared += 1
        if status in {"CLOSED", "FORCE_CLOSED"} and str(pos.get("closed_by") or "") == "eod_squareoff":
            eod_force_closed += 1
    duplicate_symbols = sorted(symbol for symbol, count in active_by_symbol.items() if count > 1)
    health = "BLOCKED" if duplicate_symbols or invalid_states else "OK"
    result = {
        "position_state_machine_health": health,
        "duplicate_open_positions_detected": bool(duplicate_symbols),
        "duplicate_open_position_symbols": duplicate_symbols,
        "duplicate_exit_attempts_blocked": sum(1 for pos in positions if isinstance(pos, dict) and pos.get("duplicate_exit_blocked")),
        "invalid_position_states": invalid_states,
        "stale_cleared_positions_count": stale_cleared,
        "eod_force_closed_positions_count": eod_force_closed,
    }
    if _HAS_LIFECYCLE:
        try:
            orders = read_json("orders.json", []) or []
        except Exception:
            orders = []
        try:
            lc = _lifecycle_diagnostics(positions=positions, orders=orders)
            result["lifecycle_diagnostics"] = lc
        except Exception:
            result["lifecycle_diagnostics"] = {"healthy": False, "status": "ERROR", "error": True, "reasons": ["lifecycle_diagnostics_failed"]}
    return result
