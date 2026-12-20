from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

from app.auto_healer_v2.io import read_state, state_path
from app.auto_healer_v2.schemas import HealCycleReport
from app.auto_healer_v2.schemas import HealContext, VerificationResult


def report_has_safety(report: HealCycleReport) -> bool:
    return report.paper_safety_confirmed and report.live_order_enabled is False and report.allow_live_trading is False


HARD_PROVIDER_FAILURES = {"PROVIDER_AUTH_FAILED", "AUTH_FAILED", "PROVIDER_FAILED", "FAILED"}
READY_PROVIDER_STATES = {"CORE_DATA_READY", "PROVIDER_READY", "PROVIDER_FRESH_ENOUGH"}
STATE_REPAIR_ACTIONS = {"HEAL_STATE_FILE_CORRUPT", "HEAL_CLEAN_EOD_STATE"}
CRITICAL_STATE_KEYS = {"positions", "orders", "session", "monitor"}


def verify_action(action_id: str, context: HealContext, *, extra_evidence: dict[str, Any] | None = None) -> VerificationResult:
    checks: list[str] = []
    failed: list[str] = []
    evidence: dict[str, Any] = {"action": action_id, "checked_at": datetime.now().isoformat()}
    if extra_evidence:
        evidence.update(extra_evidence)

    if action_id in {"HEAL_PROVIDER_WARMUP", "HEAL_PROVIDER_REFRESH"}:
        _verify_provider(context, checks, failed, evidence)
    elif action_id in {"HEAL_FINAL30_CURRENT_DAY_LOCK", "HEAL_SCANNER_STALE_OR_MISSING_DATA"}:
        _verify_final30_or_scanner(action_id, context, checks, failed, evidence)
    elif action_id in {"HEAL_SESSION_CYCLE_STUCK", "HEAL_CANONICAL_SESSION_MISSING", "HEAL_CLEAN_EOD_STATE"}:
        _verify_session(action_id, context, checks, failed, evidence)
        if action_id == "HEAL_CLEAN_EOD_STATE":
            _verify_state_repair(context, checks, failed, evidence, repaired_paths=[state_path(context, "risk", "risk_state.json")])
    elif action_id in {"HEAL_FALSE_POSITIVE_SL_BREACH", "HEAL_CONFIRMED_SL_BREACH"}:
        _verify_risk(action_id, context, checks, failed, evidence)
    elif action_id == "HEAL_STATE_FILE_CORRUPT":
        _verify_state_repair(context, checks, failed, evidence)
    else:
        checks.append("verification_implemented")
        failed.append("verification_not_implemented")

    evidence["verified"] = not failed
    return VerificationResult(not failed, checks, failed, evidence)


def _market_open(context: HealContext) -> bool:
    return str(context.market_state or "").upper() in {"MARKET_OPEN", "OPEN", "MARKET_OPEN_READY", "MARKET_OPEN_HYDRATING"}


def _open_positions_count(context: HealContext) -> int:
    positions = read_state(state_path(context, "positions", "positions.json"), [])
    if isinstance(positions, list):
        return sum(1 for row in positions if isinstance(row, dict) and str(row.get("status", "")).upper() == "OPEN")
    if isinstance(positions, dict):
        return int(positions.get("open_positions_count") or positions.get("open_position_count") or 0)
    return 0


def _verify_provider(context: HealContext, checks: list[str], failed: list[str], evidence: dict[str, Any]) -> None:
    checks.extend(["provider_state_present", "provider_not_auth_failed", "provider_not_hard_failed_at_open", "fresh_core_data_or_phase_correct"])
    state = read_state(state_path(context, "provider", "provider_state.json"), {})
    evidence["provider"] = state
    if not isinstance(state, dict) or not state:
        failed.append("provider_state_present")
        return
    readiness = str(state.get("provider_readiness_state") or state.get("provider_status") or "").upper()
    status = str(state.get("provider_status") or "").upper()
    if readiness in HARD_PROVIDER_FAILURES or status in HARD_PROVIDER_FAILURES:
        failed.append("provider_not_auth_failed" if "AUTH" in readiness or "AUTH" in status else "provider_not_hard_failed_at_open")
    if _market_open(context) and (readiness in {"PROVIDER_FAILED", "FAILED"} or status in {"FAILED", "PROVIDER_FAILED"}):
        failed.append("provider_not_hard_failed_at_open")
    fresh_ltp = int(state.get("fresh_ltp_count") or 0)
    fresh_candle = int(state.get("fresh_candle_count") or 0)
    missing_ltp = int(state.get("missing_ltp_count") or 0)
    if _market_open(context) and (fresh_ltp <= 0 or fresh_candle <= 0 or missing_ltp > 0):
        failed.append("fresh_core_data_or_phase_correct")
    if readiness not in READY_PROVIDER_STATES and state.get("provider_trading_ready") is not True:
        phase = str(state.get("market_phase") or state.get("market_status") or "").upper()
        if phase not in {"POST_MARKET", "OUTSIDE_SESSION", "CLOSED", "PRE_MARKET", "PREOPEN"}:
            failed.append("provider_readiness_usable")


def _verify_final30_or_scanner(action_id: str, context: HealContext, checks: list[str], failed: list[str], evidence: dict[str, Any]) -> None:
    checks.extend(["final30_present", "final30_count", "final30_current_day_lock", "no_full_scan_after_lock"])
    final30 = read_state(state_path(context, "final30", "final30_state.json"), {})
    scanner = read_state(state_path(context, "scanner", "scanner_state.json"), {})
    evidence.update({"final30": final30, "scanner": scanner})
    target = int(final30.get("final30_min_required_symbols") or scanner.get("locked_final30_symbol_count") or 30)
    count = int(final30.get("final30_validated_symbol_count") or final30.get("final_30_count") or scanner.get("current_day_validated_symbol_count") or scanner.get("fresh_ltp_count") or 0)
    if not isinstance(final30, dict) or (action_id == "HEAL_FINAL30_CURRENT_DAY_LOCK" and not final30):
        failed.append("final30_present")
    if count < target:
        failed.append("final30_count")
    lock_date = final30.get("final30_lock_date") or final30.get("date")
    locked = final30.get("final30_is_target_day_lock") is True or final30.get("final_30_lock_status") == "LOCKED"
    if action_id == "HEAL_FINAL30_CURRENT_DAY_LOCK" and (not locked or lock_date != context.trading_date):
        failed.append("final30_current_day_lock")
    scan_count = int(scanner.get("scan_count") or scanner.get("symbols_scanned") or scanner.get("runtime_scan_symbols") or 0)
    if locked and scan_count > max(target, 30):
        failed.append("no_full_scan_after_lock")


def _verify_session(action_id: str, context: HealContext, checks: list[str], failed: list[str], evidence: dict[str, Any]) -> None:
    checks.extend(["no_duplicate_sessions", "open_position_monitor_safe", "session_phase_consistent"])
    session = read_state(state_path(context, "session", "session_state.json"), {})
    monitor = read_state(state_path(context, "monitor", "monitor_state.json"), {})
    evidence.update({"session": session, "monitor": monitor, "open_positions_count": _open_positions_count(context)})
    if session.get("duplicate_sessions_detected"):
        failed.append("no_duplicate_sessions")
    open_count = _open_positions_count(context) or int(session.get("open_position_count") or session.get("open_positions_count") or 0)
    monitor_alive = monitor.get("fast_monitor_alive", session.get("fast_monitor_alive", True))
    monitor_stale = monitor.get("monitor_stale") or monitor.get("heartbeat_stale") or session.get("monitor_stale")
    if open_count > 0 and (monitor_alive is False or monitor_stale):
        failed.append("open_position_monitor_safe")
    if _market_open(context) and session.get("market_open_trading_intended") is True and session.get("canonical_session_active") is not True and action_id != "HEAL_CLEAN_EOD_STATE":
        failed.append("session_phase_consistent")
    if action_id == "HEAL_CLEAN_EOD_STATE" and open_count > 0:
        failed.append("eod_cleanup_preserved_active_positions")


def _verify_risk(action_id: str, context: HealContext, checks: list[str], failed: list[str], evidence: dict[str, Any]) -> None:
    checks.extend(["sl_breach_reconciled", "open_position_monitor_safe", "no_live_broker_order_path"])
    risk = read_state(state_path(context, "risk", "risk_state.json"), {})
    safety = read_state(state_path(context, "safety", "safety_state.json"), {})
    evidence.update({"risk": risk, "safety": safety, "open_positions_count": _open_positions_count(context)})
    if bool(safety.get("real_broker_order_path_called")):
        failed.append("no_live_broker_order_path")
    active_sl = bool(risk.get("active_sl_breach") or risk.get("sl_breach_detected"))
    open_count = _open_positions_count(context) or int(risk.get("open_positions_count") or 0)
    if action_id == "HEAL_FALSE_POSITIVE_SL_BREACH" and open_count == 0:
        if risk.get("blocked_new_entries_due_to_sl_breach") or risk.get("previous_session_risk"):
            failed.append("historical_sl_not_current_risk")
    elif active_sl and not risk.get("entries_blocked"):
        failed.append("sl_breach_reconciled")
    monitor = read_state(state_path(context, "monitor", "monitor_state.json"), {})
    if open_count > 0 and (monitor.get("fast_monitor_alive") is False or monitor.get("monitor_stale")):
        failed.append("open_position_monitor_safe")


def _verify_state_repair(
    context: HealContext,
    checks: list[str],
    failed: list[str],
    evidence: dict[str, Any],
    *,
    repaired_paths: list[Path] | None = None,
) -> None:
    checks.extend(["backup_exists", "json_valid_after_repair", "critical_state_not_empty", "active_positions_preserved", "audit_record_exists", "safe_runtime_context"])
    repair = evidence.get("state_repair") if isinstance(evidence.get("state_repair"), dict) else {}
    backup_paths = [Path(p) for p in repair.get("backup_paths", []) if p]
    paths = repaired_paths or [p for name, p in context.state_files.items() if name != "safety"]
    evidence["state_repair"] = {**repair, "backup_paths": [str(p) for p in backup_paths], "checked_paths": [str(p) for p in paths]}
    if not backup_paths or not all(path.exists() for path in backup_paths):
        failed.append("backup_exists")
    for path in paths:
        if not path.exists():
            continue
        try:
            parsed = json.loads(path.read_text())
        except Exception:
            failed.append("json_valid_after_repair")
            continue
        if _is_critical_path(path) and parsed == {}:
            failed.append("critical_state_not_empty")
    if repair.get("blocked_for_open_positions"):
        failed.append("active_positions_preserved")
    if _open_positions_count(context) > 0 and repair.get("destructive_cleanup"):
        failed.append("active_positions_preserved")
    audit_path = Path(repair.get("audit_path") or context.config.state_dir / "auto_healer_state_repair_audit.json")
    if not audit_path.exists():
        failed.append("audit_record_exists")
    if _market_open(context) and repair.get("destructive_cleanup"):
        failed.append("safe_runtime_context")


def _is_critical_path(path: Path) -> bool:
    name = path.name.lower()
    return any(part in name for part in ("positions", "orders", "session", "monitor"))
