"""Forensic arbitration of the frozen S2 event funnel.

This is deliberately a separate, compact oracle.  It does not import the
Route-B screen's candidate generator or the live runtime's candidate
generator.  It reads only the accepted unsealed development corpus and emits
stage-level evidence needed to decide which implementation conforms to the
original preregistration.
"""
from __future__ import annotations

import hashlib
import json
import math
import sys
from collections import Counter
from datetime import date, time, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from nse_v2.cp5_freeze import KNOWN_CLOSURES, OFFICIAL_HOLIDAYS, SPECIAL_SESSIONS

ROOT = Path(r"C:\NSE2-CP5")
REPO = Path(__file__).resolve().parents[1]
DATA = ROOT / "data/processed/cp5_20_v1/parquet"
NIFTY = ROOT / "data/g3_f1/normalized/NIFTY50.parquet"
OUT = REPO / "artifacts/v4_s2_arbitration/evidence.json"
SYMBOLS = ["HDFCBANK", "RELIANCE", "ICICIBANK", "SBIN", "BHARTIARTL", "INFY", "BSE", "VEDL", "ETERNAL", "TCS", "LT", "M&M", "BEL", "ADANIPOWER", "TATASTEEL", "MARUTI", "INDIGO", "HINDALCO", "IDEA", "ITC"]
DEV_START = date(2022, 7, 1)
DEV_END = date(2026, 7, 9)
WARM_START = date(2021, 10, 8)
IST = "Asia/Kolkata"
LABELS = [f"{h:02d}:{m:02d}" for h in range(10, 14) for m in range(0, 60, 5) if not (h == 13 and m > 30)]


def regular_day(d: date) -> bool:
    return d.weekday() < 5 and d not in OFFICIAL_HOLIDAYS and d not in KNOWN_CLOSURES and d not in SPECIAL_SESSIONS


def canonical(value):
    if isinstance(value, dict):
        return {str(k): canonical(v) for k, v in sorted(value.items(), key=lambda x: str(x[0]))}
    if isinstance(value, (list, tuple)):
        return [canonical(v) for v in value]
    if isinstance(value, (np.integer, np.floating)):
        return value.item()
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return value


def digest(value) -> str:
    return hashlib.sha256(json.dumps(canonical(value), sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()).hexdigest()


def median(values):
    values = sorted(float(v) for v in values)
    n = len(values)
    if n == 0:
        return None
    return values[n // 2] if n % 2 else (values[n // 2 - 1] + values[n // 2]) / 2.0


def compact_symbol(symbol: str) -> dict[date, dict]:
    frames: dict[date, dict] = {}
    parts = sorted((DATA / symbol).glob("*.parquet"))
    frame = pd.concat([pd.read_parquet(p, columns=["source_timestamp", "open", "high", "low", "close", "volume"]) for p in parts], ignore_index=True)
    frame["source_timestamp"] = pd.to_datetime(frame["source_timestamp"], utc=False)
    frame = frame[(frame.source_timestamp.dt.date >= WARM_START) & (frame.source_timestamp.dt.date <= DEV_END)]
    frame = frame[(frame.source_timestamp.dt.time >= time(9, 15)) & (frame.source_timestamp.dt.time <= time(15, 29))]
    frame = frame[frame.source_timestamp.dt.date.map(regular_day)].sort_values("source_timestamp")
    previous = None
    for d, group in frame.groupby(frame.source_timestamp.dt.date, sort=True):
        raw = group.drop_duplicates("source_timestamp").reset_index(drop=True)
        excluded = False
        if previous is not None and len(raw) and len(frames[previous]["raw"]):
            excluded = abs(float(raw.iloc[0].open / frames[previous]["raw"].iloc[-1].close - 1.0)) > 0.25
        bucket = ((raw.source_timestamp.dt.hour * 60 + raw.source_timestamp.dt.minute) - 555) // 5
        valid = raw[(bucket >= 0) & (bucket <= 74)].copy()
        valid["bucket"] = bucket[(bucket >= 0) & (bucket <= 74)]
        five = {}
        for _, g in valid.groupby("bucket", sort=True, observed=True):
            g = g.sort_values("source_timestamp")
            if len(g) != 5:
                continue
            label = (g.iloc[-1].source_timestamp + pd.Timedelta(minutes=1)).strftime("%H:%M")
            five[label] = (float(g.iloc[0].open), float(g.high.max()), float(g.low.min()), float(g.iloc[-1].close), float(g.volume.sum()))
        tp = (raw.high.to_numpy(float) + raw.low.to_numpy(float) + raw.close.to_numpy(float)) / 3.0
        cv = np.cumsum(tp * raw.volume.to_numpy(float))
        vv = np.cumsum(raw.volume.to_numpy(float))
        dvals = {}
        source_index = pd.DatetimeIndex(raw.source_timestamp)
        for label, bar in five.items():
            end = pd.Timestamp(f"{d.isoformat()} {label}", tz=IST) - pd.Timedelta(minutes=1)
            index = int(source_index.searchsorted(end, side="right") - 1)
            if index >= 0 and vv[index] > 0 and bar[3] > 0:
                proxy = float(cv[index] / vv[index])
                dvals[label] = (float(bar[3] / proxy - 1.0), proxy)
        frames[d] = {"date": d, "raw": raw, "five": five, "dvals": dvals, "excluded": excluded}
        previous = d
    return frames


def load_nifty() -> dict[date, dict[str, float]]:
    frame = pd.read_parquet(NIFTY, columns=["timestamp", "close"])
    frame["timestamp"] = pd.to_datetime(frame["timestamp"], utc=False)
    frame = frame[(frame.timestamp.dt.date >= WARM_START) & (frame.timestamp.dt.date <= DEV_END)]
    frame = frame[frame.timestamp.dt.date.map(regular_day)]
    return {d: {row.timestamp.strftime("%H:%M"): float(row.close) for row in group.sort_values("timestamp").itertuples()} for d, group in frame.groupby(frame.timestamp.dt.date, sort=True)}


def record_for(symbol, d, label, day, hist_dates, nifty):
    current = day["dvals"].get(label)
    bar = day["five"].get(label)
    prev5 = day["five"].get((pd.Timestamp(f"2000-01-01 {label}") - pd.Timedelta(minutes=5)).strftime("%H:%M"))
    prev30 = day["five"].get((pd.Timestamp(f"2000-01-01 {label}") - pd.Timedelta(minutes=30)).strftime("%H:%M"))
    n = nifty.get(d, {})
    nnow, n30 = n.get(label), n.get((pd.Timestamp(f"2000-01-01 {label}") - pd.Timedelta(minutes=30)).strftime("%H:%M"))
    if None in (current, bar, prev5, prev30, nnow, n30):
        return None
    hist = [x["dvals"][label][0] for x in hist_dates if not x["excluded"] and label in x["dvals"]]
    if len(hist) < 20:
        return {"stage": "LESS_THAN_20_HISTORY", "symbol": symbol, "date": d.isoformat(), "label": label, "history_dates": [x["date"].isoformat() for x in hist_dates]}
    D, proxy = current
    med = median(hist)
    mad = median([abs(float(v) - med) for v in hist])
    scale = max(1.4826 * mad, 0.0005)
    z = (D - med) / scale
    ret5 = bar[3] / prev5[3] - 1.0
    ret30 = (bar[3] / prev30[3] - 1.0) - (nnow / n30 - 1.0)
    robust = abs(z) >= 2.5
    deviation = abs(D) >= 0.004
    direction = 1 if robust and deviation and z <= -2.5 and ret5 > 0 and ret30 < 0 else -1 if robust and deviation and z >= 2.5 and ret5 < 0 and ret30 > 0 else 0
    return {"symbol": symbol, "date": d.isoformat(), "label": label, "direction": direction, "d_t": D, "proxy": proxy, "median": med, "mad": mad, "scale": scale, "robust_z": z, "ret5": ret5, "ret30_excess": ret30, "history_dates": [x["date"].isoformat() for x in hist_dates], "stage": "RAW_QUALIFYING_TRIGGER" if direction else "EVALUATION"}


def analyze(days_by_symbol, nifty, *, history_mode: str):
    funnel = Counter()
    stages = []
    triggers = []
    history_audit = Counter()
    first_divergence = None
    for symbol in SYMBOLS:
        days = days_by_symbol[symbol]
        all_dates = sorted(days)
        for d in all_dates:
            if not (DEV_START <= d <= DEV_END) or not regular_day(d):
                continue
            day = days[d]
            if day["excluded"] or not len(day["raw"]) or day["raw"].iloc[0].source_timestamp.strftime("%H:%M") != "09:15":
                continue
            if history_mode == "causal":
                # The frozen wording is "previous 20 eligible regular
                # sessions", not the last 20 calendar keys followed by a
                # filter.  Eligibility is label-specific because the same
                # clock D_t must exist as a complete observation.
                for label in LABELS:
                    eligible = [days[p] for p in reversed(all_dates) if p < d and not days[p]["excluded"] and label in days[p]["dvals"]][:20]
                    eligible.reverse()
                    row = record_for(symbol, d, label, day, eligible, nifty)
                    if row is None:
                        continue
                    funnel["RAW_EVALUATION_POINTS"] += 1
                    if row["stage"] == "LESS_THAN_20_HISTORY":
                        funnel["LESS_THAN_20_HISTORY"] += 1
                        continue
                    funnel["ROBUST_Z_THRESHOLD_HITS"] += int(abs(row["robust_z"]) >= 2.5)
                    funnel["DEVIATION_THRESHOLD_HITS"] += int(abs(row["d_t"]) >= 0.004)
                    if abs(row["robust_z"]) >= 2.5 and abs(row["d_t"]) >= 0.004:
                        funnel["RELATIVE_NIFTY_CONFIRMED_HITS"] += int((row["robust_z"] <= -2.5 and row["ret30_excess"] < 0) or (row["robust_z"] >= 2.5 and row["ret30_excess"] > 0))
                        funnel["TURNAROUND_CONFIRMED_HITS"] += int((row["robust_z"] <= -2.5 and row["ret5"] > 0 and row["ret30_excess"] < 0) or (row["robust_z"] >= 2.5 and row["ret5"] < 0 and row["ret30_excess"] > 0))
                    if row["direction"]:
                        funnel["RAW_QUALIFYING_TRIGGERS"] += 1
                        triggers.append(row)
                continue
            else:
                hist_candidates = [days[p] for p in all_dates][-20:]
                if any(x["date"] > d for x in hist_candidates):
                    history_audit["FUTURE_DAY_INCLUDED_COUNT"] += 1
            hist_candidates = hist_candidates[-20:]
            if any(x is day for x in hist_candidates):
                history_audit["CURRENT_DAY_INCLUDED_COUNT"] += 1
            for label in LABELS:
                row = record_for(symbol, d, label, day, hist_candidates, nifty)
                if row is None:
                    continue
                funnel["RAW_EVALUATION_POINTS"] += 1
                if row["stage"] == "LESS_THAN_20_HISTORY":
                    funnel["LESS_THAN_20_HISTORY"] += 1
                    continue
                funnel["ROBUST_Z_THRESHOLD_HITS"] += int(abs(row["robust_z"]) >= 2.5)
                funnel["DEVIATION_THRESHOLD_HITS"] += int(abs(row["d_t"]) >= 0.004)
                if abs(row["robust_z"]) >= 2.5 and abs(row["d_t"]) >= 0.004:
                    funnel["RELATIVE_NIFTY_CONFIRMED_HITS"] += int((row["robust_z"] <= -2.5 and row["ret30_excess"] < 0) or (row["robust_z"] >= 2.5 and row["ret30_excess"] > 0))
                    funnel["TURNAROUND_CONFIRMED_HITS"] += int((row["robust_z"] <= -2.5 and row["ret5"] > 0 and row["ret30_excess"] < 0) or (row["robust_z"] >= 2.5 and row["ret5"] < 0 and row["ret30_excess"] > 0))
                if row["direction"]:
                    funnel["RAW_QUALIFYING_TRIGGERS"] += 1
                    triggers.append(row)
    by_day = {}
    for row in triggers:
        by_day.setdefault((row["date"], row["symbol"]), []).append(row)
    first = []
    for key, rows in by_day.items():
        rows.sort(key=lambda x: x["label"])
        first.append(rows[0])
        if len(rows) > 1:
            funnel["SECOND_OR_LATER_TRIGGER_CANDIDATES"] += len(rows) - 1
            funnel["ISSUER_DAY_WITH_MULTIPLE_RAW_TRIGGERS"] += 1
    funnel["FIRST_TRIGGER_CANDIDATES"] = len(first)
    funnel["ISSUER_DAY_WITH_ANY_TRIGGER"] = len(by_day)
    funnel["STOP_DISTANCE_ADMISSIBLE_CANDIDATES"] = None
    # Entry geometry is intentionally reported as a bounded follow-up because
    # this compact arbitration pass does not retain the entire raw execution
    # path.  The trigger-level forensic packet remains complete.
    first.sort(key=lambda x: (x["date"], x["symbol"], x["label"], x["direction"]))
    return {"funnel": dict(funnel), "triggers": first, "history_audit": dict(history_audit), "trigger_hash": digest(first)}


def main():
    days = {symbol: compact_symbol(symbol) for symbol in SYMBOLS}
    nifty = load_nifty()
    causal = analyze(days, nifty, history_mode="causal")
    noncausal = analyze(days, nifty, history_mode="reference_future_window")
    output = {"contract": {"history": "previous 20 eligible regular sessions; current and future excluded", "labels": LABELS, "source": "user-supplied original V4 Route-B preregistration text and committed config"}, "causal": causal, "reference_future_window": noncausal, "source_hashes": {"strategy_config": hashlib.sha256((REPO / "config/v4_s2_bar_vwap_extreme_reversion_v1.json").read_bytes()).hexdigest(), "route_program": hashlib.sha256((REPO / "config/v4_route_b_program.json").read_bytes()).hexdigest()}}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(canonical(output), sort_keys=True, separators=(",", ":")), encoding="utf-8")
    print(json.dumps({"causal": causal["funnel"], "reference_future_window": noncausal["funnel"], "out": str(OUT)}, sort_keys=True))


if __name__ == "__main__":
    main()
