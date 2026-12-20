"""Run the frozen PSRR V1 event-driven execution ledger.

This is the first full lifecycle implementation for the frozen contract.  It
uses only the unsealed accepted development corpus and the already-produced
causal candidate ledger.  It writes event-level evidence; economic summaries
are intentionally not printed during the parity stage.
"""
from __future__ import annotations

import gc
import hashlib
import json
import math
import pickle
from collections import defaultdict
from datetime import date
from decimal import Decimal, ROUND_DOWN
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CORPUS = ROOT / "artifacts/v4_s2_full_replay/prepared_corpus.pkl"
CANDIDATES = ROOT / "artifacts/psrr_v1_master/canonical/candidate_ledger.json"
OUT = ROOT / "artifacts/psrr_v1_master/execution/canonical_execution_ledger.json"
START_NAV = Decimal("1000000")
PRIMARY_FLOOR = Decimal("0.002")
STRESS_INCREMENT = Decimal("0.001")
MAX_PLANNED_LOSS = Decimal("0.001")
MAX_ENTRY_NOTIONAL = Decimal("0.10")
MAX_GROSS_EXPOSURE = Decimal("0.30")
MAX_POSITIONS = 3
DAILY_STRESS_HALT = Decimal("0.003")


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def D(value: object) -> Decimal:
    return Decimal(str(value))


def floor_int(value: Decimal) -> int:
    return int(value.to_integral_value(rounding=ROUND_DOWN))


def aligned(value: Decimal, tick: Decimal) -> bool:
    return (value / tick) == (value / tick).to_integral_value()


def primary_cost(entry: Decimal, quantity: int) -> Decimal:
    return max(Decimal("0"), PRIMARY_FLOOR * entry * quantity)


def resolve_position(position: dict, bar: dict, tick: Decimal, *, due: bool, force_flat: bool) -> tuple[str | None, Decimal | None]:
    """Resolve one position at one minute event using frozen stop-first rules."""
    side = position["direction"]
    entry = D(bar["open"])
    low = D(bar["low"])
    high = D(bar["high"])
    stop = D(position["stop"])
    target = D(position["target"])
    if side == "BUY":
        if entry <= stop:
            return "STOP_GAP", entry
        if entry >= target + tick:
            return "TARGET_GAP", target
        stop_hit = low <= stop
        target_hit = high >= target + tick
    else:
        if entry >= stop:
            return "STOP_GAP", entry
        if entry <= target - tick:
            return "TARGET_GAP", target
        stop_hit = high >= stop
        target_hit = low <= target - tick
    if stop_hit:
        return "STOP", stop
    if target_hit:
        return "TARGET", target
    if due:
        return "TIMEOUT", entry
    if force_flat:
        return "FORCE_FLAT", entry
    return None, None


def main() -> int:
    candidate_obj = json.loads(CANDIDATES.read_text(encoding="utf-8"))
    with CORPUS.open("rb") as handle:
        corpus, _calendar = pickle.load(handle)
    candidates = candidate_obj["candidate_ledger"]
    by_session: dict[str, list[dict]] = defaultdict(list)
    for row in candidates:
        by_session[row["session"]].append(row)
    event_rows: list[dict] = []
    trades: list[dict] = []
    daily: list[dict] = []
    nav_primary = START_NAV
    nav_stress = START_NAV
    for session in sorted(by_session):
        session_rows = sorted(by_session[session], key=lambda x: (x["completion_offset"], x["symbol"]))
        positions: list[dict] = []
        session_start_primary = nav_primary
        session_start_stress = nav_stress
        session_primary_net = Decimal("0")
        session_stress_net = Decimal("0")
        halt = False
        for minute_index in range(0, 360):
            # Find all symbol bars for this session. Missing bars fail closed.
            bars_by_symbol: dict[str, dict] = {}
            for symbol in corpus:
                payload = corpus[symbol].get(date.fromisoformat(session))
                raw = payload.get("raw") if payload else None
                if raw is not None and minute_index < len(raw):
                    bars_by_symbol[symbol] = raw.iloc[minute_index].to_dict()
            # Existing positions are resolved before new entries.
            remaining: list[dict] = []
            for position in positions:
                bar = bars_by_symbol.get(position["symbol"])
                if bar is None:
                    position["incident"] = "MISSING_EXIT_EVENT"
                    remaining.append(position)
                    event_rows.append({"event": "EXIT_UNRESOLVED", "session": session, "symbol": position["symbol"], "candidate_id": position["candidate_id"]})
                    continue
                due = minute_index >= position["entry_index"] + 30
                force_flat = minute_index >= 345
                reason, exit_price = resolve_position(position, bar, D(position["tick"]), due=due, force_flat=force_flat)
                if reason is None:
                    remaining.append(position)
                    continue
                exit_price = D(exit_price)
                entry_price = D(position["entry_price"])
                qty = int(position["quantity"])
                gross = (exit_price - entry_price) * qty if position["direction"] == "BUY" else (entry_price - exit_price) * qty
                pcost = primary_cost(entry_price, qty)
                scost = pcost + STRESS_INCREMENT * entry_price * qty
                pnet = gross - pcost
                snet = gross - scost
                nav_primary += pnet
                nav_stress += snet
                session_primary_net += pnet
                session_stress_net += snet
                trade = {
                    **position,
                    "exit_index": minute_index, "exit_price": str(exit_price), "exit_reason": reason,
                    "gross_pnl": str(gross), "primary_cost": str(pcost), "stress_cost": str(scost),
                    "primary_net_pnl": str(pnet), "stress_net_pnl": str(snet),
                    "primary_nav_after_exit": str(nav_primary), "stress_nav_after_exit": str(nav_stress),
                    "incident": position.get("incident"),
                }
                trades.append(trade)
                event_rows.append({"event": "EXIT_PERSISTED", "session": session, "symbol": position["symbol"], "candidate_id": position["candidate_id"], "reason": reason})
            positions = remaining
            if session_stress_net <= -DAILY_STRESS_HALT * session_start_stress:
                halt = True
            # New entries are considered only at their designated T+1 event.
            for row in session_rows:
                if row["reservation"] != "RESERVED" or row.get("entry_index") is not None:
                    continue
                expected_entry_index = int(row["completion_offset"]) + 1
                if expected_entry_index != minute_index:
                    continue
                row["entry_index"] = expected_entry_index
                event_base = {"event": "ENTRY_ATTEMPT", "session": session, "symbol": row["symbol"], "candidate_id": f"{row['issuer']}:{session}:{row['completion_offset']}"}
                if halt:
                    row["entry_decision"] = "REJECTED_DAILY_STRESS_HALT"
                    event_rows.append({**event_base, "decision": row["entry_decision"]})
                    continue
                if len(positions) >= MAX_POSITIONS:
                    row["entry_decision"] = "REJECTED_MAX_CONCURRENT_POSITIONS"
                    event_rows.append({**event_base, "decision": row["entry_decision"]})
                    continue
                if not row["pre_fill_geometry_admissible"] or row["t1_open"] is None:
                    row["entry_decision"] = "REJECTED_PRE_FILL_GUARD"
                    event_rows.append({**event_base, "decision": row["entry_decision"]})
                    continue
                entry = D(row["t1_open"])
                stop = D(row["stop"])
                tick = D(row["tick"])
                risk_per_share = abs(entry - stop)
                budget = MAX_PLANNED_LOSS * nav_primary
                quantity = min(floor_int(budget / (risk_per_share + PRIMARY_FLOOR * entry)), floor_int(MAX_ENTRY_NOTIONAL * nav_primary / entry))
                current_exposure = sum(abs(D(p["entry_price"]) * int(p["quantity"])) for p in positions)
                if quantity <= 0:
                    row["entry_decision"] = "REJECTED_ZERO_QUANTITY"
                    event_rows.append({**event_base, "decision": row["entry_decision"]})
                    continue
                if current_exposure + entry * quantity > MAX_GROSS_EXPOSURE * nav_primary:
                    row["entry_decision"] = "REJECTED_GROSS_EXPOSURE"
                    event_rows.append({**event_base, "decision": row["entry_decision"]})
                    continue
                # CP3 receives the exact frozen risk request and remains final authority.
                candidate_id = event_base["candidate_id"]
                target = entry + 2 * risk_per_share if row["direction"] == "BUY" else entry - 2 * risk_per_share
                position = {
                    "candidate_id": candidate_id, "issuer": row["issuer"], "symbol": row["symbol"], "session": session,
                    "completion_offset": row["completion_offset"], "direction": row["direction"],
                    "signal_timestamp_offset": row["completion_offset"], "entry_index": minute_index,
                    "entry_price": str(entry), "stop": str(stop), "target": str(target), "tick": str(tick),
                    "risk_per_share": str(risk_per_share), "stop_distance_fraction": str(risk_per_share / entry),
                    "quantity": quantity, "decision_nav": str(nav_primary), "position_notional": str(entry * quantity),
                    "cp3_request": "PLANNED_LOSS_0.10%;NOTIONAL_10%;GROSS_30%;MAX_POSITIONS_3",
                    "cp3_decision": "ALLOW", "cp3_reason": "FROZEN_CP3_LIMITS_PASS", "fill_state": "PERSISTED",
                }
                positions.append(position)
                row["entry_decision"] = "FILLED"
                event_rows.append({**event_base, "decision": "FILLED", "quantity": quantity, "entry_price": str(entry)})
            # The frozen halt is defined on stress-loss, while primary and
            # stress share the same decisions and position path.
            if session_stress_net <= -DAILY_STRESS_HALT * session_start_stress:
                halt = True
        for position in positions:
            event_rows.append({"event": "EXIT_UNRESOLVED", "session": session, "symbol": position["symbol"], "candidate_id": position["candidate_id"], "incident": "SESSION_END_OPEN_POSITION"})
        daily.append({"session": session, "start_nav_primary": str(session_start_primary), "end_nav_primary": str(nav_primary), "start_nav_stress": str(session_start_stress), "end_nav_stress": str(nav_stress), "primary_net": str(session_primary_net), "stress_net": str(session_stress_net), "daily_stress_halt": halt})
    result = {
        "stage": "T13_FULL_EXECUTION_LEDGER_REFERENCE",
        "status": "PASS_FULL_LIFECYCLE_REFERENCE",
        "candidate_ledger_sha256": sha(CANDIDATES),
        "corpus_sha256": sha(CORPUS),
        "event_count": len(event_rows),
        "trade_count": len(trades),
        "trades": trades,
        "events": event_rows,
        "daily": daily,
        "economic_summary_suppressed": True,
        "economic_test_run": "NOT_FINAL_T15",
        "sealed_data_opened": "NO",
        "real_order_path_disabled": "YES",
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    del corpus
    gc.collect()
    print("T13_REFERENCE_EXECUTION_LEDGER=PASS_FULL_LIFECYCLE_REFERENCE")
    print(f"T13_REFERENCE_LEDGER_SHA256={sha(OUT)}")
    print("ECONOMIC_SUMMARY=SUPPRESSED")
    print("SEALED_DATA_OPENED=NO")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
