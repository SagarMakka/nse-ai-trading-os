from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from app import storage
from app.storage import read_json, write_json
from app.universe_buckets import normalize_symbol, valid_nse_eq_symbol

EVENT_FILES = (
    "news_watchlist.json",
    "events_calendar.json",
    "corporate_actions.json",
    "results_calendar.json",
    "learning_watchlist.json",
)


def _rows(payload: Any) -> list[Any]:
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        for key in ("symbols", "events", "rows", "watchlist", "items"):
            if isinstance(payload.get(key), list):
                return payload[key]
    return []


def _symbol_from(row: Any) -> str:
    if isinstance(row, str):
        return normalize_symbol(row)
    if isinstance(row, dict):
        return normalize_symbol(row.get("symbol") or row.get("trading_symbol") or row.get("name"))
    return ""


def collect_event_symbols(date: str | None = None) -> dict[str, Any]:
    date = date or datetime.now(timezone.utc).date().isoformat()
    collected: list[dict[str, Any]] = []
    unavailable: list[str] = []
    malformed: list[str] = []
    for name in EVENT_FILES:
        if not (storage.get_state_root() / name).exists():
            unavailable.append(name)
            continue
        payload = read_json(name, None)
        if payload is None:
            malformed.append(name)
            continue
        rows = _rows(payload)
        if not rows:
            continue
        for row in rows:
            symbol = _symbol_from(row)
            if not valid_nse_eq_symbol(symbol):
                continue
            if isinstance(row, dict) and row.get("date") and str(row.get("date"))[:10] not in {date, ""}:
                continue
            collected.append(
                {
                    "symbol": symbol,
                    "event_type": str(row.get("event_type") or row.get("type") or name.replace(".json", "")).upper() if isinstance(row, dict) else "WATCHLIST",
                    "source": name,
                    "confidence": float(row.get("confidence") or 0.5) if isinstance(row, dict) else 0.5,
                    "timestamp": str(row.get("timestamp") or datetime.now(timezone.utc).isoformat()) if isinstance(row, dict) else datetime.now(timezone.utc).isoformat(),
                    "reason": str(row.get("reason") or "LOCAL_EVENT_SOURCE") if isinstance(row, dict) else "LOCAL_EVENT_SOURCE",
                }
            )
    if malformed:
        quarantine = read_json("event_source_quarantine.json", []) or []
        quarantine.append({"timestamp": datetime.now(timezone.utc).isoformat(), "malformed_files": malformed})
        write_json("event_source_quarantine.json", quarantine[-100:])
    status = "EVENT_SOURCE_AVAILABLE" if collected else "EVENT_SOURCE_UNAVAILABLE"
    return {
        "status": status,
        "event_source_status": status,
        "symbols": collected,
        "event_symbols_count": len(collected),
        "event_source_unavailable_reason": None if collected else "NO_LOCAL_EVENT_FILES_AVAILABLE" if unavailable else "NO_EVENT_SYMBOLS_FOR_DATE",
        "malformed_files": malformed,
    }
