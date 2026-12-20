"""Unattended read-only S2 prospective collection/session runner.

The runner polls only the current session through Dhan's read-only historical
chart endpoint, finalises completed one-minute bars, and feeds the shared S2
state machine.  It never imports the production database or any order client.
When the first twenty valid sessions are not present in the isolated namespace,
the session is collection-only and cannot generate economic signals.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from nse_v2.v4_s2_shadow import (  # noqa: E402
    Bar,
    HISTORY_SESSIONS,
    S2ShadowRuntime,
    atomic_json,
    canonical_json,
    sha256_bytes,
    verify_runtime_identity,
)

IST = ZoneInfo("Asia/Kolkata")
SESSION_OPEN = time(9, 15)
SESSION_LAST_REQUIRED = time(14, 45)
POLL_SECONDS = 20
EXPECTED_MINUTES = 331  # inclusive 09:15 through 14:45
DEFAULT_NAMESPACE = ROOT / "prospective" / "s2" / "6b0c89cc186ac29ba31a06b414c985b2e921b3e8d75afcb49820c376b10270b5"
NIFTY_SECURITY_ID = "13"
CALENDAR_HASH = "cda21a4fec94680b1b8056b2b3e1944674a8bfd3257267f55a06198701f89ab2"
HOLIDAYS_2026 = {date(2026, 1, 26), date(2026, 3, 3), date(2026, 3, 19), date(2026, 3, 26), date(2026, 3, 31), date(2026, 4, 1), date(2026, 4, 3), date(2026, 4, 14), date(2026, 5, 1), date(2026, 5, 28), date(2026, 6, 26), date(2026, 8, 26), date(2026, 9, 14), date(2026, 10, 2), date(2026, 10, 20), date(2026, 11, 10), date(2026, 11, 24), date(2026, 12, 25)}
SPECIAL_2026 = {date(2026, 2, 1)}


def regular_day(day: date) -> bool:
    return day.weekday() < 5 and day not in HOLIDAYS_2026 and day not in SPECIAL_2026


def load_universe() -> tuple[str, ...]:
    data = json.loads((ROOT / "config/cp5_universe_v1.json").read_text(encoding="utf-8"))
    return tuple(data["ordered_final_symbols"])


def namespace() -> Path:
    return Path(os.environ.get("S2_PROSPECTIVE_NAMESPACE", str(DEFAULT_NAMESPACE)))


class WarmupArchive:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.value: dict[str, Any] = {"version": "v1", "sessions": [], "values": {}}
        if path.is_file():
            self.value = json.loads(path.read_text(encoding="utf-8"))

    def history(self, symbols: tuple[str, ...]) -> dict[str, dict[str, list[float]]]:
        result: dict[str, dict[str, list[float]]] = {}
        for symbol in symbols:
            result[symbol] = {}
            for label, rows in self.value.get("values", {}).get(symbol, {}).items():
                ordered = sorted(rows, key=lambda row: row["session_date"])[-HISTORY_SESSIONS:]
                result[symbol][label] = [float(row["value"]) for row in ordered]
        return result

    def ready(self, symbols: tuple[str, ...]) -> bool:
        history = self.history(symbols)
        labels = [f"{h:02d}:{m:02d}" for h in range(10, 14) for m in range(0, 60, 5) if not (h == 13 and m > 30)]
        return all(len(history.get(symbol, {}).get(label, [])) == HISTORY_SESSIONS for symbol in symbols for label in labels)

    def add_runtime(self, runtime: S2ShadowRuntime) -> bool:
        if runtime.session_date is None:
            return False
        session = runtime.session_date.isoformat()
        complete = True
        values = self.value.setdefault("values", {})
        for symbol in runtime.symbols:
            slots = values.setdefault(symbol, {})
            for label in [f"{h:02d}:{m:02d}" for h in range(10, 14) for m in range(0, 60, 5) if not (h == 13 and m > 30)]:
                current = runtime._current_d(symbol, datetime.combine(runtime.session_date, time.fromisoformat(label), tzinfo=IST))
                if current is None:
                    complete = False
                    continue
                rows = [row for row in slots.setdefault(label, []) if row["session_date"] != session]
                rows.append({"session_date": session, "value": current[0]})
                slots[label] = sorted(rows, key=lambda row: row["session_date"])[-HISTORY_SESSIONS:]
        if complete and session not in self.value.setdefault("sessions", []):
            self.value["sessions"].append(session)
            self.value["sessions"].sort()
        return complete

    def save(self) -> str:
        return atomic_json(self.path, self.value)


def _timestamp(value: Any) -> datetime:
    numeric = float(value)
    if numeric > 10_000_000_000:
        numeric /= 1000.0
    return datetime.fromtimestamp(numeric, timezone.utc).astimezone(IST).replace(second=0, microsecond=0)


class DhanCurrentDaySource:
    """Read-only current-day OHLCV poller; no historical backfill calls."""

    def __init__(self, symbols: tuple[str, ...]) -> None:
        from nse_v2.adapters.dhan import DhanReadOnlyAdapter, DhanRealTransport
        self.symbols = symbols
        self.equity = DhanReadOnlyAdapter(DhanRealTransport("NSE_EQ"))
        self.index = DhanReadOnlyAdapter(DhanRealTransport("IDX_I"))
        self.security_ids: dict[str, str] = {}
        self.seen: set[tuple[str, datetime]] = set()

    async def connect(self) -> None:
        await self.equity.connect()
        await self.index.connect()
        refs = await self.equity.transport.instrument_reference(self.symbols)
        self.security_ids = {row["symbol"]: str(row["provider_security_id"]) for row in refs}
        missing = [symbol for symbol in self.symbols if symbol not in self.security_ids]
        if missing:
            raise RuntimeError("SECURITY_MASTER_MISSING:" + ",".join(missing))

    async def close(self) -> None:
        await asyncio.gather(self.equity.disconnect(), self.index.disconnect())

    async def _one(self, transport, security_id: str, symbol: str, day: date, now: datetime) -> tuple[list[Bar], list[tuple[datetime, float]]]:
        payload = await transport.history(security_id, day.isoformat(), day.isoformat(), "1m")
        result: list[Bar] = []
        index_rows: list[tuple[datetime, float]] = []
        timestamps = payload.get("timestamp", [])
        for i, stamp in enumerate(timestamps):
            ts = _timestamp(stamp)
            if ts.date() != day or not (SESSION_OPEN <= ts.time() <= SESSION_LAST_REQUIRED):
                continue
            # Only consume a completed minute.  The current source minute is
            # held back until the next local minute, preventing lookahead.
            if ts + timedelta(minutes=1) > now:
                continue
            try:
                open_, high, low, close, volume = (float(payload[key][i]) for key in ("open", "high", "low", "close", "volume"))
                if symbol == "NIFTY":
                    index_rows.append((ts, close))
                    continue
                item = Bar(symbol, day, ts, open_, high, low, close, volume, now, now)
            except (KeyError, IndexError, TypeError, ValueError) as exc:
                raise RuntimeError(f"INVALID_SOURCE_BAR:{symbol}:{ts.isoformat()}") from exc
            if item.key not in self.seen:
                self.seen.add(item.key)
                result.append(item)
        return result, index_rows

    async def poll(self, day: date, now: datetime) -> tuple[list[Bar], list[tuple[datetime, float]]]:
        semaphore = asyncio.Semaphore(4)
        async def call(symbol: str):
            async with semaphore:
                return await self._one(self.equity.transport, self.security_ids[symbol], symbol, day, now)
        stock_results = await asyncio.gather(*(call(symbol) for symbol in self.symbols))
        index_bars, index_rows = await self._one(self.index.transport, NIFTY_SECURITY_ID, "NIFTY", day, now)
        del index_bars
        return [bar for rows, _ in stock_results for bar in rows], index_rows


def _update_nifty(runtime: S2ShadowRuntime, rows: list[tuple[datetime, float]]) -> None:
    one_minute: dict[datetime, float] = getattr(runtime, "_nifty_one_minute", {})
    one_minute.update(dict(rows))
    runtime._nifty_one_minute = one_minute
    labels = sorted({
        (ts.replace(second=0, microsecond=0) + timedelta(minutes=1)).replace(minute=((ts.minute // 5) + 1) * 5 % 60, hour=ts.hour + (1 if ((ts.minute // 5) + 1) * 5 >= 60 else 0))
        for ts in one_minute
    })
    for label in labels:
        window = [one_minute[ts] for ts in one_minute if label - timedelta(minutes=5) <= ts < label]
        if len(window) == 5:
            runtime.nifty_history[label.strftime("%H:%M")] = window[-1]


async def run_session(day: date) -> dict[str, Any]:
    if not regular_day(day):
        raise RuntimeError("TARGET_DATE_NOT_REGULAR_NSE_SESSION")
    identity = verify_runtime_identity(ROOT, ROOT / "nse_v2/v4_s2_shadow.py")
    from scripts.v4_s2_prospective_shadow import verify_contract, write_session_manifest
    contract = verify_contract(require_clean=True)
    ns = namespace()
    for directory in ("raw", "signals", "cp3", "fills", "daily", "manifests", "incidents", "runtime"):
        (ns / directory).mkdir(parents=True, exist_ok=True)
    warmup = WarmupArchive(ns / "runtime" / "warmup-history.json")
    symbols = load_universe()
    history = warmup.history(symbols)
    economic_ready = warmup.ready(symbols)
    session_manifest_hash = write_session_manifest(day, contract)
    runtime = S2ShadowRuntime(ns, symbols, history, {})
    checkpoint = ns / "runtime" / f"checkpoint-{day.isoformat()}.json"
    if checkpoint.exists():
        runtime.restore(json.loads(checkpoint.read_text(encoding="utf-8")))
    else:
        runtime.start_session(day, economic_signal_eligible=economic_ready)
    source = DhanCurrentDaySource(symbols)
    await source.connect()
    try:
        now = datetime.now(IST)
        while now.time() < SESSION_OPEN:
            await asyncio.sleep(min(POLL_SECONDS, max(1, (datetime.combine(day, SESSION_OPEN, tzinfo=IST) - now).total_seconds())))
            now = datetime.now(IST)
        while now.date() == day and now.time() <= time(15, 31):
            bars, nifty_rows = await source.poll(day, datetime.now(IST))
            _update_nifty(runtime, nifty_rows)
            for item in sorted(bars, key=lambda x: (x.source_timestamp, x.symbol)):
                if item.key not in runtime._seen_keys:
                    runtime.ingest(item)
                    atomic_json(checkpoint, runtime.snapshot())
            if datetime.now(IST).time() >= time(15, 31):
                break
            await asyncio.sleep(POLL_SECONDS)
        summary = runtime.finalize()
        complete = warmup.add_runtime(runtime) if not runtime.incidents else False
        warmup_hash = warmup.save()
        summary["warmup_sessions_complete"] = complete
        summary["warmup_history_validated"] = warmup.ready(symbols)
        summary["economic_signal_eligible"] = economic_ready
        summary["calendar_hash"] = CALENDAR_HASH
        summary["session_manifest_hash"] = session_manifest_hash
        summary["warmup_hash"] = warmup_hash
        session_hash = atomic_json(ns / "daily" / f"{day.isoformat()}.final.json", summary)
        cumulative_path = ns / "manifests" / "cumulative_manifest.json"
        cumulative = json.loads(cumulative_path.read_text(encoding="utf-8")) if cumulative_path.exists() else {"version": "v4-s2-cumulative-v2", "sessions": []}
        if day.isoformat() not in [row.get("session_date") for row in cumulative.get("sessions", [])]:
            cumulative.setdefault("sessions", []).append({"session_date": day.isoformat(), "session_hash": session_hash, "economic_signal_eligible": economic_ready, "warmup_complete": complete})
            cumulative["sessions"] = sorted(cumulative["sessions"], key=lambda row: row["session_date"])
        atomic_json(cumulative_path, cumulative)
        return summary
    finally:
        await source.close()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--date", default=datetime.now(IST).date().isoformat())
    args = parser.parse_args()
    day = date.fromisoformat(args.date)
    try:
        result = asyncio.run(run_session(day))
    except Exception as exc:
        print(json.dumps({"status": "INVALID", "reason": str(exc)}, sort_keys=True))
        return 2
    print(json.dumps(result, sort_keys=True, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

