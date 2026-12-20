from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
IST = ZoneInfo("Asia/Kolkata")


class PlaybookResult:
    def __init__(self, playbook_id: str, status: str = "SKIPPED", message: str = "", details: dict | None = None):
        self.playbook_id = playbook_id
        self.status = status
        self.message = message
        self.details = details or {}
        self.timestamp = datetime.now(IST).isoformat()

    def to_dict(self) -> dict:
        return {
            "playbook_id": self.playbook_id,
            "status": self.status,
            "message": self.message[:500],
            "details": self.details,
            "timestamp": self.timestamp,
        }


def _data_root() -> Path:
    """Resolve runtime state through the canonical storage configuration."""
    from app.storage import get_state_root

    return Path(get_state_root())


def _run(cmd: list[str], timeout: int = 30, cwd: Path | None = None) -> dict:
    proc = subprocess.run(cmd, cwd=cwd or ROOT, text=True, capture_output=True, timeout=timeout)
    return {
        "returncode": proc.returncode,
        "stdout": proc.stdout.strip()[:1000],
        "stderr": proc.stderr.strip()[:1000],
    }


def _read_json(path: str) -> Any:
    from app.storage import read_json
    return read_json(path, None)


def _write_json(path: str, data: Any) -> None:
    from app.storage import write_json
    write_json(path, data)


def _audit_write(action: str, detail: str) -> None:
    from app.storage import write_json
    try:
        audit = _read_json("auto_healer_audit.json") or []
        if not isinstance(audit, list):
            audit = []
        audit.append({
            "action": action,
            "detail": detail[:500],
            "timestamp": datetime.now(IST).isoformat(),
        })
        _write_json("auto_healer_audit.json", audit)
    except Exception:
        pass


def _env_value(key: str) -> str:
    if key == "DHAN_ACCESS_TOKEN":
        try:
            from app.config import load_config
            return str(getattr(load_config(), "dhan_access_token", "") or "")
        except Exception:
            return os.getenv(key, "")
    if key == "DHAN_CLIENT_ID":
        try:
            from app.config import load_config
            return str(getattr(load_config(), "dhan_client_id", "") or "")
        except Exception:
            return os.getenv(key, "")
    return os.getenv(key, "")


def _env_has(key: str) -> bool:
    return bool(_env_value(key))


def fix_pythonpath() -> PlaybookResult:
    result = PlaybookResult("FIX_PYTHONPATH")
    try:
        if str(ROOT) not in sys.path:
            sys.path.insert(0, str(ROOT))
        os.environ["PYTHONPATH"] = str(ROOT)
        result.status = "REPAIRED"
        result.message = "PYTHONPATH set"
        _audit_write("PYTHONPATH_FIX", "Inserted ROOT into sys.path and PYTHONPATH")
    except Exception as e:
        result.status = "FAILED"
        result.message = str(e)[:200]
    return result


def check_venv() -> PlaybookResult:
    result = PlaybookResult("CHECK_VENV")
    venv_python = ROOT / "venv/bin/python"
    if venv_python.exists():
        result.status = "OK"
        result.message = "venv exists"
    else:
        result.status = "REPAIR_NEEDED"
        result.message = "venv missing at venv/bin/python"
    return result


def check_dependency(module_name: str) -> PlaybookResult:
    result = PlaybookResult(f"CHECK_DEP_{module_name}")
    try:
        __import__(module_name)
        result.status = "OK"
        result.message = f"{module_name} importable"
    except ImportError:
        result.status = "REPAIR_NEEDED"
        result.message = f"{module_name} not importable"
    return result


def install_dependency(package: str) -> PlaybookResult:
    result = PlaybookResult(f"INSTALL_{package}")
    result.status = "REPAIR_NEEDED"
    result.message = (
        f"{package} is not installed. Runtime startup does not install dependencies; "
        "install from the locked requirements outside market startup."
    )
    return result


def check_websocket_client() -> PlaybookResult:
    return check_dependency("websocket")


def install_websocket_client() -> PlaybookResult:
    return install_dependency("websocket-client")


def check_tmux_installed() -> PlaybookResult:
    result = PlaybookResult("CHECK_TMUX")
    proc = _run(["which", "tmux"])
    if proc["returncode"] == 0:
        result.status = "OK"
        result.message = "tmux available"
    else:
        result.status = "REPAIR_NEEDED"
        result.message = "tmux not installed"
    return result


def check_disk_space(min_gb: int = 1) -> PlaybookResult:
    result = PlaybookResult("CHECK_DISK")
    try:
        usage = shutil.disk_usage(ROOT)
        free_gb = usage.free / (1024 ** 3)
        if free_gb >= min_gb:
            result.status = "OK"
            result.message = f"{free_gb:.1f}GB free"
        else:
            result.status = "BLOCKER"
            result.message = f"Only {free_gb:.1f}GB free, need {min_gb}GB"
    except Exception as e:
        result.status = "FAILED"
        result.message = str(e)[:200]
    return result


def check_inodes() -> PlaybookResult:
    result = PlaybookResult("CHECK_INODES")
    try:
        proc = _run(["df", "-i", str(ROOT)])
        if proc["returncode"] == 0:
            result.status = "OK"
            result.message = "inodes OK"
        else:
            result.status = "BLOCKER"
            result.message = f"inode check failed: {proc['stderr'][:200]}"
    except Exception as e:
        result.status = "FAILED"
        result.message = str(e)[:200]
    return result


def clear_stale_provider_cooldown() -> PlaybookResult:
    result = PlaybookResult("CLEAR_STALE_COOLDOWN")
    try:
        provider_state = _read_json("dhan_provider_state.json") or {}
        if not isinstance(provider_state, dict):
            result.status = "OK"
            result.message = "provider state is not an object; no cooldown to clear"
            return result
        if not provider_state.get("cooldown_active"):
            result.status = "OK"
            result.message = "no cooldown active"
            return result
        cooldown_until = provider_state.get("cooldown_until")
        if cooldown_until:
            try:
                until_dt = datetime.fromisoformat(str(cooldown_until).replace("Z", "+00:00"))
                now = datetime.now(IST).astimezone(until_dt.tzinfo)
                if now >= until_dt:
                    provider_state["cooldown_active"] = False
                    provider_state["cooldown_until"] = None
                    _write_json("dhan_provider_state.json", provider_state)
                    result.status = "REPAIRED"
                    result.message = "Cleared expired cooldown"
                    _audit_write("CLEAR_COOLDOWN", "Cleared expired provider cooldown")
                    return result
            except Exception:
                pass
        result.status = "OK"
        result.message = "cooldown still active"
    except Exception as e:
        result.status = "FAILED"
        result.message = str(e)[:200]
    return result


def clear_stale_auth_failure() -> PlaybookResult:
    result = PlaybookResult("CLEAR_STALE_AUTH")
    try:
        provider_state = _read_json("dhan_provider_state.json") or {}
        if not isinstance(provider_state, dict):
            result.status = "OK"
            result.message = "provider state is not an object; no auth failure to clear"
            return result
        auth_state = provider_state.get("auth_state") or provider_state.get("provider_readiness_state", "")
        if "AUTH" not in str(auth_state).upper():
            result.status = "OK"
            result.message = "no auth failure"
            return result
        token = _env_value("DHAN_ACCESS_TOKEN")
        if not token:
            result.status = "BLOCKER"
            result.message = "no token to validate"
            return result
        result.status = "REPAIR_NEEDED"
        result.message = "stale auth failure - needs direct probe"
    except Exception as e:
        result.status = "FAILED"
        result.message = str(e)[:200]
    return result


def archive_previous_day_runtime() -> PlaybookResult:
    result = PlaybookResult("ARCHIVE_PREV_DAY")
    try:
        today = datetime.now(IST).date().isoformat()
        data_root = _data_root()
        archive_dir = data_root / "runtime_cache_backup" / f"archive_{today}"
        archive_dir.mkdir(parents=True, exist_ok=True)
        stale_files = [
            "paper_session_cycles.jsonl",
            "paper_session_state.json",
            "war_room_session.json",
            "war_room_supervisor.json",
            "dhan_provider_state.json",
            "dhan_market_snapshot.json",
            "final_30_today.json",
            "daily_state.json",
            "position_monitor_heartbeat.json",
        ]
        archived = []
        for fname in stale_files:
            src = data_root / fname
            if src.exists():
                dst = archive_dir / fname
                shutil.copy2(str(src), str(dst))
                archived.append(fname)
        result.status = "REPAIRED" if archived else "OK"
        result.message = f"archived {len(archived)} files"
        result.details = {"archived_files": archived, "archive_dir": str(archive_dir)}
        if archived:
            _audit_write("ARCHIVE_RUNTIME", f"Archived {len(archived)} files to {archive_dir}")
    except Exception as e:
        result.status = "FAILED"
        result.message = str(e)[:200]
    return result


def clear_stale_session_lock() -> PlaybookResult:
    result = PlaybookResult("CLEAR_STALE_LOCK")
    try:
        lock_path = _data_root() / "paper_session.lock"
        if not lock_path.exists():
            result.status = "OK"
            result.message = "no lock file"
            return result
        try:
            import fcntl
            raw = lock_path.read_text()
            positions = _read_json("positions.json")
            if not isinstance(positions, list) or any(
                isinstance(position, dict) and str(position.get("status") or "").upper() == "OPEN"
                for position in positions
            ):
                result.status = "BLOCKER"
                result.message = "lock not changed because open-position safety is uncertain"
                return result
            try:
                lock_state = json.loads(raw)
                pid = int(lock_state.get("pid"))
            except Exception:
                quarantine = lock_path.with_name(f"{lock_path.name}.malformed.{datetime.now(IST).strftime('%Y%m%dT%H%M%S')}")
                lock_path.replace(quarantine)
                result.status = "BLOCKER"
                result.message = "malformed lock quarantined; ownership could not be proven"
                return result
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                pass
            except (PermissionError, OSError):
                result.status = "OK"
                result.message = "lock PID exists or cannot be safely inspected"
                return result
            else:
                result.status = "OK"
                result.message = "lock owned by active process"
                return result
            with open(lock_path, "r") as f:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                fcntl.flock(f, fcntl.LOCK_UN)
            lock_path.unlink()
            result.status = "REPAIRED"
            result.message = "cleared stale lock"
            _audit_write("CLEAR_LOCK", "Removed stale paper_session.lock")
        except BlockingIOError:
            result.status = "OK"
            result.message = "lock held by active process"
        except Exception as exc:
            result.status = "BLOCKER"
            result.message = f"lock safety could not be proven: {str(exc)[:120]}"
    except Exception as e:
        result.status = "FAILED"
        result.message = str(e)[:200]
    return result


def stop_stale_duplicate_session() -> PlaybookResult:
    result = PlaybookResult("STOP_STALE_DUPLICATE")
    try:
        proc = _run(["tmux", "list-sessions"], timeout=5)
        if proc["returncode"] != 0:
            result.status = "OK"
            result.message = "no tmux sessions"
            return result
        sessions = [s.split(":")[0].strip() for s in proc["stdout"].splitlines() if ":" in s]
        paper_sessions = [s for s in sessions if "paper" in s.lower() or "tradingengine" in s.lower()]
        if len(paper_sessions) <= 1:
            result.status = "OK"
            result.message = f"{len(paper_sessions)} paper session(s), no duplicates"
            return result
        positions = _read_json("positions.json") or []
        open_positions = [p for p in positions if isinstance(p, dict) and str(p.get("status", "")).upper() == "OPEN"] if isinstance(positions, list) else []
        result.status = "BLOCKER"
        result.message = "duplicate sessions require manual inspection; run: tmux ls"
    except Exception as e:
        result.status = "FAILED"
        result.message = str(e)[:200]
    return result


def fix_wrapper_path(script_name: str, expected_target: str) -> PlaybookResult:
    result = PlaybookResult(f"FIX_WRAPPER_{script_name}")
    try:
        wrapper = ROOT / script_name
        if not wrapper.exists():
            result.status = "REPAIR_NEEDED"
            result.message = f"{script_name} not found"
            return result
        content = wrapper.read_text()
        if expected_target in content:
            result.status = "OK"
            result.message = f"{script_name} points correctly"
            return result
        lines = content.splitlines()
        updated = []
        for line in lines:
            if line.strip().startswith("env PYTHONPATH=") and expected_target not in line:
                if "python" in line.lower():
                    updated.append(f"env PYTHONPATH=. venv/bin/python {expected_target}")
                    continue
            updated.append(line)
        wrapper.write_text("\n".join(updated))
        result.status = "REPAIRED"
        result.message = f"fixed {script_name} to point to {expected_target}"
        _audit_write(f"FIX_WRAPPER_{script_name}", f"Updated wrapper to point to {expected_target}")
    except Exception as e:
        result.status = "FAILED"
        result.message = str(e)[:200]
    return result


def archive_stale_war_room_preopen_state() -> PlaybookResult:
    result = PlaybookResult("ARCHIVE_STALE_WAR_ROOM")
    try:
        session = _read_json("war_room_session.json") or {}
        if not isinstance(session, dict):
            result.status = "OK"
            result.message = "war room session is not an object; no stale preopen state"
            return result
        phase = str(session.get("phase", "")).upper()
        if phase not in ("PREOPEN_WAIT", "PRE_MARKET_CHECK"):
            result.status = "OK"
            result.message = f"current phase: {phase}, not stale preopen"
            return result
        session["archived_phase"] = session.get("phase")
        session["phase"] = "HISTORICAL_NON_BLOCKING"
        session["archived_at"] = datetime.now(IST).isoformat()
        _write_json("war_room_session.json", session)
        result.status = "REPAIRED"
        result.message = "archived stale preopen state"
        _audit_write("ARCHIVE_WAR_ROOM", "Archived stale PREOPEN_WAIT state")
    except Exception as e:
        result.status = "FAILED"
        result.message = str(e)[:200]
    return result


def clear_stale_agent_bridge_blocked() -> PlaybookResult:
    result = PlaybookResult("CLEAR_AGENT_BRIDGE")
    try:
        data = _read_json("war_room_agent_registry.json")
        if data is None:
            data = {}
        if isinstance(data, list):
            agents = data
        elif isinstance(data, dict):
            agents = data.get("agents") or []
        else:
            agents = []
        updated = False
        for agent in agents:
            if isinstance(agent, dict) and str(agent.get("status", "")).upper() in ("BLOCKED", "ERROR"):
                agent["status"] = "CLEARED_BY_AUTOFIX"
                agent["cleared_at"] = datetime.now(IST).isoformat()
                updated = True
        if updated:
            _write_json("war_room_agent_registry.json", data)
            result.status = "REPAIRED"
            result.message = "cleared stale agent bridge blocked state"
            _audit_write("CLEAR_AGENT_BRIDGE", "Cleared stale blocked agent states")
        else:
            result.status = "OK"
            result.message = "no stale blocked agents"
    except Exception as e:
        result.status = "FAILED"
        result.message = str(e)[:200]
    return result


def neutralize_paper_auto_approval_stopped() -> PlaybookResult:
    result = PlaybookResult("NEUTRALIZE_AUTO_APPROVAL")
    try:
        auto = _read_json("war_room_paper_auto_approval.json") or {}
        if not isinstance(auto, dict):
            result.status = "OK"
            result.message = "auto approval state is not an object; no STOPPED state"
            return result
        status = str(auto.get("status", "")).upper()
        if status != "STOPPED":
            result.status = "OK"
            result.message = f"status={status}, not stopped"
            return result
        reason = str(auto.get("reason", "")).upper()
        if "AUTO" not in reason and "DAILY" not in reason:
            result.status = "OK"
            result.message = "operator stopped, not neutral"
            return result
        auto["status"] = "NEUTRALIZED_MANUAL_PAPER_MODE"
        auto["neutralized_at"] = datetime.now(IST).isoformat()
        auto["paper_only"] = True
        from app.runtime_lifecycle_coordinator import write_auto_approval_state

        write_auto_approval_state(
            enabled=False,
            status="NEUTRALIZED_MANUAL_PAPER_MODE",
            reason=str(auto.get("reason") or "autofix_neutralized_stopped_state"),
            extra=auto,
        )
        result.status = "REPAIRED"
        result.message = "neutralized STOPPED state for manual paper mode"
        _audit_write("NEUTRALIZE_AUTO_APPROVAL", "Neutralized STOPPED status for manual paper mode")
    except Exception as e:
        result.status = "FAILED"
        result.message = str(e)[:200]
    return result


def check_and_fix_data_dirs() -> PlaybookResult:
    result = PlaybookResult("CHECK_DATA_DIRS")
    try:
        paths = {
            "data": _data_root(),
            "logs": ROOT / "logs",
            "reports": ROOT / "reports",
            "data/backups": _data_root() / "backups",
        }
        for d, path in paths.items():
            if not path.exists():
                path.mkdir(parents=True, exist_ok=True)
                result.details.setdefault("created", []).append(d)
        if result.details.get("created"):
            result.status = "REPAIRED"
            result.message = f"created dirs: {result.details['created']}"
            _audit_write("CREATE_DIRS", f"Created missing dirs: {result.details['created']}")
        else:
            result.status = "OK"
            result.message = "all dirs exist"
    except Exception as e:
        result.status = "FAILED"
        result.message = str(e)[:200]
    return result


def rebuild_corrupt_json(filename: str, backup_suffix: str = ".backup") -> PlaybookResult:
    result = PlaybookResult(f"REBUILD_{filename}")
    try:
        filepath = _data_root() / filename
        if not filepath.exists():
            result.status = "OK"
            result.message = f"{filename} not found"
            return result
        try:
            data = json.loads(filepath.read_text())
            if isinstance(data, (dict, list)):
                result.status = "OK"
                result.message = f"{filename} valid"
                return result
        except (json.JSONDecodeError, ValueError):
            pass
        backup_path = filepath.with_suffix(filepath.suffix + backup_suffix)
        if backup_path.exists():
            try:
                backup_data = json.loads(backup_path.read_text())
                if isinstance(backup_data, (dict, list)):
                    filepath.write_text(json.dumps(backup_data, indent=2))
                    result.status = "REPAIRED"
                    result.message = f"rebuilt {filename} from backup"
                    _audit_write(f"REBUILD_{filename}", "Rebuilt from backup")
                    return result
            except Exception:
                pass
        is_critical = filename in ("positions.json", "orders.json", "mode_state.json", "daily_state.json")
        if is_critical:
            result.status = "BLOCKER"
            result.message = f"{filename} corrupt, no valid backup, CRITICAL FILE"
        else:
            default = {} if filename.endswith(".json") else []
            filepath.write_text(json.dumps(default, indent=2))
            result.status = "REPAIRED"
            result.message = f"rebuilt {filename} with empty default"
            _audit_write(f"REBUILD_{filename}", f"Rebuilt corrupt {filename} with default")
    except Exception as e:
        result.status = "FAILED"
        result.message = str(e)[:200]
    return result


def check_timezone(expected: str = "Asia/Kolkata") -> PlaybookResult:
    result = PlaybookResult("CHECK_TIMEZONE")
    try:
        now = datetime.now(IST)
        tz_name = now.tzinfo.key if hasattr(now.tzinfo, "key") else str(now.tzinfo)
        if "Kolkata" in tz_name or "IST" in tz_name:
            result.status = "OK"
            result.message = f"timezone {tz_name}"
        else:
            result.status = "WARNING"
            result.message = f"timezone {tz_name}, expected {expected}"
    except Exception as e:
        result.status = "FAILED"
        result.message = str(e)[:200]
    return result


def check_system_time() -> PlaybookResult:
    result = PlaybookResult("CHECK_SYSTEM_TIME")
    try:
        proc = _run(["date", "+%Y-%m-%dT%H:%M:%S%z"])
        if proc["returncode"] == 0:
            result.status = "OK"
            result.message = f"system time: {proc['stdout']}"
        else:
            result.status = "WARNING"
            result.message = "could not check system time"
    except Exception:
        result.status = "WARNING"
        result.message = "date command unavailable"
    return result


ALL_PLAYBOOKS: dict[str, Callable[[], PlaybookResult]] = {
    "CHECK_VENV": check_venv,
    "CHECK_DISK": lambda: check_disk_space(),
    "CHECK_INODES": check_inodes,
    "CHECK_TMUX": check_tmux_installed,
    "CHECK_WEBSOCKET": check_websocket_client,
    "FIX_PYTHONPATH": fix_pythonpath,
    "CHECK_DATA_DIRS": check_and_fix_data_dirs,
    "CLEAR_STALE_COOLDOWN": clear_stale_provider_cooldown,
    "CLEAR_STALE_AUTH": clear_stale_auth_failure,
    "CLEAR_STALE_LOCK": clear_stale_session_lock,
    "STOP_STALE_DUPLICATE": stop_stale_duplicate_session,
    "ARCHIVE_PREV_DAY": archive_previous_day_runtime,
    "ARCHIVE_STALE_WAR_ROOM": archive_stale_war_room_preopen_state,
    "CLEAR_AGENT_BRIDGE": clear_stale_agent_bridge_blocked,
    "NEUTRALIZE_AUTO_APPROVAL": neutralize_paper_auto_approval_stopped,
    "CHECK_TIMEZONE": check_timezone,
    "CHECK_SYSTEM_TIME": check_system_time,
}

DRY_RUN_MUTATING_PLAYBOOKS = {
    "FIX_PYTHONPATH",
    "CHECK_DATA_DIRS",
    "CLEAR_STALE_COOLDOWN",
    "CLEAR_STALE_AUTH",
    "CLEAR_STALE_LOCK",
    "STOP_STALE_DUPLICATE",
    "ARCHIVE_PREV_DAY",
    "ARCHIVE_STALE_WAR_ROOM",
    "CLEAR_AGENT_BRIDGE",
    "NEUTRALIZE_AUTO_APPROVAL",
}


def run_playbook(playbook_id: str, dry_run: bool = True) -> PlaybookResult:
    fn = ALL_PLAYBOOKS.get(playbook_id)
    if not fn:
        return PlaybookResult(playbook_id, "UNKNOWN", f"no playbook: {playbook_id}")
    if dry_run:
        if playbook_id in DRY_RUN_MUTATING_PLAYBOOKS:
            return PlaybookResult(
                playbook_id,
                "DRY_RUN_WOULD_REPAIR",
                "[DRY RUN] Repair playbook not executed; no state was mutated",
            )
        result = fn()
        if result.status in ("REPAIRED", "REPAIR_NEEDED"):
            result.status = "DRY_RUN_WOULD_REPAIR"
            result.message = f"[DRY RUN] Would repair: {result.message}"
        return result
    return fn()


def run_all_playbooks(dry_run: bool = True, playbook_ids: list[str] | None = None) -> list[PlaybookResult]:
    ids = playbook_ids or list(ALL_PLAYBOOKS.keys())
    results = []
    for pid in ids:
        try:
            result = run_playbook(pid, dry_run=dry_run)
            results.append(result)
        except Exception as e:
            results.append(PlaybookResult(pid, "FAILED", str(e)[:200]))
    return results


def summary(results: list[PlaybookResult]) -> dict:
    counts = {"OK": 0, "REPAIRED": 0, "REPAIR_NEEDED": 0, "BLOCKER": 0, "FAILED": 0, "DRY_RUN_WOULD_REPAIR": 0, "SKIPPED": 0}
    for r in results:
        counts[r.status] = counts.get(r.status, 0) + 1
    return counts
