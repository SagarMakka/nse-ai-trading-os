from __future__ import annotations

import json
import os
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any

from app.auto_healer_intelligence.constants import REPORTS_ROOT

IST = timezone(timedelta(hours=5, minutes=30))


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def ist_now() -> datetime:
    return datetime.now(IST)


def safe_read_json(path: Path, default: Any = None) -> Any:
    if not path.exists():
        return default
    try:
        raw = path.read_text(encoding="utf-8")
        return json.loads(raw)
    except (json.JSONDecodeError, OSError, UnicodeDecodeError):
        return default


def safe_read_jsonl(path: Path, default: list | None = None) -> list[dict[str, Any]]:
    if not path.exists():
        return default or []
    results: list[dict[str, Any]] = []
    try:
        for line in path.read_text(encoding="utf-8").strip().split("\n"):
            line = line.strip()
            if line:
                results.append(json.loads(line))
    except (json.JSONDecodeError, OSError, UnicodeDecodeError):
        return default or []
    return results


def write_safe_json(path: Path, data: Any) -> bool:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        sanitized = sanitize_report(data)
        path.write_text(json.dumps(sanitized, indent=2, default=str), encoding="utf-8")
        return True
    except OSError:
        return False


def write_safe_jsonl(path: Path, entry: dict[str, Any]) -> bool:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        sanitized = sanitize_report(entry)
        with open(str(path), "a", encoding="utf-8") as f:
            f.write(json.dumps(sanitized, default=str) + "\n")
        return True
    except OSError:
        return False


def sanitize_report(obj: Any) -> Any:
    if isinstance(obj, dict):
        sanitized = {}
        for k, v in obj.items():
            key_lower = str(k).lower()
            if any(pat in key_lower for pat in ("secret", "token", "password", "auth", "credential", "access_key", "api_key")):
                sanitized[k] = "***SANITIZED***"
            elif any(pat in key_lower for pat in ("client_id",)):
                if isinstance(v, str) and len(v) > 4:
                    sanitized[k] = v[:2] + "****" + v[-2:]
                else:
                    sanitized[k] = v
            else:
                sanitized[k] = sanitize_report(v)
        return sanitized
    if isinstance(obj, list):
        return [sanitize_report(item) for item in obj]
    if isinstance(obj, tuple):
        return tuple(sanitize_report(item) for item in obj)
    return obj


def safe_env_bool(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return str(raw).strip().lower() in {"1", "true", "yes", "on"}


def safe_env_int(name: str, default: int = 0) -> int:
    try:
        return int(os.environ.get(name, str(default)))
    except (ValueError, TypeError):
        return default


def file_age_hours(path: Path) -> float | None:
    if not path.exists():
        return None
    try:
        mtime = path.stat().st_mtime
        age = (datetime.now(timezone.utc).timestamp() - mtime) / 3600
        return max(0.0, age)
    except OSError:
        return None


def file_age_days(path: Path) -> float | None:
    hours = file_age_hours(path)
    if hours is None:
        return None
    return hours / 24
