from __future__ import annotations

from pathlib import Path
from typing import Any

from .common import CAMPAIGN_ROOT, atomic_json, iso_utc
from .phase6_session_classifier import classify_automated_observation, classify_supervised_session


def _first_mapping(payload: dict[str, Any], paths: tuple[tuple[str, ...], ...]) -> dict[str, Any]:
    for path in paths:
        value: Any = payload
        for key in path:
            if not isinstance(value, dict):
                value = None
                break
            value = value.get(key)
        if isinstance(value, dict):
            return value
    return {}


def reconciliation_facts(reconciliation: dict[str, Any]) -> dict[str, Any]:
    canonical = _first_mapping(
        reconciliation,
        (
            ("execution_store", "canonical_sqlite"),
            ("canonical_sqlite",),
            ("canonical_state",),
        ),
    )
    projection = canonical.get("projection_health")
    projection = projection if isinstance(projection, dict) else _first_mapping(reconciliation, (("projection_health",),))
    verdict = reconciliation.get("primary_verdict") or reconciliation.get("reconciliation")
    issues = reconciliation.get("issue_codes", reconciliation.get("issues"))
    ready = reconciliation.get("ready") is True or verdict == "READY_CANONICAL_ACTIVE"
    projection_ok = projection.get("status") in {"OK", "HEALTHY"} or projection.get("ok") is True
    return {
        "reconciliation_verdict": verdict,
        "issue_codes": issues,
        "canonical_healthy": ready,
        "projection_healthy": projection_ok,
    }


def build_post_session_report(
    evidence: dict[str, Any],
    reconciliation: dict[str, Any],
    *,
    expected_digest: str,
    output_path: Path | None = None,
) -> dict[str, Any]:
    combined = {
        **evidence,
        **reconciliation_facts(reconciliation),
    }
    if combined.get("session_mode") == "AUTOMATED_OBSERVATION":
        classification = classify_automated_observation(combined, expected_digest=expected_digest)
    else:
        classification = classify_supervised_session(combined, expected_digest=expected_digest)
    report = {
        "schema_version": 1,
        "created_at_utc": iso_utc(),
        "session_id": combined.get("session_id"),
        "session_date_ist": combined.get("session_date_ist"),
        "runtime_source_digest": combined.get("runtime_source_digest"),
        "classification": classification,
        "reconciliation": {
            "primary_verdict": combined.get("reconciliation_verdict"),
            "issue_codes": combined.get("issue_codes"),
        },
        "paper_only": True,
    }
    if output_path is not None:
        atomic_json(output_path, report, root=CAMPAIGN_ROOT)
    return report
