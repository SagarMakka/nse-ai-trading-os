from __future__ import annotations

import os
import signal
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from app.config import load_config
from app.paper_session_control import (
    CANONICAL_PAPER_SESSION,
    LEGACY_PAPER_SESSIONS,
    MARKET_OPEN_SUPERVISOR_SESSION,
    run_cmd,
    tmux_session_exists,
)
from app.position_monitor import open_paper_positions
from app.runtime_schema import runtime_schema_blockers
from app.state_guard import live_safety_flags, runtime_state_snapshot, validate_safety_flags
from app.storage import read_json, write_json

ROOT = Path(__file__).resolve().parents[1]
IST = ZoneInfo("Asia/Kolkata")

RUNTIME_OWNER = {
    "canonical_tmux_session": CANONICAL_PAPER_SESSION,
    "market_open_supervisor_session": MARKET_OPEN_SUPERVISOR_SESSION,
    "paper_session_command": "nse-paper-session --interval-seconds 60",
    "market_open_supervisor_command": "scripts/market_open_supervisor.py --paper",
    "day_controller_command": "scripts/day_controller.py",
    "auto_healer_command": "scripts/auto_healer_loop.py",
}

LEGACY_PROCESS_MARKERS = (
    "scripts/paper_session_loop.py",
    "scripts/market_open_supervisor.py",
    "scripts/day_controller.py",
    "scripts/auto_healer_loop.py",
    "scripts/auto_healer_once.py",
    "scripts/nse_paper_session.sh",
    "enginectl.sh",
)

def _now() -> str:
    return datetime.now(IST).isoformat()


def check_paper_safety(cfg: Any | None = None) -> dict[str, Any]:
    validation = validate_safety_flags(cfg)
    from app.paper_broker import paper_transaction_status
    from app.runtime_contradictions import collect_runtime_facts, detect_runtime_contradictions, runtime_contradiction_blockers as _rc_blockers
    txn = paper_transaction_status()
    schema_blockers = runtime_schema_blockers()
    blockers = list(validation["blockers"])
    if txn.get("blocker"):
        blockers.append(f"PAPER_TRANSACTION_{txn['blocker']}")
    for b in schema_blockers:
        if b not in blockers:
            blockers.append(b)
    _facts = collect_runtime_facts(cfg=cfg)
    _contradictions = detect_runtime_contradictions(_facts)
    for b in _rc_blockers(_contradictions):
        if b not in blockers:
            blockers.append(b)
    return {
        "safe": not blockers,
        "flags": validation["flags"],
        "blockers": blockers,
        "paper_transaction_blocker": txn.get("blocker"),
        "paper_transaction_issues": txn.get("issues"),
        "runtime_schema_blockers": schema_blockers,
        "runtime_contradictions": [str(c) for c in _contradictions],
    }


def _sanitize(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(k): _sanitize(v) for k, v in value.items() if "TOKEN" not in str(k).upper() and "CREDENTIAL" not in str(k).upper()}
    if isinstance(value, list):
        return [_sanitize(v) for v in value]
    if isinstance(value, str):
        out = value.replace(str(ROOT), "/root/nse-trading-engine")
        for marker in ("DHAN_ACCESS_TOKEN=", "ACCESS_TOKEN=", "TOKEN="):
            if marker in out:
                out = out.split(marker, 1)[0] + marker + "***"
        return out[:500]
    return value


def audit_runtime_guard(action: str, payload: dict[str, Any]) -> None:
    rows = read_json("runtime_guard_audit.json", []) or []
    if not isinstance(rows, list):
        rows = []
    rows.append({"timestamp": _now(), "action": action, **_sanitize(payload)})
    write_json("runtime_guard_audit.json", rows[-500:])


def tmux_sessions() -> list[dict[str, Any]]:
    proc = run_cmd(["tmux", "list-sessions", "-F", "#{session_name}"], timeout=5)
    if proc.returncode != 0:
        return []
    sessions: list[dict[str, Any]] = []
    for name in [line.strip() for line in proc.stdout.splitlines() if line.strip()]:
        pane = run_cmd(["tmux", "list-panes", "-t", name, "-F", "#{pane_current_path} #{pane_current_command} #{pane_pid}"], timeout=5)
        capture = run_cmd(["tmux", "capture-pane", "-pt", name, "-S", "-20"], timeout=5)
        process_text = ""
        if pane.returncode == 0:
            process_text = _pane_process_tree_text(pane.stdout)
        sessions.append(
            {
                "name": name,
                "pane": pane.stdout.strip()[:500] if pane.returncode == 0 else "",
                "tail": capture.stdout.strip()[:500] if capture.returncode == 0 else "",
                "process": process_text[:1000],
            }
        )
    return sessions


def _pane_process_tree_text(pane_stdout: str) -> str:
    pids: set[int] = set()
    for raw in pane_stdout.splitlines():
        parts = raw.strip().split()
        if not parts:
            continue
        try:
            pids.add(int(parts[-1]))
        except ValueError:
            continue
    if not pids:
        return ""
    rows = _process_rows()
    by_ppid: dict[int, list[dict[str, Any]]] = {}
    by_pid: dict[int, dict[str, Any]] = {}
    for row in rows:
        pid = int(row.get("pid") or 0)
        ppid = int(row.get("ppid") or 0)
        by_pid[pid] = row
        by_ppid.setdefault(ppid, []).append(row)
    seen: set[int] = set()
    commands: list[str] = []
    queue = list(pids)
    while queue:
        pid = queue.pop(0)
        if pid in seen:
            continue
        seen.add(pid)
        row = by_pid.get(pid)
        if row:
            commands.append(str(row.get("command") or ""))
        for child in by_ppid.get(pid, []):
            child_pid = int(child.get("pid") or 0)
            if child_pid not in seen:
                queue.append(child_pid)
    return "\n".join(commands)


def _is_api_runtime_session(row: dict[str, Any]) -> bool:
    name = str(row.get("name") or "")
    if name != "tradingengine":
        return False
    text = f"{row.get('pane') or ''}\n{row.get('tail') or ''}\n{row.get('process') or ''}"
    normalized = text.replace(":", " ")
    return bool(
        "paper_session_loop.py" not in text
        and (
            "app.api_server:app" in text
            or "app.api_server app" in normalized
            or ("uvicorn" in text and "api_server" in text)
        )
    )


def _is_legacy_tmux_session(row: dict[str, Any]) -> bool:
    name = str(row.get("name") or "")
    text = f"{row.get('pane') or ''}\n{row.get('tail') or ''}\n{row.get('process') or ''}"
    if name in {CANONICAL_PAPER_SESSION, MARKET_OPEN_SUPERVISOR_SESSION}:
        return False
    if _is_api_runtime_session(row):
        return False
    if name in LEGACY_PAPER_SESSIONS:
        return True
    if name.startswith("nse-paper-session") or name.startswith("nse-market-open-supervisor"):
        return True
    if name.startswith("nse-") and ("paper_session_loop.py" in text or "market_open_supervisor.py" in text):
        return True
    return str(ROOT) in text and any(marker in text for marker in LEGACY_PROCESS_MARKERS)


def legacy_tmux_sessions() -> list[dict[str, Any]]:
    return [row for row in tmux_sessions() if _is_legacy_tmux_session(row)]


def legacy_tmux_session_names() -> list[str]:
    return [str(row.get("name")) for row in legacy_tmux_sessions()]


def _process_rows() -> list[dict[str, Any]]:
    proc = run_cmd(["ps", "-eo", "pid=,ppid=,command="], timeout=5)
    if proc.returncode != 0:
        return []
    rows: list[dict[str, Any]] = []
    for line in proc.stdout.splitlines():
        parts = line.strip().split(None, 2)
        if len(parts) < 3:
            continue
        try:
            pid = int(parts[0])
            ppid = int(parts[1])
        except ValueError:
            continue
        rows.append({"pid": pid, "ppid": ppid, "command": parts[2]})
    return rows


def _state_pid() -> int | None:
    state = read_json("paper_session_state.json", {}) or {}
    try:
        pid = int(state.get("pid") or 0)
        return pid if pid > 0 else None
    except Exception:
        return None


def _is_repo_runtime_process(row: dict[str, Any]) -> bool:
    command = str(row.get("command") or "")
    if str(row.get("pid")) == str(os.getpid()):
        return False
    if str(ROOT) not in command and "/root/nse-trading-engine" not in command:
        return False
    if "app.api_server:app" in command and "paper_session_loop.py" not in command:
        return False
    return any(marker in command for marker in LEGACY_PROCESS_MARKERS)


def _canonical_process(row: dict[str, Any]) -> bool:
    command = str(row.get("command") or "")
    pid = int(row.get("pid") or 0)
    if "scripts/paper_session_loop.py" in command and pid == (_state_pid() or -1) and tmux_session_exists(CANONICAL_PAPER_SESSION):
        return True
    if "scripts/market_open_supervisor.py" in command and tmux_session_exists(MARKET_OPEN_SUPERVISOR_SESSION):
        return True
    return False


def legacy_processes() -> list[dict[str, Any]]:
    rows = [row for row in _process_rows() if _is_repo_runtime_process(row) and not _canonical_process(row)]
    current = os.getpid()
    return [row for row in rows if int(row.get("pid") or 0) != current]


def active_paper_orders() -> list[dict[str, Any]]:
    active: list[dict[str, Any]] = []
    for order in read_json("orders.json", []) or []:
        if not isinstance(order, dict):
            continue
        if str(order.get("mode", "PAPER")).upper() != "PAPER":
            continue
        status = str(order.get("status") or order.get("state") or "").upper()
        if status in {"OPEN", "PENDING", "PLACED", "SUBMITTED", "TRIGGER_PENDING", "READY"}:
            active.append(order)
    return active


def pending_exits() -> list[dict[str, Any]]:
    pending: list[dict[str, Any]] = []
    for pos in read_json("positions.json", []) or []:
        if not isinstance(pos, dict):
            continue
        if str(pos.get("mode", "PAPER")).upper() != "PAPER":
            continue
        status = str(pos.get("status") or "").upper()
        exit_status = str(pos.get("exit_status") or pos.get("exit_order_status") or "").upper()
        if status in {"EXIT_PENDING", "CLOSING"} or exit_status in {"PENDING", "PLACED", "SUBMITTED"}:
            pending.append(pos)
    return pending


def _scan_unsafe_flags_in_records(filename: str) -> dict[str, bool]:
    result = {"real_broker_order_path_called": False, "credentials_printed": False}
    records = read_json(filename, []) or []
    if not isinstance(records, list):
        return result
    for rec in records:
        if not isinstance(rec, dict):
            continue
        if bool(rec.get("real_broker_order_path_called")):
            result["real_broker_order_path_called"] = True
        if bool(rec.get("credentials_printed")):
            result["credentials_printed"] = True
        if result["real_broker_order_path_called"] and result["credentials_printed"]:
            return result
    return result


def runtime_cleanup_safety() -> dict[str, Any]:
    cfg = load_config()
    flags = live_safety_flags(cfg)
    state = runtime_state_snapshot()
    positions = open_paper_positions()
    exits = pending_exits()
    orders = active_paper_orders()
    pos_unsafe = _scan_unsafe_flags_in_records("positions.json")
    ord_unsafe = _scan_unsafe_flags_in_records("orders.json")
    blockers: list[str] = []
    if flags.get("trading_mode") != "PAPER":
        blockers.append("TRADING_MODE_NOT_PAPER")
    for key in ("live_order_enabled", "allow_live_trading", "real_broker_order_path_called", "credentials_printed"):
        if bool(flags.get(key)):
            blockers.append(f"{key.upper()}_UNSAFE")
    if pos_unsafe.get("real_broker_order_path_called") or ord_unsafe.get("real_broker_order_path_called"):
        blockers.append("REAL_BROKER_ORDER_PATH_CALLED_IN_POSITIONS_OR_ORDERS")
    if pos_unsafe.get("credentials_printed") or ord_unsafe.get("credentials_printed"):
        blockers.append("CREDENTIALS_PRINTED_IN_POSITIONS_OR_ORDERS")
    if positions:
        blockers.append("OPEN_PAPER_POSITIONS_PRESENT")
    if exits:
        blockers.append("PENDING_PAPER_EXITS_PRESENT")
    if orders:
        blockers.append("ACTIVE_PAPER_ORDERS_PRESENT")
    if state.get("state_file_health") not in {"OK", "CORRUPT_RECOVERED", "RECOVERABLE", "WARN"}:
        blockers.append(f"STATE_FILE_HEALTH_{state.get('state_file_health')}")
    if state.get("critical_state_blocked"):
        blockers.append(str(state.get("critical_state_reason") or "CRITICAL_STATE_BLOCKED"))
    if state.get("paper_transaction_blocker"):
        blockers.append(f"PAPER_TRANSACTION_{state['paper_transaction_blocker']}")
    return {
        "safety_result": "SAFE_TO_CLEAN_LEGACY_RUNTIME" if not blockers else "UNSAFE_TO_CLEAN_LEGACY_RUNTIME",
        "blockers": sorted({b for b in blockers if b}),
        "trading_mode": flags.get("trading_mode"),
        "live_order_enabled": flags.get("live_order_enabled"),
        "allow_live_trading": flags.get("allow_live_trading"),
        "real_broker_order_path_called": flags.get("real_broker_order_path_called"),
        "credentials_printed": flags.get("credentials_printed"),
        "pos_real_broker_order_path_called": pos_unsafe.get("real_broker_order_path_called"),
        "pos_credentials_printed": pos_unsafe.get("credentials_printed"),
        "ord_real_broker_order_path_called": ord_unsafe.get("real_broker_order_path_called"),
        "ord_credentials_printed": ord_unsafe.get("credentials_printed"),
        "open_positions_count": len(positions),
        "pending_exits_count": len(exits),
        "active_orders_count": len(orders),
        "state_file_health": state.get("state_file_health"),
        "next_operator_command": "nse-paper-check" if not blockers else "nse-paper-watch --once && nse-auto-healer --status",
    }


def runtime_conflicts() -> dict[str, Any]:
    legacy_sessions = legacy_tmux_sessions()
    legacy_procs = legacy_processes()
    canonical_active = tmux_session_exists(CANONICAL_PAPER_SESSION)
    supervisor_active = tmux_session_exists(MARKET_OPEN_SUPERVISOR_SESSION)
    api_sessions = [
        row.get("name")
        for row in tmux_sessions()
        if _is_api_runtime_session(row)
    ]
    return {
        "ownership_model": dict(RUNTIME_OWNER),
        "api_runtime_sessions": api_sessions,
        "legacy_sessions_found": [row.get("name") for row in legacy_sessions],
        "legacy_session_details": legacy_sessions,
        "legacy_processes_found": [{"pid": row.get("pid"), "command": str(row.get("command") or "")[:240]} for row in legacy_procs],
        "canonical_session_status": "ACTIVE" if canonical_active else "INACTIVE",
        "market_open_supervisor_status": "ACTIVE" if supervisor_active else "INACTIVE",
        "conflict_detected": bool(legacy_sessions or legacy_procs),
    }


def cleanup_legacy_runtime(*, no_heal: bool = False) -> dict[str, Any]:
    conflicts = runtime_conflicts()
    safety = runtime_cleanup_safety()
    result: dict[str, Any] = {
        "legacy_sessions_found": conflicts["legacy_sessions_found"],
        "legacy_processes_found": conflicts["legacy_processes_found"],
        "cleanup_action": "NONE",
        "cleanup_result": "NO_LEGACY_RUNTIME_FOUND",
        "canonical_session_status": conflicts["canonical_session_status"],
        "safety_result": safety["safety_result"],
        "safety": safety,
    }
    if not conflicts.get("conflict_detected"):
        audit_runtime_guard("LEGACY_RUNTIME_CLEANUP", result)
        return result
    if safety.get("blockers"):
        result.update(
            {
                "cleanup_action": "BLOCK_NEW_ENTRIES_AND_ESCALATE",
                "cleanup_result": "RED_ESCALATE",
                "blockers": safety.get("blockers"),
                "next_operator_command": safety.get("next_operator_command"),
                "new_entries_allowed": False,
            }
        )
        audit_runtime_guard("LEGACY_RUNTIME_CLEANUP_BLOCKED", result)
        return result
    if no_heal:
        result.update({"cleanup_action": "REPORT_ONLY", "cleanup_result": "NOT_RUN_NO_HEAL"})
        audit_runtime_guard("LEGACY_RUNTIME_CLEANUP_REPORT_ONLY", result)
        return result

    killed_sessions: list[dict[str, Any]] = []
    for name in conflicts["legacy_sessions_found"]:
        proc = run_cmd(["tmux", "kill-session", "-t", str(name)], timeout=10)
        killed_sessions.append({"session": name, "returncode": proc.returncode, "stderr": proc.stderr.strip()[:200]})
    killed_processes: list[dict[str, Any]] = []
    for row in legacy_processes():
        pid = int(row.get("pid") or 0)
        if pid <= 1 or pid == os.getpid():
            continue
        try:
            os.kill(pid, signal.SIGTERM)
            killed_processes.append({"pid": pid, "signal": "TERM", "command": str(row.get("command") or "")[:160]})
        except ProcessLookupError:
            killed_processes.append({"pid": pid, "signal": "ALREADY_EXITED"})
        except Exception as exc:
            killed_processes.append({"pid": pid, "signal": "FAILED", "reason": str(exc)[:160]})
    result.update(
        {
            "cleanup_action": "TERMINATE_LEGACY_RUNTIME_ONLY",
            "cleanup_result": "SUCCESS",
            "killed_sessions": killed_sessions,
            "killed_processes": killed_processes,
            "new_entries_allowed": True,
        }
    )
    audit_runtime_guard("LEGACY_RUNTIME_CLEANUP_SUCCESS", result)
    return result


def runtime_contradictions(snapshot: dict[str, Any]) -> list[str]:
    from app.runtime_contradictions import collect_runtime_facts, detect_runtime_contradictions
    facts = collect_runtime_facts(snapshot)
    return [str(c) for c in detect_runtime_contradictions(facts)]
