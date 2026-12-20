from __future__ import annotations

import shutil
import time
from pathlib import Path


def health(root: Path, *, last_packet_ns: int | None = None,
           now_ns: int | None = None, min_free_bytes: int = 5 * 1024**3) -> dict:
    usage = shutil.disk_usage(root)
    current = now_ns or time.time_ns()
    age_seconds = None if last_packet_ns is None else max(0, (current - last_packet_ns) / 1e9)
    return {"root": str(root), "free_bytes": usage.free, "disk_pass": usage.free >= min_free_bytes,
            "last_packet_age_seconds": age_seconds,
            "clock_pass": time.time_ns() > 0}

