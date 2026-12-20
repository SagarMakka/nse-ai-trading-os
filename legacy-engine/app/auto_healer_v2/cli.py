from __future__ import annotations

import argparse
import json
from dataclasses import asdict
from pathlib import Path
from typing import Any

from app.auto_healer_v2.audit_reporter import latest_markdown, sanitize_dict
from app.auto_healer_v2.config import HealerConfig
from app.auto_healer_v2.recovery_orchestrator import AutoHealerOrchestrator
from app.auto_healer_v2.severity import HealingMode, parse_mode
from app.auto_healer_v2.runtime_telemetry import collect_runtime_telemetry
from app.startup_control_plane import canonical_next_action
from app.storage import read_only_state_context


def _json(report) -> str:
    return json.dumps(sanitize_dict(report), indent=2, default=str)


def _summary(report) -> str:
    issues = ", ".join(f"{i.issue_id}:{i.issue_type.value}:{i.severity.value}" for i in report.issues_detected) or "-"
    clusters = ", ".join(f"{c.cluster_id}=>{'+'.join(c.action_sequence)}" for c in report.root_cause_clusters) or "-"
    actions = ", ".join(_action_text(r) for r in report.actions_executed) or "-"
    return "\n".join(
        [
            f"run_id: {report.run_id}",
            f"mode: {report.mode.value}",
            f"issues_detected: {len(report.issues_detected)}",
            f"active_issues: {issues}",
            f"root_cause_clusters: {clusters}",
            f"actions_planned: {', '.join(report.actions_planned) or '-'}",
            f"actions_executed: {actions}",
            f"paper_safety_confirmed: {str(report.paper_safety_confirmed).lower()}",
            f"live_order_enabled: {str(report.live_order_enabled).lower()}",
            f"allow_live_trading: {str(report.allow_live_trading).lower()}",
            f"NEXT_ACTION: {canonical_next_action(getattr(report, 'next_safe_command', None))}",
            f"report_json_path: {report.report_json_path}",
            f"report_markdown_path: {report.report_markdown_path}",
        ]
    )


def _action_text(row) -> str:
    if row.status == "SKIPPED":
        if str(row.message).startswith("dry-run"):
            return f"{row.action_id}=SKIPPED_DRY_RUN({row.message})"
        return f"{row.action_id}=SKIPPED_PRECONDITION_FAILED({row.message})"
    return f"{row.action_id}={row.status}" + (f"({row.message})" if row.message else "")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Auto-Healer V2 safe recovery orchestrator.")
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--plan", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--status", action="store_true")
    parser.add_argument("--last-report", action="store_true")
    parser.add_argument("--mode", choices=["observe-only", "safe-autonomous", "operator-approval-required", "block-and-escalate"])
    parser.add_argument("--explain")
    parser.add_argument("--replay-last-incident", action="store_true")
    parser.add_argument("--approve-action")
    parser.add_argument("--run-id")
    parser.add_argument("--json", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.dry_run or args.plan or args.status or bool(args.explain):
        with read_only_state_context():
            return _main(args)
    return _main(args)


def _main(args: argparse.Namespace) -> int:
    cfg = HealerConfig.load()
    if args.mode:
        cfg.auto_heal_mode = parse_mode(args.mode).value
    if args.last_report or args.replay_last_incident:
        text = latest_markdown(cfg.reports_root)
        print(text or "No Auto-Healer V2 report found.")
        return 0 if text else 1
    if args.approve_action:
        if not args.run_id:
            print("--run-id is required with --approve-action")
            return 1
        print(f"approval validation pending for {args.approve_action} on {args.run_id}")
        return 1
    telemetry = collect_runtime_telemetry()
    safety = telemetry.get("safety") if isinstance(telemetry.get("safety"), dict) else {}
    if args.once and (str(safety.get("trading_mode", "PAPER")).upper() != "PAPER" or bool(safety.get("live_order_enabled")) or bool(safety.get("allow_live_trading"))):
        print("SAFETY BLOCK: --once requires PAPER mode, live_order_enabled=false, allow_live_trading=false")
        return 1
    mode = HealingMode.SAFE_AUTONOMOUS
    if args.status or args.explain:
        mode = HealingMode.OBSERVE_ONLY
    elif args.mode:
        mode = parse_mode(args.mode)
    report = AutoHealerOrchestrator(cfg).run_heal_cycle(mode, telemetry=telemetry, dry_run=args.dry_run, plan_only=args.plan or args.status or bool(args.explain), write_report=not args.dry_run and not args.plan and not args.status and not bool(args.explain))
    if args.explain:
        match = next((issue for issue in report.issues_detected if issue.issue_id == args.explain), None)
        print(_json(match or {"error": "issue not found"}))
        return 0 if match else 1
    print(_json(report) if args.json else _summary(report))
    return 0
