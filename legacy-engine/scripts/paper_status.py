#!/usr/bin/env python3
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.history_retention import tail_jsonl_path
from app.storage import DATA, read_json, read_only_state_context


def _run(cmd: list[str], timeout: int = 20) -> dict:
    try:
        proc = subprocess.run(cmd, cwd=ROOT, text=True, capture_output=True, timeout=timeout)
        return {"returncode": proc.returncode, "stdout": proc.stdout.strip(), "stderr": proc.stderr.strip()[:400]}
    except Exception as exc:
        return {"returncode": 1, "stdout": "", "stderr": str(exc)[:400]}


def _json_cmd(cmd: list[str], timeout: int = 30):
    out = _run(cmd, timeout=timeout)
    try:
        return json.loads(out["stdout"] or "{}")
    except Exception:
        return {"error": out["stderr"] or "JSON_PARSE_FAILED", "raw": out["stdout"][:500], "returncode": out["returncode"]}


def _tail_jsonl(path: Path, lines: int = 10) -> list[dict]:
    return tail_jsonl_path(path, limit=lines)


def build_status() -> dict:
    return {
        "tmux_sessions": _run(["tmux", "ls"], timeout=5),
        "paper_session_state": read_json("paper_session_state.json", {}) or {},
        "last_10_cycles": _tail_jsonl(DATA / "paper_session_cycles.jsonl", 10),
        "status_summary": _json_cmd(["env", "PYTHONPATH=.", "venv/bin/python", "scripts/status_summary.py"], timeout=40),
        "operator_doctor": _json_cmd(["env", "PYTHONPATH=.", "venv/bin/python", "scripts/operator_doctor.py", "--paper"], timeout=40),
        "dhan_budget": _json_cmd(["env", "PYTHONPATH=.", "venv/bin/python", "scripts/dhan_budget_status.py"], timeout=20),
        "provider_state": read_json("dhan_provider_state.json", {}) or {},
        "market_data_snapshot": read_json("dhan_market_snapshot.json", {}) or {},
    }


def main() -> int:
    with read_only_state_context():
        report = build_status()
    print(json.dumps(report, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
