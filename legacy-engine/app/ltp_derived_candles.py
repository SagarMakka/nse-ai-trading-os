from __future__ import annotations

from dataclasses import dataclass, field, asdict
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo
from app.candle_evidence import current_session_completed_candles, parse_candle_time
from app.symbol_ltp_freshness import resolve_symbol_ltp_event_evidence

IST = ZoneInfo("Asia/Kolkata")

CP8_VERSION = "cp8-v1"
SOURCE_LTP_DERIVED = "LTP_DERIVED"
SOURCE_NATIVE_DHAN = "DHAN_NATIVE"
SOURCE_LTP_DERIVED_FALLBACK = "LTP_DERIVED_FALLBACK"

INTERVAL_SECONDS = 300

MIN_SAMPLES_GOOD = 3
MAX_SAMPLE_AGE_SECONDS = 90
MAX_SYMBOLS_HARD_CAP = 50
MAX_SYMBOLS_DEFAULT = 30

QUALITY_GOOD = "GOOD"
QUALITY_THIN = "THIN"
QUALITY_STALE = "STALE"
QUALITY_INSUFFICIENT = "INSUFFICIENT"
QUALITY_INVALID = "INVALID"


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _epoch_ms(dt: datetime) -> float:
    return dt.timestamp() * 1000.0


def _from_epoch_ms(ms: float) -> datetime:
    return datetime.fromtimestamp(ms / 1000.0, tz=timezone.utc)


def _safe_str(value: Any, fallback: str = "") -> str:
    if value is None:
        return fallback
    text = str(value).strip()
    return text if text else fallback


def _safe_float(value: Any) -> float | None:
    if value is None:
        return None
    try:
        v = float(value)
        if v <= 0:
            return None
        return v
    except (TypeError, ValueError, OverflowError):
        return None


def _safe_int(value: Any, fallback: int = 0) -> int:
    try:
        v = int(value)
        return v
    except (TypeError, ValueError, OverflowError):
        return fallback


def _parse_ts(raw: Any) -> datetime | None:
    if raw is None:
        return None
    if isinstance(raw, (int, float)):
        try:
            val = float(raw)
            if val > 10_000_000_000:
                val /= 1000.0
            return datetime.fromtimestamp(val, tz=timezone.utc)
        except Exception:
            return None
    text = _safe_str(raw)
    if not text:
        return None
    if text.isdigit():
        return _parse_ts(float(text))
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=IST)
        return parsed.astimezone(timezone.utc)
    except Exception:
        return None


def _bucket_start(dt: datetime, interval_seconds: int = INTERVAL_SECONDS) -> datetime:
    ts = dt.timestamp()
    bucket_ts = (ts // interval_seconds) * interval_seconds
    return datetime.fromtimestamp(bucket_ts, tz=timezone.utc)


def _age_seconds(ts: datetime | None, now: datetime | None = None) -> int | None:
    if ts is None:
        return None
    ref = now or _now_utc()
    return max(0, int((ref - ts.astimezone(timezone.utc)).total_seconds()))


# ---------------------------------------------------------------------------
# Data types
# ---------------------------------------------------------------------------
@dataclass
class LtpSample:
    symbol: str = ""
    price: float | None = None
    timestamp: datetime | None = None
    source: str = SOURCE_LTP_DERIVED
    raw_ref: str = ""


@dataclass
class LtpDerivedCandle:
    symbol: str = ""
    interval_seconds: int = INTERVAL_SECONDS
    bucket_start: datetime | None = None
    bucket_end: datetime | None = None
    open: float | None = None
    high: float | None = None
    low: float | None = None
    close: float | None = None
    sample_count: int = 0
    first_sample_at: datetime | None = None
    last_sample_at: datetime | None = None
    source: str = SOURCE_LTP_DERIVED
    volume: int | None = None
    volume_is_estimated: bool = False
    quality_status: str = QUALITY_INSUFFICIENT
    quality_warnings: list[str] = field(default_factory=list)
    evidence_summary: str = ""
    can_use_for_paper_strategy: bool = False
    can_use_for_live_strategy: bool = False
    latest_sample_age_seconds: int | None = None
    days_worth: bool = False


@dataclass
class LtpDerivedCoverageReport:
    source: str = SOURCE_LTP_DERIVED_FALLBACK
    total_allowed_symbols: int = 0
    derived_count: int = 0
    good_count: int = 0
    thin_count: int = 0
    stale_count: int = 0
    invalid_count: int = 0
    usable_for_paper_count: int = 0
    blocked_symbols: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    can_use_fallback: bool = False
    next_safe_action: str = "CHECK_NATIVE_CANDLES"


@dataclass
class NativeCandleAvailability:
    symbol: str = ""
    has_native_candle: bool = False
    native_candle_count: int = 0
    native_is_fresh: bool = False
    native_age_seconds: int | None = None
    native_source: str = ""
    decision: str = "unknown"


# ---------------------------------------------------------------------------
# Bucket assignment & aggregation
# ---------------------------------------------------------------------------
def _assign_to_bucket(
    sample: LtpSample,
    interval_seconds: int = INTERVAL_SECONDS,
) -> datetime | None:
    if sample.timestamp is None:
        return None
    return _bucket_start(sample.timestamp, interval_seconds)


def _aggregate_bucket(
    symbol: str,
    samples: list[LtpSample],
    bucket_start: datetime,
    interval_seconds: int = INTERVAL_SECONDS,
    now: datetime | None = None,
) -> LtpDerivedCandle:
    now = now or _now_utc()
    bucket_end = bucket_start + timedelta(seconds=interval_seconds)

    prices: list[float] = []
    valid_samples: list[tuple[datetime, float]] = []
    for s in samples:
        p = _safe_float(s.price)
        if (
            p is not None
            and s.timestamp is not None
            and _assign_to_bucket(s, interval_seconds) == bucket_start
        ):
            valid_samples.append((s.timestamp.astimezone(timezone.utc), p))

    valid_samples.sort(key=lambda item: item[0])
    prices = [price for _ts, price in valid_samples]
    timestamps = [ts for ts, _price in valid_samples]

    sample_count = len(prices)

    if sample_count == 0:
        return LtpDerivedCandle(
            symbol=symbol,
            interval_seconds=interval_seconds,
            bucket_start=bucket_start,
            bucket_end=bucket_end,
            quality_status=QUALITY_INVALID,
            quality_warnings=["no_valid_samples_in_bucket"],
            evidence_summary="No valid price samples in bucket",
            can_use_for_paper_strategy=False,
            can_use_for_live_strategy=False,
            sample_count=0,
            source=SOURCE_LTP_DERIVED,
            volume=None,
            volume_is_estimated=False,
        )

    open_p = prices[0]
    close_p = prices[-1]
    high_p = max(prices)
    low_p = min(prices)

    first_ts = min(timestamps)
    last_ts = max(timestamps)
    latest_age = _age_seconds(last_ts, now)

    quality, warnings = _evaluate_quality(
        sample_count=sample_count,
        latest_age=latest_age,
        now=now,
    )
    can_use_paper = quality == QUALITY_GOOD
    evidence = (
        f"samples={sample_count} "
        f"age={latest_age}s "
        f"range={open_p:.2f}-{high_p:.2f}-{low_p:.2f}-{close_p:.2f} "
        f"quality={quality}"
    )

    return LtpDerivedCandle(
        symbol=symbol,
        interval_seconds=interval_seconds,
        bucket_start=bucket_start,
        bucket_end=bucket_end,
        open=open_p,
        high=high_p,
        low=low_p,
        close=close_p,
        sample_count=sample_count,
        first_sample_at=first_ts,
        last_sample_at=last_ts,
        source=SOURCE_LTP_DERIVED,
        volume=None,
        volume_is_estimated=False,
        quality_status=quality,
        quality_warnings=warnings,
        evidence_summary=evidence,
        can_use_for_paper_strategy=can_use_paper,
        can_use_for_live_strategy=False,
        latest_sample_age_seconds=latest_age,
    )


# ---------------------------------------------------------------------------
# Quality evaluation
# ---------------------------------------------------------------------------
def _evaluate_quality(
    sample_count: int,
    latest_age: int | None = None,
    now: datetime | None = None,
) -> tuple[str, list[str]]:
    warnings: list[str] = []

    if sample_count <= 0:
        return QUALITY_INVALID, ["no_samples"]

    if latest_age is None:
        return QUALITY_STALE, ["unknown_sample_age"]
    if latest_age > MAX_SAMPLE_AGE_SECONDS:
        warnings.append(f"latest_sample_age={latest_age}s exceeds_max={MAX_SAMPLE_AGE_SECONDS}s")
        return QUALITY_STALE, warnings

    if sample_count < MIN_SAMPLES_GOOD:
        warnings.append(f"sample_count={sample_count}<min_good={MIN_SAMPLES_GOOD}")
        if sample_count == 1:
            return QUALITY_THIN, warnings
        return QUALITY_INSUFFICIENT, warnings

    return QUALITY_GOOD, []


# ---------------------------------------------------------------------------
# Build single candle from samples for a symbol
# ---------------------------------------------------------------------------
def build_ltp_derived_candle(
    symbol: str,
    samples: list[LtpSample] | None = None,
    *,
    now: datetime | None = None,
    interval_seconds: int = INTERVAL_SECONDS,
    allowed_symbols: set[str] | None = None,
) -> LtpDerivedCandle:
    now = now or _now_utc()
    samples = samples or []
    symbol_up = _safe_str(symbol).upper()

    if not symbol_up:
        return LtpDerivedCandle(
            symbol="", quality_status=QUALITY_INVALID,
            quality_warnings=["empty_symbol"], evidence_summary="Empty symbol",
            can_use_for_paper_strategy=False, can_use_for_live_strategy=False,
            source=SOURCE_LTP_DERIVED, sample_count=0,
        )

    if allowed_symbols is not None and symbol_up not in {s.upper() for s in allowed_symbols}:
        return LtpDerivedCandle(
            symbol=symbol_up, quality_status=QUALITY_INVALID,
            quality_warnings=[f"symbol_not_in_allowed_list"],
            evidence_summary=f"Symbol {symbol_up} not in allowed list",
            can_use_for_paper_strategy=False, can_use_for_live_strategy=False,
            source=SOURCE_LTP_DERIVED, sample_count=0,
        )

    symbol_samples = sorted(
        [s for s in samples if _safe_str(s.symbol).upper() == symbol_up],
        key=lambda s: s.timestamp.astimezone(timezone.utc) if s.timestamp is not None else datetime.min.replace(tzinfo=timezone.utc),
    )
    if not symbol_samples:
        return LtpDerivedCandle(
            symbol=symbol_up, quality_status=QUALITY_INSUFFICIENT,
            quality_warnings=["no_samples_for_symbol"],
            evidence_summary=f"No LTP samples for {symbol_up}",
            can_use_for_paper_strategy=False, can_use_for_live_strategy=False,
            source=SOURCE_LTP_DERIVED, sample_count=0,
        )

    bucket = _assign_to_bucket(symbol_samples[0], interval_seconds)
    if bucket is None:
        return LtpDerivedCandle(
            symbol=symbol_up, quality_status=QUALITY_INVALID,
            quality_warnings=["no_timestamp"],
            evidence_summary="Samples have no timestamp",
            can_use_for_paper_strategy=False, can_use_for_live_strategy=False,
            source=SOURCE_LTP_DERIVED, sample_count=0,
        )

    return _aggregate_bucket(symbol_up, symbol_samples, bucket, interval_seconds, now)


# ---------------------------------------------------------------------------
# Build candles for multiple symbols
# ---------------------------------------------------------------------------
def build_ltp_derived_candles(
    samples_by_symbol: dict[str, list[LtpSample]] | None = None,
    allowed_symbols: list[str] | None = None,
    *,
    now: datetime | None = None,
    interval_seconds: int = INTERVAL_SECONDS,
    max_symbols: int = MAX_SYMBOLS_DEFAULT,
) -> list[LtpDerivedCandle]:
    now = now or _now_utc()
    samples_by_symbol = samples_by_symbol or {}
    allowed_symbols = allowed_symbols or []

    allowed_ordered: list[str] = []
    for symbol in allowed_symbols:
        symbol_up = _safe_str(symbol).upper()
        if symbol_up and symbol_up not in allowed_ordered:
            allowed_ordered.append(symbol_up)
    max_allowed = max(0, min(_safe_int(max_symbols, MAX_SYMBOLS_DEFAULT), MAX_SYMBOLS_HARD_CAP))
    hard_capped = allowed_ordered[:max_allowed]
    hard_cap_set = set(hard_capped)

    candles: list[LtpDerivedCandle] = []
    samples_by_upper = {
        _safe_str(symbol).upper(): samples
        for symbol, samples in samples_by_symbol.items()
        if _safe_str(symbol)
    }
    for symbol_up in hard_capped:
        symbol_samples = samples_by_upper.get(symbol_up, [])
        candle = build_ltp_derived_candle(
            symbol_up, symbol_samples,
            now=now, interval_seconds=interval_seconds,
            allowed_symbols=hard_cap_set,
        )
        candles.append(candle)
    return candles


# ---------------------------------------------------------------------------
# Merge: prefer native, fall back to LTP-derived
# ---------------------------------------------------------------------------
def _check_native_availability(
    symbol: str,
    native_candles_by_symbol: dict[str, dict[str, Any]] | None = None,
    now: datetime | None = None,
) -> NativeCandleAvailability:
    now = now or _now_utc()
    native_candles_by_symbol = native_candles_by_symbol or {}
    symbol_up = _safe_str(symbol).upper()
    raw = native_candles_by_symbol.get(symbol_up) or {}
    if not isinstance(raw, dict):
        raw = {}

    completed = current_session_completed_candles(raw, now=now)
    current_day = completed["candles"]
    native_count = int(completed["count"])
    candle_ts = parse_candle_time(current_day[-1].get("bar_end_time")) if current_day else None
    candle_age = _age_seconds(candle_ts, now) if candle_ts else None

    source = _safe_str(raw.get("source") or "")
    is_fresh = bool(
        native_count >= 5
        and candle_age is not None
        and candle_age <= 1800
        and candle_ts is not None
    )

    return NativeCandleAvailability(
        symbol=symbol_up,
        has_native_candle=native_count > 0,
        native_candle_count=native_count,
        native_is_fresh=is_fresh,
        native_age_seconds=candle_age,
        native_source=source,
        decision="use_native" if is_fresh else "prefer_native_stale",
    )


def merge_native_and_ltp_candles(
    native_candles_by_symbol: dict[str, dict[str, Any]] | None = None,
    ltp_derived_by_symbol: dict[str, LtpDerivedCandle] | None = None,
    *,
    now: datetime | None = None,
) -> dict[str, LtpDerivedCandle]:
    now = now or _now_utc()
    native_candles_by_symbol = native_candles_by_symbol or {}
    ltp_derived_by_symbol = ltp_derived_by_symbol or {}

    result: dict[str, LtpDerivedCandle] = {}
    all_symbols: list[str] = []
    for symbol in list(native_candles_by_symbol.keys()) + list(ltp_derived_by_symbol.keys()):
        symbol_up = _safe_str(symbol).upper()
        if symbol_up and symbol_up not in all_symbols:
            all_symbols.append(symbol_up)

    for symbol in all_symbols:
        native = _check_native_availability(symbol, native_candles_by_symbol, now)
        derived = ltp_derived_by_symbol.get(symbol)

        if native.native_is_fresh:
            wrapped = LtpDerivedCandle(
                symbol=symbol,
                interval_seconds=INTERVAL_SECONDS,
                source=SOURCE_NATIVE_DHAN,
                sample_count=native.native_candle_count,
                quality_status=QUALITY_GOOD,
                can_use_for_paper_strategy=True,
                can_use_for_live_strategy=False,
                evidence_summary=f"Native Dhan candle preferred ({native.native_candle_count} candles)",
            )
            if derived:
                wrapped.quality_warnings.append("native_preferred_over_ltp_derived")
            result[symbol] = wrapped
        elif derived is not None and derived.quality_status == QUALITY_GOOD and derived.can_use_for_paper_strategy:
            derived.source = SOURCE_LTP_DERIVED
            if derived.quality_warnings is None:
                derived.quality_warnings = []
            derived.quality_warnings.append("fallback_ltp_derived_native_unavailable")
            result[symbol] = derived
        elif native.native_candle_count > 0:
            wrapped = LtpDerivedCandle(
                symbol=symbol,
                interval_seconds=INTERVAL_SECONDS,
                source=SOURCE_NATIVE_DHAN,
                sample_count=native.native_candle_count,
                quality_status=QUALITY_STALE,
                quality_warnings=[f"native_stale_age={native.native_age_seconds}s"],
                can_use_for_paper_strategy=False,
                can_use_for_live_strategy=False,
                evidence_summary="Native candle stale, no LTP-derived fallback available",
            )
            result[symbol] = wrapped
        elif derived is not None:
            result[symbol] = derived
        else:
            result[symbol] = LtpDerivedCandle(
                symbol=symbol,
                quality_status=QUALITY_INSUFFICIENT,
                quality_warnings=["no_native_no_ltp_derived"],
                evidence_summary="No native or LTP-derived data",
                can_use_for_paper_strategy=False, can_use_for_live_strategy=False,
            )

    return result


# ---------------------------------------------------------------------------
# Coverage report
# ---------------------------------------------------------------------------
def evaluate_ltp_derived_coverage(
    derived_candles: list[LtpDerivedCandle] | None = None,
    min_ready_count: int | None = None,
    total_allowed_symbols: int = 0,
    *,
    now: datetime | None = None,
) -> LtpDerivedCoverageReport:
    derived_candles = derived_candles or []
    min_ready_count = min_ready_count or max(1, total_allowed_symbols // 2)

    good = sum(1 for c in derived_candles if c.quality_status == QUALITY_GOOD)
    thin = sum(1 for c in derived_candles if c.quality_status == QUALITY_THIN)
    stale = sum(1 for c in derived_candles if c.quality_status == QUALITY_STALE)
    invalid = sum(1 for c in derived_candles if c.quality_status in (QUALITY_INVALID, QUALITY_INSUFFICIENT))
    total_derived = len(derived_candles)
    usable = sum(
        1
        for c in derived_candles
        if c.quality_status == QUALITY_GOOD and c.can_use_for_paper_strategy
    )
    blocked = [
        c.symbol
        for c in derived_candles
        if not (c.quality_status == QUALITY_GOOD and c.can_use_for_paper_strategy)
    ]

    warnings: list[str] = []
    if total_allowed_symbols > MAX_SYMBOLS_HARD_CAP:
        warnings.append(f"total_allowed_symbols={total_allowed_symbols}>hard_cap={MAX_SYMBOLS_HARD_CAP}")
    if total_derived < total_allowed_symbols:
        warnings.append(f"derived_count={total_derived}<allowed={total_allowed_symbols}")
    if thin > 0:
        warnings.append(f"thin_count={thin}")
    if stale > 0:
        warnings.append(f"stale_count={stale}")

    can_use = usable >= min_ready_count
    next_action = (
        "READY_FOR_FALLBACK_PAPER_EVALUATION" if can_use
        else f"INSUFFICIENT_COVERAGE_need_{min_ready_count - usable}_more"
    )

    return LtpDerivedCoverageReport(
        source=SOURCE_LTP_DERIVED_FALLBACK,
        total_allowed_symbols=total_allowed_symbols,
        derived_count=total_derived,
        good_count=good,
        thin_count=thin,
        stale_count=stale,
        invalid_count=invalid,
        usable_for_paper_count=usable,
        blocked_symbols=blocked,
        warnings=warnings,
        can_use_fallback=can_use,
        next_safe_action=next_action,
    )


# ---------------------------------------------------------------------------
# Parse LTP cache snapshot into samples
# ---------------------------------------------------------------------------
def ltp_samples_from_cache_snapshot(
    cache_snapshot: dict[str, Any] | None = None,
    allowed_symbols: list[str] | None = None,
    *,
    now: datetime | None = None,
) -> dict[str, list[LtpSample]]:
    cache_snapshot = cache_snapshot or {}
    allowed_symbols = allowed_symbols or []
    now = now or _now_utc()

    allowed_set = {_safe_str(s).upper() for s in allowed_symbols if _safe_str(s)}

    prices_raw = cache_snapshot.get("prices") or cache_snapshot.get("ltp") or cache_snapshot.get("data") or {}
    if not isinstance(prices_raw, dict):
        prices_raw = {}

    samples_by_symbol: dict[str, list[LtpSample]] = {}

    for symbol, price_raw in prices_raw.items():
        symbol_up = _safe_str(symbol).upper()
        if not symbol_up:
            continue
        if allowed_set and symbol_up not in allowed_set:
            continue

        price = _safe_float(price_raw)
        evidence = resolve_symbol_ltp_event_evidence(symbol_up, cache_snapshot)
        event_timestamp = _parse_ts(evidence.get("event_timestamp"))
        if event_timestamp is None or evidence.get("event_timestamp_ambiguous"):
            continue
        sample = LtpSample(
            symbol=symbol_up,
            price=price,
            timestamp=event_timestamp,
            source=SOURCE_LTP_DERIVED,
            raw_ref=str(price_raw)[:50],
        )
        samples_by_symbol.setdefault(symbol_up, []).append(sample)

    return samples_by_symbol


# ---------------------------------------------------------------------------
# CP7 integration helper
# ---------------------------------------------------------------------------
def decision_from_ltp_derived_coverage(
    report: LtpDerivedCoverageReport | None = None,
    *,
    provider_decision_status: str = "unknown",
    final30_decision_status: str = "unknown",
) -> dict[str, Any]:
    report = report or LtpDerivedCoverageReport()

    effective_can_use = bool(report.can_use_fallback and report.usable_for_paper_count > 0)

    if effective_can_use:
        status = "ALLOWED"
        blocker_code = "ALLOWED"
        reason_code = "LTP_DERIVED_FALLBACK_READY"
        human = f"LTP-derived fallback ready ({report.usable_for_paper_count}/{report.total_allowed_symbols})"
    elif report.usable_for_paper_count > 0:
        status = "BLOCKED"
        blocker_code = "LTP_DERIVED_COVERAGE_INSUFFICIENT"
        reason_code = "LTP_DERIVED_COVERAGE_INSUFFICIENT"
        human = f"LTP-derived fallback insufficient ({report.usable_for_paper_count}/{report.total_allowed_symbols})"
    else:
        status = "BLOCKED"
        blocker_code = "LTP_DERIVED_UNAVAILABLE"
        reason_code = "LTP_DERIVED_UNAVAILABLE"
        human = "No LTP-derived fallback available"

    return {
        "schema_version": CP8_VERSION,
        "source": SOURCE_LTP_DERIVED_FALLBACK,
        "status": status,
        "blocker_code": blocker_code,
        "reason_code": reason_code,
        "human_message": human,
        "total_allowed_symbols": report.total_allowed_symbols,
        "usable_for_paper_count": report.usable_for_paper_count,
        "good_count": report.good_count,
        "thin_count": report.thin_count,
        "stale_count": report.stale_count,
        "can_use_fallback": effective_can_use,
        "warnings": list(report.warnings),
        "blocked_symbols": list(report.blocked_symbols),
        "next_safe_action": report.next_safe_action,
        "provider_decision_status": provider_decision_status,
        "final30_decision_status": final30_decision_status,
    }


# ---------------------------------------------------------------------------
# JSON serialization
# ---------------------------------------------------------------------------
def _serialize(obj: Any) -> Any:
    if isinstance(obj, datetime):
        return obj.isoformat()
    if isinstance(obj, list):
        return [_serialize(v) for v in obj]
    if isinstance(obj, dict):
        return {k: _serialize(v) for k, v in obj.items()}
    return obj


def candle_to_dict(candle: LtpDerivedCandle) -> dict[str, Any]:
    return _serialize(asdict(candle))


def coverage_report_to_dict(report: LtpDerivedCoverageReport) -> dict[str, Any]:
    return _serialize(asdict(report))
