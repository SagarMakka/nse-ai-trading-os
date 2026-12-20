"""Fail-closed live/replay state machine for the frozen S2 shadow program.

This module contains no broker order client and never writes the production
paper database.  It consumes immutable, start-labelled one-minute bars from an
injected read-only source and writes only to an explicitly supplied
prospective namespace.  The same state machine is used by deterministic replay
and by the session runner, so bar finalisation, signal timing, risk admission,
and shadow accounting do not have separate live/backtest implementations.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import tempfile
from dataclasses import dataclass, field, asdict
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
SIGNAL_TIMES = tuple(
    time(h, m) for h in range(10, 14) for m in range(0, 60, 5)
) + (time(13, 30),)
SIGNAL_TIMES = tuple(sorted(set(t for t in SIGNAL_TIMES if t <= time(13, 30))))
SESSION_OPEN = time(9, 15)
TIME_EXIT = time(14, 45)
MAX_ENTRY_DELAY_MINUTES = 3
HISTORY_SESSIONS = 20
PRIMARY_COST_BPS = 20.0
STRESS_COST_BPS = 30.0
POSITION_RISK_FRACTION = 0.001
POSITION_NOTIONAL_FRACTION = 0.10
GROSS_EXPOSURE_FRACTION = 0.50
DAILY_LOSS_FRACTION = 0.0075
MAX_CONCURRENT_POSITIONS = 5
MIN_STOP_DISTANCE = 0.003
MAX_STOP_DISTANCE = 0.02
SEALED_UNSEAL_COUNT = 0


def canonical_json(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def sha256_file(path: Path) -> str:
    return sha256_bytes(path.read_bytes())


def atomic_json(path: Path, value: Any) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = canonical_json(value) + b"\n"
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
    finally:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
    return sha256_bytes(payload)


def append_jsonl(path: Path, event: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    line = canonical_json(dict(event)) + b"\n"
    with path.open("ab") as handle:
        handle.write(line)
        handle.flush()
        os.fsync(handle.fileno())


def _aware(value: datetime) -> datetime:
    if value.tzinfo is None:
        raise ValueError("timestamps must be timezone-aware")
    return value.astimezone(IST)


@dataclass(frozen=True)
class Bar:
    symbol: str
    session_date: date
    source_timestamp: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float
    receipt_timestamp: datetime
    finalized_at: datetime | None = None

    def __post_init__(self) -> None:
        source = _aware(self.source_timestamp)
        receipt = _aware(self.receipt_timestamp)
        if source.date() != self.session_date or source.second or source.microsecond:
            raise ValueError("bar source timestamp is not a session-minute boundary")
        if self.finalized_at is not None and _aware(self.finalized_at) < receipt:
            raise ValueError("finalization cannot precede receipt")
        if not all(math.isfinite(float(x)) for x in (self.open, self.high, self.low, self.close, self.volume)):
            raise ValueError("non-finite bar")
        if self.open <= 0 or self.high <= 0 or self.low <= 0 or self.close <= 0 or self.volume < 0:
            raise ValueError("invalid OHLCV")
        if self.high < max(self.open, self.close) or self.low > min(self.open, self.close) or self.low <= 0:
            raise ValueError("inconsistent OHLC")

    @property
    def key(self) -> tuple[str, date, datetime]:
        return self.symbol, self.session_date, _aware(self.source_timestamp)


@dataclass(frozen=True)
class Candidate:
    candidate_id: str
    symbol: str
    session_date: date
    signal_timestamp: datetime
    direction: int
    d_t: float
    robust_z: float
    target: float
    signal_close: float
    ret5: float
    ret30_excess: float


@dataclass(frozen=True)
class ShadowFill:
    candidate_id: str
    symbol: str
    session_date: date
    direction: int
    signal_timestamp: datetime
    entry_timestamp: datetime
    entry_price: float
    quantity: int
    target: float
    stop: float
    exit_timestamp: datetime
    exit_price: float
    exit_reason: str
    gross_pnl: float
    primary_cost: float
    stress_cost: float
    primary_net_pnl: float
    stress_net_pnl: float
    start_nav: float


@dataclass
class WarmupState:
    required_sessions: int = HISTORY_SESSIONS
    completed_sessions: list[str] = field(default_factory=list)
    per_symbol_history: dict[str, dict[str, list[str]]] = field(default_factory=dict)

    def add_session(self, session_date: date, symbols: Iterable[str]) -> None:
        value = session_date.isoformat()
        if value not in self.completed_sessions:
            self.completed_sessions.append(value)
            self.completed_sessions.sort()
        for symbol in symbols:
            slots = self.per_symbol_history.setdefault(symbol, {})
            for label in (t.strftime("%H:%M") for t in SIGNAL_TIMES):
                slots.setdefault(label, []).append(value)
                slots[label] = sorted(set(slots[label]))[-self.required_sessions:]

    def valid_for(self, symbols: Iterable[str]) -> bool:
        for symbol in symbols:
            slots = self.per_symbol_history.get(symbol, {})
            for label in (t.strftime("%H:%M") for t in SIGNAL_TIMES):
                if len(slots.get(label, [])) < self.required_sessions:
                    return False
        return True


class IdentityError(RuntimeError):
    pass


class SealedFirewallError(RuntimeError):
    pass


class ConfigDriftError(RuntimeError):
    pass


def verify_runtime_identity(root: Path, runtime_code: Path | None = None) -> dict[str, str]:
    """Verify the committed candidate/protocol/universe identity.

    Strategy and protocol hashes are read from their accepted artifacts and
    compared to the candidate artifact.  No sealed path is ever traversed.
    """
    if any(part.lower() == "sealed" for part in root.resolve().parts):
        raise SealedFirewallError("sealed path is forbidden")
    candidate = json.loads((root / "config/v4_s2_prospective_candidate.json").read_text(encoding="utf-8"))
    protocol = json.loads((root / "config/v4_s2_prospective_confirmation.json").read_text(encoding="utf-8"))
    strategy = json.loads((root / "config/v4_s2_bar_vwap_extreme_reversion_v1.json").read_text(encoding="utf-8"))
    universe = json.loads((root / "config/cp5_universe_v1.json").read_text(encoding="utf-8"))
    if candidate["candidate_hash"] != "6b0c89cc186ac29ba31a06b414c985b2e921b3e8d75afcb49820c376b10270b5":
        raise ConfigDriftError("candidate hash drift")
    if protocol["candidate_hash"] != candidate["candidate_hash"]:
        raise ConfigDriftError("protocol candidate mismatch")
    strategy_hash = sha256_file(root / "config/v4_s2_bar_vwap_extreme_reversion_v1.json")
    protocol_hash = sha256_file(root / "config/v4_s2_prospective_confirmation.json")
    universe_hash = universe["cp5_universe_hash_final_accepted"]
    if strategy_hash != candidate["candidate_hash_inputs"]["strategy_hash"]:
        raise ConfigDriftError("strategy config hash drift")
    if protocol_hash != "cf78aa79e475f3ddfb66a495a2ea4ccebd2334909accd29927b9b6808803f8d8":
        raise ConfigDriftError("protocol hash drift")
    if universe_hash != candidate["candidate_hash_inputs"]["universe_hash"]:
        raise ConfigDriftError("universe hash drift")
    if runtime_code is not None:
        runtime_hash = sha256_file(runtime_code)
    else:
        runtime_hash = ""
    return {
        "candidate_hash": candidate["candidate_hash"],
        "strategy_config_hash": strategy_hash,
        "protocol_hash": protocol_hash,
        "universe_hash": universe_hash,
        "cost_model_hash": sha256_bytes(canonical_json({"primary_bps": PRIMARY_COST_BPS, "stress_bps": STRESS_COST_BPS})),
        "risk_model_hash": sha256_bytes(canonical_json({"risk_fraction": 0.001, "notional_fraction": 0.10, "max_gross_fraction": 0.50, "max_positions": 5, "daily_loss_fraction": 0.0075})),
        "runtime_code_hash": runtime_hash,
        "sealed_unseal_count": str(SEALED_UNSEAL_COUNT),
    }


def symmetric_target_stop(entry: float, target: float) -> float:
    if not all(math.isfinite(x) for x in (entry, target)) or entry <= 0:
        raise ValueError("invalid target geometry")
    return 2.0 * entry - target


def size_for_nav(nav: float, entry: float, stop: float) -> int:
    if not all(math.isfinite(x) for x in (nav, entry, stop)) or nav <= 0 or entry <= 0:
        return 0
    distance = abs(entry - stop) / entry
    if not 0.003 <= distance <= 0.02:
        return 0
    return max(0, math.floor(min(0.001 * nav / (distance * entry), 0.10 * nav / entry)))


def completed_five_minute_label(source_timestamp: datetime) -> datetime | None:
    """Return the accepted completed-bar label for a start-labelled 1m bar."""
    source = _aware(source_timestamp)
    if source.time() < SESSION_OPEN or source.time() >= time(15, 30):
        return None
    minutes = (source.hour * 60 + source.minute) - (SESSION_OPEN.hour * 60 + SESSION_OPEN.minute)
    bucket_end = ((minutes // 5) + 1) * 5
    return source.replace(hour=9, minute=15, second=0, microsecond=0) + timedelta(minutes=bucket_end)


class S2ShadowRuntime:
    """Deterministic S2 state machine with an explicit prospective ledger."""

    def __init__(
        self,
        namespace: Path,
        symbols: Iterable[str],
        history: Mapping[str, Mapping[str, list[float]]],
        nifty_history: Mapping[str, float],
        initial_nav: float = 1_000_000.0,
        cp3_decider: Callable[[Candidate], tuple[bool, list[str]]] | None = None,
        persist_evidence: bool = True,
    ) -> None:
        self.namespace = namespace
        self.symbols = tuple(symbols)
        self.history = history
        self.nifty_history = nifty_history
        self.cp3_decider = cp3_decider or (lambda _candidate: (True, ["SHADOW_CP3_RELEASE_BOUNDARY"]))
        self.persist_evidence = bool(persist_evidence)
        self.nav = float(initial_nav)
        self.day_start_nav = float(initial_nav)
        self.day_pnl = 0.0
        self.session_date: date | None = None
        self.bars: dict[str, dict[datetime, Bar]] = {symbol: {} for symbol in self.symbols}
        self.five: dict[str, dict[datetime, tuple[float, float, float, float, float]]] = {symbol: {} for symbol in self.symbols}
        self._cumulative_pv: dict[str, float] = {symbol: 0.0 for symbol in self.symbols}
        self._cumulative_volume: dict[str, float] = {symbol: 0.0 for symbol in self.symbols}
        self.attempted: set[str] = set()
        self.pending: dict[str, Candidate] = {}
        self.open_positions: dict[str, dict[str, Any]] = {}
        self.gross_exposure = 0.0
        self.candidates: list[dict[str, Any]] = []
        self.cp3_decisions: list[dict[str, Any]] = []
        self.fills: list[ShadowFill] = []
        self.incidents: list[dict[str, Any]] = []
        self.last_timestamp: dict[str, datetime] = {}
        self._seen_keys: set[tuple[str, date, datetime]] = set()
        self._invalid_symbols: set[str] = set()
        self._invalid_symbol_incidents: set[str] = set()

    def start_session(self, session_date: date, *, economic_signal_eligible: bool) -> None:
        if self.session_date is not None and self.session_date != session_date:
            raise RuntimeError("session already started")
        self.session_date = session_date
        self.day_start_nav = self.nav
        self.day_pnl = 0.0
        self.economic_signal_eligible = bool(economic_signal_eligible)

    def _record(self, directory: str, event: Mapping[str, Any]) -> None:
        if not self.persist_evidence:
            return
        append_jsonl(self.namespace / directory / f"{self.session_date}.jsonl", event)

    def ingest(self, bar: Bar) -> None:
        if self.session_date != bar.session_date:
            raise RuntimeError("bar session mismatch")
        if bar.symbol not in self.bars:
            self.incidents.append({"type": "UNKNOWN_SYMBOL", "symbol": bar.symbol})
            return
        if bar.key in self._seen_keys:
            self.incidents.append({"type": "DUPLICATE_BAR", "symbol": bar.symbol, "timestamp": bar.source_timestamp.isoformat()})
            return
        prior = self.last_timestamp.get(bar.symbol)
        if prior is not None and _aware(bar.source_timestamp) < prior:
            self.incidents.append({"type": "OUT_OF_ORDER_BAR", "symbol": bar.symbol, "timestamp": bar.source_timestamp.isoformat()})
            return
        if prior is None and _aware(bar.source_timestamp).time() != SESSION_OPEN:
            self._invalid_symbols.add(bar.symbol)
            if bar.symbol not in self._invalid_symbol_incidents:
                self.incidents.append({"type": "MISSING_SESSION_START", "symbol": bar.symbol, "first_timestamp": _aware(bar.source_timestamp).isoformat()})
                self._invalid_symbol_incidents.add(bar.symbol)
        if prior is not None and _aware(bar.source_timestamp) > prior + timedelta(minutes=1):
            self._invalid_symbols.add(bar.symbol)
            if bar.symbol not in self._invalid_symbol_incidents:
                self.incidents.append({"type": "MISSING_BAR_INTERVAL", "symbol": bar.symbol, "from": prior.isoformat(), "to": bar.source_timestamp.isoformat()})
                self._invalid_symbol_incidents.add(bar.symbol)
        self._seen_keys.add(bar.key)
        self.last_timestamp[bar.symbol] = _aware(bar.source_timestamp)
        self.bars[bar.symbol][_aware(bar.source_timestamp)] = bar
        if SESSION_OPEN <= _aware(bar.source_timestamp).time() < time(15, 30):
            self._cumulative_pv[bar.symbol] += ((bar.high + bar.low + bar.close) / 3.0) * bar.volume
            self._cumulative_volume[bar.symbol] += bar.volume
        # Avoid constructing a deep-copied raw payload during replay when
        # evidence persistence is explicitly disabled.  The previous call
        # evaluated ``asdict(bar)`` before _record could return, retaining a
        # full duplicate representation of millions of bars in memory.
        if self.persist_evidence:
            self._record("raw", {"event": "BAR", **{k: (v.isoformat() if isinstance(v, (date, datetime)) else v) for k, v in asdict(bar).items()}})
        label = completed_five_minute_label(bar.source_timestamp)
        if label is not None:
            self._finalize_bucket(bar.symbol, label)
            if self.economic_signal_eligible and label.time() in SIGNAL_TIMES:
                self._evaluate(bar.symbol, label)
        self._advance_positions(bar)

    def _finalize_bucket(self, symbol: str, label: datetime) -> None:
        # Select the exact five start-labelled constituents directly.  The
        # previous implementation rescanned the entire session for every
        # minute, which was semantically correct but made a full replay
        # unnecessarily quadratic in session length.
        raw = [
            self.bars[symbol].get(label - timedelta(minutes=offset))
            for offset in range(5, 0, -1)
        ]
        raw = [bar for bar in raw if bar is not None]
        if len(raw) != 5:
            self.incidents.append({"type": "INCOMPLETE_5M_BAR", "symbol": symbol, "label": label.isoformat(), "count": len(raw)})
            return
        raw.sort(key=lambda b: b.source_timestamp)
        self.five[symbol][label] = (raw[0].open, max(b.high for b in raw), min(b.low for b in raw), raw[-1].close, sum(b.volume for b in raw))
        self._record("signals", {"event": "BAR_FINALIZED", "symbol": symbol, "label": label.isoformat(), "source_last": raw[-1].source_timestamp.isoformat(), "receipt_last": raw[-1].receipt_timestamp.isoformat()})

    def _current_d(self, symbol: str, label: datetime) -> tuple[float, float] | None:
        total_volume = self._cumulative_volume[symbol]
        if total_volume <= 0:
            return None
        vwap = self._cumulative_pv[symbol] / total_volume
        close = self.five[symbol].get(label, (0, 0, 0, 0, 0))[3]
        if close <= 0:
            return None
        return close / vwap - 1.0, vwap

    def _close_at(self, symbol: str, label: datetime) -> float | None:
        row = self.five[symbol].get(label)
        return None if row is None else row[3]

    def _evaluate(self, symbol: str, label: datetime) -> None:
        if symbol in self.attempted:
            return
        if symbol in self._invalid_symbols:
            if symbol not in self._invalid_symbol_incidents:
                self.incidents.append({"type": "SYMBOL_SESSION_INVALID", "symbol": symbol, "label": label.isoformat()})
                self._invalid_symbol_incidents.add(symbol)
            return
        current = self._current_d(symbol, label)
        if current is None:
            self.incidents.append({"type": "MISSING_CURRENT_FEATURE", "symbol": symbol, "label": label.isoformat()})
            return
        d_t, target = current
        prior = self.history.get(symbol, {}).get(label.strftime("%H:%M"), [])
        if len(prior) != HISTORY_SESSIONS or any(not math.isfinite(float(x)) for x in prior):
            self.incidents.append({"type": "HISTORY_NOT_READY", "symbol": symbol, "label": label.isoformat(), "history_count": len(prior)})
            return
        median = sorted(float(x) for x in prior)[len(prior) // 2] if len(prior) % 2 else (sorted(float(x) for x in prior)[9] + sorted(float(x) for x in prior)[10]) / 2.0
        mad_values = sorted(abs(float(x) - median) for x in prior)
        mad = mad_values[10] if len(mad_values) % 2 else (mad_values[9] + mad_values[10]) / 2.0
        scale = max(1.4826 * mad, 0.0005)
        z = (d_t - median) / scale
        prior5 = self._close_at(symbol, label - timedelta(minutes=5))
        prior30 = self._close_at(symbol, label - timedelta(minutes=30))
        nifty_now = self.nifty_history.get(label.strftime("%H:%M"))
        nifty_30 = self.nifty_history.get((label - timedelta(minutes=30)).strftime("%H:%M"))
        close = self._close_at(symbol, label)
        if None in (prior5, prior30, nifty_now, nifty_30, close):
            self.incidents.append({"type": "MISSING_TURNAROUND_INPUT", "symbol": symbol, "label": label.isoformat()})
            return
        ret5 = close / prior5 - 1.0
        ret30_excess = (close / prior30 - 1.0) - (nifty_now / nifty_30 - 1.0)
        direction = 1 if z <= -2.5 and abs(d_t) >= 0.004 and ret5 > 0 and ret30_excess < 0 else -1 if z >= 2.5 and abs(d_t) >= 0.004 and ret5 < 0 and ret30_excess > 0 else 0
        if direction == 0:
            return
        candidate_id = sha256_bytes(canonical_json({"symbol": symbol, "session_date": self.session_date.isoformat(), "signal": label.isoformat(), "direction": direction}))
        candidate = Candidate(candidate_id, symbol, self.session_date, label, direction, d_t, z, target, close, ret5, ret30_excess)
        self.attempted.add(symbol)
        self.candidates.append(asdict(candidate))
        self._record("signals", {"event": "CANDIDATE", **{k: (v.isoformat() if isinstance(v, (date, datetime)) else v) for k, v in asdict(candidate).items()}})
        allowed, reasons = self.cp3_decider(candidate)
        decision = {"candidate_id": candidate_id, "signal_timestamp": label.isoformat(), "decision": "ALLOW" if allowed else "REJECT", "reason_codes": list(reasons), "cp3_state_hash": sha256_bytes(canonical_json({"allowed": allowed, "reasons": reasons}))}
        self.cp3_decisions.append(decision)
        self._record("cp3", decision)
        if allowed:
            self.pending[candidate_id] = candidate

    def _advance_positions(self, bar: Bar) -> None:
        # First process next-observable entries.  The bar is never the signal
        # bar because pending candidates are created only at a completed 5m label.
        for candidate_id, candidate in list(self.pending.items()):
            if candidate.symbol != bar.symbol:
                continue
            earliest = candidate.signal_timestamp + timedelta(minutes=1)
            latest = candidate.signal_timestamp + timedelta(minutes=MAX_ENTRY_DELAY_MINUTES)
            if _aware(bar.source_timestamp) < earliest:
                continue
            if _aware(bar.source_timestamp) > latest:
                self.pending.pop(candidate_id, None)
                self._record("incidents", {"type": "ENTRY_MISSED", "candidate_id": candidate_id})
                continue
            stop = symmetric_target_stop(bar.open, candidate.target)
            stop_distance = abs(bar.open - stop) / bar.open if bar.open > 0 else math.inf
            quantity = size_for_nav(self.nav, bar.open, stop)
            self.pending.pop(candidate_id, None)
            notional = bar.open * quantity
            risk_reject = (
                quantity <= 0
                or not (MIN_STOP_DISTANCE <= stop_distance <= MAX_STOP_DISTANCE)
                or self.day_pnl <= -DAILY_LOSS_FRACTION * self.day_start_nav
                or len(self.open_positions) >= MAX_CONCURRENT_POSITIONS
                or self.gross_exposure + notional > GROSS_EXPOSURE_FRACTION * self.nav
            )
            if risk_reject:
                self._record("cp3", {"candidate_id": candidate_id, "decision": "REJECT", "reason_codes": ["RISK_GATE"]})
                continue
            position = {"candidate": candidate, "entry_timestamp": _aware(bar.source_timestamp), "entry_price": bar.open, "quantity": quantity, "stop": stop}
            self.open_positions[candidate_id] = position
            self.gross_exposure += notional
            self._record("fills", {"event": "SHADOW_ENTRY", "candidate_id": candidate_id, "symbol": bar.symbol, "timestamp": bar.source_timestamp.isoformat(), "price": bar.open, "quantity": quantity, "target": candidate.target, "stop": stop})
        for candidate_id, position in list(self.open_positions.items()):
            if position["candidate"].symbol != bar.symbol or _aware(bar.source_timestamp) < position["entry_timestamp"]:
                continue
            candidate = position["candidate"]
            exit_price = None
            reason = None
            if candidate.direction > 0:
                if bar.open <= position["stop"]:
                    exit_price, reason = bar.open, "STOP_GAP"
                elif bar.low <= position["stop"]:
                    exit_price, reason = position["stop"], "STOP"
                elif bar.high >= candidate.target:
                    exit_price, reason = candidate.target, "TARGET"
            else:
                if bar.open >= position["stop"]:
                    exit_price, reason = bar.open, "STOP_GAP"
                elif bar.high >= position["stop"]:
                    exit_price, reason = position["stop"], "STOP"
                elif bar.low <= candidate.target:
                    exit_price, reason = candidate.target, "TARGET"
            if exit_price is None and _aware(bar.source_timestamp).time() >= TIME_EXIT:
                exit_price, reason = bar.open, "TIME"
            if exit_price is not None:
                notional = position["entry_price"] * position["quantity"]
                gross = candidate.direction * (exit_price - position["entry_price"]) * position["quantity"]
                primary = notional * PRIMARY_COST_BPS / 10000.0
                stress = notional * STRESS_COST_BPS / 10000.0
                fill = ShadowFill(candidate.candidate_id, candidate.symbol, candidate.session_date, candidate.direction, candidate.signal_timestamp, position["entry_timestamp"], position["entry_price"], position["quantity"], candidate.target, position["stop"], _aware(bar.source_timestamp), exit_price, reason, gross, primary, stress, gross - primary, gross - stress, self.nav)
                self.fills.append(fill)
                self.nav += fill.primary_net_pnl
                self.day_pnl += fill.primary_net_pnl
                self.gross_exposure -= position["entry_price"] * position["quantity"]
                if self.gross_exposure < 0 and self.gross_exposure > -1e-9:
                    self.gross_exposure = 0.0
                self._record("fills", {"event": "SHADOW_EXIT", **{k: (v.isoformat() if isinstance(v, (date, datetime)) else v) for k, v in asdict(fill).items()}})
                self.open_positions.pop(candidate_id, None)

    def finalize(self) -> dict[str, Any]:
        if self.open_positions:
            self.incidents.append({"type": "OPEN_POSITION_AT_FINALIZE", "count": len(self.open_positions)})
        summary = {
            "session_date": self.session_date.isoformat() if self.session_date else None,
            "session_valid": not any(i["type"] in {"UNKNOWN_SYMBOL", "INVALID_OHLCV", "MISSING_SESSION_START", "MISSING_BAR_INTERVAL", "SYMBOL_SESSION_INVALID", "OPEN_POSITION_AT_FINALIZE"} for i in self.incidents),
            "economic_signal_eligible": bool(getattr(self, "economic_signal_eligible", False)),
            "signals": len(self.candidates),
            "cp3_allowed": sum(1 for x in self.cp3_decisions if x["decision"] == "ALLOW"),
            "cp3_rejected": sum(1 for x in self.cp3_decisions if x["decision"] == "REJECT"),
            "shadow_trades": len(self.fills),
            "execution_incidents": self.incidents,
            "start_nav": self.day_start_nav,
            "end_nav": self.nav,
            "daily_net_pnl": self.day_pnl,
            "open_positions": len(self.open_positions),
        }
        summary["session_hash"] = (
            atomic_json(self.namespace / "daily" / f"{self.session_date}.json", summary)
            if self.persist_evidence
            else sha256_bytes(canonical_json(summary))
        )
        return summary

    def snapshot(self) -> dict[str, Any]:
        """Serialize exactly-once state for crash/restart recovery."""
        return {
            "session_date": self.session_date.isoformat() if self.session_date else None,
            "economic_signal_eligible": bool(getattr(self, "economic_signal_eligible", False)),
            "nav": self.nav,
            "day_start_nav": self.day_start_nav,
            "day_pnl": self.day_pnl,
            "attempted": sorted(self.attempted),
            "invalid_symbols": sorted(self._invalid_symbols),
            "bars": {
                symbol: [
                    {k: (v.isoformat() if isinstance(v, (date, datetime)) else v) for k, v in asdict(value).items()}
                    for value in sorted(rows.values(), key=lambda x: x.source_timestamp)
                ]
                for symbol, rows in self.bars.items()
            },
            "candidates": self.candidates,
            "cp3_decisions": self.cp3_decisions,
            "pending": {key: {k: (v.isoformat() if isinstance(v, (date, datetime)) else v) for k, v in asdict(value).items()} for key, value in self.pending.items()},
            "open_positions": {
                key: {
                    "candidate": {k: (v.isoformat() if isinstance(v, (date, datetime)) else v) for k, v in asdict(value["candidate"]).items()},
                    "entry_timestamp": value["entry_timestamp"].isoformat(),
                    "entry_price": value["entry_price"],
                    "quantity": value["quantity"],
                    "stop": value["stop"],
                }
                for key, value in self.open_positions.items()
            },
            "fills": [{k: (v.isoformat() if isinstance(v, (date, datetime)) else v) for k, v in asdict(value).items()} for value in self.fills],
            "incidents": self.incidents,
        }

    def restore(self, value: Mapping[str, Any]) -> None:
        session = value.get("session_date")
        if not session:
            raise ValueError("checkpoint has no session")
        self.start_session(date.fromisoformat(session), economic_signal_eligible=bool(value.get("economic_signal_eligible", False)))
        self.nav = float(value["nav"])
        self.day_start_nav = float(value["day_start_nav"])
        self.day_pnl = float(value["day_pnl"])
        self.attempted = set(value.get("attempted", []))
        self._invalid_symbols = set(value.get("invalid_symbols", []))
        self._invalid_symbol_incidents = {str(x.get("symbol")) for x in value.get("incidents", []) if x.get("type") in {"MISSING_SESSION_START", "MISSING_BAR_INTERVAL", "SYMBOL_SESSION_INVALID"}}
        self.candidates = list(value.get("candidates", []))
        self.cp3_decisions = list(value.get("cp3_decisions", []))
        self.incidents = list(value.get("incidents", []))
        self.bars = {symbol: {} for symbol in self.symbols}
        self.five = {symbol: {} for symbol in self.symbols}
        self._cumulative_pv = {symbol: 0.0 for symbol in self.symbols}
        self._cumulative_volume = {symbol: 0.0 for symbol in self.symbols}
        self._seen_keys = set()
        self.last_timestamp = {}
        for symbol, rows in value.get("bars", {}).items():
            for row in rows:
                parsed = {k: (date.fromisoformat(v) if k == "session_date" else datetime.fromisoformat(v) if k in {"source_timestamp", "receipt_timestamp", "finalized_at"} and v is not None else v) for k, v in row.items()}
                item = Bar(**parsed)
                self.bars[symbol][item.source_timestamp] = item
                self._seen_keys.add(item.key)
                self.last_timestamp[symbol] = max(self.last_timestamp.get(symbol, item.source_timestamp), item.source_timestamp)
                if SESSION_OPEN <= item.source_timestamp.time() < time(15, 30):
                    self._cumulative_pv[symbol] += ((item.high + item.low + item.close) / 3.0) * item.volume
                    self._cumulative_volume[symbol] += item.volume
        labels = sorted({completed_five_minute_label(ts) for rows in self.bars.values() for ts in rows if completed_five_minute_label(ts) is not None})
        for symbol in self.symbols:
            for label in labels:
                raw = [b for ts, b in self.bars[symbol].items() if label - timedelta(minutes=5) <= ts < label]
                if len(raw) == 5:
                    raw.sort(key=lambda b: b.source_timestamp)
                    self.five[symbol][label] = (raw[0].open, max(b.high for b in raw), min(b.low for b in raw), raw[-1].close, sum(b.volume for b in raw))
        self.candidates = list(value.get("candidates", []))
        self.cp3_decisions = list(value.get("cp3_decisions", []))
        self.attempted = set(value.get("attempted", []))
        self.incidents = list(value.get("incidents", []))
        def candidate_from(row: Mapping[str, Any]) -> Candidate:
            return Candidate(row["candidate_id"], row["symbol"], date.fromisoformat(row["session_date"]), datetime.fromisoformat(row["signal_timestamp"]), int(row["direction"]), float(row["d_t"]), float(row["robust_z"]), float(row["target"]), float(row["signal_close"]), float(row["ret5"]), float(row["ret30_excess"]))
        self.pending = {key: candidate_from(row) for key, row in value.get("pending", {}).items()}
        self.open_positions = {}
        for key, row in value.get("open_positions", {}).items():
            self.open_positions[key] = {
                "candidate": candidate_from(row["candidate"]),
                "entry_timestamp": datetime.fromisoformat(row["entry_timestamp"]),
                "entry_price": float(row["entry_price"]),
                "quantity": int(row["quantity"]),
                "stop": float(row["stop"]),
            }
        self.fills = []
        for row in value.get("fills", []):
            parsed = {k: (date.fromisoformat(v) if k == "session_date" else datetime.fromisoformat(v) if k in {"signal_timestamp", "entry_timestamp", "exit_timestamp"} else v) for k, v in row.items()}
            self.fills.append(ShadowFill(**parsed))


def replay_bars(runtime: S2ShadowRuntime, bars: Iterable[Bar], session_date: date, *, economic_signal_eligible: bool) -> dict[str, Any]:
    runtime.start_session(session_date, economic_signal_eligible=economic_signal_eligible)
    for bar in sorted(bars, key=lambda x: (x.source_timestamp, x.symbol)):
        runtime.ingest(bar)
    return runtime.finalize()

