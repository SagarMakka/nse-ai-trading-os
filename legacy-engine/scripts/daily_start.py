#!/usr/bin/env python3
from __future__ import annotations

import argparse
import getpass
import json
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
EXPECTED_ROOT = Path("/root/nse-trading-engine")
IST = ZoneInfo("Asia/Kolkata")
BASE = "http://127.0.0.1:8080"
STATUS_SUMMARY_WRAPPER_TIMEOUT_SECONDS = 19
_STALE_CLEAR_ECONOMIC_FIELDS = {
    "pnl",
    "gross_pnl",
    "net_pnl",
    "paper_charges",
    "exit_price",
    "exit_fill_price",
    "exit_trigger_price",
    "charges_model_version",
}

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import load_config
from app.daily_accounting import STALE_CLEARED_STATUS
from app.paper_session_control import MARKET_OPEN_SUPERVISOR_COMMAND, MARKET_OPEN_SUPERVISOR_SESSION, tmux_session_exists, start_tmux_session
from app.position_transition_owner import position_transition_lock
from app.runtime_guard import cleanup_legacy_runtime
from app.state_guard import paper_entry_allowed
from app.storage import read_json, write_json


def _json_default(value):
    return str(value)


def _safe_print(data: dict) -> None:
    print(json.dumps(data, indent=2, default=_json_default))


def _run(cmd: list[str], *, timeout: int = 120) -> dict:
    try:
        proc = subprocess.run(cmd, cwd=ROOT, text=True, capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        stdout = exc.stdout.decode() if isinstance(exc.stdout, bytes) else (exc.stdout or "")
        stderr = exc.stderr.decode() if isinstance(exc.stderr, bytes) else (exc.stderr or "")
        return {
            "cmd": " ".join(cmd[:3]) + (" ..." if len(cmd) > 3 else ""),
            "returncode": 124,
            "stdout": stdout.strip(),
            "stderr": (stderr.strip() or f"timeout after {timeout} seconds"),
            "timeout_seconds": timeout,
        }
    return {
        "cmd": " ".join(cmd[:3]) + (" ..." if len(cmd) > 3 else ""),
        "returncode": proc.returncode,
        "stdout": proc.stdout.strip(),
        "stderr": proc.stderr.strip(),
    }


def _parse_json(text: str):
    try:
        return json.loads(text or "{}")
    except Exception:
        return {"raw": text[:500]}


def _load_config_reloaded():
    try:
        return load_config(reload_env=True)
    except TypeError:
        return load_config()


def confirm_root() -> None:
    if ROOT != EXPECTED_ROOT or Path.cwd().resolve() != EXPECTED_ROOT:
        raise RuntimeError(f"WRONG_PROJECT_ROOT: expected {EXPECTED_ROOT}, got cwd={Path.cwd().resolve()} script_root={ROOT}")


def confirm_venv() -> None:
    if not (ROOT / "venv/bin/python").exists():
        raise RuntimeError("VENV_MISSING: expected venv/bin/python")


def create_checkpoint() -> Path:
    from scripts.checkpoint_backup import create_backup

    return create_backup("daily-start")


def _env_backup_path() -> Path:
    ts = datetime.now(IST).strftime("%Y%m%dT%H%M%S%z")
    return ROOT / f".env.backup_before_daily_start_{ts}"


def backup_env() -> Path:
    env_path = ROOT / ".env"
    backup = _env_backup_path()
    backup.write_text(env_path.read_text() if env_path.exists() else "")
    try:
        backup.chmod(0o600)
    except OSError:
        pass
    return backup


def update_env_credentials(client_id: str, access_token: str) -> Path:
    client_id = client_id.strip()
    access_token = access_token.strip()
    if not client_id or not access_token:
        raise ValueError("DHAN_CREDENTIAL_INPUT_EMPTY")

    env_path = ROOT / ".env"
    backup = backup_env()
    lines = env_path.read_text().splitlines() if env_path.exists() else []
    updates = {
        "DHAN_CLIENT_ID": client_id,
        "DHAN_ACCESS_TOKEN": access_token,
    }
    seen: set[str] = set()
    out: list[str] = []
    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in line:
            out.append(line)
            continue
        key = line.split("=", 1)[0].strip()
        if key in updates:
            out.append(f"{key}={updates[key]}")
            seen.add(key)
        else:
            out.append(line)
    for key, value in updates.items():
        if key not in seen:
            out.append(f"{key}={value}")
    env_path.write_text("\n".join(out).rstrip() + "\n")
    try:
        env_path.chmod(0o600)
    except OSError:
        pass
    os.environ["DHAN_CLIENT_ID"] = client_id
    os.environ["DHAN_ACCESS_TOKEN"] = access_token
    return backup


def _credential_state() -> dict[str, Any]:
    try:
        cfg = _load_config_reloaded()
        token = getattr(cfg, "dhan_access_token", "")
        from app.dhan_auth import token_expiry_status

        expiry = token_expiry_status(token)
        has_client_id = bool(getattr(cfg, "dhan_client_id", ""))
        has_token = bool(token)
        valid = bool(has_client_id and has_token and expiry.get("status") != "EXPIRED")
        return {
            "client_id_present": has_client_id,
            "token_present": has_token,
            "token_expiry_status": expiry.get("status"),
            "valid": valid,
        }
    except Exception as exc:
        return {
            "client_id_present": False,
            "token_present": False,
            "token_expiry_status": "UNKNOWN",
            "valid": False,
            "error": str(exc)[:160],
        }


def collect_credentials() -> dict[str, Any]:
    state = _credential_state()
    if state.get("valid"):
        return {
            "credential_updated": False,
            "validated": True,
            "reason": "ALREADY_PRESENT",
            "credential_state": state,
            "env_backup_path": None,
        }
    if not sys.stdin.isatty():
        return {
            "credential_updated": False,
            "validated": False,
            "reason": "DHAN_CREDENTIALS_REQUIRED",
            "credential_state": state,
            "env_backup_path": None,
            "next_safe_command": "venv/bin/python -m app.dhan_credentials_cli",
        }

    print("Dhan credentials required.")
    client_id = input("Dhan client ID: ").strip()
    token = getpass.getpass("Dhan access token: ").strip()
    backup = update_env_credentials(client_id, token)
    return {
        "credential_updated": True,
        "validated": True,
        "reason": "UPDATED_FROM_SECURE_INPUT",
        "credential_state": _credential_state(),
        "env_backup_path": str(backup),
    }


def force_paper_mode() -> dict:
    from app.runtime_lifecycle_coordinator import stop_auto_approval

    write_json("mode_state.json", {"TRADING_MODE": "PAPER"})
    stop_auto_approval(reason="daily_start_pre_gate_reset")
    return _run(["env", "PYTHONPATH=.", "venv/bin/python", "-m", "app.mode_manager", "paper"], timeout=30)


def verify_live_flags() -> dict:
    cfg = _load_config_reloaded()
    env = _read_env_map()
    live_not_allowed = str(env.get("LIVE_NOT_ALLOWED", os.getenv("LIVE_NOT_ALLOWED", "true"))).lower() in {"true", "1", "yes", "on"}
    flags = {
        "trading_mode": str(cfg.trading_mode).upper(),
        "LIVE_NOT_ALLOWED": live_not_allowed,
        "live_order_enabled": bool(cfg.dhan_live_order_enabled),
        "allow_live_trading": bool(cfg.allow_live_trading),
    }
    flags["safe"] = (
        flags["trading_mode"] == "PAPER"
        and flags["LIVE_NOT_ALLOWED"] is True
        and flags["live_order_enabled"] is False
        and flags["allow_live_trading"] is False
    )
    return flags


def _read_env_map() -> dict[str, str]:
    env_path = ROOT / ".env"
    values: dict[str, str] = {}
    if not env_path.exists():
        return values
    for line in env_path.read_text().splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip()
    return values


def stale_paper_positions() -> list[dict]:
    today = datetime.now(IST).date().isoformat()
    positions = read_json("positions.json", []) or []
    stale: list[dict] = []
    for pos in positions:
        if not isinstance(pos, dict):
            continue
        if str(pos.get("mode", "PAPER")).upper() != "PAPER":
            continue
        if str(pos.get("status", "")).upper() != "OPEN":
            continue
        opened = str(pos.get("opened_at") or pos.get("created_at") or pos.get("timestamp") or "")
        if opened and not opened.startswith(today):
            stale.append(pos)
    return stale


def reset_stale_paper_positions() -> dict:
    with position_transition_lock("daily_start.reset_stale_paper_positions"):
        today = datetime.now(IST).date().isoformat()
        positions = read_json("positions.json", []) or []
        archive = read_json("stale_paper_position_archive.json", []) or []
        closed = []
        updated = []
        now = datetime.now(IST).isoformat()
        for pos in positions:
            if not isinstance(pos, dict):
                updated.append(pos)
                continue
            opened = str(pos.get("opened_at") or pos.get("created_at") or pos.get("timestamp") or "")
            is_stale_paper = (
                str(pos.get("mode", "PAPER")).upper() == "PAPER"
                and str(pos.get("status", "")).upper() == "OPEN"
                and opened
                and not opened.startswith(today)
            )
            if is_stale_paper:
                archived = dict(pos)
                archived["archived_at"] = now
                archived["archive_reason"] = "DAILY_START_RESET_STALE_PAPER"
                archive.append(archived)
                pos = dict(pos)
                pos["status"] = STALE_CLEARED_STATUS
                pos["closed_at"] = now
                pos["exit_reason"] = STALE_CLEARED_STATUS
                pos["stale_clear_reason"] = "DAILY_START_RESET_STALE_PAPER"
                pos["stale_clear_accounting"] = "NON_ECONOMIC_NO_FILL_NO_PNL"
                for field in _STALE_CLEAR_ECONOMIC_FIELDS:
                    pos.pop(field, None)
                pos["mode"] = "PAPER"
                pos["transition_owner"] = "daily_start.reset_stale_paper_positions"
                closed.append({"symbol": pos.get("symbol"), "order_id": pos.get("order_id")})
            updated.append(pos)
        write_json("positions.json", updated)
        write_json("stale_paper_position_archive.json", archive)
        return {"closed_stale_paper_positions": closed, "real_broker_touched": False}


def _rolled_final30_payload(today: str) -> dict:
    return {
        "date": today,
        "status": "ROLLED_OVER",
        "stale_previous_state_cleared": True,
        "final_30_lock_status": "BLOCK_NEW_ORDERS",
        "final_30_count": 0,
        "final_30_health": "BLOCK_NEW_ORDERS",
        "final_30_symbols": [],
        "runtime_scan_symbols_count": 0,
    }


def _write_rolled_final30_projection(today: str, payload: dict | None = None) -> None:
    from app.final30_mutation_service import commit_final30_lock_payload

    commit_final30_lock_payload(
        payload or _rolled_final30_payload(today),
        source_name="scripts.daily_start.rollover",
        write_legacy=True,
        mutation_reason="DAILY_START_FINAL30_ROLLOVER",
    )


def _ensure_rolled_final30_placeholder(today: str) -> bool:
    current = read_json("final_30_today.json", {}) or {}
    if not isinstance(current, dict):
        _write_rolled_final30_projection(today)
        return True
    if current.get("date") != today or str(current.get("final_30_lock_status") or "").upper() == "LOCKED":
        return False
    required = {
        "status": "ROLLED_OVER",
        "stale_previous_state_cleared": True,
        "final_30_lock_status": "BLOCK_NEW_ORDERS",
        "final_30_count": 0,
        "final_30_health": "BLOCK_NEW_ORDERS",
        "final_30_symbols": [],
        "runtime_scan_symbols_count": 0,
    }
    if all(current.get(key) == value for key, value in required.items()):
        return False
    _write_rolled_final30_projection(today, {**current, **required, "date": today})
    return True


def daily_session_rollover() -> dict:
    today = datetime.now(IST).date().isoformat()
    state = read_json("daily_start_rollover_state.json", {}) or {}
    if state.get("date") == today:
        repaired = _ensure_rolled_final30_placeholder(today)
        return {"status": "ALREADY_ROLLED", "date": today, "final30_placeholder_repaired": repaired}
    archive_name = f"daily_runtime_state_archive_{today}.json"
    archive: dict[str, Any] = {"date": today, "archived_at": datetime.now(IST).isoformat(), "files": {}}
    reset_files = [
        "paper_session_state.json",
        "paper_session_stop.json",
        "market_open_discovery.json",
        "market_open_discovery_progress.json",
        "partial_discovery_candidates.json",
        "final_30_today.json",
        "dhan_market_snapshot.json",
        "war_room_session.json",
        "war_room_supervisor.json",
        "market_open_supervisor_state.json",
    ]
    for name in reset_files:
        current = read_json(name, None)
        if current is not None:
            archive["files"][name] = current
        if name == "paper_session_state.json":
            write_json(name, {"status": "PAPER_SESSION_ROLLED_OVER_PREOPEN", "date": today, "updated_at": datetime.now(IST).isoformat()})
        elif name == "market_open_supervisor_state.json":
            write_json(name, {"phase": "PREOPEN_WAIT", "date": today, "updated_at": datetime.now(IST).isoformat()})
        elif name == "war_room_session.json":
            write_json(name, {"active": False, "phase": "PREOPEN_WAIT", "date": today})
        elif name == "war_room_supervisor.json":
            write_json(name, {"status": "PREOPEN_WAIT", "date": today})
        elif name == "final_30_today.json":
            _write_rolled_final30_projection(today)
        else:
            write_json(name, {"date": today, "status": "ROLLED_OVER", "stale_previous_state_cleared": True})
    write_json(archive_name, archive)
    write_json("daily_start_rollover_state.json", {"date": today, "rolled_at": datetime.now(IST).isoformat(), "archive": archive_name})
    return {"status": "ROLLED", "date": today, "archive": archive_name, "cleared_files": reset_files}


def run_eod_reconcile() -> dict:
    from scripts.eod_paper_reconcile import reconcile

    return reconcile()


def restart_engine() -> dict:
    result = _run(["./enginectl.sh", "restart"], timeout=90)
    result["runtime_ready_after_restart"] = _wait_after_restart()
    return result


def _wait_after_restart(timeout_seconds: int = 25) -> bool:
    deadline = time.time() + max(1, int(timeout_seconds))
    saw_response = False
    while time.time() < deadline:
        proc = subprocess.run(["curl", "-s", f"{BASE}/paperclip/runtime/health"], cwd=ROOT, text=True, capture_output=True, timeout=5)
        if proc.returncode == 0 and proc.stdout.strip():
            saw_response = True
            parsed = _parse_json(proc.stdout)
            if isinstance(parsed, dict) and parsed.get("runtime_status") == "RUNTIME_OK":
                return True
        time.sleep(1)
    return saw_response


def local_get(path: str) -> dict | list:
    proc = subprocess.run(["curl", "-s", f"{BASE}{path}"], cwd=ROOT, text=True, capture_output=True, timeout=20)
    if proc.returncode != 0:
        return local_fallback(path, (proc.stderr or "curl failed")[:200])
    return _parse_json(proc.stdout)


def local_fallback(path: str, error: str) -> dict | list:
    try:
        if path == "/readiness":
            from app.readiness import readiness_matrix

            return readiness_matrix()
        if path == "/paperclip/runtime/health":
            from app.preflight import runtime_health

            return runtime_health(project_root_actual=ROOT)
        if path == "/paperclip/startup-self-test":
            from app.preflight import startup_self_test

            return startup_self_test()
        if path == "/paperclip/preflight":
            from app.preflight import preflight_matrix

            return preflight_matrix(include_live=False)
        if path == "/paperclip/war-room/paper-auto-approval/status":
            auto = read_json("war_room_paper_auto_approval.json", {}) or {}
            return {"status": "RUNNING" if auto.get("enabled") else "STOPPED", "enabled": bool(auto.get("enabled"))}
        if path == "/orders":
            return read_json("orders.json", []) or []
        if path == "/positions":
            return read_json("positions.json", []) or []
    except Exception as exc:
        return {"error": f"{error}; fallback failed: {str(exc)[:160]}"}
    return {"error": error}


def run_local_checks() -> dict:
    paths = [
        "/readiness",
        "/paperclip/runtime/health",
        "/paperclip/startup-self-test",
        "/paperclip/preflight",
        "/paperclip/war-room/paper-auto-approval/status",
        "/orders",
        "/positions",
    ]
    return {path: local_get(path) for path in paths}


def run_dhan_budget() -> dict:
    from scripts.dhan_budget_status import build_status

    return build_status()


def run_canary_if_enabled(enabled: bool) -> dict:
    if not enabled:
        return {"final_verdict": "SKIPPED", "dhan_request_attempted": False}
    from scripts.market_open_canary import run_canary

    return run_canary(10)


def run_monday_validation_if_safe(canary: dict) -> dict:
    if canary.get("final_verdict") != "CANARY_DATA_OK":
        return {"next_action": "SKIPPED", "reason": canary.get("final_verdict")}
    proc = _run(
        ["env", "PYTHONPATH=.", "venv/bin/python", "scripts/monday_market_validation.py", "--paper"],
        timeout=180,
    )
    parsed = _parse_json(proc.get("stdout", ""))
    parsed["returncode"] = proc.get("returncode")
    return parsed


def _max_open_positions(cfg: Any) -> int:
    return int(getattr(cfg, "paper_max_open_positions", None) or getattr(cfg, "max_open_positions", 1) or 1)


def _max_trades_per_day(cfg: Any) -> int:
    return int(getattr(cfg, "paper_max_trades_per_day", None) or getattr(cfg, "max_trades_per_day", 1) or 1)


def _active_orders_count() -> int:
    orders = read_json("orders.json", []) or []
    active = {"OPEN", "PENDING", "SUBMITTED", "PLACED", "PARTIAL"}
    return len([o for o in orders if isinstance(o, dict) and str(o.get("status", "")).upper() in active])


def _open_positions_count() -> int:
    positions = read_json("positions.json", []) or []
    return len([p for p in positions if isinstance(p, dict) and str(p.get("status", "")).upper() == "OPEN" and str(p.get("mode", "PAPER")).upper() == "PAPER"])


def _paper_trades_today() -> int:
    state = read_json("daily_state.json", {}) or {}
    return int(state.get("paper_trades") or state.get("trades") or 0)


def _final30_payload(final30_lock: dict | None) -> dict:
    if not isinstance(final30_lock, dict):
        return {}
    return (final30_lock.get("lock") or final30_lock) if isinstance(final30_lock.get("lock") or final30_lock, dict) else {}


def _final30_ready(final30_lock: dict | None) -> bool:
    lock = _final30_payload(final30_lock)
    health = str(lock.get("final_30_health") or lock.get("health") or "OK").upper()
    return (
        str(lock.get("final_30_lock_status") or lock.get("status")).upper() == "LOCKED"
        and int(lock.get("final_30_count") or len(lock.get("final_30_symbols") or lock.get("symbols") or []) or 0) == 30
        and health in {"OK", "HEALTHY"}
    )


def _provider_ready(status: dict) -> bool:
    provider_status = str(status.get("provider_status") or "").upper()
    readiness = str(status.get("paper_readiness") or status.get("final_verdict") or "").upper()
    ltp = str(status.get("ltp_status") or "").upper()
    candle = str(status.get("candle_status") or "").upper()
    if provider_status == "OK" and ltp == "READY" and candle == "READY":
        return True
    return readiness in {"PAPER_READY_WAITING_FOR_SIGNAL", "PAPER_READY_WAITING_FOR_VALID_SIGNAL", "NO_VALID_SETUP_BUT_SYSTEM_READY", "PAPER_ORDER_READY", "PAPER_SESSION_RUNNING"}


def _within_entry_window(cfg: Any, now: datetime | None = None) -> bool:
    now = now or datetime.now(IST)
    raw = str(getattr(cfg, "nse_no_new_entries_after_ist", "15:10") or "15:10").strip()
    try:
        hour, minute = [int(part) for part in raw.split(":", 1)]
        cutoff = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        return now < cutoff
    except Exception:
        return True


def arm_paper_auto_approval_after_startup(
    status: dict,
    live_flags: dict,
    final30_lock: dict | None,
    *,
    disabled: bool = False,
    now: datetime | None = None,
    morning_acceptance: dict[str, Any] | None = None,
) -> dict:
    effective_now = now.astimezone(IST) if isinstance(now, datetime) else datetime.now(IST)
    today = effective_now.date().isoformat()
    cfg = _load_config_reloaded()
    blockers: list[str] = []
    if disabled:
        blockers.append("DISABLED_BY_OPERATOR")
    if not _morning_acceptance_allows_start(morning_acceptance):
        blockers.append("MORNING_ACCEPTANCE_BLOCKED")
    if not live_flags.get("safe"):
        blockers.append("PAPER_SAFETY_FLAGS_UNSAFE")
    if not _provider_ready(status):
        blockers.append("PROVIDER_NOT_READY")
    if not _final30_ready(final30_lock):
        blockers.append("FINAL30_NOT_LOCKED")
    open_positions = _open_positions_count()
    active_orders = _active_orders_count()
    paper_trades = _paper_trades_today()
    if active_orders > 0:
        blockers.append("ACTIVE_ORDERS_PRESENT")
    if open_positions >= _max_open_positions(cfg):
        blockers.append("MAX_OPEN_POSITIONS_REACHED")
    if paper_trades >= _max_trades_per_day(cfg):
        blockers.append("MAX_TRADES_PER_DAY_REACHED")
    if not _within_entry_window(cfg, now=now):
        blockers.append("NO_NEW_ENTRY_CUTOFF_PASSED")

    if blockers:
        from app.runtime_lifecycle_coordinator import block_auto_approval

        block_auto_approval(reason=blockers[0], blockers=blockers, today=today)
        out = {"enabled": False, "status": "STOPPED", "policy": "BLOCKED_UNTIL_GATES_PASS", "reason": blockers[0], "blockers": blockers}
        if "MORNING_ACCEPTANCE_BLOCKED" in blockers:
            out["morning_acceptance_blocker"] = _morning_acceptance_blocker(morning_acceptance)
            out["next_safe_action"] = _morning_acceptance_next_action(morning_acceptance)
        return out

    from app.runtime_lifecycle_coordinator import start_auto_approval_for_active_session

    activated = start_auto_approval_for_active_session(reason="nse_start_safe_daily_startup", today=today)
    if not activated.get("ok"):
        return {
            "enabled": False,
            "status": "STOPPED",
            "policy": "BLOCKED_UNTIL_GATES_PASS",
            "reason": activated.get("reason") or activated.get("status") or "NO_ACTIVE_SESSION_LEASE",
            "blockers": [activated.get("reason") or activated.get("status") or "NO_ACTIVE_SESSION_LEASE"],
            "can_place_paper_order": False,
        }
    return {
        "enabled": True,
        "status": "PAPER_AUTO_APPROVAL_ACTIVE_FOR_TODAY",
        "policy": "AUTO_ENABLED_FOR_PAPER",
        "date": today,
        "can_place_paper_order": True,
        "live_order_enabled": False,
        "allow_live_trading": False,
        "real_broker_order_path_called": False,
        "credentials_printed": False,
    }


def _collect_morning_acceptance_gate() -> dict[str, Any]:
    try:
        from app.morning_acceptance import morning_acceptance_report_to_dict, safe_collect_morning_acceptance_report

        report = safe_collect_morning_acceptance_report(dry_run=True)
        return morning_acceptance_report_to_dict(report)
    except Exception as exc:
        return {
            "final_verdict": "UNKNOWN",
            "can_start_now": False,
            "ready_to_run_paper": False,
            "primary_blocker": "MORNING_ACCEPTANCE_UNAVAILABLE",
            "next_safe_action": "CHECK_RUNTIME_INTEGRATION",
            "error": str(exc)[:160],
        }


def _collect_startup_coordinator_gate() -> dict[str, Any]:
    try:
        from app.startup_coordinator import collect_startup_evidence, decide_startup_state, startup_decision_to_dict

        return startup_decision_to_dict(decide_startup_state(collect_startup_evidence()))
    except Exception as exc:
        return {
            "state": "STARTUP_COORDINATOR_UNAVAILABLE",
            "primary_blocker": "STARTUP_COORDINATOR_UNAVAILABLE",
            "next_action": "CHECK_RUNTIME_INTEGRATION",
            "repair_action": "OPERATOR_REVIEW_REQUIRED",
            "error": str(exc)[:160],
        }


def _morning_acceptance_allows_start(report: dict[str, Any] | None) -> bool:
    if not isinstance(report, dict):
        return False
    return (
        report.get("final_verdict") == "READY_TO_RUN_PAPER"
        and report.get("ready_to_run_paper") is True
        and report.get("can_start_now") is True
        and report.get("should_not_start") is False
    )


def _morning_acceptance_blocker(report: dict[str, Any] | None) -> str:
    if not isinstance(report, dict):
        return "MORNING_ACCEPTANCE_NOT_PROVIDED"
    return str(
        report.get("primary_blocker")
        or report.get("final_verdict")
        or "MORNING_ACCEPTANCE_BLOCKED"
    )


def _morning_acceptance_next_action(report: dict[str, Any] | None) -> str:
    if not isinstance(report, dict):
        return "CHECK_RUNTIME_INTEGRATION"
    return str(report.get("next_safe_action") or "CHECK_RUNTIME_INTEGRATION")


def run_status_summary() -> dict:
    proc = _run(
        ["env", "PYTHONPATH=.", "venv/bin/python", "scripts/status_summary.py"],
        timeout=STATUS_SUMMARY_WRAPPER_TIMEOUT_SECONDS,
    )
    out = _parse_json(proc.get("stdout", ""))
    out["returncode"] = proc.get("returncode")
    if proc.get("returncode") == 124:
        out.update({
            "final_verdict": out.get("final_verdict") or "STATUS_SUMMARY_TIMEOUT",
            "reason": out.get("reason") or "SECTION_TIMEOUT",
            "status_summary_bounded": True,
            "status_summary_wrapper_timeout_seconds": proc.get("timeout_seconds") or STATUS_SUMMARY_WRAPPER_TIMEOUT_SECONDS,
            "status_summary_warning": "status_summary timed out and startup continued with bounded blocker",
        })
    return out


def launch_paper_session_if_safe(
    status: dict,
    live_flags: dict,
    disabled: bool = False,
    final30_lock: dict | None = None,
    morning_acceptance: dict[str, Any] | None = None,
) -> dict:
    if disabled:
        return {"requested": False, "launched": False, "reason": "DISABLED_BY_OPERATOR"}
    if not live_flags.get("safe"):
        return {"requested": False, "launched": False, "reason": "LIVE_FLAGS_UNSAFE"}
    lock_status = ((final30_lock or {}).get("lock") or final30_lock or {}).get("final_30_lock_status") or (final30_lock or {}).get("status")
    if lock_status != "LOCKED":
        return {"requested": False, "launched": False, "reason": "FINAL_30_LOCK_NOT_HEALTHY", "new_entries_allowed": False, "block_reason": "INSUFFICIENT_MORNING_DISCOVERY_BLOCK_NEW_ORDERS"}
    if status.get("safe_next_action") != "RUN_PAPER_SESSION":
        return {
            "requested": False,
            "launched": False,
            "reason": "SAFE_NEXT_ACTION_NOT_RUN_PAPER_SESSION",
            "operator_command": "nse-paper-session --interval-seconds 60",
        }
    if not _morning_acceptance_allows_start(morning_acceptance):
        return {
            "requested": False,
            "launched": False,
            "reason": "MORNING_ACCEPTANCE_BLOCKED",
            "block_reason": _morning_acceptance_blocker(morning_acceptance),
            "next_safe_action": _morning_acceptance_next_action(morning_acceptance),
            "final_verdict": morning_acceptance.get("final_verdict") if isinstance(morning_acceptance, dict) else None,
            "operator_command": "env PYTHONPATH=. venv/bin/python scripts/morning_acceptance_check.py --human",
        }
    from app.runtime_lifecycle_coordinator import start_paper_session

    out = start_paper_session(reason="DAILY_START_GATES_PASSED", activate_approval=False)
    return {
        **out,
        "operator_command": "nse-paper-status",
        "stop_command": "nse-paper-session --stop",
        "legacy_wrapper_delegated": True,
    }


def arm_market_open_supervisor(disabled: bool = False) -> dict:
    if disabled:
        return {"requested": False, "armed": False, "reason": "DISABLED_BY_OPERATOR"}
    if tmux_session_exists(MARKET_OPEN_SUPERVISOR_SESSION):
        return {"requested": True, "armed": True, "already_running": True, "tmux_session": MARKET_OPEN_SUPERVISOR_SESSION}
    proc = start_tmux_session(MARKET_OPEN_SUPERVISOR_SESSION, MARKET_OPEN_SUPERVISOR_COMMAND, timeout=10)
    return {
        "requested": True,
        "armed": proc.returncode == 0,
        "tmux_session": MARKET_OPEN_SUPERVISOR_SESSION,
        "returncode": proc.returncode,
        "stderr": proc.stderr.strip()[:300],
        "command": MARKET_OPEN_SUPERVISOR_COMMAND,
        "log_file": str(ROOT / "logs" / "market_open_supervisor.log"),
    }


def launch_codex_if_requested(open_codex: bool, safety_ok: bool) -> dict:
    if not open_codex:
        return {"requested": False, "launched": False}
    if not safety_ok:
        return {"requested": True, "launched": False, "reason": "SAFETY_CHECK_FAILED"}
    launcher = shutil.which("nse-codex")
    if not launcher:
        return {"requested": True, "launched": False, "reason": "NSE_CODEX_COMMAND_MISSING"}
    subprocess.Popen([launcher], cwd=ROOT)
    return {"requested": True, "launched": True, "launcher": launcher, "raw_codex_used": False}


def final_verdict(live_flags: dict, stale_blocked: bool, canary: dict, status: dict, paper_entry_gate: dict | None = None) -> str:
    if not live_flags.get("safe"):
        return "BLOCKED_WITH_CLEAR_REASON"
    if stale_blocked:
        return "STALE_PAPER_POSITION_REVIEW_REQUIRED"
    cverdict = canary.get("final_verdict")
    if cverdict in {"WAIT_FOR_MARKET_OPEN", "PROVIDER_COOLDOWN_ACTIVE"}:
        return cverdict
    if status.get("final_verdict") in {"MARKET_CLOSED_SAFE", "HOLIDAY_SAFE", "PAPER_READY_WAITING_FOR_SIGNAL", "PAPER_READY_WAITING_FOR_VALID_SIGNAL", "NO_VALID_SETUP_BUT_SYSTEM_READY", "SYSTEM_READY_NO_TRADE", "PAPER_ORDER_READY", "PAPER_SESSION_RUNNING"}:
        return status.get("final_verdict")
    if cverdict in {"SKIPPED", "CANARY_DATA_OK", "CANARY_DATA_PARTIAL"}:
        if paper_entry_gate and not paper_entry_gate.get("safe"):
            return "DAILY_START_BLOCKED_BY_PAPER_ENTRY_GATE"
        return "DAILY_START_READY"
    if paper_entry_gate and not paper_entry_gate.get("safe"):
        return "DAILY_START_BLOCKED_BY_PAPER_ENTRY_GATE"
    return status.get("final_verdict") or cverdict or "DAILY_START_READY"


def run_daily_start(args: argparse.Namespace) -> dict:
    confirm_root()
    confirm_venv()
    checkpoint = create_checkpoint()
    env_backup = None
    credential_updated = False
    credential_result: dict[str, Any] = {"credential_updated": False, "validated": True, "reason": "SKIPPED"}
    if not args.skip_token:
        credential_result = collect_credentials()
        credential_updated = bool(credential_result.get("credential_updated"))
        env_backup_raw = credential_result.get("env_backup_path")
        env_backup = Path(str(env_backup_raw)) if env_backup_raw else None
        if not credential_result.get("validated"):
            return {
                "root": str(ROOT),
                "mode": "PAPER",
                "credential_updated": credential_updated,
                "credential_state": credential_result.get("credential_state"),
                "backup_path": str(checkpoint),
                "env_backup_path": str(env_backup) if env_backup else None,
                "final_verdict": "BLOCKED_WITH_CLEAR_REASON",
                "blocker": credential_result.get("reason") or "DHAN_CREDENTIALS_REQUIRED",
                "next_safe_command": credential_result.get("next_safe_command") or "venv/bin/python -m app.dhan_credentials_cli",
            }

    force_result = force_paper_mode()
    live_flags = verify_live_flags()
    if not live_flags.get("safe"):
        return {
            "root": str(ROOT),
            "mode": live_flags.get("trading_mode"),
            "live_flags": live_flags,
            "credential_updated": credential_updated,
            "backup_path": str(checkpoint),
            "env_backup_path": str(env_backup) if env_backup else None,
            "final_verdict": "BLOCKED_WITH_CLEAR_REASON",
            "blocker": "LIVE_FLAGS_UNSAFE",
        }

    legacy_cleanup = cleanup_legacy_runtime()
    if legacy_cleanup.get("cleanup_result") in {"RED_ESCALATE", "BLACK_HALT"}:
        return {
            "root": str(ROOT),
            "mode": live_flags.get("trading_mode"),
            "live_flags": live_flags,
            "credential_updated": credential_updated,
            "backup_path": str(checkpoint),
            "env_backup_path": str(env_backup) if env_backup else None,
            "LEGACY_RUNTIME_CLEANUP": legacy_cleanup,
            "final_verdict": "BLOCKED_WITH_CLEAR_REASON",
            "blocker": "LEGACY_RUNTIME_CONFLICT_UNSAFE_TO_CLEAN",
            "next_safe_command": legacy_cleanup.get("next_operator_command") or "nse-auto-healer --status",
        }

    # `nse-start` is the single normal operator start intent.  The intent is
    # date-scoped and idempotent and is the only normal path allowed to clear
    # a previous operator stop fence before the supervisor is armed.
    from app.runtime_lifecycle_coordinator import authorize_start_intent

    start_intent = authorize_start_intent(
        reason="nse_start_daily_operator_intent",
        requested_by="daily_start",
    )

    rollover = daily_session_rollover()
    eod = run_eod_reconcile()
    stale = stale_paper_positions()
    reset = None
    stale_blocked = bool(stale)
    if stale and args.reset_stale_paper:
        reset = reset_stale_paper_positions()
        stale = stale_paper_positions()
        stale_blocked = bool(stale)
        eod = run_eod_reconcile()

    if stale_blocked:
        status = run_status_summary()
        return {
            "root": str(ROOT),
            "mode": live_flags.get("trading_mode"),
            "live_flags": live_flags,
            "credential_updated": credential_updated,
            "backup_path": str(checkpoint),
            "env_backup_path": str(env_backup) if env_backup else None,
            "paper_reconcile": eod,
            "LEGACY_RUNTIME_CLEANUP": legacy_cleanup,
            "stale_open_paper_positions": [{"symbol": p.get("symbol"), "order_id": p.get("order_id")} for p in stale],
            "paper_auto_approval": status.get("paper_auto_approval"),
            "final_verdict": "STALE_PAPER_POSITION_REVIEW_REQUIRED",
            "next_safe_command": "env PYTHONPATH=. venv/bin/python scripts/daily_start.py --skip-token --reset-stale-paper",
        }

    restart = restart_engine()
    checks = run_local_checks()
    budget = run_dhan_budget()
    canary = run_canary_if_enabled(not args.no_canary)
    final30_lock = {"final_30_lock_status": "NOT_CHECKED"}
    adaptive = {}
    try:
        from app.exchange_calendar import calendar_status
        from app.universe_discovery import final_30_lock_status
        from app.adaptive_universe import adaptive_status, build_active_universe, load_base_universe

        cfg = load_config()
        base = load_base_universe(cfg)
        cal = calendar_status(getattr(cfg, "dhan_exchange_segment", "NSE_EQ"))
        final30_lock = final_30_lock_status()
        if final30_lock.get("final_30_lock_status") != "LOCKED" and bool(cal.get("market_open")):
            build_active_universe(cfg)
        adaptive = adaptive_status(cfg)
        adaptive["base_universe_status"] = base.get("base_universe_status") or base.get("status")
    except Exception as exc:
        final30_lock = {"final_30_lock_status": "ERROR", "error": str(exc)[:160]}
        adaptive = {"universe_mode": "SAFE_BLOCKED", "exact_blocker": str(exc)[:160]}
    monday = run_monday_validation_if_safe(canary)
    status = run_status_summary()
    live_flags = verify_live_flags()
    paper_entry_gate = paper_entry_allowed()
    morning_acceptance = _collect_morning_acceptance_gate()
    startup_coordinator = _collect_startup_coordinator_gate()
    paper_session = launch_paper_session_if_safe(
        status,
        live_flags,
        disabled=bool(getattr(args, "no_paper_session", False)),
        final30_lock=final30_lock,
        morning_acceptance=morning_acceptance,
    )
    auto_approval = arm_paper_auto_approval_after_startup(
        status,
        live_flags,
        final30_lock,
        disabled=bool(getattr(args, "no_paper_session", False)),
        morning_acceptance=morning_acceptance,
    )
    safety_ok = bool(live_flags.get("safe"))
    codex = launch_codex_if_requested(args.open_codex, safety_ok)
    positions = checks.get("/positions") if isinstance(checks, dict) else []
    open_positions = [p for p in positions if isinstance(p, dict) and str(p.get("status", "")).upper() == "OPEN"] if isinstance(positions, list) else []
    verdict = final_verdict(live_flags, False, canary, status, paper_entry_gate=paper_entry_gate)
    if verdict in {"WAIT_FOR_MARKET_OPEN", "MARKET_CLOSED_SAFE"}:
        next_safe = "env PYTHONPATH=. venv/bin/python scripts/monday_market_validation.py --paper --no-auto-approval"
    elif verdict == "PROVIDER_COOLDOWN_ACTIVE":
        next_safe = "env PYTHONPATH=. venv/bin/python scripts/dhan_budget_status.py"
    elif status.get("paper_readiness") == "PAPER_ORDER_READY":
        next_safe = "nse-paper-check"
    else:
        next_safe = "env PYTHONPATH=. venv/bin/python scripts/status_summary.py"

    coordinator_repairable = startup_coordinator.get("repair_action") in {
        "RUN_PROVIDER_WARMUP",
        "RUN_FINAL30_DISCOVERY",
        "RUN_FINAL30_LTP_REFRESH",
        "RUN_FINAL30_CANDLE_HYDRATION",
        "RUN_FINAL30_TRADE_DATA_REBUILD",
        "RUN_FINAL30_REPLACEMENT",
        "START_PAPER_SESSION",
        "WAIT_FOR_MARKET_OPEN",
    }
    supervisor = arm_market_open_supervisor(disabled=bool(getattr(args, "no_market_open_supervisor", False))) if verdict in {"WAIT_FOR_MARKET_OPEN", "MARKET_CLOSED_SAFE", "DAILY_START_READY"} or coordinator_repairable or str(status.get("market_status") or "").upper() != "MARKET_OPEN" else {"requested": False, "armed": False, "reason": "MARKET_ALREADY_OPEN_OR_NOT_NEEDED"}

    return {
        "root": str(ROOT),
        "mode": live_flags.get("trading_mode"),
        "live_flags": live_flags,
        "credential_updated": credential_updated,
        "backup_path": str(checkpoint),
        "env_backup_path": str(env_backup) if env_backup else None,
        "paper_reconcile": eod,
        "daily_session_rollover": rollover,
        "stale_paper_reset": reset,
        "engine_restart": {"returncode": restart.get("returncode"), "runtime_ready_after_restart": restart.get("runtime_ready_after_restart")},
        "local_checks": {
            "readiness": (checks.get("/readiness", {}).get("status") or checks.get("/readiness", {}).get("final_status")) if isinstance(checks.get("/readiness"), dict) else None,
            "runtime": checks.get("/paperclip/runtime/health", {}).get("runtime_status") if isinstance(checks.get("/paperclip/runtime/health"), dict) else None,
        },
        "market_status": canary.get("market_status") or status.get("market_status"),
        "dhan_cooldown": {
            "cooldown_until": budget.get("cooldown_until"),
            "safe_to_call_dhan_now": budget.get("safe_to_call_dhan_now"),
        },
        "ltp_status": status.get("ltp_status"),
        "candle_status": status.get("candle_status"),
        "dynamic_universe_status": status.get("dynamic_universe_count"),
        "paper_readiness": status.get("paper_readiness"),
        "paper_entry_allowed": {
            "safe": paper_entry_gate.get("safe"),
            "blockers": paper_entry_gate.get("blockers"),
            "safety_blocks": paper_entry_gate.get("safety_blockers"),
            "paper_transaction_blocker": paper_entry_gate.get("paper_transaction_blocker"),
            "runtime_schema_blockers": paper_entry_gate.get("runtime_schema_blockers"),
            "runtime_contradictions": paper_entry_gate.get("runtime_contradictions"),
        },
        "paper_auto_approval": auto_approval.get("status") if auto_approval.get("enabled") else "STOPPED",
        "paper_auto_approval_policy": auto_approval.get("policy"),
        "paper_auto_approval_reason": auto_approval.get("reason"),
        "paper_auto_approval_blockers": auto_approval.get("blockers", []),
        "paper_session": paper_session,
        "morning_acceptance": {
            "final_verdict": morning_acceptance.get("final_verdict"),
            "can_start_now": morning_acceptance.get("can_start_now"),
            "ready_to_run_paper": morning_acceptance.get("ready_to_run_paper"),
            "primary_blocker": morning_acceptance.get("primary_blocker"),
            "next_safe_action": morning_acceptance.get("next_safe_action"),
        },
        "startup_coordinator": startup_coordinator,
        "runtime_start_intent": start_intent,
        "market_open_supervisor": supervisor,
        "LEGACY_RUNTIME_CLEANUP": legacy_cleanup,
        "day_controller": _day_controller_status(),
        "morning_discovery": final30_lock,
        "adaptive_universe": adaptive,
        **adaptive,
        "operator_summary": {
            "MORNING_DISCOVERY": {
                "universe_count": final30_lock.get("total_universe_count") or ((final30_lock.get("discovery_result") or {}).get("total_universe_count")) or ((final30_lock.get("lock") or {}).get("total_universe_count")),
                "scanned": final30_lock.get("symbols_scanned") or ((final30_lock.get("discovery_result") or {}).get("symbols_scanned")) or ((final30_lock.get("lock") or {}).get("symbols_scanned")),
                "progress": final30_lock.get("discovery_progress_percent") or ((final30_lock.get("discovery_result") or {}).get("discovery_progress_percent")),
                "final_30_status": ((final30_lock.get("lock") or final30_lock).get("final_30_lock_status") if isinstance(final30_lock, dict) else None) or final30_lock.get("status"),
                "final_30_count": ((final30_lock.get("lock") or final30_lock).get("final_30_count") if isinstance(final30_lock, dict) else None),
                "final_30_symbols": ((final30_lock.get("lock") or final30_lock).get("final_30_symbols") if isinstance(final30_lock, dict) else []),
                "provider_status": final30_lock.get("provider_status") or ((final30_lock.get("discovery_result") or {}).get("provider_status")),
                "dhan_budget_status": final30_lock.get("dhan_budget_status") or ((final30_lock.get("discovery_result") or {}).get("dhan_budget_status")),
                "next_action": final30_lock.get("next_action"),
            },
            "ADAPTIVE_UNIVERSE": adaptive,
            "PAPER_SESSION": {
                "tmux_session": paper_session.get("tmux_session") or ("started" if paper_session.get("launched") else "not_started"),
                "current_status": paper_session.get("status") or paper_session.get("reason"),
                "open_positions": len(open_positions),
                "paper_trades_today": status.get("paper_trades_today"),
                "new_entries_allowed": paper_session.get("reason") != "FINAL_30_LOCK_NOT_HEALTHY",
                "block_reason": paper_session.get("block_reason") or paper_session.get("reason"),
            },
            "SAFETY": {
                "trading_mode": live_flags.get("trading_mode"),
                "LIVE_NOT_ALLOWED": live_flags.get("safe"),
                "live_order_enabled": live_flags.get("live_order_enabled"),
                "allow_live_trading": live_flags.get("allow_live_trading"),
                "paper_auto_approval": auto_approval.get("status") if auto_approval.get("enabled") else "STOPPED",
                "paper_auto_approval_policy": auto_approval.get("policy"),
                "paper_entry_allowed_safe": paper_entry_gate.get("safe"),
                "paper_entry_allowed_blockers": paper_entry_gate.get("blockers"),
                "morning_acceptance_final_verdict": morning_acceptance.get("final_verdict"),
                "morning_acceptance_primary_blocker": morning_acceptance.get("primary_blocker"),
                "morning_acceptance_next_safe_action": morning_acceptance.get("next_safe_action"),
                "real_broker_order_path_called": False,
                "credentials_printed": False,
            },
        },
        "open_positions_count": len(open_positions),
        "canary": canary,
        "final_30_lock": final30_lock,
        "monday_validation": monday,
        "codex": codex,
        "final_verdict": verdict,
        "next_safe_command": "nse-market-open-validation --paper --hydrate-and-validate" if supervisor.get("armed") else startup_coordinator.get("next_action") or next_safe,
        "paper_session_command": "nse-paper-session --interval-seconds 60",
        "paper_status_command": "nse-paper-status",
    }


def _day_controller_status() -> dict:
    try:
        from app.day_controller import status

        out = status()
        return {
            "controller_status": out.get("controller_status"),
            "health_classification": out.get("health_classification"),
            "day_state": out.get("day_state"),
            "current_blockers": out.get("current_blockers"),
            "next_safe_command": out.get("next_safe_command"),
        }
    except Exception as exc:
        return {"controller_status": "UNAVAILABLE", "reason": str(exc)[:160]}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="One-command daily PAPER startup for NSE trading engine.")
    parser.add_argument("--open-codex", action="store_true")
    parser.add_argument("--skip-token", action="store_true")
    parser.add_argument("--reset-stale-paper", action="store_true")
    parser.add_argument("--no-canary", action="store_true")
    parser.add_argument("--no-paper-session", action="store_true")
    parser.add_argument("--no-market-open-supervisor", action="store_true")
    args = parser.parse_args(argv)
    try:
        out = run_daily_start(args)
    except Exception as exc:
        out = {"final_verdict": "BLOCKED_WITH_CLEAR_REASON", "blocker": str(exc)}
        _safe_print(out)
        return 1
    _safe_print(out)
    return 0 if out.get("final_verdict") not in {"BLOCKED_WITH_CLEAR_REASON", "STALE_PAPER_POSITION_REVIEW_REQUIRED"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
