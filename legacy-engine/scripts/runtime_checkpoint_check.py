#!/usr/bin/env python3
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.runtime_checkpoint import (
    ALL_STAGES,
    CheckpointStage,
    CheckpointStore,
    StageStatus,
    collect_truth_graph,
    compute_resume_plan,
)


def _format_human(plan: dict[str, Any]) -> str:
    lines: list[str] = []
    lines.append(f"Trading Date:          {plan.get('trading_date')}")
    lines.append(f"Checkpoint Date:       {plan.get('checkpoint_trading_date') or '-'}")
    lines.append(f"Today Changed:         {plan.get('today_changed', False)}")
    lines.append(f"Can Resume:            {plan.get('can_resume', False)}")
    if plan.get("cannot_resume_reasons"):
        lines.append(f"Cannot Resume Reasons: {'; '.join(plan['cannot_resume_reasons'])}")
    lines.append("")

    completed = plan.get("completed_stages") or []
    if completed:
        detail_by_name = {
            str(detail.get("stage_name")): detail
            for detail in (plan.get("stages_detail") or [])
            if isinstance(detail, dict)
        }
        lines.append("Completed:")
        for name in completed:
            status = str((detail_by_name.get(name) or {}).get("status") or "PASSED")
            label = "PASS" if status == "PASSED" else status[:4]
            lines.append(f"  {label.ljust(5)} {name}")
    lines.append("")

    failed = plan.get("failed_stage")
    if failed:
        lines.append(f"Failed:")
        for detail in plan.get("stages_detail") or []:
            if detail.get("stage_name") == failed:
                lines.append(f"  FAIL  {detail['stage_name']}")
                if detail.get("blockers"):
                    for b in detail["blockers"]:
                        lines.append(f"        blocker: {b}")
                if detail.get("reason"):
                    lines.append(f"        reason:  {detail['reason']}")
                break
    lines.append("")

    next_stage = plan.get("next_stage_to_run")
    if next_stage:
        lines.append(f"Next Stage To Run:    {next_stage}")
    next_action = plan.get("next_safe_action")
    if next_action:
        lines.append(f"Next Safe Action:     {next_action}")
    lines.append("")

    lines.append("All Stages:")
    for detail in plan.get("stages_detail") or []:
        status = detail.get("status", "?").ljust(16)
        name = detail.get("stage_name", "?")
        reason = detail.get("reason") or ""
        blockers = detail.get("blockers") or []
        block_str = f" blocker={blockers[0]}" if blockers else ""
        lines.append(f"  {status} {name}{block_str}")
        if reason:
            lines.append(f"                   reason={reason}")

    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(
        description="NSE PAPER Runtime Checkpoint Checker"
    )
    parser.add_argument("--json", action="store_true", help="Output JSON")
    parser.add_argument("--human", action="store_true", help="Output human-readable")
    parser.add_argument("--dry-run-resume", action="store_true", help="Dry-run resume plan (no writes)")
    parser.add_argument("--reset-today", "--dry-run", action="store_true", dest="dry_run_reset",
                        help="Dry-run reset checkpoint for today (no actual changes)")
    parser.add_argument("--check-only", action="store_true",
                        help="Evaluate stages without merging stored state")

    args = parser.parse_args(argv or sys.argv[1:])

    store = CheckpointStore()

    if args.dry_run_reset:
        state = store.read()
        if state.trading_date:
            for stage in ALL_STAGES:
                entry = state.get_stage(stage)
                if entry.status in (StageStatus.PASSED.value, StageStatus.STALE.value):
                    pass
        plan = compute_resume_plan(checkpoint=state)
        result = {
            "dry_run_reset": True,
            "message": "Dry-run: would not modify checkpoint file",
            "resume_plan": plan,
        }
        if args.json:
            print(json.dumps(result, indent=2, default=str))
        else:
            print(_format_human(plan))
        return 0

    if args.check_only:
        graph = collect_truth_graph()
        plan = compute_resume_plan(graph=graph, check_only=True)
    else:
        state = store.read()
        graph = collect_truth_graph()
        plan = compute_resume_plan(graph=graph, checkpoint=state)

    if args.human or not args.json:
        print(_format_human(plan))
    if args.json:
        print(json.dumps(plan, indent=2, default=str))

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
