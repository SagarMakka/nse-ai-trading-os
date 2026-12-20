from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Any

from app.storage import read_json
from app.stale_state_contract import (
    CURRENT,
    CURRENT_SESSION_EVIDENCE,
    HISTORICAL_DIAGNOSTIC,
    evaluate_state_payload,
)

ROOT = Path(__file__).resolve().parents[1]
CANONICAL_PAPER_SESSION = "nse-paper-session"
LEGACY_PAPER_SESSIONS = ("tradingengine",)
PAPER_SESSION_COMMAND = (
    "cd /root/nse-trading-engine && "
    "nse-paper-session --interval-seconds 60 >> logs/paper_session.log 2>&1"
)
MARKET_OPEN_SUPERVISOR_SESSION = "nse-market-open-supervisor"
MARKET_OPEN_SUPERVISOR_COMMAND = (
    "cd /root/nse-trading-engine && "
    "env PYTHONPATH=. venv/bin/python scripts/market_open_supervisor.py --paper >> logs/market_open_supervisor.log 2>&1"
)


ACTIVE_PAPER_SESSION_STATUSES = {
    "PAPER_SESSION_READY",
    "PAPER_SESSION_RUNNING",
    "PAPER_SESSION_NO_VALID_SETUP",
    "PAPER_SESSION_ORDER_PLACED",
    "PAPER_SESSION_MONITORING_POSITION",
    "PAPER_ORDER_READY",
}


def run_cmd(cmd: list[str], timeout: int = 5) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(cmd, cwd=ROOT, text=True, capture_output=True, timeout=timeout)
    except FileNotFoundError:
        return subprocess.CompletedProcess(cmd, 127, "", "command not found")
    except subprocess.TimeoutExpired as exc:
        return subprocess.CompletedProcess(cmd, 124, exc.stdout or "", exc.stderr or "timeout")


def tmux_session_exists(name: str) -> bool:
    proc = run_cmd(["tmux", "has-session", "-t", name], timeout=5)
    if proc.returncode == 0:
        return True
    listing = run_cmd(["tmux", "ls"], timeout=5)
    return listing.returncode == 0 and any(line.startswith(f"{name}:") for line in listing.stdout.splitlines())


def _tmux_session_text(name: str) -> str:
    pane = run_cmd(["tmux", "list-panes", "-t", name, "-F", "#{pane_current_path} #{pane_current_command} #{pane_pid}"], timeout=5)
    capture = run_cmd(["tmux", "capture-pane", "-pt", name, "-S", "-20"], timeout=5)
    process = _pane_process_tree_text(pane.stdout) if pane.returncode == 0 else ""
    return f"{pane.stdout if pane.returncode == 0 else ''}\n{capture.stdout if capture.returncode == 0 else ''}\n{process}"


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
            rows.append({"pid": int(parts[0]), "ppid": int(parts[1]), "command": parts[2]})
        except ValueError:
            continue
    return rows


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
    by_pid = {int(row.get("pid") or 0): row for row in rows}
    by_ppid: dict[int, list[dict[str, Any]]] = {}
    for row in rows:
        by_ppid.setdefault(int(row.get("ppid") or 0), []).append(row)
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


def _is_api_runtime_text(name: str, text: str) -> bool:
    normalized = text.replace(":", " ")
    return bool(
        name == "tradingengine"
        and "paper_session_loop.py" not in text
        and (
            "app.api_server:app" in text
            or "app.api_server app" in normalized
            or ("uvicorn" in text and "api_server" in text)
        )
    )


def pid_alive(pid: int | None) -> bool:
    if not pid or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except Exception:
        return False


def paper_session_pid_active() -> bool:
    try:
        from app.runtime_lifecycle_coordinator import active_runtime_lease

        return bool(active_runtime_lease().get("active"))
    except Exception:
        pass
    state = read_json("paper_session_state.json", {}) or {}
    if str(state.get("status") or "").upper() not in ACTIVE_PAPER_SESSION_STATUSES:
        return False
    try:
        pid = int(state.get("pid") or 0)
    except Exception:
        return False
    if pid <= 0 or not pid_alive(pid):
        return False
    expected_identity = state.get("process_identity")
    expected_start = state.get("process_start_time")
    if not expected_identity and not expected_start:
        return False
    try:
        from app.runtime_lifecycle_coordinator import process_identity

        current = process_identity(pid)
    except Exception:
        return False
    if expected_identity:
        return bool(current.get("alive") and current.get("identity") == expected_identity)
    return bool(current.get("alive") and current.get("process_start_time") == expected_start)


def market_open_supervisor_active() -> bool:
    return tmux_session_exists(MARKET_OPEN_SUPERVISOR_SESSION)


def market_open_supervisor_state() -> dict[str, Any]:
    state = read_json("market_open_supervisor_state.json", {}) or {}
    return state if isinstance(state, dict) else {}


def canonical_paper_session_active() -> bool:
    # Tmux is only a container.  A stale shell/pane must never be treated as a
    # live PAPER runtime.  Canonical authority is the fenced runtime lease
    # bound to the exact process identity.
    return paper_session_pid_active()


def canonical_paper_session_evidence(
    paper_session_state: dict[str, Any] | None,
    *,
    session_process_active: bool | None = None,
    state_contract: Any | None = None,
    max_current_age_seconds: int = 150,
) -> dict[str, Any]:
    """Return one fail-closed session observation for startup consumers.

    A current state file is diagnostic evidence only until the fenced runtime
    process is active.  This deliberately prevents a stale RUNNING status (or
    a tmux container) from fabricating current PAPER runtime authority.
    """
    state = paper_session_state if isinstance(paper_session_state, dict) else {}
    active = canonical_paper_session_active() if session_process_active is None else bool(session_process_active)
    if active:
        return {
            "paper_session_state": "RUNNING",
            "paper_session_source_mode": CURRENT_SESSION_EVIDENCE,
            "paper_session_freshness_class": CURRENT,
            "paper_session_current_vs_historical": CURRENT_SESSION_EVIDENCE,
            "paper_session_stale_reason": None,
            "paper_session_process_active_now": True,
        }

    contract = state_contract or evaluate_state_payload(
        state,
        file_name="paper_session_state.json",
        max_current_age_seconds=max_current_age_seconds,
        can_block_if_current=True,
        can_greenlight_if_current=False,
        next_safe_action_current="CHECK_RUNTIME_PROCESS_EVIDENCE",
        next_safe_action_stale="IGNORE_HISTORICAL_SESSION_STATE",
    )
    reported_state = str(state.get("status") or "STOPPED").upper()
    return {
        "paper_session_state": "STOPPED" if reported_state in ACTIVE_PAPER_SESSION_STATUSES | {"RUNNING", "ACTIVE"} else reported_state,
        "paper_session_source_mode": "INACTIVE_SESSION_EVIDENCE",
        "paper_session_freshness_class": "UNKNOWN_DATE",
        "paper_session_current_vs_historical": HISTORICAL_DIAGNOSTIC,
        "paper_session_stale_reason": getattr(contract, "stale_reason", None) or "SESSION_PROCESS_INACTIVE",
        "paper_session_process_active_now": False,
    }


def legacy_paper_sessions() -> list[str]:
    listing = run_cmd(["tmux", "list-sessions", "-F", "#{session_name}"], timeout=5)
    if listing.returncode != 0:
        return [name for name in LEGACY_PAPER_SESSIONS if tmux_session_exists(name)]
    found: list[str] = []
    for raw in listing.stdout.splitlines():
        name = raw.strip()
        if not name or name in {CANONICAL_PAPER_SESSION, MARKET_OPEN_SUPERVISOR_SESSION}:
            continue
        text = _tmux_session_text(name)
        if _is_api_runtime_text(name, text):
            continue
        if name.startswith("nse-paper-session") or name.startswith("nse-market-open-supervisor"):
            found.append(name)
        elif name in LEGACY_PAPER_SESSIONS and "paper_session_loop.py" in text:
            found.append(name)
    return sorted(set(found))


def duplicate_session_blocker() -> dict[str, Any]:
    proc = run_cmd(["ps", "-eo", "pid=,command="], timeout=5)
    paper_processes: list[str] = []
    if proc.returncode == 0:
        for line in proc.stdout.splitlines():
            if "paper_session_loop.py" in line:
                paper_processes.append(line.strip()[:240])
    legacy = legacy_paper_sessions()
    canonical = canonical_paper_session_active()
    blocked = len(paper_processes) > 1
    return {
        "canonical_session": CANONICAL_PAPER_SESSION,
        "canonical_active": canonical,
        "legacy_sessions": legacy,
        "paper_session_process_count": len(paper_processes),
        "paper_session_processes": paper_processes,
        "duplicate_session_blocked": blocked,
        "reason": "DUPLICATE_PAPER_SESSION_LOOP_PROCESSES" if blocked else None,
        "next_safe_command": "nse-paper-stop" if blocked else None,
    }


def start_tmux_session(name: str, command: str, timeout: int = 10) -> subprocess.CompletedProcess[str]:
    return run_cmd(["tmux", "new-session", "-d", "-s", name, command], timeout=timeout)


def start_canonical_paper_session_if_safe(
    *,
    reason: str = "MARKET_OPEN_SESSION_STOPPED",
    explicit_start: bool = False,
    requested_by: str = "paper_session_control",
    supervisor_generation: int | None = None,
    supervisor_pid: int | None = None,
) -> dict[str, Any]:
    from app.runtime_lifecycle_coordinator import start_paper_session

    return start_paper_session(
        reason=reason,
        command=PAPER_SESSION_COMMAND,
        session_name=CANONICAL_PAPER_SESSION,
        explicit_start=explicit_start,
        requested_by=requested_by,
        supervisor_generation=supervisor_generation,
        supervisor_pid=supervisor_pid,
    )
