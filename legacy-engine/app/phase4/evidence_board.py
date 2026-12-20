from __future__ import annotations

from typing import Any

MODEL_VERSION = "EVIDENCE_BOARD_V1"

_BLOCKING_RISK_STATUSES = {"BLOCKING", "BLOCKED", "REJECTED", "FAILED", "FAIL"}
_WEAK_TRADE_GRADES = {"D", "UNKNOWN"}
_LOW_REGIME_QUALITIES = {"LOW", "DATA_INSUFFICIENT"}


def safe_float(value: Any, default: float | None = None) -> float | None:
    if value is None:
        return default
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def safe_str(value: Any, default: str = "") -> str:
    if value is None:
        return default
    try:
        return str(value)
    except Exception:
        return default


def safe_list(value: Any, default: list | None = None) -> list:
    if value is None:
        return default if default is not None else []
    if isinstance(value, list):
        return value
    return default if default is not None else []


def _pick(container: dict, *keys: str) -> Any:
    for k in keys:
        v = container.get(k)
        if v is not None:
            return v
    return None


def _make_empty_result() -> dict:
    return {
        "model_version": MODEL_VERSION,
        "symbol": "",
        "decision": "",
        "status": "UNKNOWN",
        "primary_reason": "Insufficient input data to build evidence board",
        "evidence": [],
        "blockers": [],
        "warnings": ["NO_INPUT_DATA"],
        "scores": {
            "candidate_score": None,
            "trade_quality_score": None,
            "execution_quality_score": None,
            "regime_confidence": None,
        },
        "regime": {
            "regime": "DATA_INSUFFICIENT",
            "quality": "DATA_INSUFFICIENT",
            "allowed_playbooks": [],
            "blocked_playbooks": [],
        },
        "quality": {
            "trade_quality_grade": "",
            "execution_quality_flags": [],
            "advisory_only": True,
        },
        "risk": {
            "risk_status": "UNKNOWN",
            "risk_reasons": [],
        },
        "next_best_action": "Collect more evidence before action",
        "advisory_only": True,
    }


def build_evidence_board(
    candidate: dict[str, Any] | None = None,
    regime: dict[str, Any] | None = None,
    trade_quality: dict[str, Any] | None = None,
    execution_quality: dict[str, Any] | None = None,
    risk: dict[str, Any] | None = None,
    blockers: list[str] | None = None,
) -> dict:
    cand = candidate or {}
    reg = regime or {}
    tq = trade_quality or {}
    eq = execution_quality or {}
    rsk = risk or {}
    blk_list = list(safe_list(blockers))

    has_real_input = bool(candidate) or bool(regime) or bool(trade_quality) or bool(execution_quality) or bool(risk) or bool(blockers)

    symbol = safe_str(_pick(cand, "symbol", "ticker", "name"))
    decision = safe_str(_pick(cand, "direction", "side", "decision"))

    evidence: list[str] = []
    board_warnings: list[str] = []
    board_blockers: list[str] = []

    candidate_score_val = safe_float(_pick(cand, "confidence", "score", "final_strategy_score", "strategy_score"))
    trade_quality_score_val = safe_float(_pick(tq, "score", "trade_quality_score", "advisory_score"))
    execution_quality_score_val = safe_float(_pick(eq, "score", "execution_score", "execution_quality_score"))
    regime_confidence_val = safe_float(_pick(reg, "confidence", "regime_confidence"))

    trade_quality_grade = safe_str(_pick(tq, "grade", "trade_quality_grade", "quality_grade"))
    execution_quality_flags = list(safe_list(_pick(eq, "flags", "execution_quality_flags", "warnings", "issues")))

    regime_str = safe_str(_pick(reg, "regime"), "DATA_INSUFFICIENT")
    regime_quality = safe_str(_pick(reg, "regime_quality"), "DATA_INSUFFICIENT")
    allowed_playbooks = list(safe_list(_pick(reg, "allowed_playbooks")))
    blocked_playbooks = list(safe_list(_pick(reg, "blocked_playbooks")))

    risk_status = safe_str(_pick(rsk, "risk_status", "status"), "UNKNOWN")
    risk_reasons = list(safe_list(_pick(rsk, "reasons", "risk_reasons", "blockers", "details")))

    if symbol:
        evidence.append(f"Symbol: {symbol}")
    if decision:
        evidence.append(f"Direction: {decision}")

    if candidate_score_val is not None:
        evidence.append(f"Candidate confidence: {candidate_score_val:.1f}")
        if candidate_score_val < 40:
            board_warnings.append(f"Low candidate confidence ({candidate_score_val:.1f})")
        elif candidate_score_val >= 70:
            evidence.append("Candidate confidence is strong")

    if trade_quality_score_val is not None:
        evidence.append(f"Trade quality score: {trade_quality_score_val:.1f}")
        if trade_quality_grade:
            evidence.append(f"Trade quality grade: {trade_quality_grade}")

    if regime_confidence_val is not None:
        evidence.append(f"Regime confidence: {regime_confidence_val:.1f}")

    if execution_quality_score_val is not None:
        evidence.append(f"Execution quality score: {execution_quality_score_val:.1f}")

    for b in blk_list:
        b_str = safe_str(b)
        if b_str and b_str not in board_blockers:
            board_blockers.append(b_str)

    for r in risk_reasons:
        r_str = safe_str(r)
        if r_str and r_str not in board_blockers:
            board_blockers.append(r_str)

    if risk_status.upper() in _BLOCKING_RISK_STATUSES:
        if risk_status not in board_blockers:
            board_blockers.append(f"Risk status: {risk_status}")

    if trade_quality_grade.upper() in _WEAK_TRADE_GRADES:
        board_warnings.append(f"Weak trade quality grade: {trade_quality_grade}")
    if trade_quality_score_val is not None and trade_quality_score_val < 40:
        board_warnings.append(f"Low trade quality score: {trade_quality_score_val:.1f}")
    if regime_quality.upper() in _LOW_REGIME_QUALITIES:
        board_warnings.append(f"Low regime quality: {regime_quality}")
    if regime_confidence_val is not None and regime_confidence_val < 40:
        board_warnings.append(f"Low regime confidence: {regime_confidence_val:.1f}")

    regime_evidence = safe_list(_pick(reg, "evidence"))
    for e in regime_evidence:
        e_str = safe_str(e)
        if e_str and e_str not in evidence:
            evidence.append(e_str)

    regime_warnings = safe_list(_pick(reg, "warnings"))
    for w in regime_warnings:
        w_str = safe_str(w)
        if w_str and w_str not in board_warnings and w_str not in evidence:
            board_warnings.append(w_str)

    if execution_quality_flags:
        for flag in execution_quality_flags:
            f_str = safe_str(flag)
            if f_str and f_str not in board_warnings:
                board_warnings.append(f_str)

    if execution_quality_score_val is not None and execution_quality_score_val < 40:
        board_warnings.append(f"Low execution quality score: {execution_quality_score_val:.1f}")

    if not has_real_input and not board_blockers and not symbol:
        return _make_empty_result()

    if board_blockers:
        status = "BLOCKING"
        primary_reason = board_blockers[0]
    elif board_warnings:
        status = "WARNING"
        primary_reason = board_warnings[0]
        if not board_warnings:
            primary_reason = "Setup has warnings"
    elif evidence:
        status = "PASS"
        primary_reason = "Setup evidence is positive"
    else:
        status = "UNKNOWN"
        primary_reason = "Insufficient input data to build evidence board"

    if status == "BLOCKING":
        next_action = "Review blockers before next cycle"
    elif status == "WARNING":
        next_action = "Wait for stronger confirmation"
    elif status == "PASS":
        next_action = "Monitor setup through existing paper gates"
    else:
        next_action = "Collect more evidence before action"

    return {
        "model_version": MODEL_VERSION,
        "symbol": symbol,
        "decision": decision,
        "status": status,
        "primary_reason": primary_reason,
        "evidence": evidence,
        "blockers": board_blockers,
        "warnings": board_warnings,
        "scores": {
            "candidate_score": candidate_score_val,
            "trade_quality_score": trade_quality_score_val,
            "execution_quality_score": execution_quality_score_val,
            "regime_confidence": regime_confidence_val,
        },
        "regime": {
            "regime": regime_str,
            "quality": regime_quality,
            "allowed_playbooks": allowed_playbooks,
            "blocked_playbooks": blocked_playbooks,
        },
        "quality": {
            "trade_quality_grade": trade_quality_grade,
            "execution_quality_flags": execution_quality_flags,
            "advisory_only": True,
        },
        "risk": {
            "risk_status": risk_status,
            "risk_reasons": risk_reasons,
        },
        "next_best_action": next_action,
        "advisory_only": True,
    }


def summarize_evidence_board(board: dict) -> str:
    if not isinstance(board, dict):
        return "EVIDENCE_BOARD: no data"
    symbol = safe_str(board.get("symbol"), "?")
    status = safe_str(board.get("status"), "?")
    decision = safe_str(board.get("decision"), "?")
    reason = safe_str(board.get("primary_reason"), "")
    blockers = safe_list(board.get("blockers"))
    warnings = safe_list(board.get("warnings"))
    parts = [f"Symbol: {symbol}", f"Decision: {decision}", f"Status: {status}"]
    if reason:
        parts.append(f"Reason: {reason}")
    if blockers:
        parts.append(f"Blockers: {'; '.join(blockers)}")
    if warnings:
        parts.append(f"Warnings: {'; '.join(warnings)}")
    return " | ".join(parts)
