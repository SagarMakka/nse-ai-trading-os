from __future__ import annotations

import json
import os
import re
import tempfile
from pathlib import Path
from typing import Any

from app.storage import assert_state_write_allowed, resolve_state_path

OBSERVATION_DIR_REL = "data/paperclip_runtime_observation"

_SENSITIVE_KEY_PARTS = (
    ".env", "access_token", "api_key", "auth", "capability_nonce",
    "authorization", "bearer", "client_id", "credential", "nonce", "password", "private_key",
    "raw_nonce", "secret", "signature", "token",
)

_SENSITIVE_PATTERNS = [
    re.compile(r'(?:\b|_)' + re.escape(p) + r'(?:\b|_)', re.IGNORECASE)
    for p in _SENSITIVE_KEY_PARTS
]

_FORCED_FALSE_FLAGS = (
    "runtime_authority_enabled", "production_required_enabled",
    "required_mode_enabled", "blocking_enabled", "enforcement_enabled",
    "automatic_promotion_enabled",
    "paperclip_can_execute_orders", "paperclip_can_execute_exits",
    "paperclip_can_execute_halts",
    "order_execution_changed", "exit_execution_changed", "halt_execution_changed",
)


def _is_sensitive(key_or_value: str) -> bool:
    value = str(key_or_value)
    return ".env" in value.lower() or any(p.search(value) for p in _SENSITIVE_PATTERNS)


def _is_sensitive_key(key: str) -> bool:
    normalized = str(key).lower()
    if ".env" in normalized or "authorization" in normalized or "authentication" in normalized or "bearer" in normalized:
        return True
    return any(
        part in normalized
        for part in _SENSITIVE_KEY_PARTS
        if part not in {".env", "auth", "authorization", "bearer"}
    ) or normalized == "auth" or normalized.startswith("auth_") or normalized.endswith("_auth")


def sanitize_observation_artifact(value: Any) -> Any:
    if isinstance(value, dict):
        sanitized = {
            key: sanitize_observation_artifact(item)
            for key, item in value.items()
            if not _is_sensitive_key(key)
        }
        for flag in _FORCED_FALSE_FLAGS:
            if flag in sanitized:
                sanitized[flag] = False
        return sanitized
    if isinstance(value, (list, tuple)):
        return [sanitize_observation_artifact(item) for item in value]
    if isinstance(value, str) and _is_sensitive(value):
        return "[REDACTED]"
    return value


def _observation_dir(project_root: Path | None = None, *, create: bool = False) -> Path:
    obs = resolve_state_path(OBSERVATION_DIR_REL, project_root=project_root)
    if create:
        assert_state_write_allowed(obs)
        obs.mkdir(parents=True, exist_ok=True)
    return obs


def _write_json(dest: Path, data: Any) -> None:
    assert_state_write_allowed(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(dest.parent), suffix=".tmp")
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(sanitize_observation_artifact(data), handle, indent=2, sort_keys=True, ensure_ascii=False, default=str)
            handle.flush()
            os.fsync(handle.fileno())
        tmp.replace(dest)
    except BaseException:
        if tmp.exists():
            tmp.unlink()
        raise


def write_runtime_observation(
    observation_decision: Any,
    observation_input: Any | None = None,
    evaluation_events: list[Any] | None = None,
    governance_decision: Any | None = None,
    project_root: Path | None = None,
) -> dict[str, Path]:
    obs_dir = _observation_dir(project_root, create=True)
    dec_dict = observation_decision.to_dict() if hasattr(observation_decision, "to_dict") else dict(observation_decision)

    _write_json(obs_dir / "latest_runtime_observation.json", dec_dict)

    report: dict[str, Any] = {
        "version": "cp9-v1",
        "observation_id": dec_dict.get("observation_id", ""),
        "mode": dec_dict.get("mode", "DISABLED"),
        "enabled": dec_dict.get("enabled", False),
        "status": dec_dict.get("status", "DISABLED_NOOP"),
        "candidate_id": dec_dict.get("candidate_id", ""),
        "symbol": dec_dict.get("symbol", ""),
        "strategy_id": dec_dict.get("strategy_id", ""),
        "allowed_to_continue": dec_dict.get("allowed_to_continue", True),
        "would_block_if_enforced": dec_dict.get("would_block_if_enforced", False),
        "warnings": list(dec_dict.get("warnings", [])),
        "blockers": list(dec_dict.get("blockers", [])),
        "runtime_authority_enabled": False,
        "production_required_enabled": False,
        "blocking_enabled": False,
        "required_mode_enabled": False,
        "enforcement_enabled": False,
        "automatic_promotion_enabled": False,
        "paperclip_can_execute_orders": False,
        "paperclip_can_execute_exits": False,
        "paperclip_can_execute_halts": False,
        "order_execution_changed": False,
        "exit_execution_changed": False,
        "halt_execution_changed": False,
        "created_at": __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat(),
    }
    if evaluation_events:
        report["evaluation_event_count"] = len(evaluation_events)
    if governance_decision is not None:
        gd = governance_decision.to_dict() if hasattr(governance_decision, "to_dict") else dict(governance_decision)
        report["governance_status"] = gd.get("status", "NOT_ELIGIBLE")
        report["governance_eligible"] = gd.get("eligible", False)

    _write_json(obs_dir / "latest_runtime_observation_report.json", report)

    if evaluation_events:
        events_data = [e.to_dict() if hasattr(e, "to_dict") else dict(e) for e in evaluation_events]
        _write_json(obs_dir / "latest_runtime_observation_events.json", events_data)

    return {
        "decision": obs_dir / "latest_runtime_observation.json",
        "report": obs_dir / "latest_runtime_observation_report.json",
        "events": obs_dir / "latest_runtime_observation_events.json" if evaluation_events else obs_dir / "latest_runtime_observation_events.json",
    }


def read_latest_runtime_observation(
    project_root: Path | None = None,
) -> Any | None:
    obs_dir = _observation_dir(project_root, create=False)
    path = obs_dir / "latest_runtime_observation.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def read_latest_runtime_observation_report(
    project_root: Path | None = None,
) -> Any | None:
    obs_dir = _observation_dir(project_root, create=False)
    path = obs_dir / "latest_runtime_observation_report.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def read_latest_runtime_observation_events(
    project_root: Path | None = None,
) -> Any | None:
    obs_dir = _observation_dir(project_root, create=False)
    path = obs_dir / "latest_runtime_observation_events.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
