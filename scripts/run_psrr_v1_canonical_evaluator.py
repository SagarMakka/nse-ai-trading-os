"""Canonical PSRR V1 event-driven candidate evaluator.

T11 is deliberately limited to causal candidate construction and pre-fill
admission.  It does not produce a P&L/economic result.  The frozen contract is
loaded from the T09 artifact and only qualified unsealed development data is
read.
"""
from __future__ import annotations

import hashlib
import json
import pickle
from datetime import date
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CORPUS = ROOT / "artifacts" / "v4_s2_full_replay" / "prepared_corpus.pkl"
CONFIG = ROOT / "config" / "previous_session_range_rejection_v1_preregistration_frozen.json"
TICKS = ROOT / "artifacts" / "psrr_v1_master" / "nse_tick_authority" / "effective_tick_schedule" / "psrr-v1-effective-tick-schedule.json"
IDENTITY = ROOT / "artifacts" / "psrr_v1_master" / "identity_authority" / "dated-identity-map.json"
OUT = ROOT / "artifacts" / "psrr_v1_master" / "canonical" / "candidate_ledger.json"


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def d(value: object) -> Decimal:
    return Decimal(str(value))


def aligned(value: Decimal, tick: Decimal) -> bool:
    return (value / tick) == (value / tick).to_integral_value()


def tick_for(rows: list[dict], symbol: str, session: date) -> Decimal | None:
    for row in rows:
        if row.get("symbol") != symbol:
            continue
        if row["effective_from"] <= session.isoformat() <= row["effective_to"]:
            return d(row["tick_size"])
    return None


def identity_for(rows: list[dict], symbol: str, session: date) -> str | None:
    for row in rows:
        if row.get("historical_symbol") != symbol and row.get("canonical_symbol") != symbol:
            continue
        if row["date_from"] <= session.isoformat() <= row["date_to"]:
            return str(row["stable_issuer_id"])
    return None


def comparable(actions: list[dict], issuer: str, current: date, previous: date) -> bool:
    for row in actions:
        if str(row.get("stable_issuer_id")) != issuer:
            continue
        event_date = row.get("effective_or_ex_date", "")
        if event_date in {current.isoformat(), previous.isoformat()} and row.get("comparability_action") != "IDENTITY_ALIAS_ONLY":
            return False
    return True


def main() -> int:
    cfg = json.loads(CONFIG.read_text(encoding="utf-8"))
    if cfg.get("status") != "PREREGISTERED_NON_ECONOMIC_GATE_PASSED":
        raise SystemExit("T11_REFUSED_PREREGISTRATION_NOT_FROZEN")
    ticks = json.loads(TICKS.read_text(encoding="utf-8"))
    identity = json.loads(IDENTITY.read_text(encoding="utf-8"))
    actions = json.loads((ROOT / "artifacts/psrr_v1_master/identity_authority/dated-comparability-actions.json").read_text(encoding="utf-8"))
    universe = json.loads((ROOT / "config/cp5_universe_v1.json").read_text(encoding="utf-8"))
    symbols = [row["symbol"] for row in universe["final_records"]]
    with CORPUS.open("rb") as handle:
        data, _calendar = pickle.load(handle)
    candidates: list[dict] = []
    for symbol in symbols:
        sessions = data.get(symbol, {})
        for session, payload in sessions.items():
            if not isinstance(session, date) or not isinstance(payload, dict):
                continue
            raw = payload.get("raw")
            previous = payload.get("previous")
            previous_payload = sessions.get(previous) if previous is not None else None
            if previous_payload is None or raw is None or previous_payload.get("raw") is None:
                continue
            if getattr(raw, "shape", (0, 0))[0] < 360 or getattr(previous_payload["raw"], "shape", (0, 0))[0] < 360:
                continue
            issuer = identity_for(identity, symbol, session)
            if issuer is None or not comparable(actions, issuer, session, previous):
                continue
            tick = tick_for(ticks, symbol, session)
            if tick is None:
                continue
            prev_raw = previous_payload["raw"].iloc[:360]
            current_raw = raw.iloc[:360]
            low = d(prev_raw["low"].min())
            high = d(prev_raw["high"].max())
            opening = d(current_raw.iloc[0]["open"])
            if not (low < opening < high):
                continue
            for completion_offset in range(30, 286, 5):
                start = completion_offset - 5
                candle = current_raw.iloc[start:completion_offset]
                if len(candle) != 5:
                    continue
                o = d(candle.iloc[0]["open"])
                h = d(candle["high"].max())
                l = d(candle["low"].min())
                close = d(candle.iloc[-1]["close"])
                buy = low < o < high and l < low and low < close < high
                sell = low < o < high and h > high and low < close < high
                if buy and sell:
                    continue
                if not (buy or sell):
                    continue
                direction = "BUY" if buy else "SELL"
                stop = l - tick if buy else h + tick
                entry_index = completion_offset + 1
                entry = d(current_raw.iloc[entry_index]["open"]) if entry_index < len(current_raw) else None
                geometry = False
                reason = "MISSING_T1_OPEN"
                if entry is not None and entry > 0 and aligned(stop, tick):
                    risk = abs(entry - stop)
                    ratio = risk / entry
                    target = entry + 2 * risk if buy else entry - 2 * risk
                    geometry = (Decimal("0.004") <= ratio <= Decimal("0.006") and low < entry < high and low < target < high and aligned(target, tick))
                    reason = "ADMISSIBLE" if geometry else "GEOMETRY_REJECTED"
                candidates.append({
                    "issuer": issuer, "symbol": symbol, "session": session.isoformat(),
                    "completion_offset": completion_offset, "direction": direction,
                    "range_low": str(low), "range_high": str(high), "signal_open": str(o),
                    "signal_high": str(h), "signal_low": str(l), "signal_close": str(close),
                    "tick": str(tick), "stop": str(stop), "t1_open": None if entry is None else str(entry),
                    "pre_fill_geometry_admissible": geometry, "pre_fill_reason": reason,
                })
                break
    candidates.sort(key=lambda row: (row["session"], row["completion_offset"], row["symbol"]))
    consumed: set[tuple[str, str]] = set()
    session_slots: dict[str, int] = {}
    for row in candidates:
        key = (row["issuer"], row["session"])
        row["issuer_attempt_consumed"] = key not in consumed
        if key in consumed:
            row["reservation"] = "REJECTED_ONE_ATTEMPT_ALREADY_CONSUMED"
            continue
        consumed.add(key)
        slots = session_slots.get(row["session"], 0)
        if slots >= 3:
            row["reservation"] = "REJECTED_DAILY_ATTEMPT_LIMIT"
        else:
            session_slots[row["session"]] = slots + 1
            row["reservation"] = "RESERVED"
    result = {
        "stage": "T11_CANONICAL_EVENT_DRIVEN_EVALUATOR",
        "status": "PASS_NON_ECONOMIC_CANDIDATE_LEDGER",
        "contract_sha256": sha(CONFIG),
        "corpus_sha256": sha(CORPUS),
        "candidate_count": len(candidates),
        "reserved_count": sum(row.get("reservation") == "RESERVED" for row in candidates),
        "candidate_ledger": candidates,
        "outcome_fields_generated": False,
        "economic_test_run": "NO",
        "sealed_data_opened": "NO",
        "real_order_path_disabled": "YES",
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print("T11_CANONICAL_EVALUATOR=PASS_NON_ECONOMIC")
    print(f"T11_CANDIDATE_LEDGER_SHA256={sha(OUT)}")
    print(f"T11_CANDIDATE_COUNT={len(candidates)}")
    print("OUTCOME_FIELDS_GENERATED=NO")
    print("ECONOMIC_TEST_RUN=NO")
    print("SEALED_DATA_OPENED=NO")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
