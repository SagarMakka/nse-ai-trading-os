#!/usr/bin/env python3
from __future__ import annotations

import argparse
import getpass
import importlib
import json
import os
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
EXPECTED_ROOT = Path("/root/nse-trading-engine")
IST = ZoneInfo("Asia/Kolkata")

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.morning_truth_state import MorningTruthState, canonical_final30_state, resolve_truth, format_final_dashboard
from app.market_phase_machine import market_phase_from_calendar, transition, next_safe_command_for_phase
from app.nse_time import is_market_open_window
from app.autofix_engine import PlaybookResult, fix_pythonpath
from app.universe_discovery import final_30_lock_status
from app import storage
from app.storage import read_json, write_json
from app.startup_control_plane import canonicalize_active_runtime, canonical_mission_verdict, canonical_next_action, environment_state_from_checks, retry_policy
from app.runtime_truth_command_unification import collect_and_render_truth, is_green_forbidden
from app.candle_evidence import current_session_completed_candles
from app.symbol_ltp_freshness import evaluate_symbol_ltp_freshness


BASE = "http://127.0.0.1:8080"
STARTUP_RUN_FILE = "startup_run_state.json"


def _strict_cache_ltp_count(
    symbols: list[str],
    cache: dict[str, Any] | None,
    *,
    now: datetime | None = None,
) -> int:
    now_utc = now or datetime.now(timezone.utc)
    return sum(
        1
        for symbol in symbols
        if evaluate_symbol_ltp_freshness(symbol, cache, now=now_utc).get("fresh")
    )


def _strict_cache_candle_count(
    symbols: list[str],
    cache: dict[str, Any] | None,
    *,
    now: datetime | None = None,
    required_count: int = 5,
) -> int:
    cache = cache if isinstance(cache, dict) else {}
    nested = cache.get("candles") if isinstance(cache.get("candles"), dict) else cache
    now_utc = now or datetime.now(timezone.utc)
    return sum(
        1
        for symbol in symbols
        if current_session_completed_candles(
            nested.get(str(symbol).upper()) if isinstance(nested, dict) else None,
            now=now_utc,
        )["count"] >= required_count
    )


def write_startup_checkpoint(
    *,
    run_id: str,
    last_completed_stage: str,
    blocked_stage: str | None = None,
    blocker: str | None = None,
    next_action: str,
    dry_run: bool = False,
) -> dict[str, Any]:
    record = {
        "run_id": run_id,
        "last_completed_stage": last_completed_stage,
        "blocked_stage": blocked_stage,
        "blocker": blocker,
        "next_action": canonical_next_action(next_action),
        "timestamp": datetime.now(IST).isoformat(),
    }
    if not dry_run:
        write_json(STARTUP_RUN_FILE, record)
    return record


def bounded_retry(
    state: str,
    operation,
    ready,
    *,
    sleep_fn=time.sleep,
) -> dict[str, Any]:
    policy = retry_policy(state)
    if policy is None:
        return {"status": "MANUAL_ACTION_REQUIRED", "attempts": 0, "reason": "NO_RETRY_POLICY"}
    last: Any = None
    for attempt in range(1, policy.max_attempts + 1):
        last = operation()
        if ready(last):
            return {"status": "READY", "attempts": attempt, "result": last}
        if attempt < policy.max_attempts:
            sleep_fn(policy.delay(attempt))
    return {
        "status": "MANUAL_ACTION_REQUIRED",
        "attempts": policy.max_attempts,
        "reason": policy.manual_escalation_condition,
        "result": last,
    }


def credential_hygiene_warning() -> dict:
    return {
        "count": None,
        "warning": None,
        "blocking": False,
        "inspection_skipped": "SECRET_FILE_INSPECTION_FORBIDDEN",
    }


def _json_default(value):
    return str(value)


def _safe_print(data: dict) -> None:
    print(json.dumps(data, indent=2, default=_json_default))


def _run(cmd: list[str], *, timeout: int = 120) -> dict:
    proc = subprocess.run(cmd, cwd=ROOT, text=True, capture_output=True, timeout=timeout)
    return {
        "returncode": proc.returncode,
        "stdout": proc.stdout.strip()[:2000],
        "stderr": proc.stderr.strip()[:1000],
    }


def _parse_json(text: str):
    try:
        return json.loads(text or "{}")
    except Exception:
        return {"raw": text[:300]}


def _load_config_reloaded():
    from app.config import load_config
    try:
        # Preserve credentials supplied securely to this startup process.
        return load_config(reload_env=False)
    except TypeError:
        return load_config()


def _env_map() -> dict[str, str]:
    return dict(os.environ)


def _read_file_json(path: str):
    filepath = ROOT / "data" / path
    if not filepath.exists():
        return None
    try:
        return json.loads(filepath.read_text())
    except Exception:
        return None


def phase0_hard_safety_boot() -> dict:
    """Phase 0: Assert PAPER mode, live flags false, no live paths."""
    cfg = _load_config_reloaded()
    trading_mode = str(cfg.trading_mode).upper()
    allow_live_trading = bool(cfg.allow_live_trading)
    live_order_enabled = bool(cfg.dhan_live_order_enabled)
    live_not_allowed = trading_mode == "PAPER" and not allow_live_trading and not live_order_enabled

    mode_state = _read_file_json("mode_state.json") or {}
    mode_state_mode = str(mode_state.get("TRADING_MODE", "")).upper()

    safety = {
        "trading_mode": trading_mode,
        "mode_state_mode": mode_state_mode,
        "LIVE_NOT_ALLOWED": live_not_allowed,
        "live_order_enabled": live_order_enabled,
        "allow_live_trading": allow_live_trading,
        "real_broker_order_path_called": False,
        "credentials_printed": False,
    }
    credentials_present = bool(getattr(cfg, "dhan_client_id", "")) and bool(getattr(cfg, "dhan_access_token", ""))

    blockers = []
    if trading_mode != "PAPER":
        blockers.append(f"TRADING_MODE={trading_mode}, expected PAPER")
    if mode_state_mode not in ("", "PAPER", None):
        blockers.append(f"MODE_STATE={mode_state_mode}, expected PAPER")
    if not live_not_allowed:
        blockers.append("LIVE_NOT_ALLOWED is not true")
    if live_order_enabled:
        blockers.append(f"live_order_enabled={live_order_enabled}")
    if allow_live_trading:
        blockers.append(f"allow_live_trading={allow_live_trading}")

    try:
        from app.dhan_broker import DhanPaperBroker
        broker = DhanPaperBroker(cfg)
        if getattr(broker, "_real_order_path", None) or getattr(broker, "real_broker_order_path_called", False):
            blockers.append("REAL_BROKER_ORDER_PATH_REACHABLE")
    except Exception:
        pass

    safe = len(blockers) == 0
    return {"safe": safe, "blockers": blockers, "safety": safety, "dhan_credentials_present": credentials_present}


def _required_dependency_imports() -> list[str]:
    """Return import names for pinned runtime dependencies."""
    req = ROOT / "requirements.txt"
    package_to_import = {
        "python-dotenv": "dotenv",
        "websocket-client": "websocket",
    }
    if not req.is_file():
        return ["dotenv", "requests", "fastapi", "uvicorn", "websocket"]
    seen_files: set[Path] = set()
    imports: list[str] = []

    def collect(path: Path) -> None:
        if path in seen_files or not path.is_file():
            return
        seen_files.add(path)
        for raw in path.read_text().splitlines():
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("-r "):
                collect((path.parent / line.split(None, 1)[1]).resolve())
                continue
            package = line.split("==", 1)[0].split(">=", 1)[0].split("<=", 1)[0].strip()
            if not package:
                continue
            imports.append(package_to_import.get(package, package.replace("-", "_")))

    collect(req.resolve())
    return list(dict.fromkeys(imports))


def phase1_environment_check(*, dry_run: bool = False) -> dict:
    """Phase 1: Check and repair environment/dependencies."""
    results = {}

    if ROOT != EXPECTED_ROOT:
        results["root_mismatch"] = f"expected {EXPECTED_ROOT}, got {ROOT}"
        return {"results": results, "blocker": True}
    results["root"] = str(ROOT)

    venv_python = ROOT / "venv/bin/python"
    if not venv_python.exists():
        results["venv_missing"] = True
        return {"results": results, "blocker": True}
    results["venv"] = str(venv_python)

    fp = "DRY_RUN_SKIPPED" if dry_run else fix_pythonpath().status
    results["pythonpath"] = fp

    checks = {}
    for mod in _required_dependency_imports():
        try:
            importlib.import_module(mod)
            checks[mod] = "OK"
        except ImportError:
            checks[mod] = "MISSING"
    results["imports"] = checks
    missing_dependencies = [name for name, status in checks.items() if status == "MISSING"]

    tmux_proc = _run(["which", "tmux"], timeout=5)
    results["tmux"] = "OK" if tmux_proc["returncode"] == 0 else "MISSING"

    curl_proc = _run(["which", "curl"], timeout=5)
    results["curl"] = "OK" if curl_proc["returncode"] == 0 else "MISSING"

    log_dir = ROOT / "logs"
    data_dir = ROOT / "data"
    reports_dir = ROOT / "reports"
    permission_denied = False
    for d in [log_dir, data_dir, reports_dir]:
        if not d.exists() and not dry_run:
            try:
                d.mkdir(parents=True, exist_ok=True)
            except PermissionError:
                permission_denied = True
    results["dirs"] = {
        "logs": log_dir.exists(),
        "data": data_dir.exists(),
        "reports": reports_dir.exists(),
    }

    try:
        import shutil
        usage = shutil.disk_usage(ROOT)
        free_gb = usage.free / (1024 ** 3)
        results["disk_free_gb"] = round(free_gb, 1)
        disk_free_bytes = usage.free
    except Exception:
        results["disk_free_gb"] = "UNKNOWN"
        disk_free_bytes = None

    import shutil
    installed_wrapper = shutil.which("nse-provider-diagnose")
    results["provider_diagnose_wrapper"] = {
        "installed": bool(installed_wrapper),
        "repo_wrapper_exists": (ROOT / "nse-provider-diagnose").is_file(),
        "install_command": "sudo scripts/install_cli_wrappers.sh",
    }

    try:
        from app.exchange_calendar import calendar_status
        cal = calendar_status("NSE_EQ")
        results["calendar"] = {
            "market_open": cal.get("market_open"),
            "calendar_status": cal.get("calendar_status"),
            "market_session_status": cal.get("market_session_status"),
            "market_status": cal.get("market_status") or cal.get("calendar_status"),
            "market_holiday": cal.get("market_holiday"),
            "time_ist": cal.get("time_ist"),
        }
    except Exception as e:
        results["calendar"] = {"error": str(e)[:200]}

    now = datetime.now(IST)
    results["system_time"] = now.isoformat()
    results["session_date"] = now.date().isoformat()
    pinned_repairable = bool(
        (ROOT / "requirements.txt").is_file()
        and set(missing_dependencies).issubset(set(_required_dependency_imports()))
    )
    environment_state = environment_state_from_checks({
        "disk_free_bytes": disk_free_bytes,
        "permission_denied": permission_denied,
        "tmux_available": tmux_proc["returncode"] == 0,
        "pythonpath_valid": fp not in {"FAILED", "ERROR"},
        "cli_wrapper_valid": bool(installed_wrapper or (ROOT / "nse-provider-diagnose").is_file()),
        "missing_dependencies": missing_dependencies,
        "pinned_requirements_available": pinned_repairable,
    })
    dependency_repair = None
    if environment_state == "MISSING_DEPENDENCY_REPAIRABLE":
        environment_state = "MISSING_DEPENDENCY_MANUAL"
    results["environment_state"] = environment_state
    results["dependency_repair"] = dependency_repair
    manual_actions = {
        "DISK_FULL": "Fix disk space manually: free at least 1GB on /root",
        "PERMISSION_DENIED": "Fix directory permissions under /root/nse-trading-engine manually",
        "TMUX_UNAVAILABLE": "Install tmux manually, then run nse-start-now",
        "PYTHONPATH_INVALID": "Repair PYTHONPATH manually, then run nse-start-now",
        "CLI_WRAPPER_INVALID": "Run sudo scripts/install_cli_wrappers.sh",
        "MISSING_DEPENDENCY_MANUAL": "Install pinned project dependencies, then run nse-start-now",
    }
    blocker = environment_state in manual_actions
    return {
        "results": results,
        "blocker": blocker,
        "environment_state": environment_state,
        "next_action": manual_actions.get(environment_state),
    }


def phase2_previous_day_cleanup(*, dry_run: bool = False) -> dict:
    """Phase 2: Archive previous-day runtime, clear stale state."""
    today = datetime.now(IST).date().isoformat()
    archives = []
    actions = []

    def safe_archive(filename: str) -> bool:
        src = ROOT / "data" / filename
        if src.exists():
            if dry_run:
                archives.append(filename)
                return True
            try:
                archive_dir = ROOT / "data" / "backups" / f"pre_start_{today}"
                archive_dir.mkdir(parents=True, exist_ok=True)
                import shutil
                shutil.copy2(str(src), str(archive_dir / filename))
                archives.append(filename)
                return True
            except Exception:
                return False
        return False

    reset_files = [
        "paper_session_state.json",
        "market_open_discovery.json",
        "market_open_discovery_progress.json",
        "partial_discovery_candidates.json",
        "dhan_market_snapshot.json",
    ]
    for fname in reset_files:
        safe_archive(fname)

    positions = _read_file_json("positions.json") or []
    open_positions = [p for p in positions if isinstance(p, dict) and str(p.get("status", "")).upper() == "OPEN"] if isinstance(positions, list) else []

    if len(open_positions) == 0 and not dry_run:
        paper_state = _read_file_json("paper_session_state.json")
        if paper_state and str(paper_state.get("status", "")).upper() in ("PAPER_SESSION_ROLLED_OVER_PREOPEN", "PAPER_SESSION_STOPPED_MARKET_CLOSED", "EOD_RECONCILED"):
            write_json("paper_session_state.json", {"status": "INIT", "date": today, "updated_at": datetime.now(IST).isoformat()})
            actions.append("reset_stopped_paper_session")

    lock_path = ROOT / "data" / "paper_session.lock"
    if lock_path.exists() and len(open_positions) == 0:
        if dry_run:
            actions.append("would_clear_stale_lock")
        else:
            try:
                lock_path.unlink()
                actions.append("cleared_stale_lock")
            except Exception:
                pass

    if dry_run:
        return {
            "dry_run": True,
            "archives": archives,
            "actions": actions,
            "open_positions_count": len(open_positions),
            "open_positions": open_positions,
        }

    provider_state = _read_file_json("dhan_provider_state.json")
    if provider_state and provider_state.get("cooldown_active"):
        cooldown_until = provider_state.get("cooldown_until")
        if cooldown_until:
            try:
                until = datetime.fromisoformat(str(cooldown_until).replace("Z", "+00:00"))
                if datetime.now(IST).astimezone(until.tzinfo) >= until:
                    provider_state["cooldown_active"] = False
                    provider_state["cooldown_until"] = None
                    write_json("dhan_provider_state.json", provider_state)
                    actions.append("cleared_expired_cooldown")
            except Exception:
                pass

    war_session = _read_file_json("war_room_session.json")
    if war_session and str(war_session.get("phase", "")).upper() in ("PREOPEN_WAIT", "PRE_MARKET_CHECK"):
        war_session["phase"] = "HISTORICAL_NON_BLOCKING"
        war_session["archived_at"] = datetime.now(IST).isoformat()
        write_json("war_room_session.json", war_session)
        actions.append("archived_stale_war_room")

    return {
        "archives": archives,
        "actions": actions,
        "open_positions_count": len(open_positions),
        "open_positions": open_positions,
    }


def phase3_credential_collection(skip_token: bool = False) -> dict:
    """Collect credentials into this startup process without persisting secrets."""
    if skip_token:
        return {"credential_updated": False, "validated": False, "reason": "SKIPPED"}

    cfg = _load_config_reloaded()
    has_client_id = bool(getattr(cfg, "dhan_client_id", ""))
    has_token = bool(getattr(cfg, "dhan_access_token", ""))

    from app.dhan_auth import token_expiry_status

    expiry = token_expiry_status(getattr(cfg, "dhan_access_token", ""))
    if has_client_id and has_token and expiry.get("status") != "EXPIRED":
        return {
            "credential_updated": False,
            "validated": True,
            "reason": "ALREADY_PRESENT",
            "credential_state": "VALID",
        }

    print("Dhan credentials required.")
    client_id = input("Dhan client ID: ").strip()
    token = getpass.getpass("Dhan access token: ").strip()

    if not client_id or not token:
        return {"credential_updated": False, "validated": False, "reason": "INPUT_EMPTY"}

    prompted_expiry = token_expiry_status(token)
    if token.count(".") != 2 or prompted_expiry.get("status") == "EXPIRED":
        return {
            "credential_updated": False,
            "validated": False,
            "reason": "INVALID_SECURE_INPUT",
            "credential_state": "INVALID_MANUAL_ACTION",
        }

    os.environ["DHAN_CLIENT_ID"] = client_id
    os.environ["DHAN_ACCESS_TOKEN"] = token

    return {
        "credential_updated": True,
        "validated": True,
        "reason": "SECURE_PROCESS_ENV_UPDATED",
        "credential_state": "VALID",
        "resume_stage": "PROVIDER_WARMUP",
        "secrets_persisted": False,
        "credentials_printed": False,
    }


def phase4_api_check(*, dry_run: bool = False) -> dict:
    """Phase 4: Check and manage API/runtime."""
    api_pid_path = ROOT / "data" / "api.pid"
    api_running = False
    api_pid = None
    if api_pid_path.exists():
        try:
            api_pid = int(api_pid_path.read_text().strip())
            proc = _run(["kill", "-0", str(api_pid)], timeout=5)
            api_running = proc["returncode"] == 0
        except Exception:
            pass

    tmux_result = _run(["tmux", "has-session", "-t", "tradingengine"], timeout=5)
    tmux_active = tmux_result["returncode"] == 0

    port_occupied = False
    try:
        port_check = _run(["curl", "-s", "-o", "/dev/null", "-w", "%{http_code}", f"{BASE}/paperclip/runtime/health"], timeout=5)
        port_occupied = port_check["stdout"].strip() in ("200", "404", "500", "503")
    except Exception:
        pass

    return {
        "dry_run": dry_run,
        "api_running": api_running,
        "api_pid": api_pid,
        "tmux_active": tmux_active,
        "port_occupied": port_occupied,
        "duplicate_session_blocked": bool(tmux_active and not api_running),
        "manual_repair_command": "tmux kill-session -t tradingengine" if tmux_active and not api_running else None,
    }


def phase5_final30_check() -> dict:
    """Phase 5: Check Final30 lock and provider readiness."""
    today = datetime.now(IST).date().isoformat()
    final30 = final_30_lock_status(today)
    lock_status = final30.get("final_30_lock_status") or final30.get("status")
    symbols = final30.get("final_30_symbols") or final30.get("symbols") or []
    count = int(final30.get("final_30_count") or len(symbols) or 0)

    try:
        from app.dhan_market_data import provider_readiness_state

        provider_state = provider_readiness_state(_load_config_reloaded(), symbols=list(symbols))
    except Exception:
        provider_state = _read_file_json("dhan_provider_state.json") or {}
    provider_status = provider_state.get("provider_status")
    provider_readiness = provider_state.get("provider_readiness_state")

    ltp_cache = _read_file_json("dhan_ltp_cache.json") or {}
    fresh_ltp_count = (
        int(provider_state.get("fresh_ltp_count") or 0)
        if "fresh_ltp_count" in provider_state
        else _strict_cache_ltp_count(list(symbols), ltp_cache)
    )

    candle_cache = _read_file_json("dhan_candle_cache.json") or {}
    fresh_candle_count = (
        int(provider_state.get("fresh_candle_count") or 0)
        if "fresh_candle_count" in provider_state
        else _strict_cache_candle_count(list(symbols), candle_cache)
    )

    locked = (
        lock_status == "LOCKED"
        and str(final30.get("date") or final30.get("trading_date") or "") == today
        and count == 30
        and str(final30.get("final_30_health") or final30.get("health") or "").upper() in {"OK", "HEALTHY"}
        and int(final30.get("runtime_scan_symbols_count") or 0) == 30
    )
    provider_ok = provider_status == "OK" and provider_readiness in ("CORE_DATA_READY", "PROVIDER_READY", "PROVIDER_FRESH_ENOUGH")
    trade_data: dict[str, Any] = {}
    if locked and symbols:
        try:
            from app.final30_hydration import final30_trade_data_preflight

            trade_data = final30_trade_data_preflight(list(symbols), _load_config_reloaded())
        except Exception as exc:
            trade_data = {
                "final30_trade_data_status": "FINAL30_NOT_TRADE_READY",
                "exact_blocker": "FINAL30_TRADE_DATA_PREFLIGHT_FAILED",
                "error": str(exc)[:160],
            }

    return {
        "locked": locked,
        "count": count,
        "lock_status": lock_status,
        "date": final30.get("date") or final30.get("trading_date"),
        "final_30_health": final30.get("final_30_health") or final30.get("health"),
        "runtime_scan_symbols_count": int(final30.get("runtime_scan_symbols_count") or 0),
        "symbols": list(symbols),
        "provider_status": provider_status,
        "provider_readiness": provider_readiness,
        "fresh_ltp_count": fresh_ltp_count,
        "missing_ltp_count": int(provider_state.get("missing_ltp_count") or 0),
        "stale_ltp_count": int(provider_state.get("stale_ltp_count") or 0),
        "fresh_candle_count": fresh_candle_count,
        "candle_missing_count": int(provider_state.get("candle_missing_count") or 0),
        "stale_candle_count": int(provider_state.get("stale_candle_count") or 0),
        "provider_ok": provider_ok,
        "final30_trade_data_status": trade_data.get("final30_trade_data_status"),
        "trade_data_ready_count": trade_data.get("trade_data_ready_count"),
        "min_trade_ready_final30": trade_data.get("min_trade_ready_final30"),
        "missing_candle_count": trade_data.get("missing_candle_count"),
        "stale_candle_count_trade_data": trade_data.get("stale_candle_count"),
        "trade_data_exact_blocker": trade_data.get("exact_blocker"),
        "next_data_action": trade_data.get("next_data_action"),
        "trade_data_preflight": trade_data,
    }


def _post_repair_readiness_snapshot() -> dict[str, Any]:
    summary: dict[str, Any] = {}
    try:
        from app.verified_final30_snapshot import build_verified_final30_snapshot, verified_snapshot_to_dict

        snapshot = build_verified_final30_snapshot()
        summary["verified_final30_snapshot"] = verified_snapshot_to_dict(snapshot)
    except Exception as exc:
        summary["verified_final30_snapshot"] = {
            "snapshot_status": "SNAPSHOT_REFRESH_FAILED",
            "reason": str(exc)[:160],
        }
    try:
        from app.runtime_integration_control_plane import collect_runtime_integration_report

        report = collect_runtime_integration_report(dry_run=True)
        summary["runtime_integration"] = {
            "final_status": report.final_status,
            "paper_entry_allowed": report.paper_entry_allowed,
            "primary_blocker": report.primary_blocker,
            "next_safe_action": report.next_safe_action,
        }
    except Exception as exc:
        summary["runtime_integration"] = {
            "final_status": "RUNTIME_INTEGRATION_REFRESH_FAILED",
            "reason": str(exc)[:160],
        }
    return summary


def _coordinator_startup_data_repair(*, dry_run: bool = False) -> dict[str, Any]:
    try:
        from app.startup_coordinator import (
            RepairAction,
            collect_startup_evidence,
            decide_startup_state,
            execute_repair_action,
            revalidate_after_repair,
            select_repair_action,
            startup_decision_to_dict,
        )

        evidence = collect_startup_evidence(cfg=_load_config_reloaded())
        decision = decide_startup_state(evidence)
        action = select_repair_action(decision)
        data_repairs = {
            RepairAction.RUN_PROVIDER_WARMUP,
            RepairAction.RUN_FINAL30_DISCOVERY,
            RepairAction.RUN_FINAL30_LTP_REFRESH,
            RepairAction.RUN_FINAL30_CANDLE_HYDRATION,
            RepairAction.RUN_FINAL30_TRADE_DATA_REBUILD,
            RepairAction.RUN_FINAL30_REPLACEMENT,
            RepairAction.REBUILD_VERIFIED_SNAPSHOT,
            RepairAction.REFRESH_RUNTIME_TRUTH,
        }
        result: dict[str, Any] = {
            "before": startup_decision_to_dict(decision),
            "repair_action": action.value,
        }
        if action in data_repairs:
            repair = execute_repair_action(action, evidence, dry_run=dry_run)
            after = revalidate_after_repair(repair_result=repair, previous_evidence=evidence)
            result["repair"] = repair
            result["after"] = startup_decision_to_dict(after)
        else:
            result["repair"] = {
                "status": "NOT_APPLICABLE",
                "reason": "COORDINATOR_ACTION_NOT_STARTUP_DATA_REPAIR",
            }
        return result
    except Exception as exc:
        return {
            "before": {
                "state": "STARTUP_COORDINATOR_UNAVAILABLE",
                "primary_blocker": "STARTUP_COORDINATOR_UNAVAILABLE",
            },
            "repair": {
                "status": "FAILED",
                "reason": type(exc).__name__,
                "detail": str(exc)[:160],
            },
        }


def phase6_provider_hydration(final30_check: dict, *, dry_run: bool = False) -> dict:
    """Phase 6: Hydrate Final30 provider data if needed."""
    def _as_int(value: object) -> int:
        try:
            return int(value or 0)
        except Exception:
            return 0

    def _ltp_only_gap(row: dict) -> bool:
        fresh_ltp = _as_int(row.get("fresh_ltp_count"))
        fresh_candle = _as_int(row.get("fresh_candle_count"))
        missing_candle = _as_int(row.get("candle_missing_count") or row.get("missing_candle_count"))
        reason = str(
            row.get("provider_error_summary")
            or row.get("trade_data_exact_blocker")
            or row.get("next_data_action")
            or ""
        ).upper()
        return bool(
            fresh_ltp > 0
            and fresh_candle == 0
            and (
                missing_candle > 0
                or reason in {"CORE_LTP_ONLY", "DHAN_CANDLE_PROVIDER_ERROR", "DHAN_CANDLES_MISSING"}
            )
        )

    if final30_check.get("trade_data_exact_blocker"):
        if dry_run:
            return {
                "hydrated": False,
                "dry_run": True,
                "would_run": "RUN_FINAL30_HYDRATION_OR_REPLACEMENT",
                "reason": final30_check.get("trade_data_exact_blocker"),
            }
        try:
            from app.final30_hydration import hydrate_or_replace_final30

            result = hydrate_or_replace_final30(_load_config_reloaded(), no_heal=False)
            return {
                "hydrated": bool(result.get("refresh_attempted_count") or result.get("replacements")),
                "detail": result.get("status"),
                "action": result.get("action"),
                "final30_hydration": result,
                "post_repair_readiness": _post_repair_readiness_snapshot(),
            }
        except Exception as exc:
            return {
                "hydrated": False,
                "reason": str(exc)[:200],
                "action": "RUN_FINAL30_HYDRATION_OR_REPLACEMENT_FAILED",
            }

    fresh_ltp_count = _as_int(final30_check.get("fresh_ltp_count"))
    fresh_candle_count = _as_int(final30_check.get("fresh_candle_count"))
    if final30_check.get("provider_ok") and fresh_ltp_count >= 30 and fresh_candle_count >= 30:
        return {"hydrated": False, "reason": "ALREADY_READY"}

    symbols = final30_check.get("symbols", [])
    if not symbols and _ltp_only_gap(final30_check):
        if dry_run:
            return {
                "hydrated": False,
                "dry_run": True,
                "would_run": "RUN_ACTIVE_UNIVERSE_BOUNDED_CANDLE_WARMUP",
                "reason": "LTP_READY_CANDLES_MISSING",
            }
        try:
            from app.adaptive_universe import build_active_universe
            from app.dhan_market_data import warmup_market_data
            from app.config import load_config

            cfg = load_config()
            active = build_active_universe(cfg)
            cap = max(1, int(getattr(cfg, "market_open_active_refresh_max_symbols", 250) or 250))
            seen: set[str] = set()
            symbols = []
            for item in active.get("symbols") or []:
                symbol = str(item or "").upper().strip()
                if symbol and symbol not in seen:
                    symbols.append(symbol)
                    seen.add(symbol)
                if len(symbols) >= cap:
                    break
            if not symbols:
                return {"hydrated": False, "reason": "NO_ACTIVE_UNIVERSE_SYMBOLS", "active_universe": active}
            result = warmup_market_data(
                symbols,
                cfg,
                max_symbols=len(symbols),
                dry_run=False,
                force=True,
                mode="active_universe",
            )
            active_after = build_active_universe(cfg)
            return {
                "hydrated": True,
                "detail": result.get("status", "UNKNOWN"),
                "action": "ACTIVE_UNIVERSE_BOUNDED_CANDLE_WARMUP",
                "symbol_count": len(symbols),
                "active_universe": active_after,
                "post_repair_readiness": _post_repair_readiness_snapshot(),
            }
        except Exception as exc:
            return {
                "hydrated": False,
                "reason": str(exc)[:200],
                "action": "ACTIVE_UNIVERSE_BOUNDED_CANDLE_WARMUP_FAILED",
            }
    if not symbols:
        return {"hydrated": False, "reason": "NO_SYMBOLS"}
    if dry_run:
        return {"hydrated": False, "dry_run": True, "would_hydrate_symbols": len(symbols)}

    try:
        from app.dhan_market_data import warmup_market_data
        from app.config import load_config
        cfg = load_config()
        result = warmup_market_data(symbols, cfg, max_symbols=len(symbols), dry_run=False, force=True, mode="active_universe")
        return {
            "hydrated": True,
            "detail": result.get("status", "UNKNOWN"),
            "post_repair_readiness": _post_repair_readiness_snapshot(),
        }
    except Exception as e:
        return {"hydrated": False, "reason": str(e)[:200]}


def _phase6_repaired_or_refreshed_final30_data(phase6: dict[str, Any] | None) -> bool:
    if not isinstance(phase6, dict) or phase6.get("dry_run"):
        return False
    action = str(phase6.get("action") or "").upper()
    return bool(
        phase6.get("final30_hydration")
        or phase6.get("post_repair_readiness")
        or action in {
            "FINAL30_BOUNDED_LTP_REFRESH",
            "HYDRATION_ONLY",
            "HYDRATE_AND_REPLACE_FINAL30_SYMBOLS",
            "ACTIVE_UNIVERSE_BOUNDED_CANDLE_WARMUP",
        }
    )


def phase7_validation_gate(truth: MorningTruthState) -> dict:
    """Phase 7: Compute green readiness."""
    from app.state_guard import paper_entry_allowed
    paper_gate = paper_entry_allowed()

    gate = {"safe": False, "blockers": []}

    if not truth.is_safe():
        gate["blockers"].append("LIVE_FLAGS_UNSAFE")

    if not truth.is_provider_ready():
        gate["blockers"].append("PROVIDER_NOT_READY")

    if not truth.is_final30_ready():
        gate["blockers"].append("FINAL30_NOT_READY")

    if truth.has_open_positions() and not truth.monitor_healthy():
        gate["blockers"].append("MONITOR_DOWN_WITH_OPEN_POSITIONS")

    if not isinstance(paper_gate, dict) or paper_gate.get("safe") is not True:
        gate["blockers"].append("PAPER_ENTRY_GATE_UNSAFE")
        if isinstance(paper_gate, dict):
            gate["blockers"].extend(str(item) for item in paper_gate.get("blockers") or [])

    gate["blockers"].extend(truth.true_blockers())
    gate["blockers"] = list(dict.fromkeys(gate["blockers"]))

    gate["safe"] = len(gate["blockers"]) == 0
    gate["paper_entry_gate"] = paper_gate
    return gate


def phase8_active_auto_healer(dry_run: bool = False) -> list[dict]:
    """Run the one repair selected for the current startup stage."""
    from app.auto_healer import build_status

    status = build_status(no_heal=dry_run)
    result = status.get("playbook_result") if isinstance(status.get("playbook_result"), dict) else {}
    raw_status = str(result.get("status") or "").upper()
    if dry_run:
        gate_status = "DRY_RUN"
    elif not status.get("playbook_selected"):
        gate_status = "NOT_APPLICABLE"
    elif raw_status == "SUCCESS" or raw_status.endswith("_PASS"):
        gate_status = "VERIFIED"
    elif raw_status in {"WAIT_RETRY", "HEAL_PROVIDER_WARMUP_RETRY_SCHEDULED", "HEAL_PROVIDER_WARMUP_FAILED_RATE_LIMIT"}:
        gate_status = "SKIPPED"
    else:
        gate_status = raw_status or "UNKNOWN"
    return [{
        "playbook_id": status.get("playbook_selected") or "CANONICAL_STARTUP_HEALER",
        "status": gate_status,
        "raw_status": raw_status or None,
        "resolution_class": status.get("resolution_class"),
        "message": result.get("reason") or result.get("action") or status.get("health_classification"),
        "verified": gate_status in {"VERIFIED", "NOT_APPLICABLE", "SKIPPED", "DRY_RUN"},
        "next_safe_command": status.get("next_safe_command"),
    }]


def phase9_market_phase(current_phase: str, calendar: dict | None) -> str:
    """Phase 9: Determine current market phase."""
    return market_phase_from_calendar(calendar)


def guard_market_phase_contradiction(truth: MorningTruthState, now: datetime | None = None) -> bool:
    """Fail closed if an IST market-open instant is reported as post-market."""
    current = now
    if current is None and isinstance(truth.market_calendar_status, dict):
        raw = truth.market_calendar_status.get("time_ist")
        if raw:
            try:
                current = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
            except ValueError:
                current = None
    if is_market_open_window(current) and truth.market_phase == "POST_MARKET_RECONCILED":
        contradiction = "MARKET_PHASE_CONTRADICTION_IST_OPEN_BUT_POST_MARKET"
        truth.runtime_contradictions = list(truth.runtime_contradictions or [])
        if contradiction not in truth.runtime_contradictions:
            truth.runtime_contradictions.append(contradiction)
        truth.market_phase = "TRUE_BLOCKED"
        truth.final_verdict = "RED_TRUE_BLOCKED_OPERATOR_ACTION_REQUIRED"
        truth.next_safe_command = "nse-morning-status --debug"
        return True
    return False


def enforce_startup_gates(morning_truth: dict) -> tuple[bool, list[str]]:
    """Final fail-closed decision immediately before a paper session start."""
    reasons: list[str] = []
    if not isinstance(morning_truth, dict):
        return False, ["MALFORMED_MORNING_TRUTH"]
    phase7 = morning_truth.get("phase7")
    if not isinstance(phase7, dict) or phase7.get("safe") is not True:
        reasons.append("PHASE7_MISSING_OR_UNSAFE")
        if isinstance(phase7, dict):
            reasons.extend(str(item) for item in phase7.get("blockers") or [])
    healer_results = morning_truth.get("healer_results")
    if not isinstance(healer_results, list):
        reasons.append("HEALER_RESULTS_MALFORMED")
    else:
        safe_statuses = {"OK", "REPAIRED", "VERIFIED", "NOT_APPLICABLE", "SKIPPED", "DRY_RUN", "DRY_RUN_WOULD_REPAIR"}
        for index, result in enumerate(healer_results):
            if not isinstance(result, dict):
                reasons.append(f"HEALER_RESULT_{index}_MALFORMED")
                continue
            status = str(result.get("status") or result.get("outcome") or "").upper()
            if status not in safe_statuses:
                reasons.append(f"HEALER_RESULT_{index}_{status or 'UNKNOWN'}")
            if result.get("verified") is False:
                reasons.append(f"HEALER_RESULT_{index}_UNVERIFIED")
    truth_data = morning_truth.get("truth")
    if not isinstance(truth_data, dict):
        reasons.append("TRUTH_MISSING_OR_MALFORMED")
    else:
        truth = MorningTruthState.from_dict(truth_data)
        if not truth.is_safe():
            reasons.append("LIVE_FLAGS_UNSAFE")
        reasons.extend(truth.true_blockers())
        if truth.market_phase != "MARKET_OPEN_READY":
            reasons.append(f"MARKET_PHASE_NOT_STARTABLE:{truth.market_phase}")
    return not reasons, list(dict.fromkeys(reasons))


def phase10_start_paper_session(
    truth: MorningTruthState,
    *,
    gate_decision: tuple[bool, list[str]] | None = None,
    canonical_decision: dict[str, Any] | None = None,
    dry_run: bool = False,
) -> dict:
    """Phase 10: Start the safe PAPER owner and enable date-scoped approval."""
    if gate_decision is None or gate_decision[0] is not True:
        return {"started": False, "reason": "GATE_NOT_GREEN", "blockers": (gate_decision or (False, ["FINAL_GATE_MISSING"]))[1]}
    if dry_run:
        return {"started": False, "dry_run": True, "would_start": True}

    if canonical_decision is not None:
        canonical_allowed = bool(
            canonical_decision.get("can_start_session")
            or canonical_decision.get("can_resume_session")
            or str(canonical_decision.get("state") or "").upper() in {
                "SESSION_RUNNING",
                "PAPER_SESSION_RUNNING",
            }
        )
        if not canonical_allowed:
            return {
                "started": False,
                "approval_activated": False,
                "reason": canonical_decision.get("primary_blocker")
                or canonical_decision.get("must_not_start_reason")
                or "CANONICAL_STARTUP_GATE_BLOCKED",
                "canonical_startup_decision": canonical_decision,
                "evidence_hash": canonical_decision.get("evidence_hash"),
            }

    from app.paper_auto_approval_state import ensure_current_day_paper_auto_approval
    from app.paper_session_control import canonical_paper_session_active
    from app.runtime_lifecycle_coordinator import start_paper_session

    session_active = canonical_paper_session_active()
    if truth.has_open_positions() and not session_active:
        return {
            "started": False,
            "approval_activated": False,
            "reason": "OPEN_POSITIONS_WITHOUT_CANONICAL_SESSION_OWNER",
        }

    started = False
    if not session_active:
        start_result = start_paper_session(
            reason="MORNING_START_NOW_GATES_PASSED",
            activate_approval=False,
            explicit_start=True,
            requested_by="morning_start_now",
        )
        if not start_result.get("launched"):
            return {
                "started": False,
                "approval_activated": False,
                "reason": start_result.get("reason") or start_result.get("status") or "PAPER_SESSION_START_FAILED",
                "returncode": start_result.get("returncode"),
                "stderr": start_result.get("stderr"),
                "session_start": start_result,
            }
        started = True

    cfg = _load_config_reloaded()
    approval = ensure_current_day_paper_auto_approval(cfg, startup_gate=True)
    approval_ready = bool(
        approval.get("activated")
        or approval.get("reason") == "ALREADY_CURRENT_DAY_ACTIVE"
    )
    return {
        "started": started,
        "already_running": session_active,
        "approval_activated": bool(approval.get("activated")),
        "approval_ready": approval_ready,
        "approval_reason": approval.get("reason"),
    }


def rebuild_active_runtime_facts() -> dict[str, Any]:
    """Read canonical post-start facts without running discovery or placing orders."""
    from app.exchange_calendar import calendar_status
    from app.final30_guard import final30_snapshot
    from app.paper_auto_approval_state import canonical_paper_auto_approval
    from app.paper_session_control import canonical_paper_session_active
    from app.position_monitor import open_paper_positions
    from app.provider_readiness import provider_snapshot
    from app.state_guard import live_safety_flags, paper_entry_allowed

    cfg = _load_config_reloaded()
    market = calendar_status(getattr(cfg, "dhan_exchange_segment", "NSE_EQ"))
    provider = provider_snapshot(cfg)
    final30 = final30_snapshot()
    final30_trade_data: dict[str, Any] = {}
    symbols = final30.get("final_30_symbols") or final30.get("symbols") or []
    if final30.get("final_30_lock_status") == "LOCKED" and symbols:
        try:
            from app.final30_hydration import final30_trade_data_preflight

            final30_trade_data = final30_trade_data_preflight(list(symbols), cfg)
        except Exception as exc:
            final30_trade_data = {
                "final30_trade_data_status": "FINAL30_NOT_TRADE_READY",
                "exact_blocker": "FINAL30_TRADE_DATA_PREFLIGHT_FAILED",
                "error": str(exc)[:160],
            }
    session_active = canonical_paper_session_active()
    open_positions_count = len(open_paper_positions())
    paper_state = _read_file_json("paper_session_state.json") or {}
    approval = canonical_paper_auto_approval(
        cfg,
        market_open=bool(market.get("market_open")),
        session_active=session_active,
        session_status=paper_state.get("status"),
        open_positions_count=open_positions_count,
    )
    entry_gate = paper_entry_allowed(cfg)
    safety = live_safety_flags(cfg)
    return {
        "market_open": bool(market.get("market_open")),
        "session_active": session_active,
        "paper_session_state": "RUNNING" if session_active else "STOPPED",
        "paper_auto_approval": approval.get("paper_auto_approval"),
        "paper_auto_approval_date": approval.get("paper_auto_approval_date"),
        "provider_readiness_state": provider.get("provider_readiness_state"),
        "final_30_lock_status": final30.get("final_30_lock_status"),
        "final_30_count": int(final30.get("final_30_count") or 0),
        "runtime_scan_symbols_count": int(final30.get("runtime_scan_symbols_count") or 0),
        "final30_trade_data_status": final30_trade_data.get("final30_trade_data_status"),
        "trade_data_ready_count": final30_trade_data.get("trade_data_ready_count"),
        "min_trade_ready_final30": final30_trade_data.get("min_trade_ready_final30"),
        "final30_trade_data_blocker": final30_trade_data.get("exact_blocker"),
        "open_positions_count": open_positions_count,
        "paper_entry_allowed": entry_gate.get("safe") is True,
        "paper_entry_blockers": entry_gate.get("blockers") or [],
        "safety": safety,
    }


def active_paper_runtime_ready(facts: dict[str, Any]) -> bool:
    safety = facts.get("safety") if isinstance(facts.get("safety"), dict) else {}
    return bool(
        facts.get("market_open") is True
        and facts.get("session_active") is True
        and facts.get("paper_auto_approval") == "RUNNING_DATE_SCOPED"
        and facts.get("provider_readiness_state") == "CORE_DATA_READY"
        and facts.get("final_30_lock_status") == "LOCKED"
        and int(facts.get("final_30_count") or 0) == 30
        and int(facts.get("runtime_scan_symbols_count") or 0) == 30
        and not facts.get("final30_trade_data_blocker")
        and str(facts.get("final30_trade_data_status") or "FINAL30_TRADE_DATA_READY").upper() == "FINAL30_TRADE_DATA_READY"
        and facts.get("paper_entry_allowed") is True
        and safety.get("LIVE_NOT_ALLOWED") is True
        and not safety.get("live_order_enabled")
        and not safety.get("allow_live_trading")
        and not safety.get("real_broker_order_path_called")
        and not safety.get("credentials_printed")
    )


def format_active_runtime_verdict(facts: dict[str, Any]) -> str:
    return "\n".join([
        "FINAL_VERDICT: GREEN_READY_PAPER_RUNTIME_ACTIVE",
        "Mode: PAPER",
        "Market: MARKET_OPEN",
        f"Session: {facts.get('paper_session_state')}",
        f"Approval: {facts.get('paper_auto_approval')}",
        f"Entry Gate: {'OPEN' if facts.get('paper_entry_allowed') else 'BLOCKED'}",
        f"Provider: {facts.get('provider_readiness_state')}",
        f"Final30: {facts.get('final_30_lock_status')}",
        f"Final30 Trade Data: {facts.get('final30_trade_data_status')} {facts.get('trade_data_ready_count')}/{facts.get('min_trade_ready_final30')}",
        f"Final30 Count: {facts.get('final_30_count')}",
        f"Runtime Scan: {facts.get('runtime_scan_symbols_count')}",
        f"Open Positions: {facts.get('open_positions_count')}",
        "Safety: PAPER_ONLY",
        f"Paper Entry Allowed: {str(bool(facts.get('paper_entry_allowed'))).lower()}",
        "NEXT_ACTION: nse-paper-tail --human",
    ])


def _build_truth_from_phase_results(phase_results: dict, *, session_date: str | None = None) -> MorningTruthState:
    final30 = phase_results.get("phase5") or {}
    provider_state_data = {
        "provider_status": final30.get("provider_status"),
        "provider_readiness_state": final30.get("provider_readiness"),
        "cooldown_active": False,
        "fresh_ltp_count": final30.get("fresh_ltp_count", 0),
        "missing_ltp_count": final30.get("missing_ltp_count", 0),
        "stale_ltp_count": final30.get("stale_ltp_count", 0),
        "fresh_candle_count": final30.get("fresh_candle_count", 0),
        "candle_missing_count": final30.get("candle_missing_count", 0),
        "stale_candle_count": final30.get("stale_candle_count", 0),
    }
    truth_date = session_date or datetime.now(IST).date().isoformat()
    final30_snapshot = {
        "date": final30.get("date"),
        "final_30_lock_status": final30.get("lock_status"),
        "final_30_count": final30.get("count", 0),
        "final_30_health": final30.get("final_30_health"),
        "runtime_scan_symbols_count": final30.get("runtime_scan_symbols_count", 0),
        "final30_trade_data_status": final30.get("final30_trade_data_status"),
        "trade_data_ready_count": final30.get("trade_data_ready_count"),
        "min_trade_ready_final30": final30.get("min_trade_ready_final30"),
        "exact_blocker": final30.get("trade_data_exact_blocker"),
        "next_data_action": final30.get("next_data_action"),
    }
    final30_state = canonical_final30_state(final30_snapshot, provider_state_data, session_date=truth_date)

    paper_session_state = _read_file_json("paper_session_state.json") or {}
    positions = _read_file_json("positions.json") or []
    open_positions = [p for p in positions if isinstance(p, dict) and str(p.get("status", "")).upper() == "OPEN"] if isinstance(positions, list) else []
    war_room_state = _read_file_json("war_room_session.json") or {}
    monitor_state = _read_file_json("position_monitor_heartbeat.json")
    if not isinstance(monitor_state, dict):
        monitor_state = {"monitor_blocking_new_entries": bool(open_positions), "reason": "MONITOR_STATE_UNAVAILABLE"}

    return resolve_truth(
        hard_safety=(phase_results.get("phase0") or {}).get("safety"),
        market_calendar=((phase_results.get("phase1") or {}).get("results") or {}).get("calendar"),
        api_state=phase_results.get("phase4"),
        provider=provider_state_data,
        final30=final30_state,
        paper_session=paper_session_state,
        open_positions=open_positions,
        position_monitor=monitor_state,
        war_room=war_room_state,
        session_date=truth_date,
    )


def build_morning_truth(skip_token: bool = False, *, dry_run: bool = False, precomputed: dict | None = None) -> MorningTruthState:
    if precomputed is not None:
        return _build_truth_from_phase_results(precomputed)
    if not dry_run:
        fix_pythonpath()

    safety = phase0_hard_safety_boot()
    env = phase1_environment_check(dry_run=dry_run)
    cleanup = phase2_previous_day_cleanup(dry_run=dry_run)
    creds = {"credential_updated": False, "validated": False, "reason": "DRY_RUN_SKIPPED"} if dry_run else phase3_credential_collection(skip_token=skip_token)
    api = phase4_api_check(dry_run=dry_run)
    final30 = phase5_final30_check()
    hydra = phase6_provider_hydration(final30, dry_run=dry_run)
    if not dry_run and _phase6_repaired_or_refreshed_final30_data(hydra):
        final30 = phase5_final30_check()

    from app.exchange_calendar import calendar_status
    cfg = _load_config_reloaded()
    calendar = calendar_status(getattr(cfg, "dhan_exchange_segment", "NSE_EQ"))

    provider_state = _read_file_json("dhan_provider_state.json") or {}
    paper_session_state = _read_file_json("paper_session_state.json") or {}
    positions = _read_file_json("positions.json") or []
    open_positions = [p for p in positions if isinstance(p, dict) and str(p.get("status", "")).upper() == "OPEN"] if isinstance(positions, list) else []
    auto_healer_state = _read_file_json("auto_healer_status.json") or {}
    war_room_state = _read_file_json("war_room_session.json") or {}

    if dry_run:
        prov = {
            "provider_status": provider_state.get("provider_status"),
            "provider_readiness_state": provider_state.get("provider_readiness_state"),
            "cooldown_active": provider_state.get("cooldown_active", False),
        }
    else:
        from app.dhan_market_data import provider_readiness_state
        prov = provider_readiness_state(cfg)
    provider_state_data = {
        "provider_status": prov.get("provider_status") or provider_state.get("provider_status"),
        "provider_readiness_state": prov.get("provider_readiness_state") or provider_state.get("provider_readiness_state"),
        "cooldown_active": prov.get("cooldown_active") or provider_state.get("cooldown_active", False),
        "fresh_ltp_count": prov.get("fresh_ltp_count", final30.get("fresh_ltp_count", 0)),
        "missing_ltp_count": prov.get("missing_ltp_count", 0),
        "stale_ltp_count": prov.get("stale_ltp_count", 0),
        "fresh_candle_count": prov.get("fresh_candle_count", final30.get("fresh_candle_count", 0)),
        "candle_missing_count": prov.get("candle_missing_count", 0),
        "stale_candle_count": prov.get("stale_candle_count", 0),
    }
    today = datetime.now(IST).date().isoformat()
    final30_snapshot = {
        "date": final30.get("date"),
        "final_30_lock_status": final30.get("lock_status"),
        "final_30_count": final30.get("count", 0),
        "final_30_health": final30.get("final_30_health"),
        "runtime_scan_symbols_count": final30.get("runtime_scan_symbols_count", 0),
        "final30_trade_data_status": final30.get("final30_trade_data_status"),
        "trade_data_ready_count": final30.get("trade_data_ready_count"),
        "min_trade_ready_final30": final30.get("min_trade_ready_final30"),
        "exact_blocker": final30.get("trade_data_exact_blocker"),
        "next_data_action": final30.get("next_data_action"),
    }
    final30_state = canonical_final30_state(final30_snapshot, provider_state_data, session_date=today)

    if dry_run:
        healer = auto_healer_state
    else:
        from app.auto_healer import auto_healer_section
        healer = auto_healer_section()

    paper_gate_state = None
    if not dry_run:
        try:
            from app.state_guard import paper_entry_allowed
            pg = paper_entry_allowed()
            paper_gate_state = {"safe": pg.get("safe"), "blockers": pg.get("blockers")}
        except Exception:
            pass

    contradictions = None
    if not dry_run:
        try:
            from app.runtime_guard import runtime_contradictions, runtime_conflicts
            contradictions = runtime_contradictions({})
            if isinstance(contradictions, list):
                contradictions = [str(c) for c in contradictions]
        except Exception:
            pass

    state = resolve_truth(
        hard_safety=safety.get("safety") if safety.get("safe") else None,
        market_calendar=calendar,
        api_state=api,
        provider=provider_state_data,
        final30=final30_state,
        paper_session=paper_session_state,
        open_positions=open_positions,
        auto_healer=healer,
        war_room=war_room_state,
        paper_entry_gate=paper_gate_state,
        contradictions=contradictions,
        session_date=today,
    )

    state.auto_heals_run = []
    state.archives_created = cleanup.get("archives", [])

    trades_today = _read_file_json("daily_state.json") or {}
    state.trades_today = int(trades_today.get("paper_trades") or trades_today.get("trades") or 0)

    return state


def _run_start_now(dry_run: bool = False, skip_token: bool = False) -> dict:
    phase_results = {}
    auto_heal_results = []
    archives = []
    final_runtime_facts: dict[str, Any] | None = None

    phase_results["phase0"] = phase0_hard_safety_boot()
    if not phase_results["phase0"].get("safe"):
        return {
            "final_verdict": "RED_UNSAFE_LIVE_PATH",
            "phase_results": phase_results,
            "blockers": phase_results["phase0"].get("blockers"),
            "safety": phase_results["phase0"].get("safety"),
        }

    phase_results["phase1"] = phase1_environment_check(dry_run=dry_run)
    if phase_results["phase1"].get("blocker"):
        return {
            "final_verdict": "RED_TRUE_BLOCKED_OPERATOR_ACTION_REQUIRED",
            "phase_results": phase_results,
            "blocker": "Environment check failed",
        }

    calendar = ((phase_results["phase1"].get("results") or {}).get("calendar") or {})
    closed_phase = market_phase_from_calendar(calendar)
    wrapper_status = ((phase_results["phase1"].get("results") or {}).get("provider_diagnose_wrapper") or {})
    if closed_phase in {"PRE_MARKET_PREP", "PRE_MARKET_WAITING_FOR_OPEN", "MARKET_OPEN_HYDRATING"}:
        if phase_results["phase0"].get("dhan_credentials_present") is False and skip_token:
            return {
                "final_verdict": "RED_TRUE_BLOCKED_OPERATOR_ACTION_REQUIRED",
                "blocker": "DHAN_CREDENTIALS_REQUIRED",
                "next_safe_command": "venv/bin/python -m app.dhan_credentials_cli",
                "dashboard": (
                    "FINAL_VERDICT: RED_TRUE_BLOCKED_OPERATOR_ACTION_REQUIRED\n"
                    "MARKET_PHASE: " + closed_phase + "\n"
                    "BLOCKERS: DHAN_CREDENTIALS_REQUIRED\n"
                    "NEXT_ACTION: Update Dhan token securely when prompted"
                ),
                "phase_results": phase_results,
                "safety": phase_results["phase0"].get("safety"),
            }
        if wrapper_status.get("installed") is False:
            phase_results["tooling_blocker"] = {
                "blocker": "PROVIDER_DIAGNOSE_WRAPPER_NOT_INSTALLED",
                "next_safe_command": wrapper_status.get("install_command"),
            }
    if closed_phase in {"MARKET_HOLIDAY_CLOSED", "POST_MARKET_RECONCILED"}:
        truth = _build_truth_from_phase_results(phase_results)
        truth.market_phase = closed_phase
        if guard_market_phase_contradiction(truth):
            truth.final_verdict = truth.final_verdict_label()
            phase_results["phase10"] = {"started": False, "reason": "MARKET_PHASE_CONTRADICTION_IST_OPEN_BUT_POST_MARKET"}
            return {
                "final_verdict": truth.final_verdict,
                "truth": truth.to_dict(),
                "phase_results": phase_results,
                "dashboard": format_final_dashboard(truth),
            }
        truth.next_safe_command = canonical_next_action(None, session_closed=True)
        truth.final_verdict = truth.final_verdict_label()
        phase_results["phase10"] = {"started": False, "reason": f"MARKET_PHASE={closed_phase}"}
        hygiene = credential_hygiene_warning()
        dashboard = format_final_dashboard(truth)
        if hygiene["warning"]:
            dashboard = f"{dashboard}\n\nNON_BLOCKING_WARNINGS:\n{hygiene['warning']}"
        return {
            "final_verdict": truth.final_verdict,
            "truth": truth.to_dict(),
            "canonical_facts": canonicalize_active_runtime({
                "market_open": False,
                "session_active": False,
                "paper_auto_approval": "SUSPENDED_CLOSED_SESSION",
                "safety": phase_results["phase0"].get("safety") or {},
            }).as_dict(),
            "phase_results": phase_results,
            "auto_heals_run": [],
            "archives_created": [],
            "dashboard": dashboard,
            "credential_hygiene": hygiene,
        }

    phase_results["phase2"] = phase2_previous_day_cleanup(dry_run=dry_run)
    archives = phase_results["phase2"].get("archives", [])

    phase_results["phase3"] = {"credential_updated": False, "validated": False, "reason": "DRY_RUN_SKIPPED"} if dry_run else phase3_credential_collection(skip_token=skip_token)
    if phase_results["phase3"].get("reason") == "INPUT_EMPTY":
        return {
            "final_verdict": "RED_TRUE_BLOCKED_OPERATOR_ACTION_REQUIRED",
            "phase_results": phase_results,
            "blocker": "Dhan credentials input empty",
        }
    if phase_results["phase3"].get("reason") == "INVALID_SECURE_INPUT":
        return {
            "final_verdict": "MANUAL_ACTION_REQUIRED",
            "phase_results": phase_results,
            "blocker": "DHAN_CREDENTIAL_INVALID_AFTER_SECURE_INPUT",
            "next_action": "Update Dhan token securely when prompted",
        }

    phase_results["phase4"] = phase4_api_check(dry_run=dry_run)

    phase_results["phase5"] = phase5_final30_check()

    phase_results["phase6"] = phase6_provider_hydration(phase_results["phase5"], dry_run=dry_run)
    if not dry_run and _phase6_repaired_or_refreshed_final30_data(phase_results["phase6"]):
        phase_results["phase5_after_phase6"] = phase5_final30_check()
        phase_results["phase5"] = phase_results["phase5_after_phase6"]
    phase_results["startup_coordinator"] = _coordinator_startup_data_repair(dry_run=dry_run)
    coordinator_after = phase_results["startup_coordinator"].get("after") if isinstance(phase_results["startup_coordinator"], dict) else None
    if isinstance(coordinator_after, dict):
        coordinator_next = coordinator_after.get("next_action")
        if coordinator_next:
            phase_results["coordinator_next_action"] = coordinator_next
    if not dry_run and isinstance(phase_results.get("startup_coordinator"), dict):
        repair = phase_results["startup_coordinator"].get("repair") if isinstance(phase_results["startup_coordinator"].get("repair"), dict) else {}
        if str(repair.get("status") or "").upper() in {"SUCCESS", "PASS", "READY"}:
            phase_results["phase5_after_coordinator"] = phase5_final30_check()
            phase_results["phase5"] = phase_results["phase5_after_coordinator"]
    retry_state_map = {
        "PROVIDER_WARMING_UP": "PROVIDER_WARMING_UP",
        "PROVIDER_RATE_LIMITED": "RATE_LIMIT_WAIT_RETRY",
        "PROVIDER_NETWORK_FAILED": "NETWORK_WAIT_RETRY",
        "CORE_LTP_ONLY": "CANDLE_WARMUP",
    }
    provider_retry_state = retry_state_map.get(str(phase_results["phase5"].get("provider_readiness") or "").upper())
    if provider_retry_state and not dry_run:
        provider_retry = bounded_retry(
            provider_retry_state,
            phase5_final30_check,
            lambda row: bool(row.get("provider_ok") and int(row.get("fresh_ltp_count") or 0) >= 30),
        )
        phase_results["provider_retry"] = provider_retry
        if isinstance(provider_retry.get("result"), dict):
            phase_results["phase5"] = provider_retry["result"]

    truth = build_morning_truth(skip_token=skip_token, dry_run=dry_run, precomputed=phase_results)
    phase_results["truth"] = truth.to_dict()
    if phase_results.get("coordinator_next_action"):
        truth.next_safe_command = str(phase_results["coordinator_next_action"])

    phase_results["phase7"] = {"safe": True, "blockers": [], "dry_run": True} if dry_run else phase7_validation_gate(truth)

    phase_results["phase9"] = phase9_market_phase(truth.market_phase, truth.market_calendar_status)

    truth.market_phase = transition(truth.market_phase, phase_results["phase9"])
    guard_market_phase_contradiction(truth)

    tooling_blocker = phase_results.get("tooling_blocker")
    if tooling_blocker:
        truth.runtime_contradictions = list(truth.runtime_contradictions or [])
        truth.runtime_contradictions.append(str(tooling_blocker["blocker"]))
        truth.final_verdict = "RED_TRUE_BLOCKED_OPERATOR_ACTION_REQUIRED"
        truth.next_safe_command = str(tooling_blocker["next_safe_command"])

    if truth.market_phase in ("MARKET_OPEN_HYDRATING", "MARKET_OPEN_READY"):
        auto_heal_results = phase8_active_auto_healer(dry_run=dry_run)
        phase_results["phase8"] = auto_heal_results

        truth.auto_heals_run = [r.get("playbook_id") for r in auto_heal_results if r.get("status") in ("REPAIRED", "DRY_RUN_WOULD_REPAIR")]

        # Repairs can change provider, Final30, and contradiction state. Never
        # decide from the pre-repair snapshot.
        if not dry_run:
            phase_results["phase5"] = phase5_final30_check()
            truth = build_morning_truth(skip_token=skip_token, dry_run=False, precomputed=phase_results)
            phase_results["truth_after_heal"] = truth.to_dict()
            phase_results["phase7"] = phase7_validation_gate(truth)
            truth.market_phase = transition(truth.market_phase, phase9_market_phase(truth.market_phase, truth.market_calendar_status))
            guard_market_phase_contradiction(truth)

        gate_decision = enforce_startup_gates({
            "truth": truth.to_dict(),
            "phase7": phase_results["phase7"],
            "healer_results": auto_heal_results,
        })
        phase_results["startup_gate"] = {"safe": gate_decision[0], "blockers": gate_decision[1]}
        canonical_decision = None
        if not dry_run:
            try:
                from app.startup_coordinator import (
                    collect_startup_evidence,
                    decide_startup_state,
                    startup_decision_to_dict,
                )

                canonical_evidence = collect_startup_evidence()
                canonical_decision = startup_decision_to_dict(
                    decide_startup_state(canonical_evidence)
                )
                phase_results["canonical_startup_decision"] = canonical_decision
            except Exception as exc:
                canonical_decision = {
                    "state": "STARTUP_COORDINATOR_UNAVAILABLE",
                    "can_start_session": False,
                    "primary_blocker": "STARTUP_COORDINATOR_UNAVAILABLE",
                    "reason": str(exc)[:160],
                }
                phase_results["canonical_startup_decision"] = canonical_decision
        phase_results["phase10"] = phase10_start_paper_session(
            truth,
            gate_decision=gate_decision,
            canonical_decision=canonical_decision,
            dry_run=dry_run,
        )
        if not dry_run and gate_decision[0]:
            try:
                final_runtime_facts = rebuild_active_runtime_facts()
                phase_results["runtime_facts_after_start"] = final_runtime_facts
            except Exception as exc:
                phase_results["runtime_facts_after_start"] = {
                    "error": type(exc).__name__,
                    "reason": str(exc)[:160],
                }
    else:
        phase_results["phase8"] = []
        phase_results["phase10"] = {"started": False, "reason": f"MARKET_PHASE={truth.market_phase}"}

    if final_runtime_facts is not None and active_paper_runtime_ready(final_runtime_facts):
        canonical_facts = canonicalize_active_runtime(final_runtime_facts)
        return {
            "final_verdict": "GREEN_READY_PAPER_RUNTIME_ACTIVE",
            "truth": truth.to_dict(),
            "runtime_facts": final_runtime_facts,
            "canonical_facts": canonical_facts.as_dict(),
            "phase_results": phase_results,
            "auto_heals_run": truth.auto_heals_run,
            "archives_created": archives,
            "dashboard": format_active_runtime_verdict(final_runtime_facts),
            "credential_hygiene": credential_hygiene_warning(),
        }
    if final_runtime_facts is not None:
        truth.runtime_contradictions = list(truth.runtime_contradictions or [])
        if "PAPER_RUNTIME_NOT_ACTIVE_AFTER_START_NOW" not in truth.runtime_contradictions:
            truth.runtime_contradictions.append("PAPER_RUNTIME_NOT_ACTIVE_AFTER_START_NOW")

    if not truth.next_safe_command:
        truth.next_safe_command = next_safe_command_for_phase(truth.market_phase, truth)
    truth.next_safe_command = canonical_next_action(
        truth.next_safe_command,
        session_closed=truth.market_phase in {"POST_MARKET_RECONCILED", "MARKET_HOLIDAY_CLOSED"},
    )
    verdict = truth.final_verdict_label()
    truth.final_verdict = verdict
    hygiene = credential_hygiene_warning()
    dashboard = format_final_dashboard(truth)
    if hygiene["warning"]:
        dashboard = f"{dashboard}\n\nNON_BLOCKING_WARNINGS:\n{hygiene['warning']}"

    return {
        "final_verdict": verdict,
        "truth": truth.to_dict(),
        "phase_results": phase_results,
        "auto_heals_run": truth.auto_heals_run,
        "archives_created": archives,
        "dashboard": dashboard,
        "credential_hygiene": hygiene,
    }


@contextmanager
def _dry_run_state_context(state_root: str | None = None):
    if state_root:
        with storage.state_root_context(state_root, purpose="morning dry-run"):
            yield storage.get_state_root()
        return
    if storage.get_state_root() != storage.PRODUCTION_DATA_ROOT:
        yield storage.get_state_root()
        return
    with tempfile.TemporaryDirectory(prefix="nse-morning-dry-run-") as root:
        with storage.state_root_context(root, purpose="morning dry-run"):
            yield storage.get_state_root()


def run_start_now(
    dry_run: bool = False,
    skip_token: bool = False,
    state_root: str | None = None,
) -> dict:
    if state_root and not dry_run:
        raise storage.StateRootSafetyError(
            "state_root is valid only for morning dry-run"
        )
    if not dry_run:
        return _run_start_now(dry_run=False, skip_token=skip_token)
    with _dry_run_state_context(state_root):
        return _run_start_now(dry_run=True, skip_token=skip_token)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="NSE Paper Trading Engine — One Command Morning Autopilot")
    parser.add_argument("--dry-run", action="store_true", help="Dry run mode (no actual repairs)")
    parser.add_argument(
        "--state-root",
        help="Optional dedicated external state root for --dry-run; a temporary root is used by default.",
    )
    parser.add_argument("--skip-token", action="store_true", help="Skip Dhan credential collection")
    parser.add_argument("--json", action="store_true", help="Output JSON")
    args = parser.parse_args(argv)
    if args.state_root and not args.dry_run:
        parser.error("--state-root requires --dry-run")

    if args.dry_run:
        with _dry_run_state_context(args.state_root):
            return _main(args)
    return _main(args)


def _main(args: argparse.Namespace) -> int:
    try:
        result = run_start_now(dry_run=args.dry_run, skip_token=args.skip_token)
        result["final_verdict"] = canonical_mission_verdict(result.get("final_verdict"))

        # CP4: Cross-check against canonical RuntimeTruthGraph.
        # If our verdict is GREEN but RTG says blocked, override to the
        # canonical verdict so commands never contradict on final readiness.
        canonical_truth = collect_and_render_truth()
        for key, value in canonical_truth.items():
            result[key] = value
        current_verdict = str(result.get("final_verdict", "")).upper()
        if current_verdict.startswith("GREEN") and is_green_forbidden(canonical_truth["canonical_verdict"]):
            result["final_verdict"] = canonical_truth["canonical_verdict"]
            result["blockers"] = result.get("blockers", []) + canonical_truth["canonical_blockers"]
            result["_cp4_false_green_overridden"] = True

        if not args.dry_run:
            verdict = str(result.get("final_verdict") or "UNKNOWN_FAIL_CLOSED")
            write_startup_checkpoint(
                run_id=str((result.get("canonical_facts") or {}).get("run_id") or datetime.now(IST).strftime("%Y%m%dT%H%M%S%f")),
                last_completed_stage="RUNTIME_ACTIVE" if verdict == "GREEN_READY_PAPER_RUNTIME_ACTIVE" else "FINAL_VERDICT",
                blocked_stage=None if verdict in {"GREEN_READY_PAPER_RUNTIME_ACTIVE", "GREEN_SESSION_CLOSED"} else verdict,
                blocker=str(result.get("blocker") or "") or None,
                next_action=str(
                    (result.get("canonical_facts") or {}).get("next_action")
                    or result.get("next_action")
                    or result.get("next_safe_command")
                    or "Run nse-start-now"
                ),
            )
    except Exception as exc:
        result = {
            "final_verdict": "UNKNOWN_FAIL_CLOSED",
            "error": type(exc).__name__,
            "next_action": "Inspect canonical startup facts; entries remain blocked",
        }
        if args.json:
            print(json.dumps(result, indent=2, default=_json_default))
        else:
            print(f"FINAL_VERDICT: {result['final_verdict']}")
            print(f"ERROR: {result.get('error', 'Unknown error')}")
        return 1

    if args.json:
        print(json.dumps(result, indent=2, default=_json_default))
    else:
        print(result.get("dashboard", result.get("final_verdict", "UNKNOWN")))

    verdict = result.get("final_verdict", "")
    return 1 if verdict in {"MANUAL_ACTION_REQUIRED", "HARD_SAFETY_HALT", "UNKNOWN_FAIL_CLOSED"} or verdict == "" else 0


if __name__ == "__main__":
    raise SystemExit(main())
