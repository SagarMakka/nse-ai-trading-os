from __future__ import annotations

import uuid
from datetime import date, datetime, time, timezone
from typing import Any

from .common import ArchitectureError, IST, PAPER_SAFETY, iso_utc, parse_timestamp


PILOT_DECISION = "OPERATOR_DECISION: PROCEED_LIMITED_UNATTENDED_PAPER_PILOT"
PILOT_RISK = "OPERATOR_ACKNOWLEDGEMENT: PAPER_ONLY_AUTONOMY_RISK_ACCEPTED"
PILOT_CONTACT = "OPERATOR_EMERGENCY_CONTACT_AVAILABLE: YES"
DEFAULT_MARKET_OPEN_IST = time(9, 15)
DEFAULT_LATEST_START_IST = time(14, 30)
DEFAULT_DEADLINE_IST = time(15, 20)


def build_pilot_permit(
    *,
    target_date: str,
    session_number: int,
    controller_id: str,
    candidate_digest: str,
    readiness_verdict: str,
    operator_decision: str,
    authorization: str,
    risk_acknowledgement: str,
    emergency_contact: str,
    readiness_evidence_sha256: str,
    live_readiness_evidence_sha256: str,
    market_open_ist: time = DEFAULT_MARKET_OPEN_IST,
    latest_start_ist: time = DEFAULT_LATEST_START_IST,
    deadline_ist: time = DEFAULT_DEADLINE_IST,
    issued_at: datetime | None = None,
) -> dict[str, Any]:
    if session_number < 1 or not controller_id.strip():
        raise ArchitectureError("PILOT_PERMIT_IDENTITY_INVALID")
    if len(candidate_digest) != 64 or any(value not in "0123456789abcdef" for value in candidate_digest.lower()):
        raise ArchitectureError("PILOT_CANDIDATE_DIGEST_INVALID")
    if readiness_verdict != "READY_FOR_LIMITED_UNATTENDED_PAPER_PILOT":
        raise ArchitectureError("PILOT_READINESS_CERTIFICATE_REQUIRED")
    if operator_decision != PILOT_DECISION:
        raise ArchitectureError("PILOT_OPERATOR_DECISION_REQUIRED")
    expected_authorization = f"OPERATOR_AUTHORIZATION: RUN_LIMITED_UNATTENDED_PAPER_PILOT_SESSION_{session_number}"
    if authorization != expected_authorization:
        raise ArchitectureError("PILOT_AUTHORIZATION_INVALID")
    if risk_acknowledgement != PILOT_RISK or emergency_contact != PILOT_CONTACT:
        raise ArchitectureError("PILOT_RISK_OR_CONTACT_CONFIRMATION_MISSING")
    if len(readiness_evidence_sha256) != 64 or any(
        character not in "0123456789abcdef" for character in readiness_evidence_sha256.lower()
    ):
        raise ArchitectureError("PILOT_READINESS_EVIDENCE_DIGEST_INVALID")
    if len(live_readiness_evidence_sha256) != 64 or any(
        character not in "0123456789abcdef" for character in live_readiness_evidence_sha256.lower()
    ):
        raise ArchitectureError("PILOT_LIVE_READINESS_EVIDENCE_DIGEST_INVALID")
    try:
        session_date = date.fromisoformat(target_date)
    except ValueError as exc:
        raise ArchitectureError("PILOT_DATE_INVALID") from exc
    observed = issued_at or datetime.now(timezone.utc)
    if observed.tzinfo is None:
        observed = observed.replace(tzinfo=timezone.utc)
    observed = observed.astimezone(timezone.utc)
    if observed.astimezone(IST).date() != session_date:
        raise ArchitectureError("PILOT_DATE_NOT_CURRENT_IST")
    market_open = datetime.combine(session_date, market_open_ist, tzinfo=IST).astimezone(timezone.utc)
    if observed < market_open:
        raise ArchitectureError("PILOT_MARKET_NOT_OPEN")
    cutoff = datetime.combine(session_date, latest_start_ist, tzinfo=IST).astimezone(timezone.utc)
    if observed >= cutoff:
        raise ArchitectureError("PILOT_SAFE_START_CUTOFF_EXPIRED")
    deadline = datetime.combine(session_date, deadline_ist, tzinfo=IST).astimezone(timezone.utc)
    if deadline <= observed:
        raise ArchitectureError("PILOT_DEADLINE_EXPIRED")
    if not market_open < cutoff < deadline:
        raise ArchitectureError("PILOT_SESSION_WINDOW_INVALID")
    return {
        "schema_version": 1,
        "permit_id": f"pilot-{session_number}-{target_date}-{candidate_digest[:12]}-{uuid.uuid4().hex}",
        "permit_type": "LIMITED_UNATTENDED_PILOT",
        "authorization": authorization,
        "pilot_risk_acknowledgement": risk_acknowledgement,
        "pilot_emergency_contact": emergency_contact,
        "operator_decision": operator_decision,
        "readiness_evidence_sha256": readiness_evidence_sha256.lower(),
        "live_readiness_evidence_sha256": live_readiness_evidence_sha256.lower(),
        "session_date_ist": target_date,
        "controller_id": controller_id,
        "expected_runtime_source_digest": candidate_digest,
        "market_open_utc": market_open.isoformat(),
        "hard_deadline_utc": deadline.isoformat(),
        "latest_start_cutoff_utc": cutoff.isoformat(),
        "issued_at_utc": iso_utc(observed),
        **PAPER_SAFETY,
    }


def validate_pilot_start_window(
    permit: Any,
    *,
    now: datetime | None = None,
    market_open_ist: time = DEFAULT_MARKET_OPEN_IST,
    latest_start_ist: time = DEFAULT_LATEST_START_IST,
    deadline_ist: time = DEFAULT_DEADLINE_IST,
) -> dict[str, Any]:
    if not isinstance(permit, dict):
        return {"ok": False, "blockers": ["PILOT_PERMIT_MISSING"]}
    blockers: list[str] = []
    observed = now or datetime.now(timezone.utc)
    if observed.tzinfo is None:
        observed = observed.replace(tzinfo=timezone.utc)
    observed = observed.astimezone(timezone.utc)
    market_open = parse_timestamp(permit.get("market_open_utc"))
    cutoff = parse_timestamp(permit.get("latest_start_cutoff_utc"))
    deadline = parse_timestamp(permit.get("hard_deadline_utc"))
    try:
        session_date = date.fromisoformat(str(permit.get("session_date_ist") or ""))
    except ValueError:
        session_date = None
        blockers.append("PILOT_DATE_INVALID")
    if session_date is not None and observed.astimezone(IST).date() != session_date:
        blockers.append("PILOT_DATE_NOT_CURRENT_IST")
    if session_date is not None:
        expected_market_open = datetime.combine(session_date, market_open_ist, tzinfo=IST).astimezone(timezone.utc)
        expected_cutoff = datetime.combine(session_date, latest_start_ist, tzinfo=IST).astimezone(timezone.utc)
        expected_deadline = datetime.combine(session_date, deadline_ist, tzinfo=IST).astimezone(timezone.utc)
        if market_open != expected_market_open:
            blockers.append("PILOT_MARKET_OPEN_CONTRACT_INVALID")
        if cutoff != expected_cutoff:
            blockers.append("PILOT_SAFE_START_CUTOFF_CONTRACT_INVALID")
        if deadline != expected_deadline:
            blockers.append("PILOT_DEADLINE_CONTRACT_INVALID")
        if observed < expected_market_open:
            blockers.append("PILOT_MARKET_NOT_OPEN")
    elif market_open is None:
        blockers.append("PILOT_MARKET_OPEN_INVALID")
    if cutoff is None:
        blockers.append("PILOT_SAFE_START_CUTOFF_INVALID")
    elif observed >= cutoff:
        blockers.append("PILOT_SAFE_START_CUTOFF_EXPIRED")
    if deadline is None:
        blockers.append("PILOT_DEADLINE_INVALID")
    elif observed >= deadline:
        blockers.append("PILOT_DEADLINE_EXPIRED")
    return {"ok": not blockers, "blockers": sorted(set(blockers))}
