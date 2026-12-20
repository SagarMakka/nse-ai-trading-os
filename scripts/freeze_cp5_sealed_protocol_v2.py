"""Initialize the deterministic CAS-aware CP5 sealed protocol state."""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from nse_v2.cp5_sealed import SEALED_ROOT_V2


REPO = Path(__file__).resolve().parents[1]
CONFIG = REPO / "config" / "cp5_sealed_holdout_v2.json"
SENTINEL = SEALED_ROOT_V2 / "SEALED_DO_NOT_OPEN"
SEAL_STATE = SEALED_ROOT_V2 / "locks" / "seal_state.json"


def canonical(value) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()


def main() -> int:
    config = json.loads(CONFIG.read_text(encoding="utf-8"))
    expected = hashlib.sha256(canonical({key: value for key, value in config.items() if key != "protocol_hash"})).hexdigest()
    if config.get("protocol_hash") != expected:
        raise RuntimeError("protocol v2 hash mismatch")
    if config["sealed_start"] != "2026-07-10" or config["sealed_end"] != "2026-10-08":
        raise RuntimeError("protocol v2 sealed bounds mismatch")
    SEALED_ROOT_V2.mkdir(parents=True, exist_ok=True)
    SENTINEL.write_text("SEALED HOLDOUT V2. Do not open economic content before the frozen pre-unseal checklist passes.\n", encoding="utf-8", newline="\n")
    SEAL_STATE.parent.mkdir(parents=True, exist_ok=True)
    SEAL_STATE.write_bytes(canonical({"state": "SEALED", "economic_access": "BLOCKED", "unseal_count": 0, "protocol_hash": config["protocol_hash"], "raw_data_present": False}) + b"\n")
    print(json.dumps({"protocol_hash": config["protocol_hash"], "state": "SEALED", "economic_access": "BLOCKED"}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
