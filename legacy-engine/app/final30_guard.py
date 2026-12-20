from __future__ import annotations

from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from app.universe_discovery import FINAL_COUNT, final_30_lock_status

IST = ZoneInfo("Asia/Kolkata")


def validate_final30_contract(
    snapshot: dict[str, Any],
    *,
    require_exact_30: bool = True,
    require_provider_mapping: bool = False,
    trading_date: str | None = None,
) -> dict[str, Any]:
    """Validate the single locked-universe contract used by runtime gates."""
    today = trading_date or datetime.now(IST).date().isoformat()
    symbols = snapshot.get("final_30_symbols") or snapshot.get("symbols") or []
    symbols = [str(symbol).strip().upper() for symbol in symbols] if isinstance(symbols, list) else []
    unique = list(dict.fromkeys(symbols))
    lock = str(snapshot.get("final_30_lock_status") or snapshot.get("lock_status") or snapshot.get("status") or "").upper()
    snapshot_date = str(snapshot.get("date") or snapshot.get("trading_date") or "")
    runtime_count = int(snapshot.get("runtime_scan_symbols_count") or snapshot.get("runtime_candidates_count") or len(symbols))
    mapping = snapshot.get("security_id_mapping") or snapshot.get("provider_mapping") or {}
    mapping = {str(key).upper(): value for key, value in mapping.items()} if isinstance(mapping, dict) else {}
    blockers: list[str] = []
    if snapshot_date != today:
        blockers.append("FINAL30_WRONG_DATE")
    if lock != "LOCKED":
        blockers.append("FINAL30_NOT_LOCKED")
    if len(unique) != len(symbols):
        blockers.append("FINAL30_DUPLICATE_SYMBOLS")
    if require_exact_30 and len(unique) != FINAL_COUNT:
        blockers.append(f"FINAL30_COUNT_{len(unique)}")
    if runtime_count > len(unique):
        blockers.append("RUNTIME_CANDIDATES_EXCEED_FINAL30")
    missing_mapping = [symbol for symbol in unique if not mapping.get(symbol)] if require_provider_mapping else []
    if missing_mapping:
        blockers.append("FINAL30_SECURITY_ID_MAPPING_INCOMPLETE")
    return {
        "ok": not blockers,
        "full_runtime_ready": not blockers and require_exact_30,
        "symbols": unique,
        "count": len(unique),
        "runtime_scan_symbols_count": runtime_count,
        "missing_security_id_symbols": missing_mapping,
        "blockers": blockers,
    }


def final30_snapshot(date: str | None = None) -> dict[str, Any]:
    today = date or datetime.now(IST).date().isoformat()
    try:
        status = final_30_lock_status(today)
    except Exception as exc:
        return {
            "date": today,
            "final_30_lock_status": "CORRUPT",
            "final_30_count": 0,
            "final_30_health": "BLOCK_NEW_ORDERS",
            "runtime_scan_symbols_count": 0,
            "block_new_orders": True,
            "reason": f"FINAL30_READ_FAILED: {str(exc)[:160]}",
        }
    symbols = status.get("final_30_symbols") or status.get("symbols") or []
    if not isinstance(symbols, list):
        symbols = []
    count = int(status.get("final_30_count") or len(symbols) or 0)
    unique = len({str(s).upper() for s in symbols})
    lock_state = str(status.get("final_30_lock_status") or status.get("status") or "MISSING").upper()
    current_day = status.get("date") == today
    progressive = str(status.get("progressive_lock_status") or status.get("status") or "").upper()
    full_ok = lock_state == "LOCKED" and current_day and count == FINAL_COUNT and unique == FINAL_COUNT
    ok = full_ok
    reasons: list[str] = []
    if lock_state != "LOCKED":
        reasons.append(f"FINAL30_{lock_state}_BLOCK_NEW_ENTRIES")
    if not current_day:
        reasons.append("FINAL30_WRONG_DATE_BLOCK_NEW_ENTRIES")
    if count != FINAL_COUNT:
        reasons.append(f"FINAL30_COUNT_{count}_BLOCK_NEW_ENTRIES")
    if unique != count:
        reasons.append("FINAL30_DUPLICATE_SYMBOLS_BLOCK_NEW_ENTRIES")
    return {
        **status,
        "date": today,
        "final_30_lock_status": "LOCKED" if ok else lock_state,
        "progressive_lock_status": progressive or ("FINAL30_LOCKED" if full_ok else None),
        "final_30_count": count,
        "final_30_symbols": symbols,
        "final_30_health": "OK" if ok else "BLOCK_NEW_ORDERS",
        "runtime_scan_symbols_count": count if ok else 0,
        "block_new_orders": not ok,
        "guard_ok": ok,
        "blockers": reasons,
        "partial_trading_enabled": False,
        "can_trade_partial_universe": False,
        "current_tradable_universe_source": "FINAL30_LOCKED" if full_ok else "NONE",
        "next_safe_command": "nse-market-open-validation --paper --hydrate-and-validate" if not ok else "nse-paper-check",
    }
