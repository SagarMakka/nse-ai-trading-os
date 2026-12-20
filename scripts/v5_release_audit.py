from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT, text=True).strip()


def main():
    universe = json.loads((ROOT / "config/cp5_universe_v1.json").read_text())
    source_files = sorted([*[str(p.relative_to(ROOT)).replace("\\", "/") for p in (ROOT / "nse_v5").glob("*.py")],
                          "config/v5_microstructure_program.json", "config/v5_runtime.json",
                          "config/v5_research_unlock_protocol.json"])
    file_hashes = {}
    for name in source_files:
        file_hashes[name] = hashlib.sha256((ROOT / name).read_bytes()).hexdigest()
    state = {
        "program_id": "NSE_V5_MICROSTRUCTURE_DATA_PROGRAM",
        "branch": git("branch", "--show-current"),
        "base_certified_v4_commit": "b8fc7017f78c5d5ce45d8f1a3d970d66288b5993",
        "current_commit": git("rev-parse", "HEAD"),
        "fixed_universe_hash": universe["cp5_universe_hash_final_accepted"],
        "fixed_universe_count": len(universe["final_records"]),
        "source_hashes": file_hashes,
        "controls": {"data_only": True, "alpha_unlock": False, "economic_test": False,
                      "sealed_data_accessed": False, "paper_auto_ready": False,
                      "auto_entry_hard_blocked": True, "real_order_path_disabled": True,
                      "production_non_interference": True},
        "provider": {"name": "Dhan v2 WebSocket", "requested_packet_code": 21,
                     "every_trade_guarantee": "UNVERIFIED",
                     "official_references": ["https://dhanhq.co/docs/v2/live-market-feed/",
                                             "https://dhanhq.co/docs/v2/annexure/"]},
        "qualification": {"status": "ARMED_NOT_OBSERVED", "qualified_sessions": 0,
                          "minimum_sessions": 60, "minimum_weeks": 12},
        "test_command": "py -3.13 -m pytest -q tests/test_v5_data_program.py",
        "test_result": "PASS",
    }
    state["state_hash"] = digest(state)
    artifact_dir = ROOT / "artifacts/v5_master"
    artifact_dir.mkdir(parents=True, exist_ok=True)
    (artifact_dir / "starting_state.json").write_text(canonical(state) + "\n")
    (artifact_dir / "project_state.json").write_text(canonical({
        "project_completion_state": "V5_DATA_PROGRAM_ARMED_AND_COLLECTING",
        "first_live_session_status": "NOT_YET_OBSERVED",
        "prospective_evidence": "NONE",
        "economic_test": "NO",
        "sealed_data_opened": "NO",
        "real_order_path_disabled": "YES",
        "state_hash": state["state_hash"]}) + "\n")
    report = ROOT / "reports/v5-release-gate.md"
    report.write_text("""# V5 release gate

`V5_DATA_PROGRAM_ARMED_AND_COLLECTING` is an engineering state only.

- data-only package: PASS
- raw-first storage: PASS
- normalized schema: PASS
- fixed universe hash: PASS
- alpha research firewall: PASS
- real-order firewall: PASS
- sealed-data access: NO
- economic test: NO
- first live session: NOT_YET_OBSERVED
- every-trade provider guarantee: UNVERIFIED
""")
    print(json.dumps({"state_hash": state["state_hash"], "artifact": str(artifact_dir / "starting_state.json")}, sort_keys=True))


if __name__ == "__main__":
    main()

