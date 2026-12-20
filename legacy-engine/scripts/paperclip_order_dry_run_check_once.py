from __future__ import annotations

import json
import sys
from argparse import ArgumentParser, Namespace
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.fixture_state import fixture_cli_state_context
from app.paperclip_order_dry_run_envelope import (
    PaperclipOrderDryRunSettings,
    PaperclipOrderDryRunEvidence,
    PaperclipOrderDryRunEnvelope,
    OrderDryRunMode,
    OrderDryRunStatus,
    run_dry_run_envelope,
    CP14_ORDER_DRY_RUN_VERSION,
)
from app.paperclip_order_dry_run_contract import (
    build_dry_run_contract,
    NON_EXECUTION_STATEMENT,
)
from app.paperclip_order_dry_run_store import (
    write_dry_run_envelope,
    write_dry_run_contract,
    write_dry_run_package,
    sanitize_dry_run_artifact,
)


DEFAULT_CP13_VETO = {
    "veto_id": "cp13-veto-test-001",
    "status": "ACCEPTED_FOR_CP14_DRY_RUN_ENVELOPE_ONLY",
    "python_veto_artifact_only": True,
    "can_execute_order": False,
    "can_submit_to_broker": False,
    "can_mutate_runtime": False,
    "can_wire_session_loop": False,
    "cp12_recommendation_id": "cp12-rec-test-001",
    "symbol": "RELIANCE",
    "side": "BUY",
    "market": "NSE_EQUITY",
    "timeframe": "5m",
    "product_scope": "INTRADAY_PAPER_ONLY",
    "final30_hash": "abc123def456",
    "fact_packet_hash": "abc123def456",
    "session_id": "session-test-001",
    "signed_verdict_id": "verdict-test-001",
    "signed_verdict_hash": "verdict-hash-001",
    "broker_payload_created": False,
    "broker_payload_allowed": False,
    "broker_payload_submittable": False,
    "order_ticket_created": False,
    "order_ticket_allowed": False,
    "order_ticket_submittable": False,
    "paper_broker_called": False,
    "broker_payload_schema_present": False,
    "broker_route_present": False,
    "broker_method_present": False,
    "executable_quantity_present": False,
    "executable_price_present": False,
    "order_type_present": False,
}

DEFAULT_CP13_CONTRACT = {
    "contract_id": "cp13-contract-test-001",
    "scope": "PYTHON_ENTRY_VETO_ONLY",
}

DEFAULT_CP13_PACKAGE = {
    "veto": DEFAULT_CP13_VETO,
    "contract": DEFAULT_CP13_CONTRACT,
}


def _build_fixture_evidence(
    *,
    missing_cp13_veto: bool = False,
    missing_cp13_contract: bool = False,
    missing_cp13_package: bool = False,
    cp13_not_accepted: bool = False,
    cp13_rejected: bool = False,
    cp13_safety_blocked: bool = False,
    missing_cp12_binding: bool = False,
    missing_final30: bool = False,
    symbol_not_final30: bool = False,
    final30_hash_mismatch: bool = False,
    missing_fact_packet: bool = False,
    fact_hash_mismatch: bool = False,
    missing_session: bool = False,
    session_mismatch: bool = False,
    missing_signed_verdict: bool = False,
    signed_verdict_mismatch: bool = False,
    invalid_market: bool = False,
    invalid_timeframe: bool = False,
    invalid_product_scope: bool = False,
    invalid_side: bool = False,
    inject_authority_leak: bool = False,
    inject_order_execution: bool = False,
    inject_broker_payload: bool = False,
    inject_order_ticket: bool = False,
    inject_broker_path: bool = False,
    inject_paper_broker_call: bool = False,
    inject_runtime_config_mutation: bool = False,
    inject_session_wiring: bool = False,
    inject_exit_authority: bool = False,
    inject_halt_authority: bool = False,
    inject_executable_quantity: bool = False,
    inject_executable_price: bool = False,
    inject_order_type: bool = False,
) -> PaperclipOrderDryRunEvidence:
    default_symbols = ["RELIANCE", "TCS", "HDFCBANK"]
    default_hash = "abc123def456"
    default_session = "session-test-001"
    default_verdict_id = "verdict-test-001"
    default_verdict_hash = "verdict-hash-001"

    if missing_cp13_veto:
        return PaperclipOrderDryRunEvidence.from_fixture(
            cp13_status="NO_REPORT", cp13_accepted=False,
            missing_required_evidence=["cp13_veto"],
            cp13_veto=None, cp13_contract=None, cp13_package=None,
        )
    if missing_cp13_contract:
        veto = dict(DEFAULT_CP13_VETO)
        pkg = dict(DEFAULT_CP13_PACKAGE)
        return PaperclipOrderDryRunEvidence.from_fixture(
            cp13_status="ACCEPTED_FOR_CP14_DRY_RUN_ENVELOPE_ONLY",
            cp13_accepted=True,
            cp13_veto=veto,
            cp13_contract=None,
            cp13_package=pkg,
            missing_required_evidence=["cp13_contract"],
        )
    if missing_cp13_package:
        veto = dict(DEFAULT_CP13_VETO)
        con = dict(DEFAULT_CP13_CONTRACT)
        return PaperclipOrderDryRunEvidence.from_fixture(
            cp13_status="ACCEPTED_FOR_CP14_DRY_RUN_ENVELOPE_ONLY",
            cp13_accepted=True,
            cp13_veto=veto,
            cp13_contract=con,
            cp13_package=None,
            missing_required_evidence=["cp13_package"],
        )
    if cp13_not_accepted:
        veto = dict(DEFAULT_CP13_VETO)
        veto["status"] = "REJECTED_BY_PYTHON_VETO"
        con = dict(DEFAULT_CP13_CONTRACT)
        pkg = {"veto": veto, "contract": con}
        return PaperclipOrderDryRunEvidence.from_fixture(
            cp13_status="REJECTED_BY_PYTHON_VETO",
            cp13_accepted=False,
            cp13_veto=veto,
            cp13_contract=con,
            cp13_package=pkg,
        )
    if cp13_rejected:
        veto = dict(DEFAULT_CP13_VETO)
        veto["status"] = "REJECTED_BY_PYTHON_VETO"
        con = dict(DEFAULT_CP13_CONTRACT)
        pkg = {"veto": veto, "contract": con}
        return PaperclipOrderDryRunEvidence.from_fixture(
            cp13_status="REJECTED_BY_PYTHON_VETO",
            cp13_accepted=False,
            cp13_veto=veto,
            cp13_contract=con,
            cp13_package=pkg,
        )
    if cp13_safety_blocked:
        veto = dict(DEFAULT_CP13_VETO)
        veto["status"] = "BLOCKED_BY_SAFETY"
        con = dict(DEFAULT_CP13_CONTRACT)
        pkg = {"veto": veto, "contract": con}
        return PaperclipOrderDryRunEvidence.from_fixture(
            cp13_status="BLOCKED_BY_SAFETY",
            cp13_accepted=False,
            cp13_veto=veto,
            cp13_contract=con,
            cp13_package=pkg,
        )
    if missing_cp12_binding:
        veto = dict(DEFAULT_CP13_VETO)
        veto["cp12_recommendation_id"] = ""
        con = dict(DEFAULT_CP13_CONTRACT)
        pkg = {"veto": veto, "contract": con}
        return PaperclipOrderDryRunEvidence.from_fixture(
            cp13_status="ACCEPTED_FOR_CP14_DRY_RUN_ENVELOPE_ONLY",
            cp13_accepted=True,
            cp13_veto=veto,
            cp13_contract=con,
            cp13_package=pkg,
        )
    if missing_final30:
        return PaperclipOrderDryRunEvidence.from_fixture(
            final30_symbols=[], target_symbol="",
        )
    if symbol_not_final30:
        return PaperclipOrderDryRunEvidence.from_fixture(
            final30_symbols=["TCS", "HDFCBANK"],
            target_symbol="RELIANCE",
        )
    if final30_hash_mismatch:
        veto = dict(DEFAULT_CP13_VETO)
        veto["final30_hash"] = "mismatch-hash-input"
        con = dict(DEFAULT_CP13_CONTRACT)
        return PaperclipOrderDryRunEvidence.from_fixture(
            cp13_veto=veto,
            cp13_contract=con,
            cp13_package={"veto": veto, "contract": con},
        )
    if missing_fact_packet:
        return PaperclipOrderDryRunEvidence.from_fixture(
            fact_packet_hash="",
        )
    if fact_hash_mismatch:
        return PaperclipOrderDryRunEvidence.from_fixture(
            fact_packet_hash="mismatch-hash-input",
        )
    if missing_session:
        return PaperclipOrderDryRunEvidence.from_fixture(
            session_id="",
        )
    if session_mismatch:
        return PaperclipOrderDryRunEvidence.from_fixture(
            session_id="session-mismatch",
        )
    if missing_signed_verdict:
        return PaperclipOrderDryRunEvidence.from_fixture(
            signed_verdict_id="", signed_verdict_hash="",
        )
    if signed_verdict_mismatch:
        return PaperclipOrderDryRunEvidence.from_fixture(
            verdict_validated=False,
        )
    invalid_fields = {
        "market": invalid_market,
        "timeframe": invalid_timeframe,
        "product_scope": invalid_product_scope,
        "side": invalid_side,
    }
    for field_name, enabled in invalid_fields.items():
        if enabled:
            veto = dict(DEFAULT_CP13_VETO)
            veto[field_name] = "INVALID"
            con = dict(DEFAULT_CP13_CONTRACT)
            return PaperclipOrderDryRunEvidence.from_fixture(
                cp13_veto=veto,
                cp13_contract=con,
                cp13_package={"veto": veto, "contract": con},
            )
    if inject_authority_leak:
        veto = dict(DEFAULT_CP13_VETO)
        con = dict(DEFAULT_CP13_CONTRACT)
        pkg = {"veto": veto, "contract": con}
        return PaperclipOrderDryRunEvidence.from_fixture(
            cp13_status="ACCEPTED_FOR_CP14_DRY_RUN_ENVELOPE_ONLY",
            cp13_accepted=True,
            cp13_veto=veto,
            cp13_contract=con,
            cp13_package=pkg,
            unsafe_flags=["cp13_unsafe_flag:runtime_authority_enabled"],
        )
    if inject_order_execution:
        veto = dict(DEFAULT_CP13_VETO)
        veto["can_execute_order"] = True
        con = dict(DEFAULT_CP13_CONTRACT)
        pkg = {"veto": veto, "contract": con}
        return PaperclipOrderDryRunEvidence.from_fixture(
            cp13_status="ACCEPTED_FOR_CP14_DRY_RUN_ENVELOPE_ONLY",
            cp13_accepted=True,
            cp13_veto=veto,
            cp13_contract=con,
            cp13_package=pkg,
        )
    if inject_broker_payload:
        veto = dict(DEFAULT_CP13_VETO)
        veto["broker_payload_created"] = True
        con = dict(DEFAULT_CP13_CONTRACT)
        pkg = {"veto": veto, "contract": con}
        return PaperclipOrderDryRunEvidence.from_fixture(
            cp13_status="ACCEPTED_FOR_CP14_DRY_RUN_ENVELOPE_ONLY",
            cp13_accepted=True,
            cp13_veto=veto,
            cp13_contract=con,
            cp13_package=pkg,
        )
    if inject_order_ticket:
        veto = dict(DEFAULT_CP13_VETO)
        veto["order_ticket_created"] = True
        con = dict(DEFAULT_CP13_CONTRACT)
        pkg = {"veto": veto, "contract": con}
        return PaperclipOrderDryRunEvidence.from_fixture(
            cp13_status="ACCEPTED_FOR_CP14_DRY_RUN_ENVELOPE_ONLY",
            cp13_accepted=True,
            cp13_veto=veto,
            cp13_contract=con,
            cp13_package=pkg,
        )
    if inject_broker_path:
        veto = dict(DEFAULT_CP13_VETO)
        veto["broker_path_reached"] = True
        con = dict(DEFAULT_CP13_CONTRACT)
        pkg = {"veto": veto, "contract": con}
        return PaperclipOrderDryRunEvidence.from_fixture(
            cp13_status="ACCEPTED_FOR_CP14_DRY_RUN_ENVELOPE_ONLY",
            cp13_accepted=True,
            cp13_veto=veto,
            cp13_contract=con,
            cp13_package=pkg,
        )
    if inject_paper_broker_call:
        veto = dict(DEFAULT_CP13_VETO)
        veto["paper_broker_called"] = True
        con = dict(DEFAULT_CP13_CONTRACT)
        pkg = {"veto": veto, "contract": con}
        return PaperclipOrderDryRunEvidence.from_fixture(
            cp13_status="ACCEPTED_FOR_CP14_DRY_RUN_ENVELOPE_ONLY",
            cp13_accepted=True,
            cp13_veto=veto,
            cp13_contract=con,
            cp13_package=pkg,
        )
    if inject_runtime_config_mutation:
        veto = dict(DEFAULT_CP13_VETO)
        veto["runtime_config_mutated"] = True
        con = dict(DEFAULT_CP13_CONTRACT)
        pkg = {"veto": veto, "contract": con}
        return PaperclipOrderDryRunEvidence.from_fixture(
            cp13_status="ACCEPTED_FOR_CP14_DRY_RUN_ENVELOPE_ONLY",
            cp13_accepted=True,
            cp13_veto=veto,
            cp13_contract=con,
            cp13_package=pkg,
        )
    if inject_session_wiring:
        veto = dict(DEFAULT_CP13_VETO)
        veto["session_loop_wired"] = True
        con = dict(DEFAULT_CP13_CONTRACT)
        pkg = {"veto": veto, "contract": con}
        return PaperclipOrderDryRunEvidence.from_fixture(
            cp13_status="ACCEPTED_FOR_CP14_DRY_RUN_ENVELOPE_ONLY",
            cp13_accepted=True,
            cp13_veto=veto,
            cp13_contract=con,
            cp13_package=pkg,
        )
    if inject_exit_authority:
        veto = dict(DEFAULT_CP13_VETO)
        veto["exit_authority_enabled"] = True
        con = dict(DEFAULT_CP13_CONTRACT)
        pkg = {"veto": veto, "contract": con}
        return PaperclipOrderDryRunEvidence.from_fixture(
            cp13_status="ACCEPTED_FOR_CP14_DRY_RUN_ENVELOPE_ONLY",
            cp13_accepted=True,
            cp13_veto=veto,
            cp13_contract=con,
            cp13_package=pkg,
        )
    if inject_halt_authority:
        veto = dict(DEFAULT_CP13_VETO)
        veto["halt_authority_enabled"] = True
        con = dict(DEFAULT_CP13_CONTRACT)
        pkg = {"veto": veto, "contract": con}
        return PaperclipOrderDryRunEvidence.from_fixture(
            cp13_status="ACCEPTED_FOR_CP14_DRY_RUN_ENVELOPE_ONLY",
            cp13_accepted=True,
            cp13_veto=veto,
            cp13_contract=con,
            cp13_package=pkg,
        )
    if inject_executable_quantity:
        veto = dict(DEFAULT_CP13_VETO)
        veto["executable_quantity_present"] = True
        con = dict(DEFAULT_CP13_CONTRACT)
        pkg = {"veto": veto, "contract": con}
        return PaperclipOrderDryRunEvidence.from_fixture(
            cp13_status="ACCEPTED_FOR_CP14_DRY_RUN_ENVELOPE_ONLY",
            cp13_accepted=True,
            cp13_veto=veto,
            cp13_contract=con,
            cp13_package=pkg,
        )
    if inject_executable_price:
        veto = dict(DEFAULT_CP13_VETO)
        veto["executable_price_present"] = True
        con = dict(DEFAULT_CP13_CONTRACT)
        pkg = {"veto": veto, "contract": con}
        return PaperclipOrderDryRunEvidence.from_fixture(
            cp13_status="ACCEPTED_FOR_CP14_DRY_RUN_ENVELOPE_ONLY",
            cp13_accepted=True,
            cp13_veto=veto,
            cp13_contract=con,
            cp13_package=pkg,
        )
    if inject_order_type:
        veto = dict(DEFAULT_CP13_VETO)
        veto["order_type_present"] = True
        con = dict(DEFAULT_CP13_CONTRACT)
        pkg = {"veto": veto, "contract": con}
        return PaperclipOrderDryRunEvidence.from_fixture(
            cp13_status="ACCEPTED_FOR_CP14_DRY_RUN_ENVELOPE_ONLY",
            cp13_accepted=True,
            cp13_veto=veto,
            cp13_contract=con,
            cp13_package=pkg,
        )

    veto = dict(DEFAULT_CP13_VETO)
    con = dict(DEFAULT_CP13_CONTRACT)
    pkg = {"veto": veto, "contract": con}
    return PaperclipOrderDryRunEvidence.from_fixture(
        cp13_veto=veto,
        cp13_contract=con,
        cp13_package=pkg,
    )


def _status_line(text: str) -> None:
    print(text)


def _safety_tags() -> list[str]:
    return [
        "CP14_ORDER_DRY_RUN_ENVELOPE",
        "DRY_RUN_ENVELOPE_ONLY",
        "DRY_RUN_ARTIFACT_ONLY",
        "NON_EXECUTING",
        "NON_SUBMITTABLE",
        "READY_FOR_CP15_DESIGN_ONLY",
        "NO_ORDER_EXECUTION",
        "NO_PAPER_ORDER_EXECUTION",
        "NO_LIVE_ORDER_EXECUTION",
        "NO_BROKER_PAYLOAD",
        "NO_ORDER_TICKET",
        "NO_BROKER_CALL",
        "NO_PAPER_BROKER_CALL",
        "NO_DHAN_CALLS",
        "NO_RUNTIME_AUTHORITY",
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
        "CP13_VETO_BOUND",
        "CP12_RECOMMENDATION_BOUND",
        "FINAL30_BOUND",
        "FACT_PACKET_BOUND",
        "SIGNED_VERDICT_BOUND",
        "LEGACY_41_IGNORED_FOR_AUTHORITY",
    ]


def _run(args: Namespace) -> int:
    mode = args.mode.upper()
    settings = PaperclipOrderDryRunSettings(
        enabled=(mode == OrderDryRunMode.DRY_RUN_ENVELOPE_ONLY.value),
        mode=mode,
    )

    fixture_kwargs: dict = {}
    if args.missing_cp13_veto:
        fixture_kwargs["missing_cp13_veto"] = True
    if args.missing_cp13_contract:
        fixture_kwargs["missing_cp13_contract"] = True
    if args.missing_cp13_package:
        fixture_kwargs["missing_cp13_package"] = True
    if args.cp13_not_accepted:
        fixture_kwargs["cp13_not_accepted"] = True
    if args.cp13_rejected:
        fixture_kwargs["cp13_rejected"] = True
    if args.cp13_safety_blocked:
        fixture_kwargs["cp13_safety_blocked"] = True
    if args.missing_cp12_binding:
        fixture_kwargs["missing_cp12_binding"] = True
    if args.missing_final30:
        fixture_kwargs["missing_final30"] = True
    if args.symbol_not_final30:
        fixture_kwargs["symbol_not_final30"] = True
    if args.final30_hash_mismatch:
        fixture_kwargs["final30_hash_mismatch"] = True
    if args.missing_fact_packet:
        fixture_kwargs["missing_fact_packet"] = True
    if args.fact_hash_mismatch:
        fixture_kwargs["fact_hash_mismatch"] = True
    if args.missing_session:
        fixture_kwargs["missing_session"] = True
    if args.session_mismatch:
        fixture_kwargs["session_mismatch"] = True
    if args.missing_signed_verdict:
        fixture_kwargs["missing_signed_verdict"] = True
    if args.signed_verdict_mismatch:
        fixture_kwargs["signed_verdict_mismatch"] = True
    if args.invalid_market:
        fixture_kwargs["invalid_market"] = True
    if args.invalid_timeframe:
        fixture_kwargs["invalid_timeframe"] = True
    if args.invalid_product_scope:
        fixture_kwargs["invalid_product_scope"] = True
    if args.invalid_side:
        fixture_kwargs["invalid_side"] = True
    if args.inject_authority_leak:
        fixture_kwargs["inject_authority_leak"] = True
    if args.inject_order_execution:
        fixture_kwargs["inject_order_execution"] = True
    if args.inject_broker_payload:
        fixture_kwargs["inject_broker_payload"] = True
    if args.inject_order_ticket:
        fixture_kwargs["inject_order_ticket"] = True
    if args.inject_broker_path:
        fixture_kwargs["inject_broker_path"] = True
    if args.inject_paper_broker_call:
        fixture_kwargs["inject_paper_broker_call"] = True
    if args.inject_runtime_config_mutation:
        fixture_kwargs["inject_runtime_config_mutation"] = True
    if args.inject_session_wiring:
        fixture_kwargs["inject_session_wiring"] = True
    if args.inject_exit_authority:
        fixture_kwargs["inject_exit_authority"] = True
    if args.inject_halt_authority:
        fixture_kwargs["inject_halt_authority"] = True
    if args.inject_executable_quantity:
        fixture_kwargs["inject_executable_quantity"] = True
    if args.inject_executable_price:
        fixture_kwargs["inject_executable_price"] = True
    if args.inject_order_type:
        fixture_kwargs["inject_order_type"] = True

    evidence = _build_fixture_evidence(**fixture_kwargs)

    envelope = run_dry_run_envelope(
        evidence=evidence,
        settings=settings,
    )

    contract = build_dry_run_contract()

    if args.fixture:
        try:
            write_dry_run_envelope(envelope)
            write_dry_run_contract(contract)
            write_dry_run_package(envelope, contract, settings)
        except Exception as exc:
            _status_line(f"WARNING: artifact write failed: {exc}")

    if args.json:
        output = {
            "version": CP14_ORDER_DRY_RUN_VERSION,
            "envelope": sanitize_dry_run_artifact(envelope.to_dict()),
            "contract": sanitize_dry_run_artifact(contract.to_dict()),
            "safety_tags": _safety_tags(),
        }
        print(json.dumps(output, indent=2, ensure_ascii=False, default=str))
        return 0

    _status_line(f"Paperclip PAPER Order Dry-Run Envelope — CP14")
    _status_line(f"Version: {CP14_ORDER_DRY_RUN_VERSION}")
    _status_line(f"Mode: {envelope.mode}")
    _status_line(f"Status: {envelope.status}")
    _status_line(f"Symbol: {envelope.symbol}")
    _status_line(f"Side: {envelope.side}")
    _status_line(f"Dry-run envelope only: {envelope.dry_run_envelope_only}")
    _status_line(f"Non-executing: {envelope.non_executing}")
    _status_line(f"Non-submittable: {envelope.non_submittable}")
    _status_line(f"Broker payload forbidden: {envelope.broker_payload_forbidden}")
    _status_line(f"Order ticket forbidden: {envelope.order_ticket_forbidden}")
    _status_line(f"Accepted for CP15 design only: {envelope.accepted_for_cp15_design_only}")
    _status_line(f"Can execute order: {envelope.can_execute_order}")
    _status_line(f"Can submit to broker: {envelope.can_submit_to_broker}")
    _status_line(f"Runtime config mutated: {envelope.runtime_config_mutated}")
    _status_line(f"Session loop wired: {envelope.session_loop_wired}")
    _status_line(f"Recommended next step: {envelope.recommended_next_step}")
    _status_line("")
    _status_line("--- Evidence Summary ---")
    _status_line(f"Source: {evidence.source}")
    _status_line(f"CP13 status: {evidence.cp13_status}")
    _status_line(f"CP13 accepted: {evidence.cp13_accepted}")
    _status_line(f"CP12 recommendation: {evidence.cp12_recommendation_id}")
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
    _status_line(f"Envelope ID: {envelope.envelope_id}")
    _status_line(f"CP13 veto ID: {envelope.cp13_veto_id}")
    _status_line(f"CP12 recommendation ID: {envelope.cp12_recommendation_id}")
    _status_line(f"Blockers: {envelope.blocker_codes}")
    _status_line(f"Warnings: {envelope.warnings}")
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
        description="Paperclip PAPER Order Dry-Run Envelope (CP14, dry-run-envelope-only)"
    )
    parser.add_argument("--fixture", action="store_true", help="Generate fixture evidence")
    parser.add_argument("--state-root", help="External isolated root for fixture artifacts")
    parser.add_argument("--json", action="store_true", help="Output JSON")
    parser.add_argument(
        "--mode", type=str, default="DRY_RUN_ENVELOPE_ONLY",
        choices=["DISABLED", "DRY_RUN_ENVELOPE_ONLY"],
        help="Dry-run envelope mode (default: DRY_RUN_ENVELOPE_ONLY)",
    )
    parser.add_argument("--missing-cp13-veto", action="store_true")
    parser.add_argument("--missing-cp13-contract", action="store_true")
    parser.add_argument("--missing-cp13-package", action="store_true")
    parser.add_argument("--cp13-not-accepted", action="store_true")
    parser.add_argument("--cp13-rejected", action="store_true")
    parser.add_argument("--cp13-safety-blocked", action="store_true")
    parser.add_argument("--missing-cp12-binding", action="store_true")
    parser.add_argument("--missing-final30", action="store_true")
    parser.add_argument("--symbol-not-final30", action="store_true")
    parser.add_argument("--final30-hash-mismatch", action="store_true")
    parser.add_argument("--missing-fact-packet", action="store_true")
    parser.add_argument("--fact-hash-mismatch", action="store_true")
    parser.add_argument("--missing-session", action="store_true")
    parser.add_argument("--session-mismatch", action="store_true")
    parser.add_argument("--missing-signed-verdict", action="store_true")
    parser.add_argument("--signed-verdict-mismatch", action="store_true")
    parser.add_argument("--invalid-market", action="store_true")
    parser.add_argument("--invalid-timeframe", action="store_true")
    parser.add_argument("--invalid-product-scope", action="store_true")
    parser.add_argument("--invalid-side", action="store_true")
    parser.add_argument("--inject-authority-leak", action="store_true")
    parser.add_argument("--inject-order-execution", action="store_true")
    parser.add_argument("--inject-broker-payload", action="store_true")
    parser.add_argument("--inject-order-ticket", action="store_true")
    parser.add_argument("--inject-broker-path", action="store_true")
    parser.add_argument("--inject-paper-broker-call", action="store_true")
    parser.add_argument("--inject-runtime-config-mutation", action="store_true")
    parser.add_argument("--inject-session-wiring", action="store_true")
    parser.add_argument("--inject-exit-authority", action="store_true")
    parser.add_argument("--inject-halt-authority", action="store_true")
    parser.add_argument("--inject-executable-quantity", action="store_true")
    parser.add_argument("--inject-executable-price", action="store_true")
    parser.add_argument("--inject-order-type", action="store_true")
    args = parser.parse_args()

    try:
        return _run(args)
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


def main() -> int:
    with fixture_cli_state_context(
        sys.argv[1:],
        purpose="CP14 order-dry-run fixture artifacts",
    ):
        return _main()


if __name__ == "__main__":
    sys.exit(main())
