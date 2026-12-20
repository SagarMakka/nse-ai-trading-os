from __future__ import annotations

import os
import hashlib
import json
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .common import (
    ArchitectureError,
    CAMPAIGN_ROOT,
    REPOSITORY_ROOT,
    require_external_path,
    runtime_source_digest,
)
from .production_certificate import evaluate_final_backup_admission


def _write_secure(path: Path, payload: bytes) -> str:
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(path, flags, 0o600)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
    except Exception:
        path.unlink(missing_ok=True)
        raise
    return hashlib.sha256(payload).hexdigest()


def final_backup_plan(*, timestamp: str = "<UTC_TIMESTAMP>") -> dict[str, Any]:
    return {
        "source_state_root": str(REPOSITORY_ROOT / "data"),
        "repository_root": str(REPOSITORY_ROOT),
        "destination_parent": "/root/nse-trading-engine-backups",
        "expected_destination": f"/root/nse-trading-engine-backups/nse-paper-production-grade-{timestamp}",
        "method": "sqlite3_backup_api_plus_verified_git_bundle",
        "secret_exclusion_required": True,
        "paper_only": True,
    }


def _validated_repository_document(source: Path) -> Path:
    if source.is_symlink():
        raise ArchitectureError(f"FINAL_BACKUP_DOCUMENT_SYMLINK_REFUSED:{source.name}")
    try:
        resolved = require_external_path(source, root=REPOSITORY_ROOT)
    except ArchitectureError as exc:
        raise ArchitectureError("FINAL_BACKUP_DOCUMENT_OUTSIDE_REPOSITORY") from exc
    if not resolved.is_file():
        raise ArchitectureError(f"FINAL_BACKUP_DOCUMENT_MISSING:{source.name}")
    return resolved


def create_final_backup(
    *,
    evidence: dict[str, Any],
    destination_parent: Path,
    production_certificate_text: str,
) -> dict[str, Any]:
    admission = evaluate_final_backup_admission(evidence)
    if not admission["eligible"]:
        raise ArchitectureError(
            "FINAL_BACKUP_PREREQUISITES_MISSING:" + ",".join(admission["missing_requirements"])
        )
    resolved = destination_parent.resolve()
    if resolved != Path("/root/nse-trading-engine-backups").resolve():
        raise ArchitectureError("FINAL_BACKUP_DESTINATION_NOT_APPROVED")
    from app.canonical_active_backup import create_canonical_active_baseline_backup

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    final_root = resolved / f"nse-paper-production-grade-{stamp}"
    if final_root.exists() or final_root.is_symlink():
        raise ArchitectureError("FINAL_BACKUP_DESTINATION_ALREADY_EXISTS")
    result = create_canonical_active_baseline_backup(
        state_root=REPOSITORY_ROOT / "data",
        repository_root=REPOSITORY_ROOT,
        destination_parent=resolved,
        timestamp=stamp,
    )
    created = Path(str(result["backup_root"])).resolve()
    try:
        created.relative_to(resolved)
    except ValueError as exc:
        raise ArchitectureError("CANONICAL_BACKUP_ROOT_OUTSIDE_APPROVED_PARENT") from exc
    if created.is_symlink() or not created.is_dir():
        raise ArchitectureError("CANONICAL_BACKUP_STAGING_ROOT_INVALID")
    required_documents = {
        "operator-runbook.md": REPOSITORY_ROOT / "docs/PAPER_DAILY_OPERATOR_RUNBOOK.md",
        "rollback-runbook.md": REPOSITORY_ROOT / "docs/PAPER_RUNTIME_ROLLBACK_RUNBOOK.md",
        "readiness-certificate.md": REPOSITORY_ROOT / "docs/PAPER_RUNTIME_READINESS_CERTIFICATE.md",
    }
    copied: dict[str, str] = {}
    for destination_name, source in required_documents.items():
        source_resolved = _validated_repository_document(source)
        destination = created / destination_name
        shutil.copyfile(source_resolved, destination, follow_symlinks=False)
        os.chmod(destination, 0o600)
        copied[destination_name] = hashlib.sha256(destination.read_bytes()).hexdigest()
    if (
        "PROJECT_COMPLETE_PAPER_ONLY" not in production_certificate_text
        or "PAPER ONLY" not in production_certificate_text
    ):
        raise ArchitectureError("FINAL_BACKUP_PRODUCTION_CERTIFICATE_INVALID")
    copied["production-certificate.md"] = _write_secure(
        created / "production-certificate.md",
        production_certificate_text.encode("utf-8"),
    )
    evidence_path = created / "final-certification-evidence.json"
    evidence_payload = (json.dumps(evidence, indent=2, sort_keys=True, default=str) + "\n").encode("utf-8")
    copied[evidence_path.name] = _write_secure(evidence_path, evidence_payload)
    production_manifest = {
        "schema_version": 1,
        "paper_only": True,
        "real_broker_execution_disabled_required": True,
        "runtime_source_digest": runtime_source_digest(),
        "canonical_backup_manifest": str(final_root / "backup_manifest.json"),
        "canonical_generation": result.get("generation"),
        "schema_version_canonical": result.get("schema_version"),
        "activation_manifest": result.get("activation_manifest"),
        "copied_files": copied,
        "secret_exclusions": [".env", "credentials", "tokens", "browser-auth state", "provider payloads"],
    }
    production_manifest_path = created / "production_manifest.json"
    _write_secure(
        production_manifest_path,
        (json.dumps(production_manifest, indent=2, sort_keys=True, default=str) + "\n").encode("utf-8"),
    )
    final_descriptor = os.open(created, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(final_descriptor)
    finally:
        os.close(final_descriptor)
    # Publish the production-grade name only after every required artifact is
    # durable. A failed copy leaves a non-production staging backup, never a
    # falsely complete production package.
    os.replace(created, final_root)
    parent_descriptor = os.open(resolved, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(parent_descriptor)
    finally:
        os.close(parent_descriptor)
    return {
        **result,
        "status": "NSE_PAPER_PRODUCTION_BACKUP_VERIFIED",
        "backup_root": str(final_root),
        "manifest_path": str(final_root / "backup_manifest.json"),
        "production_manifest_path": str(final_root / production_manifest_path.name),
        "paper_only": True,
    }
