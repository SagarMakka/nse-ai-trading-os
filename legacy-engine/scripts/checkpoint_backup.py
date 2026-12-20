#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import tarfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_BACKUP_DIR = Path("/root/nse-trading-engine-backups")
EXCLUDED_DIRS = {"venv", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".git", "logs"}
EXCLUDED_SUFFIXES = {".pyc", ".pyo", ".tmp", ".swp", ".log", ".sqlite", ".sqlite-wal", ".sqlite-shm", ".db", ".db-wal", ".db-shm", ".wal", ".shm"}
EXCLUDED_NAMES = {".env", ".env.local"}


def _safe_label(label: str) -> str:
    return "".join(ch if ch.isalnum() or ch in {"-", "_"} else "_" for ch in label.strip()) or "checkpoint"


def _include(path: Path) -> bool:
    rel = path.relative_to(ROOT)
    if any(part in EXCLUDED_DIRS for part in rel.parts):
        return False
    if path.name in EXCLUDED_NAMES or path.name.startswith(".env"):
        return False
    if path.suffix in EXCLUDED_SUFFIXES:
        return False
    if path.name.endswith((".sqlite-wal", ".sqlite-shm", ".db-wal", ".db-shm", "-wal", "-shm")):
        return False
    return True


def create_backup(label: str, backup_dir: Path = DEFAULT_BACKUP_DIR) -> Path:
    try:
        backup_dir.mkdir(parents=True, exist_ok=True)
    except OSError:
        backup_dir = Path("/tmp/nse-trading-engine-backups")
        backup_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out = backup_dir / f"nse-trading-engine-{_safe_label(label)}-{ts}.tar.gz"
    try:
        _write_archive(out)
    except OSError:
        backup_dir = Path("/tmp/nse-trading-engine-backups")
        backup_dir.mkdir(parents=True, exist_ok=True)
        out = backup_dir / f"nse-trading-engine-{_safe_label(label)}-{ts}.tar.gz"
        _write_archive(out)
    return out


def _write_archive(out: Path) -> None:
    with tarfile.open(out, "w:gz") as tar:
        for path in sorted(ROOT.rglob("*")):
            if not _include(path):
                continue
            tar.add(path, arcname=path.relative_to(ROOT), recursive=False)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Create a sanitized operational checkpoint backup.")
    parser.add_argument("--label", default="checkpoint")
    parser.add_argument("--backup-dir", default=str(DEFAULT_BACKUP_DIR))
    args = parser.parse_args(argv)
    path = create_backup(args.label, Path(args.backup_dir))
    print(json.dumps({
        "backup_path": str(path),
        "restore_command": f"env PYTHONPATH=. venv/bin/python scripts/rollback_restore.py --backup {path} --dry-run",
        "secrets_printed": False,
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
