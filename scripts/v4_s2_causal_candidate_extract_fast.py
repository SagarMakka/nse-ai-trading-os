"""Fast, independent audit extraction of the repaired causal S2 candidate set.

This is an arbitration utility, not a new strategy implementation.  It uses
the frozen corpus loader and reproduces the repaired S2 semantics with an
explicit per-symbol, per-clock causal history queue so that the audit does
not require the quadratic history scan in the production screen.
"""
from __future__ import annotations

import json
import sys
from collections import defaultdict
from datetime import time
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from nse_v2.v4_route_b_screen import (  # noqa: E402
    DEV_END,
    DEV_START,
    _bar,
    _canonical,
    _nclose,
    assert_economic_access_allowed,
    load_corpus,
    regular_day,
)

ROOT = Path(r"C:\NSE2-CP5")
REPO = Path(__file__).resolve().parents[1]
OUT = REPO / "artifacts/v4_s2_arbitration/repaired_reference_candidates.json"
FUNNEL_OUT = REPO / "artifacts/v4_s2_arbitration/repaired_reference_funnel.json"
LABELS = [
    f"{h:02d}:{m:02d}"
    for h in range(10, 14)
    for m in range(0, 60, 5)
    if not (h == 13 and m > 30)
]


def _dvals(day):
    if day.raw.empty or day.excluded:
        return {}
    raw = day.raw.reset_index(drop=True)
    typical = (raw.high + raw.low + raw.close) / 3.0
    pv = (typical * raw.volume).cumsum()
    vv = raw.volume.cumsum()
    source_index = pd.DatetimeIndex(raw.source_timestamp)
    result = {}
    for ts, bar in day.bars.iterrows():
        i = int(source_index.searchsorted(ts - pd.Timedelta(minutes=1), side="right") - 1)
        if i >= 0 and vv.iloc[i] > 0 and float(bar.close) > 0:
            proxy = float(pv.iloc[i] / vv.iloc[i])
            result[ts.strftime("%H:%M")] = (float(bar.close / proxy - 1.0), proxy)
    return result


def _bar_map(day):
    return {ts.strftime("%H:%M"): row for ts, row in day.bars.iterrows()}


def main() -> None:
    assert_economic_access_allowed(REPO)
    frames, nifty, _ = load_corpus(ROOT)
    output = []
    funnel = defaultdict(int)
    history_membership = []

    for symbol in sorted(frames):
        days = frames[symbol]
        dates = sorted(days)
        history = {label: [] for label in LABELS}
        for d in dates:
            day = days[d]
            if not (DEV_START <= d <= DEV_END) or not regular_day(d):
                # Historical values are still built outside the development
                # window for warm-up, but no development evaluation occurs.
                if not day.excluded:
                    dv = _dvals(day)
                    for label, value in dv.items():
                        history.setdefault(label, []).append((d, value[0]))
                continue
            if day.excluded or day.raw.empty or day.raw.iloc[0].source_timestamp.strftime("%H:%M") != "09:15":
                if not day.excluded:
                    dv = _dvals(day)
                    for label, value in dv.items():
                        history.setdefault(label, []).append((d, value[0]))
                continue
            bars = _bar_map(day)
            current = _dvals(day)
            nopen = _nclose(nifty, d, "09:20")
            # The production screen requires an available NIFTY opening row;
            # this equivalent lookup is the close of the 09:15 start-labelled
            # source bar and is only used as an availability guard.
            nopen_available = nifty.get(d) is not None and not nifty[d].empty and any(
                ts.time() == time(9, 15) for ts in nifty[d].index
            )
            for label in LABELS:
                b = bars.get(label)
                prev5 = bars.get((pd.Timestamp(f"2000-01-01 {label}") - pd.Timedelta(minutes=5)).strftime("%H:%M"))
                prev30 = bars.get((pd.Timestamp(f"2000-01-01 {label}") - pd.Timedelta(minutes=30)).strftime("%H:%M"))
                if b is None or prev5 is None or prev30 is None or not nopen_available:
                    continue
                current_value = current.get(label)
                if current_value is None:
                    continue
                prior = history[label][-20:]
                if len(prior) < 20:
                    funnel["LESS_THAN_20_HISTORY"] += 1
                    continue
                funnel["RAW_EVALUATION_POINTS"] += 1
                hist_values = np.asarray([x[1] for x in prior], dtype=float)
                D, proxy = current_value
                median = float(np.median(hist_values))
                mad = float(np.median(np.abs(hist_values - median)))
                scale = max(1.4826 * mad, 0.0005)
                z = (D - median) / scale
                ret5 = float(b.close / prev5.close - 1.0)
                nnow = _nclose(nifty, d, label)
                n30 = _nclose(nifty, d, (pd.Timestamp(f"2000-01-01 {label}") - pd.Timedelta(minutes=30)).strftime("%H:%M"))
                if nnow is None or n30 is None:
                    continue
                ret30 = float(b.close / prev30.close - 1.0) - (nnow / n30 - 1.0)
                robust = abs(z) >= 2.5
                deviation = abs(D) >= 0.004
                funnel["ROBUST_Z_THRESHOLD_HITS"] += int(robust)
                funnel["DEVIATION_THRESHOLD_HITS"] += int(deviation)
                if robust and deviation:
                    funnel["RELATIVE_NIFTY_CONFIRMED_HITS"] += int((z <= -2.5 and ret30 < 0) or (z >= 2.5 and ret30 > 0))
                    funnel["TURNAROUND_CONFIRMED_HITS"] += int((z <= -2.5 and ret5 > 0 and ret30 < 0) or (z >= 2.5 and ret5 < 0 and ret30 > 0))
                direction = 1 if robust and deviation and z <= -2.5 and ret5 > 0 and ret30 < 0 else -1 if robust and deviation and z >= 2.5 and ret5 < 0 and ret30 > 0 else 0
                if direction:
                    funnel["RAW_QUALIFYING_TRIGGERS"] += 1
                    output.append({
                        "day": d.isoformat(), "symbol": symbol, "direction": direction,
                        "signal": label, "proxy": proxy, "d_t": D,
                        "median": median, "mad": mad, "scale": scale,
                        "robust_z": z, "ret5": ret5, "ret30_excess": ret30,
                        "history_dates": [x[0].isoformat() for x in prior],
                    })
                    history_membership.append({"date": d.isoformat(), "symbol": symbol, "label": label, "history_dates": [x[0].isoformat() for x in prior]})
            # Current-day values become eligible only for later dates.
            for label, value in current.items():
                history.setdefault(label, []).append((d, value[0]))

    by_key = {}
    for row in output:
        by_key.setdefault((row["day"], row["symbol"]), []).append(row)
    first = []
    for key, rows in by_key.items():
        rows.sort(key=lambda x: (x["signal"], x["direction"]))
        first.append(rows[0])
        if len(rows) > 1:
            funnel["SECOND_OR_LATER_TRIGGER_CANDIDATES"] += len(rows) - 1
            funnel["ISSUER_DAY_WITH_MULTIPLE_RAW_TRIGGERS"] += 1
    first.sort(key=lambda x: (x["day"], x["symbol"], x["signal"], x["direction"]))
    funnel["FIRST_TRIGGER_CANDIDATES"] = len(first)
    funnel["ISSUER_DAY_WITH_ANY_TRIGGER"] = len(by_key)
    funnel["STOP_DISTANCE_ADMISSIBLE_CANDIDATES"] = None
    OUT.write_text(json.dumps(first, sort_keys=True, separators=(",", ":")), encoding="utf-8")
    FUNNEL_OUT.write_text(json.dumps(dict(funnel), sort_keys=True, indent=2), encoding="utf-8")
    print(json.dumps({"count": len(first), "funnel": dict(funnel), "output": str(OUT)}, sort_keys=True))


if __name__ == "__main__":
    main()
