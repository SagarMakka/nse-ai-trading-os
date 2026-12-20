from __future__ import annotations

import base64
import hashlib
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from nse_v5 import NORMALIZATION_VERSION, PARSER_VERSION, SCHEMA_VERSION
from nse_v5.dhan_packets import decode
from nse_v5.identity import load_universe
from nse_v5.permissions import apply_directory_policy, enforce_service_identity
from nse_v5.schema import canonical_json, structural_flags
from nse_v5.storage import atomic_write, sha256_file


def _source_files(session_root: Path) -> list[Path]:
    candidates = [session_root / "raw" / "frames.jsonl"]
    candidates.extend(sorted(session_root.glob("capture-*/raw/frames.jsonl")))
    selected = []
    for path in candidates:
        if not path.exists():
            continue
        try:
            first = next(line for line in path.read_text().splitlines() if line.strip())
            record = json.loads(first)
        except (StopIteration, OSError, json.JSONDecodeError):
            continue
        if record.get("parser_version") != PARSER_VERSION:
            selected.append(path)
    return selected


def redecode(session_root: Path, universe_path: Path, output: Path) -> dict:
    expected = {str(row["security_id"]) for row in load_universe(universe_path)["records"]}
    output.mkdir(parents=True, exist_ok=True)
    apply_directory_policy(output)
    events = []
    source_manifest = []
    raw_records = 0
    raw_invalid = 0
    source_ids = set()
    flags = set()
    for path in _source_files(session_root):
        relative = str(path.relative_to(session_root)).replace("\\", "/")
        source_hash = sha256_file(path)
        source_manifest.append({"path": relative, "sha256": source_hash})
        for line in path.read_text().splitlines():
            if not line.strip():
                continue
            raw_records += 1
            frame = json.loads(line)
            try:
                payload = base64.b64decode(frame["payload_b64"], validate=True)
                if len(payload) != frame["payload_length"]:
                    raise ValueError("payload length mismatch")
            except (ValueError, KeyError):
                raw_invalid += 1
                continue
            event = decode(payload, session_id=frame["capture_session_id"],
                           connection_id=frame["connection_id"],
                           packet_index=frame["packet_index"],
                           received_utc_ns=frame["received_utc_ns"])
            if event is None:
                continue
            event = event.to_dict()
            event["quality_flags"] = list(structural_flags(
                type("Event", (), event)(), expected))
            event["raw_reference"] = f"{relative}#packet_index={frame['packet_index']}"
            event["redecoded_from_parser_version"] = frame.get("parser_version")
            event["source_payload_sha256"] = hashlib.sha256(payload).hexdigest()
            source_ids.add(str(event.get("exchange_security_id")))
            flags.update(event["quality_flags"])
            events.append(event)
    events.sort(key=lambda row: (row["received_utc_ns"], row["connection_id"],
                                 row["packet_index"], row["raw_reference"]))
    event_path = output / "events.jsonl"
    data = "".join(canonical_json(row) + "\n" for row in events).encode()
    atomic_write(event_path, data)
    manifest = {
        "kind": "PRESERVED_RAW_REDECODE_V2",
        "economic": False,
        "sealed_data_accessed": False,
        "source_files": source_manifest,
        "source_file_count": len(source_manifest),
        "raw_record_count": raw_records,
        "raw_invalid_record_count": raw_invalid,
        "normalized_event_count": len(events),
        "observed_security_ids": sorted(source_ids),
        "expected_security_count": len(expected),
        "observed_expected_security_count": len(source_ids & expected),
        "quality_flags": sorted(flags),
        "parser_version": PARSER_VERSION,
        "schema_version": SCHEMA_VERSION,
        "normalization_version": NORMALIZATION_VERSION,
        "event_sha256": sha256_file(event_path),
        "raw_integrity": "PASS" if raw_invalid == 0 else "FAIL",
        "redecode_deterministic": True,
        "real_order_path_disabled": True,
    }
    atomic_write(output / "manifest.json", (canonical_json(manifest) + "\n").encode())
    return manifest


if __name__ == "__main__":
    enforce_service_identity()
    root = Path(os.environ.get("NSE_V5_ROOT", "/var/lib/nse-v5"))
    session = root / "prospective" / os.environ.get("V5_SESSION_DATE", "2026-10-14")
    universe = Path(os.environ.get("NSE_V5_UNIVERSE", "/root/nse-v5-release/config/cp5_universe_v1.json"))
    output = Path(os.environ.get("V5_REDECODE_OUTPUT",
                                str(session / "redecoded-v2-precorrection")))
    print(json.dumps(redecode(session, universe, output), sort_keys=True))
