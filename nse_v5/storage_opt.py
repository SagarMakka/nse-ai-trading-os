from __future__ import annotations

import gzip
import hashlib
import os
import json
from pathlib import Path

from .storage import atomic_write, sha256_file


def _hash_bytes(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def compress_verified_jsonl(path: Path) -> dict:
    """Create a deterministic lossless gzip copy and verify a byte round-trip.

    The uncompressed source is retained by this function. Callers may remove it
    only after the returned verification has been persisted.
    """
    target = path.with_name(path.name + ".gz")
    source_hash = _hash_bytes(path)
    source_bytes = path.stat().st_size
    temp = target.with_name(f".{target.name}.part")
    digest = hashlib.sha256()
    with path.open("rb") as source, temp.open("wb") as raw:
        with gzip.GzipFile(fileobj=raw, mode="wb", filename="", mtime=0,
                           compresslevel=6) as compressed:
            for block in iter(lambda: source.read(1024 * 1024), b""):
                compressed.write(block)
        raw.flush()
        os.fsync(raw.fileno())
    os.replace(temp, target)
    with gzip.open(target, "rb") as check:
        for block in iter(lambda: check.read(1024 * 1024), b""):
            digest.update(block)
    roundtrip_hash = digest.hexdigest()
    if roundtrip_hash != source_hash:
        raise ValueError("lossless normalized archive verification failed")
    return {
        "format": "gzip-jsonl",
        "source_path": str(path.name),
        "compressed_path": str(target.name),
        "source_sha256": source_hash,
        "compressed_sha256": sha256_file(target),
        "source_bytes": source_bytes,
        "compressed_bytes": target.stat().st_size,
        "roundtrip_sha256": roundtrip_hash,
        "lossless_roundtrip": "PASS",
    }


def compact_finalized_session(session: Path) -> dict:
    """Losslessly compact immutable JSONL evidence after session finalization."""
    compacted = []
    for path in sorted(session.rglob("*.jsonl")):
        if path.name.startswith("."):
            continue
        result = compress_verified_jsonl(path)
        path.unlink()
        result["relative_source"] = str(path.relative_to(session)).replace("\\", "/")
        compacted.append(result)
    return {"format": "gzip-jsonl", "lossless": "PASS", "files": compacted}
