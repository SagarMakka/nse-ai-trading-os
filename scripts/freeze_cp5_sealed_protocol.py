"""Create the deterministic CP5 sealed-holdout protocol artifacts."""

from __future__ import annotations

import hashlib
import json
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from nse_v2.cp5_freeze import calendar_hash
from nse_v2.cp5_sealed import DEVELOPMENT_MAX_DATE, SEALED_ROOT


REPO = Path(__file__).resolve().parents[1]
CONFIG_PATH = REPO / "config" / "cp5_sealed_holdout_v1.json"
PROTOCOL_REPORT = REPO / "reports" / "cp5-sealed-protocol-manifest.json"
STATE_REPORT = REPO / "reports" / "cp5-master-run-state.json"
SEAL_STATE = SEALED_ROOT / "locks" / "seal_state.json"
SENTINEL = SEALED_ROOT / "SEALED_DO_NOT_OPEN"


def canonical(value) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()


def protocol_hash(config: dict) -> str:
    payload = {key: value for key, value in config.items() if key != "protocol_hash"}
    return hashlib.sha256(canonical(payload)).hexdigest()


def main() -> int:
    config = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    if config["development_max_date"] != DEVELOPMENT_MAX_DATE.isoformat():
        raise RuntimeError("development cutoff authority mismatch")
    if config["sealed_start"] != "2026-07-10" or config["sealed_end"] != "2026-10-08":
        raise RuntimeError("sealed boundary mismatch")
    if config["calendar_hash"] != calendar_hash():
        raise RuntimeError("calendar hash mismatch")
    digest = protocol_hash(config)
    config["protocol_hash"] = digest
    CONFIG_PATH.write_bytes(canonical(config) + b"\n")

    SENTINEL.write_text(
        "SEALED HOLDOUT. Do not open economic content before the frozen pre-unseal checklist passes.\n",
        encoding="utf-8",
        newline="\n",
    )
    seal_state = {
        "state": "SEALED",
        "economic_access": "BLOCKED",
        "unseal_count": 0,
        "protocol_hash": digest,
        "raw_data_present": False,
    }
    SEAL_STATE.write_bytes(canonical(seal_state) + b"\n")
    report = {
        "protocol_hash": digest,
        "protocol_config": str(CONFIG_PATH.relative_to(REPO)).replace("\\", "/"),
        "calendar_hash": config["calendar_hash"],
        "sealed_storage_root": str(SEALED_ROOT).replace("\\", "/"),
        "sealed_data_acquired": False,
        "sealed_economic_content_access": "BLOCKED",
        "structural_metadata_allowed": config["permitted_structural_metadata"],
        "development_max_date": config["development_max_date"],
        "sealed_start": config["sealed_start"],
        "sealed_end": config["sealed_end"],
        "approximate_trading_sessions": config["approximate_trading_sessions"],
        "one_shot_evaluation": True,
    }
    PROTOCOL_REPORT.write_bytes(canonical(report) + b"\n")
    state = {
        "phase": "SEALED_PROTOCOL_FREEZE",
        "status": "PASS",
        "protocol_hash": digest,
        "sealed_data_acquired": False,
        "sealed_economic_content_access": "BLOCKED",
        "next_phase": "SEALED_ACQUISITION_STRUCTURAL_QC_ONLY",
        "post_cutoff_data_accessed": False,
    }
    STATE_REPORT.write_bytes(canonical(state) + b"\n")
    print(json.dumps({"protocol_hash": digest, "sealed_data_acquired": False, "status": "PASS"}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
