"""Frozen Route-B five-strategy development screen.

This module is intentionally result-blind until ``run`` is called.  It reads
only the accepted pre-cutoff corpus, verifies the committed specification
hashes, and never traverses the sealed tree.
"""
from __future__ import annotations

import gc, hashlib, json, math, subprocess
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from .cp5_freeze import SPECIAL_SESSIONS, OFFICIAL_HOLIDAYS, KNOWN_CLOSURES
from .v4_route_b_controls import symmetric_target_stop

ZONE = "Asia/Kolkata"
SYMBOLS = ["HDFCBANK","RELIANCE","ICICIBANK","SBIN","BHARTIARTL","INFY","BSE","VEDL","ETERNAL","TCS","LT","M&M","BEL","ADANIPOWER","TATASTEEL","MARUTI","INDIGO","HINDALCO","IDEA","ITC"]
STRATEGIES = [
    ("S1", "V4_S1_ORB_RVOL_CONTINUATION_V1", "config/v4_s1_orb_rvol_continuation_v1.json"),
    ("S2", "V4_S2_BAR_VWAP_EXTREME_REVERSION_V1", "config/v4_s2_bar_vwap_extreme_reversion_v1.json"),
    ("S3", "V4_S3_CROSS_SECTIONAL_RELATIVE_STRENGTH_V1", "config/v4_s3_cross_sectional_relative_strength_v1.json"),
    ("S4", "V4_S4_OPENING_GAP_FADE_V1", "config/v4_s4_opening_gap_fade_v1.json"),
    ("S5", "V4_S5_LATE_DAY_INTRADAY_MOMENTUM_V1", "config/v4_s5_late_day_intraday_momentum_v1.json"),
]
DEV_START, DEV_END = date(2022,7,1), date(2026,7,9)
WARM_START = date(2021,10,8)
NAV0 = 1_000_000.0
IST = "Asia/Kolkata"

def canonical_json(v: Any) -> bytes:
    return json.dumps(v, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()

def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()

def spec_hashes(repo: Path) -> dict[str, str]:
    out = {"program": sha256_file(repo / "config/v4_route_b_program.json")}
    for short, _, rel in STRATEGIES:
        out[short] = sha256_file(repo / rel)
    return out

def assert_economic_access_allowed(repo: Path) -> dict[str, str]:
    """Hard pre-result lock.  A hash mismatch is a fatal error."""
    if any(p.lower() == "sealed" for p in repo.resolve().parts):
        raise RuntimeError("sealed path is forbidden")
    lock = repo / "config/v4_route_b_lock.json"
    if not lock.exists():
        raise RuntimeError("Route-B preregistration lock is absent")
    frozen = json.loads(lock.read_text(encoding="utf-8"))
    actual = spec_hashes(repo)
    if actual != frozen.get("spec_hashes"):
        raise RuntimeError(f"frozen specification hash mismatch: {actual} != {frozen.get('spec_hashes')}")
    commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip()
    if not frozen.get("preregistration_commit") or not subprocess.run(["git", "merge-base", "--is-ancestor", frozen["preregistration_commit"], commit], cwd=repo).returncode == 0:
        raise RuntimeError("economic access requires committed preregistration ancestry")
    if subprocess.check_output(["git", "status", "--porcelain"], cwd=repo, text=True).strip():
        raise RuntimeError("working tree must be clean before economic access")
    return actual

def regular_day(d: date) -> bool:
    return d.weekday() < 5 and d not in OFFICIAL_HOLIDAYS and d not in KNOWN_CLOSURES and d not in SPECIAL_SESSIONS

def dt_for(d: date, hhmm: str) -> pd.Timestamp:
    return pd.Timestamp(f"{d.isoformat()} {hhmm}", tz=IST)

@dataclass
class Day:
    raw: pd.DataFrame
    bars: pd.DataFrame
    prev: date | None
    excluded: bool

def _canonical(raw: pd.DataFrame) -> pd.DataFrame:
    if raw.empty: return pd.DataFrame()
    x = raw.copy()
    x["bucket"] = ((x["source_timestamp"].dt.hour * 60 + x["source_timestamp"].dt.minute) - 555) // 5
    x = x[(x.bucket >= 0) & (x.bucket <= 74)]
    if x.empty: return x
    g = x.groupby("bucket", sort=True, observed=True)
    x = x.groupby("bucket", sort=True, observed=True).filter(lambda group: len(group) == 5)
    if x.empty: return x
    g = x.groupby("bucket", sort=True, observed=True)
    y = g.agg(open=("open","first"), high=("high","max"), low=("low","min"), close=("close","last"), volume=("volume","sum"), last_source=("source_timestamp","max"))
    y["timestamp"] = y["last_source"] + pd.Timedelta(minutes=1)
    y = y.set_index("timestamp").sort_index()
    return y[["open","high","low","close","volume"]]

def load_corpus(root: Path) -> tuple[dict[str, dict[date, Day]], dict[date, pd.DataFrame], dict[date, pd.DataFrame]]:
    base = root / "data/processed/cp5_20_v1/parquet"
    frames: dict[str, dict[date, Day]] = {}
    for symbol in SYMBOLS:
        parts = sorted((base / symbol).glob("*.parquet"))
        if not parts: raise RuntimeError(f"missing corpus for {symbol}")
        x = pd.concat([pd.read_parquet(p, columns=["source_timestamp","open","high","low","close","volume"]) for p in parts], ignore_index=True)
        x["source_timestamp"] = pd.to_datetime(x["source_timestamp"], utc=False)
        x = x[(x.source_timestamp.dt.date >= WARM_START) & (x.source_timestamp.dt.date <= DEV_END)]
        x = x[(x.source_timestamp.dt.time >= time(9,15)) & (x.source_timestamp.dt.time <= time(15,29))]
        x = x[x.source_timestamp.dt.date.map(regular_day)]
        days: dict[date, Day] = {}
        for d, g in x.groupby(x.source_timestamp.dt.date, sort=True):
            g = g.sort_values("source_timestamp").drop_duplicates("source_timestamp")
            prior_dates = sorted(days)
            prev = prior_dates[-1] if prior_dates else None
            excluded = False
            if prev is not None and not g.empty:
                prior = days[prev].raw
                gap = float(g.iloc[0].open / prior.iloc[-1].close - 1.0)
                excluded = abs(gap) > 0.25
            item = Day(g.reset_index(drop=True), _canonical(g), prev, excluded)
            item.slice_cache = {}
            days[d] = item
        frames[symbol] = days

    def load_index(path: Path) -> dict[date, pd.DataFrame]:
        x = pd.read_parquet(path)
        x["timestamp"] = pd.to_datetime(x["timestamp"], utc=False)
        x = x[(x.timestamp.dt.date >= WARM_START) & (x.timestamp.dt.date <= DEV_END)]
        x = x[x.timestamp.dt.date.map(regular_day)]
        return {d: g.sort_values("timestamp").set_index("timestamp") for d,g in x.groupby(x.timestamp.dt.date, sort=True)}
    nifty = load_index(root / "data/g3_f1/normalized/NIFTY50.parquet")
    vix = load_index(root / "data/g3_f1/normalized/INDIA_VIX.parquet")
    return frames, nifty, vix

def _row_at(day: Day, hhmm: str) -> pd.Series | None:
    cached = getattr(day, "raw_map", None)
    if cached is not None and hhmm in cached: return cached[hhmm]
    if day.raw.empty: return None
    target = time.fromisoformat(hhmm)
    x = day.raw[day.raw.source_timestamp.dt.time == target]
    if x.empty: return None
    row=x.iloc[0]
    if cached is None: cached={}; setattr(day,"raw_map",cached)
    cached[hhmm]=row
    return row

def _open_at(day: Day, ts: pd.Timestamp) -> tuple[float,pd.Timestamp] | None:
    x = day.raw[day.raw.source_timestamp >= ts]
    if x.empty or x.iloc[0].source_timestamp > ts + pd.Timedelta(minutes=3): return None
    return float(x.iloc[0].open), x.iloc[0].source_timestamp

def _close5(day: Day, hhmm: str) -> float | None:
    if day.bars.empty: return None
    ts = dt_for(day.raw.iloc[0].source_timestamp.date(), hhmm)
    x = day.bars[day.bars.index == ts]
    return None if x.empty else float(x.iloc[0].close)

def _bar(day: Day, hhmm: str) -> pd.Series | None:
    cached = getattr(day, "bar_map", None)
    if cached is not None and hhmm in cached: return cached[hhmm]
    if day.bars.empty: return None
    ts = dt_for(day.raw.iloc[0].source_timestamp.date(), hhmm)
    x = day.bars[day.bars.index == ts]
    if x.empty: return None
    row=x.iloc[0]
    if cached is None: cached={}; setattr(day,"bar_map",cached)
    cached[hhmm]=row
    return row

def _raw_slice(day: Day, start: str, end: str) -> pd.DataFrame:
    cached = getattr(day, "slice_cache", None)
    if cached is None:
        cached = {}; setattr(day, "slice_cache", cached)
    key=(start,end)
    if key in cached: return cached[key]
    if day.raw.empty: return day.raw
    a,b = time.fromisoformat(start), time.fromisoformat(end)
    cached[key] = day.raw[(day.raw.source_timestamp.dt.time >= a) & (day.raw.source_timestamp.dt.time <= b)]
    return cached[key]

def _nclose(index: dict[date,pd.DataFrame], d: date, hhmm: str) -> float | None:
    cache = getattr(_nclose, "cache", None)
    if cache is None: cache={}; setattr(_nclose,"cache",cache)
    key=(id(index),d,hhmm)
    if key in cache: return cache[key]
    g = index.get(d)
    if g is None or g.empty: cache[key]=None; return None
    ts = dt_for(d, hhmm)
    # source index is interval-start; completed close for label hhmm is source hhmm-5m.
    src = ts - pd.Timedelta(minutes=5)
    x = g[g.index == src]
    value=None if x.empty else float(x.iloc[0].close)
    cache[key]=value
    return value

def _nopen(index: dict[date,pd.DataFrame], d: date) -> float | None:
    cache = getattr(_nopen, "cache", None)
    if cache is None: cache={}; setattr(_nopen,"cache",cache)
    key=(id(index),d)
    if key in cache: return cache[key]
    g=index.get(d); x=None if g is None else g[g.index.time == time(9,15)]
    value=None if x is None or x.empty else float(x.iloc[0].open)
    cache[key]=value
    return value

def _prev_date(days: list[date], d: date, n: int = 1) -> date | None:
    prior=[x for x in days if x < d]
    return prior[-n] if len(prior)>=n else None

def _hist_values(days: list[date], d: date, n: int, fn) -> list[float]:
    prior=[x for x in days if x < d][-n:]
    vals=[]
    for p in prior:
        v=fn(p)
        if v is not None and math.isfinite(v): vals.append(float(v))
    return vals

def _signal_entry(day: Day, signal_ts: pd.Timestamp, stop: float, target: float | None, direction: int, current_nav: float, max_stop: float = .02) -> dict[str,Any] | None:
    if not math.isfinite(current_nav) or current_nav <= 0:
        return None
    en = _open_at(day, signal_ts + pd.Timedelta(minutes=1))
    if en is None: return None
    entry, entry_ts = en
    dist=abs(entry-stop)/entry
    if not (.003 <= dist <= max_stop): return None
    qty=math.floor(min(0.001*current_nav/(dist*entry), .10*current_nav/entry))
    if qty < 1: return None
    after=day.raw[day.raw.source_timestamp >= entry_ts]
    exit_price=None; exit_ts=None; reason=None
    for _,r in after.iterrows():
        if direction > 0:
            if r.open <= stop: exit_price=float(r.open); reason="STOP_GAP"
            elif r.low <= stop: exit_price=float(stop); reason="STOP"
            elif target is not None and r.high >= target: exit_price=float(target); reason="TARGET"
        else:
            if r.open >= stop: exit_price=float(r.open); reason="STOP_GAP"
            elif r.high >= stop: exit_price=float(stop); reason="STOP"
            elif target is not None and r.low <= target: exit_price=float(target); reason="TARGET"
        if exit_price is not None: exit_ts=r.source_timestamp; break
        if r.source_timestamp.time() >= time(14,45): exit_price=float(r.open); exit_ts=r.source_timestamp; reason="TIME"; break
    if exit_price is None: return None
    gross=direction*(exit_price-entry)*qty
    # The frozen contract is a round-trip floor per executed position leg.
    # It is applied exactly once to the leg's entry notional.
    primary=.002*abs(entry*qty)
    stress=.003*abs(entry*qty)
    return {"symbol":"", "entry":entry, "exit":exit_price, "entry_ts":str(entry_ts), "exit_ts":str(exit_ts), "qty":qty, "direction":direction, "gross":gross, "cost_primary":primary, "cost_stress":stress, "primary":gross-primary, "stress":gross-stress, "notional":entry*qty, "reason":reason}

def _candidate_signals(frames, nifty, vix, strategy: str) -> list[dict[str,Any]]:
    symbols=list(frames); all_days=sorted(set().union(*(set(frames[s]) for s in symbols)))
    days=[d for d in all_days if DEV_START<=d<=DEV_END and regular_day(d)]
    s2_cache: dict[tuple[str,date,str],tuple[float,float]] = {}
    open_volume: dict[tuple[str,date],float] = {}
    morning_return: dict[tuple[str,date],float] = {}
    for s in symbols:
        for d, day in frames[s].items():
            if day.raw.empty or day.excluded: continue
            op=_row_at(day,"09:15")
            if op is not None:
                open_volume[(s,d)] = float(_raw_slice(day,"09:15","09:44").volume.sum())
            if day.prev is not None and day.prev in frames[s]:
                p=frames[s][day.prev]
                if op is not None and not p.raw.empty:
                    c945=_close5(day,"09:45")
                    if c945 is not None: morning_return[(s,d)] = float(c945/p.raw.iloc[-1].close-1)
    if strategy == "S2":
        # Precompute each day's causal BAR_VWAP_PROXY once.  This is only an
        # execution optimization; the same raw start-labelled bars are used.
        for s in symbols:
            for d, day in frames[s].items():
                if day.raw.empty or day.excluded: continue
                raw=day.raw.reset_index(drop=True)
                tp=(raw.high+raw.low+raw.close)/3.0
                cv=(tp*raw.volume).cumsum(); vv=raw.volume.cumsum()
                # Keep timestamp units explicit.  pandas may expose timezone
                # aware datetime64 values as microseconds via astype(int64),
                # while Timestamp.value is nanoseconds.  Comparing those
                # integers silently selected the wrong cumulative endpoint.
                source_index = pd.DatetimeIndex(raw.source_timestamp)
                for ts, b in day.bars.iterrows():
                    end=ts-pd.Timedelta(minutes=1)
                    i=int(source_index.searchsorted(end, side="right")-1)
                    if i < 0: continue
                    if vv.iloc[i] > 0:
                        s2_cache[(s,d,ts.strftime("%H:%M"))]=(float(b.close/(cv.iloc[i]/vv.iloc[i])-1), float(cv.iloc[i]/vv.iloc[i]))
    out=[]
    for d in days:
        # Stock days usable for all strategies only when not excluded.
        if strategy == "S3":
            vals=[]; nopen=_nopen(nifty,d); nc=_nclose(nifty,d,"10:00")
            if nopen is None or nc is None: continue
            for s in symbols:
                day=frames[s].get(d); op=_row_at(day,"09:15") if day else None; c=_close5(day,"10:00") if day else None
                if day is None or day.excluded or op is None or c is None: continue
                vals.append((s,c/float(op.close)-1-(nc/nopen-1)))
            if len(vals)<18: continue
            vals.sort(key=lambda z:(-z[1],z[0]));
            if vals[0][1]<=0 or vals[1][1]<=0 or vals[-1][1]>=0 or vals[-2][1]>=0: continue
            for pair_id, (long_s, short_s) in enumerate(((vals[0][0],vals[-1][0]),(vals[1][0],vals[-2][0])), start=1):
                out.append({"day":d,"symbol":long_s,"direction":1,"signal":"10:00","stop_frac":.02,"pair_id":pair_id,"priority":abs(vals[0][1])})
                out.append({"day":d,"symbol":short_s,"direction":-1,"signal":"10:00","stop_frac":.02,"pair_id":pair_id,"priority":abs(vals[-1][1])})
            continue
        for s in symbols:
            day=frames[s].get(d)
            if day is None or day.excluded or day.raw.empty: continue
            op=_row_at(day,"09:15")
            if op is None: continue
            prev=day.prev
            nopen=_nopen(nifty,d)
            if strategy=="S1":
                prior=[p for p in sorted(frames[s]) if p<d][-20:]
                rv=[open_volume.get((s,p), float("nan")) for p in prior]
                rv=[x for x in rv if math.isfinite(x)]
                cur=open_volume.get((s,d),0.0)
                if len(rv)<20 or np.median(rv)<=0 or cur/np.median(rv)<1.5: continue
                r15=_raw_slice(day,"09:15","09:44"); oh,ol=float(r15.high.max()),float(r15.low.min())
                for t in [f"{h:02d}:{m:02d}" for h in range(9,12) for m in ([50] if h==9 else range(0,60,5)) if not(h==11 and m>0)]:
                    b=_bar(day,t); nc=_nclose(nifty,d,t)
                    if b is None or nc is None or nopen is None: continue
                    stock=float(b.close)/float(op.open)-1; excess=stock-(nc/nopen-1)
                    if b.close>oh and stock>0 and excess>0: out.append({"day":d,"symbol":s,"direction":1,"signal":t,"stop":ol,"priority":(cur/np.median(rv),abs(excess))}); break
                    if b.close<ol and stock<0 and excess<0: out.append({"day":d,"symbol":s,"direction":-1,"signal":t,"stop":oh,"priority":(cur/np.median(rv),abs(excess))}); break
            elif strategy=="S2":
                if day.raw.iloc[0].source_timestamp.strftime("%H:%M") != "09:15":
                    continue
                for t in [f"{h:02d}:{m:02d}" for h in range(10,14) for m in range(0,60,5) if not(h==13 and m>30)]:
                    b=_bar(day,t); last=_bar(day, (pd.Timestamp(f"2000-01-01 {t}")+pd.Timedelta(minutes=-5)).strftime("%H:%M")); prev30=_bar(day,(pd.Timestamp(f"2000-01-01 {t}")+pd.Timedelta(minutes=-30)).strftime("%H:%M"))
                    if b is None or last is None or prev30 is None or nopen is None: continue
                    current=s2_cache.get((s,d,t))
                    if current is None: continue
                    D,dv=current
                    prior=[]
                    for p in sorted((x for x in frames[s] if x<d), reverse=True):
                        if (s,p,t) not in s2_cache or frames[s][p].excluded:
                            continue
                        prior.append(p)
                        if len(prior) == 20:
                            break
                    prior.reverse()
                    hist=[s2_cache[(s,p,t)][0] for p in prior]
                    if len(hist)<20: continue
                    med=float(np.median(hist)); scale=max(1.4826*float(np.median(np.abs(np.array(hist)-med))),.0005); z=(D-med)/scale
                    ret5=float(b.close/last.close-1); ret30=float(b.close/prev30.close-1)-(_nclose(nifty,d,t)/_nclose(nifty,d,(pd.Timestamp(f"2000-01-01 {t}")-pd.Timedelta(minutes=30)).strftime("%H:%M"))-1 if _nclose(nifty,d,t) and _nclose(nifty,d,(pd.Timestamp(f"2000-01-01 {t}")-pd.Timedelta(minutes=30)).strftime("%H:%M")) else 0)
                    if abs(z)>=2.5 and abs(D)>=.004 and z<=-2.5 and ret5>0 and ret30<0: out.append({"day":d,"symbol":s,"direction":1,"signal":t,"target":dv,"priority":(abs(z),abs(D))}); break
                    if abs(z)>=2.5 and abs(D)>=.004 and z>=2.5 and ret5<0 and ret30>0: out.append({"day":d,"symbol":s,"direction":-1,"signal":t,"target":dv,"priority":(abs(z),abs(D))}); break
            elif strategy=="S4" and prev is not None:
                pdx=frames[s].get(prev); pop=_row_at(pdx,"15:29") if pdx is not None else None
                if pop is None and pdx is not None and not pdx.raw.empty: pop=pdx.raw.iloc[-1]
                npo=_nopen(nifty,prev); no=_nopen(nifty,d)
                if pop is None or npo is None or no is None: continue
                gap=float(op.open/pop.close-1); ex=gap-(no/npo-1)
                x=_raw_slice(day,"09:15","09:29"); fc=float(x.iloc[-1].close) if len(x)==15 else None
                if fc is None: continue
                ph=float(pdx.raw.high.max()); pl=float(pdx.raw.low.min())
                if abs(gap)>=.01 and abs(ex)>=.005 and gap>0 and fc<op.open and fc<=ph and fc>pop.close: out.append({"day":d,"symbol":s,"direction":-1,"signal":"09:30","target":float(pop.close),"stop":float(x.high.max()),"priority":(abs(ex),abs(gap))})
                elif abs(gap)>=.01 and abs(ex)>=.005 and gap<0 and fc>op.open and fc>=pl and fc<pop.close: out.append({"day":d,"symbol":s,"direction":1,"signal":"09:30","target":float(pop.close),"stop":float(x.low.min()),"priority":(abs(ex),abs(gap))})
            elif strategy=="S5":
                prev=day.prev; pdx=frames[s].get(prev) if prev else None; pclose=float(pdx.raw.iloc[-1].close) if pdx is not None and not pdx.raw.empty else None; nmo=_nopen(nifty,d); pno=_nopen(nifty,prev) if prev else None; c945=_close5(day,"09:45"); pc945=_nclose(nifty,d,"09:45"); pre=_close5(day,"14:00"); pre13=_close5(day,"13:30"); v=_nclose(vix,d,"14:00")
                if None in (pclose,nmo,pno,c945,pc945,pre,pre13,v): continue
                mr=c945/pclose-1; nmr=pc945/pno-1; pr=pre/pre13-1; hist=[morning_return[(s,p)] for p in sorted(frames[s]) if p<d and (s,p) in morning_return][-20:]
                vh=_hist_values(sorted(vix),d,20,lambda p:_nclose(vix,p,"14:00"));
                if len(hist)<20 or len(vh)<20: continue
                norm=mr/max(float(np.median(np.abs(hist))),.001)
                if v>=np.median(vh) and abs(norm)>=1 and ((mr>0 and pr>0 and nmr>0) or (mr<0 and pr<0 and nmr<0)):
                    out.append({"day":d,"symbol":s,"direction":1 if mr>0 else -1,"signal":"14:00","stop_frac":.01,"priority":(abs(norm),abs(pr))})
    return out

def _priority_key(c: dict[str, Any]):
    p = c.get("priority", (0,))
    if not isinstance(p, tuple):
        p = (p,)
    return (tuple(-x if isinstance(x, (int, float)) else x for x in p), c["symbol"])


def _execute_pair(frames, pair: list[dict[str, Any]], current_nav: float) -> list[dict[str, Any]]:
    if len(pair) != 2 or current_nav <= 0:
        return []
    entries = []
    for c in pair:
        day = frames[c["symbol"]][c["day"]]
        en = _open_at(day, dt_for(c["day"], c["signal"]) + pd.Timedelta(minutes=1))
        if en is None:
            return []
        entries.append((c, day, en[0], en[1]))
    target_notional = min(.10 * current_nav, min(entry * math.floor(.10 * current_nav / entry) for _, _, entry, _ in entries))
    if target_notional <= 0:
        return []
    legs = []
    for c, day, entry, entry_ts in entries:
        qty = math.floor(target_notional / entry)
        if qty < 1:
            return []
        stop = entry * (1 - .02) if c["direction"] > 0 else entry * (1 + .02)
        legs.append({"candidate": c, "day": day, "entry": entry, "entry_ts": entry_ts, "qty": qty, "stop": stop})
    # Atomic pair closure: the first leg trigger closes both legs at that
    # observation.  A non-triggered leg uses the same bar's executable open.
    all_rows = sorted(set().union(*(set(leg["day"].raw.source_timestamp) for leg in legs)))
    exit_ts = None
    trigger_leg = None
    trigger_reason = None
    for ts in all_rows:
        if ts.time() < time(10, 1) or ts.time() > time(14, 45):
            continue
        for i, leg in enumerate(legs):
            if ts < leg["entry_ts"]:
                continue
            row = leg["day"].raw[leg["day"].raw.source_timestamp == ts]
            if row.empty:
                continue
            r = row.iloc[0]
            if leg["candidate"]["direction"] > 0:
                if r.open <= leg["stop"]:
                    trigger_leg, trigger_reason = i, "STOP_GAP"
                elif r.low <= leg["stop"]:
                    trigger_leg, trigger_reason = i, "STOP"
            else:
                if r.open >= leg["stop"]:
                    trigger_leg, trigger_reason = i, "STOP_GAP"
                elif r.high >= leg["stop"]:
                    trigger_leg, trigger_reason = i, "STOP"
            if trigger_leg is not None:
                exit_ts = ts
                break
        if exit_ts is not None:
            break
        if ts.time() >= time(14, 45):
            exit_ts = ts
            trigger_reason = "TIME"
            break
    if exit_ts is None:
        return []
    out = []
    for i, leg in enumerate(legs):
        c = leg["candidate"]
        row = leg["day"].raw[leg["day"].raw.source_timestamp == exit_ts]
        if row.empty:
            return []
        r = row.iloc[0]
        if trigger_reason == "TIME":
            exit_price = float(r.open); reason = "TIME"
        elif i == trigger_leg:
            exit_price = float(r.open) if trigger_reason == "STOP_GAP" else float(leg["stop"])
            reason = trigger_reason
        else:
            exit_price = float(r.open); reason = "PAIR_STOP_CLOSE"
        gross = c["direction"] * (exit_price - leg["entry"]) * leg["qty"]
        primary = .002 * abs(leg["entry"] * leg["qty"])
        stress = .003 * abs(leg["entry"] * leg["qty"])
        out.append({"symbol": c["symbol"], "entry": leg["entry"], "exit": exit_price,
                    "entry_ts": str(leg["entry_ts"]), "exit_ts": str(exit_ts),
                    "qty": leg["qty"], "direction": c["direction"], "gross": gross,
                    "cost_primary": primary, "cost_stress": stress,
                    "primary": gross - primary, "stress": gross - stress,
                    "notional": leg["entry"] * leg["qty"], "reason": reason,
                    "pair_id": c.get("pair_id"), "pair_atomic": True,
                    "day": c["day"].isoformat() if isinstance(c["day"], date) else str(c["day"]),
                    "strategy": "S3",
                    "direction_name": "LONG" if c["direction"] > 0 else "SHORT"})
    return out


def _execute(frames, candidates, strategy: str) -> list[dict[str,Any]]:
    byday={}
    for c in candidates: byday.setdefault(c["day"],[]).append(c)
    trades=[]
    nav = NAV0
    for d, cs in sorted(byday.items()):
        day_loss = 0.0
        exposure = 0.0
        cs.sort(key=_priority_key)
        if strategy == "S3":
            groups = {}
            for c in cs:
                groups.setdefault(c.get("pair_id"), []).append(c)
            for pair in [groups[k] for k in sorted(groups)][:2]:
                if day_loss <= -.0075 * nav or nav <= 0 or exposure >= .50 * nav:
                    continue
                pair_trades = _execute_pair(frames, pair, nav + day_loss)
                if len(pair_trades) != 2 or exposure + sum(t["notional"] for t in pair_trades) > .50 * nav:
                    continue
                for pair_trade in pair_trades:
                    pair_trade["start_nav_at_entry"] = nav + day_loss
                trades.extend(pair_trades)
                exposure += sum(t["notional"] for t in pair_trades)
                day_loss += sum(t["primary"] for t in pair_trades)
            nav += day_loss
            continue
        for c in cs[:5]:
            if nav <= 0 or day_loss <= -.0075 * nav or exposure >= .50 * nav:
                continue
            day_obj=frames[c["symbol"]][d]; sig=dt_for(d,c["signal"])
            if strategy=="S1": stop=c["stop"]; target=None
            elif strategy=="S2":
                en=_open_at(day_obj,sig+pd.Timedelta(minutes=1)); stop=None; target=c["target"]
                if en is None: continue
                stop=symmetric_target_stop(en[0], target)
            elif strategy=="S4": stop=c["stop"]; target=c["target"]
            else:
                en = _open_at(day_obj, sig + pd.Timedelta(minutes=1))
                if en is None: continue
                stop=(1-c["stop_frac"])*en[0] if c["direction"]>0 else (1+c["stop_frac"])*en[0]; target=None
            if stop is None: continue
            t=_signal_entry(day_obj,sig,stop,target,c["direction"],nav + day_loss,.025 if strategy=="S4" else .02)
            if t and exposure + t["notional"] <= .50 * nav:
                t.update({"day":d.isoformat(),"symbol":c["symbol"],"strategy":strategy,"direction_name":"LONG" if c["direction"]>0 else "SHORT", "start_nav_at_entry": nav + day_loss})
                trades.append(t); exposure += t["notional"]; day_loss += t["primary"]
        nav += day_loss
    return trades

def _daily_nav_ledger(full: pd.Series, trade_counts: pd.Series | None = None) -> pd.DataFrame:
    """Build the canonical daily NAV ledger from daily net rupee P&L."""
    counts = trade_counts if trade_counts is not None else pd.Series(dtype=float)
    end_nav = NAV0 + full.cumsum()
    start_nav = end_nav.shift(1, fill_value=NAV0)
    ledger = pd.DataFrame({"date": [str(x) for x in full.index], "start_nav": start_nav.to_numpy(float), "end_nav": end_nav.to_numpy(float), "net_pnl_rupees": full.to_numpy(float)})
    ledger["daily_nav_return"] = ledger["net_pnl_rupees"] / ledger["start_nav"]
    ledger["daily_nav_return_bps"] = ledger["daily_nav_return"] * 10000.0
    ledger["trade_count"] = [int(counts.get(x, 0)) for x in full.index]
    ledger["active_session"] = ledger["trade_count"] > 0
    return ledger


def _bootstrap_lower_bound(arr: np.ndarray, block: int, rng: np.random.Generator) -> float:
    n = len(arr)
    starts = rng.integers(0, max(1, n - block + 1), size=(10000, int(math.ceil(n / block))))
    means = []
    for row in starts:
        sample = np.concatenate([arr[i:i + block] for i in row])[:n]
        means.append(float(sample.mean() * 10000.0))
    return float(np.quantile(means, .01))


def _time_weighted_exposure(trades: pd.DataFrame, total_session_minutes: int) -> tuple[float, float, int, float, float]:
    """Return time-weighted positions/exposure and their maxima."""
    events: list[tuple[pd.Timestamp, int, float, float]] = []
    for row in trades.itertuples(index=False):
        entry = pd.Timestamp(row.entry_ts)
        exit_ts = pd.Timestamp(row.exit_ts)
        notional_pct = float(row.notional / row.start_nav_at_entry * 100.0)
        events.append((entry, 1, notional_pct, 0.0))
        events.append((exit_ts, -1, -notional_pct, 0.0))
    events.sort(key=lambda x: (x[0], x[1]))
    count = 0
    exposure = 0.0
    max_count = 0
    weighted_count = 0.0
    weighted_exposure = 0.0
    max_exposure = 0.0
    segments: list[tuple[float, int]] = []
    previous: pd.Timestamp | None = None
    cursor = 0
    while cursor < len(events):
        timestamp = events[cursor][0]
        if previous is not None:
            minutes = max(0.0, (timestamp - previous).total_seconds() / 60.0)
            weighted_count += count * minutes
            weighted_exposure += exposure * minutes
            segments.append((minutes, count))
        while cursor < len(events) and events[cursor][0] == timestamp:
            _, delta_count, delta_exposure, _ = events[cursor]
            count += delta_count
            exposure += delta_exposure
            cursor += 1
        max_count = max(max_count, count)
        max_exposure = max(max_exposure, exposure)
        previous = timestamp
    denominator = float(total_session_minutes) if total_session_minutes else 1.0
    segments.sort(key=lambda x: x[1])
    target = sum(minutes for minutes, _ in segments) / 2.0
    cumulative = 0.0
    median_count = 0
    for minutes, segment_count in segments:
        cumulative += minutes
        if cumulative >= target:
            median_count = segment_count
            break
    return weighted_count / denominator, float(median_count), max_count, weighted_exposure / denominator, max_exposure


def _metrics(trades: list[dict[str,Any]], strategy: str, vix: dict[date,pd.DataFrame]) -> dict[str,Any]:
    if not trades: return {"strategy":strategy,"trades":0,"status":"INCONCLUSIVE_INSUFFICIENT_SAMPLE","daily":{},"positive_blocks":0}
    t=pd.DataFrame(trades); t["day_dt"]=pd.to_datetime(t.day).dt.date
    days=pd.DatetimeIndex([pd.Timestamp(d) for d in pd.date_range(DEV_START, DEV_END, freq="D") if regular_day(d.date())])
    daily=t.groupby("day_dt").primary.sum(); trade_counts=t.groupby("day_dt").size(); full=pd.Series(0.0,index=[x.date() for x in days]); full.update(daily)
    ledger=_daily_nav_ledger(full, trade_counts)
    equity=ledger["end_nav"]; dd=float((1-equity/equity.cummax()).max())
    wins=t.loc[t.primary>0,"primary"].sum(); losses=-t.loc[t.primary<0,"primary"].sum(); pf=float(wins/losses) if losses else float("inf")
    gross_bps=float((t.gross.sum()/t.notional.sum())*10000); net_bps=float((t.primary.sum()/t.notional.sum())*10000); stress_bps=float((t.stress.sum()/t.notional.sum())*10000)
    # Corrected deterministic bootstrap of current-NAV daily returns.  The
    # prior implementation divided daily P&L by initial NAV, which is not a
    # daily NAV-return series and is preserved in prior evidence only.
    arr=ledger["daily_nav_return"].to_numpy(float); rng=np.random.default_rng(20261012)
    lb=_bootstrap_lower_bound(arr, 5, rng)
    lb20=_bootstrap_lower_bound(arr, 20, rng)
    def blocks(a,b): return float(t.loc[(t.day_dt>=a)&(t.day_dt<=b),"primary"].sum())
    ranges=[(date(2022,7,1),date(2023,6,30)),(date(2023,7,1),date(2024,6,30)),(date(2024,7,1),date(2025,6,30)),(date(2025,7,1),DEV_END)]
    block_pnl=[blocks(a,b) for a,b in ranges]
    per_trade_bps=t.primary.div(t.notional)*10000
    stress_per_trade_bps=t.stress.div(t.notional)*10000
    cost_primary_bps=float(t.cost_primary.sum()/t.notional.sum()*10000)
    cost_stress_bps=float(t.cost_stress.sum()/t.notional.sum()*10000)
    winner_count=int((per_trade_bps>0).sum()); loser_count=int((per_trade_bps<0).sum())
    avg_winner_bps=float(per_trade_bps[per_trade_bps>0].mean()) if winner_count else 0.0
    avg_loser_bps=float(per_trade_bps[per_trade_bps<0].mean()) if loser_count else 0.0
    long_mask=t.direction>0; short_mask=t.direction<0
    def side_stats(mask):
        side=t.loc[mask]; side_bps=side.primary.div(side.notional)*10000
        side_wins=float(side.loc[side.primary>0,"primary"].sum()); side_losses=float(-side.loc[side.primary<0,"primary"].sum())
        return {
            "trades": int(len(side)),
            "net_bps": float(side.primary.sum()/side.notional.sum()*10000) if len(side) else 0.0,
            "pf": float(side_wins/side_losses) if side_losses else (float("inf") if side_wins else 0.0),
        }
    long_stats=side_stats(long_mask); short_stats=side_stats(short_mask)
    pos=t[t.primary>0].groupby("symbol").primary.sum(); positive=float(pos.sum()); top1=float(pos.max()/positive) if positive else 0; top3=float(pos.nlargest(3).sum()/positive) if positive else 0
    issuer_total=t.groupby("symbol").primary.sum(); best_issuer=str(issuer_total.idxmax()) if len(issuer_total) else None
    quarter_total=t.groupby(t.day_dt.map(lambda x: f"{x.year}Q{((x.month-1)//3)+1}")).primary.sum()
    best_quarter=str(quarter_total.idxmax()) if len(quarter_total) else None
    equal_trade_net_bps=float(per_trade_bps.mean()) if len(per_trade_bps) else 0.0
    payoff_ratio=float(avg_winner_bps/abs(avg_loser_bps)) if avg_loser_bps else float("inf")
    if "start_nav_at_entry" not in t:
        raise RuntimeError("trade ledger is missing start_nav_at_entry")
    t["entry_notional_pct_nav"] = t["notional"].div(t["start_nav_at_entry"]) * 100.0
    t["gross_trade_return_bps"] = t["gross"].div(t["notional"]) * 10000.0
    t["primary_net_trade_return_bps"] = t["primary"].div(t["notional"]) * 10000.0
    t["net_nav_contribution_bps"] = t["primary"].div(t["start_nav_at_entry"]) * 10000.0
    average_concurrent, median_concurrent, max_concurrent, average_exposure, max_exposure = _time_weighted_exposure(t, len(days) * 375)
    enough=len(t)>=300 and t.day_dt.nunique()>=100 and t.symbol.nunique()>=10
    gates=enough and net_bps>=10 and stress_bps>=0 and pf>=1.15 and sum(x>0 for x in block_pnl)>=3 and dd<=.05 and lb>0 and top1<=.25 and top3<=.60
    quarter_labels=t.day_dt.map(lambda x: f"{x.year}Q{((x.month-1)//3)+1}")
    stress_wins=float(t.loc[t.stress>0,"stress"].sum()); stress_losses=float(-t.loc[t.stress<0,"stress"].sum())
    result={
        "strategy":strategy,"trades":int(len(t)),"active_sessions":int(t.day_dt.nunique()),"unique_issuers":int(t.symbol.nunique()),
        "gross_expectancy_bps":gross_bps,"primary_cost_bps":cost_primary_bps,"primary_net_bps":net_bps,
        "stress_cost_bps":cost_stress_bps,"stress_net_bps":stress_bps,"equal_trade_net_bps":equal_trade_net_bps,
        "pf":pf,"stress_pf":float(stress_wins/stress_losses) if stress_losses else (float("inf") if stress_wins else 0.0),
        "winner_count":winner_count,"loser_count":loser_count,"win_rate":float(winner_count/len(t)) if len(t) else 0.0,
        "average_winner_bps":avg_winner_bps,"average_loser_bps":avg_loser_bps,"payoff_ratio":payoff_ratio,
        "positive_blocks":int(sum(x>0 for x in block_pnl)),"max_drawdown":dd,"lower_bound_99_bps":lb,
        "lower_bound_99_20_session_bps":lb20,"block_primary_pnl":block_pnl,
        "long_trades":long_stats["trades"],"short_trades":short_stats["trades"],"long_net_bps":long_stats["net_bps"],
        "short_net_bps":short_stats["net_bps"],"long_pf":long_stats["pf"],"short_pf":short_stats["pf"],
        "final_nav":float(equity.iloc[-1]),"minimum_nav":float(equity.min()),
        "daily_nav_ledger":ledger.to_dict(orient="records"),
        "trade_ledger":[{k: (str(v) if isinstance(v, (date, pd.Timestamp)) else (v.item() if hasattr(v, "item") else v)) for k,v in row.items() if k != "day_dt"} for row in t.to_dict(orient="records")],
        "average_entry_notional_rupees":float(t.notional.mean()),
        "average_entry_notional_pct_nav":float(t.entry_notional_pct_nav.mean()),
        "median_entry_notional_pct_nav":float(t.entry_notional_pct_nav.median()),
        "p05_entry_notional_pct_nav":float(t.entry_notional_pct_nav.quantile(.05)),
        "p25_entry_notional_pct_nav":float(t.entry_notional_pct_nav.quantile(.25)),
        "p75_entry_notional_pct_nav":float(t.entry_notional_pct_nav.quantile(.75)),
        "p95_entry_notional_pct_nav":float(t.entry_notional_pct_nav.quantile(.95)),
        "min_entry_notional_pct_nav":float(t.entry_notional_pct_nav.min()),
        "max_entry_notional_pct_nav":float(t.entry_notional_pct_nav.max()),
        "average_concurrent_positions":float(average_concurrent),
        "median_concurrent_positions":float(median_concurrent),
        "max_concurrent_positions":int(max_concurrent),
        "average_gross_exposure_pct_nav":float(average_exposure),
        "max_gross_exposure_pct_nav":float(max_exposure),
        "average_gross_trade_return_bps":float(t.gross_trade_return_bps.mean()),
        "average_primary_net_trade_return_bps":float(t.primary_net_trade_return_bps.mean()),
        "average_gross_pnl_rupees_per_trade":float(t.gross.mean()),
        "average_primary_net_pnl_rupees_per_trade":float(t.primary.mean()),
        "average_net_nav_contribution_per_trade_bps":float(t.net_nav_contribution_bps.mean()),
        "average_net_nav_contribution_per_active_day_bps":float(ledger.loc[ledger.active_session, "daily_nav_return_bps"].mean()),
        "total_gross_pnl_rupees":float(t.gross.sum()),
        "total_primary_cost_rupees":float(t.cost_primary.sum()),
        "total_primary_net_pnl_rupees":float(t.primary.sum()),
        "total_daily_net_pnl_rupees":float(ledger.net_pnl_rupees.sum()),
        "trade_vs_daily_pnl_difference_rupees":float(t.primary.sum() - ledger.net_pnl_rupees.sum()),
        "status":"PASS_DEVELOPMENT_CANDIDATE" if gates else ("INCONCLUSIVE_INSUFFICIENT_SAMPLE" if not enough else "NO_ROBUST_EDGE"),
        "daily_pnl":{str(k):float(v) for k,v in full.items()},
        "concentration":{
            "largest_issuer_positive_share":top1,"top3_positive_share":top3,
            "best_quarter_share":float(quarter_total.max()/quarter_total[quarter_total>0].sum()) if (quarter_total>0).any() else 0.0,
            "remove_best_issuer_net":float(t.loc[t.symbol!=best_issuer,"primary"].sum()) if best_issuer else float(t.primary.sum()),
            "remove_best_quarter_net":float(t.loc[quarter_labels!=best_quarter,"primary"].sum()) if best_quarter else float(t.primary.sum()),
        },"trade_count":int(len(t))
    }
    return result


def _target_side_audit(frames, candidates, strategy: str) -> dict[str, int | str]:
    """Audit target direction without calculating any post-entry outcome."""
    if strategy != "S2":
        return {"favorable": 0, "wrong_side": 0, "equal": 0, "entry_unavailable": 0,
                "status": "NOT_APPLICABLE"}
    favorable = wrong_side = equal = entry_unavailable = stop_wrong_side = 0
    for c in candidates:
        day = frames[c["symbol"]][c["day"]]
        entry = _open_at(day, dt_for(c["day"], c["signal"]) + pd.Timedelta(minutes=1))
        if entry is None:
            entry_unavailable += 1
            continue
        target = float(c["target"])
        entry_price = float(entry[0])
        signed_move = c["direction"] * (target - entry_price)
        stop_signed_move = c["direction"] * (symmetric_target_stop(entry_price, target) - entry_price)
        if signed_move > 0:
            favorable += 1
        elif signed_move < 0:
            wrong_side += 1
        else:
            equal += 1
        if stop_signed_move >= 0:
            stop_wrong_side += 1
    status = "PASS" if wrong_side == 0 and stop_wrong_side == 0 else "SPECIFICATION_DEFECT_REQUIRES_REVIEW"
    return {"favorable": favorable, "wrong_side": wrong_side, "equal": equal,
            "entry_unavailable": entry_unavailable, "stop_wrong_side": stop_wrong_side,
            "status": status}


def _clear_strategy_caches(frames) -> None:
    """Release per-strategy pandas slices while retaining raw corpus bars."""
    for by_date in frames.values():
        for day in by_date.values():
            for attr in ("slice_cache", "raw_map", "bar_map"):
                if hasattr(day, attr):
                    setattr(day, attr, {})

def run(root: Path, repo: Path, checkpoint_path: Path | None = None) -> dict[str,Any]:
    hashes=assert_economic_access_allowed(repo)
    frames,nifty,vix=load_corpus(root)
    results={}
    for short, sid, _ in STRATEGIES:
        cs=_candidate_signals(frames,nifty,vix,short)
        target_side_audit = _target_side_audit(frames, cs, short)
        tr=_execute(frames,cs,short)
        results[short]=_metrics(tr,short,vix)
        results[short]["signal_count"]=len(cs)
        results[short]["target_side_audit"] = target_side_audit
        if checkpoint_path is not None:
            partial = {"spec_hashes": hashes, "results": results.copy(), "completed_strategy": short,
                       "safety": {"sealed_access": False, "edge_proven": False, "paper_auto_ready": False,
                                  "auto_entry_hard_blocked": True, "real_order_path_disabled": True}}
            tmp = checkpoint_path.with_suffix(checkpoint_path.suffix + ".tmp")
            tmp.write_text(json.dumps(partial, sort_keys=True, separators=(",", ":")), encoding="utf-8")
            tmp.replace(checkpoint_path)
        del cs, tr
        _clear_strategy_caches(frames)
        gc.collect()
    return {"spec_hashes":hashes,"results":results,"safety":{"sealed_access":False,"edge_proven":False,"paper_auto_ready":False,"auto_entry_hard_blocked":True,"real_order_path_disabled":True},"route_b_result":"MULTIPLE_DEVELOPMENT_CANDIDATES" if sum(v["status"]=="PASS_DEVELOPMENT_CANDIDATE" for v in results.values())>=2 else ("ONE_DEVELOPMENT_CANDIDATE" if any(v["status"]=="PASS_DEVELOPMENT_CANDIDATE" for v in results.values()) else "NO_DEVELOPMENT_STRATEGY_PASSED")}
