#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.decision_ledger import decision_snapshot
from app.candidate_normalizer import normalize_candidates
from app.config import load_config
from app.dhan_market_data import provider_readiness_state
from app.final30_readiness_overlay import (
    finalize_final30_ready_snapshot,
    overlay_final30_provider_ready,
    sanitize_paper_entry_gate,
    normalize_rejection_reasons,
    sanitize_runtime_contradictions,
    sanitize_warnings,
)
from app.provider_readiness import provider_usable_for_validation
from app.paper_auto_approval_state import STALE_AUTO_APPROVAL_NEUTRALIZER_COMMAND, canonical_paper_auto_approval
from app.paper_runtime_lifecycle import canonical_paper_runtime_lifecycle
from app.paper_risk_summary import classify_stop_loss_breach, previous_session_risk, stale_open_intraday_positions
from app.paper_session_control import CANONICAL_PAPER_SESSION, canonical_paper_session_active, canonical_paper_session_evidence, duplicate_session_blocker, market_open_supervisor_active, market_open_supervisor_state
from app.runtime_guard import legacy_tmux_session_names, runtime_contradictions, runtime_conflicts
from app.position_monitor import fast_monitor_health
from app.position_manager import position_state_machine_health
from app.risk_engine import max_open_positions_for_mode, max_trades_per_day_for_mode, paper_stop_loss_breach, paper_trades_today
from app.storage import read_json, read_only_state_context, state_file_health
from app.universe_discovery import final_30_lock_status, final_30_payload
from app.adaptive_universe import adaptive_status
from app.auto_healer import auto_healer_section
from app.state_guard import paper_entry_allowed
from app.final30_hydration import final30_trade_data_preflight
from app.final30_truth import (
    LOCKED as CANONICAL_FINAL30_LOCKED,
    legacy_lock_from_truth,
    reconcile_final30_truth,
    trade_data_view_from_truth,
)
from app.runtime_contradictions import partition_runtime_contradictions
from app.startup_control_plane import canonical_next_action
from app.runtime_truth_command_unification import inject_canonical_truth
from app.runtime_integration_render import integration_summary_dict, fallback_integration_summary
from app.startup_coordinator import StartupEvidence, align_startup_evidence_with_canonical_final30, decide_startup_state, startup_decision_to_dict
from app.stale_state_contract import CURRENT, evaluate_state_payload
from app.learning_state_guard import summarize_learning_pairs

SESSION_NAME = CANONICAL_PAPER_SESSION
LOG_FILE = ROOT / "logs" / "paper_session.log"
CYCLES_FILE = ROOT / "data" / "paper_session_cycles.jsonl"
STALE_DATA_SECONDS = 900


SESSION_CLOSED_STATUSES = {
    "PAPER_SESSION_EOD_RECONCILED",
    "PAPER_SESSION_STOPPED_MARKET_CLOSED",
    "PAPER_SESSION_STOPPED_OPERATOR",
    "EOD_RECONCILED_OK",
}


def _session_closed_clean(status, supervisor_phase, supervisor_status, *, market_open: bool) -> bool:
    status_text = str(status or "").upper()
    phase_text = str(supervisor_phase or "").upper()
    supervisor_text = str(supervisor_status or "").upper()
    if market_open:
        return False
    return (
        status_text in SESSION_CLOSED_STATUSES
        or phase_text == "SESSION_CLOSED_CLEAN"
        or supervisor_text == "SESSION_CLOSED_CLEAN"
    )


def _normalize_closed_session_snapshot(snapshot: dict, *, market_open: bool) -> None:
    current = snapshot.get("current") if isinstance(snapshot.get("current"), dict) else {}
    runtime = snapshot.get("runtime") if isinstance(snapshot.get("runtime"), dict) else {}
    scanner = snapshot.get("scanner") if isinstance(snapshot.get("scanner"), dict) else {}
    healer = snapshot.get("auto_healer") if isinstance(snapshot.get("auto_healer"), dict) else {}
    adaptive = snapshot.get("adaptive_universe") if isinstance(snapshot.get("adaptive_universe"), dict) else {}

    if not _session_closed_clean(
        current.get("current_status"),
        runtime.get("market_open_supervisor_phase"),
        runtime.get("market_open_supervisor_status"),
        market_open=market_open,
    ):
        runtime["session_closed_clean"] = False
        return

    runtime["session_closed_clean"] = True
    runtime["next_safe_command"] = "NO_NEW_ENTRIES_SESSION_CLOSED"
    runtime["paper_lifecycle_next_safe_action"] = "NO_NEW_ENTRIES_SESSION_CLOSED"
    runtime["warnings"] = [
        w for w in (runtime.get("warnings") or [])
        if not (
            str(w).startswith("tmux inactive")
            or str(w).startswith("data timestamp stale")
            or str(w).startswith("provider_status=")
        )
    ]

    scanner["provider_raw_readiness_state"] = scanner.get("provider_readiness_state")
    scanner["provider_raw_status"] = scanner.get("provider_status")
    scanner["provider_status_context"] = "SESSION_CLOSED_SNAPSHOT"
    scanner["provider_status"] = "MARKET_CLOSED_NOT_REQUIRED"
    scanner["provider_blocking_readiness"] = False
    scanner["provider_readiness_state"] = "SESSION_CLOSED_DATA_SNAPSHOT"
    scanner["final_30_reporting_mode"] = "SESSION_CLOSED_SNAPSHOT"
    scanner["non_blocking_warnings"] = (
        ["HISTORICAL_POST_CLOSE_PROVIDER_DEGRADED"]
        if scanner.get("provider_raw_readiness_state") in {"PROVIDER_WARMING_UP", "PROVIDER_NOT_READY"}
        else []
    )
    if scanner.get("final30_trade_data_blocker"):
        scanner["historical_final30_trade_data_warning"] = scanner.get("final30_trade_data_blocker")
    scanner["final30_trade_data_blocker"] = None
    scanner["warnings"] = [
        f"HISTORICAL_POST_CLOSE:{str(w).split(';next_safe_action=', 1)[0]}"
        for w in (scanner.get("warnings") or [])
        if w
    ]
    for action_field in (
        "next_data_action",
        "next_discovery_action",
        "provider_intelligence_action",
        "router_next_action",
        "recommended_operator_action",
    ):
        if action_field in scanner:
            scanner[action_field] = "NO_NEW_ENTRIES_SESSION_CLOSED"

    healer["auto_healer_status"] = "PASS"
    healer["health_classification"] = "GREEN_SESSION_CLOSED"
    healer["day_state"] = "SESSION_CLOSED_CLEAN"
    healer["current_blockers"] = []
    healer["next_safe_command"] = "NO_NEW_ENTRIES_SESSION_CLOSED"
    healer["final30_data_classification"] = "SESSION_CLOSED"
    healer["next_data_action"] = "NO_NEW_ENTRIES_SESSION_CLOSED"
    healer["escalation_required"] = False
    healer["market_open_supervisor_active"] = False
    healer["supervisor_active"] = False

    for action_field in (
        "next_data_action",
        "next_discovery_action",
        "next_safe_action",
        "recommended_operator_action",
    ):
        if action_field in adaptive:
            adaptive[action_field] = "NO_NEW_ENTRIES_SESSION_CLOSED"
        if action_field in snapshot:
            snapshot[action_field] = "NO_NEW_ENTRIES_SESSION_CLOSED"

    snapshot["paper_entry_allowed"] = False
    snapshot["paper_entry_allowed_safe"] = False
    snapshot["paper_entry_allowed_blockers"] = ["SESSION_CLOSED"]
    snapshot["paper_entry_gate_report"] = {
        **(snapshot.get("paper_entry_gate_report") or {}),
        "paper_entry_allowed": False,
        "safe": False,
        "blockers": ["SESSION_CLOSED"],
    }

    snapshot["runtime"] = runtime
    snapshot["scanner"] = scanner
    snapshot["auto_healer"] = healer
    snapshot["adaptive_universe"] = adaptive


def _apply_integration_operator_truth(snapshot: dict[str, Any]) -> None:
    integration = snapshot.get("runtime_integration") if isinstance(snapshot.get("runtime_integration"), dict) else {}
    if not integration:
        return
    primary_blocker = integration.get("primary_blocker")
    final_status = str(integration.get("final_status") or "")
    next_action = integration.get("next_safe_action")
    if not next_action:
        return
    if not primary_blocker and final_status == "READY_FOR_PAPER_RUNTIME":
        return
    runtime = snapshot.get("runtime") if isinstance(snapshot.get("runtime"), dict) else {}
    runtime["next_safe_command"] = next_action
    snapshot["runtime"] = runtime
    snapshot["operator_next_safe_action"] = next_action
    snapshot["canonical_next_safe_action"] = next_action
    if integration.get("paper_entry_allowed") is not None:
        snapshot["paper_entry_allowed"] = bool(integration.get("paper_entry_allowed"))
        snapshot["paper_entry_allowed_safe"] = bool(integration.get("paper_entry_allowed"))

IST = ZoneInfo("Asia/Kolkata")


def _run(cmd: list[str], timeout: int = 3) -> subprocess.CompletedProcess[str] | None:
    try:
        return subprocess.run(cmd, cwd=ROOT, text=True, capture_output=True, timeout=timeout)
    except Exception:
        return None


def _tmux_active() -> bool:
    return canonical_paper_session_active()


def _parse_dt(raw: Any) -> datetime | None:
    if not raw:
        return None
    try:
        text = str(raw).replace("Z", "+00:00")
        parsed = datetime.fromisoformat(text)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    except Exception:
        return None


def _age_seconds(raw: Any) -> int | None:
    parsed = _parse_dt(raw)
    if not parsed:
        return None
    return max(0, int((datetime.now(timezone.utc) - parsed).total_seconds()))


def _state_contract_fields(name: str, payload: Any, *, max_current_age_seconds: int | None = None) -> dict[str, Any]:
    from app import storage as app_storage

    contract = evaluate_state_payload(
        payload if isinstance(payload, dict) else {},
        file_name=name,
        path=app_storage.DATA / name,
        max_current_age_seconds=max_current_age_seconds,
        snapshot_only=False,
        next_safe_action_current="EVALUATE_CURRENT_STATE",
        next_safe_action_stale="INSPECT_HISTORICAL_STATE",
    )
    return {
        "state_trading_date": contract.file_trading_date,
        "data_updated_at": contract.file_updated_at,
        "state_age_seconds": contract.file_age_seconds,
        "source_mode": contract.source_mode,
        "freshness_class": contract.freshness_class,
        "current_vs_historical": contract.current_vs_historical,
        "can_block_today": contract.can_block_today,
        "can_greenlight_today": contract.can_greenlight_today,
        "stale_reason": contract.stale_reason,
        "next_safe_action": contract.next_safe_action,
    }


def _latest_cycle_from_jsonl() -> dict[str, Any]:
    try:
        if not CYCLES_FILE.exists():
            return {}
        with CYCLES_FILE.open() as handle:
            lines = [line.strip() for line in handle if line.strip()]
        for line in reversed(lines[-100:]):
            try:
                row = json.loads(line)
            except Exception:
                continue
            if isinstance(row, dict) and row.get("type") == "paper_session_cycle":
                return row
    except Exception:
        return {}
    return {}


def _latest_cycle_from_log() -> dict[str, Any]:
    try:
        if not LOG_FILE.exists():
            return {}
        lines = LOG_FILE.read_text(errors="ignore").splitlines()
        for line in reversed(lines[-200:]):
            text = line.strip()
            if not text.startswith("{"):
                continue
            try:
                row = json.loads(text)
            except Exception:
                continue
            if isinstance(row, dict) and row.get("type") == "paper_session_cycle":
                return row
    except Exception:
        return {}
    return {}


def _latest_paper_order(orders: list[dict[str, Any]]) -> dict[str, Any]:
    paper_orders = [o for o in orders if isinstance(o, dict) and str(o.get("mode", "")).upper() == "PAPER"]
    if not paper_orders:
        return {}
    return sorted(paper_orders, key=lambda o: str(o.get("created_at") or o.get("timestamp") or ""))[-1]


def _open_positions() -> list[dict[str, Any]]:
    positions = read_json("positions.json", []) or []
    return [p for p in positions if isinstance(p, dict) and str(p.get("status", "")).upper() == "OPEN"]


def _latest_closed_position() -> dict[str, Any]:
    positions = read_json("positions.json", []) or []
    closed = [p for p in positions if isinstance(p, dict) and str(p.get("status", "")).upper() == "CLOSED"]
    if not closed:
        return {}
    return sorted(closed, key=lambda p: str(p.get("closed_at") or p.get("created_at") or ""))[-1]


def _breach_closed_position(sl_breach: dict[str, Any]) -> dict[str, Any]:
    if not sl_breach.get("blocked"):
        return {}
    symbol = str(sl_breach.get("symbol") or "").upper()
    positions = read_json("positions.json", []) or []
    matches: list[dict[str, Any]] = []
    for pos in positions:
        if not isinstance(pos, dict) or str(pos.get("status", "")).upper() != "CLOSED":
            continue
        if str(pos.get("mode", "PAPER")).upper() != "PAPER":
            continue
        if symbol and str(pos.get("symbol") or "").upper() != symbol:
            continue
        if classify_stop_loss_breach(pos)["confirmed_breach"]:
            matches.append(pos)
    if not matches:
        return {}
    return sorted(matches, key=lambda p: str(p.get("closed_at") or p.get("created_at") or ""))[-1]


def _float_or_none(value: Any) -> float | None:
    try:
        if value in {None, ""}:
            return None
        return float(value)
    except Exception:
        return None


def _int_or_zero(value: Any) -> int:
    try:
        if value in {None, "", "-"}:
            return 0
        return int(value)
    except Exception:
        return 0


def _latest_exit_protection(position: dict[str, Any]) -> dict[str, Any]:
    if not position:
        return {}
    entry = _float_or_none(position.get("entry_price"))
    stop = _float_or_none(position.get("stop_loss"))
    qty_raw = _float_or_none(position.get("quantity"))
    qty = int(qty_raw or 1)
    exit_fill = _float_or_none(position.get("exit_fill_price") or position.get("exit_price"))
    pnl = _float_or_none(position.get("pnl"))
    max_expected_loss = _float_or_none(position.get("max_expected_loss"))
    actual_loss = _float_or_none(position.get("actual_loss"))
    if max_expected_loss is None and entry is not None and stop is not None:
        max_expected_loss = round(abs(entry - stop) * max(1, qty), 2)
    if actual_loss is None and pnl is not None:
        actual_loss = round(abs(min(0.0, pnl)), 2)
    classification = classify_stop_loss_breach(position)
    slippage = classification["breach_amount"]
    enforced = position.get("stop_loss_enforced")
    if enforced is None and actual_loss is not None and max_expected_loss is not None:
        enforced = not classification["confirmed_breach"]
    return {
        "stop_loss_enforced": enforced,
        "latest_sl_check_at": position.get("last_sl_check_at"),
        "latest_sl_check_source": position.get("last_sl_check_source"),
        "latest_sl_check_status": position.get("last_sl_check_status"),
        "price_source_fresh": position.get("price_source_fresh"),
        "ltp_fresh": position.get("ltp_fresh"),
        "candle_fresh": position.get("candle_fresh"),
        "ltp_timestamp": position.get("ltp_timestamp"),
        "candle_timestamp": position.get("candle_timestamp"),
        "expected_stop": position.get("stop_loss"),
        "expected_target": position.get("target"),
        "actual_exit": exit_fill,
        "exit_trigger_price": position.get("exit_trigger_price") or exit_fill,
        "exit_fill_price": exit_fill,
        "slippage_from_stop": slippage,
        "max_expected_loss": classification["max_expected_loss"],
        "actual_loss": classification["actual_loss"],
        "slippage_breach": classification["slippage_breach"],
        "confirmed_breach": classification["confirmed_breach"],
        "severity": classification["severity"],
        "sl_status": classification["status"],
        "emergency_exit_triggered": position.get("emergency_exit_triggered"),
        "symbol": position.get("symbol"),
        "direction": position.get("direction"),
        "entry_price": position.get("entry_price"),
        "stop_loss": position.get("stop_loss"),
        "breach_amount": classification["breach_amount"],
    }


def _next_safe_command_for_watch(*, ready: bool, tmux_active: bool, duplicate_blocked: bool) -> str:
    if duplicate_blocked:
        return "nse-paper-watch --once"
    if ready:
        return "nse-paper-watch --once" if tmux_active else "nse-paper-start"
    return "nse-market-open-validation --paper --hydrate-and-validate"


def _normalize_market_open_supervisor_display(runtime: dict[str, Any], *, market_open: bool, session_running_or_ready: bool) -> None:
    phase = str(runtime.get("market_open_supervisor_phase") or "").upper()
    status = str(runtime.get("market_open_supervisor_status") or "").upper()
    stale_preopen = phase in {"PREOPEN_WAIT", "PRE_MARKET_CHECK"} or status in {"PREOPEN_WAIT", "PRE_MARKET_CHECK"}
    if not (market_open and session_running_or_ready and stale_preopen):
        return
    runtime["market_open_supervisor_raw_phase"] = runtime.get("market_open_supervisor_phase")
    runtime["market_open_supervisor_raw_status"] = runtime.get("market_open_supervisor_status")
    runtime["market_open_supervisor_phase"] = "MARKET_OPEN_SESSION_RUNNING"
    runtime["market_open_supervisor_status"] = "HISTORICAL_PREOPEN_WAIT_NON_BLOCKING"
    runtime["market_open_supervisor_status_context"] = "STALE_PREOPEN_STATE_IGNORED_AFTER_SESSION_READY"


def _normalize_auto_healer_for_ready_watch(snapshot: dict[str, Any], *, ready: bool, tmux_active: bool) -> None:
    healer = snapshot.get("auto_healer") if isinstance(snapshot.get("auto_healer"), dict) else {}
    if not healer or not ready:
        return
    stale_blockers = {
        "CANONICAL_PAPER_SESSION_INACTIVE",
        "NO_ELIGIBLE_SYMBOLS",
        "AGENT_HEALTH_BLOCKED",
        "PROVIDER_NOT_READY",
        "PROVIDER_WARMING_UP",
        "CACHE_FALLBACK",
        "NO_USABLE_DATA",
        "CONTRADICTION_FINAL30_LOCKED_WITHOUT_PROVIDER",
        "CONTRADICTION_PROVIDER_READY_WITH_ZERO_FRESH_DATA",
    }
    blockers = [str(b) for b in (healer.get("current_blockers") or []) if b]
    remaining = [b for b in blockers if b not in stale_blockers]
    healer["current_blockers"] = remaining
    if not remaining:
        healer["auto_healer_status"] = "PASS"
        healer["health_classification"] = "GREEN_READY"
        healer["escalation_required"] = False
        healer["next_safe_command"] = "nse-paper-watch --once" if tmux_active else "nse-paper-start"
    snapshot["auto_healer"] = healer


def _cycle_proves_entry_ready(cycle: dict[str, Any]) -> bool:
    """Accept only explicit, complete current-cycle readiness evidence."""
    required_candles = int(cycle.get("required_candle_count") or 3)
    available_candles = int(cycle.get("available_candle_count") or cycle.get("candle_count") or 0)
    return bool(
        cycle.get("new_entries_blocked") is False
        and cycle.get("provider_entry_blocked") is False
        and str(cycle.get("provider_status") or "").upper() == "OK"
        and str(cycle.get("final_30_lock_status") or "").upper() == "LOCKED"
        and int(cycle.get("final_30_count") or 0) == 30
        and int(cycle.get("runtime_scan_symbols_count") or 0) == 30
        and available_candles >= required_candles
    )


def _scanner_snapshot() -> dict[str, Any]:
    snap = read_json("universe_scan_snapshot.json", {}) or {}
    canonical_truth: dict[str, Any] = {}
    try:
        canonical_truth = reconcile_final30_truth(repair=False)
    except Exception:
        canonical_truth = {}
    if isinstance(canonical_truth, dict) and canonical_truth.get("lock_status") == CANONICAL_FINAL30_LOCKED:
        lock = legacy_lock_from_truth(canonical_truth)
        final30 = {
            "timestamp": canonical_truth.get("updated_at"),
            "date": canonical_truth.get("trading_date"),
            "source": canonical_truth.get("source"),
            "final_30_source": canonical_truth.get("source"),
            "final_30_count": canonical_truth.get("count"),
            "final_30_health": canonical_truth.get("final_30_health") or "OK",
            "symbols": canonical_truth.get("symbols") or [],
            "candidates": canonical_truth.get("symbols") or [],
            "final_30_lock_status": "LOCKED",
            "runtime_scan_symbols_count": canonical_truth.get("runtime_scan_symbols_count"),
        }
    else:
        final30 = final_30_payload()
        lock = final_30_lock_status()
    candidates = read_json("universe_scan_candidates.json", []) or []
    if not isinstance(snap, dict):
        snap = {}
    if final30:
        snap["final_30_count"] = final30.get("final_30_count")
        snap["final_30_source"] = final30.get("final_30_source")
        snap["final_30_health"] = final30.get("final_30_health")
        snap["final_30_symbols"] = final30.get("symbols")
        snap["discovery_complete"] = final30.get("discovery_complete")
        snap["discovery_scanned_count"] = final30.get("symbols_scanned")
        snap["universe_count"] = final30.get("total_universe_count")
        snap["dhan_budget_status"] = final30.get("dhan_budget_status")
        snap["next_allowed_request_time"] = final30.get("next_allowed_request_time")
        snap["discovery_progress_percent"] = final30.get("discovery_progress_percent")
        snap["candidate_pool_count"] = final30.get("candidate_pool_count")
        snap["next_discovery_action"] = final30.get("next_discovery_action")
    snap["final_30_lock_status"] = lock.get("final_30_lock_status")
    snap["progressive_lock_status"] = lock.get("progressive_lock_status")
    snap["current_tradable_universe_source"] = lock.get("current_tradable_universe_source")
    snap["final_30_lock_date"] = lock.get("date")
    final30_contract = _state_contract_fields("final_30_today.json", lock, max_current_age_seconds=6 * 60 * 60)
    if final30_contract.get("freshness_class") != CURRENT and str(snap.get("final_30_lock_status") or "").upper() == "LOCKED":
        snap["raw_final_30_lock_status"] = snap.get("final_30_lock_status")
        snap["final_30_lock_status"] = "FINAL30_LOCKED_STALE_DATE"
        snap["runtime_scan_symbols_count"] = 0
    snap.update({
        "final30_source_mode": final30_contract.get("source_mode"),
        "final30_freshness_class": final30_contract.get("freshness_class"),
        "final30_current_vs_historical": final30_contract.get("current_vs_historical"),
        "final30_can_block_today": final30_contract.get("can_block_today"),
        "final30_can_greenlight_today": final30_contract.get("can_greenlight_today"),
        "final30_stale_reason": final30_contract.get("stale_reason"),
        "final30_data_updated_at": final30_contract.get("data_updated_at"),
        "final30_data_age_seconds": final30_contract.get("state_age_seconds"),
        "canonical_final30_truth_source": canonical_truth.get("source") if isinstance(canonical_truth, dict) else None,
        "canonical_final30_truth_updated_at": canonical_truth.get("updated_at") if isinstance(canonical_truth, dict) else None,
        "canonical_final30_trade_readiness_status": canonical_truth.get("trade_readiness_status") if isinstance(canonical_truth, dict) else None,
    })
    snap["full_universe_discovery_ran_this_cycle"] = False
    snap["runtime_scan_symbols_count"] = lock.get("runtime_scan_symbols_count") if snap.get("final_30_lock_status") == "LOCKED" else 0
    if snap.get("final_30_lock_status") == "LOCKED":
        snap["final_30_count"] = lock.get("final_30_count")
        snap["final_30_source"] = lock.get("final_30_source")
        snap["final_30_health"] = lock.get("final_30_health")
        snap["final_30_symbols"] = lock.get("final_30_symbols")
        for key in ("security_id_mapping", "provider_mapping"):
            if isinstance(lock.get(key), dict):
                snap[key] = lock.get(key)
    discovery = snap.get("discovery") if isinstance(snap.get("discovery"), dict) else {}
    for key in ("discovery_progress_percent", "candidate_pool_count", "next_discovery_action"):
        if snap.get(key) is None and discovery.get(key) is not None:
            snap[key] = discovery.get(key)
    selected = normalize_candidates(snap.get("selected_candidates"))
    if not selected:
        selected = normalize_candidates(candidates)
    snap["selected_candidates"] = [row["symbol"] for row in selected]
    if snap.get("selected_candidates_count") is None:
        snap["selected_candidates_count"] = len(selected)
    return snap


def _cached_security_map_from_scanner(scanner: dict[str, Any]) -> dict[str, Any]:
    for key in ("security_id_mapping", "provider_mapping"):
        mapping = scanner.get(key)
        if isinstance(mapping, dict):
            return {str(k).upper(): v for k, v in mapping.items() if str(k or "").strip()}
    return {}


def _watch_auto_healer_telemetry(
    *,
    cfg: Any,
    scanner: dict[str, Any],
    provider_ready: dict[str, Any],
    final30_trade_data: dict[str, Any],
    adaptive: dict[str, Any],
    duplicate: dict[str, Any],
    tmux_active: bool,
    market_open: bool,
    state: dict[str, Any],
    fast_monitor: dict[str, Any],
    open_positions_count: int,
    auto_policy: dict[str, Any],
    safety: dict[str, Any],
) -> dict[str, Any]:
    session_evidence = canonical_paper_session_evidence(
        state,
        session_process_active=tmux_active,
    )
    final30 = {
        "final_30_lock_status": scanner.get("final_30_lock_status"),
        "final_30_count": scanner.get("final_30_count"),
        "final_30_health": scanner.get("final_30_health"),
        "runtime_scan_symbols_count": scanner.get("runtime_scan_symbols_count"),
        "final30_trade_data_status": final30_trade_data.get("final30_trade_data_status"),
        "trade_data_ready_count": final30_trade_data.get("trade_data_ready_count"),
        "min_trade_ready_final30": final30_trade_data.get("min_trade_ready_final30"),
        "missing_candle_count": final30_trade_data.get("missing_candle_count"),
        "stale_candle_count": final30_trade_data.get("stale_candle_count"),
        "bad_symbols": final30_trade_data.get("bad_symbols"),
        "exact_blocker": final30_trade_data.get("exact_blocker"),
        "next_data_action": final30_trade_data.get("next_data_action"),
    }
    session = {
        "canonical_paper_session_active": tmux_active,
        "legacy_sessions_detected": [],
        "duplicate_sessions_detected": bool(duplicate.get("duplicate_session_blocked")),
        "market_open_supervisor_active": market_open_supervisor_active(),
        "paper_session_status": state.get("status"),
        **session_evidence,
    }
    if open_positions_count > 0:
        day_state = "PAPER_POSITION_MONITORING"
    elif final30.get("exact_blocker"):
        day_state = "FINAL30_DATA_PARTIAL"
    elif market_open and tmux_active:
        day_state = "PAPER_ORDER_READY"
    elif market_open:
        day_state = "PAPER_SESSION_STARTING"
    else:
        day_state = "WAIT_FOR_MARKET_OPEN"
    return {
        "market_open": market_open,
        "provider": provider_ready,
        "final30": final30,
        "adaptive_universe": adaptive,
        "session": session,
        "fast_monitor": fast_monitor,
        "open_positions_count": open_positions_count,
        "paper_auto_approval": auto_policy,
        "state": {"state_file_health": "OK"},
        "safety": safety,
        "day_state": day_state,
        "dhan_runtime_dependencies": {},
    }


def _bounded_runtime_integration_summary(snapshot: dict[str, Any]) -> dict[str, Any]:
    scanner = snapshot.get("scanner") if isinstance(snapshot.get("scanner"), dict) else {}
    positions = snapshot.get("positions") if isinstance(snapshot.get("positions"), dict) else {}
    gate = snapshot.get("paper_entry_gate_report") if isinstance(snapshot.get("paper_entry_gate_report"), dict) else {}
    runtime = snapshot.get("runtime") if isinstance(snapshot.get("runtime"), dict) else {}
    open_count = int(positions.get("open_positions_count") or 0)
    fast_status = positions.get("fast_monitor_status") or ("NO_OPEN_POSITIONS" if open_count == 0 else "UNKNOWN")
    exit_attention = bool(open_count > 0 and fast_status not in {"FAST_MONITOR_READY", "NO_OPEN_POSITIONS"})
    lifecycle_status = (
        "POSITION_OPEN_MONITORED"
        if open_count > 0 and not exit_attention
        else "MONITOR_STALE"
        if open_count > 0
        else "EXITED_CLEAN"
        if int((snapshot.get("trades") or {}).get("paper_trades_today") or 0) > 0
        else "NO_POSITION"
    )
    if runtime.get("session_closed_clean") is True and open_count == 0:
        warnings = []
        final30_blocker = scanner.get("final30_trade_data_blocker")
        if final30_blocker:
            warnings.append(f"post_close_warning:{final30_blocker}")
        for warning in (scanner.get("warnings") or []) + (scanner.get("non_blocking_warnings") or []):
            if warning:
                warnings.append(str(warning))
        final30_ready = (
            not final30_blocker
            and str(scanner.get("final30_trade_data_status") or "").upper() == "FINAL30_TRADE_DATA_READY"
        )
        provider_ready = str(scanner.get("provider_readiness_state") or "").upper() in {"CORE_DATA_READY", "PROVIDER_READY", "PROVIDER_FRESH_ENOUGH", "SESSION_CLOSED_DATA_SNAPSHOT"}
        return _overlay_startup_coordinator_summary({
            "final_status": "SESSION_CLOSED_CLEAN",
            "paper_entry_allowed": False,
            "paper_runtime_allowed": False,
            "paper_exit_attention_required": False,
            "can_start_new_session": False,
            "can_resume_existing_session": False,
            "primary_blocker": "SESSION_CLOSED",
            "blockers": ["SESSION_CLOSED"],
            "warnings": list(dict.fromkeys(warnings)),
            "next_safe_action": "NO_NEW_ENTRIES_SESSION_CLOSED",
            "paper_execution_lifecycle": {
                "lifecycle_status": lifecycle_status,
                "open_positions_count": open_count,
                "fast_monitor_status": fast_status,
                "paper_exit_attention_required": False,
                "next_safe_action": "SESSION_END_CLEAN",
            },
            "critical_components": {
                "provider_data_contract": {
                    "status": "READY" if provider_ready else "PARTIAL",
                    "allowed": provider_ready,
                    "blocker_code": None if provider_ready else "PROVIDER_NOT_READY",
                },
                "verified_final30_snapshot": {
                    "status": "READY" if final30_ready else "PARTIAL",
                    "allowed": final30_ready,
                    "blocker_code": final30_blocker,
                },
                "paper_execution_lifecycle": {
                    "status": "READY",
                    "allowed": True,
                    "blocker_code": None,
                },
            },
        }, snapshot)
    final30_blocker = scanner.get("final30_trade_data_blocker")
    entry_allowed = bool(snapshot.get("paper_entry_allowed_safe") is True and not final30_blocker)
    paper_runtime_allowed = bool(entry_allowed or lifecycle_status == "POSITION_OPEN_MONITORED")
    blockers: list[str] = []
    if final30_blocker:
        blockers.append(str(final30_blocker))
    blockers.extend(str(b) for b in (gate.get("blockers") or []) if b and str(b) not in blockers)
    primary = blockers[0] if blockers else None
    next_action = "MONITOR_POSITIONS" if lifecycle_status == "POSITION_OPEN_MONITORED" else (
        "RUN_FINAL30_HYDRATION_OR_REPLACEMENT" if final30_blocker else "CHECK_RUNTIME_INTEGRATION"
    )
    final30_ready = not final30_blocker and str(scanner.get("final30_trade_data_status") or "").upper() == "FINAL30_TRADE_DATA_READY"
    provider_ready = str(scanner.get("provider_readiness_state") or "").upper() in {"CORE_DATA_READY", "PROVIDER_READY", "PROVIDER_FRESH_ENOUGH"}
    critical = {
        "provider_data_contract": {"status": "READY" if provider_ready else "PARTIAL", "allowed": provider_ready, "blocker_code": None if provider_ready else "PROVIDER_NOT_READY"},
        "verified_final30_snapshot": {"status": "READY" if final30_ready else "PARTIAL", "allowed": final30_ready, "blocker_code": final30_blocker},
        "paper_execution_lifecycle": {"status": "READY" if not exit_attention else "BLOCKED", "allowed": not exit_attention, "blocker_code": None if not exit_attention else fast_status},
    }
    return _overlay_startup_coordinator_summary({
        "final_status": "READY_FOR_PAPER_RUNTIME" if entry_allowed else "BLOCKED_NEEDS_ACTION",
        "paper_entry_allowed": entry_allowed,
        "paper_runtime_allowed": paper_runtime_allowed,
        "paper_exit_attention_required": exit_attention,
        "can_start_new_session": bool(entry_allowed and open_count == 0),
        "can_resume_existing_session": False,
        "primary_blocker": primary,
        "blockers": blockers,
        "warnings": list(dict.fromkeys([str(w) for w in (scanner.get("warnings") or []) + (scanner.get("non_blocking_warnings") or []) if w])),
        "next_safe_action": next_action,
        "paper_execution_lifecycle": {
            "lifecycle_status": lifecycle_status,
            "open_positions_count": open_count,
            "fast_monitor_status": fast_status,
            "paper_exit_attention_required": exit_attention,
            "next_safe_action": "MONITOR_POSITIONS" if lifecycle_status == "POSITION_OPEN_MONITORED" else "CHECK_PAPER_SESSION",
        },
        "critical_components": critical,
    }, snapshot)


def _integration_summary_for_watch(snapshot: dict[str, Any]) -> dict[str, Any]:
    positions = snapshot.get("positions") if isinstance(snapshot.get("positions"), dict) else {}
    if int(positions.get("open_positions_count") or 0) > 0:
        return _bounded_runtime_integration_summary(snapshot)
    if getattr(integration_summary_dict, "__module__", "") != "app.runtime_integration_render":
        return integration_summary_dict()
    return _bounded_runtime_integration_summary(snapshot)


def _paper_entry_allowed_for_watch(cfg: Any) -> dict[str, Any]:
    try:
        return paper_entry_allowed(cfg, skip_contradictions=True)
    except TypeError:
        return paper_entry_allowed(cfg)


def _auto_healer_section_for_watch(
    *,
    telemetry: dict[str, Any],
    paper_entry_gate: dict[str, Any],
) -> dict[str, Any]:
    try:
        return auto_healer_section(telemetry=telemetry, paper_entry_gate=paper_entry_gate)
    except TypeError:
        return auto_healer_section()


def _startup_market_phase_for_watch(snapshot: dict[str, Any]) -> str:
    runtime = snapshot.get("runtime") if isinstance(snapshot.get("runtime"), dict) else {}
    if runtime.get("session_closed_clean") is True:
        return "CLOSED"
    return "OPEN" if runtime.get("market_open") is True else "PRE_MARKET"


def _startup_coordinator_for_watch(snapshot: dict[str, Any]) -> dict[str, Any]:
    scanner = snapshot.get("scanner") if isinstance(snapshot.get("scanner"), dict) else {}
    positions = snapshot.get("positions") if isinstance(snapshot.get("positions"), dict) else {}
    runtime = snapshot.get("runtime") if isinstance(snapshot.get("runtime"), dict) else {}
    safety = snapshot.get("safety") if isinstance(snapshot.get("safety"), dict) else {}
    current = snapshot.get("current") if isinstance(snapshot.get("current"), dict) else {}
    healer = snapshot.get("auto_healer") if isinstance(snapshot.get("auto_healer"), dict) else {}

    final30_count = _int_or_zero(scanner.get("final_30_count"))
    fresh_ltp_count = _int_or_zero(scanner.get("fresh_ltp_count") or scanner.get("current_live_fresh_ltp_count"))
    fresh_candle_count = _int_or_zero(scanner.get("fresh_candle_count"))
    missing_ltp_count = max(0, final30_count - fresh_ltp_count) if final30_count else _int_or_zero(scanner.get("missing_ltp_count"))
    missing_candle_count = _int_or_zero(scanner.get("missing_candle_count"))
    if final30_count and not missing_candle_count:
        missing_candle_count = max(0, final30_count - fresh_candle_count)

    evidence = StartupEvidence(
        trading_date=datetime.now(IST).date().isoformat(),
        market_phase=_startup_market_phase_for_watch(snapshot),
        market_open=bool(runtime.get("market_open")),
        live_not_allowed=bool(safety.get("live_not_allowed")),
        live_order_enabled=bool(safety.get("live_order_enabled")),
        allow_live_trading=bool(safety.get("allow_live_trading")),
        real_broker_order_path_called=bool(safety.get("real_broker_order_path_called")),
        credentials_printed=bool(safety.get("credentials_printed")),
        provider_status=scanner.get("provider_status") or scanner.get("provider_readiness_state"),
        provider_readiness_state=scanner.get("provider_readiness_state"),
        provider_error_summary=scanner.get("provider_error_summary") or scanner.get("final30_trade_data_blocker"),
        provider_intelligence_summary={
            "provider_intelligence_status": scanner.get("provider_intelligence_status"),
            "provider_degraded_reason": scanner.get("provider_intelligence_degraded_reason"),
            "recommended_operator_action": scanner.get("provider_intelligence_action"),
            "recommendation_basis": scanner.get("provider_intelligence_recommendation_basis"),
            "operational_availability": scanner.get("provider_intelligence_operational_availability"),
            "low_score_is_historical_only": scanner.get("provider_intelligence_low_score_historical_only"),
            "usable_as_backup_now": scanner.get("provider_intelligence_usable_as_backup_now"),
            "usable_for_router_now": scanner.get("provider_intelligence_usable_for_router_now"),
            "current_active_incidents": scanner.get("provider_intelligence_current_active_incidents") or [],
            "external_blockers": [scanner.get("provider_intelligence_degraded_reason")]
            if scanner.get("provider_intelligence_degraded_reason")
            else [],
        },
        zerodha_auth_required=bool(
            "ZERODHA" in str(scanner.get("provider_intelligence_degraded_reason") or "").upper()
            and "AUTH" in str(scanner.get("provider_intelligence_degraded_reason") or "").upper()
        ),
        zerodha_auth_action='RUN_ZERODHA_DAILY_AUTH_DESKTOP_APP: Double-click "Zerodha Daily Auth"',
        fresh_ltp_count=fresh_ltp_count,
        fresh_candle_count=fresh_candle_count,
        missing_ltp_count=missing_ltp_count,
        stale_ltp_count=_int_or_zero(scanner.get("stale_ltp_count")),
        missing_candle_count=missing_candle_count,
        stale_candle_count=_int_or_zero(scanner.get("stale_candle_count")),
        final30_lock_status=scanner.get("final_30_lock_status"),
        final30_count=final30_count,
        final30_symbols=list(scanner.get("final_30_symbols") or [])[:30],
        verified_snapshot_status=scanner.get("final30_trade_data_status") or "UNKNOWN",
        trade_data_ready_count=_int_or_zero(scanner.get("trade_data_ready_count")),
        threshold=_int_or_zero(scanner.get("min_trade_ready_final30")) or 20,
        trade_data_blocker=scanner.get("final30_trade_data_blocker"),
        open_positions=_int_or_zero(positions.get("open_positions_count")),
        paper_session_state=runtime.get("paper_session_state") or current.get("current_status"),
        paper_session_source_mode=runtime.get("paper_session_source_mode", "UNKNOWN"),
        paper_session_freshness_class=runtime.get("paper_session_freshness_class", "UNKNOWN_DATE"),
        paper_session_current_vs_historical=runtime.get("paper_session_current_vs_historical", "HISTORICAL_DIAGNOSTIC"),
        paper_session_stale_reason=runtime.get("paper_session_stale_reason"),
        paper_session_process_active_now=bool(runtime.get("paper_session_process_active_now")),
        paper_auto_approval_state=safety.get("paper_auto_approval_policy") or safety.get("paper_auto_approval"),
        auto_approval_can_run_now=bool(safety.get("auto_approval_can_run_now")),
        paper_lifecycle_status=str(runtime.get("paper_lifecycle_status") or "UNKNOWN"),
        paper_lifecycle_blockers=list(runtime.get("paper_lifecycle_blockers") or []),
        paper_lifecycle_next_safe_action=str(runtime.get("paper_lifecycle_next_safe_action") or "CHECK_PAPER_SESSION"),
        monitor_state=positions.get("fast_monitor_status"),
        runtime_contradictions=list(runtime.get("runtime_contradictions") or []),
        stale_state_evidence=list(runtime.get("warnings") or []),
        auto_healer_previous_result=healer.get("last_heal_result"),
    )
    evidence = align_startup_evidence_with_canonical_final30(
        evidence
    )
    decision = decide_startup_state(evidence)
    rendered = startup_decision_to_dict(decision)
    rendered["available"] = True
    return rendered


def _integration_status_from_startup_state(state: str) -> str:
    state_text = str(state or "").upper()
    if state_text in {"READY_FOR_PAPER_RUNTIME", "PAPER_SESSION_START_ALLOWED", "PAPER_SESSION_RUNNING"}:
        return "READY_FOR_PAPER_RUNTIME"
    if state_text == "SYSTEM_READY_NO_VALID_SETUP":
        return "SYSTEM_READY_NO_VALID_SETUP"
    if state_text == "SESSION_CLOSED_CLEAN":
        return "SESSION_CLOSED_CLEAN"
    if state_text in {"PREMARKET_ARMED", "PRE_MARKET_SAFE"}:
        return "PRE_MARKET_ARMED"
    if state_text in {"TRUE_EXTERNAL_PROVIDER_BLOCKER", "TRUE_BLOCKED_SAFETY"}:
        return state_text
    return "BLOCKED_NEEDS_ACTION"


def _overlay_startup_coordinator_summary(summary: dict[str, Any], snapshot: dict[str, Any]) -> dict[str, Any]:
    decision = snapshot.get("startup_coordinator") if isinstance(snapshot.get("startup_coordinator"), dict) else {}
    if not decision or decision.get("available") is False:
        return summary
    merged = dict(summary)
    merged["startup_coordinator_state"] = decision.get("state")
    merged["startup_coordinator_repair_action"] = decision.get("repair_action")
    merged["final_status"] = _integration_status_from_startup_state(str(decision.get("state") or ""))
    merged["paper_entry_allowed"] = bool(decision.get("paper_entry_allowed"))
    merged["paper_runtime_allowed"] = bool(decision.get("paper_runtime_allowed"))
    merged["can_start_new_session"] = bool(decision.get("can_start_session"))
    merged["can_resume_existing_session"] = bool(decision.get("can_resume_session"))
    merged["primary_blocker"] = decision.get("primary_blocker")
    merged["blockers"] = list(decision.get("blockers") or [])
    warnings = [str(w) for w in (merged.get("warnings") or []) + (decision.get("warnings") or []) if w]
    merged["warnings"] = list(dict.fromkeys(warnings))
    state = str(decision.get("state") or "").upper()
    if state == "SESSION_CLOSED_CLEAN":
        merged["next_safe_action"] = "NO_NEW_ENTRIES_SESSION_CLOSED"
    elif state in {"POSITION_OPEN_MONITORED", "NEW_ENTRIES_BLOCKED_POSITION_OPEN"}:
        merged["next_safe_action"] = "MONITOR_POSITIONS"
    elif decision.get("next_action"):
        merged["next_safe_action"] = decision.get("next_action")
    critical = dict(merged.get("critical_components") or {})
    critical["startup_coordinator"] = {
        "status": "READY" if decision.get("allowed") else "BLOCKED",
        "allowed": bool(decision.get("allowed")),
        "blocker_code": decision.get("primary_blocker"),
    }
    merged["critical_components"] = critical
    return merged


def build_snapshot(interval_seconds: int = 30) -> dict[str, Any]:
    cfg = load_config()
    state = read_json("paper_session_state.json", {}) or {}
    if not isinstance(state, dict):
        state = {}
    state_contract = _state_contract_fields("paper_session_state.json", state, max_current_age_seconds=max(1, interval_seconds) * 3)
    state_is_current = state_contract.get("freshness_class") == CURRENT
    cycle = state.get("last_cycle") if isinstance(state.get("last_cycle"), dict) else {}
    if not cycle:
        cycle = _latest_cycle_from_jsonl() or _latest_cycle_from_log()
    positions = _open_positions()
    latest_closed = _latest_closed_position()
    latest_exit = _latest_exit_protection(latest_closed)
    orders = read_json("orders.json", []) or []
    latest_order = _latest_paper_order(orders if isinstance(orders, list) else [])
    scanner = _scanner_snapshot()
    adaptive = adaptive_status(cfg)
    try:
        canonical_truth = reconcile_final30_truth(cfg=cfg, repair=False)
    except Exception:
        canonical_truth = {}
    final30_symbols_for_data = scanner.get("final_30_symbols") if isinstance(scanner.get("final_30_symbols"), list) else []
    final30_current_lock = bool(
        str(scanner.get("final_30_lock_status") or "").upper() == "LOCKED"
        and scanner.get("final30_freshness_class") == CURRENT
    )
    if (
        isinstance(canonical_truth, dict)
        and canonical_truth.get("lock_status") == CANONICAL_FINAL30_LOCKED
        and final30_current_lock
    ):
        final30_trade_data = trade_data_view_from_truth(canonical_truth)
    else:
        final30_trade_data = (
            final30_trade_data_preflight(
                final30_symbols_for_data,
                cfg,
                security_map=_cached_security_map_from_scanner(scanner),
                allow_security_lookup=False,
                ignore_missing_security_id=True,
            )
            if final30_current_lock and final30_symbols_for_data
            else {
                "final30_trade_data_status": None,
                "trade_data_ready_count": None,
                "exact_blocker": None,
                "next_data_action": "EVALUATE_PROVIDER_FINAL30_COUNTS",
                "warnings": [],
                "source_mode": scanner.get("final30_source_mode"),
                "freshness_class": scanner.get("final30_freshness_class"),
            }
            if final30_current_lock and int(scanner.get("final_30_count") or 0) > 0
            else {
                "final30_trade_data_status": "FINAL30_DIAGNOSTIC_ONLY_STALE"
                if str(scanner.get("final_30_lock_status") or "").upper() == "FINAL30_LOCKED_STALE_DATE"
                else "FINAL30_NOT_LOCKED",
                "trade_data_ready_count": 0,
                "exact_blocker": None if str(scanner.get("final_30_lock_status") or "").upper() == "FINAL30_LOCKED_STALE_DATE" else "FINAL30_NOT_LOCKED",
                "next_data_action": "RUN_FINAL30_DISCOVERY",
                "warnings": [str(scanner.get("final30_stale_reason") or "FINAL30_NOT_CURRENT_DAY")],
                "source_mode": scanner.get("final30_source_mode"),
                "freshness_class": scanner.get("final30_freshness_class"),
            }
        )
    trade_data_blocker = final30_trade_data.get("exact_blocker") if isinstance(final30_trade_data, dict) else None
    router_summary = final30_trade_data.get("market_data_router") if isinstance(final30_trade_data, dict) else {}
    router_scorecard = router_summary.get("provider_reliability_scorecard") if isinstance(router_summary, dict) else {}
    if not isinstance(router_scorecard, dict):
        router_scorecard = {}
    router_intelligence = router_summary.get("provider_intelligence_summary") if isinstance(router_summary, dict) else {}
    if not isinstance(router_intelligence, dict):
        router_intelligence = {}
    learning_rec = read_json("learning_recommendations.json", {}) or {}
    learning_broadcast = read_json("agent_learning_broadcast.json", {}) or {}
    state_health = state_file_health()
    position_health = position_state_machine_health()
    pair_card = read_json("learning_symbol_strategy_scorecard.json", {}) or {}
    learning_summary = summarize_learning_pairs(pair_card.get("pairs", []) if isinstance(pair_card, dict) else [])
    hypotheses = read_json("strategy_hypotheses.json", {}) or {}
    flags = state.get("live_flags") if isinstance(state.get("live_flags"), dict) else {}
    daily_state = read_json("daily_state.json", {}) or {}
    sl_breach = paper_stop_loss_breach(daily_state)
    breach_closed = _breach_closed_position(sl_breach)
    today_ist = datetime.now(IST).date().isoformat()
    previous_risk = previous_session_risk(today_ist)
    stale_open = stale_open_intraday_positions(today_ist)
    live_not_allowed = str(getattr(cfg, "trading_mode", "")).upper() == "PAPER" and not bool(getattr(cfg, "allow_live_trading", False)) and not bool(getattr(cfg, "dhan_live_order_enabled", False))
    paper_entry_gate = _paper_entry_allowed_for_watch(cfg)
    max_open_positions = cycle.get("max_open_positions") if cycle.get("max_open_positions") is not None else max_open_positions_for_mode(cfg)
    try:
        current_remaining_position_slots = max(0, int(max_open_positions) - len(positions))
    except Exception:
        current_remaining_position_slots = 0
    score = cycle.get("score_components") if isinstance(cycle.get("score_components"), dict) else {}
    decision = decision_snapshot(cycle)
    if isinstance(decision, dict):
        decision["source_mode"] = state_contract.get("source_mode")
        decision["freshness_class"] = state_contract.get("freshness_class")
        decision["current_vs_historical"] = state_contract.get("current_vs_historical")
        decision["stale_reason"] = state_contract.get("stale_reason")
        decision["current_session_decision"] = state_is_current
    data_timestamp = (
        cycle.get("scanner_data_timestamp")
        or scanner.get("data_timestamp")
        or scanner.get("last_ltp_success_at")
        or state.get("updated_at")
    )
    data_age = _age_seconds(data_timestamp)
    provider_ready = provider_readiness_state(cfg)
    provider_final30_ready = overlay_final30_provider_ready(scanner, provider_ready)
    cycle_entry_ready = _cycle_proves_entry_ready(cycle)
    canonical_entry_ready = bool(final30_current_lock and (provider_final30_ready or cycle_entry_ready) and not bool(trade_data_blocker))
    provider_status = provider_ready.get("provider_status") or cycle.get("provider_status") or cycle.get("scanner_provider_status") or scanner.get("provider_status")
    tmux_active = _tmux_active()
    paper_session_evidence = canonical_paper_session_evidence(
        state,
        session_process_active=tmux_active,
    )
    cycle_age = _age_seconds(state.get("updated_at") or cycle.get("timestamp"))
    market_open = False
    try:
        from app.exchange_calendar import calendar_status

        market_open = bool(calendar_status(getattr(cfg, "dhan_exchange_segment", "NSE_EQ")).get("market_open"))
    except Exception:
        market_open = False
    auto_policy = canonical_paper_auto_approval(
        cfg,
        market_open=market_open,
        session_active=tmux_active,
        session_status=state.get("status") or cycle.get("status"),
        open_positions_count=len(positions),
    )
    lifecycle = canonical_paper_runtime_lifecycle(
        cfg=cfg,
        paper_session_state=state,
        orders=orders if isinstance(orders, list) else [],
        positions=positions,
        session_process_active=tmux_active,
        session_tmux_active=tmux_active,
        market_open=market_open,
    )
    fast_monitor = fast_monitor_health(market_open=market_open)
    final_decision = cycle.get("final_decision")
    stale_position_decision = str(final_decision or "").upper() == "POSITION_OPEN" and len(positions) == 0
    if stale_position_decision:
        final_decision = "NO_OPEN_POSITION_STALE_DECISION_IGNORED"

    supervisor_state = market_open_supervisor_state()
    market_open_for_reporting = bool(market_open)
    current_status_text = state.get("status") or cycle.get("status")
    closed_clean = _session_closed_clean(
        current_status_text,
        supervisor_state.get("phase"),
        supervisor_state.get("status"),
        market_open=market_open_for_reporting,
    )

    warnings: list[str] = []
    if not tmux_active and not closed_clean:
        warnings.append("tmux inactive")
    if not live_not_allowed or bool(flags.get("live_order_enabled", getattr(cfg, "dhan_live_order_enabled", False))) or bool(flags.get("allow_live_trading", getattr(cfg, "allow_live_trading", False))):
        warnings.append("live flag unsafe")
    if market_open and cycle_age is not None and cycle_age > max(1, interval_seconds) * 3:
        warnings.append(f"cycle not advancing for {cycle_age}s")
    if fast_monitor.get("monitor_blocking_new_entries"):
        warnings.append(str(fast_monitor.get("monitor_block_reason") or "fast monitor blocking new entries"))
    if isinstance(final30_trade_data, dict):
        for warning in final30_trade_data.get("warnings") or []:
            warnings.append(str(warning))
    if trade_data_blocker:
        warnings.append(str(trade_data_blocker))
        bad_rows = final30_trade_data.get("bad_symbols") if isinstance(final30_trade_data, dict) else []
        hydration_symbols = final30_trade_data.get("hydration_pending_symbols") if isinstance(final30_trade_data, dict) else []
        replacement_symbols = final30_trade_data.get("replacement_required_symbols") if isinstance(final30_trade_data, dict) else []
        warning_detail = (
            "FINAL30_LOCKED_BUT_TRADE_DATA_PARTIAL:"
            f"trade_data_ready_count={final30_trade_data.get('trade_data_ready_count')};"
            f"missing_candle_count={final30_trade_data.get('missing_candle_count')};"
            f"stale_candle_count={final30_trade_data.get('stale_candle_count')};"
            f"symbols_needing_hydration={','.join(str(s) for s in (hydration_symbols or [])[:10])};"
            f"symbols_needing_replacement={','.join(str(s) for s in (replacement_symbols or [])[:10])};"
            "next_safe_action=RUN_FINAL30_HYDRATION_OR_REPLACEMENT"
        )
        if bad_rows is not None:
            warnings.append(warning_detail)
    if market_open_for_reporting and data_age is not None and data_age > STALE_DATA_SECONDS and not canonical_entry_ready:
        warnings.append(f"data timestamp stale ({data_age}s)")
    if market_open_for_reporting and not provider_usable_for_validation(provider_ready.get("provider_readiness_state")) and not cycle_entry_ready:
        warnings.append(f"provider_status={provider_ready.get('provider_readiness_state')}")

    daily_risk_state = read_json("daily_state.json", {}) or {}
    trades_today = cycle.get("paper_trades_today") if cycle.get("paper_trades_today") is not None else paper_trades_today(daily_risk_state)
    current_trade_context = bool(int(trades_today or 0) > 0 or len(positions) > 0 or sl_breach.get("blocked"))
    current_exit = latest_exit if current_trade_context else {}
    if sl_breach.get("blocked") and breach_closed:
        current_exit = _latest_exit_protection(breach_closed)
    historical_exit = latest_exit if not current_trade_context and latest_exit else {}
    current_latest_order_id = (cycle.get("paper_order_id") or latest_order.get("order_id")) if current_trade_context else None

    duplicate = duplicate_session_blocker()
    supervisor = market_open_supervisor_state()
    paper_entry_gate = sanitize_paper_entry_gate(paper_entry_gate, final30_ready=canonical_entry_ready)
    if trade_data_blocker:
        blockers = [str(item) for item in (paper_entry_gate.get("blockers") or []) if item]
        blockers.append(str(trade_data_blocker))
        paper_entry_gate = {
            **paper_entry_gate,
            "paper_entry_allowed": False,
            "safe": False,
            "blockers": list(dict.fromkeys(blockers)),
        }
    ready_for_manual_paper = bool(canonical_entry_ready and paper_entry_gate.get("safe") and not duplicate.get("duplicate_session_blocked"))
    top_rejection_reasons = cycle.get("scanner_top_rejection_reasons") or scanner.get("top_rejection_reasons") or scanner.get("rejection_summary")
    top_rejection_reasons = normalize_rejection_reasons(
        top_rejection_reasons,
        broad_stale_count=_int_or_zero(scanner.get("broad_universe_stale_ltp_count")),
        final30_ready=canonical_entry_ready,
    )
    raw_candidate_symbol = score.get("symbol") or cycle.get("best_rejected_candidate_symbol") or cycle.get("selected_symbol")
    bad_by_symbol = {
        str(row.get("symbol") or "").upper(): row
        for row in (final30_trade_data.get("bad_symbols") or [])
        if isinstance(row, dict)
    } if isinstance(final30_trade_data, dict) else {}
    candidate_data_failure = bad_by_symbol.get(str(raw_candidate_symbol or "").upper())
    candidate_symbol_for_display = None if (candidate_data_failure or not state_is_current) else raw_candidate_symbol
    candidate_failed_condition = trade_data_blocker or (
        candidate_data_failure.get("reason")
        if candidate_data_failure
        else score.get("primary_failed_condition")
    )
    if not state_is_current:
        candidate_failed_condition = "HISTORICAL_DECISION_DIAGNOSTIC_ONLY"

    watch_auto_healer = _auto_healer_section_for_watch(
        telemetry=_watch_auto_healer_telemetry(
            cfg=cfg,
            scanner=scanner,
            provider_ready=provider_ready,
            final30_trade_data=final30_trade_data if isinstance(final30_trade_data, dict) else {},
            adaptive=adaptive,
            duplicate=duplicate,
            tmux_active=tmux_active,
            market_open=market_open_for_reporting,
            state=state,
            fast_monitor=fast_monitor,
            open_positions_count=len(positions),
            auto_policy=auto_policy,
            safety={
                "trading_mode": flags.get("trading_mode") or str(getattr(cfg, "trading_mode", "")).upper(),
                "live_not_allowed": live_not_allowed,
                "live_order_enabled": bool(flags.get("live_order_enabled", getattr(cfg, "dhan_live_order_enabled", False))),
                "allow_live_trading": bool(flags.get("allow_live_trading", getattr(cfg, "allow_live_trading", False))),
                "real_broker_order_path_called": state.get("real_broker_order_path_called") if state.get("real_broker_order_path_called") is not None else cycle.get("real_broker_order_path_called", False),
                "credentials_printed": False,
            },
        ),
        paper_entry_gate=paper_entry_gate,
    )

    snapshot = {
        "current": {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "last_updated": state.get("updated_at") or cycle.get("timestamp"),
            "latest_cycle": state.get("cycle") or cycle.get("cycle"),
            "current_status": state.get("status") or cycle.get("status"),
            "final_decision": final_decision if (state_is_current or stale_position_decision) else "HISTORICAL_DECISION",
            "reason": (cycle.get("risk_gate_reason") or cycle.get("no_trade_reason")) if state_is_current else None,
            "historical_final_decision": None if state_is_current else final_decision,
            "historical_reason": None if state_is_current else cycle.get("risk_gate_reason") or cycle.get("no_trade_reason"),
            "stale_position_decision_ignored": stale_position_decision,
            **state_contract,
        },
        "positions": {
            "open_positions_count": len(positions),
            "max_open_positions": max_open_positions,
            "remaining_position_slots": current_remaining_position_slots,
            "items": positions,
            **position_health,
            "fast_monitor_status": fast_monitor.get("fast_monitor_status"),
            "fast_monitor_alive": fast_monitor.get("fast_monitor_alive"),
            "fast_monitor_heartbeat_age_seconds": fast_monitor.get("fast_monitor_heartbeat_age_seconds"),
            "fast_monitor_loop_interval_seconds": fast_monitor.get("fast_monitor_loop_interval_seconds"),
            "fast_monitor_last_check_at": fast_monitor.get("fast_monitor_last_check_at"),
            "monitor_blocking_new_entries": fast_monitor.get("monitor_blocking_new_entries"),
            "monitor_block_reason": fast_monitor.get("monitor_block_reason"),
            "open_position_symbols_monitored": fast_monitor.get("open_position_symbols_monitored"),
            "latest_sl_check_at": fast_monitor.get("latest_sl_check_at"),
            "latest_sl_check_status": fast_monitor.get("latest_sl_check_status"),
            "latest_sl_check_source": fast_monitor.get("latest_sl_check_source"),
            "ltp_fresh": fast_monitor.get("ltp_fresh"),
            "open_position_protection_status": fast_monitor.get("open_position_protection_status"),
            "stale_monitor_fail_safe_state": fast_monitor.get("stale_monitor_fail_safe_state"),
            "stale_monitor_fail_safe_action": fast_monitor.get("stale_monitor_fail_safe_action"),
            "stale_monitor_squareoff_selected": fast_monitor.get("stale_monitor_squareoff_selected"),
            "position_price_checks": fast_monitor.get("position_price_checks"),
        },
        "trades": {
            "paper_trades_today": trades_today,
            "paper_max_trades_per_day": cycle.get("paper_max_trades_per_day") if cycle.get("paper_max_trades_per_day") is not None else max_trades_per_day_for_mode(cfg),
            "current_session_orders_placed": cycle.get("current_session_orders_placed", 0),
            "latest_paper_order_id": current_latest_order_id,
            "stop_loss_enforced": current_exit.get("stop_loss_enforced"),
            "exit_trigger_price": current_exit.get("exit_trigger_price"),
            "exit_fill_price": current_exit.get("exit_fill_price"),
            "slippage_from_stop": current_exit.get("slippage_from_stop"),
            "max_expected_loss": current_exit.get("max_expected_loss"),
            "actual_loss": current_exit.get("actual_loss"),
            "slippage_breach": current_exit.get("slippage_breach"),
            "emergency_exit_triggered": current_exit.get("emergency_exit_triggered"),
            "latest_sl_check_at": current_exit.get("latest_sl_check_at"),
            "latest_sl_check_source": current_exit.get("latest_sl_check_source"),
            "latest_sl_check_status": current_exit.get("latest_sl_check_status"),
            "price_source_fresh": current_exit.get("price_source_fresh"),
            "ltp_fresh": current_exit.get("ltp_fresh"),
            "candle_fresh": current_exit.get("candle_fresh"),
            "ltp_timestamp": current_exit.get("ltp_timestamp"),
            "candle_timestamp": current_exit.get("candle_timestamp"),
            "expected_stop": current_exit.get("expected_stop"),
            "expected_target": current_exit.get("expected_target"),
            "actual_exit": current_exit.get("actual_exit"),
            "blocked_new_entries_due_to_sl_breach": bool(sl_breach.get("blocked")),
            "critical_breach": current_exit if sl_breach.get("blocked") and current_exit.get("confirmed_breach") else {},
            "historical_exit_protection": historical_exit,
        },
        "decision": decision,
        "candidate": {
            "symbol": candidate_symbol_for_display,
            "direction": None if (candidate_data_failure or not state_is_current) else score.get("direction") or cycle.get("selected_direction"),
            "entry_price": None if (candidate_data_failure or not state_is_current) else score.get("entry_price"),
            "stop_loss": None if (candidate_data_failure or not state_is_current) else score.get("stop_loss"),
            "target": None if (candidate_data_failure or not state_is_current) else score.get("target"),
            "confidence_score": (cycle.get("confidence_score") if cycle.get("confidence_score") is not None else score.get("confidence")) if state_is_current else None,
            "required_confidence_threshold": cycle.get("required_confidence_threshold"),
            "strategy": None if (candidate_data_failure or not state_is_current) else score.get("strategy") or score.get("strategy_id") or cycle.get("selected_strategy"),
            "primary_failed_condition": candidate_failed_condition or trade_data_blocker,
            "suppressed_missing_data_symbol": raw_candidate_symbol if candidate_data_failure else None,
            "historical_symbol": raw_candidate_symbol if not state_is_current else None,
        },
        "scanner": {
            "scanner_enabled": cycle.get("scanner_enabled") if cycle.get("scanner_enabled") is not None else scanner.get("scanner_enabled"),
            "universe_count": scanner.get("universe_count"),
            "discovery_scanned_count": scanner.get("discovery_scanned_count"),
            "discovery_complete": scanner.get("discovery_complete"),
            "final_30_count": scanner.get("final_30_count"),
            "final_30_source": scanner.get("final_30_source"),
            "final_30_health": scanner.get("final_30_health"),
            "final_30_symbols": scanner.get("final_30_symbols"),
            "final_30_lock_status": scanner.get("final_30_lock_status"),
            "progressive_lock_status": scanner.get("progressive_lock_status"),
            "current_tradable_universe_source": scanner.get("current_tradable_universe_source"),
            "final_30_lock_date": scanner.get("final_30_lock_date"),
            "state_trading_date": scanner.get("final_30_lock_date"),
            "source_mode": scanner.get("final30_source_mode"),
            "freshness_class": scanner.get("final30_freshness_class"),
            "current_vs_historical": scanner.get("final30_current_vs_historical"),
            "can_block_today": scanner.get("final30_can_block_today"),
            "can_greenlight_today": scanner.get("final30_can_greenlight_today"),
            "stale_reason": scanner.get("final30_stale_reason"),
            "data_updated_at": scanner.get("final30_data_updated_at"),
            "data_age_seconds": scanner.get("final30_data_age_seconds"),
            "stale_state_policy": "CURRENT_DAY_LOCK_REQUIRED_FOR_TRADE_READINESS",
            "full_universe_discovery_ran_this_cycle": scanner.get("full_universe_discovery_ran_this_cycle"),
            "runtime_scan_symbols_count": scanner.get("runtime_scan_symbols_count"),
            "discovery_progress_percent": scanner.get("discovery_progress_percent"),
            "discovery_health": scanner.get("discovery_health"),
            "candidate_pool_count": scanner.get("candidate_pool_count"),
            "current_live_fresh_ltp_count": scanner.get("current_live_fresh_ltp_count"),
            "locked_final30_symbol_count": scanner.get("final_30_count") if scanner.get("final_30_lock_status") == "LOCKED" else 0,
            "current_day_validated_symbol_count": adaptive.get("validated_symbol_count") or 0,
            "previous_day_seed_available": bool(scanner.get("final_30_lock_date") and scanner.get("final_30_lock_date") != today_ist),
            "fresh_ltp_count": scanner.get("fresh_ltp_count"),
            "missing_ltp_count": scanner.get("missing_ltp_count"),
            "stale_ltp_count": scanner.get("stale_ltp_count"),
            "broad_universe_stale_ltp_count": scanner.get("broad_universe_stale_ltp_count"),
            "fresh_candle_count": scanner.get("fresh_candle_count"),
            "final30_trade_data_status": final30_trade_data.get("final30_trade_data_status") if isinstance(final30_trade_data, dict) else None,
            "trade_data_ready_count": final30_trade_data.get("trade_data_ready_count") if isinstance(final30_trade_data, dict) else None,
            "min_trade_ready_final30": final30_trade_data.get("min_trade_ready_final30") if isinstance(final30_trade_data, dict) else None,
            "missing_candle_count": final30_trade_data.get("missing_candle_count") if isinstance(final30_trade_data, dict) else None,
            "stale_candle_count": final30_trade_data.get("stale_candle_count") if isinstance(final30_trade_data, dict) else None,
            "hydration_pending_count": final30_trade_data.get("hydration_pending_count") if isinstance(final30_trade_data, dict) else None,
            "replacement_required_count": final30_trade_data.get("replacement_required_count") if isinstance(final30_trade_data, dict) else None,
            "replacements_used_today": len(((final30_trade_data.get("hydration_attempt_status") or {}).get("replacements") or [])) if isinstance(final30_trade_data, dict) else None,
            "next_data_action": final30_trade_data.get("next_data_action") if isinstance(final30_trade_data, dict) else None,
            "market_data_router": router_summary,
            "router_status": router_summary.get("data_router_status") if isinstance(router_summary, dict) else None,
            "router_next_action": router_summary.get("next_action") if isinstance(router_summary, dict) else None,
            "router_ready_for_entry_count": router_summary.get("ready_for_entry_count") if isinstance(router_summary, dict) else None,
            "router_ready_for_exit_monitor_count": router_summary.get("ready_for_exit_monitor_count") if isinstance(router_summary, dict) else None,
            "router_provider_disagreement_count": router_summary.get("provider_disagreement_count") if isinstance(router_summary, dict) else None,
            "router_selected_ltp_sources": router_summary.get("selected_ltp_sources") if isinstance(router_summary, dict) else None,
            "router_selected_candle_sources": router_summary.get("selected_candle_sources") if isinstance(router_summary, dict) else None,
            "router_provider_reliability_status": router_scorecard.get("provider_reliability_status"),
            "router_provider_demoted_reason": router_scorecard.get("provider_demoted_reason"),
            "router_backup_used_count": router_scorecard.get("backup_used_count"),
            "provider_intelligence_status": router_intelligence.get("provider_intelligence_status"),
            "provider_intelligence_selected_ltp": router_intelligence.get("selected_ltp_provider"),
            "provider_intelligence_selected_candle": router_intelligence.get("selected_candle_provider"),
            "provider_intelligence_selected_monitor": router_intelligence.get("selected_monitor_provider"),
            "provider_intelligence_degraded_reason": router_intelligence.get("provider_degraded_reason"),
            "provider_intelligence_backup_available": router_intelligence.get("backup_provider_available"),
            "provider_intelligence_backup_used": router_intelligence.get("backup_provider_used"),
            "provider_intelligence_enough_evidence": router_intelligence.get("enough_evidence"),
            "provider_intelligence_action": router_intelligence.get("recommended_operator_action"),
            "provider_intelligence_recommendation_basis": router_intelligence.get("recommendation_basis"),
            "provider_intelligence_operational_availability": router_intelligence.get("operational_availability"),
            "provider_intelligence_low_score_historical_only": router_intelligence.get("low_score_is_historical_only"),
            "provider_intelligence_usable_as_backup_now": router_intelligence.get("usable_as_backup_now"),
            "provider_intelligence_usable_for_router_now": router_intelligence.get("usable_for_router_now"),
            "provider_intelligence_current_active_incidents": router_intelligence.get("current_active_incidents"),
            "final30_trade_data_blocker": trade_data_blocker,
            "final30_trade_data_bad_symbols": final30_trade_data.get("bad_symbols") if isinstance(final30_trade_data, dict) else [],
            "missing_security_id_symbols": final30_trade_data.get("missing_security_id_symbols") if isinstance(final30_trade_data, dict) else [],
            "security_id_lookup_mode": final30_trade_data.get("security_id_lookup_mode") if isinstance(final30_trade_data, dict) else None,
            "warnings": final30_trade_data.get("warnings") if isinstance(final30_trade_data, dict) else [],
            "next_discovery_action": scanner.get("next_discovery_action"),
            "scanner_scanned_count": cycle.get("scanner_scanned_count") if cycle.get("scanner_scanned_count") is not None else scanner.get("scanned_count"),
            "selected_candidates_count": cycle.get("scanner_selected_candidates_count") if cycle.get("scanner_selected_candidates_count") is not None else scanner.get("selected_candidates_count"),
            "scanner_selected_candidates": [row["symbol"] for row in normalize_candidates(cycle.get("scanner_selected_candidates") or scanner.get("selected_candidates") or [])],
            "top_rejection_reasons": top_rejection_reasons,
            "provider_status": provider_status,
            "provider_status_context": scanner.get("provider_status_context") or ("MARKET_OPEN_TRADING" if market_open_for_reporting else "SESSION_CLOSED_SNAPSHOT"),
            "provider_blocking_readiness": bool(market_open_for_reporting and not provider_usable_for_validation(provider_ready.get("provider_readiness_state")) and not cycle_entry_ready),
            "provider_readiness_state": provider_ready.get("provider_readiness_state"),
            "non_blocking_warnings": scanner.get("non_blocking_warnings") or [],
            "provider_cooldown_active": provider_ready.get("cooldown_active"),
            "provider_next_retry_time": provider_ready.get("next_retry_time"),
            "dhan_budget_status": scanner.get("dhan_budget_status"),
            "next_allowed_request_time": scanner.get("next_allowed_request_time"),
            "data_timestamp": data_timestamp,
        },
        "adaptive_universe": adaptive,
        **adaptive,
        "learning": {
            "learning_enabled": True,
            "active_cooldowns": learning_summary.get("active_cooldowns"),
            "active_lockouts": learning_summary.get("active_lockouts"),
            "expired_learning_state_count": learning_summary.get("expired_learning_state_count"),
            "persistent_learning_memory_count": learning_summary.get("persistent_learning_memory_count"),
            "can_block_today_count": learning_summary.get("can_block_today_count"),
            "learning_scope_contract": learning_summary.get("scope_contract"),
            "cooldowns": learning_summary.get("cooldowns"),
            "lockouts": learning_summary.get("lockouts"),
            "learning_rules_applied_this_cycle": 0,
            "learning_skips_this_cycle": 0,
            "latest_learning_summary": learning_rec.get("final_recommendation") or "INSUFFICIENT_DATA",
            "strategy_lab_new_hypotheses": len(hypotheses.get("hypotheses", []) or []),
            "pending_review_count": len(learning_rec.get("manual_review_required") or []),
            "broadcast_status": learning_broadcast.get("broadcast_status"),
        },
        "safety": {
            "trading_mode": flags.get("trading_mode") or str(getattr(cfg, "trading_mode", "")).upper(),
            "live_not_allowed": live_not_allowed,
            "live_order_enabled": bool(flags.get("live_order_enabled", getattr(cfg, "dhan_live_order_enabled", False))),
            "allow_live_trading": bool(flags.get("allow_live_trading", getattr(cfg, "allow_live_trading", False))),
            "paper_auto_approval": auto_policy.get("paper_auto_approval"),
            "paper_auto_approval_policy": auto_policy.get("paper_auto_approval_policy"),
            "paper_auto_approval_blocker": auto_policy.get("paper_auto_approval_blocker"),
            "auto_approval_can_run_now": auto_policy.get("auto_approval_can_run_now"),
            "real_broker_order_path_called": state.get("real_broker_order_path_called") if state.get("real_broker_order_path_called") is not None else cycle.get("real_broker_order_path_called", False),
            "credentials_printed": False,
            "state_file_health": state_health.get("state_file_health"),
        },
        "runtime": {
            "market_open": market_open_for_reporting,
            "tmux_session": "active" if tmux_active else "inactive",
            "tmux_session_name": SESSION_NAME,
            "legacy_tmux_sessions": legacy_tmux_session_names(),
            "duplicate_session_blocked": duplicate.get("duplicate_session_blocked"),
            "market_open_supervisor_active": market_open_supervisor_active(),
            "market_open_supervisor_phase": supervisor.get("phase"),
            "market_open_supervisor_status": supervisor.get("status"),
            "next_safe_command": _next_safe_command_for_watch(
                ready=ready_for_manual_paper,
                tmux_active=tmux_active,
                duplicate_blocked=bool(duplicate.get("duplicate_session_blocked")),
            ),
            "data_age_seconds": data_age,
            "cycle_age_seconds": cycle_age,
            "state_trading_date": state_contract.get("state_trading_date"),
            "state_age_seconds": state_contract.get("state_age_seconds"),
            "source_mode": paper_session_evidence["paper_session_source_mode"],
            "freshness_class": paper_session_evidence["paper_session_freshness_class"],
            "current_vs_historical": paper_session_evidence["paper_session_current_vs_historical"],
            "can_block_today": bool(state_contract.get("can_block_today") and tmux_active),
            "can_greenlight_today": False,
            "stale_reason": paper_session_evidence["paper_session_stale_reason"],
            **paper_session_evidence,
            "stale_state_policy": "PROCESS_EVIDENCE_REQUIRED_FOR_ACTIVE_SESSION",
            "warnings": sanitize_warnings(warnings, final30_ready=canonical_entry_ready),
            "paper_lifecycle_status": lifecycle.get("lifecycle_status"),
            "paper_lifecycle_blockers": lifecycle.get("blockers") or [],
            "paper_lifecycle_warnings": lifecycle.get("warnings") or [],
            "paper_lifecycle_next_safe_action": lifecycle.get("next_safe_action"),
            "paper_lifecycle_latest_order_state": lifecycle.get("latest_order_state"),
            "paper_lifecycle_auto_approval_state": lifecycle.get("paper_auto_approval_state"),
            "eod_squareoff_enabled": cycle.get("eod_squareoff_enabled") if cycle.get("eod_squareoff_enabled") is not None else bool(getattr(cfg, "eod_force_close_paper_positions", True)),
            "no_new_entries_after": cycle.get("no_new_entries_after") or getattr(cfg, "nse_no_new_entries_after_ist", "15:10"),
            "force_exit_after": cycle.get("force_exit_after") or getattr(cfg, "nse_force_exit_after_ist", "15:20"),
            "eod_force_close_status": cycle.get("eod_force_close_status"),
            "eod_closed_positions_count": cycle.get("eod_closed_positions_count", 0),
            "state_file_health": state_health.get("state_file_health"),
            "state_file_blockers": [
                name
                for name, row in (state_health.get("files") or {}).items()
                if isinstance(row, dict) and row.get("status") == "CORRUPT_BLOCK_TRADING"
            ],
        },
        "paper_entry_allowed": paper_entry_gate.get("paper_entry_allowed"),
        "paper_entry_allowed_safe": paper_entry_gate.get("safe"),
        "paper_entry_allowed_blockers": paper_entry_gate.get("blockers"),
        "paper_entry_gate_report": paper_entry_gate,
        "previous_session_risk": previous_risk,
        "stale_open_positions": stale_open,
        "auto_healer": watch_auto_healer,
    }
    runtime = snapshot["runtime"]
    if "AUTO_APPROVAL_WITHOUT_SESSION" in (runtime.get("paper_lifecycle_blockers") or []):
        runtime["next_safe_command"] = STALE_AUTO_APPROVAL_NEUTRALIZER_COMMAND
    _normalize_market_open_supervisor_display(
        runtime,
        market_open=market_open_for_reporting,
        session_running_or_ready=bool(tmux_active or ready_for_manual_paper),
    )
    conflicts = runtime_conflicts()
    runtime["runtime_ownership"] = conflicts.get("ownership_model")
    runtime["legacy_processes"] = conflicts.get("legacy_processes_found")
    raw_day_state = (snapshot.get("auto_healer") or {}).get("day_state") if isinstance(snapshot.get("auto_healer"), dict) else None
    contradiction_day_state = None if len(positions) == 0 and str(raw_day_state or "").upper() in {"POSITION_OPEN", "PAPER_ORDER_READY"} else raw_day_state
    runtime["day_state_raw"] = raw_day_state
    runtime["day_state_for_contradictions"] = contradiction_day_state or "NO_OPEN_POSITIONS"
    runtime["runtime_contradictions"] = runtime_contradictions(
        {
            "session": {
                "legacy_sessions_detected": runtime.get("legacy_tmux_sessions"),
                "duplicate_sessions_detected": runtime.get("duplicate_session_blocked"),
                "canonical_paper_session_active": tmux_active,
                "paper_session_status": state.get("status"),
            },
            "open_positions_count": snapshot["positions"].get("open_positions_count"),
            "day_state": contradiction_day_state,
        }
    )
    runtime["runtime_contradictions"] = sanitize_runtime_contradictions(
        runtime["runtime_contradictions"],
        final30_ready=canonical_entry_ready,
    )
    runtime["runtime_consistency"] = "YELLOW_CONTRADICTION" if runtime["runtime_contradictions"] else "OK"
    if not runtime["runtime_contradictions"]:
        _normalize_auto_healer_for_ready_watch(snapshot, ready=ready_for_manual_paper, tmux_active=tmux_active)
    _normalize_closed_session_snapshot(snapshot, market_open=market_open_for_reporting)
    snapshot = finalize_final30_ready_snapshot(snapshot, provider_ready)
    inject_canonical_truth(snapshot)
    try:
        snapshot["startup_coordinator"] = _startup_coordinator_for_watch(snapshot)
    except Exception as exc:
        snapshot["startup_coordinator"] = {
            "available": False,
            "state": "UNKNOWN",
            "primary_blocker": "STARTUP_COORDINATOR_UNAVAILABLE",
            "next_action": "CHECK_RUNTIME_INTEGRATION",
            "repair_action": "OPERATOR_REVIEW_REQUIRED",
            "error": str(exc),
        }
    try:
        summary = _integration_summary_for_watch(snapshot)
        snapshot["runtime_integration"] = summary
    except Exception:
        snapshot["runtime_integration"] = fallback_integration_summary()
    _apply_integration_operator_truth(snapshot)
    return snapshot

def _fmt(value: Any) -> str:
    if value is None:
        return "-"
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def _line(label: str, value: Any) -> str:
    return f"{label}: {_fmt(value)}"


def _source_map_text(value: Any, *, limit: int = 30) -> str:
    if not isinstance(value, dict):
        return _fmt(value)
    rows = [f"{key}={value[key]}" for key in list(value.keys())[:limit]]
    return ", ".join(rows) if rows else "-"


def _monitor_text(value: Any) -> str:
    """Render operator text without allowing secret-shaped values through."""
    text = _fmt(value)
    text = re.sub(r"(?i)\b(bearer)\s+\S+", r"\1 [REDACTED]", text)
    text = re.sub(
        r"(?i)\b(dhan[_ -]?(?:access[_ -]?)?token|client[_ -]?id|authorization|auth[_ -]?header)\b\s*[:=]\s*[^,;\s]+",
        r"\1=[REDACTED]",
        text,
    )
    return text


def _monitor_mark(healthy: bool, *, warning: bool = False) -> str:
    if healthy:
        return "✅"
    return "⚠️" if warning else "❌"


def _position_age(position: dict[str, Any]) -> str:
    seconds = _age_seconds(
        position.get("opened_at")
        or position.get("created_at")
        or position.get("entry_time")
        or position.get("timestamp")
    )
    if seconds is None:
        return "-"
    if seconds < 60:
        return f"{seconds}s"
    if seconds < 3600:
        return f"{seconds // 60}m"
    return f"{seconds // 3600}h {(seconds % 3600) // 60}m"


def _human_next_safe_command(command: Any, *, lifecycle_closed: bool) -> str:
    return _monitor_text(canonical_next_action(command, session_closed=lifecycle_closed))


def format_live_monitor(snapshot: dict[str, Any], *, verbose: bool = False) -> str:
    """Render the compact PAPER operator view from an existing watch snapshot."""
    current = snapshot.get("current") if isinstance(snapshot.get("current"), dict) else {}
    positions = snapshot.get("positions") if isinstance(snapshot.get("positions"), dict) else {}
    trades = snapshot.get("trades") if isinstance(snapshot.get("trades"), dict) else {}
    candidate = snapshot.get("candidate") if isinstance(snapshot.get("candidate"), dict) else {}
    scanner = snapshot.get("scanner") if isinstance(snapshot.get("scanner"), dict) else {}
    safety = snapshot.get("safety") if isinstance(snapshot.get("safety"), dict) else {}
    runtime = snapshot.get("runtime") if isinstance(snapshot.get("runtime"), dict) else {}
    healer = snapshot.get("auto_healer") if isinstance(snapshot.get("auto_healer"), dict) else {}
    gate = snapshot.get("paper_entry_gate_report") if isinstance(snapshot.get("paper_entry_gate_report"), dict) else {}

    gate_safe = snapshot.get("paper_entry_allowed_safe") is True
    gate_blockers = snapshot.get("paper_entry_allowed_blockers") or gate.get("blockers") or []
    contradictions: list[Any] = []
    for source in (runtime.get("runtime_contradictions"), gate.get("runtime_contradictions")):
        contradictions.extend(source if isinstance(source, list) else ([source] if source else []))
    contradictions = list(dict.fromkeys(str(item) for item in contradictions if item))
    contradiction_blockers, contradiction_warnings = partition_runtime_contradictions(contradictions)
    blocking: list[Any] = list(gate_blockers if isinstance(gate_blockers, list) else [gate_blockers])
    if scanner.get("provider_blocking_readiness"):
        blocking.append(scanner.get("provider_readiness_state") or "PROVIDER_NOT_READY")
    if scanner.get("final30_trade_data_blocker"):
        blocking.append(scanner.get("final30_trade_data_blocker"))
    if runtime.get("duplicate_session_blocked"):
        blocking.append("DUPLICATE_PAPER_SESSION")
    runtime_lifecycle_blockers = runtime.get("paper_lifecycle_blockers") or []
    blocking.extend(runtime_lifecycle_blockers if isinstance(runtime_lifecycle_blockers, list) else [runtime_lifecycle_blockers])
    if trades.get("blocked_new_entries_due_to_sl_breach"):
        blocking.append("STOP_LOSS_BREACH")
    healer_blockers = healer.get("current_blockers") or []
    blocking.extend(healer_blockers if isinstance(healer_blockers, list) else [healer_blockers])
    blocking.extend(contradiction_blockers)

    non_blocking: list[Any] = []
    for source in (runtime.get("warnings"), scanner.get("non_blocking_warnings")):
        non_blocking.extend(source if isinstance(source, list) else ([source] if source else []))
    non_blocking.extend(contradiction_warnings)
    non_blocking = list(dict.fromkeys(_monitor_text(item) for item in non_blocking if item))

    timestamp = _parse_dt(current.get("timestamp")) or datetime.now(timezone.utc)
    ist_time = timestamp.astimezone(IST).strftime("%H:%M:%S IST")
    mode = str(safety.get("trading_mode") or "-").upper()
    session_running = str(runtime.get("tmux_session") or "").lower() == "active"
    approval = str(safety.get("paper_auto_approval") or "-").upper()
    approval_on = approval in {"ON", "ACTIVE", "APPROVED", "ENABLED"}
    lifecycle_closed = runtime.get("session_closed_clean") is True
    closed_provider_warning = "CONTRADICTION_FINAL30_LOCKED_WITHOUT_PROVIDER:WARNING:"
    closed_provider_notes = {"PROVIDER_WARMING_UP_AFTER_SESSION_CLOSED"}
    closed_provider_info = False
    displayed_contradictions = contradictions
    if lifecycle_closed:
        blocking = [
            item for item in blocking
            if str(item).split(":", 1)[0] not in {"SESSION_CLOSED", "OUTSIDE_SESSION"}
        ]
        closed_provider_info = any(
            item.startswith(closed_provider_warning) or item in closed_provider_notes
            for item in non_blocking
        )
        non_blocking = [
            item for item in non_blocking
            if not item.startswith(closed_provider_warning) and item not in closed_provider_notes
        ]
        displayed_contradictions = [
            item for item in contradictions
            if not item.startswith(closed_provider_warning)
        ]
    if approval == "SUSPENDED_CLOSED_SESSION":
        approval_display = "SUSPENDED"
    elif approval == "STOPPED_SESSION_INACTIVE":
        approval_display = "OFF"
    elif approval == "AUTO_APPROVAL_WITHOUT_SESSION_BLOCKER":
        approval_display = "BLOCKED"
    elif approval == "AUTO_APPROVAL_STALE_DIAGNOSTIC":
        approval_display = "STALE"
    elif approval in {"STOPPED", "OFF", "DISABLED"}:
        approval_display = "OFF"
    else:
        approval_display = "ON" if approval_on else approval
    live_blocked = bool(safety.get("live_not_allowed")) and not bool(safety.get("live_order_enabled")) and not bool(safety.get("allow_live_trading"))
    broker_safe = safety.get("real_broker_order_path_called") is False
    secrets_safe = safety.get("credentials_printed") is False
    if not live_blocked:
        blocking.append("LIVE_SAFETY_FLAGS_UNSAFE")
    if not broker_safe:
        blocking.append("REAL_BROKER_ORDER_PATH_CALLED")
    if not secrets_safe:
        blocking.append("CREDENTIAL_OUTPUT_DETECTED")
    blocking = list(dict.fromkeys(_monitor_text(item) for item in blocking if item))
    entry_open = gate_safe and not blocking and not lifecycle_closed
    final30_locked = str(scanner.get("final_30_lock_status") or "").upper() == "LOCKED"
    provider_ready = not bool(scanner.get("provider_blocking_readiness")) and str(scanner.get("provider_readiness_state") or "").upper() in {
        "CORE_DATA_READY", "FINAL30_READY", "READY", "TRADING_READY"
    }
    provider_mark = "⚪" if lifecycle_closed else _monitor_mark(provider_ready)

    lines = ["─" * 40, "NSE PAPER LIVE MONITOR"]
    if not entry_open and not lifecycle_closed:
        blocker = blocking[0] if blocking else "PAPER_ENTRY_GATE_BLOCKED"
        lines.append(f"ENTRY BLOCKED ❌: {blocker}")
    lines.extend(
        [
            f"Time: {ist_time} | Cycle: {_monitor_text(current.get('latest_cycle'))} | Mode: {mode}",
            f"Session: {'RUNNING' if session_running else 'STOPPED'} | Approval: {approval_display} | Entry Gate: {'CLOSED' if lifecycle_closed else ('OPEN' if entry_open else 'BLOCKED')}",
            f"Runtime state: date {_monitor_text(runtime.get('state_trading_date'))} | age {_monitor_text(runtime.get('state_age_seconds'))}s | mode {_monitor_text(runtime.get('source_mode'))} | freshness {_monitor_text(runtime.get('freshness_class'))}",
            f"Lifecycle: {_monitor_text(runtime.get('paper_lifecycle_status'))} | Order state: {_monitor_text(runtime.get('paper_lifecycle_latest_order_state'))}",
            "",
            "SAFETY",
            f"Live: {'BLOCKED' if live_blocked else 'UNSAFE'} {_monitor_mark(live_blocked)} | Real broker: {'NOT CALLED' if broker_safe else 'CALLED'} {_monitor_mark(broker_safe)} | Secrets: {'SAFE' if secrets_safe else 'EXPOSED'} {_monitor_mark(secrets_safe)}",
            "",
            "MARKET DATA",
            f"Provider: {_monitor_text(scanner.get('provider_readiness_state'))} {provider_mark}",
            f"Router: {_monitor_text(scanner.get('router_status'))} | Entry ready: {_monitor_text(scanner.get('router_ready_for_entry_count'))}/{_monitor_text(scanner.get('final_30_count'))} | Exit ready: {_monitor_text(scanner.get('router_ready_for_exit_monitor_count'))}/{_monitor_text(scanner.get('final_30_count'))}",
            f"Router sources: LTP {_monitor_text(_source_map_text(scanner.get('router_selected_ltp_sources')))} | Candles {_monitor_text(_source_map_text(scanner.get('router_selected_candle_sources')))} | Disagreements {_monitor_text(scanner.get('router_provider_disagreement_count'))}",
            f"Router reliability: {_monitor_text(scanner.get('router_provider_reliability_status'))} | Demotion: {_monitor_text(scanner.get('router_provider_demoted_reason'))} | Backup used: {_monitor_text(scanner.get('router_backup_used_count'))}",
            f"Provider intelligence: {_monitor_text(scanner.get('provider_intelligence_status'))} | LTP {_monitor_text(scanner.get('provider_intelligence_selected_ltp'))} | Candles {_monitor_text(scanner.get('provider_intelligence_selected_candle'))} | Action {_monitor_text(scanner.get('provider_intelligence_action'))}",
            f"LTP: {_monitor_text(scanner.get('fresh_ltp_count'))}/{_monitor_text(scanner.get('final_30_count'))} | Candles: {_monitor_text(scanner.get('fresh_candle_count'))}/{_monitor_text(scanner.get('final_30_count'))}",
            f"Trade Data: {_monitor_text(scanner.get('final30_trade_data_status'))} | Ready: {_monitor_text(scanner.get('trade_data_ready_count'))}/{_monitor_text(scanner.get('final_30_count'))}",
            f"Final30 state: date {_monitor_text(scanner.get('state_trading_date'))} | mode {_monitor_text(scanner.get('source_mode'))} | freshness {_monitor_text(scanner.get('freshness_class'))} | stale {_monitor_text(scanner.get('stale_reason'))}",
            f"Hydration: pending {_monitor_text(scanner.get('hydration_pending_count'))} | replacement required {_monitor_text(scanner.get('replacement_required_count'))} | used {_monitor_text(scanner.get('replacements_used_today'))}",
            f"Next data action: {_monitor_text(scanner.get('next_data_action'))}",
            f"Final30: {_monitor_text(scanner.get('final_30_lock_status'))} {_monitor_mark(final30_locked)} | Count: {_monitor_text(scanner.get('final_30_count'))}",
            f"Runtime Scan: {_monitor_text(scanner.get('runtime_scan_symbols_count'))} symbols",
        ]
    )
    symbols = scanner.get("final_30_symbols") or []
    if symbols and isinstance(symbols, list):
        shown = symbols if verbose else symbols[:5]
        suffix = "" if verbose or len(symbols) <= 5 else f" … (+{len(symbols) - 5})"
        lines.append(f"Symbols: {', '.join(_monitor_text(symbol) for symbol in shown)}{suffix}")

    lines.extend(
        [
            "",
            "CURRENT DECISION",
            f"Decision: {_monitor_text(current.get('final_decision'))}",
            f"Reason: {_monitor_text('SESSION_CLOSED' if lifecycle_closed else current.get('reason'))}",
            f"Best: {_monitor_text(candidate.get('symbol'))} @ {_monitor_text(candidate.get('entry_price'))}",
            f"Confidence: {_monitor_text(candidate.get('confidence_score'))} / {_monitor_text(candidate.get('required_confidence_threshold'))}",
            "",
            "POSITIONS",
            f"Open: {_monitor_text(positions.get('open_positions_count'))} / {_monitor_text(positions.get('max_open_positions'))} | Trades today: {_monitor_text(trades.get('paper_trades_today'))} / {_monitor_text(trades.get('paper_max_trades_per_day'))}",
        ]
    )
    for position in positions.get("items") or []:
        if not isinstance(position, dict):
            continue
        ltp = position.get("ltp") if position.get("ltp") is not None else position.get("current_price")
        pnl = position.get("pnl") if position.get("pnl") is not None else position.get("unrealized_pnl")
        lines.append(
            f"- {_monitor_text(position.get('symbol'))}: Qty {_monitor_text(position.get('quantity'))} | Entry {_monitor_text(position.get('entry_price'))} | "
            f"LTP {_monitor_text(ltp)} | P/L {_monitor_text(pnl)} | SL {_monitor_text(position.get('stop_loss'))} | "
            f"Target {_monitor_text(position.get('target'))} | Age {_position_age(position)}"
        )
    sl_ok = not bool(positions.get("monitor_blocking_new_entries")) and not bool(trades.get("blocked_new_entries_due_to_sl_breach"))
    eod_on = runtime.get("eod_squareoff_enabled") is True
    lines.append(f"SL monitor: {'OK' if sl_ok else 'BLOCKED'} {_monitor_mark(sl_ok)} | EOD squareoff: {'ON' if eod_on else 'OFF'} {_monitor_mark(eod_on, warning=True)}")

    lines.extend(["", "WARNINGS"])
    warning_rows = [("❌", item) for item in blocking] + [("⚠️", item) for item in non_blocking]
    if warning_rows:
        limit = len(warning_rows) if verbose else 3
        lines.extend(f"- {mark} {item}" for mark, item in warning_rows[:limit])
        if not verbose and len(warning_rows) > limit:
            lines.append(f"- … {len(warning_rows) - limit} more (use --verbose)")
    else:
        lines.append("- None ✅")
    lines.append(f"Runtime contradictions: {len(displayed_contradictions)}")
    if closed_provider_info:
        lines.extend(["", "INFO", "- Final30 remains locked; live provider data is not required because session is closed."])
    next_safe_command = snapshot.get("canonical_next_safe_action") or _human_next_safe_command(
        runtime.get("next_safe_command"),
        lifecycle_closed=lifecycle_closed,
    )
    if "AUTO_APPROVAL_WITHOUT_SESSION" in blocking or approval == "AUTO_APPROVAL_WITHOUT_SESSION_BLOCKER":
        next_safe_command = STALE_AUTO_APPROVAL_NEUTRALIZER_COMMAND
    integration = snapshot.get("runtime_integration") or {}
    if integration:
        integration_status = str(integration.get("final_status") or "UNKNOWN")
        pe = str(integration.get("paper_entry_allowed") or False).lower()
        blocker = str(integration.get("primary_blocker") or "NONE")
        next_safe = str(integration.get("next_safe_action") or "-")
        lines.append(f"INTEGRATION: {integration_status} (pe={pe}) primary_blocker={blocker} next={next_safe}")
        lifecycle = integration.get("paper_execution_lifecycle") or {}
        if lifecycle:
            lines.append(
                "PAPER_EXECUTION_LIFECYCLE: "
                f"{lifecycle.get('lifecycle_status') or 'UNKNOWN'} "
                f"OPEN_POSITIONS: {lifecycle.get('open_positions_count', 0)} "
                f"FAST_MONITOR: {lifecycle.get('fast_monitor_status') or 'UNKNOWN'} "
                f"EXIT_ATTENTION_REQUIRED: {str(bool(lifecycle.get('paper_exit_attention_required'))).lower()} "
                f"NEXT_SAFE_ACTION: {lifecycle.get('next_safe_action') or '-'}"
            )
    coordinator = snapshot.get("startup_coordinator") if isinstance(snapshot.get("startup_coordinator"), dict) else {}
    if coordinator:
        lines.append(
            "STARTUP_COORDINATOR: "
            f"{coordinator.get('state') or 'UNKNOWN'} "
            f"repair={coordinator.get('repair_action') or '-'} "
            f"primary_blocker={coordinator.get('primary_blocker') or 'NONE'} "
            f"next={coordinator.get('next_action') or '-'}"
        )
    lines.extend(["", f"NEXT_ACTION: {next_safe_command}", "─" * 40])
    return "\n".join(lines)


def format_dashboard(snapshot: dict[str, Any]) -> str:
    current = snapshot["current"]
    positions = snapshot["positions"]
    trades = snapshot["trades"]
    candidate = snapshot["candidate"]
    scanner = snapshot["scanner"]
    adaptive = snapshot.get("adaptive_universe") if isinstance(snapshot.get("adaptive_universe"), dict) else snapshot
    learning = snapshot.get("learning", {})
    safety = snapshot["safety"]
    runtime = snapshot["runtime"]
    previous = snapshot.get("previous_session_risk") if isinstance(snapshot.get("previous_session_risk"), dict) else {}
    stale_open = snapshot.get("stale_open_positions") if isinstance(snapshot.get("stale_open_positions"), dict) else {}
    healer = snapshot.get("auto_healer") if isinstance(snapshot.get("auto_healer"), dict) else {}
    historical_exit = trades.get("historical_exit_protection") if isinstance(trades.get("historical_exit_protection"), dict) else {}
    selected = scanner.get("scanner_selected_candidates") or []
    selected_text = ", ".join(str(s) for s in selected[:30]) if isinstance(selected, list) else _fmt(selected)
    top_rejections = scanner.get("top_rejection_reasons") or {}
    if isinstance(top_rejections, dict):
        rejection_text = ", ".join(f"{k}={v}" for k, v in top_rejections.items()) or "-"
    else:
        rejection_text = _fmt(top_rejections)

    lines: list[str] = []
    lines.append("CURRENT STATUS")
    lines.append(_line("timestamp", current.get("timestamp")))
    lines.append(_line("last_updated", current.get("last_updated")))
    lines.append(_line("latest_cycle", current.get("latest_cycle")))
    lines.append(_line("current_status", current.get("current_status")))
    lines.append(_line("market_open_supervisor_active", runtime.get("market_open_supervisor_active")))
    lines.append(_line("market_open_supervisor_phase", runtime.get("market_open_supervisor_phase")))
    lines.append(_line("market_open_supervisor_status", runtime.get("market_open_supervisor_status")))
    lines.append(_line("session_closed_clean", runtime.get("session_closed_clean")))
    lines.append(_line("NEXT_ACTION", snapshot.get("canonical_next_safe_action") or canonical_next_action(
        runtime.get("next_safe_command"),
        session_closed=runtime.get("session_closed_clean") is True,
    )))
    lines.append(_line("canonical_verdict", snapshot.get("canonical_verdict")))
    lines.append(_line("canonical_paper_entry_allowed", snapshot.get("canonical_paper_entry_allowed")))
    lines.append(_line("canonical_blockers", "; ".join(snapshot.get("canonical_blockers") or []) if isinstance(snapshot.get("canonical_blockers"), list) else snapshot.get("canonical_blockers")))
    lines.append(_line("canonical_next_safe_action", snapshot.get("canonical_next_safe_action")))
    lines.append(_line("RUNTIME_TRUTH_SOURCE", snapshot.get("RUNTIME_TRUTH_SOURCE")))
    lines.append(_line("state_trading_date", runtime.get("state_trading_date")))
    lines.append(_line("state_age_seconds", runtime.get("state_age_seconds")))
    lines.append(_line("source_mode", runtime.get("source_mode")))
    lines.append(_line("freshness_class", runtime.get("freshness_class")))
    lines.append(_line("current_vs_historical", runtime.get("current_vs_historical")))
    lines.append(_line("stale_state_policy", runtime.get("stale_state_policy")))
    lines.append(_line("stale_reason", runtime.get("stale_reason")))
    lines.append(_line("legacy_tmux_sessions", runtime.get("legacy_tmux_sessions")))
    lines.append(_line("legacy_processes", runtime.get("legacy_processes")))
    lines.append(_line("runtime_consistency", runtime.get("runtime_consistency")))
    lines.append(_line("runtime_contradictions", runtime.get("runtime_contradictions")))
    lines.append("")
    lines.append("AUTO-HEALER")
    lines.append(_line("auto_healer_status", healer.get("auto_healer_status")))
    lines.append(_line("health_classification", healer.get("health_classification")))
    lines.append(_line("day_state", healer.get("day_state")))
    lines.append(_line("last_heal_action", healer.get("last_heal_action")))
    lines.append(_line("last_heal_result", healer.get("last_heal_result")))
    lines.append(_line("current_blockers", "; ".join(healer.get("current_blockers") or []) if isinstance(healer.get("current_blockers"), list) else healer.get("current_blockers")))
    lines.append(_line("final30_data_classification", healer.get("final30_data_classification")))
    lines.append(_line("next_data_action", healer.get("next_data_action")))
    lines.append(_line("next_retry_time", healer.get("next_retry_time")))
    lines.append(_line("escalation_required", healer.get("escalation_required")))
    lines.append(_line("last_report_path", healer.get("last_report_path")))
    lines.append(_line("supervisor_active", healer.get("supervisor_active")))
    lines.append(_line("market_open_supervisor_active", healer.get("market_open_supervisor_active")))
    lines.append(_line("self_healing_playbooks_available", healer.get("self_healing_playbooks_available")))
    lines.append(_line("playbooks_attempted_today", healer.get("playbooks_attempted_today")))
    lines.append(_line("playbooks_success_count", healer.get("playbooks_success_count")))
    lines.append(_line("playbooks_failure_count", healer.get("playbooks_failure_count")))
    lines.append(_line("final_decision", current.get("final_decision")))
    lines.append(_line("reason", current.get("reason")))
    if runtime.get("warnings"):
        lines.append(_line("warnings", "; ".join(runtime["warnings"])))
    lines.append("")
    lines.append("FINAL 30 LOCK")
    lock_symbols = scanner.get("final_30_symbols") or []
    lock_symbols_text = ", ".join(str(s) for s in lock_symbols[:30]) if isinstance(lock_symbols, list) else _fmt(lock_symbols)
    lines.append(_line("date", scanner.get("final_30_lock_date")))
    lines.append(_line("status", scanner.get("final_30_lock_status")))
    lines.append(_line("source_mode", scanner.get("source_mode")))
    lines.append(_line("freshness_class", scanner.get("freshness_class")))
    lines.append(_line("current_vs_historical", scanner.get("current_vs_historical")))
    lines.append(_line("can_block_today", scanner.get("can_block_today")))
    lines.append(_line("can_greenlight_today", scanner.get("can_greenlight_today")))
    lines.append(_line("stale_reason", scanner.get("stale_reason")))
    lines.append(_line("stale_state_policy", scanner.get("stale_state_policy")))
    lines.append(_line("source", scanner.get("final_30_source")))
    lines.append(_line("count", scanner.get("final_30_count")))
    lines.append(_line("trade_data_status", scanner.get("final30_trade_data_status")))
    lines.append(_line("trade_data_ready_count", scanner.get("trade_data_ready_count")))
    lines.append(_line("min_trade_ready_final30", scanner.get("min_trade_ready_final30")))
    lines.append(_line("missing_candle_count", scanner.get("missing_candle_count")))
    lines.append(_line("stale_candle_count", scanner.get("stale_candle_count")))
    lines.append(_line("hydration_pending_count", scanner.get("hydration_pending_count")))
    lines.append(_line("replacement_required_count", scanner.get("replacement_required_count")))
    lines.append(_line("replacements_used_today", scanner.get("replacements_used_today")))
    lines.append(_line("next_data_action", scanner.get("next_data_action")))
    lines.append(_line("router_status", scanner.get("router_status")))
    lines.append(_line("router_next_action", scanner.get("router_next_action")))
    lines.append(_line("router_ready_for_entry_count", scanner.get("router_ready_for_entry_count")))
    lines.append(_line("router_ready_for_exit_monitor_count", scanner.get("router_ready_for_exit_monitor_count")))
    lines.append(_line("router_provider_disagreement_count", scanner.get("router_provider_disagreement_count")))
    lines.append(_line("router_selected_ltp_sources", _source_map_text(scanner.get("router_selected_ltp_sources"))))
    lines.append(_line("router_selected_candle_sources", _source_map_text(scanner.get("router_selected_candle_sources"))))
    lines.append(_line("router_provider_reliability_status", scanner.get("router_provider_reliability_status")))
    lines.append(_line("router_provider_demoted_reason", scanner.get("router_provider_demoted_reason")))
    lines.append(_line("router_backup_used_count", scanner.get("router_backup_used_count")))
    lines.append(_line("provider_intelligence_status", scanner.get("provider_intelligence_status")))
    lines.append(_line("selected_ltp_provider", scanner.get("provider_intelligence_selected_ltp")))
    lines.append(_line("selected_candle_provider", scanner.get("provider_intelligence_selected_candle")))
    lines.append(_line("selected_monitor_provider", scanner.get("provider_intelligence_selected_monitor")))
    lines.append(_line("provider_degraded_reason", scanner.get("provider_intelligence_degraded_reason")))
    lines.append(_line("operational_availability", scanner.get("provider_intelligence_operational_availability")))
    lines.append(_line("low_score_is_historical_only", scanner.get("provider_intelligence_low_score_historical_only")))
    lines.append(_line("backup_provider_available", scanner.get("provider_intelligence_backup_available")))
    lines.append(_line("backup_provider_used", scanner.get("provider_intelligence_backup_used")))
    lines.append(_line("usable_as_backup_now", scanner.get("provider_intelligence_usable_as_backup_now")))
    lines.append(_line("usable_for_router_now", scanner.get("provider_intelligence_usable_for_router_now")))
    lines.append(_line("enough_evidence", scanner.get("provider_intelligence_enough_evidence")))
    lines.append(_line("recommended_operator_action", scanner.get("provider_intelligence_action")))
    lines.append(_line("recommendation_basis", scanner.get("provider_intelligence_recommendation_basis")))
    lines.append(_line("current_active_incidents", scanner.get("provider_intelligence_current_active_incidents")))
    lines.append(_line("trade_data_blocker", scanner.get("final30_trade_data_blocker")))
    bad_rows = scanner.get("final30_trade_data_bad_symbols") or []
    if isinstance(bad_rows, list) and bad_rows:
        lines.append(_line("bad_symbols", "; ".join(
            f"{row.get('symbol')}={row.get('reason') or row.get('hydration_status')}"
            for row in bad_rows[:30]
            if isinstance(row, dict)
        )))
    lines.append(_line("symbols", lock_symbols_text))
    lines.append(_line("full_universe_discovery_ran_this_cycle", scanner.get("full_universe_discovery_ran_this_cycle")))
    lines.append(_line("runtime_scan_symbols_count", scanner.get("runtime_scan_symbols_count")))
    lines.append(_line("reporting_mode", scanner.get("final_30_reporting_mode")))
    lines.append("")
    lines.append("OPEN POSITIONS")
    lines.append(f"open_positions: {_fmt(positions.get('open_positions_count'))} / {_fmt(positions.get('max_open_positions'))}")
    lines.append(_line("remaining_position_slots", positions.get("remaining_position_slots")))
    lines.append(_line("position_state_machine_health", positions.get("position_state_machine_health")))
    lines.append(_line("fast_monitor_status", positions.get("fast_monitor_status")))
    lines.append(_line("fast_monitor_alive", positions.get("fast_monitor_alive")))
    lines.append(_line("fast_monitor_heartbeat_age_seconds", positions.get("fast_monitor_heartbeat_age_seconds")))
    lines.append(_line("fast_monitor_loop_interval_seconds", positions.get("fast_monitor_loop_interval_seconds")))
    lines.append(_line("fast_monitor_last_check_at", positions.get("fast_monitor_last_check_at")))
    lines.append(_line("monitor_blocking_new_entries", positions.get("monitor_blocking_new_entries")))
    lines.append(_line("monitor_block_reason", positions.get("monitor_block_reason")))
    lines.append(_line("open_position_symbols_monitored", ", ".join(positions.get("open_position_symbols_monitored") or []) if isinstance(positions.get("open_position_symbols_monitored"), list) else positions.get("open_position_symbols_monitored")))
    lines.append(_line("latest_sl_check_at", positions.get("latest_sl_check_at")))
    lines.append(_line("latest_sl_check_status", positions.get("latest_sl_check_status")))
    lines.append(_line("latest_sl_check_source", positions.get("latest_sl_check_source")))
    lines.append(_line("ltp_fresh", positions.get("ltp_fresh")))
    lines.append(_line("open_position_protection_status", positions.get("open_position_protection_status")))
    lines.append(_line("stale_monitor_fail_safe_state", positions.get("stale_monitor_fail_safe_state")))
    lines.append(_line("stale_monitor_fail_safe_action", positions.get("stale_monitor_fail_safe_action")))
    lines.append(_line("stale_monitor_squareoff_selected", positions.get("stale_monitor_squareoff_selected")))
    lines.append(_line("duplicate_open_positions_detected", positions.get("duplicate_open_positions_detected")))
    lines.append(_line("duplicate_exit_attempts_blocked", positions.get("duplicate_exit_attempts_blocked")))
    lines.append(_line("stale_cleared_positions_count", positions.get("stale_cleared_positions_count")))
    lines.append(_line("eod_force_closed_positions_count", positions.get("eod_force_closed_positions_count")))
    if positions.get("items"):
        for pos in positions["items"]:
            lines.append(
                " - "
                + ", ".join(
                    [
                        f"symbol={_fmt(pos.get('symbol'))}",
                        f"direction={_fmt(pos.get('direction'))}",
                        f"entry_price={_fmt(pos.get('entry_price'))}",
                        f"stop_loss={_fmt(pos.get('stop_loss'))}",
                        f"target={_fmt(pos.get('target'))}",
                        f"quantity={_fmt(pos.get('quantity'))}",
                        f"pnl={_fmt(pos.get('pnl'))}",
                        f"strategy={_fmt(pos.get('strategy'))}",
                    ]
                )
            )
    else:
        lines.append(" - none")
    lines.append("")
    lines.append("TRADES TODAY")
    lines.append(f"paper_trades_today: {_fmt(trades.get('paper_trades_today'))} / {_fmt(trades.get('paper_max_trades_per_day'))}")
    lines.append(_line("current_session_orders_placed", trades.get("current_session_orders_placed")))
    lines.append(_line("latest_paper_order_id", trades.get("latest_paper_order_id")))
    lines.append(_line("stop_loss_enforced", trades.get("stop_loss_enforced")))
    lines.append(_line("exit_trigger_price", trades.get("exit_trigger_price")))
    lines.append(_line("exit_fill_price", trades.get("exit_fill_price")))
    lines.append(_line("slippage_from_stop", trades.get("slippage_from_stop")))
    lines.append(_line("max_expected_loss", trades.get("max_expected_loss")))
    lines.append(_line("actual_loss", trades.get("actual_loss")))
    lines.append("")
    lines.append("EXIT PROTECTION")
    lines.append(_line("stop_loss_enforced", trades.get("stop_loss_enforced")))
    lines.append(_line("latest_sl_check_at", trades.get("latest_sl_check_at")))
    lines.append(_line("latest_sl_check_source", trades.get("latest_sl_check_source")))
    lines.append(_line("latest_sl_check_status", trades.get("latest_sl_check_status")))
    lines.append(_line("price_source_fresh", trades.get("price_source_fresh")))
    lines.append(_line("ltp_fresh", trades.get("ltp_fresh")))
    lines.append(_line("candle_fresh", trades.get("candle_fresh")))
    lines.append(_line("ltp_timestamp", trades.get("ltp_timestamp")))
    lines.append(_line("candle_timestamp", trades.get("candle_timestamp")))
    lines.append(_line("expected_stop", trades.get("expected_stop")))
    lines.append(_line("expected_target", trades.get("expected_target")))
    lines.append(_line("actual_exit", trades.get("actual_exit")))
    lines.append(_line("max_expected_loss", trades.get("max_expected_loss")))
    lines.append(_line("actual_loss", trades.get("actual_loss")))
    lines.append(_line("slippage_from_stop", trades.get("slippage_from_stop")))
    lines.append(_line("slippage_breach", trades.get("slippage_breach")))
    lines.append(_line("emergency_exit_triggered", trades.get("emergency_exit_triggered")))
    lines.append(_line("blocked_new_entries_due_to_sl_breach", trades.get("blocked_new_entries_due_to_sl_breach")))
    critical = trades.get("critical_breach") if isinstance(trades.get("critical_breach"), dict) else {}
    if critical:
        lines.append("CRITICAL: STOP LOSS BREACH DETECTED")
        lines.append(_line("symbol", critical.get("symbol")))
        lines.append(_line("direction", critical.get("direction")))
        lines.append(_line("entry", critical.get("entry_price")))
        lines.append(_line("expected_stop", critical.get("stop_loss")))
        lines.append(_line("actual_exit", critical.get("exit_fill_price")))
        lines.append(_line("expected_max_loss", critical.get("max_expected_loss")))
        lines.append(_line("actual_loss", critical.get("actual_loss")))
        lines.append(_line("breach_amount", critical.get("breach_amount")))
        lines.append(_line("action_taken", "new entries blocked; existing positions monitored"))
    lines.append("")
    lines.append("PREVIOUS SESSION RISK")
    lines.append(_line("present", previous.get("present")))
    lines.append(_line("date", previous.get("date")))
    lines.append(_line("symbol", previous.get("symbol")))
    lines.append(_line("expected_loss", previous.get("expected_loss")))
    lines.append(_line("actual_loss", previous.get("actual_loss")))
    lines.append(_line("excess_loss", previous.get("excess_loss")))
    if historical_exit:
        lines.append(_line("historical_exit_symbol", historical_exit.get("symbol")))
        lines.append(_line("historical_exit_expected_stop", historical_exit.get("expected_stop")))
        lines.append(_line("historical_exit_actual_exit", historical_exit.get("actual_exit")))
        lines.append(_line("historical_exit_slippage_from_stop", historical_exit.get("slippage_from_stop")))
    lines.append("")
    lines.append("STALE OPEN POSITIONS")
    lines.append(_line("present", stale_open.get("present")))
    lines.append(_line("count", stale_open.get("count")))
    if stale_open.get("positions"):
        for pos in stale_open["positions"]:
            lines.append(
                " - "
                + ", ".join(
                    [
                        f"symbol={_fmt(pos.get('symbol'))}",
                        f"direction={_fmt(pos.get('direction'))}",
                        f"opened_date={_fmt(pos.get('opened_date'))}",
                        f"order_id={_fmt(pos.get('order_id'))}",
                    ]
                )
            )
    lines.append("")
    lines.append("EOD SQUAREOFF")
    lines.append(_line("eod_squareoff_enabled", runtime.get("eod_squareoff_enabled")))
    lines.append(_line("no_new_entries_after", runtime.get("no_new_entries_after")))
    lines.append(_line("force_exit_after", runtime.get("force_exit_after")))
    lines.append(_line("eod_force_close_status", runtime.get("eod_force_close_status")))
    lines.append(_line("eod_closed_positions_count", runtime.get("eod_closed_positions_count")))
    lines.append(_line("stale_open_positions_count", stale_open.get("count")))
    lines.append("")
    lines.append("STATE FILE HEALTH")
    lines.append(_line("state_file_health", runtime.get("state_file_health")))
    blockers = runtime.get("state_file_blockers") or []
    lines.append(_line("state_file_blockers", ", ".join(blockers) if isinstance(blockers, list) else blockers))
    if runtime.get("state_file_health") == "CORRUPT_BLOCK_TRADING":
        lines.append("CRITICAL: STATE FILE CORRUPT - new entries blocked until recovery/manual review")
    lines.append("")
    lines.append("BEST CANDIDATE / DECISION")
    lines.append(_line("symbol", candidate.get("symbol")))
    lines.append(_line("direction", candidate.get("direction")))
    lines.append(_line("entry_price", candidate.get("entry_price")))
    lines.append(_line("stop_loss", candidate.get("stop_loss")))
    lines.append(_line("target", candidate.get("target")))
    lines.append(f"confidence: {_fmt(candidate.get('confidence_score'))} / {_fmt(candidate.get('required_confidence_threshold'))}")
    lines.append(_line("strategy", candidate.get("strategy")))
    lines.append(_line("primary_failed_condition", candidate.get("primary_failed_condition")))
    decision = snapshot.get("decision") if isinstance(snapshot.get("decision"), dict) else {}
    lines.append(_line("decision_trace_id", decision.get("decision_trace_id")))
    lines.append(_line("decision_source_mode", decision.get("source_mode")))
    lines.append(_line("decision_freshness_class", decision.get("freshness_class")))
    lines.append(_line("decision_current_vs_historical", decision.get("current_vs_historical")))
    lines.append(_line("decision_current_session", decision.get("current_session_decision")))
    lines.append(_line("decision_stale_reason", decision.get("stale_reason")))
    lines.append(_line("decision_flow_status", decision.get("decision_flow_status")))
    lines.append(_line("decision_blocker_stage", decision.get("decision_blocker_stage")))
    lines.append(_line("decision_no_trade_reason", decision.get("no_trade_reason")))
    lines.append(_line("decision_strategy_status", decision.get("strategy_status")))
    lines.append(_line("decision_agent_status", decision.get("agent_status")))
    missing = decision.get("decision_evidence_missing") or []
    lines.append(_line("decision_evidence_missing", ", ".join(missing) if isinstance(missing, list) else missing))
    lines.append("")
    lines.append("SCANNER")
    lines.append(_line("universe_mode", adaptive.get("universe_mode")))
    lines.append(_line("base_universe_status", adaptive.get("base_universe_status")))
    lines.append(_line("base_universe_date", adaptive.get("base_universe_date")))
    lines.append(_line("base_universe_count", adaptive.get("base_universe_count")))
    lines.append(_line("base_universe_quality_score", adaptive.get("base_universe_quality_score")))
    lines.append(_line("fallback_used", adaptive.get("fallback_used")))
    lines.append(_line("active_universe_count", adaptive.get("active_universe_count")))
    lines.append(_line("live_symbols_checked_count", adaptive.get("live_symbols_checked_count")))
    lines.append(_line("avoided_full_scan_count", adaptive.get("avoided_full_scan_count")))
    lines.append(_line("api_load_reduction_estimate", adaptive.get("api_load_reduction_estimate")))
    lines.append(_line("api_budget_status", adaptive.get("api_budget_status")))
    lines.append(_line("injection_enabled", adaptive.get("injection_enabled")))
    lines.append(_line("injection_pool_count", adaptive.get("injection_pool_count")))
    lines.append(_line("injection_budget_remaining", adaptive.get("injection_budget_remaining")))
    lines.append(_line("progressive_trading_enabled", adaptive.get("progressive_trading_enabled")))
    lines.append(_line("progressive_lock_status", adaptive.get("progressive_lock_status")))
    lines.append(_line("partial_symbol_count", adaptive.get("partial_symbol_count")))
    lines.append(_line("target_final_count", adaptive.get("target_final_count")))
    lines.append(_line("background_discovery_active", adaptive.get("background_discovery_active")))
    lines.append(_line("can_trade_partial_universe", adaptive.get("can_trade_partial_universe")))
    lines.append(_line("final30_intraday_replacement_enabled", adaptive.get("final30_intraday_replacement_enabled")))
    lines.append(_line("replacements_used_today", adaptive.get("replacements_used_today")))
    lines.append(_line("full_scan_required", adaptive.get("full_scan_required")))
    lines.append(_line("exact_blocker", adaptive.get("exact_blocker")))
    final_symbols = scanner.get("final_30_symbols") or []
    final_symbols_text = ", ".join(str(s) for s in final_symbols[:30]) if isinstance(final_symbols, list) else _fmt(final_symbols)
    lines.append(_line("universe_count", scanner.get("universe_count")))
    lines.append(_line("discovery_scanned_count", scanner.get("discovery_scanned_count")))
    lines.append(_line("discovery_complete", scanner.get("discovery_complete")))
    lines.append(_line("discovery_progress_percent", scanner.get("discovery_progress_percent")))
    lines.append(_line("discovery_health", scanner.get("discovery_health")))
    lines.append(_line("candidate_pool_count", scanner.get("candidate_pool_count")))
    lines.append(_line("active_universe_count", scanner.get("active_universe_count") or adaptive.get("active_universe_count")))
    lines.append(_line("locked_final30_symbol_count", scanner.get("locked_final30_symbol_count")))
    lines.append(_line("current_live_fresh_ltp_count", scanner.get("current_live_fresh_ltp_count")))
    lines.append(_line("current_day_validated_symbol_count", scanner.get("current_day_validated_symbol_count")))
    lines.append(_line("previous_day_seed_available", scanner.get("previous_day_seed_available")))
    lines.append(_line("missing_ltp_count", scanner.get("missing_ltp_count")))
    lines.append(_line("stale_ltp_count", scanner.get("stale_ltp_count")))
    lines.append(_line("broad_universe_stale_ltp_count", scanner.get("broad_universe_stale_ltp_count")))
    lines.append(_line("fresh_candle_count", scanner.get("fresh_candle_count")))
    lines.append(_line("final_30_count", scanner.get("final_30_count")))
    lines.append(_line("final_30_source", scanner.get("final_30_source")))
    lines.append(_line("final_30_health", scanner.get("final_30_health")))
    lines.append(_line("final_30_symbols", final_symbols_text))
    lines.append(_line("next_discovery_action", scanner.get("next_discovery_action")))
    lines.append(_line("scanner_enabled", scanner.get("scanner_enabled")))
    lines.append(_line("scanner_scanned_count", scanner.get("scanner_scanned_count")))
    lines.append(_line("selected_candidates_count", scanner.get("selected_candidates_count")))
    lines.append(_line("scanner_selected_candidates", selected_text))
    lines.append(_line("top_rejection_reasons", rejection_text))
    lines.append(_line("provider_status", scanner.get("provider_status")))
    lines.append(_line("provider_status_context", scanner.get("provider_status_context")))
    lines.append(_line("provider_blocking_readiness", scanner.get("provider_blocking_readiness")))
    lines.append(_line("provider_readiness_state", scanner.get("provider_readiness_state")))
    warnings = scanner.get("non_blocking_warnings") or []
    lines.append(_line("non_blocking_warnings", ", ".join(warnings) if isinstance(warnings, list) else warnings))
    lines.append(_line("provider_cooldown_active", scanner.get("provider_cooldown_active")))
    lines.append(_line("provider_next_retry_time", scanner.get("provider_next_retry_time")))
    lines.append(_line("dhan_budget_status", scanner.get("dhan_budget_status")))
    lines.append(_line("next_allowed_request_time", scanner.get("next_allowed_request_time")))
    lines.append("LEARNING")
    lines.append(_line("learning_enabled", learning.get("learning_enabled")))
    lines.append(_line("active_cooldowns", learning.get("active_cooldowns")))
    lines.append(_line("active_lockouts", learning.get("active_lockouts")))
    lines.append(_line("expired_learning_state_count", learning.get("expired_learning_state_count")))
    lines.append(_line("persistent_learning_memory_count", learning.get("persistent_learning_memory_count")))
    lines.append(_line("can_block_today_count", learning.get("can_block_today_count")))
    lines.append(_line("learning_scope_contract", learning.get("learning_scope_contract")))
    lines.append(_line("learning_rules_applied_this_cycle", learning.get("learning_rules_applied_this_cycle")))
    lines.append(_line("learning_skips_this_cycle", learning.get("learning_skips_this_cycle")))
    lines.append(_line("latest_learning_summary", learning.get("latest_learning_summary")))
    lines.append(_line("strategy_lab_new_hypotheses", learning.get("strategy_lab_new_hypotheses")))
    lines.append(_line("pending_review_count", learning.get("pending_review_count")))
    lines.append(_line("broadcast_status", learning.get("broadcast_status")))
    lines.append("")
    lines.append("SAFETY")
    lines.append(_line("trading_mode", safety.get("trading_mode")))
    lines.append(_line("live_not_allowed", safety.get("live_not_allowed")))
    lines.append(_line("live_order_enabled", safety.get("live_order_enabled")))
    lines.append(_line("allow_live_trading", safety.get("allow_live_trading")))
    lines.append(_line("paper_auto_approval", safety.get("paper_auto_approval")))
    lines.append(_line("real_broker_order_path_called", safety.get("real_broker_order_path_called")))
    lines.append(_line("credentials_printed", safety.get("credentials_printed")))
    lines.append(_line("state_file_health", safety.get("state_file_health")))
    lines.append("")
    lines.append("PAPER ENTRY GATE")
    gate_safe = snapshot.get("paper_entry_allowed_safe")
    gate_blockers = snapshot.get("paper_entry_allowed_blockers") or []
    gate_report = snapshot.get("paper_entry_gate_report") or {}
    lines.append(_line("paper_entry_allowed", snapshot.get("paper_entry_allowed")))
    lines.append(_line("safe", gate_safe))
    lines.append(_line("blockers", "; ".join(gate_blockers) if isinstance(gate_blockers, list) else gate_blockers))
    lines.append(_line("safety_blockers", "; ".join(gate_report.get("safety_blockers") or [])))
    lines.append(_line("paper_transaction_blocker", gate_report.get("paper_transaction_blocker")))
    lines.append(_line("runtime_schema_blockers", "; ".join(gate_report.get("runtime_schema_blockers") or [])))
    lines.append(_line("runtime_contradictions", "; ".join(gate_report.get("runtime_contradictions") or [])))
    if gate_safe is False:
        lines.append("WARNING: paper_entry_allowed is False — new paper entries blocked by Phase 1F gate")
    lines.append("")
    lines.append("RUNTIME INTEGRATION")
    ri = snapshot.get("runtime_integration") or {}
    if ri:
        lines.append(_line("INTEGRATION_STATUS", ri.get("final_status")))
        lines.append(_line("paper_entry_allowed", ri.get("paper_entry_allowed")))
        lines.append(_line("paper_runtime_allowed", ri.get("paper_runtime_allowed")))
        lines.append(_line("paper_exit_attention_required", ri.get("paper_exit_attention_required")))
        lines.append(_line("can_start_new_session", ri.get("can_start_new_session")))
        lines.append(_line("can_resume_existing_session", ri.get("can_resume_existing_session")))
        lines.append(_line("PRIMARY_BLOCKER", ri.get("primary_blocker") or "NONE"))
        lines.append(_line("NEXT_SAFE_ACTION", ri.get("next_safe_action")))
        lines.append(_line("blocker_count", len(ri.get("blockers") or [])))
        lines.append(_line("warning_count", len(ri.get("warnings") or [])))
        lifecycle = ri.get("paper_execution_lifecycle") or {}
        if lifecycle:
            lines.append("PAPER EXECUTION LIFECYCLE")
            lines.append(_line("PAPER_EXECUTION_LIFECYCLE", lifecycle.get("lifecycle_status")))
            lines.append(_line("OPEN_POSITIONS", lifecycle.get("open_positions_count", 0)))
            lines.append(_line("FAST_MONITOR", lifecycle.get("fast_monitor_status")))
            lines.append(_line("EXIT_ATTENTION_REQUIRED", lifecycle.get("paper_exit_attention_required")))
            lines.append(_line("LIFECYCLE_NEXT_SAFE_ACTION", lifecycle.get("next_safe_action")))
        critical = ri.get("critical_components") or {}
        if critical:
            lines.append("CRITICAL COMPONENTS")
            for name, info in sorted(critical.items()):
                status = info.get("status", "UNKNOWN")
                allowed = info.get("allowed", False)
                blocker_code = info.get("blocker_code") or ""
                note = f" blocker={blocker_code}" if blocker_code else ""
                lines.append(f"  - {name}: {status} (allowed={allowed}){note}")
    else:
        lines.append("(not available)")
    coordinator = snapshot.get("startup_coordinator") if isinstance(snapshot.get("startup_coordinator"), dict) else {}
    lines.append("")
    lines.append("STARTUP COORDINATOR")
    if coordinator:
        lines.append(_line("state", coordinator.get("state")))
        lines.append(_line("repair_action", coordinator.get("repair_action")))
        lines.append(_line("primary_blocker", coordinator.get("primary_blocker") or "NONE"))
        lines.append(_line("next_action", coordinator.get("next_action")))
        lines.append(_line("paper_entry_allowed", coordinator.get("paper_entry_allowed")))
        lines.append(_line("paper_runtime_allowed", coordinator.get("paper_runtime_allowed")))
        lines.append(_line("can_start_session", coordinator.get("can_start_session")))
        lines.append(_line("evidence_hash", coordinator.get("evidence_hash")))
    else:
        lines.append("(not available)")
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Human-readable live PAPER monitor.")
    parser.add_argument("--once", action="store_true", help="Print one dashboard and exit.")
    parser.add_argument("--interval-seconds", type=int, default=30, help="Refresh interval for live mode.")
    parser.add_argument("--json", action="store_true", help="Print the compact snapshot as JSON.")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    interval = max(1, int(args.interval_seconds or 30))
    while True:
        with read_only_state_context():
            snapshot = build_snapshot(interval_seconds=interval)
            snapshot = finalize_final30_ready_snapshot(snapshot)
        if args.json:
            print(json.dumps(snapshot, indent=2, default=str))
        else:
            print(format_dashboard(snapshot))
        if args.once:
            return 0
        time.sleep(interval)
        print("\n" + "=" * 72 + "\n", flush=True)


if __name__ == "__main__":
    raise SystemExit(main())
