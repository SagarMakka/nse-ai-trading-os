from __future__ import annotations

from app.auto_healer_intelligence.diagnostics import DiagnosticStatus, DiagnosticSeverity, DiagnosticFact, DoctorResult
from app.auto_healer_intelligence.read_only_snapshots import read_provider_state_read_only


def diagnose_dhan() -> DoctorResult:
    facts: list[DiagnosticFact] = []
    blockers: list[str] = []
    warnings: list[str] = []

    facts.append(DiagnosticFact(
        fact_id="DHAN_AUTH_READ_ONLY_UNAVAILABLE",
        category="DHAN_AUTH",
        status=DiagnosticStatus.UNKNOWN.value,
        severity=DiagnosticSeverity.P3.value,
        message="read-only safe source unavailable",
        evidence={"reason": "doctor does not read .env or Dhan auth secrets"},
        confidence=0.5,
        recommended_next_action="Use explicit auth tooling outside read-only doctor mode if credential inspection is required",
    ))
    warnings.append("DHAN_AUTH_READ_ONLY_UNAVAILABLE")

    provider_readiness = _check_provider_cached_state()
    if provider_readiness:
        facts.append(provider_readiness)
        if provider_readiness.status in (DiagnosticStatus.BLOCKED.value, DiagnosticStatus.WARN.value):
            (blockers if provider_readiness.status == DiagnosticStatus.BLOCKED.value else warnings).append(
                provider_readiness.fact_id
            )

    overall_status = _derive_overall_status(facts)
    return DoctorResult(
        doctor_name="dhan_doctor",
        status=overall_status,
        blockers=blockers,
        warnings=list(dict.fromkeys(warnings)),
        facts=facts,
        confidence=_compute_confidence(facts),
        evidence_summary=f"Dhan diagnostics: auth=UNKNOWN, provider={_describe_token_status(facts)}",
        human_required=any(f.human_required for f in facts),
        recommended_next_action=_recommend_next(overall_status, blockers),
    )


def _check_provider_cached_state() -> DiagnosticFact | None:
    snapshot = read_provider_state_read_only()
    if not snapshot.get("ok"):
        return None
    state = str(snapshot.get("provider_readiness_state", "")).upper()
    if state in ("PROVIDER_AUTH_FAILED",):
        return DiagnosticFact(
            fact_id="DHAN_PROVIDER_AUTH_FAILED",
            category="DHAN_AUTH",
            status=DiagnosticStatus.BLOCKED.value,
            severity=DiagnosticSeverity.P1.value,
            message="Cached provider state reports AUTH_FAILED - likely token issue",
            evidence={"provider_state": state},
            confidence=0.9,
            human_required=True,
            recommended_next_action="Verify Dhan token and provider credentials",
        )
    if state in ("PROVIDER_RATE_LIMITED",):
        return DiagnosticFact(
            fact_id="DHAN_PROVIDER_RATE_LIMITED",
            category="DHAN_AUTH",
            status=DiagnosticStatus.WARN.value,
            severity=DiagnosticSeverity.P2.value,
            message="Cached provider state is rate-limited",
            evidence={"provider_state": state},
            confidence=0.85,
            recommended_next_action="Wait for rate-limit cooldown to expire",
        )
    return None


def _describe_token_status(facts: list[DiagnosticFact]) -> str:
    for f in facts:
        if f.fact_id in ("DHAN_TOKEN_MISSING", "DHAN_TOKEN_EXPIRED", "DHAN_TOKEN_EXPIRING_SOON", "DHAN_TOKEN_OK", "DHAN_TOKEN_MALFORMED"):
            return f.status
    return "UNKNOWN"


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


def _recommend_next(overall_status: str, blockers: list[str]) -> str:
    if overall_status in (DiagnosticStatus.STOP.value, DiagnosticStatus.BLOCKED.value):
        return "Resolve Dhan auth issues: " + ", ".join(blockers[:3])
    if overall_status == DiagnosticStatus.HUMAN_REQUIRED.value:
        return "Human action required for Dhan credentials"
    if overall_status == DiagnosticStatus.WARN.value:
        return "Monitor Dhan token expiry and provider state"
    return "Dhan auth is healthy"
