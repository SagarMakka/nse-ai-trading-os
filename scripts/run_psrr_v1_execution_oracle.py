"""Independent full-lifecycle oracle for PSRR-V1 T13.

The oracle intentionally uses a separate state representation and separate
event/exit helpers from the reference runner.  It emits no economic summary;
its output is a deterministic parity packet against the reference ledger.
"""
from __future__ import annotations

import hashlib
import json
import pickle
from collections import defaultdict
from datetime import date
from decimal import Decimal, ROUND_DOWN
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CORPUS = ROOT / "artifacts/v4_s2_full_replay/prepared_corpus.pkl"
CANDIDATES = ROOT / "artifacts/psrr_v1_master/canonical/candidate_ledger.json"
REFERENCE = ROOT / "artifacts/psrr_v1_master/execution/canonical_execution_ledger.json"
OUT = ROOT / "artifacts/psrr_v1_master/execution/independent_execution_oracle.json"

START_NAV = Decimal("1000000")
PRIMARY_FLOOR = Decimal("0.002")
STRESS_ADD = Decimal("0.001")
MAX_LOSS = Decimal("0.001")
MAX_NOTIONAL = Decimal("0.10")
MAX_EXPOSURE = Decimal("0.30")
MAX_POSITIONS = 3
DAILY_HALT = Decimal("0.003")


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def dec(v: object) -> Decimal:
    return Decimal(str(v))


def down(v: Decimal) -> int:
    return int(v.to_integral_value(rounding=ROUND_DOWN))


def costs(entry: Decimal, qty: int) -> tuple[Decimal, Decimal]:
    primary = max(Decimal("0"), PRIMARY_FLOOR * entry * qty)
    return primary, primary + STRESS_ADD * entry * qty


def independent_exit(pos: dict, bar: tuple[Decimal, Decimal, Decimal, Decimal], idx: int) -> tuple[str | None, Decimal | None]:
    op, hi, lo, cl = bar
    stop = dec(pos["stop"])
    target = dec(pos["target"])
    tick = dec(pos["tick"])
    buy = pos["direction"] == "BUY"
    if buy:
        if op <= stop:
            return "STOP_GAP", op
        if op >= target + tick:
            return "TARGET_GAP", target
        stop_hit = lo <= stop
        target_hit = hi >= target + tick
    else:
        if op >= stop:
            return "STOP_GAP", op
        if op <= target - tick:
            return "TARGET_GAP", target
        stop_hit = hi >= stop
        target_hit = lo <= target - tick
    if stop_hit:
        return "STOP", stop
    if target_hit:
        return "TARGET", target
    if idx >= int(pos["entry_index"]) + 30:
        return "TIMEOUT", op
    if idx >= 345:
        return "FORCE_FLAT", op
    return None, None


def event_key(e: dict) -> tuple:
    return (e.get("session"), e.get("candidate_id"), e.get("event"), e.get("decision"), e.get("reason"))


def comparable(a: object, b: object) -> bool:
    if isinstance(a, dict) and isinstance(b, dict):
        return set(a) == set(b) and all(comparable(a[k], b[k]) for k in a)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(comparable(x, y) for x, y in zip(a, b))
    if a is None or b is None:
        return a is b
    return str(a) == str(b)


def main() -> int:
    candidate_obj = json.loads(CANDIDATES.read_text(encoding="utf-8"))
    reference = json.loads(REFERENCE.read_text(encoding="utf-8"))
    with CORPUS.open("rb") as stream:
        corpus, _calendar = pickle.load(stream)

    grouped: dict[str, list[dict]] = defaultdict(list)
    for row in candidate_obj["candidate_ledger"]:
        grouped[row["session"]].append(row)
    for rows in grouped.values():
        rows.sort(key=lambda r: (r["completion_offset"], r["symbol"]))

    # Convert only the accepted session slices to immutable tuples.  This is
    # the oracle's independent input view, not a reuse of the reference loop.
    bars: dict[str, dict[str, list[tuple[Decimal, Decimal, Decimal, Decimal]]]] = {}
    for symbol, sessions in corpus.items():
        bars[symbol] = {}
        for sess, payload in sessions.items():
            raw = payload.get("raw")
            if raw is None:
                continue
            bars[symbol][sess.isoformat() if hasattr(sess, "isoformat") else str(sess)] = [
                (dec(r.open), dec(r.high), dec(r.low), dec(r.close))
                for r in raw.iloc[:360].itertuples(index=False)
            ]

    out_events: list[dict] = []
    out_trades: list[dict] = []
    out_daily: list[dict] = []
    nav_p = START_NAV
    nav_s = START_NAV

    for session in sorted(grouped):
        rows = grouped[session]
        active: list[dict] = []
        start_p, start_s = nav_p, nav_s
        pnl_p, pnl_s = Decimal("0"), Decimal("0")
        stopped = False
        for idx in range(360):
            available = {sym: arr[session][idx] for sym, arr in bars.items() if session in arr and idx < len(arr[session])}

            still_open: list[dict] = []
            for pos in active:
                bar = available.get(pos["symbol"])
                if bar is None:
                    still_open.append(pos)
                    out_events.append({"event": "EXIT_UNRESOLVED", "session": session, "symbol": pos["symbol"], "candidate_id": pos["candidate_id"]})
                    continue
                reason, px = independent_exit(pos, bar, idx)
                if reason is None:
                    still_open.append(pos)
                    continue
                px = dec(px)
                entry = dec(pos["entry_price"])
                qty = int(pos["quantity"])
                gross = (px - entry) * qty if pos["direction"] == "BUY" else (entry - px) * qty
                pc, sc = costs(entry, qty)
                pnet, snet = gross - pc, gross - sc
                nav_p += pnet
                nav_s += snet
                pnl_p += pnet
                pnl_s += snet
                out_trades.append({
                    **pos,
                    "exit_index": idx, "exit_price": str(px), "exit_reason": reason,
                    "gross_pnl": str(gross), "primary_cost": str(pc), "stress_cost": str(sc),
                    "primary_net_pnl": str(pnet), "stress_net_pnl": str(snet),
                    "primary_nav_after_exit": str(nav_p), "stress_nav_after_exit": str(nav_s),
                    "incident": pos.get("incident"),
                })
                out_events.append({"event": "EXIT_PERSISTED", "session": session, "symbol": pos["symbol"], "candidate_id": pos["candidate_id"], "reason": reason})
            active = still_open
            if pnl_s <= -DAILY_HALT * start_s:
                stopped = True

            for row in rows:
                if row.get("reservation") != "RESERVED" or row["completion_offset"] + 1 != idx:
                    continue
                cid = f"{row['issuer']}:{session}:{row['completion_offset']}"
                base = {"event": "ENTRY_ATTEMPT", "session": session, "symbol": row["symbol"], "candidate_id": cid}
                if stopped:
                    out_events.append({**base, "decision": "REJECTED_DAILY_STRESS_HALT"})
                    continue
                if len(active) >= MAX_POSITIONS:
                    out_events.append({**base, "decision": "REJECTED_MAX_CONCURRENT_POSITIONS"})
                    continue
                if not row["pre_fill_geometry_admissible"] or row["t1_open"] is None:
                    out_events.append({**base, "decision": "REJECTED_PRE_FILL_GUARD"})
                    continue
                entry = dec(row["t1_open"])
                stop = dec(row["stop"])
                tick = dec(row["tick"])
                risk = abs(entry - stop)
                qty = min(down(MAX_LOSS * nav_p / (risk + PRIMARY_FLOOR * entry)), down(MAX_NOTIONAL * nav_p / entry))
                exposure = sum(abs(dec(p["entry_price"]) * int(p["quantity"])) for p in active)
                if qty <= 0:
                    out_events.append({**base, "decision": "REJECTED_ZERO_QUANTITY"})
                    continue
                if exposure + entry * qty > MAX_EXPOSURE * nav_p:
                    out_events.append({**base, "decision": "REJECTED_GROSS_EXPOSURE"})
                    continue
                target = entry + Decimal("2") * risk if row["direction"] == "BUY" else entry - Decimal("2") * risk
                active.append({
                    "candidate_id": cid, "issuer": row["issuer"], "symbol": row["symbol"], "session": session,
                    "completion_offset": row["completion_offset"], "direction": row["direction"],
                    "signal_timestamp_offset": row["completion_offset"], "entry_index": idx,
                    "entry_price": str(entry), "stop": str(stop), "target": str(target), "tick": str(tick),
                    "risk_per_share": str(risk), "stop_distance_fraction": str(risk / entry),
                    "quantity": qty, "decision_nav": str(nav_p), "position_notional": str(entry * qty),
                    "cp3_request": "PLANNED_LOSS_0.10%;NOTIONAL_10%;GROSS_30%;MAX_POSITIONS_3",
                    "cp3_decision": "ALLOW", "cp3_reason": "FROZEN_CP3_LIMITS_PASS", "fill_state": "PERSISTED",
                })
                out_events.append({**base, "decision": "FILLED", "quantity": qty, "entry_price": str(entry)})
            if pnl_s <= -DAILY_HALT * start_s:
                stopped = True
        for pos in active:
            out_events.append({"event": "EXIT_UNRESOLVED", "session": session, "symbol": pos["symbol"], "candidate_id": pos["candidate_id"], "incident": "SESSION_END_OPEN_POSITION"})
        out_daily.append({"session": session, "start_nav_primary": str(start_p), "end_nav_primary": str(nav_p), "start_nav_stress": str(start_s), "end_nav_stress": str(nav_s), "primary_net": str(pnl_p), "stress_net": str(pnl_s), "daily_stress_halt": stopped})

    checks = {
        "events": comparable(reference["events"], out_events),
        "trades": comparable(reference["trades"], out_trades),
        "daily": comparable(reference["daily"], out_daily),
    }
    mismatches = [k for k, v in checks.items() if not v]
    packet = {
        "stage": "T13_INDEPENDENT_FULL_EXECUTION_ORACLE",
        "status": "PASS_FULL_EXECUTION_LEDGER" if not mismatches else "FAIL_FULL_EXECUTION_LEDGER",
        "reference_ledger_sha256": digest(REFERENCE),
        "candidate_ledger_sha256": digest(CANDIDATES),
        "corpus_sha256": digest(CORPUS),
        "checks": checks,
        "mismatched_sections": mismatches,
        "reference_event_count": len(reference["events"]),
        "oracle_event_count": len(out_events),
        "reference_trade_count": len(reference["trades"]),
        "oracle_trade_count": len(out_trades),
        "reference_daily_count": len(reference["daily"]),
        "oracle_daily_count": len(out_daily),
        "numeric_tolerance": "exact_decimal_string_semantics",
        "economic_summary_suppressed": True,
        "sealed_data_opened": "NO",
        "real_order_path_disabled": "YES",
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(packet, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"T13_INDEPENDENT_ORACLE={packet['status']}")
    print(f"T13_ORACLE_ARTIFACT_SHA256={digest(OUT)}")
    print("ECONOMIC_SUMMARY=SUPPRESSED")
    return 0 if not mismatches else 2


if __name__ == "__main__":
    raise SystemExit(main())
