#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import load_config
from app.data_provider import DataProvider
from app.dhan_live_tick_adapter import dhan_live_tick_feed_enabled, websocket_dependency_present
from app.dhan_market_data import data_status
from app.exchange_calendar import calendar_status, should_skip_provider, should_skip_provider_for_warmup
from app.mode_manager import set_mode
from app.operational_hardening import loophole_report
from app.preflight import runtime_health, startup_self_test, preflight_matrix
from app.self_heal import run_total_audit
from app.status_taxonomy import classify_candle_readiness
from app.storage import write_json
from app.universe import resolve_dynamic_universe
from app.war_room_os import cycle_run, session_start, session_stop, supervisor_stop, paper_auto_approval_stop


def _run(cmd):
    try:
        return subprocess.run(cmd, cwd=ROOT, text=True, capture_output=True, timeout=30)
    except Exception as exc:
        return type("Result", (), {"returncode": 1, "stdout": "", "stderr": str(exc)})()


def _wait_for_port(timeout_seconds: int = 20) -> bool:
    deadline = time.time() + timeout_seconds
    while time.time() < deadline:
        try:
            with urllib.request.urlopen("http://127.0.0.1:8080/paperclip/runtime/health", timeout=2) as response:
                return response.status == 200
        except Exception:
            time.sleep(1)
    return False


def _http_json(path: str, method: str = "GET", body: dict | None = None):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(
        f"http://127.0.0.1:8080{path}",
        data=data,
        method=method,
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=30) as response:
        return json.loads(response.read().decode() or "{}")


def _safe_local_action(name, fn, *args, warnings=None, **kwargs):
    try:
        return fn(*args, **kwargs)
    except Exception as exc:
        if warnings is not None:
            warnings.append(f"{name}_FAILED: {str(exc)[:160]}")
        return {"status": "SKIPPED", "reason": str(exc)[:160]}


def _active_position_tick_feed_enabled() -> bool:
    import os

    return str(os.getenv("ACTIVE_POSITION_TICK_FEED_ENABLED", "")).strip().lower() in {"1", "true", "yes", "on"}


def _symbol_master_present() -> bool:
    for name in ("data/dhan_instruments.json", "data/instruments.json", "data/symbol_master.json"):
        if (ROOT / name).exists():
            return True
    return False


def main():
    parser = argparse.ArgumentParser(description="Safe paper-only morning startup.")
    parser.add_argument("--paper", action="store_true", help="Force PAPER mode.")
    parser.add_argument("--core-only", action="store_true", help="Warm only core symbols.")
    parser.add_argument("--no-dhan", action="store_true", help="Skip Dhan warmup.")
    parser.add_argument("--force-dhan-once", action="store_true", help="One guarded Dhan refresh; still obeys session and cooldown.")
    args = parser.parse_args()

    root_ok = Path.cwd().resolve() == ROOT
    venv_python = ROOT / "venv/bin/python"
    if not root_ok:
        print(json.dumps({"final_verdict": "BLOCKED", "reason": "WRONG_PROJECT_ROOT", "project_root": str(Path.cwd().resolve()), "expected_root": str(ROOT)}, indent=2))
        return
    if not venv_python.exists():
        print(json.dumps({"final_verdict": "BLOCKED", "reason": "PYTHON_VENV_MISSING", "python": str(venv_python)}, indent=2))
        return

    warnings = []

    if args.paper:
        set_mode("PAPER")
    _safe_local_action("SUPERVISOR_STOP", supervisor_stop, warnings=warnings)
    _safe_local_action("PAPER_AUTO_APPROVAL_STOP", paper_auto_approval_stop, warnings=warnings)
    _safe_local_action("SESSION_STOP", session_stop, warnings=warnings)
    _safe_local_action("PAPER_AUTO_APPROVAL_STATE_WRITE", write_json, "war_room_paper_auto_approval.json", {"enabled": False, "status": "STOPPED"}, warnings=warnings)

    restart = _run(["./enginectl.sh", "restart"])
    port_ready = _wait_for_port()

    cfg = load_config(reload_env=True)
    cal = calendar_status(getattr(cfg, "dhan_exchange_segment", "NSE_EQ"))
    startup = startup_self_test()
    self_heal_before = run_total_audit()
    warmup = {"status": "SKIPPED"}
    if should_skip_provider_for_warmup(cal):
        warmup = {"status": "MARKET_CLOSED_SAFE", "calendar_status": cal.get("calendar_status")}
    elif args.no_dhan:
        warmup = {"status": "NO_DHAN_REQUESTED"}
    else:
        provider = DataProvider(cfg)
        if args.core_only:
            symbols = getattr(cfg, "data_warmup_core_symbols", None) or cfg.symbols
            max_symbols = getattr(cfg, "data_warmup_max_symbols_startup", 6)
            mode = "core_only"
        else:
            universe = resolve_dynamic_universe(
                cfg,
                min_symbols=int(getattr(cfg, "paper_scan_min_symbols", 15) or 15),
                max_symbols=int(getattr(cfg, "paper_scan_max_symbols", 50) or 50),
            )
            symbols = universe.get("symbols") or cfg.symbols
            max_symbols = int(getattr(cfg, "paper_scan_max_symbols", 50) or 50)
            mode = "dynamic"
        warmup = provider.warmup_market_data(
            symbols,
            max_symbols=max_symbols,
            dry_run=False,
            force=args.force_dhan_once,
            mode=mode,
        )

    status = data_status(cfg)
    preflight = preflight_matrix(include_live=False)
    loopholes = loophole_report()
    self_heal_after = run_total_audit()
    if preflight.get("final_preflight_status") == "PAPER_PREFLIGHT_READY":
        try:
            session = _http_json("/paperclip/war-room/session/start", method="POST")
            cycle = _http_json("/paperclip/war-room/cycle/run", method="POST") if session.get("active") else {"final_decision": "NO_TRADE", "reason": session.get("no_trade_reason")}
        except Exception as exc:
            warnings.append(f"HTTP_SESSION_OR_CYCLE_FAILED: {str(exc)[:160]}")
            session = _safe_local_action("SESSION_START", session_start, warnings=warnings)
            cycle = _safe_local_action("CYCLE_RUN", cycle_run, warnings=warnings) if session.get("active") else {"final_decision": "NO_TRADE", "reason": session.get("no_trade_reason")}
    else:
        session = {"session_start_status": "SKIPPED", "no_trade_reason": preflight.get("final_preflight_status")}
        cycle = {"final_decision": "NO_TRADE", "reason": preflight.get("final_preflight_status")}
    try:
        _http_json("/paperclip/war-room/paper-auto-approval/stop", method="POST")
    except Exception:
        _safe_local_action("PAPER_AUTO_APPROVAL_STOP_FINAL", paper_auto_approval_stop, warnings=warnings)

    candle_ready = classify_candle_readiness(status)
    candles_blocked = not candle_ready["candle_strategy_ready"]
    summary = {
        "project_root": str(ROOT),
        "project_root_status": "PASS" if root_ok else "BLOCKED",
        "venv_python": str(venv_python),
        "mode": cfg.trading_mode,
        "live_not_allowed": str(cfg.trading_mode).upper() == "PAPER" and not bool(cfg.allow_live_trading) and not bool(cfg.dhan_live_order_enabled),
        "live_order_enabled": bool(cfg.dhan_live_order_enabled),
        "allow_live_trading": bool(cfg.allow_live_trading),
        "restart_returncode": restart.returncode,
        "port_8080_ready": port_ready,
        "runtime_status": runtime_health().get("runtime_status"),
        "paperclip_status": self_heal_after.get("paperclip_status"),
        "startup_status": startup.get("startup_status"),
        "calendar_status": cal.get("calendar_status"),
        "warmup_status": warmup.get("status"),
        "provider_status": status.get("provider_status"),
        "data_reason": status.get("reason"),
        "ltp_status": "READY" if status.get("ltp_count") else "BLOCKED",
        "candle_status": "READY" if status.get("candle_count") else "BLOCKED",
        "core_data_status": "READY" if status.get("usable_for_strategy") else "BLOCKED",
        "core_ltp_ready_count": status.get("core_ltp_ready_count"),
        "core_candle_ready_count": status.get("core_candle_ready_count"),
        "required_candle_count": status.get("required_candle_count"),
        "available_candle_count": status.get("available_candle_count"),
        "candle_coverage_ratio": status.get("candle_coverage_ratio"),
        "minimum_required_for_strategy": status.get("minimum_required_for_strategy"),
        "cooldown_active": status.get("cooldown_active"),
        "cooldown_remaining_seconds": status.get("cooldown_remaining_seconds"),
        "active_position_tick_feed_enabled": _active_position_tick_feed_enabled(),
        "active_position_dhan_ws_enabled": dhan_live_tick_feed_enabled(),
        "websocket_dependency_present": websocket_dependency_present(),
        "symbol_master_present": _symbol_master_present(),
        "loophole_status": loopholes.get("loophole_report_status"),
        "state_audit_status": self_heal_after.get("state_status"),
        "production_readiness_status": "PAPER_ONLY_SAFE" if self_heal_after.get("live_safety_status") == "PASS" else "BLOCKED",
        "agent_status": self_heal_after.get("agent_status"),
        "preflight_status": preflight.get("final_preflight_status"),
        "session_status": session.get("session_start_status"),
        "cycle_decision": cycle.get("final_decision"),
        "decision_status": cycle.get("final_decision"),
        "paper_auto_approval": "STOPPED",
        "live_status": "LIVE_BLOCKED",
        "self_heal_status_before": self_heal_before.get("self_heal_status"),
        "self_heal_status_after": self_heal_after.get("self_heal_status"),
        "warnings": warnings,
        "safe_next_action": preflight.get("next_safe_action") or self_heal_after.get("safe_next_action"),
        "final_verdict": "CORE_DATA_READY" if status.get("usable_for_strategy") and preflight.get("final_preflight_status") == "PAPER_PREFLIGHT_READY" else "MARKET_CLOSED_SAFE" if should_skip_provider(cal) else "CANDLES_STILL_BLOCKED" if candles_blocked and status.get("reason") in {"CORE_LTP_ONLY", "CANDLES_MISSING"} else "BLOCKED",
    }
    print(json.dumps(summary, indent=2, default=str))


if __name__ == "__main__":
    main()
