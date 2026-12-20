from __future__ import annotations

from pathlib import Path
from typing import Any

from .common import (
    ARCHITECTURE_VERDICT,
    ArchitectureError,
    CAMPAIGN_ROOT,
    REPOSITORY_ROOT,
    atomic_text,
    iso_utc,
)


FINAL_REQUIREMENTS = (
    "engineering_certificate",
    "architecture_certificate",
    "final_full_pytest",
    "canonical_reconciliation",
    "five_counted_supervised_sessions",
    "operational_recovery_qualification",
    "readiness_pilot_verdict",
    "three_counted_unattended_pilot_sessions",
    "final_source_digest",
    "verified_git_bundle",
    "canonical_sqlite_backup",
    "activation_schema_generation_manifest",
    "operator_runbook",
    "rollback_runbook",
    "no_unresolved_p0_p1_p2",
    "live_execution_permanently_disabled",
    "production_release",
)

BACKUP_REQUIREMENTS = {"verified_git_bundle", "canonical_sqlite_backup"}
FINALIZATION_REQUIREMENTS = BACKUP_REQUIREMENTS | {"production_release"}


def _missing_requirements(evidence: dict[str, Any], requirements: tuple[str, ...]) -> list[str]:
    missing: list[str] = []
    for requirement in requirements:
        row = evidence.get(requirement)
        digest = str(row.get("evidence_sha256") or "") if isinstance(row, dict) else ""
        if (
            not isinstance(row, dict)
            or row.get("status") != "VERIFIED"
            or len(digest) != 64
            or any(character not in "0123456789abcdef" for character in digest.lower())
        ):
            missing.append(requirement)
    if evidence.get("paper_only") is not True:
        missing.append("paper_only")
    if evidence.get("real_broker_execution_disabled") is not True:
        missing.append("real_broker_execution_disabled")
    return sorted(set(missing))


def evaluate_final_backup_admission(evidence: dict[str, Any]) -> dict[str, Any]:
    prerequisites = tuple(value for value in FINAL_REQUIREMENTS if value not in FINALIZATION_REQUIREMENTS)
    missing = _missing_requirements(evidence, prerequisites)
    return {
        "eligible": not missing,
        "status": "FINAL_BACKUP_ADMITTED" if not missing else ARCHITECTURE_VERDICT,
        "missing_requirements": missing,
        "evaluated_at_utc": iso_utc(),
        "paper_only": True,
    }


def evaluate_production_release_admission(evidence: dict[str, Any]) -> dict[str, Any]:
    prerequisites = tuple(value for value in FINAL_REQUIREMENTS if value != "production_release")
    missing = _missing_requirements(evidence, prerequisites)
    return {
        "eligible": not missing,
        "status": "PRODUCTION_RELEASE_ADMITTED" if not missing else ARCHITECTURE_VERDICT,
        "missing_requirements": missing,
        "evaluated_at_utc": iso_utc(),
        "paper_only": True,
    }


def evaluate_final_certification(evidence: dict[str, Any]) -> dict[str, Any]:
    missing = _missing_requirements(evidence, FINAL_REQUIREMENTS)
    verdict = "PROJECT_COMPLETE_PAPER_ONLY" if not missing else ARCHITECTURE_VERDICT
    return {
        "schema_version": 1,
        "verdict": verdict,
        "eligible": not missing,
        "missing_requirements": sorted(set(missing)),
        "evaluated_at_utc": iso_utc(),
        "paper_only": True,
        "real_broker_execution_disabled_required": True,
    }


def render_production_certificate(result: dict[str, Any]) -> str:
    verdict = str(result.get("verdict") or "")
    if verdict not in {"PROJECT_COMPLETE_PAPER_ONLY", ARCHITECTURE_VERDICT}:
        raise ArchitectureError("FINAL_CERTIFICATION_VERDICT_INVALID")
    lines = [
        "# NSE PAPER Runtime Production Certificate",
        "",
        f"Generated: `{iso_utc()}`",
        "",
        f"Verdict: `{verdict}`",
        "",
        "PAPER ONLY. Real broker execution remains permanently disabled.",
        "",
    ]
    missing = result.get("missing_requirements") or []
    if missing:
        lines.extend(["## Missing operational evidence", ""])
        lines.extend(f"- `{item}`" for item in missing)
    else:
        lines.append("All final evidence requirements are verified.")
    return "\n".join(lines) + "\n"


def write_production_certificate(result: dict[str, Any], output: Path) -> None:
    if result.get("verdict") != "PROJECT_COMPLETE_PAPER_ONLY":
        raise ArchitectureError("PRODUCTION_CERTIFICATE_NOT_ELIGIBLE")
    resolved = output.resolve()
    if resolved == (REPOSITORY_ROOT / "docs/PAPER_RUNTIME_PRODUCTION_CERTIFICATE.md").resolve():
        atomic_text(resolved, render_production_certificate(result), root=REPOSITORY_ROOT)
    else:
        atomic_text(resolved, render_production_certificate(result), root=CAMPAIGN_ROOT)
