"""Bind the completed closure commit into terminal artifacts before final seal."""
from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "artifacts/psrr_v1_master/final_manifest.json"
TERMINAL = ROOT / "config/previous_session_range_rejection_v1_terminal_state.json"
STATE = ROOT / "project_completion_state.json"


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> int:
    commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    manifest["closure_commit"] = commit
    manifest["final_commit"] = "FINAL_SEAL_COMMIT_REPORTED_BY_GIT"
    MANIFEST.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    manifest_hash = sha(MANIFEST)
    terminal = json.loads(TERMINAL.read_text(encoding="utf-8"))
    terminal["closure_commit"] = commit
    terminal["final_commit"] = "FINAL_SEAL_COMMIT_REPORTED_BY_GIT"
    terminal["final_manifest_sha256"] = manifest_hash
    TERMINAL.write_text(json.dumps(terminal, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    state = json.loads(STATE.read_text(encoding="utf-8"))
    state["closure_commit"] = commit
    state["final_commit"] = "FINAL_SEAL_COMMIT_REPORTED_BY_GIT"
    state["terminal_manifest_sha256"] = manifest_hash
    STATE.write_text(json.dumps(state, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"CLOSURE_COMMIT={commit}")
    print(f"FINAL_MANIFEST_SHA256={manifest_hash}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
