from __future__ import annotations

import argparse
import json
import shutil
from pathlib import Path


ROOT = Path("/var/lib/nse-v5/prospective")


def prune(session: str, *, root: Path = ROOT) -> dict:
    date = session.strip()
    if len(date) != 10 or date[4] != "-" or date[7] != "-":
        raise ValueError("session must be an ISO date")
    target_root = root.resolve()
    target = (target_root / date).resolve()
    if target.parent != target_root:
        raise ValueError("staging target escaped prospective root")
    if not (target / "canonical-v2" / "FINALIZED").exists():
        raise ValueError("canonical session is not finalized")
    marker = target / "BACKUP_VERIFIED_WINDOWS"
    if not marker.exists() or not marker.read_text(encoding="utf-8").strip():
        raise ValueError("independent backup verification marker is missing")
    removed = []
    for child in sorted(target.iterdir()):
        if child.name in {"canonical-v2", "BACKUP_VERIFIED_WINDOWS"}:
            continue
        if child.is_dir() or child.is_file():
            if child.resolve().parent != target:
                raise ValueError(f"unexpected staging child: {child}")
            if child.is_dir():
                shutil.rmtree(child)
            else:
                child.unlink()
            removed.append(child.name)
    record = {"kind": "V5_STAGING_PRUNED_AFTER_VERIFIED_BACKUP",
              "session_date": date, "removed": removed,
              "raw_retained_on_independent_backup": True,
              "economic": False, "sealed_data_accessed": False}
    (target / "canonical-v2" / "STAGING_PRUNED.json").write_text(
        json.dumps(record, sort_keys=True, separators=(",", ":")) + "\n")
    return record


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("session_date")
    args = parser.parse_args()
    print(json.dumps(prune(args.session_date), sort_keys=True))
