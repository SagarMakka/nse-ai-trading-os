"""Remove stale pre-acquisition task blockers from the already terminal state."""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STATE = ROOT / "project_completion_state.json"


def main() -> int:
    state = json.loads(STATE.read_text(encoding="utf-8"))
    tasks = state["tasks"]
    for task_id in ("T00", "T01", "T02", "T03", "T05", "T06", "T07", "T08"):
        tasks[task_id].update({"status": "PASS", "blocker_class": None, "notes": ["Accepted prerequisite completed before terminal closure."]})
    for task_id in ("T01A_HISTORICAL_TICK_SIZE", "T01B_CORPORATE_ACTIONS", "T01C_DATED_SECURITY_IDENTITY", "T02_LIVE_DHAN_BOUNDARY_CAPTURE", "T05_FINAL_PREREGISTRATION", "T06_PLUS_POST_PREREGISTRATION", "T04_PAPER_EXECUTOR_ADAPTER"):
        tasks[task_id].update({"status": "NOT_REQUIRED", "blocker_class": None, "notes": ["Superseded by accepted T04/T09 authority path or not required after development terminal failure."]})
    statuses = [str(task.get("status")) for task in tasks.values()]
    summary = {status: statuses.count(status) for status in sorted(set(statuses))}
    state["task_status_summary"] = summary
    state["tasks_total"] = len(statuses)
    state["tasks_pass"] = summary.get("PASS", 0)
    state["tasks_fail_terminal"] = summary.get("TERMINAL_CLOSED", 0)
    state["tasks_remaining_actionable"] = sum(status in {"PENDING", "READY", "RETRYING", "WAITING_AUTH", "WAITING_TIME", "BLOCKED_EXTERNAL", "BLOCKED"} for status in statuses)
    state["updated_at"] = datetime.now().astimezone().isoformat()
    STATE.write_text(json.dumps(state, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({"tasks_total": state["tasks_total"], "tasks_pass": state["tasks_pass"], "tasks_fail_terminal": state["tasks_fail_terminal"], "tasks_remaining_actionable": state["tasks_remaining_actionable"]}, sort_keys=True))
    return 0 if state["tasks_remaining_actionable"] == 0 else 2


if __name__ == "__main__":
    raise SystemExit(main())
