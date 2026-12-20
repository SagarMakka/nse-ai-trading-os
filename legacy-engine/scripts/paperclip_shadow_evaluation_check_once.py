from __future__ import annotations

import json
import sys
from argparse import ArgumentParser, Namespace
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.fixture_state import fixture_cli_state_context
from app.paperclip_shadow_evaluation import (
    normalize_shadow_event,
    ShadowEvaluationEvent,
    ShadowEvaluationMetrics,
    CP8_EVALUATION_VERSION,
)
from app.paperclip_promotion_governance import (
    evaluate_promotion_readiness,
    DEFAULT_MIN_REQUIRED_EVENTS,
    GOV_STATUS_NOT_ELIGIBLE,
    GOV_STATUS_SHADOW_OBSERVATION,
    GOV_STATUS_READY_FOR_HUMAN_REVIEW,
    GOV_STATUS_READY_FOR_NEXT_CHECKPOINT,
)
from app.paperclip_shadow_evaluation_store import (
    write_shadow_evaluation_report,
    _sanitize_artifact,
)
from app.paperclip_shadow_runtime_wiring import (
    PaperclipShadowRuntimeSettings,
    ShadowRuntimeWiringDecision,
    resolve_shadow_runtime_gate_config,
)
from app.paperclip_fact_packet import build_fixture_fact_packet, compute_fact_hash
from app.paperclip_shadow_council import create_shadow_votes
from app.paperclip_shadow_verdict import aggregate_verdict
from app.paperclip_signature import FixtureHmacSigner
from app.paperclip_nonce_ledger import NonceLedger
from app.paperclip_verdict_protocol import build_signed_verdict
from app.paperclip_entry_verdict import build_entry_verdict_from_shadow, build_fixture_candidate, ENTRY_ACTION_SCOPE


def _build_fixture_event(*, seed: str = "cp8-eval", is_shadow: bool = True,
                         tamper: bool = False, unsafe: bool = False,
                         legacy: bool = False, replay: bool = False,
                         authority_leak: bool = False, blocking_leak: bool = False,
                         binding_anomaly: bool = False) -> ShadowEvaluationEvent:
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

    if tamper:
        signed["candidate_id"] = "TAMPERED-CANDIDATE"
        signed["symbol"] = "TAMPERED-SYMBOL"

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

    if unsafe:
        ctx["live_order_enabled"] = True
        ctx["allow_live_trading"] = True

    settings = PaperclipShadowRuntimeSettings(
        enabled=is_shadow, mode="SHADOW_VALIDATE" if is_shadow else "DISABLED",
    )
    dec = resolve_shadow_runtime_gate_config(settings, context=ctx if is_shadow else None)

    d = dec.to_dict()
    if authority_leak:
        d["runtime_authority_enabled"] = True
        d["production_required_enabled"] = True
    if blocking_leak:
        d["blocking_enabled"] = True
        d["required_mode_enabled"] = True
    if binding_anomaly:
        d["candidate_id"] = "ANOMALOUS-ID"
        d["blockers"] = list(d.get("blockers", [])) + ["candidate_id_mismatch"]
    if legacy:
        d["blockers"] = list(d.get("blockers", [])) + ["legacy_agent_verdict_detected"]
    if replay:
        d["blockers"] = list(d.get("blockers", [])) + ["nonce_replay_detected"]

    d["event_id"] = f"E-{seed}-{cand.get('candidate_id', 'unknown')}"
    d["run_id"] = fp.get("run_id", "unknown_run")
    d["session_id"] = fp.get("session_id", "unknown_session")
    d["cycle_id"] = fp.get("cycle_id", "unknown_cycle")
    d["fact_id"] = fp.get("fact_id", "unknown_fact")
    # Assign outcome data to a fraction of events for coverage
    outcome_index = hash(seed) % 5
    if outcome_index < 3:
        import random as _r
        _r.seed(hash(seed))
        pnl = _r.uniform(-5.0, 12.0)
        mfe = _r.uniform(0.0, 8.0)
        mae = _r.uniform(0.0, 4.0)
        d["outcome_status"] = "PROFIT" if pnl > 0 else "LOSS"
        d["outcome_available"] = True
        d["pnl_points"] = round(pnl, 2)
        d["max_favorable_excursion"] = round(mfe, 2)
        d["max_adverse_excursion"] = round(mae, 2)

    d["outcome_available"] = d.get("outcome_available", False)
    d["pnl_points"] = d.get("pnl_points", 0.0)

    event = normalize_shadow_event(d)
    return event


def _status_line(text: str) -> None:
    print(text)


def _run(args: Namespace) -> int:
    events: list[ShadowEvaluationEvent] = []

    count = args.events
    if args.fixture:
        for i in range(count):
            seed = f"cp8-cli-{i}"
            event = _build_fixture_event(
                seed=seed,
                tamper=args.inject_binding_anomaly and i % 2 == 0,
                authority_leak=args.inject_authority_leak and i < 3,
                blocking_leak=args.inject_blocking_leak and i < 3,
                legacy=args.inject_binding_anomaly and i % 5 == 0,
            )
            events.append(event)

    elif args.input_json:
        input_path = Path(args.input_json)
        if not input_path.exists():
            print(f"ERROR: input file not found: {input_path}", file=sys.stderr)
            return 1
        try:
            raw_data = json.loads(input_path.read_text(encoding="utf-8"))
            raw_list = raw_data if isinstance(raw_data, list) else [raw_data]
            for item in raw_list:
                events.append(normalize_shadow_event(item))
        except (json.JSONDecodeError, OSError) as exc:
            print(f"ERROR: failed to read input: {exc}", file=sys.stderr)
            return 1

    if not events:
        print("No events to evaluate", file=sys.stderr)
        return 1

    metrics = ShadowEvaluationMetrics()
    metrics.compute(events)

    min_events = args.min_events
    governance = evaluate_promotion_readiness(metrics, min_required_events=min_events)

    if args.fixture:
        try:
            write_shadow_evaluation_report(events, metrics, governance)
        except Exception as exc:
            _status_line(f"WARNING: audit write failed: {exc}")

    if args.json:
        output = {
            "version": CP8_EVALUATION_VERSION,
            "event_count": len(events),
            "metrics_summary": {
                "total_events": metrics.total_events,
                "valid_events": metrics.valid_events,
                "invalid_events": metrics.invalid_events,
                "safety_violation_count": metrics.safety_violation_count,
                "shadow_would_block_count": metrics.shadow_would_block_count,
                "shadow_would_allow_count": metrics.shadow_would_allow_count,
                "would_block_rate": round(metrics.would_block_rate, 2),
                "binding_anomaly_count": metrics.binding_anomaly_count,
                "authority_leak_count": metrics.authority_leak_count,
                "blocking_leak_count": metrics.blocking_leak_count,
                "execution_leak_count": metrics.execution_leak_count,
                "promotion_blockers": list(metrics.promotion_blockers),
            },
            "governance": governance.to_dict(),
            "runtime_authority_enabled": False,
            "production_required_enabled": False,
            "blocking_enabled": False,
            "enforcement_enabled": False,
        }
        print(json.dumps(_sanitize_artifact(output), indent=2, ensure_ascii=False, default=str))
        return 0

    _status_line(f"Paperclip SHADOW Evaluation + Promotion Governance — CP8")
    _status_line(f"Version: {CP8_EVALUATION_VERSION}")
    _status_line(f"Total events evaluated: {metrics.total_events}")
    _status_line(f"Valid events: {metrics.valid_events}")
    _status_line(f"Invalid events: {metrics.invalid_events}")
    _status_line(f"Safety violations: {metrics.safety_violation_count}")
    _status_line(f"Shadow would-block count: {metrics.shadow_would_block_count}")
    _status_line(f"Shadow would-allow count: {metrics.shadow_would_allow_count}")
    _status_line(f"Would-block rate: {metrics.would_block_rate:.1f}%")
    _status_line(f"Binding anomalies: {metrics.binding_anomaly_count}")
    _status_line(f"Authority leaks: {metrics.authority_leak_count}")
    _status_line(f"Blocking leaks: {metrics.blocking_leak_count}")
    _status_line(f"Execution leaks: {metrics.execution_leak_count}")
    _status_line(f"Outcome coverage: {metrics.outcome_coverage_count}/{metrics.valid_events}")
    _status_line(f"Promotion blockers: {metrics.promotion_blockers}")
    _status_line("")
    _status_line("--- Promotion Governance ---")
    _status_line(f"Eligible: {governance.eligible}")
    _status_line(f"Status: {governance.status}")
    _status_line(f"Confidence score: {governance.confidence_score:.1f}%")
    _status_line(f"Observed events: {governance.observed_events}")
    _status_line(f"Min required events: {governance.min_required_events}")
    _status_line(f"Blockers: {governance.blockers}")
    _status_line(f"Required next actions: {governance.required_next_actions}")
    _status_line("")
    _status_line("--- Safety summary ---")
    _status_line("CP8_SHADOW_EVALUATION_GOVERNANCE")
    _status_line("EVALUATION_ONLY")
    _status_line("NO_RUNTIME_AUTHORITY")
    _status_line("NO_ORDER_EXECUTION")
    _status_line("NO_EXIT_EXECUTION")
    _status_line("NO_HALT_EXECUTION")
    _status_line("NO_DHAN_CALLS")
    _status_line("NO_PAPERCLIP_DB_MUTATION")
    _status_line("NO_AUTOMATIC_PROMOTION")
    _status_line("LEGACY_41_IGNORED_FOR_AUTHORITY")
    return 0


def _main() -> int:
    parser = ArgumentParser(description="Paperclip SHADOW Evaluation + Promotion Governance (CP8, dry-run only)")
    parser.add_argument("--fixture", action="store_true", help="Generate fixture events")
    parser.add_argument("--state-root", help="External isolated root for fixture artifacts")
    parser.add_argument("--json", action="store_true", help="Output JSON")
    parser.add_argument("--events", type=int, default=60, help="Number of fixture events to generate")
    parser.add_argument("--min-events", type=int, default=DEFAULT_MIN_REQUIRED_EVENTS, help="Minimum events required for promotion consideration")
    parser.add_argument("--input-json", type=str, default="", help="Path to input JSON file with events")
    parser.add_argument("--inject-authority-leak", action="store_true", help="Inject authority leak events")
    parser.add_argument("--inject-blocking-leak", action="store_true", help="Inject blocking leak events")
    parser.add_argument("--inject-binding-anomaly", action="store_true", help="Inject binding anomaly events")
    parser.add_argument("--low-sample", action="store_true", help="Use low sample size (5 events)")
    args = parser.parse_args()

    if args.low_sample:
        args.events = 5

    try:
        return _run(args)
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


def main() -> int:
    with fixture_cli_state_context(
        sys.argv[1:],
        purpose="CP8 shadow-evaluation fixture artifacts",
    ):
        return _main()


if __name__ == "__main__":
    sys.exit(main())
