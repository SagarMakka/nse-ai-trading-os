"""Synthetic-only PSRR V1 engineering primitives.

These primitives deliberately contain no market-data loader and no broker/order
client. They support deterministic reservation, guarded PAPER state, outcome-
blind feasibility counts, parity comparison, and synthetic bootstrap testing.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Iterable, Sequence


@dataclass(frozen=True)
class Candidate:
    issuer: str
    session: str
    completion: str
    direction: str
    entry_event: str


@dataclass(frozen=True)
class RawMinute:
    label: str
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: int


def completed_five_minute(raw: Sequence[RawMinute], completion_label: str) -> dict:
    """Build one completed candle only from exactly five contiguous raw bars."""
    if len(raw) != 5:
        raise ValueError("incomplete five-minute candle")
    return {
        "completion": completion_label,
        "open": raw[0].open,
        "high": max(x.high for x in raw),
        "low": min(x.low for x in raw),
        "close": raw[-1].close,
        "volume": sum(x.volume for x in raw),
    }


def canonical_signal(range_low: Decimal, range_high: Decimal, candle: dict) -> str | None:
    """Frozen strict rejection rules; no entry or outcome calculation."""
    inside_open = range_low < candle["open"] < range_high
    inside_close = range_low < candle["close"] < range_high
    breaches_low = candle["low"] < range_low
    breaches_high = candle["high"] > range_high
    if not inside_open or not inside_close or (breaches_low and breaches_high):
        return None
    if breaches_low:
        return "BUY"
    if breaches_high:
        return "SELL"
    return None


def independent_signal(range_low: Decimal, range_high: Decimal, candle: dict) -> str | None:
    """Independently written oracle for the synthetic signal contract."""
    o, c = candle["open"], candle["close"]
    if not (range_low < o < range_high and range_low < c < range_high):
        return None
    low_break = candle["low"] < range_low
    high_break = candle["high"] > range_high
    if low_break == high_break:
        return None
    return "BUY" if low_break else "SELL"


@dataclass
class ReservationJournal:
    max_slots: int = 3
    attempts_per_issuer_day: int = 1
    consumed_issuer_days: set[tuple[str, str]] = field(default_factory=set)
    reserved: list[Candidate] = field(default_factory=list)
    rejected: list[tuple[Candidate, str]] = field(default_factory=list)

    def append(self, candidate: Candidate) -> str:
        key = (candidate.issuer, candidate.session)
        if key in self.consumed_issuer_days:
            self.rejected.append((candidate, "ONE_ATTEMPT_ALREADY_CONSUMED"))
            return "REJECTED"
        self.consumed_issuer_days.add(key)
        if len(self.reserved) >= self.max_slots:
            self.rejected.append((candidate, "DAILY_ATTEMPT_LIMIT"))
            return "REJECTED"
        self.reserved.append(candidate)
        return "RESERVED"


@dataclass
class PaperPosition:
    candidate: Candidate
    state: str = "RESERVED"
    entry_price: Decimal | None = None
    stop: Decimal | None = None
    target: Decimal | None = None
    incident: str | None = None


class GuardedPaperAdapter:
    """Non-broker adapter with fail-closed pre-fill state transitions."""

    def __init__(self) -> None:
        self.positions: dict[str, PaperPosition] = {}

    def reserve(self, candidate: Candidate) -> PaperPosition:
        position = PaperPosition(candidate)
        self.positions[candidate.issuer + ":" + candidate.session] = position
        return position

    def fill(self, position: PaperPosition, *, observed_event: str | None,
             entry_price: Decimal | None, stop: Decimal | None,
             target: Decimal | None, cp3_allowed: bool,
             geometry_valid: bool) -> bool:
        if position.state != "RESERVED" or not observed_event or entry_price is None:
            position.state = "REJECTED"
            position.incident = "MISSING_OR_STALE_T1_EVENT"
            return False
        if not cp3_allowed:
            position.state = "REJECTED"
            position.incident = "CP3_REJECTED"
            return False
        if not geometry_valid or stop is None or target is None:
            position.state = "REJECTED"
            position.incident = "GEOMETRY_REJECTED"
            return False
        position.state = "OPEN"
        position.entry_price, position.stop, position.target = entry_price, stop, target
        return True

    def close(self, position: PaperPosition, reason: str) -> None:
        if position.state == "OPEN":
            position.state = "CLOSED"
            position.incident = reason if reason not in {"TARGET", "STOP", "TIMEOUT"} else None


@dataclass(frozen=True)
class FeasibilityRecord:
    issuer: str
    session: str
    candidate: bool
    reserved: bool
    static_geometry_admissible: bool


def outcome_blind_feasibility(records: Iterable[FeasibilityRecord]) -> dict[str, int]:
    """Count only pre-outcome structural opportunities."""
    rows = list(records)
    return {
        "raw_candidates": sum(r.candidate for r in rows),
        "reserved_attempts": sum(r.reserved for r in rows),
        "static_geometry_admissible": sum(r.static_geometry_admissible for r in rows),
        "active_sessions": len({r.session for r in rows if r.candidate}),
        "issuers": len({r.issuer for r in rows if r.candidate}),
    }


def compare_ledgers(reference: Sequence[dict], replay: Sequence[dict]) -> dict[str, int | bool]:
    if len(reference) != len(replay):
        return {"equal": False, "reference_count": len(reference), "replay_count": len(replay), "mismatches": abs(len(reference) - len(replay))}
    mismatches = sum(a != b for a, b in zip(reference, replay))
    return {"equal": mismatches == 0, "reference_count": len(reference), "replay_count": len(replay), "mismatches": mismatches}


def moving_block_indices(length: int, block: int, seed: int, reps: int = 10) -> list[list[int]]:
    """Deterministic synthetic-only index generator; no project data access."""
    import numpy as np
    if length <= 0 or block <= 0 or block > length:
        raise ValueError("invalid bootstrap geometry")
    rng = np.random.Generator(np.random.PCG64(seed))
    starts = list(range(length - block + 1))
    out: list[list[int]] = []
    for _ in range(reps):
        indices: list[int] = []
        while len(indices) < length:
            start = int(rng.choice(starts))
            indices.extend((start + offset) % length for offset in range(block))
        out.append(indices[:length])
    return out


def independent_bootstrap_means(values: Sequence[float], block: int, seed: int,
                                reps: int = 10) -> list[float]:
    """Independent synthetic statistical oracle over caller-supplied fixtures.

    This function intentionally accepts only explicit in-memory test values. It
    has no project-data or result-ledger access and is not an economic runner.
    """
    if not values:
        raise ValueError("empty bootstrap input")
    samples = moving_block_indices(len(values), block, seed, reps)
    return [sum(float(values[i]) for i in indices) / len(indices) for indices in samples]
