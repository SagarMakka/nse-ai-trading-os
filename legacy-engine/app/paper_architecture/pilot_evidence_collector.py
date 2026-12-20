from __future__ import annotations

import json
import os
import stat
from pathlib import Path
from typing import Any

from .common import ArchitectureError, CAMPAIGN_ROOT, REPOSITORY_ROOT, atomic_json, iso_utc, parse_timestamp, read_json, require_external_path, sha256_file
from .phase6_evidence_collector import (
    MAX_SESSION_STATE_BYTES,
    _read_cycle_rows,
    _read_regular_json,
    build_runtime_session_evidence,
)
from .phase6_post_session import reconciliation_facts
from .phase6_provider_readiness import validate_live_readiness_evidence
from .pilot_evidence import classify_pilot_session
from .pilot_permit import PILOT_CONTACT, PILOT_DECISION, PILOT_RISK


MAX_INTERVENTION_BYTES = 256 * 1024


def _live_readiness_verified(
    *,
    start_result: dict[str, Any],
    permit: dict[str, Any],
    target_date: str,
    expected_digest: str,
    started_at: Any,
) -> bool:
    raw_path = str(start_result.get("live_readiness_path") or "")
    if not raw_path:
        return False
    try:
        path = require_external_path(Path(raw_path), root=CAMPAIGN_ROOT)
        if not path.is_file() or path.is_symlink():
            return False
        payload = read_json(path, {}, root=CAMPAIGN_ROOT)
        digest_matches = sha256_file(path) == permit.get("live_readiness_evidence_sha256")
    except (ArchitectureError, OSError):
        return False
    gate = validate_live_readiness_evidence(
        payload,
        target_date=target_date,
        expected_digest=expected_digest,
        now=started_at,
    )
    return bool(digest_matches and gate["ok"])


def _interventions(path: Path, session_root: Path) -> list[dict[str, Any]]:
    expected = (session_root / "interventions.jsonl").absolute()
    candidate = (path if path.is_absolute() else Path.cwd() / path).absolute()
    if candidate != expected:
        raise ArchitectureError("PILOT_INTERVENTION_LOG_PATH_INVALID")
    resolved_root = require_external_path(session_root, root=CAMPAIGN_ROOT)
    resolved = require_external_path(path, root=CAMPAIGN_ROOT)
    try:
        resolved.relative_to(resolved_root)
    except ValueError as exc:
        raise ArchitectureError("PILOT_INTERVENTION_LOG_OUTSIDE_SESSION_ROOT") from exc
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(resolved, flags)
    except FileNotFoundError:
        raise ArchitectureError("PILOT_INTERVENTION_LOG_MISSING")
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_INTERVENTION_BYTES:
            raise ArchitectureError("PILOT_INTERVENTION_LOG_UNSAFE")
        raw = os.read(descriptor, MAX_INTERVENTION_BYTES + 1)
        if len(raw) > MAX_INTERVENTION_BYTES:
            raise ArchitectureError("PILOT_INTERVENTION_LOG_OVERSIZED")
    finally:
        os.close(descriptor)
    rows: list[dict[str, Any]] = []
    for line in raw.decode("utf-8").splitlines():
        if not line.strip():
            continue
        try:
            value = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ArchitectureError("PILOT_INTERVENTION_LOG_INVALID") from exc
        if not isinstance(value, dict):
            raise ArchitectureError("PILOT_INTERVENTION_ROW_INVALID")
        rows.append(value)
    return rows


def _emergency_stop_verified(raw_path: Any) -> bool:
    try:
        path = require_external_path(Path(str(raw_path or "")), root=CAMPAIGN_ROOT)
    except (ArchitectureError, OSError):
        return False
    expected = (CAMPAIGN_ROOT / "completiond/emergency-stop.sh").resolve()
    return bool(
        path == expected
        and path.is_file()
        and not path.is_symlink()
        and os.access(path, os.X_OK)
    )


def collect_pilot_session_report(
    *,
    session_root: Path,
    target_date: str,
    expected_digest: str,
    controller_id: str,
    session_number: int,
    session_id: str,
    started_at_utc: str,
    reconciliation_path: Path,
    permit_path: Path,
    readiness_path: Path,
    state_path: Path = REPOSITORY_ROOT / "data/paper_session_state.json",
    cycles_path: Path = REPOSITORY_ROOT / "data/paper_session_cycles.jsonl",
) -> dict[str, Any]:
    resolved_root = session_root.resolve()
    try:
        resolved_root.relative_to(CAMPAIGN_ROOT.resolve())
    except ValueError as exc:
        raise ArchitectureError("PILOT_SESSION_ROOT_OUTSIDE_CAMPAIGN") from exc
    start_result = read_json(resolved_root / "start-result.json", {}, root=CAMPAIGN_ROOT)
    permit = read_json(permit_path, {}, root=CAMPAIGN_ROOT)
    reconciliation = read_json(reconciliation_path, {}, root=CAMPAIGN_ROOT)
    readiness = read_json(readiness_path, {}, root=CAMPAIGN_ROOT)
    state = _read_regular_json(state_path, maximum_bytes=MAX_SESSION_STATE_BYTES)
    cycles = _read_cycle_rows(cycles_path, started_at_utc=started_at_utc)
    interventions = _interventions(resolved_root / "interventions.jsonl", resolved_root)
    started = parse_timestamp(started_at_utc)
    deadline = parse_timestamp(permit.get("hard_deadline_utc"))
    expected_authorization = f"OPERATOR_AUTHORIZATION: RUN_LIMITED_UNATTENDED_PAPER_PILOT_SESSION_{session_number}"
    burn_result = start_result.get("burn_in_permit")
    burn_result = burn_result if isinstance(burn_result, dict) else {}
    consumed_permit = burn_result.get("permit")
    consumed_permit = consumed_permit if isinstance(consumed_permit, dict) else {}
    live_readiness_verified = _live_readiness_verified(
        start_result=start_result,
        permit=permit,
        target_date=target_date,
        expected_digest=expected_digest,
        started_at=started,
    )
    expected_permit_path = (
        CAMPAIGN_ROOT / "unattended-pilot/permits" / target_date / f"session-{session_number}.json"
    ).resolve()
    expected_readiness_path = (CAMPAIGN_ROOT / "reports/readiness-audit.json").resolve()
    expected_session_root = (
        CAMPAIGN_ROOT / "unattended-pilot/sessions" / target_date / session_id
    ).resolve()
    permit_verified = bool(
        resolved_root == expected_session_root
        and permit_path.resolve() == expected_permit_path
        and readiness_path.resolve() == expected_readiness_path
        and permit.get("permit_id") == session_id
        and permit.get("permit_type") == "LIMITED_UNATTENDED_PILOT"
        and permit.get("authorization") == expected_authorization
        and permit.get("operator_decision") == PILOT_DECISION
        and permit.get("pilot_risk_acknowledgement") == PILOT_RISK
        and permit.get("pilot_emergency_contact") == PILOT_CONTACT
        and permit.get("session_date_ist") == target_date
        and permit.get("controller_id") == controller_id
        and permit.get("expected_runtime_source_digest") == expected_digest
        and start_result.get("permit_id") == session_id
        and start_result.get("session_number") == session_number
        and start_result.get("target_session_date") == target_date
        and start_result.get("controller_id") == controller_id
        and burn_result.get("ok") is True
        and burn_result.get("status") == "BURN_IN_PERMIT_ACCEPTED"
        and consumed_permit.get("permit_id") == session_id
        and consumed_permit.get("runtime_source_digest") == expected_digest
        and permit.get("readiness_evidence_sha256") == sha256_file(readiness_path)
        and readiness.get("verdict") == "READY_FOR_LIMITED_UNATTENDED_PAPER_PILOT"
        and Path(str(start_result.get("permit_path") or "")).resolve() == expected_permit_path
        and Path(str(start_result.get("readiness_path") or "")).resolve() == expected_readiness_path
        and live_readiness_verified
    )
    deadline_enforced = bool(
        started is not None
        and deadline is not None
        and started < deadline
        and start_result.get("hard_deadline_utc") == permit.get("hard_deadline_utc")
        and start_result.get("deadline_watchdog_armed") is True
    )
    common = build_runtime_session_evidence(
        start_result=start_result,
        reconciliation=reconciliation,
        state=state,
        cycles=cycles,
        target_date=target_date,
        expected_digest=expected_digest,
        session_id=session_id,
    )
    rec = reconciliation_facts(reconciliation)
    evidence = {
        **common,
        **rec,
        "session_mode": "LIMITED_UNATTENDED_PILOT",
        "pilot_authorization_verified": permit_verified,
        "live_readiness_evidence_verified": live_readiness_verified,
        "hard_deadline_enforced": deadline_enforced,
        "emergency_stop_available": _emergency_stop_verified(start_result.get("emergency_stop_path")),
        "provider_ready": common.get("healthy_data_cycles", 0) > 0,
        "daily_reconciliation_clean": rec.get("reconciliation_verdict") == "READY_CANONICAL_ACTIVE" and rec.get("issue_codes") in ([], ()),
        "no_safety_fallback": not any(
            row.get("silent_json_fallback") is True
            or row.get("provider_disagreement") is True
            or str(row.get("provider_readiness_state") or "").upper() in {"PROVIDER_STALE_CACHE_ONLY", "PROVIDER_CACHE_ONLY"}
            for row in cycles
        ),
        "no_state_ambiguity": rec.get("canonical_healthy") is True and rec.get("projection_healthy") is True,
        "routine_operator_interventions": len(interventions),
    }
    classification = classify_pilot_session(evidence, expected_digest=expected_digest)
    report = {
        "schema_version": 1,
        "created_at_utc": iso_utc(),
        "session_id": session_id,
        "session_date_ist": target_date,
        "runtime_source_digest": common.get("runtime_source_digest"),
        "classification": classification,
        "reconciliation": {
            "primary_verdict": rec.get("reconciliation_verdict"),
            "issue_codes": rec.get("issue_codes"),
        },
        "intervention_count": len(interventions),
        "paper_only": True,
    }
    atomic_json(resolved_root / "post-session-summary.json", report, root=CAMPAIGN_ROOT)
    return report
