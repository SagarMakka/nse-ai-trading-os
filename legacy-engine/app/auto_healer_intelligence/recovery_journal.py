from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from uuid import uuid4

from app.auto_healer_intelligence.constants import RECOVERY_JOURNAL_PATH, REPORTS_ROOT
from app.auto_healer_intelligence.utils import write_safe_jsonl, utc_now, sanitize_report


def write_journal_entry(
    overall_status: str,
    diagnostics_summary: str = "",
    root_cause_summary: str = "",
    plan_summary: str = "",
    executed_actions: list[dict[str, Any]] | None = None,
    skipped_actions: list[dict[str, Any]] | None = None,
    refused_actions: list[dict[str, Any]] | None = None,
    approval_required_actions: list[dict[str, Any]] | None = None,
    human_required_actions: list[dict[str, Any]] | None = None,
    confidence_score: float = 0.0,
    postcondition_status: str = "",
    rollback_status: str = "",
    result: str = "",
    mode: str = "diagnostics",
) -> bool:
    entry = {
        "cycle_id": str(uuid4())[:8],
        "timestamp": utc_now().isoformat(),
        "mode": mode,
        "overall_status": overall_status,
        "diagnostics_summary": diagnostics_summary,
        "root_cause_summary": root_cause_summary,
        "plan_summary": plan_summary,
        "executed_actions": sanitize_report(executed_actions or []),
        "skipped_actions": sanitize_report(skipped_actions or []),
        "refused_actions": sanitize_report(refused_actions or []),
        "approval_required_actions": sanitize_report(approval_required_actions or []),
        "human_required_actions": sanitize_report(human_required_actions or []),
        "confidence_score": confidence_score,
        "postcondition_status": postcondition_status,
        "rollback_status": rollback_status,
        "result": result,
    }
    return write_safe_jsonl(RECOVERY_JOURNAL_PATH, entry)
