#!/usr/bin/env python3
"""
Auto-Healer Intelligence CLI.

Safe diagnostic and advisory layer for the NSE paper trading engine.
Read-only by default. Execution must be explicitly enabled.

Usage:
    python scripts/auto_healer_intelligence.py --doctor
    python scripts/auto_healer_intelligence.py --status
    python scripts/auto_healer_intelligence.py --plan
    python scripts/auto_healer_intelligence.py --dry-run
    python scripts/auto_healer_intelligence.py --daily-review
    python scripts/auto_healer_intelligence.py --execute-safe
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Auto-Healer Intelligence - diagnostic and advisory layer",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--doctor", action="store_true", help="Run read-only diagnostics")
    parser.add_argument("--status", action="store_true", help="Short one-line status summary")
    parser.add_argument("--plan", action="store_true", help="Read-only advisory action plan")
    parser.add_argument("--dry-run", action="store_true", help="Build plan and pass through executor refusal/eligibility")
    parser.add_argument("--daily-review", action="store_true", help="Generate advisory daily review report")
    parser.add_argument("--execute-safe", action="store_true", help="Execute safe actions (refuses by default)")
    parser.add_argument("--json", action="store_true", help="Output as JSON")
    parser.add_argument("--write-report", action="store_true", help="Write report/journal files for read-only modes")
    args = parser.parse_args()

    if not any([args.doctor, args.status, args.plan, args.dry_run, args.daily_review, args.execute_safe]):
        parser.print_help()
        sys.exit(0)

    from app.auto_healer_intelligence.orchestrator import (
        run_diagnostics,
        run_plan,
        run_dry_run,
        run_daily_review,
        run_execute_safe,
    )

    if args.doctor:
        readiness = run_diagnostics(write_report=args.write_report)
        if args.json:
            print(json.dumps({
                "overall_status": readiness.overall_status,
                "blockers": readiness.blockers,
                "warnings": readiness.warnings,
                "confidence_score": round(readiness.confidence_score, 3),
                "one_line_summary": readiness.one_line_summary,
                "recommended_next_action": readiness.recommended_next_action,
            }, indent=2))
        else:
            print(f"OVERALL STATUS: {readiness.overall_status}")
            print(f"SUMMARY: {readiness.one_line_summary}")
            print(f"CONFIDENCE: {readiness.confidence_score:.2f}")
            if readiness.blockers:
                print(f"BLOCKERS ({len(readiness.blockers)}):")
                for b in readiness.blockers:
                    print(f"  - {b}")
            if readiness.warnings:
                print(f"WARNINGS ({len(readiness.warnings)}):")
                for w in readiness.warnings:
                    print(f"  - {w}")
            print(f"NEXT: {readiness.recommended_next_action}")

    elif args.status:
        readiness = run_diagnostics(write_report=args.write_report)
        print(readiness.one_line_summary)
        if args.json:
            print(json.dumps({
                "one_line_summary": readiness.one_line_summary,
                "overall_status": readiness.overall_status,
                "confidence_score": round(readiness.confidence_score, 3),
            }, indent=2))

    elif args.plan:
        readiness, actions, root_causes, escalations = run_plan(write_report=args.write_report)
        if args.json:
            print(json.dumps({
                "overall_status": readiness.overall_status,
                "root_causes": [
                    {"id": rc.root_cause_id, "category": rc.category.value, "severity": rc.severity, "confidence": round(rc.confidence, 3)}
                    for rc in root_causes
                ],
                "actions": [
                    {"id": a.action_id, "title": a.title, "mode": a.mode, "confidence": round(a.confidence_score, 3)}
                    for a in actions
                ],
                "escalations": [
                    {"id": e.action_id, "reason": e.reason[:100], "severity": e.severity}
                    for e in escalations
                ],
            }, indent=2))
        else:
            print(f"PLAN - {readiness.one_line_summary}")
            print(f"\nRoot Causes ({len(root_causes)}):")
            for rc in root_causes:
                print(f"  [{rc.severity}] {rc.root_cause_id} ({rc.category.value}) - conf={rc.confidence:.2f}")
                print(f"    Impact: {rc.trading_impact}")
                print(f"    Action: {rc.recommended_action}")
            print(f"\nPlanned Actions ({len(actions)}):")
            for a in actions:
                print(f"  [{a.mode}] {a.title} (conf={a.confidence_score:.2f})")
                if a.mode == "HUMAN_REQUIRED":
                    print(f"    Reason: {a.reason[:120]}")
            if escalations:
                print(f"\nEscalations ({len(escalations)}):")
                for e in escalations:
                    print(f"  [{e.severity}] {e.action_id}: {e.reason[:120]}")

    elif args.dry_run:
        readiness, actions, results = run_dry_run(write_report=args.write_report)
        if args.json:
            print(json.dumps({
                "overall_status": readiness.overall_status,
                "actions_planned": len(actions),
                "results": [
                    {"action_id": r.action_id, "status": r.status, "message": r.message[:100]}
                    for r in results
                ],
            }, indent=2))
        else:
            print(f"DRY-RUN - {readiness.one_line_summary}")
            print(f"Actions evaluated: {len(results)}")
            for r in results:
                print(f"  [{r.status}] {r.action_id}: {r.message[:120]}")

    elif args.daily_review:
        review = run_daily_review()
        if args.json:
            print(json.dumps({
                "date": review.date,
                "health_score": review.health_score,
                "next_session_readiness": review.next_session_readiness,
                "recommended_next_tasks": review.recommended_next_tasks,
            }, indent=2))
        else:
            print(f"DAILY REVIEW - {review.date}")
            print(f"Health Score: {review.health_score:.0f}/100")
            print(f"Next Session: {review.next_session_readiness}")
            if review.top_recurring_issues:
                print(f"Top Recurring Issues ({len(review.top_recurring_issues)}):")
                for issue in review.top_recurring_issues:
                    print(f"  - {issue['title']} ({issue['occurrences']}x)")
            print(f"\nRecommended Next Tasks:")
            for task in review.recommended_next_tasks:
                print(f"  - {task}")

    elif args.execute_safe:
        readiness, actions, results = run_execute_safe()
        if args.json:
            print(json.dumps({
                "overall_status": readiness.one_line_summary,
                "results": [
                    {"action_id": r.action_id, "status": r.status, "message": r.message[:100]}
                    for r in results
                ],
            }, indent=2))
        else:
            print(f"EXECUTE-SAFE - {readiness.one_line_summary}")
            executed = [r for r in results if r.status == "EXECUTED"]
            refused = [r for r in results if r.status == "REFUSED"]
            skipped = [r for r in results if r.status == "SKIPPED"]
            print(f"Executed: {len(executed)}, Refused: {len(refused)}, Skipped: {len(skipped)}")
            for r in results[:5]:
                print(f"  [{r.status}] {r.action_id}: {r.message[:120]}")


if __name__ == "__main__":
    main()
