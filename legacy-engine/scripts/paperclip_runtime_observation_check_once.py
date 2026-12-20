from __future__ import annotations

import json
import sys
from argparse import ArgumentParser, Namespace
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.fixture_state import fixture_cli_state_context
from app.paperclip_runtime_observation import (
    observe_runtime_candidate,
    build_evaluation_event_from_observation,
    build_governance_from_evaluation_events,
    PaperclipRuntimeObservationSettings,
    RuntimeObservationInput,
    RuntimeObservationDecision,
    ObservationMode,
    CP9_OBSERVATION_VERSION,
    OBSERVATION_STATUS_DISABLED_NOOP,
    OBSERVATION_STATUS_OBSERVED,
    OBSERVATION_STATUS_OBSERVED_WITH_WARNINGS,
    OBSERVATION_STATUS_SAFETY_VIOLATION,
    OBSERVATION_STATUS_INVALID,
)
from app.paperclip_runtime_observation_store import (
    write_runtime_observation,
    sanitize_observation_artifact,
)
from app.paperclip_shadow_evaluation import (
    normalize_shadow_event,
    ShadowEvaluationEvent,
    ShadowEvaluationMetrics,
)
from app.paperclip_promotion_governance import (
    evaluate_promotion_readiness,
    DEFAULT_MIN_REQUIRED_EVENTS,
)
from app.paperclip_fact_packet import build_fixture_fact_packet, compute_fact_hash
from app.paperclip_shadow_council import create_shadow_votes
from app.paperclip_shadow_verdict import aggregate_verdict
from app.paperclip_signature import FixtureHmacSigner
from app.paperclip_nonce_ledger import NonceLedger
from app.paperclip_verdict_protocol import build_signed_verdict
from app.paperclip_entry_verdict import build_entry_verdict_from_shadow, build_fixture_candidate, ENTRY_ACTION_SCOPE


def _build_fixture_context(*, seed: str = "cp9-obs") -> dict:
    fp = build_fixture_fact_packet(seed)
    fp["allowed_action_scope"] = list(ENTRY_ACTION_SCOPE)
    fp["fact_hash"] = compute_fact_hash(fp)
    votes = create_shadow_votes(fp)
    verdict = aggregate_verdict(fp, votes)
    verdict["action"] = "ENTER_SHADOW"
    verdict["action_effect"] = "NONE"
    cand = build_fixture_candidate()
    cand["fact_id"] = fp["fact_id"]
    cand["fact_hash"] = fp["fact_hash"]
    cand["run_id"] = fp["run_id"]
    cand["session_id"] = fp["session_id"]
    cand["cycle_id"] = fp["cycle_id"]
    cand["final30_lock_id"] = fp["final30_lock_id"]
    entry = build_entry_verdict_from_shadow(verdict, cand)
    for f in ("candidate_id", "symbol", "strategy_id", "direction", "entry_price_reference", "quantity", "stop_loss", "target"):
        verdict[f] = entry.get(f)
    verdict["action_effect"] = "ALLOW_PAPER_ENTRY"
    verdict["action_scope"] = list(ENTRY_ACTION_SCOPE)
    signer = FixtureHmacSigner()
    ledger = NonceLedger()
    signed = build_signed_verdict(verdict, fp, signer=signer, ledger=ledger)

    ctx = {
        "candidate_record": {
            "candidate_id": cand.get("candidate_id"),
            "symbol": cand.get("symbol"),
            "strategy": cand.get("strategy_id"),
            "direction": cand.get("direction"),
            "entry_price": cand.get("entry_price_reference"),
            "quantity": cand.get("quantity"),
            "stop_loss": cand.get("stop_loss"),
            "target": cand.get("target"),
        },
        "run_id": fp.get("run_id"), "session_id": fp.get("session_id"),
        "cycle_id": fp.get("cycle_id"), "fact_id": fp.get("fact_id"),
        "fact_hash": fp.get("fact_hash"), "final30_lock_id": fp.get("final30_lock_id"),
        "final30_symbols": fp.get("final30_symbols"),
        "verdict_envelope": signed, "fact_packet": fp,
        "nonce_ledger_path": str(ledger._ledger_path),
        "trading_mode": "PAPER", "LIVE_NOT_ALLOWED": True,
        "live_order_enabled": False, "allow_live_trading": False,
        "real_broker_order_path_called": False, "credentials_printed": False,
    }
    return cand, ctx, signed, verdict


def _build_fixture_observation(
    *,
    seed: str = "cp9-obs",
    mode: str = "SHADOW_OBSERVE",
    missing_shadow: bool = False,
    inject_safety_violation: bool = False,
    inject_execution_leak: bool = False,
) -> tuple[RuntimeObservationDecision, RuntimeObservationInput | None, dict | None]:
    cand, ctx, signed, verdict = _build_fixture_context(seed=seed)

    shadow_decision = {
        "mode": "SHADOW_VALIDATE",
        "enabled": True,
        "status": "SHADOW_VALIDATE_PASS",
        "would_block": False,
        "allowed_to_continue": True,
        "runtime_authority_enabled": False,
        "production_required_enabled": False,
        "blocking_enabled": False,
        "required_mode_enabled": False,
        "paperclip_can_execute_orders": False,
        "paperclip_can_execute_exits": False,
        "paperclip_can_execute_halts": False,
    }

    if missing_shadow:
        shadow_decision = None

    if inject_safety_violation:
        ctx["runtime_authority_enabled"] = True
        ctx["production_required_enabled"] = True
        ctx["blocking_enabled"] = True
        ctx["required_mode_enabled"] = True

    if inject_execution_leak:
        ctx["broker_path_reached"] = True
        ctx["order_executed"] = True

    settings = PaperclipRuntimeObservationSettings(
        enabled=(mode == "SHADOW_OBSERVE"),
        mode=mode,
        write_artifacts=True,
    )

    obs_input = RuntimeObservationInput.from_dict({
        "candidate_record": cand,
        "run_id": ctx.get("run_id"),
        "session_id": ctx.get("session_id"),
        "cycle_id": ctx.get("cycle_id"),
        "fact_packet": ctx.get("fact_packet"),
        "shadow_wiring_decision": shadow_decision,
        "broker_path_reached": bool(ctx.get("broker_path_reached")),
        "order_executed": bool(ctx.get("order_executed")),
        "exit_executed": bool(ctx.get("exit_executed")),
        "halt_executed": bool(ctx.get("halt_executed")),
    })

    dec = observe_runtime_candidate(
        candidate=cand,
        context=ctx,
        settings=settings,
        shadow_decision=shadow_decision,
    )

    return dec, obs_input, shadow_decision


def _status_line(text: str) -> None:
    print(text)


def _run(args: Namespace) -> int:
    mode = args.mode.upper()

    dec, obs_input, shadow_decision = _build_fixture_observation(
        seed=args.seed,
        mode=mode,
        missing_shadow=args.missing_shadow,
        inject_safety_violation=args.inject_safety_violation,
        inject_execution_leak=args.inject_execution_leak,
    )

    evaluation_event = None
    if obs_input:
        evaluation_event = build_evaluation_event_from_observation(obs_input, dec)

    evaluation_events: list[ShadowEvaluationEvent] = []
    if evaluation_event is not None:
        evaluation_events.append(evaluation_event)

    governance = build_governance_from_evaluation_events(
        evaluation_events,
        min_required_events=args.min_events,
    )

    if args.fixture:
        try:
            write_runtime_observation(dec, obs_input, evaluation_events, governance)
        except Exception as exc:
            _status_line(f"WARNING: artifact write failed: {exc}")

    if args.json:
        output: dict = {
            "version": CP9_OBSERVATION_VERSION,
            "mode": dec.mode,
            "enabled": dec.enabled,
            "status": dec.status,
            "allowed_to_continue": dec.allowed_to_continue,
            "would_block_if_enforced": dec.would_block_if_enforced,
            "should_generate_evaluation_event": dec.should_generate_evaluation_event,
            "should_write_artifact": dec.should_write_artifact,
            "candidate_id": dec.candidate_id,
            "symbol": dec.symbol,
            "strategy_id": dec.strategy_id,
            "reason_codes": list(dec.reason_codes),
            "warnings": list(dec.warnings),
            "blockers": list(dec.blockers),
            "runtime_authority_enabled": False,
            "production_required_enabled": False,
            "blocking_enabled": False,
            "enforcement_enabled": False,
            "automatic_promotion_enabled": False,
            "paperclip_can_execute_orders": False,
            "paperclip_can_execute_exits": False,
            "paperclip_can_execute_halts": False,
            "required_mode_enabled": False,
            "order_execution_changed": False,
            "exit_execution_changed": False,
            "halt_execution_changed": False,
            "evaluation_event_available": evaluation_event is not None,
            "governance": governance.to_dict() if governance else None,
        }
        if evaluation_events:
            output["evaluation_events"] = [
                e.to_dict() if hasattr(e, "to_dict") else dict(e)
                for e in evaluation_events
            ]
        print(json.dumps(sanitize_observation_artifact(output), indent=2, ensure_ascii=False, default=str))
        return 0

    _status_line(f"Paperclip Runtime Observation — CP9")
    _status_line(f"Version: {CP9_OBSERVATION_VERSION}")
    _status_line(f"Mode: {dec.mode}")
    _status_line(f"Status: {dec.status}")
    _status_line(f"Allowed to continue: {dec.allowed_to_continue}")
    _status_line(f"Would block if enforced: {dec.would_block_if_enforced}")
    _status_line(f"Generate evaluation event: {dec.should_generate_evaluation_event}")
    _status_line(f"Write artifact: {dec.should_write_artifact}")
    _status_line(f"Candidate ID: {dec.candidate_id}")
    _status_line(f"Symbol: {dec.symbol}")
    _status_line(f"Strategy: {dec.strategy_id}")
    _status_line(f"Reason codes: {dec.reason_codes}")
    _status_line(f"Warnings: {dec.warnings}")
    _status_line(f"Blockers: {dec.blockers}")
    _status_line("")

    if evaluation_event is not None:
        _status_line("--- Evaluation Event ---")
        _status_line(f"Event ID: {evaluation_event.event_id}")
        _status_line(f"Valid: {evaluation_event.is_valid}")
        _status_line(f"Severe violation: {evaluation_event.severe_violation}")
        _status_line(f"Event status: {evaluation_event.event_status}")

    _status_line("")
    _status_line("--- Governance ---")
    if governance:
        _status_line(f"Eligible: {governance.eligible}")
        _status_line(f"Status: {governance.status}")
        _status_line(f"Confidence score: {governance.confidence_score:.1f}%")
        _status_line(f"Observed events: {governance.observed_events}")
        _status_line(f"Blockers: {governance.blockers}")
    else:
        _status_line("No governance decision available")

    _status_line("")
    _status_line("--- Safety summary ---")
    _status_line("CP9_SHADOW_RUNTIME_OBSERVATION")
    _status_line("OBSERVATION_ONLY")
    _status_line("NO_RUNTIME_AUTHORITY")
    _status_line("NO_REQUIRED_MODE")
    _status_line("NO_BLOCKING")
    _status_line("NO_ORDER_EXECUTION")
    _status_line("NO_EXIT_EXECUTION")
    _status_line("NO_HALT_EXECUTION")
    _status_line("NO_DHAN_CALLS")
    _status_line("NO_PAPERCLIP_DB_MUTATION")
    _status_line("NO_AUTOMATIC_PROMOTION")
    _status_line("LEGACY_41_IGNORED_FOR_AUTHORITY")
    return 0


def _main() -> int:
    parser = ArgumentParser(description="Paperclip Runtime Observation (CP9, observation-only)")
    parser.add_argument("--fixture", action="store_true", help="Generate fixture observation")
    parser.add_argument("--state-root", help="External isolated root for fixture artifacts")
    parser.add_argument("--json", action="store_true", help="Output JSON")
    parser.add_argument("--seed", type=str, default="cp9-obs", help="Seed for fixture generation")
    parser.add_argument("--mode", type=str, default="SHADOW_OBSERVE", choices=["DISABLED", "SHADOW_OBSERVE"],
                        help="Observation mode (default: SHADOW_OBSERVE)")
    parser.add_argument("--min-events", type=int, default=DEFAULT_MIN_REQUIRED_EVENTS,
                        help="Minimum events required for promotion consideration")
    parser.add_argument("--missing-shadow", action="store_true", help="Omit shadow decision from observation")
    parser.add_argument("--inject-safety-violation", action="store_true",
                        help="Inject safety violation flags into context")
    parser.add_argument("--inject-execution-leak", action="store_true",
                        help="Inject broker/order execution flags into context")
    parser.add_argument("--low-sample", action="store_true", help="Use low minimum events (5)")
    parser.add_argument("--low-sample-evaluation", action="store_true", help="Use low-sample evaluation threshold")
    args = parser.parse_args()

    if args.low_sample or args.low_sample_evaluation:
        args.min_events = 5

    try:
        return _run(args)
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


def main() -> int:
    with fixture_cli_state_context(
        sys.argv[1:],
        purpose="CP9 runtime-observation fixture artifacts",
    ):
        return _main()


if __name__ == "__main__":
    sys.exit(main())
