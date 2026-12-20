from __future__ import annotations

from typing import Any

from app.auto_healer_intelligence.diagnostics import DiagnosticStatus, DiagnosticSeverity, DiagnosticFact, DoctorResult
from app.auto_healer_intelligence.read_only_snapshots import read_provider_state_read_only


def diagnose_provider() -> DoctorResult:
    facts: list[DiagnosticFact] = []
    blockers: list[str] = []
    warnings: list[str] = []

    snapshot = _get_provider_snapshot()

    if snapshot is None:
        facts.append(DiagnosticFact(
            fact_id="PROVIDER_SNAPSHOT_UNAVAILABLE",
            category="PROVIDER",
            status=DiagnosticStatus.UNKNOWN.value,
            severity=DiagnosticSeverity.P2.value,
            message="Could not read provider state",
            confidence=0.9,
            human_required=False,
        ))
        return DoctorResult(
            doctor_name="provider_doctor",
            status=DiagnosticStatus.UNKNOWN.value,
            blockers=blockers,
            facts=facts,
            confidence=0.0,
            evidence_summary="Provider snapshot unavailable",
            human_required=False,
            recommended_next_action="Provider cached state is unavailable; retry diagnostics after startup writes state",
        )

    if not snapshot.get("provider_readiness_state"):
        evidence = _cached_provider_evidence(snapshot)
        facts.append(DiagnosticFact(
            fact_id="PROVIDER_CACHED_STATE_INCOMPLETE",
            category="PROVIDER",
            status=DiagnosticStatus.WARN.value,
            severity=DiagnosticSeverity.P2.value,
            message="Cached provider state is readable but does not include provider_readiness_state",
            evidence=evidence,
            confidence=0.8,
            human_required=False,
            recommended_next_action="Use cached provider metadata only; wait for provider readiness writer to update state",
        ))
        warnings.append("PROVIDER_CACHED_STATE_INCOMPLETE")
        return DoctorResult(
            doctor_name="provider_doctor",
            status=DiagnosticStatus.WARN.value,
            warnings=warnings,
            facts=facts,
            confidence=_compute_confidence(facts),
            evidence_summary="Provider cached state incomplete: provider_readiness_state missing",
            human_required=False,
            recommended_next_action="Monitor cached provider state before treating provider as blocked",
        )

    state = str(snapshot.get("provider_readiness_state", "")).upper()
    cooldown = bool(snapshot.get("cooldown_active"))
    fresh_ltp = snapshot.get("fresh_ltp_count", 0)
    fresh_candle = snapshot.get("fresh_candle_count", 0)
    missing_ltp = snapshot.get("missing_ltp_count", 0)
    stale_ltp = snapshot.get("stale_ltp_count", 0)
    tradable = bool(snapshot.get("tradable"))
    next_retry = snapshot.get("next_retry_time")

    state_classification = _classify_provider_state(state, cooldown)
    facts.append(DiagnosticFact(
        fact_id=f"PROVIDER_STATE_{state_classification['label']}",
        category="PROVIDER",
        status=state_classification["status"],
        severity=state_classification["severity"],
        message=f"Provider state: {state}",
        evidence={
            "raw_state": state,
            "cooldown_active": cooldown,
            "fresh_ltp_count": fresh_ltp,
            "fresh_candle_count": fresh_candle,
            "tradable": tradable,
            "next_retry_time": next_retry,
        },
        confidence=state_classification["confidence"],
        human_required=state_classification["human_required"],
        recommended_next_action=state_classification["recommended"],
    ))
    if state_classification["status"] == DiagnosticStatus.BLOCKED.value:
        blockers.append(f"PROVIDER_STATE_{state}")
    elif state_classification["status"] == DiagnosticStatus.WARN.value:
        warnings.append(f"PROVIDER_STATE_{state}")

    if cooldown:
        facts.append(DiagnosticFact(
            fact_id="PROVIDER_COOLDOWN_ACTIVE",
            category="PROVIDER",
            status=DiagnosticStatus.WARN.value,
            severity=DiagnosticSeverity.P2.value,
            message="Provider is in cooldown",
            evidence={"cooldown_active": True, "next_retry_time": next_retry},
            confidence=0.9,
            recommended_next_action="Wait for cooldown to expire before retrying",
        ))
        warnings.append("PROVIDER_COOLDOWN_ACTIVE")

    data_quality = _assess_data_quality(fresh_ltp, fresh_candle, missing_ltp, stale_ltp)
    if data_quality:
        facts.append(data_quality)
        if data_quality.status == DiagnosticStatus.WARN.value:
            warnings.append("PROVIDER_DATA_QUALITY_LOW")

    if not state or state in ("UNKNOWN", ""):
        facts.append(DiagnosticFact(
            fact_id="PROVIDER_FALSE_PASS_RISK",
            category="PROVIDER",
            status=DiagnosticStatus.WARN.value,
            severity=DiagnosticSeverity.P2.value,
            message="Provider state is unknown/empty - possible false PASS risk",
            evidence={"state": state},
            confidence=0.7,
            recommended_next_action="Verify provider is actually providing fresh data",
        ))
        warnings.append("PROVIDER_FALSE_PASS_RISK")

    overall_status = _derive_overall_status(facts)
    return DoctorResult(
        doctor_name="provider_doctor",
        status=overall_status,
        blockers=blockers,
        warnings=list(dict.fromkeys(warnings)),
        facts=facts,
        confidence=_compute_confidence(facts),
        evidence_summary=f"Provider diagnostics: state={state}, cooldown={cooldown}, tradable={tradable}, fresh_ltp={fresh_ltp}",
        human_required=any(f.human_required for f in facts),
        recommended_next_action=_recommend_next(overall_status, state, cooldown),
    )


def _get_provider_snapshot() -> dict[str, Any] | None:
    cached = read_provider_state_read_only()
    if cached.get("ok"):
        return cached
    return None


def _cached_provider_evidence(snapshot: dict[str, Any]) -> dict[str, Any]:
    return {
        "path": snapshot.get("path"),
        "modified_at": snapshot.get("modified_at"),
        "age_seconds": snapshot.get("age_seconds"),
        "size_bytes": snapshot.get("size_bytes"),
        "provider_block_reason": snapshot.get("provider_block_reason"),
        "last_successful_ltp_at": snapshot.get("last_successful_ltp_at"),
        "last_successful_candle_at": snapshot.get("last_successful_candle_at"),
        "last_dhan_http_at": snapshot.get("last_dhan_http_at"),
        "request_counters": snapshot.get("request_counters") or {},
        "fresh_ltp_count": snapshot.get("fresh_ltp_count"),
        "fresh_candle_count": snapshot.get("fresh_candle_count"),
        "missing_ltp_count": snapshot.get("missing_ltp_count"),
        "stale_ltp_count": snapshot.get("stale_ltp_count"),
    }


def _classify_provider_state(state: str, cooldown: bool) -> dict[str, Any]:
    ready_states = {"PROVIDER_READY", "PROVIDER_FRESH_ENOUGH", "CORE_DATA_READY"}
    partial_states = {"PROVIDER_PARTIAL_READY", "PROVIDER_PARTIAL_FRESH", "PROVIDER_WARMING_UP"}
    fail_states = {"PROVIDER_AUTH_FAILED", "PROVIDER_FAILED"}
    rate_limited = {"PROVIDER_RATE_LIMITED"}

    if state in ready_states:
        return {"label": "READY", "status": DiagnosticStatus.OK.value, "severity": DiagnosticSeverity.INFO.value, "confidence": 0.95, "human_required": False, "recommended": ""}
    if state in fail_states:
        return {"label": "AUTH_FAILED", "status": DiagnosticStatus.BLOCKED.value, "severity": DiagnosticSeverity.P1.value, "confidence": 0.95, "human_required": True, "recommended": "Check Dhan credentials and provider auth"}
    if state in rate_limited:
        return {"label": "RATE_LIMITED", "status": DiagnosticStatus.BLOCKED.value, "severity": DiagnosticSeverity.P1.value, "confidence": 0.9, "human_required": False, "recommended": "Wait for rate-limit to reset"}
    if state in partial_states:
        return {"label": "WARMING", "status": DiagnosticStatus.WARN.value, "severity": DiagnosticSeverity.P2.value, "confidence": 0.85, "human_required": False, "recommended": "Wait for provider warmup to complete"}
    if cooldown:
        return {"label": "COOLDOWN", "status": DiagnosticStatus.WARN.value, "severity": DiagnosticSeverity.P2.value, "confidence": 0.9, "human_required": False, "recommended": "Cooldown in progress"}
    return {"label": "STALE", "status": DiagnosticStatus.WARN.value, "severity": DiagnosticSeverity.P2.value, "confidence": 0.7, "human_required": False, "recommended": "Monitor provider state"}


def _assess_data_quality(fresh_ltp: int, fresh_candle: int, missing_ltp: int, stale_ltp: int) -> DiagnosticFact | None:
    if fresh_ltp == 0 and fresh_candle == 0:
        return DiagnosticFact(
            fact_id="PROVIDER_NO_FRESH_DATA",
            category="PROVIDER",
            status=DiagnosticStatus.WARN.value,
            severity=DiagnosticSeverity.P2.value,
            message="No fresh LTP or candle data from provider",
            evidence={"fresh_ltp": fresh_ltp, "fresh_candle": fresh_candle, "missing_ltp": missing_ltp, "stale_ltp": stale_ltp},
            confidence=0.85,
            recommended_next_action="Check Dhan data pipeline connectivity",
        )
    if fresh_ltp > 0 and fresh_candle == 0:
        return DiagnosticFact(
            fact_id="PROVIDER_CORE_LTP_ONLY",
            category="PROVIDER",
            status=DiagnosticStatus.WARN.value,
            severity=DiagnosticSeverity.P2.value,
            message="LTP is fresh but zero fresh candles (CORE_LTP_ONLY); candle refresh needed",
            evidence={"fresh_ltp": fresh_ltp, "fresh_candle": fresh_candle, "missing_ltp": missing_ltp, "stale_ltp": stale_ltp},
            confidence=0.9,
            recommended_next_action="Trigger bounded Final30 candle refresh via market open validation or auto-healer",
        )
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


def _recommend_next(overall_status: str, state: str, cooldown: bool) -> str:
    if overall_status == DiagnosticStatus.BLOCKED.value:
        return f"Provider blocked (state={state})"
    if overall_status == DiagnosticStatus.WARN.value:
        return "Monitor provider warmup" if "WARMING" in state else "Address provider warnings"
    return "Provider is ready"
