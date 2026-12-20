from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import os
import shutil
from pathlib import Path
from typing import Any

from app import storage
from app.storage import read_json, write_json


DEFAULT_PAGE_LIMIT = 100
MAX_PAGE_LIMIT = 500
COMPACTION_LOCK_FILE = "history_compaction.lock"


@dataclass(frozen=True)
class RetentionPolicy:
    name: str
    keep_last: int
    min_keep_last: int
    reason: str


RETENTION_POLICIES: dict[str, RetentionPolicy] = {
    "war_room_audit.json": RetentionPolicy(
        name="war_room_audit.json",
        keep_last=10_000,
        min_keep_last=1_000,
        reason="operator audit tail plus full archive before compaction",
    ),
    "strategy_selection_reports.json": RetentionPolicy(
        name="strategy_selection_reports.json",
        keep_last=2_000,
        min_keep_last=500,
        reason="recent strategy decisions for UI/debug plus archived full history",
    ),
    "paper_session_cycles.jsonl": RetentionPolicy(
        name="paper_session_cycles.jsonl",
        keep_last=20_000,
        min_keep_last=2_000,
        reason="recent cycle evidence for dashboards/learning plus archived full history",
    ),
}


def _utc_now_stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def clamp_limit(limit: int | None, *, default: int = DEFAULT_PAGE_LIMIT, maximum: int = MAX_PAGE_LIMIT) -> int:
    try:
        value = int(limit if limit is not None else default)
    except Exception:
        value = default
    return max(1, min(value, maximum))


def limit_metadata(limit: int | None, *, default: int = DEFAULT_PAGE_LIMIT, maximum: int = MAX_PAGE_LIMIT) -> dict[str, Any]:
    try:
        requested = int(limit if limit is not None else default)
    except Exception:
        requested = default
    safe_limit = max(1, min(requested, maximum))
    return {
        "requested_limit": requested,
        "max_limit": maximum,
        "limit_capped": requested != safe_limit,
    }


def clamp_offset(offset: int | None) -> int:
    try:
        value = int(offset or 0)
    except Exception:
        value = 0
    return max(0, value)


def paginate_rows(rows: list[Any], *, limit: int | None = None, offset: int | None = None) -> dict[str, Any]:
    safe_limit = clamp_limit(limit)
    cap = limit_metadata(limit)
    safe_offset = clamp_offset(offset)
    total = len(rows)
    page = rows[safe_offset : safe_offset + safe_limit]
    next_offset = safe_offset + safe_limit if safe_offset + safe_limit < total else None
    return {
        "items": page,
        "limit": safe_limit,
        "offset": safe_offset,
        "next_offset": next_offset,
        "total": total,
        "has_more": next_offset is not None,
        "bounded": True,
        **cap,
    }


def read_json_history_page(name: str, *, limit: int | None = None, offset: int | None = None) -> dict[str, Any]:
    rows = read_json(name, []) or []
    if not isinstance(rows, list):
        rows = []
    page = paginate_rows(rows, limit=limit, offset=offset)
    return {"file": name, **page}


def tail_json_rows(name: str, *, limit: int | None = None) -> list[Any]:
    rows = read_json(name, []) or []
    if not isinstance(rows, list):
        return []
    safe_limit = clamp_limit(limit)
    return rows[-safe_limit:]


def tail_jsonl_path(path: Path, *, limit: int | None = None) -> list[dict[str, Any]]:
    safe_limit = clamp_limit(limit)
    if not path.exists():
        return []
    rows: deque[dict[str, Any]] = deque(maxlen=safe_limit)
    try:
        with path.open("rb") as handle:
            handle.seek(0, os.SEEK_END)
            position = handle.tell()
            buffer = b""
            lines: list[bytes] = []
            while position > 0 and len(lines) < safe_limit:
                read_size = min(8192, position)
                position -= read_size
                handle.seek(position)
                chunk = handle.read(read_size)
                parts = (chunk + buffer).splitlines()
                if position > 0 and parts:
                    buffer = parts.pop(0)
                else:
                    buffer = b""
                for raw in reversed(parts):
                    if raw.strip():
                        lines.append(raw)
                        if len(lines) >= safe_limit:
                            break
            if buffer.strip() and len(lines) < safe_limit:
                lines.append(buffer)
        for raw_line in reversed(lines):
            try:
                line = raw_line.decode("utf-8", errors="ignore")
            except Exception:
                continue
            if not line.lstrip().startswith("{"):
                continue
            try:
                row = json.loads(line)
            except Exception:
                continue
            if isinstance(row, dict):
                rows.append(row)
    except OSError:
        return []
    return list(rows)


def tail_jsonl_state(name: str, *, limit: int | None = None) -> list[dict[str, Any]]:
    return tail_jsonl_path(storage.get_state_root() / name, limit=limit)


def _archive_path_for(name: str, archive_dir: Path | None = None) -> Path:
    safe_name = str(name).replace("/", "__").replace("\\", "__")
    root = archive_dir or (storage.get_state_root() / "archives")
    return root / f"{safe_name}.{_utc_now_stamp()}.archive"


def _jsonl_line_count(path: Path) -> int:
    if not path.exists():
        return 0
    try:
        with path.open(errors="ignore") as handle:
            return sum(1 for line in handle if line.strip())
    except OSError:
        return 0


def _acquire_compaction_lock() -> tuple[int, Path] | None:
    lock_path = storage.get_state_root() / COMPACTION_LOCK_FILE
    try:
        fd = os.open(lock_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        return None
    payload = f"pid={os.getpid()} started_at={datetime.now(timezone.utc).isoformat()}\n".encode("utf-8")
    os.write(fd, payload)
    os.fsync(fd)
    return fd, lock_path


def _release_compaction_lock(lock: tuple[int, Path] | None) -> None:
    if lock is None:
        return
    fd, lock_path = lock
    try:
        os.close(fd)
    finally:
        try:
            lock_path.unlink()
        except FileNotFoundError:
            pass


def compact_json_history(
    name: str,
    *,
    keep_last: int | None = None,
    dry_run: bool = True,
    archive_dir: Path | None = None,
) -> dict[str, Any]:
    policy = RETENTION_POLICIES.get(name)
    keep = max(
        policy.min_keep_last if policy else 1,
        int(keep_last if keep_last is not None else (policy.keep_last if policy else 10_000)),
    )
    rows = read_json(name, []) or []
    if not isinstance(rows, list):
        return {"file": name, "status": "SKIPPED_NOT_JSON_LIST", "dry_run": dry_run}
    remove_count = max(0, len(rows) - keep)
    archive_path = _archive_path_for(name, archive_dir)
    out = {
        "file": name,
        "format": "json",
        "status": "WOULD_COMPACT" if dry_run and remove_count else "NO_COMPACTION_NEEDED" if not remove_count else "COMPACTED",
        "dry_run": dry_run,
        "current_count": len(rows),
        "keep_last": keep,
        "remove_count": remove_count,
        "archive_path": str(archive_path),
        "policy_reason": policy.reason if policy else "ad hoc operator policy",
    }
    if dry_run or remove_count == 0:
        return out
    lock = _acquire_compaction_lock()
    if lock is None:
        out["status"] = "BLOCKED_COMPACTION_LOCKED"
        out["lock_file"] = COMPACTION_LOCK_FILE
        return out
    try:
        archive_path.parent.mkdir(parents=True, exist_ok=True)
        storage.assert_state_write_allowed(archive_path)
        tmp_archive = archive_path.with_name(f".{archive_path.name}.tmp")
        with tmp_archive.open("w", encoding="utf-8") as handle:
            json.dump(rows, handle, indent=2, default=str)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_archive, archive_path)
        write_json(name, rows[-keep:])
        return out
    finally:
        _release_compaction_lock(lock)


def compact_jsonl_history(
    name: str,
    *,
    keep_last: int | None = None,
    dry_run: bool = True,
    archive_dir: Path | None = None,
) -> dict[str, Any]:
    policy = RETENTION_POLICIES.get(name)
    keep = max(
        policy.min_keep_last if policy else 1,
        int(keep_last if keep_last is not None else (policy.keep_last if policy else 20_000)),
    )
    path = storage.get_state_root() / name
    current_count = _jsonl_line_count(path)
    remove_count = max(0, current_count - keep)
    archive_path = _archive_path_for(name, archive_dir)
    out = {
        "file": name,
        "format": "jsonl",
        "status": "WOULD_COMPACT" if dry_run and remove_count else "NO_COMPACTION_NEEDED" if not remove_count else "COMPACTED",
        "dry_run": dry_run,
        "current_count": current_count,
        "keep_last": keep,
        "remove_count": remove_count,
        "archive_path": str(archive_path),
        "policy_reason": policy.reason if policy else "ad hoc operator policy",
    }
    if dry_run or remove_count == 0:
        return out
    lock = _acquire_compaction_lock()
    if lock is None:
        out["status"] = "BLOCKED_COMPACTION_LOCKED"
        out["lock_file"] = COMPACTION_LOCK_FILE
        return out
    storage.assert_state_write_allowed(path)
    storage.assert_state_write_allowed(archive_path)
    try:
        archive_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, archive_path)
        tail = tail_jsonl_path(path, limit=keep)
        tmp = path.with_name(f".{path.name}.compact.tmp")
        with tmp.open("w", encoding="utf-8") as handle:
            handle.write("\n".join(json.dumps(row, separators=(",", ":"), default=str) for row in tail) + ("\n" if tail else ""))
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
        return out
    finally:
        _release_compaction_lock(lock)


def retention_plan() -> dict[str, Any]:
    return {
        "status": "RETENTION_POLICY_DECLARED",
        "automatic_deletion": False,
        "policies": {
            name: {
                "keep_last": policy.keep_last,
                "min_keep_last": policy.min_keep_last,
                "reason": policy.reason,
            }
            for name, policy in RETENTION_POLICIES.items()
        },
    }
