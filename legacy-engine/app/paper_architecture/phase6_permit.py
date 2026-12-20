from __future__ import annotations

import uuid
from datetime import date, datetime, time, timezone
from typing import Any
from zoneinfo import ZoneInfo

from .common import ArchitectureError, PAPER_SAFETY, iso_utc
from .phase6_gate import evaluate_start_gate
from .phase6_supervision import supervision_is_fresh_for_start, validate_supervision_record


IST = ZoneInfo("Asia/Kolkata")


def build_supervised_permit(
    *,
    target_date: str,
    session_number: int,
    controller_id: str,
    candidate_digest: str,
    supervision_record: dict[str, Any],
    start_facts: dict[str, Any],
    market_open_ist: time = time(9, 15),
    latest_start_ist: time = time(14, 30),
    deadline_ist: time = time(15, 20),
    issued_at: datetime | None = None,
) -> dict[str, Any]:
    if session_number < 1 or not controller_id.strip():
        raise ArchitectureError("SUPERVISED_PERMIT_IDENTITY_INVALID")
    if len(candidate_digest) != 64 or any(value not in "0123456789abcdef" for value in candidate_digest.lower()):
        raise ArchitectureError("SUPERVISED_CANDIDATE_DIGEST_INVALID")
    gate = evaluate_start_gate(start_facts)
    if not gate["ready"]:
        raise ArchitectureError("PHASE6_START_GATE_BLOCKED:" + ",".join(gate["blockers"]))
    supervision = validate_supervision_record(
        supervision_record,
        target_date=target_date,
        candidate_digest=candidate_digest,
        controller_id=controller_id,
        session_number=session_number,
    )
    if not supervision["ok"]:
        raise ArchitectureError("SUPERVISION_GATE_BLOCKED:" + ",".join(supervision["blockers"]))
    try:
        session_date = date.fromisoformat(target_date)
    except ValueError as exc:
        raise ArchitectureError("SESSION_DATE_INVALID") from exc
    observed = issued_at or datetime.now(timezone.utc)
    if observed.tzinfo is None:
        observed = observed.replace(tzinfo=timezone.utc)
    observed = observed.astimezone(timezone.utc)
    if observed.astimezone(IST).date() != session_date:
        raise ArchitectureError("SUPERVISED_PERMIT_DATE_NOT_CURRENT_IST")
    market_open = datetime.combine(session_date, market_open_ist, tzinfo=IST).astimezone(timezone.utc)
    if observed < market_open:
        raise ArchitectureError("SUPERVISED_MARKET_NOT_OPEN")
    cutoff = datetime.combine(session_date, latest_start_ist, tzinfo=IST).astimezone(timezone.utc)
    if observed >= cutoff:
        raise ArchitectureError("SUPERVISED_SAFE_START_CUTOFF_EXPIRED")
    if not supervision_is_fresh_for_start(supervision_record, now=observed):
        raise ArchitectureError("SUPERVISION_RECORD_NOT_FRESH_FOR_START")
    deadline = datetime.combine(session_date, deadline_ist, tzinfo=IST).astimezone(timezone.utc)
    if deadline <= observed:
        raise ArchitectureError("SESSION_DEADLINE_EXPIRED")
    permit_id = f"supervised-{session_number}-{target_date}-{candidate_digest[:12]}-{uuid.uuid4().hex}"
    return {
        "schema_version": 1,
        "permit_id": permit_id,
        "permit_type": "SUPERVISED",
        "authorization": f"OPERATOR_AUTHORIZATION: RUN_SUPERVISED_PAPER_SESSION_{session_number}",
        "operator_confirmation": "OPERATOR_CONFIRMATION: PRESENT_AND_MONITORING",
        "emergency_stop_ready": "OPERATOR_EMERGENCY_STOP_READY: YES",
        "session_date_ist": target_date,
        "controller_id": controller_id,
        "expected_runtime_source_digest": candidate_digest,
        "hard_deadline_utc": deadline.isoformat(),
        "latest_start_cutoff_utc": cutoff.isoformat(),
        "issued_at_utc": iso_utc(observed),
        **PAPER_SAFETY,
    }


def canonical_permit_preflight(permit: dict[str, Any], *, now: datetime | None = None) -> dict[str, Any]:
    from app.burn_in_controller import validate_burn_in_start_permit

    return validate_burn_in_start_permit(permit, consume=False, now=now)
