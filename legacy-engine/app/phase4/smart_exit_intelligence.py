from copy import deepcopy
from typing import Any

SECTION_NAME = "SMART_EXIT_INTELLIGENCE"
ADVISORY_ONLY = True

_ACTIONABLE_TERMS = frozenset({
    "replace now", "apply replacement", "execute swap", "swap now",
    "trade now", "place order", "send order", "modify order",
    "cancel order", "buy now", "sell now", "exit now", "close now",
    "square off now", "place exit", "send exit", "execute exit",
    "enter now", "approve entry", "take trade",
})


def safe_dict(value: Any) -> dict:
    if isinstance(value, dict):
        return value
    return {}


def safe_list(value: Any) -> list:
    if isinstance(value, list):
        return value
    return []


def safe_str(value: Any, default: str = "") -> str:
    if value is None:
        return default
    try:
        return str(value)
    except Exception:
        return default


def _sanitize_text(value: Any, default: str = "") -> str:
    text = safe_str(value, default)
    if not text:
        return text
    lower = text.lower()
    for term in _ACTIONABLE_TERMS:
        if term in lower:
            return "[advisory text sanitized]"
    return text


def _sanitize_list(values: Any) -> list[str]:
    result: list[str] = []
    for item in safe_list(values):
        s = safe_str(item)
        if s:
            result.append(_sanitize_text(s))
    return result


def _contains_actionable(text: str) -> bool:
    lower = text.lower()
    for term in _ACTIONABLE_TERMS:
        if term in lower:
            return True
    return False


def _extract_exit_pressure(se: dict) -> str:
    if not isinstance(se, dict):
        return "UNKNOWN"
    for key in ("exit_pressure", "pressure", "exit_urgency", "urgency"):
        val = se.get(key)
        if isinstance(val, str):
            upper = val.upper()
            if upper in ("NONE", "LOW", "MEDIUM", "HIGH"):
                return upper
    return "UNKNOWN"


def _extract_items(
    se: dict,
    position: dict,
    *keys: str,
) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for container in (se, position):
        if not isinstance(container, dict):
            continue
        for key in keys:
            val = container.get(key)
            if isinstance(val, list):
                for item in val:
                    sv = _sanitize_text(item)
                    if sv and sv not in seen:
                        seen.add(sv)
                        result.append(sv)
            elif isinstance(val, str) and val.strip():
                sv = _sanitize_text(val)
                if sv and sv not in seen:
                    seen.add(sv)
                    result.append(sv)
    return result


def build_smart_exit_intelligence(
    *,
    smart_exit: dict | None = None,
    position: dict | None = None,
    market_context: dict | None = None,
    trade_quality: dict | None = None,
    execution_quality: dict | None = None,
    warnings: list | None = None,
) -> dict:
    se = deepcopy(safe_dict(smart_exit))
    pos = deepcopy(safe_dict(position))
    ctx = deepcopy(safe_dict(market_context))
    tq = deepcopy(safe_dict(trade_quality))
    eq = deepcopy(safe_dict(execution_quality))
    input_warnings = list(safe_list(warnings))

    has_meaningful_artifact = bool(se or pos or ctx or tq or eq)

    exit_pressure = _extract_exit_pressure(se)

    symbol = _sanitize_text("")
    for container in (pos, se, ctx):
        if not isinstance(container, dict):
            continue
        for key in ("symbol", "trading_symbol"):
            val = container.get(key)
            if isinstance(val, str) and val.strip():
                symbol = _sanitize_text(val)
                break
        if symbol:
            break

    profit_protection = _extract_items(
        se, pos, "profit_protection", "profit_protect", "protect_profit",
    )
    trend_decay = _extract_items(
        se, pos, "trend_decay", "decay", "trend_weakness",
    )
    reversal_risk = _extract_items(
        se, pos, "reversal_risk", "reversal", "reversal_signals",
    )
    time_decay = _extract_items(
        se, pos, "time_decay", "time_risk", "theta_decay",
    )
    stale_position_risk = _extract_items(
        se, pos, "stale_position_risk", "stale_risk", "aged",
    )

    all_warnings: list[str] = []
    seen_warnings: set[str] = set()
    for item in input_warnings:
        ws = _sanitize_text(item)
        if ws and ws not in seen_warnings:
            seen_warnings.add(ws)
            all_warnings.append(ws)

    for container in (se, pos, ctx, tq, eq):
        if not isinstance(container, dict):
            continue
        for item in safe_list(container.get("warnings")):
            ws = _sanitize_text(item)
            if ws and ws not in seen_warnings:
                seen_warnings.add(ws)
                all_warnings.append(ws)

    operator_review_points: list[str] = []
    seen: set[str] = set()
    for lst in (profit_protection, trend_decay, reversal_risk, time_decay, stale_position_risk):
        for item in lst:
            if item not in seen:
                seen.add(item)
                operator_review_points.append(item)
    for w in all_warnings:
        if w not in seen:
            seen.add(w)
            operator_review_points.append(w)

    has_pressure = exit_pressure in ("HIGH", "MEDIUM")
    has_stale = bool(stale_position_risk)
    has_reversal = bool(reversal_risk)
    has_time_decay = bool(time_decay)
    has_warn_signal = bool(all_warnings)

    if not has_meaningful_artifact:
        status = "DATA_INSUFFICIENT"
        exit_quality_state = "INSUFFICIENT"
    elif has_pressure or has_stale or has_reversal or has_time_decay or has_warn_signal:
        status = "WARN"
        if has_pressure and exit_pressure == "HIGH":
            exit_quality_state = "RISK_REVIEW"
        else:
            exit_quality_state = "REVIEW"
    else:
        status = "READY"
        exit_quality_state = "STABLE"

    summary_parts: list[str] = ["Smart exit intelligence advisory"]
    if symbol:
        summary_parts.append(f"symbol={symbol}")
    summary_parts.append(f"state={exit_quality_state}")
    summary_parts.append(f"pressure={exit_pressure}")
    if operator_review_points:
        summary_parts.append(f"review_items={len(operator_review_points)}")
    if all_warnings:
        summary_parts.append(f"warnings={len(all_warnings)}")

    summary = " | ".join(summary_parts)
    if _contains_actionable(summary):
        summary = "[advisory text sanitized]"

    return {
        "section_name": SECTION_NAME,
        "status": status,
        "summary": summary,
        "exit_quality_state": exit_quality_state,
        "exit_pressure": exit_pressure,
        "profit_protection": profit_protection,
        "trend_decay": trend_decay,
        "reversal_risk": reversal_risk,
        "time_decay": time_decay,
        "stale_position_risk": stale_position_risk,
        "operator_review_points": operator_review_points,
        "warnings": all_warnings,
        "advisory_only": True,
        "execution_action": "NONE",
    }


def summarize_smart_exit_intelligence(section: dict | None = None) -> str:
    if not isinstance(section, dict) or not section:
        return "SMART_EXIT_INTELLIGENCE: no data"

    status = _sanitize_text(section.get("status"), "?")
    eq_state = _sanitize_text(section.get("exit_quality_state"), "?")
    pressure = _sanitize_text(section.get("exit_pressure"), "?")
    symbol = _sanitize_text(section.get("symbol"), "")
    profit = _sanitize_list(section.get("profit_protection"))
    trend = _sanitize_list(section.get("trend_decay"))
    reversal = _sanitize_list(section.get("reversal_risk"))
    time_d = _sanitize_list(section.get("time_decay"))
    stale = _sanitize_list(section.get("stale_position_risk"))
    review_pts = _sanitize_list(section.get("operator_review_points"))
    warns = _sanitize_list(section.get("warnings"))

    summary = _sanitize_text(section.get("summary"), "")
    lines: list[str] = [f"Smart Exit Intelligence: {status}"]
    if summary:
        lines.append(f"  Summary: {summary}")
    sym_part = f"  Symbol: {symbol} | " if symbol else "  "
    lines.append(f"{sym_part}State: {eq_state} | Pressure: {pressure}")
    if profit:
        lines.append(f"  Profit protection ({len(profit)}): {'; '.join(profit[:3])}")
    if trend:
        lines.append(f"  Trend decay ({len(trend)}): {'; '.join(trend[:3])}")
    if reversal:
        lines.append(f"  Reversal risk ({len(reversal)}): {'; '.join(reversal[:3])}")
    if time_d:
        lines.append(f"  Time decay ({len(time_d)}): {'; '.join(time_d[:3])}")
    if stale:
        lines.append(f"  Stale risk ({len(stale)}): {'; '.join(stale[:3])}")
    if review_pts:
        lines.append(f"  Review ({len(review_pts)}): {'; '.join(review_pts[:3])}")
    if warns:
        lines.append(f"  Warnings ({len(warns)}): {'; '.join(warns[:3])}")
    lines.append("  Advisory only — no execution action.")

    result = "\n".join(lines)
    if _contains_actionable(result):
        result = (
            "SMART_EXIT_INTELLIGENCE: [advisory text sanitized]\n"
            "  Advisory only — no execution action."
        )
    return result
