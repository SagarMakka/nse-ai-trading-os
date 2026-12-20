"""Bounded, data-only intelligence for the CP4 paper pipeline.

The provider receives a serialized market snapshot and returns structured data.
It never receives a database, ledger, broker client, or runtime authority.
Validation is fail-closed; the supervisor owns the subsequent deterministic
sizing and CP3 risk handoff.
"""

import asyncio
import hashlib
import json
import math
import time
from dataclasses import asdict, dataclass
from datetime import date, datetime, timezone
from typing import Any, Protocol

from .calendar import MarketPhase

PROMPT_VERSION = "cp4-market-intelligence-v1"
DECISION_SCHEMA_VERSION = "cp4-decision-v1"
MAX_PROPOSALS = 3
MAX_RESULT_BYTES = 16_384


def _utc(value: datetime) -> datetime:
    return value.astimezone(timezone.utc) if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _iso(value: datetime) -> str:
    return _utc(value).isoformat()


def _finite_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))


def _strict_int(value: Any) -> int | None:
    if not isinstance(value, int) or isinstance(value, bool):
        return None
    return value


@dataclass(frozen=True)
class BarEvidence:
    interval: str
    bucket_start: str
    bucket_end: str
    open_minor: int
    high_minor: int
    low_minor: int
    close_minor: int
    volume: float | None
    evidence_ref: str


@dataclass(frozen=True)
class SymbolSnapshot:
    symbol: str
    instrument_id: str
    quote_price_minor: int | None
    quote_provider_ts: str | None
    quote_received_ts: str | None
    quote_age_seconds: float | None
    eligible: bool
    missing_data: tuple[str, ...]
    observations: dict[str, float | int | None]
    bars_5m: tuple[BarEvidence, ...]
    bars_1m: tuple[BarEvidence, ...]
    evidence_refs: tuple[str, ...]


@dataclass(frozen=True)
class MarketSnapshot:
    cycle_id: str
    exchange_date: str
    as_of_timestamp: str
    latest_completed_5m_bar: str
    session_phase: str
    data_health: str
    universe_version: str
    eligible_symbols: tuple[str, ...]
    symbols: tuple[SymbolSnapshot, ...]
    market_context: dict[str, Any]
    input_hash: str

    def payload(self) -> dict[str, Any]:
        return {
            "cycle_id": self.cycle_id,
            "exchange_date": self.exchange_date,
            "as_of_timestamp": self.as_of_timestamp,
            "latest_completed_5m_bar": self.latest_completed_5m_bar,
            "session_phase": self.session_phase,
            "data_health": self.data_health,
            "universe_version": self.universe_version,
            "eligible_symbols": list(self.eligible_symbols),
            "symbols": [
                {
                    "symbol": item.symbol,
                    "instrument_id": item.instrument_id,
                    "quote_price_minor": item.quote_price_minor,
                    "quote_provider_ts": item.quote_provider_ts,
                    "quote_received_ts": item.quote_received_ts,
                    "quote_age_seconds": item.quote_age_seconds,
                    "eligible": item.eligible,
                    "missing_data": list(item.missing_data),
                    "observations": item.observations,
                    "bars_5m": [asdict(bar) for bar in item.bars_5m],
                    "bars_1m": [asdict(bar) for bar in item.bars_1m],
                    "evidence_refs": list(item.evidence_refs),
                }
                for item in self.symbols
            ],
            "market_context": self.market_context,
        }


def universe_version(symbols: tuple[str, ...]) -> str:
    value = "|".join(sorted(symbols)).encode()
    return hashlib.sha256(value).hexdigest()[:16]


def make_cycle_id(exchange_date: date | str, bar_end: datetime | str,
                  symbols: tuple[str, ...], model: str) -> str:
    date_value = exchange_date.isoformat() if isinstance(exchange_date, date) else str(exchange_date)
    bar_value = _iso(bar_end) if isinstance(bar_end, datetime) else str(bar_end)
    raw = "|".join((date_value, bar_value, universe_version(symbols), PROMPT_VERSION,
                    DECISION_SCHEMA_VERSION, model))
    return "cycle-" + hashlib.sha256(raw.encode()).hexdigest()[:32]


def deterministic_quantity(entry_price_minor: int, stop_price_minor: int,
                           max_trade_risk_minor: int, lot_size: int) -> int:
    distance = abs(entry_price_minor - stop_price_minor)
    if distance <= 0 or lot_size <= 0 or max_trade_risk_minor <= 0:
        return 0
    return (max_trade_risk_minor // distance // lot_size) * lot_size


class SnapshotUnavailable(ValueError):
    pass


class MarketSnapshotBuilder:
    """Read-only builder using only candles and quotes available at ``as_of``."""

    def __init__(self, database, registry, quotes, quote_max_age: float):
        self.database = database
        self.registry = registry
        self.quotes = quotes
        self.quote_max_age = quote_max_age

    @staticmethod
    def _bars(rows, symbol: str, interval: str) -> tuple[BarEvidence, ...]:
        return tuple(
            BarEvidence(interval, row[0], row[1], row[2], row[3], row[4], row[5], row[6],
                        f"{symbol}:{interval}:{row[0]}")
            for row in rows
        )

    @staticmethod
    def _observations(bars: tuple[BarEvidence, ...], quote_price: int | None) -> dict[str, float | int | None]:
        closes = [bar.close_minor for bar in reversed(bars)]
        ranges = [bar.high_minor - bar.low_minor for bar in reversed(bars)]
        volumes = [bar.volume for bar in reversed(bars) if bar.volume is not None]
        # Completed closes are historical context.  The current quote is the
        # only valid as-of execution reference when one is available.
        current = quote_price if quote_price is not None else (closes[-1] if closes else None)
        def ret(index: int) -> float | None:
            if current is None or len(closes) <= index or closes[-1 - index] == 0:
                return None
            return round((current / closes[-1 - index]) - 1.0, 8)
        prior_ranges = ranges[:-1]
        return {
            "current_price_minor": current,
            "return_5m": ret(1),
            "return_15m": ret(3),
            "return_30m": ret(6),
            "session_return": (round((current / closes[0]) - 1.0, 8)
                               if current is not None and closes and closes[0] else None),
            "realized_volatility": (round(sum(abs((closes[i] / closes[i - 1]) - 1.0)
                                              for i in range(1, len(closes)) if closes[i - 1]) /
                                          max(1, len(closes) - 1), 8)
                                    if len(closes) > 1 else None),
            "range_current_minor": ranges[-1] if ranges else None,
            "range_average_prior_minor": (round(sum(prior_ranges) / len(prior_ranges), 4)
                                           if prior_ranges else None),
            "recent_high_minor": max((bar.high_minor for bar in bars), default=None),
            "recent_low_minor": min((bar.low_minor for bar in bars), default=None),
            "volume_current": bars[0].volume if bars else None,
            "volume_average_prior": (sum(volumes[1:]) / len(volumes[1:])
                                     if len(volumes) > 1 else None),
        }

    def build(self, *, as_of: datetime, exchange_date: date, phase: MarketPhase,
              latest_completed_bar_end: datetime, model: str) -> MarketSnapshot:
        as_of = _utc(as_of)
        latest_end = _utc(latest_completed_bar_end)
        if latest_end > as_of:
            raise SnapshotUnavailable("FUTURE_BAR_CUTOFF")
        symbols = tuple(item.symbol for item in self.registry.all())
        version = universe_version(symbols)
        items: list[SymbolSnapshot] = []
        cutoff = _iso(as_of)
        latest_cutoff = _iso(latest_end)
        for instrument in self.registry.all():
            rows_5m = self.database.connection.execute(
                """SELECT bucket_start,bucket_end,open_minor,high_minor,low_minor,close_minor,volume
                FROM candles WHERE canonical_id=? AND interval='5m' AND completion_status='COMPLETED'
                AND bucket_end<=? AND bucket_end<=? ORDER BY bucket_start DESC LIMIT 12""",
                (instrument.canonical_id, cutoff, latest_cutoff),
            ).fetchall()
            rows_1m = self.database.connection.execute(
                """SELECT bucket_start,bucket_end,open_minor,high_minor,low_minor,close_minor,volume
                FROM candles WHERE canonical_id=? AND interval='1m' AND completion_status='COMPLETED'
                AND bucket_end<=? ORDER BY bucket_start DESC LIMIT 15""",
                (instrument.canonical_id, cutoff),
            ).fetchall()
            bars_5m = self._bars(rows_5m, instrument.symbol, "5m")
            bars_1m = self._bars(rows_1m, instrument.symbol, "1m")
            quote = self.quotes.get(instrument.canonical_id)
            missing: list[str] = []
            quote_age = None
            if quote is None:
                missing.append("QUOTE")
            else:
                quote_age = (as_of - _utc(quote.received_ts)).total_seconds()
                if quote_age < -2 or quote_age > self.quote_max_age:
                    missing.append("STALE_QUOTE")
                if _utc(quote.received_ts) > as_of:
                    missing.append("FUTURE_QUOTE")
                provider_age = (as_of - _utc(quote.provider_ts)).total_seconds()
                if provider_age < -2 or provider_age > self.quote_max_age:
                    missing.append("STALE_PROVIDER_QUOTE")
                if _utc(quote.provider_ts) > as_of:
                    missing.append("FUTURE_PROVIDER_QUOTE")
            if not bars_5m:
                missing.append("5M_BARS")
            elif _utc(datetime.fromisoformat(bars_5m[0].bucket_end)) != latest_end:
                missing.append("LATEST_5M_BAR")
            if len(bars_5m) < 3:
                missing.append("INSUFFICIENT_5M_CONTEXT")
            eligible = not missing and instrument.tradable and instrument.exchange == "NSE" and instrument.segment == "EQUITY"
            if not instrument.tradable or instrument.exchange != "NSE" or instrument.segment != "EQUITY":
                missing.append("INSTRUMENT_NOT_ELIGIBLE")
            items.append(SymbolSnapshot(
                instrument.symbol, instrument.canonical_id,
                None if quote is None else quote.price_minor,
                None if quote is None else _iso(quote.provider_ts),
                None if quote is None else _iso(quote.received_ts),
                quote_age, eligible, tuple(dict.fromkeys(missing)),
                self._observations(bars_5m, None if quote is None else quote.price_minor),
                bars_5m, bars_1m,
                tuple(bar.evidence_ref for bar in bars_5m + bars_1m),
            ))
        eligible_symbols = tuple(item.symbol for item in items if item.eligible)
        returns = [item.observations["return_5m"] for item in items
                   if item.eligible and item.observations["return_5m"] is not None]
        context = {
            "tracked_symbols": len(items),
            "eligible_symbols": len(eligible_symbols),
            "breadth_positive_5m": sum(value > 0 for value in returns),
            "breadth_negative_5m": sum(value < 0 for value in returns),
            "breadth_available": bool(returns),
        }
        health = "HEALTHY" if phase == MarketPhase.OPEN and eligible_symbols else "DEGRADED"
        cycle_id = make_cycle_id(exchange_date, latest_end, symbols, model)
        unsigned = {
            "cycle_id": cycle_id, "exchange_date": exchange_date.isoformat(),
            "as_of_timestamp": _iso(as_of), "latest_completed_5m_bar": _iso(latest_end),
            "session_phase": phase.value, "data_health": health,
            "universe_version": version, "eligible_symbols": list(eligible_symbols),
            "symbols": [asdict(item) for item in items], "market_context": context,
        }
        input_hash = hashlib.sha256(json.dumps(unsigned, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        return MarketSnapshot(cycle_id, exchange_date.isoformat(), _iso(as_of), _iso(latest_end),
                              phase.value, health, version, eligible_symbols, tuple(items), context, input_hash)


class IntelligenceProvider(Protocol):
    name: str
    model: str

    async def decide(self, snapshot: MarketSnapshot) -> dict[str, Any]: ...


class ProviderFailure(RuntimeError):
    def __init__(self, code: str, message: str = "intelligence provider failure"):
        super().__init__(message)
        self.code = code


class FakeIntelligenceProvider:
    name = "fake"

    def __init__(self, model: str = "fake-cp4-v1", response: dict[str, Any] | None = None,
                 delay: float = 0.0, failure: str | None = None):
        self.model = model
        self.response = response
        self.delay = delay
        self.failure = failure
        self.calls = 0

    async def decide(self, snapshot: MarketSnapshot) -> dict[str, Any]:
        self.calls += 1
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.failure:
            raise ProviderFailure(self.failure)
        if self.response is not None:
            return json.loads(json.dumps(self.response))
        return {
            "decision": "NO_TRADE",
            "market_regime": {"label": "UNRESOLVED", "confidence": 0.0, "reason_codes": ["FAKE_DEFAULT"]},
            "proposals": [], "uncertainty_flags": ["TEST_PROVIDER"],
            "no_trade_reason_codes": ["NO_TEST_INTENT"],
        }


@dataclass(frozen=True)
class ProposalIntent:
    symbol: str
    side: str
    setup_label: str
    confidence: float
    stop_price_minor: int
    target_price_minor: int
    expected_horizon_minutes: int
    thesis: str
    invalidation: str
    evidence_refs: tuple[str, ...]


@dataclass(frozen=True)
class ValidatedDecision:
    decision: str
    market_regime: dict[str, Any]
    proposals: tuple[ProposalIntent, ...]
    uncertainty_flags: tuple[str, ...]
    no_trade_reason_codes: tuple[str, ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "decision": self.decision,
            "market_regime": self.market_regime,
            "proposals": [asdict(item) for item in self.proposals],
            "uncertainty_flags": list(self.uncertainty_flags),
            "no_trade_reason_codes": list(self.no_trade_reason_codes),
        }


class DecisionValidator:
    @staticmethod
    def _strings(value: Any, field: str, *, required: bool = False) -> tuple[str, ...]:
        if (not isinstance(value, list) or len(value) > 32 or (required and not value)
                or any(not isinstance(item, str) or not item or len(item) > 128 for item in value)):
            raise ValueError(f"INVALID_{field.upper()}")
        return tuple(value)

    def validate(self, raw: Any, snapshot: MarketSnapshot) -> ValidatedDecision:
        if not isinstance(raw, dict):
            raise ValueError("INVALID_DECISION_OBJECT")
        if set(raw) != {"decision", "market_regime", "proposals", "uncertainty_flags", "no_trade_reason_codes"}:
            raise ValueError("DECISION_SCHEMA_DRIFT")
        decision = raw["decision"]
        if decision not in {"NO_TRADE", "PROPOSE"}:
            raise ValueError("INVALID_DECISION")
        regime = raw["market_regime"]
        if not isinstance(regime, dict) or set(regime) != {"label", "confidence", "reason_codes"}:
            raise ValueError("INVALID_MARKET_REGIME")
        if not isinstance(regime["label"], str) or not regime["label"] or len(regime["label"]) > 128:
            raise ValueError("INVALID_REGIME_LABEL")
        if not _finite_number(regime["confidence"]) or not 0 <= float(regime["confidence"]) <= 1:
            raise ValueError("INVALID_REGIME_CONFIDENCE")
        regime = {"label": regime["label"], "confidence": float(regime["confidence"]),
                  "reason_codes": list(self._strings(regime["reason_codes"], "regime_reason_codes"))}
        uncertainty = self._strings(raw["uncertainty_flags"], "uncertainty_flags")
        no_trade = self._strings(raw["no_trade_reason_codes"], "no_trade_reason_codes")
        proposals = raw["proposals"]
        if not isinstance(proposals, list) or len(proposals) > MAX_PROPOSALS:
            raise ValueError("TOO_MANY_PROPOSALS")
        if decision == "NO_TRADE" and proposals:
            raise ValueError("NO_TRADE_WITH_PROPOSALS")
        if decision == "PROPOSE" and not proposals:
            raise ValueError("PROPOSE_WITHOUT_PROPOSAL")
        eligible = {item.symbol: item for item in snapshot.symbols if item.eligible}
        seen: set[tuple[str, str]] = set()
        normalized: list[ProposalIntent] = []
        for item in proposals:
            required = {"symbol", "side", "setup_label", "confidence", "stop_price_minor", "target_price_minor",
                        "expected_horizon_minutes", "thesis", "invalidation", "evidence_refs"}
            if not isinstance(item, dict) or set(item) != required:
                raise ValueError("PROPOSAL_SCHEMA_DRIFT")
            symbol = item["symbol"]
            side = item["side"]
            if symbol not in eligible:
                raise ValueError("UNKNOWN_OR_INELIGIBLE_SYMBOL")
            if side not in {"BUY", "SELL"}:
                raise ValueError("UNSUPPORTED_SIDE")
            key = (symbol, side)
            if key in seen:
                raise ValueError("DUPLICATE_PROPOSAL")
            seen.add(key)
            stop = _strict_int(item["stop_price_minor"])
            target = _strict_int(item["target_price_minor"])
            quote = eligible[symbol].quote_price_minor
            geometry_ok = False
            if stop is not None and target is not None and quote is not None:
                geometry_ok = (stop < quote < target) if side == "BUY" else (target < quote < stop)
            if stop is None or target is None or stop <= 0 or target <= 0 or quote is None or not geometry_ok:
                raise ValueError("INVALID_PRICE_GEOMETRY")
            confidence = item["confidence"]
            if not _finite_number(confidence) or not 0 <= float(confidence) <= 1:
                raise ValueError("INVALID_PROPOSAL_CONFIDENCE")
            horizon = _strict_int(item["expected_horizon_minutes"])
            if horizon is None or not 1 <= horizon <= 1440:
                raise ValueError("INVALID_HORIZON")
            setup = item["setup_label"]
            thesis = item["thesis"]
            invalidation = item["invalidation"]
            if any(not isinstance(value, str) or not value or len(value) > 512 for value in (setup, thesis, invalidation)):
                raise ValueError("INVALID_PROPOSAL_TEXT")
            refs = self._strings(item["evidence_refs"], "evidence_refs", required=True)
            available = set(eligible[symbol].evidence_refs)
            if not set(refs).issubset(available):
                raise ValueError("UNKNOWN_EVIDENCE_REFERENCE")
            normalized.append(ProposalIntent(symbol, side, setup[:128], float(confidence), stop, target,
                                              horizon, thesis, invalidation, refs))
        return ValidatedDecision(decision, regime, tuple(normalized), uncertainty, no_trade)


@dataclass(frozen=True)
class IntelligenceOutcome:
    cycle_id: str
    status: str
    decision: ValidatedDecision | None = None
    error_code: str | None = None
    latency_ms: int | None = None


class IntelligenceEngine:
    """Owns one bounded call per cycle and never performs economic mutation."""

    def __init__(self, provider: IntelligenceProvider, database, *, mode: str,
                 timeout: float, max_staleness: float, max_calls: int, cooldown_cycles: int,
                 max_retries: int = 0, on_valid=None):
        self.provider = provider
        self.database = database
        self.mode = mode
        self.timeout = timeout
        self.max_staleness = max_staleness
        self.max_calls = max_calls
        self.cooldown_cycles = cooldown_cycles
        self.max_retries = max_retries
        self.on_valid = on_valid
        self.calls = database.intelligence_call_count()
        self.failures = 0
        self.cooldown_remaining = 0
        self.inflight: set[str] = set()
        self.last: IntelligenceOutcome | None = None

    def status(self) -> dict[str, Any]:
        last = self.last
        provider_ready = getattr(self.provider, "ready", True)
        return {
            "state": "DEGRADED" if (not provider_ready or self.cooldown_remaining
                                      or (last and last.status in {"FAILED", "STALE", "INVALID"})) else "READY",
            "mode": self.mode,
            "provider": self.provider.name,
            "model": self.provider.model,
            "model_loaded": provider_ready,
            "artifact_sha256": getattr(self.provider, "artifact_hash", None),
            "paper_auto_approved": getattr(self.provider, "paper_auto_approved", True),
            "calls": self.calls,
            "max_calls": self.max_calls,
            "cooldown_cycles": self.cooldown_remaining,
            "last_decision": None if not last or not last.decision else last.decision.decision,
            "last_cycle_id": None if not last else last.cycle_id,
            "last_error": None if not last else last.error_code,
            "entries": "BLOCKED" if (self.mode == "SHADOW" or not provider_ready
                                       or self.cooldown_remaining or (last and last.status != "VALID")) else "ENABLED",
        }

    def start(self, snapshot: MarketSnapshot) -> asyncio.Task | None:
        if snapshot.cycle_id in self.inflight or self.database.intelligence_cycle_seen(snapshot.cycle_id):
            return None
        if self.calls >= self.max_calls:
            return None
        if self.cooldown_remaining:
            self.cooldown_remaining -= 1
            return None
        self.inflight.add(snapshot.cycle_id)
        return asyncio.create_task(self._run(snapshot), name=f"intelligence-{snapshot.cycle_id}")

    async def _run(self, snapshot: MarketSnapshot) -> IntelligenceOutcome:
        started = time.monotonic()
        cycle = snapshot.cycle_id
        self.calls += 1
        self.database.record_intelligence_run(cycle, snapshot, self.provider.name, self.provider.model,
                                              status="RUNNING")
        try:
            if snapshot.data_health != "HEALTHY":
                outcome = IntelligenceOutcome(cycle, "FAILED", error_code="DATA_DEGRADED")
                self.database.finish_intelligence_run(cycle, "FAILED", 0, "DATA_DEGRADED")
                self.last = outcome
                return outcome
            attempts = 0
            while True:
                try:
                    raw = await asyncio.wait_for(self.provider.decide(snapshot), timeout=self.timeout)
                    break
                except asyncio.TimeoutError as exc:
                    error = ProviderFailure("TIMEOUT")
                except ProviderFailure as exc:
                    error = exc
                if attempts >= self.max_retries or error.code not in {"TIMEOUT", "NETWORK_ERROR", "RATE_LIMIT", "SERVER_ERROR"}:
                    raise error
                attempts += 1
                await asyncio.sleep(min(1.0, 0.1 * attempts))
            latency = int((time.monotonic() - started) * 1000)
            try:
                decision = DecisionValidator().validate(raw, snapshot)
            except ValueError as exc:
                outcome = IntelligenceOutcome(cycle, "INVALID", error_code=str(exc), latency_ms=latency)
                self.database.persist_intelligence_decision(cycle, "INVALID", {"error": str(exc)}, str(exc), 0)
                self.database.finish_intelligence_run(cycle, "INVALID", latency, str(exc))
                self.last = outcome
                self._cooldown_after_failure()
                return outcome
            age = (datetime.now(timezone.utc) - _utc(datetime.fromisoformat(snapshot.as_of_timestamp))).total_seconds()
            if age < -2 or age > self.max_staleness:
                outcome = IntelligenceOutcome(cycle, "STALE", error_code="STALE_RESPONSE", latency_ms=latency)
                self.database.persist_intelligence_decision(cycle, "STALE", decision.as_dict(), "STALE_RESPONSE", len(decision.proposals))
                self.database.finish_intelligence_run(cycle, "STALE", latency, "STALE_RESPONSE")
                self.last = outcome
                self._cooldown_after_failure()
                return outcome
            result = decision.as_dict()
            diagnostics = getattr(self.provider, "last_diagnostics", None)
            if isinstance(diagnostics, dict):
                result["model_evidence"] = diagnostics
            self.database.persist_intelligence_decision(cycle, decision.decision, result, "VALID", len(decision.proposals))
            self.database.finish_intelligence_run(cycle, "VALID", latency, None)
            self.cooldown_remaining = 0
            outcome = IntelligenceOutcome(cycle, "VALID", decision, latency_ms=latency)
            self.last = outcome
            if (self.on_valid is not None and self.mode == "PAPER_AUTO"
                    and getattr(self.provider, "paper_auto_approved", True)):
                await self.on_valid(snapshot, outcome)
            return outcome
        except ProviderFailure as exc:
            latency = int((time.monotonic() - started) * 1000)
            self.database.finish_intelligence_run(cycle, "FAILED", latency, exc.code)
            self.last = IntelligenceOutcome(cycle, "FAILED", error_code=exc.code, latency_ms=latency)
            self._cooldown_after_failure()
            return self.last
        except Exception:
            latency = int((time.monotonic() - started) * 1000)
            self.database.finish_intelligence_run(cycle, "FAILED", latency, "INFERENCE_ERROR")
            self.last = IntelligenceOutcome(cycle, "FAILED", error_code="INFERENCE_ERROR", latency_ms=latency)
            self._cooldown_after_failure()
            return self.last
        finally:
            self.inflight.discard(cycle)

    def _cooldown_after_failure(self) -> None:
        self.failures += 1
        if self.failures >= self.cooldown_cycles:
            self.cooldown_remaining = self.cooldown_cycles
            self.failures = 0

    def next_cycle(self) -> None:
        if self.cooldown_remaining:
            self.cooldown_remaining -= 1
