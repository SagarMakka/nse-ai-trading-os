from datetime import datetime, timezone


def safe_float(value, default=0.0):
    try:
        if value in {None, ""}:
            return default
        return float(value)
    except Exception:
        return default


def safe_int(value, default=0):
    try:
        if value is None:
            return default
        return int(float(value))
    except Exception:
        return default


def normalize_direction(value):
    d = str(value or "").strip().upper()
    if d in ("BUY", "LONG", "BULLISH"):
        return "BUY"
    if d in ("SELL", "SHORT", "BEARISH"):
        return "SELL"
    return ""


def is_active_position(position):
    status = str(position.get("status") or "").upper()
    return status == "OPEN"


EXIT_PRIORITIES = {
    "EOD_SAFETY_EXIT": 100,
    "LATE_SESSION_EXIT": 90,
    "TIME_EXIT": 70,
    "VOLATILITY_TRAIL_EXIT": 60,
    "EVIDENCE_DECAY_EXIT": 50,
    "TARGET_TIGHTEN_EXIT": 40,
    "NO_EXIT": 0,
}


def _rule_time_exit(position, market_data):
    time_held = safe_float(market_data.get("time_held_seconds"))
    max_hold = safe_float(market_data.get("max_holding_seconds"))
    if time_held <= 0 or max_hold <= 0:
        return {"triggered": False, "reason": "missing_or_invalid"}
    if time_held >= max_hold:
        ltp = safe_float(market_data.get("ltp"))
        return {
            "triggered": True,
            "reason": "TIME_EXIT",
            "recommended_price": ltp if ltp > 0 else None,
        }
    return {"triggered": False, "reason": "not_yet_expired"}


def _rule_evidence_decay(position, market_data):
    evidence = safe_float(market_data.get("evidence_score"))
    threshold = safe_float(market_data.get("evidence_decay_threshold"))
    if not evidence or not threshold:
        return {"triggered": False, "reason": "missing_or_invalid"}
    if evidence <= threshold:
        ltp = safe_float(market_data.get("ltp"))
        candle = market_data.get("candle") if isinstance(market_data.get("candle"), dict) else {}
        close = safe_float(candle.get("close"))
        rec = ltp if ltp > 0 else (close if close > 0 else None)
        return {"triggered": True, "reason": "EVIDENCE_DECAY_EXIT", "recommended_price": rec}
    return {"triggered": False, "reason": "evidence_above_threshold"}


def _rule_volatility_trail(position, market_data):
    atr = safe_float(market_data.get("atr"))
    multiplier = safe_float(market_data.get("volatility_trail_multiplier"))
    ltp = safe_float(market_data.get("ltp"))
    if atr <= 0 or multiplier <= 0 or ltp <= 0:
        return {"triggered": False, "reason": "missing_or_invalid", "computed_trail": None}
    direction = normalize_direction(position.get("direction") or position.get("side"))
    if not direction:
        return {"triggered": False, "reason": "no_direction", "computed_trail": None}
    existing_sl = safe_float(position.get("stop_loss"))
    existing_trail = safe_float(position.get("trailing_stop"))
    existing_stop = max(s for s in [existing_sl, existing_trail] if s > 0) if any(s > 0 for s in [existing_sl, existing_trail]) else None
    trail_distance = atr * multiplier
    if direction == "BUY":
        candidate = ltp - trail_distance
        effective = max(candidate, existing_stop) if existing_stop is not None else candidate
        triggered = ltp <= effective
        return {
            "triggered": triggered,
            "reason": "VOLATILITY_TRAIL_EXIT" if triggered else "trail_not_breached",
            "recommended_price": effective if triggered else None,
            "computed_trail": round(effective, 4),
            "candidate_trail": round(candidate, 4),
            "existing_stop": existing_stop,
        }
    else:
        candidate = ltp + trail_distance
        effective = min(candidate, existing_stop) if existing_stop is not None else candidate
        triggered = ltp >= effective
        return {
            "triggered": triggered,
            "reason": "VOLATILITY_TRAIL_EXIT" if triggered else "trail_not_breached",
            "recommended_price": effective if triggered else None,
            "computed_trail": round(effective, 4),
            "candidate_trail": round(candidate, 4),
            "existing_stop": existing_stop,
        }


def _rule_target_tighten(position, market_data):
    target = safe_float(position.get("target"))
    entry = safe_float(position.get("entry_price"))
    ltp = safe_float(market_data.get("ltp"))
    tighten_pct = safe_float(market_data.get("target_tighten_pct"))
    min_profit_pct = safe_float(market_data.get("min_profit_for_target_tighten_pct"))
    if target <= 0 or entry <= 0 or ltp <= 0 or tighten_pct <= 0:
        return {"triggered": False, "reason": "missing_or_invalid"}
    direction = normalize_direction(position.get("direction") or position.get("side"))
    if not direction:
        return {"triggered": False, "reason": "no_direction"}
    profitable = False
    if direction == "BUY":
        profitable = ltp > entry
    else:
        profitable = ltp < entry
    if not profitable:
        return {"triggered": False, "reason": "not_profitable"}
    if min_profit_pct > 0:
        if direction == "BUY":
            profit_pct = (ltp - entry) / entry * 100
        else:
            profit_pct = (entry - ltp) / entry * 100
        if profit_pct < min_profit_pct:
            return {"triggered": False, "reason": f"profit_pct_{profit_pct:.2f}_below_min_{min_profit_pct}"}
    if direction == "BUY":
        near_target = ltp >= target * (1 - tighten_pct / 100)
    else:
        near_target = ltp <= target * (1 + tighten_pct / 100)
    if near_target:
        return {"triggered": True, "reason": "TARGET_TIGHTEN_EXIT", "recommended_price": ltp}
    return {"triggered": False, "reason": "not_near_target"}


def _rule_late_session(position, market_data):
    hour = safe_int(market_data.get("hour_ist"))
    late_start = safe_int(market_data.get("late_session_start_hour"))
    if not hour or not late_start:
        return {"triggered": False, "reason": "missing_or_invalid"}
    if hour >= late_start:
        ltp = safe_float(market_data.get("ltp"))
        return {
            "triggered": True,
            "reason": "LATE_SESSION_EXIT",
            "recommended_price": ltp if ltp > 0 else None,
        }
    return {"triggered": False, "reason": "before_late_session"}


def _rule_eod_safety(position, market_data):
    if "minutes_to_close" not in market_data or "eod_safety_minutes_before_close" not in market_data:
        return {"triggered": False, "reason": "missing_or_invalid"}
    minutes = safe_int(market_data.get("minutes_to_close"))
    threshold = safe_int(market_data.get("eod_safety_minutes_before_close"))
    if threshold < 0:
        return {"triggered": False, "reason": "invalid_threshold"}
    if minutes <= threshold:
        ltp = safe_float(market_data.get("ltp"))
        return {
            "triggered": True,
            "reason": "EOD_SAFETY_EXIT",
            "recommended_price": ltp if ltp > 0 else None,
        }
    return {"triggered": False, "reason": "not_yet_eod_window"}


def evaluate_smart_exit(position, market_data=None, config=None):
    market_data = market_data or {}
    config = config or {}
    result = {
        "exit_signal": False,
        "exit_reason": "NO_EXIT",
        "exit_priority": 0,
        "recommended_price": None,
        "rule_hits": [],
        "rule_details": {},
        "advisory_only": True,
        "is_pure": True,
    }
    if not isinstance(position, dict):
        result["rule_details"]["status_skip"] = "position_not_a_dict"
        return result
    if not is_active_position(position):
        status = str(position.get("status") or "UNKNOWN").upper()
        result["rule_details"]["status_skip"] = f"position_status_{status}_not_OPEN"
        return result
    merged = dict(config)
    for k, v in market_data.items():
        if k not in merged:
            merged[k] = v
    rules = [
        ("TIME_EXIT", _rule_time_exit),
        ("EVIDENCE_DECAY_EXIT", _rule_evidence_decay),
        ("VOLATILITY_TRAIL_EXIT", _rule_volatility_trail),
        ("TARGET_TIGHTEN_EXIT", _rule_target_tighten),
        ("LATE_SESSION_EXIT", _rule_late_session),
        ("EOD_SAFETY_EXIT", _rule_eod_safety),
    ]
    triggered = []
    details = {}
    for name, rule_fn in rules:
        rule_result = rule_fn(position, merged)
        details[name] = rule_result
        if rule_result.get("triggered"):
            triggered.append((name, EXIT_PRIORITIES.get(name, 0), rule_result))
    if triggered:
        triggered.sort(key=lambda x: x[1], reverse=True)
        best_name, best_priority, best_result = triggered[0]
        result["exit_signal"] = True
        result["exit_reason"] = best_name
        result["exit_priority"] = best_priority
        result["recommended_price"] = best_result.get("recommended_price")
        result["rule_hits"] = [t[0] for t in triggered]
        result["rule_details"] = details
    else:
        result["rule_details"] = details
    return result
