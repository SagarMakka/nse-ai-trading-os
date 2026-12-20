from __future__ import annotations

from datetime import datetime, timezone, timedelta
from typing import Any

from app.storage import DATA
from app.auto_healer_intelligence.diagnostics import DiagnosticStatus, DiagnosticSeverity, DiagnosticFact, DoctorResult
from app.auto_healer_intelligence.utils import utc_now, safe_read_json, file_age_hours


FINAL30_FILE = "final_30_today.json"
FINAL_COUNT = 30


def diagnose_final30() -> DoctorResult:
    facts: list[DiagnosticFact] = []
    blockers: list[str] = []
    warnings: list[str] = []

    try:
        snapshot = _get_final30_snapshot()
    except Exception as exc:
        facts.append(DiagnosticFact(
            fact_id="FINAL30_SNAPSHOT_FAILED",
            category="FINAL30",
            status=DiagnosticStatus.BLOCKED.value,
            severity=DiagnosticSeverity.P1.value,
            message="Failed to read Final30 state",
            evidence={"error": str(exc)[:200]},
            confidence=0.9,
            human_required=True,
        ))
        blockers.append("FINAL30_SNAPSHOT_FAILED")
        return DoctorResult(
            doctor_name="final30_doctor",
            status=DiagnosticStatus.BLOCKED.value,
            blockers=blockers,
            warnings=warnings,
            facts=facts,
            confidence=0.0,
            evidence_summary="Final30 snapshot could not be obtained",
            human_required=True,
            recommended_next_action="Investigate Final30 state files",
        )

    lock_status = snapshot.get("final_30_lock_status", "UNKNOWN")
    lock_count = snapshot.get("final_30_count", 0)
    lock_date = snapshot.get("date", "")
    health = snapshot.get("final_30_health", "UNKNOWN")
    symbols = snapshot.get("final_30_symbols", []) or []

    today = utc_now().date().isoformat()

    if lock_status == "LOCKED":
        facts.append(DiagnosticFact(
            fact_id="FINAL30_LOCKED",
            category="FINAL30",
            status=DiagnosticStatus.OK.value,
            severity=DiagnosticSeverity.INFO.value,
            message=f"Final30 is LOCKED with {lock_count} symbols",
            evidence={"count": lock_count, "health": health, "symbol_count": len(symbols)},
            confidence=1.0,
        ))

        if lock_date and lock_date != today and lock_date[:4].isdigit():
            facts.append(DiagnosticFact(
                fact_id="FINAL30_STALE_LOCK_DATE",
                category="FINAL30",
                status=DiagnosticStatus.WARN.value,
                severity=DiagnosticSeverity.P2.value,
                message=f"Final30 lock date {lock_date} != today {today}",
                evidence={"lock_date": lock_date, "today": today},
                confidence=0.9,
                recommended_next_action="Re-lock Final30 for today",
            ))
            warnings.append("FINAL30_STALE_LOCK_DATE")

        if lock_count == 0:
            facts.append(DiagnosticFact(
                fact_id="FINAL30_LOCKED_ZERO_COUNT",
                category="FINAL30",
                status=DiagnosticStatus.BLOCKED.value,
                severity=DiagnosticSeverity.P1.value,
                message="Final30 is locked but count is zero",
                evidence={"count": lock_count},
                confidence=1.0,
                human_required=True,
                recommended_next_action="Rebuild Final30 with valid symbols",
            ))
            blockers.append("FINAL30_LOCKED_ZERO_COUNT")
    elif lock_status == "PARTIAL_FINAL_LOCK":
        facts.append(DiagnosticFact(
            fact_id="FINAL30_PARTIAL_LOCK",
            category="FINAL30",
            status=DiagnosticStatus.WARN.value,
            severity=DiagnosticSeverity.P2.value,
            message=f"Final30 has partial lock with {lock_count} symbols",
            evidence={"count": lock_count, "health": health},
            confidence=0.9,
            recommended_next_action="Complete Final30 discovery to reach full lock",
        ))
        warnings.append("FINAL30_PARTIAL_LOCK")
    else:
        facts.append(DiagnosticFact(
            fact_id="FINAL30_NOT_LOCKED",
            category="FINAL30",
            status=DiagnosticStatus.BLOCKED.value,
            severity=DiagnosticSeverity.P1.value,
            message=f"Final30 is not locked (status={lock_status})",
            evidence={"lock_status": lock_status, "count": lock_count},
            confidence=1.0,
            recommended_next_action="Run nse-final-30 to lock Final30",
        ))
        blockers.append("FINAL30_NOT_LOCKED")

    f30_file_age = file_age_hours(DATA / FINAL30_FILE)
    if f30_file_age is not None and f30_file_age > 24 and lock_status in ("LOCKED", "PARTIAL_FINAL_LOCK"):
        facts.append(DiagnosticFact(
            fact_id="FINAL30_FILE_STALE",
            category="FINAL30",
            status=DiagnosticStatus.WARN.value,
            severity=DiagnosticSeverity.P2.value,
            message=f"Final30 file is {f30_file_age:.1f}h old",
            evidence={"age_hours": round(f30_file_age, 1), "lock_status": lock_status},
            confidence=0.85,
            recommended_next_action="Re-validate Final30 for current trading day",
        ))
        warnings.append("FINAL30_FILE_STALE")

    overall_status = _derive_overall_status(facts)
    return DoctorResult(
        doctor_name="final30_doctor",
        status=overall_status,
        blockers=blockers,
        warnings=list(dict.fromkeys(warnings)),
        facts=facts,
        confidence=_compute_confidence(facts),
        evidence_summary=f"Final30 diagnostics: status={lock_status}, count={lock_count}, health={health}",
        human_required=any(f.human_required for f in facts),
        recommended_next_action=_recommend_next(overall_status, lock_status),
    )


def _get_final30_snapshot() -> dict[str, Any]:
    try:
        from app.final30_truth import current_final30_lock_status

        canonical = current_final30_lock_status(repair=False)
        if isinstance(canonical, dict) and canonical.get("final_30_lock_status") == "LOCKED":
            return canonical
    except Exception:
        pass
    data = safe_read_json(DATA / FINAL30_FILE, {})
    if isinstance(data, dict):
        return data
    return {}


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


def _recommend_next(overall_status: str, lock_status: str) -> str:
    if overall_status in (DiagnosticStatus.BLOCKED.value, DiagnosticStatus.STOP.value):
        return f"Resolve Final30 issues (status={lock_status})"
    if overall_status == DiagnosticStatus.WARN.value:
        return "Address Final30 warnings before market open"
    return "Final30 is ready"
