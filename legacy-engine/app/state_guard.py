from __future__ import annotations

from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from app.config import load_config
from app.runtime_schema import runtime_schema_blockers, runtime_schema_summary
from app.storage import critical_state_blocker, read_json, state_file_health

IST = ZoneInfo("Asia/Kolkata")


def _scan_runtime_for_unsafe_flags() -> dict[str, bool]:
    unsafe = {"real_broker_order_path_called": False, "credentials_printed": False}
    for filename in ("positions.json", "orders.json"):
        records = read_json(filename, []) or []
        if not isinstance(records, list):
            continue
        for rec in records:
            if not isinstance(rec, dict):
                continue
            if bool(rec.get("real_broker_order_path_called")):
                unsafe["real_broker_order_path_called"] = True
            if bool(rec.get("credentials_printed")):
                unsafe["credentials_printed"] = True
            if unsafe["real_broker_order_path_called"] and unsafe["credentials_printed"]:
                return unsafe
    return unsafe


def live_safety_flags(cfg: Any | None = None) -> dict[str, Any]:
    cfg = cfg or load_config()
    trading_mode = str(getattr(cfg, "trading_mode", "")).upper()
    config_safe = trading_mode == "PAPER" and not bool(getattr(cfg, "allow_live_trading", False)) and not bool(getattr(cfg, "dhan_live_order_enabled", False))
    runtime_unsafe = _scan_runtime_for_unsafe_flags()
    return {
        "trading_mode": trading_mode,
        "LIVE_NOT_ALLOWED": config_safe,
        "live_order_enabled": bool(getattr(cfg, "dhan_live_order_enabled", False)),
        "allow_live_trading": bool(getattr(cfg, "allow_live_trading", False)),
        "real_broker_order_path_called": runtime_unsafe["real_broker_order_path_called"],
        "credentials_printed": runtime_unsafe["credentials_printed"],
        "safe": config_safe and not runtime_unsafe["real_broker_order_path_called"] and not runtime_unsafe["credentials_printed"],
    }


def runtime_state_snapshot() -> dict[str, Any]:
    health = state_file_health()
    critical = critical_state_blocker()
    today = datetime.now(IST).date().isoformat()
    stale_sources: list[str] = []
    for name in ("final_30_today.json", "paper_session_state.json", "market_open_discovery.json", "dhan_provider_state.json"):
        payload = read_json(name, {}) or {}
        if isinstance(payload, dict):
            date = payload.get("date") or str(payload.get("timestamp") or payload.get("updated_at") or "")[:10]
            if date and date != today and date[:4].isdigit():
                stale_sources.append(name)
    from app.paper_broker import paper_transaction_status
    txn = paper_transaction_status()
    schema_summary = runtime_schema_summary()
    schema_diagnostics = [
        {
            "file_name": name,
            **row,
        }
        for name, row in (schema_summary.get("results") or {}).items()
        if isinstance(row, dict) and (row.get("diagnostic_only") or row.get("warnings"))
    ]
    return {
        "state_file_health": health.get("state_file_health"),
        "state_file_blockers": critical.get("files", []),
        "critical_state_blocked": bool(critical.get("blocked")),
        "critical_state_reason": critical.get("reason"),
        "date_scope_status": "STALE_PREVIOUS_DAY_STATE_PRESENT" if stale_sources else "CURRENT_OR_UNDATED",
        "stale_previous_day_state_files": stale_sources,
        "paper_transaction_blocker": txn.get("blocker"),
        "paper_transaction_issues": txn.get("issues"),
        "runtime_schema_blockers_count": schema_summary.get("blocking_count", 0),
        "runtime_schema_blockers": schema_summary.get("blockers", []),
        "runtime_schema_diagnostics": schema_diagnostics,
    }


def validate_safety_flags(cfg: Any | None = None) -> dict[str, Any]:
    flags = live_safety_flags(cfg)
    blockers: list[str] = []
    if not flags.get("LIVE_NOT_ALLOWED"):
        blockers.append("LIVE_NOT_ALLOWED_FALSE")
    if flags.get("live_order_enabled"):
        blockers.append("LIVE_ORDER_ENABLED_TRUE")
    if flags.get("allow_live_trading"):
        blockers.append("ALLOW_LIVE_TRADING_TRUE")
    if flags.get("real_broker_order_path_called"):
        blockers.append("REAL_BROKER_ORDER_PATH_CALLED_TRUE")
    if flags.get("credentials_printed"):
        blockers.append("CREDENTIALS_PRINTED_TRUE")
    safe = not blockers
    return {"safe": safe, "flags": flags, "blockers": blockers}


def paper_entry_allowed(
    cfg: Any | None = None,
    *,
    skip_contradictions: bool = False,
    skip_lifecycle: bool = False,
) -> dict[str, Any]:
    from app.paper_broker import paper_transaction_status
    from app.position_monitor import entry_blocker
    validation = validate_safety_flags(cfg)
    txn = paper_transaction_status()
    monitor = entry_blocker()
    schema_blockers = runtime_schema_blockers()
    schema_summary = runtime_schema_summary()
    schema_diagnostics = [
        {
            "file_name": name,
            **row,
        }
        for name, row in (schema_summary.get("results") or {}).items()
        if isinstance(row, dict) and (row.get("diagnostic_only") or row.get("warnings"))
    ]
    blockers: list[str] = list(validation["blockers"])
    if not monitor.get("ok"):
        reason = str(monitor.get("reason") or monitor.get("fast_monitor_status") or "FAST_MONITOR_STALE")
        if reason not in blockers:
            blockers.append(reason)
    if txn.get("blocker"):
        b = f"PAPER_TRANSACTION_{txn['blocker']}"
        if b not in blockers:
            blockers.append(b)
    for b in schema_blockers:
        if b not in blockers:
            blockers.append(b)
    lifecycle: dict[str, Any] = {}
    if not skip_lifecycle:
        try:
            from app.paper_runtime_lifecycle import canonical_paper_runtime_lifecycle

            lifecycle = canonical_paper_runtime_lifecycle(cfg=cfg, market_open=True)
            for b in lifecycle.get("blockers") or []:
                text = str(b)
                if text and text not in blockers:
                    blockers.append(text)
            if (
                lifecycle
                and not lifecycle.get("can_allow_entry")
                and int(lifecycle.get("open_positions_count") or 0) == 0
                and not any(str(b).startswith("SESSION_NOT_RUNNING") for b in blockers)
                and lifecycle.get("lifecycle_status") in {"NO_SESSION", "STALE_SESSION_DIAGNOSTIC", "STOPPED_CLEAN"}
            ):
                blockers.append("SESSION_NOT_RUNNING")
        except Exception:
            lifecycle = {}
    runtime_contradictions_list: list[str] = []
    if not skip_contradictions:
        from app.runtime_contradictions import (
            collect_runtime_facts,
            detect_runtime_contradictions,
            runtime_contradiction_blockers as _rc_blockers,
        )
        _facts = collect_runtime_facts(cfg=cfg)
        _contradictions = detect_runtime_contradictions(_facts)
        runtime_contradictions_list = [str(c) for c in _contradictions]
        for b in _rc_blockers(_contradictions):
            if b not in blockers:
                blockers.append(b)
    safe = not blockers
    return {
        "paper_entry_allowed": safe,
        "safe": safe,
        "blockers": blockers,
        "safety_flags_safe": validation["safe"],
        "safety_blockers": validation["blockers"],
        "paper_transaction_blocker": txn.get("blocker"),
        "paper_transaction_can_recover": txn.get("can_recover"),
        "fast_monitor": monitor,
        "fast_monitor_status": monitor.get("fast_monitor_status"),
        "monitor_blocking_new_entries": not bool(monitor.get("ok")),
        "monitor_block_reason": None if monitor.get("ok") else monitor.get("reason"),
        "runtime_schema_blockers": schema_blockers,
        "runtime_schema_diagnostics": schema_diagnostics,
        "paper_runtime_lifecycle": lifecycle,
        "runtime_contradictions": runtime_contradictions_list,
    }


def safety_blockers(cfg: Any | None = None) -> list[str]:
    validation = validate_safety_flags(cfg)
    state = runtime_state_snapshot()
    blockers = list(validation["blockers"])
    from app.kill_switch import is_halted
    if is_halted() and "KILL_SWITCH_HALTED" not in blockers:
        blockers.append("KILL_SWITCH_HALTED")
    if not validation["safe"] and "PAPER_SAFETY_FLAGS_UNSAFE" not in blockers:
        blockers.append("PAPER_SAFETY_FLAGS_UNSAFE")
    if state["critical_state_blocked"]:
        blockers.append(str(state["critical_state_reason"]))
    if state.get("paper_transaction_blocker"):
        blockers.append(f"PAPER_TRANSACTION_{state['paper_transaction_blocker']}")
    schema_blockers = runtime_schema_blockers()
    for b in schema_blockers:
        if b not in blockers:
            blockers.append(b)
    from app.runtime_contradictions import collect_runtime_facts, detect_runtime_contradictions, runtime_contradiction_blockers as _rc_blockers
    _facts = collect_runtime_facts(cfg=cfg)
    _contradictions = detect_runtime_contradictions(_facts)
    for b in _rc_blockers(_contradictions):
        if b not in blockers:
            blockers.append(b)
    return blockers
