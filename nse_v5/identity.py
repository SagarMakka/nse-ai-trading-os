from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any


EXPECTED_UNIVERSE_HASH = "af271a5efef0f41ea157629553319635538871a884528f67e789d26c2640079b"


def load_universe(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text())
    if value.get("cp5_universe_hash_final_accepted") != EXPECTED_UNIVERSE_HASH:
        raise ValueError("fixed universe hash mismatch")
    records = value["final_records"]
    if len(records) != 20:
        raise ValueError("fixed universe must contain 20 records")
    return {"hash": EXPECTED_UNIVERSE_HASH, "records": records,
            "symbols": value["ordered_final_symbols"]}


def identity_digest(universe: dict[str, Any]) -> str:
    payload = [{k: r.get(k) for k in ("symbol", "isin", "security_id", "sector")}
               for r in universe["records"]]
    return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()

