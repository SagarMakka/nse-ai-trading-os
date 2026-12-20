#!/usr/bin/env python3
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.runtime_truth_graph import collect_truth_graph, truth_graph_to_dict
from app.runtime_integration_render import attach_integration_summary, fallback_integration_summary
from app.morning_acceptance import (
    morning_acceptance_report_to_dict,
    safe_collect_morning_acceptance_report,
)
from scripts.status_summary import _run_section

RUNTIME_TRUTH_CLI_SECTION_TIMEOUT_SECONDS = 1.0


def _collect_graph_payload() -> dict:
    graph = collect_truth_graph()
    return truth_graph_to_dict(graph)


def _collect_integration_payload() -> dict:
    payload: dict = {}
    try:
        attach_integration_summary(payload)
    except Exception:
        payload["runtime_integration"] = fallback_integration_summary()
    return payload.get("runtime_integration") or fallback_integration_summary()


def _collect_morning_acceptance_payload() -> dict:
    try:
        return morning_acceptance_report_to_dict(
            safe_collect_morning_acceptance_report(dry_run=True)
        )
    except Exception:
        return {
            "final_verdict": "UNKNOWN",
            "ready_to_run_paper": False,
            "can_start_now": False,
            "primary_blocker": "MORNING_ACCEPTANCE_UNAVAILABLE",
        }


def _collect_startup_resume_payload() -> dict:
    try:
        from app.startup_resume_planner import (
            safe_collect_startup_resume_plan,
            startup_resume_plan_to_dict,
            fallback_startup_resume_plan_dict,
        )

        return startup_resume_plan_to_dict(safe_collect_startup_resume_plan())
    except Exception:
        try:
            return fallback_startup_resume_plan_dict()
        except Exception:
            return {
                "final_status": "UNKNOWN",
                "can_start": False,
                "can_resume": False,
                "should_not_start_new_session": True,
            }


def _section_status(section: dict) -> dict:
    return {
        "status": section.get("section_status"),
        "elapsed_ms": section.get("section_elapsed_ms"),
        "error_type": section.get("error_type"),
        "error_message": section.get("error_message"),
    }


def _apply_operator_truth_fields(data: dict) -> dict:
    """Add operator-level truth while preserving raw RuntimeTruthGraph fields."""

    morning = data.get("morning_acceptance") or {}
    integration = data.get("runtime_integration") or {}
    startup = data.get("startup_resume_plan") or {}

    operator_final_verdict = (
        morning.get("final_verdict")
        or integration.get("final_status")
        or startup.get("final_status")
        or "UNKNOWN"
    )
    operator_primary_blocker = (
        morning.get("primary_blocker")
        or integration.get("primary_blocker")
        or startup.get("primary_blocker")
    )
    operator_next_safe_action = (
        morning.get("next_safe_action")
        or integration.get("next_safe_action")
        or startup.get("next_safe_action")
        or "CHECK_RUNTIME_INTEGRATION"
    )
    paper_entry_allowed = bool(
        morning.get(
            "paper_entry_allowed",
            integration.get("paper_entry_allowed", False),
        )
    )

    data["operator_final_verdict"] = operator_final_verdict
    data["operator_primary_blocker"] = operator_primary_blocker
    data["operator_next_safe_action"] = operator_next_safe_action
    data["operator_paper_entry_allowed"] = paper_entry_allowed
    data["operator_ready_to_run_paper"] = bool(morning.get("ready_to_run_paper", False))
    data["operator_can_start_now"] = bool(morning.get("can_start_now", False))
    data.setdefault("paper_entry_allowed", paper_entry_allowed)
    return data


def main(argv: list[str] | None = None) -> int:
    import argparse
    parser = argparse.ArgumentParser(
        description="Print the canonical NSE PAPER runtime truth graph."
    )
    parser.add_argument("--pretty", action="store_true", default=True,
                        help="Pretty-print JSON (default)")
    parser.add_argument("--compact", action="store_true",
                        help="Compact single-line JSON")
    parser.add_argument("--json", action="store_true",
                        help="Print JSON (default)")
    args = parser.parse_args(argv or sys.argv[1:])

    graph_section = _run_section(
        "runtime_truth_graph",
        _collect_graph_payload,
        RUNTIME_TRUTH_CLI_SECTION_TIMEOUT_SECONDS,
    )
    if graph_section.get("section_status") in {"SECTION_TIMEOUT", "SECTION_ERROR"}:
        data = {
            "verdict": "UNKNOWN_NEEDS_OPERATOR_REVIEW",
            "verdict_reason": graph_section.get("error") or graph_section.get("section_status"),
            "runtime_truth_graph": graph_section,
        }
    else:
        data = graph_section

    integration_section = _run_section(
        "runtime_integration",
        _collect_integration_payload,
        RUNTIME_TRUTH_CLI_SECTION_TIMEOUT_SECONDS,
    )
    if integration_section.get("section_status") in {"SECTION_TIMEOUT", "SECTION_ERROR"}:
        integration_fallback = fallback_integration_summary("RUNTIME_INTEGRATION_SECTION_TIMEOUT")
        integration_fallback.update(
            {
                "section_status": integration_section.get("section_status"),
                "section_name": integration_section.get("section_name"),
                "section_elapsed_ms": integration_section.get("section_elapsed_ms"),
                "error": integration_section.get("error"),
                "error_type": integration_section.get("error_type"),
                "error_message": integration_section.get("error_message"),
            }
        )
        data["runtime_integration"] = integration_fallback
    else:
        data["runtime_integration"] = integration_section

    morning_section = _run_section(
        "morning_acceptance",
        _collect_morning_acceptance_payload,
        RUNTIME_TRUTH_CLI_SECTION_TIMEOUT_SECONDS,
    )
    data["morning_acceptance"] = morning_section

    startup_section = _run_section(
        "startup_resume_plan",
        _collect_startup_resume_payload,
        RUNTIME_TRUTH_CLI_SECTION_TIMEOUT_SECONDS,
    )
    data["startup_resume_plan"] = startup_section
    data["runtime_truth_bounded"] = True
    data["section_statuses"] = {
        "runtime_truth_graph": _section_status(graph_section),
        "runtime_integration": _section_status(integration_section),
        "morning_acceptance": _section_status(morning_section),
        "startup_resume_plan": _section_status(startup_section),
    }
    _apply_operator_truth_fields(data)
    indent = None if args.compact else 2
    print(json.dumps(data, indent=indent, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
