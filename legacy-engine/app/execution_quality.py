MODEL_VERSION = "EXECUTION_QUALITY_AUDIT_V1"


def safe_float(value, default=None):
    if value is None:
        return default
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def safe_str(value, default=""):
    if value is None:
        return default
    try:
        return str(value)
    except Exception:
        return default


def normalize_side(value):
    d = safe_str(value, "").upper()
    if d in ("BUY", "LONG"):
        return "BUY"
    if d in ("SELL", "SHORT"):
        return "SELL"
    return ""


def _resolve_intended_entry(order, position, candidate):
    if order is not None:
        val = order.get("intended_entry") or order.get("intended_entry_price")
        if val is not None:
            return safe_float(val)
    if candidate is not None:
        val = candidate.get("entry_price")
        if val is not None:
            return safe_float(val)
    if position is not None:
        val = position.get("intended_entry")
        if val is not None:
            return safe_float(val)
    return None


def _resolve_actual_entry(order, position):
    if order is not None:
        val = order.get("simulated_fill_price") or order.get("entry_price")
        if val is not None:
            return safe_float(val)
    if position is not None:
        val = position.get("entry_price")
        if val is not None:
            return safe_float(val)
    return None


def _compute_slippage_bps(intended_entry, actual_entry, side):
    if intended_entry is None or actual_entry is None or intended_entry == 0:
        return None
    diff_pct = abs(actual_entry - intended_entry) / abs(intended_entry)
    return round(diff_pct * 10000, 4)


def _entry_slippage_abs(order, intended_entry, actual_entry):
    if order is not None:
        val = order.get("entry_slippage_abs")
        if val is not None:
            return safe_float(val)
    if intended_entry is not None and actual_entry is not None:
        return round(abs(actual_entry - intended_entry), 4)
    return None


def _entry_slippage_bps(order, intended_entry, actual_entry, side):
    if order is not None:
        val = order.get("entry_slippage_bps")
        if val is not None:
            return safe_float(val)
    return _compute_slippage_bps(intended_entry, actual_entry, side)


def _resolve_spread_pct(order, candidate, position):
    for source in (order, candidate, position):
        if source is not None:
            val = source.get("spread_pct")
            if val is not None:
                return safe_float(val)
    return None


def _resolve_spread_to_sl_ratio(order, candidate, position):
    for source in (order, candidate, position):
        if source is not None:
            val = source.get("spread_to_sl_ratio")
            if val is not None:
                return safe_float(val)
    return None


def _derive_fill_quality(intended_entry, actual_entry, entry_slippage_bps_val, spread_pct):
    if intended_entry is None or actual_entry is None or entry_slippage_bps_val is None or spread_pct is None:
        return "UNKNOWN"
    if entry_slippage_bps_val <= 5 and spread_pct <= 0.05:
        return "GOOD"
    if entry_slippage_bps_val <= 15 and spread_pct <= 0.15:
        return "ACCEPTABLE"
    return "POOR"


def _resolve_post_fill_status(order, close_context):
    for source in (order, close_context):
        if source is not None:
            val = source.get("post_fill_safety_status") or source.get("post_fill_status")
            if val is not None:
                return safe_str(val)
    return "UNKNOWN"


def _resolve_post_fill_rejection_reason(order, close_context):
    for source in (order, close_context):
        if source is not None:
            val = source.get("entry_rejected_reason") or source.get("post_fill_rejection_reason")
            if val is not None:
                return safe_str(val) or None
    return None


def _resolve_exit_reason(close_context, position, order):
    for source in (close_context, position, order):
        if source is not None:
            val = source.get("exit_reason")
            if val is not None:
                return safe_str(val) or None
    return None


def _resolve_smart_exit_reason(close_context, position):
    if close_context is not None:
        val = close_context.get("smart_exit_reason")
        if val is not None:
            return safe_str(val) or None
    if position is not None:
        meta = position.get("smart_exit_metadata")
        if isinstance(meta, dict):
            val = meta.get("exit_reason") or meta.get("reason")
            if val is not None:
                return safe_str(val) or None
        val = position.get("smart_exit_reason")
        if val is not None:
            return safe_str(val) or None
    return None


def _resolve_exit_price(close_context, position, order):
    for source in (close_context, position, order):
        if source is not None:
            val = source.get("exit_price")
            if val is not None:
                return safe_float(val)
    return None


def _resolve_pnl_field(field, close_context, position, order):
    for source in (close_context, position, order):
        if source is not None:
            val = source.get(field)
            if val is not None:
                return safe_float(val)
    return None


def _resolve_pnl_basis(close_context, position, order):
    for source in (close_context, position, order):
        if source is not None:
            val = source.get("pnl_basis")
            if val is not None:
                return safe_str(val) or None
    return None


def _quality_flags(snapshot):
    flags = []
    if snapshot.get("intended_entry") is None:
        flags.append("MISSING_INTENDED_ENTRY")
    if snapshot.get("actual_entry") is None:
        flags.append("MISSING_ACTUAL_ENTRY")
    if snapshot.get("entry_slippage_bps") is not None and snapshot["entry_slippage_bps"] > 15:
        flags.append("HIGH_SLIPPAGE")
    if snapshot.get("spread_pct") is not None and snapshot["spread_pct"] > 0.15:
        flags.append("HIGH_SPREAD")
    if snapshot.get("spread_to_sl_ratio") is not None and snapshot["spread_to_sl_ratio"] > 0.5:
        flags.append("SPREAD_CONSUMES_STOP")
    if snapshot.get("post_fill_status") == "FAIL":
        flags.append("POST_FILL_REJECTED")
    if snapshot.get("smart_exit_reason") is not None:
        flags.append("SMART_EXIT_USED")
    er = snapshot.get("exit_reason") or ""
    if "EOD" in er:
        flags.append("EOD_FORCE_EXIT")
    if snapshot.get("gross_pnl") is None:
        flags.append("MISSING_PNL")
    if snapshot.get("pnl_basis") == "NET_AFTER_PAPER_CHARGES":
        flags.append("NET_AFTER_CHARGES")
    if snapshot.get("fill_quality") == "UNKNOWN":
        flags.append("UNKNOWN_FILL_QUALITY")
    return flags


def execution_quality_snapshot(order=None, position=None, candidate=None, close_context=None):
    intended_entry = _resolve_intended_entry(order, position, candidate)
    actual_entry = _resolve_actual_entry(order, position)
    entry_slippage_abs = _entry_slippage_abs(order, intended_entry, actual_entry)

    side = normalize_side(
        close_context.get("side") or close_context.get("direction")
        if close_context is not None else None
    ) or normalize_side(
        position.get("direction") or position.get("side")
        if position is not None else None
    ) or normalize_side(
        order.get("side") or order.get("direction")
        if order is not None else None
    ) or normalize_side(
        candidate.get("direction") or candidate.get("side")
        if candidate is not None else None
    )

    entry_slippage_bps_val = _entry_slippage_bps(order, intended_entry, actual_entry, side)
    spread_pct = _resolve_spread_pct(order, candidate, position)
    spread_to_sl_ratio = _resolve_spread_to_sl_ratio(order, candidate, position)

    fill_quality = None
    if order is not None and order.get("fill_quality") is not None:
        fill_quality = safe_str(order["fill_quality"])
    else:
        fill_quality = _derive_fill_quality(intended_entry, actual_entry, entry_slippage_bps_val, spread_pct)

    post_fill_status = _resolve_post_fill_status(order, close_context)
    post_fill_rejection_reason = _resolve_post_fill_rejection_reason(order, close_context)
    exit_reason = _resolve_exit_reason(close_context, position, order)
    smart_exit_reason = _resolve_smart_exit_reason(close_context, position)
    exit_price = _resolve_exit_price(close_context, position, order)

    gross_pnl = _resolve_pnl_field("gross_pnl", close_context, position, order)
    paper_charges = _resolve_pnl_field("paper_charges", close_context, position, order)
    net_pnl = _resolve_pnl_field("net_pnl", close_context, position, order)
    pnl_basis = _resolve_pnl_basis(close_context, position, order)

    symbol = None
    for source in (close_context, position, order, candidate):
        if source is not None:
            s = source.get("symbol")
            if s is not None:
                symbol = safe_str(s)
                break
    if symbol is None:
        symbol = ""

    snapshot = {
        "model_version": MODEL_VERSION,
        "symbol": symbol,
        "side": side,
        "intended_entry": intended_entry,
        "actual_entry": actual_entry,
        "entry_slippage_abs": entry_slippage_abs,
        "entry_slippage_bps": entry_slippage_bps_val,
        "spread_pct": spread_pct,
        "spread_to_sl_ratio": spread_to_sl_ratio,
        "fill_quality": fill_quality,
        "post_fill_status": post_fill_status,
        "post_fill_rejection_reason": post_fill_rejection_reason,
        "exit_reason": exit_reason,
        "smart_exit_reason": smart_exit_reason,
        "exit_price": exit_price,
        "gross_pnl": gross_pnl,
        "paper_charges": paper_charges,
        "net_pnl": net_pnl,
        "pnl_basis": pnl_basis,
        "execution_quality_score": 0.0,
        "quality_flags": [],
        "advisory_only": True,
    }

    scored = score_execution_quality(snapshot)
    snapshot["execution_quality_score"] = scored["score"]
    snapshot["quality_flags"] = _quality_flags(snapshot)

    return snapshot


def score_execution_quality(snapshot):
    score = 100.0

    if snapshot.get("intended_entry") is None:
        score -= 10
    if snapshot.get("actual_entry") is None:
        score -= 10

    fill_quality = snapshot.get("fill_quality")
    if fill_quality == "UNKNOWN":
        score -= 10
    elif fill_quality == "POOR":
        score -= 20
    elif fill_quality == "ACCEPTABLE":
        score -= 5

    entry_slippage_bps_val = snapshot.get("entry_slippage_bps")
    if entry_slippage_bps_val is not None and entry_slippage_bps_val > 15:
        score -= 15

    spread_pct = snapshot.get("spread_pct")
    if spread_pct is not None and spread_pct > 0.15:
        score -= 15

    spread_to_sl = snapshot.get("spread_to_sl_ratio")
    if spread_to_sl is not None and spread_to_sl > 0.5:
        score -= 20

    if snapshot.get("post_fill_status") == "FAIL":
        score -= 25

    if snapshot.get("gross_pnl") is None:
        score -= 5

    er = snapshot.get("exit_reason") or ""
    if "EOD" in er:
        score -= 5

    score = max(0.0, min(100.0, score))

    intended_entry = snapshot.get("intended_entry")
    actual_entry = snapshot.get("actual_entry")
    if intended_entry is None or actual_entry is None:
        grade = "UNKNOWN"
    elif score >= 85:
        grade = "A"
    elif score >= 70:
        grade = "B"
    elif score >= 50:
        grade = "C"
    else:
        grade = "D"

    return {
        "score": score,
        "grade": grade,
        "flags": _quality_flags(snapshot),
    }


def summarize_execution_quality(snapshot):
    grade = snapshot.get("execution_quality_score", "?")
    try:
        score_val = float(grade)
        score_display = f"{score_val:.0f}"
    except (TypeError, ValueError):
        score_display = "?"

    sco = score_execution_quality(snapshot)
    grade_str = sco.get("grade", "?")
    fq = snapshot.get("fill_quality", "?")
    flags = snapshot.get("quality_flags", [])
    flag_str = ",".join(flags[:3]) if flags else "none"
    summary = f"EXEC_QUALITY grade={grade_str} score={score_display} fill={fq} flags={flag_str}"
    if len(summary) > 200:
        summary = summary[:197] + "..."
    return summary
