"""Create deterministic V3 Strategy Council/E1 preregistration identity."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
PROGRAM = ROOT / "config" / "research_program_v3_strategy_council_v1.json"
E1 = ROOT / "config" / "v3_e1_earnings_continuation_v1.json"
OUT = ROOT / "reports" / "v3-e1-preregistration-manifest.json"


def canonical(payload: object) -> bytes:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")


def digest(path: Path, excluded: str) -> str:
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload.pop(excluded, None)
    return hashlib.sha256(canonical(payload)).hexdigest()


def main() -> None:
    program_hash = digest(PROGRAM, "program_hash")
    e1_hash = digest(E1, "preregistration_hash")
    manifest = {
        "schema_version": "nse-v3-e1-preregistration-manifest-v1",
        "research_program": "V3_STRATEGY_COUNCIL",
        "council_expert_slots": 3,
        "approved_experts": 0,
        "program_config": str(PROGRAM.relative_to(ROOT)).replace("\\", "/"),
        "e1_config": str(E1.relative_to(ROOT)).replace("\\", "/"),
        "V3_STRATEGY_COUNCIL_PROGRAM_HASH": program_hash,
        "V3_E1_PREREGISTRATION_HASH": e1_hash,
        "E1_ID": "V3_E1_EARNINGS_CONTINUATION_V1",
        "E1_STATE": "PREREGISTERED_DATA_ADMISSION_PENDING",
        "E1_DATA_ADMISSION": "PENDING",
        "no_economic_results": True,
        "sealed_final_state": "SEALED_LOCKED",
        "sealed_unseal_count": 0,
        "edge_proven": False,
        "paper_auto_ready": False,
        "auto_entry_hard_blocked": True,
        "hash_excludes": ["program_hash", "preregistration_hash", "this_manifest"],
    }
    OUT.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({"V3_STRATEGY_COUNCIL_PROGRAM_HASH": program_hash, "V3_E1_PREREGISTRATION_HASH": e1_hash}, sort_keys=True))


if __name__ == "__main__":
    main()
