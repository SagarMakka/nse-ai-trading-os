from __future__ import annotations

import base64
import gzip
import hashlib
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from nse_v5 import NORMALIZATION_VERSION, PARSER_VERSION, SCHEMA_VERSION
from nse_v5.dhan_packets import decode
from nse_v5.identity import load_universe
from nse_v5.manifest import release_identity
from nse_v5.permissions import apply_directory_policy, enforce_service_identity
from nse_v5.schema import canonical_json, structural_flags
from nse_v5.storage import atomic_write, sha256_file
from nse_v5.storage_opt import compact_finalized_session, compress_verified_jsonl


def _open_jsonl(path: Path):
    if path.suffix == ".gz":
        return gzip.open(path, "rt", encoding="utf-8")
    return path.open(encoding="utf-8")


def _logical_path(path: Path, session: Path) -> str:
    relative = str(path.relative_to(session)).replace("\\", "/")
    return relative[:-3] if relative.endswith(".gz") else relative


def _content_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with _open_jsonl(path) as source:
        for block in iter(lambda: source.buffer.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _raw_sources(session: Path) -> list[Path]:
    paths = [session / "raw" / "frames.jsonl", session / "raw" / "frames.jsonl.gz"]
    paths.extend(sorted(session.glob("capture-*/raw/frames.jsonl")))
    paths.extend(sorted(session.glob("capture-*/raw/frames.jsonl.gz")))
    return [p for p in paths if p.exists()]


def canonicalize(session: Path, universe_path: Path, output: Path) -> dict:
    expected = {str(row["security_id"]) for row in load_universe(universe_path)["records"]}
    sources = []
    raw_invalid = 0
    source_intervals = []
    seen = set()
    proven_duplicates = 0
    source_descriptors = []
    for path in _raw_sources(session):
        relative = _logical_path(path, session)
        source_hash = _content_sha256(path)
        first = last = None
        count = 0
        with _open_jsonl(path) as source:
            for line in source:
                if not line.strip():
                    continue
                row = json.loads(line)
                count += 1
                first = row if first is None else first
                last = row
        if first is None:
            continue
        descriptor = {"path": relative, "start_utc_ns": first["received_utc_ns"],
                      "end_utc_ns": last["received_utc_ns"], "records": count,
                      "sha256": source_hash}
        source_descriptors.append((path, descriptor))
    source_descriptors.sort(key=lambda item: (item[1]["start_utc_ns"], item[1]["path"]))
    source_intervals = [item[1] for item in source_descriptors]
    sources = [{"path": item[1]["path"], "sha256": item[1]["sha256"],
                "records": item[1]["records"]} for item in source_descriptors]
    output.mkdir(parents=True, exist_ok=True)
    apply_directory_policy(output)
    event_path = output / "events.jsonl"
    part_path = output / ".events.jsonl.part"
    flags_seen = set()
    observed_fixed = set()
    context_nifty_observed = False
    event_count = 0
    with part_path.open("wb") as sink:
      for path, descriptor in source_descriptors:
        relative = descriptor["path"]
        with _open_jsonl(path) as source:
          for line in source:
            if not line.strip():
              continue
            frame = json.loads(line)
            try:
                payload = base64.b64decode(frame["payload_b64"], validate=True)
                if len(payload) != frame["payload_length"]:
                    raise ValueError("payload length mismatch")
            except (ValueError, KeyError):
                raw_invalid += 1
                continue
            key = (frame.get("connection_id"), frame.get("received_utc_ns"),
                   hashlib.sha256(payload).hexdigest())
            if key in seen:
                proven_duplicates += 1
                continue
            seen.add(key)
            event = decode(payload, session_id=frame["capture_session_id"],
                           connection_id=frame["connection_id"],
                           packet_index=frame["packet_index"],
                           received_utc_ns=frame["received_utc_ns"])
            if event is None:
                continue
            values = event.to_dict()
            values["quality_flags"] = list(structural_flags(type("Event", (), values)(), expected))
            values["raw_reference"] = f"{relative}#packet_index={frame['packet_index']}"
            values["source_parser_version"] = frame.get("parser_version")
            sink.write((canonical_json(values) + "\n").encode())
            event_count += 1
            observed_fixed.add(str(values.get("exchange_security_id")))
            if str(values.get("exchange_security_id")) == "13":
                context_nifty_observed = True
            flags_seen.update(values.get("quality_flags", []))
      sink.flush()
      os.fsync(sink.fileno())
    os.replace(part_path, event_path)
    ordered = sorted(source_intervals, key=lambda row: row["start_utc_ns"])
    gaps = []
    for before, after in zip(ordered, ordered[1:]):
        if after["start_utc_ns"] > before["end_utc_ns"]:
            gaps.append({"from": before["path"], "to": after["path"],
                         "duration_seconds": (after["start_utc_ns"] - before["end_utc_ns"]) / 1e9})
    session_day = datetime.strptime(session.name, "%Y-%m-%d").date()
    start_ist = datetime.combine(session_day, datetime.min.time().replace(hour=9, minute=15),
                                 tzinfo=ZoneInfo("Asia/Kolkata"))
    end_ist = datetime.combine(session_day, datetime.min.time().replace(hour=15, minute=30),
                               tzinfo=ZoneInfo("Asia/Kolkata"))
    start_ns = int(start_ist.timestamp() * 1e9)
    end_ns = int(end_ist.timestamp() * 1e9)
    first_ns = ordered[0]["start_utc_ns"] if ordered else None
    last_ns = max((row["end_utc_ns"] for row in ordered), default=None)
    manifest = {
        "kind": "V5_CANONICAL_SESSION_FINALIZATION",
        "session_date": session.name,
        "economic": False,
        "sealed_data_accessed": False,
        "parser_version": PARSER_VERSION,
        "schema_version": SCHEMA_VERSION,
        "normalization_version": NORMALIZATION_VERSION,
        "release_id": release_identity(),
        "code_commit": release_identity(),
        "required_capture_start": start_ist.isoformat(),
        "required_capture_end": end_ist.isoformat(),
        "first_raw_frame_utc_ns": first_ns,
        "last_raw_frame_utc_ns": last_ns,
        "source_files": sources,
        "source_intervals": ordered,
        "source_interval_gaps": gaps,
        "raw_invalid_record_count": raw_invalid,
        "proven_duplicates": proven_duplicates,
        "event_count": event_count,
        "observed_fixed_security_count": len(observed_fixed & expected),
        "expected_fixed_security_count": len(expected),
        "context_nifty_security_id": "13",
        "context_nifty_observed": context_nifty_observed,
        "quality_flags": sorted(flags_seen),
        "raw_integrity": "PASS" if raw_invalid == 0 else "FAIL",
        "event_sha256": sha256_file(event_path),
        "full_required_capture_window": bool(first_ns is not None and first_ns <= start_ns and last_ns is not None and last_ns >= end_ns),
        "handoff_integrity": "PASS" if raw_invalid == 0 else "FAIL",
        "qualification": "UNQUALIFIED_PENDING_FULL_WINDOW_AND_STRUCTURAL_REVIEW",
        "real_order_path_disabled": True,
    }
    normalized_storage = compress_verified_jsonl(event_path)
    event_path.unlink()
    manifest["normalized_storage"] = normalized_storage
    manifest["event_sha256"] = normalized_storage["source_sha256"]
    atomic_write(output / "manifest.json", (canonical_json(manifest) + "\n").encode())
    compaction = compact_finalized_session(session)
    atomic_write(output / "compaction.json", (canonical_json(compaction) + "\n").encode())
    # FINALIZED is the commit marker: no archive consumer may see it until
    # canonical writing, compression, and compaction have all completed.
    atomic_write(output / "FINALIZED", b"v5-canonical-finalized-1\n")
    return manifest


if __name__ == "__main__":
    enforce_service_identity()
    root = Path(os.environ.get("NSE_V5_ROOT", "/var/lib/nse-v5"))
    session_date = os.environ.get("V5_SESSION_DATE") or datetime.now(timezone.utc).astimezone(ZoneInfo("Asia/Kolkata")).date().isoformat()
    session = root / "prospective" / session_date
    universe = Path(os.environ.get("NSE_V5_UNIVERSE", "/root/nse-v5-release/config/cp5_universe_v1.json"))
    output = session / "canonical-v2"
    print(json.dumps(canonicalize(session, universe, output), sort_keys=True))
