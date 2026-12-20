from __future__ import annotations

import json
import sys
from argparse import ArgumentParser, Namespace
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.fixture_state import fixture_cli_state_context
from app.paperclip_human_review_gate import (
    PaperclipHumanReviewSettings,
    HumanReviewEvidence,
    HumanReviewDecision,
    HumanReviewMode,
    HumanReviewStatus,
    run_human_review,
    CP10_HUMAN_REVIEW_VERSION,
)
from app.paperclip_promotion_dossier import (
    build_promotion_dossier,
    NON_AUTHORITY_STATEMENT,
)
from app.paperclip_human_review_store import (
    write_human_review_decision,
    write_promotion_dossier,
    write_human_review_evidence,
    sanitize_human_review_artifact,
)


def _build_fixture_evidence(
    *,
    missing_cp8: bool = False,
    missing_cp9: bool = False,
    cp8_not_eligible: bool = False,
    cp9_safety_violation: bool = False,
    cp9_execution_leak: bool = False,
    low_sample: bool = False,
) -> HumanReviewEvidence:
    if missing_cp8 and missing_cp9:
        ev = HumanReviewEvidence.from_fixture(
            cp8_status="NO_REPORT", cp9_status="NO_REPORT",
            cp8_sample_size=0, cp9_observation_count=0,
            cp8_governance_status="NO_REPORT", cp9_governance_status="NO_REPORT",
        )
        ev.cp8_report = None
        ev.cp9_report = None
        ev.missing_required_evidence = ["cp8_report", "cp9_report"]
        return ev
    if missing_cp8:
        ev = HumanReviewEvidence.from_fixture(
            cp8_status="NO_REPORT", cp8_sample_size=0,
            cp8_governance_status="NO_REPORT",
        )
        ev.cp8_report = None
        ev.missing_required_evidence = ["cp8_report"]
        return ev
    if missing_cp9:
        ev = HumanReviewEvidence.from_fixture(
            cp9_status="NO_REPORT", cp9_observation_count=0,
            cp9_governance_status="NO_REPORT",
        )
        ev.cp9_report = None
        ev.missing_required_evidence = ["cp9_report"]
        return ev
    if cp8_not_eligible:
        return HumanReviewEvidence.from_fixture(
            cp8_status="EVALUATION_READY",
            cp8_governance_status="NOT_ELIGIBLE",
            cp8_blockers=["insufficient_evidence", "low_confidence"],
        )
    if cp9_safety_violation:
        return HumanReviewEvidence.from_fixture(
            cp9_status="SAFETY_VIOLATION_OBSERVED",
            safety_violations=["cp9_safety_violation_observed"],
        )
    if cp9_execution_leak:
        return HumanReviewEvidence.from_fixture(
            cp9_status="OBSERVED_WITH_WARNINGS",
            execution_leaks=["cp9_execution_leak_detected"],
            safety_violations=["cp9_execution_leak_detected"],
        )
    if low_sample:
        return HumanReviewEvidence.from_fixture(
            cp8_sample_size=3,
            cp9_observation_count=1,
        )

    return HumanReviewEvidence.from_fixture()


def _status_line(text: str) -> None:
    print(text)


def _safety_tags() -> list[str]:
    return [
        "CP10_HUMAN_REVIEW_PROMOTION_GATE",
        "REVIEW_ONLY",
        "ADVISORY_DOSSIER_ONLY",
        "NO_RUNTIME_AUTHORITY",
        "NO_REQUIRED_MODE",
        "NO_BLOCKING",
        "NO_ENFORCEMENT",
        "NO_AUTOMATIC_PROMOTION",
        "NO_RUNTIME_CONFIG_MUTATION",
        "NO_SESSION_LOOP_WIRING",
        "NO_ORDER_EXECUTION",
        "NO_EXIT_EXECUTION",
        "NO_HALT_EXECUTION",
        "NO_DHAN_CALLS",
        "NO_PAPERCLIP_DB_MUTATION",
        "LEGACY_41_IGNORED_FOR_AUTHORITY",
    ]


def _run(args: Namespace) -> int:
    mode = args.mode.upper()
    settings = PaperclipHumanReviewSettings(
        enabled=(mode == HumanReviewMode.REVIEW_ONLY.value),
        mode=mode,
    )

    fixture_kwargs: dict = {}
    if args.missing_cp8:
        fixture_kwargs["missing_cp8"] = True
    if args.missing_cp9:
        fixture_kwargs["missing_cp9"] = True
    if args.cp8_not_eligible:
        fixture_kwargs["cp8_not_eligible"] = True
    if args.cp9_safety_violation:
        fixture_kwargs["cp9_safety_violation"] = True
    if args.cp9_execution_leak:
        fixture_kwargs["cp9_execution_leak"] = True
    if args.low_sample:
        fixture_kwargs["low_sample"] = True

    evidence = _build_fixture_evidence(**fixture_kwargs)

    human_approve = args.fixture_human_approve
    human_reject = args.fixture_human_reject

    decision = run_human_review(
        evidence=evidence,
        settings=settings,
        human_approve=human_approve,
        human_reject=human_reject,
    )

    dossier = build_promotion_dossier(evidence, decision)

    if args.fixture:
        try:
            write_human_review_decision(decision)
            write_promotion_dossier(dossier)
            write_human_review_evidence(evidence)
        except Exception as exc:
            _status_line(f"WARNING: artifact write failed: {exc}")

    if args.json:
        output = {
            "version": CP10_HUMAN_REVIEW_VERSION,
            "decision": sanitize_human_review_artifact(decision.to_dict()),
            "dossier": sanitize_human_review_artifact(dossier.to_dict()),
            "safety_tags": _safety_tags(),
        }
        print(json.dumps(output, indent=2, ensure_ascii=False, default=str))
        return 0

    _status_line(f"Paperclip Human Review Promotion Gate — CP10")
    _status_line(f"Version: {CP10_HUMAN_REVIEW_VERSION}")
    _status_line(f"Mode: {decision.mode}")
    _status_line(f"Enabled: {decision.enabled}")
    _status_line(f"Status: {decision.status}")
    _status_line(f"Review ready: {decision.review_ready}")
    _status_line(f"Human approval recorded: {decision.human_approval_recorded}")
    _status_line(f"Approved for next checkpoint only: {decision.approved_for_next_checkpoint_only}")
    _status_line(f"Recommended next step: {decision.recommended_next_step}")
    _status_line("")
    _status_line("--- Evidence Summary ---")
    _status_line(f"Source: {evidence.source}")
    _status_line(f"CP8 status: {evidence.cp8_status}")
    _status_line(f"CP9 status: {evidence.cp9_status}")
    _status_line(f"CP8 sample size: {evidence.cp8_sample_size}")
    _status_line(f"CP9 observation count: {evidence.cp9_observation_count}")
    _status_line(f"CP8 governance status: {evidence.cp8_governance_status}")
    _status_line(f"CP9 governance status: {evidence.cp9_governance_status}")
    _status_line(f"Final30 evidence present: {evidence.final30_evidence_present}")
    _status_line(f"Fact packet evidence present: {evidence.fact_packet_evidence_present}")
    _status_line(f"Candidate binding evidence present: {evidence.candidate_binding_evidence_present}")
    _status_line("")
    _status_line("--- Safety Summary ---")
    _status_line(f"Safety violations: {evidence.safety_violations}")
    _status_line(f"Authority leaks: {evidence.authority_leaks}")
    _status_line(f"Execution leaks: {evidence.execution_leaks}")
    _status_line(f"Missing required evidence: {evidence.missing_required_evidence}")
    _status_line(f"Legacy 41: {evidence.legacy_41_status}")
    _status_line("")
    _status_line("--- Decision ---")
    _status_line(f"Review ID: {decision.review_id}")
    _status_line(f"Reason codes: {decision.reason_codes}")
    _status_line(f"Warnings: {decision.warnings}")
    _status_line(f"Blockers: {decision.blockers}")
    _status_line("")
    _status_line("--- Dossier ---")
    _status_line(f"Dossier ID: {dossier.dossier_id}")
    _status_line(f"Required human review items: {dossier.required_human_review_items}")
    _status_line(f"Next checkpoint guardrails: {dossier.next_checkpoint_guardrails}")
    _status_line("")
    _status_line(NON_AUTHORITY_STATEMENT)
    _status_line("")
    _status_line("--- Safety summary ---")
    for tag in _safety_tags():
        _status_line(tag)
    return 0


def _main() -> int:
    parser = ArgumentParser(
        description="Paperclip Human Review Promotion Gate (CP10, review-only)"
    )
    parser.add_argument("--fixture", action="store_true", help="Generate fixture evidence")
    parser.add_argument("--state-root", help="External isolated root for fixture artifacts")
    parser.add_argument("--json", action="store_true", help="Output JSON")
    parser.add_argument(
        "--mode", type=str, default="REVIEW_ONLY",
        choices=["DISABLED", "REVIEW_ONLY"],
        help="Review mode (default: REVIEW_ONLY)",
    )
    parser.add_argument("--missing-cp8", action="store_true", help="Simulate missing CP8 report")
    parser.add_argument("--missing-cp9", action="store_true", help="Simulate missing CP9 report")
    parser.add_argument("--cp8-not-eligible", action="store_true", help="Simulate CP8 not eligible")
    parser.add_argument("--cp9-safety-violation", action="store_true", help="Simulate CP9 safety violation")
    parser.add_argument("--cp9-execution-leak", action="store_true", help="Simulate CP9 execution leak")
    parser.add_argument("--low-sample", action="store_true", help="Simulate low sample size")
    parser.add_argument("--fixture-human-approve", action="store_true", help="Simulate human approval")
    parser.add_argument("--fixture-human-reject", action="store_true", help="Simulate human rejection")
    args = parser.parse_args()

    try:
        return _run(args)
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


def main() -> int:
    with fixture_cli_state_context(
        sys.argv[1:],
        purpose="CP10 human-review fixture artifacts",
    ):
        return _main()


if __name__ == "__main__":
    sys.exit(main())
