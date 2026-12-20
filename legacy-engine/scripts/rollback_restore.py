#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import subprocess
import tarfile
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


@dataclass(frozen=True)
class SafeMember:
    name: str
    size: int


def _members(backup: Path) -> list[str]:
    return [member.name for member in _safe_members(backup)]


def _safe_members(backup: Path) -> list[SafeMember]:
    root = ROOT.resolve()
    with tarfile.open(backup, "r:gz") as tar:
        members: list[SafeMember] = []
        for member in tar.getmembers():
            rel = Path(member.name)
            if rel.is_absolute() or ".." in rel.parts:
                raise RuntimeError(f"Unsafe backup member path: {member.name}")
            target = (root / rel).resolve(strict=False)
            try:
                target.relative_to(root)
            except ValueError:
                raise RuntimeError(f"Unsafe backup member path: {member.name}") from None
            if not (member.isfile() or member.isdir()):
                raise RuntimeError(f"Unsafe backup member type: {member.name}")
            if member.issym() or member.islnk():
                raise RuntimeError(f"Unsafe backup member path: {member.name}")
            members.append(SafeMember(member.name, int(member.size or 0)))
        return members


def restore(backup: Path, confirm: bool = False) -> dict:
    if not backup.exists() or not tarfile.is_tarfile(backup):
        return {"status": "BLOCKED", "reason": "INVALID_BACKUP_FILE", "backup": str(backup)}
    names = [member.name for member in _safe_members(backup)]
    if not confirm:
        return {"status": "DRY_RUN", "backup": str(backup), "files_to_restore_count": len(names), "files_to_restore_sample": names[:50], "modified": False}
    stopped = subprocess.run(["./enginectl.sh", "stop"], cwd=ROOT, text=True, capture_output=True, timeout=30)
    if stopped.returncode != 0:
        return {
            "status": "BLOCKED",
            "reason": "ENGINE_STOP_FAILED",
            "backup": str(backup),
            "modified": False,
        }
    return {
        "status": "BLOCKED",
        "reason": "IN_PLACE_RESTORE_DISABLED_USE_CANONICAL_TEMP_RESTORE",
        "backup": str(backup),
        "files_validated_count": len(names),
        "modified": False,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Restore a checkpoint backup. Dry-run by default.")
    parser.add_argument("--backup", required=True)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="Preview only (default)")
    mode.add_argument("--confirm", action="store_true", help="Explicitly restore the backup")
    args = parser.parse_args(argv)
    out = restore(Path(args.backup), confirm=bool(args.confirm))
    if not args.confirm:
        out["status"] = "DRY_RUN"
    print(json.dumps(out, indent=2, default=str))
    return 0 if out["status"] == "DRY_RUN" else 1


if __name__ == "__main__":
    raise SystemExit(main())
