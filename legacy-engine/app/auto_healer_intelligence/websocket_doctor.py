from __future__ import annotations

from app.auto_healer_intelligence.diagnostics import DiagnosticStatus, DiagnosticSeverity, DiagnosticFact, DoctorResult
from app.auto_healer_intelligence.utils import safe_env_bool


def diagnose_websocket() -> DoctorResult:
    facts: list[DiagnosticFact] = []
    blockers: list[str] = []
    warnings: list[str] = []

    ws_dep_present = False
    try:
        import websocket
        ws_dep_present = True
    except ImportError:
        pass

    ws_enabled = safe_env_bool("ACTIVE_POSITION_DHAN_WS_ENABLED", False)

    if ws_dep_present:
        facts.append(DiagnosticFact(
            fact_id="WS_DEPENDENCY_OK",
            category="WEBSOCKET",
            status=DiagnosticStatus.OK.value,
            severity=DiagnosticSeverity.INFO.value,
            message="websocket-client library is installed",
            confidence=1.0,
        ))
    else:
        msg = "websocket-client library is NOT installed"
        status = DiagnosticStatus.BLOCKED.value if ws_enabled else DiagnosticStatus.WARN.value
        facts.append(DiagnosticFact(
            fact_id="WS_DEPENDENCY_MISSING",
            category="WEBSOCKET",
            status=status,
            severity=DiagnosticSeverity.P1.value if ws_enabled else DiagnosticSeverity.P3.value,
            message=msg,
            evidence={"ws_toggle_enabled": ws_enabled},
            confidence=1.0,
            human_required=ws_enabled,
            recommended_next_action="pip install websocket-client" if ws_enabled else "Install if WebSocket feed is needed",
        ))
        if ws_enabled:
            blockers.append("WEBSOCKET_CLIENT_MISSING_WHEN_ENABLED")
        else:
            warnings.append("WEBSOCKET_CLIENT_NOT_INSTALLED")

    if ws_enabled:
        facts.append(DiagnosticFact(
            fact_id="WS_FEED_ENABLED",
            category="WEBSOCKET",
            status=DiagnosticStatus.OK.value,
            severity=DiagnosticSeverity.INFO.value,
            message="Active position Dhan WebSocket feed is enabled",
            confidence=1.0,
        ))
    else:
        facts.append(DiagnosticFact(
            fact_id="WS_FEED_DISABLED",
            category="WEBSOCKET",
            status=DiagnosticStatus.OK.value,
            severity=DiagnosticSeverity.INFO.value,
            message="Active position Dhan WebSocket feed is disabled",
            confidence=1.0,
        ))

    runtime_status = _check_runtime_ws_status()
    if runtime_status:
        facts.append(runtime_status)
        if runtime_status.status == DiagnosticStatus.WARN.value:
            warnings.append(runtime_status.fact_id)
        elif runtime_status.status in (DiagnosticStatus.BLOCKED.value, DiagnosticStatus.STOP.value):
            blockers.append(runtime_status.fact_id)

    overall_status = _derive_overall_status(facts)
    return DoctorResult(
        doctor_name="websocket_doctor",
        status=overall_status,
        blockers=blockers,
        warnings=list(dict.fromkeys(warnings)),
        facts=facts,
        confidence=_compute_confidence(facts),
        evidence_summary=f"WebSocket diagnostics: dep={'present' if ws_dep_present else 'missing'}, enabled={ws_enabled}",
        human_required=any(f.human_required for f in facts),
        recommended_next_action=_recommend_next(overall_status, blockers, ws_enabled),
    )


def _check_runtime_ws_status() -> DiagnosticFact | None:
    return None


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


def _compute_confidence(facts: list[DiagnosticFact]) -> float:
    if not facts:
        return 0.0
    return sum(f.confidence for f in facts) / len(facts)


def _recommend_next(overall_status: str, blockers: list[str], ws_enabled: bool) -> str:
    if not ws_enabled:
        return "WebSocket is disabled - no action required"
    if overall_status in (DiagnosticStatus.STOP.value, DiagnosticStatus.BLOCKED.value):
        return "Resolve WebSocket issues: " + ", ".join(blockers[:3])
    if overall_status == DiagnosticStatus.WARN.value:
        return "Check WebSocket runtime connection"
    return "WebSocket is healthy"
