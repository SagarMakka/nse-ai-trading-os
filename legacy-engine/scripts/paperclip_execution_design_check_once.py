from __future__ import annotations

import json
import sys
from argparse import ArgumentParser, Namespace
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.fixture_state import fixture_cli_state_context
from app.paperclip_execution_design_gate import (
    PaperclipExecutionDesignSettings,
    PaperclipExecutionDesignEvidence,
    PaperclipExecutionDesignDecision,
    ExecutionDesignMode,
    ExecutionDesignStatus,
    run_execution_design,
    CP11_EXECUTION_DESIGN_VERSION,
)
from app.paperclip_execution_authority_contract import (
    build_authority_contract,
    NON_AUTHORITY_STATEMENT,
)
from app.paperclip_execution_safety_contract import (
    build_safety_contract,
)
from app.paperclip_execution_design_store import (
    write_execution_design_decision,
    write_execution_authority_contract,
    write_execution_safety_contract,
    write_execution_design_evidence,
    sanitize_execution_design_artifact,
)


def _build_fixture_evidence(
    *,
    missing_cp10_decision: bool = False,
    missing_cp10_dossier: bool = False,
    cp10_not_ready: bool = False,
    cp10_safety_blocked: bool = False,
    inject_authority_leak: bool = False,
    inject_runtime_config_mutation: bool = False,
    inject_session_wiring: bool = False,
) -> PaperclipExecutionDesignEvidence:
    if missing_cp10_decision and missing_cp10_dossier:
        ev = PaperclipExecutionDesignEvidence.from_fixture(
            cp10_status="NO_REPORT",
            missing_required_evidence=["cp10_decision", "cp10_dossier"],
        )
        ev.cp10_decision = None
        ev.cp10_dossier = None
        return ev
    if missing_cp10_decision:
        ev = PaperclipExecutionDesignEvidence.from_fixture(
            cp10_status="NO_REPORT",
        )
        ev.cp10_decision = None
        ev.missing_required_evidence = ["cp10_decision"]
        return ev
    if missing_cp10_dossier:
        ev = PaperclipExecutionDesignEvidence.from_fixture(
            cp10_status="NO_REPORT",
        )
        ev.cp10_dossier = None
        ev.missing_required_evidence = ["cp10_dossier"]
        return ev
    if cp10_not_ready:
        return PaperclipExecutionDesignEvidence.from_fixture(
            cp10_status="INSUFFICIENT_EVIDENCE",
            cp10_approved_next=False,
        )
    if cp10_safety_blocked:
        return PaperclipExecutionDesignEvidence.from_fixture(
            cp10_status="BLOCKED_BY_SAFETY",
            cp10_approved_next=False,
            safety_violations=["cp10_safety_blocked"],
        )
    if inject_authority_leak:
        return PaperclipExecutionDesignEvidence.from_fixture(
            cp10_status="HUMAN_REVIEW_APPROVED_FOR_NEXT_CHECKPOINT_ONLY",
            cp10_approved_next=True,
            authority_leaks=["dossier_runtime_authority_leak"],
            safety_violations=["dossier_runtime_authority_leak"],
        )
    if inject_runtime_config_mutation:
        return PaperclipExecutionDesignEvidence.from_fixture(
            cp10_status="HUMAN_REVIEW_APPROVED_FOR_NEXT_CHECKPOINT_ONLY",
            cp10_approved_next=True,
            unsafe_flags=["cp10_unsafe_flag:runtime_config_mutated"],
            safety_violations=["cp10_unsafe_flag:runtime_config_mutated"],
        )
    if inject_session_wiring:
        return PaperclipExecutionDesignEvidence.from_fixture(
            cp10_status="HUMAN_REVIEW_APPROVED_FOR_NEXT_CHECKPOINT_ONLY",
            cp10_approved_next=True,
            unsafe_flags=["cp10_unsafe_flag:session_loop_wired"],
            safety_violations=["cp10_unsafe_flag:session_loop_wired"],
        )

    return PaperclipExecutionDesignEvidence.from_fixture()


def _status_line(text: str) -> None:
    print(text)


def _safety_tags() -> list[str]:
    return [
        "CP11_PAPER_EXECUTION_DESIGN_GATE",
        "DESIGN_ONLY",
        "AUTHORITY_CONTRACT_ONLY",
        "SAFETY_CONTRACT_ONLY",
        "NO_RUNTIME_AUTHORITY",
        "NO_PAPER_EXECUTION_ENABLED",
        "NO_REQUIRED_MODE",
        "NO_BLOCKING",
        "NO_ENFORCEMENT",
        "NO_AUTOMATIC_PROMOTION",
        "NO_RUNTIME_CONFIG_MUTATION",
        "NO_SESSION_LOOP_WIRING",
        "NO_AGENT_BRIDGE_CHANGE",
        "NO_BROKER_PATH_CHANGE",
        "NO_ORDER_EXECUTION",
        "NO_EXIT_EXECUTION",
        "NO_HALT_EXECUTION",
        "NO_DHAN_CALLS",
        "NO_PAPERCLIP_DB_MUTATION",
        "LEGACY_41_IGNORED_FOR_AUTHORITY",
    ]


def _run(args: Namespace) -> int:
    mode = args.mode.upper()
    settings = PaperclipExecutionDesignSettings(
        enabled=(mode == ExecutionDesignMode.DESIGN_ONLY.value),
        mode=mode,
    )

    fixture_kwargs: dict = {}
    if args.missing_cp10_decision:
        fixture_kwargs["missing_cp10_decision"] = True
    if args.missing_cp10_dossier:
        fixture_kwargs["missing_cp10_dossier"] = True
    if args.cp10_not_ready:
        fixture_kwargs["cp10_not_ready"] = True
    if args.cp10_safety_blocked:
        fixture_kwargs["cp10_safety_blocked"] = True
    if args.inject_authority_leak:
        fixture_kwargs["inject_authority_leak"] = True
    if args.inject_runtime_config_mutation:
        fixture_kwargs["inject_runtime_config_mutation"] = True
    if args.inject_session_wiring:
        fixture_kwargs["inject_session_wiring"] = True

    evidence = _build_fixture_evidence(**fixture_kwargs)

    human_approve = args.fixture_human_approve
    human_reject = args.fixture_human_reject

    decision = run_execution_design(
        evidence=evidence,
        settings=settings,
        human_approve=human_approve,
        human_reject=human_reject,
    )

    authority_contract = build_authority_contract()
    safety_contract = build_safety_contract()

    if args.fixture:
        try:
            write_execution_design_decision(decision)
            write_execution_authority_contract(authority_contract)
            write_execution_safety_contract(safety_contract)
            write_execution_design_evidence(evidence)
        except Exception as exc:
            _status_line(f"WARNING: artifact write failed: {exc}")

    if args.json:
        output = {
            "version": CP11_EXECUTION_DESIGN_VERSION,
            "decision": sanitize_execution_design_artifact(decision.to_dict()),
            "authority_contract": sanitize_execution_design_artifact(authority_contract.to_dict()),
            "safety_contract": sanitize_execution_design_artifact(safety_contract.to_dict()),
            "safety_tags": _safety_tags(),
        }
        print(json.dumps(output, indent=2, ensure_ascii=False, default=str))
        return 0

    _status_line(f"Paperclip PAPER Execution Design Gate — CP11")
    _status_line(f"Version: {CP11_EXECUTION_DESIGN_VERSION}")
    _status_line(f"Mode: {decision.mode}")
    _status_line(f"Enabled: {decision.enabled}")
    _status_line(f"Status: {decision.status}")
    _status_line(f"Design ready: {decision.design_ready}")
    _status_line(f"Human approval recorded: {decision.human_approval_recorded}")
    _status_line(f"Approved for CP12 design only: {decision.approved_for_cp12_design_only}")
    _status_line(f"Recommended next step: {decision.recommended_next_step}")
    _status_line("")
    _status_line("--- Evidence Summary ---")
    _status_line(f"Source: {evidence.source}")
    _status_line(f"CP10 status: {evidence.cp10_status}")
    _status_line(f"CP10 approved for next checkpoint: {evidence.cp10_approved_next}")
    _status_line(f"Missing required evidence: {evidence.missing_required_evidence}")
    _status_line("")
    _status_line("--- Safety Summary ---")
    _status_line(f"Safety violations: {evidence.safety_violations}")
    _status_line(f"Authority leaks: {evidence.authority_leaks}")
    _status_line(f"Execution leaks: {evidence.execution_leaks}")
    _status_line(f"Unsafe flags: {evidence.unsafe_flags}")
    _status_line(f"Legacy 41: {evidence.legacy_41_status}")
    _status_line("")
    _status_line("--- Decision ---")
    _status_line(f"Design ID: {decision.design_id}")
    _status_line(f"Reason codes: {decision.reason_codes}")
    _status_line(f"Warnings: {decision.warnings}")
    _status_line(f"Blockers: {decision.blockers}")
    _status_line("")
    _status_line("--- Authority Contract ---")
    _status_line(f"Contract ID: {authority_contract.contract_id}")
    _status_line(f"Scope: {authority_contract.scope}")
    _status_line(f"Allowed future authority: {authority_contract.allowed_future_authority}")
    _status_line(f"Explicitly disallowed now: {authority_contract.explicitly_disallowed_now}")
    _status_line("")
    _status_line("--- Safety Contract ---")
    _status_line(f"Safety contract ID: {safety_contract.contract_id}")
    _status_line(f"Non-bypassable kernels ({len(safety_contract.non_bypassable_kernels)}):")
    for kernel in safety_contract.non_bypassable_kernels:
        _status_line(f"  - {kernel}")
    _status_line(f"Bypass policy: {safety_contract.bypass_policy}")
    _status_line("")
    _status_line(NON_AUTHORITY_STATEMENT)
    _status_line("")
    _status_line("--- Safety tags ---")
    for tag in _safety_tags():
        _status_line(tag)
    return 0


def _main() -> int:
    parser = ArgumentParser(
        description="Paperclip PAPER Execution Design Gate (CP11, design-only)"
    )
    parser.add_argument("--fixture", action="store_true", help="Generate fixture evidence")
    parser.add_argument("--state-root", help="External isolated root for fixture artifacts")
    parser.add_argument("--json", action="store_true", help="Output JSON")
    parser.add_argument(
        "--mode", type=str, default="DESIGN_ONLY",
        choices=["DISABLED", "DESIGN_ONLY"],
        help="Design mode (default: DESIGN_ONLY)",
    )
    parser.add_argument("--missing-cp10-decision", action="store_true", help="Simulate missing CP10 decision")
    parser.add_argument("--missing-cp10-dossier", action="store_true", help="Simulate missing CP10 dossier")
    parser.add_argument("--cp10-not-ready", action="store_true", help="Simulate CP10 not ready")
    parser.add_argument("--cp10-safety-blocked", action="store_true", help="Simulate CP10 safety blocked")
    parser.add_argument("--inject-authority-leak", action="store_true", help="Simulate CP10 authority leak")
    parser.add_argument("--inject-runtime-config-mutation", action="store_true", help="Simulate runtime config mutation flag")
    parser.add_argument("--inject-session-wiring", action="store_true", help="Simulate session wiring flag")
    parser.add_argument("--fixture-human-approve", action="store_true", help="Simulate human approval for CP12 design")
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
        purpose="CP11 execution-design fixture artifacts",
    ):
        return _main()


if __name__ == "__main__":
    sys.exit(main())
