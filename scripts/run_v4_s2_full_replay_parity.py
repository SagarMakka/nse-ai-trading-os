"""Sequential full-corpus parity replay for the frozen S2 runtime.

This intentionally has a separate data-preparation path from the live state
machine.  It reads only the accepted unsealed 20-stock corpus, feeds the
runtime one session at a time, and writes a compact parity artifact rather
than a second multi-gigabyte raw archive.
"""
from __future__ import annotations

import hashlib
import json
import math
import pickle
import sys
from dataclasses import asdict
from datetime import date, time, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from nse_v2.cp5_freeze import KNOWN_CLOSURES, OFFICIAL_HOLIDAYS, SPECIAL_SESSIONS  # noqa: E402
from nse_v2.v4_s2_shadow import Bar, S2ShadowRuntime, canonical_json, sha256_bytes  # noqa: E402

ROOT = Path(r"C:\NSE2-CP5")
REPO = Path(__file__).resolve().parents[1]
OUT = REPO / "artifacts/v4_s2_full_replay/parity.json"
SYMBOLS = ["HDFCBANK", "RELIANCE", "ICICIBANK", "SBIN", "BHARTIARTL", "INFY", "BSE", "VEDL", "ETERNAL", "TCS", "LT", "M&M", "BEL", "ADANIPOWER", "TATASTEEL", "MARUTI", "INDIGO", "HINDALCO", "IDEA", "ITC"]
START = date(2021, 10, 8)
END = date(2026, 7, 9)
DEV_START = date(2022, 7, 1)
IST = "Asia/Kolkata"


def regular_day(d: date) -> bool:
    return d.weekday() < 5 and d not in OFFICIAL_HOLIDAYS and d not in KNOWN_CLOSURES and d not in SPECIAL_SESSIONS


def norm(value):
    if hasattr(value, "item"):
        try:
            return value.item()
        except Exception:
            pass
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return value


def hash_obj(value) -> str:
    def clean(item):
        if isinstance(item, dict):
            return {str(k): clean(v) for k, v in item.items()}
        if isinstance(item, (list, tuple)):
            return [clean(v) for v in item]
        return norm(item)
    return sha256_bytes(canonical_json(clean(value)))


def labels() -> list[str]:
    return [f"{h:02d}:{m:02d}" for h in range(10, 14) for m in range(0, 60, 5) if not (h == 13 and m > 30)]


def prepare_symbol(symbol: str) -> dict[date, dict]:
    base = ROOT / "data/processed/cp5_20_v1/parquet" / symbol
    x = pd.concat([pd.read_parquet(p, columns=["source_timestamp", "open", "high", "low", "close", "volume"]) for p in sorted(base.glob("*.parquet"))], ignore_index=True)
    x["source_timestamp"] = pd.to_datetime(x["source_timestamp"], utc=False)
    x = x[(x.source_timestamp.dt.date >= START) & (x.source_timestamp.dt.date <= END)]
    x = x[(x.source_timestamp.dt.time >= time(9, 15)) & (x.source_timestamp.dt.time <= time(15, 29))]
    x = x[x.source_timestamp.dt.date.map(regular_day)].sort_values("source_timestamp")
    result: dict[date, dict] = {}
    previous: date | None = None
    for d, group in x.groupby(x.source_timestamp.dt.date, sort=True):
        raw = group.drop_duplicates("source_timestamp").reset_index(drop=True)
        excluded = False
        if previous is not None and not raw.empty and not result[previous]["raw"].empty:
            excluded = abs(float(raw.iloc[0].open / result[previous]["raw"].iloc[-1].close - 1.0)) > 0.25
        bucket = ((raw.source_timestamp.dt.hour * 60 + raw.source_timestamp.dt.minute) - 555) // 5
        valid = raw[(bucket >= 0) & (bucket <= 74)].copy()
        valid["bucket"] = bucket[(bucket >= 0) & (bucket <= 74)]
        grouped = valid.groupby("bucket", sort=True, observed=True)
        five: dict[str, tuple[float, float, float, float, float]] = {}
        for _, g in grouped:
            g = g.sort_values("source_timestamp")
            if len(g) != 5:
                continue
            ts = g.iloc[-1].source_timestamp + pd.Timedelta(minutes=1)
            five[ts.strftime("%H:%M")] = (float(g.iloc[0].open), float(g.high.max()), float(g.low.min()), float(g.iloc[-1].close), float(g.volume.sum()))
        tp = (raw.high.to_numpy(float) + raw.low.to_numpy(float) + raw.close.to_numpy(float)) / 3.0
        cv = np.cumsum(tp * raw.volume.to_numpy(float))
        vv = np.cumsum(raw.volume.to_numpy(float))
        dvals: dict[str, tuple[float, float]] = {}
        source_index = pd.DatetimeIndex(raw.source_timestamp)
        for label, bar in five.items():
            end_ts = pd.Timestamp(f"{d.isoformat()} {label}", tz=IST) - pd.Timedelta(minutes=1)
            i = int(source_index.searchsorted(end_ts, side="right") - 1)
            if i >= 0 and vv[i] > 0:
                vwap = float(cv[i] / vv[i])
                dvals[label] = (float(bar[3] / vwap - 1.0), vwap)
        result[d] = {"raw": raw, "five": five, "dvals": dvals, "excluded": excluded, "previous": previous}
        previous = d
    return result


def prepare_nifty() -> dict[date, dict[str, float]]:
    x = pd.read_parquet(ROOT / "data/g3_f1/normalized/NIFTY50.parquet", columns=["timestamp", "close"])
    x["timestamp"] = pd.to_datetime(x["timestamp"], utc=False)
    x = x[(x.timestamp.dt.date >= START) & (x.timestamp.dt.date <= END)]
    x = x[x.timestamp.dt.date.map(regular_day)]
    # NIFTY normalized bars are start-labelled.  A completed observation
    # labelled 10:00 uses the 09:55 source bar's close, not the 10:00 source
    # row.  Keeping this mapping explicit prevents future-index leakage.
    return {
        d: {
            (r.timestamp + pd.Timedelta(minutes=5)).strftime("%H:%M"): float(r.close)
            for r in g.sort_values("timestamp").itertuples()
        }
        for d, g in x.groupby(x.timestamp.dt.date, sort=True)
    }


def reference_candidates(days_by_symbol: dict[str, dict[date, dict]], nifty: dict[date, dict[str, float]]) -> list[dict]:
    out = []
    for d in sorted(set().union(*(set(v) for v in days_by_symbol.values()))):
        if not (DEV_START <= d <= END and regular_day(d)):
            continue
        n = nifty.get(d, {})
        # ``nifty`` is keyed by completed labels; the 09:15 source bar is
        # available under its completed label 09:20.  Only use this as the
        # opening-row availability guard.
        nopen = n.get("09:20")
        if nopen is None:
            continue
        for symbol in SYMBOLS:
            day = days_by_symbol[symbol].get(d)
            if not day or day["excluded"] or not day["raw"].size or day["raw"].iloc[0].source_timestamp.strftime("%H:%M") != "09:15":
                continue
            for label in labels():
                b = day["five"].get(label)
                last = day["five"].get((pd.Timestamp(f"2000-01-01 {label}") - pd.Timedelta(minutes=5)).strftime("%H:%M"))
                prior30 = day["five"].get((pd.Timestamp(f"2000-01-01 {label}") - pd.Timedelta(minutes=30)).strftime("%H:%M"))
                current = day["dvals"].get(label)
                nnow = n.get(label)
                n30 = n.get((pd.Timestamp(f"2000-01-01 {label}") - pd.Timedelta(minutes=30)).strftime("%H:%M"))
                if None in (b, last, prior30, current, nnow, n30):
                    continue
                prior_dates = []
                for p in reversed(sorted(days_by_symbol[symbol])):
                    if p >= d:
                        continue
                    item = days_by_symbol[symbol][p]
                    if item["excluded"] or label not in item["dvals"]:
                        continue
                    prior_dates.append(p)
                    if len(prior_dates) == 20:
                        break
                prior_dates.reverse()
                hist = [days_by_symbol[symbol][p]["dvals"][label][0] for p in prior_dates]
                if len(hist) < 20:
                    continue
                D, target = current
                med = float(np.median(hist))
                scale = max(1.4826 * float(np.median(np.abs(np.asarray(hist) - med))), 0.0005)
                z = (D - med) / scale
                ret5 = b[3] / last[3] - 1.0
                ret30 = (b[3] / prior30[3] - 1.0) - (nnow / n30 - 1.0)
                direction = 1 if abs(z) >= 2.5 and abs(D) >= .004 and z <= -2.5 and ret5 > 0 and ret30 < 0 else -1 if abs(z) >= 2.5 and abs(D) >= .004 and z >= 2.5 and ret5 < 0 and ret30 > 0 else 0
                if direction:
                    out.append({"day": d, "symbol": symbol, "direction": direction, "signal": label, "target": target, "priority": (abs(z), abs(D)), "d_t": D, "robust_z": z, "signal_close": b[3], "ret5": ret5, "ret30_excess": ret30})
                    break
    return out


def replay(days_by_symbol: dict[str, dict[date, dict]], nifty: dict[date, dict[str, float]], namespace: Path) -> tuple[list[dict], list[dict], list[dict]]:
    dates = sorted(d for d in set().union(*(set(v) for v in days_by_symbol.values())) if DEV_START <= d <= END and regular_day(d))
    history: dict[str, dict[str, list[float]]] = {s: {} for s in SYMBOLS}
    nav = 1_000_000.0
    candidates, fills, daily = [], [], []
    for d in dates:
        for symbol in SYMBOLS:
            prior_dates = sorted(p for p in days_by_symbol[symbol] if p < d)
            for label in labels():
                values = []
                for p in reversed(prior_dates):
                    item = days_by_symbol[symbol][p]
                    if item["excluded"] or label not in item["dvals"]:
                        continue
                    values.append(item["dvals"][label][0])
                    if len(values) == 20:
                        break
                values.reverse()
                if len(values) == 20:
                    history[symbol][label] = values
        runtime = S2ShadowRuntime(namespace, SYMBOLS, history, dict(nifty.get(d, {})), initial_nav=nav, persist_evidence=False)
        runtime.start_session(d, economic_signal_eligible=True)
        bars = []
        for symbol in SYMBOLS:
            info = days_by_symbol[symbol].get(d)
            if not info or info["excluded"]:
                continue
            for row in info["raw"].itertuples(index=False):
                ts = row.source_timestamp.to_pydatetime()
                receipt = ts + timedelta(minutes=1)
                bars.append(Bar(symbol, d, ts, float(row.open), float(row.high), float(row.low), float(row.close), float(row.volume), receipt, receipt))
        for bar in sorted(bars, key=lambda b: (b.source_timestamp, b.symbol)):
            runtime.ingest(bar)
        summary = runtime.finalize(); daily.append(summary)
        candidates.extend(runtime.candidates)
        fills.extend(asdict(x) for x in runtime.fills)
        nav = runtime.nav
    return candidates, fills, daily


def main() -> None:
    cache = REPO / "artifacts/v4_s2_full_replay/prepared_corpus_causal_startlabel.pkl"
    if cache.exists():
        with cache.open("rb") as handle:
            days_by_symbol, nifty = pickle.load(handle)
    else:
        days_by_symbol = {s: prepare_symbol(s) for s in SYMBOLS}
        nifty = prepare_nifty()
        cache.parent.mkdir(parents=True, exist_ok=True)
        with cache.open("wb") as handle:
            pickle.dump((days_by_symbol, nifty), handle, protocol=pickle.HIGHEST_PROTOCOL)
    ref_candidates = reference_candidates(days_by_symbol, nifty)
    ns = REPO / "artifacts/v4_s2_full_replay/live_loop_evidence"
    ns.mkdir(parents=True, exist_ok=True)
    live_candidates, live_fills, daily = replay(days_by_symbol, nifty, ns)
    # Prior pre-correction ledgers remain preserved as historical evidence, but
    # cannot be used as the current canonical ledger after the timestamp-unit
    # and causal-history corrections.  The timestamp-corrected recertification
    # ledger is the only reference used for this replay.
    # The causal recertification produced before the source-timestamp unit
    # correction is superseded.  Arbitration must compare against the
    # timestamp-corrected frozen-spec development ledger.
    old = json.loads((ROOT / "routeb_s2_timestampfixed_recertification.json").read_text(encoding="utf-8"))
    ref_trades = old["result"].get("trade_ledger", [])
    def candidate_key(x):
        return (str(x["day"]), x["symbol"], x["signal"], int(x["direction"]))
    def live_candidate_key(x):
        session_value = x["session_date"].isoformat() if hasattr(x["session_date"], "isoformat") else str(x["session_date"])
        signal_value = x["signal_timestamp"].isoformat() if hasattr(x["signal_timestamp"], "isoformat") else str(x["signal_timestamp"])
        return (session_value, x["symbol"], signal_value[11:16], int(x["direction"]))
    ref_set = {candidate_key(x) for x in ref_candidates}; live_set = {live_candidate_key(x) for x in live_candidates}
    # Preserve the full key-bearing ledgers for first-divergence arbitration;
    # aggregate counts alone cannot distinguish a timestamp or history bug.
    ledger_dir = REPO / "artifacts/v4_s2_full_replay"
    ledger_dir.mkdir(parents=True, exist_ok=True)
    (ledger_dir / "canonical_candidates.json").write_text(json.dumps(sorted(ref_candidates, key=candidate_key), sort_keys=True, separators=(",", ":"), default=norm), encoding="utf-8")
    (ledger_dir / "live_loop_candidates.json").write_text(json.dumps(sorted(live_candidates, key=live_candidate_key), sort_keys=True, separators=(",", ":"), default=norm), encoding="utf-8")
    (ledger_dir / "live_loop_execution.json").write_text(json.dumps(live_fills, sort_keys=True, separators=(",", ":"), default=norm), encoding="utf-8")
    (ledger_dir / "live_loop_daily_nav.json").write_text(json.dumps(daily, sort_keys=True, separators=(",", ":"), default=norm), encoding="utf-8")
    candidate_matches = len(ref_set & live_set)
    ref_trade_keys = {(str(x.get("day")), x["symbol"], str(x["entry_ts"]), str(x["exit_ts"]), int(x["direction"]), int(x["qty"])) for x in ref_trades}
    live_trade_keys = {(x["session_date"].isoformat(), x["symbol"], x["entry_timestamp"].isoformat(), x["exit_timestamp"].isoformat(), int(x["direction"]), int(x["quantity"])) for x in live_fills}
    trade_matches = len(ref_trade_keys & live_trade_keys)
    payload = {
        "reference_implementation_commit": "f61874fdc9452a0f969dbbf394ebe3513dab4864",
        "reference_strategy_hash": "a9c2cf88d59e161c00773f053a2d7762a8102b7d24f238714931ac8b050357c2",
        "reference_ledger_hash": hash_obj(ref_trades),
        "reference_candidate_count": len(ref_candidates),
        "live_loop_candidate_count": len(live_candidates),
        "candidate_identity_match_count": candidate_matches,
        "candidate_mismatch_count": len(ref_set ^ live_set),
        "reference_trade_count": len(ref_trades),
        "live_loop_trade_count": len(live_fills),
        "trade_identity_match_count": trade_matches,
        "trade_mismatch_count": len(ref_trade_keys ^ live_trade_keys),
        "reference_end_nav": old["result"].get("final_nav"),
        "live_loop_end_nav": daily[-1]["end_nav"] if daily else None,
        "daily_count": len(daily),
        "reference_candidates_hash": hash_obj(sorted(ref_candidates, key=candidate_key)),
        "live_candidates_hash": hash_obj(sorted(live_candidates, key=live_candidate_key)),
        "reference_execution_hash": hash_obj(ref_trades),
        "live_execution_hash": hash_obj(live_fills),
        "live_daily_hash": hash_obj(daily),
        "sealed_source_file_reads": 0,
        "sealed_period_redownloads_for_warmup": 0,
        "sealed_economic_content_accessed": "NO",
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(payload, sort_keys=True, separators=(",", ":")), encoding="utf-8")
    print(json.dumps(payload, sort_keys=True))


if __name__ == "__main__":
    main()
