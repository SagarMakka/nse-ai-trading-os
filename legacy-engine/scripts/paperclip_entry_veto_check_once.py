from __future__ import annotations

import json
import sys
from argparse import ArgumentParser, Namespace
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.fixture_state import fixture_cli_state_context
from app.paperclip_entry_veto_gate import (
    PaperclipEntryVetoSettings,
    PaperclipEntryVetoEvidence,
    PaperclipEntryVeto,
    EntryVetoMode,
    EntryVetoStatus,
    run_entry_veto,
    CP13_ENTRY_VETO_VERSION,
)
from app.paperclip_entry_veto_contract import (
    build_veto_contract,
    NON_EXECUTION_STATEMENT,
)
from app.paperclip_entry_veto_store import (
    write_veto,
    write_veto_contract,
    write_veto_package,
    sanitize_veto_artifact,
)


DEFAULT_CP12_RECOMMENDATION = {
    "recommendation_id": "fixture-cp12-rec-001",
    "status": "RECOMMENDATION_READY_FOR_PYTHON_VETO",
    "python_veto_required": True,
    "can_execute_order": False,
    "can_submit_to_broker": False,
    "can_mutate_runtime": False,
    "can_wire_session_loop": False,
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
    "mode": "RECOMMENDATION_ONLY",
}

DEFAULT_CP12_CONTRACT = {
    "contract_id": "fixture-cp12-contract-001",
    "scope": "PAPER_ENTRY_RECOMMENDATION_ONLY",
}

DEFAULT_CP12_PACKAGE = {
    "recommendation": DEFAULT_CP12_RECOMMENDATION,
    "contract": DEFAULT_CP12_CONTRACT,
}


def _build_fixture_evidence(
    *,
    missing_cp12_recommendation: bool = False,
    missing_cp12_contract: bool = False,
    missing_cp12_package: bool = False,
    cp12_not_ready: bool = False,
    cp12_missing_python_veto: bool = False,
    cp12_safety_blocked: bool = False,
    cp12_unsafe_flags: list[str] | None = None,
    missing_final30: bool = False,
    symbol_not_final30: bool = False,
    final30_hash_mismatch: bool = False,
    missing_fact_packet: bool = False,
    fact_hash_mismatch: bool = False,
    missing_session: bool = False,
    missing_signed_verdict: bool = False,
    signed_verdict_mismatch: bool = False,
    invalid_market: bool = False,
    invalid_timeframe: bool = False,
    invalid_product_scope: bool = False,
    invalid_side: bool = False,
    force_python_reject: bool = False,
    inject_authority_leak: bool = False,
    inject_order_execution: bool = False,
    inject_broker_payload: bool = False,
    inject_broker_path: bool = False,
    inject_runtime_config_mutation: bool = False,
    inject_session_wiring: bool = False,
    inject_exit_authority: bool = False,
    inject_halt_authority: bool = False,
) -> PaperclipEntryVetoEvidence:
    default_symbols = ["RELIANCE", "TCS", "HDFCBANK"]
    default_hash = "abc123def456"
    default_session = "session-test-001"
    default_verdict_id = "verdict-test-001"
    default_verdict_hash = "verdict-hash-001"

    if missing_cp12_recommendation:
        return PaperclipEntryVetoEvidence.from_fixture(
            cp12_status="NO_REPORT", cp12_recommendation_ready=False,
            missing_required_evidence=["cp12_recommendation"],
            cp12_recommendation=None, cp12_contract=None, cp12_package=None,
        )
    if missing_cp12_contract:
        rec = dict(DEFAULT_CP12_RECOMMENDATION)
        pkg = dict(DEFAULT_CP12_PACKAGE)
        return PaperclipEntryVetoEvidence.from_fixture(
            cp12_status="RECOMMENDATION_READY_FOR_PYTHON_VETO",
            cp12_recommendation_ready=True,
            cp12_recommendation=rec,
            cp12_contract=None,
            cp12_package=pkg,
            missing_required_evidence=["cp12_contract"],
        )
    if missing_cp12_package:
        rec = dict(DEFAULT_CP12_RECOMMENDATION)
        con = dict(DEFAULT_CP12_CONTRACT)
        return PaperclipEntryVetoEvidence.from_fixture(
            cp12_status="RECOMMENDATION_READY_FOR_PYTHON_VETO",
            cp12_recommendation_ready=True,
            cp12_recommendation=rec,
            cp12_contract=con,
            cp12_package=None,
            missing_required_evidence=["cp12_package"],
        )
    if cp12_not_ready:
        rec = dict(DEFAULT_CP12_RECOMMENDATION)
        rec["status"] = "RECOMMENDATION_READY_FOR_PYTHON_VETO"
        rec["python_veto_required"] = False
        con = dict(DEFAULT_CP12_CONTRACT)
        pkg = {"recommendation": rec, "contract": con}
        return PaperclipEntryVetoEvidence.from_fixture(
            cp12_status="RECOMMENDATION_READY_FOR_PYTHON_VETO",
            cp12_recommendation_ready=False,
            cp12_recommendation=rec,
            cp12_contract=con,
            cp12_package=pkg,
        )
    if cp12_missing_python_veto:
        rec = dict(DEFAULT_CP12_RECOMMENDATION)
        rec["python_veto_required"] = False
        con = dict(DEFAULT_CP12_CONTRACT)
        pkg = {"recommendation": rec, "contract": con}
        return PaperclipEntryVetoEvidence.from_fixture(
            cp12_status="RECOMMENDATION_READY_FOR_PYTHON_VETO",
            cp12_recommendation_ready=True,
            cp12_recommendation=rec,
            cp12_contract=con,
            cp12_package=pkg,
        )
    if cp12_safety_blocked:
        return PaperclipEntryVetoEvidence.from_fixture(
            cp12_status="BLOCKED_BY_SAFETY",
            cp12_recommendation_ready=False,
        )
    if cp12_unsafe_flags:
        rec = dict(DEFAULT_CP12_RECOMMENDATION)
        con = dict(DEFAULT_CP12_CONTRACT)
        pkg = {"recommendation": rec, "contract": con}
        return PaperclipEntryVetoEvidence.from_fixture(
            cp12_status="RECOMMENDATION_READY_FOR_PYTHON_VETO",
            cp12_recommendation_ready=True,
            cp12_recommendation=rec,
            cp12_contract=con,
            cp12_package=pkg,
            unsafe_flags=cp12_unsafe_flags,
        )
    if missing_final30:
        return PaperclipEntryVetoEvidence.from_fixture(
            final30_symbols=[], target_symbol="",
        )
    if symbol_not_final30:
        return PaperclipEntryVetoEvidence.from_fixture(
            final30_symbols=["TCS", "HDFCBANK"],
            target_symbol="RELIANCE",
        )
    if final30_hash_mismatch:
        rec = dict(DEFAULT_CP12_RECOMMENDATION)
        rec["final30_hash"] = "mismatch-hash-input"
        con = dict(DEFAULT_CP12_CONTRACT)
        return PaperclipEntryVetoEvidence.from_fixture(
            cp12_recommendation=rec,
            cp12_contract=con,
            cp12_package={"recommendation": rec, "contract": con},
        )
    if missing_fact_packet:
        return PaperclipEntryVetoEvidence.from_fixture(
            fact_packet_hash="",
        )
    if fact_hash_mismatch:
        return PaperclipEntryVetoEvidence.from_fixture(
            fact_packet_hash="mismatch-hash-input",
        )
    if missing_session:
        return PaperclipEntryVetoEvidence.from_fixture(
            session_id="",
        )
    if missing_signed_verdict:
        return PaperclipEntryVetoEvidence.from_fixture(
            signed_verdict_id="", signed_verdict_hash="",
        )
    if signed_verdict_mismatch:
        return PaperclipEntryVetoEvidence.from_fixture(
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
            rec = dict(DEFAULT_CP12_RECOMMENDATION)
            rec[field_name] = "INVALID"
            con = dict(DEFAULT_CP12_CONTRACT)
            return PaperclipEntryVetoEvidence.from_fixture(
                cp12_recommendation=rec,
                cp12_contract=con,
                cp12_package={"recommendation": rec, "contract": con},
            )
    if inject_authority_leak:
        return PaperclipEntryVetoEvidence.from_fixture(
            unsafe_flags=["cp12_unsafe_flag:runtime_authority_enabled"],
            dangerous_flags=["runtime_authority_enabled"],
        )
    if inject_order_execution:
        rec = dict(DEFAULT_CP12_RECOMMENDATION)
        rec["can_execute_order"] = True
        con = dict(DEFAULT_CP12_CONTRACT)
        pkg = {"recommendation": rec, "contract": con}
        return PaperclipEntryVetoEvidence.from_fixture(
            cp12_status="RECOMMENDATION_READY_FOR_PYTHON_VETO",
            cp12_recommendation=rec,
            cp12_contract=con,
            cp12_package=pkg,
        )
    if inject_broker_payload:
        rec = dict(DEFAULT_CP12_RECOMMENDATION)
        con = dict(DEFAULT_CP12_CONTRACT)
        pkg = {"recommendation": rec, "contract": con}
        return PaperclipEntryVetoEvidence.from_fixture(
            cp12_status="RECOMMENDATION_READY_FOR_PYTHON_VETO",
            cp12_recommendation_ready=True,
            cp12_recommendation=rec,
            cp12_contract=con,
            cp12_package=pkg,
            unsafe_flags=["cp12_unsafe_flag:broker_payload_created"],
            dangerous_flags=["broker_payload_created"],
        )
    if inject_broker_path:
        rec = dict(DEFAULT_CP12_RECOMMENDATION)
        con = dict(DEFAULT_CP12_CONTRACT)
        pkg = {"recommendation": rec, "contract": con}
        return PaperclipEntryVetoEvidence.from_fixture(
            cp12_status="RECOMMENDATION_READY_FOR_PYTHON_VETO",
            cp12_recommendation_ready=True,
            cp12_recommendation=rec,
            cp12_contract=con,
            cp12_package=pkg,
            unsafe_flags=["cp12_unsafe_flag:broker_path_modified"],
            dangerous_flags=["broker_path_modified"],
        )
    if inject_runtime_config_mutation:
        rec = dict(DEFAULT_CP12_RECOMMENDATION)
        con = dict(DEFAULT_CP12_CONTRACT)
        pkg = {"recommendation": rec, "contract": con}
        return PaperclipEntryVetoEvidence.from_fixture(
            cp12_status="RECOMMENDATION_READY_FOR_PYTHON_VETO",
            cp12_recommendation_ready=True,
            cp12_recommendation=rec,
            cp12_contract=con,
            cp12_package=pkg,
            unsafe_flags=["cp12_unsafe_flag:runtime_config_mutated"],
            dangerous_flags=["runtime_config_mutated"],
        )
    if inject_session_wiring:
        rec = dict(DEFAULT_CP12_RECOMMENDATION)
        con = dict(DEFAULT_CP12_CONTRACT)
        pkg = {"recommendation": rec, "contract": con}
        return PaperclipEntryVetoEvidence.from_fixture(
            cp12_status="RECOMMENDATION_READY_FOR_PYTHON_VETO",
            cp12_recommendation_ready=True,
            cp12_recommendation=rec,
            cp12_contract=con,
            cp12_package=pkg,
            unsafe_flags=["cp12_unsafe_flag:session_loop_wired"],
            dangerous_flags=["session_loop_wired"],
        )
    if inject_exit_authority:
        rec = dict(DEFAULT_CP12_RECOMMENDATION)
        con = dict(DEFAULT_CP12_CONTRACT)
        pkg = {"recommendation": rec, "contract": con}
        return PaperclipEntryVetoEvidence.from_fixture(
            cp12_status="RECOMMENDATION_READY_FOR_PYTHON_VETO",
            cp12_recommendation_ready=True,
            cp12_recommendation=rec,
            cp12_contract=con,
            cp12_package=pkg,
            unsafe_flags=["cp12_unsafe_flag:exit_authority_enabled"],
            dangerous_flags=["exit_authority_enabled"],
        )
    if inject_halt_authority:
        rec = dict(DEFAULT_CP12_RECOMMENDATION)
        con = dict(DEFAULT_CP12_CONTRACT)
        pkg = {"recommendation": rec, "contract": con}
        return PaperclipEntryVetoEvidence.from_fixture(
            cp12_status="RECOMMENDATION_READY_FOR_PYTHON_VETO",
            cp12_recommendation_ready=True,
            cp12_recommendation=rec,
            cp12_contract=con,
            cp12_package=pkg,
            unsafe_flags=["cp12_unsafe_flag:halt_authority_enabled"],
            dangerous_flags=["halt_authority_enabled"],
        )

    rec = dict(DEFAULT_CP12_RECOMMENDATION)
    con = dict(DEFAULT_CP12_CONTRACT)
    pkg = {"recommendation": rec, "contract": con}
    return PaperclipEntryVetoEvidence.from_fixture(
        cp12_recommendation=rec,
        cp12_contract=con,
        cp12_package=pkg,
    )


def _status_line(text: str) -> None:
    print(text)


def _safety_tags() -> list[str]:
    return [
        "CP13_PYTHON_ENTRY_VETO_GATE",
        "VETO_ONLY",
        "PYTHON_VETO_ARTIFACT_ONLY",
        "ACCEPT_FOR_CP14_DRY_RUN_ENVELOPE_ONLY",
        "NO_ORDER_EXECUTION",
        "NO_PAPER_ORDER_EXECUTION",
        "NO_LIVE_ORDER_EXECUTION",
        "NO_BROKER_PAYLOAD",
        "NO_BROKER_CALL",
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
        "CP12_RECOMMENDATION_BOUND",
        "FINAL30_BOUND",
        "FACT_PACKET_BOUND",
        "SIGNED_VERDICT_BOUND",
        "LEGACY_41_IGNORED_FOR_AUTHORITY",
    ]


def _run(args: Namespace) -> int:
    mode = args.mode.upper()
    settings = PaperclipEntryVetoSettings(
        enabled=(mode == EntryVetoMode.VETO_ONLY.value),
        mode=mode,
    )

    fixture_kwargs: dict = {}
    if args.missing_cp12_recommendation:
        fixture_kwargs["missing_cp12_recommendation"] = True
    if args.missing_cp12_contract:
        fixture_kwargs["missing_cp12_contract"] = True
    if args.missing_cp12_package:
        fixture_kwargs["missing_cp12_package"] = True
    if args.cp12_not_ready:
        fixture_kwargs["cp12_not_ready"] = True
    if args.cp12_missing_python_veto:
        fixture_kwargs["cp12_missing_python_veto"] = True
    if args.cp12_safety_blocked:
        fixture_kwargs["cp12_safety_blocked"] = True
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
    if args.force_python_reject:
        fixture_kwargs["force_python_reject"] = True
    if args.inject_authority_leak:
        fixture_kwargs["inject_authority_leak"] = True
    if args.inject_order_execution:
        fixture_kwargs["inject_order_execution"] = True
    if args.inject_broker_payload:
        fixture_kwargs["inject_broker_payload"] = True
    if args.inject_broker_path:
        fixture_kwargs["inject_broker_path"] = True
    if args.inject_runtime_config_mutation:
        fixture_kwargs["inject_runtime_config_mutation"] = True
    if args.inject_session_wiring:
        fixture_kwargs["inject_session_wiring"] = True
    if args.inject_exit_authority:
        fixture_kwargs["inject_exit_authority"] = True
    if args.inject_halt_authority:
        fixture_kwargs["inject_halt_authority"] = True

    evidence = _build_fixture_evidence(**fixture_kwargs)
    force_reject = args.force_python_reject

    veto = run_entry_veto(
        evidence=evidence,
        settings=settings,
        force_reject=force_reject,
    )

    contract = build_veto_contract()

    if args.fixture:
        try:
            write_veto(veto)
            write_veto_contract(contract)
            write_veto_package(veto, contract, settings)
        except Exception as exc:
            _status_line(f"WARNING: artifact write failed: {exc}")

    if args.json:
        output = {
            "version": CP13_ENTRY_VETO_VERSION,
            "veto": sanitize_veto_artifact(veto.to_dict()),
            "contract": sanitize_veto_artifact(contract.to_dict()),
            "safety_tags": _safety_tags(),
        }
        print(json.dumps(output, indent=2, ensure_ascii=False, default=str))
        return 0

    _status_line(f"Paperclip Python Entry Veto Gate — CP13")
    _status_line(f"Version: {CP13_ENTRY_VETO_VERSION}")
    _status_line(f"Mode: {veto.mode}")
    _status_line(f"Status: {veto.status}")
    _status_line(f"Symbol: {veto.symbol}")
    _status_line(f"Side: {veto.side}")
    _status_line(f"Python veto artifact only: {veto.python_veto_artifact_only}")
    _status_line(f"Can execute order: {veto.can_execute_order}")
    _status_line(f"Can submit to broker: {veto.can_submit_to_broker}")
    _status_line(f"Can mutate runtime: {veto.can_mutate_runtime}")
    _status_line(f"Can wire session loop: {veto.can_wire_session_loop}")
    _status_line(f"Recommended next step: {veto.recommended_next_step}")
    _status_line("")
    _status_line("--- Evidence Summary ---")
    _status_line(f"Source: {evidence.source}")
    _status_line(f"CP12 status: {evidence.cp12_status}")
    _status_line(f"CP12 recommendation ready: {evidence.cp12_recommendation_ready}")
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
    _status_line(f"Veto ID: {veto.veto_id}")
    _status_line(f"Blockers: {veto.blockers}")
    _status_line(f"Warnings: {veto.warnings}")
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
        description="Paperclip Python Entry Veto Gate (CP13, veto-only)"
    )
    parser.add_argument("--fixture", action="store_true", help="Generate fixture evidence")
    parser.add_argument("--state-root", help="External isolated root for fixture artifacts")
    parser.add_argument("--json", action="store_true", help="Output JSON")
    parser.add_argument(
        "--mode", type=str, default="VETO_ONLY",
        choices=["DISABLED", "VETO_ONLY"],
        help="Veto mode (default: VETO_ONLY)",
    )
    parser.add_argument("--missing-cp12-recommendation", action="store_true", help="Simulate missing CP12 recommendation")
    parser.add_argument("--missing-cp12-contract", action="store_true", help="Simulate missing CP12 contract")
    parser.add_argument("--missing-cp12-package", action="store_true", help="Simulate missing CP12 package")
    parser.add_argument("--cp12-not-ready", action="store_true", help="Simulate CP12 not ready")
    parser.add_argument("--cp12-missing-python-veto", action="store_true", help="Simulate CP12 missing python veto marker")
    parser.add_argument("--cp12-safety-blocked", action="store_true", help="Simulate CP12 safety blocked")
    parser.add_argument("--missing-final30", action="store_true", help="Simulate missing Final30")
    parser.add_argument("--symbol-not-final30", action="store_true", help="Simulate symbol not in Final30")
    parser.add_argument("--final30-hash-mismatch", action="store_true", help="Simulate Final30 hash mismatch")
    parser.add_argument("--missing-fact-packet", action="store_true", help="Simulate missing fact packet")
    parser.add_argument("--fact-hash-mismatch", action="store_true", help="Simulate fact hash mismatch")
    parser.add_argument("--missing-session", action="store_true", help="Simulate missing session")
    parser.add_argument("--missing-signed-verdict", action="store_true", help="Simulate missing signed verdict")
    parser.add_argument("--signed-verdict-mismatch", action="store_true", help="Simulate signed verdict mismatch")
    parser.add_argument("--invalid-market", action="store_true", help="Simulate invalid market")
    parser.add_argument("--invalid-timeframe", action="store_true", help="Simulate invalid timeframe")
    parser.add_argument("--invalid-product-scope", action="store_true", help="Simulate invalid product scope")
    parser.add_argument("--invalid-side", action="store_true", help="Simulate invalid side")
    parser.add_argument("--force-python-reject", action="store_true", help="Force Python veto rejection")
    parser.add_argument("--inject-authority-leak", action="store_true", help="Simulate authority leak")
    parser.add_argument("--inject-order-execution", action="store_true", help="Simulate order execution injection")
    parser.add_argument("--inject-broker-payload", action="store_true", help="Simulate broker payload injection")
    parser.add_argument("--inject-broker-path", action="store_true", help="Simulate broker path injection")
    parser.add_argument("--inject-runtime-config-mutation", action="store_true", help="Simulate runtime config mutation injection")
    parser.add_argument("--inject-session-wiring", action="store_true", help="Simulate session wiring injection")
    parser.add_argument("--inject-exit-authority", action="store_true", help="Simulate exit authority injection")
    parser.add_argument("--inject-halt-authority", action="store_true", help="Simulate halt authority injection")
    parser.add_argument("--inject-runtime-authority", action="store_true", help="Simulate runtime authority injection")
    args = parser.parse_args()

    try:
        return _run(args)
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


def main() -> int:
    with fixture_cli_state_context(
        sys.argv[1:],
        purpose="CP13 entry-veto fixture artifacts",
    ):
        return _main()


if __name__ == "__main__":
    sys.exit(main())
