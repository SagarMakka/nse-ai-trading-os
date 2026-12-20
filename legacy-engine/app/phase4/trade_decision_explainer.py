from copy import deepcopy
from typing import Any

SECTION_NAME = "TRADE_DECISION_EXPLAINER"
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


def _extract_strategy_name(
    strategy: dict,
    playbook_route: dict,
    evidence_board: dict,
) -> str:
    for container in (strategy, playbook_route, evidence_board):
        if not isinstance(container, dict):
            continue
        for key in ("strategy_name", "name", "playbook_id", "playbook_family", "strategy_id"):
            val = container.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
    return ""


def build_trade_decision_explanation(
    *,
    trade_quality: dict | None = None,
    execution_quality: dict | None = None,
    strategy: dict | None = None,
    evidence_board: dict | None = None,
    market_regime: dict | None = None,
    current_day_pulse: dict | None = None,
    playbook_route: dict | None = None,
    warnings: list | None = None,
) -> dict:
    tq = deepcopy(safe_dict(trade_quality))
    eq = deepcopy(safe_dict(execution_quality))
    strat = deepcopy(safe_dict(strategy))
    evidence = deepcopy(safe_dict(evidence_board))
    regime = deepcopy(safe_dict(market_regime))
    pulse = deepcopy(safe_dict(current_day_pulse))
    pb_route = deepcopy(safe_dict(playbook_route))
    input_warnings = list(safe_list(warnings))

    has_meaningful_artifact = bool(
        tq or eq or strat or evidence or regime or pulse or pb_route
    )

    quality_score = None
    if isinstance(tq, dict):
        for key in ("score", "quality_score", "trade_quality_score"):
            val = tq.get(key)
            if isinstance(val, (int, float)):
                quality_score = val
                break

    execution_quality_score = None
    if isinstance(eq, dict):
        for key in ("score", "quality_score", "execution_quality_score"):
            val = eq.get(key)
            if isinstance(val, (int, float)):
                execution_quality_score = val
                break

    strategy_name = _sanitize_text(_extract_strategy_name(strat, pb_route, evidence))

    all_warnings: list[str] = []
    seen_warnings: set[str] = set()
    for item in input_warnings:
        ws = _sanitize_text(item)
        if ws and ws not in seen_warnings:
            seen_warnings.add(ws)
            all_warnings.append(ws)

    supporting_reasons: list[str] = []
    weaknesses: list[str] = []
    blockers: list[str] = []
    diagnostics: list[str] = []
    operator_review_points: list[str] = []
    seen: set[str] = set()
    seen_op: set[str] = set()

    for container, positive_keys in [
        (tq, ("supporting_factors", "positives", "strengths", "confluence", "evidence")),
        (eq, ("supporting_factors", "positives", "strengths", "confluence", "evidence")),
        (strat, ("supporting_factors", "positives", "strengths", "confluence", "evidence")),
        (evidence, ("supporting_factors", "positives", "strengths", "confluence", "evidence")),
        (regime, ("regime",)),
        (pulse, ("pulse_status",)),
    ]:
        if not isinstance(container, dict):
            continue
        for key in positive_keys:
            val = container.get(key)
            if isinstance(val, str) and val.strip():
                sv = _sanitize_text(val)
                if sv and sv not in seen:
                    seen.add(sv)
                    supporting_reasons.append(sv)
            elif isinstance(val, list):
                for item in val:
                    sv = _sanitize_text(item)
                    if sv and sv not in seen:
                        seen.add(sv)
                        supporting_reasons.append(sv)

    for container, negative_keys in [
        (tq, ("weaknesses", "negatives", "warnings")),
        (eq, ("weaknesses", "negatives", "warnings")),
        (strat, ("weaknesses", "negatives", "warnings")),
        (evidence, ("weaknesses", "negatives", "warnings")),
    ]:
        if not isinstance(container, dict):
            continue
        for key in negative_keys:
            val = container.get(key)
            if isinstance(val, str) and val.strip():
                sv = _sanitize_text(val)
                if sv and sv not in seen:
                    seen.add(sv)
                    weaknesses.append(sv)
            elif isinstance(val, list):
                for item in val:
                    sv = _sanitize_text(item)
                    if sv and sv not in seen:
                        seen.add(sv)
                        weaknesses.append(sv)

    for container, blocker_keys in [
        (tq, ("blockers", "rejection_reasons", "missing_evidence")),
        (eq, ("blockers", "rejection_reasons", "missing_evidence")),
        (strat, ("blockers", "rejection_reasons", "missing_evidence")),
        (evidence, ("blockers", "rejection_reasons", "missing_evidence")),
        (pb_route, ("blockers", "warnings")),
    ]:
        if not isinstance(container, dict):
            continue
        for key in blocker_keys:
            val = container.get(key)
            if isinstance(val, list):
                for item in val:
                    sv = _sanitize_text(item)
                    if sv and sv not in seen:
                        seen.add(sv)
                        blockers.append(sv)

    if isinstance(tq, dict):
        for item in safe_list(tq.get("warnings")):
            ws = _sanitize_text(item)
            if ws and ws not in seen_warnings:
                seen_warnings.add(ws)
                all_warnings.append(ws)

    if strategy_name:
        diag = f"Strategy: {strategy_name}"
        if diag not in seen:
            seen.add(diag)
            diagnostics.append(diag)

    if isinstance(regime, dict):
        regime_type = regime.get("regime")
        if isinstance(regime_type, str) and regime_type.strip():
            diag = f"Regime: {_sanitize_text(regime_type)}"
            if diag not in seen:
                seen.add(diag)
                diagnostics.append(diag)

    if isinstance(pulse, dict):
        pulse_st = pulse.get("pulse_status")
        if isinstance(pulse_st, str) and pulse_st.strip():
            diag = f"Pulse: {_sanitize_text(pulse_st)}"
            if diag not in seen:
                seen.add(diag)
                diagnostics.append(diag)

    for b in blockers:
        if isinstance(b, str) and b not in seen_op:
            seen_op.add(b)
            operator_review_points.append(b)

    for w in weaknesses[:3]:
        if isinstance(w, str) and w not in seen_op:
            seen_op.add(w)
            operator_review_points.append(w)

    for w in all_warnings:
        if isinstance(w, str) and w not in seen_op:
            seen_op.add(w)
            operator_review_points.append(w)

    has_blocker = bool(blockers)
    has_weakness = bool(weaknesses)
    has_warn_signal = bool(all_warnings)

    rejected_status = False
    for container in (tq, eq, strat, evidence, pb_route):
        if not isinstance(container, dict):
            continue
        raw_status = str(container.get("status", "")).upper()
        if raw_status in ("REJECTED", "BLOCKED", "DEGRADED"):
            rejected_status = True
            break

    if not has_meaningful_artifact:
        status = "DATA_INSUFFICIENT"
        decision_quality_state = "INSUFFICIENT"
    elif has_blocker or rejected_status or has_weakness or has_warn_signal:
        status = "WARN"
        if rejected_status:
            decision_quality_state = "WEAK"
        elif has_blocker:
            decision_quality_state = "WEAK"
        else:
            decision_quality_state = "REVIEW"
    else:
        status = "READY"
        decision_quality_state = "STABLE"

    summary_parts: list[str] = ["Trade decision explainer advisory"]
    if strategy_name:
        summary_parts.append(f"strategy={strategy_name}")
    summary_parts.append(f"state={decision_quality_state}")
    if quality_score is not None:
        summary_parts.append(f"quality_score={quality_score}")
    if execution_quality_score is not None:
        summary_parts.append(f"exec_score={execution_quality_score}")
    if supporting_reasons:
        summary_parts.append(f"reasons={len(supporting_reasons)}")
    if blockers:
        summary_parts.append(f"blockers={len(blockers)}")
    if all_warnings:
        summary_parts.append(f"warnings={len(all_warnings)}")

    summary = " | ".join(summary_parts)
    if _contains_actionable(summary):
        summary = "[advisory text sanitized]"

    return {
        "section_name": SECTION_NAME,
        "status": status,
        "summary": summary,
        "decision_quality_state": decision_quality_state,
        "quality_score": quality_score,
        "execution_quality_score": execution_quality_score,
        "strategy_name": strategy_name,
        "supporting_reasons": supporting_reasons,
        "weaknesses": weaknesses,
        "blockers": blockers,
        "diagnostics": diagnostics,
        "operator_review_points": operator_review_points,
        "warnings": all_warnings,
        "advisory_only": True,
        "execution_action": "NONE",
    }


def summarize_trade_decision_explanation(section: dict | None = None) -> str:
    if not isinstance(section, dict) or not section:
        return "TRADE_DECISION_EXPLAINER: no data"

    status = _sanitize_text(section.get("status"), "?")
    state = _sanitize_text(section.get("decision_quality_state"), "?")
    strat = _sanitize_text(section.get("strategy_name"), "?")
    qs = section.get("quality_score")
    qs_str = _sanitize_text(str(qs)) if qs is not None else "N/A"
    eqs = section.get("execution_quality_score")
    eqs_str = _sanitize_text(str(eqs)) if eqs is not None else "N/A"
    reasons = _sanitize_list(section.get("supporting_reasons"))
    weaknesses = _sanitize_list(section.get("weaknesses"))
    blockers = _sanitize_list(section.get("blockers"))
    diagnostics = _sanitize_list(section.get("diagnostics"))
    review_pts = _sanitize_list(section.get("operator_review_points"))
    warns = _sanitize_list(section.get("warnings"))

    summary = _sanitize_text(section.get("summary"), "")
    lines: list[str] = [f"Trade Decision Explainer: {status}"]
    if summary:
        lines.append(f"  Summary: {summary}")
    lines.append(f"  Strategy: {strat} | State: {state} | Score: {qs_str} | Exec: {eqs_str}")
    if reasons:
        lines.append(f"  Reasons ({len(reasons)}): {'; '.join(reasons[:3])}")
    if weaknesses:
        lines.append(f"  Weaknesses ({len(weaknesses)}): {'; '.join(weaknesses[:3])}")
    if blockers:
        lines.append(f"  Blockers ({len(blockers)}): {'; '.join(blockers[:3])}")
    if diagnostics:
        lines.append(f"  Diagnostics ({len(diagnostics)}): {'; '.join(diagnostics[:3])}")
    if review_pts:
        lines.append(f"  Review ({len(review_pts)}): {'; '.join(review_pts[:3])}")
    if warns:
        lines.append(f"  Warnings ({len(warns)}): {'; '.join(warns[:3])}")
    lines.append("  Advisory only — no execution action.")

    result = "\n".join(lines)
    if _contains_actionable(result):
        result = (
            "TRADE_DECISION_EXPLAINER: [advisory text sanitized]\n"
            "  Advisory only — no execution action."
        )
    return result
