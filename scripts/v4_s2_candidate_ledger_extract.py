"""Extract the repaired Route-B S2 candidate ledger for arbitration only."""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from nse_v2.v4_route_b_screen import _candidate_signals, assert_economic_access_allowed, load_corpus

ROOT = Path(r"C:\NSE2-CP5")
REPO = Path(__file__).resolve().parents[1]
OUT = REPO / "artifacts/v4_s2_arbitration/repaired_reference_candidates.json"


def main() -> None:
    assert_economic_access_allowed(REPO)
    frames, nifty, vix = load_corpus(ROOT)
    rows = _candidate_signals(frames, nifty, vix, "S2")
    clean = []
    for row in rows:
        clean.append({k: (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in row.items()})
    OUT.write_text(json.dumps(clean, sort_keys=True, separators=(",", ":")), encoding="utf-8")
    print(json.dumps({"count": len(clean), "output": str(OUT)}, sort_keys=True))


if __name__ == "__main__":
    main()
