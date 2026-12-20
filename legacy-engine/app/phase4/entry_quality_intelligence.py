from copy import deepcopy
from typing import Any

SECTION_NAME = "ENTRY_QUALITY_INTELLIGENCE"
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


def _extract_score(
    trade_quality: dict,
    setup_artifacts: dict,
    evidence_board: dict,
) -> float | int | None:
    for container in (trade_quality, setup_artifacts, evidence_board):
        if not isinstance(container, dict):
            continue
        for key in ("score", "quality_score", "trade_quality_score"):
            val = container.get(key)
            if isinstance(val, (int, float)):
                return val
    return None


def _extract_symbol(
    candidate: dict,
    setup_artifacts: dict,
) -> str:
    for container in (candidate, setup_artifacts):
        if not isinstance(container, dict):
            continue
        for key in ("symbol", "trading_symbol"):
            val = container.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
    return ""


def _extract_confluence(value: Any) -> list[str]:
    if isinstance(value, list):
        return _sanitize_list(value)
    return []


def build_entry_quality_intelligence(
    *,
    candidate: dict | None = None,
    setup_artifacts: dict | None = None,
    trade_quality: dict | None = None,
    evidence_board: dict | None = None,
    market_regime: dict | None = None,
    current_day_pulse: dict | None = None,
    warnings: list | None = None,
) -> dict:
    cand = deepcopy(safe_dict(candidate))
    setup = deepcopy(safe_dict(setup_artifacts))
    tq = deepcopy(safe_dict(trade_quality))
    evidence = deepcopy(safe_dict(evidence_board))
    regime = deepcopy(safe_dict(market_regime))
    pulse = deepcopy(safe_dict(current_day_pulse))
    input_warnings = list(safe_list(warnings))

    has_meaningful_artifact = bool(
        cand or setup or tq or evidence or regime or pulse
    )

    score = None
    if has_meaningful_artifact:
        score = _extract_score(tq, setup, evidence)

    candidate_symbol = _sanitize_text(_extract_symbol(cand, setup))

    confluence_evidence: list[str] = []
    missing_evidence: list[str] = []
    rejection_reasons: list[str] = []
    entry_review_points: list[str] = []
    seen: set[str] = set()

    for container, extract_keys in [
        (cand, ("confluence", "evidence", "supporting_factors", "positives", "strengths")),
        (setup, ("confluence", "evidence", "supporting_factors", "positives", "strengths")),
        (tq, ("confluence", "evidence", "supporting_factors", "positives", "strengths")),
        (evidence, ("confluence", "evidence", "supporting_factors", "positives", "strengths")),
    ]:
        if not isinstance(container, dict):
            continue
        for key in extract_keys:
            for item in _extract_confluence(container.get(key)):
                if item not in seen:
                    seen.add(item)
                    confluence_evidence.append(item)

    for container, extract_keys in [
        (cand, ("missing_evidence", "rejection_reasons", "blockers", "warnings", "reasons", "negatives")),
        (setup, ("missing_evidence", "rejection_reasons", "blockers", "warnings", "reasons", "negatives")),
        (tq, ("missing_evidence", "rejection_reasons", "blockers", "warnings", "reasons", "negatives")),
        (evidence, ("missing_evidence", "rejection_reasons", "blockers", "warnings", "reasons", "negatives")),
    ]:
        if not isinstance(container, dict):
            continue
        for key in extract_keys:
            for item in _extract_confluence(container.get(key)):
                if item not in seen:
                    seen.add(item)
                    missing_evidence.append(item)
                    rejection_reasons.append(item)

    all_warnings: list[str] = []
    seen_warnings: set[str] = set()
    for item in input_warnings:
        ws = _sanitize_text(item)
        if ws and ws not in seen_warnings:
            seen_warnings.add(ws)
            all_warnings.append(ws)

    for container in (cand, setup, tq, evidence):
        if not isinstance(container, dict):
            continue
        raw_warnings = safe_list(container.get("warnings"))
        for item in raw_warnings:
            ws = _sanitize_text(item)
            if ws and ws not in seen_warnings:
                seen_warnings.add(ws)
                all_warnings.append(ws)

    has_rejection = bool(rejection_reasons or missing_evidence)
    has_warn_signal = bool(all_warnings)
    weak_score = score is not None and isinstance(score, (int, float)) and score < 30

    if not has_meaningful_artifact:
        status = "DATA_INSUFFICIENT"
        entry_quality_state = "INSUFFICIENT"
    elif has_rejection or has_warn_signal or weak_score:
        status = "WARN"
        entry_quality_state = "REVIEW" if weak_score else "WEAK"
    else:
        status = "READY"
        entry_quality_state = "STABLE"

    if not has_meaningful_artifact:
        entry_quality_state = "INSUFFICIENT"
    elif has_rejection and not has_warn_signal and not weak_score:
        entry_quality_state = "REVIEW"

    if entry_quality_state == "INSUFFICIENT":
        pass

    if has_rejection:
        entry_quality_state = "REVIEW" if not weak_score else "WEAK"

    if has_rejection:
        for item in rejection_reasons:
            if item and isinstance(item, str) and item not in seen:
                seen.add(item)
                entry_review_points.append(item)

    if all_warnings:
        for w in all_warnings:
            if isinstance(w, str) and w not in seen:
                seen.add(w)
                entry_review_points.append(w)

    if weak_score and score is not None:
        msg = f"Weak entry score: {score}"
        if msg not in seen:
            seen.add(msg)
            entry_review_points.append(msg)

    summary_parts: list[str] = ["Entry quality intelligence advisory"]
    if candidate_symbol:
        summary_parts.append(f"symbol={candidate_symbol}")
    summary_parts.append(f"state={entry_quality_state}")
    if score is not None:
        summary_parts.append(f"score={score}")
    if confluence_evidence:
        summary_parts.append(f"confluence={len(confluence_evidence)}")
    if entry_review_points:
        summary_parts.append(f"review_points={len(entry_review_points)}")
    if all_warnings:
        summary_parts.append(f"warnings={len(all_warnings)}")

    summary = " | ".join(summary_parts)
    if _contains_actionable(summary):
        summary = "[advisory text sanitized]"

    return {
        "section_name": SECTION_NAME,
        "status": status,
        "summary": summary,
        "entry_quality_state": entry_quality_state,
        "entry_quality_score": score,
        "candidate_symbol": candidate_symbol,
        "confluence_evidence": confluence_evidence,
        "missing_evidence": missing_evidence,
        "rejection_reasons": rejection_reasons,
        "entry_review_points": entry_review_points,
        "warnings": all_warnings,
        "advisory_only": True,
        "execution_action": "NONE",
    }


def summarize_entry_quality_intelligence(section: dict | None = None) -> str:
    if not isinstance(section, dict) or not section:
        return "ENTRY_QUALITY_INTELLIGENCE: no data"

    status = _sanitize_text(section.get("status"), "?")
    state = _sanitize_text(section.get("entry_quality_state"), "?")
    symbol = _sanitize_text(section.get("candidate_symbol"), "?")
    score = section.get("entry_quality_score")
    score_str = _sanitize_text(str(score)) if score is not None else "N/A"
    confluence = _sanitize_list(section.get("confluence_evidence"))
    missing = _sanitize_list(section.get("missing_evidence"))
    rejection = _sanitize_list(section.get("rejection_reasons"))
    review_pts = _sanitize_list(section.get("entry_review_points"))
    warns = _sanitize_list(section.get("warnings"))

    summary = _sanitize_text(section.get("summary"), "")
    lines: list[str] = [f"Entry Quality Intelligence: {status}"]
    if summary:
        lines.append(f"  Summary: {summary}")
    lines.append(f"  Symbol: {symbol} | State: {state} | Score: {score_str}")
    if confluence:
        lines.append(f"  Confluence ({len(confluence)}): {'; '.join(confluence[:3])}")
    if missing:
        lines.append(f"  Missing ({len(missing)}): {'; '.join(missing[:3])}")
    if rejection:
        lines.append(f"  Rejections ({len(rejection)}): {'; '.join(rejection[:3])}")
    if review_pts:
        lines.append(f"  Review ({len(review_pts)}): {'; '.join(review_pts[:3])}")
    if warns:
        lines.append(f"  Warnings ({len(warns)}): {'; '.join(warns[:3])}")
    lines.append("  Advisory only — no execution action.")

    result = "\n".join(lines)
    if _contains_actionable(result):
        result = (
            "ENTRY_QUALITY_INTELLIGENCE: [advisory text sanitized]\n"
            "  Advisory only — no execution action."
        )
    return result
