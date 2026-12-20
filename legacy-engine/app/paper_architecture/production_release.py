from __future__ import annotations

import re
import subprocess
from pathlib import Path
from typing import Any

from .common import (
    ArchitectureError,
    CAMPAIGN_ROOT,
    REPOSITORY_ROOT,
    atomic_json,
    atomic_text,
    iso_utc,
    runtime_source_digest,
    sha256_file,
)


FINAL_COMMIT_SUBJECT = "Certify production grade NSE PAPER runtime"
PRODUCTION_TAG_PATTERN = re.compile(r"^nse-paper-runtime-production-grade-v([1-9][0-9]*)$")
RELEASE_EVIDENCE = CAMPAIGN_ROOT / "certificates/final-production-release.json"
REPOSITORY_CERTIFICATE = REPOSITORY_ROOT / "docs/PAPER_RUNTIME_PRODUCTION_CERTIFICATE.md"
REPOSITORY_READINESS_CERTIFICATE = REPOSITORY_ROOT / "docs/PAPER_RUNTIME_READINESS_CERTIFICATE.md"
READINESS_RELEASE_VERDICT = "READY_FOR_LIMITED_UNATTENDED_PAPER_PILOT"


def next_production_tag(existing_tags: list[str]) -> str:
    revisions = [
        int(match.group(1))
        for value in existing_tags
        if (match := PRODUCTION_TAG_PATTERN.fullmatch(str(value).strip()))
    ]
    return f"nse-paper-runtime-production-grade-v{max(revisions, default=0) + 1}"


def production_release_plan() -> dict[str, Any]:
    return {
        "schema_version": 1,
        "commit_subject": FINAL_COMMIT_SUBJECT,
        "tag_pattern": PRODUCTION_TAG_PATTERN.pattern,
        "staged_files": [
            "docs/PAPER_RUNTIME_PRODUCTION_CERTIFICATE.md",
            "docs/PAPER_RUNTIME_READINESS_CERTIFICATE.md",
        ],
        "runtime_source_change": False,
        "paper_only": True,
    }


def _git_output(arguments: list[str], *, repository: Path = REPOSITORY_ROOT) -> str:
    return subprocess.check_output(
        ["git", *arguments],
        cwd=repository,
        text=True,
        timeout=30,
    ).strip()


def _pre_release_tree_blockers(repository: Path = REPOSITORY_ROOT) -> list[str]:
    paths = set()
    for arguments in (
        ["diff", "--name-only"],
        ["diff", "--cached", "--name-only"],
        ["ls-files", "--others", "--exclude-standard"],
    ):
        paths.update(value for value in _git_output(arguments, repository=repository).splitlines() if value)
    allowed_exact = {
        "docs/PAPER_RUNTIME_PRODUCTION_CERTIFICATE.md",
        "docs/PAPER_RUNTIME_READINESS_CERTIFICATE.md",
        "docs/PERMANENT_BROWSER_ACCESS.md",
    }
    return sorted(
        f"FINAL_RELEASE_UNRELATED_WORKTREE_PATH:{path}"
        for path in paths
        if path not in allowed_exact and not path.startswith(("data/", "logs/"))
    )


def _production_tags_at_head(*, repository: Path) -> list[str]:
    return sorted(
        value
        for value in _git_output(["tag", "--points-at", "HEAD"], repository=repository).splitlines()
        if PRODUCTION_TAG_PATTERN.fullmatch(value)
    )


def _release_payload(*, repository: Path, tag: str, expected_digest: str) -> dict[str, Any]:
    certificate = repository / "docs/PAPER_RUNTIME_PRODUCTION_CERTIFICATE.md"
    readiness_certificate = repository / "docs/PAPER_RUNTIME_READINESS_CERTIFICATE.md"
    return {
        "schema_version": 1,
        "status": "PRODUCTION_RELEASE_VERIFIED",
        "created_at_utc": iso_utc(),
        "head": _git_output(["rev-parse", "HEAD"], repository=repository),
        "production_tag": tag,
        "commit_subject": FINAL_COMMIT_SUBJECT,
        "runtime_source_digest": expected_digest,
        "certificate_path": str(certificate),
        "certificate_sha256": sha256_file(certificate),
        "readiness_certificate_path": str(readiness_certificate),
        "readiness_certificate_sha256": sha256_file(readiness_certificate),
        "paper_only": True,
        "real_broker_execution_disabled_required": True,
    }


def _publish_release_evidence(
    *,
    repository: Path,
    tag: str,
    expected_digest: str,
    output_path: Path,
) -> dict[str, Any]:
    payload = _release_payload(repository=repository, tag=tag, expected_digest=expected_digest)
    validation = validate_production_release_evidence(
        payload,
        expected_digest=expected_digest,
        repository=repository,
    )
    if not validation["ok"]:
        raise ArchitectureError(
            "FINAL_PRODUCTION_RELEASE_VERIFICATION_FAILED:" + ",".join(validation["blockers"])
        )
    atomic_json(output_path, payload, root=CAMPAIGN_ROOT)
    return payload


def validate_production_release_evidence(
    payload: Any,
    *,
    expected_digest: str,
    repository: Path = REPOSITORY_ROOT,
) -> dict[str, Any]:
    blockers: list[str] = []
    if not isinstance(payload, dict):
        return {"ok": False, "blockers": ["PRODUCTION_RELEASE_EVIDENCE_MISSING"]}
    try:
        head = _git_output(["rev-parse", "HEAD"], repository=repository)
        subject = _git_output(["log", "-1", "--format=%s"], repository=repository)
    except (OSError, subprocess.SubprocessError):
        return {"ok": False, "blockers": ["PRODUCTION_RELEASE_GIT_IDENTITY_UNAVAILABLE"]}
    tag = str(payload.get("production_tag") or "")
    if payload.get("status") != "PRODUCTION_RELEASE_VERIFIED":
        blockers.append("PRODUCTION_RELEASE_STATUS_INVALID")
    if payload.get("head") != head:
        blockers.append("PRODUCTION_RELEASE_HEAD_MISMATCH")
    if subject != FINAL_COMMIT_SUBJECT or payload.get("commit_subject") != FINAL_COMMIT_SUBJECT:
        blockers.append("PRODUCTION_RELEASE_COMMIT_SUBJECT_MISMATCH")
    if not PRODUCTION_TAG_PATTERN.fullmatch(tag):
        blockers.append("PRODUCTION_RELEASE_TAG_INVALID")
    else:
        try:
            if _git_output(["rev-list", "-n", "1", tag], repository=repository) != head:
                blockers.append("PRODUCTION_RELEASE_TAG_TARGET_MISMATCH")
        except (OSError, subprocess.SubprocessError):
            blockers.append("PRODUCTION_RELEASE_TAG_UNAVAILABLE")
    if payload.get("runtime_source_digest") != expected_digest or runtime_source_digest() != expected_digest:
        blockers.append("PRODUCTION_RELEASE_SOURCE_DIGEST_MISMATCH")
    certificate = repository / "docs/PAPER_RUNTIME_PRODUCTION_CERTIFICATE.md"
    if (
        not certificate.is_file()
        or certificate.is_symlink()
        or payload.get("certificate_sha256") != sha256_file(certificate)
    ):
        blockers.append("PRODUCTION_RELEASE_CERTIFICATE_BINDING_INVALID")
    readiness_certificate = repository / "docs/PAPER_RUNTIME_READINESS_CERTIFICATE.md"
    readiness_valid = False
    if readiness_certificate.is_file() and not readiness_certificate.is_symlink():
        try:
            readiness_valid = (
                f"Verdict: `{READINESS_RELEASE_VERDICT}`" in readiness_certificate.read_text(encoding="utf-8")
                and payload.get("readiness_certificate_sha256") == sha256_file(readiness_certificate)
            )
        except OSError:
            readiness_valid = False
    if not readiness_valid:
        blockers.append("PRODUCTION_RELEASE_READINESS_CERTIFICATE_BINDING_INVALID")
    if payload.get("paper_only") is not True or payload.get("real_broker_execution_disabled_required") is not True:
        blockers.append("PRODUCTION_RELEASE_PAPER_SAFETY_UNVERIFIED")
    return {"ok": not blockers, "blockers": sorted(set(blockers)), "head": head, "production_tag": tag}


def create_production_release(
    *,
    certificate_text: str,
    expected_digest: str,
    output_path: Path = RELEASE_EVIDENCE,
    repository: Path = REPOSITORY_ROOT,
) -> dict[str, Any]:
    blockers = _pre_release_tree_blockers(repository)
    if blockers:
        raise ArchitectureError("FINAL_PRODUCTION_RELEASE_WORKTREE_BLOCKED:" + ",".join(blockers))
    if runtime_source_digest() != expected_digest:
        raise ArchitectureError("FINAL_PRODUCTION_RELEASE_SOURCE_DIGEST_MISMATCH")
    readiness_certificate = repository / "docs/PAPER_RUNTIME_READINESS_CERTIFICATE.md"
    if readiness_certificate.is_symlink() or not readiness_certificate.is_file():
        raise ArchitectureError("FINAL_PRODUCTION_RELEASE_READINESS_CERTIFICATE_MISSING")
    try:
        readiness_text = readiness_certificate.read_text(encoding="utf-8")
    except OSError as exc:
        raise ArchitectureError("FINAL_PRODUCTION_RELEASE_READINESS_CERTIFICATE_UNREADABLE") from exc
    if f"Verdict: `{READINESS_RELEASE_VERDICT}`" not in readiness_text:
        raise ArchitectureError("FINAL_PRODUCTION_RELEASE_READINESS_VERDICT_INVALID")
    certificate = repository / "docs/PAPER_RUNTIME_PRODUCTION_CERTIFICATE.md"

    # A crash after the immutable commit or tag but before the external
    # evidence write must be recoverable without creating a duplicate final
    # commit. The exact certificate content and source digest are rechecked
    # before publishing the missing evidence.
    current_subject = _git_output(["log", "-1", "--format=%s"], repository=repository)
    if current_subject == FINAL_COMMIT_SUBJECT:
        if certificate.is_symlink() or not certificate.is_file():
            raise ArchitectureError("INTERRUPTED_FINAL_RELEASE_CERTIFICATE_MISSING")
        try:
            existing_certificate_text = certificate.read_text(encoding="utf-8")
        except OSError as exc:
            raise ArchitectureError("INTERRUPTED_FINAL_RELEASE_CERTIFICATE_UNREADABLE") from exc
        if existing_certificate_text != certificate_text:
            raise ArchitectureError("INTERRUPTED_FINAL_RELEASE_CERTIFICATE_MISMATCH")
        matching_tags = _production_tags_at_head(repository=repository)
        if matching_tags:
            tag = max(
                matching_tags,
                key=lambda value: int(PRODUCTION_TAG_PATTERN.fullmatch(value).group(1)),  # type: ignore[union-attr]
            )
        else:
            tags = _git_output(["tag", "--list"], repository=repository).splitlines()
            tag = next_production_tag(tags)
            subprocess.run(["git", "tag", tag], cwd=repository, timeout=30, check=True)
        return _publish_release_evidence(
            repository=repository,
            tag=tag,
            expected_digest=expected_digest,
            output_path=output_path,
        )

    atomic_text(certificate, certificate_text, root=repository)
    subprocess.run(
        [
            "git",
            "add",
            "--",
            "docs/PAPER_RUNTIME_PRODUCTION_CERTIFICATE.md",
            "docs/PAPER_RUNTIME_READINESS_CERTIFICATE.md",
        ],
        cwd=repository,
        timeout=30,
        check=True,
    )
    staged = _git_output(["diff", "--cached", "--name-only"], repository=repository).splitlines()
    allowed_staged = {
        "docs/PAPER_RUNTIME_PRODUCTION_CERTIFICATE.md",
        "docs/PAPER_RUNTIME_READINESS_CERTIFICATE.md",
    }
    if (
        "docs/PAPER_RUNTIME_PRODUCTION_CERTIFICATE.md" not in staged
        or not set(staged).issubset(allowed_staged)
    ):
        raise ArchitectureError("FINAL_PRODUCTION_RELEASE_STAGED_SURFACE_INVALID")
    subprocess.run(
        ["git", "commit", "-m", FINAL_COMMIT_SUBJECT],
        cwd=repository,
        timeout=120,
        check=True,
    )
    tags = _git_output(["tag", "--list"], repository=repository).splitlines()
    tag = next_production_tag(tags)
    subprocess.run(["git", "tag", tag], cwd=repository, timeout=30, check=True)
    return _publish_release_evidence(
        repository=repository,
        tag=tag,
        expected_digest=expected_digest,
        output_path=output_path,
    )
