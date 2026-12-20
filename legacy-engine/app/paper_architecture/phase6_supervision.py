from __future__ import annotations

from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any

from .common import ArchitectureError, CAMPAIGN_ROOT, IST, atomic_json, iso_utc, parse_timestamp, utc_now


CONFIRMATION = "OPERATOR_CONFIRMATION: PRESENT_AND_MONITORING"
EMERGENCY_READY = "OPERATOR_EMERGENCY_STOP_READY: YES"
DEFAULT_WINDOW_START = time(8, 30)
DEFAULT_WINDOW_END = time(14, 30)


def authorization_text(session_number: int) -> str:
    if session_number < 1:
        raise ArchitectureError("SESSION_NUMBER_INVALID")
    return f"OPERATOR_AUTHORIZATION: RUN_SUPERVISED_PAPER_SESSION_{session_number}"


def _parse_date(value: Any) -> date | None:
    try:
        return date.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None


def validate_supervision_record(
    record: Any,
    *,
    target_date: str,
    candidate_digest: str,
    controller_id: str,
    session_number: int,
    window_start: time = DEFAULT_WINDOW_START,
    window_end: time = DEFAULT_WINDOW_END,
) -> dict[str, Any]:
    blockers: list[str] = []
    if not isinstance(record, dict):
        return {"ok": False, "blockers": ["SUPERVISION_RECORD_MISSING"]}
    expected = {
        "schema_version": 1,
        "target_session_date": target_date,
        "operator_authorization": authorization_text(session_number),
        "operator_confirmation": CONFIRMATION,
        "emergency_stop_ready": EMERGENCY_READY,
        "candidate_digest": candidate_digest,
        "controller_id": controller_id,
    }
    for key, value in expected.items():
        if record.get(key) != value:
            blockers.append(f"SUPERVISION_{key.upper()}_MISMATCH")
    recorded = parse_timestamp(record.get("recorded_at_utc"))
    expected_date = _parse_date(target_date)
    if recorded is None or expected_date is None:
        blockers.append("SUPERVISION_RECORDED_AT_INVALID")
    else:
        local = recorded.astimezone(IST)
        if local.date() != expected_date:
            blockers.append("SUPERVISION_RECORDED_DATE_MISMATCH")
        if not window_start <= local.time().replace(tzinfo=None) <= window_end:
            blockers.append("SUPERVISION_RECORDED_OUTSIDE_MONITORING_WINDOW")
    return {"ok": not blockers, "blockers": sorted(set(blockers))}


def create_supervision_record(
    *,
    target_date: str,
    candidate_digest: str,
    controller_id: str,
    session_number: int,
    authorization: str,
    confirmation: str,
    emergency_stop_ready: str,
    now: datetime | None = None,
    output_path: Path | None = None,
    window_start: time = DEFAULT_WINDOW_START,
    window_end: time = DEFAULT_WINDOW_END,
) -> dict[str, Any]:
    observed = (now or utc_now()).astimezone(IST)
    expected_date = _parse_date(target_date)
    if expected_date is None or observed.date() != expected_date:
        raise ArchitectureError("SUPERVISION_TARGET_DATE_NOT_CURRENT_IST")
    local_time = observed.time().replace(tzinfo=None)
    if not window_start <= local_time <= window_end:
        raise ArchitectureError("SUPERVISION_OUTSIDE_MONITORING_WINDOW")
    payload = {
        "schema_version": 1,
        "recorded_at_utc": iso_utc(observed),
        "target_session_date": target_date,
        "operator_authorization": authorization,
        "operator_confirmation": confirmation,
        "emergency_stop_ready": emergency_stop_ready,
        "candidate_digest": candidate_digest,
        "controller_id": controller_id,
    }
    gate = validate_supervision_record(
        payload,
        target_date=target_date,
        candidate_digest=candidate_digest,
        controller_id=controller_id,
        session_number=session_number,
        window_start=window_start,
        window_end=window_end,
    )
    if not gate["ok"]:
        raise ArchitectureError("SUPERVISION_CONFIRMATION_INVALID:" + ",".join(gate["blockers"]))
    if output_path is not None:
        atomic_json(output_path, payload, root=CAMPAIGN_ROOT)
    return payload


def supervision_is_fresh_for_start(
    record: dict[str, Any],
    *,
    now: datetime | None = None,
    maximum_age: timedelta = timedelta(minutes=15),
) -> bool:
    recorded = parse_timestamp(record.get("recorded_at_utc"))
    observed = (now or utc_now()).astimezone(recorded.tzinfo if recorded is not None else IST)
    if recorded is None or recorded > observed + timedelta(seconds=30):
        return False
    age = observed - recorded
    return (
        timedelta(0) <= age <= maximum_age
        and recorded.astimezone(IST).date() == observed.astimezone(IST).date()
    )
