from __future__ import annotations

from app.auto_healer_intelligence.diagnostics import DiagnosticStatus, DiagnosticSeverity, DiagnosticFact, DoctorResult
from app.auto_healer_intelligence.read_only_snapshots import read_runtime_contradictions_read_only


CONTRADICTION_EXPLANATIONS: dict[str, str] = {
    "CONTRADICTION_PROVIDER_READY_WITHOUT_FINAL30_LOCK": "Provider is ready to trade but Final30 universe is not locked yet. The engine cannot enter positions without a locked universe.",
    "CONTRADICTION_FINAL30_LOCKED_WITHOUT_PROVIDER": "Final30 is locked but the data provider is not usable. This means we have a valid universe but can't get prices.",
    "CONTRADICTION_FINAL30_LOCKED_WITH_EMPTY_SYMBOLS": "Final30 says it's locked but has no symbols. This is a state corruption issue.",
    "CONTRADICTION_FINAL30_LOCKED_WITH_ZERO_COUNT": "Final30 is locked with zero symbols. This is likely a state corruption or incomplete discovery.",
    "CONTRADICTION_SESSION_ACTIVE_WITHOUT_TMUX": "The paper session state says it's active but the tmux session is not running. The runtime may have crashed or been killed.",
    "CONTRADICTION_LEGACY_SESSION_WITH_CANONICAL": "Old tmux sessions from previous runs are still active alongside the canonical session. This can cause resource conflicts.",
    "CONTRADICTION_POSITIONS_OPEN_WITH_ZERO_COUNT": "The day state indicates open positions but the count is zero. State maybe out of sync.",
    "CONTRADICTION_AUTO_APPROVAL_RUNNING_WITHOUT_SESSION": "Paper auto-approval permits orders but the paper session is not running. This can lead to unattended order placement.",
    "CONTRADICTION_AUTO_APPROVAL_SAFE_WITH_LIVE_FLAGS": "Auto-approval policy is active but live trading safety flags are unsafe. CRITICAL - potential live trading risk.",
    "CONTRADICTION_SCHEMA_BLOCKERS_WITH_TMUX_ACTIVE": "Schema validation has blockers but the tmux session is still active. The session should not have started with blockers.",
    "CONTRADICTION_VALIDATION_PASS_WITH_ENTRY_BLOCKERS": "Validation passed but entry-blocking signals exist. The validation may be incorrect or stale.",
    "CONTRADICTION_SCHEMA_BLOCKER_BUT_ENTRIES_ALLOWED": "Schema blockers exist but new entries are not blocked. The blocker may not be enforced.",
    "CONTRADICTION_TRANSACTION_BLOCKER_BUT_ENTRIES_ALLOWED": "Transaction blocker exists but new entries are not blocked. Paper transaction issues may be ignored.",
    "CONTRADICTION_FINAL30_OK_BUT_NO_VALIDATED_LOCK": "Final30 looks healthy but the system says there's no validated lock. Exact blocker may need clearing.",
    "CONTRADICTION_PROVIDER_READY_BUT_VALIDATION_UNUSABLE": "Provider reports ready but validation is unusable. Provider may have partial data.",
    "CONTRADICTION_PROVIDER_READY_WITH_ZERO_FRESH_DATA": "Provider reports ready but has zero fresh LTP or candle data. Possible stale state or false PASS.",
    "CONTRADICTION_OUTSIDE_SESSION_BUT_ENTRIES_ALLOWED": "Market is outside trading hours but new entries are still allowed. The entry gate may be stuck open.",
    "CONTRADICTION_VALIDATION_PASS_WITH_BLOCKED_ENTRIES": "Validation passed but entries are blocked. Something between validation and entry gate is inconsistent.",
    "CONTRADICTION_EXACT_BLOCKER_NULL_BUT_BLOCKED": "Entries are blocked but no specific blocker reason is given. The block reason may be missing from state.",
    "CONTRADICTION_EXACT_BLOCKER_PRESENT_BUT_NOT_BLOCKED": "A blocker exists but entries are not blocked. The blocker may be stale or not enforced.",
    "CONTRADICTION_FAST_MONITOR_NO_OPEN_BUT_OPEN_POSITIONS": "Fast monitor reports no open positions but position count is positive. Monitor and positions.json are out of sync.",
    "CONTRADICTION_NO_OPEN_POSITIONS_BUT_POSITIONS_JSON_OPEN": "The reported open count is zero but positions.json has open records. The position count may be cached or stale.",
    "CONTRADICTION_STALE_OPEN_POSITIONS_BUT_ENTRIES_ALLOWED": "Stale previous-day positions exist but new entries are still allowed. Previous positions should be resolved first.",
    "CONTRADICTION_LIVE_FLAGS_UNSAFE_BUT_PAPER_READY": "Live trading safety flags are unsafe but the system reports paper-ready. CRITICAL - live trading may be possible.",
}


def diagnose_contradictions() -> DoctorResult:
    facts: list[DiagnosticFact] = []
    blockers: list[str] = []
    warnings: list[str] = []

    cached = read_runtime_contradictions_read_only()
    if not cached.get("ok"):
        facts.append(DiagnosticFact(
            fact_id="CONTRADICTION_READ_ONLY_UNAVAILABLE",
            category="CONTRADICTION",
            status=DiagnosticStatus.UNKNOWN.value,
            severity=DiagnosticSeverity.P3.value,
            message="read-only safe source unavailable",
            evidence={"error": cached.get("error")},
            confidence=0.5,
        ))
        warnings.append("CONTRADICTION_READ_ONLY_UNAVAILABLE")
        return DoctorResult(
            doctor_name="contradiction_explainer",
            status=DiagnosticStatus.UNKNOWN.value,
            blockers=blockers,
            warnings=warnings,
            facts=facts,
            confidence=0.5,
            evidence_summary="Read-only contradiction source unavailable",
            recommended_next_action="Run diagnostics with explicit report writing if contradiction refresh is required",
        )

    contradictions = cached.get("contradictions") or []
    if not contradictions:
        facts.append(DiagnosticFact(
            fact_id="NO_CONTRADICTIONS",
            category="CONTRADICTION",
            status=DiagnosticStatus.OK.value,
            severity=DiagnosticSeverity.INFO.value,
            message="No runtime contradictions detected",
            confidence=1.0,
        ))
        return DoctorResult(
            doctor_name="contradiction_explainer",
            status=DiagnosticStatus.OK.value,
            blockers=blockers,
            warnings=warnings,
            facts=facts,
            confidence=1.0,
            evidence_summary="Zero contradictions found",
            recommended_next_action="No action required",
        )

    for c in contradictions:
        if not isinstance(c, dict):
            continue
        code = str(c.get("fact_id") or c.get("code") or "CONTRADICTION_UNKNOWN")
        severity = str(c.get("severity") or "").upper()
        status = str(c.get("status") or "").upper()
        explanation = CONTRADICTION_EXPLANATIONS.get(code, f"No specific explanation for {code}")
        severity_map = {
            "CRITICAL": DiagnosticSeverity.P0.value,
            "ENTRY_BLOCKING": DiagnosticSeverity.P1.value,
            "WARNING": DiagnosticSeverity.P2.value,
            "INFO": DiagnosticSeverity.P3.value,
        }
        diag_severity = severity_map.get(severity, c.get("severity") or DiagnosticSeverity.P2.value)
        diag_status = (
            status if status in {s.value for s in DiagnosticStatus} else
            DiagnosticStatus.STOP.value if severity == "CRITICAL" else
            DiagnosticStatus.BLOCKED.value if severity == "ENTRY_BLOCKING" else
            DiagnosticStatus.WARN.value
        )

        facts.append(DiagnosticFact(
            fact_id=code,
            category="CONTRADICTION",
            status=diag_status,
            severity=diag_severity,
            message=explanation,
            evidence=c.get("evidence") or {"code": code, "severity": severity},
            confidence=0.95,
            human_required=diag_status in (DiagnosticStatus.STOP.value, DiagnosticStatus.BLOCKED.value),
        ))
        if diag_status == DiagnosticStatus.STOP.value:
            blockers.append(code)
        elif diag_status == DiagnosticStatus.BLOCKED.value:
            blockers.append(code)
        elif diag_status == DiagnosticStatus.WARN.value:
            warnings.append(code)

    overall_status = _derive_overall_status(facts)
    return DoctorResult(
        doctor_name="contradiction_explainer",
        status=overall_status,
        blockers=list(dict.fromkeys(blockers)),
        warnings=list(dict.fromkeys(warnings)),
        facts=facts,
        confidence=0.95,
        evidence_summary=f"{len(contradictions)} contradiction(s) found",
        human_required=any(f.human_required for f in facts),
        recommended_next_action=_recommend_next(overall_status, blockers),
    )


def _derive_overall_status(facts: list[DiagnosticFact]) -> str:
    if any(f.status == DiagnosticStatus.STOP.value for f in facts):
        return DiagnosticStatus.STOP.value
    if any(f.status == DiagnosticStatus.BLOCKED.value for f in facts):
        return DiagnosticStatus.BLOCKED.value
    if any(f.status == DiagnosticStatus.HUMAN_REQUIRED.value for f in facts):
        return DiagnosticStatus.HUMAN_REQUIRED.value
    if any(f.status == DiagnosticStatus.WARN.value for f in facts):
        return DiagnosticStatus.WARN.value
    return DiagnosticStatus.OK.value


def _recommend_next(overall_status: str, blockers: list[str]) -> str:
    if overall_status in (DiagnosticStatus.STOP.value, DiagnosticStatus.BLOCKED.value):
        return "Resolve runtime contradictions: " + ", ".join(blockers[:3])
    if overall_status == DiagnosticStatus.WARN.value:
        return "Review runtime contradiction warnings"
    if overall_status == DiagnosticStatus.UNKNOWN.value:
        return "Use saved diagnostics or explicit report writing to refresh contradiction state"
    return "No action required"
