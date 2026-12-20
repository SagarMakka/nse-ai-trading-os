from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

from .common import ArchitectureError, CAMPAIGN_ROOT, PAPER_SAFETY, REPOSITORY_ROOT, evidence_reference, iso_utc, read_json, require_external_path, runtime_source_digest, sha256_file, EvidenceClass
from .source_freeze import validate_source_freeze
from .phase6_session_classifier import validate_supervised_session_index
from .pilot_evidence import validate_pilot_session_index
from .recovery_drills import validate_operational_recovery_summary
from .production_release import RELEASE_EVIDENCE, validate_production_release_evidence


SOURCE_FREEZE = CAMPAIGN_ROOT / "source-freeze.json"
PHASE6_INDEX = CAMPAIGN_ROOT / "phase6/session-index.json"
RECOVERY_SUMMARY = CAMPAIGN_ROOT / "reports/operational-recovery-summary.json"
READINESS_AUDIT = CAMPAIGN_ROOT / "reports/readiness-audit.json"
PILOT_INDEX = CAMPAIGN_ROOT / "unattended-pilot/session-index.json"
CAMPAIGN_STATE = CAMPAIGN_ROOT / "state.json"
BACKUPS_ROOT = Path("/root/nse-trading-engine-backups")


def git_identity(repository: Path = Path("/root/nse-trading-engine")) -> dict[str, Any]:
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repository, text=True, timeout=15).strip()
    tags = subprocess.check_output(["git", "tag", "--points-at", "HEAD"], cwd=repository, text=True, timeout=15).splitlines()
    return {"head": head, "tags_at_head": sorted(tags)}


def build_final_manifest(evidence_paths: dict[str, Path]) -> dict[str, Any]:
    references = {
        name: evidence_reference(path, classification=EvidenceClass.VERIFIED, root=CAMPAIGN_ROOT)
        for name, path in sorted(evidence_paths.items())
    }
    return {
        "schema_version": 1,
        "created_at_utc": iso_utc(),
        "git": git_identity(),
        "runtime_source_digest": runtime_source_digest(),
        "evidence": references,
        **PAPER_SAFETY,
    }


def _row(path: Path, verified: bool, *, detail: str) -> dict[str, Any]:
    if not verified or not path.is_file() or path.is_symlink():
        return {"status": "NOT_VERIFIED", "evidence_sha256": None, "evidence_path": str(path), "detail": detail}
    return {
        "status": "VERIFIED",
        "evidence_sha256": sha256_file(path),
        "evidence_path": str(path.resolve()),
        "detail": detail,
    }


def _document_row(path: Path, required_text: str) -> dict[str, Any]:
    try:
        text = path.read_text(encoding="utf-8") if path.is_file() and not path.is_symlink() else ""
    except OSError:
        text = ""
    return _row(path, required_text in text, detail=f"required text: {required_text}")


def _resolve_prior_backup_root(root: Path) -> Path | None:
    try:
        resolved = require_external_path(root, root=BACKUPS_ROOT)
    except ArchitectureError:
        return None
    if not resolved.is_dir() or not resolved.name.startswith("nse-paper-production-grade-"):
        return None
    return resolved


def _verified_prior_backup_rows(prior: dict[str, Any], *, expected_digest: str) -> dict[str, Any]:
    bundle = prior.get("verified_git_bundle")
    database = prior.get("canonical_sqlite_backup")
    if not isinstance(bundle, dict) or not isinstance(database, dict):
        return {}
    root = Path(str(bundle.get("backup_root") or ""))
    resolved_root = _resolve_prior_backup_root(root)
    if resolved_root is None:
        return {}
    if (
        database.get("backup_root") != str(resolved_root)
        or bundle.get("evidence_path") != str(resolved_root / "repository.bundle")
        or database.get("evidence_path") != str(resolved_root / "execution_lifecycle.sqlite")
    ):
        return {}
    try:
        manifest = read_json(resolved_root / "backup_manifest.json", {}, root=BACKUPS_ROOT)
        production = read_json(resolved_root / "production_manifest.json", {}, root=BACKUPS_ROOT)
    except ArchitectureError:
        return {}
    files = manifest.get("files") if isinstance(manifest, dict) and isinstance(manifest.get("files"), dict) else {}
    verification = manifest.get("verification") if isinstance(manifest, dict) and isinstance(manifest.get("verification"), dict) else {}
    copied = production.get("copied_files") if isinstance(production, dict) and isinstance(production.get("copied_files"), dict) else {}
    bundle_path = resolved_root / "repository.bundle"
    database_path = resolved_root / "execution_lifecycle.sqlite"
    certificate_path = resolved_root / "production-certificate.md"
    valid = bool(
        bundle_path.is_file()
        and not bundle_path.is_symlink()
        and database_path.is_file()
        and not database_path.is_symlink()
        and certificate_path.is_file()
        and not certificate_path.is_symlink()
        and bundle.get("evidence_sha256") == sha256_file(bundle_path) == files.get("repository.bundle")
        and database.get("evidence_sha256") == sha256_file(database_path) == files.get("execution_lifecycle.sqlite")
        and copied.get("production-certificate.md") == sha256_file(certificate_path)
        and production.get("runtime_source_digest") == expected_digest
        and manifest.get("paper_only") is True
        and production.get("paper_only") is True
        and verification.get("git_bundle") == "OK"
        and verification.get("sqlite_integrity_check") == "ok"
        and verification.get("source_unchanged") is True
        and verification.get("table_counts_match") is True
    )
    return {
        "verified_git_bundle": dict(bundle),
        "canonical_sqlite_backup": dict(database),
    } if valid else {}


def derive_final_certification_evidence(existing: dict[str, Any] | None = None) -> dict[str, Any]:
    """Derive final claims from durable evidence; never promote user flags."""
    freeze = read_json(SOURCE_FREEZE, {}, root=CAMPAIGN_ROOT)
    freeze = freeze if isinstance(freeze, dict) else {}
    freeze_status = validate_source_freeze(freeze) if freeze else {"ok": False, "blockers": ["SOURCE_FREEZE_MISSING"]}
    reconciliation = freeze.get("reconciliation") if isinstance(freeze.get("reconciliation"), dict) else {}
    counts = reconciliation.get("position_counts") if isinstance(reconciliation.get("position_counts"), dict) else {}
    full_pytest = freeze.get("full_pytest") if isinstance(freeze.get("full_pytest"), dict) else {}
    phase6 = read_json(PHASE6_INDEX, {}, root=CAMPAIGN_ROOT)
    frozen_digest = str(freeze.get("runtime_source_digest") or "")
    phase6_validation = validate_supervised_session_index(
        phase6,
        expected_digest=frozen_digest,
        root=CAMPAIGN_ROOT,
    )
    phase6_summary = phase6_validation.get("summary") if isinstance(phase6_validation.get("summary"), dict) else {}
    recovery = read_json(RECOVERY_SUMMARY, {}, root=CAMPAIGN_ROOT)
    recovery_validation = validate_operational_recovery_summary(recovery, root=CAMPAIGN_ROOT)
    readiness = read_json(READINESS_AUDIT, {}, root=CAMPAIGN_ROOT)
    pilot = read_json(PILOT_INDEX, {}, root=CAMPAIGN_ROOT)
    pilot_validation = validate_pilot_session_index(
        pilot,
        expected_digest=frozen_digest,
        root=CAMPAIGN_ROOT,
    )
    pilot_summary = pilot_validation.get("summary") if isinstance(pilot_validation.get("summary"), dict) else {}
    campaign = read_json(CAMPAIGN_STATE, {}, root=CAMPAIGN_ROOT)
    campaign = campaign if isinstance(campaign, dict) else {}
    canonical = reconciliation.get("execution_store") if isinstance(reconciliation.get("execution_store"), dict) else {}
    canonical = canonical.get("canonical_sqlite") if isinstance(canonical.get("canonical_sqlite"), dict) else canonical
    manifest_bound = bool(
        freeze_status["ok"]
        and canonical.get("schema_version") is not None
        and canonical.get("generation")
        and canonical.get("activation_manifest")
    )
    reconciliation_clean = bool(
        reconciliation.get("primary_verdict") == "READY_CANONICAL_ACTIVE"
        and (
            reconciliation.get("issue_codes")
            if "issue_codes" in reconciliation
            else reconciliation.get("issues")
        ) in ([], ())
        and counts.get("OPEN") == 0
        and counts.get("EXIT_PENDING") == 0
    )
    safety_verified = bool(
        freeze_status["ok"]
        and freeze.get("paper_only") is True
        and freeze.get("allow_live_trading") is False
        and freeze.get("live_order_enabled") is False
        and freeze.get("real_broker_execution_disabled_required") is True
    )
    release = read_json(RELEASE_EVIDENCE, {}, root=CAMPAIGN_ROOT)
    release_validation = validate_production_release_evidence(
        release,
        expected_digest=frozen_digest,
        repository=REPOSITORY_ROOT,
    )
    evidence = {
        "schema_version": 1,
        "derived_at_utc": iso_utc(),
        "engineering_certificate": _document_row(
            REPOSITORY_ROOT / "docs/PAPER_RUNTIME_ENGINEERING_CERTIFICATE.md",
            "ENGINEERING_COMPLETE_READY_FOR_OPERATIONAL_QUALIFICATION",
        ),
        "architecture_certificate": _document_row(
            REPOSITORY_ROOT / "docs/PAPER_RUNTIME_ARCHITECTURE_CERTIFICATE.md",
            "ARCHITECTURE_COMPLETE_PENDING_OPERATIONAL_VALIDATION",
        ),
        "final_full_pytest": _row(
            SOURCE_FREEZE,
            freeze_status["ok"] and full_pytest.get("exit_code") == 0 and bool(str(full_pytest.get("summary") or "").strip()),
            detail="source-freeze-bound full serial pytest",
        ),
        "canonical_reconciliation": _row(SOURCE_FREEZE, reconciliation_clean, detail="READY_CANONICAL_ACTIVE with flat state"),
        "five_counted_supervised_sessions": _row(
            PHASE6_INDEX,
            phase6_validation["ok"]
            and phase6_summary.get("phase6_evidence_complete") is True
            and isinstance(phase6_summary.get("counted_sessions"), int)
            and phase6_summary.get("counted_sessions") >= 5
            and len(set(phase6_summary.get("distinct_dates") or [])) >= 5,
            detail="five distinct strictly classified supervised sessions",
        ),
        "operational_recovery_qualification": _row(
            RECOVERY_SUMMARY,
            recovery_validation["ok"],
            detail="required operational recovery drills",
        ),
        "readiness_pilot_verdict": _row(
            READINESS_AUDIT,
            isinstance(readiness, dict) and readiness.get("verdict") == "READY_FOR_LIMITED_UNATTENDED_PAPER_PILOT",
            detail="evidence-derived readiness verdict",
        ),
        "three_counted_unattended_pilot_sessions": _row(
            PILOT_INDEX,
            pilot_validation["ok"]
            and pilot_summary.get("pilot_complete") is True
            and isinstance(pilot_summary.get("counted_sessions"), int)
            and pilot_summary.get("counted_sessions") >= 3
            and len(set(pilot_summary.get("distinct_dates") or [])) >= 3,
            detail="three distinct strictly classified unattended pilot sessions",
        ),
        "final_source_digest": _row(SOURCE_FREEZE, freeze_status["ok"], detail="current immutable source freeze"),
        "activation_schema_generation_manifest": _row(SOURCE_FREEZE, manifest_bound, detail="canonical activation/schema/generation binding"),
        "operator_runbook": _document_row(REPOSITORY_ROOT / "docs/PAPER_DAILY_OPERATOR_RUNBOOK.md", "PAPER ONLY"),
        "rollback_runbook": _document_row(REPOSITORY_ROOT / "docs/PAPER_RUNTIME_ROLLBACK_RUNBOOK.md", "temporary restore"),
        "no_unresolved_p0_p1_p2": _row(
            CAMPAIGN_STATE,
            campaign.get("remaining_findings") in ([], ())
            and not any(str(item).upper().startswith(("P0", "P1", "P2")) for item in campaign.get("blockers", []) if item),
            detail="campaign finding disposition",
        ),
        "live_execution_permanently_disabled": _row(SOURCE_FREEZE, safety_verified, detail="PAPER-only source freeze safety contract"),
        "production_release": _row(
            RELEASE_EVIDENCE,
            release_validation["ok"],
            detail="final certificate commit and immutable production tag",
        ),
        "paper_only": safety_verified,
        "real_broker_execution_disabled": safety_verified,
        "runtime_source_digest": freeze.get("runtime_source_digest"),
        "source_freeze_blockers": freeze_status.get("blockers", []),
    }
    prior = existing if isinstance(existing, dict) else {}
    evidence.update(_verified_prior_backup_rows(prior, expected_digest=frozen_digest))
    return evidence
