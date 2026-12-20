"""Rebuild the replay cache after the timestamp-unit correction.

The source cache is an unsealed generated derivative.  Raw bars are retained,
but D_t and NIFTY completed-label mappings are recomputed with explicit
timezone-aware datetime indexing.  No strategy or source data is changed.
"""
from __future__ import annotations

import pickle
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd

SRC = Path(r"C:\NSE2-CP5\prepared_corpus_causal_startlabel_pre_timestamp_fix.pkl")
DST = Path("artifacts/v4_s2_full_replay/prepared_corpus_causal_startlabel.pkl")


def rebuild_dvals(item: dict) -> None:
    raw = item["raw"]
    source_index = pd.DatetimeIndex(raw.source_timestamp)
    typical = (raw.high + raw.low + raw.close) / 3.0
    pv = (typical * raw.volume).cumsum()
    volume = raw.volume.cumsum()
    dvals = {}
    five = {}
    for label, bar in item["five"].items():
        # The generated source cache predates the exact-five filter.  Retain
        # only complete buckets, matching the frozen canonicalization rule.
        ts = pd.Timestamp(f"{item['raw'].iloc[0].source_timestamp.date()} {label}", tz="Asia/Kolkata")
        starts = raw[(raw.source_timestamp >= ts - pd.Timedelta(minutes=5)) & (raw.source_timestamp < ts)]
        if len(starts) != 5:
            continue
        five[label] = bar
        i = int(source_index.searchsorted(ts - pd.Timedelta(minutes=1), side="right") - 1)
        if i >= 0 and volume.iloc[i] > 0:
            proxy = float(pv.iloc[i] / volume.iloc[i])
            if float(bar[3]) > 0:
                dvals[label] = (float(bar[3] / proxy - 1.0), proxy)
    item["five"] = five
    item["dvals"] = dvals


def shift_nifty(old: dict) -> dict:
    # The preserved source cache was produced after the parity harness began
    # emitting completed-label keys.  Detect that state so this repair does
    # not shift an already-correct mapping a second time.
    sample = next(iter(next(iter(old.values())).keys()), None) if old else None
    if sample == "09:20":
        return old
    out = {}
    for day, values in old.items():
        shifted = {}
        for label, close in values.items():
            stamp = datetime.strptime(label, "%H:%M") + timedelta(minutes=5)
            shifted[stamp.strftime("%H:%M")] = close
        out[day] = shifted
    return out


def main() -> None:
    with SRC.open("rb") as handle:
        days, nifty = pickle.load(handle)
    for symbol_days in days.values():
        for item in symbol_days.values():
            rebuild_dvals(item)
    DST.parent.mkdir(parents=True, exist_ok=True)
    with DST.open("wb") as handle:
        pickle.dump((days, shift_nifty(nifty)), handle, protocol=pickle.HIGHEST_PROTOCOL)
    print({"output": str(DST), "symbols": len(days)})


if __name__ == "__main__":
    main()
