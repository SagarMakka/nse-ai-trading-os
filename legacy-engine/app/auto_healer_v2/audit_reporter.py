from __future__ import annotations

import json
import os
from dataclasses import asdict, is_dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from app.auto_healer_v2.schemas import HealCycleReport

SECRET_MARKERS = ("token", "key", "secret", "password", "credential")


def sanitize_dict(value: Any) -> Any:
    if is_dataclass(value):
        value = asdict(value)
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            lower = str(key).lower()
            if any(marker in lower for marker in SECRET_MARKERS):
                out[key] = "<REDACTED>"
            else:
                out[key] = sanitize_dict(item)
        return out
    if isinstance(value, list):
        return [sanitize_dict(item) for item in value]
    if isinstance(value, set):
        return sorted(value)
    if isinstance(value, datetime):
        return value.isoformat()
    return value


class AuditReporter:
    def __init__(self, reports_root: Path):
        self.reports_root = reports_root

    def write(self, report: HealCycleReport) -> HealCycleReport:
        day = report.trading_date
        stamp = report.timestamp.strftime("%Y%m%d_%H%M%S")
        out_dir = self.reports_root / day
        out_dir.mkdir(parents=True, exist_ok=True)
        json_path = out_dir / f"auto_heal_{stamp}.json"
        md_path = out_dir / f"auto_heal_{stamp}.md"
        payload = {"schema_version": "v2", "generated_by": "AUTO_HEALER_V2", **sanitize_dict(report)}
        self._atomic_write(json_path, json.dumps(payload, indent=2, default=str))
        self._atomic_write(md_path, self._markdown(payload))
        report.report_json_path = str(json_path)
        report.report_markdown_path = str(md_path)
        return report

    @staticmethod
    def _atomic_write(path: Path, text: str) -> None:
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(text)
        os.replace(tmp, path)

    @staticmethod
    def _markdown(payload: dict[str, Any]) -> str:
        issues = payload.get("issues_detected") or []
        actions = payload.get("actions_executed") or []
        return "\n".join(
            [
                f"# Auto-Healer V2 Report {payload.get('run_id')}",
                "",
                f"timestamp: {payload.get('timestamp')}",
                f"mode: {payload.get('mode')}",
                f"market_state: {payload.get('market_state')}",
                "",
                "## Safety",
                f"paper_safety_confirmed: {payload.get('paper_safety_confirmed')}",
                f"live_order_enabled: {payload.get('live_order_enabled')}",
                f"allow_live_trading: {payload.get('allow_live_trading')}",
                "",
                "## Issues",
                *[f"- {row.get('issue_id')}: {row.get('issue_type')} {row.get('severity')}" for row in issues],
                "",
                "## Actions",
                *[f"- {row.get('action_id')}: {row.get('status')} ({row.get('duration_seconds')}s)" for row in actions],
                "",
                "## Escalations",
                *[f"- {row.get('action_id')}: {row.get('reason')}" for row in payload.get("escalations") or []],
                "",
                "## Limitations",
                *[f"- {item}" for item in payload.get("limitations") or []],
                "",
                f"next_safe_command: {payload.get('next_safe_command')}",
            ]
        )


def latest_markdown(reports_root: Path) -> str | None:
    files = sorted(reports_root.glob("*/*.md"))
    return files[-1].read_text() if files else None
