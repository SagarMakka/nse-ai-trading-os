from __future__ import annotations

from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any

from app.config import ROOT
from app.storage import DATA, CRITICAL_STATE_FILES
from app.auto_healer_intelligence.diagnostics import DiagnosticStatus, DiagnosticSeverity, DiagnosticFact, DoctorResult
from app.auto_healer_intelligence.constants import CACHE_STALE_THRESHOLD_HOURS
from app.auto_healer_intelligence.utils import utc_now, file_age_hours, safe_read_json


IST = timezone(timedelta(hours=5, minutes=30))

SESSION_STATE_FILE = "paper_session_state.json"
CANONICAL_MARKERS = ("PAPER_SESSION_READY", "PAPER_SESSION_RUNNING", "PAPER_ORDER_READY", "POSITION_OPEN", "SESSION_CLOSED")


def diagnose_cache_session() -> DoctorResult:
    facts: list[DiagnosticFact] = []
    blockers: list[str] = []
    warnings: list[str] = []
    now = utc_now()
    today = now.date().isoformat()

    state_health = _read_state_file_health()
    if state_health:
        health_val = state_health.get("state_file_health", "UNKNOWN")
        facts.append(DiagnosticFact(
            fact_id="CACHE_STATE_FILE_HEALTH",
            category="CACHE_SESSION",
            status=DiagnosticStatus.OK.value if health_val in ("OK", "HEALTHY") else DiagnosticStatus.WARN.value,
            severity=DiagnosticSeverity.INFO.value if health_val in ("OK", "HEALTHY") else DiagnosticSeverity.P2.value,
            message=f"State file health: {health_val}",
            evidence={"state_file_health": health_val},
            confidence=0.9,
        ))
        if health_val not in ("OK", "HEALTHY"):
            warnings.append(f"STATE_FILE_HEALTH_{health_val}")

    critical = _critical_state_blocker_read_only()
    if critical and critical.get("blocked"):
        facts.append(DiagnosticFact(
            fact_id="CACHE_CRITICAL_STATE_BLOCKED",
            category="CACHE_SESSION",
            status=DiagnosticStatus.BLOCKED.value,
            severity=DiagnosticSeverity.P1.value,
            message="Critical state files are blocked/corrupted",
            evidence={"files": critical.get("files", []), "reason": critical.get("reason")},
            confidence=1.0,
            human_required=True,
            recommended_next_action="Investigate and repair corrupted state files",
        ))
        blockers.append("CRITICAL_STATE_BLOCKED")

    session_state = safe_read_json(DATA / SESSION_STATE_FILE, {})
    if isinstance(session_state, dict) and session_state:
        session_date = str(session_state.get("date") or session_state.get("updated_at", ""))[:10]
        session_status = str(session_state.get("status", ""))
        age_hours = file_age_hours(DATA / SESSION_STATE_FILE)

        if session_date and session_date != today and session_date[:4].isdigit():
            facts.append(DiagnosticFact(
                fact_id="CACHE_SESSION_STALE_DATE",
                category="CACHE_SESSION",
                status=DiagnosticStatus.WARN.value,
                severity=DiagnosticSeverity.P2.value,
                message=f"Session state date {session_date} != today {today}",
                evidence={"session_date": session_date, "today": today, "status": session_status},
                confidence=0.9,
                recommended_next_action="Clear stale session state with nse-paper-clear-stale",
            ))
            warnings.append("SESSION_STATE_STALE_DATE")

        if session_status in CANONICAL_MARKERS and age_hours is not None and age_hours > CACHE_STALE_THRESHOLD_HOURS:
            facts.append(DiagnosticFact(
                fact_id="CACHE_SESSION_ACTIVE_BUT_STALE",
                category="CACHE_SESSION",
                status=DiagnosticStatus.WARN.value,
                severity=DiagnosticSeverity.P2.value,
                message=f"Session status {session_status} but file is {age_hours:.1f}h old",
                evidence={"status": session_status, "age_hours": round(age_hours, 1)},
                confidence=0.8,
                recommended_next_action="Verify session is still active; consider restarting",
            ))
            warnings.append("SESSION_ACTIVE_BUT_STALE")
        elif session_status:
            facts.append(DiagnosticFact(
                fact_id="CACHE_SESSION_STATE_OK",
                category="CACHE_SESSION",
                status=DiagnosticStatus.OK.value,
                severity=DiagnosticSeverity.INFO.value,
                message=f"Session state: {session_status}",
                evidence={"status": session_status, "date": session_date},
                confidence=0.9,
            ))
    else:
        facts.append(DiagnosticFact(
            fact_id="CACHE_SESSION_STATE_MISSING",
            category="CACHE_SESSION",
            status=DiagnosticStatus.OK.value,
            severity=DiagnosticSeverity.INFO.value,
            message="Session state file not found or empty - likely pre-market",
            confidence=1.0,
        ))

    stale_files = _check_stale_data_files()
    for sf in stale_files:
        facts.append(sf)
        warnings.append(sf.fact_id)

    heartbeat_marker = DATA / "runtime_heartbeat.json"
    hb_age = file_age_hours(heartbeat_marker)
    if hb_age is not None:
        if hb_age > CACHE_STALE_THRESHOLD_HOURS:
            facts.append(DiagnosticFact(
                fact_id="CACHE_RUNTIME_HEARTBEAT_STALE",
                category="CACHE_SESSION",
                status=DiagnosticStatus.WARN.value,
                severity=DiagnosticSeverity.P2.value,
                message=f"Runtime heartbeat is {hb_age:.1f}h old",
                evidence={"age_hours": round(hb_age, 1)},
                confidence=0.9,
                recommended_next_action="Check if runtime is still running",
            ))
            warnings.append("RUNTIME_HEARTBEAT_STALE")
        else:
            facts.append(DiagnosticFact(
                fact_id="CACHE_RUNTIME_HEARTBEAT_OK",
                category="CACHE_SESSION",
                status=DiagnosticStatus.OK.value,
                severity=DiagnosticSeverity.INFO.value,
                message=f"Runtime heartbeat is {hb_age:.1f}h old",
                evidence={"age_hours": round(hb_age, 1)},
                confidence=0.9,
            ))

    overall_status = _derive_overall_status(facts)
    return DoctorResult(
        doctor_name="cache_session_doctor",
        status=overall_status,
        blockers=blockers,
        warnings=list(dict.fromkeys(warnings)),
        facts=facts,
        confidence=_compute_confidence(facts),
        evidence_summary=f"Cache/session diagnostics: state_health={state_health.get('state_file_health', 'N/A') if state_health else 'N/A'}",
        human_required=any(f.human_required for f in facts),
        recommended_next_action=_recommend_next(overall_status, blockers, warnings),
    )


def _check_stale_data_files() -> list[DiagnosticFact]:
    facts: list[DiagnosticFact] = []
    files_to_check = [
        "ltp_cache.json", "candle_cache.json", "dhan_provider_state.json",
        "final_30_today.json", "market_open_discovery.json",
    ]
    for name in files_to_check:
        path = DATA / name
        if not path.exists():
            continue
        age = file_age_hours(path)
        if age is None:
            continue
        if age > CACHE_STALE_THRESHOLD_HOURS:
            facts.append(DiagnosticFact(
                fact_id=f"STALE_FILE_{name.replace('.', '_').upper()}",
                category="CACHE_SESSION",
                status=DiagnosticStatus.WARN.value,
                severity=DiagnosticSeverity.P2.value,
                message=f"{name} is {age:.1f}h old",
                evidence={"file": name, "age_hours": round(age, 1)},
                confidence=0.85,
                recommended_next_action="Clear stale cache if this is a new trading day",
            ))
    return facts


def _read_state_file_health() -> dict[str, Any]:
    data = safe_read_json(DATA / "state_file_health.json", {})
    return data if isinstance(data, dict) else {}


def _critical_state_blocker_read_only() -> dict[str, Any]:
    health = _read_state_file_health()
    files = health.get("files") if isinstance(health.get("files"), dict) else {}
    blockers = []
    for name, row in files.items():
        if name not in CRITICAL_STATE_FILES or not isinstance(row, dict):
            continue
        if row.get("status") != "CORRUPT_BLOCK_TRADING":
            continue
        path = DATA / name
        if not path.exists():
            continue
        try:
            import json
            json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            blockers.append(name)
    return {
        "blocked": bool(blockers),
        "reason": "STATE_FILE_CORRUPT_BLOCK_TRADING" if blockers else None,
        "files": blockers,
        "state_file_health": health.get("state_file_health"),
    }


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


def _recommend_next(overall_status: str, blockers: list[str], warnings: list[str]) -> str:
    if blockers:
        return "Resolve cache/session blockers: " + ", ".join(blockers[:3])
    if warnings:
        return "Address cache/session warnings: " + ", ".join(warnings[:3])
    return "Cache and session appear healthy"
