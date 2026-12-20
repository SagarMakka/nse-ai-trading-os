#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]

from app.provider_intelligence import (  # noqa: E402
    build_provider_intelligence_report,
    observations_from_history,
    provider_intelligence_summary,
    read_provider_intelligence_history,
    report_to_dict,
)
from app.storage import read_only_state_context  # noqa: E402


def _filter_history(history: dict[str, Any], *, date: str | None = None, sessions: int = 5) -> dict[str, Any]:
    observations = observations_from_history(history)
    if date:
        observations = [obs for obs in observations if obs.session_date == date]
    else:
        dates = sorted({obs.session_date for obs in observations if obs.session_date})
        keep = set(dates[-max(1, sessions):])
        observations = [obs for obs in observations if obs.session_date in keep]
    return {
        "version": 1,
        "observations": [obs.__dict__ for obs in observations],
    }


def _fmt(value: Any) -> str:
    if value is None or value == "":
        return "-"
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def format_human(report: dict[str, Any]) -> str:
    summary = provider_intelligence_summary(report)
    scores = report.get("provider_scores") if isinstance(report.get("provider_scores"), list) else []
    lines = [
        "PROVIDER INTELLIGENCE",
        f"generated_at: {_fmt(report.get('generated_at'))}",
        f"trading_date: {_fmt(report.get('trading_date'))}",
        f"status: {_fmt(summary.get('provider_intelligence_status'))}",
        f"advisory_only: {_fmt(summary.get('advisory_only'))}",
        f"selected_ltp_provider: {_fmt(summary.get('selected_ltp_provider'))}",
        f"selected_candle_provider: {_fmt(summary.get('selected_candle_provider'))}",
        f"selected_monitor_provider: {_fmt(summary.get('selected_monitor_provider'))}",
        f"selected_final30_provider: {_fmt(summary.get('selected_final30_provider'))}",
        f"backup_provider_available: {_fmt(summary.get('backup_provider_available'))}",
        f"backup_provider_used: {_fmt(summary.get('backup_provider_used'))}",
        f"enough_evidence: {_fmt(summary.get('enough_evidence'))}",
        f"provider_degraded_reason: {_fmt(summary.get('provider_degraded_reason'))}",
        f"operational_availability: {_fmt(summary.get('operational_availability'))}",
        f"low_score_is_historical_only: {_fmt(summary.get('low_score_is_historical_only'))}",
        f"usable_as_backup_now: {_fmt(summary.get('usable_as_backup_now'))}",
        f"usable_for_router_now: {_fmt(summary.get('usable_for_router_now'))}",
        f"recovered_providers: {_fmt(summary.get('recovered_providers'))}",
        f"recommended_operator_action: {_fmt(summary.get('recommended_operator_action'))}",
        f"recommendation_basis: {_fmt(summary.get('recommendation_basis'))}",
        "",
        "PROVIDER SCORES",
    ]
    if not scores:
        lines.append("- none")
    for score in scores:
        if not isinstance(score, dict):
            continue
        if int(score.get("observation_count") or 0) <= 0:
            continue
        lines.append(
            "- "
            f"{score.get('provider_name')} {score.get('data_type')}: "
            f"long_term_score={score.get('long_term_score', score.get('final_score'))} "
            f"policy_score={score.get('final_score')} "
            f"success={score.get('success_rate')} "
            f"fresh={score.get('freshness_rate')} "
            f"missing={score.get('missing_rate')} "
            f"stale={score.get('stale_rate')} "
            f"confidence={score.get('confidence')} "
            f"availability={score.get('operational_availability')} "
            f"readiness={score.get('current_readiness_status')} "
            f"role={score.get('recommended_role')} "
            f"reason={score.get('reason')} "
            f"historical_low_only={_fmt(score.get('low_score_is_historical_only'))} "
            f"basis={score.get('recommendation_basis')}"
        )
    lines.extend(["", "CURRENT ACTIVE INCIDENTS"])
    incidents = [
        score for score in scores
        if isinstance(score, dict)
        and (score.get("current_active_blockers") or score.get("blockers"))
        and int(score.get("observation_count") or 0) > 0
    ]
    if not incidents:
        lines.append("- none")
    for score in incidents:
        lines.append(
            "- "
            f"{score.get('provider_name')} {score.get('data_type')}: "
            f"blockers={_fmt(score.get('current_active_blockers') or score.get('blockers'))}"
        )
    lines.extend(["", "HISTORICAL INCIDENTS"])
    historical = [
        score for score in scores
        if isinstance(score, dict)
        and (score.get("historical_incidents") or score.get("warnings"))
        and int(score.get("observation_count") or 0) > 0
    ]
    if not historical:
        lines.append("- none")
    for score in historical:
        lines.append(
            "- "
            f"{score.get('provider_name')} {score.get('data_type')}: "
            f"historical={_fmt(score.get('historical_incidents'))} "
            f"recovered={_fmt(score.get('recovered_blockers'))} "
            f"warnings={_fmt(score.get('warnings'))}"
        )
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Report stored provider intelligence. No live API calls are made.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--human", action="store_true", help="Print human-readable report.")
    mode.add_argument("--json", action="store_true", help="Print JSON report.")
    parser.add_argument("--date", help="Restrict report to one trading date, YYYY-MM-DD.")
    parser.add_argument("--sessions", type=int, default=5, help="Rolling sessions to score.")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    with read_only_state_context():
        history = _filter_history(read_provider_intelligence_history(), date=args.date, sessions=args.sessions)
        report = report_to_dict(build_provider_intelligence_report(
            history=history,
            rolling_sessions=max(1, args.sessions),
        ))
    if args.json:
        print(json.dumps(report, indent=2, sort_keys=True))
    else:
        print(format_human(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
