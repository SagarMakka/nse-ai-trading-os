from __future__ import annotations

import hashlib
import json
import os
import stat
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import StrEnum
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo


REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
CAMPAIGN_ROOT = Path("/root/nse-trading-engine-backups/final-autonomous-completion")
IST = ZoneInfo("Asia/Kolkata")
ARCHITECTURE_VERDICT = "ARCHITECTURE_COMPLETE_PENDING_OPERATIONAL_VALIDATION"
PAPER_SAFETY = {
    "paper_only": True,
    "allow_live_trading": False,
    "live_order_enabled": False,
    "real_broker_execution_disabled_required": True,
}
MAX_JSON_BYTES = 8 * 1024 * 1024


class ArchitectureError(RuntimeError):
    """Fail-closed architecture contract violation."""


class EvidenceClass(StrEnum):
    VERIFIED = "VERIFIED"
    OPERATIONALLY_VERIFIED = "OPERATIONALLY_VERIFIED"
    TEST_VERIFIED_ONLY = "TEST_VERIFIED_ONLY"
    NOT_VERIFIED = "NOT_VERIFIED"
    RESIDUAL_RISK = "RESIDUAL_RISK"


@dataclass(frozen=True)
class CommandSpec:
    command: tuple[str, ...]
    timeout_seconds: int
    operator_required: bool = False
    auth_required: bool = False
    market_required: bool = False
    mutates_runtime_state: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "command": list(self.command),
            "timeout_seconds": self.timeout_seconds,
            "operator_required": self.operator_required,
            "auth_required": self.auth_required,
            "market_required": self.market_required,
            "mutates_runtime_state": self.mutates_runtime_state,
        }


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def iso_utc(value: datetime | None = None) -> str:
    return (value or utc_now()).astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def parse_timestamp(value: Any) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _within(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
    except (OSError, ValueError):
        return False
    return True


def require_external_path(path: Path, *, root: Path = CAMPAIGN_ROOT) -> Path:
    root_absolute = root.absolute()
    candidate = path if path.is_absolute() else Path.cwd() / path
    candidate_absolute = candidate.absolute()
    try:
        relative = candidate_absolute.relative_to(root_absolute)
    except ValueError as exc:
        raise ArchitectureError(f"path outside campaign root: {path}") from exc
    current = root_absolute
    for component in relative.parts:
        current = current / component
        if current.is_symlink():
            raise ArchitectureError(f"symlink path refused: {current}")
    resolved = candidate_absolute.resolve()
    if not _within(resolved, root):
        raise ArchitectureError(f"path outside campaign root: {path}")
    return resolved


def ensure_private_directory(path: Path, *, root: Path = CAMPAIGN_ROOT) -> Path:
    resolved = require_external_path(path, root=root)
    resolved.mkdir(parents=True, exist_ok=True, mode=0o700)
    if resolved.is_symlink():
        raise ArchitectureError(f"symlink directory refused: {resolved}")
    os.chmod(resolved, 0o700)
    return resolved


def atomic_text(path: Path, value: str, *, root: Path = CAMPAIGN_ROOT, mode: int = 0o600) -> None:
    resolved = require_external_path(path, root=root)
    ensure_private_directory(resolved.parent, root=root)
    descriptor, temporary_name = tempfile.mkstemp(prefix=f".{resolved.name}.", dir=resolved.parent)
    temporary = Path(temporary_name)
    try:
        os.fchmod(descriptor, mode)
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(value)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, resolved)
        os.chmod(resolved, mode)
        parent_descriptor = os.open(resolved.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(parent_descriptor)
        finally:
            os.close(parent_descriptor)
    finally:
        temporary.unlink(missing_ok=True)


def atomic_json(path: Path, payload: Any, *, root: Path = CAMPAIGN_ROOT) -> None:
    atomic_text(path, json.dumps(payload, indent=2, sort_keys=True, default=str) + "\n", root=root)


def read_json(path: Path, default: Any = None, *, root: Path = CAMPAIGN_ROOT) -> Any:
    resolved = require_external_path(path, root=root)
    try:
        descriptor = os.open(resolved, os.O_RDONLY | os.O_NONBLOCK | getattr(os, "O_NOFOLLOW", 0))
    except FileNotFoundError:
        return default
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_JSON_BYTES:
            raise ArchitectureError(f"unsafe evidence file: {resolved}")
        raw = b""
        while len(raw) <= MAX_JSON_BYTES:
            chunk = os.read(descriptor, min(65_536, MAX_JSON_BYTES + 1 - len(raw)))
            if not chunk:
                break
            raw += chunk
        if len(raw) > MAX_JSON_BYTES:
            raise ArchitectureError(f"oversized evidence file: {resolved}")
        return json.loads(raw.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise ArchitectureError(f"invalid JSON evidence: {resolved}") from exc
    finally:
        os.close(descriptor)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def canonical_json_digest(payload: Any) -> str:
    return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()


def runtime_source_digest() -> str:
    from app.burn_in_controller import runtime_source_digest as canonical_digest

    return canonical_digest()


def require_paper_safety(payload: dict[str, Any]) -> None:
    if payload.get("paper_only") is not True:
        raise ArchitectureError("PAPER_ONLY_REQUIRED")
    if payload.get("allow_live_trading") is not False:
        raise ArchitectureError("LIVE_TRADING_MUST_BE_FALSE")
    if payload.get("live_order_enabled") is not False:
        raise ArchitectureError("LIVE_ORDER_PATH_MUST_BE_FALSE")
    if payload.get("real_broker_execution_disabled_required") is not True:
        raise ArchitectureError("REAL_BROKER_EXECUTION_DISABLE_REQUIRED")


def evidence_reference(path: Path, *, classification: EvidenceClass, root: Path = CAMPAIGN_ROOT) -> dict[str, Any]:
    resolved = require_external_path(path, root=root)
    if not resolved.is_file() or resolved.is_symlink():
        raise ArchitectureError(f"evidence file unavailable: {resolved}")
    return {
        "path": str(resolved),
        "sha256": sha256_file(resolved),
        "classification": classification.value,
        "captured_at_utc": iso_utc(),
    }
