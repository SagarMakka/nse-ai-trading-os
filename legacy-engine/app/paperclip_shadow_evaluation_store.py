from __future__ import annotations

import json
import os
import re
import tempfile
from pathlib import Path
from typing import Any

from app.paperclip_shadow_evaluation import ShadowEvaluationEvent, ShadowEvaluationMetrics
from app.paperclip_promotion_governance import PromotionGovernanceDecision
from app.storage import assert_state_write_allowed, resolve_state_path

SHADOW_EVAL_DIR_REL = "data/paperclip_shadow_evaluation"

_SENSITIVE_KEY_PARTS = (
    ".env", "access_token", "api_key", "auth", "capability_nonce",
    "authorization", "bearer", "client_id", "credential", "nonce", "password", "private_key",
    "raw_nonce", "secret", "signature", "token",
)

_SENSITIVE_PATTERNS = [
    re.compile(r'(?:\b|_)' + re.escape(p) + r'(?:\b|_)', re.IGNORECASE)
    for p in _SENSITIVE_KEY_PARTS
]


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


def _sanitize_artifact(value: Any) -> Any:
    if isinstance(value, dict):
        sanitized = {
            key: _sanitize_artifact(item)
            for key, item in value.items()
            if not _is_sensitive_key(key)
        }
        for flag in (
            "runtime_authority_enabled", "production_required_enabled",
            "required_mode_enabled", "blocking_enabled", "enforcement_enabled",
            "paperclip_can_execute_orders", "paperclip_can_execute_exits",
            "paperclip_can_execute_halts",
        ):
            if flag in sanitized:
                sanitized[flag] = False
        return sanitized
    if isinstance(value, (list, tuple)):
        return [_sanitize_artifact(item) for item in value]
    if isinstance(value, str) and _is_sensitive(value):
        return "[REDACTED]"
    return value


def _eval_dir(project_root: Path | None = None, *, create: bool = False) -> Path:
    ev = resolve_state_path(SHADOW_EVAL_DIR_REL, project_root=project_root)
    if create:
        assert_state_write_allowed(ev)
        ev.mkdir(parents=True, exist_ok=True)
    return ev


def _write_json(dest: Path, data: Any) -> None:
    assert_state_write_allowed(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(dest.parent), suffix=".tmp")
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(_sanitize_artifact(data), handle, indent=2, sort_keys=True, ensure_ascii=False, default=str)
            handle.flush()
            os.fsync(handle.fileno())
        tmp.replace(dest)
    except BaseException:
        if tmp.exists():
            tmp.unlink()
        raise


def write_shadow_evaluation_report(
    events: list[ShadowEvaluationEvent],
    metrics: ShadowEvaluationMetrics,
    governance: PromotionGovernanceDecision,
    project_root: Path | None = None,
) -> dict[str, Path]:
    ev_dir = _eval_dir(project_root, create=True)
    events_data = [e.to_dict() for e in events]
    _write_json(ev_dir / "latest_shadow_evaluation_events.json", events_data)
    _write_json(ev_dir / "latest_shadow_evaluation_report.json", {
        "summary": {
            "version": "cp8-v1",
            "event_count": metrics.total_events,
            "valid_event_count": metrics.valid_events,
            "invalid_event_count": metrics.invalid_events,
            "safety_violation_count": metrics.safety_violation_count,
            "shadow_would_block_count": metrics.shadow_would_block_count,
            "shadow_would_allow_count": metrics.shadow_would_allow_count,
            "would_block_rate": metrics.would_block_rate,
            "binding_anomaly_count": metrics.binding_anomaly_count,
            "stale_fact_count": metrics.stale_fact_count,
            "final30_mismatch_count": metrics.final30_mismatch_count,
            "candidate_mismatch_count": metrics.candidate_mismatch_count,
            "legacy_agent_anomaly_count": metrics.legacy_agent_anomaly_count,
            "nonce_replay_anomaly_count": metrics.nonce_replay_anomaly_count,
            "authority_leak_count": metrics.authority_leak_count,
            "blocking_leak_count": metrics.blocking_leak_count,
            "execution_leak_count": metrics.execution_leak_count,
            "outcome_coverage_count": metrics.outcome_coverage_count,
            "outcome_coverage_rate": metrics.outcome_coverage_rate,
            "unknown_outcome_count": metrics.unknown_outcome_count,
            "promotion_blockers": list(metrics.promotion_blockers),
        },
        "metrics": {
            "false_block_risk_count": metrics.false_block_risk_count,
            "false_allow_risk_count": metrics.false_allow_risk_count,
        },
        "governance_decision": governance.to_dict(),
        "runtime_authority_enabled": False,
        "production_required_enabled": False,
        "blocking_enabled": False,
        "enforcement_enabled": False,
        "created_at": __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat(),
    })
    _write_json(ev_dir / "latest_promotion_governance_decision.json", governance.to_dict())
    return {
        "events": ev_dir / "latest_shadow_evaluation_events.json",
        "report": ev_dir / "latest_shadow_evaluation_report.json",
        "governance": ev_dir / "latest_promotion_governance_decision.json",
    }


def read_latest_shadow_evaluation_report(
    project_root: Path | None = None,
) -> Any | None:
    ev_dir = _eval_dir(project_root, create=False)
    path = ev_dir / "latest_shadow_evaluation_report.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def read_latest_promotion_governance_decision(
    project_root: Path | None = None,
) -> Any | None:
    ev_dir = _eval_dir(project_root, create=False)
    path = ev_dir / "latest_promotion_governance_decision.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
