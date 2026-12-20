"""Fail-closed guard for future PSRR feasibility/economic pipeline stages."""
from __future__ import annotations
import argparse, json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STATE = ROOT / "artifacts" / "psrr_v1_master" / "project_completion_state.json"

def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--stage", choices=("feasibility", "economic"), required=True)
    args = parser.parse_args()
    state = json.loads(STATE.read_text(encoding="utf-8"))
    ready = all(state["tasks"].get(t, {}).get("status") == "PASS" for t in ("T04A", "T04B", "T04C", "T09"))
    if not ready:
        print(f"{args.stage.upper()}_ACCESS=REFUSED_PREREGISTRATION_NOT_FROZEN")
        print("ECONOMIC_TEST_RUN=NO")
        print("SEALED_DATA_OPENED=NO")
        return 2
    print(f"{args.stage.upper()}_ACCESS=AUTHORIZED_BY_STATE_ONLY")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
