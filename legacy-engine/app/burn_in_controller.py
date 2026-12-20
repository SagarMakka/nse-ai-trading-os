from __future__ import annotations

import hashlib
import fcntl
import json
import os
import re
import stat
import subprocess
import tempfile
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator
from zoneinfo import ZoneInfo

from app import storage

PERMIT_LEDGER_FILE = "burn_in_permit_ledger.json"
PERMIT_LEDGER_LOCK_FILE = "burn-in-permit-consume.lock"
PERMIT_LEDGER_MAX_BYTES = 1024 * 1024
IST = ZoneInfo("Asia/Kolkata")
SUPERVISED_AUTH_RE = re.compile(r"^OPERATOR_AUTHORIZATION: RUN_SUPERVISED_PAPER_SESSION_([1-9][0-9]*)$")
PILOT_AUTH_RE = re.compile(r"^OPERATOR_AUTHORIZATION: RUN_LIMITED_UNATTENDED_PAPER_PILOT_SESSION_([1-9][0-9]*)$")
CONFIRMATION_TEXT = "OPERATOR_CONFIRMATION: PRESENT_AND_MONITORING"
EMERGENCY_TEXT = "OPERATOR_EMERGENCY_STOP_READY: YES"
PILOT_RISK_TEXT = "OPERATOR_ACKNOWLEDGEMENT: PAPER_ONLY_AUTONOMY_RISK_ACCEPTED"
PILOT_CONTACT_TEXT = "OPERATOR_EMERGENCY_CONTACT_AVAILABLE: YES"


class PermitLedgerUnavailable(RuntimeError):
    pass


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[1]


def _iso(now: datetime | None = None) -> str:
    return (now or datetime.now(timezone.utc)).isoformat()


def _parse_utc(raw: Any) -> datetime | None:
    try:
        value = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    except Exception:
        return None


def _valid_ist_date(raw: Any) -> bool:
    try:
        datetime.strptime(str(raw), "%Y-%m-%d")
        return True
    except Exception:
        return False


def _tracked_runtime_files() -> list[Path]:
    root = _repo_root()
    try:
        proc = subprocess.run(
            ["git", "ls-files", "app", "scripts"],
            cwd=root,
            text=True,
            capture_output=True,
            timeout=10,
            check=False,
        )
    except Exception:
        return []
    if proc.returncode != 0:
        return []
    files: list[Path] = []
    for raw in proc.stdout.splitlines():
        rel = raw.strip()
        if not rel or rel.startswith(".env") or "/.env" in rel:
            continue
        path = root / rel
        if path.is_file():
            files.append(path)
    return sorted(files)


def runtime_source_digest() -> str:
    digest = hashlib.sha256()
    root = _repo_root()
    files = _tracked_runtime_files()
    if not files:
        return ""
    for path in files:
        rel = path.relative_to(root).as_posix()
        digest.update(rel.encode("utf-8") + b"\0")
        digest.update(hashlib.sha256(path.read_bytes()).hexdigest().encode("ascii") + b"\0")
    return digest.hexdigest()


def _permit_identity(permit: dict[str, Any]) -> str:
    raw_id = str(permit.get("permit_id") or "").strip()
    if raw_id:
        return raw_id
    stable = {
        key: permit.get(key)
        for key in (
            "authorization",
            "session_date_ist",
            "expected_runtime_source_digest",
            "controller_id",
            "hard_deadline_utc",
        )
    }
    return hashlib.sha256(json.dumps(stable, sort_keys=True, default=str).encode("utf-8")).hexdigest()


def _ledger_path() -> Path:
    return storage.get_state_root() / PERMIT_LEDGER_FILE


def _read_ledger_strict() -> list[dict[str, Any]]:
    path = _ledger_path()
    flags = os.O_RDONLY
    if hasattr(os, "O_CLOEXEC"):
        flags |= os.O_CLOEXEC
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    try:
        fd = os.open(path, flags)
    except FileNotFoundError:
        return []
    except OSError as exc:
        raise PermitLedgerUnavailable("permit ledger unavailable") from exc
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size > PERMIT_LEDGER_MAX_BYTES:
            raise PermitLedgerUnavailable("permit ledger unavailable")
        payload = b""
        while len(payload) <= PERMIT_LEDGER_MAX_BYTES:
            chunk = os.read(fd, min(65_536, PERMIT_LEDGER_MAX_BYTES + 1 - len(payload)))
            if not chunk:
                break
            payload += chunk
        if len(payload) > PERMIT_LEDGER_MAX_BYTES:
            raise PermitLedgerUnavailable("permit ledger unavailable")
        try:
            raw = json.loads(payload.decode("utf-8"))
        except (UnicodeError, ValueError, TypeError) as exc:
            raise PermitLedgerUnavailable("permit ledger unavailable") from exc
    finally:
        os.close(fd)
    if not isinstance(raw, list):
        raise PermitLedgerUnavailable("permit ledger unavailable")
    seen: set[str] = set()
    rows: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            raise PermitLedgerUnavailable("permit ledger unavailable")
        permit_id = str(item.get("permit_id") or "").strip()
        if not permit_id or permit_id in seen:
            raise PermitLedgerUnavailable("permit ledger unavailable")
        seen.add(permit_id)
        rows.append(item)
    return rows


def _write_ledger_atomic(rows: list[dict[str, Any]]) -> None:
    path = _ledger_path()
    storage.assert_state_write_allowed(path)
    if path.is_symlink() or path.parent.is_symlink():
        raise PermitLedgerUnavailable("permit ledger unavailable")
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    payload = json.dumps(rows, indent=2, sort_keys=True, default=str) + "\n"
    if len(payload.encode("utf-8")) > PERMIT_LEDGER_MAX_BYTES:
        raise PermitLedgerUnavailable("permit ledger unavailable")
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=path.parent
    )
    tmp_path = Path(tmp_name)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
        parent_fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(parent_fd)
        finally:
            os.close(parent_fd)
    except OSError as exc:
        raise PermitLedgerUnavailable("permit ledger unavailable") from exc
    finally:
        try:
            tmp_path.unlink()
        except FileNotFoundError:
            pass


@contextmanager
def _permit_consumption_lock() -> Iterator[None]:
    root = storage.get_state_root()
    lock_dir = root / ".locks"
    lock_path = lock_dir / PERMIT_LEDGER_LOCK_FILE
    for path in (lock_dir, lock_path):
        storage.assert_state_write_allowed(path)
    if lock_dir.is_symlink() or lock_path.is_symlink():
        raise PermitLedgerUnavailable("permit ledger unavailable")
    lock_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(lock_dir, 0o700)
    flags = os.O_CREAT | os.O_RDWR
    if hasattr(os, "O_CLOEXEC"):
        flags |= os.O_CLOEXEC
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    try:
        fd = os.open(lock_path, flags, 0o600)
    except OSError as exc:
        raise PermitLedgerUnavailable("permit ledger unavailable") from exc
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise PermitLedgerUnavailable("permit ledger unavailable")
        os.fchmod(fd, 0o600)
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


def validate_burn_in_start_permit(
    permit: dict[str, Any] | None,
    *,
    consume: bool = True,
    now: datetime | None = None,
) -> dict[str, Any]:
    now = now or datetime.now(timezone.utc)
    if not isinstance(permit, dict):
        return {"ok": False, "status": "BURN_IN_PERMIT_MISSING", "blockers": ["BURN_IN_PERMIT_MISSING"]}

    blockers: list[str] = []
    authorization = str(permit.get("authorization") or "").strip()
    supervised = SUPERVISED_AUTH_RE.match(authorization)
    pilot = PILOT_AUTH_RE.match(authorization)
    if not supervised and not pilot:
        blockers.append("BURN_IN_AUTHORIZATION_TEXT_INVALID")
    if supervised:
        if str(permit.get("operator_confirmation") or "").strip() != CONFIRMATION_TEXT:
            blockers.append("BURN_IN_OPERATOR_CONFIRMATION_MISSING")
        if str(permit.get("emergency_stop_ready") or "").strip() != EMERGENCY_TEXT:
            blockers.append("BURN_IN_EMERGENCY_STOP_NOT_CONFIRMED")
    if pilot:
        if str(permit.get("pilot_risk_acknowledgement") or "").strip() != PILOT_RISK_TEXT:
            blockers.append("PILOT_RISK_ACKNOWLEDGEMENT_MISSING")
        if str(permit.get("pilot_emergency_contact") or "").strip() != PILOT_CONTACT_TEXT:
            blockers.append("PILOT_EMERGENCY_CONTACT_MISSING")

    session_date_ist = str(permit.get("session_date_ist") or "")
    if not _valid_ist_date(session_date_ist):
        blockers.append("BURN_IN_SESSION_DATE_INVALID")
    elif session_date_ist != now.astimezone(IST).date().isoformat():
        blockers.append("BURN_IN_SESSION_DATE_MISMATCH")
    controller_id = str(permit.get("controller_id") or "").strip()
    if not controller_id:
        blockers.append("BURN_IN_CONTROLLER_ID_MISSING")
    deadline = _parse_utc(permit.get("hard_deadline_utc"))
    if deadline is None:
        blockers.append("BURN_IN_HARD_DEADLINE_INVALID")
    elif deadline <= now:
        blockers.append("BURN_IN_HARD_DEADLINE_EXPIRED")

    expected_digest = str(permit.get("expected_runtime_source_digest") or "").strip()
    actual_digest = runtime_source_digest()
    if not expected_digest:
        blockers.append("BURN_IN_RUNTIME_DIGEST_MISSING")
    elif actual_digest != expected_digest:
        blockers.append("BURN_IN_RUNTIME_DIGEST_MISMATCH")

    permit_id = _permit_identity(permit)

    if blockers:
        return {
            "ok": False,
            "status": "BURN_IN_PERMIT_REJECTED",
            "blockers": blockers,
            "permit_id": permit_id,
            "actual_runtime_source_digest": actual_digest,
        }

    row: dict[str, Any] = {
        "permit_id": permit_id,
        "authorization": authorization,
        "session_number": int((supervised or pilot).group(1)) if (supervised or pilot) else None,
        "permit_type": "SUPERVISED" if supervised else "LIMITED_UNATTENDED_PILOT",
        "session_date_ist": session_date_ist,
        "controller_id": controller_id,
        "hard_deadline_utc": deadline.isoformat(),
        "runtime_source_digest": actual_digest,
        "consumed_at_utc": _iso(now) if consume else None,
        "paper_only": True,
    }
    try:
        if consume:
            with _permit_consumption_lock():
                ledger = _read_ledger_strict()
                if any(str(item.get("permit_id") or "") == permit_id for item in ledger):
                    return {
                        "ok": False,
                        "status": "BURN_IN_PERMIT_REJECTED",
                        "blockers": ["BURN_IN_PERMIT_ALREADY_CONSUMED"],
                        "permit_id": permit_id,
                        "actual_runtime_source_digest": actual_digest,
                    }
                _write_ledger_atomic([*ledger, row])
        else:
            ledger = _read_ledger_strict()
            if any(str(item.get("permit_id") or "") == permit_id for item in ledger):
                return {
                    "ok": False,
                    "status": "BURN_IN_PERMIT_REJECTED",
                    "blockers": ["BURN_IN_PERMIT_ALREADY_CONSUMED"],
                    "permit_id": permit_id,
                    "actual_runtime_source_digest": actual_digest,
                }
    except PermitLedgerUnavailable:
        return {
            "ok": False,
            "status": "BURN_IN_PERMIT_REJECTED",
            "blockers": ["BURN_IN_PERMIT_LEDGER_UNAVAILABLE"],
            "permit_id": permit_id,
            "actual_runtime_source_digest": actual_digest,
        }
    return {"ok": True, "status": "BURN_IN_PERMIT_ACCEPTED", "permit": row}
