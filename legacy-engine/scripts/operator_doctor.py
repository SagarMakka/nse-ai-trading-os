#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASE = "http://127.0.0.1:8080"

import sys

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import load_config
from app.dhan_market_data import data_status
from app.exchange_calendar import calendar_status
from app.paper_auto_approval_state import STALE_AUTO_APPROVAL_NEUTRALIZER_COMMAND
from app.risk_engine import max_open_positions_for_mode, max_trades_per_day_for_mode, paper_trades_today
from app.status_taxonomy import classify_candle_readiness, next_safe_command, severity
from app.storage import read_json, read_only_state_context
from app.universe import load_cached_universe


def _run(cmd: list[str], timeout: int = 5) -> dict:
    started = time.monotonic()
    try:
        proc = subprocess.run(cmd, cwd=ROOT, text=True, capture_output=True, timeout=timeout)
        return {
            "returncode": proc.returncode,
            "elapsed_ms": int((time.monotonic() - started) * 1000),
            "stdout": proc.stdout.strip()[:4000],
            "stderr": proc.stderr.strip()[:400],
        }
    except subprocess.TimeoutExpired:
        return {"returncode": 124, "elapsed_ms": int((time.monotonic() - started) * 1000), "stdout": "", "stderr": "TIMEOUT"}


def _curl(path: str, timeout: int = 3) -> dict:
    out = _run(["curl", "-sS", "--max-time", str(timeout), f"{BASE}{path}"], timeout=timeout + 1)
    parsed = {}
    if out["stdout"]:
        try:
            parsed = json.loads(out["stdout"])
        except Exception:
            parsed = {"raw": out["stdout"][:400]}
    return {**out, "json": parsed}


def _json_file_status(name: str, default) -> dict:
    path = ROOT / "data" / name
    try:
        data = read_json(name, default)
        ok = isinstance(data, type(default))
        return {"status": "OK" if ok else "CACHE_CORRUPT", "path": str(path), "present": path.exists()}
    except Exception as exc:
        return {"status": "CACHE_CORRUPT", "path": str(path), "present": path.exists(), "error": str(exc)[:160]}


def _api_pid_status() -> dict:
    path = ROOT / "data" / "api.pid"
    try:
        text = path.read_text().strip()
        pid = int(text)
    except Exception:
        return {
            "status": "API_PID_MISSING",
            "pid": None,
            "pid_alive": False,
            "source_mode": "SNAPSHOT_ONLY",
            "freshness_class": "UNKNOWN_DATE",
            "can_block_today": False,
            "can_greenlight_today": False,
            "stale_reason": "API_PID_MISSING_OR_INVALID",
            "next_safe_action": "CHECK_RUNTIME_INTEGRATION",
        }
    alive = False
    try:
        os.kill(pid, 0)
        alive = True
    except Exception:
        alive = False
    return {
        "status": "API_PID_ALIVE" if alive else "API_PID_STALE",
        "pid": pid,
        "pid_alive": alive,
        "source_mode": "CURRENT_SESSION_EVIDENCE" if alive else "STALE_CACHE_DIAGNOSTIC_ONLY",
        "freshness_class": "CURRENT" if alive else "STALE_SAME_DAY",
        "can_block_today": False,
        "can_greenlight_today": False,
        "stale_reason": None if alive else "API_PID_PROCESS_NOT_RUNNING",
        "next_safe_action": "CHECK_RUNTIME_INTEGRATION" if not alive else "CHECK_API_HEALTH",
    }


def _doctor_next_safe_command(verdict: str, status_json: dict, lifecycle: dict) -> str:
    next_cmd = status_json.get("next_safe_command") or next_safe_command(verdict)
    if (
        "AUTO_APPROVAL_WITHOUT_SESSION" in (lifecycle.get("blockers") or [])
        or lifecycle.get("paper_auto_approval_state") == "AUTO_APPROVAL_WITHOUT_SESSION_BLOCKER"
    ):
        return STALE_AUTO_APPROVAL_NEUTRALIZER_COMMAND
    return next_cmd


def build_report() -> dict:
    started = time.monotonic()
    cwd = Path.cwd().resolve()
    cfg = load_config()
    live_safe = str(cfg.trading_mode).upper() == "PAPER" and not bool(cfg.allow_live_trading) and not bool(cfg.dhan_live_order_enabled)
    runtime = _curl("/paperclip/runtime/health", 3)
    readiness = _curl("/paperclip/paper-readiness", 3)
    status_proc = _run(["env", "PYTHONPATH=.", "venv/bin/python", "scripts/status_summary.py"], timeout=6)
    try:
        status_json = json.loads(status_proc["stdout"] or "{}")
    except Exception:
        status_json = {}
    universe = load_cached_universe(cfg)
    data = data_status(cfg)
    candle_status = classify_candle_readiness(
        {
            **data,
            "total_symbols_loaded": universe.get("symbol_count") or len(universe.get("symbols") or []) or data.get("symbols_requested_count"),
        }
    )
    auto = read_json("war_room_paper_auto_approval.json", {}) or {}
    paper_session = read_json("paper_session_state.json", {}) or {}
    positions = read_json("positions.json", []) or []
    open_positions = [p for p in positions if isinstance(p, dict) and str(p.get("status", "")).upper() == "OPEN"]
    try:
        from app.paper_runtime_lifecycle import canonical_paper_runtime_lifecycle

        lifecycle = canonical_paper_runtime_lifecycle(
            paper_session_state=paper_session if isinstance(paper_session, dict) else {},
            auto_approval_state=auto if isinstance(auto, dict) else {},
            positions=positions if isinstance(positions, list) else [],
            market_open=True,
        )
    except Exception:
        lifecycle = {}
    max_open_positions = max_open_positions_for_mode(cfg)
    paper_trade_count = paper_trades_today()
    paper_trade_limit = max_trades_per_day_for_mode(cfg)
    stale_positions = [p for p in open_positions if str(p.get("mode", "PAPER")).upper() == "PAPER" and not str(p.get("opened_at") or "").startswith(datetime.now().date().isoformat())]
    disk = shutil.disk_usage(str(ROOT))
    api_pid = _api_pid_status()
    api_status = runtime["json"].get("runtime_status") or ("API_SERVER_DOWN" if runtime["returncode"] else "UNKNOWN")
    if runtime["returncode"] and api_pid["status"] in {"API_PID_STALE", "API_PID_MISSING"}:
        api_status = "API_SERVER_DOWN_SNAPSHOT_ONLY"

    checks = {
        "root": {"status": "PASS" if cwd == ROOT else "PROJECT_ROOT_MISMATCH", "cwd": str(cwd), "expected": str(ROOT)},
        "venv": {"status": "PASS" if (ROOT / "venv/bin/python").exists() else "MISSING_VENV"},
        "api_runtime": {
            "status": api_status,
            "elapsed_ms": runtime["elapsed_ms"],
            "api_pid": api_pid,
        },
        "paper_readiness_endpoint": {"status": readiness["json"].get("paper_readiness_status") or ("READINESS_ENDPOINT_TIMEOUT" if readiness["returncode"] == 124 else "API_SERVER_DOWN"), "elapsed_ms": readiness["elapsed_ms"]},
        "status_summary": {"status": status_json.get("final_verdict") or ("READINESS_ENDPOINT_TIMEOUT" if status_proc["returncode"] == 124 else "UNKNOWN"), "elapsed_ms": status_proc["elapsed_ms"]},
        "universe_cache": {"status": "PASS" if universe.get("cache_valid") else "DATA_NOT_READY_UNIVERSE", "symbol_count": universe.get("symbol_count") or len(universe.get("symbols") or []), "cache_age_seconds": universe.get("cache_age_seconds")},
        "market_data_cache": {
            "status": candle_status["status"] if candle_status["status"] != "DATA_NOT_READY_CANDLES" else data.get("reason") or "DATA_NOT_READY_CANDLES",
            "ltp_count": data.get("ltp_count"),
            "candle_count": data.get("candle_count"),
            "required_candle_count": data.get("required_candle_count"),
            "available_candle_count": data.get("available_candle_count") or data.get("candle_count"),
            "candle_coverage_ratio": data.get("candle_coverage_ratio"),
            "minimum_required_for_strategy": data.get("minimum_required_for_strategy"),
            "missing_candle_count": candle_status["missing_candle_count"],
            "warnings": candle_status["warnings"],
            "cache_age_seconds": data.get("cache_age_seconds"),
        },
        "dhan_budget": {"status": "DHAN_COOLDOWN_ACTIVE" if data.get("cooldown_active") else "PASS", "remaining_seconds": data.get("cooldown_remaining_seconds")},
        "paper_auto_approval": {
            "status": lifecycle.get("paper_auto_approval_state") or ("STOPPED" if not auto.get("enabled") else "RUNNING_UNEXPECTED"),
            "enabled": bool(auto.get("enabled")),
            "can_run_now": bool(lifecycle.get("auto_approval_can_run_now")),
            "lifecycle_blockers": lifecycle.get("blockers") or [],
        },
        "paper_session": {
            "status": paper_session.get("status") or "NOT_RUNNING",
            "pid": paper_session.get("pid"),
            "cycle": paper_session.get("cycle"),
            "dry_run": bool(paper_session.get("dry_run", False)),
            "updated_at": paper_session.get("updated_at"),
        },
        "positions": {
            "status": "STALE_POSITION_BLOCKER" if stale_positions else "PASS",
            "open_positions_count": len(open_positions),
            "max_open_positions": max_open_positions,
            "remaining_position_slots": max(0, max_open_positions - len(open_positions)),
            "paper_trades_today": paper_trade_count,
            "paper_max_trades_per_day": paper_trade_limit,
            "risk_gate_reason": "Max paper trades per day reached" if paper_trade_count >= paper_trade_limit else None,
            "stale_positions_count": len(stale_positions),
        },
        "orders_file": _json_file_status("orders.json", []),
        "positions_file": _json_file_status("positions.json", []),
        "agent_pipeline": {"status": status_json.get("agent_status") or "UNKNOWN"},
        "risk_compliance_capital": status_json.get("risk_compliance_capital") or {},
        "calendar": calendar_status(getattr(cfg, "dhan_exchange_segment", "NSE_EQ")),
        "disk": {"free_mb": int(disk.free / 1024 / 1024), "status": "PASS" if disk.free > 512 * 1024 * 1024 else "LOW_DISK"},
        "live_flags": {
            "status": "PASS" if live_safe else "SAFETY_BLOCKER_LIVE_FLAGS",
            "trading_mode": cfg.trading_mode,
            "live_not_allowed": live_safe,
            "live_order_enabled": bool(cfg.dhan_live_order_enabled),
            "allow_live_trading": bool(cfg.allow_live_trading),
        },
    }

    verdict = status_json.get("final_verdict") or checks["paper_readiness_endpoint"]["status"]
    if not live_safe:
        verdict = "SAFETY_BLOCKER_LIVE_FLAGS"
    elif cwd != ROOT:
        verdict = "PROJECT_ROOT_MISMATCH"
    elif readiness["returncode"] == 124:
        verdict = "READINESS_ENDPOINT_TIMEOUT"
    elif checks["positions"]["status"] != "PASS":
        verdict = checks["positions"]["status"]

    next_cmd = _doctor_next_safe_command(verdict, status_json, lifecycle)
    if api_status == "API_SERVER_DOWN_SNAPSHOT_ONLY" and next_cmd in {"./enginectl.sh restart", "nse-start", "nse-start-now"}:
        next_cmd = "CHECK_RUNTIME_INTEGRATION"
    return {
        "verdict": verdict,
        "severity": severity(verdict),
        "reason": checks["status_summary"]["status"],
        "next_safe_command": next_cmd,
        "elapsed_ms": int((time.monotonic() - started) * 1000),
        "checks": checks,
        "summary": f"verdict={verdict}; next={next_cmd}",
        "paper_only": True,
        "real_broker_order_path_called": False,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="PAPER operator doctor. No orders, no live paths.")
    parser.add_argument("--paper", action="store_true", required=True)
    args = parser.parse_args(argv)
    if not args.paper:
        print(json.dumps({"verdict": "SAFETY_BLOCKER_WRONG_MODE", "next_safe_command": "nse-start"}, indent=2))
        return 2
    with read_only_state_context():
        report = build_report()
    print(json.dumps(report, indent=2, default=str))
    return 0 if severity(report.get("verdict")) in {"SAFE", "RECOVERABLE"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
