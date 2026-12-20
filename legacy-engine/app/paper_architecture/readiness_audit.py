from __future__ import annotations

from pathlib import Path
from typing import Any

from .common import (
    ArchitectureError,
    CAMPAIGN_ROOT,
    EvidenceClass,
    atomic_json,
    evidence_reference,
    iso_utc,
    read_json,
    require_external_path,
    sha256_file,
)


CLAIMS: dict[str, bool] = {
    "git_source_digest": False,
    "immutable_tags": False,
    "sqlite_authority": False,
    "schema_generation": False,
    "activation_marker": False,
    "projection_health": False,
    "operation_identity": False,
    "accounting": False,
    "idempotency": False,
    "transition_owner": False,
    "lifecycle_coordinator": False,
    "monitor_owner": False,
    "provider_evidence": True,
    "typed_exit_quote": False,
    "final30_authority": False,
    "api_security_purity": False,
    "backup_provenance": False,
    "release_environment": False,
    "evidence_confinement": False,
    "bounded_histories": False,
    "supervised_session_evidence": True,
    "recovery_drill_evidence": True,
    "full_pytest": False,
    "reconciliation": False,
    "unresolved_findings": False,
    "paper_only_safety": False,
}

VERIFIED_REQUIRED = {
    "git_source_digest",
    "immutable_tags",
    "sqlite_authority",
    "schema_generation",
    "activation_marker",
    "projection_health",
    "operation_identity",
    "accounting",
    "backup_provenance",
    "release_environment",
    "evidence_confinement",
    "reconciliation",
    "unresolved_findings",
    "paper_only_safety",
}

SOURCE_FREEZE_CANONICAL_CLAIMS = {
    "sqlite_authority",
    "schema_generation",
    "activation_marker",
    "projection_health",
    "operation_identity",
    "accounting",
    "idempotency",
}
SOURCE_FREEZE_TEST_CLAIMS = {
    "transition_owner",
    "lifecycle_coordinator",
    "monitor_owner",
    "typed_exit_quote",
    "final30_authority",
    "api_security_purity",
    "release_environment",
    "evidence_confinement",
    "bounded_histories",
}

SOURCE_FREEZE_PATH = CAMPAIGN_ROOT / "source-freeze.json"
PHASE6_INDEX_PATH = CAMPAIGN_ROOT / "phase6/session-index.json"
RECOVERY_SUMMARY_PATH = CAMPAIGN_ROOT / "reports/operational-recovery-summary.json"
CAMPAIGN_STATE_PATH = CAMPAIGN_ROOT / "state.json"
DEFAULT_READINESS_MANIFEST_PATH = CAMPAIGN_ROOT / "readiness-evidence-manifest.json"


def _verify_reference(reference: Any) -> tuple[bool, list[str]]:
    if not isinstance(reference, dict):
        return False, ["EVIDENCE_REFERENCE_MISSING"]
    try:
        resolved = require_external_path(
            Path(str(reference.get("path") or "")),
            root=CAMPAIGN_ROOT,
        )
    except (ArchitectureError, OSError):
        return False, ["EVIDENCE_PATH_UNSAFE"]
    if not resolved.is_file() or resolved.is_symlink():
        return False, ["EVIDENCE_FILE_UNAVAILABLE"]
    expected_hash = str(reference.get("sha256") or "")
    if not expected_hash or sha256_file(resolved) != expected_hash:
        return False, ["EVIDENCE_DIGEST_MISMATCH"]
    return True, []


def _reference_payload(reference: Any) -> dict[str, Any]:
    if not isinstance(reference, dict):
        return {}
    path = Path(str(reference.get("path") or ""))
    try:
        payload = read_json(path, {}, root=CAMPAIGN_ROOT)
    except ArchitectureError:
        return {}
    return payload if isinstance(payload, dict) else {}


def _source_freeze_blockers(payload: dict[str, Any]) -> list[str]:
    if payload.get("status") != "SOURCE_FROZEN":
        return ["SOURCE_FREEZE_EVIDENCE_REQUIRED"]
    from .source_freeze import validate_source_freeze

    validation = validate_source_freeze(payload)
    return [] if validation["ok"] else ["SOURCE_FREEZE_INVALID", *validation["blockers"]]


def _result_value(payload: dict[str, Any], key: str) -> Any:
    compact = payload.get(f"{key}_result")
    if compact is not None:
        return compact
    nested = payload.get(key)
    return nested.get("result") if isinstance(nested, dict) else None


def _canonical_source_freeze_blockers(claim: str, payload: dict[str, Any]) -> list[str]:
    blockers = _source_freeze_blockers(payload)
    if blockers:
        return blockers
    reconciliation = payload.get("reconciliation")
    reconciliation = reconciliation if isinstance(reconciliation, dict) else {}
    store = reconciliation.get("execution_store")
    store = store if isinstance(store, dict) else {}
    canonical = store.get("canonical_sqlite")
    canonical = canonical if isinstance(canonical, dict) else {}
    marker = canonical.get("marker")
    marker = marker if isinstance(marker, dict) else {}
    operation = canonical.get("operation_identity")
    operation = operation if isinstance(operation, dict) else {}
    projection = canonical.get("projection_health")
    projection = projection if isinstance(projection, dict) else {}
    checks = {
        "sqlite_authority": bool(
            canonical.get("state") == "ACTIVE_CANONICAL_SQLITE"
            and canonical.get("active") is True
            and canonical.get("integrity_check") == "ok"
            and canonical.get("silent_json_fallback") is False
            and store.get("sqlite_authority") == "CANONICAL"
        ),
        "schema_generation": bool(
            canonical.get("schema_version") == canonical.get("supported_schema_version")
            and isinstance(canonical.get("schema_version"), int)
            and canonical.get("generation")
        ),
        "activation_marker": bool(
            canonical.get("marker_status") == "ACTIVE"
            and marker.get("status") == "ACTIVE"
            and marker.get("generation") == canonical.get("generation")
            and marker.get("manifest_id") == canonical.get("activation_manifest")
            and marker.get("json_authority") == "PROJECTION_ONLY"
            and marker.get("no_json_fallback") is True
        ),
        "projection_health": projection.get("status") == "OK",
        "operation_identity": operation.get("status") == "OK",
        "accounting": _result_value(reconciliation, "pnl") == "MATCH",
        "idempotency": _result_value(reconciliation, "transition_idempotency") == "MATCH",
    }
    return [] if checks.get(claim) is True else [f"{claim.upper()}_SOURCE_FREEZE_SEMANTICS_INVALID"]


def _semantic_blockers(claim: str, payload: dict[str, Any]) -> list[str]:
    if claim == "full_pytest":
        if payload.get("status") == "SOURCE_FROZEN":
            blockers = _source_freeze_blockers(payload)
            full_pytest = payload.get("full_pytest") if isinstance(payload.get("full_pytest"), dict) else {}
            return blockers if blockers else (
                []
                if full_pytest.get("exit_code") == 0 and str(full_pytest.get("summary") or "").strip()
                else ["FULL_PYTEST_RESULT_NOT_GREEN"]
            )
        return [] if payload.get("exit_code") == 0 and str(payload.get("summary") or "").strip() else ["FULL_PYTEST_RESULT_NOT_GREEN"]
    if claim == "reconciliation":
        if payload.get("status") == "SOURCE_FROZEN":
            freeze_blockers = _source_freeze_blockers(payload)
            if freeze_blockers:
                return freeze_blockers
            payload = payload.get("reconciliation") if isinstance(payload.get("reconciliation"), dict) else {}
        counts = payload.get("position_counts") if isinstance(payload.get("position_counts"), dict) else {}
        issues = payload.get("issue_codes") if "issue_codes" in payload else payload.get("issues")
        clean = (
            payload.get("primary_verdict") == "READY_CANONICAL_ACTIVE"
            and issues in ([], ())
            and counts.get("OPEN") == 0
            and counts.get("EXIT_PENDING") == 0
        )
        return [] if clean else ["RECONCILIATION_SEMANTICS_NOT_CLEAN"]
    if claim == "paper_only_safety":
        clean = (
            payload.get("paper_only") is True
            and payload.get("allow_live_trading") is False
            and payload.get("live_order_enabled") is False
            and payload.get("real_broker_execution_disabled_required") is True
        )
        return [] if clean else ["PAPER_ONLY_SAFETY_SEMANTICS_UNVERIFIED"]
    if claim in SOURCE_FREEZE_CANONICAL_CLAIMS:
        return _canonical_source_freeze_blockers(claim, payload)
    if claim in SOURCE_FREEZE_TEST_CLAIMS:
        return _source_freeze_blockers(payload)
    if claim in {"provider_evidence", "supervised_session_evidence"}:
        from .phase6_session_classifier import validate_supervised_session_index

        expected_digest = str(payload.get("runtime_source_digest") or "")
        validation = validate_supervised_session_index(
            payload,
            expected_digest=expected_digest,
            root=CAMPAIGN_ROOT,
        )
        summary = validation.get("summary") if isinstance(validation.get("summary"), dict) else {}
        complete = validation["ok"] and summary.get("phase6_evidence_complete") is True
        if claim == "provider_evidence":
            complete = bool(
                complete
                and summary.get("dhan_primary_evidence_present") is True
                and summary.get("zerodha_fallback_evidence_present") is True
            )
        return [] if complete else [
            f"{claim.upper()}_SEMANTICS_INCOMPLETE",
            *validation.get("blockers", []),
        ]
    if claim == "recovery_drill_evidence":
        from .recovery_drills import validate_operational_recovery_summary

        validation = validate_operational_recovery_summary(payload, root=CAMPAIGN_ROOT)
        return [] if validation["ok"] else [
            "RECOVERY_DRILL_EVIDENCE_SEMANTICS_INCOMPLETE",
            *validation["blockers"],
        ]
    if claim == "backup_provenance":
        from .recovery_drills import validate_operational_recovery_summary

        validation = validate_operational_recovery_summary(payload, root=CAMPAIGN_ROOT)
        return [] if validation["ok"] else ["BACKUP_RECOVERY_PROVENANCE_UNVERIFIED", *validation["blockers"]]
    if claim == "unresolved_findings":
        remaining = payload.get("remaining_findings")
        recorded_blockers = payload.get("blockers")
        clean = (
            remaining in ([], ())
            and isinstance(recorded_blockers, (list, tuple))
            and not any(
                str(item).strip().upper().startswith(("P0", "P1", "P2"))
                for item in recorded_blockers
            )
        )
        return [] if clean else ["UNRESOLVED_P0_P1_P2_DISPOSITION_UNVERIFIED"]
    if claim in {"git_source_digest", "immutable_tags"}:
        from .source_freeze import validate_source_freeze

        status = validate_source_freeze(payload)
        return [] if status["ok"] else ["SOURCE_FREEZE_INVALID", *status["blockers"]]
    return []


def build_default_readiness_manifest(
    *,
    output_path: Path = DEFAULT_READINESS_MANIFEST_PATH,
) -> dict[str, Any]:
    source_verified = {
        "git_source_digest",
        "immutable_tags",
        *SOURCE_FREEZE_CANONICAL_CLAIMS,
        "full_pytest",
        "reconciliation",
        "paper_only_safety",
    }
    source_test = set(SOURCE_FREEZE_TEST_CLAIMS)
    operational_phase6 = {"provider_evidence", "supervised_session_evidence"}
    operational_recovery = {"recovery_drill_evidence", "backup_provenance"}
    claims: dict[str, Any] = {}
    for claim in CLAIMS:
        if claim in source_verified:
            path = SOURCE_FREEZE_PATH
            classification = EvidenceClass.VERIFIED
        elif claim in source_test:
            path = SOURCE_FREEZE_PATH
            classification = EvidenceClass.TEST_VERIFIED_ONLY
        elif claim in operational_phase6:
            path = PHASE6_INDEX_PATH
            classification = EvidenceClass.OPERATIONALLY_VERIFIED
        elif claim in operational_recovery:
            path = RECOVERY_SUMMARY_PATH
            classification = EvidenceClass.OPERATIONALLY_VERIFIED
        elif claim == "unresolved_findings":
            path = CAMPAIGN_STATE_PATH
            classification = EvidenceClass.VERIFIED
        else:
            raise ArchitectureError(f"READINESS_DEFAULT_EVIDENCE_ROUTE_MISSING:{claim}")
        try:
            reference = evidence_reference(path, classification=classification, root=CAMPAIGN_ROOT)
            status = "PASS"
        except (ArchitectureError, OSError):
            reference = None
            status = "NOT_VERIFIED"
            classification = EvidenceClass.NOT_VERIFIED
        claims[claim] = {
            "status": status,
            "classification": classification.value,
            "evidence": reference,
        }
    manifest = {
        "schema_version": 1,
        "created_at_utc": iso_utc(),
        "source": "DETERMINISTIC_KNOWN_CAMPAIGN_ARTIFACTS",
        "claims": claims,
    }
    atomic_json(output_path, manifest, root=CAMPAIGN_ROOT)
    return manifest


def evaluate_readiness_manifest(manifest: dict[str, Any]) -> dict[str, Any]:
    rows = manifest.get("claims") if isinstance(manifest, dict) else None
    rows = rows if isinstance(rows, dict) else {}
    results: dict[str, Any] = {}
    blockers: list[str] = []
    residual_risks: list[str] = []
    for claim, operational_required in CLAIMS.items():
        row = rows.get(claim)
        if not isinstance(row, dict):
            results[claim] = {"classification": EvidenceClass.NOT_VERIFIED.value, "verified": False, "blockers": ["CLAIM_MISSING"]}
            blockers.append(claim)
            continue
        try:
            classification = EvidenceClass(str(row.get("classification")))
        except ValueError:
            classification = EvidenceClass.NOT_VERIFIED
        reference_ok, reference_blockers = _verify_reference(row.get("evidence"))
        status_ok = row.get("status") == "PASS"
        if operational_required:
            class_ok = classification == EvidenceClass.OPERATIONALLY_VERIFIED
        elif claim in VERIFIED_REQUIRED:
            class_ok = classification in {
                EvidenceClass.VERIFIED,
                EvidenceClass.OPERATIONALLY_VERIFIED,
            }
        else:
            class_ok = classification in {
                EvidenceClass.VERIFIED,
                EvidenceClass.OPERATIONALLY_VERIFIED,
                EvidenceClass.TEST_VERIFIED_ONLY,
            }
        payload = _reference_payload(row.get("evidence")) if reference_ok else {}
        semantic_blockers = _semantic_blockers(claim, payload) if reference_ok else []
        verified = reference_ok and status_ok and class_ok and not semantic_blockers
        row_blockers = list(reference_blockers)
        row_blockers.extend(semantic_blockers)
        if not status_ok:
            row_blockers.append("CLAIM_STATUS_NOT_PASS")
        if not class_ok:
            row_blockers.append("EVIDENCE_CLASS_INSUFFICIENT")
        residual_only = bool(
            classification == EvidenceClass.RESIDUAL_RISK
            and reference_ok
            and status_ok
            and not semantic_blockers
        )
        if classification == EvidenceClass.RESIDUAL_RISK:
            residual_risks.append(claim)
        if not verified and not residual_only:
            blockers.append(claim)
        if residual_only:
            row_blockers = ["RESIDUAL_RISK"]
        results[claim] = {"classification": classification.value, "verified": verified, "blockers": row_blockers}

    supervised = rows.get("supervised_session_evidence", {})
    recovery = rows.get("recovery_drill_evidence", {})
    supervised_payload = _reference_payload(supervised.get("evidence")) if isinstance(supervised, dict) else {}
    supervised_summary = supervised_payload.get("summary") if isinstance(supervised_payload.get("summary"), dict) else {}
    raw_count = supervised_summary.get("counted_sessions")
    supervised_count = (
        raw_count
        if isinstance(raw_count, int) and not isinstance(raw_count, bool) and raw_count >= 0
        else 0
    )
    raw_dates = supervised_summary.get("distinct_dates")
    distinct_dates = len({str(value) for value in raw_dates}) if isinstance(raw_dates, list) else 0
    if supervised_count < 5 or distinct_dates < 5 or supervised_summary.get("phase6_evidence_complete") is not True:
        blockers.append("supervised_session_minimum")
    recovery_payload = _reference_payload(recovery.get("evidence")) if isinstance(recovery, dict) else {}
    if (
        recovery_payload.get("required_drills_complete") is not True
        or recovery_payload.get("classification") != EvidenceClass.OPERATIONALLY_VERIFIED.value
    ):
        blockers.append("recovery_drill_minimum")

    blockers = sorted(set(blockers))
    if blockers:
        verdict = "BLOCKED"
    elif residual_risks:
        verdict = "INCONCLUSIVE"
    else:
        verdict = "READY_FOR_LIMITED_UNATTENDED_PAPER_PILOT"
    return {
        "schema_version": 1,
        "verdict": verdict,
        "claims": results,
        "blockers": blockers,
        "residual_risks": sorted(set(residual_risks)),
        "supervised_count": supervised_count,
        "supervised_distinct_dates": distinct_dates,
    }


def audit_manifest_file(path: Path) -> dict[str, Any]:
    manifest = read_json(path, {}, root=CAMPAIGN_ROOT)
    if not isinstance(manifest, dict):
        raise ArchitectureError("READINESS_MANIFEST_INVALID")
    return evaluate_readiness_manifest(manifest)
