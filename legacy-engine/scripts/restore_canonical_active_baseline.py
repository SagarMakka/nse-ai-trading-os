#!/usr/bin/env python3
"""Restore a verified canonical-active baseline into an empty temporary root.

This deliberately has no production restore mode.  It is for offline recovery
drills only: the source backup and the destination state root must be external
to the repository, and the destination must be empty.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
import stat
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.canonical_execution_store import ACTIVE_CANONICAL_SQLITE, DATABASE_NAME, CanonicalExecutionStore


MANIFEST_NAME = "backup_manifest.json"
FORBIDDEN_PARTS = {".env", "credentials", "tokens", "browser-auth"}


class RestoreError(RuntimeError):
    pass


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _external(path: Path, label: str) -> Path:
    resolved = path.resolve(strict=False)
    try:
        resolved.relative_to(ROOT.resolve())
    except ValueError:
        return resolved
    raise RestoreError(f"{label}_MUST_BE_EXTERNAL_TO_REPOSITORY")


def _safe_name(name: str) -> str:
    candidate = Path(name)
    if not name or candidate.is_absolute() or ".." in candidate.parts:
        raise RestoreError("UNSAFE_BACKUP_MEMBER")
    lowered = name.lower()
    if any(part in lowered for part in FORBIDDEN_PARTS):
        raise RestoreError("SENSITIVE_BACKUP_MEMBER_REJECTED")
    return candidate.as_posix()


def _load_manifest(backup_root: Path) -> dict[str, Any]:
    manifest_path = backup_root / MANIFEST_NAME
    try:
        payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise RestoreError("BACKUP_MANIFEST_UNREADABLE") from exc
    if not isinstance(payload, dict) or payload.get("manifest_schema_version") != "canonical-active-baseline-backup.v1":
        raise RestoreError("BACKUP_MANIFEST_INCOMPATIBLE")
    if payload.get("paper_only") is not True or payload.get("sqlite_backup_method") != "sqlite3_backup_api":
        raise RestoreError("BACKUP_MANIFEST_SAFETY_CONTRACT_MISMATCH")
    return payload


def _verified_members(backup_root: Path, manifest: dict[str, Any]) -> list[str]:
    files = manifest.get("files")
    if not isinstance(files, dict) or DATABASE_NAME not in files:
        raise RestoreError("BACKUP_MANIFEST_FILES_MISSING")
    copied = manifest.get("copied_projection_and_metadata_files")
    if not isinstance(copied, list):
        raise RestoreError("BACKUP_MANIFEST_PROJECTION_LIST_MISSING")
    verified_names: set[str] = set()
    for raw_name, expected in files.items():
        name = _safe_name(str(raw_name))
        expected = files.get(name)
        source = backup_root / name
        try:
            mode = source.lstat().st_mode
        except OSError as exc:
            raise RestoreError("BACKUP_MEMBER_HASH_MISMATCH") from exc
        if source.is_symlink() or not stat.S_ISREG(mode):
            raise RestoreError("BACKUP_MEMBER_HASH_MISMATCH")
        if not isinstance(expected, str) or _sha256(source) != expected:
            raise RestoreError("BACKUP_MEMBER_HASH_MISMATCH")
        verified_names.add(name)
    members = [_safe_name(DATABASE_NAME), *[_safe_name(str(item)) for item in copied]]
    for name in members:
        if name not in verified_names:
            raise RestoreError("BACKUP_MANIFEST_FILES_MISSING")
    return sorted(set(members))


def _copy_secure(source: Path, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(destination.parent, 0o700)
    with source.open("rb") as src:
        fd = os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as dst:
            shutil.copyfileobj(src, dst)
            dst.flush()
            os.fsync(dst.fileno())


def restore_to_temporary_root(*, backup_root: Path, destination_root: Path, apply: bool = False) -> dict[str, Any]:
    backup_root = _external(Path(backup_root), "BACKUP_ROOT")
    destination_root = _external(Path(destination_root), "DESTINATION_ROOT")
    if not backup_root.is_dir():
        raise RestoreError("BACKUP_ROOT_MISSING")
    manifest = _load_manifest(backup_root)
    members = _verified_members(backup_root, manifest)
    if destination_root.exists() and any(destination_root.iterdir()):
        raise RestoreError("DESTINATION_ROOT_MUST_BE_EMPTY")
    result = {"status": "DRY_RUN", "paper_only": True, "members": members, "modified": False}
    if not apply:
        return result
    destination_root.mkdir(parents=True, exist_ok=True)
    os.chmod(destination_root, 0o700)
    for name in members:
        _copy_secure(backup_root / name, destination_root / name)
    store = CanonicalExecutionStore(destination_root / DATABASE_NAME)
    status = store.status()
    expected = manifest.get("source_state") if isinstance(manifest.get("source_state"), dict) else {}
    if status.get("state") != ACTIVE_CANONICAL_SQLITE or status.get("generation") != expected.get("generation"):
        raise RestoreError("RESTORED_CANONICAL_STATE_MISMATCH")
    if status.get("integrity_check") != "ok" or status.get("projection_health") != expected.get("projection_health"):
        raise RestoreError("RESTORED_CANONICAL_VERIFICATION_FAILED")
    directory_fd = os.open(destination_root, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(directory_fd)
    finally:
        os.close(directory_fd)
    return {"status": "RESTORED_TEMPORARY_CANONICAL_BASELINE", "paper_only": True, "members": members, "modified": True,
            "generation": status.get("generation"), "projection_health": status.get("projection_health")}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Restore a verified canonical baseline into an empty temporary state root.")
    parser.add_argument("--backup-root", required=True)
    parser.add_argument("--destination-root", required=True)
    parser.add_argument("--apply", action="store_true", help="perform the temporary restore; dry-run is the default")
    args = parser.parse_args(argv)
    try:
        result = restore_to_temporary_root(backup_root=Path(args.backup_root), destination_root=Path(args.destination_root), apply=args.apply)
    except RestoreError as exc:
        print(json.dumps({"status": "BLOCKED", "reason": str(exc), "paper_only": True}))
        return 1
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
