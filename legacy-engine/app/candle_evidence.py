"""Typed evidence for exchange-time candle decisions.

Provider/cache receive times are deliberately kept separate from the candle's
exchange event time.  A receive time can describe only when we observed a bar;
it can never establish when that bar occurred in the market.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")


def parse_candle_time(value: Any) -> datetime | None:
    if value in {None, ""}:
        return None
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, (int, float)):
        try:
            number = float(value)
            if number > 10_000_000_000:
                number /= 1000.0
            parsed = datetime.fromtimestamp(number, tz=timezone.utc)
        except (TypeError, ValueError, OSError, OverflowError):
            return None
    else:
        text = str(value).strip()
        if not text:
            return None
        if text.replace(".", "", 1).isdigit():
            return parse_candle_time(float(text))
        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=IST)
    return parsed.astimezone(timezone.utc)


def normalize_interval(interval: Any) -> str | None:
    raw = str(interval or "").strip().lower()
    if not raw:
        return None
    aliases = {
        "1m": "1minute", "1min": "1minute", "1": "1minute",
        "5m": "5minute", "5min": "5minute", "5": "5minute",
        "15m": "15minute", "15min": "15minute", "15": "15minute",
        "30m": "30minute", "30min": "30minute", "30": "30minute",
        "60m": "60minute", "60min": "60minute", "60": "60minute",
    }
    return aliases.get(raw, raw if raw.endswith("minute") else None)


def interval_delta(interval: Any) -> timedelta | None:
    normalized = normalize_interval(interval)
    if normalized is None:
        return None
    try:
        minutes = int(normalized.removesuffix("minute"))
    except ValueError:
        return None
    return timedelta(minutes=minutes) if minutes > 0 else None


def _first(mapping: dict[str, Any], keys: tuple[str, ...]) -> Any:
    for key in keys:
        value = mapping.get(key)
        if value not in {None, ""}:
            return value
    return None


@dataclass(frozen=True)
class CandleEvidence:
    event_time: datetime | None
    received_at: datetime | None
    trading_date: str | None
    interval: str | None
    completed_bar: bool
    source: str
    freshness_reason: str
    bar_end_time: datetime | None = None

    @property
    def event_time_known(self) -> bool:
        return self.event_time is not None

    def as_dict(self) -> dict[str, Any]:
        iso = lambda value: value.isoformat() if value is not None else None
        return {
            "event_time": iso(self.event_time),
            "received_at": iso(self.received_at),
            "trading_date": self.trading_date,
            "interval": self.interval,
            "completed_bar": self.completed_bar,
            "source": self.source,
            "freshness_reason": self.freshness_reason,
            "bar_end_time": iso(self.bar_end_time),
        }


def candle_evidence(
    candle: dict[str, Any] | None,
    envelope: dict[str, Any] | None = None,
    *,
    source: str | None = None,
    interval: Any = None,
    now: datetime | None = None,
) -> CandleEvidence:
    candle = candle if isinstance(candle, dict) else {}
    envelope = envelope if isinstance(envelope, dict) else {}
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    now = now.astimezone(timezone.utc)
    event = parse_candle_time(_first(candle, ("event_time", "timestamp", "time", "datetime", "start_time", "date")))
    received = parse_candle_time(_first(candle, ("received_at", "fetched_at")))
    if received is None:
        received = parse_candle_time(_first(envelope, ("received_at", "fetched_at", "updated_at", "timestamp")))
    normalized_interval = normalize_interval(interval or _first(candle, ("interval",)) or _first(envelope, ("interval",)))
    end = event + interval_delta(normalized_interval) if event and interval_delta(normalized_interval) else None
    completed = bool(event and end and now >= end)
    trading_date = event.astimezone(IST).date().isoformat() if event else None
    if event is None:
        reason = "UNKNOWN_EVENT_TIME"
    elif normalized_interval is None:
        reason = "UNKNOWN_INTERVAL"
    elif not completed:
        reason = "INCOMPLETE_BAR"
    elif trading_date != now.astimezone(IST).date().isoformat():
        reason = "PREVIOUS_SESSION"
    else:
        reason = "COMPLETED_BAR"
    return CandleEvidence(
        event_time=event,
        received_at=received,
        trading_date=trading_date,
        interval=normalized_interval,
        completed_bar=completed,
        source=str(source or _first(candle, ("source",)) or _first(envelope, ("source",)) or "UNKNOWN"),
        freshness_reason=reason,
        bar_end_time=end,
    )


def candle_exit_eligibility(
    evidence: CandleEvidence,
    opened_at: Any,
    *,
    now: datetime | None = None,
) -> tuple[bool, str]:
    now = now or datetime.now(timezone.utc)
    current_date = now.astimezone(IST).date()
    if evidence.event_time is None:
        return False, "UNKNOWN_EVENT_TIME"
    if not evidence.completed_bar:
        return False, "INCOMPLETE_BAR"
    if evidence.trading_date != current_date.isoformat():
        return False, "PREVIOUS_SESSION"
    opened = parse_candle_time(opened_at)
    if opened is None:
        return False, "POSITION_OPEN_TIME_UNKNOWN"
    if evidence.event_time < opened:
        return False, "CANDLE_BEFORE_POSITION_OPEN"
    return True, "COMPLETED_POST_ENTRY_BAR"


def current_session_completed_candles(
    envelope: dict[str, Any] | None,
    *,
    now: datetime | None = None,
    required_close: bool = True,
) -> dict[str, Any]:
    """Return distinct, completed, current-session candles only.

    Envelope receive/fetch timestamps are never substituted for a bar event
    time.  The helper is shared by router and non-router readiness paths so a
    duplicate forming bar cannot satisfy a minimum-candle gate elsewhere.
    """

    envelope = envelope if isinstance(envelope, dict) else {}
    rows = envelope.get("candles") if isinstance(envelope.get("candles"), list) else []
    now_utc = now or datetime.now(timezone.utc)
    if now_utc.tzinfo is None:
        now_utc = now_utc.replace(tzinfo=timezone.utc)
    now_utc = now_utc.astimezone(timezone.utc)
    accepted: list[dict[str, Any]] = []
    seen: set[datetime] = set()
    reasons: list[str] = []
    malformed = False
    latest: datetime | None = None
    for raw in rows:
        if not isinstance(raw, dict):
            malformed = True
            continue
        if required_close:
            try:
                close = float(raw.get("close"))
            except (TypeError, ValueError):
                malformed = True
                continue
            if close <= 0:
                malformed = True
                continue
        evidence = candle_evidence(
            raw,
            envelope,
            source=str(raw.get("source") or envelope.get("source") or "UNKNOWN"),
            interval=raw.get("interval") or envelope.get("interval"),
            now=now_utc,
        )
        if evidence.event_time is None or evidence.freshness_reason != "COMPLETED_BAR":
            reasons.append(evidence.freshness_reason)
            continue
        if evidence.event_time in seen:
            reasons.append("DUPLICATE_CANDLE_EVENT_TIME")
            continue
        seen.add(evidence.event_time)
        accepted.append({**raw, **evidence.as_dict()})
        if latest is None or evidence.event_time > latest:
            latest = evidence.event_time
    accepted.sort(key=lambda row: parse_candle_time(row.get("event_time")) or datetime.min.replace(tzinfo=timezone.utc))
    return {
        "candles": accepted,
        "count": len(accepted),
        "latest_event_time": latest,
        "rejected_reasons": sorted(set(reasons)),
        "malformed": malformed,
    }
