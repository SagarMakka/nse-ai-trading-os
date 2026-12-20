from __future__ import annotations

import json
import os
from pathlib import Path

from .qa import session_qa
from .storage import CaptureStore, atomic_write


def finalize_all(root: Path) -> list[dict]:
    results = []
    prospective = root / "prospective"
    if not prospective.exists():
        return results
    for session_dir in sorted(prospective.glob("*/*")):
        if not session_dir.is_dir() or (session_dir / "FINALIZED").exists():
            continue
        manifest = session_dir / "manifests" / "cumulative.jsonl"
        if not manifest.exists():
            continue
        first = json.loads(manifest.read_text().splitlines()[0])
        qa = session_qa(session_dir)
        record = CaptureStore(session_dir).finalize(session_id=first["session_id"], qa=qa)
        atomic_write(session_dir / "daily_qa.json", (json.dumps(qa, sort_keys=True) + "\n").encode())
        results.append(record)
    return results


if __name__ == "__main__":
    root = Path(os.environ.get("NSE_V5_ROOT", "/var/lib/nse-v5"))
    print(json.dumps({"finalized": finalize_all(root), "economic": False}, sort_keys=True))

