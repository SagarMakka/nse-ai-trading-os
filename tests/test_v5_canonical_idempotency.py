import base64
import importlib.util
import json
import struct
from pathlib import Path


def _canonicalizer():
    path = Path("scripts/v5_finalize_canonical_session.py")
    spec = importlib.util.spec_from_file_location("v5_canonicalizer", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_canonicalizer_is_idempotent_after_raw_compaction(tmp_path):
    module = _canonicalizer()
    session = tmp_path / "2026-10-14"
    raw = session / "raw"
    raw.mkdir(parents=True)
    payload = bytes([2, 0, 0, 0]) + struct.pack("<I f I", 1333, 100.5, 1720000000)
    frame = {
        "capture_session_id": "synthetic",
        "connection_id": "c",
        "packet_index": 0,
        "received_utc_ns": 1634202900000000000,
        "received_monotonic_ns": 1,
        "payload_b64": base64.b64encode(payload).decode(),
        "payload_length": len(payload),
        "parser_version": "v5-dhan-parser-2",
    }
    (raw / "frames.jsonl").write_text(json.dumps(frame) + "\n", encoding="utf-8")
    universe = Path("config/cp5_universe_v1.json")
    output = session / "canonical-v2"

    module.canonicalize(session, universe, output)
    first_manifest = (output / "manifest.json").read_bytes()
    first_events = (output / "events.jsonl.gz").read_bytes()
    module.canonicalize(session, universe, output)

    assert (output / "manifest.json").read_bytes() == first_manifest
    assert (output / "events.jsonl.gz").read_bytes() == first_events
    assert (output / "FINALIZED").read_text() == "v5-canonical-finalized-1\n"
