from __future__ import annotations

import json
import sys
from argparse import ArgumentParser, Namespace
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.fixture_state import fixture_cli_state_context
from app.paperclip_entry_recommendation import (
    PaperclipEntryRecommendationSettings,
    PaperclipEntryRecommendationEvidence,
    PaperclipEntryRecommendation,
    EntryRecommendationMode,
    EntryRecommendationStatus,
    run_entry_recommendation,
    CP12_ENTRY_RECOMMENDATION_VERSION,
)
from app.paperclip_entry_recommendation_contract import (
    build_recommendation_contract,
    NON_EXECUTION_STATEMENT,
)
from app.paperclip_entry_recommendation_store import (
    write_entry_recommendation,
    write_entry_recommendation_contract,
    write_entry_recommendation_package,
    sanitize_entry_recommendation_artifact,
)


def _build_fixture_evidence(
    *,
    missing_cp11_decision: bool = False,
    missing_cp11_contract: bool = False,
    missing_cp11_safety_contract: bool = False,
    cp11_not_approved: bool = False,
    cp11_safety_blocked: bool = False,
    missing_final30: bool = False,
    symbol_not_final30: bool = False,
    missing_fact_packet: bool = False,
    fact_hash_mismatch: bool = False,
    missing_session: bool = False,
    missing_signed_verdict: bool = False,
    invalid_signed_verdict: bool = False,
    inject_authority_leak: bool = False,
    inject_order_execution: bool = False,
    inject_broker_path: bool = False,
    inject_runtime_config_mutation: bool = False,
    inject_session_wiring: bool = False,
) -> PaperclipEntryRecommendationEvidence:
    default_symbols = ["RELIANCE", "TCS", "HDFCBANK"]

    if missing_cp11_decision:
        return PaperclipEntryRecommendationEvidence.from_fixture(
            cp11_status="NO_REPORT", cp11_approved=False,
            missing_required_evidence=["cp11_decision"],
        )
    if missing_cp11_contract:
        ev = PaperclipEntryRecommendationEvidence.from_fixture(
            cp11_status="HUMAN_APPROVED_FOR_CP12_DESIGN_ONLY", cp11_approved=True,
        )
        ev.cp11_contract = None
        ev.missing_required_evidence = ["cp11_contract"]
        return ev
    if missing_cp11_safety_contract:
        ev = PaperclipEntryRecommendationEvidence.from_fixture(
            cp11_status="HUMAN_APPROVED_FOR_CP12_DESIGN_ONLY", cp11_approved=True,
        )
        ev.cp11_safety_contract = None
        ev.missing_required_evidence = ["cp11_safety_contract"]
        return ev
    if cp11_not_approved:
        return PaperclipEntryRecommendationEvidence.from_fixture(
            cp11_status="DESIGN_READY_FOR_HUMAN_REVIEW", cp11_approved=False,
        )
    if cp11_safety_blocked:
        return PaperclipEntryRecommendationEvidence.from_fixture(
            cp11_status="BLOCKED_BY_SAFETY", cp11_approved=False,
        )
    if missing_final30:
        return PaperclipEntryRecommendationEvidence.from_fixture(
            final30_symbols=[], target_symbol="",
        )
    if symbol_not_final30:
        return PaperclipEntryRecommendationEvidence.from_fixture(
            final30_symbols=["TCS", "HDFCBANK"],
            target_symbol="RELIANCE",
        )
    if missing_fact_packet:
        return PaperclipEntryRecommendationEvidence.from_fixture(
            fact_packet_hash="",
        )
    if fact_hash_mismatch:
        return PaperclipEntryRecommendationEvidence.from_fixture(
            fact_packet_hash="mismatch-hash-input",
        )
    if missing_session:
        return PaperclipEntryRecommendationEvidence.from_fixture(
            session_id="",
        )
    if missing_signed_verdict:
        return PaperclipEntryRecommendationEvidence.from_fixture(
            signed_verdict_id="", signed_verdict_hash="",
        )
    if invalid_signed_verdict:
        return PaperclipEntryRecommendationEvidence.from_fixture(
            verdict_validated=False,
        )
    if inject_authority_leak:
        return PaperclipEntryRecommendationEvidence.from_fixture(
            unsafe_flags=["cp11_unsafe_flag:runtime_authority_enabled"],
            dangerous_flags=["runtime_authority_enabled"],
        )
    if inject_order_execution:
        return PaperclipEntryRecommendationEvidence.from_fixture(
            unsafe_flags=["cp11_unsafe_flag:paperclip_order_execution_enabled"],
            dangerous_flags=["paperclip_order_execution_enabled"],
        )
    if inject_broker_path:
        return PaperclipEntryRecommendationEvidence.from_fixture(
            unsafe_flags=["cp11_unsafe_flag:broker_path_reached"],
            dangerous_flags=["broker_path_reached"],
        )
    if inject_runtime_config_mutation:
        return PaperclipEntryRecommendationEvidence.from_fixture(
            unsafe_flags=["cp11_unsafe_flag:runtime_config_mutated"],
            dangerous_flags=["runtime_config_mutated"],
        )
    if inject_session_wiring:
        return PaperclipEntryRecommendationEvidence.from_fixture(
            unsafe_flags=["cp11_unsafe_flag:session_loop_wired"],
            dangerous_flags=["session_loop_wired"],
        )

    return PaperclipEntryRecommendationEvidence.from_fixture()


def _status_line(text: str) -> None:
    print(text)


def _safety_tags() -> list[str]:
    return [
        "CP12_PAPER_ENTRY_RECOMMENDATION",
        "RECOMMENDATION_ONLY",
        "RECOMMENDATION_ARTIFACT_ONLY",
        "PYTHON_VETO_REQUIRED",
        "NO_RUNTIME_AUTHORITY",
        "NO_ORDER_EXECUTION",
        "NO_PAPER_ORDER_EXECUTION",
        "NO_LIVE_ORDER_EXECUTION",
        "NO_BROKER_CALL",
        "NO_DHAN_CALLS",
        "NO_REQUIRED_MODE",
        "NO_BLOCKING",
        "NO_ENFORCEMENT",
        "NO_AUTOMATIC_PROMOTION",
        "NO_RUNTIME_CONFIG_MUTATION",
        "NO_SESSION_LOOP_WIRING",
        "NO_AGENT_BRIDGE_CHANGE",
        "NO_BROKER_PATH_CHANGE",
        "NO_EXIT_AUTHORITY",
        "NO_HALT_AUTHORITY",
        "FINAL30_BOUND",
        "FACT_PACKET_BOUND",
        "SIGNED_VERDICT_BOUND",
        "LEGACY_41_IGNORED_FOR_AUTHORITY",
    ]


def _run(args: Namespace) -> int:
    mode = args.mode.upper()
    settings = PaperclipEntryRecommendationSettings(
        enabled=(mode == EntryRecommendationMode.RECOMMENDATION_ONLY.value),
        mode=mode,
    )

    fixture_kwargs: dict = {}
    if args.missing_cp11_decision:
        fixture_kwargs["missing_cp11_decision"] = True
    if args.missing_cp11_contract:
        fixture_kwargs["missing_cp11_contract"] = True
    if args.missing_cp11_safety_contract:
        fixture_kwargs["missing_cp11_safety_contract"] = True
    if args.cp11_not_approved:
        fixture_kwargs["cp11_not_approved"] = True
    if args.cp11_safety_blocked:
        fixture_kwargs["cp11_safety_blocked"] = True
    if args.missing_final30:
        fixture_kwargs["missing_final30"] = True
    if args.symbol_not_final30:
        fixture_kwargs["symbol_not_final30"] = True
    if args.missing_fact_packet:
        fixture_kwargs["missing_fact_packet"] = True
    if args.fact_hash_mismatch:
        fixture_kwargs["fact_hash_mismatch"] = True
    if args.missing_session:
        fixture_kwargs["missing_session"] = True
    if args.missing_signed_verdict:
        fixture_kwargs["missing_signed_verdict"] = True
    if args.invalid_signed_verdict:
        fixture_kwargs["invalid_signed_verdict"] = True
    if args.inject_authority_leak:
        fixture_kwargs["inject_authority_leak"] = True
    if args.inject_order_execution:
        fixture_kwargs["inject_order_execution"] = True
    if args.inject_broker_path:
        fixture_kwargs["inject_broker_path"] = True
    if args.inject_runtime_config_mutation:
        fixture_kwargs["inject_runtime_config_mutation"] = True
    if args.inject_session_wiring:
        fixture_kwargs["inject_session_wiring"] = True

    evidence = _build_fixture_evidence(**fixture_kwargs)

    human_approve = args.fixture_human_approve
    human_reject = args.fixture_human_reject

    recommendation = run_entry_recommendation(
        evidence=evidence,
        settings=settings,
        human_approve=human_approve,
        human_reject=human_reject,
    )

    contract = build_recommendation_contract()

    if args.fixture:
        try:
            write_entry_recommendation(recommendation)
            write_entry_recommendation_contract(contract)
            write_entry_recommendation_package(recommendation, contract, settings)
        except Exception as exc:
            _status_line(f"WARNING: artifact write failed: {exc}")

    if args.json:
        output = {
            "version": CP12_ENTRY_RECOMMENDATION_VERSION,
            "recommendation": sanitize_entry_recommendation_artifact(recommendation.to_dict()),
            "contract": sanitize_entry_recommendation_artifact(contract.to_dict()),
            "safety_tags": _safety_tags(),
        }
        print(json.dumps(output, indent=2, ensure_ascii=False, default=str))
        return 0

    _status_line(f"Paperclip PAPER Entry Recommendation Gate — CP12")
    _status_line(f"Version: {CP12_ENTRY_RECOMMENDATION_VERSION}")
    _status_line(f"Mode: {recommendation.mode}")
    _status_line(f"Status: {recommendation.status}")
    _status_line(f"Symbol: {recommendation.symbol}")
    _status_line(f"Side: {recommendation.side}")
    _status_line(f"Python veto required: {recommendation.python_veto_required}")
    _status_line(f"Can execute order: {recommendation.can_execute_order}")
    _status_line(f"Can submit to broker: {recommendation.can_submit_to_broker}")
    _status_line(f"Can mutate runtime: {recommendation.can_mutate_runtime}")
    _status_line(f"Can wire session loop: {recommendation.can_wire_session_loop}")
    _status_line(f"Recommended next step: {recommendation.recommended_next_step}")
    _status_line("")
    _status_line("--- Evidence Summary ---")
    _status_line(f"Source: {evidence.source}")
    _status_line(f"CP11 status: {evidence.cp11_status}")
    _status_line(f"CP11 approved: {evidence.cp11_approved}")
    _status_line(f"Final30 symbols ({len(evidence.final30_symbols)}): {evidence.final30_symbols}")
    _status_line(f"Target symbol: {evidence.target_symbol}")
    _status_line(f"Final30 hash: {evidence.final30_hash}")
    _status_line(f"Fact packet hash: {evidence.fact_packet_hash}")
    _status_line(f"Session ID: {evidence.session_id}")
    _status_line(f"Trade date: {evidence.trade_date}")
    _status_line(f"Signed verdict ID: {evidence.signed_verdict_id}")
    _status_line(f"Verdict validated: {evidence.verdict_validated}")
    _status_line("")
    _status_line("--- Safety Summary ---")
    _status_line(f"Unsafe flags: {evidence.unsafe_flags}")
    _status_line(f"Dangerous flags: {evidence.dangerous_flags}")
    _status_line(f"Legacy 41: {evidence.legacy_41_status}")
    _status_line("")
    _status_line("--- Decision ---")
    _status_line(f"Recommendation ID: {recommendation.recommendation_id}")
    _status_line(f"Blockers: {recommendation.blockers}")
    _status_line(f"Warnings: {recommendation.warnings}")
    _status_line("")
    _status_line("--- Contract ---")
    _status_line(f"Contract ID: {contract.contract_id}")
    _status_line(f"Scope: {contract.scope}")
    _status_line(f"Allowed capability: {contract.allowed_capability}")
    _status_line(f"Explicitly disallowed: {contract.explicitly_disallowed}")
    _status_line("")
    _status_line(NON_EXECUTION_STATEMENT)
    _status_line("")
    _status_line("--- Safety tags ---")
    for tag in _safety_tags():
        _status_line(tag)
    return 0


def _main() -> int:
    parser = ArgumentParser(
        description="Paperclip PAPER Entry Recommendation Gate (CP12, recommendation-only)"
    )
    parser.add_argument("--fixture", action="store_true", help="Generate fixture evidence")
    parser.add_argument("--state-root", help="External isolated root for fixture artifacts")
    parser.add_argument("--json", action="store_true", help="Output JSON")
    parser.add_argument(
        "--mode", type=str, default="RECOMMENDATION_ONLY",
        choices=["DISABLED", "RECOMMENDATION_ONLY"],
        help="Recommendation mode (default: RECOMMENDATION_ONLY)",
    )
    parser.add_argument("--missing-cp11-decision", action="store_true", help="Simulate missing CP11 decision")
    parser.add_argument("--missing-cp11-contract", action="store_true", help="Simulate missing CP11 contract")
    parser.add_argument("--missing-cp11-safety-contract", action="store_true", help="Simulate missing CP11 safety contract")
    parser.add_argument("--cp11-not-approved", action="store_true", help="Simulate CP11 not approved")
    parser.add_argument("--cp11-safety-blocked", action="store_true", help="Simulate CP11 safety blocked")
    parser.add_argument("--missing-final30", action="store_true", help="Simulate missing Final30")
    parser.add_argument("--symbol-not-final30", action="store_true", help="Simulate symbol not in Final30")
    parser.add_argument("--missing-fact-packet", action="store_true", help="Simulate missing fact packet")
    parser.add_argument("--fact-hash-mismatch", action="store_true", help="Simulate fact hash mismatch")
    parser.add_argument("--missing-session", action="store_true", help="Simulate missing session")
    parser.add_argument("--missing-signed-verdict", action="store_true", help="Simulate missing signed verdict")
    parser.add_argument("--invalid-signed-verdict", action="store_true", help="Simulate invalid signed verdict")
    parser.add_argument("--inject-authority-leak", action="store_true", help="Simulate authority leak")
    parser.add_argument("--inject-order-execution", action="store_true", help="Simulate order execution injection")
    parser.add_argument("--inject-broker-path", action="store_true", help="Simulate broker path injection")
    parser.add_argument("--inject-runtime-config-mutation", action="store_true", help="Simulate runtime config mutation injection")
    parser.add_argument("--inject-session-wiring", action="store_true", help="Simulate session wiring injection")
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
        purpose="CP12 entry-recommendation fixture artifacts",
    ):
        return _main()


if __name__ == "__main__":
    sys.exit(main())
