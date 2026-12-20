from __future__ import annotations

from pathlib import Path
from typing import Any

from .common import ArchitectureError, CAMPAIGN_ROOT, read_json, require_external_path, sha256_file
from .phase6_evidence import lifecycle_evidence_complete, session_evidence_contract


def classify_pilot_session(evidence: Any, *, expected_digest: str) -> dict[str, Any]:
    contract = session_evidence_contract(evidence, expected_digest=expected_digest)
    blockers = list(contract["blockers"])
    if not isinstance(evidence, dict):
        return {"status": "PILOT_SESSION_NOT_COUNTED", "counted": False, "blockers": blockers}
    required_true = (
        "pilot_authorization_verified",
        "hard_deadline_enforced",
        "emergency_stop_available",
        "provider_ready",
        "monitor_owner_verified",
        "daily_reconciliation_clean",
        "no_safety_fallback",
        "no_state_ambiguity",
    )
    for key in required_true:
        if evidence.get(key) is not True:
            blockers.append(key.upper())
    if evidence.get("session_mode") != "LIMITED_UNATTENDED_PILOT":
        blockers.append("PILOT_SESSION_MODE_INVALID")
    cycles = evidence.get("cycles_run") if isinstance(evidence.get("cycles_run"), int) and not isinstance(evidence.get("cycles_run"), bool) else -1
    healthy = evidence.get("healthy_data_cycles") if isinstance(evidence.get("healthy_data_cycles"), int) and not isinstance(evidence.get("healthy_data_cycles"), bool) else -1
    if cycles <= 0:
        blockers.append("NO_MEANINGFUL_RUNTIME_CYCLES")
    if healthy <= 0:
        blockers.append("NO_HEALTHY_MARKET_DATA_CYCLES")
    if cycles > 0 and healthy >= 0 and healthy * 2 < cycles:
        blockers.append("MAJORITY_CYCLES_NOT_DATA_HEALTHY")
    interventions = evidence.get("routine_operator_interventions")
    if not isinstance(interventions, int) or isinstance(interventions, bool) or interventions < 0:
        blockers.append("ROUTINE_OPERATOR_INTERVENTION_EVIDENCE_INVALID")
    elif interventions != 0:
        blockers.append("ROUTINE_OPERATOR_INTERVENTION_OCCURRED")
    if not lifecycle_evidence_complete(evidence):
        blockers.append("PILOT_LIFECYCLE_EVIDENCE_INCOMPLETE")
    entries = evidence.get("entries_count")
    if isinstance(entries, int) and not isinstance(entries, bool) and entries == 0 and evidence.get("natural_no_trade") is not True:
        blockers.append("NO_TRADE_SESSION_NOT_PROVEN_NATURAL")
    blockers = sorted(set(blockers))
    return {
        "status": "PILOT_SESSION_COUNTED" if not blockers else "PILOT_SESSION_NOT_COUNTED",
        "counted": not blockers,
        "session_date_ist": evidence.get("session_date_ist"),
        "blockers": blockers,
    }


def pilot_summary_from_classifications(classifications: list[dict[str, Any]]) -> dict[str, Any]:
    normalized = [row for row in classifications if isinstance(row, dict)]
    counted = [row for row in normalized if row.get("counted") is True]
    distinct_dates = sorted({str(row.get("session_date_ist")) for row in counted if row.get("session_date_ist")})
    return {
        "counted_sessions": len(counted),
        "distinct_dates": distinct_dates,
        "minimum_three_distinct_dates": len(distinct_dates) >= 3,
        "pilot_complete": len(distinct_dates) >= 3,
        "classifications": normalized,
    }


def pilot_summary(rows: list[dict[str, Any]], *, expected_digest: str) -> dict[str, Any]:
    return pilot_summary_from_classifications(
        [classify_pilot_session(row, expected_digest=expected_digest) for row in rows]
    )


def validate_pilot_session_index(
    index: Any,
    *,
    expected_digest: str,
    root: Path = CAMPAIGN_ROOT,
) -> dict[str, Any]:
    blockers: list[str] = []
    if not isinstance(index, dict) or not isinstance(index.get("sessions"), list):
        return {"ok": False, "blockers": ["PILOT_SESSION_INDEX_INVALID"], "summary": {}}
    if index.get("runtime_source_digest") != expected_digest:
        blockers.append("PILOT_INDEX_SOURCE_DIGEST_MISMATCH")
    classifications: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    seen_dates: set[str] = set()
    for entry in index["sessions"]:
        if not isinstance(entry, dict) or entry.get("runtime_source_digest") != expected_digest:
            continue
        session_id = str(entry.get("session_id") or "")
        session_date = str(entry.get("session_date_ist") or "")
        if not session_id or session_id in seen_ids or not session_date or session_date in seen_dates:
            blockers.append("PILOT_INDEX_SESSION_IDENTITY_DUPLICATE_OR_MISSING")
            continue
        seen_ids.add(session_id)
        seen_dates.add(session_date)
        expected_path = (
            root / "unattended-pilot/sessions" / session_date / session_id / "post-session-summary.json"
        ).resolve()
        try:
            report_path = require_external_path(Path(str(entry.get("report_path") or "")), root=root)
            report = read_json(report_path, {}, root=root)
        except (ArchitectureError, OSError):
            blockers.append(f"PILOT_REPORT_UNAVAILABLE:{session_id}")
            continue
        expected_hash = str(entry.get("report_sha256") or "")
        classification = report.get("classification") if isinstance(report, dict) else None
        if (
            report_path != expected_path
            or not expected_hash
            or sha256_file(report_path) != expected_hash
            or report.get("session_id") != session_id
            or report.get("session_date_ist") != session_date
            or report.get("runtime_source_digest") != expected_digest
            or report.get("paper_only") is not True
            or not isinstance(classification, dict)
            or classification != entry.get("classification")
        ):
            blockers.append(f"PILOT_REPORT_BINDING_INVALID:{session_id}")
            continue
        classifications.append(classification)
    summary = pilot_summary_from_classifications(classifications)
    if index.get("summary") != summary:
        blockers.append("PILOT_INDEX_SUMMARY_MISMATCH")
    return {"ok": not blockers, "blockers": sorted(set(blockers)), "summary": summary}
