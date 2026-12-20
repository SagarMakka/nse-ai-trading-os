"""Representative development-slice crash/duplicate/late replay audit."""
from __future__ import annotations

import pickle
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from nse_v2.v4_s2_shadow import Bar, S2ShadowRuntime

REPO = Path(__file__).resolve().parents[1]
CACHE = REPO / "artifacts/v4_s2_full_replay/prepared_corpus_causal_startlabel.pkl"
SYMBOLS = ["HDFCBANK", "RELIANCE", "ICICIBANK", "SBIN", "BHARTIARTL", "INFY", "BSE", "VEDL", "ETERNAL", "TCS", "LT", "M&M", "BEL", "ADANIPOWER", "TATASTEEL", "MARUTI", "INDIGO", "HINDALCO", "IDEA", "ITC"]
LABELS = [f"{h:02d}:{m:02d}" for h in range(10, 14) for m in range(0, 60, 5) if not (h == 13 and m > 30)]


def make_runtime(path, history, nifty):
    return S2ShadowRuntime(path, SYMBOLS, history, nifty, persist_evidence=False)


def rows_for(days, d):
    rows = []
    for symbol in SYMBOLS:
        item = days[symbol].get(d)
        if not item or item["excluded"]:
            continue
        for row in item["raw"].itertuples(index=False):
            ts = row.source_timestamp.to_pydatetime()
            rows.append(Bar(symbol, d, ts, float(row.open), float(row.high), float(row.low), float(row.close), float(row.volume), ts + timedelta(minutes=1), ts + timedelta(minutes=1)))
    return sorted(rows, key=lambda x: (x.source_timestamp, x.symbol))


def history_for(days, d):
    history = {s: {} for s in SYMBOLS}
    for symbol in SYMBOLS:
        prior = sorted(p for p in days[symbol] if p < d)
        for label in LABELS:
            values = []
            for p in reversed(prior):
                item = days[symbol][p]
                if item["excluded"] or label not in item["dvals"]:
                    continue
                values.append(item["dvals"][label][0])
                if len(values) == 20:
                    break
            values.reverse()
            if len(values) == 20:
                history[symbol][label] = values
    return history


def normalized(runtime):
    return [x.__dict__ for x in runtime.fills]


def main():
    with CACHE.open("rb") as handle:
        days, nifty = pickle.load(handle)
    all_days = sorted(set().union(*(set(v) for v in days.values())))
    selected = [date(2022, 7, 1), all_days[len(all_days) // 2], date(2026, 7, 9)]
    results = []
    for index, d in enumerate(selected):
        history = history_for(days, d)
        rows = rows_for(days, d)
        clean = make_runtime(REPO / "artifacts/v4_s2_full_replay/resilience_clean" / str(d), history, nifty.get(d, {}))
        clean.start_session(d, economic_signal_eligible=True)
        for row in rows:
            clean.ingest(row)
        clean_summary = clean.finalize()
        crash = make_runtime(REPO / "artifacts/v4_s2_full_replay/resilience_crash" / str(d), history, nifty.get(d, {}))
        crash.start_session(d, economic_signal_eligible=True)
        cut = len(rows) // 2
        for row in rows[:cut]:
            crash.ingest(row)
        restored = make_runtime(REPO / "artifacts/v4_s2_full_replay/resilience_restored" / str(d), history, nifty.get(d, {}))
        restored.restore(crash.snapshot())
        for row in rows[cut:]:
            restored.ingest(row)
        restored_summary = restored.finalize()
        duplicate = make_runtime(REPO / "artifacts/v4_s2_full_replay/resilience_duplicate" / str(d), history, nifty.get(d, {}))
        duplicate.start_session(d, economic_signal_eligible=True)
        for row in rows:
            duplicate.ingest(row)
            if row.symbol == SYMBOLS[0] and row.source_timestamp.minute == 30:
                duplicate.ingest(row)
        duplicate_summary = duplicate.finalize()
        results.append({"date": d.isoformat(), "rows": len(rows), "clean_trades": len(clean.fills), "restored_trades": len(restored.fills), "clean_end_nav": clean_summary["end_nav"], "restored_end_nav": restored_summary["end_nav"], "crash_recovery_equal": normalized(clean) == normalized(restored) and clean_summary["end_nav"] == restored_summary["end_nav"], "duplicate_incident": any(x["type"] == "DUPLICATE_BAR" for x in duplicate_summary["execution_incidents"]), "duplicate_trade_count": len(duplicate.fills), "clean_trade_count": len(clean.fills)})
    print({"slices": results, "crash_recovery_parity": all(x["crash_recovery_equal"] for x in results), "duplicate_replay_parity": all(x["duplicate_incident"] and x["duplicate_trade_count"] == x["clean_trade_count"] for x in results)})


if __name__ == "__main__":
    main()
