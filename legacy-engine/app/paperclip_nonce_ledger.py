from __future__ import annotations

import hashlib
import fcntl
import json
import os
import tempfile
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any

from app.storage import assert_state_write_allowed, resolve_state_path

IST = timezone(timedelta(hours=5, minutes=30))
NONCE_LEDGER_REL = "data/paperclip_protocol/nonce_ledger.json"

ENTROPY_BYTES = 32
NONCE_TTL_MINUTES = 60


def _project_root() -> Path:
    return Path(__file__).resolve().parent.parent


def generate_capability_nonce() -> str:
    raw = os.urandom(ENTROPY_BYTES)
    return raw.hex()


def hash_nonce(raw_nonce: str) -> str:
    return hashlib.sha256(raw_nonce.encode("utf-8")).hexdigest()


def _ist_now() -> str:
    return datetime.now(IST).isoformat(timespec="seconds")


def _ist_future(minutes: int = NONCE_TTL_MINUTES) -> str:
    return (datetime.now(IST) + timedelta(minutes=minutes)).isoformat(timespec="seconds")


def _parse_ist(s: str) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(s)
    except (ValueError, TypeError):
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    return parsed


class NonceLedger:
    def __init__(self, ledger_path: Path | None = None) -> None:
        if ledger_path is None:
            ledger_path = resolve_state_path(NONCE_LEDGER_REL)
        self._ledger_path = Path(ledger_path)
        self._consumed: dict[str, dict[str, Any]] = {}
        self._load_error: str | None = None
        self._load()

    def _load(self) -> None:
        self._load_error = None
        try:
            data = json.loads(self._ledger_path.read_text(encoding="utf-8"))
            consumed = data.get("consumed_nonces")
            if not isinstance(consumed, dict):
                raise ValueError("consumed_nonces must be an object")
            self._consumed = consumed
        except FileNotFoundError:
            self._consumed = {}
        except (OSError, ValueError) as exc:
            self._consumed = {}
            self._load_error = str(exc)

    def _save(self) -> None:
        assert_state_write_allowed(self._ledger_path)
        self._ledger_path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(dir=str(self._ledger_path.parent), suffix=".tmp")
        tmp = Path(tmp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump({"consumed_nonces": self._consumed}, handle, indent=2, sort_keys=True)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp, self._ledger_path)
        except BaseException:
            try:
                os.close(fd)
            except OSError:
                pass
            if tmp.exists():
                tmp.unlink()
            raise

    def issue_nonce(
        self,
        run_id: str,
        session_id: str,
        cycle_id: str,
        fact_hash: str,
        action_scope: list[str],
    ) -> dict[str, Any]:
        raw_nonce = generate_capability_nonce()
        nonce_hash = hash_nonce(raw_nonce)
        issued_at = _ist_now()
        expires_at = _ist_future(NONCE_TTL_MINUTES)
        return {
            "raw_nonce": raw_nonce,
            "nonce_hash": nonce_hash,
            "issued_at_ist": issued_at,
            "expires_at_ist": expires_at,
            "run_id": run_id,
            "session_id": session_id,
            "cycle_id": cycle_id,
            "fact_hash": fact_hash,
            "action_scope": list(action_scope),
        }

    def validate_nonce(
        self,
        nonce_entry: dict[str, Any],
        *,
        run_id: str | None = None,
        session_id: str | None = None,
        cycle_id: str | None = None,
        fact_hash: str | None = None,
        expected_action_scope: list[str] | None = None,
    ) -> tuple[bool, list[str]]:
        reasons: list[str] = []
        self._load()
        if self._load_error is not None:
            reasons.append("nonce ledger is unreadable or corrupt")
            return False, reasons

        nonce_hash = nonce_entry.get("nonce_hash", "")
        if not nonce_hash:
            reasons.append("missing nonce_hash")
            return False, reasons

        if self.is_consumed(nonce_hash):
            reasons.append("nonce already consumed")
            return False, reasons

        issued = _parse_ist(str(nonce_entry.get("issued_at_ist", "")))
        expires = _parse_ist(str(nonce_entry.get("expires_at_ist", "")))
        if issued is None:
            reasons.append("invalid nonce issued_at")
            return False, reasons
        if expires is None:
            reasons.append("invalid nonce expires_at")
            return False, reasons
        now = datetime.now(IST)
        if expires < now:
            reasons.append("nonce expired")
            return False, reasons
        if issued > now:
            reasons.append("nonce not yet valid")
            return False, reasons
        if expires <= issued:
            reasons.append("nonce expiry must be after issuance")
            return False, reasons

        if run_id is not None and nonce_entry.get("run_id") != run_id:
            reasons.append(f"run_id mismatch: expected {run_id}, got {nonce_entry.get('run_id')}")
            return False, reasons

        if session_id is not None and nonce_entry.get("session_id") != session_id:
            reasons.append(f"session_id mismatch: expected {session_id}, got {nonce_entry.get('session_id')}")
            return False, reasons

        if cycle_id is not None and nonce_entry.get("cycle_id") != cycle_id:
            reasons.append(f"cycle_id mismatch: expected {cycle_id}, got {nonce_entry.get('cycle_id')}")
            return False, reasons

        if fact_hash is not None and nonce_entry.get("fact_hash") != fact_hash:
            reasons.append("fact_hash mismatch")
            return False, reasons

        if expected_action_scope is not None:
            actual = list(nonce_entry.get("action_scope", []))
            if actual != list(expected_action_scope):
                reasons.append(f"action_scope mismatch: expected {expected_action_scope}, got {actual}")
                return False, reasons

        return True, reasons

    def consume_nonce(self, nonce_hash: str) -> bool:
        if not nonce_hash:
            return False
        assert_state_write_allowed(self._ledger_path)
        self._ledger_path.parent.mkdir(parents=True, exist_ok=True)
        lock_path = self._ledger_path.with_suffix(self._ledger_path.suffix + ".lock")
        assert_state_write_allowed(lock_path)
        with lock_path.open("a", encoding="utf-8") as lock_handle:
            fcntl.flock(lock_handle.fileno(), fcntl.LOCK_EX)
            self._load()
            if self._load_error is not None:
                raise OSError("refusing to overwrite unreadable or corrupt nonce ledger")
            if nonce_hash in self._consumed:
                return False
            previous = dict(self._consumed)
            self._consumed[nonce_hash] = {"consumed_at_ist": _ist_now()}
            try:
                self._save()
            except BaseException:
                self._consumed = previous
                raise
            return True

    def is_consumed(self, nonce_hash: str) -> bool:
        return nonce_hash in self._consumed
