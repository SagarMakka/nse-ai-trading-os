from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.auto_healer_intelligence.constants import (
    DOCTOR_LATEST_PATH,
    DAILY_REVIEW_LATEST_PATH,
    INCIDENT_MEMORY_PATH,
)
from app.storage import DATA


UNKNOWN_MESSAGE = "read-only safe source unavailable"


def read_json_safely(path: Path) -> dict[str, Any]:
    meta: dict[str, Any] = {
        "path": str(path),
        "exists": False,
        "ok": False,
        "data": None,
        "error": None,
        "modified_at": None,
        "age_seconds": None,
        "size_bytes": None,
    }
    try:
        stat = path.stat()
        meta["exists"] = True
        meta["modified_at"] = datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat()
        meta["age_seconds"] = max(0.0, datetime.now(timezone.utc).timestamp() - stat.st_mtime)
        meta["size_bytes"] = stat.st_size
        raw = path.read_text(encoding="utf-8")
        meta["data"] = json.loads(raw)
        meta["ok"] = True
    except FileNotFoundError:
        meta["error"] = "missing"
    except (json.JSONDecodeError, OSError, UnicodeDecodeError) as exc:
        meta["error"] = f"{type(exc).__name__}: {str(exc)[:160]}"
    return meta


def _file_metadata(path: Path) -> dict[str, Any]:
    meta = read_json_safely(path)
    data = meta.get("data")
    count = None
    if isinstance(data, list):
        count = len(data)
    elif isinstance(data, dict):
        for key in ("ticks", "prices", "candles", "symbols", "final_30_symbols"):
            value = data.get(key)
            if isinstance(value, (list, dict)):
                count = len(value)
                break
        if count is None:
            count = len(data)
    return {
        "status": "OK" if meta["ok"] else "UNKNOWN",
        "message": "cache file read" if meta["ok"] else UNKNOWN_MESSAGE,
        "exists": meta["exists"],
        "ok": meta["ok"],
        "error": meta["error"],
        "modified_at": meta["modified_at"],
        "age_seconds": meta["age_seconds"],
        "size_bytes": meta["size_bytes"],
        "entry_count": count,
        "data": data if meta["ok"] else None,
    }


def _csv_file_metadata(path: Path) -> dict[str, Any]:
    try:
        stat = path.stat()
        line_count = 0
        last_byte = b""
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                line_count += chunk.count(b"\n")
                last_byte = chunk[-1:]
        if stat.st_size and last_byte != b"\n":
            line_count += 1
        return {
            "status": "OK",
            "message": "csv metadata read",
            "path": str(path),
            "exists": True,
            "ok": True,
            "error": None,
            "modified_at": datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat(),
            "age_seconds": max(0.0, datetime.now(timezone.utc).timestamp() - stat.st_mtime),
            "size_bytes": stat.st_size,
            "entry_count": max(0, line_count - 1),
            "data": None,
        }
    except FileNotFoundError:
        return {"status": "UNKNOWN", "message": UNKNOWN_MESSAGE, "path": str(path), "exists": False, "ok": False, "error": "missing", "size_bytes": None}
    except OSError as exc:
        return {
            "status": "UNKNOWN",
            "message": UNKNOWN_MESSAGE,
            "path": str(path),
            "exists": True,
            "ok": False,
            "error": f"{type(exc).__name__}: {str(exc)[:160]}",
            "size_bytes": None,
        }


def read_provider_state_read_only() -> dict[str, Any]:
    meta = read_json_safely(DATA / "dhan_provider_state.json")
    data = meta.get("data") if isinstance(meta.get("data"), dict) else {}
    if not meta["ok"]:
        return {"status": "UNKNOWN", "message": UNKNOWN_MESSAGE, **meta}
    request_counters = {
        key: value
        for key, value in data.items()
        if isinstance(key, str)
        and "request" in key.lower()
        and isinstance(value, (int, float, str, bool, type(None)))
    }
    return {
        "status": "OK",
        "message": "cached provider state read",
        **meta,
        "provider_readiness_state": data.get("provider_readiness_state"),
        "provider_block_reason": data.get("provider_block_reason"),
        "last_successful_ltp_at": data.get("last_successful_ltp_at"),
        "last_successful_candle_at": data.get("last_successful_candle_at"),
        "last_dhan_http_at": data.get("last_dhan_http_at"),
        "request_counters": request_counters,
        "cooldown_active": bool(data.get("cooldown_active")),
        "fresh_ltp_count": int(data.get("fresh_ltp_count") or 0),
        "fresh_candle_count": int(data.get("fresh_candle_count") or 0),
        "missing_ltp_count": int(data.get("missing_ltp_count") or data.get("ltp_missing_count") or 0),
        "stale_ltp_count": int(data.get("stale_ltp_count") or 0),
        "tradable": bool(data.get("tradable")),
        "next_retry_time": data.get("next_retry_time"),
    }


def read_dhan_ltp_cache_metadata() -> dict[str, Any]:
    return _file_metadata(DATA / "dhan_ltp_cache.json")


def read_dhan_candle_cache_metadata() -> dict[str, Any]:
    return _file_metadata(DATA / "dhan_candle_cache.json")


def read_position_monitor_heartbeat_read_only() -> dict[str, Any]:
    return _file_metadata(DATA / "position_monitor_heartbeat.json")


def read_auto_healer_status_read_only() -> dict[str, Any]:
    return _file_metadata(DOCTOR_LATEST_PATH)


def read_runtime_contradictions_read_only() -> dict[str, Any]:
    meta = read_json_safely(DOCTOR_LATEST_PATH)
    if not meta["ok"]:
        return {"status": "UNKNOWN", "message": UNKNOWN_MESSAGE, **meta}
    data = meta.get("data")
    facts: list[dict[str, Any]] = []
    doctors = data.get("doctors") if isinstance(data, dict) else None
    if isinstance(doctors, dict):
        contradiction = doctors.get("contradiction_explainer")
        if isinstance(contradiction, dict):
            facts = contradiction.get("facts") or []
    return {
        "status": "OK",
        "message": "cached contradiction report read",
        **meta,
        "contradictions": facts if isinstance(facts, list) else [],
    }


def read_final30_metadata_read_only() -> dict[str, Any]:
    return _file_metadata(DATA / "final_30_today.json")


def read_tick_cache_metadata_read_only() -> dict[str, Any]:
    return _file_metadata(DATA / "active_position_tick_cache.json")


def read_symbol_master_metadata_read_only() -> dict[str, Any]:
    candidates = [
        DATA / "dhan_api_scrip_master.csv",
        DATA / "symbol_master.json",
        DATA / "dhan_symbol_master.json",
        DATA / "nse_symbol_master.json",
    ]
    for path in candidates:
        meta = _csv_file_metadata(path) if path.suffix.lower() == ".csv" else _file_metadata(path)
        if meta["exists"]:
            return meta
    return {"status": "UNKNOWN", "message": UNKNOWN_MESSAGE, "exists": False, "ok": False, "error": "missing"}


def read_daily_review_metadata_read_only() -> dict[str, Any]:
    return _file_metadata(DAILY_REVIEW_LATEST_PATH)


def read_incident_memory_metadata_read_only() -> dict[str, Any]:
    try:
        stat = INCIDENT_MEMORY_PATH.stat()
        lines = INCIDENT_MEMORY_PATH.read_text(encoding="utf-8").splitlines()
        return {
            "status": "OK",
            "message": "incident memory metadata read",
            "exists": True,
            "ok": True,
            "modified_at": datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat(),
            "age_seconds": max(0.0, datetime.now(timezone.utc).timestamp() - stat.st_mtime),
            "entry_count": len([line for line in lines if line.strip()]),
            "error": None,
        }
    except FileNotFoundError:
        return {"status": "UNKNOWN", "message": UNKNOWN_MESSAGE, "exists": False, "ok": False, "error": "missing"}
    except (OSError, UnicodeDecodeError) as exc:
        return {"status": "UNKNOWN", "message": UNKNOWN_MESSAGE, "exists": True, "ok": False, "error": str(exc)[:160]}
