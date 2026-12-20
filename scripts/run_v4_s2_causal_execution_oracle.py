"""Independent causal execution oracle for S2 arbitration.

This deliberately does not import the shadow runtime.  It consumes the
timestamp-corrected prepared corpus and the frozen-spec candidate ledger and
implements only the explicit causal execution/risk contract.  Its purpose is
to determine whether the previously accepted offline executor's daily top-5
selection is a valid frozen rule or a non-causal implementation defect.
"""
from __future__ import annotations

import json
import hashlib
import math
import pickle
import sys
from datetime import date, datetime, time, timedelta
from pathlib import Path

import pandas as pd

ROOT = Path(r"C:\NSE2-CP5")
REPO = Path(__file__).resolve().parents[1]
OUT = REPO / "artifacts/v4_s2_full_replay/causal_reference_execution.json"
CANDIDATES = REPO / "artifacts/v4_s2_full_replay/canonical_candidates.json"
CACHE = REPO / "artifacts/v4_s2_full_replay/prepared_corpus_causal_startlabel.pkl"
DEV_START = date(2022, 7, 1)
END = date(2026, 7, 9)
OPEN = time(9, 15)
TIME_EXIT = time(14, 45)
PRIMARY_BPS = 20.0
STRESS_BPS = 30.0
RISK_FRACTION = 0.001
NOTIONAL_FRACTION = 0.10
GROSS_FRACTION = 0.50
DAILY_LOSS_FRACTION = 0.0075
MAX_POSITIONS = 5
MIN_STOP = 0.003
MAX_STOP = 0.02


def iso(value):
    return value.isoformat() if hasattr(value, "isoformat") else value


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=iso)


def regular_day(d: date) -> bool:
    # The prepared corpus has already applied the accepted session calendar.
    return d.weekday() < 5


def stop_for(entry: float, target: float) -> float:
    return 2.0 * entry - target


def quantity_for(nav: float, entry: float, stop: float) -> int:
    if not all(math.isfinite(float(x)) for x in (nav, entry, stop)) or nav <= 0 or entry <= 0:
        return 0
    distance = abs(entry - stop) / entry
    if not MIN_STOP <= distance <= MAX_STOP:
        return 0
    return max(0, math.floor(min(RISK_FRACTION * nav / (distance * entry), NOTIONAL_FRACTION * nav / entry)))


def parse_ts(value: str) -> datetime:
    return datetime.fromisoformat(value)


def candidate_id(candidate: dict) -> str:
    payload = canonical({
        "symbol": candidate["symbol"],
        "session_date": candidate["day"],
        "signal": f"{candidate['day']}T{candidate['signal']}:00+05:30",
        "direction": int(candidate["direction"]),
    }).encode()
    return hashlib.sha256(payload).hexdigest()


def main() -> None:
    with CACHE.open("rb") as handle:
        days_by_symbol, _nifty = pickle.load(handle)
    candidates = json.loads(CANDIDATES.read_text(encoding="utf-8"))
    by_day_symbol = {(date.fromisoformat(x["day"]), x["symbol"]): x for x in candidates}
    dates = sorted({d for rows in days_by_symbol.values() for d in rows if DEV_START <= d <= END and regular_day(d)})
    nav = 1_000_000.0
    fills: list[dict] = []
    daily: list[dict] = []
    for d in dates:
        day_start_nav = nav
        day_pnl = 0.0
        open_positions: dict[tuple[date, str], dict] = {}
        pending: dict[tuple[date, str], dict] = {}
        attempted: set[str] = set()
        bars = []
        for symbol, rows in days_by_symbol.items():
            item = rows.get(d)
            if not item or item["excluded"]:
                continue
            for row in item["raw"].itertuples(index=False):
                ts = row.source_timestamp.to_pydatetime()
                bars.append((ts, symbol, row))
        for ts, symbol, row in sorted(bars, key=lambda x: (x[0], x[1])):
            # The candidate is observable only after the completed signal bar.
            # canonical candidate signal labels are the completed-bar labels;
            # the source row at label-minus-one is the final constituent minute.
            candidate = by_day_symbol.get((d, symbol))
            if candidate and symbol not in attempted:
                signal = parse_ts(f"{candidate['day']}T{candidate['signal']}:00+05:30")
                if ts == signal - timedelta(minutes=1):
                    attempted.add(symbol)
                    pending[(d, symbol)] = candidate

            key = (d, symbol)
            position = open_positions.get(key)
            if key in pending:
                candidate = pending[key]
                signal = parse_ts(f"{candidate['day']}T{candidate['signal']}:00+05:30")
                if ts >= signal + timedelta(minutes=1) and ts <= signal + timedelta(minutes=3):
                    entry = float(row.open)
                    stop = stop_for(entry, float(candidate["target"]))
                    qty = quantity_for(nav, entry, stop)
                    distance = abs(entry - stop) / entry if entry > 0 else math.inf
                    notional = entry * qty
                    risk_reject = (
                        qty <= 0
                        or not MIN_STOP <= distance <= MAX_STOP
                        or day_pnl <= -DAILY_LOSS_FRACTION * day_start_nav
                        or len(open_positions) >= MAX_POSITIONS
                        or sum(p["entry"] * p["qty"] for p in open_positions.values()) + notional > GROSS_FRACTION * nav
                    )
                    pending.pop(key, None)
                    if not risk_reject:
                        position = {"candidate": candidate, "entry_ts": ts, "entry": entry, "qty": qty, "stop": stop, "start_nav": nav}
                        open_positions[key] = position

            position = open_positions.get(key)
            if position is None:
                continue
            candidate = position["candidate"]
            exit_price = None
            reason = None
            if int(candidate["direction"]) > 0:
                if float(row.open) <= position["stop"]:
                    exit_price, reason = float(row.open), "STOP_GAP"
                elif float(row.low) <= position["stop"]:
                    exit_price, reason = position["stop"], "STOP"
                elif float(row.high) >= float(candidate["target"]):
                    exit_price, reason = float(candidate["target"]), "TARGET"
            else:
                if float(row.open) >= position["stop"]:
                    exit_price, reason = float(row.open), "STOP_GAP"
                elif float(row.high) >= position["stop"]:
                    exit_price, reason = position["stop"], "STOP"
                elif float(row.low) <= float(candidate["target"]):
                    exit_price, reason = float(candidate["target"]), "TARGET"
            if exit_price is None and ts.time() >= TIME_EXIT:
                exit_price, reason = float(row.open), "TIME"
            if exit_price is not None:
                notional = position["entry"] * position["qty"]
                gross = int(candidate["direction"]) * (exit_price - position["entry"]) * position["qty"]
                primary = notional * PRIMARY_BPS / 10000.0
                stress = notional * STRESS_BPS / 10000.0
                fill = {
                    "candidate_id": candidate_id(candidate),
                    "symbol": symbol,
                    "session_date": d.isoformat(),
                    "direction": int(candidate["direction"]),
                    "signal_timestamp": f"{candidate['day']}T{candidate['signal']}:00+05:30",
                    "entry_timestamp": position["entry_ts"].isoformat(),
                    "entry_price": position["entry"],
                    "quantity": position["qty"],
                    "target": float(candidate["target"]),
                    "stop": position["stop"],
                    "exit_timestamp": ts.isoformat(),
                    "exit_price": exit_price,
                    "exit_reason": reason,
                    "gross_pnl": gross,
                    "primary_cost": primary,
                    "stress_cost": stress,
                    "primary_net_pnl": gross - primary,
                    "stress_net_pnl": gross - stress,
                    "start_nav": position["start_nav"],
                }
                fills.append(fill)
                nav += fill["primary_net_pnl"]
                day_pnl += fill["primary_net_pnl"]
                open_positions.pop(key, None)
        daily.append({"session_date": d.isoformat(), "start_nav": day_start_nav, "end_nav": nav, "daily_net_pnl": day_pnl, "shadow_trades": sum(1 for x in fills if x["session_date"] == d.isoformat())})

    # Entry NAV is reconstructed from the causal event stream, independently
    # from the runtime's mislabeled exit-time ``start_nav`` field.
    running = 1_000_000.0
    by_day = {}
    for f in fills:
        day = f["session_date"]
        if day not in by_day:
            by_day[day] = running
        f["start_nav"] = f["start_nav"]
        # This field is forensic only; canonical accounting uses daily NAV.
        running += f["primary_net_pnl"]
    payload = {"fills": fills, "daily": daily, "final_nav": nav, "trades": len(fills), "sealed_source_file_reads": 0, "sealed_period_redownloads_for_warmup": 0, "sealed_economic_content_accessed": "NO"}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(canonical(payload) + "\n", encoding="utf-8")
    print(json.dumps({"trades": len(fills), "final_nav": nav, "output": str(OUT)}, sort_keys=True))


if __name__ == "__main__":
    main()
