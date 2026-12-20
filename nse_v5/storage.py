from __future__ import annotations

import hashlib
import json
import os
import tempfile
from pathlib import Path
from typing import Any, Iterable

from .schema import RawFrame, canonical_json, validate_event, validate_raw


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


class AppendOnlyJSONL:
    def __init__(self, path: Path):
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def append(self, record: dict[str, Any]) -> None:
        with self.path.open("ab") as handle:
            line = (canonical_json(record) + "\n").encode()
            handle.write(line)
            handle.flush()
            os.fsync(handle.fileno())


class CaptureStore:
    def __init__(self, root: Path):
        self.root = root
        self.raw = AppendOnlyJSONL(root / "raw" / "frames.jsonl")
        self.normalized = AppendOnlyJSONL(root / "normalized" / "events.jsonl")
        self.incidents = AppendOnlyJSONL(root / "incidents" / "incidents.jsonl")
        self.manifest = AppendOnlyJSONL(root / "manifests" / "cumulative.jsonl")
        self.telemetry = AppendOnlyJSONL(root / "runtime" / "ingress_telemetry.jsonl")
        self.phase_labels = AppendOnlyJSONL(root / "runtime" / "session_phase_labels.jsonl")

    def write_raw(self, frame: RawFrame) -> None:
        validate_raw(frame)
        self.raw.append(frame.to_dict())

    def write_event(self, event) -> None:
        validate_event(event)
        self.normalized.append(event.to_dict())

    def incident(self, record: dict[str, Any]) -> None:
        self.incidents.append(record)

    def health(self, record: dict[str, Any]) -> None:
        self.telemetry.append(record)

    def phase_label(self, *, packet_index: int, session_phase: str,
                    received_utc_ns: int, connection_id: str,
                    reconnect_generation: int) -> None:
        self.phase_labels.append({"kind": "SESSION_PHASE_LABEL",
                                  "packet_index": packet_index,
                                  "session_phase": session_phase,
                                  "received_utc_ns": received_utc_ns,
                                  "connection_id": connection_id,
                                  "reconnect_generation": reconnect_generation,
                                  "economic": False,
                                  "sealed_data_accessed": False})

    def append_manifest(self, record: dict[str, Any]) -> None:
        self.manifest.append(record)

    def finalize(self, *, session_id: str, qa: dict[str, Any]) -> dict[str, Any]:
        files = [self.raw.path, self.normalized.path, self.incidents.path,
                 self.manifest.path, self.phase_labels.path]
        hashes = {}
        for path in files:
            if path.exists():
                with path.open("ab") as handle:
                    handle.flush()
                    os.fsync(handle.fileno())
                hashes[str(path.relative_to(self.root))] = sha256_file(path)
        record = {"kind": "SESSION_FINALIZED", "session_id": session_id,
                  "file_hashes": hashes, "qa": qa, "immutable": True}
        atomic_write(self.root / "finalization.json", (canonical_json(record) + "\n").encode())
        atomic_write(self.root / "FINALIZED", b"v5-finalized-1\n")
        return record


def canonical_lines(path: Path) -> str:
    lines = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    return hashlib.sha256(("\n".join(canonical_json(x) for x in lines) + "\n").encode()).hexdigest()

