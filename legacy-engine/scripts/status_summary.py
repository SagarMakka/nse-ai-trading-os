#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import multiprocessing as mp
import os
import signal
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DATA = ROOT / "data"
DATA = DEFAULT_DATA
IST = ZoneInfo("Asia/Kolkata")

STATUS_SUMMARY_OVERALL_TIMEOUT_SECONDS = 18
STATUS_SUMMARY_DEFAULT_SECTION_TIMEOUT_SECONDS = 2.0
STATUS_SUMMARY_SLOW_SECTION_TIMEOUT_SECONDS = 3.0
STATUS_SUMMARY_MAX_JSON_BYTES = 1_000_000
STATUS_SUMMARY_MAX_STATE_JSON_BYTES = 2_000_000
PROVIDER_HISTORY_MAX_BYTES = 1_000_000
PROVIDER_HISTORY_TAIL_BYTES = 512_000
PROVIDER_HISTORY_MAX_OBSERVATIONS = 4_000
SECTION_TIMEOUT_OVERRIDES: dict[str, float] = {}

SESSION_CLOSED_STATUSES = {
    "PAPER_SESSION_EOD_RECONCILED",
    "PAPER_SESSION_STOPPED_MARKET_CLOSED",
    "EOD_RECONCILED_OK",
}

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.status_taxonomy import next_safe_command as taxonomy_next_safe_command
from app.stale_state_contract import CURRENT, evaluate_state_payload
from app.storage import read_only_state_context


class StatusSummaryOverallTimeout(RuntimeError):
    pass


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Print the NSE PAPER engine operator status summary.")
    parser.add_argument("--json", action="store_true", help="Print JSON summary. This is the default.")
    parser.add_argument("--pretty", action="store_true", help="Pretty-print JSON summary. This is the default.")
    parser.add_argument("--compact", action="store_true", help="Print compact single-line JSON.")
    return parser


def _today_ist() -> str:
    return datetime.now(timezone.utc).astimezone(IST).date().isoformat()


def _as_int(value: Any, default: int = 0) -> int:
    try:
        if value in {None, ""}:
            return default
        return int(value)
    except Exception:
        return default


def _as_float(value: Any, default: float | None = None) -> float | None:
    try:
        if value in {None, ""}:
            return default
        return float(value)
    except Exception:
        return default


def _env_bool(name: str, default: bool = False) -> bool:
    return str(os.getenv(name, str(default))).lower() in {"true", "1", "yes", "y", "on"}


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)))
    except Exception:
        return default


def _upper(value: Any, default: str = "") -> str:
    text = str(value or "").upper().strip()
    return text or default


def _data_root() -> Path:
    if Path(DATA) != DEFAULT_DATA:
        return Path(DATA)
    try:
        from app import storage

        return Path(storage.get_state_root())
    except Exception:
        return DEFAULT_DATA


def _read_json_snapshot(
    name: str,
    default: Any,
    *,
    max_bytes: int = STATUS_SUMMARY_MAX_JSON_BYTES,
) -> tuple[Any, list[str]]:
    path = _data_root() / name
    warnings: list[str] = []
    try:
        if not path.exists() or not path.is_file():
            return default, [f"{name}:MISSING_DEFAULT_USED"]
        size = path.stat().st_size
        if size > max_bytes:
            return default, [f"{name}:READ_SKIPPED_TOO_LARGE:{size}"]
        return json.loads(path.read_text(errors="ignore") or "null"), warnings
    except Exception as exc:
        return default, [f"{name}:CORRUPT_OR_READ_FAILED:{type(exc).__name__}"]


def _read_json_value(name: str, default: Any, *, max_bytes: int = STATUS_SUMMARY_MAX_JSON_BYTES) -> Any:
    value, _warnings = _read_json_snapshot(name, default, max_bytes=max_bytes)
    return value


def _file_meta(name: str) -> dict[str, Any]:
    path = _data_root() / name
    try:
        stat = path.stat()
        return {
            "exists": path.is_file(),
            "size_bytes": stat.st_size,
            "modified_at": datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).isoformat(),
        }
    except Exception:
        return {"exists": False}


def _stale_contract_fields(
    name: str,
    payload: Any,
    *,
    snapshot_only: bool = True,
    max_current_age_seconds: int | None = None,
    persistent_risk: bool = False,
) -> dict[str, Any]:
    contract = evaluate_state_payload(
        payload,
        file_name=name,
        path=_data_root() / name,
        snapshot_only=snapshot_only,
        max_current_age_seconds=max_current_age_seconds,
        persistent_risk=persistent_risk,
        next_safe_action_current="EVALUATE_CURRENT_STATE",
        next_safe_action_stale="INSPECT_HISTORICAL_STATE",
    )
    return {
        "trading_date": contract.file_trading_date,
        "data_updated_at": contract.file_updated_at,
        "data_age_seconds": contract.file_age_seconds,
        "source_mode": contract.source_mode,
        "freshness_class": contract.freshness_class,
        "current_vs_historical": contract.current_vs_historical,
        "can_block_today": contract.can_block_today,
        "can_greenlight_today": contract.can_greenlight_today,
        "diagnostic_only": contract.diagnostic_only,
        "stale_reason": contract.stale_reason,
        "next_safe_action": contract.next_safe_action,
    }


def _cfg_snapshot() -> dict[str, Any]:
    mode_state, warnings = _read_json_snapshot("mode_state.json", {}, max_bytes=128_000)
    mode = _upper(mode_state.get("TRADING_MODE") if isinstance(mode_state, dict) else None, os.getenv("TRADING_MODE", "PAPER"))
    if mode not in {"PAPER", "LIVE"}:
        mode = "PAPER"
    live_order_enabled = _env_bool("DHAN_LIVE_ORDER_ENABLED", False)
    allow_live_trading = _env_bool("ALLOW_LIVE_TRADING", False)
    return {
        "trading_mode": mode,
        "live_not_allowed": bool(mode == "PAPER" and not live_order_enabled and not allow_live_trading),
        "live_order_enabled": live_order_enabled,
        "allow_live_trading": allow_live_trading,
        "paper_max_open_positions": _env_int("PAPER_MAX_OPEN_POSITIONS", 10),
        "max_open_positions": _env_int("MAX_OPEN_POSITIONS", 1),
        "dhan_exchange_segment": os.getenv("DHAN_EXCHANGE_SEGMENT", "NSE_EQ"),
        "warnings": warnings,
        "config_source": "environment_and_mode_state_snapshot",
        "dotenv_loaded_by_status_summary": False,
    }


def _max_open_positions_for_snapshot(cfg: dict[str, Any]) -> int:
    if _upper(cfg.get("trading_mode"), "PAPER") == "PAPER":
        return max(0, _as_int(cfg.get("paper_max_open_positions"), 10))
    return max(0, _as_int(cfg.get("max_open_positions"), 1))


def _safe_list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _safe_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _session_closed_verdict(paper_session: dict[str, Any]) -> str | None:
    status = _upper((paper_session or {}).get("status"))
    return status if status in SESSION_CLOSED_STATUSES else None


def _next_safe_for_operator(verdict: str | None) -> str:
    verdict = str(verdict or "")
    if verdict in SESSION_CLOSED_STATUSES or verdict in {"MARKET_CLOSED_SAFE", "HOLIDAY_SAFE"}:
        return "NO_NEW_ENTRIES_SESSION_CLOSED"
    if verdict == "READINESS_ENDPOINT_TIMEOUT":
        return "env PYTHONPATH=. venv/bin/python scripts/operator_doctor.py --paper"
    if verdict == "PAPER_ORDER_READY":
        return "nse-paper-check"
    if verdict in {"NO_VALID_SETUP_BUT_SYSTEM_READY", "PAPER_READY_WAITING_FOR_SIGNAL"}:
        return "nse-paper-check"
    return taxonomy_next_safe_command(verdict)


def _section_timeout(name: str, timeout_seconds: float, elapsed_ms: int) -> dict[str, Any]:
    return {
        "section_status": "SECTION_TIMEOUT",
        "section_name": name,
        "section_timeout_seconds": timeout_seconds,
        "section_elapsed_ms": elapsed_ms,
        "error": "SECTION_TIMEOUT",
    }


def _section_error(name: str, exc_type: str, message: str, elapsed_ms: int) -> dict[str, Any]:
    return {
        "section_status": "SECTION_ERROR",
        "section_name": name,
        "section_elapsed_ms": elapsed_ms,
        "error": "SECTION_ERROR",
        "error_type": exc_type,
        "error_message": message[:240],
    }


def _section_worker(func: Callable[[], Any], queue: Any) -> None:
    try:
        queue.put(("OK", func()))
    except Exception as exc:
        queue.put(("ERROR", type(exc).__name__, str(exc)[:240]))


def _mp_context() -> Any:
    try:
        return mp.get_context("fork")
    except ValueError:
        return mp.get_context()


def _run_section(name: str, func: Callable[[], Any], timeout_seconds: float) -> dict[str, Any]:
    started = time.monotonic()
    ctx = _mp_context()
    queue = ctx.Queue(maxsize=1)
    proc = ctx.Process(target=_section_worker, args=(func, queue), daemon=True)
    proc.start()
    proc.join(timeout_seconds)
    elapsed_ms = int((time.monotonic() - started) * 1000)
    if proc.is_alive():
        proc.terminate()
        proc.join(0.25)
        if proc.is_alive():
            proc.kill()
            proc.join(0.25)
        return _section_timeout(name, timeout_seconds, elapsed_ms)
    try:
        status, *payload = queue.get_nowait()
    except Exception:
        if proc.exitcode == 0:
            return {"section_status": "OK", "section_name": name, "section_elapsed_ms": elapsed_ms}
        return _section_error(name, "SectionProcessFailed", f"exitcode={proc.exitcode}", elapsed_ms)
    if status == "ERROR":
        exc_type, message = payload
        return _section_error(name, str(exc_type), str(message), elapsed_ms)
    value = payload[0] if payload else {}
    if not isinstance(value, dict):
        value = {"value": value}
    value.setdefault("section_status", "OK")
    value.setdefault("section_name", name)
    value.setdefault("section_elapsed_ms", elapsed_ms)
    return value


def _collect_runtime_snapshot() -> dict[str, Any]:
    state, warnings = _read_json_snapshot("paper_session_state.json", {}, max_bytes=STATUS_SUMMARY_MAX_STATE_JSON_BYTES)
    state = _safe_dict(state)
    status = state.get("status") or "SNAPSHOT_ONLY"
    stale_fields = _stale_contract_fields("paper_session_state.json", state, max_current_age_seconds=15 * 60)
    return {
        "runtime_status": status,
        "status": status,
        "project_root_actual": str(ROOT),
        "runtime_source": "paper_session_state_snapshot",
        "stale_state_policy": "SNAPSHOT_ONLY_REPORTING_NO_LIVE_READINESS",
        "state_trading_date": stale_fields.get("trading_date"),
        **stale_fields,
        "runtime_warnings": warnings,
    }


def _collect_preflight_snapshot() -> dict[str, Any]:
    cfg = _cfg_snapshot()
    live_not_allowed = bool(cfg.get("live_not_allowed"))
    return {
        "trading_mode": cfg.get("trading_mode"),
        "live_not_allowed": live_not_allowed,
        "live_order_enabled": bool(cfg.get("live_order_enabled")),
        "allow_live_trading": bool(cfg.get("allow_live_trading")),
        "calendar_status": "UNKNOWN_SNAPSHOT_ONLY",
        "risk_status": "SNAPSHOT_ONLY",
        "compliance_status": "SNAPSHOT_ONLY",
        "final_preflight_status": "PAPER_SAFETY_OK_SNAPSHOT" if live_not_allowed else "PAPER_SAFETY_BLOCKED",
        "config_source": cfg.get("config_source"),
        "dotenv_loaded_by_status_summary": False,
        "warnings": cfg.get("warnings", []),
    }


def _collect_data_snapshot() -> dict[str, Any]:
    snapshot, warnings = _read_json_snapshot("dhan_market_snapshot.json", {}, max_bytes=STATUS_SUMMARY_MAX_STATE_JSON_BYTES)
    snapshot = _safe_dict(snapshot)
    stale_fields = _stale_contract_fields("dhan_market_snapshot.json", snapshot, max_current_age_seconds=15 * 60)
    router = _safe_dict(snapshot.get("market_data_router"))
    ltp_count = _as_int(
        router.get("fresh_ltp_count")
        if router.get("fresh_ltp_count") is not None
        else snapshot.get("fresh_ltp_count") or snapshot.get("ltp_count"),
        0,
    )
    candle_count = _as_int(
        router.get("fresh_candle_count")
        if router.get("fresh_candle_count") is not None
        else snapshot.get("fresh_candle_count") or snapshot.get("candle_count"),
        0,
    )
    status = snapshot.get("provider_status") or snapshot.get("status") or "UNKNOWN"
    return {
        "provider_status": status,
        "provider_readiness_state": snapshot.get("provider_readiness_state") or status,
        "source": snapshot.get("source") or snapshot.get("data_source") or "SNAPSHOT",
        **stale_fields,
        "cache_age_seconds": snapshot.get("cache_age_seconds"),
        "cooldown_active": bool(snapshot.get("cooldown_active")),
        "cooldown_remaining_seconds": snapshot.get("cooldown_remaining_seconds"),
        "ltp_count": ltp_count,
        "candle_count": candle_count,
        "fresh_ltp_count": ltp_count,
        "fresh_candle_count": candle_count,
        "missing_ltp_count": _as_int(router.get("missing_ltp_count") or snapshot.get("missing_ltp_count"), 0),
        "missing_candle_count": _as_int(router.get("missing_candle_count") or snapshot.get("missing_candle_count"), 0),
        "stale_ltp_count": _as_int(router.get("stale_ltp_count") or snapshot.get("stale_ltp_count"), 0),
        "stale_candle_count": _as_int(router.get("stale_candle_count") or snapshot.get("stale_candle_count"), 0),
        "market_data_router": router,
        "required_candle_count": snapshot.get("required_candle_count"),
        "available_candle_count": snapshot.get("available_candle_count") or candle_count,
        "candle_coverage_ratio": snapshot.get("candle_coverage_ratio"),
        "minimum_required_for_strategy": snapshot.get("minimum_required_for_strategy"),
        "snapshot_files": {
            "dhan_market_snapshot": _file_meta("dhan_market_snapshot.json"),
            "dhan_ltp_cache": _file_meta("dhan_ltp_cache.json"),
            "dhan_candle_cache": _file_meta("dhan_candle_cache.json"),
        },
        "warnings": warnings,
    }


def _collect_liquidity_snapshot() -> dict[str, Any]:
    snap, warnings = _read_json_snapshot("universe_scan_snapshot.json", {}, max_bytes=STATUS_SUMMARY_MAX_STATE_JSON_BYTES)
    snap = _safe_dict(snap)
    stale_fields = _stale_contract_fields("universe_scan_snapshot.json", snap, max_current_age_seconds=15 * 60)
    symbols = _safe_list(snap.get("symbols") or snap.get("selected_candidates") or snap.get("final_30_symbols"))
    return {
        "status": snap.get("status") or snap.get("liquidity_status") or "SNAPSHOT_ONLY",
        "symbols": symbols[:50],
        "symbols_count": len(symbols),
        **stale_fields,
        "warnings": warnings,
    }


def _collect_strategy_snapshot() -> dict[str, Any]:
    state, warnings = _read_json_snapshot("paper_session_state.json", {}, max_bytes=STATUS_SUMMARY_MAX_STATE_JSON_BYTES)
    stale_fields = _stale_contract_fields("paper_session_state.json", _safe_dict(state), max_current_age_seconds=15 * 60)
    cycle = _safe_dict(_safe_dict(state).get("last_cycle"))
    is_current = stale_fields.get("freshness_class") == CURRENT
    return {
        "status": (cycle.get("strategy_status") or cycle.get("final_decision")) if is_current else "HISTORICAL",
        "final_decision": cycle.get("final_decision") if is_current else None,
        "no_trade_reason": (cycle.get("no_trade_reason") or cycle.get("risk_gate_reason")) if is_current else None,
        "historical_final_decision": None if is_current else cycle.get("final_decision"),
        "historical_no_trade_reason": None if is_current else cycle.get("no_trade_reason") or cycle.get("risk_gate_reason"),
        **stale_fields,
        "warnings": warnings,
    }


def _collect_agents_snapshot() -> dict[str, Any]:
    state, warnings = _read_json_snapshot("paper_session_state.json", {}, max_bytes=STATUS_SUMMARY_MAX_STATE_JSON_BYTES)
    stale_fields = _stale_contract_fields("paper_session_state.json", _safe_dict(state), max_current_age_seconds=15 * 60)
    cycle = _safe_dict(_safe_dict(state).get("last_cycle"))
    is_current = stale_fields.get("freshness_class") == CURRENT
    return {
        "status": (cycle.get("agent_status") or "SNAPSHOT_ONLY") if is_current else "HISTORICAL",
        "final_agent_consensus": (cycle.get("final_agent_consensus") or cycle.get("agent_status")) if is_current else None,
        **stale_fields,
        "warnings": warnings,
    }


def _collect_readiness_snapshot() -> dict[str, Any]:
    state, state_warnings = _read_json_snapshot("paper_session_state.json", {}, max_bytes=STATUS_SUMMARY_MAX_STATE_JSON_BYTES)
    state = _safe_dict(state)
    cycle = _safe_dict(state.get("last_cycle"))
    data = _collect_data_snapshot()
    stale_fields = _stale_contract_fields("paper_session_state.json", state, max_current_age_seconds=15 * 60)
    status = (
        cycle.get("paper_readiness_status")
        or cycle.get("readiness_status")
        or state.get("status")
        or "SNAPSHOT_ONLY_UNKNOWN"
    )
    return {
        "paper_readiness_status": status,
        "activation_gate": {"allowed": None, "source": "bounded_snapshot"},
        **stale_fields,
        "cache_age_seconds": data.get("cache_age_seconds"),
        "data_source": data.get("source"),
        "slow_sections": [],
        "timed_out_sections": [],
        "diagnostic_hints": state_warnings + list(data.get("warnings") or []),
        "required_candle_count": data.get("required_candle_count"),
        "available_candle_count": data.get("available_candle_count"),
        "candle_coverage_ratio": data.get("candle_coverage_ratio"),
        "minimum_required_for_strategy": data.get("minimum_required_for_strategy"),
    }


def _local_fallback(path: str, error: str) -> Any:
    try:
        if path == "/paperclip/runtime/health":
            return _collect_runtime_snapshot()
        if path == "/paperclip/preflight":
            return _collect_preflight_snapshot()
        if path == "/paperclip/data/status":
            return _collect_data_snapshot()
        if path == "/paperclip/liquidity/diagnostics":
            return _collect_liquidity_snapshot()
        if path == "/paperclip/strategy/diagnostics":
            return _collect_strategy_snapshot()
        if path == "/paperclip/agents/pipeline-diagnostics":
            return _collect_agents_snapshot()
        if path == "/paperclip/paper-readiness":
            try:
                from app.self_heal import paper_readiness

                return paper_readiness()
            except Exception:
                return _collect_readiness_snapshot()
        if path == "/paperclip/war-room/paper-auto-approval/status":
            return _collect_auto_approval_snapshot()
        if path == "/orders":
            return _collect_orders_positions_snapshot().get("orders", [])
        if path == "/positions":
            return _collect_orders_positions_snapshot().get("positions", [])
    except Exception as exc:
        return {"error": f"{error}; fallback failed: {type(exc).__name__}"}
    return {"error": error, "status_summary_api_mode": "DISABLED_BOUNDED_SNAPSHOT_ONLY"}


def _get(path: str) -> Any:
    return _local_fallback(path, "STATUS_SUMMARY_API_DISABLED")


def _collect_auto_approval_snapshot() -> dict[str, Any]:
    auto, warnings = _read_json_snapshot("war_room_paper_auto_approval.json", {}, max_bytes=256_000)
    auto = _safe_dict(auto)
    enabled = bool(auto.get("enabled"))
    try:
        paper_session, session_warnings = _read_json_snapshot("paper_session_state.json", {}, max_bytes=STATUS_SUMMARY_MAX_STATE_JSON_BYTES)
        positions, position_warnings = _read_json_snapshot("positions.json", [], max_bytes=STATUS_SUMMARY_MAX_STATE_JSON_BYTES)
        from app.paper_runtime_lifecycle import canonical_paper_runtime_lifecycle

        lifecycle = canonical_paper_runtime_lifecycle(
            paper_session_state=_safe_dict(paper_session),
            auto_approval_state=auto,
            positions=_safe_list(positions),
            market_open=True,
        )
        warnings = warnings + session_warnings + position_warnings
    except Exception:
        lifecycle = {}
    return {
        "status": lifecycle.get("paper_auto_approval_state") or auto.get("status") or ("RUNNING" if enabled else "STOPPED"),
        "enabled": enabled,
        "can_run_now": bool(lifecycle.get("auto_approval_can_run_now")),
        "lifecycle_blockers": lifecycle.get("blockers") or [],
        "warnings": warnings,
    }


def _collect_orders_positions_snapshot() -> dict[str, Any]:
    orders, order_warnings = _read_json_snapshot("orders.json", [], max_bytes=STATUS_SUMMARY_MAX_STATE_JSON_BYTES)
    positions, position_warnings = _read_json_snapshot("positions.json", [], max_bytes=STATUS_SUMMARY_MAX_STATE_JSON_BYTES)
    orders_list = _safe_list(orders)
    positions_list = _safe_list(positions)
    open_positions = [
        p
        for p in positions_list
        if isinstance(p, dict)
        and _upper(p.get("status")) == "OPEN"
        and _upper(p.get("mode", "PAPER"), "PAPER") == "PAPER"
    ]
    return {
        "orders": orders_list,
        "positions": positions_list,
        "orders_count": len(orders_list),
        "positions_count": len(positions_list),
        "open_positions": open_positions,
        "open_positions_count": len(open_positions),
        "warnings": order_warnings + position_warnings,
    }


def _current_final30_lock_snapshot() -> dict[str, Any]:
    today = _today_ist()
    canonical_truth: dict[str, Any] = {}
    try:
        from app.final30_truth import legacy_lock_from_truth, reconcile_final30_truth

        canonical_truth = reconcile_final30_truth(repair=False, trading_date=today)
        if isinstance(canonical_truth, dict) and canonical_truth.get("lock_status") == "LOCKED":
            snap = legacy_lock_from_truth(canonical_truth)
            stale_fields = _stale_contract_fields(
                "final30_truth_today.json",
                snap,
                max_current_age_seconds=6 * 60 * 60,
            )
            symbols = [str(s).upper() for s in (snap.get("final_30_symbols") or []) if str(s or "").strip()][:30]
            return {
                "date": snap.get("date"),
                "state_trading_date": stale_fields.get("trading_date"),
                "final_30_lock_status": "LOCKED",
                "lock_readiness_status": "FINAL30_LOCKED_CURRENT_DAY",
                **stale_fields,
                "source_mode": canonical_truth.get("source_mode") or stale_fields.get("source_mode"),
                "freshness_class": canonical_truth.get("freshness_class") or stale_fields.get("freshness_class"),
                "current_vs_historical": canonical_truth.get("current_vs_historical") or stale_fields.get("current_vs_historical"),
                "final_30_count": _as_int(canonical_truth.get("count") or len(symbols), len(symbols)),
                "final_30_symbols": symbols,
                "final_30_health": snap.get("final_30_health") or snap.get("health"),
                "final_30_source": canonical_truth.get("source") or snap.get("final_30_source"),
                "runtime_scan_symbols_count": snap.get("runtime_scan_symbols_count"),
                "trade_readiness_status": canonical_truth.get("trade_readiness_status"),
                "trade_data_ready_count": canonical_truth.get("trade_data_ready_count"),
                "router_ready_for_entry_count": canonical_truth.get("router_ready_for_entry_count"),
                "router_ready_for_exit_monitor_count": canonical_truth.get("router_ready_for_exit_monitor_count"),
                "exact_blocker": canonical_truth.get("exact_blocker"),
                "next_data_action": canonical_truth.get("next_data_action"),
                "warnings": list(canonical_truth.get("invariant_warnings") or []),
            }
    except Exception:
        canonical_truth = {}
    snap, warnings = _read_json_snapshot("final_30_today.json", {}, max_bytes=STATUS_SUMMARY_MAX_STATE_JSON_BYTES)
    snap = _safe_dict(snap)
    original_snap = dict(snap)
    if snap.get("date") and snap.get("date") != today:
        locked, locked_warnings = _read_json_snapshot(f"final_30_locked_{today}.json", {}, max_bytes=STATUS_SUMMARY_MAX_STATE_JSON_BYTES)
        if isinstance(locked, dict) and locked:
            snap = locked
            warnings.extend(locked_warnings)
    stale_fields = _stale_contract_fields(
        "final_30_today.json" if snap == original_snap else f"final_30_locked_{today}.json",
        snap,
        max_current_age_seconds=6 * 60 * 60,
    )
    raw_symbols = snap.get("final_30_symbols") or snap.get("symbols") or []
    symbols: list[str] = []
    for item in _safe_list(raw_symbols):
        symbol = str(item.get("symbol") if isinstance(item, dict) else item or "").upper().strip()
        if symbol and symbol not in symbols:
            symbols.append(symbol)
        if len(symbols) >= 30:
            break
    status = _upper(snap.get("final_30_lock_status") or snap.get("status"), "MISSING")
    if status == "FINAL30_LOCKED":
        status = "LOCKED"
    if stale_fields.get("freshness_class") != CURRENT and status == "LOCKED":
        status = "FINAL30_LOCKED_STALE_DATE"
    return {
        "date": snap.get("date"),
        "state_trading_date": stale_fields.get("trading_date"),
        "final_30_lock_status": status,
        "lock_readiness_status": "FINAL30_LOCKED_CURRENT_DAY" if status == "LOCKED" else (
            "FINAL30_LOCKED_STALE_DATE" if status == "FINAL30_LOCKED_STALE_DATE" else "FINAL30_NOT_LOCKED"
        ),
        **stale_fields,
        "final_30_count": _as_int(snap.get("final_30_count") or len(symbols), len(symbols)),
        "final_30_symbols": symbols,
        "final_30_health": snap.get("final_30_health") or snap.get("health"),
        "final_30_source": snap.get("final_30_source") or snap.get("current_tradable_universe_source"),
        "runtime_scan_symbols_count": snap.get("runtime_scan_symbols_count"),
        "warnings": warnings,
    }


def _extract_provider_observation_rows(text: str, *, max_rows: int) -> list[dict[str, Any]]:
    decoder = json.JSONDecoder()
    rows: list[dict[str, Any]] = []
    pos = 0
    while len(rows) < max_rows:
        start = text.find("{", pos)
        if start < 0:
            break
        try:
            value, end = decoder.raw_decode(text[start:])
        except Exception:
            pos = start + 1
            continue
        pos = start + max(end, 1)
        if (
            isinstance(value, dict)
            and value.get("provider_name")
            and value.get("data_type")
            and ("success" in value or "fresh" in value or "missing" in value or "error_code" in value)
        ):
            rows.append(value)
    return rows[-max_rows:]


def _read_provider_history_bounded() -> tuple[dict[str, Any], list[str]]:
    path = _data_root() / "provider_intelligence_history.json"
    warnings: list[str] = []
    if not path.exists() or not path.is_file():
        return {"version": 1, "observations": []}, ["provider_intelligence_history.json:MISSING_DEFAULT_USED"]
    try:
        size = path.stat().st_size
        if size <= PROVIDER_HISTORY_MAX_BYTES:
            raw = json.loads(path.read_text(errors="ignore") or "{}")
            if not isinstance(raw, dict):
                return {"version": 1, "observations": []}, ["PROVIDER_INTELLIGENCE_HISTORY_CORRUPT"]
            rows = _safe_list(raw.get("observations"))[-PROVIDER_HISTORY_MAX_OBSERVATIONS:]
            return {**raw, "observations": rows}, warnings
        tail_size = min(size, PROVIDER_HISTORY_TAIL_BYTES)
        with path.open("rb") as handle:
            handle.seek(max(0, size - tail_size))
            text = handle.read(tail_size).decode("utf-8", errors="ignore")
        rows = _extract_provider_observation_rows(text, max_rows=PROVIDER_HISTORY_MAX_OBSERVATIONS)
        warnings.append(f"PROVIDER_INTELLIGENCE_HISTORY_TRUNCATED:size_bytes={size}:rows={len(rows)}")
        return {"version": 1, "observations": rows, "warnings": warnings}, warnings
    except Exception as exc:
        return {"version": 1, "observations": []}, [f"PROVIDER_INTELLIGENCE_HISTORY_READ_FAILED:{type(exc).__name__}"]


def _provider_intelligence_summary_bounded() -> dict[str, Any]:
    history, warnings = _read_provider_history_bounded()
    rows = _safe_list(history.get("observations"))
    providers = sorted({str(row.get("provider_name") or "").lower() for row in rows if isinstance(row, dict) and row.get("provider_name")})
    try:
        from app.provider_intelligence import build_provider_intelligence_report, provider_intelligence_summary

        report = build_provider_intelligence_report(
            history={**history, "warnings": list(dict.fromkeys(_safe_list(history.get("warnings")) + warnings))},
            provider_names=providers,
            rolling_sessions=5,
        )
        summary = provider_intelligence_summary(report)
        summary["history_bounded"] = True
        summary["history_observation_count_considered"] = len(rows)
        summary["history_warnings"] = warnings
        return summary
    except Exception as exc:
        return {
            "provider_intelligence_status": "PROVIDER_INTELLIGENCE_UNAVAILABLE",
            "advisory_only": True,
            "selected_ltp_provider": None,
            "selected_candle_provider": None,
            "selected_monitor_provider": None,
            "recommended_operator_action": "CHECK_PROVIDER_INTELLIGENCE_REPORT",
            "recommendation_basis": "SECTION_ERROR",
            "operational_availability": "UNKNOWN",
            "low_score_is_historical_only": False,
            "usable_as_backup_now": False,
            "usable_for_router_now": False,
            "current_active_incidents": [],
            "enough_evidence": False,
            "history_bounded": True,
            "history_observation_count_considered": len(rows),
            "history_warnings": warnings + [f"PROVIDER_INTELLIGENCE_SUMMARY_FAILED:{type(exc).__name__}"],
        }


def _collect_market_data_router_snapshot() -> dict[str, Any]:
    lock = _current_final30_lock_snapshot()
    symbols = lock.get("final_30_symbols") if isinstance(lock.get("final_30_symbols"), list) else []
    data = _collect_data_snapshot()
    cached_router = _safe_dict(data.get("market_data_router"))
    intelligence = _provider_intelligence_summary_bounded()
    if not symbols:
        status = "NO_LOCKED_FINAL30"
        next_action = "RUN_FINAL30_DISCOVERY"
    elif lock.get("freshness_class") != CURRENT:
        status = "FINAL30_DIAGNOSTIC_ONLY_STALE"
        next_action = "RUN_FINAL30_DISCOVERY"
    else:
        status = cached_router.get("data_router_status") or cached_router.get("status") or "ROUTER_SNAPSHOT_ONLY"
        next_action = cached_router.get("next_action") or "CHECK_MARKET_DATA_SNAPSHOT"
    scorecard = _safe_dict(cached_router.get("provider_reliability_scorecard"))
    return {
        "data_router_status": status,
        "source_mode": "SNAPSHOT_ONLY",
        "freshness_class": lock.get("freshness_class"),
        "current_vs_historical": lock.get("current_vs_historical"),
        "can_block_today": False,
        "can_greenlight_today": False,
        "stale_reason": lock.get("stale_reason"),
        "symbols_requested": len(symbols),
        "ready_for_entry_count": cached_router.get("ready_for_entry_count"),
        "ready_for_exit_monitor_count": cached_router.get("ready_for_exit_monitor_count"),
        "fresh_ltp_count": data.get("fresh_ltp_count"),
        "stale_ltp_count": data.get("stale_ltp_count"),
        "missing_ltp_count": data.get("missing_ltp_count"),
        "fresh_candle_count": data.get("fresh_candle_count"),
        "stale_candle_count": data.get("stale_candle_count"),
        "missing_candle_count": data.get("missing_candle_count"),
        "provider_disagreement_count": cached_router.get("provider_disagreement_count", 0),
        "selected_ltp_sources": cached_router.get("selected_ltp_sources") or cached_router.get("selected_ltp_provider"),
        "selected_candle_sources": cached_router.get("selected_candle_sources") or cached_router.get("selected_candle_provider"),
        "provider_reliability_scorecard": scorecard,
        "provider_reliability_status": scorecard.get("provider_reliability_status"),
        "provider_demoted_reason": scorecard.get("provider_demoted_reason"),
        "backup_used_count": scorecard.get("backup_used_count"),
        "provider_intelligence_summary": intelligence,
        "provider_intelligence_status": intelligence.get("provider_intelligence_status"),
        "selected_ltp_provider": intelligence.get("selected_ltp_provider"),
        "selected_candle_provider": intelligence.get("selected_candle_provider"),
        "selected_monitor_provider": intelligence.get("selected_monitor_provider"),
        "provider_intelligence_action": intelligence.get("recommended_operator_action"),
        "provider_intelligence_recommendation_basis": intelligence.get("recommendation_basis"),
        "provider_intelligence_operational_availability": intelligence.get("operational_availability"),
        "provider_intelligence_low_score_historical_only": intelligence.get("low_score_is_historical_only"),
        "provider_intelligence_usable_as_backup_now": intelligence.get("usable_as_backup_now"),
        "provider_intelligence_usable_for_router_now": intelligence.get("usable_for_router_now"),
        "provider_intelligence_current_active_incidents": intelligence.get("current_active_incidents"),
        "provider_intelligence_enough_evidence": intelligence.get("enough_evidence"),
        "next_action": next_action,
        "no_full_scan": True,
        "collection_mode": "BOUNDED_SNAPSHOT_NO_PROVIDER_CALLS",
        "warnings": list(dict.fromkeys(list(lock.get("warnings") or []) + list(data.get("warnings") or []) + list(intelligence.get("history_warnings") or []))),
    }


def _market_data_router_section_fallback(section: dict[str, Any]) -> dict[str, Any]:
    status = section.get("section_status") or "SECTION_UNAVAILABLE"
    history_warning = f"MARKET_DATA_ROUTER_{status}"
    intelligence = {
        "provider_intelligence_status": "PROVIDER_INTELLIGENCE_UNAVAILABLE",
        "advisory_only": True,
        "selected_ltp_provider": None,
        "selected_candle_provider": None,
        "selected_monitor_provider": None,
        "recommended_operator_action": "CHECK_PROVIDER_INTELLIGENCE_REPORT",
        "recommendation_basis": status,
        "operational_availability": "UNKNOWN",
        "low_score_is_historical_only": False,
        "usable_as_backup_now": False,
        "usable_for_router_now": False,
        "current_active_incidents": [],
        "enough_evidence": False,
        "history_bounded": True,
        "history_observation_count_considered": 0,
        "history_warnings": [history_warning],
    }
    return {
        **section,
        "data_router_status": status,
        "source_mode": "SECTION_FALLBACK",
        "provider_intelligence_summary": intelligence,
        "provider_intelligence_status": intelligence["provider_intelligence_status"],
        "selected_ltp_provider": None,
        "selected_candle_provider": None,
        "selected_monitor_provider": None,
        "provider_intelligence_action": intelligence["recommended_operator_action"],
        "provider_intelligence_recommendation_basis": intelligence["recommendation_basis"],
        "provider_intelligence_operational_availability": intelligence["operational_availability"],
        "provider_intelligence_low_score_historical_only": False,
        "provider_intelligence_usable_as_backup_now": False,
        "provider_intelligence_usable_for_router_now": False,
        "provider_intelligence_current_active_incidents": [],
        "provider_intelligence_enough_evidence": False,
        "next_action": "CHECK_PROVIDER_INTELLIGENCE_REPORT",
        "no_full_scan": True,
        "collection_mode": "BOUNDED_SECTION_FALLBACK",
        "warnings": list(dict.fromkeys(list(section.get("warnings") or []) + [history_warning])),
    }


def _router_status_summary(_cfg: Any = None) -> dict[str, Any]:
    return _collect_market_data_router_snapshot()


def _zerodha_auth_summary(market_data_router: dict[str, Any]) -> dict[str, Any]:
    intelligence = market_data_router.get("provider_intelligence_summary") if isinstance(market_data_router, dict) else {}
    if not isinstance(intelligence, dict):
        intelligence = {}
    text = " ".join(
        str(item)
        for item in [
            intelligence.get("provider_degraded_reason"),
            intelligence.get("recommended_operator_action"),
            intelligence.get("provider_intelligence_status"),
            *(intelligence.get("external_blockers") or []),
            *(intelligence.get("active_external_blockers") or []),
            *(intelligence.get("current_active_incidents") or []),
        ]
        if item
    ).upper()
    auth_required = bool("ZERODHA" in text and ("AUTH" in text or "TOKEN" in text))
    return {
        "status": "ZERODHA_AUTH_REQUIRED" if auth_required else "UNKNOWN_OR_READY",
        "auth_required": auth_required,
        "next_action": 'RUN_ZERODHA_DAILY_AUTH_DESKTOP_APP: Double-click "Zerodha Daily Auth"' if auth_required else "NONE",
        "api_secret_printed": False,
        "access_token_printed": False,
        "collection_mode": "SNAPSHOT_ONLY_NO_LIVE_PREFLIGHT",
    }


def _collect_runtime_truth_snapshot() -> dict[str, Any]:
    cfg = _cfg_snapshot()
    data = _collect_data_snapshot()
    lock = _current_final30_lock_snapshot()
    positions = _collect_orders_positions_snapshot()
    monitor, monitor_warnings = _read_json_snapshot("position_monitor_heartbeat.json", {}, max_bytes=256_000)
    monitor = _safe_dict(monitor)
    paper_session = _read_json_value("paper_session_state.json", {}, max_bytes=STATUS_SUMMARY_MAX_STATE_JSON_BYTES)
    paper_session = _safe_dict(paper_session)
    session_contract = _stale_contract_fields("paper_session_state.json", paper_session, max_current_age_seconds=15 * 60)
    final30_contract = _stale_contract_fields("final_30_today.json", lock, max_current_age_seconds=6 * 60 * 60)
    session_verdict = _session_closed_verdict(paper_session) if session_contract.get("freshness_class") == CURRENT else None
    blockers: list[str] = []
    if not cfg.get("live_not_allowed"):
        blockers.append("PAPER_SAFETY_FLAGS_UNSAFE")
        verdict = "BLOCKED_RUNTIME_CONTRADICTION"
    elif session_verdict:
        blockers.append("SESSION_CLOSED")
        verdict = "CLOSED_SESSION_NO_NEW_ENTRIES"
    elif positions.get("open_positions_count", 0) > 0 and _upper(monitor.get("status") or monitor.get("fast_monitor_status")) not in {"FAST_MONITOR_READY", "NO_OPEN_POSITIONS"}:
        blockers.append("FAST_MONITOR_STALE")
        verdict = "BLOCKED_FAST_MONITOR_STALE"
    elif _upper(data.get("provider_readiness_state") or data.get("provider_status")) in {"PROVIDER_FAILED", "PROVIDER_AUTH_FAILED", "DHAN_TOKEN_UNAUTHORIZED", "AUTH_FAILED"}:
        blockers.append("PROVIDER_FAILED")
        verdict = "BLOCKED_PROVIDER_FAILED"
    elif lock.get("final_30_lock_status") != "LOCKED":
        blockers.append("FINAL30_NOT_LOCKED")
        verdict = "BLOCKED_FINAL30_TRADE_DATA_INSUFFICIENT"
    elif _upper(lock.get("trade_readiness_status")) not in {"", "FINAL30_TRADE_READY", "FINAL30_TRADE_DATA_READY"}:
        blockers.append(str(lock.get("exact_blocker") or lock.get("trade_readiness_status") or "FINAL30_LOCKED_TRADE_DATA_PARTIAL"))
        verdict = "BLOCKED_FINAL30_TRADE_DATA_INSUFFICIENT"
    else:
        verdict = "UNKNOWN_NEEDS_OPERATOR_REVIEW"
        blockers.append("SNAPSHOT_ONLY_NOT_GREENING_READINESS")
    return {
        "canonical_verdict": verdict,
        "canonical_verdict_reason": ",".join(blockers),
        "canonical_paper_entry_allowed": False,
        "canonical_blockers": blockers,
        "canonical_provider_readiness_state": data.get("provider_readiness_state"),
        "canonical_provider_status": data.get("provider_status"),
        "canonical_final30_lock_status": lock.get("final_30_lock_status"),
        "canonical_final30_source_mode": lock.get("source_mode"),
        "canonical_final30_freshness_class": lock.get("freshness_class"),
        "canonical_final30_stale_reason": lock.get("stale_reason"),
        "canonical_final30_trade_data_status": lock.get("trade_readiness_status") or "SNAPSHOT_ONLY",
        "canonical_final30_trade_data_ready_count": lock.get("trade_data_ready_count"),
        "canonical_min_trade_ready_final30": _env_int("MIN_TRADE_READY_FINAL30", 20),
        "canonical_final30_blocker": blockers[0] if blockers else None,
        "canonical_runtime_contradictions": blockers if verdict == "BLOCKED_RUNTIME_CONTRADICTION" else [],
        "canonical_fast_monitor_status": monitor.get("status") or monitor.get("fast_monitor_status") or ("NO_OPEN_POSITIONS" if positions.get("open_positions_count") == 0 else "UNKNOWN"),
        "canonical_fast_monitor_blocking": bool(monitor.get("monitor_blocking_new_entries")),
        "canonical_session_closed_clean": bool(session_verdict),
        "canonical_session_source_mode": session_contract.get("source_mode"),
        "canonical_session_freshness_class": session_contract.get("freshness_class"),
        "canonical_session_stale_reason": session_contract.get("stale_reason"),
        "canonical_open_positions_count": positions.get("open_positions_count"),
        "canonical_next_safe_action": _next_safe_for_operator(verdict),
        "RUNTIME_TRUTH_SOURCE": "STATUS_SUMMARY_BOUNDED_SNAPSHOT",
        "source_mode": "SNAPSHOT_ONLY",
        "freshness_class": "SNAPSHOT_ONLY",
        "current_vs_historical": "SNAPSHOT_ONLY_REPORTING",
        "can_block_today": False,
        "can_greenlight_today": False,
        "stale_reason": "STATUS_SUMMARY_SNAPSHOT_ONLY_NOT_LIVE_READINESS",
        "warnings": monitor_warnings + list(data.get("warnings") or []) + list(lock.get("warnings") or []) + [
            str(reason)
            for reason in (session_contract.get("stale_reason"), final30_contract.get("stale_reason"))
            if reason
        ],
    }


def _collect_runtime_integration_snapshot() -> dict[str, Any]:
    truth = _collect_runtime_truth_snapshot()
    positions = _collect_orders_positions_snapshot()
    blocker = (truth.get("canonical_blockers") or ["SNAPSHOT_ONLY"])[0]
    return {
        "final_status": "SESSION_CLOSED_CLEAN" if truth.get("canonical_session_closed_clean") else "UNKNOWN",
        "paper_entry_allowed": False,
        "paper_runtime_allowed": False,
        "paper_exit_attention_required": bool(positions.get("open_positions_count", 0) > 0),
        "can_start_new_session": False,
        "can_resume_existing_session": False,
        "primary_blocker": blocker,
        "blockers": truth.get("canonical_blockers") or [blocker],
        "warnings": ["STATUS_SUMMARY_SNAPSHOT_ONLY_NO_LIVE_RUNTIME_INTEGRATION"],
        "next_safe_action": truth.get("canonical_next_safe_action") or "CHECK_RUNTIME_INTEGRATION",
        "paper_execution_lifecycle": {
            "lifecycle_status": "NO_POSITION" if positions.get("open_positions_count", 0) == 0 else "POSITION_OPEN_SNAPSHOT",
            "open_positions_count": positions.get("open_positions_count", 0),
            "fast_monitor_status": truth.get("canonical_fast_monitor_status"),
            "paper_exit_attention_required": bool(positions.get("open_positions_count", 0) > 0),
            "next_safe_action": truth.get("canonical_next_safe_action") or "CHECK_RUNTIME_INTEGRATION",
        },
        "critical_components": {},
        "collection_mode": "BOUNDED_SNAPSHOT_NO_LIVE_INTEGRATION",
    }


def _collect_morning_acceptance_snapshot() -> dict[str, Any]:
    integration = _collect_runtime_integration_snapshot()
    return {
        "final_verdict": "UNKNOWN",
        "ready_to_run_paper": False,
        "can_start_now": False,
        "can_resume_now": False,
        "should_not_start": True,
        "paper_entry_allowed": False,
        "paper_runtime_allowed": False,
        "primary_blocker": integration.get("primary_blocker") or "STATUS_SUMMARY_SNAPSHOT_ONLY",
        "blockers": integration.get("blockers") or ["STATUS_SUMMARY_SNAPSHOT_ONLY"],
        "warnings": ["STATUS_SUMMARY_DOES_NOT_RUN_LIVE_MORNING_ACCEPTANCE"],
        "next_safe_action": integration.get("next_safe_action") or "CHECK_RUNTIME_INTEGRATION",
        "runtime_integration_status": integration.get("final_status"),
        "startup_resume_status": "UNKNOWN",
        "collection_mode": "BOUNDED_SNAPSHOT_NO_LIVE_ACCEPTANCE",
    }


def _collect_startup_resume_snapshot() -> dict[str, Any]:
    integration = _collect_runtime_integration_snapshot()
    return {
        "schema_version": "status-summary-snapshot-v1",
        "final_status": "UNKNOWN",
        "can_start": False,
        "can_resume": False,
        "should_not_start_new_session": True,
        "primary_blocker": integration.get("primary_blocker") or "STATUS_SUMMARY_SNAPSHOT_ONLY",
        "blockers": integration.get("blockers") or ["STATUS_SUMMARY_SNAPSHOT_ONLY"],
        "warnings": ["STATUS_SUMMARY_DOES_NOT_RUN_LIVE_STARTUP_RESUME_PLANNER"],
        "next_safe_action": integration.get("next_safe_action") or "CHECK_RUNTIME_INTEGRATION",
        "resume_from_step": None,
        "steps": [],
        "collection_mode": "BOUNDED_SNAPSHOT_NO_LIVE_RESUME_PLAN",
    }


def _collect_execution_store_snapshot() -> dict[str, Any]:
    from app.canonical_execution_store import CanonicalExecutionStore, DATABASE_NAME

    status = CanonicalExecutionStore(_data_root() / DATABASE_NAME).status(
        run_integrity_check=False
    )
    return {
        key: status.get(key)
        for key in (
            "contract_version",
            "state",
            "active",
            "ready",
            "database_present",
            "integrity_check",
            "schema_version",
            "supported_schema_version",
            "generation",
            "activation_manifest",
            "projection_health",
            "sqlite_authority",
            "legacy_writes_blocked",
            "silent_json_fallback",
            "issues",
        )
    }


def _is_stale_cache(source: str | None, cache_age_seconds: Any) -> bool:
    source_text = str(source or "").upper()
    age = _as_float(cache_age_seconds)
    return bool("CACHE" in source_text and age is not None and age > 900)


def _apply_canonical_operator_verdict(summary: dict[str, Any]) -> None:
    morning = summary.get("morning_acceptance") if isinstance(summary.get("morning_acceptance"), dict) else {}
    verdict = _upper(morning.get("final_verdict"))
    if not verdict or verdict in {"UNKNOWN", "READY_TO_RUN_PAPER"}:
        return
    if summary.get("final_verdict") != verdict:
        summary["legacy_final_verdict"] = summary.get("final_verdict")
        summary["final_verdict"] = verdict
    summary["reason"] = morning.get("primary_blocker") or summary.get("reason")
    summary["next_safe_command"] = morning.get("next_safe_action") or summary.get("next_safe_command")


def _section_status_map(sections: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {
        name: {
            "status": section.get("section_status"),
            "elapsed_ms": section.get("section_elapsed_ms"),
            "error_type": section.get("error_type"),
            "error_message": section.get("error_message"),
        }
        for name, section in sections.items()
    }


def _redact(value: Any) -> Any:
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for key, item in value.items():
            lowered = str(key).lower()
            if any(term in lowered for term in ("access_token", "api_secret", "client_id", "authorization", "auth_header")):
                out[key] = "***REDACTED***" if item else item
            else:
                out[key] = _redact(item)
        return out
    if isinstance(value, list):
        return [_redact(item) for item in value]
    return value


def build_summary() -> dict[str, Any]:
    started = time.monotonic()
    def _timeout(name: str, default: float) -> float:
        return float(SECTION_TIMEOUT_OVERRIDES.get(name, default))

    section_specs: list[tuple[str, Callable[[], dict[str, Any]], float]] = [
        ("runtime", _collect_runtime_snapshot, _timeout("runtime", STATUS_SUMMARY_DEFAULT_SECTION_TIMEOUT_SECONDS)),
        ("preflight", _collect_preflight_snapshot, _timeout("preflight", STATUS_SUMMARY_DEFAULT_SECTION_TIMEOUT_SECONDS)),
        ("data", _collect_data_snapshot, _timeout("data", STATUS_SUMMARY_DEFAULT_SECTION_TIMEOUT_SECONDS)),
        ("liquidity", _collect_liquidity_snapshot, _timeout("liquidity", STATUS_SUMMARY_DEFAULT_SECTION_TIMEOUT_SECONDS)),
        ("strategy", _collect_strategy_snapshot, _timeout("strategy", STATUS_SUMMARY_DEFAULT_SECTION_TIMEOUT_SECONDS)),
        ("agents", _collect_agents_snapshot, _timeout("agents", STATUS_SUMMARY_DEFAULT_SECTION_TIMEOUT_SECONDS)),
        ("readiness", _collect_readiness_snapshot, _timeout("readiness", STATUS_SUMMARY_DEFAULT_SECTION_TIMEOUT_SECONDS)),
        ("auto_approval", _collect_auto_approval_snapshot, _timeout("auto_approval", STATUS_SUMMARY_DEFAULT_SECTION_TIMEOUT_SECONDS)),
        ("orders_positions", _collect_orders_positions_snapshot, _timeout("orders_positions", STATUS_SUMMARY_DEFAULT_SECTION_TIMEOUT_SECONDS)),
        ("market_data_router", _collect_market_data_router_snapshot, _timeout("market_data_router", STATUS_SUMMARY_SLOW_SECTION_TIMEOUT_SECONDS)),
        ("runtime_truth", _collect_runtime_truth_snapshot, _timeout("runtime_truth", STATUS_SUMMARY_DEFAULT_SECTION_TIMEOUT_SECONDS)),
        ("runtime_integration", _collect_runtime_integration_snapshot, _timeout("runtime_integration", STATUS_SUMMARY_DEFAULT_SECTION_TIMEOUT_SECONDS)),
        ("morning_acceptance", _collect_morning_acceptance_snapshot, _timeout("morning_acceptance", STATUS_SUMMARY_DEFAULT_SECTION_TIMEOUT_SECONDS)),
        ("startup_resume_plan", _collect_startup_resume_snapshot, _timeout("startup_resume_plan", STATUS_SUMMARY_DEFAULT_SECTION_TIMEOUT_SECONDS)),
        ("execution_store", _collect_execution_store_snapshot, _timeout("execution_store", STATUS_SUMMARY_SLOW_SECTION_TIMEOUT_SECONDS)),
    ]
    sections = {name: _run_section(name, func, timeout) for name, func, timeout in section_specs}

    runtime = sections["runtime"]
    preflight = sections["preflight"]
    data = sections["data"]
    liquidity = sections["liquidity"]
    strategy = sections["strategy"]
    agents = sections["agents"]
    readiness = sections["readiness"]
    auto = sections["auto_approval"]
    orders_positions = sections["orders_positions"]
    market_data_router = sections["market_data_router"]
    if market_data_router.get("section_status") in {"SECTION_TIMEOUT", "SECTION_ERROR"}:
        market_data_router = _market_data_router_section_fallback(market_data_router)
        sections["market_data_router"] = market_data_router
    paper_session = _read_json_value("paper_session_state.json", {}, max_bytes=STATUS_SUMMARY_MAX_STATE_JSON_BYTES)
    paper_session = _safe_dict(paper_session)
    cfg = _cfg_snapshot()

    open_positions_count = _as_int(orders_positions.get("open_positions_count"), 0)
    max_open_positions = _max_open_positions_for_snapshot(cfg)
    live_flags = {
        "live_not_allowed": preflight.get("live_not_allowed"),
        "live_order_enabled": preflight.get("live_order_enabled"),
        "allow_live_trading": preflight.get("allow_live_trading"),
    }
    raw_final_verdict = readiness.get("paper_readiness_status") or preflight.get("final_preflight_status") or runtime.get("runtime_status")
    cache_age_seconds = readiness.get("cache_age_seconds") if readiness.get("cache_age_seconds") is not None else data.get("cache_age_seconds")
    data_source = readiness.get("data_source") or data.get("source") or "SNAPSHOT"
    status_cache_stale = _is_stale_cache(data_source, cache_age_seconds)
    session_verdict = _session_closed_verdict(paper_session)
    final_verdict = session_verdict or raw_final_verdict
    next_safe_command = _next_safe_for_operator(final_verdict)
    diagnostic_hints = list(readiness.get("diagnostic_hints") or [])
    diagnostic_hints.extend(
        f"{name}:{section.get('section_status')}"
        for name, section in sections.items()
        if section.get("section_status") in {"SECTION_TIMEOUT", "SECTION_ERROR"}
    )

    summary = {
        "runtime": runtime.get("runtime_status") or runtime.get("status"),
        "root": runtime.get("project_root_actual") or str(ROOT),
        "mode": preflight.get("trading_mode"),
        "live_flags": live_flags,
        "market_status": preflight.get("calendar_status"),
        "provider_status": data.get("provider_status"),
        "market_data_router": market_data_router,
        "zerodha_auth": _zerodha_auth_summary(market_data_router),
        "provider_reporting_mode": "SESSION_CLOSED_SNAPSHOT" if session_verdict else ("STALE_CACHE" if status_cache_stale else "BOUNDED_SNAPSHOT"),
        "dhan_cooldown": {
            "active": bool(data.get("cooldown_active")),
            "remaining_seconds": data.get("cooldown_remaining_seconds"),
        },
        "ltp_status": "STALE_CACHE" if status_cache_stale else ("READY" if _as_int(data.get("ltp_count")) else "UNKNOWN_OR_BLOCKED"),
        "candle_status": "STALE_CACHE" if status_cache_stale else ("READY" if _as_int(data.get("candle_count")) else "UNKNOWN_OR_BLOCKED"),
        "dynamic_universe_count": len(liquidity.get("symbols") or []),
        "liquidity_status": liquidity.get("status"),
        "strategy_status": strategy.get("final_decision") or strategy.get("status"),
        "agent_status": agents.get("final_agent_consensus"),
        "risk_compliance_capital": {
            "risk": preflight.get("risk_status"),
            "compliance": preflight.get("compliance_status"),
            "capital": (readiness.get("activation_gate") or {}).get("allowed") if isinstance(readiness.get("activation_gate"), dict) else None,
        },
        "paper_readiness": readiness.get("paper_readiness_status"),
        "raw_final_verdict": raw_final_verdict,
        "session_closed_verdict": session_verdict,
        "status_cache_stale": status_cache_stale,
        "paper_session": {
            "status": paper_session.get("status") or "NOT_RUNNING",
            "pid": paper_session.get("pid"),
            "cycle": paper_session.get("cycle"),
            "dry_run": bool(paper_session.get("dry_run", False)),
            "updated_at": paper_session.get("updated_at"),
            "last_cycle": paper_session.get("last_cycle"),
        },
        "paper_auto_approval": auto.get("status"),
        "orders_positions": {
            "orders_count": orders_positions.get("orders_count"),
            "positions_count": orders_positions.get("positions_count"),
            "open_positions_count": open_positions_count,
            "max_open_positions": max_open_positions,
            "remaining_position_slots": max(0, max_open_positions - open_positions_count),
            "risk_gate_reason": (paper_session.get("last_cycle") or {}).get("risk_gate_reason") if isinstance(paper_session.get("last_cycle"), dict) else None,
        },
        "final_verdict": final_verdict,
        "next_safe_command": next_safe_command,
        "reason": readiness.get("paper_readiness_status") or preflight.get("final_preflight_status"),
        "elapsed_ms": int((time.monotonic() - started) * 1000),
        "data_source": data_source,
        "data_source_status": "STALE_CACHE" if status_cache_stale else "SNAPSHOT",
        "cache_age_seconds": cache_age_seconds,
        "slow_sections": readiness.get("slow_sections", []),
        "timed_out_sections": [name for name, section in sections.items() if section.get("section_status") == "SECTION_TIMEOUT"],
        "errored_sections": [name for name, section in sections.items() if section.get("section_status") == "SECTION_ERROR"],
        "section_statuses": _section_status_map(sections),
        "diagnostic_hints": list(dict.fromkeys(diagnostic_hints)),
        "required_candle_count": readiness.get("required_candle_count") or data.get("required_candle_count"),
        "available_candle_count": readiness.get("available_candle_count") or data.get("available_candle_count") or data.get("candle_count"),
        "candle_coverage_ratio": readiness.get("candle_coverage_ratio") if readiness.get("candle_coverage_ratio") is not None else data.get("candle_coverage_ratio"),
        "minimum_required_for_strategy": readiness.get("minimum_required_for_strategy") or data.get("minimum_required_for_strategy"),
        "runtime_integration": sections["runtime_integration"],
        "morning_acceptance": sections["morning_acceptance"],
        "startup_resume_plan": sections["startup_resume_plan"],
        "execution_store": sections["execution_store"],
        "status_summary_runtime_seconds": round(time.monotonic() - started, 3),
        "status_summary_bounded": True,
        "status_summary_collection_mode": "BOUNDED_LOCAL_SNAPSHOT_NO_API_NO_PROVIDER_CALLS",
        "source_mode": "SNAPSHOT_ONLY",
        "freshness_class": "SNAPSHOT_ONLY",
        "current_vs_historical": "SNAPSHOT_ONLY_REPORTING",
        "can_block_today": False,
        "can_greenlight_today": False,
        "stale_reason": "STATUS_SUMMARY_SNAPSHOT_ONLY_NOT_LIVE_READINESS",
        "next_safe_action": sections["runtime_truth"].get("canonical_next_safe_action"),
        "live_broker_calls_performed": False,
        "broker_order_paths_called": False,
        "api_server_wait_performed": False,
        "dotenv_loaded_by_status_summary": False,
    }
    for key, value in sections["runtime_truth"].items():
        if key.startswith("canonical_") or key == "RUNTIME_TRUTH_SOURCE":
            summary[key] = value
    _apply_canonical_operator_verdict(summary)
    summary["elapsed_ms"] = int((time.monotonic() - started) * 1000)
    summary["status_summary_runtime_seconds"] = round(time.monotonic() - started, 3)
    return _redact(summary)


def _minimal_timeout_summary(started: float, error: str) -> dict[str, Any]:
    elapsed = time.monotonic() - started
    return {
        "final_verdict": "STATUS_SUMMARY_TIMEOUT",
        "reason": error,
        "timed_out_sections": ["overall"],
        "section_statuses": {"overall": {"status": "SECTION_TIMEOUT", "elapsed_ms": int(elapsed * 1000)}},
        "status_summary_runtime_seconds": round(elapsed, 3),
        "status_summary_bounded": True,
        "status_summary_collection_mode": "BOUNDED_FAIL_SOFT_TIMEOUT",
        "live_broker_calls_performed": False,
        "broker_order_paths_called": False,
        "api_server_wait_performed": False,
        "dotenv_loaded_by_status_summary": False,
    }


def _install_overall_timeout() -> None:
    if not hasattr(signal, "SIGALRM"):
        return

    def _raise_timeout(_signum: int, _frame: Any) -> None:
        raise StatusSummaryOverallTimeout("SECTION_TIMEOUT: overall status summary budget exceeded")

    signal.signal(signal.SIGALRM, _raise_timeout)
    signal.setitimer(signal.ITIMER_REAL, STATUS_SUMMARY_OVERALL_TIMEOUT_SECONDS)


def _clear_overall_timeout() -> None:
    if hasattr(signal, "SIGALRM"):
        signal.setitimer(signal.ITIMER_REAL, 0)


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args([] if argv is None else argv)
    started = time.monotonic()
    try:
        _install_overall_timeout()
        with read_only_state_context():
            summary = build_summary()
    except StatusSummaryOverallTimeout as exc:
        summary = _minimal_timeout_summary(started, str(exc))
    except Exception as exc:
        summary = {
            "final_verdict": "STATUS_SUMMARY_ERROR",
            "reason": "SECTION_ERROR",
            "error_type": type(exc).__name__,
            "error_message": str(exc)[:240],
            "status_summary_runtime_seconds": round(time.monotonic() - started, 3),
            "status_summary_bounded": True,
            "status_summary_collection_mode": "BOUNDED_FAIL_SOFT_ERROR",
            "live_broker_calls_performed": False,
            "broker_order_paths_called": False,
            "api_server_wait_performed": False,
            "dotenv_loaded_by_status_summary": False,
        }
    finally:
        _clear_overall_timeout()
    indent = None if args.compact else 2
    print(json.dumps(_redact(summary), indent=indent, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
