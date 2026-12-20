from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from app.storage import ROOT, write_json

IST = ZoneInfo("Asia/Kolkata")
REPORT_DIR = ROOT / "reports"


def _sanitize(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            str(k): ("[REDACTED]" if any(token in str(k).lower() for token in ("token", "secret", "credential", "client_id", "access")) else _sanitize(v))
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [_sanitize(v) for v in value[:80]]
    text = str(value)
    if len(text) > 1000:
        return text[:1000] + "...[truncated]"
    return value


def create_incident_report(reason: str, telemetry: dict[str, Any], *, playbook: str | None = None) -> dict[str, Any]:
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    now = datetime.now(IST)
    path = REPORT_DIR / f"auto_healer_incident_{now.strftime('%Y%m%d_%H%M%S')}.md"
    safe = _sanitize(telemetry)
    lines = [
        "# Auto-Healer Incident Report",
        "",
        f"- created_at: {now.isoformat()}",
        f"- reason: {reason}",
        f"- playbook: {playbook or '-'}",
        "- trading_mode: PAPER",
        "- live_order_enabled: false",
        "- allow_live_trading: false",
        "- real_broker_order_path_called: false",
        "- credentials_printed: false",
        "",
        "## Snapshot",
        "```json",
        __import__("json").dumps(safe, indent=2, default=str),
        "```",
        "",
        "## Codex-Ready Fix Prompt",
        "You are working in /root/nse-trading-engine. PAPER mode only. Do not enable live trading, do not print credentials, and do not commit runtime data. Investigate this auto-healer RED/BLACK incident, preserve evidence, patch source/tests only, run the full test suite, and commit a safe fix.",
    ]
    path.write_text("\n".join(lines) + "\n")
    payload = {"status": "INCIDENT_REPORTED", "reason": reason, "playbook": playbook, "path": str(path), "created_at": now.isoformat()}
    write_json("auto_healer_last_incident.json", payload)
    return payload
